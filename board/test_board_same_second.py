"""A request and the reviewer handover posted with it carry the same second, and their ids end in random characters: a
reader that sorts by (created_at, event_id) must get the state the board gets in commit order (board_workflow.request_first).
The same holds for a claim, the submission that answers it and the acceptance, when they carry one second (replies_after)."""
import datetime as dt
import itertools
import unittest

import test_board as tb
from board_review_routes import chronological
from board_workflow import reduce_workflow, replies_after, request_first

DESK = {'agent': 'claude', 'session_id': 'role-fixture-desk'}


class SameSecond(unittest.TestCase):
    def case(self):
        r, c, sub = tb.chain()
        hand = tb.event('handover', 9, agent=r['actor']['agent'])
        hand['actor'] = dict(r['actor'])
        hand.update(created_at=r['created_at'], request_id=r['event_id'], reply_to=r['event_id'],
                    handover_role='reviewer', target=DESK)
        done = tb.event('accept', 8, agent='claude')
        done['actor']['session_id'] = DESK['session_id']
        done.update(request_id=r['event_id'], reply_to=sub['event_id'])
        return r, hand, c, sub, done

    def state(self, events):
        s = reduce_workflow(events, tb.NOW + dt.timedelta(hours=1))
        return s['status'], (s['reviewer'] or {}).get('session_id'), s['errors']

    def test_either_order_within_the_second_gives_one_state(self):
        r, hand, *rest = self.case()
        self.assertEqual(self.state([r, hand, *rest]), ('accepted', DESK['session_id'], []))
        self.assertEqual(self.state([hand, r, *rest]), ('accepted', DESK['session_id'], []))

    def test_an_event_of_an_earlier_second_is_not_moved(self):
        r, hand, *rest = self.case()
        early = dict(hand, created_at='2000-01-01T00:00:00Z')
        self.assertEqual(request_first([early, r]), [early, r])
        self.assertIn('request missing', self.state([early, r, *rest])[2][0])

    def test_the_rest_keeps_its_order(self):
        r, hand, c, sub, _ = self.case()
        other = dict(hand, event_id='other')
        self.assertEqual(request_first([c, hand, other, r, sub]), [c, r, hand, other, sub])
        self.assertEqual(request_first([r, hand, c]), [r, hand, c])

    def test_what_does_not_name_the_request_still_comes_after_it(self):
        r, hand, c, sub, done = self.case()
        c = dict(c, created_at=r['created_at'], reply_to=None)
        want = self.state([r, c, sub])
        self.assertEqual((want[0], want[2]), ('submitted', []))
        self.assertEqual(self.state([c, r, sub]), want)

    def one_second(self, *ids):
        """request, then claim, submission and acceptance in one second, under the event-id endings given."""
        r, c, sub = tb.chain()
        done = tb.event('accept', 8, agent='claude')
        at = sub['created_at']
        for e, end in zip((c, sub, done), ids):
            e.update(event_id=f'{c["event_id"][:-6]}{end}', created_at=at, request_id=r['event_id'])
        sub['reply_to'], done['reply_to'] = c['event_id'], sub['event_id']
        done['actor'] = dict(r['actor'])
        return r, c, sub, done

    def test_a_submission_of_the_claims_second_stays(self):
        r, c, sub, _ = self.one_second('ffffff', '000000', '888888')
        self.assertEqual([e['kind'] for e in chronological([r, c, sub])], ['request', 'submit', 'claim'])   # what the ids give
        s = reduce_workflow(chronological([r, c, sub]), tb.NOW + dt.timedelta(hours=1))
        self.assertEqual((s['status'], s['errors']), ('submitted', []))

    def test_every_order_within_the_second_gives_one_state(self):
        r, *rest = self.one_second('111111', '222222', '333333')
        want = self.state([r, *rest])
        self.assertEqual((want[0], want[2]), ('accepted', []))
        for order in itertools.permutations(rest):
            self.assertEqual(self.state([r, *order]), want, [e['kind'] for e in order])
            self.assertEqual(replies_after([r, *order]), [r, *rest])

    def test_a_desk_that_renews_its_claim_within_the_second_stays_claimed(self):
        r, c, _ = tb.chain()
        free, again = tb.event('release', 5, reply=c), tb.event('claim', 6)
        free.update(created_at=again['created_at'], event_id=again['event_id'][:-6] + 'ffffff')
        again['event_id'] = again['event_id'][:-6] + '000000'
        self.assertEqual([e['kind'] for e in chronological([r, c, free, again])], ['request', 'claim', 'claim', 'release'])
        for order in ([free, again], [again, free]):
            s = reduce_workflow([r, c, *order], tb.NOW + dt.timedelta(hours=1))
            self.assertEqual((s['status'], (s['claim'] or {}).get('event_id'), s['errors']), ('working', again['event_id'], []))

    def test_a_release_of_the_claims_own_second_stays_behind_it(self):
        r, c, _ = tb.chain()
        free = dict(tb.event('release', 5, reply=c), created_at=c['created_at'])
        for order in ([c, free], [free, c]):
            self.assertEqual(replies_after([r, *order]), [r, c, free])
        other = dict(free, request_id='another-request', reply_to='another-claim')
        self.assertEqual(replies_after([c, other]), [c, other])

    def test_what_does_not_reply_within_the_second_is_not_moved(self):
        r, c, sub, done = self.one_second('111111', '222222', '333333')
        note = dict(tb.event('note', 7), created_at=c['created_at'], reply_to='somewhere-else')
        self.assertEqual(replies_after([r, note, sub, c, done]), [r, note, c, sub, done])
        later = dict(sub, created_at='2099-01-01T00:00:00Z')
        self.assertEqual(replies_after([later, c]), [later, c])
        loop = [dict(c, reply_to=sub['event_id']), sub]
        self.assertEqual(sorted(e['kind'] for e in replies_after(loop)), ['claim', 'submit'])
        self.assertEqual(replies_after([None, {}, c]), [None, {}, c])


if __name__ == '__main__':
    unittest.main()
