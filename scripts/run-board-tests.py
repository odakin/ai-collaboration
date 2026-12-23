#!/usr/bin/env python3
"""Run the board's whole test suite split by test class, several processes at once, and fail when a test was left out.

The suite (`board/test_*.py`) is slow in one process (each test builds repositories and runs the board's commands), so
windows that changed the board kept writing a throwaway splitter. One of them ran a single class and still ended with
exit 0 and a tidy summary (measured: `xargs -I` gave up on the second name). This runner therefore counts the tests
first and compares: the total that ran must equal the total the loader finds, or the run fails.

usage:
  run-board-tests.py [--board DIR] [--jobs N] [--logs DIR] [--timeout SECONDS] [NAME ...]
  run-board-tests.py --selftest

  --board DIR   the directory with test_*.py (default: ../board of this script). To test a candidate of a protected
                file, copy the repository without `.git`, link claude-config next to the copy, copy the candidate in,
                and name that copy's board/ here. Without that link `test_board_wrap_settlement` fails on an unchanged
                copy too (it reads claude-config scripts/lib/close_settlement.py, measured); a failing run says so.
  NAME          only the classes whose `module.Class` contains NAME (a substring), e.g. `CodexLaunch`
  --logs DIR    keep one log per class there (default: a temporary directory, kept only when something failed)

Exit 0 = every class passed and the counts agree; 1 = a failure, a timeout or a count that differs; 2 = nothing to run.
The environment is passed on, so `AGENT_BOARD_TRANSPORT=clone run-board-tests.py` runs the older transport. Only the
board cache is not: each class gets an empty one of its own (measured: tests that set none left the cache of every
fixture board in the user's ~/.cache/agent-board, a few per run).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

BOARD = Path(__file__).resolve().parents[1] / "board"
# Run in a child so that importing the board's modules does not touch this process: {"module.Class": tests, ...}
COUNT = """
import collections, json, sys, unittest
sys.path.insert(0, '.')
n = collections.Counter(); bad = []
def walk(s):
    for t in s:
        if isinstance(t, unittest.TestSuite): walk(t)
        elif type(t).__name__ == '_FailedTest': bad.append(str(t))
        else: n[type(t).__module__ + '.' + type(t).__qualname__] += 1
