"""A successor role may take the reviewer role of a request whose reviewer is one native window gone quiet, only after
its own notice and the waits; a reviewer that answers keeps the role (CONTRACT.md#reviewer-takeover). The reducer also
keeps the last claim, the last release and the withdrawal, which the closing check reads."""
import datetime as dt
import unittest

import board
import board_config as bc
import test_board as tb
from board_workflow import reduce_workflow, TAKEOVER_NOTICE_PREFIX

DESK = {'agent': 'claude', 'session_id': 'role-fixture-desk'}


def at(e, hours):
    """Move an event to NOW + hours (the id keeps its sequence number, so ids stay distinct)."""
    t = tb.NOW + dt.timedelta(hours=hours)
    e['created_at'] = board.view.iso_z(t)
    e['event_id'] = board.view.compact(t) + e['event_id'][16:]
    return e


def state(events, hours=0.01):
    return reduce_workflow(events, tb.NOW + dt.timedelta(hours=hours))


class ReviewerTakeover(unittest.TestCase):
    """The reviewer is the requesting native window (claude-session-001, the fixture's requester)."""

    def base(self):
        r, c, sub = tb.chain()
        return [r, c, sub]

    def note(self, seq, hours, actor=DESK):
        n = tb.event('note', seq, agent=actor['agent'])
        n['actor']['session_id'] = actor['session_id']
        return at(n, hours)

    def takeover(self, seq, hours, notice, actor=DESK, target=None):
        h = tb.event('handover', seq, agent=actor['agent'])
        h['actor']['session_id'] = actor['session_id']
        h.update(target=target or actor, handover_role='reviewer', reply_to=self.base()[0]['event_id'])
        if notice:
            h['details'] = TAKEOVER_NOTICE_PREFIX + notice['event_id']
        return at(h, hours)

    def test_quiet_native_reviewer_is_taken_over_after_notice_and_waits(self):
        events = self.base()
        n = self.note(3, 24.4)
        events += [n, self.takeover(4, 25, n)]
        w = state(events, 25.1)
        self.assertEqual(w['errors'], [])
        self.assertEqual(w['reviewer'], DESK)
        acc = at(tb.event('accept', 5, agent='claude', reply=events[2]), 25.2)
        acc['actor']['session_id'] = DESK['session_id']
        self.assertEqual(state(events + [acc], 25.3)['status'], 'accepted')

    def refused(self, events, text):
        w = state(events, 30)
        self.assertTrue(any(text in e for e in w['errors']), w['errors'])
        self.assertEqual(w['reviewer']['session_id'], 'claude-session-001')

    def test_too_soon_after_the_notice(self):
        n = self.note(3, 24.4)
        self.refused(self.base() + [n, self.takeover(4, 24.5, n)], 'wait 30 minutes')

    def test_reviewer_who_answers_keeps_the_role(self):
        n = self.note(3, 24.4)
        answer = self.note(4, 24.6, actor={'agent': 'claude', 'session_id': 'claude-session-001'})
        self.refused(self.base() + [n, answer, self.takeover(5, 25, n)], 'posted after the takeover notice')

    def test_not_quiet_long_enough(self):
        n = self.note(3, 1)
        self.refused(self.base() + [n, self.takeover(4, 2, n)], 'less than 24 hours')

    def test_posted_by_a_native_window_or_to_someone_else(self):
        n = self.note(3, 24.4, actor={'agent': 'claude', 'session_id': 'claude-session-777'})
        self.refused(self.base() + [n, self.takeover(4, 25, n, actor={'agent': 'claude', 'session_id': 'claude-session-777'})],
                     'successor role id')
        n = self.note(3, 24.4)
        self.refused(self.base() + [n, self.takeover(4, 25, n, target={'agent': 'claude', 'session_id': 'role-elsewhere'})],
                     'posting role itself')

    def test_notice_must_be_the_takers_own_note(self):
        n = self.note(3, 24.4, actor={'agent': 'claude', 'session_id': 'role-other-desk'})
        self.refused(self.base() + [n, self.takeover(4, 25, n)], 'earlier note on this request by the same role')

    def test_without_a_notice_it_is_the_old_refusal(self):
        self.refused(self.base() + [self.takeover(3, 25, None)], 'only current reviewer or owner can hand over a request')

    def test_a_role_reviewer_needs_no_takeover(self):
        r, c, sub = self.base()
        h = at(tb.event('handover', 3, agent='claude', reply=r), 0.1)
        h.update(target={'agent': 'claude', 'session_id': 'role-standing-desk'}, handover_role='reviewer')
        n = self.note(4, 24.4)
        w = state([r, c, sub, h, n, self.takeover(5, 25, n)], 30)
        self.assertTrue(any('role id' in e for e in w['errors']), w['errors'])
        self.assertEqual(w['reviewer']['session_id'], 'role-standing-desk')

    def test_board_config_lists_the_successor_roles(self):
        base = {'board_format': 1, 'name': 'x', 'audience': 'owner', 'encryption': 'none'}
        self.assertEqual(bc.validate(dict(base, reviewer_takeover={'roles': ['role-a-desk'], 'rule': 'x'}))
                         ['reviewer_takeover']['roles'], ['role-a-desk'])
        with self.assertRaises(ValueError):
            bc.validate(dict(base, reviewer_takeover={'roles': ['0123abcd-native']}))


class ClosingFacts(unittest.TestCase):
    """What the closing check reads after a release and a withdrawal."""

    def test_last_claim_release_and_withdrawal_are_kept(self):
        r, c, _ = tb.chain()
        rel = tb.event('release', 2, reply=c)
        rel['references'] = ['20990101T000009Z-claude-0000aa']
        ab = tb.event('abandoned', 3, reply=r)
        w = state([r, c, rel, ab])
        self.assertEqual((w['status'], w['claim']), ('abandoned', None))
        self.assertEqual((w['last_claim'] or {}).get('event_id'), c['event_id'])
        self.assertEqual((w['last_release'] or {}).get('references'), ['20990101T000009Z-claude-0000aa'])
        self.assertEqual((w['withdrawal'] or {}).get('event_id'), ab['event_id'])


if __name__ == '__main__':
    unittest.main()
