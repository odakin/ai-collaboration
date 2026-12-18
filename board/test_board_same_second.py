"""A request and the reviewer handover posted with it carry the same second, and their ids end in random characters: a
reader that sorts by (created_at, event_id) must get the state the board gets in commit order (board_workflow.request_first)."""
import datetime as dt
import unittest

import test_board as tb
from board_workflow import reduce_workflow, request_first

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


if __name__ == '__main__':
    unittest.main()
