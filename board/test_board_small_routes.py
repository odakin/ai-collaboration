"""Small routes a session meets while it works on a request: a post that failed on the network keeps its follow-up, a
rejected push waits, a watch that ends says how to go on, a claim shows what was added before it, a hand-off names its
spec by a path that opens (CONTRACT.md; each case was measured before it was fixed)."""
import argparse
import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import board
import test_board as tb

NATIVE = '7c046384-15d4-49c0-8229-c3656bb705f0'


class NetworkFailure(tb.EffortFlag):
    """CONTRACT.md#lost-post-queue: a request whose push failed on the network is queued with its reviewer handover, and
    where nothing is queued, `retry` of the request posts the handover next."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None
    KEYS = tb.BackgroundDelivery.KEYS
    setUp = tb.BackgroundDelivery.setUp
    remote_events = tb.BackgroundDelivery.remote_events

    def main(self, *args, fail=None):
        """board.main in this process; `fail` = what every push raises instead of posting."""
        out, err = io.StringIO(), io.StringIO()
        real = board.post

        def post(root, ev, **kw):
            if fail: raise fail
            return real(root, ev, **kw)
        with mock.patch.object(sys, 'argv', ['board.py', *args]), mock.patch.object(board, 'post', side_effect=post), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try: board.main(); why = None
            except (ValueError, OSError, subprocess.SubprocessError) as ex: why = ex
        return out.getvalue(), err.getvalue(), why

    def request(self, thread, *extra, fail=None):
        return self.main('request', *self.post_args(), '--thread', thread, '--to', 'claude', '--to-session', 'role-eproj-bgworker',
                         '--no-launch', *extra, fail=fail)

    def test_timed_out_request_is_queued_with_its_handover(self):
        out, _, why = self.request('2026-01-01-net-a', fail=subprocess.TimeoutExpired('git push', 120))
        self.assertIsNone(why)
        self.assertIn('通信の失敗 (TimeoutExpired)', out)
        queued = [e for e, _ in board.queued_events(self.root)]
        self.assertEqual([e['kind'] for e in queued], ['request', 'handover'])
        self.assertEqual(board.deliver_queue(self.root), ([e['event_id'] for e in queued], []))

    def test_refusal_is_not_queued(self):
        _, _, why = self.request('2026-01-01-net-b', fail=ValueError('claim expired; reclaim before submission'))
        self.assertIn('claim expired', str(why))
        self.assertEqual(board.queued_events(self.root), [])

    def test_retry_of_an_unqueued_request_posts_its_handover_next(self):
        out, err, why = self.request('2026-01-01-net-c', '--foreground-delivery', fail=subprocess.TimeoutExpired('git push', 120))
        self.assertIsInstance(why, subprocess.TimeoutExpired)
        self.assertIn('検収役の引き継ぎ', err)
        rid = self.rid(out)
        self.assertEqual(board.queued_events(self.root), [])
        again = ('retry', '--root', str(self.root), '--agent', 'claude', '--session', 'claude-win-9', '--source', str(self.base / 'eproj'),
                 '--policy', 'ordinary', '--event-id', rid)
        out, _, why = self.main(*again)
        self.assertIsNone(why)
        self.assertEqual([e['kind'] for e in self.remote_events()], ['request', 'handover'])
        self.main(*again)                                                         # a second retry posts nothing twice
        self.assertEqual(len(self.remote_events()), 2)


class RejectedPush(unittest.TestCase):
    """A rejected push waits a random moment that grows with the losses."""

    def test_wait_grows_and_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {board.POST_WAIT_ENV: '1,1'}), mock.patch.object(board.time, 'sleep') as s:
            board.wait_after_lost_push(1); board.wait_after_lost_push(3)
        self.assertEqual([c.args[0] for c in s.call_args_list], [1.0, 3.0])
        with mock.patch.dict(os.environ), mock.patch.object(board.time, 'sleep') as s:
            os.environ.pop(board.POST_WAIT_ENV, None)
            board.wait_after_lost_push(2)
        self.assertTrue(1.0 <= s.call_args.args[0] <= 4.0, s.call_args)


class WatchEnds(unittest.TestCase):
    ME = {'agent': 'codex', 'session_id': 'codex-session-001'}

    def test_an_approval_wakes_a_watch_that_keeps_notes_quiet(self):
        r, c, sub = tb.chain()
        plain = tb.event('note', 3, agent='claude')
        plain['actor']['session_id'] = 'role-example-desk'
        seen = {e['event_id'] for e in (r, c, sub)}
        pending = []
        self.assertIsNone(board.watch_wake([r, c, sub, plain], seen, self.ME, {'note'}, pending))
        ok = dict(plain, event_id=plain['event_id'] + '9', details=board.EDIT_APPROVAL_HEAD + '\nfile: a')
        out = board.watch_wake([r, c, sub, ok], seen, self.ME, {'note'}, pending)
        self.assertEqual([e['event_id'] for e in out or []], [plain['event_id'], ok['event_id']])

    def test_a_watch_that_runs_out_shows_what_it_kept_and_the_next_command(self):
        a = argparse.Namespace(root='/b', agent='claude', session='role-x', request='R1', quiet_kind=['note'])
        kept = tb.event('note', 3, agent='claude')
        text = '\n'.join(board.watch_timeout_lines(a, ['e1', 'e2'], [kept]))
        self.assertIn('静かに数えた 1 件', text); self.assertIn(kept['event_id'], text)
        self.assertIn('watch --root /b --agent claude --session role-x --request R1 --quiet-kind note --since e2', text)
        self.assertIn('新しい書き込みなし (時間切れ)', board.watch_timeout_lines(a, [], [])[0])


class ClaimLines(unittest.TestCase):
    ME = ('codex', 'codex-session-001')

    def test_posts_added_before_the_claim_are_shown_and_later_ones_are_not(self):
        r = tb.event('request', 0)
        before = tb.event('note', 1, agent='claude'); before['summary'] = '範囲を狭める'
        c = tb.event('claim', 2)
        after = tb.event('note', 3, agent='claude'); after['summary'] = '後の話'
        text = '\n'.join(board.claim_lines([r, before, c, after], c, self.ME))
        self.assertIn('足された書き込み 1 件', text); self.assertIn('範囲を狭める', text); self.assertNotIn('後の話', text)
        self.assertEqual(board.claim_lines([r, c], c, self.ME), [])

    def test_standing_claim_gets_a_clock_two_hours_before_its_lease_ends(self):
        r = tb.event('request', 0); r['details'] = board.STANDING_LINE
        c = tb.event('claim', 2)
        line = (board.claim_lines([r, c], c, self.ME) or [''])[-1]
        end = board.view.parse_ts(c['lease_until']) - dt.timedelta(hours=2)
        self.assertIn(f'-lt {int(end.timestamp())} ]', line)


class OwnWindowName(unittest.TestCase):
    def name(self, command, session='role-example-worker', agent='claude', **env):
        with mock.patch.dict(os.environ):
            for k in ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID'): os.environ.pop(k, None)
            os.environ.update(env)
            return board.own_window_name(argparse.Namespace(command=command, session=session, agent=agent))

    def test_a_worker_post_under_a_role_id_names_its_window(self):
        for command in ('request', 'claim', 'release', 'submit', 'blocker'):
            self.assertEqual(self.name(command, CLAUDE_CODE_SESSION_ID=NATIVE), NATIVE[:8], command)
        self.assertEqual(self.name('claim', agent='codex', CODEX_THREAD_ID=NATIVE), NATIVE)
        self.assertIsNone(self.name('claim'))                                      # no window in the environment
        self.assertIsNone(self.name('claim', session=NATIVE, CLAUDE_CODE_SESSION_ID=NATIVE))
        self.assertIsNone(self.name('claim', agent='codex', CLAUDE_CODE_SESSION_ID=NATIVE))

    def test_other_posts_stay_unnamed(self):
        # a tool that posts a note or a handover under a desk's role id does not make its window that desk
        for command in ('note', 'handover', 'abandoned', 'accept'):
            self.assertIsNone(self.name(command, CLAUDE_CODE_SESSION_ID=NATIVE), command)


class SpecPath(unittest.TestCase):
    def test_a_spec_that_names_a_file_here_becomes_absolute(self):
        with tempfile.TemporaryDirectory() as t:
            ws = Path(t).resolve(); f = ws / 'proj' / 'plans' / 'a.md'; f.parent.mkdir(parents=True); f.write_text('x')
            for given in ('plans/a.md', 'proj/plans/a.md'):
                self.assertEqual(board.locate_spec(given, 'proj', None, ws), str(f), given)
            self.assertEqual(board.locate_spec('plans/a.md#part', None, ws / 'proj', ws), str(f) + '#part')
            for given in ('plans/missing.md', 'proj@abc1234', 'https://example.invalid/a.md', str(f), None):
                self.assertEqual(board.locate_spec(given, 'proj', None, ws), given, given)

    def test_the_handoff_text_carries_it(self):
        with tempfile.TemporaryDirectory() as t:
            ws = Path(t).resolve(); f = ws / 'proj' / 'plans' / 'a.md'; f.parent.mkdir(parents=True); f.write_text('x')
            with mock.patch.object(board.bc, 'workspace', return_value=ws):
                text = board.handoff_text(ws / 'board', 'role-proj-x', 'R1', 'plans/a.md', 'claude-opus-5-5', 'xhigh', project='proj')
            self.assertIn(f'spec `{f}`', text)


class LaunchPreview(tb.EffortFlag):
    """launch --preview starts nothing and writes nothing (measured: one typed as a preview started a Codex worker)."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None

    def test_nothing_is_started_or_written(self):
        out = self.cli('request', *self.post_args(), '--thread', '2026-01-01-pre-a', '--to', 'claude', '--to-session', 'role-eproj-a',
                       '--no-launch', '--surface', 'desktop').stdout
        rid = self.rid(out)
        box = board.outbox_dir(self.root)
        for f in box.glob(rid + '*'):
            if f.suffix != '.json' or 'start_session' in f.name: f.unlink()
        before = sorted(p.name for p in box.iterdir())
        p = self.cli('launch', '--root', str(self.root), '--agent', 'claude', '--session', 'claude-win-9', '--request', rid,
                     '--surface', 'desktop', '--preview')
        self.assertIn('起こしていない', p.stdout)
        self.assertEqual(sorted(p.name for p in box.iterdir()), before)

    def test_a_codex_worker_is_not_started(self):
        r = tb.event('request', 0, agent='claude')
        r['assignee'] = {'agent': 'codex', 'session_id': 'role-example-worker'}
        host = board.this_host()
        r['actor']['instance'] = 'claude@elsewhere'
        r['details'] = f'launch-host: {host}\nlaunch-cwd: ~\nlaunch-model: gpt-fixture\nlaunch-effort: xhigh'
        board.post(self.root, r)
        for preview, runs in ((True, 0), (False, 1)):
            a = ['board.py', 'launch', '--root', str(self.root), '--agent', 'claude', '--session', 'claude-win-9', '--request', r['event_id']]
            with mock.patch.object(sys, 'argv', a + (['--preview'] if preview else [])), \
                    mock.patch.object(board, 'run_codex_launch') as run, \
                    mock.patch.object(board, 'codex_plan', return_value=(['true'], 'true', 'x')), \
                    contextlib.redirect_stdout(io.StringIO()):
                board.main()
            self.assertEqual(run.call_count, runs, preview)
        self.assertFalse(board._OUTBOX['dry'])


