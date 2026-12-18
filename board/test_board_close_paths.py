"""Closing paths of a Codex worker window and of a quiet reviewer (CONTRACT.md#codex-worker-wrap-readiness). The reviewer takeover has its own tests (test_board_takeover.py).

- A request withdrawn by its reviewer or its requesting window settles the worker's wrap check; the worker cannot
  withdraw its own assignment to get out.
- Having made a request does not hold the requesting window; reviewing it, or being the one it waits on, does.
- A hold names the request, the window's part in it and the next move.
"""
import datetime as dt
import unittest

import board
import test_board as tb
from board_workflow import reduce_workflow

NATIVE = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
OTHER_NATIVE = 'bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee'
ROLE = {'agent': 'codex', 'session_id': 'role-fixture-worker'}
DESK = {'agent': 'claude', 'session_id': 'role-fixture-desk'}


def verify(prefix):
    return NATIVE if prefix == NATIVE[:8] else None


def as_worker(e, native=NATIVE):
    e['actor'].update(ROLE, task=f'{native[:8]} (gpt-6.2-sol)')
    return e


def at(e, hours):
    """Move an event to NOW + hours (the id keeps its sequence number, so ids stay distinct)."""
    t = tb.NOW + dt.timedelta(hours=hours)
    e['created_at'] = board.view.iso_z(t)
    e['event_id'] = board.view.compact(t) + e['event_id'][16:]
    return e


def state(events, hours=0.01):
    return reduce_workflow(events, tb.NOW + dt.timedelta(hours=hours))


class WithdrawnRequest(unittest.TestCase):
    def launch(self):
        r = tb.event('request', 0)
        r['assignee'] = ROLE
        c = as_worker(tb.event('claim', 1))
        return r, c

    def test_withdrawal_after_release_settles_the_worker(self):
        r, c = self.launch()
        rel = tb.event('release', 2, reply=c)
        rel['actor'].update(ROLE, task='workflow')   # measured: a release carried no native label, the claim did
        ab = tb.event('abandoned', 3, reply=r)
        w = state([r, c, rel, ab])
        self.assertEqual((w['status'], w['errors']), ('abandoned', []))
        self.assertIsNone(board.wrap_ready_error(w, [], ROLE, NATIVE, verify))
        self.assertIsNotNone(board.wrap_ready_error(w, [], ROLE, OTHER_NATIVE, lambda p: None))

    def test_a_withdrawal_that_names_a_successor_keeps_the_transfer_receipt(self):
        r, c = self.launch()
        successor = '20990101T000009Z-claude-0000aa'
        rel = as_worker(tb.event('release', 2, reply=c))
        rel['references'] = [successor]
        w = state([r, c, rel, tb.event('abandoned', 3, reply=r)])
        self.assertIsNotNone(board.wrap_ready_error(w, [], ROLE, NATIVE, verify))
        r, c = self.launch()
        ab = tb.event('abandoned', 2, reply=r)
        ab['references'] = [successor]
        self.assertIsNotNone(board.wrap_ready_error(state([r, c, ab]), [], ROLE, NATIVE, verify))

    def test_withdrawal_with_this_windows_claim_settles_it(self):
        r, c = self.launch()
        w = state([r, c, tb.event('abandoned', 2, reply=r)])
        self.assertIsNone(board.wrap_ready_error(w, [], ROLE, NATIVE, verify))

    def test_withdrawal_does_not_settle_another_windows_claim(self):
        r, _ = self.launch()
        c = as_worker(tb.event('claim', 1), OTHER_NATIVE)
        w = state([r, c, tb.event('abandoned', 2, reply=r)])
        self.assertIsNotNone(board.wrap_ready_error(w, [], ROLE, NATIVE, lambda p: OTHER_NATIVE if p == OTHER_NATIVE[:8] else None))

    def test_worker_cannot_withdraw_its_own_assignment(self):
        r, c = self.launch()
        ab = as_worker(tb.event('abandoned', 2, agent='codex', reply=r))
        w = state([r, c, ab])
        self.assertTrue(w['errors'])
        self.assertNotEqual(w['status'], 'abandoned')
        self.assertIsNotNone(board.wrap_ready_error(w, [], ROLE, NATIVE, verify))

    def test_own_turn_on_the_original_names_the_next_move(self):
        r, c = self.launch()
        c['lease_until'] = board.view.iso_z(tb.NOW + dt.timedelta(hours=1))
        w = state([r, c], hours=2)
        self.assertEqual(w['status'], 'stale')
        why = board.wrap_ready_error(w, [], ROLE, NATIVE, verify)
        self.assertIn('claim し直し', why)
        self.assertIn('submit', why)


