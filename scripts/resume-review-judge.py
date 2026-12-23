#!/usr/bin/env python3
"""Resume a headless review judge (claude -p) for its next round so that the owner can follow it in a terminal: `script` writes the bash script (same session, model and effort, read from the judge's own record), `show` turns the stream of events into one line per step. Never starts anything itself (--selftest)

Why: a judge that was started without a window (conventions/cold-eyes-isolation.md#headless-launch) prints nothing until
it ends, and a long round then looks the same as a dead one.  The second round is done by the same session
(#revised-target-second-round), so it cannot be moved into a window of the app; it can only be made readable where it
runs.  The start line has to repeat the model, the effort, the tools and the setting sources, because a resumed session
does not keep them; copied by hand from the notes of the first round, one of them is easily lost.

  script <sandbox> --prompt "<text>" --log-dir <dir> [--session <id>]
           Prints a bash script.  Save it outside the sandbox and run it in the terminal panel of the owner's app.
           - session: the only session recorded for that folder, or --session when there are several.
           - model and effort: those of the last answer in the record.  There is no option to change them: the round must
             be done by the same judge.  A record with more than one model stops the tool.
           - log dir: outside the sandbox (the judge must not find the requester's files).  It gets stream.jsonl (every
             event), run.err and exit.txt.
           - prompt: only the line that the recheck needs, "Read <round>/RECHECK-SPEC.md ... token = ...".
  show     Reads the stream-json events on stdin and prints: the start (model, session), the text of the judge, one line
           per tool call (name and target, never the result), and the end (outcome, number of turns, error text).

Two things this does not change:
  - The run is still not listed in the owner's app.  Ask the owner before starting it, as for every start without a
    window.  The script carries `claude -p` in plain sight, so that a check of such starts can see it; run it from the
    terminal panel, or through the check, and not around it.
  - The display is for the owner.  The requester does not read the judge's text while it runs (it would colour the
    receipt); to see whether it is alive, use inspect-review-sandbox.py status, which reads no text.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET_KEYS = ("description", "file_path", "url", "query", "pattern")
TOOLS = "Bash,Read,Write,Edit,Glob,Grep,WebFetch,WebSearch"
PEER_TOOLS = "ListAgents,SendMessage"          # #headless-peer-tools
UNSET = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR")


def fail(msg: str) -> "SystemExit":
    return SystemExit("stopped: " + msg)


def records(sandbox: Path, home: Path) -> list[Path]:
    """Transcripts of the sessions whose working folder is the sandbox."""
    name = "".join(c if c.isalnum() else "-" for c in str(sandbox))
    return sorted((home / ".claude" / "projects" / name).glob("*.jsonl"))


def judge(record: Path) -> tuple[str, str]:
    """(model, effort) of the judge, from its own answers."""
    models, effort = [], ""
    for line in record.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") != "assistant" or d.get("isSidechain"):
            continue
        m = (d.get("message") or {}).get("model") or ""
        if not m or m.startswith("<"):         # synthetic answers (errors) carry no model
            continue
        if m not in models:
            models.append(m)
        e = d.get("effort")
        effort = e if isinstance(e, str) and e else effort
    if not models:
        raise fail(f"no answer of a judge in {record}")
    if len(models) > 1:
        raise fail(f"the record has answers of more than one model {models}: this is not one judge")
    if not effort:
        raise fail(f"the record does not say the effort: {record}")
    return models[0], effort


def script(sandbox: Path, prompt: str, log_dir: Path, session: str = "", home: Path | None = None) -> str:
    home = home or Path.home()
    sandbox, log_dir = sandbox.expanduser().resolve(), log_dir.expanduser().resolve()
    if not (sandbox / "CLAUDE.md").is_file():
        raise fail(f"not a review sandbox (no CLAUDE.md): {sandbox}")
    if log_dir == sandbox or sandbox in log_dir.parents:
        raise fail("the log dir must be outside the sandbox")
    if not prompt.strip():
        raise fail("the prompt is empty")
    found = [r for r in records(sandbox, home) if not session or r.stem == session]
    if len(found) != 1:
        raise fail(f"{len(found)} sessions recorded for {sandbox}" + (f" with id {session}" if session else "")
                   + (": give --session, one of " + ", ".join(r.stem for r in found) if found else ""))
    model, effort = judge(found[0])
    q = shlex.quote
    raw = log_dir / "stream.jsonl"
    return "\n".join([
        "#!/bin/bash",
        "# The same judge, resumed for its next round: same session, model, effort, tools and setting sources.",
        f"mkdir -p {q(str(log_dir))} && cd {q(str(sandbox))} || exit 1",
        "echo 'The review judge is working. Its steps appear below. Stop it with Ctrl-C.'",
        "env " + " ".join("-u " + v for v in UNSET) + " \\",
        f"  claude -p --resume {q(found[0].stem)} --model {q(model)} --effort {q(effort)} \\",
        "  --setting-sources project --strict-mcp-config \\",
        f"  --allowedTools {q(TOOLS)} --disallowedTools {q(PEER_TOOLS)} \\",
        "  --output-format stream-json --verbose \\",
        f"  {q(prompt.strip())} \\",
        f"  < /dev/null 2> {q(str(log_dir / 'run.err'))} | tee {q(str(raw))} | python3 {q(str(Path(__file__).resolve()))} show",
        "code=${PIPESTATUS[0]}",
        f"echo \"exit: $code\" | tee {q(str(log_dir / 'exit.txt'))}",
        "exit $code",
        "",
    ])


def show(lines, out=None, clock=lambda: time.strftime("%H:%M")) -> None:
    out = out or sys.stdout

    def say(s: str) -> None:
        print(s, file=out, flush=True)

    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        kind = d.get("type")
        if kind == "system" and d.get("subtype") == "init":
            say(f"[{clock()}] start: model={d.get('model')} session={str(d.get('session_id'))[:8]}")
        elif kind == "assistant" and not d.get("parent_tool_use_id"):
            for c in (d.get("message") or {}).get("content") or []:
                if c.get("type") == "text" and c.get("text", "").strip():
                    say(f"\n[{clock()}] {c['text'].strip()}\n")
                elif c.get("type") == "tool_use":
                    given = c.get("input") or {}
                    target = next((str(given[k]) for k in TARGET_KEYS if given.get(k)), "")
                    say(f"[{clock()}]   {c.get('name')}: {' '.join(target.split())[:110]}")
        elif kind == "result":
            say(f"\n[{clock()}] end: {d.get('subtype')} turns={d.get('num_turns')}")
            if d.get("is_error") and d.get("result"):
                say(f"[{clock()}] error: {str(d['result'])[:500]}")


def selftest() -> int:
    bad = []

    def ok(cond, name):
        print(("  ok   " if cond else "  FAIL ") + name)
        if not cond:
            bad.append(name)

    def stops(f, word):
        try:
            f()
        except SystemExit as e:
            return word in str(e)
        return False

    with tempfile.TemporaryDirectory() as t:
        home = Path(t).resolve()
        sb = home / "rooms" / "case-1"
        sb.mkdir(parents=True)
        logs = home / "logs dir"
        ok(stops(lambda: script(sb, "p", logs, home=home), "not a review sandbox"), "a folder without CLAUDE.md is refused")
        (sb / "CLAUDE.md").write_text("rules")
        ok(stops(lambda: script(sb, "p", logs, home=home), "0 sessions"), "no recorded session is refused")
        proj = home / ".claude" / "projects" / "".join(c if c.isalnum() else "-" for c in str(sb))
        proj.mkdir(parents=True)

        def rec(name, *answers):
            rows = [{"type": "user", "message": {"content": "go"}}]
            rows += [{"type": "assistant", "effort": e, "message": {"model": m, "content": []}} for m, e in answers]
            (proj / f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")

        rec("aaaa", ("model-x", "xhigh"), ("<synthetic>", None), ("model-x", "xhigh"))
        s = script(sb, "Read round2/RECHECK-SPEC.md; it's \"yours\" $HOME", logs, home=home)
        ok("--resume aaaa --model model-x --effort xhigh" in s, "session, model and effort come from the record")
        ok("--setting-sources project" in s and "--disallowedTools ListAgents,SendMessage" in s, "the seal options are repeated")
        ok(subprocess.run(["bash", "-n"], input=s, text=True).returncode == 0, "the script is valid bash")
        ok("claude -p " in s, "the start is written in plain sight")
        # a stand-in for the command shows that the prompt and the exit status arrive unchanged
        fake = home / "bin"
        fake.mkdir()
        (fake / "claude").write_text("#!/bin/bash\nprintf '%s' \"${@: -1}\" > \"$FAKE_OUT\"\n"
                                     "echo '{\"type\":\"result\",\"subtype\":\"error\",\"num_turns\":3,\"is_error\":true,\"result\":\"limit\"}'\nexit 7\n")
        (fake / "claude").chmod(0o755)
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", FAKE_OUT=str(home / "got"), CLAUDECODE="1")
        r = subprocess.run(["bash", "-c", s], text=True, capture_output=True, env=env)
        ok((home / "got").read_text() == "Read round2/RECHECK-SPEC.md; it's \"yours\" $HOME", "the prompt arrives unchanged")
        ok(r.returncode == 7 and (logs / "exit.txt").read_text().strip() == "exit: 7", "the exit status is that of the judge")
        ok("end: error turns=3" in r.stdout and "error: limit" in r.stdout, "an error at the end is shown")
        ok((logs / "stream.jsonl").read_text().count("\n") == 1, "every event is kept in the log")
        ok(stops(lambda: script(sb, "p", sb / "logs", home=home), "outside the sandbox"), "a log dir in the sandbox is refused")
        ok(stops(lambda: script(sb, " ", logs, home=home), "prompt is empty"), "an empty prompt is refused")
        rec("bbbb", ("model-x", "max"))
        ok(stops(lambda: script(sb, "p", logs, home=home), "aaaa, bbbb"), "two sessions need --session")
        ok("--resume bbbb --model model-x --effort max" in script(sb, "p", logs, session="bbbb", home=home), "--session picks one")
        rec("cccc", ("model-x", "xhigh"), ("model-y", "xhigh"))
        ok(stops(lambda: script(sb, "p", logs, session="cccc", home=home), "more than one model"), "a record of two models is refused")
        rec("dddd", ("model-x", None))
        ok(stops(lambda: script(sb, "p", logs, session="dddd", home=home), "does not say the effort"), "a record without the effort is refused")

    out = io.StringIO()
    show([json.dumps(x) for x in (
        {"type": "system", "subtype": "init", "model": "model-x", "session_id": "0123456789"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": " Section 1 done. "},
                                                     {"type": "tool_use", "name": "Bash", "input": {"description": "Run\nthe check", "command": "SECRET"}}]}},
        {"type": "assistant", "parent_tool_use_id": "t1", "message": {"content": [{"type": "text", "text": "inner"}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "RESULT"}]}},
        {"type": "result", "subtype": "success", "num_turns": 5})] + ["broken {", "[]"], out, clock=lambda: "09:00")
    got = out.getvalue()
    ok("start: model=model-x session=01234567" in got and "Section 1 done." in got and "Bash: Run the check" in got, "start, text and tool lines")
    ok("RESULT" not in got and "SECRET" not in got and "inner" not in got, "no tool result, no raw command, no inner agent")
    ok("end: success turns=5" in got and "error" not in got, "the end line")
    print("ALL PASS" if not bad else f"{len(bad)} FAILED")
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="mode")
    s = sub.add_parser("script", help="print the bash script that resumes the judge")
    s.add_argument("sandbox", type=Path)
    s.add_argument("--prompt", required=True)
    s.add_argument("--log-dir", type=Path, required=True)
    s.add_argument("--session", default="")
    sub.add_parser("show", help="print a stream-json run on stdin in a readable form")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.mode == "script":
        print(script(a.sandbox, a.prompt, a.log_dir, a.session), end="")
        return 0
    if a.mode == "show":
        show(sys.stdin)
        return 0
    ap.error("script, show or --selftest")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
