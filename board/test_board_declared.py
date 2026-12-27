"""At commit time, a file that another window declared is named, one's own is not (board_declared.check). Runs on a small board
written into a temporary folder; the part's own self-test runs here too, so run-board-tests.py covers it."""
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_declared as bd  # noqa: E402

DESK, OTHER = "role-p-build-desk", "role-p-build-desk-2"


class Declared(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.ws = os.path.realpath(self.td.name)
        self.root, self.now, self.n = os.path.join(self.ws, "bd"), time.time(), 0
        self.post(3, OTHER, "bbbbbbbb (x)", kind="claim")

    def tearDown(self):
        self.td.cleanup()

    def post(self, hours_ago, role, name, touches=(), kind="note", thread="t"):
        at = dt.datetime.fromtimestamp(self.now - hours_ago * 3600, dt.timezone.utc)
        d = os.path.join(self.root, "events", "p", thread)
        os.makedirs(d, exist_ok=True)
        self.n += 1
        with open(os.path.join(d, f"{at:%Y%m%dT%H%M%SZ}--{self.n}.json"), "w", encoding="utf-8") as f:
            json.dump({"kind": kind, "created_at": f"{at:%Y-%m-%dT%H:%M:%SZ}", "thread_id": thread, "project": {"key": "p"},
                       "actor": {"agent": "claude", "session_id": role, "task": name}, "touches": list(touches)}, f)

    def ask(self, path, me):
        return bd.check([os.path.join(self.ws, path)], me, roots=[self.root], now=self.now, ws=self.ws)

    def test_another_desk_is_found(self):
        self.post(1, DESK, "aaaaaaaa (x)", ["repo/a.md"])
        self.assertEqual([(h.holder, h.windows, h.desks) for h in self.ask("repo/a.md", "bbbbbbbb-1")], [(DESK, ("aaaaaaaa",), True)])

    def test_own_declaration_is_silent(self):
        self.post(1, DESK, "aaaaaaaa (x)", ["repo/a.md"])
        self.assertEqual(self.ask("repo/a.md", "aaaaaaaa-1"), [])

    def test_a_desk_that_declares_by_its_window_id_is_a_desk(self):
        self.post(2, DESK, "aaaaaaaa (x)", kind="claim")
        self.post(1, "aaaaaaaa-1111", "a title", ["repo/a.md"])
        self.assertEqual([h.desks for h in self.ask("repo/a.md", "bbbbbbbb-1")], [True])

    def test_a_window_that_is_no_desk_stops_nobody(self):
        self.post(1, "cccccccc-1111", "a title", ["repo/a.md"])
        self.assertEqual([h.desks for h in self.ask("repo/a.md", "bbbbbbbb-1")], [False])

    def test_a_long_working_window_is_known(self):
        self.post(30, DESK, "aaaaaaaa (x)", kind="claim", thread="old")
        self.post(1, DESK, "workflow", ["repo/a.md"])
        self.assertEqual(self.ask("repo/a.md", "aaaaaaaa-1"), [])

    def test_a_hashed_declaration_is_found(self):
        self.post(1, DESK, "aaaaaaaa (x)", ["h:" + hashlib.sha256(b"repo/closed.md").hexdigest()[:16]])
        self.assertEqual(len(self.ask("repo/closed.md", "bbbbbbbb-1")), 1)

    def test_an_old_declaration_does_not_count(self):
        self.post(bd.HOURS + 1, DESK, "aaaaaaaa (x)", ["repo/a.md"])
        self.assertEqual(self.ask("repo/a.md", "bbbbbbbb-1"), [])

    def test_selftest(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = bd.selftest()
        self.assertEqual(code, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
