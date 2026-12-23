"""`release-ended` hands back a closed window's work claim and path declarations, and never those of a window that is still
open (CONTRACT.md#closed-window-release). The desktop app's record and the transcripts are fixtures."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import board
import board_release_ended as cw
import test_board as tb

GONE = '4567cdef-0000-4000-8000-000000000002'
HOST = 'claude@host-a'


class Closed(unittest.TestCase):
    """closed(): the app's record decides; a stopped process alone never does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='board-closed-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.records = self.base / 'records' / 'account' / 'env'
        self.records.mkdir(parents=True)
        self.transcript = self.base / 't.jsonl'

    def record(self, native, archived, name='local_1.json'):
        (self.records / name).write_text(json.dumps({'cliSessionId': native, 'isArchived': archived}), encoding='utf-8')

    def closed(self, state='ended', entry=None):
        self.transcript.write_text('{}\n' + (json.dumps({'entrypoint': entry}) + '\n' if entry else ''), encoding='utf-8')
        return cw.closed(GONE, state=state, transcripts=lambda n: [str(self.transcript)], records=str(self.base / 'records'))[0]

    def test_archived_window_is_closed(self):
        self.record(GONE, True)
        self.assertTrue(self.closed())

    def test_open_window_whose_process_stopped_is_not_closed(self):
        self.record(GONE, False)
        self.assertFalse(self.closed(entry='cli'))

    def test_live_or_unknown_window_is_not_closed(self):
        self.record(GONE, True)
        self.assertFalse(self.closed(state='live'))
        self.assertFalse(self.closed(state='unknown'))

    def test_id_listed_twice_is_open_while_one_entry_is(self):
        self.record(GONE, True)
        self.record(GONE, False, 'local_2.json')
        self.assertFalse(self.closed())

    def test_window_the_app_does_not_list(self):
        self.record('99999999-0000-4000-8000-000000000009', True)
        self.assertTrue(self.closed(entry='cli'))
        self.assertFalse(self.closed(entry='claude-desktop'))
        self.assertFalse(self.closed())                               # the transcript does not say how it was started

    def test_unreadable_record_keeps_the_claim(self):
        self.record('99999999-0000-4000-8000-000000000009', True)
        (self.records / 'local_3.json').write_text('{', encoding='utf-8')
        self.assertFalse(self.closed(entry='cli'))

    def test_event_without_a_window_name_keeps_the_claim(self):
        self.assertFalse(cw.closed('', state='ended', transcripts=lambda n: [], records=str(self.base / 'records'))[0])


