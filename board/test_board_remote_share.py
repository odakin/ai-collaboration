"""The watches of one machine ask the remote together (board_transport: ls_remote, fetch, notified). Local repositories only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board_transport as bt

NET = ('ls-remote', 'fetch', 'push')


def run(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


class Share(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(base / 'remote.git')], check=True)
        self.here, self.away = base / 'here', base / 'away'
        for d in (self.here, self.away):
            subprocess.run(['git', 'clone', '-q', str(base / 'remote.git'), str(d)], check=True, capture_output=True)
            run(d, 'config', 'user.email', 'a@example.com')
            run(d, 'config', 'user.name', 'a')
        self.commit(self.away, 'first')
        run(self.here, 'pull', '-q', 'origin', 'main')
        self.calls, real = [], bt.git

        def counted(root, *args, **kw):
            if args[0] in NET: self.calls.append(args[0])
            if self.down and args[0] in NET: raise ValueError('git failed: no route')
            if args[0] in NET: time.sleep(self.slow)
            return real(root, *args, **kw)
        self.down, self.slow = False, 0.0
        for p in (patch.object(bt, 'git', counted), patch.dict(os.environ, {'AGENT_BOARD_CACHE_DIR': str(base / 'cache')})):
            p.start()
            self.addCleanup(p.stop)

    def commit(self, where, name):
        (where / name).write_text(name)
        run(where, 'add', name)
        run(where, 'commit', '-q', '-m', name)
        run(where, 'push', '-q', 'origin', 'HEAD:main')
        return run(where, 'rev-parse', 'HEAD')

    def watch(self, waited=30.0):
        repo = bt.Repo(self.here)
        repo._asked -= waited     # its first question comes one interval after it started
        return repo

    def test_one_question_serves_every_watch(self):
        head = run(self.away, 'rev-parse', 'HEAD')
        self.assertEqual({self.watch().ls_remote() for _ in range(8)}, {head})
        self.assertEqual(self.calls, ['ls-remote'])

    def test_an_old_answer_is_not_reused(self):
        self.watch().ls_remote()
        later = self.commit(self.away, 'second')
        with patch.object(bt.time, 'time', lambda t=time.time: t() + bt.SHARE_MAX_S + 1):
            self.assertEqual(self.watch().ls_remote(), later)
        self.assertEqual(self.calls, ['ls-remote'] * 2)

    def test_a_watch_with_a_short_interval_asks_itself(self):
        self.watch().ls_remote()
        time.sleep(0.3)
        self.watch(waited=0.2).ls_remote()
        self.assertEqual(self.calls, ['ls-remote'] * 2)

    def test_what_one_learns_reaches_the_others_without_asking(self):
        a, b = self.watch(), self.watch()
        before = b.notified()
        new = self.commit(self.away, 'second')
        self.assertEqual(a.ls_remote(), new)
        self.assertNotEqual(b.notified(), before)
        self.assertEqual(a.fetch(), new)
        self.assertEqual(b.fetch(), new)
        self.assertEqual(self.calls, ['ls-remote', 'fetch'], 'the second watch finds the commit already here')

    def test_a_post_from_this_machine_is_not_fetched(self):
        w = self.watch()
        w.notified()
        (self.here / 'mine').write_text('x')
        run(self.here, 'add', 'mine')
        run(self.here, 'commit', '-q', '-m', 'mine')
        sha, poster = run(self.here, 'rev-parse', 'HEAD'), bt.Repo(self.here)
        self.assertTrue(poster.push(sha))
        poster.notify_local(sha)
        self.calls.clear()
        self.assertIn(sha, w.notified())
        self.assertEqual(w.fetch(), sha)
        self.assertEqual(self.calls, [])

    def test_many_watches_bring_one_commit_once(self):
        new, self.slow = self.commit(self.away, 'second'), 0.3
        watches = [self.watch() for _ in range(8)]
        got = []

        def one(w):
            w.ls_remote()
            w.notified()
            got.append(w.fetch())
        threads = [threading.Thread(target=one, args=(w,)) for w in watches]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(set(got), {new})
        self.assertLessEqual(self.calls.count('fetch'), 1)
        self.assertLessEqual(self.calls.count('ls-remote'), 2)

    def test_news_that_is_not_here_is_fetched(self):
        new = self.commit(self.away, 'second')
        bt.Repo(self.here).notify_local(new)      # another machine's poster touched the note
        w = self.watch()
        self.assertIn(new, w.notified())
        self.assertEqual(w.fetch(), new)
        self.assertEqual(self.calls, ['fetch'])

    def test_a_caller_without_news_always_asks(self):
        self.watch().ls_remote()
        new = self.commit(self.away, 'second')
        self.assertEqual(bt.Repo(self.here).fetch(), new, 'a post or a --sync sees a commit nobody announced')

    def test_a_failure_is_raised_and_not_remembered(self):
        self.down = True
        with self.assertRaises(ValueError): self.watch().ls_remote()
        with self.assertRaises(ValueError): self.watch().ls_remote()
        self.down = False
        self.assertTrue(self.watch().ls_remote())

    def test_a_failed_fetch_is_not_taken_for_done(self):
        new = self.commit(self.away, 'second')
        w = self.watch()
        w.ls_remote()
        self.down = True
        with self.assertRaises(ValueError): w.fetch()
        self.down = False
        self.assertEqual(w.fetch(), new)

    def test_while_another_asks_the_last_answer_stands_but_not_for_long(self):
        old = self.watch().ls_remote()
        new = self.commit(self.away, 'second')
        with bt.Repo(self.here)._lock(bt.ASK_LOCK, 0) as held:
            self.assertTrue(held)
            with patch.object(bt.time, 'time', lambda t=time.time: t() + 60):
                self.assertEqual(self.watch().ls_remote(), old)
        self.assertEqual(self.calls, ['ls-remote'])
        with patch.object(bt.time, 'time', lambda t=time.time: t() + bt.SHARE_STALE_S + 1):
            self.assertEqual(self.watch().ls_remote(), new, 'too old to stand: this watch asks')

    def test_a_watch_stuck_on_a_dead_line_does_not_silence_the_others(self):
        self.watch().ls_remote()
        new, got = self.commit(self.away, 'second'), []
        lock = bt.Repo(self.here)._lock(bt.ASK_LOCK, 0)
        lock.__enter__()                                  # the asking watch hangs
        with patch.object(bt.time, 'time', lambda t=time.time: t() + bt.SHARE_STALE_S + 1), \
                patch.object(bt.time, 'monotonic', lambda t=time.monotonic: t() * 200):    # its 60 s of patience pass quickly
            got.append(self.watch().ls_remote())
        lock.__exit__(None, None, None)
        self.assertEqual(got, [new])

    def test_without_file_locks_each_watch_goes_on_alone(self):
        new = self.commit(self.away, 'second')
        with patch.object(bt, 'fcntl', None):
            w = self.watch()
            self.assertEqual(w.ls_remote(), new)
            self.assertEqual(w.fetch(), new)


if __name__ == '__main__':
    unittest.main()