class OtherDuties(unittest.TestCase):
    def accepted_original(self):
        r = tb.event('request', 0)
        r['assignee'] = ROLE
        c = as_worker(tb.event('claim', 1))
        sub = as_worker(tb.event('submit', 2, reply=c))
        return state([r, c, sub, tb.event('accept', 3, reply=sub)])

    def made_here(self, reviewer, status='submitted'):
        me = {'agent': 'codex', 'session_id': NATIVE}
        waiting = reviewer if status in {'submitted', 'blocked'} else {'agent': 'claude', 'session_id': 'claude-worker-9'}
        return {'status': status, 'errors': [], 'claim': None,
                'assigned_to': {'agent': 'claude', 'session_id': 'claude-worker-9'},
                'reviewer': reviewer, 'waiting_on': waiting,
                'submission': {'event_id': '20990101T000002Z-claude-000002'},
                'request': {'event_id': '20990101T000000Z-codex-000001', 'actor': me,
                            'project': {'key': 'fixture'}, 'thread_id': '2099-01-01-made-here'}}

    def test_a_request_made_here_and_reviewed_elsewhere_does_not_hold(self):
        w = self.made_here(DESK)
        self.assertIsNone(board.wrap_ready_error(self.accepted_original(), [w], ROLE, NATIVE, verify))

    def test_a_request_reviewed_here_holds_and_names_the_move(self):
        w = self.made_here({'agent': 'codex', 'session_id': NATIVE})
        why = board.wrap_ready_error(self.accepted_original(), [w], ROLE, NATIVE, verify)
        self.assertIn('20990101T000000Z-codex-000001', why)
        self.assertIn('fixture/2099-01-01-made-here', why)
        self.assertIn('この窓 = 検収役', why)
        self.assertIn('accept か revise', why)
        self.assertIn('handover --request 20990101T000000Z-codex-000001 --role reviewer', why)

    def test_a_request_waiting_on_this_role_holds(self):
        w = self.made_here(DESK, status='working')
        w.update(assigned_to=ROLE, waiting_on=ROLE)
        why = board.wrap_ready_error(self.accepted_original(), [w], ROLE, NATIVE, verify)
        self.assertIn('この窓 = 担当', why)

    def test_a_stale_assignment_elsewhere_names_reclaim(self):
        w = self.made_here(DESK, status='stale')
        w.update(assigned_to=ROLE, waiting_on=ROLE)
        why = board.wrap_ready_error(self.accepted_original(), [w], ROLE, NATIVE, verify)
        self.assertIn('claim し直し', why)


class AllDuties(unittest.TestCase):
    """A wrap reads every duty this window holds; the closing check keeps its first one (wrap_ready_error)."""
    accepted_original = OtherDuties.accepted_original
    made_here = OtherDuties.made_here

    def test_every_duty_is_listed_and_the_closing_check_keeps_the_first(self):
        reviewed = self.made_here({'agent': 'codex', 'session_id': NATIVE})
        waiting = self.made_here(DESK, status='working')
        waiting.update(assigned_to=ROLE, waiting_on=ROLE)
        waiting['request'] = dict(waiting['request'], event_id='20990101T000003Z-codex-000003', thread_id='2099-01-01-second')
        why, duties = board.wrap_readiness(self.accepted_original(), [reviewed, waiting], ROLE, NATIVE, verify)
        self.assertIsNone(why)
        self.assertEqual(len(duties), 2)
        self.assertIn('この窓 = 検収役', duties[0])
        self.assertIn('この窓 = 担当', duties[1])
        self.assertEqual(board.wrap_ready_error(self.accepted_original(), [reviewed, waiting], ROLE, NATIVE, verify), duties[0])

    def test_the_original_request_still_open_is_a_duty_and_the_others_follow(self):
        r = tb.event('request', 0)
        r['assignee'] = ROLE
        c = as_worker(tb.event('claim', 1))
        sub = as_worker(tb.event('submit', 2, reply=c))
        reviewed = self.made_here({'agent': 'codex', 'session_id': NATIVE})
        why, duties = board.wrap_readiness(state([r, c, sub]), [reviewed], ROLE, NATIVE, verify)
        self.assertIsNone(why)
        self.assertEqual(len(duties), 2)
        self.assertIn('正式受領の確認待ち', duties[0])
        self.assertEqual(board.wrap_ready_error(state([r, c, sub]), [reviewed], ROLE, NATIVE, verify), duties[0])

    def test_a_thread_that_cannot_be_matched_is_unread_not_a_duty(self):
        why, duties = board.wrap_readiness(self.accepted_original(), [], ROLE, OTHER_NATIVE, lambda p: None)
        self.assertIsNotNone(why)
        self.assertEqual(duties, [])
        why, duties = board.wrap_readiness(self.accepted_original(), [], ROLE, 'not-a-native-id', verify)
        self.assertIsNotNone(why)


if __name__ == '__main__':
    unittest.main()