for m in sys.argv[1:]: walk(unittest.defaultTestLoader.loadTestsFromName(m))
print(json.dumps({'classes': n, 'bad': bad}))
"""


def count_tests(board: Path) -> dict[str, int]:
    modules = sorted(p.stem for p in board.glob("test_*.py"))
    if not modules:
        return {}
    p = subprocess.run([sys.executable, "-B", "-c", COUNT, *modules], cwd=board, capture_output=True, text=True)
    if p.returncode:
        raise SystemExit(f"cannot load the tests in {board}:\n{p.stderr[-2000:]}")
    got = json.loads(p.stdout.strip().splitlines()[-1])
    if got["bad"]:
        raise SystemExit("cannot load: " + ", ".join(got["bad"]))
    return got["classes"]


def run_class(board: Path, name: str, logs: Path, timeout: float) -> tuple[str, int, int, float, str]:
    """(name, exit code, tests that ran, seconds, the log's last lines)"""
    start, cache = time.time(), tempfile.mkdtemp(prefix="board-cache-")
    try:
        p = subprocess.run([sys.executable, "-B", "-m", "unittest", name], cwd=board, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout,
                           env=dict(os.environ, AGENT_BOARD_CACHE_DIR=cache))
        out, code = p.stdout, p.returncode
    except subprocess.TimeoutExpired as ex:
        got = ex.stdout or b""
        out, code = (got if isinstance(got, str) else got.decode(errors="replace")) + f"\ntimed out after {timeout:g} s", 124
    finally:
        shutil.rmtree(cache, ignore_errors=True)
    (logs / f"{name}.log").write_text(out, encoding="utf-8")
    ran = re.findall(r"^Ran (\d+) tests? in ", out, re.M)
    return name, code, int(ran[-1]) if ran else 0, time.time() - start, "\n".join(out.rstrip().splitlines()[-12:])


def say(text: str) -> None:
    print(text, flush=True)   # a failure shows at once in a background run's output file


def run(board: Path, jobs: int, logs: Path, timeout: float, names: list[str], out=say) -> int:
    want = {k: v for k, v in sorted(count_tests(board).items()) if not names or any(n in k for n in names)}
    if not want:
        out(f"no test class to run in {board}" + (f" matches {names}" if names else ""))
        return 2
    start, total, wrong = time.time(), 0, []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for name, code, ran, secs, tail in pool.map(lambda n: run_class(board, n, logs, timeout), want):
            total += ran
            if code or ran != want[name]:
                wrong.append(name)
                out(f"❌ {name}: exit {code}, ran {ran} of {want[name]} ({secs:.0f} s)\n{tail}\n")
    expected = sum(want.values())
    sibling = board.resolve().parents[1] / "claude-config"
    if wrong and not sibling.is_dir():
        out(f"⚠️ no {sibling} = the tested copy has no claude-config next to it; some tests read it. Link it there"
            f" (ln -s <claude-config> {sibling}) and run again before reading a failure as the change's")
    out(f"{'❌' if wrong else '✅'} {len(want)} classes, ran {total} of {expected} tests, {len(wrong)} with a problem"
        f" ({time.time() - start:.0f} s, {jobs} at once, {board})")
    return 1 if wrong or total != expected else 0


def selftest() -> int:
    def suite(files: dict[str, str], names=(), timeout=60.0, sibling=False):
        with tempfile.TemporaryDirectory() as td:
            board, logs, lines = Path(td) / "repo" / "board", Path(td) / "logs", []
            board.mkdir(parents=True); logs.mkdir()
            if sibling:
                (Path(td) / "claude-config").mkdir()
            for name, text in files.items():
                (board / name).write_text("import time, unittest\n" + text)
            code = run(board, 2, logs, timeout, list(names), out=lines.append)
            return code, "\n".join(lines), sorted(p.stem for p in logs.iterdir())
    ok = "class A(unittest.TestCase):\n    def test_1(self): pass\n    def test_2(self): pass\n"
    child = "class B(A):\n    def test_3(self): pass\n"   # inherited tests are counted where unittest runs them
    checks = []
    code, text, logs = suite({"test_x.py": ok + child, "test_y.py": ok})
    checks.append(("every class of every module runs once", code == 0 and "3 classes, ran 7 of 7" in text
                   and logs == ["test_x.A", "test_x.B", "test_y.A"]))
    code, text, _ = suite({"test_x.py": ok + "class F(unittest.TestCase):\n    def test_f(self): self.fail('the reason')\n"})
    checks.append(("a failure is an exit 1 with its log", code == 1 and "❌ test_x.F" in text and "the reason" in text))
    fails = {"test_x.py": "class F(unittest.TestCase):\n    def test_f(self): self.fail('the reason')\n"}
    checks.append(("a failing run names a missing claude-config, and a passing or complete copy does not",
                   "no claude-config next to it" in text and "next to it" not in suite(fails, sibling=True)[1]
                   and "next to it" not in suite({"test_x.py": ok})[1]))
    code, text, _ = suite({"test_x.py": ok + "class S(unittest.TestCase):\n    def test_s(self): time.sleep(30)\n"}, timeout=1.5)
    checks.append(("a timeout is a failure", code == 1 and "timed out" in text and "ran 0 of 1" in text))
    # a class that ends early with exit 0: the exit code alone says it passed, the count does not
    code, text, _ = suite({"test_x.py": "import os\nclass Q(unittest.TestCase):\n    def test_q(self): os._exit(0)\n    def test_r(self): pass\n"})
    checks.append(("fewer tests than the loader finds is a failure even with exit 0", code == 1 and "exit 0, ran 0 of 2" in text))
    code, text, logs = suite({"test_x.py": ok + child}, names=["x.B"])
    checks.append(("a name selects classes", code == 0 and logs == ["test_x.B"]))
    tmp = Path(tempfile.mkdtemp(prefix="board-tests-seen-"))
    own = ("import os, pathlib\nclass C(unittest.TestCase):\n    def test_c(self):\n"
           "        d = pathlib.Path(os.environ['AGENT_BOARD_CACHE_DIR']); self.assertEqual(os.listdir(d), [])\n"
           "        (d / 'x').write_text(''); pathlib.Path(%r).write_text(str(d))\n")
    code, text, _ = suite({f"test_{n}.py": own % str(tmp / n) for n in "xy"})
    dirs = {f.read_text() for f in tmp.iterdir()}
    checks.append(("each class has an empty board cache of its own, removed afterwards",
                   code == 0 and len(dirs) == 2 and not any(Path(d).exists() for d in dirs)))
    shutil.rmtree(tmp, ignore_errors=True)
    checks.append(("no match and no tests are not a pass", suite({"test_x.py": ok}, names=["nope"])[0] == 2 and suite({})[0] == 2))
    try:
        suite({"test_x.py": "import no_such_module_here\n"}); broken = False
    except SystemExit as ex:
        broken = "cannot load" in str(ex)
    checks.append(("a module that does not import stops the run", broken))
    for name, good in checks:
        print(("PASS " if good else "FAIL ") + name)
    return 0 if all(good for _, good in checks) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", metavar="NAME")
    ap.add_argument("--board", type=Path, default=BOARD)
    ap.add_argument("--jobs", type=int, default=max(2, min(6, (os.cpu_count() or 4) // 2)))
    ap.add_argument("--logs", type=Path)
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    logs = a.logs or Path(tempfile.mkdtemp(prefix="board-tests-"))
    logs.mkdir(parents=True, exist_ok=True)
    code = run(a.board.resolve(), max(1, a.jobs), logs, a.timeout, a.names)
    if code == 1 or a.logs:
        print(f"logs: {logs}")
    else:
        shutil.rmtree(logs, ignore_errors=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