class ReleaseClosedWindows(unittest.TestCase):
    """The command on a pushed board: what it writes, and what it leaves."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='board-closed-cli-')
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / 'board'
        remote = base / 'remote.git'
        board.run(base, 'init', '--bare', '-q', '-b', 'main', str(remote))
        board.run(base, 'init', '-q', '-b', 'main', str(self.root))
        for k, v in [('user.name', 'Fixture'), ('user.email', 'fixture@example.invalid')]:
            board.run(self.root, 'config', k, v)
        (self.root / 'board.json').write_text(json.dumps({'board_format': 1, 'audience': 'owner', 'encryption': 'none'}))
        board.run(self.root, 'add', 'board.json')
        board.run(self.root, 'commit', '-q', '-m', 'init')
        board.run(self.root, 'remote', 'add', 'origin', str(remote))
        board.run(self.root, 'push', '-q', '-u', 'origin', 'main')
        env = mock.patch.dict(os.environ, {'AGENT_BOARD_CACHE_DIR': str(base / 'cache'), 'AGENT_BOARD_DELIVER_SPAWN': '0'})
        env.start()
        self.addCleanup(env.stop)
        self.now = board.view.now_utc()
        self.why = {GONE[:8]: (True, 'archived')}
        for name, value in (('window_closed', lambda agent, native: self.why.get((native or '')[:8], (False, 'open'))),
                            ('session_state', lambda agent, sid, quiet_s=0: 'unknown')):
            p = mock.patch.object(board, name, side_effect=value)
            p.start()
            self.addCleanup(p.stop)

    def at(self, e, hours_ago):
        e['created_at'] = board.view.iso_z(self.now - dt.timedelta(hours=hours_ago))
        return e

    def claimed(self, seq=0, session='role-example-worker', name=GONE[:8] + ' (opus)', instance=HOST, hours_ago=2, thread=None,
                submit=False):
        kw = {'thread': thread} if thread else {}
        r = self.at(tb.event('request', seq, **kw), hours_ago + 1)
        r['request_id'] = r['event_id']
        r['assignee'] = {'agent': 'claude', 'session_id': session}
        c = self.at(tb.event('claim', seq + 1, agent='claude', **kw), hours_ago)
        c['actor'].update(session_id=session, task=name, instance=instance)
        c['request_id'] = r['event_id']
        c['lease_until'] = board.view.iso_z(self.now + dt.timedelta(hours=10))
        out = [r, c]
        if submit:
            s = self.at(tb.event('submit', seq + 2, agent='claude', reply=c, **kw), hours_ago - 0.5)
            s['actor'].update(session_id=session, task=name, instance=instance)
            s['request_id'] = r['event_id']
            out.append(s)
        for e in out:
            board.post(self.root, e)
        return out

    def run_job(self, instance=HOST, write_after='2000-01-01T00:00:00Z'):
        import argparse
        import contextlib
        import io
        a = argparse.Namespace(root=self.root, instance=instance, write_after=write_after, agent=None, session=None, session_name=None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            board.cmd_release_ended(a)
        return out.getvalue()

    def events(self):
        with board.snapshot(self.root, fresh=True) as d:
            return board.read(d)

    def status(self, r):
        return board.reduce_workflow([e for e in self.events() if e['thread_id'] == r['thread_id']], board.view.now_utc())

    def test_closed_windows_claim_goes_back(self):
        r, c = self.claimed()
        self.assertIn('released', self.run_job())
        w = self.status(r)
        self.assertEqual((w['status'], w['claim'], w['errors']), ('requested', None, []))
        rel = next(e for e in self.events() if e['kind'] == 'release')
        self.assertEqual((rel['actor']['session_id'], rel['actor']['task'], rel['reply_to']),
                         ('role-example-worker', cw.TASK, c['event_id']))
        self.assertIn('release-basis: ended', rel['details'])
        self.assertIn('候補 0 件', self.run_job())                      # nothing is left to hand back

    def test_open_window_keeps_its_claim(self):
        self.why = {GONE[:8]: (False, 'open')}
        r, _ = self.claimed()
        self.assertIn('候補 0 件', self.run_job())
        self.assertEqual(self.status(r)['status'], 'working')

    def test_records_only_before_write_after(self):
        r, _ = self.claimed()
        self.assertIn('record-only', self.run_job(write_after=None))
        self.assertEqual(self.status(r)['status'], 'working')

    def test_other_machines_claim_is_left(self):
        r, _ = self.claimed(instance='claude@host-b')
        self.assertIn('候補 0 件', self.run_job())
        self.assertEqual(self.status(r)['status'], 'working')

    def test_submission_waiting_for_receipt_is_left(self):
        r = self.claimed(submit=True)[0]
        self.assertIn('候補 0 件', self.run_job())
        self.assertEqual(self.status(r)['status'], 'submitted')

    def test_recent_post_of_the_window_waits(self):
        r, _ = self.claimed(hours_ago=0.2)
        self.assertIn('refused', self.run_job())
        self.assertEqual(self.status(r)['status'], 'working')

    def test_two_claims_of_one_window_both_go_back(self):
        a = self.claimed(session=GONE, name='worker')[0]
        b = self.claimed(seq=10, session=GONE, name='worker', thread='2026-09-06-second')[0]
        self.run_job()                                                 # the first release does not count as the window's own post
        self.assertEqual((self.status(a)['status'], self.status(b)['status']), ('requested', 'requested'))

    def test_engine_refuses_a_release_for_an_open_window_or_from_another_machine(self):
        r, c = self.claimed()
        t = board.view.build_template(kind='update', project='example', thread=r['thread_id'], task='x', agent='claude', repo='o/example',
                                      restricted=False, lease_hours=0, summary=None, now=board.view.now_utc())[0]
        rel = cw.release_event(t, c, GONE[:8], 'claude@host-b', 'archived')
        with self.assertRaisesRegex(ValueError, 'その機械だけ'):
            board.post(self.root, rel)
        self.why = {GONE[:8]: (False, 'open')}
        with self.assertRaisesRegex(ValueError, '閉じたと確かめられない'):
            board.post(self.root, cw.release_event(t, c, GONE[:8], HOST, 'archived'))

    def touch(self, seq, session, paths, thread='2026-09-06-touches', hours_ago=2, name=GONE[:8] + ' (opus)'):
        n = self.at(tb.event('note', seq, agent='claude', thread=thread), hours_ago)
        n['actor'].update(session_id=session, task=name, instance=HOST)
        n['request_id'] = n['event_id']
        n['touches'] = paths
        board.post(self.root, n)
        return n

    def test_closed_windows_declaration_goes_back_and_an_open_ones_stays(self):
        self.touch(1, GONE, ['repo/a.py', 'repo/b.py'], name='worker')
        self.touch(2, '0123abcd-0000-4000-8000-000000000001', ['repo/c.py'], name='worker')
        self.assertIn('file の宣言', self.run_job())
        held = {p for v in board.touch_state(self.events(), board.view.now_utc(), 12).values() for p in v['paths']}
        self.assertEqual(held, {'repo/c.py'})


if __name__ == '__main__':
    unittest.main()