class ArgsFile(unittest.TestCase):
    def expand(self, data, *argv):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / 'a.json'; f.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
            return board.expand_args_file([x.replace('FILE', str(f)) for x in argv])

    def test_options_come_from_the_file(self):
        got = self.expand({'--summary': '長い\n要約', '--checked': ['a → b', '- c'], '--no-questions': True, '--verdict': None},
                          'accept', '--args-file', 'FILE', '--root', '/b')
        self.assertEqual(got, ['accept', '--summary=長い\n要約', '--checked=a → b', '--checked=- c', '--no-questions', '--root', '/b'])
        self.assertEqual(self.expand({'--summary': 'x'}, 'note', '--args-file=FILE'), ['note', '--summary=x'])
        self.assertEqual(board.expand_args_file(['inbox', '--sync']), ['inbox', '--sync'])

    def test_what_it_refuses(self):
        for data, argv in (({'--region': 'x'}, ('approve-edit', '--args-file', 'FILE')), ('[1]', ('note', '--args-file', 'FILE')),
                           ('{', ('note', '--args-file', 'FILE')), ({'summary': 'x'}, ('note', '--args-file', 'FILE')),
                           ({'--summary': {'a': 1}}, ('note', '--args-file', 'FILE')), ({}, ('note', '--args-file'))):
            with self.assertRaises(ValueError, msg=argv): self.expand(data, *argv)


