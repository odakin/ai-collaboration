"""The parent's closing check reads a Codex window's outbox (board_local_outbox.pending_for_window). A first attempt
that did not land, whose input was fixed and posted again by the same poster, is not unsent work; anything else that is
not on the board still is (measured: a window that had reposted a note with a corrected reference was kept open)."""
import json
from pathlib import Path
import tempfile
import unittest

import board_local_outbox as outbox

NATIVE = '01a90000-0000-7000-8000-000000000001'
ME = {'agent': 'codex', 'task': 'workflow', 'instance': 'codex@fixture', 'session_id': NATIVE}


def note(eid, at, **kw):
    return dict({'schema_version': 2, 'event_id': eid, 'created_at': at, 'kind': 'note', 'actor': dict(ME),
                 'project': {'key': 'p'}, 'thread_id': 't', 'request_id': '20990101T000000Z-claude-aaaaaa',
                 'summary': 'kept the probe beside the record', 'references': ['p@1', 'plans/x.md#part']}, **kw)


class Reposted(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / '.local/outbox').mkdir(parents=True)

    def saved(self, event, queued=False):
        d = self.root / '.local/outbox'
        (d / f"{event['event_id']}.json").write_text(json.dumps(event))
        if queued:
            (d / f"{event['event_id']}.queued").write_text('{"seq": 1}')

    def pending(self, published):
        return outbox.pending_for_window(self.root, published, NATIVE)

    def test_a_first_attempt_posted_again_is_not_pending(self):
        first = note('20990101T000100Z-codex-aaaa01', '2099-01-01T00:01:00Z')
        self.saved(first)
        again = note('20990101T000130Z-codex-aaaa02', '2099-01-01T00:01:30Z', references=['p@1', 'plans/x.md'])
        self.assertEqual(self.pending([again]), [])

    def test_a_claim_posted_again_with_a_later_lease_is_not_pending(self):
        first = note('20990101T000100Z-codex-aaaa01', '2099-01-01T00:01:00Z', kind='claim', lease_until='2099-01-01T02:01:00Z')
        self.saved(first)
        self.assertEqual(self.pending([dict(first, event_id='20990101T000200Z-codex-aaaa02', created_at='2099-01-01T00:02:00Z',
                                            lease_until='2099-01-01T02:02:00Z')]), [])

    def test_what_differs_or_may_still_land_stays_pending(self):
        first = note('20990101T000100Z-codex-aaaa01', '2099-01-01T00:01:00Z')
        later = dict(first, event_id='20990101T000130Z-codex-aaaa02', created_at='2099-01-01T00:01:30Z')
        cases = {
            'another summary': [dict(later, summary='kept the probe elsewhere')],
            'another poster': [dict(later, actor=dict(ME, instance='codex@other'))],
            'another request': [dict(later, request_id='20990101T000000Z-claude-bbbbbb')],
            'posted before it, not again': [dict(later, created_at='2099-01-01T00:00:30Z')],
            'nothing on the board': [],
        }
        self.saved(first)
        for why, published in cases.items():
            self.assertEqual(self.pending(published), [first['event_id']], why)
        self.saved(first, queued=True)
        self.assertEqual(self.pending([later]), [first['event_id']], 'its deliverer may still post it')

    def test_a_submit_keeps_its_own_stricter_check(self):
        first = note('20990101T000100Z-codex-aaaa01', '2099-01-01T00:01:00Z', kind='submit', deliverables=['x.md'])
        self.saved(first)
        later = dict(first, event_id='20990101T000130Z-codex-aaaa02', created_at='2099-01-01T00:01:30Z')
        self.assertEqual(self.pending([later]), [first['event_id']])


if __name__ == '__main__':
    unittest.main()
