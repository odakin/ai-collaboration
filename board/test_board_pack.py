#!/usr/bin/env python3
"""The pack of parsed and checked events (board_pack.py): what a reader gets through it is what the event files give, after
every kind of commit, with files that differ from the commit, when the pack is damaged, and with processes in parallel."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import board
import board_pack as bp
import board_transport as bt
import test_board      # not `from … import Transport`: a test class imported by name would run here a second time
from test_board import chain, event

view = board.view


def plain(rows, root):
    """(path, committed, commit meta, why, warnings, event) of a reader's rows, comparable between directories."""
    return [(p.relative_to(root).as_posix(), committed, meta, why, warnings, copy.deepcopy(data))
            for p, committed, meta, why, warnings, data in rows]


def outcome(root):
    """What the callers of load_events see: the events with their marks, and the rejected records."""
    events, invalid = view.load_events(root)
    return ([({k: v for k, v in e.items() if not k.startswith('_')}, e['_path'].relative_to(root).as_posix(),
              e['_committed'], e['_commit'], e['_warnings']) for e in events],
            [(i.path.relative_to(root).as_posix(), i.why, sorted(i.keys), sorted(i.event_ids), i.unscoped) for i in invalid])


@unittest.skipIf(bt.fcntl is None, 'no fcntl: no pack is kept')
class Pack(unittest.TestCase):
    def setUp(self):
        test_board.Transport.setUp(self)
        self.repo = bt.Repo(self.root); self.n = 100      # ids of its own, not those of chain()

    def tearDown(self): test_board.Transport.tearDown(self)

    def commit(self, files, message='x', push=True):
        """Commit {path: text, or None to remove} in the checkout; returns the commit."""
        for rel, text in files.items():
            p = self.root / rel
            if text is None: board.run(self.root, 'rm', '-q', '--', rel); continue
            p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)
            board.run(self.root, 'add', '--', rel)
        board.run(self.root, 'commit', '-q', '--allow-empty', '-m', message)
        if push: board.run(self.root, 'push', '-q', 'origin', 'main')
        return board.run(self.root, 'rev-parse', 'HEAD').stdout.decode().strip()

    def event(self, thread='2026-09-06-example', **changes):
        """(path, text) of a valid event of its own thread position."""
        self.n += 1
        e = dict(event('note', self.n, thread=thread), **changes)
        if e['schema_version'] == 1: del e['request_id']; e.update(kind='update')
        stamp = view.compact(view.parse_ts(e['created_at']))
        return f"events/{e['project']['key']}/{thread}/{stamp}--{e['event_id']}.json", json.dumps(e, ensure_ascii=False)

    def add(self, *events, **kw): return self.commit(dict(events or [self.event()]), **kw)

    def files(self, sha):
        """The reference: every event file of the commit opened and checked."""
        d = self.repo.materialized(sha)
        return plain(view._from_files(d), d)

    def through_pack(self, sha):
        d = self.repo.board_at(sha)
        self.assertTrue((d / bt.PACK_FILE).is_file()); self.assertFalse((d / 'events').exists())
        return plain(view._from_pack(d), d)

    def same(self, sha, label=''):
        got = self.through_pack(sha); self.assertEqual(got, self.files(sha), label); return got

    def packs(self): return sorted(bp.Pack(self.repo.cache_dir()).dir.glob('*.pack'))

    def no_build(self): return mock.patch.object(bp.Pack, '_build', side_effect=AssertionError('built from the commit itself'))

    ODD_FILES = {
        'events/example/2026-09-06-example/20260906T000000Z--broken.json': '{"broken": ',
        'events/example/2026-09-06-example/20260906T000001Z--list.json': '[1, 2]',
        'events/example/2026-09-06-example/20260906T000002Z--schema.json': '{"event_id": "schema"}',
        'events/nowhere.json': '{}',
        'events/example/2026-09-06-example/notes.txt': 'not an event',
    }

    def test_what_the_pack_gives_equals_the_files(self):
        rel, text = self.event()
        elsewhere = rel.replace('2026-09-06-example', '2026-09-06-elsewhere')        # the wrong place, and a second copy of one id
        long = self.event(schema_version=1, summary='s' * 1200)                      # an early long summary: read with a warning
        r, c, sub = chain()
        for e in (r, c, sub): board.post(self.root, e)
        board.run(self.root, 'pull', '-q', '--ff-only')
        sha = self.commit({rel: text, elsewhere: text, long[0]: long[1], **self.ODD_FILES})
        rows = self.same(sha)
        whys = ' '.join(str(x[3]) for x in rows)
        for part in ('JSON parse error', 'top-level is not an object', 'schema: ', 'event path does not match'): self.assertIn(part, whys)
        self.assertEqual([x[4] != [] for x in rows if x[0] == long[0] and x[3] is None], [True])
        ours, theirs = self.repo.board_at(sha), self.repo.materialized(sha)
        self.assertEqual(outcome(ours), outcome(theirs))
        self.assertTrue(outcome(ours)[0]); self.assertTrue(outcome(ours)[1])

    def test_new_events_are_appended_to_the_pack(self):
        first = self.add(self.event(), self.event()); self.same(first)
        name, = self.packs(); size = name.stat().st_size
        with self.no_build():
            middle = self.add(); self.commit({'README.md': 'no event in this commit'}); last = self.add(self.event(), self.event(thread='2026-09-06-other'))
            got = self.same(last)
            self.assertEqual(self.packs(), [name]); self.assertGreater(name.stat().st_size, size)
            self.assertEqual(self.through_pack(middle), self.files(middle)); self.assertEqual(self.through_pack(first), self.files(first))
        shutil.rmtree(name.parent)
        self.assertEqual(self.through_pack(last), got)           # built again from the commit: the same rows in the same order

    def test_a_history_that_does_not_only_add_events_is_built_again(self):
        a, b = self.event(), self.event(); self.same(self.add(a, b))
        changed = json.loads(a[1]); changed['summary'] = 'another text'
        self.same(self.commit({a[0]: json.dumps(changed)}), 'changed')
        rows = self.same(self.commit({b[0]: None}), 'removed')
        self.assertEqual([x[3] for x in rows if x[0] == b[0]], ['JSON parse error (FileNotFoundError)'])
        self.same(self.commit({b[0]: b[1]}), 'added again')
        board.run(self.root, 'checkout', '-q', '-b', 'side'); self.add(push=False)
        board.run(self.root, 'checkout', '-q', 'main'); self.add(push=False)
        board.run(self.root, 'merge', '-q', '--no-edit', 'side'); board.run(self.root, 'push', '-q', 'origin', 'main')
        self.same(board.run(self.root, 'rev-parse', 'HEAD').stdout.decode().strip(), 'merge')
        with self.no_build(): self.same(self.add(), 'after the merge')
        self.same(self.commit({'events/example/2026-09-06-example/20260906T000003Z--日本.json': '{}'}), 'a name that git quotes')
        self.same(self.add(), 'after that name')

    def test_a_damaged_pack_is_thrown_away(self):
        sha = self.add(self.event(), self.event(), self.event()); want = self.same(sha)

        def cut(p): os.truncate(p, p.stat().st_size - 5)

        def flip(p):       # still JSON, another text: only the CRC tells
            data = p.read_bytes(); self.assertIn(b'Example note', data); p.write_bytes(data.replace(b'Example note', b'Exbmple note', 1))
        for label, harm in (('cut off', cut), ('changed', flip), ('gone', Path.unlink), ('empty', lambda p: p.write_bytes(b''))):
            with self.subTest(label):
                pack, = self.packs(); harm(pack)
                self.assertEqual(self.through_pack(sha), want)
                self.assertNotEqual(self.packs(), [pack])          # another file: the damaged one is not read by anyone again
        for label, harm in (('half a line', lambda b: b[:-6]), ('a digit changed', lambda b: b.replace(b' 3 ', b' 2 ', 1)), ('noise', lambda b: b'\0\xff\n')):
            with self.subTest(label):
                shutil.rmtree(self.packs()[0].parent); self.through_pack(sha); pack, = self.packs()
                idx = pack.with_suffix('.idx'); good = idx.read_bytes(); self.assertNotEqual(harm(good), good); idx.write_bytes(harm(good)); self.assertIsNone(bp.Pack(self.repo.cache_dir()).find(sha))
                self.assertEqual(self.through_pack(sha), want)

    def test_a_writer_that_was_stopped_leaves_nothing_a_reader_sees(self):
        first = self.add(); self.same(first); pack, = self.packs()
        with open(pack, 'ab') as f: f.write(b'["half a row')              # stopped after the pack, before the index
        self.assertEqual(self.through_pack(first), self.files(first))
        last = self.add()
        with self.no_build(): self.same(last)
        self.assertEqual(self.packs(), [pack])

    def test_another_version_of_the_checks_does_not_read_this_pack(self):
        sha = self.add(); self.same(sha)
        for name in bp.ENGINE_FILES: self.assertTrue((bp.HERE / name).is_file(), name)
        with tempfile.TemporaryDirectory() as td:
            for name in bp.ENGINE_FILES:
                p = Path(td) / name; p.parent.mkdir(exist_ok=True); shutil.copy(bp.HERE / name, p)
            keys = set()
            for name in (None, *bp.ENGINE_FILES):
                if name: (Path(td) / name).write_text((Path(td) / name).read_text() + '\n')
                with mock.patch.object(bp, 'HERE', Path(td)), mock.patch.object(bp, '_ENGINE', None): keys.add(bp.engine_key())
            self.assertEqual(len(keys), 1 + len(bp.ENGINE_FILES)); self.assertIn(bp.engine_key(), keys)
        with mock.patch.object(bp, '_ENGINE', 'another'): self.assertIsNone(bp.Pack(self.repo.cache_dir()).find(sha))

    def test_files_that_differ_from_the_commit_are_read_from_the_checkout(self):
        kept, changed, broken, removed, staged = (self.event() for _ in range(5))
        self.add(kept, changed, broken, removed, staged)
        other = dict(json.loads(changed[1]), summary='changed here'); (self.root / changed[0]).write_text(json.dumps(other))
        (self.root / broken[0]).write_text('{'); (self.root / removed[0]).unlink()
        (self.root / staged[0]).write_text(json.dumps(dict(json.loads(staged[1]), summary='staged'))); board.run(self.root, 'add', '--', staged[0])
        new = self.event(); p = self.root / new[0]; p.write_text(new[1])
        got = view._from_pack(self.root); self.assertIsNotNone(got)
        self.assertEqual(plain(got, self.root), plain(view._from_files(self.root), self.root))
        by = {rel: (committed, why, (data or {}).get('summary')) for rel, committed, _, why, _, data in plain(got, self.root)}
        self.assertEqual(by[kept[0]][:2], (True, None)); self.assertEqual(by[changed[0]], (False, None, 'changed here'))
        self.assertEqual(by[staged[0]], (False, None, 'staged')); self.assertEqual(by[new[0]][:2], (False, None))
        self.assertIn('JSONDecodeError', by[broken[0]][1]); self.assertIn('FileNotFoundError', by[removed[0]][1])
        (self.root / '.git' / 'index').write_bytes(b'broken')
        self.assertIsNone(view._from_pack(self.root))                         # git cannot say what differs: every file is read

    def test_a_checkout_and_the_remote_on_different_lines_are_both_right(self):
        base = self.add(); self.same(base)
        r, _, _ = chain(); board.post(self.root, r)                          # on the remote only
        remote = self.repo.fetch(); self.same(remote)
        board.run(self.root, 'reset', '-q', '--hard', base)
        local = self.add(push=False)                                          # in the checkout only
        got = view._from_pack(self.root)
        self.assertEqual(plain(got, self.root), plain(view._from_files(self.root), self.root)); self.assertEqual(len(got), 2)
        with self.no_build():                                                 # neither line cost the other its pack
            self.same(remote); self.assertEqual(self.through_pack(local), self.files(local))

    def test_without_a_pack_the_files_are_read_never_an_empty_board(self):
        sha = self.add(); d = self.repo.board_at(sha); want = outcome(d); self.assertEqual(len(want[0]), 1)
        shutil.rmtree(self.repo.cache_dir() / bp.PACK_DIR)
        self.assertEqual(outcome(d), want)                                    # the pack is built again
        shutil.rmtree(self.repo.cache_dir() / bp.PACK_DIR)
        with mock.patch.object(bp.Pack, 'ensure', return_value=False):
            self.assertEqual(outcome(d), want)                                # it cannot be: the files of the same commit
            self.assertTrue((self.repo.board_at(sha) / 'events').is_dir())
        with mock.patch.object(bt, 'fcntl', None):
            self.assertIsNone(self.repo.pack_rows(self.add()))                # no lock, no writer

    def test_what_nobody_reads_any_more_is_removed(self):
        old, young = self.add(), self.add(); tree = self.repo.cache_dir() / bt.TREE_DIR
        for sha in (old, young): self.repo.materialized(sha)
        packs = self.repo.cache_dir() / bp.PACK_DIR; day = time.time() - 2 * 86400
        for name in ('previous', 'elsewhere'): (packs / name).mkdir(parents=True); (packs / name / 'x.idx').write_text('')
        for p in (tree / old, packs / 'previous' / 'x.idx', packs / 'previous'): os.utime(p, (day, day))
        self.repo.board_at(self.add())
        self.assertFalse((tree / old).exists()); self.assertTrue((tree / young / 'board' / bt.BASE_FILE).is_file())
        self.assertEqual({p.name for p in packs.iterdir()}, {'elsewhere', bp.engine_key()})        # one another version still writes stays
        self.assertEqual([p.name for p in tree.iterdir() if p.name.startswith('.tmp-')], [])
        mine = packs / bp.engine_key()
        for i in range(bp.KEEP + 2):                                          # packs of lines nobody reads: the newest stay
            for end in ('.pack', '.idx'): (mine / f'copy{i}{end}').write_text(''); os.utime(mine / f'copy{i}{end}', (day + i, day + i))
        self.same(self.add())
        self.assertEqual(len(list(mine.glob('*.idx'))), bp.KEEP); self.assertEqual(len(self.packs()), bp.KEEP)

    def test_a_tool_that_walks_the_files_gets_the_same_from_a_snapshot_without_files(self):
        gone = self.event(); self.add(gone); sha = self.commit({gone[0]: None, **dict([self.event(), self.event()]), **self.ODD_FILES})
        files = self.repo.materialized(sha); want = []
        for p in sorted((files / 'events').rglob('*.json')):
            try: data = json.loads(p.read_text())
            except ValueError: data = None
            want.append((p.relative_to(files).as_posix(), data if isinstance(data, dict) else None))
        d = self.repo.board_at(sha); self.assertFalse((d / 'events').exists())
        self.assertEqual(bt.events_at(d), want); self.assertEqual(sum(e is None for _, e in want), 2); self.assertNotIn(gone[0], dict(want))
        shutil.rmtree(self.repo.cache_dir() / bp.PACK_DIR)
        with mock.patch.object(bp.Pack, 'ensure', return_value=False): self.assertEqual(bt.events_at(d), want)

    def test_a_wide_read_at_the_tracking_ref_equals_the_blobs(self):
        self.commit({**dict([self.event(), self.event(thread='2026-09-06-other')]), **self.ODD_FILES}); self.repo.fetch()
        for rel in ('events', 'events/example', 'events/example/2026-09-06-other'):
            one = bt.tracked(self.root).events(rel)
            with mock.patch.object(bt, 'PACK_FROM', 1), mock.patch.object(bt.Tracked, 'event', side_effect=AssertionError('read file by file')):
                self.assertEqual(bt.tracked(self.root).events(rel), one, rel)
            self.assertTrue(one)

    READER = ('import sys, json, hashlib\nsys.path.insert(0, sys.argv[1]); import board_transport as bt\nr = bt.Repo(sys.argv[2])\n'
              'for sha in sys.argv[3:]:\n'
              '    rows = r.pack_rows(sha); print(sha, hashlib.sha1(json.dumps(rows).encode()).hexdigest() if rows else "none", flush=True)\n')

    def test_readers_and_writers_in_parallel(self):
        shas = [self.add() for _ in range(6)]
        run = lambda order: subprocess.Popen([sys.executable, '-c', self.READER, str(board.ENGINE), str(self.root), *order],
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        ps = []
        for i in range(9):
            ps.append(run(shas[i % 6:] + shas[:i % 6]))
            if i % 3 == 0: time.sleep(0.15 + 0.1 * i / 3); ps[-1].kill()
        seen = {}
        for i, p in enumerate(ps):
            out, err = p.communicate(timeout=120)
            if i % 3: self.assertEqual(p.returncode, 0, err); self.assertEqual(len(out.split()), 12, out)
            for line in out.splitlines(): seen.setdefault(line.split()[0], set()).add(line.split()[1])
        self.assertEqual({k: len(v) for k, v in seen.items()}, {s: 1 for s in shas}); self.assertNotIn({'none'}, seen.values())
        for s in shas: self.same(s)


if __name__ == '__main__':
    unittest.main()
