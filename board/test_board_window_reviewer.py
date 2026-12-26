#!/usr/bin/env python3
"""A request that its own window would have to receive says so when it is posted, and only that window hands the reviewer
role over under its native id (CONTRACT.md#reviewer-window-hands-over). Runs the CLI on a throwaway board."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
ONE, TWO = '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'
KEYS = ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'CODEX_SESSION_ID', 'AGENT_BOARD_ROOT', 'AGENT_BOARD_DEFAULT_REVIEWER')
NOTE = '検収役 = この窓'


class WindowReviewer(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix='window-reviewer-')
        self.addCleanup(self.td.cleanup)
        base = pathlib.Path(self.td.name)
        self.root, origin = base / 'proj' / 'board', base / 'origin.git'
        self.root.mkdir(parents=True)

        def git(*a):
            subprocess.run(['git', *a], check=True, capture_output=True)
        git('init', '-q', '--bare', '-b', 'main', str(origin))
        git('init', '-q', '-b', 'main', str(self.root.parent))
        for k, v in (('user.name', 't'), ('user.email', 't@example.invalid')):
            git('-C', str(self.root.parent), 'config', k, v)
        (self.root / 'board.json').write_text(json.dumps({'board_format': 1, 'audience': 'collaborators', 'encryption': 'none', 'sources': ['proj']}))
        git('-C', str(self.root.parent), 'add', '-A')
        git('-C', str(self.root.parent), 'commit', '-qm', 'init')
        git('-C', str(self.root.parent), 'remote', 'add', 'origin', str(origin))
        git('-C', str(self.root.parent), 'push', '-q', '-u', 'origin', 'main')
        self.env = {k: v for k, v in os.environ.items() if k not in KEYS}
        self.env.update(AGENT_BOARD_CACHE_DIR=str(base / 'cache'), AGENT_BOARD_WORKSPACE=str(base))

    def cli(self, command, *args, session=ONE, window=ONE, agent='claude'):
        env = dict(self.env, **({'CLAUDE_CODE_SESSION_ID': window} if window else {}))
        p = subprocess.run([sys.executable, str(HERE / 'board.py'), command, '--root', str(self.root), '--agent', agent, '--session', session,
                            '--source', str(self.root.parent), '--project', 'proj', '--policy', 'ordinary', *args],
                           capture_output=True, text=True, env=env, timeout=120)
        return p.returncode, p.stdout + p.stderr

    def request(self, *extra, **kw):
        rc, out = self.cli('request', '--thread', '2026-01-01-x', '--to', 'claude', '--to-session', 'role-proj-other', '--summary', 'do x',
                           '--acceptance', 'x is done', '--no-launch', *extra, **kw)
        self.assertEqual(rc, 0, out)
        return next(x.split('=', 1)[1] for x in out.splitlines() if x.startswith('event_id=')), out

    def hand(self, rid, **kw):
        return self.cli('handover', '--request', rid, '--role', 'reviewer', '--to', 'claude', '--to-session', 'role-proj-owner-review',
                        '--summary', 'this window ends', **kw)

    def test_request_received_by_its_own_window_says_so(self):
        rid, out = self.request()
        self.assertIn(NOTE, out)
        self.assertIn(rid, out[out.index(NOTE):])

    def test_request_with_a_reviewer_role_says_nothing_and_its_role_is_named_next_time(self):
        _, out = self.request('--reviewer', 'role-proj-owner-review')
        self.assertNotIn(NOTE, out)
        rc, out = self.cli('request', '--thread', '2026-01-02-y', '--to', 'claude', '--to-session', 'role-proj-other', '--summary', 'do y',
                           '--acceptance', 'y is done', '--no-launch')
        self.assertEqual(rc, 0, out)
        self.assertIn('この板で使われた役: role-proj-owner-review', out)

    def test_the_reviewer_window_hands_over_under_its_own_id(self):
        rid, _ = self.request()
        rc, out = self.hand(rid)
        self.assertEqual(rc, 0, out)
        self.assertIn('role-proj-owner-review', out)

    def test_another_window_cannot_write_that_id(self):
        rid, _ = self.request()
        rc, out = self.hand(rid, window=TWO)
        self.assertNotEqual(rc, 0)
        self.assertIn('別の窓 (22222222)', out)
        self.assertEqual(self.hand(rid)[0], 0)

    def test_without_a_runtime_id_nothing_can_be_told(self):
        rid, _ = self.request()
        self.assertEqual(self.hand(rid, window='')[0], 0)


if __name__ == '__main__':
    unittest.main()
