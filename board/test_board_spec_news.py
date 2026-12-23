"""A commit to a request's spec is in no thread; claim, the worker's watch and accept show it (CONTRACT.md#spec-news)."""
import argparse
import contextlib
import datetime as dt
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import board
import test_board as tb

MINE = '7c046384-15d4-49c0-8229-c3656bb705f0'
OTHER = '0123abcd-0000-4000-8000-000000000001'


class SpecNews(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='board-spec-news-')
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name).resolve()
        self.repo = self.ws / 'example'
        (self.repo / 'plans').mkdir(parents=True)
        self.git('init', '-q', '-b', 'main')
        self.spec = self.repo / 'plans' / 'spec.md'
        self.commit('first', OTHER, at=tb.NOW - dt.timedelta(hours=3))
        env = mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': MINE})
        env.start()
        self.addCleanup(env.stop)
        for k in ('CLAUDE_CONFIG_AGENT_SESSION', 'CODEX_SESSION_ID', 'CODEX_THREAD_ID'): os.environ.pop(k, None)
        self.r = tb.event('request', 0)
        self.r['created_at'] = board.view.iso_z(tb.NOW - dt.timedelta(hours=2))
        self.r['references'] = ['example/plans/spec.md']
        self.r['assignee'] = {'agent': 'claude', 'session_id': 'role-example-worker'}
        self.a = argparse.Namespace(agent='claude', session='role-example-worker', session_name=None, root=self.ws / 'board', request='R', quiet_kind=[])

    def git(self, *args, **env):
        p = subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=Fixture', '-c', 'user.email=f@example.invalid', *args],
                           check=True, capture_output=True, text=True, env=dict(os.environ, **env))
        return p.stdout.strip()

    def commit(self, text, session, at=None, name='plans/spec.md'):
        f = self.repo / name
        f.write_text(text + '\n', encoding='utf-8')
        when = board.view.iso_z(at or tb.NOW - dt.timedelta(minutes=30))
        self.git('add', '-A')
        self.git('commit', '-q', '-m', f'spec: {text}\n\nAgent-Session: claude:{session}', GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        return self.git('rev-parse', 'HEAD')[:8]

    def watch(self, thread=None):
        return board.spec_watch_for(self.a, thread or [self.r], self.ws)

    def test_another_windows_commit_reaches_the_workers_watch_once(self):
        w = self.watch()
        self.assertEqual(w.news(), [])                                       # not due yet
        h = self.commit('the rule is narrower', OTHER)
        w.next = 0
        self.assertEqual([c[1] for c in w.news()], [h])
        w.next = 0
        self.assertEqual(w.news(), [])

    def test_own_commit_and_unrelated_commit_are_silent(self):
        w = self.watch()
        self.commit('my own note', MINE)
        self.commit('x', OTHER, name='other.md')
        w.next = 0
        self.assertEqual(w.news(), [])

    def test_history_is_read_only_when_a_head_moved(self):
        w = self.watch()
        w.next = 0
        with mock.patch.object(w, '_changes', side_effect=AssertionError('read')): self.assertEqual(w.news(), [])

    def test_who_gets_a_spec_watch(self):
        self.assertIsNotNone(self.watch())
        self.a.session = 'claude-session-001'                                # the requester made the change itself or knows of it
        self.assertIsNone(self.watch())
        self.a.session = 'role-example-worker'
        standing = dict(self.r, details=board.STANDING_LINE)
        self.assertIsNone(self.watch([standing]))
        c = tb.event('claim', 1, agent='claude')
        c['actor']['session_id'] = 'role-example-worker'
        s = tb.event('submit', 2, agent='claude', reply=c)
        s['actor']['session_id'] = 'role-example-worker'
        self.assertIsNotNone(self.watch([self.r, c]))
        self.assertIsNone(self.watch([self.r, c, s]))

    def test_claim_shows_what_changed_before_it(self):
        h = self.commit('the rule is narrower', OTHER)
        c = tb.event('claim', 1, agent='claude')
        ch = board.spec_changes(self.r, self.ws, own=board.own_sessions(self.a))
        text = '\n'.join(board.claim_lines([self.r, c], c, ('claude', 'role-example-worker'), ch))
        self.assertIn('依頼書か依頼書が指す file に入ったほかの窓の commit 1 件', text)
        self.assertIn(h, text)

    def test_accept_side_lists_only_what_came_after_the_submission(self):
        self.commit('before the submission', OTHER, at=tb.NOW - dt.timedelta(minutes=50))
        sub = tb.event('submit', 0, agent='claude')
        sub['created_at'] = board.view.iso_z(tb.NOW - dt.timedelta(minutes=40))
        sub['actor'].update(session_id='role-example-worker', task=MINE[:8] + ' (opus)')
        self.assertEqual(board.spec_changes_after(self.r, sub, self.ws, []), [])
        h = self.commit('after it', OTHER, at=tb.NOW - dt.timedelta(minutes=20))
        self.commit('the submitter again', MINE, at=tb.NOW - dt.timedelta(minutes=10))
        self.assertEqual([c[1] for c in board.spec_changes_after(self.r, sub, self.ws, [])], [h])


class Wiring(tb.EffortFlag):
    """The commands call it: a watch that meets a spec commit ends with it, a claim and an accept print theirs."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['board.py', *args]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try: board.main()
            except SystemExit: pass                                           # a watch that ran out: the text says so
        return out.getvalue(), err.getvalue()

    def test_watch_claim_and_accept(self):
        change = [('eproj/plans/spec.md', 'abcdef12', '2026-01-01T00:00:00+00:00', 'narrower')]
        req = self.cli('request', *self.post_args(), '--thread', '2026-01-01-spec-a', '--to', 'claude', '--to-session', 'role-eproj-a', '--no-launch').stdout
        rid = self.rid(req)
        me = ('--root', str(self.root), '--agent', 'claude', '--request', rid)
        post = ('--source', str(self.base / 'eproj'), '--policy', 'ordinary')
        news = mock.Mock(); news.news.side_effect = [change]
        with mock.patch.object(board, 'spec_watch_for', return_value=news):
            out, _ = self.run_main('watch', *me, '--session', 'role-eproj-a', '--interval', '1', '--max-minutes', '1')
        self.assertIn('ほかの窓の commit が 1 件入った', out); self.assertIn('abcdef12', out); self.assertIn('--since ' + rid, out)
        with mock.patch.object(board, 'spec_changes', return_value=change):
            out, _ = self.run_main('claim', *me, *post, '--session', 'role-eproj-a', '--summary', '受け持つ', '--model-ok')
        self.assertIn('引き受ける前に、 依頼書か', out); cid = self.rid(out)
        out, _ = self.run_main('submit', *me, *post, '--session', 'role-eproj-a', '--summary', '済み', '--reply-to', cid, '--deliverable', 'r.md')
        with mock.patch.object(board, 'spec_changes_after', return_value=change):
            _, err = self.run_main('accept', *me, *post, '--session', 'claude-win-9', '--summary', '受け取る', '--reply-to', self.rid(out), '--reference', 'r.md')
        self.assertIn('この提出の後に、 依頼書か', err); self.assertIn('abcdef12', err)


if __name__ == '__main__':
    unittest.main()
