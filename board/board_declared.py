#!/usr/bin/env python3
"""Tell a window, at commit time, that a file it commits is declared by another window (`touch`), and who holds it. --selftest.

A declaration (CONTRACT.md#path-touches) only helps a window that looks. Measured: a window committed one line of a file
another desk had declared two hours earlier, without having asked `touching`; asking is one command, and it was forgotten
on the first day the rule stood. So the check runs where the commit is made (claude-config scripts/foreign-hunk-check.py,
which already works out the files of a `git commit`) and calls `check` here.

    python3 board_declared.py --me <window id> <file> ...      # exit 1 = somebody else holds one of them
    check(files, me, roots=None, now=None) -> [Hit]            # for the hook

What it reads: the working copy of each board (AGENT_BOARD_ROOT, else every board directly below the workspace), only the
events whose file name falls in the last HOURS hours, in the thread directories changed since then. On a board of 24,000
events that is a few hundred small files; `board.py touching` reads the whole board (over a second).

Whose declaration it is: the declaring actor's session id, the 8 characters its name starts with, or, for a role id, the
windows whose posts under that role carry them in the name (looked for up to DAYS back: a window that works for longer
than HOURS wrote its claim before that). A role whose window cannot be told is reported as such. A window's own declaration and one older than HOURS never come back. The first declarer holds a path, as in `touching`.

The hook stops only between two desks (two `build-desk` roles: they agreed that the first to declare writes; `Hit.desks`)
and not for a short addition to a record or an index (RECORD, at most SHORT changed lines), which any window may write.
Everything else is a notice. Replayed over one month (8,451 commits of a known window, each at its own time): 91 met
another window's declaration, most of them one window's many commits of one file; 3 were between desks, and in all 3 two
desks did write the same file. Median 0.02 s.

Fail-open: a board that cannot be read (locked, no events) gives no hit.
"""
from __future__ import annotations

import datetime as dt
import glob
import hashlib
import json
import os
import re
import sys
import time
from typing import NamedTuple

HOURS = 12
DAYS = 7
SHORT = 6
NONE = "(none)"
RECORD = re.compile(r"(^|/)(SESSION[^/]*|README|CLAUDE|AGENTS)\.md$|(^|/)todo/|\.ya?ml$|(^|/)SESSION-archive/")
DESK = re.compile(r"(^|-)build-desk(-|$)")
ID8 = re.compile(r"([0-9a-f]{8})(?![0-9a-f])")


class Hit(NamedTuple):
    path: str       # <repo>/<path>
    declared: str   # the declared path that covers it
    holder: str     # the declaring session id or role
    name: str       # the name it posted under
    windows: tuple  # the window ids known for it (empty = cannot be told)
    since: str
    thread: str
    desks: bool     # both sides are desks


