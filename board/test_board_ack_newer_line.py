"""accept / revise refused for --ack-newer: the set to name comes first, on one line, so a refusal cut in the middle where
tool output is shown still says what to type (CONTRACT.md#accept-ack-newer; measured: a review desk posted three times)."""
import unittest

import board
import test_board as tb


class AckNewerLine(unittest.TestCase):
    def case(self):
        r, c, sub = tb.chain()
        notes = []
        for n, text in ((7, 'first line\nsecond line of a long note'), (8, 'another note')):
            e = tb.event('note', n, agent='claude')
            e['actor']['session_id'] = 'role-fixture-other'
            e.update(request_id=r['event_id'], summary=text)
            notes.append(e)
        poster = {'agent': 'claude', 'session_id': r['actor']['session_id']}
        return [r, c, sub, *notes], r, sub, poster, [e['event_id'] for e in notes]

    def refused(self, given):
        events, r, sub, poster, ids = self.case()
        with self.assertRaises(ValueError) as cm:
            board.ack_newer_lines('accept', events, r, sub['event_id'], poster, given)
        return str(cm.exception).splitlines(), ids

    def test_the_whole_set_comes_second_on_one_line(self):
        for given in ([], ['20990101T000000Z-claude-bogus1']):
            lines, ids = self.refused(given)
            self.assertEqual(lines[1], '  name exactly: ' + ' '.join(f'--ack-newer {i}' for i in ids), given)

    def test_a_summary_stays_on_its_line(self):
        lines, ids = self.refused([])
        self.assertTrue(any(ln.startswith(f'  not named: {ids[0]} ') and 'second line' in ln for ln in lines), lines)

    def test_the_right_set_still_passes(self):
        events, r, sub, poster, ids = self.case()
        self.assertEqual(len(board.ack_newer_lines('accept', events, r, sub['event_id'], poster, ids)), 2)


if __name__ == '__main__':
    unittest.main()