class SecondSubmit(unittest.TestCase):
    def test_names_the_note_and_not_ack_newer(self):
        r, c, sub = tb.chain()
        n = tb.event('note', 3, agent='claude')
        a = argparse.Namespace(command='submit', request=r['event_id'], reply_to=c['event_id'], policy='ordinary', agent='codex',
                               session='codex-session-001', ack_newer=[])
        with self.assertRaises(ValueError) as e: board.event_from(a, [r, c, sub, n])
        self.assertIn('already submitted', str(e.exception)); self.assertIn(f"--reply-to {sub['event_id']}", str(e.exception))
        self.assertNotIn('name exactly', str(e.exception))


class ClosedRequest(unittest.TestCase):
    def test_release_after_the_close_says_nothing_is_left_to_release(self):
        r, c, sub = tb.chain(); acc = tb.event('accept', 3, reply=sub); rel = tb.event('release', 4, reply=c)
        self.assertIn('nothing to release', board.reduce_workflow([r, c, sub, acc, rel], tb.NOW)['errors'][0])

    def test_a_late_note_reaches_the_inbox_of_both_sides(self):
        r, c, sub = tb.chain(); acc = tb.event('accept', 3, reply=sub); late = tb.event('note', 4); late['summary'] = 'できなかった'
        now = tb.NOW + dt.timedelta(hours=1)
        lines = lambda evs, me, at=now: board.late_notes(board.view.derive(evs, at), me, at)
        requester = {'agent': 'claude', 'session_id': 'claude-session-001'}
        self.assertIn('できなかった', '\n'.join(lines([r, c, sub, acc, late], requester)))
        self.assertEqual(lines([r, c, sub, acc, late], {'agent': 'codex', 'session_id': 'codex-session-001'}), [])   # its own note
        self.assertEqual(lines([r, c, sub, acc, late], {'agent': 'claude', 'session_id': 'someone-else'}), [])
        self.assertEqual(lines([r, c, sub, acc, late], requester, now + dt.timedelta(hours=board.LATE_NOTE_H)), [])
        many = [tb.event('note', 4 + i) for i in range(board.LATE_NOTE_MAX + 3)]
        shown = lines([r, c, sub, acc, *many], requester)
        self.assertEqual(len(shown), board.LATE_NOTE_MAX + 1); self.assertIn(many[-1]['event_id'], shown[0]); self.assertIn('ほか 3 件', shown[-1])
        early = tb.event('note', 3); early['event_id'] += '1'
        self.assertEqual(lines([r, c, early, sub, acc], requester), [])                                               # written before the close