def workspace() -> str:
    return os.path.realpath(os.environ.get("BOARD_WORKSPACE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def boards(ws: str) -> list[str]:
    env = os.environ.get("AGENT_BOARD_ROOT")
    if env:
        return [os.path.expanduser(env)]
    return sorted(os.path.dirname(p) for p in glob.glob(os.path.join(ws, "*", "board.json")))


def recent(root: str, cut: str, since: float, end: str = "9") -> list[dict]:
    """The events of the last hours (up to `end`), by file name; only their thread directories are listed."""
    out = []
    try:
        projects = [p.path for p in os.scandir(os.path.join(root, "events")) if p.is_dir()]
    except OSError:
        return []
    for p in projects:
        for th in os.scandir(p):
            if not th.is_dir() or th.stat().st_mtime < since:
                continue
            for f in os.scandir(th.path):
                if f.name.endswith(".json") and cut <= f.name[:16] <= end:
                    try:
                        with open(f.path, encoding="utf-8") as fh:
                            out.append(json.load(fh))
                    except (OSError, ValueError):
                        continue
    return sorted(out, key=lambda e: str(e.get("created_at", "")))


def overlaps(a: str, b: str) -> bool:
    a, b = a.rstrip("/"), b.rstrip("/")
    return a == b or a.startswith(b + "/")


def covers(declared: str, path: str) -> bool:
    """The declared path is the file or a directory above it. A file the board must not name is declared by a hash of its path (board.py norm_touch)."""
    if declared.startswith("h:"):
        return declared[2:] == hashlib.sha256(path.encode()).hexdigest()[:16]
    return overlaps(path, declared)


def windows_of(root: str, project: str, sid: str, end: str) -> set:
    """The windows that posted under a role in the DAYS days before `end`. Read only when a declaration of that role was met and
    its recent posts do not say: a window that works for longer than HOURS wrote its claim before that."""
    cut = (dt.datetime.strptime(end, "%Y%m%dT%H%M%SZ") - dt.timedelta(days=DAYS)).strftime("%Y%m%dT%H%M%SZ")
    out: set = set()
    needle = json.dumps(sid)
    for f in glob.glob(os.path.join(glob.escape(root), "events", project, "*", "*.json")):
        if cut <= os.path.basename(f)[:16] <= end:
            try:
                with open(f, encoding="utf-8") as fh:
                    raw = fh.read()
                a = (json.loads(raw).get("actor") or {}) if needle in raw else {}
            except (OSError, ValueError):
                continue
            m = ID8.match(str(a.get("task") or "")) if a.get("session_id") == sid else None
            if m:
                out.add(m.group(1))
    return out


def rel(path: str, ws: str) -> str | None:
    p = os.path.realpath(os.path.expanduser(path))
    return os.path.relpath(p, ws) if p.startswith(ws + os.sep) else None


def check(files, me: str, roots=None, now: float | None = None, ws: str | None = None) -> list[Hit]:
    ws = os.path.realpath(ws) if ws else workspace()
    now = time.time() if now is None else now
    since = now - HOURS * 3600
    cut, end = (dt.datetime.fromtimestamp(x, dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") for x in (since, now))
    me8 = (me or "")[:8]
    want = [q for q in (rel(f, ws) for f in files) if q]
    hits: dict[str, Hit] = {}
    for root in (boards(ws) if roots is None else roots):
        events = recent(root, cut, since, end)
        windows: dict[str, set] = {}
        held: dict[tuple, dict] = {}
        for e in events:
            a = e.get("actor") or {}
            sid, name = str(a.get("session_id") or ""), str(a.get("task") or "")
            ids = windows.setdefault(sid, set())
            for text in (name, sid):
                m = ID8.match(text)
                if m:
                    ids.add(m.group(1))
            if e.get("kind") == "note" and e.get("touches"):
                k = (a.get("agent"), sid, (e.get("project") or {}).get("key"), e.get("thread_id"))
                old = held.get(k, {}).get("paths", {})
                held[k] = {"name": name, "paths": {p: old.get(p, e["created_at"]) for p in e["touches"] if p != NONE}}
        for (_, sid, project, _), v in held.items():
            if not windows.get(sid) and any(covers(d, q) for d in v["paths"] for q in want):
                windows[sid] = windows_of(root, str(project), sid, end)
        my_roles = {s for s, ids in windows.items() if me8 and me8 in ids}
        desk_windows = {i for s, ids in windows.items() if DESK.search(s) for i in ids}
        best: dict[str, tuple] = {}
        for (agent, sid, project, thread), v in held.items():
            for d, at in v["paths"].items():
                for q in want:
                    if covers(d, q) and (q not in best or at < best[q][0]):
                        best[q] = (at, sid, v["name"], d, f"{project}/{thread}")
        for q, (at, sid, name, d, thread) in best.items():
            if sid in my_roles or q in hits:
                continue
            desks = me8 in desk_windows and bool(DESK.search(sid) or windows.get(sid, set()) & desk_windows)
            hits[q] = Hit(q, d, sid, name, tuple(sorted(windows.get(sid, ()))), at, thread, desks)
    return [hits[q] for q in want if q in hits]


def is_record(path: str) -> bool:
    return bool(RECORD.search(path))


def message(hits: list[Hit], stop: bool) -> str:
    rows = []
    for h in hits[:6]:
        who = f"窓 {h.windows[0]}" if h.windows else "窓の id は記録から分からない"
        rows.append(f"  - {h.path} = {h.holder} ({who}) が {h.since[:16]}Z に宣言 ({h.thread})")
    more = f"\n  … ほか {len(hits) - 6} 件" if len(hits) > 6 else ""
    todo = ("先に宣言した書記所が書く = この commit は止めた。 変える中身を相手に SendMessage で渡すか、 相手が手放すまで待つ "
            "(board.py touching --path <repo>/<file> --wait を背景で)。 相手と話が付いているなら、 同じ command を打ち直すと通る。"
            if stop else
            "止めてはいない。 相手が file の全文で候補を作っていると、 この commit で古くなる = commit した後に、 "
            "変えた所と commit を相手に SendMessage で 1 通知らせる。")
    return ("[board-declared] この commit の file を、 ほかの窓が掲示板で宣言している:\n" + "\n".join(rows) + more + "\n" + todo)


def selftest() -> int:
    import tempfile
    bad = []

    def ok(name, cond):
        print(("ok   " if cond else "FAIL ") + name)
        if not cond:
            bad.append(name)

    now = 1_800_000_000.0

    def stamp(hours_ago):
        return dt.datetime.fromtimestamp(now - hours_ago * 3600, dt.timezone.utc)

    with tempfile.TemporaryDirectory() as t:
        ws = os.path.realpath(t)
        root = os.path.join(ws, "bd")
        os.makedirs(os.path.join(ws, "repo", "conventions"))

        def ev(hours_ago, sid, name, touches=None, thread="t1", kind="note"):
            at = stamp(hours_ago)
            d = os.path.join(root, "events", "p", thread)
            os.makedirs(d, exist_ok=True)
            n = len(os.listdir(d))
            with open(os.path.join(d, f"{at.strftime('%Y%m%dT%H%M%SZ')}--x{n}.json"), "w", encoding="utf-8") as f:
                json.dump({"kind": kind, "created_at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "thread_id": thread, "project": {"key": "p"},
                           "actor": {"agent": "claude", "session_id": sid, "task": name}, "touches": touches or []}, f)
            os.utime(d, (now, now))

        def run(files, me):
            return check([os.path.join(ws, f) for f in files], me, roots=[root], now=now, ws=ws)

        A, B = "role-p-build-desk", "role-p-build-desk-2"
        ev(3, A, "aaaaaaaa (opus)", kind="claim")
        ev(3, B, "bbbbbbbb (opus)", kind="claim")
        ev(2, A, "aaaaaaaa (opus)", ["repo/conventions/x.md", "repo/dir"])
        f = "repo/conventions/x.md"
        h = run([f], "bbbbbbbb-1111")
        ok("another desk's declaration is found, with its window", len(h) == 1 and h[0].holder == A and h[0].windows == ("aaaaaaaa",) and h[0].desks)
        ok("one's own declaration does not come back", run([f], "aaaaaaaa-1111") == [])
        ok("a window that is no desk is told, not as desk against desk", [x.desks for x in run([f], "cccccccc-1")] == [False])
        ok("a declared directory covers its files", [x.declared for x in run(["repo/dir/a.py"], "bbbbbbbb")] == ["repo/dir"])
        ok("another file, and a name that only begins alike, are free", run(["repo/conventions/xy.md", "repo/dirt/a"], "bbbbbbbb") == [])
        ok("a file outside the workspace is not looked up", check(["/etc/hosts"], "bbbbbbbb", roots=[root], now=now, ws=ws) == [])
        ev(1.6, "aaaaaaaa-1111-2222", "some title", ["repo/by-id.md"], thread="t8")
        ok("a desk that declares under its window id is a desk all the same", [x.desks for x in run(["repo/by-id.md"], "bbbbbbbb")] == [True] and [x.desks for x in run(["repo/by-id.md"], "cccccccc")] == [False])
        ev(1.6, "cccccccc-1111-2222", "another title", ["repo/no-desk.md"], thread="t8")
        ok("a declaration by a window that is no desk does not stop a desk", [x.desks for x in run(["repo/no-desk.md"], "bbbbbbbb")] == [False])
        ev(1.5, B, "bbbbbbbb (opus)", [f], thread="t2")
        ok("the first declarer holds the file although the second declared it too", [x.holder for x in run([f], "bbbbbbbb")] == [A] and run([f], "aaaaaaaa") == [])
        ev(1, A, "workflow", [NONE])
        ok("released: the next declarer holds it", run([f], "bbbbbbbb") == [] and [x.holder for x in run([f], "aaaaaaaa")] == [B])
        ev(1, "role-p-other", "workflow", ["repo/only.md"], thread="t3")
        ev(30, "role-p-long", "eeeeeeee (opus)", thread="t5", kind="claim")
        ev(1, "role-p-long", "workflow", ["repo/long.md"], thread="t6")
        ok("a window that has worked for longer than that is still known by its claim", run(["repo/long.md"], "eeeeeeee-2") == [] and [x.windows for x in run(["repo/long.md"], "bbbbbbbb")] == [("eeeeeeee",)])
        ev(1, A, "aaaaaaaa (opus)", ["h:" + hashlib.sha256(b"repo/closed.md").hexdigest()[:16]], thread="t7")
        ok("a file declared by its hash only is found", [x.path for x in run(["repo/closed.md", "repo/closed.mdx"], "bbbbbbbb")] == ["repo/closed.md"])
        ok("what was declared after the time asked about does not count", check([os.path.join(ws, "repo/closed.md")], "bbbbbbbb", roots=[root], now=now - 2 * 3600, ws=ws) == [])
        ok("a role whose window is unknown is reported as unknown", [x.windows for x in run(["repo/only.md"], "bbbbbbbb")] == [()])
        ev(HOURS + 1, "role-p-old", "dddddddd (opus)", ["repo/old.md"], thread="t4")
        ok("a declaration past its time does not count", run(["repo/old.md"], "bbbbbbbb") == [])
        ok("no board, no hit", check([os.path.join(ws, f)], "bbbbbbbb", roots=[os.path.join(ws, "none")], now=now, ws=ws) == [])
        ok("records and rules are told apart", is_record("repo/SESSION.md") and is_record("repo/todo/a.yaml") and not is_record(f))
        ok("the message names the holder, the window and the next step", all(s in message(run([f], "aaaaaaaa"), True) for s in (B, "bbbbbbbb", "SendMessage", "止めた")))
    print("selftest:", "FAIL " + str(len(bad)) if bad else "ALL PASS")
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--selftest"]:
        return selftest()
    me = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CODEX_THREAD_ID") or ""
    if "--me" in argv:
        i = argv.index("--me")
        me = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    if not argv:
        print(__doc__.split("\n\n")[2])
        return 2
    hits = check(argv, me)
    print(message(hits, False) if hits else "ほかの窓の宣言は無い")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
