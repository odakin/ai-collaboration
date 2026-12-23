#!/usr/bin/env python3
"""board_transport.py — read and write a board through its repository's object store: one fetch, one push, no
temporary clone, and only the events this machine has not decrypted yet are decrypted.

Why (measured on a board of ~1000 events): the old writer cloned the remote into a temporary directory
and ran `git-crypt unlock` over every tracked file (24 ms per file, one process each), twice per post — a minute per
post, growing by a second a day. The event files, their paths and the commit shape are unchanged here, so a board
written by this transport is read by the old engine and vice versa; `AGENT_BOARD_TRANSPORT=clone` selects the old
transport for one release.

Reading (`Repo.materialize`): `git fetch origin <branch>`, then the tree of `refs/remotes/origin/<branch>` is
listed and each event blob is written as a plain file into a temporary board directory. A blob is decrypted with
`git cat-file --filters` (the checkout's own git-crypt filter; the checkout must be unlocked) once per machine and
kept by its blob id under `~/.cache/agent-board/<board>/blobs/` (`AGENT_BOARD_CACHE_DIR` moves it): ciphertext is
content-addressed, so the cache never goes stale. The materialised directory has no `.git`; `.order` carries the
events' commit order on the branch (what board-view's `event_paths` derives from `git log`) and `.base` the commit
read.

Reading the events (`Repo.board_at`): the events of a commit are kept parsed and
checked in one file per machine (board_pack.py), so the directory a reader gets holds `board.json`, `.base` and a
pointer to that file, and no event files. `materialize` is the way back when no pack can be kept (no flock, no space).

Writing (`Repo.write_blob` / `commit` / `push`): the new event is hashed with `git hash-object --path` (the path's
clean filter encrypts it), added to the fetched tree through a temporary index file, committed on top of the fetched
commit with the neutral subject, and pushed as `<sha>:refs/heads/<branch>`. A rejected push means another writer won:
the caller fetches again and revalidates (board.py, three attempts). The caller's index and working tree are not used.

After a push on an owner board that is a whole repository, `fast_forward` moves the local checkout to the pushed
commit when its HEAD is an ancestor of it and its tracked files are clean, under a lock in the Git directory — so
other sessions on this machine read the post from the checkout without `--sync`. A board inside a shared project is
never fast-forwarded (the collaborators' checkouts are theirs). `notify` writes the pushed commit to
`<cache>/last-push`, which `board.py watch` polls between remote checks (same-machine wake in seconds).
The watches of one machine share their questions to the remote: what any process learned of the branch is kept in
`<cache>/remote-head`, and a watch fetches only a commit that no other process brought here (`Repo.ls_remote`, `fetch`).

Codex: inside its sandbox there is no network, so fetch and push fail there exactly as the clone did.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
try:
    import fcntl                      # POSIX; Windows has no fcntl (board_items.py guards it the same way)
except ImportError:                   # the fast-forward lock below is then skipped
    fcntl = None
from pathlib import Path

import board_config as bc
import board_pack as bp

GIT_TIMEOUT = int(os.environ.get('AGENT_BOARD_GIT_TIMEOUT', '120'))
ORDER_FILE = '.order'   # materialised board: `<commit sha10>|<date>|<author>|<path>` per committed event, branch order
BASE_FILE = '.base'     # materialised board: the commit it was read from
NOTIFY_FILE = 'last-push'
LAST_FETCH_FILE = 'last-fetch'   # when this machine last fetched or pushed the branch (any process): an optimistic post trusts a young one
HEAD_FILE = 'remote-head'    # the branch's commit on the remote as this machine last learned it (any process): `<sha> <time>`
ASK_LOCK = 'remote-head.lock'    # held by the one watch that is asking the remote now
NEWS_LOCK = 'news-fetch.lock'    # held by the one watch that is bringing a new commit over
SHARE_MAX_S = 25.0      # an answer older than this is never reused (a watch asks every 30 s by default)
SHARE_STALE_S = 120.0   # while another watch is asking, an answer up to this old still stands; after it, this watch asks too
FF_LOG_FILE = 'fast-forward-failures.log'   # the last failed fast-forwards of the checkout, with git's message (machine-local)
FF_LOG_KEEP = 50
FF_FIRST_FILE = 'fast-forward-first-failure.log'   # the first failed fast-forward since the last one that went through (one line)
TERM_GRACE_S = 5        # a git that ran out of time gets a stop signal first and is killed only when it is still there after this
TREE_DIR = 'tree'                # <cache>/tree/<commit>/ = the board at that commit, built once from hard links to the blob cache
TREE_KEEP = 5                    # materialised commits kept per board (older ones are removed after TREE_TTL_S)
TREE_TTL_S = 600
TREE_UNUSED_S = 86400            # with a pack in use, a directory older than this is removed
BUILD_LOCK = '.build.lock'       # <cache>/tree/.build.lock: one process builds a tree at a time; one arriving meanwhile waits and reuses it
BUILD_WAIT_ENV = 'AGENT_BOARD_BUILD_WAIT_S'   # how long a reader waits without a sign of life from the builder before building alone (default GIT_TIMEOUT)
BUILD_BEAT = 200                 # a builder gives that sign (the lock file's mtime), or looks for a tree built meanwhile, once per this many events
AT_DIR = 'at'                    # <cache>/at/<commit>/board = a board directory whose events are read from the pack
AT_KEEP = 40                     # such directories kept per board (three small files each; older ones go after TREE_TTL_S)
PACK_FILE = '.pack'              # in such a directory: where the pack is, and the checkout to read from when it is gone
PACK_FROM = 500                  # a Tracked read of at least this many events goes through the pack; a thread is read file by file
NOTIFY_HOSTS_ENV = 'AGENT_BOARD_NOTIFY_HOSTS'   # comma-separated ssh hosts whose watch is woken after a push (owner wiring)
NOTIFY_SSH_ENV = 'AGENT_BOARD_NOTIFY_SSH'       # the ssh executable (tests point it at a stub)
FETCH_RETRIES = 4       # two sessions fetching one repository at once: one loses the ref lock (layer-1 #concurrent-fetch-ref-lock)


NO_AUTO_GC = ('-c', 'gc.auto=0', '-c', 'maintenance.auto=false')
# Every git call of the transport runs without auto gc: an auto gc expires the reflog and packs refs in the foreground
# while holding ref locks, and a fast-forward's HEAD update that meets one of those locks dies after the index and the
# tracked files were already written (measured: the checkout then refused every later fast-forward as dirty).


def run_stop_first(cmd, *, timeout, env=None, input=None):
    """`subprocess.run(cmd, capture_output=True, timeout=...)` with one difference: a process that runs out of time
    gets SIGTERM first and is killed only when it is still alive TERM_GRACE_S later. TimeoutExpired is raised either way.

    Why (measured): a git that is told to stop removes its own lock files; one that is killed outright leaves them. A
    fast-forward killed while it was writing the checkout left an empty index.lock and the files it had already
    written, and every later fast-forward of that checkout was refused until a person moved the lock away."""
    with subprocess.Popen(cmd, stdin=subprocess.PIPE if input is not None else None, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env) as p:
        try:
            out, err = p.communicate(input=input, timeout=timeout)
        except subprocess.TimeoutExpired:
            p.terminate()
            try: p.wait(timeout=TERM_GRACE_S)
            except subprocess.TimeoutExpired: p.kill(); p.wait()
            raise
        except BaseException:
            p.kill(); raise
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def git(root, *args, check=True, env=None, input=None):
    e = dict(os.environ)
    if env: e.update(env)
    p = run_stop_first(['git', *NO_AUTO_GC, '-C', str(root), *args], timeout=GIT_TIMEOUT, env=e, input=input)
    if check and p.returncode:
        raise ValueError(f'git {args[0]} failed: ' + p.stderr.decode(errors='replace')[:1200])
    return p


def transport() -> str:
    """`fetch` (this module) unless AGENT_BOARD_TRANSPORT=clone (the temporary-clone transport kept for one release)."""
    return 'clone' if os.environ.get('AGENT_BOARD_TRANSPORT', '').strip().lower() == 'clone' else 'fetch'


def parse_log(text: str, prefix: str):
    """(path below the board, sha10, date, author) for each event file in the order its adding commit entered the branch."""
    cur = None
    out, seen = [], set()
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('COMMIT|'):
            sha, date, author = (line.split('|', 3)[1:] + ['', ''])[:3]
            cur = (sha[:10], date, author)
            continue
        if not line.endswith('.json') or not line.startswith(prefix): continue
        rel = line[len(prefix):]
        if rel in seen or not rel.startswith('events/'): continue
        seen.add(rel); out.append((rel, *(cur or ('', '', ''))))
    return out


class _Built(Exception):
    """The tree this process is building was put in place by another process: stop building and use that one."""


@contextlib.contextmanager
def _build_lock(tree: Path, done=lambda: False):
    """Hold `<tree>/.build.lock` while one tree is built; yields whether the lock is held.

    Measured: readers that met one new commit at once (claims, posts, every session's Stop hook) each built the same
    tree, five at a time, and building at once cost each about twice what one build costs alone. The lock is an
    flock, so the system releases it when its holder dies. A holder that shows no sign of life for BUILD_WAIT_ENV
    seconds does not block the others: they stop waiting and build alone (yield False). A builder shows life by
    touching the lock file as it goes, and one that does is waited for, however long it takes. Measured: with the
    limit counted from the start of the wait, one build passed it on a loaded machine, every waiting reader then
    started its own (about twenty of one commit), each made the others slower, and no post went through for half an
    hour. A waiter also stops as soon as `done()` says the tree it wants is there. Only "held by another process" is
    waited for; a lock the filesystem refuses (another error) is given up at once, so such a filesystem does not cost
    the whole wait on every build (found by an independent review). No fcntl (Windows) = no lock, as before."""
    if not fcntl:
        yield False; return
    try: fh = open(tree / BUILD_LOCK, 'a')
    except OSError:
        yield False; return
    with fh:
        try: wait = float(os.environ.get(BUILD_WAIT_ENV) or GIT_TIMEOUT)
        except ValueError: wait = float(GIT_TIMEOUT)
        if not math.isfinite(wait) or wait < 0: wait = float(GIT_TIMEOUT)   # nan / inf would wait forever
        start, held = time.monotonic(), False
        while True:
            try: fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB); held = True; break
            except OSError as e:
                if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN) or done(): break
                quiet, beat = time.monotonic() - start, time.time() - os.fstat(fh.fileno()).st_mtime
                if min(quiet, beat if beat >= 0 else quiet) >= wait: break     # an mtime in the future is no sign of life
                time.sleep(0.2)
        try: yield held
        finally:
            if held: fcntl.flock(fh, fcntl.LOCK_UN)


def _alive(pid: int) -> bool:
    """Whether a process with this id exists (POSIX only: on Windows os.kill would end it, and this is never called
    there = _build_lock does not hold a lock without fcntl)."""
    try: os.kill(pid, 0)
    except ProcessLookupError: return False
    except OSError: return True          # exists but is not ours (PermissionError), or cannot tell: keep its directory
    return True


def _remove_leftovers(tree: Path) -> None:
    """Under the build lock: remove the `.tmp-<pid>-<commit>` build directories whose process is gone. Measured: a
    build stopped half-way (killed, timed out) left its directory forever = sixteen of them on one board, up to about
    4,600 files each; the pruning skipped them. A live pid's directory stays, however old: a build that does not hold
    the lock (a process of the previous version, a reader whose wait ran out) may still be writing it, and a build
    whose directory is removed under it finishes anyway and puts a tree with missing events in place (reproduced by
    an independent review with an age rule). When the pid has been reused, the leftover goes once that process ends."""
    try: entries = list(tree.iterdir())
    except OSError: return
    for d in entries:
        if not d.name.startswith('.tmp-'): continue
        try: pid = int(d.name.split('-', 2)[1])
        except (IndexError, ValueError): continue          # not a name this module makes
        if pid > 0 and not _alive(pid): shutil.rmtree(d, ignore_errors=True)


class Repo:
    """One board's repository: paths, remote, branch, cache."""

    def __init__(self, root):
        self.root = Path(root)
        top = git(self.root, 'rev-parse', '--show-toplevel').stdout.decode().strip()
        self.top = Path(top)
        self.common = Path(git(self.root, 'rev-parse', '--path-format=absolute', '--git-common-dir').stdout.decode().strip())
        self.sub = bc.subdir(self.root)
        self.remote = git(self.root, 'remote', 'get-url', 'origin').stdout.decode().strip()
        try: self.branch = bc.load(self.root)['branch']
        except ValueError: self.branch = 'main'
        self._asked = time.time()    # when this reader last put the question of ls_remote
        self._news = set()           # commits a watch heard of (ls_remote, notified) and has not looked at yet

    @property
    def prefix(self) -> str:
        return self.sub + '/' if self.sub else ''

    @property
    def tracking(self) -> str:
        return f'refs/remotes/origin/{self.branch}'

    def cache_dir(self) -> Path:
        key = hashlib.sha1((self.remote + '\n' + self.sub).encode()).hexdigest()[:16]
        base = Path(os.environ.get('AGENT_BOARD_CACHE_DIR') or Path.home() / '.cache' / 'agent-board')
        d = base / key
        (d / 'blobs').mkdir(parents=True, exist_ok=True)
        try: os.chmod(base, 0o700); os.chmod(d, 0o700)
        except OSError: pass
        return d

    # ---------------------------------------------------------------- remote

    def fetch(self) -> str:
        """Fetch the board's branch; returns the commit now at origin/<branch>.

        A watch calls this because it heard of a commit. When another process already brought that commit here (the
        post was pushed from this machine, or another watch fetched it), nothing is asked of the remote; otherwise the
        watches take turns. Measured: every post woke all watches of the machine within two seconds and each fetched,
        over one shared SSH connection whose session limit then refused some of them and slowed every other git call.
        A caller that heard of nothing (a post, `--sync`) always asks the remote."""
        news, self._news = self._news, set()
        if news:
            if self._here(news): return self.remote_sha()
            with self._lock(NEWS_LOCK, 30.0):
                if self._here(news): return self.remote_sha()
                return self._fetch()
        return self._fetch()

    def _here(self, commits) -> bool:
        """Whether every commit is in the tracking branch (a commit this clone has never seen is not)."""
        return all(git(self.top, 'merge-base', '--is-ancestor', c, self.tracking, check=False).returncode == 0 for c in commits)

    @contextlib.contextmanager
    def _lock(self, name, wait: float):
        """An flock in the board's cache; yields whether it is held. No lock (Windows, a filesystem without it) = False:
        the caller goes on alone, as before this lock existed."""
        fh = None
        try:
            if fcntl: fh = open(self.cache_dir() / name, 'a')
        except OSError: pass
        if fh is None:
            yield False; return
        with fh:
            deadline, held = time.monotonic() + wait, False
            while True:
                try: fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB); held = True; break
                except OSError as e:
                    if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN) or time.monotonic() >= deadline: break
                    time.sleep(0.1)
            try: yield held
            finally:
                if held: fcntl.flock(fh, fcntl.LOCK_UN)

    def _head(self) -> tuple:
        """(the branch's commit on the remote as this machine last learned it, seconds since); ('', inf) when never."""
        try:
            sha, at = (self.cache_dir() / HEAD_FILE).read_text().split()
            return sha, max(0.0, time.time() - float(at))
        except (OSError, ValueError): return '', float('inf')

    def _learned(self, sha: str) -> None:
        if not sha: return
        path = self.cache_dir() / HEAD_FILE
        tmp = path.with_name(f'{HEAD_FILE}.{os.getpid()}')
        try: tmp.write_text(f'{sha} {time.time()}\n'); os.replace(tmp, path)
        except OSError: pass

    def _fetch(self) -> str:
        for i in range(FETCH_RETRIES):
            p = git(self.top, 'fetch', '--quiet', 'origin', f'+refs/heads/{self.branch}:{self.tracking}', check=False)
            if p.returncode == 0: break
            err = p.stderr.decode(errors='replace')
            if 'lock' in err and i < FETCH_RETRIES - 1:
                time.sleep(1 + i); continue
            raise ValueError('git fetch failed: ' + err[:1200])
        self._stamp(LAST_FETCH_FILE)
        sha = self.remote_sha()
        self._learned(sha)
        return sha

    def _stamp(self, name):
        try: (self.cache_dir() / name).write_text(str(time.time()) + '\n')
        except OSError: pass

    def fetched_age(self) -> float:
        """Seconds since this machine last fetched or pushed the branch (any process); inf when never."""
        try: return max(0.0, time.time() - float((self.cache_dir() / LAST_FETCH_FILE).read_text().strip()))
        except (OSError, ValueError): return float('inf')

    def remote_sha(self) -> str:
        p = git(self.top, 'rev-parse', '--verify', '-q', self.tracking, check=False)
        return p.stdout.decode().strip() if p.returncode == 0 else ''

    def subtree(self, sha: str, rel: str) -> str:
        """The tree id of `rel` (a directory below the board) at commit `sha`; '' when it is absent there.

        watch compares a thread's directory (`events/<project>/<thread>`) between commits: equal ids = no event of the
        thread was added or changed, so the whole board need not be read again (a full read of a board of ~5000 events
        took tens of CPU seconds, measured, and every post anywhere on the board moves the branch)."""
        p = git(self.top, 'rev-parse', '--verify', '-q', f'{sha}:{self.prefix}{rel}', check=False)
        return p.stdout.decode().strip() if p.returncode == 0 else ''

    def ls_remote(self) -> str:
        """The branch's commit on the remote, read without transfer (watch: one round trip, no fetch when unchanged).

        The watches of one machine ask together: an answer (or a fetch, or a push) any of them got since this one last
        asked serves this one too, and while one is asking the others keep the last answer. What the asking watch
        learns reaches the others through notified() within two seconds, so nobody hears of a post later than when each
        asked alone. Measured: eleven watches, each asking every 30 s. A failed question raises in the watch that put
        it; the next one to ask finds no young answer and puts it again, so a dead line is noticed by every watch."""
        now, gap = time.time(), time.time() - self._asked
        self._asked = now
        young = min(SHARE_MAX_S, 0.8 * gap)    # a watch with a short interval (tests) reuses only for a fraction of it
        head, age = self._head()
        with self._lock(ASK_LOCK, 0.0 if head and age < SHARE_STALE_S else 60.0) as held:
            head, age = self._head()
            if head and (age < young or (not held and fcntl and age < SHARE_STALE_S)): return self._heard(head)
            out = git(self.top, 'ls-remote', '--heads', 'origin', self.branch).stdout.decode().split()
            sha = out[0] if out else ''
            self._learned(sha)
        return self._heard(sha)

    def _heard(self, sha: str) -> str:
        if sha: self._news.add(sha)
        return sha

    # ---------------------------------------------------------------- read

    def tree(self, sha: str) -> dict:
        """{path below the board: blob} for board.json and every events/**/*.json at commit `sha`."""
        pre = self.prefix
        out = git(self.top, 'ls-tree', '-r', '-z', '--full-tree', sha, '--', pre + 'events', pre + 'board.json').stdout.decode()
        rows = {}
        for rec in out.split('\0'):
            if not rec: continue
            meta, path = rec.split('\t', 1)
            mode, typ, blob = meta.split()
            if typ != 'blob' or not path.startswith(pre): continue
            rel = path[len(pre):]
            if rel == 'board.json' or (rel.startswith('events/') and rel.endswith('.json')): rows[rel] = blob
        return rows

    def order(self, sha: str):
        log = git(self.top, 'log', '--reverse', '--diff-filter=A', '--name-only', '--format=COMMIT|%H|%cI|%an',
                  sha, '--', self.prefix + 'events').stdout.decode(errors='replace')
        return parse_log(log, self.prefix)

    def blob(self, sha: str, rel: str, blob: str) -> bytes:
        """The blob's content as the checkout's filters produce it (git-crypt: decrypted), cached by blob id."""
        c = self.cache_dir() / 'blobs' / blob
        try: return c.read_bytes()
        except OSError: pass
        data = git(self.top, 'cat-file', '--filters', f'{sha}:{self.prefix}{rel}').stdout
        if data.startswith(bc.GITCRYPT_MAGIC): raise ValueError('board is encrypted and locked (unlock the repository first)')
        # Readers can miss the same blob concurrently, even within one process.
        tmp = tempfile.NamedTemporaryFile(dir=c.parent, prefix=blob + '.', suffix='.tmp', delete=False)
        try:
            with tmp:
                tmp.write(data)
            os.replace(tmp.name, c)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return data

    def materialize(self, sha: str, dest: Path, tick=lambda: None) -> Path:
        """Write the board at commit `sha` as plain files into `dest` (board.json, events/, .order, .base). `tick` is
        called between the git calls and once per BUILD_BEAT events."""
        rows = self.tree(sha)
        dest.mkdir(parents=True, exist_ok=True)
        if 'board.json' in rows: (dest / 'board.json').write_bytes(self.blob(sha, 'board.json', rows['board.json']))
        lines, seen = [], set()
        tick()
        for rel, c10, date, author in self.order(sha):
            # a path the log added but the tree lacks is listed too: board-view reports it as damaged history
            seen.add(rel); lines.append(f'{c10}|{date}|{author}|{rel}')
        for rel in sorted(rows):
            if rel.startswith('events/') and rel not in seen: lines.append(f'|||{rel}')
        blobs = self.cache_dir() / 'blobs'          # once: cache_dir() also creates and chmods the directories
        for i, (rel, blob) in enumerate(rows.items()):
            if i % BUILD_BEAT == 0: tick()
            if not rel.startswith('events/'): continue
            p = dest / rel; p.parent.mkdir(parents=True, exist_ok=True)
            cached = blobs / blob
            if not os.access(cached, os.R_OK): self.blob(sha, rel, blob)   # decrypt into the cache when absent or unreadable (blob() replaces it); a readable cached blob is not read (the link needs no content)
            try: os.link(cached, p)                              # no copy: the blob cache already holds the plaintext
            except OSError: p.write_bytes(self.blob(sha, rel, blob))
        (dest / ORDER_FILE).write_text('\n'.join(lines) + ('\n' if lines else ''))
        (dest / BASE_FILE).write_text(sha + '\n')
        return dest

    def materialized(self, sha: str) -> Path:
        """The board at commit `sha` as a persistent read-only directory under the cache, built once per machine
        from hard links to the blob cache and shared by every process: a commit's tree never changes, so the directory
        is immutable once its `.base` exists. One process builds at a time (`<cache>/tree/.build.lock`); a process
        that arrives while the commit is being built waits and reuses it instead of building it again (measured: a
        build of ~5,700 events is about 4 CPU seconds, mostly the links, and three at once took about 8 each). The wait
        ends when the builder shows no sign of life for BUILD_WAIT_ENV seconds (default GIT_TIMEOUT); the process then
        builds alone, and leaves its own build as soon as another process has put the tree in place.
        Built into a private temporary name and renamed into place. A process holding the lock first removes the
        leftovers of builds whose process is gone; after every build, older commits are pruned after TREE_TTL_S,
        keeping TREE_KEEP."""
        tree = self.cache_dir() / TREE_DIR; final = tree / sha; board = final / 'board'   # `board/` like a checkout's board dir
        if (board / BASE_FILE).is_file(): return board
        tree.mkdir(parents=True, exist_ok=True)
        done = (board / BASE_FILE).is_file
        with _build_lock(tree, done) as held:
            if done(): return board                              # built by the process this one waited for
            if held: _remove_leftovers(tree)
            tmp = tree / f'.tmp-{os.getpid()}-{sha}'
            if tmp.exists(): shutil.rmtree(tmp, ignore_errors=True)
            def beat():
                if held:
                    try: os.utime(tree / BUILD_LOCK)             # the sign of life the waiting readers look at
                    except OSError: pass
            def tick():
                if done(): raise _Built
                beat()
            beat()
            try: self.materialize(sha, tmp / 'board', tick)
            except _Built:
                shutil.rmtree(tmp, ignore_errors=True); return board
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True); raise   # a kill cannot be caught: those leftovers go in _remove_leftovers
            try: os.rename(tmp, final)
            except OSError:
                shutil.rmtree(tmp, ignore_errors=True)        # a process that did not wait (no lock, or its wait ran out) won the race; its copy is identical
            try:
                dirs = sorted((d for d in tree.iterdir() if d.is_dir() and not d.name.startswith('.tmp-')), key=lambda d: d.stat().st_mtime, reverse=True)
                for d in dirs[TREE_KEEP:]:
                    if d != final and time.time() - d.stat().st_mtime > TREE_TTL_S: shutil.rmtree(d, ignore_errors=True)
            except OSError: pass
        return board

    def pack_rows(self, sha: str):
        """board_pack's rows of the board at commit `sha`, built when they are not there yet; None = read the files."""
        try:
            pack = bp.Pack(self.cache_dir())
            return pack.load(sha) if pack.ensure(self, sha) else None
        except (OSError, ValueError, subprocess.SubprocessError): return None

    def board_at(self, sha: str) -> Path:
        """The board at commit `sha` as a directory that board-view reads (board.json, .base, and the events through the
        pack; there are no event files in it). `materialized(sha)` when this machine cannot keep a pack."""
        try: packed = bp.Pack(self.cache_dir()).ensure(self, sha)
        except (OSError, ValueError, subprocess.SubprocessError): packed = False
        if not packed: return self.materialized(sha)
        at = self.cache_dir() / AT_DIR; board = at / sha / 'board'
        if (board / BASE_FILE).is_file(): return board
        at.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix='.tmp-', dir=at)); (tmp / 'board').mkdir()
        config = git(self.top, 'ls-tree', '--full-tree', sha, '--', self.prefix + 'board.json').stdout.decode().split()
        if len(config) > 2: (tmp / 'board' / 'board.json').write_bytes(self.blob(sha, 'board.json', config[2]))
        (tmp / 'board' / PACK_FILE).write_text(json.dumps({'cache': str(self.cache_dir()), 'source': str(self.root.resolve())}))
        (tmp / 'board' / BASE_FILE).write_text(sha + '\n')
        try: os.rename(tmp, at / sha)
        except OSError: shutil.rmtree(tmp, ignore_errors=True)       # another process put the same directory in place
        try:
            dirs = sorted(at.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True)
            for x in dirs[AT_KEEP:]:
                if time.time() - x.stat().st_mtime > TREE_TTL_S: shutil.rmtree(x, ignore_errors=True)
        except OSError: pass
        self._remove_an_old_tree()
        return board

    def _remove_an_old_tree(self) -> None:
        """Remove one directory of event files that is a day old. The version before the pack built one per commit and only
        the next build removed them; with a pack there is no next build. One at a time: a directory holds every event of
        the board, and the caller is waiting."""
        tree = self.cache_dir() / TREE_DIR
        try:
            for d in tree.iterdir():
                if d.is_dir() and not d.name.startswith('.tmp-') and time.time() - d.stat().st_mtime > TREE_UNUSED_S:
                    gone = tree / f'.tmp-{os.getpid()}-{d.name}'       # a name no reader looks at, and one _remove_leftovers knows
                    os.rename(d, gone); shutil.rmtree(gone, ignore_errors=True); return
        except OSError: pass

    # ---------------------------------------------------------------- write

    def write_blob(self, rel: str, text: bytes) -> str:
        """Store the event as a blob through the path's clean filter (git-crypt encrypts); returns the blob id."""
        return git(self.top, 'hash-object', '-w', '--path', self.prefix + rel, '--stdin', input=text).stdout.decode().strip()

    def blob_bytes(self, blob: str) -> bytes:
        return git(self.top, 'cat-file', 'blob', blob).stdout

    def commit(self, base: str, rel: str, blob: str, message: str = 'Add event') -> str:
        """A commit on top of `base` whose tree is base's tree plus the event; built in a temporary index."""
        fd, idx = tempfile.mkstemp(prefix='board-index-'); os.close(fd); os.unlink(idx)
        env = {'GIT_INDEX_FILE': idx}
        try:
            git(self.top, 'read-tree', base, env=env)
            git(self.top, 'update-index', '--add', '--cacheinfo', f'100644,{blob},{self.prefix + rel}', env=env)
            tree = git(self.top, 'write-tree', env=env).stdout.decode().strip()
            return git(self.top, 'commit-tree', tree, '-p', base, '-m', message).stdout.decode().strip()
        finally:
            try: os.unlink(idx)
            except OSError: pass

    def push(self, sha: str, *, rejections: list[str] | None = None) -> bool:
        """Push the commit to the branch; False when the remote moved (the caller fetches and revalidates)."""
        p = git(self.top, 'push', '--quiet', 'origin', f'{sha}:refs/heads/{self.branch}', check=False)
        if p.returncode:
            err = p.stderr.decode(errors='replace')
            if 'rejected' in err or 'fetch first' in err or 'non-fast-forward' in err:
                if rejections is not None:
                    rejections.append(err)
                return False
            raise ValueError('git push failed: ' + err[:1200])
        git(self.top, 'update-ref', self.tracking, sha, check=False)
        self._stamp(LAST_FETCH_FILE)
        self._learned(sha)
        return True

    def notify_local(self, sha: str) -> None:
        """Leave the pushed commit where this machine's watches look (every two seconds)."""
        try: (self.cache_dir() / NOTIFY_FILE).write_text(sha + '\n')
        except OSError: pass

    def notify(self, sha: str) -> None:
        """notify_local here, and on each host named in AGENT_BOARD_NOTIFY_HOSTS (ssh, background, fail-silent): the
        host runs this file's `--touch-notify` for the same board path under its own home, so its watches wake in
        seconds instead of at their next remote check. Paths must sit under the home directory on both machines."""
        self.notify_local(sha)
        hosts = [h.strip() for h in (os.environ.get(NOTIFY_HOSTS_ENV) or '').split(',') if h.strip()]
        if not hosts: return
        home = Path.home().resolve()
        def portable(p):   # the same path under the other machine's home when it is under ours, else as it is
            p = Path(p).resolve()
            try: return '~/' + p.relative_to(home).as_posix()
            except ValueError: return p.as_posix()
        engine, root = portable(__file__), portable(self.root)
        ssh = os.environ.get(NOTIFY_SSH_ENV) or 'ssh'
        for h in hosts:
            try:
                subprocess.Popen([ssh, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3', h,
                                  f'/usr/bin/python3 {engine} --touch-notify {root} {sha}'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError: pass

    def notified(self) -> str:
        """What this machine knows of the branch without asking the remote: the last push announced here and the last
        head any process learned. A watch looks every two seconds; a change means there may be something to read."""
        try: note = (self.cache_dir() / NOTIFY_FILE).read_text().strip()
        except OSError: note = ''
        head = self._head()[0]
        for c in (note, head):
            if re.fullmatch(r'[0-9a-f]{40,64}', c): self._news.add(c)
        return f'{note} {head}'.strip()

    def fast_forward(self, new: str, audience: str) -> bool:
        """Owner board that is a whole repository: move the checkout to `new` when HEAD is its ancestor and the tracked
        files are clean, under a lock (the check and the merge are one step; a parallel session's edits in between
        cannot be caught otherwise). Never for a board inside a shared project. A fast-forward that goes through
        clears the record of the first failure (FF_FIRST_FILE); one that fails or times out leaves a line."""
        ok = self._fast_forward(new, audience)
        if ok:
            try: (self.cache_dir() / FF_FIRST_FILE).unlink()
            except OSError: pass
        return ok

    def _fast_forward(self, new: str, audience: str) -> bool:
        if self.sub or audience != 'owner': return False
        try:
            with open(self.common / 'board-ff.lock', 'w') as fh:
                if fcntl:
                    try: fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError: return False
                head = git(self.top, 'rev-parse', '--verify', '-q', 'HEAD', check=False).stdout.decode().strip()
                branch = git(self.top, 'symbolic-ref', '--short', '-q', 'HEAD', check=False).stdout.decode().strip()
                if not head or branch != self.branch: return False
                if git(self.top, 'merge-base', '--is-ancestor', head, new, check=False).returncode: return False
                if git(self.top, 'status', '--porcelain', '--untracked-files=no', check=False).stdout.strip():
                    head = self._complete_interrupted(head, new)   # an earlier fast-forward stopped before moving HEAD
                    if not head or git(self.top, 'status', '--porcelain', '--untracked-files=no', check=False).stdout.strip():
                        return False
                    if head == new: return True
                p = git(self.top, 'merge', '--ff-only', '--quiet', new, check=False)
                if p.returncode == 0: return True
                self._note_failure(new, p)
                return self._complete_interrupted(head, new) == new
        except subprocess.TimeoutExpired as exc:
            # the git was stopped with a signal first (run_stop_first), so no lock is left; say so in the log
            self._note_line(new, f'timeout after {exc.timeout}s: git ' + ' '.join(str(x) for x in list(exc.cmd)[-3:]))
            return False
        except (OSError, subprocess.SubprocessError, ValueError):
            return False

    def _complete_interrupted(self, head: str, new: str) -> str:
        """Finish a fast-forward that wrote the index and the tracked files but stopped before moving HEAD; the commit
        HEAD now points to, or '' when the checkout is in any other state (nothing is changed then).

        That state is: no unstaged change (the tracked files equal the index) and the index's tree is the tree of a
        commit between HEAD and `new`. HEAD moves to that commit with an old-value guard, so the index and the files
        stay as they are. Anything else (someone's staged or unstaged work) is left alone."""
        if git(self.top, 'diff', '--quiet', check=False).returncode: return ''
        idx = git(self.top, 'write-tree', check=False)
        log = git(self.top, 'log', '--format=%H %T', f'{head}..{new}', check=False)
        if idx.returncode or log.returncode: return ''
        tree = idx.stdout.decode().strip()
        target = next((row.split()[0] for row in log.stdout.decode().splitlines() if row.split()[1:] == [tree]), '')
        if not target: return ''
        p = git(self.top, 'update-ref', '-m', f'merge {target}: Fast-forward (completing an interrupted fast-forward)',
                'HEAD', target, head, check=False)
        if p.returncode:
            self._note_failure(target, p)
            return ''
        return target

    def _note_failure(self, sha: str, p) -> None:
        """Keep the last failed fast-forwards' git messages on this machine (the board only needs True / False, but a
        checkout that stops moving must be explainable afterwards: measured, the message was discarded and lost)."""
        self._note_line(sha, f"rc={p.returncode} " + ' '.join(p.stderr.decode(errors='replace').split())[:400])

    def _note_line(self, sha: str, text: str) -> None:
        """One line into the rolling log (the last FF_LOG_KEEP failures) and, when no failure is on record since the last
        fast-forward that went through, the same line into FF_FIRST_FILE. Why the second file (measured): a checkout
        that stays stuck fails on every post, the rolling log turned over within the hour, and the line that said why
        the stall began was gone when someone finally looked."""
        try:
            log = self.cache_dir() / FF_LOG_FILE
            old = log.read_text(encoding='utf-8').splitlines()[-(FF_LOG_KEEP - 1):] if log.is_file() else []
            line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {sha[:12]} {text}"
            old.append(line)
            log.write_text('\n'.join(old) + '\n', encoding='utf-8')
            first = self.cache_dir() / FF_FIRST_FILE
            if not first.is_file(): first.write_text(line + '\n', encoding='utf-8')
        except OSError:
            pass


class Tracked:
    """The board at the branch's tracking ref (refs/remotes/origin/<branch>), read without the checkout: for tools that
    are not board.py (hooks, watchers, dashboards). The tracking ref moves with every push from this machine and every
    fetch; the checkout moves only by fast-forward, which can stall (measured: a stalled checkout hid a reviewer's claim
    for hours and a Stop hook kept bouncing on it, while the tracking ref already held the claim). Blobs are read
    through the transport's cache (decrypted once per blob id), so a thread costs one `ls-tree` and a few file reads."""

    def __init__(self, root):
        self.repo = Repo(root)
        self.sha = self.repo.remote_sha()
        if not self.sha: raise ValueError('no tracking ref (fetch or post once)')

    def tree(self, rel: str = 'events') -> dict:
        """{path below the board: blob id} of the *.json below `rel` (`events`, `events/<project>`,
        `events/<project>/<thread>`) at the tracking ref."""
        pre = self.repo.prefix
        out = git(self.repo.top, 'ls-tree', '-r', '-z', '--full-tree', self.sha, '--', pre + rel.strip('/')).stdout.decode()
        rows = {}
        for rec in out.split('\0'):
            if not rec: continue
            meta, path = rec.split('\t', 1)
            if meta.split()[1] == 'blob' and path.startswith(pre) and path.endswith('.json'): rows[path[len(pre):]] = meta.split()[2]
        return rows

    def event(self, rel: str, blob: str):
        """The event at `rel` (a path `tree` returned) as a dict; None when it is unreadable or not an object."""
        try: e = json.loads(self.repo.blob(self.sha, rel, blob).decode('utf-8'))
        except (ValueError, UnicodeDecodeError, OSError, subprocess.SubprocessError): return None
        return e if isinstance(e, dict) else None

    def events(self, rel: str = 'events') -> list:
        """[(path below the board, event)] below `rel`, by path; unreadable files are skipped."""
        out, tree = [], self.tree(rel)
        rows = self.repo.pack_rows(self.sha) if len(tree) >= PACK_FROM else None
        if rows is not None:
            return sorted(((path, data) for path, _, blob, _, _, data in rows if data is not None and tree.get(path) == blob),
                          key=lambda x: x[0])
        for path, blob in sorted(tree.items()):
            e = self.event(path, blob)
            if e is not None: out.append((path, e))
        return out


def _at(root):
    return json.loads((Path(root) / PACK_FILE).read_text()), (Path(root) / BASE_FILE).read_text().strip()


def rows_at(root):
    """The rows of a directory that `board_at` made: from the pack it points to, else (the pack was removed or damaged
    meanwhile) built again from the checkout it names. None when that fails too: read `files_at(root)`."""
    at, sha = _at(root)
    rows = bp.Pack(Path(at['cache'])).load(sha)
    return rows if rows is not None else Repo(at['source']).pack_rows(sha)


def files_at(root) -> Path:
    """The directory with the event files of the commit that a `board_at` directory stands for."""
    at, sha = _at(root)
    return Repo(at['source']).materialized(sha)


def events_at(root) -> list:
    """[(path below the board, event)] of a directory that `board_at` made, by path: what a tool that walks `events/` of a
    snapshot itself would read from the files, and None for a file that is not a JSON object. Such a tool finds no
    `events/` there; it must read the events here, not take the board for empty."""
    rows = rows_at(root)
    if rows is not None: return sorted(((path, data) for path, _, blob, _, _, data in rows if blob is not None), key=lambda x: x[0])
    files, out = files_at(root), []
    for p in sorted((files / 'events').rglob('*.json')):
        try: data = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError): data = None
        out.append((p.relative_to(files).as_posix(), data if isinstance(data, dict) else None))
    return out


def tracked(root):
    """`Tracked(root)`, or None when the board cannot be read at its tracking ref (not a board's repository, no origin,
    no tracking ref yet, git failed): the caller then reads its working tree as before."""
    try: return Tracked(root)
    except (ValueError, OSError, subprocess.SubprocessError): return None


def _selftest() -> int:
    import json, sys

    def _check(cond, label):   # a named check prints its label when it holds (board_transport_ff.mutants.json reads it)
        assert cond, label
        print('  ok: ' + label)
    with tempfile.TemporaryDirectory(prefix='board-transport-') as td:
        base = Path(td); remote = base / 'remote.git'; root = base / 'source'; ws = base / 'cache'
        os.environ['AGENT_BOARD_CACHE_DIR'] = str(ws)
        subprocess.run(['git', 'init', '--bare', '-q', str(remote)], check=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(root)], check=True)
        for k, v in [('user.name', 'Fixture'), ('user.email', 'fixture@example.invalid')]: git(root, 'config', k, v)
        (root / 'board.json').write_text(json.dumps({'board_format': 1, 'audience': 'owner', 'encryption': 'none'}))
        git(root, 'add', 'board.json'); git(root, 'commit', '-q', '-m', 'Initialize')
        git(root, 'remote', 'add', 'origin', str(remote)); git(root, 'push', '-q', '-u', 'origin', 'main')
        r = Repo(root)
        assert r.sub == '' and r.prefix == '' and r.branch == 'main'
        sha0 = r.fetch(); assert sha0 == git(root, 'rev-parse', 'HEAD').stdout.decode().strip()
        assert r.ls_remote() == sha0
        # write two events through the object store only; the working tree and index stay untouched
        ev = lambda i: json.dumps({'event_id': f'e{i}', 'i': i}).encode()
        rel1 = 'events/p/t/20260101T000000Z--e1.json'; rel2 = 'events/p/t/20260101T000001Z--e2.json'
        b1 = r.write_blob(rel1, ev(1)); c1 = r.commit(sha0, rel1, b1); assert r.push(c1)
        assert git(root, 'status', '--porcelain').stdout == b''                       # nothing staged, nothing in the tree
        assert r.remote_sha() == c1 and r.ls_remote() == c1
        b2 = r.write_blob(rel2, ev(2)); c2 = r.commit(c1, rel2, b2); assert r.push(c2)
        stale = r.commit(c1, 'events/p/t/20260101T000002Z--e3.json', r.write_blob('x', ev(3)))
        assert not r.push(stale)                                                       # the remote moved: rejected, not raised
        rows = r.tree(c2); assert set(rows) == {'board.json', rel1, rel2}, rows
        assert [x[0] for x in r.order(c2)] == [rel1, rel2]
        d = r.materialize(c2, base / 'm')
        assert json.loads((d / rel2).read_text())['i'] == 2 and (d / BASE_FILE).read_text().strip() == c2
        lines = (d / ORDER_FILE).read_text().splitlines(); assert [l.split('|')[3] for l in lines] == [rel1, rel2], lines
        assert (ws / hashlib.sha1((r.remote + '\n').encode()).hexdigest()[:16] / 'blobs' / b1).is_file()  # cached once
        # fast-forward: HEAD is an ancestor and the tree is clean → the checkout moves; dirty tracked file → it stays
        assert r.fast_forward(c2, 'owner') and git(root, 'rev-parse', 'HEAD').stdout.decode().strip() == c2
        assert (root / rel2).is_file()
        b3 = r.write_blob('events/p/t/20260101T000003Z--e4.json', ev(4)); c3 = r.commit(c2, 'events/p/t/20260101T000003Z--e4.json', b3); assert r.push(c3)
        (root / 'board.json').write_text('{}')
        assert not r.fast_forward(c3, 'owner') and git(root, 'rev-parse', 'HEAD').stdout.decode().strip() == c2
        git(root, 'checkout', '-q', '--', 'board.json')
        assert not r.fast_forward(c3, 'collaborators')                                  # never for a collaborators board
        # an interrupted fast-forward (measured): another process holds HEAD's ref lock, so the merge writes the index
        # and the tracked files and dies before moving HEAD; the next fast-forward finishes it instead of refusing
        head_of = lambda: git(root, 'rev-parse', 'HEAD').stdout.decode().strip()
        dirty = lambda: git(root, 'status', '--porcelain', '--untracked-files=no').stdout.strip()
        ref_lock = root / '.git' / 'refs' / 'heads' / 'main.lock'
        ref_lock.write_text('')
        assert not r.fast_forward(c3, 'owner') and head_of() == c2 and dirty()          # staged = c3's event, HEAD stayed
        ff_log = r.cache_dir() / FF_LOG_FILE
        _check(ff_log.is_file() and 'main.lock' in ff_log.read_text(), 'ff-log: git message kept')
        # the first failure of a streak stays readable after later failures have been added to the rolling log, and
        # a fast-forward that goes through clears it
        ff_first = r.cache_dir() / FF_FIRST_FILE
        first_line = ff_first.read_text() if ff_first.is_file() else ''
        r._note_line(c3, 'rc=1 a later failure of the same streak')                              # another failure in a row
        _check(first_line.strip() and 'main.lock' in first_line and ff_first.read_text() == first_line
               and ff_log.read_text().splitlines()[-1].endswith('a later failure of the same streak'),
               'ff-first: first failure of a streak kept')
        ref_lock.unlink()
        _check(r.fast_forward(c3, 'owner') and head_of() == c3 and not dirty(), 'interrupted-ff: next fast-forward completes')
        _check(not ff_first.exists(), 'ff-first: cleared by a fast-forward that went through')
        # a git that runs out of time is told to stop before it is killed (a killed git leaves its index.lock behind)
        marker = base / 'term-marker'
        try:
            run_stop_first([sys.executable, '-c', 'import pathlib, signal, sys, time\n'
                            'signal.signal(signal.SIGTERM, lambda *a: (pathlib.Path(sys.argv[1]).write_text("term"), sys.exit(0)))\n'
                            'time.sleep(60)\n', str(marker)], timeout=1)
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
        _check(timed_out and marker.is_file(), 'git-timeout: stop signal first')
        # someone's work is never folded into HEAD: an unstaged change on top of the interrupted state, or a staged
        # change that is no commit's tree, keeps the checkout where it is
        rel5 = 'events/p/t/20260101T000004Z--e5.json'; c4 = r.commit(c3, rel5, r.write_blob(rel5, ev(5))); assert r.push(c4)
        ref_lock.write_text(''); assert not r.fast_forward(c4, 'owner'); ref_lock.unlink()
        assert head_of() == c3 and dirty()
        (root / 'board.json').write_text('{}')
        _check(not r.fast_forward(c4, 'owner') and head_of() == c3 and (root / 'board.json').read_text() == '{}',
               'interrupted-ff: unstaged work kept')
        git(root, 'checkout', '-q', '--', 'board.json')
        assert r.fast_forward(c4, 'owner') and head_of() == c4 and not dirty()
        (root / 'board.json').write_text('{"x": 1}'); git(root, 'add', 'board.json')
        _check(not r.fast_forward(c4, 'owner') and head_of() == c4, 'interrupted-ff: staged work kept')
        assert git(root, 'diff', '--cached', '--name-only').stdout.decode().split() == ['board.json']
        git(root, 'reset', '-q', '--', 'board.json'); git(root, 'checkout', '-q', '--', 'board.json')
        # reading the board at the tracking ref: an event pushed but not fast-forwarded is read, the checkout is untouched
        rel6 = 'events/p/t/20260101T000005Z--e6.json'; c5 = r.commit(c4, rel6, r.write_blob(rel6, ev(6))); assert r.push(c5)
        tb = tracked(root)
        got = dict(tb.events('events/p/t')) if tb else {}
        _check(tb is not None and tb.sha == c5 and got.get(rel6, {}).get('i') == 6 and rel1 in got
               and head_of() == c4 and not (root / rel6).exists(), 'tracked: reads events the checkout has not reached')
        _check(set(tb.tree('events/p')) == set(got) and tb.tree('events/q') == {} and tracked(base / 'not-a-repo') is None,
               'tracked: tree by prefix, None outside a repository')
        r.notify(c3); assert r.notified().split()[0] == c3                                   # the push note, then the last known head
        assert r.fetched_age() < 60                                                          # push stamped the machine
        # persistent materialisation: built once, hard-linked, reused by path; a second commit gets its own directory
        d1 = r.materialized(c3); assert (d1 / BASE_FILE).read_text().strip() == c3 and d1 == r.materialized(c3)
        f = next((d1 / 'events').rglob('*.json')); assert f.stat().st_nlink >= 2, f                # a link, not a copy
        assert d1.name == 'board' and d1.parent.parent.name == TREE_DIR and r.materialized(c2) != d1
        # remote notify: the ssh stub records what it was asked to run
        stub = base / 'ssh'; stub.write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$STUB_SSH_OUT"\n'); stub.chmod(0o755)
        os.environ['STUB_SSH_OUT'] = str(base / 'ssh.out'); os.environ[NOTIFY_SSH_ENV] = str(stub); os.environ[NOTIFY_HOSTS_ENV] = 'host-a'
        saved_home = os.environ.get('HOME'); os.environ['HOME'] = str(base)      # the fixture's root is then "under home" → ~/source
        try:
            r.notify(c3)
            for _ in range(40):                                                       # the stub runs in the background
                if (base / 'ssh.out').is_file() and (base / 'ssh.out').read_text().count('\n') >= 6: break
                time.sleep(0.1)
            time.sleep(0.2)
        finally:
            os.environ['HOME'] = saved_home
        got = (base / 'ssh.out').read_text().splitlines()
        assert got[0] == '-o' and got[4] == 'host-a' and got[5].startswith('/usr/bin/python3 ') and got[5].endswith(f'--touch-notify ~/source {c3}'), got
        os.environ.pop(NOTIFY_HOSTS_ENV); os.environ.pop(NOTIFY_SSH_ENV)
        # --touch-notify = the remote end of that call
        subprocess.run([sys.executable, __file__, '--touch-notify', str(root), 'cafe0000'], check=True, env=dict(os.environ))
        assert r.notified().split()[0] == 'cafe0000'
        # a board that is a subdirectory of a project: prefix in paths, project checkout never fast-forwarded
        proj = base / 'proj'; subprocess.run(['git', 'init', '-q', '-b', 'main', str(proj)], check=True)
        for k, v in [('user.name', 'Fixture'), ('user.email', 'fixture@example.invalid')]: git(proj, 'config', k, v)
        (proj / 'board').mkdir(); (proj / 'board' / 'board.json').write_text(json.dumps({'board_format': 1, 'audience': 'collaborators', 'encryption': 'none', 'sources': ['proj']}))
        (proj / 'paper.tex').write_text('x'); git(proj, 'add', '.'); git(proj, 'commit', '-q', '-m', 'Initialize')
        remote2 = base / 'proj.git'; subprocess.run(['git', 'init', '--bare', '-q', str(remote2)], check=True)
        git(proj, 'remote', 'add', 'origin', str(remote2)); git(proj, 'push', '-q', '-u', 'origin', 'main')
        rp = Repo(proj / 'board'); assert rp.sub == 'board' and rp.prefix == 'board/'
        s0 = rp.fetch(); bp = rp.write_blob(rel1, ev(1)); cp = rp.commit(s0, rel1, bp); assert rp.push(cp)
        assert set(rp.tree(cp)) == {'board.json', rel1}
        assert git(proj, 'rev-parse', 'HEAD').stdout.decode().strip() == s0 and not (proj / 'board' / rel1).exists()
        assert not rp.fast_forward(cp, 'collaborators')
        assert parse_log('COMMIT|abc|d|a\nboard/events/p/t/x.json\nboard/other.json\n', 'board/') == [('events/p/t/x.json', 'abc', 'd', 'a')]
        assert transport() in ('fetch', 'clone')
    print('board_transport selftest: ok')
    return 0


if __name__ == '__main__':
    import sys
    if '--selftest' in sys.argv: sys.exit(_selftest())
    if len(sys.argv) == 4 and sys.argv[1] == '--touch-notify':
        Repo(os.path.expanduser(sys.argv[2])).notify_local(sys.argv[3]); sys.exit(0)
    sys.exit(0)