class ReceiptWarnings(unittest.TestCase):
    """accept warns, and still accepts: a submission that left questions taken as having none, a check done only by hand."""
    CFG = {'accept_review_form': {'rule': 'rules.md#review'}}

    def warned(self, summary, checked):
        r, c, sub = tb.chain()
        sub['summary'] = summary
        a = argparse.Namespace(command='accept', request=r['event_id'], reply_to=sub['event_id'], root=None, agent='claude',
                               session='claude-session-001', session_name=None, checked=[checked], verdict=['none: no conclusion'],
                               decided=[], owner_ruling=[], no_questions=True, leftover=[], self_review=None)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            text = board.review_form(a, [r, c, sub], self.CFG, {'details': None})
        self.assertIn('review-questions: none', text)
        return err.getvalue()

    def test_a_question_left_in_the_summary(self):
        self.assertIn('決めてもらうことが書いてある', self.warned('直した。 名前は依頼元に決めてもらう点', 'ran a.py → ok'))
        self.assertEqual(self.warned('直した', 'ran a.py → ok'), '')

    def test_a_check_done_only_by_hand(self):
        self.assertIn('手や頭での計算だけ', self.warned('直した', '手で計算して一致'))


class ReviewWords(unittest.TestCase):
    def test_the_refusal_names_the_word_and_the_path_it_sits_in(self):
        self.assertEqual(board.review_words('規則は `a/b.md#review-desk` のとおり、 査読を頼む'), [('review', '`a/b.md#review-desk`'), ('査読を頼む'[:2], '')])
        a = argparse.Namespace(review_target=None, not_blind=False, agent='claude', summary='係を立てる (rules.md#review-desk)', acceptance='x', reference=[])
        with self.assertRaises(ValueError) as e: board.check_review_target(a)
        self.assertIn('当たった語 = 「review」 (path の中 = rules.md#review-desk)', str(e.exception))
        self.assertIn('--not-blind', str(e.exception))


class TooManyDeliverables(unittest.TestCase):
    def test_the_refusal_gives_the_limit_and_a_way_on(self):
        sub = tb.event('submit', 2, reply=tb.event('claim', 1))
        most = tb.SCHEMA['properties']['deliverables']['maxItems']
        sub['deliverables'] = [f'c/{i}.py' for i in range(most)]
        self.assertEqual([e for e in tb.errors(sub, tb.SCHEMA) if 'deliverables' in e], [])
        sub['deliverables'].append('c/last.py')
        said = '; '.join(e for e in tb.errors(sub, tb.SCHEMA) if 'deliverables' in e)
        self.assertIn(f'({most + 1}, at most {most})', said); self.assertIn('go up in parts', said)


class InitCommand(unittest.TestCase):
    def test_the_install_line_carries_the_board_item(self):
        with tempfile.TemporaryDirectory() as t:
            top = Path(t).resolve() / 'proj'
            subprocess.run(['git', 'init', '-q', '-b', 'main', str(top)], check=True)
            p = subprocess.run([sys.executable, str(board.ENGINE / 'board.py'), 'init', '--root', str(top / 'board'), '--audience', 'collaborators',
                                '--encryption', 'none', '--sources', 'proj'], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("--item 'board board AI_COLLABORATION_DIR -- ", p.stdout)
            self.assertLess(p.stdout.index("--item 'repo "), p.stdout.index("--item 'board "))


if __name__ == '__main__':
    unittest.main()
