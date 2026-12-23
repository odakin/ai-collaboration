#!/usr/bin/env python3
"""board_pack.py — a board's committed events, parsed and checked once per machine and read back from one file.

Why (measured on a board of ~20,900 events): every command (show, inbox, a post, a watch, the Stop hook of every session)
opened all event files and checked each against the schema again: 4.5 CPU seconds, after linking all of them into a new
directory for every commit (~4 more) and reading the whole log for their order (~2). A committed event never changes, and
most commits add one. With twenty sessions on one machine the reads slowed each other down until no post went through.

What is kept: `<cache>/pack/<engine>/<name>.pack` holds one JSON row per event in the branch order (what board-view's
`event_paths` gives): its path, commit, blob id, the outcome of `judge`, and the event. `<name>.idx` has one line per
commit: how many bytes of the pack are the board at that commit, and their CRC. A commit that only adds events appends
its rows and one line; a reader of an older commit reads the shorter prefix. Both files only grow, so a reader needs no
lock: what a writer has not indexed yet is not read.

When it is not used or is thrown away (the caller then reads the files as before, or it is built again):
- `<engine>` is a digest of the schema and the modules that judge an event: another version of them reads its own files.
- The prefix is shorter than its line says, or its CRC differs (cut off, damaged): the pack is dropped and built again.
- A line of the index that is incomplete, or whose own CRC differs, does not count.
- A commit that changes or removes an event, a merge, a rewritten history: built from the commit itself, not appended.
- No flock (Windows): nothing is written, every read takes the files.
Uncommitted, changed and missing files of a checkout never come from here: board-view.py reads those from disk.
"""
from __future__ import annotations

import contextlib
import gc
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
import zlib

from board_schema import check_schema, history_errors

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE / 'schema' / 'event.schema.json'
# What decides the outcome of `judge` and the shape of a row. A change in any of them starts a new pack.
ENGINE_FILES = ('schema/event.schema.json', 'board_schema.py', 'board_workflow.py', 'board_pack.py')
PACK_DIR = 'pack'
KEEP = 3                 # packs kept per engine (each commit line of history that is read needs one)
KEEP_S = 600             # a pack beyond KEEP is removed only when it is older than this (a reader may just have chosen it)
OTHER_ENGINE_S = 86400   # the packs of another version of the checks go when nothing was added to them for this long
CHAIN = 5000             # commits looked back for one that is already indexed; further behind, the pack is built again
IDX_MAX, IDX_KEEP = 4000, 1000   # lines of the index: beyond IDX_MAX only the newest IDX_KEEP are kept
FILENAME_RE = re.compile(r'^(\d{8}T\d{6}Z)--(.+)\.json$')


class Odd(Exception):
    """This history cannot be appended to what is there: build from the commit itself."""


# ------------------------------------------------------------------ one event

def schema() -> dict:
    s = json.loads(SCHEMA_PATH.read_text())
    check_schema(s)
    return s


def path_problems(rel: str, data: dict) -> list:
    """What is wrong with the place of an event: `rel` is its path below the board (`events/<project>/<thread>/<name>`)."""
    problems = []
    parts = rel.split('/')[1:]
    m = FILENAME_RE.fullmatch(parts[-1])
    if not m or m.group(2) != data['event_id']:
        problems.append('filename must match <UTC-compact>--<event-id>.json')
    if len(parts) != 3 or tuple(parts[:2]) != (data['project']['key'], data['thread_id']):
        problems.append('event path does not match project.key/thread_id')
    return problems


def judge(rel: str, read, sch: dict, *, committed: bool) -> tuple:
    """(why, warnings, data) of one event file; `read()` returns its bytes. `why` is None for an event that counts, else
    the reason it is rejected (data is then what could be parsed, or None when that is not an object)."""
    try:
        data = json.loads(read().decode('utf-8'))
    except Exception as e:  # noqa: BLE001
        # Do not echo unvalidated payload fragments into logs or the UI.
        return f'JSON parse error ({type(e).__name__})', [], None
    if not isinstance(data, dict):
        return 'top-level is not an object', [], None
    errors, warnings = history_errors(data, sch, committed=committed)
    if errors:
        return 'schema: ' + '; '.join(errors), [], data
    errors = path_problems(rel, data)
    if errors:
        return '; '.join(errors), [], data
    return None, warnings, data


# ------------------------------------------------------------------ rows <-> bytes
# A row is [path below the board, [commit, date, author] or null, blob id or null, why, warnings, data].

def _pack_row(row) -> bytes:
    try: text = json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    except UnicodeEncodeError: text = json.dumps(row, separators=(',', ':')).encode('ascii')   # a lone surrogate
    return text + b',\n'


def _rows(buf: bytes) -> list:
    on = gc.isenabled()
    gc.disable()         # nothing here is garbage; scanning a million new objects again and again doubles the time
    try: return json.loads(b'[' + buf[:-2] + b']') if buf else []
    finally:
        if on: gc.enable()


def _line(sha: str, size: int, count: int, crc: int) -> bytes:
    body = f'{sha} {size} {count} {crc:08x}'
    return f'{body} {zlib.crc32(body.encode()):08x}\n'.encode()


def _parse_line(line: bytes):
    """(sha, bytes, rows, crc) of a complete index line, else None."""
    try:
        body, own = line.decode('ascii').rsplit(' ', 1)
        if int(own, 16) != zlib.crc32(body.encode()): return None
        sha, size, count, crc = body.split(' ')
        return sha, int(size), int(count), int(crc, 16)
    except (ValueError, UnicodeDecodeError): return None


_ENGINE = None


def engine_key() -> str:
    global _ENGINE
    if _ENGINE is None:
        h = hashlib.sha256()
        for name in ENGINE_FILES: h.update(name.encode() + b'\0' + (HERE / name).read_bytes() + b'\0')
        _ENGINE = h.hexdigest()[:16]
    return _ENGINE


class Pack:
    """The packs of one board in its cache directory. `load(sha)` needs no repository; `ensure` builds from one."""

    def __init__(self, cache: Path):
        self.base = Path(cache) / PACK_DIR
        self.dir = self.base / engine_key()

    # -------------------------------------------------------------- reading

    def _packs(self) -> list:
        """The names of the packs, the last written first."""
        found = []
        try: entries = list(os.scandir(self.dir))
        except OSError: return []
        for e in entries:
            if e.name.endswith('.idx'):
                with contextlib.suppress(OSError): found.append((e.stat().st_mtime_ns, e.name[:-4]))
        return [name for _, name in sorted(found, reverse=True)]

    def _index(self, name: str) -> bytes:
        try: return (self.dir / (name + '.idx')).read_bytes()
        except OSError: return b''

    def find(self, sha: str):
        """(pack name, bytes, rows, crc) of commit `sha`, or None."""
        key = sha.encode() + b' '
        for name in self._packs():
            text = b'\n' + self._index(name)
            at = text.rfind(b'\n' + key)
            if at < 0: continue
            end = text.find(b'\n', at + 1)
            got = _parse_line(text[at + 1:end]) if end >= 0 else None
            if got: return (name, *got[1:])
        return None

    def _read(self, hit):
        """The rows of a hit, or None when the pack does not hold what its index says."""
        name, size, count, crc = hit
        try:
            with open(self.dir / (name + '.pack'), 'rb') as f: buf = f.read(size)
        except OSError: return None
        if len(buf) != size or zlib.crc32(buf) != crc: return None
        try: rows = _rows(buf)
        except ValueError: return None
        return rows if len(rows) == count else None

    def load(self, sha: str):
        """The rows of the board at commit `sha`, or None. A pack that turns out damaged is dropped."""
        while True:
            hit = self.find(sha)
            if not hit: return None
            rows = self._read(hit)
            if rows is not None: return rows
            if not self._drop(hit[0]): return None

    def _drop(self, name: str) -> bool:
        gone = False
        for end in ('.idx', '.pack'):
            try: (self.dir / (name + end)).unlink(); gone = True
            except FileNotFoundError: gone = True
            except OSError: pass
        return gone

    # -------------------------------------------------------------- building

    def ensure(self, repo, sha: str) -> bool:
        """Whether the board at commit `sha` can be read with `load`; builds it when it is not there yet.

        One process builds at a time, the others wait for it as for a directory (board_transport._build_lock)."""
        if self.find(sha): return True
        import board_transport as bt
        try: self.dir.mkdir(parents=True, exist_ok=True)
        except OSError: return False
        with bt._build_lock(self.dir, lambda: self.find(sha) is not None) as held:
            if self.find(sha): return True
            if not held: return False
            def tick():
                with contextlib.suppress(OSError): os.utime(self.dir / bt.BUILD_LOCK)     # the sign of life for the waiting readers
            try:
                tick()
                try: self._append(repo, sha, tick)
                except Odd: self._build(repo, sha, tick)
                self._prune()
            except OSError: return False      # no space, no permission: the caller reads the files
        return self.find(sha) is not None

    def _build(self, repo, sha: str, tick) -> None:
        """A new pack from the commit itself."""
        import board_transport as bt
        sch, out, seen = schema(), [], set()
        blobs = repo.tree(sha); tick()
        order = [(rel, [c10, date, author] if c10 else None) for rel, c10, date, author in repo.order(sha)]
        for rel, _ in order: seen.add(rel)
        # a path the log added but the tree lacks is kept too: board-view reports it as damaged history
        order += [(rel, None) for rel in sorted(blobs) if rel.startswith('events/') and rel not in seen]
        for i, (rel, meta) in enumerate(order):
            if i % bt.BUILD_BEAT == 0: tick()
            out.append(self._row(repo, sha, rel, meta, blobs.get(rel), sch))
        data = b''.join(out)
        self._write_new(sha, data, _line(sha, len(data), len(out), zlib.crc32(data)))

    def _row(self, repo, sha, rel, meta, blob, sch) -> bytes:
        raw = None if blob is None else repo.blob(sha, rel, blob)      # a git that fails stops the build; it is no verdict about the event
        def read():
            if raw is None: raise FileNotFoundError(rel)
            return raw
        why, warnings, data = judge(rel, read, sch, committed=True)
        return _pack_row([rel, meta, blob, why, warnings, data])

    def _write_new(self, sha: str, data: bytes, lines: bytes) -> None:
        name = f'{sha[:12]}-{os.getpid()}-{time.time_ns()}'
        try:
            (self.dir / (name + '.pack')).write_bytes(data)
            tmp = self.dir / (name + '.tmp'); tmp.write_bytes(lines)
            os.replace(tmp, self.dir / (name + '.idx'))          # the pack exists for readers from here on
        except OSError:
            for end in ('.pack', '.tmp'): (self.dir / (name + end)).unlink(missing_ok=True)
            raise

    def _append(self, repo, sha: str, tick) -> None:
        """Add the commits between an indexed one and `sha`. Raises Odd when `sha` is not reached from an indexed commit
        by commits that each have one parent and only add events: only then is the order of the branch what was there
        plus what is new."""
        known = {}
        for name in self._packs():
            for line in self._index(name).splitlines():
                got = _parse_line(line)
                if got: known.setdefault(got[0], (name, *got[1:]))
        if not known: raise Odd
        cur, start = sha, None
        import board_transport as bt
        def git(*args): return bt.git(repo.top, *args).stdout.decode(errors='replace')
        for line in git('rev-list', '--first-parent', '--parents', '-n', str(CHAIN), sha).splitlines():
            commit, *parents = line.split()
            if commit in known: start = commit; break
            if len(parents) != 1: raise Odd
        if start is None: raise Odd
        hit = known[start]
        rows = self._read(hit)
        if rows is None: self._drop(hit[0]); raise Odd
        have = {r[0] for r in rows}
        if any(r[1] is None for r in rows): raise Odd            # rows without a commit come last in a new build
        del rows
        tick()
        sch, prefix = schema(), repo.prefix + 'events/'
        name, size, count, crc = hit
        data, lines, commit, meta = [], [], None, None
        log = git('log', '--reverse', '--raw', '--no-abbrev', '--no-renames', '--no-show-signature', '--no-notes',
                  '--format=COMMIT|%H|%cI|%an', f'{start}..{sha}')
        for line in [*log.splitlines(), 'COMMIT|']:
            if line.startswith('COMMIT|'):
                if commit: lines.append(_line(commit, size, count, crc)); cur = commit
                commit, date, author = (line.split('|', 3)[1:] + ['', ''])[:3]
                meta = [commit[:10], date, author.strip()]
                continue
            if not line.startswith(':'): continue
            info, path = line.split('\t', 1)
            _, mode, _, blob, status = info.split()
            if path.startswith('"') and 'events' in path: raise Odd      # a name git quotes: not in the log's order
            if not path.startswith(prefix) or not path.endswith('.json'): continue
            rel = path[len(repo.prefix):]
            if status != 'A' or rel in have or mode == '160000': raise Odd
            have.add(rel)
            row = self._row(repo, commit, rel, meta, blob, sch)
            data.append(row); size += len(row); count += 1; crc = zlib.crc32(row, crc)
        if cur != sha: raise Odd
        self._extend(hit, sha, b''.join(data), b''.join(lines))

    def _extend(self, hit, sha: str, data: bytes, lines: bytes) -> None:
        name, size, _, _ = hit
        idx, pack = self.dir / (name + '.idx'), self.dir / (name + '.pack')
        whole = [l + b'\n' for l in idx.read_bytes().split(b'\n') if _parse_line(l)]
        if max(_parse_line(l[:-1])[1] for l in whole) != size:
            # another line of history was appended after this commit: leave that pack, start one from the common part
            with open(pack, 'rb') as f: self._write_new(sha, f.read(size) + data, lines)
            return
        with open(pack, 'r+b') as f:       # what a stopped writer left behind the last indexed byte is overwritten
            f.truncate(size); f.seek(size); f.write(data)
        if len(whole) > IDX_MAX: whole = whole[-IDX_KEEP:]
        # The index is replaced, not appended: a line a stopped writer left half-written must not join the next one.
        tmp = idx.with_suffix('.tmp'); tmp.write_bytes(b''.join(whole) + lines); os.replace(tmp, idx)

    def _prune(self) -> None:
        now = time.time()
        for name in self._packs()[KEEP:]:
            with contextlib.suppress(OSError):
                if now - (self.dir / (name + '.idx')).stat().st_mtime > KEEP_S: self._drop(name)
        named = set(self._packs())
        for f in list(self.dir.iterdir()):           # files of a build that was stopped
            with contextlib.suppress(OSError):
                if f.suffix in ('.pack', '.tmp') and f.stem not in named and now - f.stat().st_mtime > KEEP_S: f.unlink()
        for d in list(self.base.iterdir()):
            with contextlib.suppress(OSError):
                if d != self.dir and d.is_dir() and now - max([d.stat().st_mtime, *(x.stat().st_mtime for x in d.iterdir())]) > OTHER_ENGINE_S:
                    shutil.rmtree(d, ignore_errors=True)
