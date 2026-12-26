#!/usr/bin/env python3
"""Board CLI: one-command request/claim/submit/accept, note, touch, addressed inbox (--json for runners), boards, init. See CONTRACT.md."""
from __future__ import annotations
import argparse
import contextlib
import glob
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from board_workflow import KINDS, COARSE, LABELS, reduce_workflow, same_session, is_role, address_label, timestamp, TAKEOVER_NOTICE_PREFIX, REQUESTER_HANDOVER_PREFIX
import board_config as bc
import board_review_routes as routes
import board_decisions as decisions
import window_name
import board_receipts as receipts
import board_same_file as same_file
import board_release_ended as closed_windows
import board_transport as bt
import board_reviewer_move as reviewer_move
import board_owner_classes as owner_classes

ENGINE=Path(__file__).resolve().parent
SCHEMA_PATH=ENGINE/'schema/event.schema.json'
spec=importlib.util.spec_from_file_location('board_view', ENGINE/'board-view.py')
view=importlib.util.module_from_spec(spec); spec.loader.exec_module(view)


GIT_TIMEOUT=int(os.environ.get('AGENT_BOARD_GIT_TIMEOUT','120'))  # seconds per git call (clone/push of the temporary checkout)
NOTIFY_POLL_S=2     # watch: how often the local last-push note is looked at between remote checks
DEFAULT_REVIEWER_ENV='AGENT_BOARD_DEFAULT_REVIEWER'   # request: reviewer session id when --reviewer is absent; <project> expands
SEPARATE_REVIEWER_ENV='AGENT_BOARD_REVIEWER_SEPARATE'  # request: `1` = the requesting window may not accept it (owner wiring for a window that has a separate reviewer); CONTRACT.md#separate-reviewer
REQUEST_DESK_ENV='AGENT_BOARD_REQUEST_DESK'      # request: `0` = do not run the board's request desk (board.json request_desk); set for the desk's own posts; CONTRACT.md#request-desk
SEPARATE_REVIEWER_LINE='review-separate: yes'          # written into such a request's details; accept reads it there, not in its own environment
STANDING_LINE='standing-request: yes'                   # request --standing: a request desk's standing request, whose closing submission its requesting window receives; CONTRACT.md#standing-request
STANDING_RECEIPT_PREFIX='review-standing-requester: '   # accept / revise of a standing request by its requesting window: that window's native 8 characters
REQUESTER_WITHDRAW_PREFIX='withdraw-by-requester: '     # abandoned by the window that made the request, while nothing waits on the reviewer: that window's native 8 characters (CONTRACT.md#requester-withdraw)
REVIEW_DESK_LINE='standing-review-desk: yes'            # request --standing --review-desk: the standing request of a reviewer desk, to which its requesting window may move a review (CONTRACT.md#requester-handover)
RECEIVED_LINE='pickup-kind: received'                  # pickup --received: a watcher's mark that a request arrived, before its window has read anything
REQUESTER_WITHDRAW_MIN_REASON=12                         # characters of --summary such a withdrawal needs (where the work went, or why it stops)
DIALOGUE_DESK_ENV='AGENT_BOARD_DIALOGUE_DESK'           # request --dialogue on an owner board: the role id of the requester's resident copy-and-typeset desk (set by the board's request desk); the dialogue window hands its decided items there (CONTRACT.md#dialogue-desk)
DIALOGUE_DESK_PREFIX='dialogue-desk: '                  # the request's details line that carries that role id, so `launch --request` on any machine names the same desk
DIALOGUE_LINE='worker-kind: dialogue'                  # request --dialogue: written into the request's details, so `launch --request` on any machine gives the research dialogue window its own hand-off (CONTRACT.md#dialogue-worker-handoff)
LAUNCH_CONFIG_DIR_ENV='AGENT_BOARD_LAUNCH_CONFIG_DIR'  # request to a role: the CLI config dir the worker runs under (a logged-in account); owner wiring
LAUNCH_MODEL_ENV='AGENT_BOARD_LAUNCH_MODEL'            # request to a role: default --model (else --expect-model, else the requester's own model)
LAUNCH_EFFORT_ENV='AGENT_BOARD_LAUNCH_EFFORT'          # request to a role: the effort when --effort is not given (else the requester's CLAUDE_EFFORT)
EFFORTS=bc.EFFORTS                                      # lowest first (a board's launch_effort_floor is one of them)
LAUNCH_CLI_ENV='AGENT_BOARD_LAUNCH_CLI'                # the CLI executable (default `claude`; tests point it at a stub)
LAUNCH_DEFAULT_ENV='AGENT_BOARD_LAUNCH_DEFAULT'        # `1` = on an owner board, a request to a role starts the worker at once unless --no-launch (owner wiring)
LAUNCH_REMOTE_CONTROL_ENV='AGENT_BOARD_LAUNCH_REMOTE_CONTROL'  # `1` = the worker keeps the account's remoteControlAtStartup (default: off for that session only); `follow` = the same, set by the fallback line for a requester the owner drives through Remote Control (the worker follows the requester's exposure)
LAUNCH_NO_REMOTE_CONTROL={'remoteControlAtStartup': False}   # --settings JSON: higher than the user settings file, which stays as it is
LAUNCH_IN_PLACE={'worktree': {'bgIsolation': 'none'}}        # --settings JSON: the worker edits the repository's own working tree (the CLI's background default refuses that until EnterWorktree)
LAUNCH_SURFACE_ENV='AGENT_BOARD_LAUNCH_SURFACE'          # request to a role: `desktop` = print the desktop app's start_session arguments (the worker shows in the app's list); default `background` = the CLI line
BACKGROUND_DELIVERY_ENV='AGENT_BOARD_BACKGROUND_DELIVERY' # a request on an owner board that prints the desktop start_session arguments: `0` = post in the foreground as before; default = save locally, print, deliver in the background (CONTRACT.md#background-delivery)
DELIVER_SPAWN_ENV='AGENT_BOARD_DELIVER_SPAWN'            # `0` = queue only, start no deliverer (the request desk's own requests: the outer request starts one after its own save; tests)
DELIVER_WAIT_ENV='AGENT_BOARD_DELIVER_WAIT_S'            # the deliverer's waits before posting again after a network failure, comma-separated seconds (default 10,30,60; tests: 0)
DELIVER_LOCK_WAIT_S=600                                  # a foreground post waits this long for a running deliverer before posting out of order
WAIT_REQUEST_MIN=15                                      # inbox/show --wait-request: how long a worker waits for its request to land (the hand-off's step 1)
QUEUED_SUFFIX='.queued'                                  # outbox: `<event id>.queued` = saved for background delivery and not posted yet ({"seq": …} = save order)
FOLLOWS_SUFFIX='.follows'                                # outbox: `<event id>.follows` = saved with a request that did not land; `retry` of that request posts it next
FAILED_SUFFIX='.failed'                                  # outbox: `<event id>.failed` = the deliverer gave up on it ({"why": …, "at": …})
DELIVER_LOCK='.deliver.lock'                             # outbox: one deliverer per board at a time (flock)
DELIVER_LOG='deliver.log'                                # outbox: one line per delivered or failed event, and the deliverers' own output
CODEX_LAUNCHER_ENV='AGENT_BOARD_CODEX_LAUNCHER'          # request to a Codex role: the launcher (default: layer-1 claude-config scripts/codex-app-launch.py next to this engine; tests point it at a stub)
CODEX_MODEL_ENV='AGENT_BOARD_CODEX_MODEL'                # request to a Codex role: the model when --expect-model is not given (else Codex's own config.toml)
CODEX_EFFORT_ENV='AGENT_BOARD_CODEX_EFFORT'              # request to a Codex role: the effort when --effort is not given (else Codex's own config.toml; codex_default_effort raises both to the board's floor)
CODEX_LAUNCHED='起動した: Codex thread'                   # the note a Codex launch posts on its request; a second launch reads it and stops
CODEX_NATIVE_ID=r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
PICKUP='引き受けた:'                                      # the note `pickup` posts on a request before the work on it starts (CONTRACT.md#pickup)
PICKUP_HOLD_H=2                                           # a pickup holds until the request's next transition or this many hours
PICKUP_STATES=('requested','stale','submitted','blocked') # the next move is waiting for someone: a pickup says who takes it
PICKUP_RESET={'request','claim','submit','accept','revise','release','blocker','handover','abandoned'}   # kinds that move the request on
PICKUP_RELEASE='引き受けを手放した:'                        # a note that ends one named pickup before its hold runs out (CONTRACT.md#pickup-release)
PICKUP_RELEASE_BASES=('self','ended','owner')             # its own window (pickup --release) / the holder's machine after that window ended (release-ended) / the owner's words (pickup --takeover)
OWNER_QUOTE_MIN=6                                         # pickup --takeover: the owner's words, at least this many characters (a short "yes" matches too much)
RELEASE_ENDED_SESSION='board-janitor'                     # the session id `release-ended` posts under (one per machine: its instance says which)
RELEASE_ENDED_LOG='release-ended.jsonl'                   # under the board checkout's .local/: what each `release-ended` run found and did
TOUCH_HOURS=12                                             # a path declaration older than this does not hold (--hours)
SESSION_ENDED_QUIET_S=1800                                # a session counts as ended only after this long without a transcript write


def run(root, *args, check=True):
    # a timed-out git is told to stop before it is killed (board_transport.run_stop_first): a git killed outright
    # while writing a checkout leaves its index.lock behind
    p=bt.run_stop_first(['git','-C',str(root),*args],timeout=GIT_TIMEOUT)
    if check and p.returncode:
        raise ValueError(f'git {args[0]} failed: '+p.stderr.decode(errors='replace')[:1200])
    return p


def watch_thread_dir(key):
    """The directory below the board that holds the events of thread `key` = (project, thread) (the path post writes)."""
    return f'events/{key[0]}/{key[1]}'


def watch_wake(thread, seen, me, quiet, pending):
    """watch: events to report now, or None to keep watching.

    New events from the other side whose kind is in `quiet` (e.g. status notes) do not end the watch; they are
    kept in `pending` and reported together with the next event of another kind, so the watcher is woken only
    when there is something to act on and still sees the progress notes that came before it.
    """
    new=[e for e in thread if e['event_id'] not in seen
         and not same_session(_actor(e),me)]
    if not new: return None
    # An approval of a protected file is a note, and the worker applies on it: it wakes a watch that keeps notes quiet
    # (measured: a submission that asked for one was watched with --quiet-kind note, and the approval stayed unread).
    if all(e.get('kind') in quiet and (e.get('details') or '').splitlines()[:1]!=[EDIT_APPROVAL_HEAD] for e in new):
        pending.extend(new); return None
    out=pending+new; pending.clear(); return out


def watch_command(a, *extra):
    q=''.join(f' --quiet-kind {k}' for k in sorted(set(a.quiet_kind)))
    return (f"python3 {ENGINE/'board.py'} watch --root {a.root} --agent {a.agent} --session {a.session}"
            +(f" --request {a.request}" if a.request else '')+q+''.join(f' {x}' for x in extra))


def watch_timeout_lines(a, ids, pending):
    """What a request watch prints when --max-minutes runs out: the quiet posts it kept (a new watch starting after them
    would never show them), and the whole command that goes on from the last post read."""
    lines=['watch: 新しい書き込みなし (時間切れ)'] if not pending else [
        f'watch: 時間切れ。 起きる種類の書き込みは無い。 静かに数えた {len(pending)} 件:',
        *(f"  {e.get('kind')} {e['event_id']} {address_label(_actor(e))}: {' '.join(str(e.get('summary') or '').split())[:300]}" for e in pending)]
    if ids: lines.append('→ 続きを見張る (background): '+watch_command(a,f'--since {ids[-1]}'))
    return lines


def watch_closed_line(thread, since, ids):
    """watch: the line to print instead of watching when the request is already closed (accepted / withdrawn), else None.

    Measured: a session started a watch on a request that had been accepted minutes before. Nothing moves a closed
    request (only notes may still be posted), so the watch waited for its whole --max-minutes, and as a live background
    task it kept the desktop app from archiving the session. An explicit --since is the caller's choice to wait for a
    note after the close, and still watches."""
    if since: return None
    w=reduce_workflow(thread,view.now_utc())
    st=w.get('status')
    if st not in {'accepted','abandoned'}: return None
    last=ids[-1] if ids else ''
    return (f"watch: この依頼は終了している ([{LABELS.get(st,st)}]) = 見張りを始めずに終える。"
            f" 閉じた後の note を待つなら --since {last} を付けて起こし直す")


def transient_sync_error(ex):
    """watch: a failed sync (network reset, git timeout) is retried; a validation error still ends the watch."""
    if isinstance(ex,(subprocess.TimeoutExpired,OSError)): return True
    return isinstance(ex,ValueError) and str(ex).startswith('git ')


# A stop or a question reported in a note (heuristic for a hint only; it never decides anything).
STOP_WORDS=re.compile(r'(?i)停止|止ま(?!らな|らず|ない)|止め(?!な|ず)|中断(?!せず|しな)|blocker|ブロッカー|判断を|返してほしい|返して欲しい|教えてほしい|確認してほしい|指示を'
                      r'|please\s+(?:advise|confirm)|\bstopped\b|\bblocked\b|\bwaiting\s+for\s+(?:your|the\s+requester)')


def _who(addr):
    """agent/session for one line: a role id alone and in full (either vendor acts under it), a native id with its agent
    by its first 8 characters."""
    if not addr: return '—'
    sid=addr.get('session_id') or ''
    return sid if is_role(sid) else f"{addr.get('agent')}/{sid[:8]}"


def _actor(e):
    a=(e or {}).get('actor') or {}
    return {'agent':a.get('agent'),'session_id':a.get('session_id')}


def blocker_reply_command(w):
    reviewer=w['reviewer']
    return (f"update --request {w['request']['event_id']} --reply-to {w['blocker']['event_id']}"
            f" --agent {reviewer['agent']} --session {reviewer['session_id']}")


def request_state_line(w):
    """One line: the request's state as the caller just read it, with the open blocker and the command that answers it.

    Measured (a review request answered across two vendors): each side wrote from its last read — a note sent as the
    answer to a blocker (the request stayed blocked), a note naming an answered blocker as still open, and an answer
    aimed at that answered blocker while a new one was open. The posting and watch commands hold the remote's latest
    events, so they print the state instead of leaving it to each side's memory. None outside a request workflow."""
    if not w or not w.get('request'): return None
    st=w.get('status'); rid=w['request']['event_id']
    head=f"📋 この依頼の今: [{LABELS.get(st,st)}] 番 = {_who(w.get('waiting_on')) if w.get('waiting_on') else '— (終了)'}"
    b=w.get('blocker')
    if st=='blocked' and b:
        return (f"{head} / 開いた blocker = {b['event_id']} ({_who(_actor(b))}, {b.get('created_at','')[:16]}Z)"
                f" → 検収役が回答: {blocker_reply_command(w)} (note は答えにならない)")
    c=w.get('claim')
    if st=='revision' and c:
        # Measured: after a revise the worker answered with an update (still revision, the accept was refused) and with
        # submit --reply-to <the revise> (refused); the resubmission names the current claim, as the first submit did.
        return (f"{head} / 出し直し = 担当の submit --request {rid} --reply-to {c['event_id']}"
                f" (今の claim。 revise の event でも update でもない)")
    q,ans=w.get('question'),w.get('answer')
    if q and ans:
        return f"{head} / 開いた blocker なし (最後の blocker {q['event_id']} は update {ans['event_id']} で回答済み)"
    return f"{head} / 開いた blocker なし"


def kind_hints(ev, w, me):
    """Warnings for a post whose kind will not do what its text asks (printed last, on stderr; the post is not stopped).

    w = the request's state before this post, me = (agent, session). A note never moves a request (CONTRACT.md,
    request-and-receipt workflow): a note replying to an open blocker leaves it unanswered, and a claimant's stop
    posted as a note does not reach the reviewer as a question."""
    if not w or not w.get('request'): return []
    rid=w['request']['event_id']; kind=ev.get('kind')
    is_reviewer=same_session(w.get('reviewer'),me)
    is_claimant=bool(w.get('claim')) and same_session(_actor(w['claim']),me)
    b=w.get('blocker') if w.get('status')=='blocked' else None
    if kind in ('update','note') and is_claimant and w.get('status')=='revision':
        # An update or a note never moves a request out of revision (measured: the requester's accept was then refused).
        out=[f"ℹ️ 修正待ちの依頼に {kind} を出しても提出にならない (修正待ちのまま = 依頼元は accept できない)。"
             f" 出し直しは submit --request {rid} --reply-to {w['claim']['event_id']} (今の claim)"]
        if kind=='note' and STOP_WORDS.search(ev.get('summary') or ''):
            out.append("ℹ️ 検収役の判断を待つ停止・質問なら blocker で出す (検収役の inbox に質問として載る)")
        return out
    if kind=='note' and b and (is_reviewer or ev.get('reply_to')==b['event_id']):
        return [f"⚠️ 開いた blocker {b['event_id']} ({_who(_actor(b))}, {b.get('created_at','')[:16]}Z) は未回答のまま。"
                f" note の後も担当は提出待機。 検収役が回答: {blocker_reply_command(w)}"]
    if kind=='note' and is_claimant and not b and STOP_WORDS.search(ev.get('summary') or ''):
        return ["ℹ️ note は依頼を動かさない。 検収役の判断を待つ停止・質問なら blocker で出す"
                " (検収役の inbox に質問として載り、 検収役の update で作業中に戻る)"]
    if kind=='update' and is_reviewer and not b and ev.get('reply_to'):
        q,ans=w.get('question'),w.get('answer')
        if q and ans and ev['reply_to']==q['event_id']:
            return [f"ℹ️ blocker {q['event_id']} は update {ans['event_id']} で回答済みで、 開いた blocker は無い"
                    " = この update は依頼を動かさない記録として載る"]
    return []


VANISHING_DIR='side-session-notes'   # the desktop app's notes folder for a family of sessions: removed when the family is archived
# In running text a word names that folder as a path only with a slash next to the folder's name (`…/side-session-notes`,
# `side-session-notes/…`): the bare name in a sentence is the folder spoken of, not a path (measured: a note whose summary
# only mentioned the folder by name got the warning).
VANISHING_PATH_WORD=re.compile(r'/'+re.escape(VANISHING_DIR)+r'|'+re.escape(VANISHING_DIR)+r'/')


def vanishing_path_hints(ev):
    """A warning for a post whose references or deliverables, or a path-shaped word of whose summary or acceptance, point
    under the desktop app's notes folder for a session family (printed with kind_hints, on stderr; the post is not
    stopped). The app removes that folder when the family is archived, so the board's record keeps a path that no longer
    resolves (measured: most of the files a thread's notes pointed to there were gone after the family was archived;
    claude-config conventions/multi-session-coordination.md#side-session-notes-deleted-on-archive). In the summary and
    the acceptance only a word with a slash next to the folder's name counts (VANISHING_PATH_WORD); a reference or a
    deliverable is a path field, so any mention counts."""
    hits=[]
    for t in (ev.get('summary'),ev.get('acceptance')):
        if isinstance(t,str) and VANISHING_DIR in t: hits+=[w for w in t.split() if VANISHING_PATH_WORD.search(w)]
    for t in [*(ev.get('references') or []),*(ev.get('deliverables') or [])]:
        if not isinstance(t,str) or VANISHING_DIR not in t: continue
        hits+=[w for w in t.split() if VANISHING_DIR in w] or [t]
    if not hits: return []
    first=hits[0] if len(hits[0])<=120 else hits[0][:119]+'…'
    return [f"⚠️ この投稿が指す path のうち {len(hits)} 件は、 desktop app が session の家族を archive するときに丸ごと消す folder"
            f" ({VANISHING_DIR}) の下 = 後で読めなくなる。 残すものは repo の中に写し、 その path で書き直す"
            f" (claude-config conventions/multi-session-coordination.md#side-session-notes-deleted-on-archive): {first}"]


def same_file_hints(ev, events, a):
    """Other open requests that change the same file as a request or submit (board_same_file.py): a notice printed
    with the hints, nothing is stopped (claude-config conventions/multi-session-coordination.md
    #parallel-full-text-candidates, item 3). A failure is named in one line and does not stop the post."""
    if ev.get('kind') not in ('request', 'submit'): return []
    ws=touch_base(getattr(a,'root',None))
    try:
        return same_file.notice_lines([*events,ev],ev,ws=str(ws),now=view.now_utc(),touch_state=touch_state,
                                      norm=lambda p: norm_touch(p,ws),overlaps=touch_overlaps,hours=getattr(a,'hours',12))
    except Exception as exc:
        return [f'ℹ️ 同じ file を変える別の開いた依頼を確かめられなかった ({type(exc).__name__}: {exc})']


def other_party(w, me):
    """For a note inside a request, the participant on the other side: the claimant (else the assignee) for the
    reviewer, the reviewer for anyone else. me = (agent, session)."""
    if same_session(w.get('reviewer'),me):
        return _actor(w['claim']) if w.get('claim') else w.get('assigned_to')
    return w.get('reviewer')


def watch_report(key, new, thread, me, *, root, agent, session, request, quiet=()):
    """The lines a watch prints when it wakes: each new event; under a blocker that is still open and addressed to this
    session, the command that answers it; the request's state as just synced (request_state_line); and the full
    commands to re-read and to resume (no elided arguments, so the next watch is one paste)."""
    w=reduce_workflow(thread,view.now_utc())
    open_b=(w.get('blocker') or {}).get('event_id') if w.get('status')=='blocked' else None
    lines=[]
    for e in new:
        act=e['actor']
        lines.append(f"📮 {key[0]}/{key[1]} {e.get('kind')} {e.get('created_at','')[:16]} from {act.get('agent')}/{act.get('session_id')}: {(e.get('summary') or '')[:600]}")
        if e.get('kind')=='blocker' and e['event_id']==open_b and same_session(w.get('reviewer'),me):
            lines.append(f"   → この blocker に答える = {blocker_reply_command(w)} (note は答えにならない)")
    s=request_state_line(w)
    if s: lines.append(s)
    eng=Path(__file__).resolve(); q=''.join(f' --quiet-kind {k}' for k in sorted(quiet))
    lines.append(f"→ 読み直す: python3 {eng} show --root {root} --agent {agent} --session {session} --request {request} --sync")
    lines.append(f"→ 続きを見張る (background): python3 {eng} watch --root {root} --agent {agent} --session {session}"
                 f" --request {request}{q} --since {new[-1]['event_id']}")
    return lines


def session_turns(threads, me, cfg=None):
    """watch --session (no --request): {(project, thread): token} of the requests whose next move waits on `me` (the
    inbox's rows: waiting_on = me, no protocol error) and that someone else put there. The token is the event that
    moved the request into its current state (last_transition), so a returned submission or an answered question on a
    thread that waited on `me` before counts as a new turn; a move of `me`'s own (its claim: the request then waits on
    its submission) is no turn."""
    out={}
    for key,t in threads.items():
        w=t.get('workflow') or {}
        if not w.get('request') or w.get('errors') or not routes.sees(routes.catalog(cfg or {}, key[0]), w.get('waiting_on'), me): continue
        ev=last_transition(t['events'],w['request']['event_id']) or w['request']
        if not same_session(_actor(ev),me): out[key]=ev['event_id']
    return out


def session_parts(threads, me):
    """The open threads where `me` is the assignee or the reviewer (board-view derive's names): an event there can move
    a request onto `me` without naming `me` (a revise, the answer to a question)."""
    return {k for k,t in threads.items() if (w:=t.get('workflow')) and w.get('status') not in ('accepted','abandoned')
            and any(same_session(w.get(x),me) for x in ('assignee','reviewer','waiting_on'))}


def added_events(repo, old, new):
    """[(path below the board, blob)] of the event files added or changed from commit `old` to `new`, or None when git
    cannot say (then the caller reads the board again)."""
    p=bt.git(repo.top,'diff-tree','-r','-z','--no-commit-id','--diff-filter=AM',old,new,'--',repo.prefix+'events',check=False)
    if p.returncode: return None
    toks=p.stdout.decode('utf-8','replace').split('\0'); out=[]
    for meta,path in zip(toks[0::2],toks[1::2]):
        if meta.startswith(':') and path.startswith(repo.prefix) and len(meta.split())>=4:
            out.append((path[len(repo.prefix):],meta.split()[3]))
    return out


def concerns_session(added, parts, me, load):
    """Whether one of the `added` events (added_events) could put a request's next move on `me`: an event in a thread of
    `parts` (session_parts of the last read), or a request or a handover addressed to `me` (load(path, blob) = the
    event). An event that cannot be read counts (the board is read again)."""
    for rel,blob in added:
        bits=rel.split('/')
        if len(bits)>=4 and (bits[1],bits[2]) in parts: return True
        try: e=load(rel,blob)
        except Exception: return True   # noqa: BLE001  unreadable = read the board again
        if not isinstance(e,dict): return True
        if e.get('kind')=='request' and same_session(e.get('assignee') or {},me): return True
        if e.get('kind')=='handover' and same_session(e.get('target') or {},me): return True
    return False


def session_watch_report(threads, new, *, root, agent, session):
    """The lines watch --session prints when a new request or turn reached the session: each request, the event that
    gave the session its turn and the command that reads it, then the inbox and the command that watches again."""
    eng=Path(__file__).resolve(); lines=[]
    for key in sorted(new):
        t=threads[key]; w=t['workflow']; rid=w['request']['event_id']
        ev=next((e for e in t['events'] if e['event_id']==new[key]),None) or {}; act=ev.get('actor') or {}
        lines.append(f"📨 {key[0]}/{key[1]} [{w.get('label')}] {w.get('title') or ''} / request={rid}")
        lines.append(f"   番が来た = {ev.get('kind')} {ev.get('created_at','')[:16]} from {act.get('agent')}/{act.get('session_id')}"
                     f" → {w.get('next_action') or ''}")
        lines.append(f"   → この依頼を読む: python3 {eng} show --root {root} --agent {agent} --session {session} --request {rid} --sync")
    lines.append(f"→ 受信箱を読む: python3 {eng} inbox --root {root} --agent {agent} --session {session} --sync")
    lines.append(f"→ 続きを見張る (background): python3 {eng} watch --root {root} --agent {agent} --session {session}")
    return lines


def watch_session(a):
    """`watch --session <id>` without --request: exits, and so wakes the session, when a new request or a new turn
    reaches that session's inbox (a request addressed to it, a handover to it, a returned submission, an answered
    question). The turns waiting when the watch starts are taken as known. Default transport: like the request watch,
    the remote is asked with `ls-remote` every --interval and this machine's push note every NOTIFY_POLL_S; when the
    branch moved, the event files added since the last read are listed (git diff-tree) and the board is read again
    only when one of them is in a thread where the session is the assignee or the reviewer, or is a request or a
    handover addressed to it (every post anywhere on the board moves the branch, and a full read of a large board costs
    tens of CPU seconds, measured). The clone transport reads every interval. Exit 3 when --max-minutes runs out."""
    me={'agent':a.agent,'session_id':a.session}; deadline=time.time()+a.max_minutes*60
    repo=bt.Repo(a.root) if bt.transport()!='clone' else None
    base=None; parts=set(); last_sha=''; last_remote=last_note=None; next_remote=0.0; moved=False
    load=lambda sha: (lambda rel,blob: json.loads(repo.blob(sha,rel,blob)))
    while True:
        try:
            if repo is not None and base is not None:
                note=repo.notified(); remote=last_remote
                if time.time()>=next_remote: remote=repo.ls_remote(); next_remote=time.time()+a.interval
                if (remote,note)!=(last_remote,last_note): moved=True; last_remote,last_note=remote,note
                if moved:
                    sha=repo.fetch(); fetched(a.root,sha); last_remote=sha
                    added=added_events(repo,last_sha,sha) if last_sha else None
                    moved=added is None or concerns_session(added,parts,me,load(sha))
                    if not moved: last_sha=sha
                if not moved:
                    if time.time()+NOTIFY_POLL_S>deadline:
                        print('watch: 新しい依頼も番も来ていない (時間切れ)\n→ 続きを見張る (background): '+watch_command(a)); sys.exit(3)
                    time.sleep(NOTIFY_POLL_S); continue
            note_before=repo.notified() if repo is not None else ''
            with snapshot(a.root,fresh=base is None) as root:
                read_sha=fetched_sha(a.root) if repo is not None else ''
                events=read(root)
                cfg=bc.load(root)
            if os.environ.get('AGENT_BOARD_WATCH_TRACE'):   # one line per full read (tests, measuring)
                print(f"watch: read {read_sha[:12] or '-'} {time.strftime('%H:%M:%S')}",file=sys.stderr,flush=True)
            threads=view.derive(events,view.now_utc())
            turns=session_turns(threads,me,cfg); parts=session_parts(threads,me)|set(turns)
            if repo is not None:
                # the commit just read is the baseline: a post that lands during the read is in the next diff
                if base is None: last_remote,last_note=read_sha,note_before; next_remote=time.time()+a.interval
                last_sha=read_sha; moved=False
        except Exception as ex:  # noqa: BLE001  only sync failures are retried, see transient_sync_error
            if not transient_sync_error(ex): raise
            print('watch: 同期に失敗 ('+(str(ex).splitlines() or [type(ex).__name__])[0][:200]+')、 '
                  +str(int(a.interval))+' 秒後にやり直す',file=sys.stderr)
            if time.time()+a.interval>deadline:
                print('watch: 時間切れ。 最後の同期に失敗したので、 新しい依頼も番も無いとは確かめていない (読み直す = inbox --session '
                      +a.session+' --sync)'); sys.exit(3)
            time.sleep(a.interval); continue
        if base is None:
            print(f"watch: {_who(me)} の番の依頼 {len(turns)} 件を既知として見張る (新しい依頼か番が来たら起きる)",file=sys.stderr)
        else:
            new={k:v for k,v in turns.items() if base.get(k)!=v}
            if new:
                print('\n'.join(session_watch_report(threads,new,root=a.root,agent=a.agent,session=a.session))); return
        base=turns
        if time.time()+a.interval>deadline:
            print('watch: 新しい依頼も番も来ていない (時間切れ)\n→ 続きを見張る (background): '+watch_command(a)); sys.exit(3)
        if repo is None: time.sleep(a.interval); continue
        next_remote=time.time()+a.interval


def source_gate(source, policy):
    # Classification is an explicit decision by the caller after reading source
    # instructions. Detect encryption without opening source content.
    if policy == 'no-post': raise ValueError('source policy forbids posting')
    if not source.is_dir(): raise ValueError('source directory missing')
    run(source,'rev-parse','--show-toplevel')
    encrypted=run(source,'check-attr','filter','--','CLAUDE.md').stdout.decode()
    if 'git-crypt' in encrypted and policy != 'encrypted-metadata-only':
        raise ValueError('encrypted source requires encrypted-metadata-only')
    if policy not in {'ordinary','encrypted-metadata-only'}:
        raise ValueError('explicit source classification required')


def board_branch(root):
    """The board's branch (board.json), read before cloning; `main` for a locked or unreadable config."""
    try: return bc.load(root)['branch']
    except ValueError: return 'main'


FRESH_S=10          # a fetch this young is reused by the same process (the post right after the event was built)
OPTIMISTIC_S=60     # a post trusts the branch head this machine fetched or pushed this recently (any process); a rejected push fetches
_FETCHED={}         # str(root) -> (commit, time.time()) of the last fetch in this process
_REUSED=False       # whether the last snapshot() reused such a fetch (a transition refused on a reused read is retried fresh)


@contextlib.contextmanager
def snapshot(root, fresh=False, optimistic=False):
    """The board as the remote holds it now, as a read-only board directory (board.json + events/) that `read` reads.

    Default transport (board_transport): one `git fetch`, then a small directory that points to the machine's pack of
    parsed and checked events (board_pack: a new commit appends its events, so a read costs the parsing of one file —
    under a CPU second for ~21,000 events, measured). It has no event files: read the events with `read`. `fresh=True`
    forces a new fetch (a rejected push); otherwise a fetch younger than FRESH_S in this process is reused, and with
    `optimistic=True` so is a branch head this machine fetched or pushed within OPTIMISTIC_S (posts: the push rejects a
    stale base, and the caller then reads fresh — one round trip saved on every post while a watch or a recent post keeps
    the machine current). Synchronized reads (`--sync`) never pass
    optimistic. `AGENT_BOARD_TRANSPORT=clone` keeps the previous transport (snapshot_clone) for one release.
    Neither transport touches the caller's index or working tree while reading.
    """
    if bt.transport()=='clone':
        with snapshot_clone(root) as dest: yield dest
        return
    if bc.is_locked(root): raise ValueError('board is encrypted and locked (unlock the repository before synchronized reads and posts)')
    repo=bt.Repo(root); key=str(Path(root).resolve())
    sha,at=_FETCHED.get(key,('',0.0))
    global _REUSED
    _REUSED=not (fresh or not sha or time.time()-at>FRESH_S)
    if not _REUSED and optimistic and not fresh and repo.fetched_age()<OPTIMISTIC_S:
        sha=repo.remote_sha(); _REUSED=bool(sha)
    if not _REUSED:
        sha=repo.fetch(); _FETCHED[key]=(sha,time.time())
    if not sha: raise ValueError(f'the remote has no branch {repo.branch} yet: push the board before synchronized posting')
    yield repo.board_at(sha)


def fetched(root, sha):
    """Record that the remote is known to be at `sha` (after this process pushed it)."""
    _FETCHED[str(Path(root).resolve())]=(sha,time.time())


def fetched_sha(root):
    """The commit the last default-transport snapshot() of `root` in this process read ('' before any)."""
    return _FETCHED.get(str(Path(root).resolve()),('',0.0))[0]


@contextlib.contextmanager
def snapshot_clone(root):
    """Previous transport: clone the board's remote into a private temporary directory and yield the board directory.

    Never touches the caller's index or working tree. A board that is a subdirectory of a project repository
    (`<project>/board/`) is cloned partially (no file contents) with only that subdirectory checked out, so a
    large project costs commits and trees, not its files. Cost: the clone plus a `git-crypt unlock` of every file
    (measured 24 ms per file), which is why board_transport replaced it.
    """
    remote=run(root,'remote','get-url','origin').stdout.decode().strip()
    common=Path(run(root,'rev-parse','--path-format=absolute','--git-common-dir').stdout.decode().strip())
    sub=bc.subdir(root); branch=board_branch(root)
    with tempfile.TemporaryDirectory(prefix='agent-board-') as td:
        dest=Path(td)/'checkout'
        if sub:
            run(root,'clone','--quiet','--no-local','--filter=blob:none','--no-checkout','--branch',branch,'--single-branch',remote,str(dest))
            run(dest,'sparse-checkout','set','--no-cone','/'+sub+'/')
            run(dest,'checkout','--quiet',branch)
        else:
            run(root,'clone','--quiet','--no-local','--branch',branch,'--single-branch',remote,str(dest))
        board_dir=dest/sub if sub else dest
        # Reuse existing encryption capability. No key material is printed/exported.
        if bc.is_locked(board_dir):
            key=common/'git-crypt/keys/default'
            if not key.is_file(): raise ValueError('unlock the source board before using synchronized posting')
            # unlock smudges every tracked file, one git-crypt process each: ~30 ms per event file, so a board of
            # ~1000 events takes ~30 s (measured 2026-10-12: 986 files, 32 s). The old 30 s limit refused every post.
            p=subprocess.run(['git-crypt','unlock',str(key)],cwd=dest,capture_output=True,timeout=600)
            if p.returncode: raise ValueError('temporary board could not be unlocked')
        yield board_dir


def read(root):
    if bc.is_locked(root): raise ValueError('board is encrypted and locked')
    # EventList carries invalid-history diagnostics into the shared reducer.
    # Readers surface them; writers must check the target before every attempt.
    events, _=view.load_events(root)
    return events


NONE_TOUCH='(none)'  # a touch note's set when the session holds no path any more (an empty list is an ordinary note)
NO_POST_PARTS={'secrets-config','secrets','.secrets'}


def touch_base(root=None):
    """The workspace that holds the checkouts (board_config.workspace): touches are `<checkout>/<path>` below it."""
    return bc.workspace(root)


def norm_touch(raw, base=None):
    """A path a session declares it will write, as `<repo>/<path>` below the workspace (one name per file, symlinks resolved).

    Outside the workspace (shared-drive folders, home dotfiles) and credential repos are no-post sources: refused, so
    not even an opaque status reaches the board. A git-crypt file (or a file in a repo whose CLAUDE.md is git-crypt)
    becomes `h:<sha256 prefix>` = sessions still collide on the same file, but the board never names it.
    """
    base=Path(os.path.realpath(base or touch_base()))
    p=Path(os.path.expanduser(raw))
    p=Path(os.path.realpath(p if p.is_absolute() else base/p))
    try: rel=p.relative_to(base)
    except ValueError: raise ValueError(f'{raw}: workspace ({base}) の外 = 掲示板に載せない (no-post)。 相手とは直接 message で調整する')
    if not rel.parts: raise ValueError(f'{raw}: repo か file を指す')
    if NO_POST_PARTS & set(rel.parts): raise ValueError(f'{raw}: 認証情報の置き場 = 掲示板に載せない (no-post)')
    repo=base/rel.parts[0]; inner=Path(*rel.parts[1:]) if len(rel.parts)>1 else None
    if (repo/'.git').exists():
        probe=[str(inner)] if inner else []
        if inner and p.is_dir(): probe.append(str(inner/'x'))
        attrs=run(repo,'check-attr','filter','--','CLAUDE.md',*probe,check=False).stdout.decode()
        if 'git-crypt' in attrs: return 'h:'+hashlib.sha256(rel.as_posix().encode()).hexdigest()[:16]
    return rel.as_posix()


def touch_overlaps(a, b):
    if a.startswith('h:') or b.startswith('h:'): return a==b
    a=a.rstrip('/'); b=b.rstrip('/')
    return a==b or a.startswith(b+'/') or b.startswith(a+'/')


def touch_state(events, now, hours, *, project=None, thread=None):
    """Who holds which path now: {(agent, session): {'name', 'last', 'paths': {path: (since, 'project/thread')}}}.

    A session's set in a thread is the `touches` of its latest note that carries any (empty `touches` = an ordinary
    note, ignored; `(none)` = holds nothing). A path's `since` is when it entered that unbroken set, so the first
    declarer keeps a file while others queue behind it. Sets older than `hours` (a session that died) do not count.
    """
    per={}
    for e in sorted((e for e in events if e.get('kind')=='note' and e.get('touches')), key=lambda e: e.get('created_at','')):
        pk,tid=(e.get('project') or {}).get('key'),e.get('thread_id')
        if (project and pk!=project) or (thread and tid!=thread): continue
        act=e.get('actor') or {}; k=(act.get('agent'),act.get('session_id'),pk,tid)
        old=per.get(k,{}).get('paths',{})
        per[k]={'paths':{p:old.get(p,e['created_at']) for p in e['touches'] if p!=NONE_TOUCH},'last':e['created_at'],'name':act.get('task'),'summary':e.get('summary')}
    cutoff=view.iso_z(now-view.dt.timedelta(hours=hours)); out={}
    for (agent,sid,pk,tid),v in per.items():
        if not v['paths'] or v['last']<cutoff: continue
        s=out.setdefault((agent,sid),{'name':v['name'],'last':v['last'],'summary':v['summary'],'paths':{}})
        if v['last']>=s['last']: s['last'],s['name'],s['summary']=v['last'],v['name'] or s['name'],v['summary']
        for p,since in v['paths'].items():
            if p not in s['paths'] or since<s['paths'][p][0]: s['paths'][p]=(since,f'{pk}/{tid}')
    return out


def touch_owner(state, path):
    """The session that declared an overlapping path first, or None."""
    best=None
    for who,s in state.items():
        for p,(since,thr) in s['paths'].items():
            if touch_overlaps(p,path) and (best is None or (since,who)<(best['since'],best['who'])):
                best={'who':who,'since':since,'thread':thr,'path':p,'name':s['name']}
    return best


def touch_verdict(state, me, paths, labels=None):
    """labels: token -> the path as typed, shown locally beside an `h:` token (the board itself never holds it)."""
    lines=[]; blocked=False
    for tok in paths:
        o=touch_owner(state,tok); p=f'{tok} (= {labels[tok]})' if tok.startswith('h:') and labels and tok in labels else tok
        if o is None or o['who']==me:
            lines.append(f"🟢 {p} — 書いてよい ({'この session が持ち主' if o else '宣言している session は居ない'})"); continue
        blocked=True; agent,sid=o['who']
        lines.append(f"🔴 {p} — 先に {o['name'] or '—'} ({agent}/{sid[:8]}) が {o['since'][:16]}Z から {o['path']} を宣言 ({o['thread']})。"
                     f" 書かない: 中身を相手に SendMessage で渡すか、 相手が手放すまで待つ (touching --path {(labels or {}).get(tok,tok)} --wait を background で)")
    return lines, blocked


def post(root, event, *, before_push=None, landed=None, ack_receipt=None):
    """Post one event; `landed` (a list), when given, receives the thread's events as they stand after the post."""
    # Caller has completed source_gate (and, on a collaborators board, check_post) before entering a snapshot.
    from board_schema import errors
    schema=json.loads(SCHEMA_PATH.read_text())
    errs=errors(event,schema)
    if errs: raise ValueError('; '.join(errs))
    if event['source_policy']=='encrypted-metadata-only':
        if not re.fullmatch(r'r-[a-f0-9]{10,}',event['thread_id']):
            raise ValueError('restricted thread requires an opaque r-<12 hex> identifier (10 or more lowercase hex digits are accepted)')
    if not _DRAINING: drain_before_post(root)   # this machine's queued events land first: a post never overtakes them
    rel=Path('events')/event['project']['key']/event['thread_id']/(view.compact(view.parse_ts(event['created_at']))+'--'+event['event_id']+'.json')
    if bt.transport()=='clone': return _post_clone(root,event,rel,before_push=before_push,landed=landed,ack_receipt=ack_receipt)
    return _post_fetch(root,event,rel,before_push=before_push,landed=landed,ack_receipt=ack_receipt)


# ---- background delivery (CONTRACT.md#background-delivery)
# A request that prints the desktop start_session arguments is saved in the outbox and queued; the command prints the
# arguments and returns, and a deliverer (`deliver`, started in its own session) posts the queue in the order it was
# saved. Why: a post reads the whole board and builds its tree again (seconds per post, growing with the board; three
# requests with their reviewer handovers took minutes, measured), the Bash call outlived its default timeout and went to
# the background, and the turn its completion started could not start sessions (the app refuses them in a turn an
# automated event started). The arguments only need the saved event.
_DRAINING=False   # this process is the deliverer: its posts do not drain the queue again


def queue_event(root, event):
    """Mark a saved outbox event for background delivery (the marker's seq keeps the save order across processes)."""
    m=outbox_dir(root)/(event['event_id']+QUEUED_SUFFIX)
    m.write_text(json.dumps({'seq':time.time_ns(),'pid':os.getpid()})+'\n',encoding='utf-8')
    m.chmod(0o600)


POST_ATTEMPTS=5                                   # pushes of one post before it counts as lost to other writers
POST_WAIT_ENV='AGENT_BOARD_POST_WAIT_S'           # "<low>,<high>": seconds waited before the next push, times the pushes lost so far (tests: 0,0)
LOST_POST=f'posting failed after {POST_ATTEMPTS} attempts'   # exhausted_post_error's opening


def wait_after_lost_push(lost):
    """Wait a random moment after the `lost`-th rejected push. Windows posting at the same time otherwise push again at
    the same moment and lose again (measured: three pushes within seconds of each other all met `cannot lock ref`)."""
    import random
    lo,_,hi=(os.environ.get(POST_WAIT_ENV) or '0.5,2').partition(',')
    time.sleep(random.uniform(float(lo),float(hi or lo))*lost)


def lost_post(ex):
    """Whether a post failed only because other writers' pushes came first, every time (nothing was refused)."""
    return isinstance(ex,ValueError) and str(ex).startswith(LOST_POST)


def lost_post_queues(a, cfg, *, edit=False, touch=False):
    """Whether a foreground post that lost its pushes, or failed on the network, goes to this machine's delivery queue
    instead of ending in an error (CONTRACT.md#lost-post-queue). Measured (with three pushes): in an hour with many writers a third of the posts lost all three, a
    request posted in the foreground then dropped its reviewer handover (`retry` posts the request alone), and the
    deliverer that waits and tries again was already there. Not for: a reviewer's approval, which the rule guard counts
    only when its own command prints `posted` (CONTRACT.md#edit-approval); a touch, whose verdict is read right after
    the post; a decision request or a routine receipt; an agent other than Claude; a collaborators' board; the previous
    transport; and where the background delivery is switched off."""
    if edit or touch or a.agent!='claude' or getattr(a,'decision_for',None) or getattr(a,'routine_receipt',None): return False
    if getattr(a,'foreground_delivery',False) or os.environ.get(BACKGROUND_DELIVERY_ENV,'').strip()=='0': return False
    return cfg.get('audience')=='owner' and bt.transport()!='clone'


def queue_lost(root, events):
    """Save (when not saved yet) and queue events a foreground post could not land, in this order, and start a deliverer."""
    out=outbox_dir(root)
    for ev in events:
        p=out/(ev['event_id']+'.json')
        if not p.exists():
            with p.open('x',encoding='utf-8') as f: json.dump(ev,f,ensure_ascii=False,indent=2)
            p.chmod(0o600)
        queue_event(root,ev)
    if os.environ.get(DELIVER_SPAWN_ENV,'').strip()!='0': spawn_deliverer(root)


def save_followup(root, request_id, ev):
    """Keep the event a request's own command would have posted next (its reviewer handover) beside the saved request,
    for `retry` of that request to post after it."""
    out=outbox_dir(root); p=out/(ev['event_id']+'.json')
    with p.open('x',encoding='utf-8') as f: json.dump(ev,f,ensure_ascii=False,indent=2)
    p.chmod(0o600)
    m=out/(ev['event_id']+FOLLOWS_SUFFIX); m.write_text(request_id+'\n',encoding='utf-8'); m.chmod(0o600)


def saved_followups(root, request_id):
    """[(event, marker)] kept by save_followup for `request_id`, oldest first."""
    rows=[]
    for m in sorted(outbox_dir(root).glob('*'+FOLLOWS_SUFFIX)):
        try:
            if m.read_text(encoding='utf-8').strip()!=request_id: continue
            rows.append((json.loads(m.with_suffix('.json').read_text(encoding='utf-8')),m))
        except (OSError,ValueError): continue
    return rows


def lost_post_lines(a, ev, handover_line='', why=''):
    """What the poster reads after a lost post went to the queue: it is not on the board yet, do not post it again, and
    how to wait for it."""
    lines=[f'delivery=queued ({why or f"{POST_ATTEMPTS} 回続けてほかの投稿に先を越された"} = 載ったと確かめられていない。 この機械の背景の配送係が、 間を置いて出し直す。'
           ' 同じ投稿を打ち直さない = 二重に載る)',f"queued {ev['event_id']}"]
    if handover_line: lines.append(handover_line)
    lines.append('→ 載ったかを確かめる (載るまで待つ。 諦めたら retry の 1 行を出す。 Claude = Bash の run_in_background):'
                 f" python3 {ENGINE/'board.py'} inbox --root {a.root} --agent {a.agent} --session {a.session} --sync"
                 f" --wait-request {ev['event_id']}")
    if ev['kind']=='claim':
        lines.append('→ 引き受けは載るまで決まらない = 確かめるまで仕事を始めない (先に引き受けた窓があれば断られる)')
    elif ev['kind']=='request' and not a.no_launch:
        lines.append(f"→ worker は載ってから起こす: python3 {ENGINE/'board.py'} launch --root {a.root} --agent {a.agent}"
                     f" --session {a.session} --request {ev['event_id']}")
    else: lines.append('→ 相手への SendMessage は、 載ったのを確かめてから')
    return lines


def queued_events(root):
    """[(event, marker)] saved for background delivery and not posted yet, in the order they were saved."""
    try: out=outbox_dir(root)
    except OSError: return []
    rows=[]
    for m in out.glob('*'+QUEUED_SUFFIX):
        try: seq=int((json.loads(m.read_text(encoding='utf-8')) or {}).get('seq') or 0)
        except (OSError,ValueError,AttributeError,TypeError): seq=0
        try: ev=json.loads(m.with_suffix('.json').read_text(encoding='utf-8'))
        except (OSError,ValueError): continue
        if isinstance(ev,dict) and ev.get('event_id')==m.name[:-len(QUEUED_SUFFIX)]: rows.append((seq,m.name,ev,m))
    return [(ev,m) for _,_,ev,m in sorted(rows,key=lambda r:(r[0],r[1]))]


def delivery_failure(root, event_id):
    """The deliverer's record of giving up on `event_id` ({"why", "at", …}), or None."""
    try: return json.loads((outbox_dir(root)/(event_id+FAILED_SUFFIX)).read_text(encoding='utf-8'))
    except (OSError,ValueError): return None


def delivery_state(root, event_id):
    """'queued' (saved here, not posted yet), 'failed' (the deliverer gave up) or '' (not queued on this machine)."""
    try: out=outbox_dir(root)
    except OSError: return ''
    if (out/(event_id+FAILED_SUFFIX)).is_file(): return 'failed'
    if (out/(event_id+QUEUED_SUFFIX)).is_file(): return 'queued'
    return ''


def failed_for_request(root, request_id):
    """[(event id, record)] of the events of `request_id` (the request and its follow-ups) this machine's deliverer
    gave up on, oldest first."""
    try: out=outbox_dir(root)
    except OSError: return []
    rows=[]
    for f in sorted(out.glob('*'+FAILED_SUFFIX)):
        try: rec=json.loads(f.read_text(encoding='utf-8'))
        except (OSError,ValueError): continue
        if isinstance(rec,dict) and rec.get('request')==request_id: rows.append((f.name[:-len(FAILED_SUFFIX)],rec))
    return rows


def with_queued(events, root):
    """The board as it will stand once this machine's queue is delivered: `events` plus the queued events not in it, in
    queue order (an event built now is checked against what lands before it, as the deliverer posts it)."""
    q=[ev for ev,_ in queued_events(root)]
    have={e['event_id'] for e in events}
    q=[ev for ev in q if ev['event_id'] not in have]
    if not q: return events
    out=view.EventList(); out.extend(events); out.invalid=list(getattr(events,'invalid',[]))
    for ev in q: out.append(dict(ev,_path=outbox_dir(root)/(ev['event_id']+'.json'),_committed=False,_queued=True))
    return out


def failure_lines(root, event_id, rec):
    """What a requester or worker prints when the deliverer gave up on `event_id`."""
    eng=ENGINE/'board.py'
    return [f"🔴 配送に失敗: {event_id} は掲示板に載っていない (この機械の送信箱にだけある)。 理由 = {(rec or {}).get('why') or '?'}",
            f"   → 依頼元が送り直す: python3 {eng} retry --root {root} --agent {(rec or {}).get('agent') or '<agent>'}"
            f" --session {(rec or {}).get('session') or '<session>'} --event-id {event_id}"
            f" --project {(rec or {}).get('project') or '<project>'} --policy {(rec or {}).get('policy') or '<policy>'}"
            " (同じ依頼の続き = 検収役の引き継ぎも失敗していれば、 その行の retry を後に打つ。 CONTRACT.md#background-delivery)"]


def _deliver_log(out, word, ev, why=''):
    try:
        with (out/DELIVER_LOG).open('a',encoding='utf-8') as f:
            f.write(f"{view.iso_z(view.now_utc())} {word} {ev.get('kind')} {ev['event_id']}"
                    f" {ev['project']['key']}/{ev['thread_id']}{(' — '+why) if why else ''}\n")
    except OSError: pass


def _network_failure(ex):
    """A post that may land if tried again: a network or git failure, or its pushes lost to other writers."""
    s=str(ex)
    return transient_sync_error(ex) or lost_post(ex) or 'Could not resolve' in s


def _deliver_one(root, ev, out):
    """Post one queued event; None when it landed, else why it did not (after the network retries)."""
    proof=out/(ev['event_id']+'.ack')
    try: receipt=json.loads(proof.read_text(encoding='utf-8'))
    except FileNotFoundError: receipt=None
    except (OSError,ValueError): receipt={}
    waits=[float(x) for x in (os.environ.get(DELIVER_WAIT_ENV) or '10,30,60').split(',') if x.strip()]
    for attempt in range(len(waits)+1):
        try:
            post(root,ev,ack_receipt=receipt); return None
        except (ValueError,OSError,subprocess.SubprocessError) as ex:
            why=' '.join(str(ex).split())[:600] or type(ex).__name__
            if attempt<len(waits) and _network_failure(ex):
                _deliver_log(out,'retry',ev,why); time.sleep(waits[attempt]); continue
            return why


@contextlib.contextmanager
def _deliver_lock(out, wait_s=None):
    """The board's delivery lock (one deliverer at a time); yields False when it was not taken within `wait_s`
    (None = wait as long as it takes, 0 = do not wait)."""
    out.mkdir(parents=True,exist_ok=True,mode=0o700)
    with open(out/DELIVER_LOCK,'a') as fh:
        try: import fcntl
        except ImportError: yield True; return           # no flock (Windows): one process at a time is the caller's job
        deadline=None if wait_s is None else time.time()+wait_s
        while True:
            try: fcntl.flock(fh,fcntl.LOCK_EX|(0 if deadline is None else fcntl.LOCK_NB)); break
            except BlockingIOError:
                if time.time()>=deadline: yield False; return
                time.sleep(0.5)
        try: yield True
        finally: fcntl.flock(fh,fcntl.LOCK_UN)


def deliver_queue(root, *, wait_s=None):
    """Post this machine's queued events of the board, oldest first, under the delivery lock. A post that fails on the
    network is tried again after DELIVER_WAIT_ENV waits; a refusal or a last failure writes `<id>.failed`, and the queued
    events of the same request after it fail too (a reviewer handover never lands before its request). Returns
    (posted ids, failed ids); ([], []) when the lock was not taken within `wait_s`."""
    global _DRAINING
    out=outbox_dir(root); posted=[]; failed=[]
    with _deliver_lock(out,wait_s) as held:
        if not held: return posted,failed
        _DRAINING=True
        try:
            dead={}
            while True:
                q=queued_events(root)
                if not q: break
                ev,marker=q[0]; rid=ev.get('request_id')
                why=(f"an earlier queued event of request {rid} ({dead[rid]}) was not delivered" if rid in dead
                     else _deliver_one(root,ev,out))
                if why is None:
                    posted.append(ev['event_id']); _deliver_log(out,'posted',ev)
                else:
                    failed.append(ev['event_id'])
                    if rid: dead.setdefault(rid,ev['event_id'])
                    rec={'why':why,'at':view.iso_z(view.now_utc()),'kind':ev.get('kind'),'request':rid,
                         'agent':ev['actor'].get('agent'),'session':ev['actor'].get('session_id'),
                         'project':ev['project']['key'],'policy':ev.get('source_policy')}
                    f=out/(ev['event_id']+FAILED_SUFFIX); f.write_text(json.dumps(rec,ensure_ascii=False)+'\n',encoding='utf-8'); f.chmod(0o600)
                    _deliver_log(out,'failed',ev,why)
                marker.unlink(missing_ok=True)
        finally:
            _DRAINING=False
    return posted,failed


def drain_before_post(root):
    """Before a foreground post: deliver this machine's queue first (waiting for a running deliverer), so the post does
    not land before a queued request it may build on. After DELIVER_LOCK_WAIT_S the post goes ahead anyway."""
    if not queued_events(root): return
    try: posted,failed=deliver_queue(root,wait_s=DELIVER_LOCK_WAIT_S)
    except OSError: return
    for eid in failed:
        print('\n'.join(failure_lines(root,eid,delivery_failure(root,eid))),file=sys.stderr)


def spawn_if_queued(root):
    """At exit of a background-delivery request: start a deliverer when this machine's queue for the board is not empty."""
    try:
        if queued_events(root): spawn_deliverer(root)
    except Exception as ex:   # noqa: BLE001  at exit: say it, never a traceback
        print(f'⚠️ 配送係を起こせなかった ({ex}) = 送信箱に配送待ちが残る。 送る = deliver --root {root}',file=sys.stderr)


def spawn_deliverer(root):
    """Start `deliver` for this board in its own session: it outlives this command (its output goes to the outbox's
    deliver.log, so the caller's pipes close when this command ends) and waits on the lock if another one runs."""
    out=outbox_dir(root); out.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (out/DELIVER_LOG).open('a',encoding='utf-8') as log:
        # ENGINE, not __file__: this runs from atexit, where the script's __file__ is already gone (measured: NameError)
        subprocess.Popen([sys.executable,str(ENGINE/'board.py'),'deliver','--root',str(root)],
                         stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,cwd=str(root))


def request_in_tree(repo, sha, request_id):
    """Whether the request's event file is in the board's tree at `sha` (a path lookup, no read of the board)."""
    out=bt.git(repo.top,'ls-tree','-r','--name-only',sha,'--',repo.prefix+'events',check=False).stdout.decode(errors='replace')
    return any(line.endswith('--'+request_id+'.json') for line in out.splitlines())


def wait_request_landed(root, request_id, minutes, interval=10.0):
    """Wait until `request_id` is on the remote board (a worker started before its background delivery finished). Exit 4
    with the failure lines when this machine's deliverer gave up on it, exit 3 when it did not land in `minutes`."""
    deadline=time.time()+minutes*60; said=False
    repo=bt.Repo(root) if bt.transport()!='clone' else None
    while True:
        st=delivery_state(root,request_id)
        if st=='failed':
            rec=delivery_failure(root,request_id)
            print('\n'.join(failure_lines(root,request_id,rec)))
            if (rec or {}).get('kind') in (None,'request'):   # else the poster itself waits for its own post (lost_post_lines)
                print('→ worker: spec を読まない。 上の行を依頼元に SendMessage で 1 通送って止まる (依頼元が送り直したら inbox からやり直す)')
            sys.exit(4)
        if st!='queued':
            if repo is None: return
            try:
                sha=repo.fetch(); fetched(root,sha)
                if request_in_tree(repo,sha,request_id): return
            except Exception as ex:   # noqa: BLE001  a sync failure is retried like watch does
                if not transient_sync_error(ex): raise
        if time.time()+interval>deadline:
            print(f'⏳ request {request_id} は {minutes:g} 分のうちに掲示板に載らなかった'
                  + (' (この機械の送信箱で配送待ちのまま = 配送係が動いていない: deliver --root '+str(root)+' で送れる)' if st=='queued' else '')
                  + '。 spec を読まず、 この行を依頼元に SendMessage で 1 通送って止まる')
            sys.exit(3)
        if not said:
            print(f"⏳ request {request_id} はまだ掲示板に載っていない ({'この機械の送信箱で配送待ち' if st=='queued' else '依頼元の配送待ちか別の機械'})"
                  f' = 載るまで待つ (最長 {minutes:g} 分)',file=sys.stderr,flush=True); said=True
        time.sleep(2.0 if st=='queued' else interval)


def background_delivery(a, cfg):
    """Whether this request is saved, printed and delivered in the background (CONTRACT.md#background-delivery): an
    ordinary-flow request on an owner board to a Claude role whose worker the requester starts with the desktop app's
    start_session (the case where the arguments must reach the requester's own turn). Off with --foreground-delivery or
    BACKGROUND_DELIVERY_ENV=0."""
    if a.command!='request' or a.preview or a.decision_for or a.routine_receipt: return False
    # --no-launch = this window does not start the worker now (a standing role's request a tool posts, measured: the chore
    # hand-off tool posts with it and confirms the `posted` line): nothing waits on the arguments, so post in the command.
    if a.no_launch: return False
    if getattr(a,'foreground_delivery',False) or os.environ.get(BACKGROUND_DELIVERY_ENV,'').strip()=='0': return False
    if cfg.get('audience')!='owner' or bt.transport()=='clone' or is_codex_role_request(a): return False
    if a.to!='claude' or not (a.to_session or '').startswith('role-'): return False
    return launch_surface(a,cfg['audience'],cfg)=='desktop'


class PickupTaken(ValueError):
    """A pickup refused because another session holds the request or the request has moved on (`pickup` exits 2)."""


def is_pickup(e):
    return (e or {}).get('kind')=='note' and ((e or {}).get('summary') or '').startswith(PICKUP)


def pickup_release_target(e):
    """The pickup event id a release note names (the first word after PICKUP_RELEASE), or None: not a release note."""
    if (e or {}).get('kind')!='note': return None
    s=(e.get('summary') or '')
    if not s.startswith(PICKUP_RELEASE): return None
    words=s[len(PICKUP_RELEASE):].split()
    return words[0] if words else None


def detail_value(e, key):
    """The value of the first `key: value` line of an event's details, or ''."""
    for line in str((e or {}).get('details') or '').splitlines():
        k,sep,v=line.partition(':')
        if sep and k.strip()==key: return v.strip()
    return ''


def live_pickup(events, request_id, now=None):
    """The pickup note that holds `request_id` now, or None: the first one after the request's last transition (the
    thread's events are in commit order, so every machine reads the same first one), younger than PICKUP_HOLD_H and
    not named by a release note after it (CONTRACT.md#pickup-release; the release was checked when it was posted)."""
    now=now or view.now_utc()
    evs=[e for e in events if e.get('request_id')==request_id]
    last=-1
    for i,e in enumerate(evs):
        if e.get('kind') in PICKUP_RESET or (e.get('kind')=='update' and e.get('reply_to')): last=i
    tail=evs[last+1:]
    released={pickup_release_target(e) for e in tail}-{None}
    for e in tail:
        if is_pickup(e) and e['event_id'] not in released:
            if (now-view.parse_ts(e['created_at'])).total_seconds()<PICKUP_HOLD_H*3600: return e
    return None


def holder_native(actor):
    """The native id behind a pickup's or claim's actor: its session id when native, else the head of its session name
    (a role post names its window there), or ''."""
    sid=str((actor or {}).get('session_id') or '')
    if sid and not is_role(sid) and re.fullmatch(r'[0-9a-f]{8}[0-9a-f-]*',sid): return sid
    return _native8(actor)


def last_post_by(events, agent, native):
    """created_at of the newest event posted under the window `native` (by its first 8 characters), or None."""
    n8=(native or '')[:8]
    if len(n8)<8: return None
    ts=[e['created_at'] for e in events if (e.get('actor') or {}).get('agent')==agent and holder_native(e.get('actor'))[:8]==n8]
    return max(ts) if ts else None


def window_transcripts(native):
    """This machine's transcript files of the Claude session whose id begins with `native`."""
    return [f for root in _session_model().projects_dirs()
            for f in glob.glob(os.path.join(glob.escape(root),'*',glob.escape(native)+'*.jsonl'))]


def window_closed(agent, native):
    """(whether that window is closed on this machine, why): narrower than session_state's 'ended', since a claim taken
    from an open window whose process only stopped is work taken away (board_release_ended.closed)."""
    try: return closed_windows.closed(native,state=session_state(agent,native),transcripts=window_transcripts)
    except Exception as ex: return False,f'確かめられない ({type(ex).__name__})'   # noqa: BLE001  unknown keeps the claim


def closed_release_problem(events, same, event, now=None):
    """Why a release of a claim, or an untouch, written for a closed window (`release-basis: ended`) may not go up, or
    None (CONTRACT.md#closed-window-release). Checked on every attempt, by the posting machine."""
    now=now or view.now_utc(); held=None
    if event['kind']=='release':
        c=reduce_workflow(same,now).get('claim')
        if c and c['event_id']==event.get('reply_to'): held=c
    else:
        sid=event['actor'].get('session_id')
        held=next((n for n in closed_windows.held_touches(same,(event['actor'] or {}).get('instance'),now,TOUCH_HOURS,
                                                          parse_ts=view.parse_ts,none=NONE_TOUCH)
                   if n['actor'].get('session_id')==sid),None)
    native=holder_native((held or {}).get('actor'))
    closed=window_closed('claude',native) if held else (False,'')
    last=last_post_by([e for e in events if (e.get('actor') or {}).get('task')!=closed_windows.TASK],'claude',native) if held else None
    quiet=(f'返せない: 窓 {native[:8]} の名前の書き込みが {last} にある ({SESSION_ENDED_QUIET_S//60} 分たってから)'
           if last and (now-view.parse_ts(last)).total_seconds()<SESSION_ENDED_QUIET_S else '')
    return closed_windows.release_problem(event,held,native=native,closed_now=closed,quiet=quiet)


def owner_quote_found(event, quote):
    """Whether the owner said `quote` in one prompt of the transcript the release names (`owner-session`, a window on
    this machine) or else of the window posting it. False when this machine cannot read that transcript."""
    try:
        ot=_owner_turn()
        named=detail_value(event,'owner-session')
        if os.environ.get(REQUESTER_TRANSCRIPT_ENV): path=os.environ[REQUESTER_TRANSCRIPT_ENV]
        elif named: path=ot.transcript_for(named)
        else: path=requester_transcript(event['actor'].get('agent'),event['actor'].get('session_id'))
        return bool(path) and bool(ot.find_quote(path,quote)['found'])
    except Exception:
        return False


def pickup_release_problem(events, same, event, now=None):
    """Why the release note `event` may not end the pickup it names, or None (CONTRACT.md#pickup-release). Checked on
    the posting machine, the one that can tell: its own window (self), the holder's machine once this machine's record
    says that window ended (ended), or the owner's words found in a transcript here and a holder not live here (owner)."""
    now=now or view.now_utc()
    pid=pickup_release_target(event)
    basis=detail_value(event,'release-basis')
    held=live_pickup(same,event.get('request_id'),now)
    if not pid or held is None or held['event_id']!=pid:
        return f"手放せない: {pid or '(印の id が無い)'} は今この依頼を持つ印でない (もう切れたか、 依頼が動いたか、 別の印)"
    h=held['actor']; me=event['actor']
    native=holder_native(h)
    if basis=='self':
        if same_session(_actor(held),_actor(event)): return None
        return '手放せない: 自分の印でない (--release は自分の印だけ。 終わった窓の印は release-ended、 別の機械の窓は --takeover --owner-quote)'
    if basis=='ended':
        if me.get('instance')!=h.get('instance'):
            return f"手放せない: 印は {h.get('instance')} の窓のもの (終わったかを確かめられるのはその機械だけ)"
        st=session_state(h.get('agent'),native)
        if st!='ended': return f"手放せない: 窓 {native[:8] or '?'} はこの機械の記録で {st} (終わったと確かめられない)"
        last=last_post_by(events,h.get('agent'),native)
        if last and (now-view.parse_ts(last)).total_seconds()<SESSION_ENDED_QUIET_S:
            return f'手放せない: 窓 {native[:8]} の名前の書き込みが {last} にある ({SESSION_ENDED_QUIET_S//60} 分たってから)'
        return None
    if basis=='owner':
        quote=' '.join(detail_value(event,'owner-quote').split())
        if len(quote)<OWNER_QUOTE_MIN: return f'手放せない: 本人の言葉 (owner-quote) が無いか {OWNER_QUOTE_MIN} 字より短い'
        if session_state(h.get('agent'),native)=='live':
            return f'手放せない: 窓 {native[:8]} はこの機械で生きている (本人の言葉でも、 生きている窓の印は越えない)'
        if not owner_quote_found(event,quote):
            return '手放せない: 本人の言葉をこの機械の会話記録で確かめられない (--owner-quote は発言をそのまま、 別の窓で言われたなら --owner-session にその窓の id)'
        return None
    return f"手放せない: release-basis が {basis or '(無い)'} ({' / '.join(PICKUP_RELEASE_BASES)} のどれか)"


def pickup_problem(same, event, now=None, *, cfg=None):
    """Why the pickup note `event` may not go on top of `same` (the thread as just read), or None."""
    now=now or view.now_utc()
    state=reduce_workflow(same,now)
    st=state['status']
    if st not in PICKUP_STATES: return f'引き受けられない: この依頼は {st} (もう誰かが動いているか、 終わった)'
    reviewer=state.get('reviewer') or {}
    if (st in {'blocked', 'submitted'} and reviewer.get('agent') == 'codex' and event['actor']['agent'] != 'codex'
            and ordinary_codex_app_request(cfg or {}, state['request'])):
        return 'Codex の検収役が担当しています。別の製品が受け取る場合は、この依頼で検収役を正式に移してください。'
    held=live_pickup(same,event.get('request_id'),now)
    if held and not same_session(held['actor'],event['actor']):
        return (f"引き受け済み: {_who(held['actor'])} が {held['created_at']} に引き受けた ({PICKUP_HOLD_H} 時間か、 依頼が動くか、"
                f" その印が手放されるまで。 印の窓が閉じているなら CONTRACT.md#pickup-release)")
    return None


def check_source_review(cfg, events, source, event, now):
    """Check the right to refer a bound submission without moving its review state."""
    parent = event['decision']['parent']
    transition = last_transition(source, parent)
    routes.validate_post(cfg, events, source, event, now, PICKUP, live_pickup(source, parent, now),
                         (transition or {}).get('event_id'), reviewing_source=True)


def _validate_post(dest, event, cfg, ack_receipt=None):
    """The transition check both transports run against the board as just read; returns (events, same-thread events,
    existing identical event or None)."""
    if cfg['audience']=='collaborators' and event['source_policy']!='ordinary':
        raise ValueError('a collaborators board takes ordinary posts only')
    if cfg['audience']=='collaborators' and event['project']['key'] not in cfg['sources']:
        raise ValueError(f"project {event['project']['key']} is not a source of this board")
    events=read(dest)
    view.assert_writable(events, event['project']['key'], event['thread_id'], event['event_id'])
    existing=next((e for e in events if e['event_id']==event['event_id']),None)
    same=[e for e in events if e['project']['key']==event['project']['key'] and e['thread_id']==event['thread_id']]
    if existing:
        if {k:v for k,v in existing.items() if not k.startswith('_')} != event:
            raise ValueError('event_id already exists with different content')
        return events,same,existing
    for field in ('assignee','target','initial_reviewer'):
        validate_native_address((event.get(field) or {}).get('session_id'))
    routes.validate_receiver_handover(cfg,events,same,event,view.now_utc(),closed=retired_window_closed)
    moved=reviewer_move.recheck(events,event,holder_native,reduce_workflow,view.now_utc())   # again on every attempt: a review may have begun
    if moved: raise ValueError(f'依頼元の窓からは検収役を移せない: {moved} (CONTRACT.md#requester-handover)')
    receipts.validate_post(cfg, events, same, event, view.now_utc())
    if event['kind'] == 'accept':
        decisions.require_answers(events, same, event)
    decisions.validate(event, events, same, cfg, view.now_utc(), check_source_review)
    if routes.binding_tag(event):
        routes.validate_binding_post(cfg, same, event, view.now_utc(), lambda: _session_model().live_sessions())
    if cfg.get('review_routes'):
        now = view.now_utc()
        if event['kind'] == 'note' and (event.get('details') or '').splitlines()[:1] == [EDIT_APPROVAL_HEAD]:
            reviewer = reduce_workflow(same, now)['reviewer']
            if event['actor']['agent'] != 'claude' or not routes.sees(routes.catalog(cfg, event['project']['key']), reviewer, event['actor']):
                raise ValueError('edit approval is outside the current Claude review route')
        try:
            rid = event.get('request_id')
            routes.validate_post(cfg, events, same, event, now, PICKUP, live_pickup(same, rid, now),
                                 (last_transition(same, rid) or {}).get('event_id'))
        except ValueError as exc:
            if event['kind'] == 'note' and (event.get('summary') or '').startswith(PICKUP):
                raise PickupTaken(str(exc)) from exc
            raise
    if event['kind']=='note' and (event.get('summary') or '').startswith(PICKUP):
        # Here, not in the reducer: this runs again on every attempt after a rejected push, so of two sessions that pick
        # up at once the later push is refused; history is never reinterpreted.
        why=pickup_problem(same,event,cfg=cfg)
        if why: raise PickupTaken(why)
    if pickup_release_target(event) is not None or (event['kind']=='note' and (event.get('summary') or '').startswith(PICKUP_RELEASE)):
        # Here too, so of a release and a second pickup at once the push order decides, and an ended window is judged
        # again on every attempt by the machine posting it.
        why=pickup_release_problem(events,same,event)
        if why: raise PickupTaken(why)
    if detail_value(event,'release-basis')==closed_windows.BASIS and (event['kind']=='release' or event.get('touches')):
        why=closed_release_problem(events,same,event)
        if why: raise ValueError(why)
    if event['kind']=='submit':
        current=reduce_workflow(same,view.now_utc())
        if current['claim'] is None or view.parse_ts(current['claim']['lease_until']) <= view.now_utc():
            raise ValueError('claim expired; reclaim before submission')
    w=reduce_workflow(same+[event],view.now_utc())
    if w['errors']: raise ValueError('; '.join(w['errors']))
    if event['kind'] in ACK_KINDS:
        receipt = ack_receipt if ack_receipt is not None else {'base': event['reply_to'], 'ids': []}
        if (not isinstance(receipt, dict) or not isinstance(receipt.get('base'), str)
                or not isinstance(receipt.get('ids'), list) or not all(isinstance(i, str) for i in receipt['ids'])):
            raise ValueError(f"unreadable local acknowledgment record; sync the request and prepare a new {event['kind']}")
        ack_newer_lines(event['kind'], same, w['request'], event['reply_to'], _actor(event), receipt['ids'],
                        prepared_base=receipt['base'])
    if event['kind'] == 'claim' and view.parse_ts(event['lease_until']) <= view.now_utc():
        raise ValueError('new claim already expired')
    return events,same,None


def exhausted_post_error(event, stderr):
    # Push may print a URL containing user info. Retain the reason without publishing URL credentials.
    reason=re.sub(r'(?<=://)[^\s/@]+@','<redacted>@',stderr).strip()[-1200:]
    return ValueError(f"{LOST_POST}; sync first, then use `retry --event-id {event['event_id']}` "
                      'with the original --agent, --session, --policy and project or source if it is missing.'
                      + (' Last push error: '+reason if reason else ''))


def lost_reason(ex):
    """The last push error a lost post carries, for a message that replaces the `retry` advice."""
    why=str(ex).partition('Last push error:')[2].strip()
    return ' Last push error: '+why if why else ''


def _post_fetch(root, event, rel, *, before_push=None, landed=None, ack_receipt=None):
    """Default transport: fetch, validate against the fetched tree, add the event as one commit through the object
    store, push; a rejected push (another writer won) waits a moment, fetches again and revalidates, POST_ATTEMPTS times."""
    repo=bt.Repo(root)
    rejections=[]
    encrypted='git-crypt' in run(repo.top,'check-attr','filter','--',repo.prefix+str(rel)).stdout.decode()
    text=(json.dumps(event,ensure_ascii=False,indent=2)+'\n').encode()
    for attempt in range(POST_ATTEMPTS):
        if rejections: wait_after_lost_push(len(rejections))
        with snapshot(root, fresh=attempt>0 or 'decision' in event, optimistic=attempt==0 and 'decision' not in event) as dest:
            if not (dest/bc.CONFIG).is_file():
                # Fail closed: an unpushed local board.json must not decide who reads a post (measured: a migration window).
                raise ValueError(f'the remote of this board has no {bc.CONFIG} yet: commit and push it before posting')
            cfg=bc.load(dest)  # the remote's settings decide, not a stale local copy
            if cfg['encryption']=='git-crypt' and not encrypted: raise ValueError('board event encryption is not configured')
            base=(dest/bt.BASE_FILE).read_text().strip()
            try:
                events,same,existing=_validate_post(dest,event,cfg,ack_receipt)
            except ValueError:
                # Refused against a read reused from seconds ago: another writer may have moved the thread
                # (measured in a test mixing transports). Read the remote again before deciding.
                if attempt==0 and _REUSED: continue
                raise
            if existing:
                if landed is not None: landed[:]=same
                return event['event_id']
        blob=repo.write_blob(str(rel),text)
        if cfg['encryption']=='git-crypt' and not repo.blob_bytes(blob).startswith(view.GITCRYPT_MAGIC): raise ValueError('refusing to push an unencrypted event')
        sha=repo.commit(base,str(rel),blob)
        if before_push: before_push(attempt)
        if repo.push(sha,rejections=rejections):
            fetched(root,sha); repo.notify(sha); repo.fast_forward(sha,cfg['audience'])
            if landed is not None: landed[:]=same+[event]
            return event['event_id']
    raise exhausted_post_error(event,rejections[-1] if rejections else '')


def _post_clone(root, event, rel, *, before_push=None, landed=None, ack_receipt=None):
    """Previous transport (AGENT_BOARD_TRANSPORT=clone): post through a temporary clone of the remote."""
    with snapshot_clone(root) as dest:
        if not (dest/bc.CONFIG).is_file():
            # Fail closed: an unpushed local board.json must not decide who reads a post (measured: a migration window).
            raise ValueError(f'the remote of this board has no {bc.CONFIG} yet: commit and push it before posting')
        cfg=bc.load(dest)  # the remote's settings decide, not a stale local copy
        # Global user identity may be absent in test/CI; inherit transport identity only.
        for field in ('user.name','user.email'):
            v=run(root,'config','--get',field,check=False).stdout.decode().strip()
            if v: run(dest,'config',field,v)
        encrypted='git-crypt' in run(dest,'check-attr','filter','--',str(rel)).stdout.decode()
        if cfg['encryption']=='git-crypt' and not encrypted: raise ValueError('board event encryption is not configured')
        branch=cfg['branch']
        for attempt in range(POST_ATTEMPTS):
            cfg = bc.load(dest)
            events,same,existing=_validate_post(dest,event,cfg,ack_receipt)
            if existing:
                if landed is not None: landed[:]=same
                return event['event_id']
            p=dest/rel; p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text(json.dumps(event,ensure_ascii=False,indent=2)+'\n')
            run(dest,'add','--',str(rel)); run(dest,'commit','--quiet','-m','Add event')
            blob=run(dest,'show',f'HEAD:./{rel.as_posix()}').stdout
            if cfg['encryption']=='git-crypt' and not blob.startswith(view.GITCRYPT_MAGIC): raise ValueError('refusing to push an unencrypted event')
            if before_push: before_push(attempt)
            pushed=run(dest,'push','origin',f'HEAD:{branch}',check=False)
            if pushed.returncode==0:
                if landed is not None: landed[:]=same+[event]
                return event['event_id']
            if attempt+1<POST_ATTEMPTS: wait_after_lost_push(attempt+1)
            run(dest,'fetch','--quiet','origin',branch)
            # Reset only this disposable checkout, then revalidate the transition
            # against the winner. A concurrent claim cannot sneak through rebase.
            run(dest,'reset','--hard',f'origin/{branch}')
        raise exhausted_post_error(event,pushed.stderr.decode(errors='replace'))


SESSION_MODEL_LIB_ENV='AGENT_BOARD_SESSION_MODEL_LIB'   # tests run on a copy of this dir: the companion's path (as OWNER_TURN_LIB_ENV)


def _session_model():
    """Optional companion tool (layer-1 claude-config, cloned next to this engine). Raises when it is absent."""
    lib=os.environ.get(SESSION_MODEL_LIB_ENV) or ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'session_model.py'
    spec=importlib.util.spec_from_file_location('session_model',lib); sm=importlib.util.module_from_spec(spec); spec.loader.exec_module(sm)
    return sm


def native_session(agent, session, events):
    """The native id behind an address: for a role, use the id or legacy prefix in the latest acting session's label."""
    if not session: return None
    if not session.startswith(('role-','resident-')): return session
    names=[(e.get('actor') or {}).get('task') or '' for e in events
           if (e.get('actor') or {}).get('agent')==agent and (e.get('actor') or {}).get('session_id')==session]
    for name in reversed(names):
        if agent == 'codex':
            full = re.match(CODEX_NATIVE_ID+r'(?![0-9a-z-])',name)
            if full:
                return full[0]
        if re.match(r'[0-9a-f]{8}(?![0-9a-z])',name):
            return name[:8]
    return None


def session_state(agent, session, quiet_s=SESSION_ENDED_QUIET_S):
    """Whether the native Claude session at `session` has ended, as far as this machine can tell: 'live' (it is in the
    live registry), 'ended' (this machine holds its transcript, it is not live, and the transcript has been quiet for
    `quiet_s`: an app restart is not an end) or 'unknown' (a role, another vendor, or no transcript here = probably
    another machine's session, whose conductor decides; a session looks absent from every machine but its own).
    Never raises; 'unknown' without the companion tool."""
    if agent!='claude' or not session or is_role(session) or len(session)<8: return 'unknown'
    try:
        sm=_session_model()
        if sm.live_address(session): return 'live'
        hits=[f for root in sm.projects_dirs() for f in glob.glob(os.path.join(glob.escape(root),'*',glob.escape(session)+'*.jsonl'))]
        if hits and time.time()-max(os.path.getmtime(f) for f in hits)>=quiet_s: return 'ended'
    except Exception:
        pass
    return 'unknown'


def live_address(agent, session, events):
    """SendMessage address (`uds:<socket>`) of a Claude session that is alive on this machine, or ''.

    Read from the harness's live registry of every config dir (companion `session_model.live_address`): a session
    started with another config dir (an account-pinned Remote Control server, i.e. a session started from a phone)
    is often not listed by ListAgents and not reachable by name, but its socket address reaches it across config
    dirs and accounts on one machine (measured). A role id resolves through native_session.
    Never raises; '' when unknown, another vendor, or another machine.
    """
    if agent!='claude' or not session: return ''
    sid=native_session(agent,session,events)
    if not sid: return ''
    try:
        hit=_session_model().live_address(sid)
    except Exception:
        return ''
    return (hit or {}).get('address') or ''


def _codex_threads():
    """Optional companion reader of Codex's local threads (layer-1 claude-config next to this engine). Raises when absent."""
    lib=ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'codex_threads.py'
    spec=importlib.util.spec_from_file_location('codex_threads',lib); ct=importlib.util.module_from_spec(spec); spec.loader.exec_module(ct)
    return ct


def codex_queue_note(session, events, thread_key, lead='次に動く', *, message=None, root=None, request=None):
    """The command that hands a Codex thread on this machine one line about the post, or None.

    A Codex session has no SendMessage. The Codex CLI's `codex queue --thread <id> --message <text>` queues a user
    message for an existing thread: a thread loaded in a running client gets it as a new turn after its current turn;
    a thread not open anywhere gets it when it is next opened (measured; reader = claude-config
    scripts/lib/codex_threads.py). The thread id comes from the address or, for a role, from the claimant's name.
    Never raises.
    """
    try:
        ct=_codex_threads()
        tid=ct.resolve(native_session('codex',session,events) or '')
        if not tid: return None
        held=ct.held_lock_ids()
        state=('生きている = 今の turn の後に新しい turn として届く' if held and tid in held else
               '今は開いていない = 次に開いた時に届く' if held is not None else '生きているかは読めない')
        rows=ct.thread_rows([tid])
        if held is not None and not rows and tid not in held: return None  # not a thread of this machine
        msg=message or f"掲示板 {thread_key}: 書き込みあり。 inbox --agent codex --session {session} --sync で読む"
        if message is None and root is not None and request and session==tid and (rows or (held is not None and tid in held)):
            command=shlex.join(['python3',str((ENGINE/'board.py').resolve()),'show','--root',str(Path(root).resolve()),
                                '--agent','codex','--session',tid,'--request',request,'--sync'])
            if not any(c in command for c in '`\r\n'):
                msg=(f"掲示板 {thread_key}: 割当を同期して読む。まず単独で実行: `{command}`\n"
                     "今回の依頼の Git 担当と着手前の確認をこの表示から読む。以前の依頼や起動文の例外は引き継がない。")
        command=ct.queue_hint(tid,msg)
        if root is not None and (Path(root)/bc.CONFIG).is_file() and bc.load(root).get('codex_model_policy'):
            command=shlex.join(['python3',str(codex_launcher()),'queue','--thread',tid,
                                '--board-root',str(Path(root).resolve()),'--message',msg])
        return f"→ {lead} codex/{tid[:8]} に知らせる ({state}。 Codex に SendMessage は無い): {command}"
    except Exception:
        return None


def role_agent(addr, events):
    """The vendor that acts under an address: for a role id, the agent of the latest event posted under it (a role is
    not one vendor: CONTRACT.md#role-any-agent; a request to `claude` + a role may be claimed by a Codex thread), else
    the address's own agent."""
    sid=(addr or {}).get('session_id')
    if not is_role(sid): return (addr or {}).get('agent')
    acted=[(e.get('actor') or {}).get('agent') for e in sorted(events,key=lambda e:e.get('created_at','')) if (e.get('actor') or {}).get('session_id')==sid]
    return acted[-1] if acted else addr.get('agent')


def owner_reviewer_window(cfg, events, request, reviewer, now):
    """Resolve a review destination on the originating host without moving review authority."""
    if cfg.get('audience') != 'owner' or request.get('source_policy') != 'ordinary':
        return None
    parent = request['actor']
    if not same_host(parent.get('instance'), this_host()):
        return None
    role = reviewer['session_id']
    agent = reviewer['agent']
    if routes.UUID.fullmatch(role):
        return role
    project = request['project']['key']
    separate = SEPARATE_REVIEWER_LINE in (request.get('details') or '').splitlines()
    owner_role = role == f'role-{project}-owner-review' or routes.catalog(cfg, project).get(role) == ('owner', agent)
    if not separate and agent == parent['agent'] and owner_role:
        return routes.native(parent)
    if not is_role(role) or agent not in routes.PRODUCTS:
        return None
    try:
        host = parent['instance'].partition('@')[2]
        window, _ = routes.standing_window(events, {role: ('desk', agent)}, agent, f'{agent}@{host}', now,
                                           pins=cfg.get('review_claim_receipts'))
        return window
    except ValueError:
        return None


def review_window_open(agent, window, *, current_requester=False):
    if agent == 'claude':
        return bool(live_address(agent, window, []))
    if agent != 'codex':
        return False
    try:
        threads = _codex_threads()
        rows = [row for row in threads.thread_rows(ids=[window]) if row.get('id') == window]
        if len(rows) != 1:
            return False
        row = rows[0]
        source = row.get('source')
        return (row.get('archived') == 0 and bool(source) and source != 'exec' and not threads.is_subagent(row)
                and (current_requester or window in (threads.held_lock_ids() or ())))
    except (ImportError, AttributeError, OSError, ValueError):
        return False


def ordinary_codex_app_request(cfg, request):
    return (cfg.get('audience') == 'owner' and request.get('source_policy') == 'ordinary'
            and request['actor']['agent'] == 'codex' and not request.get('initial_reviewer')
            and parse_codex_details(request.get('details')).get('surface') == 'codex-app')


def require_codex_launch_reviewer(cfg, events, request, reviewer, now):
    """Check the actual receiver before publishing a new ordinary owner-board Codex app request."""
    if not ordinary_codex_app_request(cfg, request):
        return
    window = owner_reviewer_window(cfg, events, request, reviewer, now)
    agent = reviewer['agent']
    separate = SEPARATE_REVIEWER_LINE in (request.get('details') or '').splitlines()
    current_requester = (not separate and agent == request['actor']['agent']
                         and window == routes.native(request['actor']) and window == os.environ.get('CODEX_THREAD_ID'))
    if not window or not review_window_open(agent, window, current_requester=current_requester):
        raise ValueError('検収役の実窓を確認できません。起票前に、常駐の引受を照合するか '
                         '確認済みの検収窓を --reviewer に完全 ID で指定してください。')
    addresses = [request['assignee']]
    if separate:
        addresses.append(request['actor'])
    if any(row['agent'] == agent and routes.native(row) == window for row in addresses):
        raise ValueError('作業者と検収役の実窓を分けてください。独立検収では依頼元とも別の窓を指定します。')


def counterpart_note(me, ev, events, *, root=None):
    """After a post: one line telling the poster how to reach the session that must act next on this machine
    (post-then-push, CONTRACT#post-then-push): a Claude session's SendMessage address, or for a Codex thread the
    `codex queue` command. A Codex poster has no SendMessage, so a live Claude counterpart is named without asking it to
    send one. A note inside a request reaches the other participant (other_party), whoever's turn it is (measured:
    without the line, a note answering a blocker reached the worker only when someone relayed it by hand). None
    otherwise. Never raises."""
    try:
        same=[e for e in events if e['project']['key']==ev['project']['key'] and e['thread_id']==ev['thread_id']]
        wf=reduce_workflow(same+[ev],view.now_utc())
        thread_key=f"{ev['project']['key']}/{ev['thread_id']}"
        if ev.get('kind')=='accept':
            request=wf.get('request') or {}
            if wf.get('receipt_profile'):
                # The normal desk just closed its own obligation. The durable
                # receipt remains visible; there is no turn for the originator.
                return None
            parent=request.get('actor') or {}
            session=parent.get('session_id') or ''
            reviewer_label=ev.get('actor',{}).get('task') or ''
            if (ev.get('source_policy')!='ordinary' or (wf.get('review') or {}).get('event_id')!=ev['event_id']
                or parent.get('agent')!='codex' or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',session)
                or not same_host(parent.get('instance'),this_host()) or same_session(parent,me)
                or session in reviewer_label or re.match(rf'{session[:8]}(?![0-9a-z-])',reviewer_label)):
                return None
            message=(f"掲示板 {thread_key}: 依頼 {request['event_id']} の受理 {ev['event_id']}。"
                     f"show --request {request['event_id']} --sync で読み、作業子の次の担当・終了・保留を確認する。")
            return codex_queue_note(session,same+[ev],thread_key,'依頼元の',message=message)
        note=ev.get('kind')=='note'
        w=other_party(wf,me) if note else wf.get('waiting_on')
        lead='相手の' if note else '次に動く'
        if not w or same_session(w,me): return None
        cfg = bc.load(root) if root is not None and (Path(root)/bc.CONFIG).is_file() else {}
        if w.get('session_id') not in routes.catalog(cfg, ev['project']['key']):
            w=dict(w,agent=role_agent(w,same+[ev]))
        if w.get('agent')=='codex':
            req=wf.get('request')
            if (req and not wf['errors'] and not req.get('receipt_profile') and wf['status'] in {'blocked','submitted'}
                    and same_session(w,wf['reviewer']) and is_role(w['session_id'])
                    and not native_session('codex',w['session_id'],same+[ev])):
                window=owner_reviewer_window(cfg, events, req, w, view.now_utc())
                if window:
                    message=f"掲示板 {thread_key}: 書き込みあり。 inbox --agent codex --session {w['session_id']} --sync で読む"
                    return codex_queue_note(window,same+[ev],thread_key,lead,message=message,root=root)
            request=(req['event_id'] if req and req['source_policy']=='ordinary' and not wf['errors']
                     and wf['status'] in {'requested','working','stale','revision'} and same_session(w,wf['assigned_to']) else None)
            return codex_queue_note(w.get('session_id'),same+[ev],thread_key,lead,root=root,request=request)
        addr=live_address(w.get('agent'),w.get('session_id'),same+[ev])
        if not addr: return None
        who=_who(w)
        if me and me[0]=='codex':
            return (f"→ {lead} {who} はこの機械で生きている ({addr})。 Codex には SendMessage が無い = 相手は自分の watch"
                    " か次の --sync で読む (Claude 側は request・claim・submit の後に watch を回す)。 急ぐなら本人に 1 行")
        return (f"→ {lead} {who} はこの機械で生きている: SendMessage の to = {addr} で thread id と書いた中身を 1 行"
                " (名前で届かない別の設定フォルダ・別アカウントの session にもこの宛先なら届く)")
    except Exception:
        return None


TURN_STATES=('requested','revision','submitted','blocked')   # the next move waits on one session (working = it is moving; stale = a lease, no post)


def last_transition(events, request_id):
    """The event that moved the request into its current state (the same transitions live_pickup counts), or None."""
    evs=[e for e in events if e.get('request_id')==request_id and
         (e.get('kind') in PICKUP_RESET or (e.get('kind')=='update' and e.get('reply_to')))]
    return evs[-1] if evs else None


def _native_match(nid, me):
    """Whether a native id or its 8-character prefix (the board's form) names the session `me` (a full or prefix id)."""
    nid,me=str(nid or ''),str(me or '')
    return len(nid)>=8 and len(me)>=8 and (me.startswith(nid) or nid.startswith(me))


def turn_rows(events, now=None, states=TURN_STATES):
    """Open requests whose next move waits on one Claude session, as rows with `native` = that session's native id (or
    its 8-character prefix): the native address on the turn, or for a role id the session that last acted under it with
    its id in its name (native_session). A role nobody has acted under yet, on a submission or a question, is the
    requester's to answer (the requester reviews under the standing reviewer id while it is alive): `native` = the
    requester's. None when no Claude session is known (a Codex address, an unnamed role on a fresh request).

    Why (measured): a requester answered a Codex worker's first question and ended its turn without watching again; the
    worker's second question waited about 85 minutes until the owner asked. Codex has no SendMessage, so only the board said
    whose turn it was, and the requester's own end-of-turn check is the place that reads it (board-post-reach-check.py)."""
    now=now or view.now_utc()
    threads={}
    for e in events: threads.setdefault((e['project']['key'],e['thread_id']),[]).append(e)
    out=[]
    for (proj,tid),thread in threads.items():
        if not any(e.get('kind')=='request' and e.get('schema_version')==2 for e in thread): continue
        w=reduce_workflow(thread,now)
        st=w.get('status'); wo=w.get('waiting_on') or {}
        if st not in states or not w.get('request') or not wo.get('session_id'): continue
        sid=wo['session_id']
        if is_role(sid):
            nid=native_session('claude',sid,thread)
            if nid is None and st in ('submitted','blocked'):
                ra=w['request'].get('actor') or {}
                nid=native_session('claude',ra.get('session_id'),thread) if ra.get('agent')=='claude' else None
        else:
            nid=sid if wo.get('agent')=='claude' else None
        rid=w['request']['event_id']; ev=last_transition(thread,rid) or w['request']
        out.append({'request_id':rid,'project':proj,'thread_id':tid,'status':st,'label':LABELS.get(st,st),
                    'waiting_on':{'agent':wo.get('agent'),'session_id':sid},'native':nid,
                    'event_id':ev['event_id'],'kind':ev.get('kind'),'created_at':ev.get('created_at'),
                    'by':(ev.get('actor') or {}).get('agent'),
                    'title':' '.join(str(w['request'].get('summary') or '').split())[:200]})
    return out


def turns_for(events, me, now=None, states=TURN_STATES):
    """turn_rows whose `native` names the Claude session `me` (full id or prefix)."""
    return [r for r in turn_rows(events,now,states) if _native_match(r['native'],me)]


def codex_target_model(to_session):
    """(model, effort) of a Codex thread on this machine (local state, read-only), or None. Never raises."""
    try:
        ct=_codex_threads(); tid=ct.resolve(to_session)
        rows=ct.thread_rows([tid]) if tid else []
        return (rows[0].get('model'),rows[0].get('reasoning_effort'),tid) if rows and rows[0].get('model') else None
    except Exception:
        return None


def effort_note(got, want):
    """The tail added when the addressed live session's known effort is not the --effort asked for. Not a refusal,
    unlike a model mismatch: an effort is switched without losing the context (desktop: set_session_effort)."""
    if not want or not got or got.lower()==want.lower(): return ''
    return f" effort は {got} で --effort {want} と違う = 送る前に相手の effort を {want} にする (desktop なら set_session_effort) か、 文面に書く。"


def target_model_note(to_session, expect=None, agent=None, effort=None):
    """One line about the model the addressed session actually runs on, read before posting (never after).

    The title tag and the chip text do not decide a session's model; its transcript's last assistant turn does
    (layer-1 scripts/lib/session_model.py). A role id names a session that does not exist yet, so its model is
    whatever the app opens it with. With `expect` (a tier such as fable / opus, or a model-id substring), a
    known model that does not match refuses the post; an unknown model (another machine, no answer yet) is
    reported and lets the post through. With `effort`, a live session's known effort (the desktop app's record, or
    Codex's local state) that differs is reported. Rule: claude-config/conventions/multi-session-coordination.md#delegate-model-routing
    """
    if not to_session: return None
    if to_session.startswith(('role-','resident-')):
        return (f"宛先 {to_session} は役割 id = まだ無い session。 この request が出す起動の 1 行で開けば model と effort は固定"
                f" (model = --expect-model、 effort = --effort。 無ければ owner の既定、 それも無ければ起票元と同じ)。 手で開く窓 (chip・別の機械) では成り行き = hand-off 文の model の行が頼り。")
    if agent=='codex':
        got=codex_target_model(to_session)
        if not got:
            return f"宛先 codex/{to_session[:8]} の model はこの機の Codex の記録に無い (別の機の thread か、 まだ無い)。 仕事の難しさに合うかは送る前にしか直せない = 相手に model を聞くか文面に書く。"
        model,got_effort,tid=got
        line=(f"宛先 codex/{tid[:8]} の実際の model = {model}{(' effort '+got_effort) if got_effort else ''} (Codex の手元の記録)。 仕事の難しさに合うか送る前に見る (規約 #delegate-model-routing)。"
              +effort_note(got_effort,effort))
        if expect and expect.lower() not in model.lower():
            raise ValueError(f"宛先の model が --expect-model {expect} と違う: {model}。 合う宛先に変える / 自分でやる / 本人に 1 行で聞く。 承知の上なら --expect-model を外して送る")
        return line
    try:
        sm=_session_model()
        rows=[sm.describe(s) for s in sm.resolve(to_session)]
    except Exception:
        rows=[]
    known=[r for r in rows if r.get('model')]
    if not known:
        if expect: return f"宛先 {to_session[:8]} の model はこの機の記録に無い (別の機の session か、 まだ応答が無い) = --expect-model {expect} は確かめられない。 送る前に相手の機で session-model.py を回すか、 相手に聞く。"
        return f"宛先 {to_session[:8]} の model はこの機の記録に無い (別の機の session か、 まだ応答が無い)。 仕事の難しさに合うかは送る前にしか直せない = 相手に model を聞くか文面に書く。"
    r=known[0]
    line=(f"宛先 {r['sessionId'][:8]} の実際の model = {r['model']} (tier {r['tier']}、 最後の応答 {r['model_at'][:16]}{', name=' + r['name'] if r.get('name') else ''})。 仕事の難しさに合うか送る前に見る (規約 #delegate-model-routing)。"
          +effort_note(r.get('app_effort') or '',effort))
    if expect and expect.lower() not in (r['model'].lower(), r['tier'].lower()) and expect.lower() not in r['model'].lower():
        raise ValueError(f"宛先の model が --expect-model {expect} と違う: {r['model']} (tier {r['tier']})。 合う宛先に変える / 自分でやる / 本人に 1 行で聞く (名指しの宛先でも同じ)。 承知の上なら --expect-model を外して送る")
    return line


REVIEW_INTENT=re.compile(r'(?i)盲検|査読|レビュー|blind|cold-?eyes|referee|\breview(?:s|er|ed)?\b')
REVIEW_TARGET_CHECK=ENGINE.parent/'scripts'/'check-review-target.py'


def review_words(text):
    """[(word met, the path it sits in or '')] of REVIEW_INTENT in a request's text, for the refusal: a word met only
    inside a path or an anchor (`#review-desk`) told the requester nothing about its own sentence (measured: requests
    that ask for no review were refused four times, and the requester searched the prose for the word)."""
    out=[]
    for tok in re.split(r'[\s、。，「」『』()（）〔〕]+',text or ''):
        m=REVIEW_INTENT.search(tok)
        if m: out.append((m.group(0),tok if re.search(r'[/#]|\.[A-Za-z]{2,5}$|^`?role-',tok) else ''))
    return list(dict.fromkeys(out))


def check_review_target(a):
    """A blind review is only as blind as its target (conventions/cold-eyes-isolation.md#contamination-channels (d)).

    A request whose summary or acceptance reads like a review names the referee copy the receiver opens
    (--review-target; scripts/check-review-target.py: no comment text left) or says --not-blind (the receiver may
    read the repository and its records). Measured: a deny list in the spec did not stop a header comment of the
    target that recorded the previous round's verdict. A person's request (--agent human, e.g. a chat bridge) is
    their own words, not an agent's spec, and is not gated."""
    targets=[str(Path(t).expanduser()) for t in (getattr(a,'review_target',None) or [])]
    if targets:
        p=subprocess.run([sys.executable,'-I',str(REVIEW_TARGET_CHECK),*targets],capture_output=True,text=True,timeout=60)
        if p.returncode==1:
            raise ValueError('--review-target は referee copy でない (対象 file 自体が来歴を運ぶ):\n'+p.stdout[-2000:])
        if p.returncode: raise ValueError('check-review-target.py が走らなかった: '+(p.stderr or p.stdout)[-600:])
        if '⚠️' in p.stdout:   # warnings (not refused): a sentence that may read as the target's own revision history
            print(p.stdout.rstrip()[-2000:],file=sys.stderr)
        for t in targets:
            q=subprocess.run(['git','-C',str(Path(t).parent),'ls-files','--error-unmatch',Path(t).name],capture_output=True)
            if q.returncode:
                print(f'⚠️ {t} は git に登録されていない = 別の機械の受け手には届かない (commit + push してから投稿する)',file=sys.stderr)
        a.reference=list(dict.fromkeys([*a.reference,*targets]))
        return
    if a.agent=='human' or getattr(a,'not_blind',False): return
    met=' '.join(x for x in (a.summary,a.acceptance) if x)
    if REVIEW_INTENT.search(met):
        words=review_words(met)
        where='、 '.join(f'「{w}」'+(f' (path の中 = {p[:80]})' if p else '') for w,p in words[:4])
        raise ValueError(f'要約が査読に読める (当たった語 = {where or REVIEW_INTENT.search(met).group(0)}): 盲検なら --review-target <comment を剥がした写し>、 受け手に repo と記録を'
                         '読ませる非盲検の検収なら --not-blind (cold-eyes-isolation.md#contamination-channels (d))')


# Policy stage of a request (claude-config conventions/policy-before-implementation.md#machine-nets, CONTRACT.md
# #policy-stage-check): the requester says whether the request asks for a policy only, an implementation of a confirmed
# policy, or work that needs no policy stage. A policy error found after the implementation costs the whole
# implementation (measured), so an unmarked request, and an implementation request quoting no confirmed policy, get a
# one-line notice when the board turns the check on. Notices only: whether to refuse is the owner's call after months
# of records, so the marks go into the request's `details` (one `policy-<key>: <value>` line each).
POLICY_STAGES=('policy','implement','exempt')
POLICY_STAGE_RULE='claude-config conventions/policy-before-implementation.md'
NO_POLICY_STAGE_ITEMS=range(1,9)   # the numbered list at policy-before-implementation.md#no-policy-stage
# The reply-version net: the words the owner kept as decided (返信案・返答の案・英文の答え・draft), unchanged. Calibrated
# on an owner board's past requests (measured): in a spec's body the bare `draft` also fires on other uses (a
# manuscript draft, a `draft_*` tool); a narrower reply-specific word set fires on fewer, and whether to change the
# words is the owner's call (CONTRACT.md#policy-stage-check). The notice is one line either way: an unmarked request
# gets the plain notice when these words are absent.
DRAFT_INTENT=re.compile(r'返信案|返答の案|英文の答え|(?i:\bdraft\b)')
# ... and words that say the request is the policy stage, or quotes a confirmed policy (then nothing is said).
POLICY_ONLY=re.compile(r'方針だけ|方針のみ|方針の段|(?i:\bpolicy (?:only|stage)\b)')
POLICY_CONFIRMED=re.compile(r'確認済みの方針|確認した方針|確定した方針|確定済みの方針|(?i:\bconfirmed policy\b)')
POLICY_SPEC_READ_BYTES=200_000
# The worker's own stop (policy-before-implementation.md#delegating): read first by every worker, so it reaches the
# work without a detector (nothing to misfire). Step 3 of both hand-off texts starts with it.
POLICY_FIRST_HANDOFF=("If the spec asks for an implementation (making or changing a document, code, hook, tool, setting"
    " or rule document, or drafting text sent in the owner's name) but quotes neither a confirmed policy (the owner's"
    " confirming words verbatim, or the file holding the confirmed policy) nor a reason the work needs no policy stage,"
    " submit only the policy and stop, saying so in the submit (claude-config conventions/policy-before-implementation.md"
    "#delegating). Otherwise do the work the spec asks for")
# The upper-tier promise (claude-config conventions/multi-session-coordination.md#upper-tier-scope-handback): a worker
# started on the model kept for work only it can do (Claude's Fable, Mythos counting as Fable; Codex's Astra) does that
# work and hands the rest back as work packages, so the lower tier runs it in parallel and the upper window's turns go
# to the content. It is written into every such hand-off, so a requester who forgot it in the spec still reaches the
# worker; the board decides by the model's family only and never judges the work from its words (the requester's
# --reason, when given, names the upper-tier work and already stands in the hand-off's first line).
UPPER_TIER_SCOPE_REF="claude-config conventions/multi-session-coordination.md#upper-tier-scope-handback"


# A paper the work needs, not on disk but on arXiv (claude-config conventions/web-tools.md#arxiv-source-fetch): the worker
# reads on, and a window that talks with the owner gets the file. Measured, in one request: the spec said to mark what is
# not on disk as unverified, and the worker handed arXiv papers back as work packages; with the spec changed to fetch them
# on the spot, quoting the owner, the worker still did not, because the desktop app's windows save a file only after the
# owner allows it in that window's own chat (#fetch-permission there). So this text names what the worker can do without
# the file and says not to download it: a window of another kind (Codex, the CLI) may not carry the app's rule itself. It
# stands in every worker's hand-off (a test on the spec's words for literature would miss specs), after the upper-tier
# paragraph, whose work-package rule it limits.
def source_fetch_handoff(codex=False):
    tell="in a `note`" if codex else "in one line (SendMessage)"
    return (" A paper the work needs that is on arXiv but not on disk: read its HTML version without saving a file"
            " (claude-config scripts/page-text.py https://arxiv.org/html/<id>vN) and list its id and version in the submit."
            " If you need the file itself, do not download it in this window unless the owner asks for it here: ask the"
            " requester "+tell+" and go on. Do not leave the paper as unverified or write a work package for it"
            " (claude-config conventions/web-tools.md#arxiv-source-fetch).")


def upper_tier_handoff(model=None, *, codex_family_word=None, reason=None):
    """The upper-tier paragraph for a hand-off, or '' for any other model. Claude: model_tier(model) == 'fable'. Codex:
    the family word is 'astra'. The work package names what a worker that never saw the upper window's conversation
    needs to act on it."""
    if codex_family_word is not None: upper=codex_family_word.lower()=='astra'
    else: upper=bool(model) and model_tier(model)=='fable'
    if not upper: return ''
    tell=(" (the requester reads the board)" if codex_family_word is not None
          else " and send the requester one line that you wrote it (SendMessage: the board is no push)")
    return (" This window runs on the upper model tier: do only the work that needs this model, the content you decide"
            " yourself (derivations, how formulas and numbers are handled, the criteria a check compares against, the cause"
            " when a result disagrees)"+(", as the reason above names it for this request" if reason else '')+"."
            " Right after your claim, post a `note` that splits the spec's work item by item into upper-tier and lower-tier"
            " work; when unsure, put an item on the lower tier. Do not do a lower-tier item yourself (a rewrite once the"
            " content is decided, a rename, documentation beyond your own deliverable, running a check, publishing or pushing):"
            " write each one as a work package in a `note` (the file and place, what to change citing the values decided"
            " here, the check that shows it done with its command and passing value, and what not to touch; readable"
            " without this conversation)"+tell+". In the submit, list any lower-tier item you did yourself ("
            +UPPER_TIER_SCOPE_REF+").")


def policy_stage_details(a):
    """The `details` lines a request's policy stage marks write (empty when no --stage): kept on the event so the
    owner can later read how often each stage was used and how often an implementation quoted its policy."""
    stage=getattr(a,'stage',None)
    if not stage: return ''
    one=lambda s,n: ' '.join(str(s or '').split())[:n]
    lines=[f'policy-stage: {stage}']
    if getattr(a,'policy_ref',None): lines.append(f"policy-ref: {one(a.policy_ref,400)}")
    if getattr(a,'policy_quote',None): lines.append(f"policy-quote: {one(a.policy_quote,600)}")
    if getattr(a,'stage_reason',None): lines.append(f"policy-stage-reason: {one(a.stage_reason,400)}")
    return '\n'.join(lines)


def request_stage(details):
    """What a request's policy-stage lines (policy_stage_details) let a worker do with a protected file, for the hand-off
    text: 'implement-ref' (an implementation of a committed policy file: the reviewer's approval event is open, as
    edit_approval_details checks), 'policy' (a policy only: no implementation), else 'other' (exempt, unmarked, or an
    implementation quoting only the owner's words). Measured: the hand-off named the reviewer's approval for every
    request, the board refused it for an exempt one, and the worker found that out only after the guard stopped it."""
    d=details or ''
    stage=re.search(r'^policy-stage: (\S+)$',d,re.M)
    if stage and stage.group(1)=='policy': return 'policy'
    if stage and stage.group(1)=='implement' and re.search(r'^policy-ref: \S',d,re.M): return 'implement-ref'
    return 'other'


def _request_spec_texts(a):
    """The spec files a request names (--spec-local, else its references), read up to a cap; unreadable ones skipped."""
    out=[]
    for p in [x for x in [getattr(a,'spec_local',None)] if x]+list(getattr(a,'reference',None) or []):
        q=Path(str(p)).expanduser()
        if not q.is_absolute() and getattr(a,'source',None): q=Path(a.source)/q
        try: out.append(q.read_bytes()[:POLICY_SPEC_READ_BYTES].decode('utf-8','replace'))
        except OSError: continue
    return out


RESTRICTED_UNWRITTEN=(('--session-name','session_name'),('--stage','stage'),('--stage-reason','stage_reason'),
    ('--policy-quote','policy_quote'),('--policy-ref','policy_ref'),('--review-target','review_target'))


def restricted_dropped_note(a):
    """One notice line for a restricted post given flags the board accepts but does not write into the event, or ''.

    Measured: these passed without a word and were missing from the event (`request --preview`), so a requester who
    marked the policy stage could not tell it was gone (CONTRACT.md, encrypted-metadata-only: the stage lives in the spec)."""
    if getattr(a,'policy',None)!='encrypted-metadata-only': return ''
    given=[flag for flag,attr in RESTRICTED_UNWRITTEN if getattr(a,attr,None)]
    if not given: return ''
    stage=any(f in given for f in ('--stage','--stage-reason','--policy-quote','--policy-ref'))
    return (f"ℹ️ restricted の投稿は {', '.join(given)} を event に書かない (断らずに落とす)"
            +(" = 方針の段の印は spec の file に書く" if stage else '')+"。 書かれる形は --preview で見られる")


def policy_ref_problem(cfg, a):
    """A request's --policy-ref read when it is posted the way the reviewer's approval (approve-edit) reads it later:
    `<repo>/<path>` committed at HEAD in a repository directly under the work root (_policy_problem). '' when it reads.
    Measured: the post checked the path relative to the request's source checkout and the approval read it from the work
    root, so a path without the repository's name passed the post and was refused at the approval, and the path with it
    drew "not found" at the post. A collaborators board has no approve-edit: there a path relative to the source is enough."""
    ref=str(a.policy_ref).strip(); ws=touch_base(getattr(a,'root',None))
    why=_policy_problem(ws,ref)
    if not why: return ''
    p=Path(ref.split('#',1)[0]).expanduser(); src=getattr(a,'source',None)
    if not p.is_absolute() and src: p=Path(src)/p
    if not p.is_file():
        return f"--policy-ref {ref} が見つからない ({why})。 確認済みの方針の file を commit してから出す"
    if cfg.get('audience')!='owner': return ''
    try: rel=p.resolve().relative_to(Path(ws).resolve()).as_posix()
    except ValueError: rel=''
    fix=_policy_problem(ws,rel) if rel else '作業ルートの外'
    anchor='#'+ref.split('#',1)[1] if '#' in ref else ''
    return (f"--policy-ref {ref} は手元に在るが、 検収係の承認 (approve-edit) は作業ルートの直下の <repo>/<path> を HEAD で読む"
            f" = 承認の時に読めない ({why})。 "+(f"repo の名から書く = --policy-ref {rel}{anchor}" if not fix else f"直す: {fix}"))


def policy_stage_note(cfg, a, texts=None):
    """One notice line for a request whose policy stage needs a look, or ''. Only on a board whose board.json sets
    `policy_stage_check` ({"rule": "<where the rule is written>", "confirmed_words": [<extra words>]}); a board
    without it (the engine's default, a collaborators board unless it sets one) and a restricted request say nothing."""
    pc=cfg.get('policy_stage_check')
    if not pc or a.command!='request' or a.policy=='encrypted-metadata-only': return ''
    rule=(pc.get('rule') if isinstance(pc,dict) else '') or POLICY_STAGE_RULE
    stage=getattr(a,'stage',None)
    if stage=='implement' and not (getattr(a,'policy_quote',None) or getattr(a,'policy_ref',None)):
        return (f"⚠️ 実装の段 (--stage implement) なのに、 確認済みの方針の引用 (--policy-quote '<本人の確認の発言>') も"
                f" file (--policy-ref <確認済みの方針の file>) も無い = worker は方針だけを出して止まる (規則 = {rule})")
    if stage=='implement' and getattr(a,'policy_ref',None):
        why=policy_ref_problem(cfg,a)
        if why: return f"⚠️ {why} (規則 = {rule})"
    if stage=='exempt':
        m=re.match(r'\s*(\d+)\s*[:：.、 ]\s*(\S.*)',getattr(a,'stage_reason',None) or '')
        if not m or int(m.group(1)) not in NO_POLICY_STAGE_ITEMS:
            return (f"⚠️ 方針の段を立てない作業 (--stage exempt) には --stage-reason '<一覧の番号 1〜8>: <1 行の理由>' を書く"
                    f" (一覧 = {rule}#no-policy-stage)")
    if stage: return ''
    extra=[w for w in ((pc.get('confirmed_words') or []) if isinstance(pc,dict) else []) if isinstance(w,str) and w]
    body='\n'.join([a.summary or '',a.acceptance or '',*(texts if texts is not None else _request_spec_texts(a))])
    confirmed=POLICY_CONFIRMED.search(body) or any(w in body for w in extra)
    if DRAFT_INTENT.search(body) and not POLICY_ONLY.search(body) and not confirmed:
        return (f"⚠️ 返信・返答の起草を頼む request に、 方針の段 (「方針だけ」) も確認済みの方針の引用も無い = 先に方針だけの"
                f" request を出すか、 確認済みの方針を引いて --stage implement で出し直す (規則 = {rule}#drafting)")
    return (f"ℹ️ この request に段の印が無い: --stage policy (方針だけ) / implement (--policy-quote か --policy-ref を添える) /"
            f" exempt (--stage-reason '<番号>: <理由>') のどれかを書く (規則 = {rule}#delegating)")


REVIEW_FORM_DOC='CONTRACT.md#accept-review-form'
# A "check" that only names an artifact (a commit, a file, a link) shows the artifact exists, not that it is right
# (measured: acceptances whose only evidence was the deliverable's commit passed the one-reference gate).
_REF_ONLY_RE=re.compile(r'[\w.\-]+@[0-9a-f]{7,40}|[\w.\-~/]+\.[A-Za-z0-9]{1,5}(?:#[\w.\-]+)?|https?://\S+')
# A conclusion re-picked from the submission's own facts: '<facts> → <option>' or 'none: <why>' (measured: an acceptance
# whose checks all confirmed the submission's facts passed a conclusion that the submission's own list of added inputs
# placed in another of the request's options).
_VERDICT_RE=re.compile(r'(?s)none:\s*\S.*|.*\S\s*(?:→|->)\s*\S.*')
# what carries a follow-up after the accept: an open request's id, a TODO id (todo:<repo>:<id> or a dated slug that is
# not a file name), a question's label (〔問 H12〕, with or without the brackets)
_CARRIER_RE=re.compile(r'\b\d{8}T\d{6}Z-(?:claude|codex|human|other)-[0-9a-f]{6}\b|todo:[\w.-]+:[\w-]+'
                       r'|(?<![/\w])20\d\d-\d\d-\d\d-[a-z0-9][a-z0-9-]{5,}(?!\.md|[\w/-]*\.\w+)|〔?問 [A-Z]\d+〕?')


def leftover_without_carrier(leftover, cfg):
    """The --leftover lines that wait on the owner's action outside the chat (folding a section, pressing a heading,
    logging in) and name no carrier (an open request's id, a TODO id, a question's label). After the accept nothing
    lists such a line (measured: a leftover 'the owner folds the trial section once' on an accepted request; the
    worker was folded, its watch stopped, and nobody noticed the fold for a day). The owner's names come from
    board.json `owner_names`; the general word for the owner is always one."""
    who='|'.join(['本人',*(re.escape(n.strip()) for n in (cfg.get('owner_names') or []) if isinstance(n,str) and n.strip())])
    wait=re.compile(rf'(?:{who})(?:さん)?が?[^。]{{0,40}}?(?:畳|押し|押す|操作|ログイン)|畳まれたら|畳むまで|押されたら|押すまで')
    return [l for l in leftover if wait.search(l) and not _CARRIER_RE.search(l)]
# A question decided at review whose reason only points at an earlier decision ("〜の裁定どおり", a ledger item number,
# "前例") with no word for that decision's premise: warned, never refused (claude-config conventions/actor-attribution.md
# #premise-before-rank; measured: an acceptance kept a placement "as the ledger's ruling" after a later draft had removed
# its reason). Calibrated on an owner board's past acceptances: a few percent of the decided lines warn, the measured
# case among them, and the line that decided it again with the premise does not. The count goes into the event so that
# the threshold can be revisited.
_PRECEDENT_RE=re.compile(r'(?<!推す)(?:裁定|決定|判断|判定|答え|決め|台帳|依頼書|前例|基準)[^()（）=、。]{0,8}?(?:どおり|通り)'
                         r'|(?:裁定|決定|判断)[^()（）]{0,80}?決めて(?:いる|いた)|台帳\s*[A-Z]{1,2}\d'
                         r'|\b[A-Z]{1,2}\d+(?:\s*の\s*\d+)?\s*(?:どおり|通り)|前例')
_PREMISE_RE=re.compile(r'前提|成り立|趣旨|still holds?|premise',re.I)


def precedent_without_premise(decided):
    """The --decided lines whose reason (after '=>') rests on an earlier decision without saying its premise holds."""
    return [d for d in decided if _PRECEDENT_RE.search(d.partition('=>')[2]) and not _PREMISE_RE.search(d.partition('=>')[2])]


def _owner_grounds():
    """The closed list of reasons a question needs the owner's own ruling = the owner-asks ledger's GROUNDS (one list
    for both gates), read from the sibling engine file; the bare keys if it cannot be loaded."""
    try:
        spec=importlib.util.spec_from_file_location('board_asks',ENGINE/'board_asks.py'); m=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m); return dict(m.GROUNDS)
    except Exception:
        return {k:k for k in ('protected','rule','outbound','choice','policy','fact')}


SPEC_READ_MAX=300_000   # bytes of one referenced spec read by review_prior (larger files are skipped)


def engine_mark(e):
    """Whether the event is a note the engine posts by itself: a touch / untouch declaration (it carries `touches`) or a
    launch / pickup mark (board-view TOOL_NOTE_PREFIXES) = the views' `tool` notes."""
    return e.get('kind')=='note' and bool(e.get('touches') or (isinstance(e.get('summary'),str)
                                                                and e['summary'].startswith(view.TOOL_NOTE_PREFIXES)))


def _ref_path(ref, ws):
    """A post's --reference / policy-ref as a readable file below the workspace `ws`, or None (a link, a commit, a
    path outside the workspace, a missing or oversized file)."""
    r=str(ref).split('#')[0].strip()
    if not r or re.match(r'[a-z]+://',r) or re.fullmatch(r'[\w.\-]+@[0-9a-f]{7,40}',r): return None
    r=r.split('@',1)[-1] if re.match(r'[\w.\-]+@[^/]',r) else r
    try:
        p=(Path(r) if r.startswith('/') else Path(ws)/r).resolve()
        if not p.is_relative_to(Path(ws).resolve()) or not p.is_file() or p.stat().st_size>SPEC_READ_MAX: return None
    except (OSError,ValueError):
        return None
    return p


def review_prior(events, req, subs, ws=None):
    """Posts in other threads that name this request, its spec or a deliverable of its submissions, oldest first, as
    (event, matched keys) = the decisions taken on top of the work under review. Measured: an acceptance put back to
    the owner questions the owner had already answered under a follow-up request built on the same results file,
    which the reviewer's compacted context no longer held. A file key is its base name only when it is specific (a
    digit and at least 12 characters, e.g. a dated plan); generic names (SESSION.md) are left out.
    With the workspace `ws`, a request in another thread also counts when the spec it references (or its policy-ref)
    names a key: measured, the follow-up request that carried the owner's answer named only its own spec, and only
    that spec named the results file under review (keys found this way are marked `spec:<file>`). Files are read, never
    run. Engine marks (a touch or untouch declaration, a launch or pickup note) are left out: they decide nothing
    (measured: an untouch note that only listed the deliverables' file names came out as a decision built on the work)."""
    keys={req['event_id']}
    for n in list(req.get('references') or [])+[d for s in subs for d in (s.get('deliverables') or [])]:
        base=os.path.basename(str(n).split('#')[0].split('@')[-1].rstrip('/'))
        if len(base)>=12 and re.search(r'\d',base): keys.add(base)
    here=(req.get('project') or {}).get('key'),req.get('thread_id')
    out=[]
    for e in events:
        if ((e.get('project') or {}).get('key'),e.get('thread_id'))==here: continue
        if engine_mark(e): continue
        hay=' '.join(str(x) for x in (e.get('summary'),e.get('acceptance'),e.get('details'),*(e.get('references') or []),
                                      *(e.get('deliverables') or [])) if x)
        hit=sorted(k for k in keys if k in hay)
        if not hit and ws and e.get('kind')=='request':
            refs=list(e.get('references') or [])+re.findall(r'^policy-ref:\s*(\S+)',e.get('details') or '',re.M)
            for p in filter(None,(_ref_path(r,ws) for r in refs)):
                try: text=p.read_text(encoding='utf-8',errors='replace')
                except OSError: continue
                hit+=[f'spec:{p.name}:{k}' for k in sorted(keys) if k in text]
        if hit: out.append((e,hit))
    return sorted(out,key=lambda x:x[0].get('created_at') or '')


SPEC_LINK_RE=re.compile(r'\]\(([^)\s]+)\)')   # a markdown link in a spec
# A path written in a request's summary or acceptance (`plans/x-spec.md`, `<repo>/plans/x.md`, `~/…`): measured, a
# request named its spec only in the summary, so the references held nothing to follow.
SPEC_PATH_WORD=re.compile(r'[~\w.\-]*/[\w.\-/]*\.(?:md|txt|json|ya?ml|tex)\b',re.A)
SPEC_FILES_MAX=40                              # files spec_changes looks at for one request


RULE_DOC_DIRS=('conventions',)   # directories of rule documents (spec_files leaves them out, except the spec itself)


def rule_doc(p, root):
    """Whether the resolved path `p` lies in a rule-document directory (RULE_DOC_DIRS) below the workspace `root`."""
    try: parts=p.relative_to(root).parts[:-1]
    except ValueError: parts=p.parts[:-1]
    return any(d in RULE_DOC_DIRS for d in parts)


def spec_files(req, ws):
    """The request's spec files below the workspace `ws` (its references and its policy-ref, read like review_prior; when
    they name none, the paths its summary and acceptance name, read from the workspace or the request's project
    checkout) and the
    files their markdown links point to below the spec's own directory (one hop), as resolved paths, the spec files
    first. Rule documents (rule_doc) are left out, except the first file named = the request's spec itself."""
    refs=list(req.get('references') or [])+re.findall(r'^policy-ref:\s*(\S+)',req.get('details') or '',re.M)
    first=list(dict.fromkeys(p for p in (_ref_path(r,ws) for r in refs) if p))
    # The spec itself (the first reference) is watched wherever it is; the rule documents a request names besides it
    # (a `conventions/` directory) are left out: other sessions edit them all the time (measured: the largest share of
    # the warnings left after the narrowing below).
    root=Path(ws).resolve()
    first=first[:1]+[p for p in first[1:] if not rule_doc(p,root)]
    proj=(req.get('project') or {}).get('key') or ''
    # the summary's paths only when the references name no spec, and never a rule document: a summary also names the
    # rules it follows, and those change all the time (measured: read alongside the references they made the largest
    # share of the warnings, and a standing request's summary named only its rule)
    for t in ([] if first else SPEC_PATH_WORD.findall(' '.join(str(x) for x in (req.get('summary'),req.get('acceptance')) if x))):
        for cand in ([t] if t.startswith(('/','~')) else [t]+([f'{proj}/{t}'] if proj and proj!='restricted' else [])):
            p=_ref_path(os.path.expanduser(cand),ws)
            if p and p not in first and not rule_doc(p,root): first.append(p); break
    out=list(first)
    for p in first:
        try: text=p.read_text(encoding='utf-8',errors='replace')
        except OSError: continue
        for link in SPEC_LINK_RE.findall(text):
            l=link.split('#',1)[0]
            if not l or re.match(r'[a-z]+:',l): continue
            try: q=(p.parent/l).resolve()
            except (OSError, ValueError): continue
            # only the spec's own materials (below its directory, where its decision records sit): the general rule
            # documents a spec links for context change all the time (measured: they made most of the warnings)
            if q not in out and q.is_relative_to(p.parent.resolve()) and q.is_file() and not rule_doc(q,root): out.append(q)
    return out[:SPEC_FILES_MAX]


SESSION_TRAILER='Agent-Session'               # the commit trailer naming the session that made the commit (claude-config prepare-commit-msg-session.sh)
SPEC_CHANGES_PER_FILE=3                       # commits one spec file adds to the warning and the record
SPEC_CHANGES_SCAN=50                          # commits read per spec file before the worker's own are left out
_NATIVE_RE=re.compile(r'[0-9a-f]{8}[0-9a-f-]*')
_TRAILER_VALUE_RE=re.compile(r'([A-Za-z0-9._-]+):([A-Za-z0-9_-]{8,})')


def own_sessions(a):
    """[(agent, native id)] = the window running this command, as the Agent-Session trailer of its commits names it
    (`<agent>:<id>`): the explicit CLAUDE_CONFIG_AGENT_SESSION, the runtime's session environment (CLAUDE_CODE_SESSION_ID
    for Claude, CODEX_SESSION_ID / CODEX_THREAD_ID for Codex) and the first word of --session-name (8 or more hex
    characters, read as the posting agent's). The trailer is written from the same environment, so these are the ids a
    worker's own commits carry."""
    out=[]
    m=_TRAILER_VALUE_RE.fullmatch((os.environ.get('CLAUDE_CONFIG_AGENT_SESSION') or '').strip())
    if m: out.append((m.group(1),m.group(2)))
    for agent,key in (('claude','CLAUDE_CODE_SESSION_ID'),('codex','CODEX_SESSION_ID'),('codex','CODEX_THREAD_ID')):
        v=(os.environ.get(key) or '').strip()
        if _NATIVE_RE.fullmatch(v): out.append((agent,v))
    head=(getattr(a,'session_name',None) or '').strip().split(' ')[0]
    if _NATIVE_RE.fullmatch(head) and getattr(a,'agent',''): out.append((a.agent,head))
    return list(dict.fromkeys(out))


def own_commit(trailers, own):
    """Whether a commit whose Agent-Session trailer values are `trailers` was made by one of the sessions `own`
    (own_sessions): it carries at least one value and every value names one of them (same agent; one id a prefix of the
    other, both 8 or more characters). A commit without the trailer (a person's, an unwired runtime's) is not."""
    vals=[_TRAILER_VALUE_RE.fullmatch(t.strip()) for t in trailers if t.strip()]
    if not vals or not own or not all(vals): return False
    return all(any(v.group(1)==agent and (v.group(2).startswith(n) or n.startswith(v.group(2))) for agent,n in own if len(n)>=8)
               for v in vals)


def spec_changes(req, ws, *, skip=(), until=None, own_text='', own=()):
    """[(path below ws, commit 8, date, subject)] = the commits made after the request was posted (its created_at; up to
    `until` when given) to its spec files and the files they link (spec_files). The worker's own work is left out: a
    file or a `<repo>@<hash>` commit named in `skip` (the submission's deliverables), a commit whose hash (7 or more
    characters) appears in `own_text` (the submission's summary), and a commit whose Agent-Session trailer names one of
    the sessions `own` (own_sessions = the submitting window; own_commit). At most SPEC_CHANGES_PER_FILE commits a file,
    counted after those are left out. Read-only; a file that git cannot read is left out. CONTRACT.md#submit-spec-changes: measured, an owner's ruling that came after
    a request reached the worker only as a commit to the decision record the spec pointed to (and a message), and the
    worker submitted the first version without it; and a worker that had committed to its spec files itself was warned
    about its own commits."""
    since=req.get('created_at')
    if not since: return []
    root=Path(ws).resolve(); skip_paths=set(); skip_commits=set(re.findall(r'\b[0-9a-f]{7,40}\b',own_text or ''))
    for d in skip:
        m=re.fullmatch(r'[\w.\-]+@([0-9a-f]{7,40})',str(d))
        if m: skip_commits.add(m.group(1))
        else:
            p=_ref_path(d,ws)
            if p: skip_paths.add(p)
    out=[]
    for p in spec_files(req,ws):
        if p in skip_paths: continue
        args=['log',f'--format=%H%x09%cI%x09%(trailers:key={SESSION_TRAILER},valueonly,separator=%x2C)%x09%s',
              f'--since={since}']+([f'--until={until}'] if until else [])+['-n',str(SPEC_CHANGES_SCAN),'--',p.name]
        try: rc,o=_git_out(p.parent,*args)
        except (OSError, subprocess.SubprocessError): continue
        if rc: continue
        kept=0
        for line in o.decode('utf-8','replace').splitlines():
            h,_,rest=line.partition('\t'); date,_,rest=rest.partition('\t'); tr,_,subj=rest.partition('\t')
            if not h or any(h.startswith(c) or c.startswith(h) for c in skip_commits): continue
            if own_commit(tr.split(','),own): continue
            out.append((p.relative_to(root).as_posix(),h[:8],date,subj[:120])); kept+=1
            if kept>=SPEC_CHANGES_PER_FILE: break
    return out


SPEC_POLL_S=60   # watch: how often the worker's side looks whether the repositories of its spec files moved


def spec_change_lines(changes, most=5):
    return [f"  {p} {h} ({d[:16]})「{s}」" for p,h,d,s in changes[:most]]+([f"  ほか {len(changes)-most} 件"] if len(changes)>most else [])


class SpecWatch:
    """For a worker's request watch: the commits another session makes to the request's spec files (spec_files) after the
    watch began. A commit is in no thread, so neither a watch nor `show` told the workers of one shared spec that it had
    changed (measured: a requester's note reached some of the threads, and submissions made to the old text came back).
    One `git rev-parse` per repository every SPEC_POLL_S; the history is read only when a HEAD moved."""

    def __init__(self, req, ws, own):
        self.req,self.ws,self.own=req,ws,own
        self.repos=sorted({top for p in spec_files(req,ws) if (top:=self._top(p))})
        self.heads=self._heads(); self.seen={c[1] for c in self._changes()}; self.next=time.time()+SPEC_POLL_S

    @staticmethod
    def _top(p):
        try: rc,o=_git_out(p.parent,'rev-parse','--show-toplevel')
        except (OSError,subprocess.SubprocessError): return ''
        return '' if rc else o.decode('utf-8','replace').strip()

    def _heads(self):
        out=[]
        for r in self.repos:
            try: rc,o=_git_out(Path(r),'rev-parse','HEAD')
            except (OSError,subprocess.SubprocessError): rc,o=1,b''
            out.append(b'' if rc else o.strip())
        return out

    def _changes(self): return spec_changes(self.req,self.ws,own=self.own) if self.repos else []

    def news(self):
        if not self.repos or time.time()<self.next: return []
        self.next=time.time()+SPEC_POLL_S
        heads=self._heads()
        if heads==self.heads: return []
        self.heads=heads
        new=[c for c in self._changes() if c[1] not in self.seen]; self.seen|={c[1] for c in new}
        return new


def spec_watch_for(a, thread, ws):
    """The SpecWatch of a request watch, or None: only for the session the work is assigned to, while the work is with it
    (a submission waits for its receipt: accept looks at the later commits), and not for a standing request, whose spec
    is a rule document every session edits."""
    w=reduce_workflow(thread,view.now_utc()); req=w.get('request')
    if (not req or req.get('source_policy')!='ordinary' or STANDING_LINE in (req.get('details') or '').splitlines()
            or w.get('status') not in ('requested','working','revision','blocked','stale')
            or not same_session(w.get('assigned_to'),{'agent':a.agent,'session_id':a.session})): return None
    try: return SpecWatch(req,ws,own_sessions(a))
    except Exception: return None   # noqa: BLE001  the watch goes on without it


def spec_changes_after(req, sub, ws, own):
    """The commits made to the request's spec after its submission `sub`, by neither the submitter nor the sessions `own`."""
    who=[((sub.get('actor') or {}).get('agent'),n) for n in [holder_native(sub.get('actor'))] if n]
    at=view.parse_ts(sub['created_at'])
    return [c for c in spec_changes(req,ws,skip=sub.get('deliverables') or [],own_text=sub.get('summary') or '',own=[*own,*who])
            if view.dt.datetime.fromisoformat(c[2].replace('Z','+00:00'))>at]


def spec_change_hint(changes):
    """The warning a submit prints when spec_changes found commits (stderr, last; the post is not stopped)."""
    if not changes: return []
    p,h,d,s=changes[0]
    more=f" ほか {len(changes)-1} 件" if len(changes)>1 else ''
    return [f"⚠️ 依頼の後に、 依頼書か依頼書が指す file が変わっている: {p} {h} ({d[:16]})「{s}」{more}。"
            " 提出がその変更を読んだ後の形かを確かめる (読まずに出したなら、 読み直して直し、 この提出に返す note で新しい commit を"
            "名指して検収役に知らせる = 受け取り待ちの間、 2 回目の submit は載らない)。"
            " この提出の details に spec-changed-after-request の行で残した = 検収の側も読む (CONTRACT.md#submit-spec-changes)"]


def _compactions(native):
    """Context compactions the native Claude session `native` (8+ hex chars) has been through, counted in this
    machine's transcript, or None (another machine, another vendor, no companion tool)."""
    if not native or not re.fullmatch(r'[0-9a-f]{8}[0-9a-f-]*',native): return None
    try:
        sm=_session_model()
        hits=[f for root in sm.projects_dirs() for f in glob.glob(os.path.join(glob.escape(root),'*',glob.escape(native)+'*.jsonl'))]
    except Exception:
        return None
    if not hits: return None
    n=0
    with open(max(hits,key=os.path.getmtime),encoding='utf-8',errors='replace') as f:
        for line in f:
            if '"compact_boundary"' not in line: continue
            try: e=json.loads(line)
            except ValueError: continue
            n+=e.get('type')=='system' and e.get('subtype')=='compact_boundary'
    return n


def separate_reviewer():
    """Whether the request being posted is one its requesting window may not accept (env SEPARATE_REVIEWER_ENV = `1`,
    set by the owner's wiring for a window that has a separate reviewer; CONTRACT.md#separate-reviewer)."""
    return os.environ.get(SEPARATE_REVIEWER_ENV,'').strip()=='1'


def accepting_native(a):
    """The native id of the window running this accept or revise: the first word of --session-name, else the session
    environment (CLAUDE_CODE_SESSION_ID, CODEX_THREAD_ID for Codex). '' when neither says. Measured: reviewers that left
    --session-name out were recorded as `review-nth: unknown`, so which window had reviewed was lost."""
    head=(getattr(a,'session_name',None) or '').strip().split(' ')[0]
    if head: return head
    env=(os.environ.get('CODEX_THREAD_ID' if getattr(a,'agent','')=='codex' else 'CLAUDE_CODE_SESSION_ID') or '').strip()
    return env if re.fullmatch(r'[0-9a-f]{8}[0-9a-f-]*',env) else ''


def borrowed_reviewer_problem(a, events):
    """Why this window may not hand the reviewer role over as `--session <a window's native id>`, or ''. Only that window
    itself may: `--session` is typed by hand, so another window could write the reviewer's id and pass every check of the
    events (measured on a copy of a board). The runtime's own id says which window runs the command; without one (a plain
    terminal, CI) nothing can be told apart and nothing is refused. A role id has its own checks."""
    sid=(a.session or '').split(':')[-1]
    mine=[v for v in ((os.environ.get(k) or '').strip() for k in ('CLAUDE_CODE_SESSION_ID','CODEX_THREAD_ID')) if v]
    if a.agent=='human' or not mine or is_role(a.session) or not re.fullmatch(r'[0-9a-f]{8}[0-9a-f-]*',sid): return ''
    if any(v[:8]==sid[:8] for v in mine): return ''
    now=reduce_workflow([e for e in events if e.get('request_id')==a.request],view.now_utc()).get('reviewer') or {}
    if not same_session(now,{'agent':a.agent,'session_id':a.session}): return ''   # not the reviewer's id: refused on its own grounds
    return (f'検収役の窓 {sid[:8]} の id を、 別の窓 ({mine[0][:8]}) が書いて番を渡すことはできない。 その窓を起こして、 その窓に打たせる'
            ' (起こせなければ本人に聞く。 CONTRACT.md#reviewer-window-hands-over)')


def window_reviewer_note(a, ev, reviewer, events):
    """One line for a request that its own window will have to receive, or ''. When that window ends, nobody can receive the
    submission: only the window itself or the owner's `human` handover moves the role (measured: 12 open requests on three
    boards stood that way, 10 of them with the window already gone). Not refused: a collaborator's side may well want it so."""
    if ev['kind']!='request' or reviewer or getattr(a,'standing',False) or a.agent=='human' or is_role(ev['actor'].get('session_id')): return ''
    used=[]
    for e in reversed(events):
        r=(e.get('target') or {}).get('session_id') if e.get('kind')=='handover' and e.get('handover_role')=='reviewer' else None
        r=r or (e.get('initial_reviewer') or {}).get('session_id')
        if is_role(r) and e['project']['key']==ev['project']['key'] and r not in used: used.append(r)
    return ('⚠️ 検収役 = この窓。 窓が終わると、 提出を受け取れる者が居なくなる。 役で受けるなら、 次から --reviewer role-<project>-<側>-review'
            +(f' (この板で使われた役: {"・".join(used[:3])})' if used else '')
            +'。 この依頼は、 今この窓から移せる: handover --role reviewer --request '+ev['event_id']+' (CONTRACT.md#reviewer-window-hands-over)')


def self_review(native, req):
    """Whether the window `native` is the window that made the request `req`. The requester is read from the request's
    actor: its native session id, else the head of its session name. Measured: the earlier check compared the session
    name only, which a request posted without --session-name carries as `workflow`, so it never fired."""
    n8=(native or '')[:8]
    return len(n8)==8 and bool(re.fullmatch(r'[0-9a-f]{8}',n8)) and n8==_native8(req.get('actor'))


def self_review_line(a, events):
    """The `review-self` line of an ordinary accept, or '' when another window accepts. A request whose details carry
    SEPARATE_REVIEWER_LINE is refused here when its requesting window accepts it, unless `--self-review '<why the
    reviewer cannot take it, and the reviewer window started again>'` says why (written into the line)."""
    req=next(e for e in events if e['event_id']==a.request and e['kind']=='request')
    if not self_review(accepting_native(a),req): return ''
    if standing_request(req): return standing_mark_line(a,events)   # its requesting window receives it (CONTRACT.md#standing-request)
    why=' '.join((getattr(a,'self_review',None) or '').split())
    if SEPARATE_REVIEWER_LINE in (req.get('details') or '').splitlines() and not why:
        raise ValueError('依頼を出した窓はこの依頼を受け取らない (依頼に '+SEPARATE_REVIEWER_LINE+' = 別の検収所が受け取る。'
                         ' CONTRACT.md#separate-reviewer)。 受け取りは検収役の窓で。 検収役の窓が落ちていて自分で受け取るなら'
                         " --self-review '<落ちている理由と、 起こし直した検収役の窓>' を足す")
    if why and len(why)<8:
        raise ValueError("--self-review は検収役が受け取れない理由と起こし直した窓を書く (8 字以上)")
    print('⚠️ 受け取る窓が依頼を出した窓と同じ (この掲示板に検収係が居るなら、 検収係が受け取る)',file=sys.stderr)
    return 'review-self: yes'+(f' ({why[:200]})' if why else '')


def standing_request(req):
    """Whether a request carries STANDING_LINE (request --standing, CONTRACT.md#standing-request)."""
    return STANDING_LINE in ((req or {}).get('details') or '').splitlines()


def standing_mark_line(a, events):
    """The mark of an accept or revise by which the requesting window receives its own standing request
    (CONTRACT.md#standing-request), or '' for any other receipt."""
    req=next((e for e in events if e['event_id']==a.request and e['kind']=='request'),None)
    native=accepting_native(a)
    if not standing_request(req) or not self_review(native,req): return ''
    return STANDING_RECEIPT_PREFIX+native[:8]


def standing_requester_address(a, events):
    """An accept or revise of a standing request posted by the window that made it under that window's own address
    (CONTRACT.md#standing-request): (session id, session name) to post under instead = the request's current reviewer
    (a role id), with the requesting window's native 8 characters heading the session name. So the receipt passes the
    reviewer check on every reader, old ones too. None when anything else holds: not a standing request, an address or
    a window other than the requester's, a reviewer that is not a role id. Measured: the requesting window posted with
    its own id and was refused as not the reviewer, and the closing step could not close the window."""
    if a.command not in ('accept','revise') or a.policy!='ordinary' or not getattr(a,'request',None): return None
    same=[e for e in events if e.get('request_id')==a.request]
    req=next((e for e in same if e['kind']=='request'),None)
    if not standing_request(req) or not same_session({'agent':a.agent,'session_id':a.session},req['actor']): return None
    native=accepting_native(a) or a.session
    if not self_review(native,req): return None
    sid=str((reduce_workflow(same,view.now_utc()).get('reviewer') or {}).get('session_id') or '')
    if not is_role(sid) or sid==a.session: return None
    return sid,(a.session_name or '').strip() or native[:8]


def requester_withdraw_address(a, events):
    """An `abandoned` posted by the window that made the request, under that window's own address, of a request whose
    reviewer is another session (CONTRACT.md#requester-withdraw): (session id, session name, native 8 characters) to
    post under instead = the request's current reviewer role id, with the requesting window's native heading the session
    name, so the withdrawal passes the reviewer check on every reader, old ones too. A withdrawal receives nothing, so it
    stays out of the reviewer's part of the work only while nothing waits on the reviewer: refused (ValueError) when a
    submission awaits receipt, a question awaits the reviewer, a claim is live, the reviewer is another window's own id
    (that window withdraws), or --summary does not say where the work went. None when anything else holds: another
    command, another address or window, a requester that is itself the reviewer (the ordinary path). Measured: a
    requesting window could not withdraw its own unclaimed requests; the reducer's refusal pointed it at the reviewer's
    role id, auto mode refused that post as undermining oversight, and the window could not close."""
    if a.command!='abandoned' or a.policy!='ordinary' or not getattr(a,'request',None): return None
    same=[e for e in events if e.get('request_id')==a.request]
    req=next((e for e in same if e['kind']=='request'),None)
    me={'agent':a.agent,'session_id':a.session}
    if req is None or not same_session(me,req['actor']): return None
    native=accepting_native(a) or a.session
    if not self_review(native,req): return None
    now=view.now_utc()
    st=reduce_workflow(same,now)
    rev=st.get('reviewer') or {}
    if same_session(me,rev): return None
    sid=str(rev.get('session_id') or '')
    where='CONTRACT.md#requester-withdraw'
    if st.get('status')=='submitted':
        raise ValueError(f'提出が受け取りを待っている依頼は、 依頼元の窓では取り下げない (受け取るか返すかは検収役 {sid} の窓。 {where})')
    if st.get('status')=='blocked':
        raise ValueError(f'担当の問いが検収役に届いている依頼は、 依頼元の窓では取り下げない (先に検収役 {sid} の窓が答える。 {where})')
    claim=st.get('claim')
    if claim is not None and timestamp(claim['lease_until'])>now:
        raise ValueError(f"担当 {claim['actor'].get('session_id')} の引き受けが生きている依頼は、 依頼元の窓では取り下げない"
                         f" (担当が release するか、 引き受けの期限 {claim['lease_until']} が過ぎてから。 {where})")
    if not is_role(sid):
        raise ValueError(f'検収役が別の窓 ({sid}) の依頼は、 その窓が取り下げる ({where})')
    if len(' '.join((a.summary or '').split()))<REQUESTER_WITHDRAW_MIN_REASON:
        raise ValueError(f'依頼元の取り下げは --summary に理由を書く (仕事をどこへ引き継いだか・なぜやめるか、'
                         f' {REQUESTER_WITHDRAW_MIN_REASON} 字以上。 {where})')
    return sid,(a.session_name or '').strip() or native[:8],native[:8]


def requester_handover_address(a, events):
    """A `handover --role reviewer` posted by the window that made the request, under that window's own address, while
    the reviewer is another session (CONTRACT.md#requester-handover): (session id, session name, native 8 characters)
    to post under instead = the request's current reviewer role id, with the requesting window's native heading the
    session name, so the handover passes the reviewer check on every reader, old ones too. Refused (ValueError) with the
    reason board_reviewer_move.problem gives: the review has begun, the target is not another reviewer desk this window
    raised, or --summary does not say why. None when anything else holds: another command or role, another address or
    window, a requester that is itself the reviewer (the ordinary path). Measured: a conductor that raised a second
    reviewer desk could not send it the two requests it had just posted, and had to ask the first desk."""
    if (a.command!='handover' or a.role!='reviewer' or a.policy!='ordinary' or getattr(a,'takeover_notice',None)
            or a.agent=='human' or not getattr(a,'request',None)): return None
    same=[e for e in events if e.get('request_id')==a.request]
    req=next((e for e in same if e['kind']=='request'),None)
    me={'agent':a.agent,'session_id':a.session}
    if req is None or not same_session(me,req['actor']): return None
    native=accepting_native(a) or a.session
    if not self_review(native,req): return None
    now=view.now_utc()
    rev=reduce_workflow(same,now).get('reviewer') or {}
    if same_session(me,rev): return None
    where='CONTRACT.md#requester-handover'
    why=reviewer_move.problem(events,a.request,{'agent':a.to,'session_id':a.to_session},native[:8],holder_native,reduce_workflow,now)
    if why: raise ValueError(f'依頼元の窓からは検収役を移せない: {why} ({where})')
    if len(' '.join((a.summary or '').split()))<reviewer_move.MIN_REASON:
        raise ValueError(f'依頼元が検収役を移すときは --summary に理由を書く ({reviewer_move.MIN_REASON} 字以上。 {where})')
    return str(rev.get('session_id') or ''),(a.session_name or '').strip() or native[:8],native[:8]


def owner_question_problems(owner):
    """What is wrong with the --owner-ruling values: each is '<ground>: <question>' with a ground from the closed list."""
    grounds=_owner_grounds(); out=[]
    for o in owner:
        g,_,q=o.partition(':')
        if g.strip() not in grounds or not q.strip():
            out.append(f"--owner-ruling「{o[:60]}」 は '<ground>: <問い>' の形 (ground = {' / '.join(grounds)})")
    return out


def owner_reclassify_details(a, events, ev):
    """The lines by which the reviewer that accepted a request adds a question for the owner it had left out of the
    acceptance (`note --owner-ruling`, CONTRACT.md#owner-reclassify); refused for anyone else, and before an acceptance."""
    owner=[' '.join(o.split()) for o in a.owner_ruling if o and o.strip()]
    lines=[owner_classes.WINDOW_PREFIX+accepting_native(a)[:8]]
    why='; '.join(owner_question_problems(owner)) or owner_classes.why_not(events,a.request,{**ev,'details':lines[0]},_native8)
    env=(os.environ.get('CODEX_THREAD_ID' if a.agent=='codex' else 'CLAUDE_CODE_SESSION_ID') or '')[:8]
    if not why and env in owner_classes.asking_side(events,a.request,_native8):   # whatever --session-name says
        why=f'この窓 ({env}) は、 依頼を出した窓か担当の窓'
    if why: raise ValueError(f'本人に回す問いを note で足せない: {why} (CONTRACT.md#owner-reclassify)')
    return '\n'.join([owner_classes.RECLASSIFY_PREFIX+owner_classes.last_accept(events,a.request)['event_id'],
                      *(owner_classes.OWNER_PREFIX+o for o in owner),*lines])


def review_form(a, events, cfg, ev):
    """The accept gate of a board whose board.json sets `accept_review_form` (CONTRACT.md#accept-review-form). Before
    an acceptance is posted: (1) the posts elsewhere that build on this request are printed and written into the
    event; (2) at least one check the reviewer ran or compared is written (`--checked`; naming a commit, a file or a
    link alone is refused); (2b) the conclusion is re-picked from the submission's own facts against the options the
    request asked for (`--verdict '<facts> → <option>'`, or `'none: <why>'` when the submission chooses no conclusion);
    (3) every question the submission left to the requester is sorted (`--decided` with the
    answer and reason, or `--owner-ruling <ground>: <question>` with a ground from the closed list), or
    `--no-questions` says there was none; optional `--leftover` lines say whether a follow-up stays inside the
    confirmed policy. Also written: the acceptance's position among the reviewing window's acceptances and revisions,
    and the compactions that window went through, so that later records show whether checks thin out in a
    long-lived window. Nothing is run on the reviewer's behalf: on a shared board the submission is written by
    another party's agent. Returns the event's details text."""
    spec=cfg.get('accept_review_form') or {}
    rule=(spec.get('rule') or '').strip() or f'{bc.CONFIG} の accept_review_form'
    pick=lambda name:[c.strip() for c in (getattr(a,name,None) or []) if c and c.strip()]
    checked,decided,owner,leftover=pick('checked'),pick('decided'),pick('owner_ruling'),pick('leftover')
    verdict=pick('verdict')
    none_q=bool(getattr(a,'no_questions',False))
    problems=[]
    if not checked:
        problems.append("--checked '<回した command か照らした原典と、 その結果>' が 1 つも無い (確かめを 1 つ以上回す)")
    problems+=[f"--checked「{c[:60]}」 は成果物の commit・file・link を指すだけ = 何を回したか・何と照らしたかと結果を書く"
               for c in checked if _REF_ONLY_RE.fullmatch(c)]
    if not verdict:
        problems.append("--verdict '<提出が挙げた事実> → <その事実が当たる選択肢・結論>' が無い (結論を提出の事実から選び直す。"
                        " 結論を選ばない提出なら --verdict 'none: <理由>')")
    problems+=[f"--verdict「{v[:60]}」 は '<提出の事実> → <選択肢・結論>' か 'none: <理由>' の形"
               for v in verdict if not _VERDICT_RE.fullmatch(v)]
    problems+=owner_question_problems(owner)
    if none_q and (decided or owner):
        problems.append('--no-questions と --decided / --owner-ruling は一緒に書かない')
    if not (none_q or decided or owner):
        problems.append("提出の「依頼元に決めてもらうこと」 の仕分けが無い: 1 つずつ --decided '<問い> => <答え> (理由)' か"
                        " --owner-ruling '<ground>: <問い>'、 1 つも無ければ --no-questions")
    problems+=[f"--leftover「{l[:60]}」 は 'in <確認済みの方針の在り処>: <残り>' か 'out: <残り>' の形"
               for l in leftover if not re.match(r'(?:in|out)\b',l)]
    if problems:
        raise ValueError(f'accept の検収票が足りない (規則 = {rule}、 書き方 = {REVIEW_FORM_DOC}):\n  - '+'\n  - '.join(problems))
    from board_acceptance import hand_only
    for c in checked:
        if hand_only(c):
            print(f"⚠️ --checked「{c[:80]}」 は手や頭での計算だけで、 回した command も照らした file も書いていない = 後でだれも確かめ直せない。"
                  " script にして回すか、 照らした所を書く (claude-config conventions/closing-sweep.md#unbacked-checks)。"
                  " 警告だけで、 受け取りは止めない",file=sys.stderr)
    unshown=precedent_without_premise(decided)
    for d in unshown:
        print(f"⚠️ --decided「{d[:80]}」 の理由が前の決定の参照だけ = その決定の前提 (理由) が提出の後の状態でも成り立つかを 1 句で書く"
              " (示せなければ --owner-ruling fact: <問い> に回す)。 警告だけで、 受け取りは止めない"
              " (claude-config conventions/actor-attribution.md#premise-before-rank)",file=sys.stderr)
    for l in leftover_without_carrier(leftover,cfg):
        print(f"⚠️ --leftover「{l[:80]}」 は本人の窓の外の操作 (区画を畳む・見出しを押す・ログイン) を待つ残りなのに、 担い手"
              " (開いた依頼の id・TODO の id・問いの印) を名指していない = 受け取った後にだれの番にも出ない。 後の仕事の依頼を"
              f"出してその id を残りに書くか、 TODO・台帳の問いの id を書く。 警告だけで、 受け取りは止めない ({REVIEW_FORM_DOC})",
              file=sys.stderr)
    req=next(e for e in events if e['event_id']==a.request and e['kind']=='request')
    subs=[e for e in events if e.get('request_id')==a.request and e['kind']=='submit']
    try: ws=bc.workspace(a.root) if getattr(a,'root',None) else None
    except Exception: ws=None
    if none_q and subs:
        from board_acceptance import left_questions
        for where,line in left_questions(subs[-1],ws,req['project']['key']):
            print(f"⚠️ --no-questions なのに、 提出の{where}に決めてもらうことが書いてある:「{line[:120]}」。 後の note は受け取りの欄に残らない ="
                  f" 仕分けて出し直すなら今 (--decided / --owner-ruling)。 警告だけで、 受け取りは止めない ({REVIEW_FORM_DOC})",file=sys.stderr)
    prior=review_prior(events,req,subs,ws)
    if prior:
        print(f'📎 先の決定 = この依頼・依頼書・成果物を引く別の thread の投稿 {len(prior)} 件 (受け取りの記録に写す):',file=sys.stderr)
        for e,hit in prior[-10:]:
            q=re.search(r'^policy-quote:\s*(.+)$',e.get('details') or '',re.M)
            via=next((h.split(':')[1] for h in hit if h.startswith('spec:')),'')
            print(f"   {e['event_id']} {e['project']['key']}/{e['thread_id']} {e['kind']}: {str(e.get('summary') or '')[:90]}"
                  +(f" (依頼書 {via} が引く)" if via else '')+(f" / 本人の発言: {q.group(1)[:90]}" if q else ''),file=sys.stderr)
    native=accepting_native(a)
    mine=[e for e in events if e['kind'] in ('accept','revise') and native
          and (((e.get('actor') or {}).get('task') or '').startswith(native)
               or f'review-window: {native[:8]}' in (e.get('details') or '').splitlines())]
    comp=_compactions(native)
    lines=[*(f'review-check: {c}' for c in checked),*(f'review-verdict: {v}' for v in verdict),
           *(f'review-decided: {d}' for d in decided),
           *([f'review-premise-unshown: {len(unshown)}'] if unshown else []),
           *(f'review-owner: {o}' for o in owner),*(['review-questions: none'] if none_q else []),
           *(f'review-leftover: {l}' for l in leftover),
           f'review-prior: {len(prior)}'+(' ('+', '.join(e['event_id'] for e,_ in prior[-10:])+')' if prior else ''),
           f'review-nth: {len(mine)+1}' if native else 'review-nth: unknown (no --session-name, no session environment)',
           f'review-compactions: {comp}' if comp is not None else 'review-compactions: unknown (no transcript on this machine)']
    if native: lines.append(f'review-window: {native[:8]}')
    selfl=self_review_line(a,events)
    if selfl: lines.append(selfl)
    text='\n'.join(x for x in (ev.get('details'),*lines) if x)
    if len(text)>4000:
        raise ValueError(f'accept の検収票が長すぎる ({len(text)} 字 > 4000、 規則 = {rule}): 中身は結果の file に書き、 ここは 1 行ずつの要点に')
    return text


EDIT_APPROVAL_HEAD='edit-approval: 1'
EDIT_APPROVAL_DOC='CONTRACT.md#edit-approval'
_NATIVE_FULL=re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def _native8(actor):
    """The 8-character native prefix behind an actor: its session id when native (a full id, or exactly 8 hex characters:
    a window that typed only the head of its own id; the gates compare 8 characters either way, and both are the
    poster's own statement), else the head of its session name. Measured: requests filed with an 8-character --session
    left the edit-approval gate unable to read the requesting window (CONTRACT.md#edit-approval)."""
    sid=str((actor or {}).get('session_id') or '')
    if _NATIVE_FULL.fullmatch(sid): return sid[:8]
    if re.fullmatch(r'[0-9a-f]{8}',sid): return sid
    head=str((actor or {}).get('task') or '').split(' ')[0]
    return head[:8] if re.fullmatch(r'[0-9a-f]{8}[0-9a-f-]*',head) else ''


def request_session(a):
    """The --session a Claude `request` is recorded under: a full native id as given; exactly 8 hex characters become
    this window's full id when CLAUDE_CODE_SESSION_ID starts with them, and are refused when it names another window
    (a request filed under another window's head). Unchanged when this window's id is not known here (an unattended
    run), for a role id, or for another product. CONTRACT.md#request-session."""
    s=a.session or ''
    if a.agent!='claude' or not re.fullmatch(r'[0-9a-f]{8}',s): return s
    env=(os.environ.get('CLAUDE_CODE_SESSION_ID') or '').strip()
    if not _NATIVE_FULL.fullmatch(env): return s
    if env.startswith(s): return env
    raise ValueError(f'--session {s} は別の窓の id の頭 (この窓は {env[:8]}) = 依頼は自分の窓の id で出す'
                     ' (--session を書かなければ道具が完全な id を入れる、 CONTRACT.md#request-session)')


def requester_receives(reviewer, reviewer_agent, actor):
    """Whether a request's submission would land with its requesting window: no reviewer (the requester stays the
    reviewer, also what `--reviewer <own session>` resolves to), the requester's own address, or a full native id of
    the requester's product whose first 8 characters are the requester's native prefix (a requester posting under a
    role id with its native in --session-name). Read as in self_review, so the accept refusal and this agree."""
    if not reviewer: return True
    if same_session({'agent':reviewer_agent,'session_id':reviewer},actor): return True
    n8=_native8(actor)
    return bool(n8 and reviewer_agent==(actor or {}).get('agent') and _NATIVE_FULL.fullmatch(reviewer) and reviewer[:8]==n8)


def retired_window_closed(product, native):
    """routes.retired_alias's reader: True when this machine's own record says the native window is archived, False when
    it says the window is still there, None when it cannot tell (not a full id, no record, unreadable, or a product with
    no reader here). Only Codex threads are read (claude-config scripts/lib/codex_threads.py, the local state database);
    anything but True keeps the old window's role retired, so an unreadable record never lets new work through to it."""
    if product!='codex' or not _NATIVE_FULL.fullmatch(native or ''): return None
    try: rows=[r for r in _codex_threads().thread_rows(ids=[native]) if r.get('id')==native]
    except Exception: return None
    if len(rows)!=1 or 'archived' not in rows[0]: return None
    return bool(rows[0]['archived'])


DELEGATION_CMD_ENV='AGENT_BOARD_DELEGATION_CMD'   # a JSON argv in place of board.json's delegation_roles command (tests)


def delegation_roles(cfg=None, root=None):
    """(roles, why): the reviewer roles the owner's delegation setting lets approve a protected file, read by the rule
    guard itself through the command an owner board's board.json names (`delegation_roles`: the guard's
    `delegation --json`), so the board and the guard read one setting one way (the committed HEAD version, found by the
    guard's personal-layer marker). The engine names neither the guard nor a private file: naming the guard's file in
    this module would lock the whole module under the guard (CONTRACT.md#approver-role-check). roles = [] when the
    delegation is off; None when it cannot be read (no such field, another audience, no script, a failure): then the
    board leaves the check to the guard's apply, which checks it anyway."""
    raw=(os.environ.get(DELEGATION_CMD_ENV) or '').strip()
    if raw:
        try: argv=json.loads(raw)
        except ValueError: return None,f'{DELEGATION_CMD_ENV} が JSON の list でない'
    else:
        spec=(cfg or {}).get('delegation_roles')
        if not spec or (cfg or {}).get('audience')!='owner' or not root:
            return None,f'{bc.CONFIG} に delegation_roles (委任の設定の読み口) が無い'
        cmd=list(spec.get('command') or [])
        script=Path(root).resolve()/cmd[0]
        if not script.is_file(): return None,f'{bc.CONFIG} の delegation_roles の script が無い ({script})'
        argv=[sys.executable,str(script),*cmd[1:]]
    try: r=subprocess.run(argv,capture_output=True,text=True,timeout=60)
    except (OSError,subprocess.SubprocessError) as ex: return None,f'守りの道具を起こせない ({ex.__class__.__name__})'
    try: d=json.loads(r.stdout) if r.returncode==0 else None
    except ValueError: d=None
    if not isinstance(d,dict) or not isinstance(d.get('reviewer_roles'),list):
        return None,f'守りの道具が委任の設定を答えない (rc={r.returncode})'
    return ([x for x in d['reviewer_roles'] if isinstance(x,str)] if d.get('enabled') else []),str(d.get('why') or '')


def first_role_of_window(events, native):
    """(role id, event id) of the first board event a window (native session id) posted under a role id, or None.
    A window is known by the head of its session name (_native8) or the review-window / reviewer-native line an
    accept or an approval records. Measured: a window opened for another role (an approval-only role) wrote the
    approval under the reviewer's role id, which the guard does not check."""
    n8=(native or '')[:8]
    if not n8: return None
    for e in sorted(events,key=lambda e: e['event_id']):
        sid=str((e.get('actor') or {}).get('session_id') or '')
        if not sid.startswith('role-'): continue
        ids={_native8(e.get('actor') or {})}|set(re.findall(r'^(?:review-window|reviewer-native): ([0-9a-f]{8})',e.get('details') or '',re.M))
        if n8 in ids: return sid,e['event_id']
    return None


def same_role(first, role):
    """A window opened for `role` itself, or for its standing instance `role-<8 hex>` (the reviewer's standing request
    opens its window under that id, then works as the role: measured)."""
    return first==role or bool(re.fullmatch(re.escape(role)+r'-[0-9a-f]{8}',first or ''))


def _git_out(cwd, *args):
    r=subprocess.run(['git',*args],cwd=cwd,capture_output=True,timeout=30)
    return r.returncode,r.stdout


def _excerpt(old, new, term='', limit=200):
    """Before → after for the owner's look-back: the added lines that carry the relaxing word `term` (the guard's stop
    reason names it), each with its line number in the candidate and the removed line of the same changed block it most
    resembles; without the word in any added line, the first changed blocks. At most two are shown; the rest are
    counted and the full change is the applied commit's diff. Lines come from the line matching itself, not from diff
    text (measured, blind review: a source line starting with `+++` was dropped as a diff header). A cut shows '…'."""
    import difflib
    a,b=old.splitlines(),new.splitlines()
    rows=[]   # (line number in the candidate, added line or '', removed lines of the same block)
    for tag,i1,i2,j1,j2 in difflib.SequenceMatcher(None,a,b).get_opcodes():
        if tag=='equal': continue
        rms=[x.strip() for x in a[i1:i2] if x.strip()]
        adds=[(j+1,b[j].strip()) for j in range(j1,j2) if b[j].strip()]
        rows+=[(no,x,rms) for no,x in adds] or [(j1+1,'',rms)]
    hits=[r for r in rows if term and r[1] and term in r[1]]
    chosen=hits or rows
    extra=f' (ほか {len(chosen)-2} か所 = 全体は当てた commit の diff)' if len(chosen)>2 else ''
    chosen=chosen[:2]
    before=[((difflib.get_close_matches(x,rms,n=1,cutoff=0.3) or rms[:1]) if x else rms[:1])[0]
            if rms else '(新しい行)' for _,x,rms in chosen]
    room=max(40,limit//max(1,len(chosen)))
    def clip(s):
        # 1 行ずつ切る (行の番号は切る窓の外に置く = 盲検の実測: 全体をつないでから切ると、 行の番号が落ちた)
        if len(s)<=room: return s
        at=s.find(term) if term else -1
        start=max(0,min(at-room//3,len(s)-room)) if at>=0 else 0   # 長い行でも緩めの語が見える窓で切る
        return ('…' if start else '')+s[start:start+room]+('…' if start+room<len(s) else '')
    after=[f'L{no} '+(clip(x) if x else '(消しただけ)') for no,x,_ in chosen]
    return ' / '.join(clip(x) for x in before) or '(なし)',(' / '.join(after) or '(なし)')+extra


def _policy_problem(base, ref):
    """The request's policy file must be one regular file committed at HEAD in a repository directly under the work
    root: the same reading as the rule guard (measured, blind review: `../plans/x.md` named a repository outside the
    work root, and `plans/` was read as the first file under the directory). Only that the file is committed is
    checked; its section and the owner's confirmation are the reviewer's to read. '' when it is."""
    ref=ref.split('#',1)[0]; rn,_,rest=ref.partition('/')
    repo=Path(base)/rn
    if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*',rn) or not rest or any(p in ('','.','..') for p in rest.split('/'))
            or repo.resolve().parent!=Path(base).resolve() or not (repo/'.git').exists()):
        return f'方針の在りか {ref} が作業ルートの直下の repo の file の path でない'
    rc,out=_git_out(repo,'ls-tree','-z','HEAD','--',rest)
    if rc: return f'方針の在りか {ref} を git で読めない'
    entries=[e for e in out.decode('utf-8','replace').split('\0') if e]
    if not entries:
        return f'方針の file {ref} が作業ルートの repo の HEAD に無い (無い方針の file は確認済みの方針にならない)'
    meta,_,path=entries[0].partition('\t')
    if len(entries)!=1 or path!=rest or meta.split()[:2] not in (['100644','blob'],['100755','blob']):
        return f'方針の在りか {ref} が普通の file でない (dir・symlink は確認済みの方針にならない)'
    return ''


APPROVAL_PRECHECK_ENV='AGENT_BOARD_APPROVAL_PRECHECK_CMD'   # a JSON argv in place of the sibling script (tests)


def approval_precheck(payload):
    """(problems, skipped): what the owner's rule guard would refuse at `apply` about an approval not yet written, judged
    by the guard's own functions through claude-config `scripts/reviewer-approval-precheck.py` in the clone next to this
    engine (the script names the guard; this module does not, CONTRACT.md#approver-role-check). Measured: approvals were
    written and refused at apply because the window's transcript counted as writing the candidate, the candidate sat in
    a shared folder, or the region was wrong. `skipped` = why it could not judge (no script, a failure): the approval is
    then written and the guard still checks everything at apply."""
    raw=(os.environ.get(APPROVAL_PRECHECK_ENV) or '').strip()
    script=ENGINE.parent.parent/'claude-config'/'scripts'/'reviewer-approval-precheck.py'
    try: argv=json.loads(raw) if raw else [sys.executable,str(script),'check']
    except ValueError: return [],f'{APPROVAL_PRECHECK_ENV} が JSON の list でない'
    if not raw and not script.is_file(): return [],f'照らしの道具が無い ({script})'
    try: r=subprocess.run(argv,input=json.dumps(payload,ensure_ascii=False),capture_output=True,text=True,timeout=180)
    except (OSError,subprocess.SubprocessError) as ex: return [],f'照らしの道具を起こせない ({ex.__class__.__name__})'
    try: d=json.loads(r.stdout) if r.returncode==0 else None
    except ValueError: d=None
    if not isinstance(d,dict) or not isinstance(d.get('problems'),list): return [],f'照らしの道具が答えない (rc={r.returncode})'
    return [str(x) for x in d['problems']],str(d.get('skipped') or '')


def edit_approval_details(a, events, cfg, ev):
    """approve-edit (CONTRACT.md#edit-approval): the reviewer's approval of one protected file's candidate, written as a
    note to the submission, for the worker to pass to the rule guard instead of the owner's words. Refused unless the
    board is the owner's board, the request is an implementation of a confirmed policy, the poster is the request's
    reviewer (not its worker) in a native Claude session other than the requester's and the worker's, and every field
    is there: the file, its base version (HEAD blob) and the candidate's SHA-256 and mode are computed here, not typed.
    What the guard would refuse about the window's transcript, the candidate's directory, the scope and the regions is
    asked of the guard's own functions first (approval_precheck). The guard checks the same event again (in git) against
    the owner's delegation; the board does not decide the scope. Returns the details text."""
    problems=[]
    if cfg.get('audience')!='owner' or a.policy!='ordinary':
        raise ValueError('approve-edit は owner の掲示板の ordinary の投稿だけ (共同研究の掲示板の規則は委任の外)')
    if a.agent!='claude':
        problems.append('承認を書くのは Claude の検収所 (守りの道具が会話記録で書いた session を確かめる)')
    native=(os.environ.get('CLAUDE_CODE_SESSION_ID') or '').strip()
    if not _NATIVE_FULL.fullmatch(native):
        problems.append('CLAUDE_CODE_SESSION_ID (この窓の native session id) が無い = 書いた窓を記録できない')
    req=next((e for e in events if e['event_id']==a.request and e['kind']=='request'),None)
    same=[e for e in events if req and e['project']['key']==req['project']['key'] and e['thread_id']==req['thread_id']]
    st=reduce_workflow(same,view.now_utc())
    me={'agent':a.agent,'session_id':a.session}
    if st['status']!='submitted' or not st['submission']:
        raise ValueError('approve-edit は提出 (submit) が検収を待っている依頼にだけ書く (受け取りの前に、 当ててよい候補を承認する)')
    sub=st['submission']
    if a.reply_to and a.reply_to!=sub['event_id']:
        problems.append(f"--reply-to は検収を待っている提出 {sub['event_id']}")
    if not routes.sees(routes.catalog(cfg, req['project']['key']), st['reviewer'], me):
        problems.append(f"承認を書けるのはその依頼の検収役 (--session {st['reviewer']['session_id']})")
    if same_session(me,st['assigned_to']):
        problems.append('worker の役では承認を書かない (書いた者と確かめる者を別にする)')
    # Checked here before anything is posted, read the guard's way (delegation_roles): measured, an approval the
    # guard would refuse at apply (a role outside the delegation, or a window opened for another role) was asked for.
    roles,why=delegation_roles(cfg,getattr(a,'root',None))
    if roles is None:
        print(f'ℹ️ 承認を書ける役の照合はしない ({why}) = 守りの道具が当てる時に照らす',file=sys.stderr)
    elif a.session not in roles:
        problems.append(f"{a.session} は本人の委任の設定で承認を書ける役でない (書ける役 = {', '.join(roles) or '無し'}"
                        +(f'、 {why}' if why and not roles else '')+') = 守りの道具が当てる時に断る。 本人の答えの道に回す')
    first=first_role_of_window(events,native)
    if first and not same_role(first[0],a.session):
        problems.append(f'この窓は掲示板に最初に {first[0]} の役で書いた ({first[1]}) = {a.session} の役で起こした窓でない。'
                        ' 承認は、 その役で起こしてその役で依頼を引き受けた検収所が書く')
    req8=_native8(req['actor'])
    if not req8:
        problems.append('依頼を出した窓の native session が依頼に無い = 承認を書く窓と別だと確かめられない (本人に聞く)')
    elif native and native[:8]==req8:
        problems.append('依頼を出した窓 (指揮役) は守られた file の承認を代わらない = 検収所が落ちていれば本人に聞く')
    claim=st.get('claim') or {}
    if native and native[:8]==_native8(claim.get('actor') or {}):
        problems.append('依頼を引き受けた worker の窓では承認を書かない')
    rd=req.get('details') or ''
    pref=re.search(r'^policy-ref: (.+)$',rd,re.M); pq=re.search(r'^policy-quote: (.+)$',rd,re.M)
    if not re.search(r'^policy-stage: implement$',rd,re.M) or not pref:
        problems.append('依頼が実装の段 (--stage implement) で、 確認済みの方針の file (--policy-ref) を持たない = 本人に聞く'
                        ' (本人の発言だけの依頼は委任の外)')
    else:
        why=_policy_problem(touch_base(getattr(a,'root',None)),pref.group(1).strip())
        if why: problems.append(why)
    f=Path(os.path.expanduser(a.file or '')) if a.file else None
    cp=Path(os.path.expanduser(a.candidate or '')) if a.candidate else None
    if not f or not f.is_absolute(): problems.append('--file <当てる file の絶対 path> が無い')
    if not cp or not cp.is_absolute() or not cp.is_file(): problems.append('--candidate <候補の全文の絶対 path> が無い')
    regions=[r.strip() for r in (a.region or []) if r and r.strip()]
    if not regions or not all(re.fullmatch(r'authority:[A-Za-z0-9._~-]+',r) for r in regions):
        problems.append('--region <守りの道具の --dry-run が出した領域 (authority:…)> が無い (原稿の領域は委任の外)')
    stopped=(a.stopped or '').strip()
    if not stopped: problems.append('--stopped <守りの道具が止めた理由 (--dry-run の出力の要点)> が無い')
    checked=[c.strip() for c in (a.checked or []) if c and c.strip()]
    if not checked: problems.append("--checked '<回した確かめ → 結果>' が 1 つも無い (止めた例を候補に当て直す・止める文を前後で並べる・設定の差分が足すだけかを見る)")
    problems+=[f"--checked「{c[:60]}」 は commit・file・link を指すだけ = 何を回したかと結果を書く" for c in checked if _REF_ONLY_RE.fullmatch(c)]
    lost=(a.nothing_lost or '').strip()
    if not lost: problems.append("--nothing-lost '<失う制約が無い理由 1 行>' が無い")
    relax_why=(a.relax_why or '').strip()
    if '緩和の語' in stopped and not relax_why:
        problems.append("緩めの語で止まった変更 = --relax-why '<その語の位置と、 なぜ緩めでないか 1 行>' が要る (本人の見返しに 1 件ずつ出る)")
    if problems:
        raise ValueError(f'approve-edit の欄が足りない (規則 = {EDIT_APPROVAL_DOC}):\n  - '+'\n  - '.join(problems))
    if f.parent.is_dir(): f=f.parent.resolve()/f.name   # the same spelling git prints (/var → /private/var); the file itself is not followed
    rc,top=_git_out(f.parent if f.parent.is_dir() else Path.home(),'rev-parse','--show-toplevel')
    if rc or not top.strip(): raise ValueError(f'--file {f} が git repo の中に無い')
    top=Path(top.decode().strip()); rel=os.path.relpath(f,top).replace(os.sep,'/')
    # HEAD に無い (新しい file) と git で読めないを分ける (読めないのに 'none' と書くと、 守りの道具の側の読めないと一致して通る)
    rc,lt=_git_out(top,'ls-tree','HEAD','--',rel)
    parts=lt.decode().split('\n',1)[0].split('\t',1)[0].split()
    if rc: raise ValueError(f'{top.name}/{rel} の基準の版 (HEAD) を git で読めない')
    blob=parts[2] if len(parts)==3 else 'none'
    # 守りの道具が当てる時と同じ読み方 (UTF-8 の text、 改行を揃える) の hash = CRLF の候補でも同じ値になる (盲検の実測)
    data=cp.read_text(encoding='utf-8').encode('utf-8')
    sha=hashlib.sha256(data).hexdigest()
    mode=a.target_mode or ('100755' if os.access(f if f.exists() else cp,os.X_OK) else '100644')
    plain=lambda e:{k:v for k,v in e.items() if not k.startswith('_')}
    found,skipped=approval_precheck({'repo':str(top),'file':rel,'candidate':str(cp),'native':native,'request':req['event_id'],
        'events':[plain(e) for e in same],'submission':plain(sub),'regions':regions,'relax_why':relax_why,'mode':mode})
    if found:
        raise ValueError(f'この承認は、 守りの道具が当てる段で断る形 = 書かずに直す (規則 = {EDIT_APPROVAL_DOC}):\n  - '+'\n  - '.join(found))
    if skipped:
        print(f'ℹ️ 当てる段で断られるかの照らしはしていない ({skipped}) = 守りの道具が当てる時に照らす',file=sys.stderr)
    lines=[EDIT_APPROVAL_HEAD,f"request: {req['event_id']}",f"submit: {sub['event_id']}",f'reviewer-native: {native}',
           f"worker-role: {st['assigned_to']['session_id']}",f'repo: {top.name}',f'file: {rel}',f'candidate: {cp}',
           f'base-blob: {blob}',f'candidate-sha256: {sha}',f'mode: {mode}',f"regions: {' '.join(regions)}",
           f'stopped: {stopped}',*(f'check: {c}' for c in checked),f'nothing-lost: {lost}',
           f"policy: {pref.group(1).strip()}"+(f" (本人の発言: {pq.group(1).strip()[:80]})" if pq else '')]
    if relax_why:
        rc,old=_git_out(top,'cat-file','--filters',f'HEAD:{rel}')
        m=re.search(r'緩和の語「([^」]+)」',stopped)
        before,after=_excerpt(old.decode('utf-8','replace') if rc==0 else '',data.decode('utf-8','replace'),
                              m.group(1) if m else '')
        lines+=[f'relax-why: {relax_why}',f'before: {before}',f'after: {after}']
    text='\n'.join(lines)
    if len(text)>4000:
        raise ValueError(f'approve-edit の欄が長すぎる ({len(text)} 字 > 4000): 確かめの中身は結果の file に書き、 ここは 1 行ずつの要点に')
    print(f"✅ worker に 1 行: この event を守りの道具の apply に --reviewer-approval で渡して当てる (file = {top.name}/{rel})",
          file=sys.stderr)
    return text


def edit_approvals(events, since=None, until=None):
    """The reviewer's edit approvals (newest last) as rows, from the board's notes."""
    rows=[]
    for e in events:
        d=e.get('details') or ''
        if e.get('kind')!='note' or not d.startswith(EDIT_APPROVAL_HEAD+'\n'): continue
        day=str(e.get('created_at') or '')[:10]
        if (since and day<since) or (until and day>until): continue
        f={}
        for ln in d.splitlines()[1:]:
            k,sep,v=ln.partition(': ')
            if sep: f.setdefault(k,[]).append(v)
        one=lambda k:(f.get(k) or [''])[0]
        rows.append({'event_id':e['event_id'],'created_at':e.get('created_at'),'reviewer':(e.get('actor') or {}).get('session_id'),
                     'repo':one('repo'),'file':one('file'),'checks':f.get('check') or [],'relax_why':one('relax-why'),
                     'sha':one('candidate-sha256'),
                     'before':one('before'),'after':one('after'),'request':one('request')})
    return sorted(rows,key=lambda r:str(r['created_at']))


def _text_sha(repo, spec):
    """SHA-256 of a blob's UTF-8 text with newlines unified (as an approval records a candidate), or '' when unreadable."""
    rc,out=_git_out(repo,'cat-file','--filters',spec)
    if rc: return ''
    try: text=out.decode('utf-8')
    except UnicodeDecodeError: return ''
    return hashlib.sha256(text.replace('\r\n','\n').replace('\r','\n').encode('utf-8')).hexdigest()


def approval_landed(repo, rel, sha, since, fetch=True):
    """Whether the approved text of `rel` is on the repository's published branch: its version now, or a version a commit
    since the approval put there (a later commit may have changed the file again). Which road applied it (this approval,
    another one, the owner's words) does not matter. None when this machine cannot tell (no repository, no branch)."""
    if not Path(repo).is_dir(): return None
    for attempt in (0,1):
        rc,out=_git_out(repo,'symbolic-ref','-q','refs/remotes/origin/HEAD')
        refs=[out.decode().strip()] if rc==0 else ['refs/remotes/origin/main','HEAD']
        ref=next((r for r in refs if r and _git_out(repo,'rev-parse','-q','--verify',r+'^{commit}')[0]==0),None)
        if ref is None: return None
        if _text_sha(repo,f'{ref}:{rel}')==sha: return True
        rc,out=_git_out(repo,'log','--format=%H',f'--since={since}','-n','60',ref,'--',rel)
        if any(_text_sha(repo,f'{c}:{rel}')==sha for c in (out.decode().split() if rc==0 else [])): return True
        if attempt or not fetch or ref=='HEAD': return False
        try: bt.run_stop_first(['git','-C',str(repo),'fetch','-q','origin'],timeout=60)   # a git killed at the limit leaves its lock
        except (OSError,subprocess.SubprocessError): return False
    return False


def unlanded_approvals(events, request, ws, unused=()):
    """(refusal lines, detail lines, notes) for an accept: each file this request's reviewer approved, judged by its last
    approval's candidate (CONTRACT.md#approve-apply-then-accept). By file, not by approval: an approval written with a
    mistake and replaced, or refused and then applied on the owner's words, does not hold the request open once its text
    is in (measured: both occurred). `unused` = --approval-unused '<repo>/<file>: <why>': the file will not be applied."""
    last={}
    for r in edit_approvals(events):
        if r['request']==request: last[f"{r['repo']}/{r['file']}"]=r
    given={}
    for u in unused or ():
        name,_,why=u.partition(':')
        if not why.strip() or name.strip() not in last:
            raise ValueError(f"--approval-unused「{u[:80]}」 は '<repo>/<file>: <当てない理由>' の形で、 この依頼で承認した file を名指す"
                             f" (承認した file = {', '.join(last) or '無し'})")
        given[name.strip()]=why.strip()
    bad,detail,notes=[],[f'approval-unused: {k}: {v}' for k,v in given.items()],[]
    for name,r in last.items():
        if name in given: continue
        ok=approval_landed(Path(ws)/r['repo'],r['file'],r['sha'],r['created_at'])
        if ok is None: notes.append(f'{name}: この機械では当たったかを確かめられない (repo か branch が無い)')
        elif not ok: bad.append(f"{name} (承認 {r['event_id']} の候補 {r['sha'][:12]})")
    return bad,detail,notes


def accept_approval_lines(a, events, ws):
    """The accept gate of the above; returns the event's detail lines."""
    same=[e for e in events if e.get('request_id')==a.request]
    bad,detail,notes=unlanded_approvals(same,a.request,ws,getattr(a,'approval_unused',None))
    if bad:
        raise ValueError('承認した候補がまだ当たっていない = 今受け取ると、 守りの道具はその承認を使わない'
                         ' (CONTRACT.md#approve-apply-then-accept)。 worker が当てて push した後に受け取る:\n  - '+'\n  - '.join(bad)
                         +"\n  当てないと決めた file なら --approval-unused '<repo>/<file>: <当てない理由>'")
    for n in notes: print('ℹ️ '+n,file=sys.stderr)
    return detail


REVIEW_DESK_STATE_ENV='REVIEW_DESK_STATE_DIR'


def mark_review_desk(a, root, role):
    """Record that this window acts as `role` on the board at root, for the hook that stops a review desk's command before
    it counts as writing a candidate (claude-config hooks: it reads nothing in a window without this mark). One small
    local file per window; a failure never stops a post."""
    native=(os.environ.get('CLAUDE_CODE_SESSION_ID') or '').strip()
    if a.agent!='claude' or not _NATIVE_FULL.fullmatch(native) or not is_role(role): return
    try:
        d=Path(os.path.expanduser(os.environ.get(REVIEW_DESK_STATE_ENV) or '~/.claude/state/review-desk'))
        f=d/f'{native}.json'; key=str(Path(root).resolve())
        try: rec=json.loads(f.read_text(encoding='utf-8'))
        except (OSError,ValueError): rec={}
        roots=rec.get('roots') if isinstance(rec,dict) and isinstance(rec.get('roots'),dict) else {}
        # the standing instance `<role>-<8 hex>` opens the window; submissions are addressed to the role itself
        want={role,re.sub(r'-[0-9a-f]{8}$','',role)}
        if want<=set(roots.get(key) or []): return
        roots[key]=sorted(set(roots.get(key) or [])|want)
        d.mkdir(parents=True,exist_ok=True)
        tmp=f.with_name(f.name+f'.{os.getpid()}'); tmp.write_text(json.dumps({'roots':roots},ensure_ascii=False),encoding='utf-8')
        os.replace(tmp,f)
    except OSError: pass


def review_desk_role(a, events):
    """The role under which this post makes its window a review desk of an owner board: the request's reviewer role for a
    pickup, an approval, an accept or a revise by a window acting for it, the standing request's role for its claim."""
    same=[e for e in events if e.get('request_id')==a.request]
    req=next((e for e in same if e.get('kind')=='request'),None)
    if req is None: return ''
    if a.command=='claim':
        return a.session if STANDING_LINE in (req.get('details') or '').splitlines() and is_role(a.session) else ''
    st=reduce_workflow(same,view.now_utc())
    role=(st.get('reviewer') or {}).get('session_id') or ''
    # a pickup by the worker's or the requester's window is not a review
    mine=(os.environ.get('CLAUDE_CODE_SESSION_ID') or '')[:8]
    others={_native8(req.get('actor') or {}),_native8((st.get('claim') or {}).get('actor') or {})}
    return role if is_role(role) and mine and mine not in others else ''


def cmd_edit_approvals(a):
    """edit-approvals: the reviewer's approvals of protected files, one line each (file, the change's checks, the
    reviewer, the commit that applied it = a commit message with `Reviewer-Approved: <event id>`)."""
    root=bc.resolve(a.root,a.board)
    events=read(root)
    rows=edit_approvals(events,since=a.date_from,until=a.date_to)
    ws=touch_base(root)
    for r in rows:
        repo=Path(ws)/r['repo']
        # その file に触れた commit のうち、 trailer がこの承認を名指すもの (file で絞らないと別の commit の文を拾う)
        rc,out=_git_out(repo,'log','--all','-n','1','--format=%h','--grep',f"^Reviewer-Approved: {r['event_id']}$",
                        '--',r['file']) if repo.is_dir() and r['file'] else (1,b'')
        r['commit']=out.decode().strip() if rc==0 else ''
    if a.json:
        print(json.dumps(rows,ensure_ascii=False,indent=2)); return
    if not rows:
        print('検収係が承認した保護された file の変更はありません'+(f' ({a.date_from} から)' if a.date_from else '')); return
    for r in rows:
        mark=' ⚠️ 緩めの語' if r['relax_why'] else ''
        print(f"{str(r['created_at'])[:16]}Z {r['repo']}/{r['file']} — 検収係 {r['reviewer']} · 確かめ {len(r['checks'])}"
              f" · {'当てた ' + r['commit'] if r['commit'] else 'まだ当てていない'}{mark} ({r['event_id']})")
        if r['relax_why']:
            print(f"    前「{r['before']}」 → 後「{r['after']}」 (検収係の理由: {r['relax_why']})")


ACK_KINDS = {'submit', 'accept', 'revise'}
NEWER_KINDS=('note','submit','blocker','update')   # what the review side must have read before it takes a submission


def newer_since_submission(events, req, sub_id, poster):
    """Posts in the request's thread written after the submission `sub_id` by someone other than `poster`
    (note・submit・blocker・update), oldest first. Engine marks (a pickup or start note, a touch) are left out.
    CONTRACT.md#accept-ack-newer: measured, a review desk's note withdrawing its go-ahead was already on the board when
    the requester accepted, and the requester read the thread through a filter that dropped the line above."""
    # read() supplies branch order. Equal timestamps and clocks on different hosts cannot order posts.
    following = iter(events)
    if not any(e['event_id'] == sub_id for e in following):
        return []
    return [e for e in following
            if e.get('kind') in NEWER_KINDS and e['project']['key'] == req['project']['key']
            and e['thread_id'] == req['thread_id'] and not same_session(_actor(e), poster) and not engine_mark(e)]


def claim_lines(events, claim, poster, changes=()):
    """After a claim: the posts others added to the request before it was taken up (measured: a worker claimed on the
    request's text and learned of a note that changed it at its submit), and for a standing request the line that waits
    until two hours before the lease ends, on the wall clock (CONTRACT.md#lease-and-pending-reply)."""
    req=next((e for e in events if e['event_id']==claim.get('request_id') and e['kind']=='request'),None)
    if req is None: return []
    # up to the claim itself, in the board's order (two machines' clocks cannot order posts)
    upto=[]
    for e in events:
        if e['event_id']==claim['event_id']: break
        upto.append(e)
    added=newer_since_submission(upto,req,req['event_id'],poster)
    lines=[]
    if added:
        lines.append(f"📝 依頼の後、 引き受ける前に足された書き込み {len(added)} 件 (読んでから始める = show --request {req['event_id']} --sync):")
        lines+=[f"  {e['event_id']} ({e['kind']}, {address_label(_actor(e))}): {' '.join(str(e.get('summary') or '').split())[:300]}" for e in added[-10:]]
    if changes:
        lines.append(f"📄 依頼の後、 引き受ける前に、 依頼書か依頼書が指す file に入ったほかの窓の commit {len(changes)} 件 (今の版を読んでから始める):")
        lines+=spec_change_lines(changes)
    if STANDING_LINE in (req.get('details') or '').splitlines():
        at=view.parse_ts(claim['lease_until'])-view.dt.timedelta(hours=2)
        lines.append(f"→ 常駐の引き受けの期限 = {claim['lease_until']}。 2 時間前に起きる (background): while [ \"$(date -u +%s)\" -lt"
                     f" {int(at.timestamp())} ]; do sleep 60; done; echo '引き受けの期限の 2 時間前 = release してすぐ claim'")
    return lines


def submit_base(events, req, claim_id, poster):
    """The event a submit's --ack-newer counts from (CONTRACT.md#submit-ack-newer): the claim it replies to, or the
    poster's own latest submission on that claim when it submits again after a revise (the posts before that
    submission were named then, or read by the review)."""
    for e in reversed(events):
        if e['event_id'] == claim_id:
            break
        if (e['kind'] == 'submit' and e['request_id'] == req['event_id'] and e.get('reply_to') == claim_id
                and same_session(_actor(e), poster)):
            return e['event_id']
    return claim_id


def ack_newer_lines(kind, events, req, reply_to, poster, given, *, prepared_base=None, receipt=None):
    """accept / revise: refuse unless --ack-newer names exactly the posts written after the submission by someone else
    (the same check send_mail.py --ack-newer makes for a thread). submit: the same, counted from the claim (or the
    poster's own last submission on it, submit_base) = the requester's notes and answers written while the worker
    worked (CONTRACT.md#submit-ack-newer; measured, workers submitted without reading a note the requester had added
    after their claim, four times on one day). Returns the lines kept in the event's details: each acknowledged post's
    id, kind, author and summary, so the record says what the poster had read."""
    base = submit_base(events, req, reply_to, poster) if kind == 'submit' else reply_to
    if prepared_base is not None and prepared_base != base:
        raise ValueError(f"{kind} refused: another submission arrived on this claim. "
                         f"Read show --request {req['event_id']} --sync and prepare a new {kind}.")
    what = 'the submission'
    if kind == 'submit':
        what = 'your claim' if base == reply_to else 'your last submission'
    newer=newer_since_submission(events,req,base,poster)
    want=[e['event_id'] for e in newer]
    given=list(dict.fromkeys(given))
    if set(given)!=set(want):
        missing=[e for e in newer if e['event_id'] not in given]
        extra=[g for g in given if g not in want]
        lines=[f"{kind} refused: the thread has posts written after {what} {base} by someone else."
               " Read each (show --request "+req['event_id']+" --sync), then name every one with --ack-newer <event id>"
               " (repeatable) and post again.",
               # the whole set to name, first and on one line: a long refusal is cut in the middle where tool output is
               # shown, and the ids sat among the posts' summaries (measured: a review desk posted three times)
               "  name exactly: "+(' '.join(f'--ack-newer {i}' for i in want) or '(none: leave --ack-newer off)')]
        for e in missing:
            who=address_label(_actor(e))
            lines.append(f"  not named: {e['event_id']} ({e['kind']}, {who}): {' '.join(str(e.get('summary') or '').split())[:160]}")
        for g in extra:
            lines.append(f"  named but not a post after {what} by someone else: {g}")
        if not want:
            lines=[f"{kind} refused: --ack-newer names {', '.join(extra)}, but no one else posted after {what}"
                   f" {base}; leave --ack-newer off"]
        if prepared_base is not None:
            lines.append(f"Run a fresh {kind} after reading the thread. retry uses the original acknowledgments.")
        raise ValueError('\n'.join(lines))
    if receipt is not None:
        receipt.update(base=base, ids=given)
    out=[]
    for e in newer:
        who=(e.get('actor') or {}).get('session_id') or '?'
        out.append(f"ack-newer: {e['event_id']} ({e['kind']}, {who}): {str(e.get('summary') or '')[:160]}")
    return out


def event_from(a, events, *, ack_receipt=None):
    restricted=a.policy=='encrypted-metadata-only'
    ack_lines=[]
    if a.command=='request' or (a.command=='note' and not a.request):
        if not restricted and a.project != a.source.resolve().name.replace('_', '-'): raise ValueError('project must equal source checkout basename (underscores written as hyphens)')
        if restricted and not a.thread:
            # Said apart from the ordinary refusal, which reads as if the restricted policy waived both flags.
            raise ValueError(f'restricted {a.command} needs --thread r-<12 hex> (an opaque id the requester picks; no --project)')
        if not a.thread or (not restricted and not a.project): raise ValueError(f'{a.command} needs --thread and --project (or restricted policy)')
        if a.command=='request':
            if not a.to or not a.to_session: raise ValueError('request needs --to and --to-session')
            if not restricted and not a.acceptance: raise ValueError('request needs --acceptance')
            if not restricted: check_review_target(a)   # before ev['references']=a.reference below
        pk, tid, repo=a.project or 'restricted',a.thread,a.repo
    else:
        req=next((e for e in events if e['event_id']==a.request and e['kind']=='request'),None)
        if req is None: raise ValueError('--request must identify an existing request')
        if req['source_policy']!=a.policy: raise ValueError('source policy differs from request')
        pk,tid,repo=req['project']['key'],req['thread_id'],req['project']['repo']
        if a.command in ('accept','revise') and not a.reply_to:
            # Name the submission here instead of the schema's bare "$: missing reply_to" (measured: the reviewer could not tell what was missing).
            subs=[e for e in events if e.get('request_id')==a.request and e['kind']=='submit']
            latest=subs[-1]['event_id'] if subs else None
            raise ValueError(f'{a.command} needs --reply-to <the submission you checked>'+(f': the latest submission is {latest}' if latest else ': no submission yet'))
        if a.command in ('submit','release') and not a.reply_to:
            # Same for the worker side (measured: "$: missing reply_to" alone, then the request id was tried and refused).
            claims=[e for e in events if e.get('request_id')==a.request and e['kind']=='claim']
            cur=claims[-1]['event_id'] if claims else None
            raise ValueError(f'{a.command} needs --reply-to <your current claim, not the request>'+(f': the latest claim is {cur}' if cur else ': no claim yet'))
        if a.command=='submit':
            # said first: --ack-newer cannot make a second submission land (measured: the refusal asked for it, the worker
            # posted again with it, and only then read `already submitted`)
            now_state=reduce_workflow([e for e in events if e['project']['key']==pk and e['thread_id']==tid],view.now_utc())
            if now_state.get('status')=='submitted' and same_session(_actor(now_state.get('claim')),(a.agent,a.session)):
                sub=now_state['submission']['event_id']
                raise ValueError(f'already submitted: 提出 {sub} が受け取りを待っている = 2 回目の submit は載らない (--ack-newer を足しても同じ)。'
                                 f' 成果物を直したら commit して、 note --request {a.request} --reply-to {sub} で新しい commit を名指し、'
                                 ' 検収役に 1 行伝える (CONTRACT.md#notes-in-views)')
        if a.command in ACK_KINDS:
            ack_lines=ack_newer_lines(a.command, events, req, a.reply_to, (a.agent, a.session),
                                      getattr(a, 'ack_newer', []), receipt=ack_receipt)
    kind=a.command
    # Existing template supplies metadata; workflow fields are added below.
    ev,path=view.build_template(kind='update',project=pk,thread=tid,task=a.session_name or 'workflow',agent=a.agent,
        repo=repo,restricted=restricted,lease_hours=a.lease_hours,summary=a.summary,now=view.now_utc())
    ev.update(schema_version=2,kind=kind)
    ev['actor']['instance']=a.instance or a.agent+'@'+view.socket.gethostname().split('.')[0]
    ev['actor']['session_id']=a.session
    if a.session_name and not restricted: ev['actor']['task']=a.session_name
    if a.event_id: ev['event_id']=a.event_id
    ev['request_id']=ev['event_id'] if (kind=='request' or (kind=='note' and not a.request)) else a.request
    if kind=='claim': ev['lease_until']=view.iso_z(view.now_utc()+view.dt.timedelta(hours=a.lease_hours))
    if a.reply_to: ev['reply_to']=a.reply_to
    if restricted:
        ev['summary']={**view.RESTRICTED_SUMMARY,**COARSE}[kind]
        given=[f for f,v in (('--summary',a.summary),('--acceptance',a.acceptance),('--reference',a.reference),
            ('--deliverable',a.deliverable),('--project',a.project),('--repo',a.repo),('--touch',getattr(a,'touch',None))) if v]
        if given:
            # Name the flags: the bare refusal did not say which one (CONTRACT.md, encrypted-metadata-only).
            raise ValueError(f"restricted posts forbid descriptive metadata ({', '.join(given)}); leave them off and use source-side records")
    else:
        if not a.summary: raise ValueError('--summary required')
        if '``' in a.summary or '``' in (a.acceptance or ''):
            # Empty backticks are the fingerprint of a shell that command-substituted a `token` inside a
            # double-quoted argument (measured: a thread name vanished from a posted note). Refuse, since events are immutable.
            raise ValueError('summary/acceptance contains empty backticks (``) — the shell probably expanded a `...` token; quote the argument with single quotes and retry')
        if kind=='accept' and not a.reference:
            # The schema needs >= 1 reference on an ordinary accept; say so here instead of the bare "$.references: too few items".
            raise ValueError('accept needs --reference (the evidence you checked: the results / receipt file or a link)')
        ev['references']=a.reference
        if a.deliverable: ev['deliverables']=a.deliverable
        if getattr(a,'touch',None):
            if kind!='note': raise ValueError('--touch is for note (touch / untouch) only')
            ev['touches']=list(dict.fromkeys(a.touch))
    if kind=='request':
        ev['assignee']={'agent':a.to,'session_id':a.to_session}
        ev['acceptance']='Confirm completion in source.' if restricted else a.acceptance
        if not restricted and is_codex_role_request(a): ev['details']=codex_details(codex_fields(a))   # every machine reads where and how it starts
        if not restricted and getattr(a,'git_delivery',None):
            ev['details']='\n'.join(x for x in (ev.get('details'),f'launch-git-delivery: {a.git_delivery}') if x)
        if not restricted and getattr(a,'git_target',None) and not is_codex_role_request(a):
            ev['details']='\n'.join(filter(None, (ev.get('details'), codex_details({'git-target': a.git_target}))))
        if not restricted:
            # a quote or a policy file says implement, a reason says exempt (the flag itself may be left out)
            if not getattr(a,'stage',None) and (getattr(a,'policy_quote',None) or getattr(a,'policy_ref',None)): a.stage='implement'
            elif not getattr(a,'stage',None) and getattr(a,'stage_reason',None): a.stage='exempt'
            if policy_stage_details(a):
                ev['details']='\n'.join(x for x in (ev.get('details'),policy_stage_details(a)) if x)
            if getattr(a,'standing',False):   # its requesting window receives its closing submission (CONTRACT.md#standing-request)
                ev['details']='\n'.join(x for x in (ev.get('details'),STANDING_LINE,REVIEW_DESK_LINE if getattr(a,'review_desk',False) else '') if x)
            elif separate_reviewer():
                ev['details']='\n'.join(x for x in (ev.get('details'),SEPARATE_REVIEWER_LINE) if x)
            if getattr(a,'dialogue',False):
                desk=dialogue_desk_env()
                ev['details']='\n'.join(x for x in (ev.get('details'),DIALOGUE_LINE,DIALOGUE_DESK_PREFIX+desk if desk else '') if x)
    if ack_lines and not restricted:
        ev['details']='\n'.join(x for x in (ev.get('details'),*ack_lines) if x)[:4000]
    if kind=='handover':
        if not a.to or not a.to_session or not a.role: raise ValueError('handover needs --to, --to-session, --role')
        ev.update(target={'agent':a.to,'session_id':a.to_session},handover_role=a.role)
        if getattr(a,'takeover_notice',None):   # CONTRACT.md#reviewer-takeover: the evidence rides in details
            ev['details']='\n'.join(x for x in (ev.get('details'),TAKEOVER_NOTICE_PREFIX+a.takeover_notice) if x)
    return ev


def reviewer_handover_notice(role, cfg=None, root=None, details=None):
    """The one line a reviewer handover on the owner's board prints when `role` may not approve a protected file under
    the owner's delegation ('' when it may, when the guard cannot answer, or when the request is not an implementation
    of a committed policy file = the board refuses approve-edit for it whatever the role, request_stage). A notice, not
    a refusal: most requests touch no protected file, and this board's default reviewer role is outside the delegation
    on purpose (a request through the forwarder hands its receipt to `role-<project>-owner-review`). Measured: a
    request's reviewer stayed a role outside the delegation, and its approval would have been refused only when the
    worker applied it."""
    if details is not None and request_stage(details)!='implement-ref': return ''
    roles,_=delegation_roles(cfg,root)
    if roles is None or role in roles: return ''
    return (f"ℹ️ {role} は本人の委任の設定で守られた file の承認を書ける役でない (書ける役 = {', '.join(roles) or '無し'})。"
            ' この依頼で守られた file に当たったら、 本人の答えの道か、 書ける役への検収役の引き継ぎに回す')


def safety_stop_handoff_text():
    """One refusal/recovery contract for Claude and Codex worker hand-offs."""
    return (
        "4. If a provider safety refusal occurs, stop the affected work and do not resend into the same window, "
        "reproduce the stopped output, or automatically retry on another model. The worker or requester records "
        "a board note (state and artifact paths only), then releases the current claim using its event id; "
        "the requester asks the owner about closing the window and a permitted next scope. A live process "
        "still counts for duplicate prevention. Read claude-config/conventions/tool-call-robustness.md"
        "#api-safety-filter-on-main-response.\n")


def restricted_handoff_parts(policy, source, session_name):
    """The parts of the claim and submit steps that differ for a restricted request (encrypted-metadata-only): the board
    refuses --summary and --deliverable on its posts and does not write --session-name (restricted_dropped_note), and a
    restricted request names no project to find
    the source checkout from, so every post needs --source (measured: a worker given the ordinary steps was refused at
    claim, and once those were patched by hand, again at submit for --deliverable). Returns (source flag, claim tail,
    submit tail, restricted)."""
    if policy!='encrypted-metadata-only':
        return ('',f" --session-name '{session_name}' --summary '<one line>'",
                " plus `--reply-to <your claim's event id>` and `--deliverable <path>` for each deliverable.",False)
    src=f" --source {Path(source).resolve()}" if source else ' --source <the source checkout the requester named>'
    return (src,'',(" plus `--reply-to <your claim's event id>` only: a restricted post refuses --summary and"
                    " --deliverable and does not write --session-name, so name the deliverables in the source's own"
                    " record, not on the board."),True)


DIALOGUE_SCOPE=(" You are a research dialogue window: do research and drafting with the owner here, and nothing else."
    " Do not write any file in a repository, do not run git (no pull, commit or push), do not apply edits to protected"
    " files and do not post board notes: put what you hand over (a decided draft, a judgment, a check of a formula you ran) in"
    " the shared notes folder or your scratchpad and send its path to the requester (the conductor), which moves it into"
    " the repository, commits, pushes and checks it. Hand the requester anything else you notice (a stale record, a tool"
    " that misbehaves, a chore) in one line, without looking into it yourself; work you are unsure about goes to the"
    " requester too.")


DIALOGUE_DESK_ROLE=re.compile(r'^role-[a-z0-9][a-z0-9-]*[a-z0-9]$')


def dialogue_desk_env():
    """The copy-and-typeset desk's role id the board's request desk set for this request (DIALOGUE_DESK_ENV), or ''.
    Only a role id is taken: the value goes into the request's details and into the worker's hand-off text."""
    r=(os.environ.get(DIALOGUE_DESK_ENV) or '').strip()
    return r if DIALOGUE_DESK_ROLE.match(r) else ''


def dialogue_desk_in(details):
    """The desk's role id from a request's details (DIALOGUE_DESK_PREFIX line), or ''."""
    for line in (details or '').splitlines():
        if line.startswith(DIALOGUE_DESK_PREFIX):
            r=line[len(DIALOGUE_DESK_PREFIX):].strip()
            if DIALOGUE_DESK_ROLE.match(r): return r
    return ''


def dialogue_scope(desk=''):
    """DIALOGUE_SCOPE, or, with a copy-and-typeset desk (CONTRACT.md#dialogue-desk), the same scope with the desk as
    the receiver of what the window hands over. Measured: when the conductor received each hand-over itself, every
    hand-over started a conductor turn and the conductor copied, typeset and committed in its own window, turn after
    turn; once a resident desk received them, the conductor's hand work stopped."""
    if not desk: return DIALOGUE_SCOPE
    return (" You are a research dialogue window: do research and drafting with the owner here, and nothing else."
            " Do not write any file in a repository, do not run git (no pull, commit or push), do not apply edits to protected"
            " files and do not post board notes: put what you hand over (a decided draft, a judgment, a check of a formula you ran) in"
            f" the shared notes folder or your scratchpad and send its path to the copy-and-typeset desk (role `{desk}`), the"
            " requester's resident child that moves it into the repository, typesets and checks it, commits and pushes. Hand"
            " the requester (the conductor) anything else you notice (a stale record, a tool that misbehaves, a chore) in one"
            " line, without looking into it yourself; work you are unsure about goes to the requester too.")


def dialogue_upper_scope(model, desk=''):
    """The line between a dialogue window's own work and what it hands over, for a window on the upper model tier (the
    same family test as upper_tier_handoff), or ''. Measured: dialogue windows on the upper tier, whose hand-off named
    research and drafting only, spent close to half of their work on what is settled once the way is decided (counting and
    splitting data that exist, extracting, checking that something was applied); every worker window whose hand-off drew
    the line split its work first. A lower-tier dialogue window has no cheaper window to hand such work to."""
    if not model or model_tier(model)!='fable': return ''
    to='the desk' if desk else 'the requester'
    return (" This window runs on the upper model tier. Its work is the content you decide with the owner (what a claim"
            " says, a derivation, what to compare and how to split it, the wording) and checking that a formula or an"
            " argument holds. Work that is settled once you have said how to do it is not this window's, even in your"
            " scratchpad and even when it answers the owner's question: counting, splitting or tabulating data that exist,"
            " extracting from files or records, checking that something handed over was applied, typesetting. Send it to"
            f" {to} in one message (the input, how to split or count, the check that shows it is right, what to send back). A"
            " number that one command prints is fine here; a script you would have to write for it is not. Work that needs a"
            f" window of its own (an independent check, or more than a few minutes) is one work-order file: give it to {to},"
            " which puts it in the repository"+(" and tells the requester its path" if desk else '')+". When you have read"
            " the materials, and before you start on them, tell the requester in at most three lines which of the spec's"
            " work you do here and which you hand over.")


def dialogue_step_three(scope, src, submit_tail, desk=''):
    """Step 3 of a research dialogue window's hand-off: the research and drafting with the owner, the hand-over of each
    decided item to the requester, and the one submit when the owner closes the window (the requester writes the result
    file). The worker steps' policy-first stop is left out: the request itself is the owner's word to open the window
    (claude-config conventions/policy-before-implementation.md#no-policy-stage), and a dialogue window that read the stop
    could have handed back a policy instead of talking with the owner."""
    to=(f"the copy-and-typeset desk (role `{desk}`)" if desk else "the requester")
    via=(" The requester starts that desk as its child and sends you the desk's session id; until it has, send to the"
         " requester, which forwards. A candidate for a protected file that the owner answered, questions about the"
         " operation and anything else go to the requester." if desk else '')
    return ("Do the research and drafting the spec describes with the owner in this window. Hand each decided draft or"
            f" judgment to {to} in one SendMessage: the target (file and lines, or thread), the base version, the decided"
            " text, the owner's words verbatim, what is still open and the checks it needs (a long text goes in one file in the"
            f" shared notes folder or your scratchpad, and the message names its path).{via} When the owner says to close this window,"
            " send the requester the list of what was decided, what is still open and what the closing sweep should keep; the"
            " requester writes the result file and returns its path. Then `submit` with the same --root, --session, --request"
            f"{scope}{src},{submit_tail}")


DIALOGUE_ASK=(" Research and drafting questions are this window's work with the owner: discuss them here. Questions about"
    " the operation (what to hand over, records, acceptance) go to the requester (SendMessage), not to the owner. When the"
    " owner answers a candidate for a protected file here (a manuscript's title, abstract, introduction, conclusion or"
    " equations, or a rule document), write in your reply the file name and the head of the candidate's SHA-256 that the"
    " requester gave you, and send the requester the owner's words and your session id: the requester applies it"
    " (claude-config conventions/manuscript-claim-ownership.md#owner-answer-in-another-window-manuscript). Ask the owner"
    " here for a tool permission prompt only if a step that is yours needs one.")


def locate_spec(spec, project=None, source=None, ws=None):
    """The spec as an absolute path when it names a file here: a reference is written relative to its project's checkout,
    and the worker's window starts in the workspace (measured: two workers in one session looked for `plans/<spec>.md`
    in the wrong place, and the requester typed the checkout's path by hand). A link, a commit and a path that names no
    file here (another machine's) stay as written."""
    if not spec or '://' in spec: return spec
    path,sep,anchor=spec.partition('#')
    if Path(os.path.expanduser(path)).is_absolute(): return spec
    for base in (source,Path(ws)/project if ws and project else None,ws):
        if base and (Path(base)/path).is_file(): return str((Path(base)/path).resolve())+sep+anchor
    return spec


def handoff_text(root, role, request_id, spec, model, effort, surface='background', project=None, policy=None, reason=None, worktree=False, source=None, dialogue=False, stage='other'):
    """What a worker window starts from (CONTRACT.md#worker-handoff-text): role, request, spec, the model and effort it
    must run on, and the first two steps. Written to a file and passed to the CLI whole, so quoting never bites.
    A desktop window gets a step 0: the app starts it on the requester's model when the asked one is higher, and on
    another effort (measured), so the worker reads the app's record first and stops when it differs. Before stopping it
    sends the requester the line the check prints: with other children running, the app does not wake the requester at
    a child's turn end, and a card the owner clicks is no tool call of the requester's, so no watch exists for it
    (measured: a max worker started from a card stood at its step 0 until the owner's next message), while a message
    from the child starts a turn in an idle requester (measured). Step 0 holds back the request and its materials only;
    a session's own start-up reads are not the task. The claim and submit steps carry the whole command: a worker told
    only to `claim` with a session name found --root, --request, --project and --policy by refused posts (measured).
    A research dialogue window (dialogue = request --dialogue: True, or the role id of the requester's copy-and-typeset
    desk = CONTRACT.md#dialogue-desk, which then receives the window's hand-overs) gets DIALOGUE_SCOPE instead of the working-tree line, its
    own step 3 and DIALOGUE_ASK: the working-tree line told it to commit and push, and the desktop questions line told it
    not to ask the owner in its window and to apply guard-stopped files there, while the window is where the owner
    discusses the research and the conductor does the files, Git and records (measured: a dialogue window moved material
    into a repository, committed, pushed and reported the post-commit check to the owner)."""
    spec=locate_spec(spec,project,source,bc.workspace(root))
    floor,_=claude_floor(model)
    target=(f"the newest {model} ({floor} when this was written) or a newer {model}" if floor else model)
    run=(f" This window must run on {target}"+(f" at {effort} effort" if effort else '')
         +(f" (why this model and effort: {reason})" if reason else '')+'.') if model else ''
    eng=Path(__file__).resolve()
    hold=''
    if surface=='desktop' and model:
        sm_cli=ENGINE.parent.parent/'claude-config'/'scripts'/'session-model.py'
        hold=(f"0. First run `python3 {sm_cli} self --expect-model {floor or model}"+(f" --expect-effort {effort}" if effort else '')
              +"`: if it does not print ✅, stop at once without reading the request or its materials: first send the line it"
              " prints to the session that started you (SendMessage to the `to` it names = your requester; your turn's end does"
              " not wake it while its other children run, a message does), then say so in one line; the requester switches"
              " you and sends `go`."+(" If it prints that a newer version runs, go on, and after your claim (step 2) post that"
              " line once as a `note` on this request." if floor else '')+"\n")
    # A question put to the owner in more than one window reached the owner twice (measured), and the owner moved the
    # worker's questions to the requester (measured: a worker asked the owner in its own window whether to keep a sentence
    # of its deliverable, and the owner answered that the requester should decide it at review). The requester decides
    # judgment and acceptance at review and asks the owner itself where the owner's own ruling is needed, so the worker
    # asks the owner in its own window only for what only that window can give: a permission prompt, or an operation the
    # permission check holds until the owner approves it in that session (an approval relayed from another session did not
    # reach it, measured = claude-config claude-code-permissions.md#relayed-approval-does-not-reach). A protected file the
    # rule guard stops is no longer one of these: the owner answered in the requester's window and then had to give the
    # same answer again in the worker's window (measured), so the guard reads the requester's transcript when the worker
    # names that session (--owner-session) and checks that the reply the owner answered showed the file and the
    # candidate's SHA-256 (claude-config conventions/agent-rule-ownership.md#approval). A worker that also listed its
    # question in its own reply got the owner's answer there, while the requester asked the same (measured).
    # The protected-file paragraph follows the request's stage (request_stage): the board posts the reviewer's approval
    # only for an implementation of a committed policy file (edit_approval_details), so the other stages do not name it
    # (measured: an exempt request's worker was told of the reviewer's approval, the board refused it, and the worker
    # learnt that only after the guard stopped the file), and a policy-only worker changes no protected file at all.
    owner_way=(" the requester shows the file name and that SHA-256 to the owner in its own window and sends you the"
               " owner's words and its session id, and you apply with the command the guard printed plus"
               " `--owner-session claude:<the requester's session id> --quote '<the owner's words>'`.")
    submit_way=(" When the rule guard stops a protected file, do not ask the owner here either: submit the full candidate with its"
                " SHA-256 to this request (the whole file, not a diff, named flatly `<repo>__<dir>__<name>` in a new directory that"
                " holds only that submission's files, every deliverable given as an absolute path = ai-collaboration"
                " board/CONTRACT.md#edit-approval)."
                # measured: a worker that wrote "I will not put it in until the reply comes" was read by the guard as declining
                # the owner's request, learnt it only at apply, and the owner answered a second time in the worker's window
                " Before you submit, run the guard's `apply … --dry-run` in this window for each protected file and write one line"
                " per file in the submit: the regions that need approval, and whether it meets the net for a request declined in"
                " this conversation (such a file is asked about in this window, not in the requester's). While an answer is"
                " pending, write that you apply it after the answer (「当てるのは答えの後です」), never that you will not put it in"
                " until a reply comes: the guard reads that as declining the request, and the mark stays in this window.")
    if stage=='policy':
        protected=(" This request asks for a policy only: change no protected file (a file the rule guard stops); write the"
                   " change you would make into the policy file as a candidate.")
    elif stage=='implement-ref':
        protected=(submit_way+" Where the guard's refusal says the file is within the owner's reviewer delegation, the"
                   " request's reviewer checks it and posts an approval event (`approve-edit`), and you apply with the command the"
                   " guard printed plus `--reviewer-approval <event id>` (commit with a `Reviewer-Approved: <event id>` line; post no"
                   " submit, release or claim between the approval and the apply). Otherwise"+owner_way)
    else:
        protected=(submit_way+" This request quotes no committed policy file (it is not an implementation-stage request with"
                   " --policy-ref), so the board refuses the reviewer's approval event (`approve-edit`) for it:"+owner_way
                   +" Where the guard's refusal says the file is within the owner's reviewer delegation, say so in the submit:"
                   " the requester may instead post an implementation-stage request quoting the policy file, which the reviewer"
                   " can approve.")
    ask=(" Send questions of judgment, approval or acceptance to the requester (SendMessage or a board note), not to the owner"
         " in this window, and do not list them in your replies here: the requester decides them at review and asks the"
         " owner where the owner's own ruling is needed."
         +protected+
         " A change to CLAUDE.md / AGENTS.md, to permission settings or to hook or guard configuration is not applied on"
         " another window's answer (an agent does not change those because another session asked): the requester applies"
         " it in its own window, or, where it cannot, you ask the owner for it here."
         " Ask the owner here only for what only this window can give: a tool permission prompt, or an operation"
         " the permission check holds until the owner approves it in this session."
         if surface=='desktop' else '')
    scope=(f" --project {project}" if project else '')+(f" --policy {policy}" if policy else '')
    # The requester relays a worker's summary to the owner, and labels made up during the work (option letters, item
    # numbers) came through it unexplained, where the owner could not read them (measured).
    plain=(" Write every `submit` and `note` summary in plain words: do not use labels made up during the work (option"
           " letters, item or finding numbers); if you keep one, say what it refers to right after it.")
    # Where the work lands: a worker that went into a worktree pushed it to a branch the sessions reading main did not
    # see, and merging it back waited on the owner (measured). A worktree only when the requester asked for one.
    tree=(" Work in a git worktree of your own (the requester asked for one): unless you already work in one, call"
          " EnterWorktree before your first edit; commit and push its branch. Merging that branch into the main branch needs the owner's OK: do not merge it"
          " yourself; name the branch in the submit." if worktree else
          " Work in the repository's own working tree on its main branch: do not call EnterWorktree or create a branch;"
          " commit by explicit paths and push to main.")
    # measured: commits stopped on a name in the message in the last hook of the commit, holding the repository's lock
    tree+=(" Put no person's name in a commit message: write the part they have (the owner, a coauthor, the office), also where"
           " you quote an answer (the owner, <date>).")
    src,claim_tail,submit_tail,restricted=restricted_handoff_parts(policy,source,f"<your native session id, 8 chars> ({model or '<model>'})")
    if restricted: plain=''
    if dialogue:
        desk=dialogue if isinstance(dialogue,str) and DIALOGUE_DESK_ROLE.match(dialogue) else ''
        tree=dialogue_scope(desk)+dialogue_upper_scope(model,desk); ask=DIALOGUE_ASK if surface=='desktop' else ''
        step3=dialogue_step_three(scope,src,submit_tail,desk)
    else:
        step3=(f"{POLICY_FIRST_HANDOFF}; when done, `submit` with the same --root, --session, --request{scope}{src},{submit_tail}"
               +upper_tier_handoff(model,reason=reason)+source_fetch_handoff())
    return (f"You are the board worker for role `{role}`, request `{request_id}`, spec `{spec or '(the request itself)'}`; execute it yourself.{run}{tree}\n"
            +hold+
            f"1. `python3 {eng} inbox --root {root} --agent claude --session {role} --sync --wait-request {request_id}`: the requester's board may still be delivering the request in the background, so this waits until it is on the board (up to {WAIT_REQUEST_MIN:g} minutes); if it ends without the request (it says why), do not read the spec — send its last line to the requester and stop.\n"
            f"2. `python3 {eng} claim --root {root} --agent claude --session {role} --request {request_id}{scope}{src}{claim_tail}`; if refused with *another live claim exists*, stop and say so in one line.\n"
            f"3. {step3}{plain}{ask}\n" + safety_stop_handoff_text())


CLAUDE_TIER_WORDS=('opus','fable','sonnet','haiku','mythos')


def _model_versions():
    """Optional companion (layer-1 claude-config scripts/lib/model_versions.py, cloned next to this engine). Raises when absent."""
    lib=ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'model_versions.py'
    spec=importlib.util.spec_from_file_location('model_versions',lib); mv=importlib.util.module_from_spec(spec); spec.loader.exec_module(mv)
    return mv


def claude_floor(model):
    """(floor, why) for a Claude worker asked for by a tier word: floor = the newest version of that tier this machine's
    Claude CLIs list. The worker is still started with the word (the CLI and the app resolve it to the newest version =
    measured: a desktop worker started with "opus" ran claude-opus-5-5), and its step 0 checks the floor, so a start on an
    older version (the app starts a child on the requester's model when the asked one is higher) stops while a later
    release goes on. ('', why) when the list cannot be read (step 0 then checks the tier alone, as before); ('', '') for
    a versioned id or no model (the id is the floor itself). The same rule as Codex: the newest version of the chosen
    family, a newer one goes on (CONTRACT.md#claude-model-floor / #codex-model-family)."""
    m=(model or '').strip().lower()
    if m not in CLAUDE_TIER_WORDS: return '',''
    try: return _model_versions().best_model(m)
    except Exception as ex: return '',f'model_versions.py が読めない ({ex.__class__.__name__})'


def own_model(session):
    """The requester's own model (its transcript), or '' (companion absent, headless, another machine)."""
    try: return _session_model().model_of(session) or ''
    except Exception: return ''


def launch_settings(expect, session, effort=None):
    """(model, effort) a role's worker is started on: model = --expect-model, else the owner's default, else the
    requester's own model; effort = --effort, else the owner's default, else the requester's CLAUDE_EFFORT. Without
    --effort a worker asked for at another effort than its requester's got the requester's in the record, the
    start_session arguments and the hand-off text, and the launch check then refused the corrected arguments (measured)."""
    model=(expect or os.environ.get(LAUNCH_MODEL_ENV) or own_model(session) or '').strip()
    return model,launch_effort(effort)


def launch_effort(effort=None):
    """The effort a role's worker is started on (launch_settings' second half, without reading any transcript)."""
    return (effort or os.environ.get(LAUNCH_EFFORT_ENV) or os.environ.get('CLAUDE_EFFORT') or '').strip()


def check_effort_floor(cfg, effort, quote):
    """A Claude role's worker asked for below the board's `launch_effort_floor` (board.json; absent = no floor) is
    refused in one line naming where the rule is written, before anything is written or posted. The board reads the
    floor from its own config, so every entry path meets it (measured: requesters also call the engine directly,
    skipping a forwarder's wiring). The owner's own words naming that effort, verbatim (--effort-quote), let it
    through; they go to the launch record. Without a known effort nothing is refused."""
    floor=(cfg.get('launch_effort_floor') or {}).get('effort'); e=(effort or '').strip().lower()
    if floor not in EFFORTS or e not in EFFORTS or EFFORTS.index(e)>=EFFORTS.index(floor): return
    rule=((cfg.get('launch_effort_floor') or {}).get('rule') or '').strip() or f'{bc.CONFIG} の launch_effort_floor'
    if not ' '.join((quote or '').split()):
        raise ValueError(f"worker の effort {e} はこの掲示板の下限 {floor} より低い = 起こさない (規則 = {rule})。"
                         f" --effort {floor} 以上で出し直す。 本人がこの effort を名指したときだけ --effort-quote '<本人の発言そのまま>' を付けて通す")
    print(f"ℹ️ 下限 {floor} より低い effort {e} で起こす = 本人の名指し「{' '.join(quote.split())}」 (起動の記録に残す)")


def model_tier(model):
    """'claude-fable-5-1' → 'fable' (Mythos counts as fable, the same tier). The shared session-model helper decides when
    it is there; a board whose machine has no claude-config checkout (a co-author's) falls back to the family word in
    the id, and an id with none of them is its own tier."""
    m=(model or '').strip().lower()
    try: t=(_session_model().tier(m) or '').lower()
    except Exception: t=''
    if t: return t
    for word,tier in (('fable','fable'),('mythos','fable'),('opus','opus'),('sonnet','sonnet'),('haiku','haiku')):
        if word in m: return tier
    return m


REQUESTER_TRANSCRIPT_ENV='AGENT_BOARD_REQUESTER_TRANSCRIPT'   # tests and fixtures: the requester's transcript, instead of finding it
OWNER_TURN_LIB_ENV='AGENT_BOARD_OWNER_TURN_LIB'               # tests run on a copy of this dir: the companion reader's path


def _owner_turn():
    """Optional companion reader of the owner's prompts (layer-1 claude-config scripts/lib/owner_turn.py, cloned next to
    this engine). Raises when it is absent."""
    lib=os.environ.get(OWNER_TURN_LIB_ENV) or ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'owner_turn.py'
    spec=importlib.util.spec_from_file_location('owner_turn',lib); ot=importlib.util.module_from_spec(spec); spec.loader.exec_module(ot)
    return ot


def requester_transcript(agent, session):
    """The transcript of the Claude session that runs this command (the requester), or None when this machine cannot
    read it (a Codex requester, a requester on another machine, no companion reader). The harness's
    CLAUDE_CODE_SESSION_ID names the acting session even when --session is a role id; else --session when it is a
    native id."""
    if os.environ.get(REQUESTER_TRANSCRIPT_ENV): return os.environ[REQUESTER_TRANSCRIPT_ENV]
    if agent!='claude': return None
    try: ot=_owner_turn()
    except Exception: return None
    for sid in (os.environ.get('CLAUDE_CODE_SESSION_ID'),None if is_role(session or '') else session):
        p=ot.transcript_for(sid or '')
        if p: return p
    return None


def project_model_allow(cfg, project, kind):
    """The names a project listed in the board's `launch_model_by_project` (board.json) starts its workers on: kind =
    'tiers' (a Claude role's model tier, as in launch_model_allow) or 'codex' (a Codex role's family, `sol` / `astra`).
    (names, rule) for a listed project and kind, else None = the board-wide rule decides. A board can keep one kind of
    project (office paperwork, say) on a lower tier while its other projects keep the board-wide list; the project's
    list only narrows (check_model_allow keeps the board-wide tiers it shares, CONTRACT.md#launch-model-by-project)."""
    by=cfg.get('launch_model_by_project') or {}
    names=((by.get('projects') or {}).get((project or '').strip()) or {}).get(kind) or []
    names=[str(t).strip().lower() for t in names if str(t).strip()]
    if not names: return None
    return names,((by.get('rule') or '').strip() or f'{bc.CONFIG} の launch_model_by_project')


def check_model_allow(cfg, model, quote, agent=None, session=None, project=None):
    """A Claude role's worker asked for on a model tier that the board's `launch_model_allow` (board.json; absent = every
    tier) does not list is refused in one line naming where the rule is written, before anything is written or posted
    (the same two entry points as the effort floor, so every path meets it). The owner's own words naming that model,
    verbatim (--model-quote), let it through; they go to the launch record. Without a known model nothing is refused
    (the model = --expect-model, else the owner's default, else the requester's own = launch_settings).

    The words are checked against the requester's own transcript (companion owner_turn.py): they must be the owner's
    typed words, not a paraphrase or another session's message, and they must be in the owner's latest input (the last
    prompt the owner typed that started a turn, and what the owner typed while that turn ran). Words from before it
    named an earlier request: measured, a requester attached the owner's naming for an earlier request to a later,
    fixed-text edit, and the gate let it through because it looked only for some words. A transcript this machine
    cannot read (a Codex requester, another machine) refuses too: the requester asks the owner from a Claude window,
    or asks for the listed tier. Every refusal carries the one line to ask the owner before the worker starts.

    The request's project (`project`) narrows the tiers when the board lists it in launch_model_by_project
    (project_model_allow): the tiers both lists share, or the project's own when the board sets no board-wide list. A
    project not listed keeps the board-wide list."""
    allow=cfg.get('launch_model_allow') or {}
    tiers=[str(t).strip().lower() for t in (allow.get('tiers') or []) if str(t).strip()]
    rule=(allow.get('rule') or '').strip() or f'{bc.CONFIG} の launch_model_allow'
    where=''
    own=project_model_allow(cfg,project,'tiers')
    if own:
        names,rule=own
        tiers=[t for t in tiers if t in names] if tiers else names
        where=f' project {project} の依頼で'
        if not tiers:
            raise ValueError(f'{bc.CONFIG} の launch_model_by_project の {project} の tiers が launch_model_allow の tiers と重ならない'
                             f' = 起こさない (規則 = {rule})')
    m=(model or '').strip()
    if not tiers or not m: return
    t=model_tier(m)
    if t in tiers: return
    q=' '.join((quote or '').split())
    head=f"worker の model {m} (tier {t}) はこの掲示板が{where}起こす model ({' / '.join(tiers)}) に無い"
    if not q:
        raise ValueError(f"{head} = 起こさない (規則 = {rule})。"
                         f" --expect-model {tiers[0]} で出し直す。 本人がこの依頼でこの model を名指したときだけ --model-quote '<本人の発言そのまま>' を付けて通す")
    ask=(f" 起こす前に本人に 1 行で聞く (「<仕事> を {m} の子に投げてよいか。 worker が自分で決めて生み出すもの = <…>、"
         f" {tiers[0]} で足りない理由 = <…>」)、 本人の答えをそのまま --model-quote に付ける。"
         f" 聞かないなら --expect-model {tiers[0]} で出し直す (規則 = {rule})")
    path=requester_transcript(agent,session)
    if not path or not os.path.isfile(path):
        raise ValueError(f"{head}。 --model-quote の文を照らす依頼元の会話記録をこの機械で読めない (agent {agent or '?'}) = 起こさない。"
                         " 本人と話している Claude の窓から出す。"+ask)
    try: r=_owner_turn().find_quote(path,q)
    except Exception as ex:
        raise ValueError(f"{head}。 依頼元の会話記録を読めない ({ex.__class__.__name__}) = 起こさない。"+ask)
    if not r['found']:
        raise ValueError(f"{head}。 --model-quote の文が依頼元の会話記録の本人の発言に無い"
                         " (言い換え・要約・別の窓や別 session の発言は通さない) = 起こさない。"+ask)
    if not r['in_latest']:
        ago=(f"{r['minutes']} 分前、 " if r.get('minutes') is not None else '')
        last=' / '.join(r.get('latest') or [])[:120]
        raise ValueError(f"{head}。 --model-quote の文は本人の最後の入力より前の発言 ({ago}その後に本人は {r['later']} 回話した) ="
                         f" 前の依頼への名指しで、 この依頼の名指しにならない (同じ正本の続き・同じ種類の仕事も同じ)。 本人の最後の入力 =「{last}」。"+ask)
    print(f"ℹ️ 掲示板が{where}起こす model ({' / '.join(tiers)}) に無い {m} で起こす = 本人の名指し「{q}」"
          " (本人の最後の入力の中の発言と照らした。 起動の記録に残す)")


def visible_launch(cfg):
    """(the agents whose requests are opened by a card, the rule) of a board that starts its workers where the owner sees
    them (board.json / board.options.json `launch_visible`), or None."""
    v=(cfg or {}).get('launch_visible')
    if not isinstance(v,dict): return None
    return [str(x).strip().lower() for x in v.get('card_agents') or []],((v.get('rule') or '').strip() or f'{bc.CONFIG} の launch_visible')


def owner_latest_words(agent, session, quote):
    """Whether these words stand in the owner's latest input in the requester's window: (yes?, why not). Claude: the
    transcript reader of the model quote (owner_turn.py). Codex: the owner's last message in this thread. Words from
    another window, a paraphrase and words from before the owner's latest input are not the owner's answer to this."""
    q=' '.join((quote or '').split())
    if agent=='codex':
        try: turns=codex_owner_turns(session)
        except Exception as ex: return False,f'依頼元の窓の本人の発言を読めない ({ex.__class__.__name__})'
        return (True,'') if q and turns and q in ' '.join(turns[-1].split()) else (False,'引いた文が、 この窓の本人の最後の入力に無い')
    path=requester_transcript(agent,session)
    if not path or not os.path.isfile(path): return False,f'依頼元の会話記録をこの機械で読めない (agent {agent or "?"})'
    try: r=_owner_turn().find_quote(path,q)
    except Exception as ex: return False,f'依頼元の会話記録を読めない ({ex.__class__.__name__})'
    if not r['found']: return False,'引いた文が、 依頼元の窓の本人の発言に無い (言い換え・要約・別の窓の発言は通さない)'
    if not r['in_latest']: return False,'引いた文は、 本人の最後の入力より前の発言 (前の問いへの答え)'
    return True,''


def check_background_words(cfg, a):
    """On a board with `launch_visible`, a Claude role's worker asked for with --surface background (a CLI session that no
    list of the owner's app shows) is refused before anything is written or posted, unless --background-quote carries
    the owner's own words from the owner's latest input (CONTRACT.md#background-owner-words). The requester's reason
    does not let it through: measured, sealed judges were started unseen several times, each time with a reason and
    each time reported to the owner after the start. Not asked: the fallback a requester runs while the owner drives it
    through Remote Control (`follow`: that worker is listed where the owner reads), and a requester that did not choose
    the surface (a terminal's default stays as the owner set it). Returns the words for the launch record."""
    v=visible_launch(cfg)
    if v is None or (getattr(a,'surface',None) or '').strip()!='background': return None
    if os.environ.get(LAUNCH_REMOTE_CONTROL_ENV,'').strip()=='follow': return None
    q=' '.join((getattr(a,'background_quote',None) or '').split())
    way='card' if (a.agent or '').lower() in v[0] else 'desktop'
    ask=(f" --surface を省くか {way} で出し直す。 見えない形がよければ、 起こす前に本人に 1 行で聞き (「<仕事> を見えない形で起こしてよいですか。"
         f" 理由 = …」)、 本人が選んだらその発言をそのまま --background-quote に付ける (規則 = {v[1]})")
    head='--surface background の worker は本人の app の一覧に出ない = 本人の発言が無ければ起こさない'
    if not q: raise ValueError(f"{head} (依頼元の理由では通らない)。{ask}")
    ok,why=owner_latest_words(a.agent,a.session,q)
    if not ok: raise ValueError(f"{head}。 {why}。{ask}")
    print(f"ℹ️ 本人の app の一覧に出ない形で起こす = 本人の発言「{q}」 (本人の最後の入力と照らした。 起動の記録に残す)")
    return q


# `request --preview` shows the launch it would get without writing it (CONTRACT.md#preview-writes-nothing): the plans
# still return the paths, but nothing lands in the outbox. Measured: every preview to a role left a hand-off, a launch
# record and start_session arguments under a request id that was never posted.
_OUTBOX={'dry':False}


def write_outbox(root, name, text):
    path=outbox_dir(root)/name
    if _OUTBOX['dry']: return path
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    path.write_text(text,encoding='utf-8'); path.chmod(0o600)
    return path


def write_launch_record(root, request_id, **fields):
    """The request's launch record (`<request id>.launch.json` in the outbox, never posted): the model, effort and
    surface the board chose for its worker. The claim check and the desktop launch check read it back."""
    rec=dict(fields,request_id=request_id,created_at=view.iso_z(view.now_utc()))
    return write_outbox(root,request_id+'.launch.json',json.dumps(rec,ensure_ascii=False,indent=1))


def launch_record(root, request_id):
    try: return json.loads((outbox_dir(root)/(request_id+'.launch.json')).read_text(encoding='utf-8'))
    except Exception: return None


def handoff_spec(a, req=None, rec=None):
    """The spec a worker's hand-off text names. --spec-local (a file on the requester's side) goes only into the hand-off
    file and the local launch record, never into the post: a restricted request refuses --reference, so without it the
    hand-off said `(the request itself)` and the requester rewrote the text by hand before every launch (measured).
    Then, for a request posted before (`launch --request`): the request's first reference, else the
    launch record's spec (a restricted request posted here with --spec-local); for a new request: its first --reference."""
    if getattr(a,'spec_local',None): return a.spec_local
    if req is not None: return next(iter(req.get('references') or []),None) or (rec or {}).get('spec')
    return (a.reference or [None])[0]


STAY_NESTED=('。 worker は依頼元の下に子のまま並ぶ (既定 = 一覧の上の段に独立させない)。 子の turn の終わりの知らせは依頼元に届くが、 依頼元が動くのは掲示板の提出と blocker と起動の見張りの終わりと、 子が依頼元に出した問い (掲示板の note か SendMessage) だけ。 子の判断・承認・検収の問いは依頼元が検収で決め、 本人の裁定が要るものだけを依頼元の窓で 1 回本人に聞く (子の窓で本人に頼むのは、 その窓でしか出せない許可だけ)。 独立させるなら --detach')


# A card has no session until the owner clicks it, and the click is no tool call of the requester's: no launch hook
# fires and no watch can be started for it (measured: a max worker started from a card stood at its step 0 until the
# owner's next message, while the requester's other children ran). The worker's own line at step 0 wakes the requester.
CARD_NOTE=('  本人が押す card (initiation = own_initiative) で起こすときは、 押されるまで子が無いので見張りは出せず、 押す操作は依頼元の'
           ' tool 呼び出しを経ないので起動の hook も出ない。 記録が違えば、 子が step 0 で「go 待ち」 の 1 行を依頼元へ SendMessage で'
           ' 送ってくる (ほかの子が動いていても依頼元を起こす = 実測) = その 1 行で set_session_model → set_session_effort → 記録を'
           '読んで go。')


def first_turn_watch(args):
    """The background watch on a desktop worker's first turn (claude-config session-launch-check.py --wait-first-turn): it
    wakes the requester when the worker's first turn ends, even while other children run, and prints the next step."""
    cli=ENGINE.parent.parent/'claude-config'/'scripts'/'session-launch-check.py'
    return (f'python3 {cli} --wait-first-turn <返りの local_…>'+(f" --model {args['model']}" if args.get('model') else '')
            +(f" --effort {args['effort']}" if args.get('effort') else ''))


def own_effort():
    """The requester's own effort: the Bash env CLAUDE_EFFORT that Claude Code sets for the turn running this command,
    else the desktop app's record of this session (claude-config scripts/lib/desktop_sessions.py, by CLAUDE_CODE_SESSION_ID);
    '' when neither is readable (a Codex or terminal requester)."""
    e=(os.environ.get('CLAUDE_EFFORT') or '').strip().lower()
    if e in EFFORTS: return e
    sid=(os.environ.get('CLAUDE_CODE_SESSION_ID') or '').strip()
    if not sid: return ''
    try:
        lib=ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'desktop_sessions.py'
        spec=importlib.util.spec_from_file_location('desktop_sessions_for_board',lib)
        ds=importlib.util.module_from_spec(spec); spec.loader.exec_module(ds)
        e=str((ds.find(sid) or {}).get('effort') or '').lower()
    except Exception:
        return ''
    return e if e in EFFORTS else ''


def effort_cap_note(asked):
    """The warning a desktop request prints when it is posted with an effort above the requester's own: the app's
    start_session takes an effort "at or below yours" (its tool description) and starts the worker on the requester's
    effort without saying so (measured), so the requester learns it here, before the start, with the setter to call
    right after it ('' when the asked effort is not higher or the requester's effort is unknown)."""
    a=(asked or '').strip().lower(); own=own_effort()
    if not (a in EFFORTS and own in EFFORTS and EFFORTS.index(a)>EFFORTS.index(own)):
        return ''
    return (f'  ⚠️ この依頼の effort {a} は、 依頼元 (この session) の effort {own} より高い。 desktop app の start_session は'
            f' effort を呼び元以下でしか受けず (start_session の説明「at or below yours」)、 高い値は黙って呼び元の値にする (実測)'
            f' = worker は {own} で起きる。 起こした直後の同じ turn に set_session_effort(session_id=<返りの local_…>, effort={a})'
            ' を出す (呼び元より高い effort は app が本人に承認の確認を出す。 worker の最初の turn は起こしてから約 1 分後に始まり、'
            f' その前に押されれば最初の turn から {a}、 遅れれば worker は step 0 で止まって go を待つ = 実測)。')


def after_start_fix(args):
    """What the requester does when the app's record of a just-started desktop worker differs from the asked values.
    An effort is set at once: the worker's first turn begins about a minute after the start (its SessionStart hooks),
    and a record fixed before then is what that turn sends to the API (measured: raised right after the start, the first
    turn ran at the asked effort; raised after the first turn, the worker stopped at step 0). A model switch made before
    the first turn did not reach it (measured), so a model is set after the first turn, and the worker stops at step 0
    until `go`. Either way the watch reads the outcome (claim = no go; stopped with the record right = go)."""
    w=first_turn_watch(args)
    return (' effort だけが違う = 同じ turn にすぐ set_session_effort を出す (worker の最初の turn は起こしてから約 1 分後に始まり、'
            ' その前に記録が直れば最初の turn から頼んだ値で動いて claim する = 実測。 呼び元より高い effort は本人に承認の確認が出る)。'
            f' 返りの後に見張り `{w}` を Bash の run_in_background で出して turn を終える / model が違う = worker は step 0 で止まって'
            ' go を待つ = 先に同じ見張りを出して turn を終え、 最初の turn の後に set_session_model → set_session_effort (最初の turn の'
            ' 前の model の切り替えは最初の turn に効かなかった = 実測)。 どちらも見張りの 1 行どおり: claim した = go は要らない /'
            ' 記録が違う = 直してもう一度見張る / 合う = go を送る (依頼元のほかの子が動いていると、 worker が止まった知らせでは'
            ' 依頼元は起こされない = 見張りの終わりが起こす、 実測)。')


def remote_control_fallback(root, request_id, session, model, effort, worktree=False, effort_quote=None, model_quote=None):
    """The line a requester runs when start_session is refused because the owner drives it through Remote Control (the
    app starts sessions only for instructions typed in the desktop app = measured). The worker then starts as a
    background CLI session with Remote Control on, under the same config dir, so it is listed where the owner reads (the
    phone's list); it is not the requester's child. `follow` = the worker takes the requester's exposure: the owner kept
    Remote Control on in the requester's window, which a refused start shows, so the forwarder lets it through even on
    an account shared with others (the owner's choice). A requester not on Remote Control does not get this refusal."""
    cfg=(os.environ.get(LAUNCH_CONFIG_DIR_ENV) or '').strip()
    env=(f'{LAUNCH_CONFIG_DIR_ENV}={shlex.quote(cfg)} ' if cfg else '')+f'{LAUNCH_REMOTE_CONTROL_ENV}=follow '
    line=(env+f'python3 {shlex.quote(str(ENGINE/"board.py"))} launch --root {shlex.quote(str(root))} --agent claude'
          +(f' --session {shlex.quote(session)}' if session else '')+f' --request {request_id} --surface background'
          +(f' --expect-model {shlex.quote(model)}' if model else '')+(f' --effort {shlex.quote(effort)}' if effort else '')
          +(f' --effort-quote {shlex.quote(effort_quote)}' if effort_quote else '')
          +(f' --model-quote {shlex.quote(model_quote)}' if model_quote else '')+(' --worktree' if worktree else '')+' --launch')
    return ('  start_session が「desktop アプリで打った指示からしか起こせない」 と断られたら (本人が Remote Control から操作中)、'
            ' 代わりにこの 1 行 = Remote Control つきの CLI の背景 session (本人のスマホの一覧に出る。 依頼元の子にはならない。'
            ' 依頼元と同じ account に載る = 依頼元が Remote Control に載っているときだけ使う):\n  '+line)


def title_fallback(root):
    """The board's `title_fallback` patterns (board.json, CONTRACT.md#title-fallback), compiled; [] when the board has
    none or the board.json cannot be read. A summary whose first clause matches one names a window or a role rather
    than the work (measured: a summary that began with the requesting window's own name gave the worker that name, and
    the worker sat in the app's list under a title that read as the requester's window)."""
    try: spec=bc.load(root).get('title_fallback')
    except Exception: return []
    out=[]
    for p in (spec.get('patterns') if isinstance(spec,dict) else None) or []:
        try: out.append(re.compile(p))
        except (re.error,TypeError): pass
    return out


def summary_title(summary, policy, fallback=()):
    """The worker window's title taken from the request's summary (its first clause), or '' for a restricted request:
    there the engine writes one fixed summary for every request ("Work requested."), so every window got the same title
    and the duplicate-spawn guard stopped the second worker sent to another role (measured). The caller then falls back
    to the role, which the event already carries (assignee), so the title shows nothing the board does not. Also ''
    when the first clause matches one of the board's fallback patterns (title_fallback): the caller then uses the role."""
    if policy=='encrypted-metadata-only': return ''
    head=re.split(r'[。:：(（]',summary or '')[0].strip()
    return '' if any(p.search(head) for p in fallback) else head


def title_line(args):
    """The one line that says the worker window's title before the start_session arguments (measured: the requester
    read the arguments, saw the title differ from the template, and started the worker anyway; the title then read as
    the requester's own window in the app's list)."""
    t=(args or {}).get('title') or ''
    return f'  窓の題 = {t} (要約の最初の句から。 仕事の名でなければ request / launch の --title で名指す)'


def desktop_plan(root, role, request_id, spec, expect, session, title=None, project=None, summary=None, detach=False, policy=None, effort=None, reason=None, worktree=False, source=None, effort_quote=None, model_quote=None, dialogue=False, stage='other'):
    """The desktop app's start_session arguments for a role's worker (the worker is listed in the app, unlike a
    background CLI session). The board cannot call the app: the requesting Claude session calls start_session with
    these arguments. Returns (arguments, file). Title = window_name.name: the work first, the model's family last
    (measured: a title that starts with tags is cut to the same prefix for every child in the app's list). The worker stays the requester's
    child, listed under it (the owner's choice of view: the workers sit under the session that sent them). Only with
    detach does the launch record ask the requester to detach it once its model is right, so that its turn ends stop
    reaching the requester; the requester does not relay a child's questions to the owner either way (relayed, they
    reached the owner twice, measured), and the board's watch carries submit and blocker."""
    model,effort=launch_settings(expect,session,effort)
    text=handoff_text(root,role,request_id,spec,model,effort,surface='desktop',project=project,policy=policy,reason=reason,worktree=worktree,source=source,dialogue=dialogue,stage=stage)
    write_outbox(root,request_id+'.handoff.txt',text)
    name=role[len('role-'):] if role.startswith('role-') else role
    if project and name.startswith(project+'-'): name=name[len(project)+1:]
    name=re.sub(r'[^a-z0-9-]+','-',name.lower()).strip('-')[:24].strip('-') or 'worker'
    head=(title or summary_title(summary,policy,title_fallback(root)) or name).strip()
    args={'initiation':'user_asked','context':'fresh','title':window_name.name(head,model),'name':name,'use_worktree':bool(worktree),
          'prompt':text,'background':(f'Board request {request_id} for role {role}, posted by session {(session or "")[:8]}. The request and its'
                                      ' spec are the task; report through the board (claim, a note at each milestone, submit). The requester'
                                      ' reviews the submission on the board.')}
    if worktree:
        # The app cuts the worktree from the folder the new session starts in = the requester's own folder unless `cwd`
        # names the repository (measured: a requester working in a folder that is not a git repository got no worktree,
        # and the worker would have begun writing in main's working tree). source_gate has made sure the source is one.
        top=bc.toplevel(source) if source else None
        if top: args['cwd']=str(top)
    if model: args['model']=model
    if effort: args['effort']=effort
    path=write_outbox(root,request_id+'.start_session.json',json.dumps(args,ensure_ascii=False,indent=1))
    write_launch_record(root,request_id,role=role,spec=spec,model=model,effort=effort,surface='desktop',title=args['title'],
                        name=name,requester=session,detach=bool(detach),**({'reason':reason} if reason else {}),
                        **({'effort_quote':effort_quote} if effort_quote else {}),**({'model_quote':model_quote} if model_quote else {}),
                        **({'worktree':True} if worktree else {}),**({'dialogue':dialogue} if dialogue else {}))
    return args,path


def claim_model_check(a):
    """Refuse a claim that does not match the request's launch record (the record is on the machine that posted the
    request; elsewhere nothing is checked): a claimant on another model tier (--model-ok = the requester or the owner
    accepted the model it runs), and a subagent (Agent tool) claiming a request launched for a desktop window, which the
    owner cannot see in the app's list (--subagent-ok = the requester or the owner accepted it; a request meant for a
    subagent is posted with --surface agent).

    The claimant: the session running this command (CLAUDE_CODE_SESSION_ID, else the native id at the head of
    --session-name), and inside it the transcript whose last tool call is this claim. A subagent shares its parent's
    session id and environment, so reading the session alone took the parent's model for the subagent's (measured)."""
    if a.command!='claim' or a.agent!='claude' or not a.request: return
    rec=launch_record(a.root,a.request) or {}
    want=rec.get('model') or ''
    if not want and rec.get('surface')!='desktop': return
    m=re.match(r'([0-9a-f]{8})(?![0-9a-z])',(a.session_name or '').strip())
    native=(os.environ.get('CLAUDE_CODE_SESSION_ID') or (m.group(1) if m else '')
            or (a.session if a.session and not a.session.startswith(('role-','resident-')) else ''))
    if not native: return
    try:
        sm=_session_model(); rows=[sm.describe(s) for s in sm.resolve(native)]
    except Exception: return
    if len(rows)!=1: return
    actor=None
    try:
        if hasattr(sm,'acting_transcript'): actor=sm.acting_transcript(rows[0]['sessionId'],[a.request,'claim'])
    except Exception: actor=None
    if actor and actor.get('subagent') and rec.get('surface')=='desktop' and not getattr(a,'subagent_ok',False):
        raise ValueError(f'claim refused: this claim runs in a subagent (Agent tool) of session {native[:8]}, but the request was launched for a'
                         ' desktop window the owner sees in the app\'s list. Say so to the requester in one line and end: the requester'
                         ' opens the worker with start_session (the arguments the request printed). If the requester or the owner chose a'
                         ' subagent for this request, claim again with --subagent-ok')
    if getattr(a,'model_ok',False) or not want: return
    got=(actor or {}).get('model') or rows[0].get('model') or rows[0].get('app_model') or ''
    if got and sm.tier(got)!=sm.tier(want):
        who=f'this subagent of {native[:8]}' if actor and actor.get('subagent') else f'this session ({native[:8]})'
        raise ValueError(f'claim refused: {who} runs {got}, the request was launched for {want}. Say so to the requester'
                         ' in one line and end the turn (it switches the model and sends go); if the requester or the owner said this'
                         ' model is fine, claim again with --model-ok')


def launch_cli_settings(rc_off, worktree=False):
    """The --settings JSON of a background worker ('' = none). Remote Control off (rc_off) and, unless the requester
    asked for a worktree, the worker edits the repository's own working tree: the CLI's background default refuses
    Edit/Write under the session's cwd until EnterWorktree, so a worker that had cd'd into the repository went into a
    worktree and pushed its work to that branch instead of main (measured). The setting has to ride on --settings: an
    environment variable on the launch line does not reach the job (measured)."""
    s=dict(LAUNCH_NO_REMOTE_CONTROL) if rc_off else {}
    if not worktree: s.update(LAUNCH_IN_PLACE)
    return json.dumps(s) if s else ''


UNLISTED_NOTE='  (この形の worker は、 Claude の app の左の一覧に出ない = 本人は進み具合を見られない)'


def launch_plan(root, role, request_id, spec, expect, session, project=None, policy=None, effort=None, reason=None, worktree=False, source=None, effort_quote=None, model_quote=None, dialogue=False, stage='other', background_quote=None):
    """The command that starts the addressed worker as a background CLI session with model, effort and config dir pinned.

    Returns (argv, env, shell line, hand-off file). Model = --expect-model, else the owner's default, else the
    requester's own model (the chip's old default); effort = --effort, else the owner's default, else the requester's; config dir =
    the owner's default (a logged-in account: measured, the default dir of one machine was not logged in and the
    banner showed usage billing). Remote Control is off for the worker's session unless LAUNCH_REMOTE_CONTROL_ENV=1:
    an account with remoteControlAtStartup otherwise lists every worker on the desktop app's Remote Control shelf,
    which reads as work sent to another machine (measured). The worker works in the repository's own working tree
    unless worktree (launch_cli_settings). The board does not start the worker itself unless --launch is given: the
    requester's shell does, with the hand-off text read from the file."""
    model,effort=launch_settings(expect,session,effort)
    cfg=os.path.expanduser((os.environ.get(LAUNCH_CONFIG_DIR_ENV) or '').strip())
    text=handoff_text(root,role,request_id,spec,model,effort,project=project,policy=policy,reason=reason,worktree=worktree,source=source,dialogue=dialogue,stage=stage)
    path=write_outbox(root,request_id+'.handoff.txt',text)
    write_launch_record(root,request_id,role=role,spec=spec,model=model,effort=effort,surface='background',requester=session,
                        **({'reason':reason} if reason else {}),**({'effort_quote':effort_quote} if effort_quote else {}),
                        **({'model_quote':model_quote} if model_quote else {}),**({'worktree':True} if worktree else {}),
                        **({'background_quote':background_quote} if background_quote else {}),
                        **({'dialogue':dialogue} if dialogue else {}))
    cli=os.environ.get(LAUNCH_CLI_ENV) or 'claude'
    rc_off=os.environ.get(LAUNCH_REMOTE_CONTROL_ENV,'').strip() not in ('1','follow')
    settings=launch_cli_settings(rc_off,worktree)
    argv=([cli,'--bg']+(['--model',model] if model else [])+(['--effort',effort] if effort else [])
          +(['--settings',settings] if settings else [])+[text])
    env=dict(os.environ); env.pop('CLAUDECODE',None)
    if cfg: env['CLAUDE_CONFIG_DIR']=cfg
    line=((f'CLAUDE_CONFIG_DIR={shlex.quote(cfg)} ' if cfg else '')+shlex.quote(cli)+' --bg'+(f' --model {shlex.quote(model)}' if model else '')
          +(f' --effort {shlex.quote(effort)}' if effort else '')+(f' --settings {shlex.quote(settings)}' if settings else '')
          +f' "$(cat {shlex.quote(str(path))})"')
    return argv,env,line,path


DIALOGUE_NAME=re.compile(r'dialogue|対話係|対話役',re.I)


def dialogue_gate(dialogue, surface, worktree, codex=False):
    """Refuse the combinations a research dialogue window cannot have: a worktree (the window writes no repository
    file), a subagent (the owner cannot talk to it) and a Codex role (its hand-off is not this one; Codex dialogue
    windows follow the owner layer's Codex launch)."""
    if not dialogue: return
    if codex: raise ValueError('--dialogue は Claude の役割への依頼だけ (Codex の対話係の起動文はこの印を読まない)。'
                               ' Codex の対話係は印を外して出し、 渡し先と完了条件は依頼書 (spec) に書く。 印が無いと掲示板は'
                               '書記係を先に立てない = 依頼元が係を自分で立ててから対話係に係の id を知らせる'
                               ' (立て方 = claude-config multi-session-coordination.md#research-dialogue-setup。 実測: 断られた'
                               '指揮所が印だけ外して出し直し、 係を立てずに file と Git の仕事を自分の窓でした)')
    if worktree: raise ValueError('--dialogue と --worktree は一緒に使わない (対話係の窓は repo の file を書かない)')
    if surface=='agent': raise ValueError('--dialogue は --surface desktop か background (subagent の窓に本人は話しかけられない)')


def dialogue_name_note(dialogue, *names):
    """One line when the role, title or summary reads like a research dialogue window but the request has no --dialogue:
    the board decides from the flag (a name says nothing reliable), so the line only points at it."""
    if dialogue or not any(DIALOGUE_NAME.search(str(x or '')) for x in names): return ''
    return ('ℹ️ 役の名・題・要約が対話係に見えるが --dialogue が無い = 起動の文に commit・push の行が入る。'
            ' 研究の対話係の窓なら --dialogue を付けて出し直す (CONTRACT.md#dialogue-worker-handoff)')


def launch_surface(a, audience, cfg=None):
    """How a request's Claude worker starts: `desktop` / `card` / `background` / `agent`. Default: on a board that starts
    its workers where the owner sees them (`launch_visible`), a requester that cannot open a Claude window (its
    card_agents, e.g. a Codex window) leaves it to a card; on an owner board a desktop requester gets the desktop
    arguments (the owner sees that worker in the app; a background CLI session is listed nowhere), whatever entry path
    called the engine (measured: a session that called the engine directly skipped the forwarder's wiring and got the
    CLI line). Others get the CLI line."""
    v=visible_launch(cfg if cfg is not None else bc.load(a.root))
    if not getattr(a,'surface',None) and v and (getattr(a,'agent',None) or '').lower() in v[0]: return 'card'
    desktop_requester=os.environ.get('CLAUDE_CODE_ENTRYPOINT')=='claude-desktop'
    return (getattr(a,'surface',None) or os.environ.get(LAUNCH_SURFACE_ENV)
            or ('desktop' if audience=='owner' and desktop_requester else 'background')).strip()


def card_plan(root, request_id, args):
    """The start_session arguments of a worker the owner opens by pressing a card: the desktop arguments, proposed."""
    args=dict(args,initiation='own_initiative')
    return args,write_outbox(root,request_id+'.start_session.json',json.dumps(args,ensure_ascii=False,indent=1))


def card_lines(root, request_id, args, path, agent):
    """What a request opened by a card prints (CONTRACT.md#card-surface). Only a Claude desktop session can put the card
    up; a Codex window gets the line that session runs, and starts nothing itself (measured: a Codex window's requests
    opened Claude workers as background CLI sessions, and one the owner could not see stayed unclaimed for days)."""
    if agent=='claude':
        return ('→ 本人が押すと始まる card の引数 (initiation = own_initiative)。 この session の start_session にそのまま渡す。'
                f' 引数 = {path} (全文が下):\n  '+json.dumps(args,ensure_ascii=False)+'\n'+CARD_NOTE)
    line=(f'python3 {shlex.quote(str(ENGINE/"board.py"))} launch --root {shlex.quote(str(root))} --agent claude'
          f' --session "$CLAUDE_CODE_SESSION_ID" --request {request_id} --surface card')
    return ('→ 受け手 (Claude の worker) は、 本人が押すと始まる card で起こす = この窓からは起こさない (見えない起動もしない)。'
            ' card を出すのは Claude の desktop の窓: 役割の番の依頼を拾う係の窓が居れば、 その窓が掲示板から拾って出す。'
            f' 居なければ、 本人が開いた Claude の窓で次の 1 行:\n  {line}\n'
            '  この窓では、 本人に「Claude の仕事を 1 件頼んだ。 Claude の窓に出る card を押すと始まる」 と 1 行伝えて、 結果は掲示板で待つ')


def announce_launch(a, ev, audience):
    """For a request addressed to a Claude role: write the hand-off file, print the launch line, return (argv, env);
    None otherwise. Printed on --preview too (the command is part of what the requester reviews before posting)."""
    if is_codex_role_request(a): return codex_announce(a,ev,audience)
    if a.command!='request' or a.to!='claude' or not (a.to_session or '').startswith('role-'): return None
    dialogue=bool(getattr(a,'dialogue',False))
    dnote=dialogue_name_note(dialogue,a.to_session,getattr(a,'title',None),ev.get('summary'))
    if dialogue: dialogue=dialogue_desk_in(ev.get('details')) or True   # the desk's role id travels in `dialogue` (handoff_text)
    if dnote: print(dnote)
    note=premium_note(*launch_settings(a.expect_model,a.session,a.effort),getattr(a,'reason',None))
    if note: print(note)
    surface=launch_surface(a,audience)
    if surface=='agent':
        # Work the owner does not watch, run as the requester's own subagent: no window to open, so only the record
        # (the claim check compares the subagent's model with it) and the hand-off text the Agent tool's prompt carries.
        model,effort=launch_settings(a.expect_model,a.session,a.effort)
        text=handoff_text(a.root,a.to_session,ev['event_id'],handoff_spec(a),model,effort,project=a.project,policy=a.policy,reason=a.reason,source=a.source,dialogue=dialogue,stage=request_stage(ev.get('details')))
        hpath=write_outbox(a.root,ev['event_id']+'.handoff.txt',text)
        write_launch_record(a.root,ev['event_id'],role=a.to_session,spec=handoff_spec(a),model=model,effort=effort,surface='agent',requester=a.session,
                            **({'reason':a.reason} if a.reason else {}),**({'effort_quote':a.effort_quote} if a.effort_quote else {}),
                            **({'model_quote':a.model_quote} if a.model_quote else {}))
        print(f'→ 受け手は依頼元の Agent tool (subagent) で起こす = app の一覧に出ず、 自分で締めを回さない'
              ' (結果を依頼元がそのまま使う小さな調べもの・照合・検算だけ)。'
              f' model {model or "?"} / effort {effort or "?"} を Agent の引数に、 prompt は hand-off 文 = {hpath}。'
              ' 本人が見る・話しかける worker と、 成果物と知見が残る仕事 (方針・実装・RCA・規則の追記) は --surface desktop で出し直す'
              ' (claude-config conventions/multi-session-coordination.md#self-closing-delegate)')
        return None
    if surface=='card':
        args,_=desktop_plan(a.root,a.to_session,ev['event_id'],handoff_spec(a),a.expect_model,a.session,
                            title=getattr(a,'title',None),project=a.project,summary=ev.get('summary'),detach=bool(getattr(a,'detach',False)),policy=a.policy,
                            effort=a.effort,reason=a.reason,worktree=getattr(a,'worktree',False),source=a.source,effort_quote=a.effort_quote,
                            model_quote=a.model_quote,dialogue=dialogue,stage=request_stage(ev.get('details')))
        args,spath=card_plan(a.root,ev['event_id'],args)
        print(title_line(args)); print(card_lines(a.root,ev['event_id'],args,spath,a.agent))
        return None
    if surface=='desktop':
        # The worker the owner wants to watch: a desktop session is listed in the app (a background CLI session with
        # Remote Control off is listed nowhere, and with it on it sits on the shelf shared with other machines = measured).
        detach=bool(getattr(a,'detach',False))
        args,spath=desktop_plan(a.root,a.to_session,ev['event_id'],handoff_spec(a),a.expect_model,a.session,
                                title=getattr(a,'title',None),project=a.project,summary=ev.get('summary'),detach=detach,policy=a.policy,effort=a.effort,reason=a.reason,
                                worktree=getattr(a,'worktree',False),source=a.source,effort_quote=a.effort_quote,model_quote=a.model_quote,dialogue=dialogue,
                                stage=request_stage(ev.get('details')))
        sm_cli=ENGINE.parent.parent/'claude-config'/'scripts'/'session-model.py'
        want=' / '.join(x for x in (args.get('model'),('effort '+args['effort']) if args.get('effort') else '') if x)
        cap=effort_cap_note(args.get('effort'))   # said before the arguments: the start lowers it without a word
        if cap: print(cap.strip())
        print(title_line(args))
        print(f'→ 受け手を desktop app の session として起こす (本人の左の一覧に出る)。 起こすのは依頼元の Claude の start_session'
              f' (この shell からは起こせない)。 引数 = {spath} (全文が下):\n  '+json.dumps(args,ensure_ascii=False))
        # The requester may be unable to call start_session (a Codex thread, a terminal), and the owner may open the
        # window by hand: the text to paste is then the hand-off itself, which makes the pasted window the worker.
        # Measured: with only the start_session route printed, a requester wrote its own text telling the pasted
        # window to start another one, and two windows ran for a request meant for one.
        print(f'  本人が手で窓を開いて貼るとき (依頼元が start_session を呼べない = Codex・terminal): 窓を {want or "頼んだ model・effort"} で開き、'
              f' {outbox_dir(a.root)/(ev["event_id"]+".handoff.txt")} の中身をそのまま貼る = 貼られた窓が worker になる。'
              ' 別の窓を起こさせる文を作って渡さない (窓が 2 つになる)')
        print(f'  起こした後: python3 {sm_cli} <返りの local_…> で app の記録が {want or "頼んだ値"} かを読む。'
              ' start_session は呼び元より高い model と effort の指定を黙って捨てる (実測)。 違えば:'+after_start_fix(args)
              +' 本人に「起きた」 と言うのは記録が合ってから'
              +('。 記録が合ったら detach_session(<local_…>) = 一覧の上の段に独立させる (--detach の指定。 子の turn の終わりの知らせが'
                ' 依頼元に来なくなる。 提出と blocker は掲示板の watch で届く)' if detach else STAY_NESTED))
        print(CARD_NOTE)
        print(remote_control_fallback(a.root,ev['event_id'],a.session,args.get('model'),args.get('effort'),getattr(a,'worktree',False),a.effort_quote,a.model_quote))
        if getattr(a,'launch',False): print('  (--launch は CLI の起動だけ = desktop の session は依頼元が start_session で起こす)')
        return None
    # A role names a window nobody has opened: print the command that opens it with model, effort and account
    # pinned (measured: the chip opens on the parent's model, and a pasted hand-off ran on whatever the window had).
    argv,env,line,hpath=launch_plan(a.root,a.to_session,ev['event_id'],handoff_spec(a),a.expect_model,a.session,project=a.project,policy=a.policy,effort=a.effort,reason=a.reason,
                                    worktree=getattr(a,'worktree',False),source=a.source,effort_quote=a.effort_quote,model_quote=a.model_quote,dialogue=dialogue,
                                    stage=request_stage(ev.get('details')),background_quote=getattr(a,'background_quote',None))
    if audience=='owner':
        print(f'→ 受け手を起こす (model・effort・account を固定、 貼り付け不要。 依頼元の shell でそのまま):\n  {line}')
    else:
        # The board cannot tell whose side a role is on; a collaborator opens theirs in their own environment.
        print(f'→ 受け手を起こす 1 行 (共同研究者も読む掲示板: 役割が依頼元の側のときだけ依頼元の shell で。'
              f' 相手の側の役割は相手が自分の環境で開く):\n  {line}')
    print(f'  (hand-off 文 = {hpath}。 desktop の窓で steer したいときだけ chip、 その文面もこの file)')
    if os.environ.get(LAUNCH_REMOTE_CONTROL_ENV,'').strip()!='follow': print(UNLISTED_NOTE)
    return argv,env


def is_codex_role_request(a):
    return a.command=='request' and a.to=='codex' and (a.to_session or '').startswith('role-')


def this_host():
    return socket.gethostname().split('.')[0]


def same_host(x, y):
    n=lambda h: (h or '').strip().lower().split('@')[-1].split('.')[0]
    return bool(n(x)) and n(x)==n(y)


def codex_defaults():
    """(model, effort) from Codex's own config (top-level keys of $CODEX_HOME/config.toml), '' when absent."""
    home=Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex'); got={}
    try:
        for line in (home/'config.toml').read_text(encoding='utf-8').splitlines():
            s=line.strip()
            if s.startswith('['): break
            m=re.match(r'(model|model_reasoning_effort)\s*=\s*"([^"]+)"',s)
            if m: got[m.group(1)]=m.group(2)
    except OSError: pass
    return got.get('model',''),got.get('model_reasoning_effort','')


def codex_default_effort(cfg, own):
    """The effort a Codex role's worker starts on when the request names none: `own` = this machine's default
    (AGENT_BOARD_CODEX_EFFORT, else Codex's config.toml), raised to the board's `launch_effort_floor` when it is lower
    or unset. Without the raise a request that named no effort got whatever the requesting machine's config.toml held
    (measured: one held `low`), while a Claude role on the same board never started below the floor. An effort the
    request names is used as given: the floor's refusal is for Claude roles (check_effort_floor)."""
    own=(own or '').strip().lower(); floor=(cfg.get('launch_effort_floor') or {}).get('effort')
    if floor not in EFFORTS: return own
    scale=('','minimal')+tuple(EFFORTS)   # Codex has one level below ours; an unknown level is left alone
    return floor if own in scale and scale.index(own)<scale.index(floor) else own


CODEX_SLUG=re.compile(r'^gpt-(\d+(?:\.\d+)*)-([a-z]+)$')
CODEX_FAMILY_WORD=re.compile(r'^[a-z]+$')


def codex_family(model):
    """'gpt-6.2-astra' → 'astra'; '' for another shape."""
    m=CODEX_SLUG.match((model or '').strip().lower())
    return m.group(2) if m else ''


def codex_best_model(family, effort=None):
    """The newest listed version of a Codex family on this machine (the launcher's best-model), or raises with its
    reason: an unknown one stops the request instead of guessing an id (an old id starts the worker a version behind,
    and its step 0 stopped it when the app's default later moved to the newer one = measured)."""
    try:
        command=[sys.executable,str(codex_launcher()),'best-model','--family',family]
        if effort: command+=['--effort',effort]
        p=subprocess.run(command,capture_output=True,text=True,timeout=30)
    except Exception as ex:
        raise ValueError(f'Codex の系統 {family} の最新の版を引けない ({ex.__class__.__name__}) = 起こさない。 --expect-model に版つきの id を書いて出し直す')
    got=(p.stdout or '').strip().splitlines()
    if p.returncode!=0 or not got:
        why=(p.stderr or '').strip()[-300:] or f'exit {p.returncode}'
        raise ValueError(f'Codex の系統 {family} の最新の版が分からない ({why}) = 起こさない。 --expect-model に版つきの id を書いて出し直す')
    return got[-1].strip()


def resolve_codex_model(model, host):
    """A family word ('astra', 'sol') → the newest listed version, looked up when this machine is the launch host; for
    another machine the word stays in the request and that machine's `launch` resolves it from its own list. A versioned
    id stays as it is (named by the owner or the requester)."""
    m=(model or '').strip()
    if m and CODEX_FAMILY_WORD.match(m.lower()) and same_host(host,this_host()):
        return codex_best_model(m.lower())
    return m


CODEX_WORK_FAMILY={'chore':'sol','physics':'astra'}


def codex_model_intent(work, model, quote):
    """Record selection intent independently of the list on the machine filing the request."""
    family=CODEX_WORK_FAMILY[work]
    model=(model or '').strip().lower()
    if quote:
        slug=CODEX_SLUG.fullmatch(model)
        words=quote.lower()
        named=slug and (re.search(r'(?<![a-z0-9.-])'+re.escape(model)+r'(?![a-z0-9.-])',words) or (
            re.search(r'(?<![a-z])'+slug[2]+r'(?![a-z])',words) and
            re.search(r'(?<![\d.])'+re.escape(slug[1])+r'(?![\d.])',words)))
        if not named:
            raise ValueError('--model-quote must name the exact version supplied with --expect-model')
        return {'work':work,'model-mode':'exact','model':model}
    if model and model!=family and codex_family(model)!=family:
        raise ValueError(f'Codex の {work} は {family}。 --codex-work と --expect-model を照合するか、本人の版指定を --model-quote に記録する')
    return {'work':work,'model-mode':'latest','model':family}


def codex_owner_turns(session):
    """What the owner typed in the Codex window that runs this command, oldest first (the reader the owner approval
    gates use). Raises when the window is not the requester's or its record cannot be read."""
    sid=os.environ.get('CODEX_THREAD_ID')
    if not sid or sid!=session:
        raise ValueError('Codex の現在の窓と依頼元が一致しない')
    from importlib.machinery import SourceFileLoader
    path=codex_launcher().parent/'manuscript-claim-guard.py'
    spec=importlib.util.spec_from_loader('codex_quote_guard',SourceFileLoader('codex_quote_guard',str(path)))
    guard=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=guard
    spec.loader.exec_module(guard)
    path=guard.find_transcript('codex',sid)
    return [t[1].strip() for t in guard.user_messages(path)] if path else []


def check_codex_model_quote(a):
    """Use the same native human-message readers as the owner approval gates."""
    quote=a.model_quote
    if not quote: return
    try:
        if a.agent=='claude':
            proof=_owner_turn().find_quote(requester_transcript(a.agent,a.session),quote)
            verified=proof['found'] and proof['in_latest']
        elif a.agent=='codex':
            turns=codex_owner_turns(a.session)
            verified=bool(turns and quote==turns[-1])
        else:
            verified=False
    except Exception:
        verified=False
    if not verified:
        raise ValueError('本人が今回の依頼で指定した版を確認できない。 --model-quote に本人の発言全体をそのまま渡す')


def codex_request_model(a):
    """The model a request to a Codex role starts its worker on, as the request will record it: the reviewed intent on a
    board with codex_model_policy (codex_fields, already worked out by then), else --expect-model, the owner's
    AGENT_BOARD_CODEX_MODEL, Codex's own config.toml, and --codex-work's family when nothing names a model."""
    if getattr(a,'_codex_model_policy',False): return codex_fields(a).get('model','')
    m=(a.expect_model or os.environ.get(CODEX_MODEL_ENV) or codex_defaults()[0] or '').strip()
    if not m and getattr(a,'codex_work',None): m=CODEX_WORK_FAMILY[a.codex_work]
    return m


def check_codex_project_model(cfg, a, project, model):
    """A Codex role's worker for a project listed in launch_model_by_project (kind 'codex') on a family the project does
    not list is refused in one line naming the rule, before anything is posted (request) or started (launch), unless
    --model-quote carries the owner's own words of this request (check_codex_model_quote: the same readers as the owner
    approval gates). A model whose family cannot be read is not checked; a project or board without the field changes
    nothing (CONTRACT.md#launch-model-by-project)."""
    own=project_model_allow(cfg,project,'codex')
    m=(model or '').strip().lower()
    fam=m if CODEX_FAMILY_WORD.fullmatch(m) else codex_family(m)
    if not own or not fam or fam in own[0]: return
    fams,rule=own
    head=f"Codex の worker の系統 {fam} ({model}) はこの掲示板が project {project} の依頼で起こす系統 ({' / '.join(fams)}) に無い"
    q=' '.join((a.model_quote or '').split())
    if not q:
        raise ValueError(f"{head} = 起こさない (規則 = {rule})。 --expect-model {fams[0]} で出し直す。"
                         " 本人がこの依頼でこの系統を名指したときだけ --model-quote '<本人の発言そのまま>' を付けて通す")
    try: check_codex_model_quote(a)
    except ValueError as ex: raise ValueError(f"{head}。 {ex} = 起こさない (規則 = {rule})") from None
    print(f"ℹ️ project {project} の依頼で {fam} の Codex を起こす = 本人の名指し「{q}」 (本人の最後の入力の中の発言と照らした)")


def codex_resume_intent(fields, work=None, model=None, quote=None):
    """An old concrete launch slug has no provenance. Reclassify it before it can be used again."""
    if fields.get('model-mode'):
        if work or model or quote:
            raise ValueError('記録済みの Codex モデル方針を変える場合は、依頼元が新しい依頼に記録する')
        intent={key:fields.get(key) for key in ('work','model-mode','model')}
        mode, value=intent['model-mode'],intent['model'] or ''
        if intent['work'] in CODEX_WORK_FAMILY and (
            (mode=='latest' and value==CODEX_WORK_FAMILY[intent['work']]) or
            (mode=='exact' and CODEX_SLUG.fullmatch(value))):
            return intent
        raise ValueError('記録された Codex モデル方針が不完全 = 起動・再開しない')
    if not work:
        raise ValueError('旧 Codex 依頼の仕事の区分と版の指定元が未記録。依頼元が --codex-work chore または physics で再照合する')
    return codex_model_intent(work,model,quote)


def codex_launch_fields(fields):
    f=dict(fields)
    if f.get('model-mode'):
        f['model-selector']=f['model']
        if f['model-mode']=='latest' and same_host(f['host'],this_host()):
            f['model']=codex_best_model(f['model'],f.get('effort'))
    else:
        f['model']=resolve_codex_model(f.get('model'),f['host'])
    return f


def codex_app_setting(root, host, key):
    """(the board whose settings say it, the setting `key` that holds on `host`) for the owner's own Codex app, or None.
    A board shared with collaborators cannot carry it (board_config refuses: it names things in one person's app), so
    the owner board checked out beside it speaks for a worker started here; two owner boards that both do = none."""
    cfg=bc.load(root)
    boards=[(Path(root),cfg)] if cfg.get('audience')=='owner' else [(b['root'],b['config']) for b in bc.discover(bc.workspace(root))
                                                                     if b['config'] and b['config'].get('audience')=='owner']
    found=[(r,c[key]) for r,c in boards if c.get(key) and (not c[key].get('hosts') or any(same_host(h,host) for h in c[key]['hosts']))]
    return found[0] if len(found)==1 else None


def codex_app_project(root, host):
    """The app's local project a Codex worker started on `host` opens under (`codex_app_project`), or None."""
    found=codex_app_setting(root,host,'codex_app_project')
    return found and found[1].get('name')


def codex_work_dirs(root, f, project):
    """(the directory the worker works in, the other checkouts it writes) for a window that opens in the app project's
    folder. --launch-cwd names the work directory; without it (the workspace) it is the request's write targets, else the
    project's own checkout when the worker writes it, and the checkout of every `.git` the request names as a write root
    (measured on past requests: a second repository was often named by its `.git` alone, which worked while the whole
    workspace was writable). With --launch-cwd nothing is added: that window could not write a second checkout before
    either. A read-only request gets no checkout: the workspace is returned, and the launcher keeps the project folder
    itself read-only."""
    cwd=Path(f['cwd']).expanduser().resolve(); workspace=touch_base(root).resolve()
    if cwd!=workspace: return cwd,[]
    targets=git_delivery_targets(f)
    if targets: dirs=[path.resolve() for mode,path in targets if mode!='read-only']
    else: dirs=[(workspace/project).resolve()] if project and git_delivery_mode(f)!='read-only' else []
    dirs+=[Path(r).expanduser().resolve().parent for r in f.get('writable-root') or [] if Path(r).name=='.git']
    dirs=[d for d in dict.fromkeys(dirs) if d.is_dir() and d!=workspace]
    return (dirs[0],dirs[1:]) if dirs else (workspace,[])


def codex_fields(a):
    """How a Codex role's worker starts (CONTRACT.md#codex-worker-launch): the machine, model, effort, working directory
    and surface. Written into the request's `details` (one `launch-<key>: <value>` line each), so a session on another
    machine reads the same values and the launch host is on record before anything starts. A family word as the model
    is resolved to its newest listed version here when this machine starts the worker (resolve_codex_model)."""
    if getattr(a,'_codex_fields',None): return a._codex_fields
    dm,de=codex_defaults()
    cwd=os.path.abspath(os.path.expanduser(a.launch_cwd or str(bc.workspace(a.root))))
    host=a.launch_host or this_host()
    governed=getattr(a,'_codex_model_policy',False)
    f={'host':host,
       'model':(a.expect_model or os.environ.get(CODEX_MODEL_ENV) or dm or '').strip(),
       'effort':(a.effort or codex_default_effort(bc.load(a.root),os.environ.get(CODEX_EFFORT_ENV) or de)).strip(),
       'cwd':home_tilde(cwd),
       'surface':a.surface if a.surface in ('background','agent') else 'codex-app'}
    if governed:
        f.update(codex_model_intent(a.codex_work or 'chore',a.expect_model,a.model_quote))
        f['effort']=a.effort or 'xhigh'
    elif a.surface!='agent':
        f['model']=resolve_codex_model(f['model'],host)
    roots=[home_tilde(r) for r in getattr(a,'launch_writable_root',None) or []]
    if roots: f['writable-root']=roots   # dirs outside cwd the worker writes: an unattended thread cannot be given one later
    if getattr(a,'git_target',None): f['git-target']=a.git_target
    if getattr(a,'title',None): f['title']=' '.join(a.title.split())   # the thread's name in the app (measured: --title was ignored)
    if f['surface']=='codex-app' and codex_app_project(a.root,host): f['app-project']=codex_app_project(a.root,host)
    if getattr(a,'listed',False): f['listed']='yes'
    if a.surface=='background': f['headless-reason']=' '.join((a.headless_reason or '').split())
    if a.surface=='agent':
        if not governed: f.update(model=(a.expect_model or '').strip(),effort=(a.effort or '').strip())
        f['same-turn-reason']=' '.join((a.reason or '').split())
    a._codex_fields=f
    return f


def home_tilde(path):
    """A path under the home directory written from `~`, so a machine with another home reads the same place."""
    home=str(Path.home())
    return '~'+path[len(home):] if path==home or path.startswith(home+os.sep) else path


CODEX_LIST_KEYS=frozenset({'writable-root','git-target'})
GIT_DELIVERY_MODES=('worker','requester','read-only')


def codex_details(f):
    """The request's `launch-<key>: <value>` lines; a list value (the writable roots) gives one line per item."""
    return '\n'.join(f'launch-{k}: {x}' for k,v in f.items() if k!='app-project'   # the launching machine reads the board's setting
                     for x in (v if isinstance(v,list) else [v]) if x)


def parse_codex_details(text):
    f={}
    for m in re.finditer(r'(?m)^launch-([a-z-]+):[ \t]*(.*)$',text or ''):
        k,v=m.group(1),m.group(2).strip()
        if k in CODEX_LIST_KEYS:
            if v: f.setdefault(k,[]).append(v)
        else: f[k]=v
    return f


def normalize_writable_roots(roots, check_exists=True):
    """`--launch-writable-root` values as absolute paths (`~` expanded; a relative path is taken from the current
    directory), each once. Refused: a value a `details` line cannot carry back (a line break, or space at either end);
    `/`, the home directory or a directory above it (the sandbox would bound nothing); and, when this machine starts
    the worker (check_exists), a path that is not an existing directory, so the request says so before anything
    starts instead of the worker stopping at its first write there. A repository's `.git` stays read-only inside a
    writable root unless the git dir is named as a root too (claude-config codex-desktop-triage.md
    #sandbox-git-dir-readonly): it is not added here, since a writable git dir lets the sandboxed worker change hooks
    that later run outside the sandbox."""
    out=[]; home=os.path.realpath(str(Path.home()))
    for raw in roots:
        r=str(raw)
        if not r.strip() or r!=r.strip() or any(c in r for c in '\r\n'):
            raise ValueError(f'--launch-writable-root {r!r}: 空・前後の空白・改行を含む path は details の行で運べない')
        p=os.path.abspath(os.path.expanduser(r)); rp=os.path.realpath(p)
        if rp==os.sep or rp==home or home.startswith(rp.rstrip(os.sep)+os.sep):
            raise ValueError(f'--launch-writable-root {r}: / ・home・その上の dir は渡さない (sandbox が何も囲わなくなる) = 書く dir だけを名指す')
        if check_exists and not os.path.isdir(p):
            raise ValueError(f'--launch-writable-root {r}: この機械に dir が無い ({p}) = 作ってから出し直すか、 path を直す')
        if p not in out: out.append(p)
    return out


def git_delivery_mode(fields):
    mode=fields.get('git-delivery','read-only' if fields.get('surface')=='agent' else 'worker')
    if mode not in GIT_DELIVERY_MODES:
        raise ValueError(f'Unknown Git delivery mode {mode!r}. Ask the requester to correct this request.')
    return mode


def git_delivery_targets(fields):
    targets = []
    seen = set()
    for entry in fields.get('git-target', ()):
        mode, _, source = entry.partition(' ')
        if (mode not in GIT_DELIVERY_MODES or not source or source != source.strip()
                or any(c in source for c in '\r\n')):
            raise ValueError('Git target requires a delivery mode and one absolute worktree directory.')
        path = Path(source).expanduser()
        if not path.is_absolute():
            raise ValueError(f'Git target requires an absolute worktree directory: {source}')
        resolved = path.resolve()
        if resolved in seen:
            raise ValueError(f'Git target was declared more than once: {source}')
        seen.add(resolved)
        targets.append((mode, path))
    return targets


def git_delivery_instructions(fields):
    targets = git_delivery_targets(fields)
    if not targets:
        return git_delivery_handoff(git_delivery_mode(fields))
    preflight = ['python3', str((ENGINE/'board.py').resolve()), 'git-preflight']
    lines = ['Git delivery for this request, by worktree:']
    for mode, worktree in targets:
        lines.append(f'  {worktree}: {mode}')
        preflight.extend(('--git-target', mode, str(worktree)))
    lines.append(f'Before editing run `{shlex.join(preflight)}` in the actual worker window, including on reassignment.')
    lines.append('For each worker target, run a live git ls-remote for its destination and verify the branch in that worktree. '
                 'For each requester target, verify the worker can edit and the named requester can deliver from its own window.')
    lines.append('If a target is added or a check fails, pause that target. Report the worktree, missing write path or remote error, '
                 'and arrange an authorized assignment or delivery path before editing it.')
    return '\n'.join(lines)


def git_delivery_handoff(mode):
    lead=f'Git delivery for this request: {mode}. '
    if mode=='read-only':
        return lead+'Keep the project checkout read-only. If the spec asks for a repository file, stop and ask the requester to reconcile the assignment.'
    if mode=='requester':
        return (lead+'The requester explicitly owns commit and push for this request. Verify worktree write access in this turn, '
                'then prepare and verify the named files and report their location and pending delivery.')
    preflight=shlex.quote(str((ENGINE/'board.py').resolve()))
    return (lead+'The worker verifies, commits and pushes, and the requester reviews. Before editing, run '
            f'`python3 {preflight} git-preflight --source <actual worktree root>` in the executing sandbox and '
            'check the destination with a live `git ls-remote`. A matching local or cached head cannot verify access. '
            'If the checks fail, stop before editing and send the requester a blocker with the missing paths or remote error.')


def git_worktree(path):
    result=run(path,'rev-parse','--path-format=absolute','--show-toplevel','--git-dir','--git-common-dir',check=False)
    paths=os.fsdecode(result.stdout).splitlines()
    if result.returncode or len(paths)!=3 or not all(os.path.isabs(p) for p in paths):
        raise ValueError(f'Cannot resolve the worktree and Git directories at {path}.')
    return tuple(Path(p).resolve() for p in paths)


def codex_git_launch_check(root, fields, project, policy):
    """Validate the request's declared write roots on the host that would launch it."""
    if policy!='ordinary' or not same_host(fields['host'],this_host()):
        return
    targets=git_delivery_targets(fields)
    mode=git_delivery_mode(fields)
    if not targets and mode=='read-only': return
    workspace=touch_base(root).resolve()
    cwd=Path(fields['cwd']).expanduser().resolve()
    if not cwd.is_dir():
        raise ValueError(f'Git delivery {mode}: launch directory is missing on this host: {cwd}')
    roots={Path(p).expanduser().resolve() for p in fields.get('writable-root',[])}
    failures=[]
    for mode, checkout in targets or [(mode, workspace/project if cwd==workspace else cwd)]:
        if mode=='read-only': continue
        try:
            worktree,*git_dirs=git_worktree(checkout)
            if (targets or cwd==workspace) and worktree!=checkout.resolve():
                raise ValueError(f'{checkout} does not name a Git worktree root.')
        except ValueError as exc:
            option = '--git-target' if targets else '--launch-cwd'
            failures.append(f'Git delivery {mode}: {exc} Requester: name the worktree with {option}.')
            continue
        missing=[]
        if not any(worktree.is_relative_to(p) for p in roots|{cwd}):
            missing.append(f'worktree {shlex.quote(str(worktree))}')
        if mode=='worker':
            missing.extend(f'Git directory {shlex.quote(str(p))}' for p in dict.fromkeys(git_dirs) if p not in roots)
        if missing:
            label = f' ({worktree})' if targets else ''
            failures.append(f'Git delivery {mode}{label}: missing write roots for '+', '.join(missing)
                            +'. Requester: name these directories with --launch-writable-root and submit a corrected request.')
    if failures: raise ValueError(' '.join(failures))


def git_preflight(source, mode='worker'):
    """Probe actual local writes in the executing turn without changing tracked files or Git refs."""
    worktree,*git_dirs=git_worktree(source)
    if worktree!=source.resolve():
        raise ValueError(f'--source must be the actual worktree root: {worktree}')
    if mode=='read-only':
        print(f'Read-only target: {worktree}')
        return
    paths=dict.fromkeys((worktree,*git_dirs) if mode=='worker' else (worktree,))
    failures=[]
    for path in paths:
        try:
            with tempfile.NamedTemporaryFile(dir=path,prefix='.board-git-preflight-') as probe:
                probe.write(b'write check\n')
                probe.flush()
        except OSError as exc:
            failures.append(f'{path}: {exc.strerror or exc}')
    if failures:
        raise ValueError(f'Git delivery {mode}: cannot write '+', '.join(failures))
    print('Writable in this turn: '+', '.join(str(p) for p in paths))
    if mode=='worker': print('Check the destination with a live git ls-remote before editing.')
    else: print('Requester verifies Git delivery from their executing window.')


def codex_handoff_text(root, role, request_id, spec, f, project=None, policy=None, source=None):
    """What a Codex worker thread starts from: the Codex counterpart of handoff_text. Step 0 reads this thread's own
    model and effort from Codex's local record (the launcher pins them; a text pasted into a window opened by hand runs
    on whatever that window has). The Codex app runs the thread, so the owner may watch it and talk to it there, but the
    requester reads the board: questions for the requester go to the board as a blocker. Board commands run one at a
    time with their values typed out: the app's sandbox has no network, and the Codex rule that runs the board's commands
    outside it matches a plain lone command only (measured: a push chained after another command with `;` stayed
    sandboxed, and so did a claim whose --session-name used `${CODEX_THREAD_ID:0:8}`; the same worker's plain `inbox
    --sync` and `note` reached the board)."""
    eng=Path(__file__).resolve(); launcher=codex_launcher(); m,e=f.get('model'),f.get('effort')
    scope=(f" --project {project}" if project else '')+(f" --policy {policy}" if policy else '')
    mode=f.get('model-mode')
    fam=f.get('model-selector') if mode=='latest' else codex_family(m)
    target=(f"the newest {fam.capitalize()} ({m} when it was started) or a newer {fam.capitalize()}" if fam and mode!='exact' else m)
    run=(f" The assigned work must run on {target}"+(f" at {e} effort" if e else '')+'.') if m else ''
    src,claim_tail,submit_tail,restricted=restricted_handoff_parts(policy,source,f"<your full thread id, typed out> ({m or '<model>'})")
    # A later assignment turn can run on a different model from the launch. Keep the same check for work and route an
    # explicitly requested wrap through a separate readiness check and the applicable wrap model in that turn.
    selector=(f" --latest-family {fam}" if mode=='latest' else " --exact-model" if mode=='exact' else '')
    if mode: selector+=f" --board-root {shlex.quote(str(Path(root).resolve()))}"
    if f.get('app-project'): selector+=' --folder-read-only'
    hold=(f"0. At launch and at the start of each later assignment turn, run `python3 {launcher} check-self --model {m}"
          +(f" --effort {e}" if e else '')+selector+"`: if it does not print ✅,"
          " stop at once without reading the request or its materials and say so in one line."
          +(" If it prints that a newer version runs, go on, and after your claim (step 2) post that line once as a `note`"
            " on this request." if fam and mode!='exact' and not restricted else '')+"\n") if m else ''
    ready=(" Check the receipt, this thread's claim and any remaining work through the restricted request's source."
           if restricted else
           f" Then run `python3 {eng} show --root {root} --agent codex --session {role}"
           f" --request {request_id} --sync --wrap-ready`: it lists what this thread still holds on this board.")
    # Open work stops only the closing of the thread, never the wrap itself, as for a Claude window's /wrap
    # (CONTRACT.md#codex-worker-wrap-readiness). Measured: an owner's plain wrap stopped on a review this window held.
    wrap=("   A routine queued notice or a quotation of /wrap stays an assignment turn."
          " For a separate turn explicitly requesting this thread’s wrap, confirm the direct owner input or verified wrap handoff."
          +ready+" Open work, or a board that cannot be read, does not stop the wrap: carry it through, keep every open"
          " assignment and review as it is, and list them in the wrap report. Only closing this thread (the last step of"
          " `wrap-close`, an archive) waits for them."
          " Apply the wrap skill’s model and effort from the applicable instructions,"
          " and verify them in this turn before performing the wrap. A return to assigned work uses step 0 again.\n") if m else ''
    delivery=("\n   Before starting or resuming work, follow the Git delivery instructions for this request from that synced `show`. "
              "Check every listed worktree. "
              "For a later assignment in this window, read its own synced `show` and check this turn's access again. "
              "A Git exception from a prior assignment does not carry over."
              if policy=='ordinary' else '')
    return (f"You are the board worker for role `{role}`, request `{request_id}`, spec `{spec or '(the request itself)'}`; execute it yourself.{run}\n"
            +hold+wrap+codex_placed_handoff(root,f,project)+
            f"1. `python3 {eng} inbox --root {root} --agent codex --session {role} --sync`; if the request is not visible, do not read the spec — say so in one line and stop.\n"
            f"2. `python3 {eng} claim --root {root} --agent codex --session {role} --request {request_id}{scope}{src}{claim_tail}`"
            +('' if restricted else " (read the thread id first with a separate `echo $CODEX_THREAD_ID`)")
            +f"; wait for the command to finish and print `posted <event-id>`. Then run `python3 {eng} show --root {root}"
            f" --agent codex --session {role} --request {request_id} --sync` and check that the same claim is active for your role."
            " If the claim is unconfirmed, stop before step 3 and report the request and any saved event ID to the requester"
            " in this window. For an ordinary request on an owner board, the requester or reviewer can also find that ID"
            " via a synced show on the posting host."
            " The requester can coordinate an approved retry with the original identity."+delivery+"\n"
            f"3. {POLICY_FIRST_HANDOFF}; when done, `submit` with the same --root, --agent, --session, --request{scope}{src},{submit_tail}"
            +upper_tier_handoff(codex_family_word=fam or '')+source_fetch_handoff(codex=True)
            +('' if restricted else " Write every `submit` and `note` summary in plain words: do not use labels made up during the work (option letters, item"
            " or finding numbers); if you keep one, say what it refers to right after it.")
            +" Verify the submission with `posted <event-id>` and a synced show of the same request."
            " Ask a question for the requester as a"
            " `blocker` on the board: the requester reads the board, not this window (the owner may also watch this window and"
            " talk to you here). Run each board command on its own, with every value typed out: not chained with `;`, `&&` or a"
            " pipe, and with no `$` expansion (`$VAR`, `${…}`, `$(…)`) in it. A Codex rule runs exactly such plain commands"
            " outside the sandbox, which has no network; any other form stays inside and cannot reach the board.\n"
            + safety_stop_handoff_text())


def codex_placed_handoff(root, f, project):
    """For a window that opens under an app project: it starts in the project's folder, not where the work is."""
    if not f.get('app-project'): return ''
    work,more=codex_work_dirs(root,f,project)
    if work==touch_base(root).resolve():
        return ("   This window opens in the app's project folder, which is read-only here; this request names no checkout to write."
                " If the work needs one, stop and report it as a `blocker`.\n")
    also=f" You may also write {', '.join(f'`{d}`' for d in more)}." if more else ''
    return (f"   This window opens in the app's project folder, which is read-only here. Your work directory is `{work}`:"
            f" read `{work}/AGENTS.md` first when it exists, run every command with that directory as its working directory,"
            f" and write git commands as `git -C {shlex.quote(str(work))} …` (the ones that need the"
            f" network, `git push` and `git ls-remote`, alone and without `-C`, with that directory as the working directory).{also} A write refused elsewhere is the intended limit: report a missing directory as a"
            " `blocker`, do not look for another way. If the app's `list_threads` tool is available, look up this thread's own"
            f" row once: when it has no `projectId`, write \"not listed under {f['app-project']}\" in your claim's summary and go on.\n"
            +codex_section_handoff(root,f,project))


def codex_section_handoff(root, f, project):
    """The window puts itself in its section of the app's sidebar (`codex_sections`, CONTRACT.md#codex-sections): only the
    app's own tools do it, and only display changes, so no answer of it stops the work."""
    found=codex_app_setting(root,this_host(),'codex_sections')
    tool=codex_launcher().parent/'codex-window-section.py'
    if not found or f.get('listed') or not tool.is_file(): return ''
    ask=f"python3 {tool} place --board {shlex.quote(str(found[0].resolve()))}"+(f" --project {project}" if project else '')
    return (f"   Before the claim, place this window in the app's sidebar: after that `list_threads` call run `{ask}`, make the"
            " one call it prints, and run it again, four rounds at most. Only the list's display changes: whatever it"
            " answers, go on with the work, and when it did not end with `よい` or `あとで`, write one line about it in your"
            " claim's summary. If it ended with `あとで`, run it once more with `--final` before you submit.\n")


def codex_launcher():
    return Path(os.environ.get(CODEX_LAUNCHER_ENV) or ENGINE.parent.parent/'claude-config'/'scripts'/'codex-app-launch.py')


def codex_plan(root, role, request_id, spec, f, project=None, policy=None, title=None, source=None):
    """(argv, shell line, hand-off file) that start the worker through the launcher (claude-config
    scripts/codex-app-launch.py): a thread with model, effort, sandbox and working directory pinned, whose hand-off is
    queued and run by the Codex app, so the owner sees its progress and can talk to it there (measured: a `codex exec`
    thread is listed nowhere in the app; a thread the shared daemon runs shows no progress there). A board worker posts:
    the board's cache and checkout writable, and the board engine's worker subcommands allowed outside the sandbox by a
    Codex rule (the app's sandbox has no network); network on for the daemon fallback (approval never: it runs
    unattended, so the dirs outside cwd it writes, the request's --launch-writable-root, are named here, at the start).
    The thread's name = the request's --title (else the summary's first clause) and the model."""
    codex_git_launch_check(root,f,project,policy)
    if f.get('app-project'): refuse_second_window(root,request_id)
    text=codex_handoff_text(root,role,request_id,spec,f,project=project,policy=policy,source=source)
    hpath=write_outbox(root,request_id+'.handoff.txt',text)
    model_policy=({'work':f['work'],'mode':f['model-mode'],'selector':f['model-selector']} if f.get('model-mode') else None)
    rec=write_launch_record(root,request_id,role=role,spec=spec,model=f.get('model'),effort=f.get('effort'),surface='codex-app',
                            launch_host=f.get('host'),cwd=f.get('cwd'),**({'model_policy':model_policy} if model_policy else {}))
    name=window_name.name(title or role,f.get('model'),limit=60)
    work,more=codex_work_dirs(root,f,project) if f.get('app-project') else (os.path.expanduser(f['cwd']),[])
    argv=[sys.executable,str(codex_launcher()),'start','--cwd',str(work),'--prompt-file',str(hpath),
          '--name',name,'--host',f['host'],'--record',str(rec),'--json']
    if f.get('app-project'): argv+=['--app-project',f['app-project']]
    if f.get('model'): argv+=['--model',f['model']]
    if model_policy and model_policy['mode']=='latest': argv+=['--latest-family',model_policy['selector']]
    if model_policy and model_policy['mode']=='exact': argv+=['--exact-model']
    if f.get('effort'): argv+=['--effort',f['effort']]
    # The sandbox keeps `.git` read-only inside writable roots unless the git dir itself is named (measured: a worker's
    # `--sync` was refused at .git/FETCH_HEAD; naming the git dir let it write).
    cache=Path(os.environ.get('AGENT_BOARD_CACHE_DIR') or Path.home()/'.cache'/'agent-board')
    gd=run(root,'rev-parse','--path-format=absolute','--git-common-dir',check=False).stdout.decode().strip()
    argv+=['--network','--writable-root',str(cache),'--writable-root',str(Path(root).resolve())]+(['--writable-root',gd] if gd else [])
    for r in [*map(str,more),*(f.get('writable-root') or [])]: argv+=['--writable-root',os.path.expanduser(r)]   # the request's own (--launch-writable-root)
    argv+=['--allow-board-engine',str(Path(__file__).resolve())]
    line=' '.join(shlex.quote(x) for x in ['python3',*argv[1:]] if x!='--json')
    return argv,line,hpath


def refuse_second_window(root, request_id):
    """A launch that made a window and then stopped (a permission that came back wrong, a prompt that was not queued, a
    lost answer) leaves the window's id, or the mark that one was being made, in the launch record; a second launch would
    overwrite it and make another window."""
    old=launch_record(root,request_id) or {}
    if old.get('codex_thread'):
        raise ValueError(f"この依頼の窓 {old['codex_thread']} は作ってある (起動文が届いたかは分からない) = 2 つ目を作らない。"
                         ' アプリでその窓を見て、 動いていなければ閉じてから依頼を出し直す')
    if old.get('creating_at'):
        raise ValueError(f"前の起動 ({old['creating_at']}) が窓を作る途中で切れた = 2 つ目を作らない。 アプリの一覧で同じ題の窓を探し、"
                         ' あれば閉じてから依頼を出し直す')


def codex_headless_line(root, request_id, f, hpath):
    """The headless `codex exec` line, printed only when the requester chose it with a reason (--surface background
    --headless-reason): its thread is listed nowhere in the Codex app. The reason travels in CODEX_EXEC_REASON, which
    the launch check reads (claude-config hooks/codex-headless-launch-check.sh)."""
    out=outbox_dir(root)/(request_id+'.final.txt')
    cli=(_codex_threads().codex_binary() if _codex_threads_ok() else None) or 'codex'
    parts=[cli,'exec','--json','-o',str(out),'--skip-git-repo-check','-C',os.path.expanduser(f['cwd'])]
    if f.get('model'): parts+=['-m',f['model']]
    if f.get('effort'): parts+=['-c',f'model_reasoning_effort="{f["effort"]}"']
    parts+=['-c','approval_policy="never"','-c','sandbox_mode="workspace-write"']
    roots=[os.path.realpath(os.path.expanduser(r)) for r in f.get('writable-root') or []]
    if roots: parts+=['-c','sandbox_workspace_write.writable_roots='+json.dumps(roots,ensure_ascii=False)]   # a TOML array of basic strings; not ASCII-escaped: JSON writes a character outside the BMP as a surrogate pair (\ud83d…), which TOML's \u escape (scalar values only) rejects
    return (f"CODEX_EXEC_REASON={shlex.quote(f.get('headless-reason') or '')} "+' '.join(shlex.quote(x) for x in parts)
            +f' "$(cat {shlex.quote(str(hpath))})" </dev/null')


def _codex_threads_ok():
    try: _codex_threads(); return True
    except Exception: return False


def codex_announce(a, ev, audience):
    """For a request to a Codex role: write the hand-off and the launch record, print how the worker starts, and return
    (argv, env) when it starts on this machine (None when another machine launches it, or for the headless line)."""
    fields=codex_fields(a)
    f=fields if fields['surface']=='agent' and not fields.get('model-mode') else codex_launch_fields(fields)
    rid=ev['event_id']; spec=handoff_spec(a)
    if a.git_delivery:
        f=dict(f,**{'git-delivery':a.git_delivery})
    if f['surface']=='agent':
        import hashlib
        prompt = (
            f"Codex same-turn board check {rid}.\n"
            f"Board root: {Path(a.root).resolve()}\n"
            "Read the request, claim it, and submit the answer in the same turn. "
            "Do not edit project files, delegate, or start an independent task.\n"
            + codex_handoff_text(a.root, a.to_session, rid, spec, f,
                                  project=a.project, policy=a.policy, source=a.source)
        )
        hpath=write_outbox(a.root,rid+'.handoff.txt',prompt)
        write_launch_record(a.root,rid,role=a.to_session,surface='agent',requester=a.session,
                            handoff_sha256=hashlib.sha256(prompt.encode('utf-8')).hexdigest())
        print(f'→ 同じターンで使い切る Codex の小さな照合。親の spawn_agent の message に {hpath} の全文を渡す。')
        return None
    if not same_host(f['host'],this_host()):
        print(f'→ 起動する機械 = {f["host"]} (この機械 {this_host()} ではない) = ここでは起こさない。 {f["host"]} の session が'
              f' board.py launch --request {rid} で作業場所と Git ディレクトリを照合して起動する。')
        return None
    if f['surface']=='background':
        codex_background_plan(a.root,a.to_session,rid,spec,f,a.project,a.policy,a.source)
        return None
    argv,line,hpath=codex_plan(a.root,a.to_session,rid,spec,f,project=a.project,policy=a.policy,source=a.source,
                               title=f.get('title') or summary_title(ev.get('summary'),a.policy,title_fallback(a.root)) or None)
    extra=f' / 作業 dir の外に書く dir {", ".join(f["writable-root"])}' if f.get('writable-root') else ''
    print('→ 受け手を Codex アプリに出る形で起こす (thread を作って起動文を予約し、 アプリに開かせる = アプリが走らせる。'
          f' model {f.get("model") or "既定"} / effort {f.get("effort") or "既定"} / cwd {f["cwd"]}{extra} / 機械 {f["host"]} を固定):\n  {line}')
    if f.get('app-project'):
        print(f'  表示先 = アプリの「{f["app-project"]}」 の下 (窓は登録フォルダで起こし、 書けるのは仕事をする dir と名指した dir だけ)')
    print(f'  (hand-off 文 = {hpath}。 進行はアプリに出て、 その窓から話しかけられる)')
    a._codex_launch=True
    return argv,dict(os.environ)


def codex_background_plan(root, role, request_id, spec, fields, project, policy, source):
    codex_git_launch_check(root,fields,project,policy)
    text=codex_handoff_text(root,role,request_id,spec,fields,project=project,policy=policy,source=source)
    hpath=write_outbox(root,request_id+'.handoff.txt',text)
    write_launch_record(root,request_id,role=role,spec=spec,model=fields.get('model'),effort=fields.get('effort'),
                        surface='background',launch_host=fields['host'],cwd=fields['cwd'],headless_reason=fields.get('headless-reason'))
    print('→ 受け手を headless の codex exec で起こす (理由 = '+fields.get('headless-reason','')+')。 Codex アプリのどこにも出ない。'
          ' 依頼元の shell でそのまま (理由は CODEX_EXEC_REASON で起動の検査に渡る):\n  '+codex_headless_line(root,request_id,fields,hpath))


def codex_launched(events, request_id):
    return [e for e in events if e.get('kind')=='note' and e.get('request_id')==request_id
            and (e.get('summary') or '').startswith(CODEX_LAUNCHED)]


def codex_place_words(root, placed):
    """What the launch note says about the app's project. The readers of a shared board get no name from the owner's app."""
    if not placed: return ' 所属 = 指定なし (アプリのどのプロジェクトの下かは確かめていない)。'
    where=f"アプリの「{placed['project']}」" if bc.load(root).get('audience')=='owner' else 'アプリの決めたプロジェクト'
    return f" 所属 = {where} の中 (仕事をする dir = {home_tilde(placed['work'])})。"


def run_codex_launch(a, request_id, argv, env):
    """Run the launcher, print what started, and post the launch note on the request (the record another machine's
    session reads before it would start the same worker). A refused launch (another machine, sealed sandbox leaking
    instructions) raises with the launcher's own words."""
    p=subprocess.run(argv,env=env,capture_output=True,text=True,timeout=180,cwd=str(Path.home()))
    if p.returncode not in (0,1):
        raise ValueError('Codex の起動が止まった (exit '+str(p.returncode)+'): '+((p.stderr or '')+(p.stdout or '')).strip()[-1200:])
    try: out=json.loads((p.stdout or '').strip().splitlines()[-1])
    except Exception: raise ValueError('Codex の起動の出力が読めない: '+(p.stdout or p.stderr or '')[-600:])
    tid=out.get('thread_id') or '?'
    print(f"→ 起動した: Codex thread {tid} ({out.get('host')}, model {out.get('model')} / effort {out.get('effort')}"
          f"{', アプリに開かせた' if out.get('revealed') else ''})。 読んだ指示 file: {', '.join(out.get('instruction_sources') or []) or '(なし)'}")
    if p.returncode==1: print('  ⚠️ thread の model・effort が頼んだ値と違う (起動の道具の出力を見る)')
    place=codex_place_words(a.root,out.get('placement'))
    print(' '+place)
    summary=f"{CODEX_LAUNCHED} {tid} ({out.get('host')}, {out.get('model')} {out.get('effort')})。{place} 同じ依頼を別の機械で起こさない"
    try: post_request_note(a,request_id,summary)
    except Exception as ex:  # the worker runs; only the record is missing
        print(f'⚠️ 起動の記録 (note) を掲示板に載せられなかった: {ex}。 手で note を出す: summary = {summary}',file=sys.stderr)
    return out


def post_request_note(a, request_id, summary, label='起動の記録', details=None):
    import copy
    if a.policy=='encrypted-metadata-only':
        print('  (不透明な thread なので起動の記録は掲示板に載せない = 他の機械からは起動済みが見えない)'); return
    with snapshot(a.root,fresh=True) as dest:
        events=read(dest)
        cfg=bc.load(dest)
    n=copy.copy(a); n.command='note'; n.request=request_id; n.reply_to=None; n.event_id=None; n.touch=None
    n.deliverable=[]; n.reference=[]; n.acceptance=None; n.summary=summary; n.to=None; n.to_session=None
    ev=event_from(n,events)
    if details: ev['details']='\n'.join(x for x in (ev.get('details'),details) if x)[:4000]
    from board_schema import errors
    same=[e for e in events if e['project']['key']==ev['project']['key'] and e['thread_id']==ev['thread_id']]
    if summary.startswith(PICKUP) and cfg.get('review_routes'):
        routes.stamp_role(cfg, ev)
        now = view.now_utc()
        state = reduce_workflow(same, now)
        dest_addr = state['waiting_on'] or {}
        roles = routes.catalog(cfg, ev['project']['key'])
        if routes.scoped(roles, dest_addr):
            refs = routes.pickup_references(state, last_transition(same, request_id)['event_id'])
            if a.reply_to and a.reply_to != refs[0]:
                raise PickupTaken('requested pickup names an outdated submission or question')
            route = roles.get(dest_addr['session_id'])
            if route and route[0] == 'desk' and state['status'] in {'submitted','blocked'}:
                if a.agent != dest_addr['agent'] or a.agent != route[1]:
                    raise PickupTaken('wrong product or legacy review assignment')
                _, claim_id = routes.standing_window(events, roles, a.agent, ev['actor']['instance'], now,
                                                    pins=cfg.get('review_claim_receipts'))
                refs.append(claim_id)
            ev['references'] = refs
    probs=errors(ev,json.loads(SCHEMA_PATH.read_text()))+[x for x in reduce_workflow(same+[ev],view.now_utc())['errors'] if x.startswith(ev['event_id']+':')]
    if probs: raise ValueError('; '.join(probs))
    try: done=post(a.root,ev)
    except ValueError as exc:
        if a.command!='pickup' or not lost_post(exc): raise
        # A pickup is saved in no outbox, so the `retry` the error names always failed (measured); it is not queued either:
        # the rule guard dates a reviewer's work from the pickup's own `posted` line (CONTRACT.md#edit-approval).
        mark=summary.startswith(PICKUP+' ')
        again='--takeover は済んだ = 付けずに、 同じ pickup' if mark and getattr(a,'takeover',None) else '同じ pickup'
        raise ValueError(f'{label}が、 {POST_ATTEMPTS} 回続けてほかの投稿に先を越されて載らなかった。 送信箱に控えが無いので retry では送れない ='
                         f' {again} をもう一度打つ'+(' (載るまで、 引き受けは決まっていない)' if mark else '')+'。'+lost_reason(exc)) from exc
    print('posted '+done+f' ({label})')


def cmd_pickup(a):
    """`pickup --request <id>`: reserve a request for this session before working on it (opening its worker, reviewing
    it, answering its question). Of two sessions or two machines that pick up at once exactly one posts; the other gets
    exit 2 and leaves the request alone (CONTRACT.md#pickup)."""
    if not a.request: raise ValueError('pickup needs --request <request id>')
    with snapshot(a.root,fresh=True) as dest: events=read(dest)
    req=next((e for e in events if e['event_id']==a.request and e['kind']=='request'),None)
    if req is None: raise ValueError('request not found: '+a.request)
    if req['source_policy']!='ordinary':
        raise ValueError('不透明な thread には引き受けの印を載せない (掲示板に任意の文を書けない = source 側の窓口で分担する)')
    a.policy=req['source_policy']; a.project=req['project']['key']
    release=getattr(a,'release',False); takeover=getattr(a,'takeover',None)
    if release and takeover: raise ValueError('pickup: --release と --takeover は一緒に使わない')
    if takeover and not getattr(a,'owner_quote',None):
        raise ValueError('pickup --takeover は --owner-quote に本人の発言をそのまま渡す (別の窓で言われたなら --owner-session にその窓の id)')
    if not release:
        ended=ended_poster(a)
        if ended:
            print(f'終わった窓の名前では印を書かない: 窓 {ended[:8]} はこの機械の記録で終わっている (CONTRACT.md#pickup-release)')
            raise SystemExit(2)
    same=[e for e in events if e.get('request_id')==a.request]
    try:
        if release:
            held=live_pickup(same,a.request)
            if held is None:
                print('手放す印が無い (もう切れたか、 依頼が動いた)'); return
            why=(a.summary or '').strip()
            post_request_note(a,a.request,f"{PICKUP_RELEASE} {held['event_id']} (自分の印を手放す{': '+why if why else ''})",
                              label='引き受けの手放し',details='release-basis: self')
            return
        if takeover:
            sess=(getattr(a,'owner_session',None) or '').strip()
            quote=' '.join(a.owner_quote.split())
            post_request_note(a,a.request,f"{PICKUP_RELEASE} {takeover} (本人の言葉で越える: 「{quote[:300]}」)",
                              label='引き受けの手放し (本人の言葉)',
                              details='\n'.join(x for x in ('release-basis: owner','owner-quote: '+quote,
                                                            'owner-session: '+sess if sess else '') if x))
        if (bc.load(a.root) or {}).get('audience')=='owner': mark_review_desk(a,a.root,review_desk_role(a,events))
        post_request_note(a,a.request,f"{PICKUP} {(a.summary or '').strip() or '受け持つ'}",label='引き受けの印',
                          details=RECEIVED_LINE if getattr(a,'received',False) else None)
    except PickupTaken as ex:
        print(ex); raise SystemExit(2)


def own_window_name(a):
    """The session name of a request, claim, release, submit or blocker posted under a role id without --session-name: this window's
    native id from its environment (Claude: the first 8 characters; Codex: the whole id), or None. Measured: a worker that
    took its claim back by the role id alone left the name empty, and the check before closing the window could not tell
    that the claim was the window's own; a request posted under a role id could not be withdrawn by the window that made
    it (CONTRACT.md#requester-withdraw). Only these posts: a tool that posts under a desk's role id from
    another window must not make that window look like the desk (CONTRACT.md#approver-role-check)."""
    if a.command not in ('request','claim','release','submit','blocker') or not is_role(a.session or ''): return None
    if a.agent=='codex':
        sid=os.environ.get('CODEX_THREAD_ID') or ''
        return sid if re.fullmatch(CODEX_NATIVE_ID,sid) else None
    sid=os.environ.get('CLAUDE_CODE_SESSION_ID') or ''
    return sid[:8] if a.agent=='claude' and re.match(r'[0-9a-f]{8}-',sid) else None


def ended_poster(a):
    """The native id a new mark (pickup, claim, touch) would be written under that this machine's record says has
    ended, or '': the window running this command (CLAUDE_CODE_SESSION_ID, inherited by its background jobs), the
    --session when native, or the window a role post names in --session-name. Measured: a window's background watcher
    went on writing pickups under that window's id after the window stopped (CONTRACT.md#pickup-release)."""
    if a.agent!='claude': return ''
    s=a.session or ''
    ids=[os.environ.get('CLAUDE_CODE_SESSION_ID') or '',
         _native8({'session_id':s,'task':a.session_name or ''}) if is_role(s) else s]
    for sid in ids:
        if sid and len(sid)>=8 and session_state('claude',sid)=='ended': return sid
    return ''


def closed_window_rows(a, events, me, now, write):
    """release-ended, after the pickups: hand back the live work claims and the path declarations of this machine's closed
    windows (board_release_ended.py, CONTRACT.md#closed-window-release). Returns the log rows."""
    rows=[]
    def one(held, row, build):
        native=holder_native(held['actor'])
        ok,why=window_closed('claude',native)
        if not ok: return
        row=dict(row,at=view.iso_z(now),holder=native,why=why)
        if not write: rows.append(dict(row,action='record-only')); return
        t,_=view.build_template(kind='update',project=held['project']['key'],thread=held['thread_id'],task=closed_windows.TASK,
                                agent='claude',repo=held['project'].get('repo'),restricted=False,lease_hours=0,summary=None,
                                now=view.now_utc())
        try: post(a.root,build(t,held,native,me,why)); rows.append(dict(row,action='released'))
        except Exception as ex: rows.append(dict(row,action=f'refused: {ex}'))   # noqa: BLE001  one refusal does not stop the rest
    for req,claim in closed_windows.live_claims(events,me,now,reduce_workflow=reduce_workflow,parse_ts=view.parse_ts):
        one(claim,{'request':req['event_id'],'project':req['project']['key'],'claim':claim['event_id']},closed_windows.release_event)
    for n in closed_windows.held_touches(events,me,now,TOUCH_HOURS,parse_ts=view.parse_ts,none=NONE_TOUCH):
        one(n,{'request':f"thread {n['project']['key']}/{n['thread_id']}",'project':n['project']['key'],'touch':n['event_id']},
            closed_windows.untouch_event)
    return rows


def cmd_release_ended(a):
    """`release-ended`: on this machine, end the pickups of this machine's windows that have ended (the holder's
    machine is the only one that can tell, CONTRACT.md#pickup-release), then hand back the work claims and the path
    declarations of its closed windows (closed_window_rows). Each run appends what it found and did to
    <root>/.local/release-ended.jsonl. It writes release notes only once --write-after has passed; before that (or
    without it) it records the candidates only, so a wrong reading shows in the log before it touches the board."""
    import copy
    now=view.now_utc()
    write=bool(a.write_after) and now>=view.parse_ts(a.write_after)
    me=a.instance or 'claude@'+view.socket.gethostname().split('.')[0]
    with snapshot(a.root,fresh=True) as dest: events=read(dest)
    by_req={}
    for e in events: by_req.setdefault(e.get('request_id'),[]).append(e)
    rows=[]
    for req in (e for e in events if e.get('kind')=='request' and e.get('source_policy')=='ordinary'):
        held=live_pickup(by_req.get(req['event_id'],[]),req['event_id'],now)
        if held is None: continue
        h=held['actor']
        if h.get('instance')!=me or h.get('agent')!='claude': continue
        native=holder_native(h)
        st=session_state('claude',native)
        row={'at':view.iso_z(now),'request':req['event_id'],'project':req['project']['key'],'pickup':held['event_id'],
             'holder':native,'state':st}
        if st!='ended':
            continue
        last=last_post_by(events,'claude',native)
        if last and (now-view.parse_ts(last)).total_seconds()<SESSION_ENDED_QUIET_S:
            rows.append(dict(row,action=f'wait (last post {last})')); continue
        if not write:
            rows.append(dict(row,action='record-only')); continue
        n=copy.copy(a); n.agent='claude'; n.session=RELEASE_ENDED_SESSION; n.session_name='release-ended'; n.instance=me
        n.policy='ordinary'; n.project=req['project']['key']
        try:
            post_request_note(n,req['event_id'],
                              f"{PICKUP_RELEASE} {held['event_id']} (窓 {native[:8]} はこの機械で終わった = 生きている session の一覧に無く、 会話記録が {SESSION_ENDED_QUIET_S//60} 分以上止まっている)",
                              label='引き受けの解除',details=f'release-basis: ended\nended-window: {native}\nended-instance: {me}')
            rows.append(dict(row,action='released'))
        except Exception as ex:
            rows.append(dict(row,action=f'refused: {ex}'))
    rows+=closed_window_rows(a,events,me,now,write)
    log=Path(a.root)/'.local'/RELEASE_ENDED_LOG
    try:
        log.parent.mkdir(parents=True,exist_ok=True)
        with log.open('a',encoding='utf-8') as fh:
            for r in rows: fh.write(json.dumps(r,ensure_ascii=False)+'\n')
            fh.write(json.dumps({'at':view.iso_z(now),'run':'write' if write else 'record-only','instance':me,'candidates':len(rows)},ensure_ascii=False)+'\n')
    except OSError as ex:
        print(f'⚠️ 記録を書けない ({log}): {ex}',file=sys.stderr)
    for r in rows:
        what=next(f'{w} {r[k]}' for k,w in (('pickup','印'),('claim','引き受け'),('touch','file の宣言')) if r.get(k))
        print(f"{r['action']}: {r['project']} {r['request']} の{what} (窓 {r['holder'][:8]})")
    print(f"release-ended: {'書く' if write else '記録だけ'}、 候補 {len(rows)} 件 ({me})")


def cmd_launch(a):
    """`launch --request <id>`: on a Claude role, open its worker window (launch_claude_role); on a Codex role,
    start the worker of a Codex-role request on this machine from what the request carries
    (its `details` lines), after reading the board again: refused when the request names another machine, when a launch
    note is already on the request, or when the work was already claimed (CONTRACT.md#codex-worker-launch)."""
    if not a.request: raise ValueError('launch needs --request <request id>')
    with snapshot(a.root,fresh=True) as dest: events=read(dest)
    req=next((e for e in events if e['event_id']==a.request and e['kind']=='request'),None)
    if req is None: raise ValueError('request not found: '+a.request)
    same=[e for e in events if (e['project']['key'],e['thread_id'])==(req['project']['key'],req['thread_id'])]
    # The addressee now, after any assignee handover (the reducer's value): measured, a request first sent to a live
    # session and then handed over to a role was refused as not addressed to a role, and was posted again in a new thread.
    now=view.now_utc()
    state=reduce_workflow(same,now)
    asg=state.get('assigned_to') or req.get('assignee') or {}
    handed=not same_session(asg,req.get('assignee') or {})
    if asg.get('agent')=='claude' and str(asg.get('session_id','')).startswith('role-'):
        return launch_claude_role(a,req,events,asg)
    if asg.get('agent')!='codex' or not str(asg.get('session_id','')).startswith('role-'):
        raise ValueError('launch は Codex か Claude の役割 id 宛ての依頼だけ (この依頼の宛先 = '+_who(asg)+')')
    dialogue_gate(getattr(a,'dialogue',False),None,False,codex=True)
    f=parse_codex_details(req.get('details'))
    if not f.get('host'):
        raise ValueError('この依頼には起動の情報 (details の launch-* 行) が無い = 依頼元が request を出し直す'
                         +(' (Codex の役への引き継ぎは起動の情報を運ばない = その役宛ての request を新しい thread に出す)' if handed else ''))
    done=codex_launched(events,a.request)
    if done: raise ValueError('起動済み: '+done[-1]['summary']+' = 二重に起こさない')
    st=state.get('status')
    if st not in ('requested','stale'): raise ValueError(f'この依頼は {st} = 受け手はもう居る (か終わった)。 起こさない')
    if not same_host(f['host'],this_host()):
        raise ValueError(f"この依頼の起動する機械 = {f['host']} (この機械 = {this_host()})。 {f['host']} の session が起こす")
    if f.get('surface')=='agent':
        raise ValueError('この依頼は親の同じターンで使う小さな照合。 launch で別窓を開かない')
    if f.get('writable-root'): normalize_writable_roots(f['writable-root'])   # this machine starts it: each root must be a dir here
    if f.get('surface')!='background' and codex_app_project(a.root,this_host()):   # also for a request posted before the setting
        f['app-project']=codex_app_project(a.root,this_host())
    a.policy=req['source_policy']; a.project=req['project']['key']
    cfg=bc.load(a.root)
    if same_host(req['actor'].get('instance'),this_host()):
        require_codex_launch_reviewer(cfg,events,dict(req,assignee=asg),state['reviewer'],now)
    if cfg.get('codex_model_policy'):
        check_codex_model_quote(a)
        f.update(codex_resume_intent(f,a.codex_work,a.expect_model,a.model_quote))
    check_codex_project_model(cfg,a,a.project,f.get('model'))   # also for a request posted before the field was set
    f=codex_launch_fields(f)
    spec=handoff_spec(a,req,launch_record(a.root,a.request))
    if f.get('surface')=='background':
        codex_background_plan(a.root,asg['session_id'],a.request,spec,f,a.project,a.policy,a.source)
        return
    argv,line,_=codex_plan(a.root,asg['session_id'],a.request,spec,f,project=a.project,policy=a.policy,source=getattr(a,'source',None),
                           title=f.get('title') or summary_title(req.get('summary'),a.policy,title_fallback(a.root)) or None)
    print('→ 起こす: '+line)
    if a.preview: return
    run_codex_launch(a,a.request,argv,dict(os.environ))


def cmd_codex_reconcile(a):
    """Bind a legacy worker's existing window to its request's reviewed model intent."""
    if not a.request or not a.codex_work or not bc.load(a.root).get('codex_model_policy'):
        raise ValueError('codex-reconcile requires --request, --codex-work and an owner board model policy')
    with snapshot(a.root,fresh=True) as dest:
        events=read(dest)
    req=next((e for e in events if e['event_id']==a.request and e['kind']=='request'),None)
    if req is None or not same_session(req.get('actor'),{'agent':a.agent,'session_id':a.session}):
        raise ValueError('再開の条件は元の依頼元が照合して記録する')
    record=launch_record(a.root,a.request) or {}
    tid=record.get('codex_thread')
    launches=codex_launched(events,a.request)
    if not tid or not launches or f'Codex thread {tid} (' not in launches[-1]['summary']:
        raise ValueError('この機械にある窓と掲示板の起動記録が一致しない')
    if record.get('model_policy'):
        raise ValueError('この窓のモデル方針は記録済み。変更は依頼元が新しい依頼に記録する')
    fields=parse_codex_details(req.get('details'))
    check_codex_model_quote(a)
    intent=codex_resume_intent(fields,a.codex_work,a.expect_model,a.model_quote)
    launch=codex_launch_fields(dict(fields,**intent,host=this_host()))
    record['model_policy']={'work':intent['work'],'mode':intent['model-mode'],'selector':intent['model']}
    path=outbox_dir(a.root)/(a.request+'.launch.json')
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as out:
        json.dump(record,out,ensure_ascii=False,indent=1)
        temp=Path(out.name)
    try:
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)
    print(f"→ {tid} の依頼に {launch['model']} / {record.get('effort') or '?'} を記録した。モデルを切り替え、照合が通れば再開する")


def premium_note(model, effort, reason):
    """A role's worker asked for on the top tier or at max effort: one line when the request is posted or its worker
    opened, with or without a reason. Without one it says so (the desktop launch check stops such a start on machines
    that turn its premium gate on). With one it repeats the reason and the question the reason has to answer: a reason
    written in the question's own words ("… を worker が判断する") fits any work, so writing it must not hide the
    question (measured: such a reason passed for an edit whose text was already fixed, and the owner moved the worker
    down a tier). The board does not judge the work from its words: measured, every word rule missed some of the model
    choices people made."""
    m=(model or '').lower()
    top='fable' in m or 'mythos' in m
    mx=(effort or '').lower()=='max'
    if not (top or mx): return ''
    what=' と '.join(x for x in (('Fable' if top else ''),('max' if mx else '')) if x)
    ask=(' worker 自身が物理の中身 (導出・議論の正否・どう述べるか) を決めて生み出す仕事か。 与えられた文や基準に照らして読む仕事'
         ' (文面の決まった直し・規則や道具の直し・検品) なら --expect-model を一段下げ、 max なら --effort を既定の xhigh に戻して出し直す'
         ' (effort は xhigh より下げない = claude-config multi-session-coordination.md#effort-baseline-xhigh)。')
    if top: ask+=(' Fable の worker は下位でできる件を作業書で返してくる'
                  ' (claude-config multi-session-coordination.md#upper-tier-scope-handback) = 受けたら下位の worker に出す。')
    if reason:
        return (f"ℹ️ {what} の worker の理由 =「{' '.join(reason.split())}」。 起こす前にもう一度問う:"+ask
                + " 理由が「… を worker が判断する」 の形だけなら、 依頼書で何が決まっていないかを書き直す")
    return (f'⚠️ {what} の worker を理由なしで頼んでいる。'+ask
            + " 要るなら --reason '<worker が何を導出・判断するか>' を付ける (起動を検査する機械では、 理由が無いと起動の段で止まる)")


def launch_claude_role(a, req, events, asg=None):
    """`launch --request <id>` on a Claude role: open the worker window for a request already on the board (a
    co-author's AI, another machine or another session posted it, so this machine has no launch record) the way a
    request to a role does: the launch record, the hand-off file and the start_session arguments (or the CLI line),
    with nothing posted. Without it the receiving side wrote its card by hand, and neither its model nor its effort was
    checked against anything (measured: a co-author's prose review went out as a top-tier, max-effort card). Model,
    effort and reason = --expect-model / --effort / --reason, else this machine's launch record of the request (the
    requester posted it here and opens the window afterwards), else the owner's defaults, else this session's
    (measured: without the record a window opened later came out on the requester's model, not the one the request
    asked for). Refused once the work has a receiver (a second window for the same request), and below the board's
    effort floor (check_effort_floor)."""
    rec=launch_record(a.root,a.request) or {}
    if not a.expect_model and rec.get('model'): a.expect_model=rec['model']
    if not a.effort and rec.get('effort'): a.effort=rec['effort']
    if not getattr(a,'reason',None) and rec.get('reason'): a.reason=rec['reason']
    same=[e for e in events if (e['project']['key'],e['thread_id'])==(req['project']['key'],req['thread_id'])]
    st=reduce_workflow(same,view.now_utc()).get('status')
    if st not in ('requested','stale'): raise ValueError(f'この依頼は {st} = 受け手はもう居る (か終わった)。 起こさない')
    check_effort_floor(bc.load(a.root),launch_effort(a.effort),a.effort_quote)
    check_model_allow(bc.load(a.root),launch_settings(a.expect_model,a.session,a.effort)[0],a.model_quote,a.agent,a.session,
                      project=req['project']['key'])
    role=(asg or req['assignee'])['session_id']   # asg = the addressee after any assignee handover (cmd_launch)
    v=visible_launch(bc.load(a.root))
    surface=(a.surface or ('card' if v and (a.agent or '').lower() in v[0] else '') or os.environ.get(LAUNCH_SURFACE_ENV)
             or ('desktop' if os.environ.get('CLAUDE_CODE_ENTRYPOINT')=='claude-desktop' else 'background')).strip()
    if surface=='agent': raise ValueError('launch: --surface desktop・card・background のどれか (subagent に窓は要らない)')
    background_quote=check_background_words(bc.load(a.root),a)
    project=req['project']['key']; policy=req['source_policy']; spec=handoff_spec(a,req,rec)
    dialogue=bool(getattr(a,'dialogue',False) or DIALOGUE_LINE in (req.get('details') or '').splitlines() or rec.get('dialogue'))
    if dialogue:
        dialogue=(dialogue_desk_in(req.get('details'))
                  or (rec['dialogue'] if isinstance(rec.get('dialogue'),str) and DIALOGUE_DESK_ROLE.match(rec['dialogue']) else '') or True)
    dialogue_gate(dialogue,surface,a.worktree)
    dnote=dialogue_name_note(dialogue,role,a.title,req.get('summary'))
    if dnote: print(dnote)
    note=premium_note(*launch_settings(a.expect_model,a.session,a.effort),a.reason)
    if note: print(note)
    poster=(req.get('actor') or {}).get('session_id') or '?'
    if surface in ('desktop','card'):
        args,spath=desktop_plan(a.root,role,a.request,spec,a.expect_model,a.session,title=a.title or rec.get('title'),project=project,   # the title the request was made with
                                summary=req.get('summary'),detach=a.detach,policy=policy,effort=a.effort,reason=a.reason,worktree=a.worktree,source=getattr(a,'source',None),
                                effort_quote=a.effort_quote,model_quote=a.model_quote,dialogue=dialogue,stage=request_stage(req.get('details')))
        args['background']=(f'Board request {a.request} for role {role}, posted by {poster} and opened here by session'
                            f' {(a.session or "")[:8]}. The request and its spec are the task; report through the board (claim,'
                            ' a note at each milestone, submit). The poster reviews the submission on the board.')
        spath=write_outbox(a.root,a.request+'.start_session.json',json.dumps(args,ensure_ascii=False,indent=1))
        if surface=='card':
            args,spath=card_plan(a.root,a.request,args)
            print(title_line(args)); print(card_lines(a.root,a.request,args,spath,a.agent)); return
        cap=effort_cap_note(args.get('effort'))   # said before the arguments: the start lowers it without a word
        if cap: print(cap.strip())
        print(title_line(args))
        print(f'→ 既にある依頼 {a.request} の worker を desktop app の session として起こす引数 (掲示板には何も書いていない)。'
              ' 起こすのはこの session の start_session (本人が押す card なら initiation だけ own_initiative に替える)。'
              f' 引数 = {spath} (全文が下):\n  '+json.dumps(args,ensure_ascii=False))
        print('  起こした後: app の記録で model・effort を読み、 違えば:'+after_start_fix(args)
              +('。 合ったら detach_session (--detach の指定)' if a.detach else STAY_NESTED))
        print(CARD_NOTE)
        return
    argv,env,line,hpath=launch_plan(a.root,role,a.request,spec,a.expect_model,a.session,project=project,policy=policy,
                                    effort=a.effort,reason=a.reason,worktree=a.worktree,source=getattr(a,'source',None),effort_quote=a.effort_quote,
                                    model_quote=a.model_quote,dialogue=dialogue,stage=request_stage(req.get('details')),background_quote=background_quote)
    print(f'→ 既にある依頼 {a.request} の worker を起こす 1 行 (掲示板には何も書いていない):\n  {line}')
    if os.environ.get(LAUNCH_REMOTE_CONTROL_ENV,'').strip()!='follow': print(UNLISTED_NOTE)
    if a.launch and not a.preview: print('→ 起動した: '+launch(argv,env,cwd=bc.workspace(a.root)).replace('\n','\n  '))


def launch_now(a, audience):
    """Whether a request's worker starts now (CONTRACT.md#worker-handoff-text): --launch always (the requester says
    the role is its own to open); the owner's wiring default only on an owner board, since a role on a collaborator
    board may be a collaborator's and a worker started here would claim under it."""
    if a.launch: return True
    return audience=='owner' and os.environ.get(LAUNCH_DEFAULT_ENV,'').strip()=='1' and not a.no_launch


def launch(argv, env, cwd=None):
    """Start the worker now (in the workspace, so the projects' instructions load); returns the CLI's output (the
    background session id and the attach/logs/stop lines)."""
    p=subprocess.run(argv,env=env,cwd=str(cwd) if cwd else None,capture_output=True,text=True,timeout=120)
    if p.returncode: raise ValueError('launch failed: '+(p.stderr or p.stdout)[-800:])
    return (p.stdout or '').strip()


DESK_ENV_KEYS=(DEFAULT_REVIEWER_ENV,SEPARATE_REVIEWER_ENV,DIALOGUE_DESK_ENV)   # the only variables a request desk may set


def run_request_desk(a, cfg, argv=None, queue_only=False):
    """An owner board's request desk (board.json `request_desk`, CONTRACT.md#request-desk): a Python script the board's
    owner names, run before a request is built, that may set the request's default reviewer, the separate-reviewer
    mark and, for a research dialogue window, its copy-and-typeset desk (DESK_ENV_KEYS, read from the last stdout line
    `{"env": {...}}`). It runs whether the requester called a
    forwarder or this engine directly: measured, a requester that called the engine directly skipped a forwarder's
    desk, and the requesting window stayed the reviewer of its request. Owner boards only (a collaborators board's
    board.json is written by others; validate refuses the field there). The desk gets the request's command line after
    `--`, the board directory in AGENT_BOARD_ROOT and REQUEST_DESK_ENV=0 (a desk that posts requests of its own does
    not run itself again). Fail-open: no script, a failure or unreadable output leaves the request as before, with one
    line on stderr. An owner desk can explicitly block the request with a short "block" string.
    This is a decision, rather than a failed process. Returns the variables it set. `queue_only` (a request delivered in
    the background) passes DELIVER_SPAWN_ENV=0: the desk's own background requests are queued and delivered with this one."""
    spec=cfg.get('request_desk')
    if not spec or cfg.get('audience')!='owner' or os.environ.get(REQUEST_DESK_ENV,'').strip()=='0': return {}
    cmd=list(spec.get('command') or [])
    root=Path(a.root).resolve()
    script=root/cmd[0]
    if not script.is_file():
        print(f'ℹ️ {bc.CONFIG} の request_desk の script が無い ({script}) = この依頼に desk の既定 (検収役) を当てていない',file=sys.stderr)
        return {}
    env=dict(os.environ,**{REQUEST_DESK_ENV:'0','AGENT_BOARD_ROOT':str(root)},**({DELIVER_SPAWN_ENV:'0'} if queue_only else {}))
    try:
        p=subprocess.run([sys.executable,str(script),*cmd[1:],'--',*(sys.argv[1:] if argv is None else argv)],
                         stdout=subprocess.PIPE,text=True,timeout=240,env=env)
        lines=(p.stdout or '').strip().splitlines()
        if p.returncode or not lines: raise ValueError(f'exit {p.returncode}, {len(lines)} stdout lines')
        result=json.loads(lines[-1])
        got=result.get('env')
        if not isinstance(got,dict): raise ValueError('env is not an object')
        block=result.get('block')
        if block is not None and (not isinstance(block,str) or not block.strip() or len(block)>1000):
            raise ValueError('block must be a short non-empty string')
    except Exception as exc:
        print(f'ℹ️ {bc.CONFIG} の request_desk を回せなかった ({type(exc).__name__}) = この依頼に desk の既定 (検収役) を当てていない',file=sys.stderr)
        return {}
    if block is not None:
        raise ValueError('request desk: '+' '.join(block.split()))
    got={k:str(v) for k,v in got.items() if k in DESK_ENV_KEYS}
    os.environ.update(got)
    return got


def prefixed_native_address(value):
    return isinstance(value,str) and bool(re.fullmatch(r'(?:codex|claude|other|human):'+CODEX_NATIVE_ID,
                                                       value, flags=re.IGNORECASE | re.ASCII))


def validate_native_address(value):
    if prefixed_native_address(value):
        raise ValueError('session ID must be the bare full native ID; specify the product separately')


def reviewer_for(a, cfg):
    """The reviewer session id of a request: --reviewer, else the environment default (owner boards, ordinary
    posts; `<project>` expands to the project key), else None (the requester stays the reviewer)."""
    r=(getattr(a,'reviewer',None) or '').strip()
    if not r and a.policy=='ordinary' and cfg.get('audience')=='owner':
        r=(os.environ.get(DEFAULT_REVIEWER_ENV) or '').strip().replace('<project>',a.project or '')
    validate_native_address(r)
    if cfg.get('review_routes') and a.policy == 'ordinary':
        if not r and a.agent in routes.PRODUCTS:
            r = cfg['review_routes']['owner'][a.agent].replace('<project>', a.project or '')
        r = routes.review_role(cfg, a.project or '', r, a.agent, explicit=bool(getattr(a,'reviewer',None)))
    if not r: return None
    if r==a.session: return None
    if r==a.to_session: raise ValueError('reviewer and assignee sessions must differ')
    return r


def thread_id_arg(thread, project):
    """--thread as given -> the thread id. Output shows threads as <project>/<thread id>; pasting that form looked up a
    thread that never exists and reported that nobody declares anything (measured). A thread id has no '/': this
    command's own project prefix is dropped (with a note), any other '/' is refused."""
    if '/' not in thread: return thread
    if project and thread.startswith(project+'/') and '/' not in thread[len(project)+1:]:
        print(f'ℹ️ --thread {thread}: the project prefix is dropped (thread id = {thread[len(project)+1:]})',file=sys.stderr)
        return thread[len(project)+1:]
    raise ValueError(f'--thread takes the thread id without the project (output shows <project>/<thread id>): {thread}')


def outbox_dir(root):
    """Where an attempted post is kept for `retry`: never inside a tracked tree."""
    from board_local_outbox import directory
    return directory(root)


def cmd_boards(a):
    rows=bc.discover(a.workspace)
    if a.json:
        print(json.dumps([{'name':b['name'],'root':str(b['root']),'locked':b['locked'],'error':b['error'],
                           **({k:b['config'].get(k) for k in ('audience','encryption','branch','sources')} if b['config'] else {})}
                          for b in rows],ensure_ascii=False,indent=2)); return
    for b in rows:
        c=b['config'] or {}
        state='🔒 locked' if b['locked'] else ('🔴 '+b['error']) if b['error'] else f"{c['audience']} / encryption {c['encryption']}"
        src=f" / sources {','.join(c['sources'])}" if c.get('sources') else ''
        print(f"{b['name']}  {str(b['root']).replace(str(Path.home()),'~')}  [{state}{src}]")
    if not rows: print(f'no board under {a.workspace or bc.workspace()} (board.json in a checkout or its board/ directory)')


def cmd_init(a, ap):
    if not a.root: ap.error('init needs --root <new board directory> (for a shared project: <project>/board)')
    if a.audience not in bc.AUDIENCES: ap.error('init needs --audience owner|collaborators')
    if a.encryption not in bc.ENCRYPTIONS: ap.error('init needs --encryption none|git-crypt (none = the repository\'s private membership is the only boundary)')
    sources=[s for s in (a.sources or '').split(',') if s]
    root=Path(os.path.expanduser(str(a.root))).absolute()
    readable=[s for s in a.readable.split(',') if s] if a.readable is not None else None
    files=bc.scaffold(root,audience=a.audience,encryption=a.encryption,sources=sources,branch=a.branch,name=a.name,readable=readable)
    top=bc.toplevel(root)
    print('\n'.join(f'wrote {f}' for f in files))
    if top:
        rel=' '.join(str(Path(os.path.realpath(f)).relative_to(top)) for f in files)
        print(f'→ commit them in {top}: git -C {top} add {rel} && git -C {top} commit -m "Add board" -- {rel} && git -C {top} push')
        if a.audience=='collaborators':
            here=Path(__file__).resolve().parent.parent
            url=subprocess.run(['git','-C',str(here),'remote','get-url','origin'],capture_output=True,text=True).stdout.strip()
            if url.startswith('git@github.com:'): url='https://github.com/'+url[len('git@github.com:'):]
            url=(url[:-4] if url.endswith('.git') else url) or '<https URL of this engine>'
            print(f"→ collaborators need this engine next to their checkout; let the project clone and update it at session start "
                  f"(claude-config conventions/shared-repo.md#sibling-repo-auto-clone): python3 <claude-config>/scripts/install-collaborator-check.py "
                  f"install {top} --item 'repo {here.name} {url} AI_COLLABORATION_DIR -- the board engine'"
                  f" --item 'board {Path(os.path.realpath(root)).relative_to(top)} AI_COLLABORATION_DIR -- 掲示板の対応待ち'"
                  " (the second item shows the board's waiting requests when a session opens; without it a collaborator's session"
                  " never reads the board)")
    else:
        print('→ the directory is not in a Git repository yet: create or clone the repository whose members are this board\'s readers')


def request_matches(key, state, ref):
    """show / watch の --request: 依頼の event id か thread の名前 (一覧が出す `<project>/<thread id>`、 一意なら `<thread id>` だけ)。
    一覧や通知で見るのは thread の名前で、 event id だけで引くと、 読むたびに events/ の file を手で読む code を書くことになった (実測)。"""
    w=state.get('workflow') or {}
    return bool(w.get('request_id')) and (w['request_id']==ref or ref in ('/'.join(key), key[1]))


def pending_delivery(board_root, snapshot_root, events, project, thread, workflow, reader):
    """Owner-board recovery metadata for this request's requester or reviewer on the posting host."""
    if not any(same_session(reader,workflow.get(side)) for side in ('requester','reviewer')):
        return []
    if bc.load(snapshot_root)['audience']!='owner':
        return []
    landed={event['event_id'] for event in events}
    result=[]
    for path in sorted(outbox_dir(board_root).glob('*.json')):
        if path.stem in landed or path.is_symlink() or not re.fullmatch(r'\d{8}T\d{6}Z-[a-zA-Z0-9-]+',path.stem):
            continue
        try: saved=json.loads(path.read_text(encoding='utf-8'))
        except (OSError,ValueError): continue
        if not isinstance(saved,dict) or saved.get('event_id')!=path.stem or saved.get('source_policy')!='ordinary':
            continue
        if saved.get('request_id')!=workflow['request_id'] or saved.get('thread_id')!=thread:
            continue
        saved_project=saved.get('project')
        if not isinstance(saved_project,dict) or saved_project.get('key')!=project:
            continue
        if saved.get('kind') in ('claim','note','blocker','submit'):
            result.append({'event_id':path.stem,'kind':saved['kind']})
    return result


def wrap_ready_error(workflow, other_workflows, role, native_id, resolve_prefix, *, released=None):
    """Whether a Codex thread may be closed: None, or the first reason it may not (the closing tool reads this).
    This does not classify prompts or choose a model."""
    why, duties = wrap_readiness(workflow, other_workflows, role, native_id, resolve_prefix, released=released)
    return why or (duties[0] if duties else None)


WRAP_DUTY_HEAD = 'この作業窓には、まだ終了を確認できない依頼があります: '


def wrap_readiness(workflow, other_workflows, role, native_id, resolve_prefix, *, released=None):
    """(why this thread cannot be matched to the request, or None; every duty it still holds on this board).
    A wrap goes on with duties and lists them; only closing the thread waits for them (CONTRACT.md#codex-worker-wrap-readiness)."""
    if role['agent'] != 'codex' or not re.fullmatch(CODEX_NATIVE_ID,native_id):
        return '締めの確認に、この Codex thread の完全な ID が要ります。', []
    if (workflow.get('request') or {}).get('source_policy') == 'encrypted-metadata-only':
        return '不透明な依頼は、作業元の記録で受領とこの窓の担当を照合してください。', []

    def claim_thread(w):
        actor = (w.get('claim') or {}).get('actor') or {}
        if actor.get('agent') != 'codex':
            return None
        address = actor.get('session_id')
        label = native_session('codex',address,[w['claim']])
        if not label or label[:8] != native_id[:8]:
            return label
        if re.fullmatch(CODEX_NATIVE_ID,label):
            return label
        resolved = resolve_prefix(label)
        if resolved:
            return resolved
        # Legacy claims can have an ambiguous 8-character label. The requester's launch note binds it to a full id.
        requester = (w.get('request') or {}).get('actor')
        launches = set()
        for note in w.get('notes', []):
            if not same_session(requester,note.get('actor')) or note['created_at'] > w['claim']['created_at']:
                continue
            launch = re.match(re.escape(CODEX_LAUNCHED)+r' ('+CODEX_NATIVE_ID+r') \(',note.get('summary',''))
            if launch:
                launches.add(launch[1])
        if len(launches) == 1:
            launched = next(iter(launches))
            if launched[:8] == label:
                return launched
        return label   # Incomplete proof for closing the assignment, still a potential match for an open request.

    from board_wrap_settlement import scope
    released = released or {}
    former = released.get(scope(workflow), {}).get('old_claim')
    duties = []
    if workflow.get('errors'):
        return '元の依頼の履歴に不整合があります。', []
    if workflow.get('status') == 'accepted' and not former:
        if not same_session(role, workflow.get('assigned_to')) or claim_thread(workflow) != native_id:
            return '元の依頼の引き受けを、この Codex thread と照合できません。', []
    elif (workflow.get('status') == 'abandoned' and not former and same_session(role, workflow.get('assigned_to'))
          and not names_successor(workflow)
          and claim_thread(dict(workflow, claim=workflow.get('claim') or workflow.get('last_claim'))) == native_id):
        # Withdrawn by its reviewer or by its requesting window (only they can: board_workflow + CONTRACT.md#requester-withdraw)
        # = nothing remains with this window, which held the claim. A withdrawal or release that names a successor
        # request is a transfer and keeps the stricter receipt above (board_wrap_settlement). Uncommitted work is the
        # Git gates' to see. Measured: a launch request withdrawn and continued in a new request to the same window
        # could never pass this check.
        pass
    elif (not former or not same_session(former['actor'], role)
          or claim_thread(dict(workflow, claim=former)) != native_id):
        if not former and same_session(role,workflow.get('assigned_to')) and claim_thread(workflow) == native_id:
            if workflow.get('status') == 'blocked' and workflow.get('blocker'):
                duties.append(f'元の依頼は相談待ちです。検収役が回答: {blocker_reply_command(workflow)} (note は答えにならない)。')
            elif workflow.get('status') == 'submitted' and workflow.get('submission'):
                duties.append(f"元の依頼は正式受領の確認待ちです。検収役 {_who(workflow.get('reviewer'))} の番"
                              f" (提出 {workflow['submission']['event_id']})。")
            elif workflow.get('status') in {'working', 'stale', 'revision'}:
                duties.append(f"元の依頼はこの窓の番です ({LABELS.get(workflow['status'], workflow['status'])})。"
                              " 窓を閉じる前に、 引き受けが切れていれば claim し直し、 確かめたこと・確かめていないこと・止まった理由で"
                              f" 今の状態を submit する (検収役 {_who(workflow.get('reviewer'))} の受け取りで閉じられる)。")
            else:
                return '元の依頼の正式受領または旧担当からの個別の引継ぎ受領を確認できません。', []
        else:
            return '元の依頼の正式受領または旧担当からの個別の引継ぎ受領を確認できません。', []
    native = {'agent':'codex', 'session_id':native_id}
    for w in other_workflows:
        open_work = w.get('errors') or w.get('status') not in {'accepted','abandoned'}
        if not open_work:
            continue
        # A never-claimed duplicate has no worker or reviewer handoff of its own.
        correction = released.get(scope(w), {})
        if (not w.get('errors') and correction.get('retired_native') == native_id
                and correction.get('retired_role') == role):
            continue  # The scoped successor tracks the role; direct native work is excluded from this proof.
        if (not w.get('errors') and w.get('status') == 'requested' and not w.get('claim')
                and correction.get('corrected_unclaimed')):
            continue
        if (not w.get('errors') and scope(w) in released and
                not any(same_session(addr, current) for addr in (role, native)
                        for current in (w.get('waiting_on'), w.get('reviewer')))):
            continue
        other_claim = claim_thread(w)
        belongs_here = other_claim in {native_id,native_id[:8]}
        claimed_elsewhere = other_claim and re.fullmatch(CODEX_NATIVE_ID,other_claim) and not belongs_here
        assigned_here = same_session(native,w.get('assigned_to')) or (
            same_session(role,w.get('assigned_to')) and not claimed_elsewhere)
        # A duty = this window reviews it or it waits on this window. Having made the request alone is not one: a request
        # whose reviewer is a role or another window outlives the requesting window (closing-sweep.md#wrap-close-requests).
        reviews_here = any(same_session(addr, w.get('reviewer')) for addr in (role, native))
        waits_here = any(same_session(addr, w.get('waiting_on')) for addr in (role, native))
        if belongs_here or assigned_here or reviews_here or waits_here:
            duties.append(wrap_duty_line(w, reviews_here and not (belongs_here or assigned_here)))
    return None, duties


WRAP_GOES_ON = ('起動文が「残る担当があれば止まる」 と言うのは、 窓を閉じる段の条件です。 締めは止めません。'
                ' wrap skill を始め、 上の担当はそのまま持ち、 締めの報告に並べてください。\n'
                '窓を閉じる段 (wrap-close の終わり・archive) では、 ここで止まり、 上の「次」 を先に済ませます。')
WRAP_UNREAD = ('\n掲示板では、 この窓の残りを確かめられませんでした。 締め (wrap) は始めてよい: 報告に、 確かめられなかったことと'
               ' 上の理由を書いてください。 窓を閉じる段 (wrap-close の終わり・archive) は、 確かめられるまで止まります。')


def names_successor(w):
    """Whether the request's withdrawal or its last release names another request (a transfer, not a plain stop)."""
    own = (w.get('request') or {}).get('event_id')
    refs = [*((w.get('withdrawal') or {}).get('references') or []),
            *((w.get('last_release') or {}).get('references') or [])]
    return any(isinstance(r, str) and r != own and re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[a-z0-9][a-z0-9-]{5,63}', r)
               for r in refs)


def wrap_duty_line(w, as_reviewer):
    """The one line a closing window reads for another open request: which request, its role there, the next move."""
    req = w.get('request') or {}
    rid = req.get('event_id') or '?'
    where = f"{(req.get('project') or {}).get('key') or '?'}/{req.get('thread_id') or '?'}"
    st = w.get('status') or 'invalid'
    if w.get('errors'):
        nxt = f'履歴の不整合を show --request {rid} --sync で読む'
    elif as_reviewer:
        sub = (w.get('submission') or {}).get('event_id')
        handover = (f'閉じた後も続けるなら検収役を渡す (handover --request {rid} --role reviewer --to <agent>'
                    ' --to-session <後継の役 id>)')
        if st == 'submitted' and sub:
            nxt = f'提出 {sub} を照らして accept か revise。 {handover}'
        elif st == 'blocked' and w.get('blocker'):
            nxt = f"相談に update --reply-to {w['blocker']['event_id']} で答える。 {handover}"
        else:
            nxt = f'{handover}。 やめるなら取り下げる (abandoned)'
    elif st in {'stale'} or w.get('claim_expired'):
        nxt = 'claim し直し、 今の状態を submit する'
    elif st == 'revision':
        nxt = '指摘に応えて submit し直す'
    elif st == 'requested':
        nxt = '引き受けて submit するか、 依頼元に取り下げか担当の handover を頼む'
    else:
        nxt = 'submit するか release する'
    mine = '検収役' if as_reviewer else '担当'
    return (f'{WRAP_DUTY_HEAD}{rid} ({where}、 {LABELS.get(st, st)}、'
            f' この窓 = {mine})。 次: {nxt}。')


LATE_NOTE_H=48     # inbox: a note added to a closed request is shown this long
LATE_NOTE_MAX=10   # ... at most this many, newest first; the rest as a count


def late_notes(threads, me, now):
    """inbox lines: notes another session added to a request `me` took part in after it was accepted or withdrawn. No
    view shows a closed request, and its watch has ended (measured: an answer "could not be done" on an accepted
    request was found only when the owner asked)."""
    out=[]
    for (pk,tid),t in sorted(threads.items()):
        w=t.get('workflow') or {}; evs=t.get('events') or []
        if w.get('status') not in {'accepted','abandoned'} or not evs: continue
        if (now-view.parse_ts(evs[-1]['created_at'])).total_seconds()>LATE_NOTE_H*3600: continue
        if not any(same_session(w.get(k),me) for k in ('requester','assignee','reviewer')): continue
        end=max((i for i,e in enumerate(evs) if e.get('kind') in ('accept','abandoned')),default=len(evs))
        for e in evs[end+1:]:
            if (e.get('kind')=='note' and not same_session(_actor(e),me) and not engine_mark(e)
                    and (now-view.parse_ts(e['created_at'])).total_seconds()<=LATE_NOTE_H*3600):
                out.append((e['created_at'],f"📎 {pk}/{tid} [{w.get('label')}] {e['event_id']} {_who(_actor(e))}: {' '.join(str(e.get('summary') or '').split())[:200]}"))
    out=[line for _,line in sorted(out,reverse=True)]
    return out[:LATE_NOTE_MAX]+([f'   ほか {len(out)-LATE_NOTE_MAX} 件 (show --request <id> で読む)'] if len(out)>LATE_NOTE_MAX else [])


def inbox_show(a, root, *, board_name=None, collect=None):
    """inbox / show for one board. `collect` (a list) gathers rows across boards instead of printing."""
    board_root=root
    with snapshot(root) if a.sync else contextlib.nullcontext(root) as root:
        events=read(root); now=view.now_utc(); all_threads=view.derive(events,now)
        if any(issue.unscoped for issue in events.invalid):
            raise ValueError('unscoped invalid history: inbox/request state cannot be determined')
        me={'agent':a.agent,'session_id':a.session}
        cfg=bc.load(root)
        threads={k:v for k,v in all_threads.items() if routes.sees(routes.catalog(cfg, k[0]), (v.get('workflow') or {}).get('waiting_on'), me) or (v.get('workflow') or {}).get('errors')
                 or (a.include_closed and v['closed'] and v.get('workflow') and view.participated(v,me))}
        if (a.command=='inbox' and not a.include_closed and cfg['audience']=='owner'
                and re.fullmatch(CODEX_NATIVE_ID,a.session) and any(
                    prefixed_native_address(((t.get('workflow') or {}).get('reviewer') or {}).get('session_id'))
                    for t in threads.values())):
            from board_wrap_settlement import verified_handoffs
            proofs = verified_handoffs(all_threads,now,a.session,audience=cfg['audience'],
                                       damaged=any(issue.unscoped for issue in events.invalid),
                                       invalid_keys={k for issue in events.invalid for k in issue.keys},corrections_for=a.agent)
            threads = {k:t for k,t in threads.items() if not proofs.get(
                (k[0],k[1],(t.get('workflow') or {}).get('request_id')),{}).get('corrected_unclaimed')}
        for p, why in view.history_warnings(events):
            print(f'ℹ️ history {p.name}: {why}', file=sys.stderr if a.json else sys.stdout)
        def delivery(thread):
            w=thread.get('workflow') or {}
            if (a.agent!='codex' or not same_session(me,w.get('assignee')) or w.get('errors')
                or w.get('status') not in {'requested','working','revision','stale','blocked'}):
                return None
            req=next((e for e in thread['live'] if e['event_id']==w['request_id']),None)
            if req and req['source_policy']=='ordinary':
                return parse_codex_details(req.get('details'))
            return None
        def outcome(pk, tid, thread):
            row = view.workflow_row(pk, tid, thread, reader=me)
            row['actionable'] = row['actionable'] and routes.sees(routes.catalog(cfg, pk), row.get('waiting_on'), me)
            fields=delivery(thread)
            if fields is not None:
                targets=git_delivery_targets(fields)
                if targets:
                    row['git_targets']=[{'mode':mode,'worktree':str(path)} for mode,path in targets]
                else:
                    row['git_delivery']=git_delivery_mode(fields)
            return row
        tag=(lambda row: dict(row,board=board_name)) if board_name else (lambda row: row)
        if a.command == 'show':
            found=[(pk,tid,t) for (pk,tid),t in all_threads.items() if request_matches((pk,tid),t,a.request)]
            if collect is not None:
                if len(found)==1: collect.append(tag(outcome(*found[0])))
                return
            if len(found) != 1: raise ValueError('request not found or ambiguous: '+a.request)
            pk,tid,t=found[0]; w=t['workflow']
            if getattr(a, 'verify_review_window', None):
                state = reduce_workflow(t['events'], now)
                receipt = routes.binding_chain(state, t['events'], a.verify_review_window)
                claim_id = state['claim']['event_id']
                print(json.dumps({'request': state['request']['event_id'], 'claim': claim_id, 'native': a.verify_review_window,
                                  'receipt': receipt, 'pinned': cfg.get('review_claim_receipts', {}).get(claim_id) == receipt}))
                return
            if a.wrap_ready:
                def resolve_prefix(prefix):
                    try: return _codex_threads().resolve(prefix)
                    except (OSError, ImportError): return None

                # The display view exposes a claim id. Readiness needs the actual claimant and assignment history.
                assignment = reduce_workflow(t['events'],now)
                others = (reduce_workflow(entry['events'],now) for entry in all_threads.values()
                          if entry is not t and (entry.get('workflow') or {}).get('request'))
                from board_wrap_settlement import verified_handoffs
                invalid_keys = {key for issue in events.invalid for key in issue.keys}
                if (pk, tid) in invalid_keys:
                    raise ValueError('締めの対象の依頼の履歴を確認できません。')
                native_id = os.environ.get('CODEX_THREAD_ID', '')
                held = []
                if cfg['audience'] == 'owner' and re.fullmatch(CODEX_NATIVE_ID, native_id):
                    from board_local_outbox import pending_for_window
                    pending = pending_for_window(board_root, events, native_id, reduce_workflow)
                    if pending:
                        held.append('この窓に関係する掲示板投稿が、この機械の送信箱に未配送で残っています: ' + ', '.join(pending)
                                    + f'。 次: 届くのを待つか、 deliver --root {board_root} で送る。')
                released = verified_handoffs(all_threads, now, native_id, audience=cfg['audience'],
                                             damaged=any(issue.unscoped for issue in events.invalid), invalid_keys=invalid_keys)
                why, duties = wrap_readiness(assignment, others, me, native_id, resolve_prefix, released=released)
                if why: raise ValueError(why)
                held += duties
                if held:
                    # Exit 3 = read, and work remains: the wrap goes on, the closing waits. The closing tool counts only 0 as
                    # ready to close; an older one reads 3 as a failed check, the side that keeps the thread open.
                    print(f'⏸ 締め (wrap) は始めてよい。 この窓を閉じるのはまだです。 この掲示板に残る担当 {len(held)} 件:')
                    for line in held:
                        print('  - ' + line.removeprefix(WRAP_DUTY_HEAD))
                    print(WRAP_GOES_ON)
                    sys.exit(3)
                if assignment['status'] == 'accepted':
                    print('✅ 元の依頼の正式受領と、この掲示板に残る担当を照合しました。')
                elif assignment['status'] == 'abandoned':
                    print('✅ 元の依頼は取り下げで閉じています。この掲示板に残る担当も照合しました。')
                else:
                    print('✅ 元案件の旧担当からの正式移管、個別の受領、この掲示板に残る担当を照合しました。')
                return
            pending=pending_delivery(board_root,root,events,pk,tid,w,me) if a.sync else []
            if a.json:
                row=outcome(pk,tid,t)
                if pending: row['pending_delivery']=pending
                print(json.dumps(row,ensure_ascii=False,indent=2))
            else:
                print(f"{pk}/{tid} [{w['label']}] request={w['request_id']}")
                print(w.get('title') or '')
                print('\n'.join(view.handoff_lines(w, notes='all')))
                fields=delivery(t)
                if fields is not None: print(git_delivery_instructions(fields))
                for item in pending:
                    print(f"同期時点で未配送（この機械の outbox）: {item['kind']} {item['event_id']}")
                for err in w.get('errors',[]): print('🔴 '+err)
                print(w.get('next_action') or 'この依頼は終了しています。')
            return
        if a.json:
            rows=[tag(outcome(pk,tid,t)) for (pk,tid),t in sorted(threads.items())]
            if collect is not None: collect.extend(rows); return
            print(json.dumps(rows,ensure_ascii=False,indent=2)); return
        if board_name: print(f'== board {board_name}')
        print(view.render(threads,events.invalid,surface=True,project=None,now=view.now_utc(),locked=False,board=board_name)
            or 'このセッション宛ての対応待ちはありません。')
        if a.include_closed:
            for (pk,tid),t in sorted(threads.items()):
                if t['closed']:
                    print(f"✓ {pk}/{tid} [{t['workflow']['label']}] (対応不要)")
                    print('\n'.join(view.handoff_lines(t['workflow'])))
        # Progress of requests this session filed or is assigned to but that are waiting on someone else:
        # not actionable, but the requester wants to see claims/submissions without reading history.
        mine=[]
        for (pk,tid),t in sorted(all_threads.items()):
            w=t.get('workflow') or {}
            if not w or same_session(w.get('waiting_on'),me) or w.get('status') in {'accepted','abandoned'}: continue
            if any(same_session(w.get(k),me) for k in ('requester','assignee','reviewer')):
                mine.append(f"⏳ {pk}/{tid} [{w.get('label')}] waiting on {address_label(w.get('waiting_on'))} — {w.get('title') or ''}")
        if mine: print('自分が関与する進行中 (対応は相手側):'); print('\n'.join(mine))
        late=late_notes(all_threads,me,now)
        if late: print(f'終わった依頼に後から付いた書き込み ({LATE_NOTE_H} 時間以内。 返事が要るかを読む):'); print('\n'.join(late))


def expand_args_file(argv):
    """argv with every `--args-file <file>` replaced by the options in it: a JSON object {"--summary": "…",
    "--checked": ["…", "…"], "--no-questions": true} (a list = the option once per item, true = a flag, false or null =
    left out). For a receipt or a submission whose text is longer than a command line should be (measured: review desks
    wrote a throwaway script each time to pass theirs). Not for approve-edit: the rule guard counts only the arguments it
    can read in the command itself (CONTRACT.md#edit-approval)."""
    out=[]; i=0
    while i<len(argv):
        word=argv[i]; name,eq,val=word.partition('=')
        if name!='--args-file': out.append(word); i+=1; continue
        if not eq:
            if i+1>=len(argv): raise ValueError('--args-file needs a file')
            val=argv[i+1]; i+=1
        i+=1
        if 'approve-edit' in argv: raise ValueError('approve-edit は --args-file を使わない: 守りの道具は command に書かれた引数だけを数える (CONTRACT.md#edit-approval)')
        try: d=json.loads(Path(os.path.expanduser(val)).read_text(encoding='utf-8'))
        except ValueError as ex: raise ValueError(f'--args-file {val}: JSON として読めない ({ex})') from ex
        if not isinstance(d,dict) or not all(isinstance(k,str) and re.fullmatch(r'--[a-z][a-z-]*',k) for k in d):
            raise ValueError(f'--args-file {val}: {{"--option": 値}} の形の JSON object を書く')
        for k,v in d.items():
            for x in (v if isinstance(v,list) else [v]):
                if x is True: out.append(k)
                elif x is False or x is None: continue
                elif isinstance(x,(str,int,float)): out.append(f'{k}={x}')
                else: raise ValueError(f'--args-file {val}: {k} の値は文字列か数か true (並べるなら list)')
    return out


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--args-file',metavar='JSON',help='more options from a file: {"--summary": "…", "--checked": ["…","…"], "--no-questions": true} (not for approve-edit)')
    ap.add_argument('command',choices=sorted(KINDS|{'inbox','show','retry','deliver','sessions','watch','touch','untouch','touching','boards','init','launch','pickup','release-ended','approve-edit','edit-approvals','codex-reconcile','git-preflight'}))
    ap.add_argument('--root',type=Path,help='the board directory (holds board.json and events/)')
    ap.add_argument('--direction-digest', help='digest of the existing, case-specific direction scope')
    ap.add_argument('--routine-receipt', metavar='PROFILE', help='use the registered ordinary receipt window')
    ap.add_argument('--decision-purpose', choices=('judgment','explicit','owner'), default='judgment')
    ap.add_argument('--decision-for', nargs=3, metavar=('PARENT','SUBMISSION','QUESTION'),
                    help='request a judgment for an existing submission, or join its canonical request')
    ap.add_argument('--board',help='a board in the workspace by name (`boards` lists them)')
    ap.add_argument('--all-boards',action='store_true',help='inbox / show: every unlocked board in the workspace')
    ap.add_argument('--workspace',type=Path,help='boards / --all-boards: the directory holding the checkouts (default: AGENT_BOARD_WORKSPACE, else the parent of the engine checkout)')
    ap.add_argument('--audience',help='init: owner | collaborators'); ap.add_argument('--encryption',help='init: none | git-crypt')
    ap.add_argument('--sources',help='init: comma-separated project keys whose collaborators read the board'); ap.add_argument('--branch',default='main',help='init: the branch posts go to')
    ap.add_argument('--name',help='init: board name (default: the checkout, or the project for <project>/board)')
    ap.add_argument('--readable',help='init: comma-separated public checkouts the readers can see anyway (default for a collaborators board: this engine\'s checkout)')
    ap.add_argument('--agent',choices=['claude','codex','human','other'])
    ap.add_argument('--session',help='stable task/session ID from the calling app; keep across compaction')
    ap.add_argument('--session-name',help='human-readable session label')
    ap.add_argument('--instance',help='optional host/surface metadata; not routing identity')
    ap.add_argument('--source',type=Path)
    ap.add_argument('--policy',choices=['ordinary','encrypted-metadata-only','no-post'])
    ap.add_argument('--project'); ap.add_argument('--repo'); ap.add_argument('--thread',help='thread id; today:<slug> = <local yyyy-mm-dd>-<slug>')
    ap.add_argument('--request'); ap.add_argument('--reply-to'); ap.add_argument('--event-id')
    ap.add_argument('--to',choices=['claude','codex','human','other'])
    ap.add_argument('--to-session'); ap.add_argument('--role',choices=['assignee','reviewer'])
    ap.add_argument('--expect-model',help='request/handover: refuse to post when the addressed session\'s actual model (its transcript) is known and does not match this tier (fable/opus) or model-id substring')
    ap.add_argument('--codex-work',choices=sorted(CODEX_WORK_FAMILY),help='owner board model policy: chore uses Sol; physics uses Astra')
    ap.add_argument('--effort',choices=EFFORTS,help=f'request to a role: the effort its worker starts on, in the launch record, the start_session arguments, the CLI line and the hand-off text (default: env {LAUNCH_EFFORT_ENV}, else the requester\'s CLAUDE_EFFORT); request/handover to a live session: report when its known effort differs')
    ap.add_argument('--reason',help='request to a role / launch --request for a Claude role: why its worker needs the top tier or max'
                    ' effort (what it must derive or judge); kept in the launch record and the hand-off line. The desktop launch'
                    ' check asks for it on machines that turn the premium gate on (claude-config multi-session-coordination.md#premium-launch-reason)')
    ap.add_argument('--effort-quote',help='request to a role / launch --request for a Claude role: the board owner\'s own words naming'
                    ' an effort below the board\'s launch_effort_floor (board.json), verbatim; without them such an effort is refused.'
                    ' Kept in the launch record')
    ap.add_argument('--model-quote',help='request to a role / launch --request for a Claude role: the board owner\'s own words naming'
                    ' a model whose tier the board\'s launch_model_allow (board.json) does not list, verbatim; without them such a model is'
                    ' refused. Kept in the launch record')
    ap.add_argument('--summary'); ap.add_argument('--acceptance')
    ap.add_argument('--deliverable',action='append',default=[]); ap.add_argument('--reference',action='append',default=[])
    # accept on a board with accept_review_form (CONTRACT.md#accept-review-form)
    ap.add_argument('--checked',action='append',default=[],help='accept (review form): a check you ran or compared and its result, e.g. "回した <command> → <要点>" or "<主張> を <path#anchor> と照らした → 合う" (repeatable; a bare commit or file is refused)')
    ap.add_argument('--verdict',action='append',default=[],help="accept (review form): the conclusion re-picked from the submission's own facts against the request's options: '<facts the submission lists> → <the option or conclusion they lead to>', or 'none: <why>' when the submission chooses no conclusion (repeatable, at least one)")
    ap.add_argument('--decided',action='append',default=[],help="accept (review form): a question the submission left to the requester, decided at review: '<問い> => <答え> (理由)' (repeatable)")
    ap.add_argument('--owner-ruling',action='append',default=[],help="accept (review form): a question that needs the owner's own ruling: '<ground>: <問い>' with a ground from the owner-asks GROUNDS (repeatable). note --request <id>: one the reviewer that accepted had left out of the acceptance (CONTRACT.md#owner-reclassify)")
    ap.add_argument('--no-questions',action='store_true',help='accept (review form): the submission left no question to the requester')
    ap.add_argument('--leftover',action='append',default=[],help="accept (review form): a follow-up of the submission's out-of-scope rest: 'in <where the confirmed policy is>: <rest>' or 'out: <rest>' (repeatable)")
    ap.add_argument('--ack-newer',action='append',default=[],help='accept / revise: an event id written after the submission'
                    ' by someone else (a note, update, blocker or submit) that you read before taking the submission; name every'
                    ' one (repeatable), or the post is refused with the list (CONTRACT.md#accept-ack-newer). submit: the same for'
                    ' the posts written after your claim, or after your own last submission on it (CONTRACT.md#submit-ack-newer)')
    ap.add_argument('--self-review',help="accept: the requesting window accepts a request marked for a separate reviewer"
                    " (CONTRACT.md#separate-reviewer): why the reviewer's window cannot take it, and the reviewer window started again")
    ap.add_argument('--spec-local',help='request / launch to a role: the spec file on the requester\'s side, named only in the'
                    ' worker\'s hand-off text and this machine\'s launch record, never in the post. A restricted request refuses'
                    ' --reference, so this is how its worker finds the spec; on an ordinary request it takes the place of the'
                    ' first --reference in the hand-off. Must exist; written as an absolute path')
    ap.add_argument('--review-target',action='append',default=[],help='request: a file the receiver reviews blind; refused '
                    'unless it is a referee copy (no comment text, scripts/check-review-target.py). Added to the references')
    ap.add_argument('--standing',action='store_true',help='request: a standing request of an owner board\'s request desk'
                    ' (a reviewer or scribe that serves until the requesting window closes; its closing submission is received'
                    ' by the requesting window under its own --session, with a review-standing-requester line). Only the desk\'s'
                    f' tools post it (ordinary, {REQUEST_DESK_ENV}=0); written into the details (CONTRACT.md#standing-request)')
    ap.add_argument('--review-desk',action='store_true',help='request --standing: the standing request of a reviewer desk'
                    ' (its requesting window may move a review that has not begun to the desk\'s role; CONTRACT.md#requester-handover)')
    ap.add_argument('--received',action='store_true',help='pickup: a watcher\'s mark that the request arrived; its window has'
                    ' read nothing yet, so the review does not count as begun (CONTRACT.md#requester-handover)')
    ap.add_argument('--not-blind',action='store_true',help='request: reads like a review, but the receiver may read the '
                    'repository and its records (claude-config multi-session-coordination.md#review-handoff)')
    ap.add_argument('--stage',choices=POLICY_STAGES,help='request: the policy stage (claude-config'
                    ' policy-before-implementation.md#delegating): policy = the deliverable is a policy only; implement = an'
                    ' implementation of a confirmed policy (add --policy-quote and/or --policy-ref); exempt = work that needs'
                    ' no policy stage (add --stage-reason). Written in the request\'s details; a board whose board.json sets'
                    ' policy_stage_check prints a notice for an unmarked request (CONTRACT.md#policy-stage-check)')
    ap.add_argument('--policy-quote',help='request --stage implement: the owner\'s words confirming the policy, verbatim')
    ap.add_argument('--policy-ref',help='request --stage implement: the committed file holding the confirmed policy')
    ap.add_argument('--stage-reason',help='request --stage exempt: \'<item number 1-8 of policy-before-implementation.md'
                    '#no-policy-stage>: <one line>\'')
    ap.add_argument('--lease-hours',type=float,default=12)
    ap.add_argument('--release',action='store_true',help='pickup: end your own current pickup on --request (CONTRACT.md#pickup-release)')
    ap.add_argument('--takeover-notice',metavar='NOTE_ID',help="handover --role reviewer: take the reviewer role of a request whose native reviewer went quiet, citing this role's earlier note on the request (CONTRACT.md#reviewer-takeover)")
    ap.add_argument('--takeover',metavar='PICKUP_ID',help="pickup: end another window's pickup on the owner's words, then pick up (needs --owner-quote; CONTRACT.md#pickup-release)")
    ap.add_argument('--owner-quote',help='pickup --takeover: the owner\'s words, verbatim, as said in a window on this machine')
    ap.add_argument('--owner-session',help='pickup --takeover: the window (native id) where the owner said them, when it is not this one')
    ap.add_argument('--write-after',metavar='ISO_TIME',help='release-ended: post releases only from this time on; before it (or without it) record the candidates only')
    ap.add_argument('--sync',action='store_true',help='read latest remote inbox in an isolated checkout')
    ap.add_argument('--verify-review-window',metavar='FULL_ID',help='show --sync: verify the legacy standing claim and its two native confirmations')
    ap.add_argument('--wrap-ready',action='store_true',help='show --sync: what the current Codex thread still holds on this board (0 = nothing, 3 = open work: wrap, do not close, 1 = unread)')
    ap.add_argument('--preview',action='store_true',help='validate and show the proposed event without posting')
    ap.add_argument('--wait-request',metavar='REQUEST_ID',help=f'inbox / show --sync: first wait until this request is on the board (up to {WAIT_REQUEST_MIN} minutes; exit 4 = its background delivery failed, 3 = it did not land; CONTRACT.md#background-delivery)')
    ap.add_argument('--foreground-delivery',action='store_true',help='request: post in this command, as before (the default for a request that prints the desktop start_session arguments on an owner board is to deliver it in the background; CONTRACT.md#background-delivery)')
    ap.add_argument('--json',action='store_true',help='inbox: waiting rows; show: one request object; boards: the list; warnings go to stderr')
    ap.add_argument('--include-closed',action='store_true',help='inbox: also show completed requests involving this exact session (not actionable)')
    ap.add_argument('--interval',type=float,default=30,help='watch: seconds between remote checks (default transport: one ls-remote round trip; when the branch moved, a fetch, and a full read only when the watched thread changed; clone transport: a full read)')
    ap.add_argument('--launch',action='store_true',help='request to a role: start the worker now with the printed CLI command (background session; the id is printed)')
    ap.add_argument('--no-launch',action='store_true',help=f'request to a role: only print the command even when {LAUNCH_DEFAULT_ENV}=1 (that default applies to owner boards only)')
    ap.add_argument('--surface',choices=['background','desktop','card','agent'],help=f'request to a role: desktop = print the desktop app\'s start_session arguments (the worker is listed in the app); card = the same arguments as a proposal the owner presses (the default of a requester that cannot open a Claude window, on a board with launch_visible); background = the CLI line (default; env {LAUNCH_SURFACE_ENV}); agent = the requester runs it as its own subagent (Agent tool, not listed in the app: work the owner does not watch)')
    ap.add_argument('--title',help='request to a role (--surface desktop, or a Codex role): the worker\'s title in the app\'s list (default: the summary\'s first clause); the model\'s family is added at the end in brackets, in place of any model or effort the title ends with (window_name.py)')
    ap.add_argument('--launch-host',help='request to a Codex role: the machine that starts the worker (default: this one). Written in the request; another machine\'s session starts it with `launch --request <id>`, this one does not')
    ap.add_argument('--launch-cwd',help='request to a Codex role: the worker\'s working directory (default: the workspace). A sealed blind-review judge is not a board worker: the worker starts it with codex-app-launch.py start --sealed (cold-eyes-isolation.md#board-blind-variant)')
    ap.add_argument('--launch-writable-root',action='append',default=[],metavar='DIR',help='request to a Codex role: a directory'
                    ' outside the working directory that the worker writes (repeatable; `~` expanded, relative = from here). The'
                    ' thread runs unattended and cannot be given one later. Written in the request (one launch-writable-root line'
                    ' each), so `launch --request <id>` on another machine starts it the same way. Must be a directory on the'
                    ' machine that starts the worker; `/`, the home directory and its parents are refused. A repository\'s `.git`'
                    ' stays read-only unless its git dir is named too')
    ap.add_argument('--git-delivery',choices=GIT_DELIVERY_MODES,help='ordinary request to Codex: worker (default for repo changes),'
                    ' requester (explicitly takes commit and push for this request), or read-only (no repo writes)')
    ap.add_argument('--git-target',action='append',nargs=2,default=[],metavar=('MODE','DIR'),
                    help='ordinary Codex request or git-preflight: one worktree and its delivery mode, repeat for each target')
    ap.add_argument('--listed',action='store_true',help='request to a Codex role: leave this worker\'s window out of the sidebar sections'
                    ' (codex_sections), so it stays in sight in the app\'s list')
    ap.add_argument('--background-quote',help='request to a role / launch --request for a Claude role with --surface background, on a board with launch_visible: the owner\'s'
                    ' own words choosing a worker the app does not list, verbatim, from the owner\'s latest input in this window; without them it is refused')
    ap.add_argument('--headless-reason',help='request to a Codex role with --surface background: why a headless `codex exec` (listed nowhere in the Codex app) instead of the app-visible launch')
    ap.add_argument('--detach',action='store_true',help='request / launch to a role with --surface desktop: detach the worker from the requester once its model is right (default: it stays the requester\'s child, listed under it)')
    ap.add_argument('--worktree',action='store_true',help='request / launch to a Claude role: the worker works in a git worktree of its own'
                    ' (when it shares files with a parallel writer); merging its branch into main needs the owner\'s OK. Default: the'
                    ' repository\'s own working tree on main (a background CLI worker is started with worktree.bgIsolation none)')
    ap.add_argument('--dialogue',action='store_true',help='request / launch to a Claude role: the worker is a research dialogue window'
                    ' (research and drafting with the owner only): its hand-off says it writes no repository file, runs no git and'
                    ' hands what it places in the shared notes folder or its scratchpad to the requester; written into the request\'s'
                    ' details (worker-kind: dialogue), so `launch --request` reads it (CONTRACT.md#dialogue-worker-handoff)')
    ap.add_argument('--nested',action='store_true',help='request / launch to a role with --surface desktop: the default (the worker stays the requester\'s child); accepted so older command lines still run')
    ap.add_argument('--model-ok',action='store_true',help='claim: the requester or the owner accepted the model this session runs although the request was launched for another')
    ap.add_argument('--subagent-ok',action='store_true',help='claim: the requester or the owner accepted a subagent (Agent tool) for a request launched for a desktop window')
    ap.add_argument('--reviewer',help='request: the session that receives the submission (default: the requester; env '
                    f'{DEFAULT_REVIEWER_ENV} with <project> on an owner board). A role id outlives this session; posted as a reviewer handover right after the request')
    ap.add_argument('--reviewer-agent',choices=('claude','codex','other'),
                    help='ordinary request: product of the independent full native ID supplied with --reviewer')
    ap.add_argument('--max-minutes',type=float,default=720,help='watch: give up after this long (exit 3; each end wakes the session once, and its requester too)')
    ap.add_argument('--since',help='watch --request: treat events after this event id as new (resume after a restart)')
    ap.add_argument('--quiet-kind',action='append',default=[],choices=sorted(KINDS),
                    help='watch --request: event kind that does not end the watch (repeatable, e.g. note); shown with the next'
                    ' waking event. Without --request, watch --session wakes when a new request or turn reaches that session'
                    ' (CONTRACT.md#watch-session)')
    ap.add_argument('--path',action='append',default=[],help='touch / untouch / touching: a file or directory below the workspace (repeatable; relative = from the workspace)')
    ap.add_argument('--hours',type=float,default=12,help='touching: declarations older than this no longer hold a path (a session that died)')
    # approve-edit (CONTRACT.md#edit-approval) / edit-approvals
    ap.add_argument('--file',help='approve-edit: the protected file the worker applies (absolute path)')
    ap.add_argument('--candidate',help='approve-edit: the full text the worker applies (absolute path); its SHA-256 is written')
    ap.add_argument('--region',action='append',default=[],help='approve-edit: a region the rule guard\'s --dry-run stopped (authority:…; repeatable)')
    ap.add_argument('--stopped',help='approve-edit: why the guard stopped the change (the gist of its --dry-run output)')
    ap.add_argument('--nothing-lost',help='approve-edit: one line on why no constraint is lost')
    ap.add_argument('--relax-why',help='approve-edit: for a change stopped on a relaxing word, where the word is and why it does not relax')
    ap.add_argument('--target-mode',choices=['100644','100755'],help='approve-edit: the mode the worker applies (default: the file\'s, or the candidate\'s for a new file)')
    ap.add_argument('--approval-unused',action='append',default=[],metavar="'<repo>/<file>: <why>'",
                    help='accept: a file this request\'s reviewer approved that will not be applied, with the reason (repeatable)')
    ap.add_argument('--date-from',help='edit-approvals: first day (YYYY-MM-DD, UTC)')
    ap.add_argument('--date-to',help='edit-approvals: last day (YYYY-MM-DD, UTC)')
    ap.add_argument('--wait',action='store_true',help='touching --path: return only when no earlier session holds the paths (background)')
    a=ap.parse_args(expand_args_file(sys.argv[1:]))
    if a.reviewer_agent and (a.command!='request' or a.policy!='ordinary' or a.routine_receipt or a.decision_for
                             or not routes.UUID.fullmatch(a.reviewer or '') or a.reviewer in (a.to_session,a.session)
                             or not routes.UUID.fullmatch(a.to_session or '')):
        ap.error('--reviewer-agent requires an ordinary request with a distinct full native --reviewer and --to-session')
    if a.command=='git-preflight':
        if bool(a.source)==bool(a.git_target):
            ap.error('git-preflight needs either --source <actual worktree root> or one or more --git-target MODE DIR')
        targets = git_delivery_targets({'git-target': [' '.join(pair) for pair in a.git_target]})
        failures=[]
        for mode, worktree in targets or [('worker', a.source.expanduser())]:
            try: git_preflight(worktree, mode)
            except ValueError as exc: failures.append(f'{worktree}: {exc}')
        if failures: raise ValueError('\n'.join(failures))
        return
    if a.git_target:
        if (a.command!='request' or a.to!='codex' or a.git_delivery or a.decision_for
                or (a.policy and a.policy!='ordinary') or a.surface=='agent'):
            ap.error('--git-target is for ordinary independent Codex requests, without --git-delivery')
        targets = git_delivery_targets({'git-target': [' '.join(pair) for pair in a.git_target]})
        a.git_target = [f'{mode} {home_tilde(str(path))}' for mode,path in targets]
    if a.git_delivery and (a.command!='request' or a.to!='codex' or
                           (a.surface=='agent' and a.git_delivery!='read-only')):
        ap.error('--git-delivery is for ordinary requests to Codex; --surface agent only supports read-only')
    if a.takeover_notice and not (a.command == 'handover' and a.role == 'reviewer' and a.to_session == a.session):
        ap.error('--takeover-notice is for handover --role reviewer to the posting role itself (CONTRACT.md#reviewer-takeover)')
    if a.routine_receipt:
        ordinary_request = a.command == 'request' and a.no_launch and not a.launch and not a.decision_for
        reviewer_transfer = a.command == 'handover' and a.role == 'reviewer'
        if a.policy != 'ordinary' or not (ordinary_request or reviewer_transfer):
            ap.error('--routine-receipt requires an ordinary no-launch request or a reviewer handover')
    if a.decision_purpose != 'judgment' and not re.fullmatch(r'[0-9a-f]{64}', a.direction_digest or ''):
        ap.error('a case-specific direction requires its scope digest')
    if a.direction_digest is not None and a.decision_purpose == 'judgment':
        ap.error('--direction-digest is only for a case-specific direction')
    if a.decision_purpose != 'judgment' and not a.decision_for:
        ap.error('--decision-purpose requires --decision-for')
    if a.decision_for:
        if a.command != 'request' or a.policy != 'ordinary' or not a.project or not a.no_launch or a.launch:
            ap.error('--decision-for requires an ordinary request with --project and --no-launch')
        thread = decisions.thread_for(a.project, *a.decision_for)
        if a.thread and a.thread != thread:
            ap.error('the decision thread is derived from the source version and question')
        a.thread = thread
    if a.command=='boards': return cmd_boards(a)
    if a.command=='init': return cmd_init(a,ap)
    if a.command=='edit-approvals': return cmd_edit_approvals(a)
    if a.command=='deliver':
        # The background deliverer (CONTRACT.md#background-delivery): posts this machine's queue for the board in the order
        # it was saved, then exits. Any session may run it by hand; it waits while another deliverer holds the lock.
        a.root=bc.resolve(a.root,a.board)
        posted,failed=deliver_queue(a.root)
        for eid in posted: print('posted '+eid)
        for eid in failed: print('\n'.join(failure_lines(a.root,eid,delivery_failure(a.root,eid))))
        if not posted and not failed: print('deliver: 配送待ちは無い')
        if failed: sys.exit(1)
        return
    if a.wait_request and (a.command not in {'inbox','show'} or not a.sync):
        ap.error('--wait-request is for inbox / show with --sync (a worker waiting for its request to land)')
    edit_cmd=a.command=='approve-edit'   # CONTRACT.md#edit-approval: a note to the submission, built and gated below
    if edit_cmd:
        if not a.request: ap.error('approve-edit needs --request (the request whose submission you reviewed)')
        a.command='note'
        a.summary=a.summary or f"保護された file の承認 (検収係): {Path(a.file or '?').name}"
    if a.command=='release-ended':   # an unattended job: it posts as this machine's janitor, never as a window
        a.agent=a.agent or 'claude'; a.session=a.session or RELEASE_ENDED_SESSION
    if not a.agent: ap.error('--agent is required')
    if not a.session and a.agent=='codex': a.session=os.environ.get('CODEX_THREAD_ID')
    if not a.session and a.agent=='claude': a.session=os.environ.get('CLAUDE_CODE_SESSION_ID')  # native UUID the harness exports (desktop + CLI)
    if not a.session and a.command!='sessions': ap.error('--session requires the actual native session ID')
    if a.command=='request':
        try: a.session=request_session(a)
        except ValueError as e: ap.error(str(e))
    if a.thread and a.thread.startswith('today:'): a.thread=f"{view.dt.date.today():%Y-%m-%d}-{a.thread[6:]}"  # local date, any shell
    if a.thread and '/' in a.thread:
        try: a.thread=thread_id_arg(a.thread,a.project)
        except ValueError as e: ap.error(str(e))
    if a.include_closed and a.command != 'inbox': ap.error('--include-closed is for inbox only')
    if a.effort and a.command not in {'request','handover','launch'}: ap.error('--effort is for request, handover and launch only')
    if a.spec_local:
        if a.command not in {'request','launch'}: ap.error('--spec-local is for request and launch only')
        p=Path(a.spec_local).expanduser()
        if not p.is_file(): ap.error(f'--spec-local: no such file: {a.spec_local}')
        a.spec_local=str(p.resolve())
    if a.detach and a.nested: ap.error('--detach and --nested contradict (nested is the default)')
    if a.codex_work and a.command not in {'request','launch','codex-reconcile'}: ap.error('--codex-work is for request, launch and codex-reconcile')
    if a.dialogue:
        if a.command not in {'request','launch'}: ap.error('--dialogue is for request and launch only')
        try: dialogue_gate(True,a.surface,a.worktree,codex=(a.command=='request' and bool(a.to) and a.to!='claude'))
        except ValueError as e: ap.error(str(e))
    if a.reason and a.command not in {'request','launch'}: ap.error('--reason is for request and launch only')
    if a.effort_quote and a.command not in {'request','launch'}: ap.error('--effort-quote is for request and launch only')
    if a.background_quote and (a.command not in {'request','launch'} or a.surface!='background' or (a.command=='request' and a.to!='claude')):
        ap.error('--background-quote is for request and launch of a Claude role with --surface background')
    if a.model_quote and a.command not in {'request','launch','codex-reconcile'}: ap.error('--model-quote is for request, launch and codex-reconcile')
    if a.command=='submit':
        # The review form's fields belong to the receipt (accept): submit kept none of them and said nothing (measured:
        # a worker's checks and leftovers passed this way were missing from the submission, and the review ran them again).
        form=[f for f,v in (('--checked',a.checked),('--verdict',a.verdict),('--decided',a.decided),('--owner-ruling',a.owner_ruling),
                             ('--no-questions',a.no_questions),('--leftover',a.leftover)) if v]
        if form: ap.error(f"{', '.join(form)} は受け取り (accept) の欄なので submit では使えない (submit は書かない)。 回した確かめと残りは"
                          " --summary か結果の file (--deliverable) に書く (CONTRACT.md#accept-review-form)")
    if a.owner_ruling and a.command not in {'accept','submit'} and (a.command!='note' or a.policy!='ordinary' or not a.request):
        # kept by accept and by a note on an accepted request only; any other command dropped it and said nothing
        ap.error("--owner-ruling は受け取り (accept) か、 受け取った後の note --request <依頼 id> (ordinary の依頼) に書く (CONTRACT.md#owner-reclassify)")
    if a.command == 'show' and not a.request: ap.error('show requires --request')
    if a.wrap_ready and (a.command != 'show' or not a.sync or a.all_boards or a.json or a.agent != 'codex'):
        ap.error('--wrap-ready requires show --sync --agent codex on one board')
    if a.verify_review_window and (a.command != 'show' or not a.sync or not a.request or a.all_boards or a.wrap_ready
                                   or not routes.UUID.fullmatch(a.verify_review_window)):
        ap.error('--verify-review-window requires a full native ID and show --request --sync on one board')
    if a.all_boards:
        if a.command not in {'inbox','show'}: ap.error('--all-boards is for inbox / show')
        found=bc.discover(a.workspace)
        for b in found:
            if not b['config']: print(f"⚠️ board {b['name']} not read: {'locked' if b['locked'] else b['error']}",file=sys.stderr)
        rows=[] if (a.json or a.command=='show') else None
        for b in (b for b in found if b['config']): inbox_show(a,b['root'],board_name=b['name'],collect=rows)
        if a.command=='show':
            if len(rows)!=1: raise ValueError('request not found or ambiguous across boards: '+a.request)
            if a.json: print(json.dumps(rows[0],ensure_ascii=False,indent=2))
            else: print(f"board {rows[0]['board']}: rerun with --board {rows[0]['board']} for the full view")
        elif a.json: print(json.dumps(rows,ensure_ascii=False,indent=2))
        return
    if is_codex_role_request(a):
        # A Codex role's worker is started so the owner sees it in the Codex app (CONTRACT.md#codex-worker-launch);
        # the headless `codex exec` is listed nowhere there and is chosen only with a reason.
        if a.surface in ('desktop','card'):
            ap.error(f'--surface {a.surface} は Claude の worker 用。 Codex の可視窓は --surface を省略する')
        if a.surface=='agent':
            parent_id=re.fullmatch(r'[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', a.session or '')
            if a.agent!='codex' or not parent_id or not (a.reason or '').strip():
                ap.error('Codex の --surface agent は同じターンで使う小さな照合用。親の native session id と --reason を指定する')
            if a.launch or a.launch_host or a.launch_cwd or a.launch_writable_root or a.worktree:
                ap.error('Codex の --surface agent は親の内部で動く。独立した起動、機械、作業場所は指定できない')
        if a.surface=='background' and not (a.headless_reason or '').strip():
            ap.error("headless の codex exec は Codex アプリのどこにも出ない = 本人か依頼元が選んだときだけ: --headless-reason '<理由>' を付ける")
        if a.launch_writable_root:
            # checked before anything is posted; a dir on another machine is checked there by `launch --request`
            here=same_host(a.launch_host or this_host(),this_host())
            try: a.launch_writable_root=normalize_writable_roots(a.launch_writable_root,check_exists=here)
            except ValueError as e: ap.error(str(e))
    elif a.launch_writable_root and a.command=='request' and a.to=='claude':
        ap.error('--launch-writable-root は Codex の worker の sandbox に書き込み可の dir を渡す option。 Claude の worker は'
                 ' その sandbox を持たない = 渡す先が無い (要らない)')
    elif any((a.launch_host,a.launch_cwd,a.headless_reason,a.launch_writable_root,a.listed)):
        ap.error('--launch-host / --launch-cwd / --launch-writable-root / --headless-reason は Codex の役割 id 宛ての request だけ')
    a.root=bc.resolve(a.root,a.board)
    ws=touch_base(a.root)
    if a.command=='launch':
        # --preview: shown, nothing written or started (measured: a Codex worker was started by a launch typed as a preview)
        _OUTBOX['dry']=bool(a.preview)
        try: cmd_launch(a)
        finally: _OUTBOX['dry']=False
        if a.preview: print('  (preview = 起こしていない。 上の hand-off 文・引数・起動の記録も書いていない)')
        return
    if a.command=='codex-reconcile':
        cmd_codex_reconcile(a); return
    if a.command=='pickup':
        cmd_pickup(a); return
    if a.command=='release-ended':
        cmd_release_ended(a); return
    if a.command == 'touching':
        # Read-only. With --path the verdict covers the whole board (a file is one file whichever thread declared it);
        # --project / --thread narrow only the listing. Exit 2 = an earlier session holds a path, 3 = --wait timed out.
        me=(a.agent,a.session); labels={norm_touch(x,ws):x for x in a.path}; paths=list(labels); deadline=time.time()+a.max_minutes*60
        while True:
            with snapshot(a.root) if (a.sync or a.wait) else contextlib.nullcontext(a.root) as root:
                events=read(root)
            if paths:
                lines,blocked=touch_verdict(touch_state(events,view.now_utc(),a.hours),me,paths,labels)
                if blocked and a.wait:
                    if time.time()+a.interval<=deadline: time.sleep(a.interval); continue
                    print('\n'.join(lines)); print('touching: 時間切れ (先の session がまだ持っている)'); sys.exit(3)
                print('\n'.join(lines)); sys.exit(2 if blocked else 0)
            state=touch_state(events,view.now_utc(),a.hours,project=a.project,thread=a.thread)
            for (agent,sid),st in sorted(state.items(),key=lambda kv: kv[1]['last']):
                print(f"{st['name'] or '—'} ({agent}/{sid[:8]}) 最後の宣言 {st['last'][:16]}Z{' ← この session' if (agent,sid)==me else ''}")
                if st.get('summary'): print(f"    「{st['summary'][:200]}」")
                for p,(since,thr) in sorted(st['paths'].items()): print(f'    {p}  ({since[:16]}Z から、 {thr})')
            if not state: print(f'いま file を宣言している session はありません (過去 {a.hours:g} 時間)。')
            if a.thread:
                # Everything the thread ever declared or cited, released or not: where a closing sweep finds the day's work.
                notes=[e for e in events if e.get('kind')=='note' and e.get('thread_id')==a.thread and e.get('touches')
                       and (not a.project or (e.get('project') or {}).get('key')==a.project)]
                repos=sorted({p.split('/')[0] for e in notes for p in e['touches'] if p!=NONE_TOUCH and not p.startswith('h:')})
                refs=list(dict.fromkeys(r for e in notes for r in e.get('references') or []))
                if repos: print('この thread で宣言された repo: '+', '.join(repos))
                if refs: print('この thread の touch / untouch が挙げた参照: '+', '.join(refs))
            if not a.sync: print('(手元の写し。 最新は --sync)')
            return
    if a.command == 'watch':
        # A post is a record, not a push: a session working on a request sees the other side's note,
        # answer or review only when it reads again. Run this in the background after claim/request
        # (Claude: Bash run_in_background) so the session is woken when the other side writes to the thread.
        if not a.request:
            # The session's whole inbox (a role id waiting for its next request): it wakes on a new turn only, so a
            # thread's event id (--since) and the kinds that keep a thread's watch going (--quiet-kind) do not apply.
            if a.since or a.quiet_kind: ap.error('watch --session (--request なし) は新しい依頼か番だけで起きる = --since・--quiet-kind は --request と使う')
            watch_session(a); return
        me={'agent':a.agent,'session_id':a.session}; deadline=time.time()+a.max_minutes*60; key=None; seen=None
        quiet=set(a.quiet_kind); pending=[]
        # Default transport: between reads, the remote's branch head is asked with `ls-remote` (one round trip, no
        # transfer) every --interval seconds, and the local `last-push` note of this machine's posters every
        # NOTIFY_POLL_S. Either moving means a post somewhere on the board; the branch is then fetched and the board is
        # read again only when this thread's directory changed (a full read of a board of ~5000 events took tens of
        # CPU seconds, measured, and with many sessions posting the branch moves every minute). `moved` stays set until
        # a fetch succeeds, so a failed sync is retried. The clone transport reads every interval.
        repo=bt.Repo(a.root) if bt.transport()!='clone' else None; last_remote=last_note=None; next_remote=0.0
        last_tree=None; moved=False; ids=[]; specs=None
        def spec_news():
            """Print the new commits to the request's spec and return True, or False."""
            new=specs.news() if specs else []
            if new:
                print('\n'.join([f'📄 依頼書か依頼書が指す file に、 ほかの窓の commit が {len(new)} 件入った (読み直してから続ける):',*spec_change_lines(new),
                                 '→ 続きを見張る (background): '+watch_command(a,*([f'--since {ids[-1]}'] if ids else []))]))
            return bool(new)
        # A request saved here and still in this machine's delivery queue is waited for locally (no network); when the
        # deliverer gave up on the request or on its follow-ups (the reviewer handover), the watch says so and ends:
        # that exit is how a requester hears of a failed background delivery (CONTRACT.md#background-delivery).
        while any(e.get('request_id')==a.request for e,_ in queued_events(a.root)):
            if time.time()+2>deadline: print('watch: 配送待ちのまま時間切れ (この機械の送信箱 = deliver --root '+str(a.root)+' で送れる)'); sys.exit(3)
            time.sleep(2)
        bad=failed_for_request(a.root,a.request)
        if bad:
            for eid,rec in bad: print('\n'.join(failure_lines(a.root,eid,rec)))
            sys.exit(4)
        while True:
            try:
                if repo is not None and key is not None:
                    # the remote is asked once per --interval (one SSH round trip); the local note every NOTIFY_POLL_S
                    note=repo.notified(); remote=last_remote
                    if time.time()>=next_remote: remote=repo.ls_remote(); next_remote=time.time()+a.interval
                    if (remote,note)!=(last_remote,last_note): moved=True; last_remote,last_note=remote,note
                    if moved:
                        sha=repo.fetch(); fetched(a.root,sha)   # the snapshot below reuses this fetch
                        # the commit compared becomes the remote baseline: a tracking ref another process moved back
                        # under us makes the next ls-remote differ again, so the newer post is looked at
                        last_remote=sha
                        moved=repo.subtree(sha,watch_thread_dir(key))!=last_tree
                    if not moved:
                        if spec_news(): return
                        if time.time()+NOTIFY_POLL_S>deadline: print('\n'.join(watch_timeout_lines(a,ids,pending))); sys.exit(3)
                        time.sleep(NOTIFY_POLL_S); continue
                note_before=repo.notified() if repo is not None else ''; read_t0=time.time()
                with snapshot(a.root,fresh=key is None) as root:
                    read_sha=fetched_sha(a.root) if repo is not None else ''
                    events=read(root)
                    if key is None:
                        found=[k for k,t in view.derive(events,view.now_utc()).items() if request_matches(k,t,a.request)]
                        if len(found)!=1: raise ValueError('request not found or ambiguous: '+a.request)
                        key=found[0]
                        # the baseline is what this read saw, taken before it: a post that lands during the read (which
                        # takes tens of seconds on a large board) differs from it and is looked at, never taken as seen
                        if repo is not None: last_remote,last_note=read_sha,note_before; next_remote=time.time()+a.interval
                    thread=[e for e in events if (e['project']['key'],e['thread_id'])==key]
                if os.environ.get('AGENT_BOARD_WATCH_TRACE'):   # one line per full read (tests, measuring)
                    print(f"watch: read {read_sha[:12] or '-'} {time.time()-read_t0:.1f}s {time.strftime('%H:%M:%S')}",file=sys.stderr)
                # the commit just read, not the tracking branch (another process may have fetched past it meanwhile)
                if repo is not None: last_tree=repo.subtree(read_sha,watch_thread_dir(key)) if read_sha else None; moved=False
            except Exception as ex:  # noqa: BLE001  only sync failures are retried, see transient_sync_error
                if not transient_sync_error(ex): raise
                print('watch: 同期に失敗 ('+(str(ex).splitlines() or [type(ex).__name__])[0][:200]+')、 '
                      +str(int(a.interval))+' 秒後にやり直す',file=sys.stderr)
                if time.time()+a.interval>deadline:
                    # the last read failed: "no new posts" would be a claim the watch could not check
                    print('watch: 時間切れ。 最後の同期に失敗したので、 新しい書き込みが無いとは確かめていない (読み直す = show --request '
                          +a.request+' --sync)'); sys.exit(3)
                time.sleep(a.interval); continue
            ids=[e['event_id'] for e in thread]
            if seen is None:
                if a.since and a.since not in ids: raise ValueError('--since event not in this thread: '+a.since)
                closed=watch_closed_line(thread,a.since,ids)
                if closed: print(closed); return
                seen=set(ids[:ids.index(a.since)+1]) if a.since else set(ids)
                specs=spec_watch_for(a,thread,ws)
            new=watch_wake(thread,seen,me,quiet,pending)
            if new:
                print('\n'.join(watch_report(key,new,thread,me,root=a.root,agent=a.agent,session=a.session,
                                              request=a.request,quiet=quiet)))
                return
            seen.update(ids)
            if time.time()+a.interval>deadline: print('\n'.join(watch_timeout_lines(a,ids,pending))); sys.exit(3)
            if repo is None:
                if spec_news(): return
                time.sleep(a.interval); continue
            next_remote=time.time()+a.interval   # just read: the next remote check is a full interval away; the note is polled meanwhile
    if a.command=='sessions':
        with snapshot(a.root) if a.sync else contextlib.nullcontext(a.root) as root:
            events=read(root)
            for p, why in events.invalid:
                print(f'🔴 invalid history (address list may be incomplete): {p.name}: {why}')
            for p, why in view.history_warnings(events):
                print(f'⚠️ history {p.name}: {why}')
            # Directory derived from history: who posted as whom, what they called themselves, where they were
            # last seen, and what is waiting on them. Roles (resident-*/role-*) are stable addresses a human
            # assigns to a session; native ids are ephemeral per session. Never a liveness registry.
            # A role id is one address whichever vendor acts under it (CONTRACT.md#role-any-agent): one row, its agents joined.
            seen={}; agents={}
            def key(agent, sid):
                if is_role(sid): agents.setdefault(sid,set()).add(agent); return ('*',sid)
                return (agent,sid)
            for e in events:
                act=e.get('actor',{})
                if act.get('session_id'):
                    k=key(act['agent'],act['session_id']); r=seen.setdefault(k,{'name':None,'instance':None,'last':None,'n':0,'projects':set()})
                    r['n']+=1; r['last']=max(r['last'] or '',e.get('created_at','')); r['projects'].add((e.get('project') or {}).get('key'))
                    if act.get('task') and act.get('task')!='workflow' and len(act['task'])<=80: r['name']=act['task']  # early writers stored the summary here
                    if act.get('instance'): r['instance']=act['instance']
                for x in [e.get('assignee',{}),e.get('target',{})]:
                    if isinstance(x,dict) and x.get('session_id'): seen.setdefault(key(x['agent'],x['session_id']),{'name':None,'instance':None,'last':None,'n':0,'projects':set()})
            threads=view.derive(events,view.now_utc()); waiting={}
            for (pk,tid),t in threads.items():
                w=(t.get('workflow') or {}).get('waiting_on')
                if w: waiting.setdefault(key(w['agent'],w['session_id']),[]).append(f'{pk}/{tid}')
            for k,r in sorted(seen.items()):
                agent,sid=k; kind='role' if is_role(sid) else 'native'
                if agent=='*': agent='|'.join(sorted(a for a in agents.get(sid,()) if a))
                print(f"{agent} / {sid}  [{kind}] name={r['name'] or '—'} instance={r['instance'] or '—'} last={(r['last'] or '—')[:16]} events={r['n']} projects={','.join(sorted(p for p in r['projects'] if p)) or '—'} waiting_on={len(waiting.get(k,[]))}")
                for th in waiting.get(k,[]): print(f'    ↳ waiting: {th}')
            print('Known session addresses from history; not a live-process registry. A session is reachable only if its id is known here or handed to you by the owner.')
        return
    if a.command in {'inbox', 'show'}:
        if a.wait_request: wait_request_landed(a.root,a.wait_request,WAIT_REQUEST_MIN)
        elif a.command=='show' and a.request and a.sync and delivery_state(a.root,a.request) in ('queued','failed'):
            # the requester's habit right after a request: its own request still in this machine's delivery queue is
            # waited for (or its failed delivery said), not reported as missing from the board
            wait_request_landed(a.root,a.request,WAIT_REQUEST_MIN)
        inbox_show(a,a.root); return
    # ---- posting
    cfg=bc.load(a.root)
    if a.reviewer_agent and cfg['audience'] != 'owner':
        raise ValueError('--reviewer-agent is for an ordinary owner-board request')
    if is_codex_role_request(a) and cfg.get('codex_model_policy'):
        a._codex_model_policy=True
        codex_fields(a)  # reject a mismatched family before posting or raising a reviewer
        check_codex_model_quote(a)
    if a.command=='request' and a.to=='claude' and (a.to_session or '').startswith('role-'):
        check_background_words(cfg,a)                                    # before the board is fetched or anything is written
        check_effort_floor(cfg,launch_effort(a.effort),a.effort_quote)   # before the board is fetched or anything is written
        check_model_allow(cfg,launch_settings(a.expect_model,a.session,a.effort)[0],a.model_quote,a.agent,a.session,project=a.project)
    if is_codex_role_request(a) and project_model_allow(cfg,a.project,'codex'):
        check_codex_project_model(cfg,a,a.project,codex_request_model(a))   # before the board is fetched or anything is written
    if getattr(a,'standing',False) and (a.command!='request' or cfg['audience']!='owner' or a.policy!='ordinary'
                                        or os.environ.get(REQUEST_DESK_ENV,'').strip()!='0'):
        # The mark lets the requesting window receive the closing submission, so only the tools of an owner board's
        # request desk write it: their posts carry REQUEST_DESK_ENV=0 (CONTRACT.md#standing-request).
        raise ValueError('--standing は owner の掲示板の窓口 (request_desk) の道具が立てる常駐の依頼だけに付く'
                         f' (ordinary の request で {REQUEST_DESK_ENV}=0 の呼び出し。 CONTRACT.md#standing-request)')
    if getattr(a,'review_desk',False) and not getattr(a,'standing',False):
        raise ValueError('--review-desk は --standing の依頼 (検収所の常駐の依頼) だけに付く (CONTRACT.md#requester-handover)')
    if getattr(a,'received',False) and a.command!='pickup': raise ValueError('--received は pickup だけに付く')
    bg=background_delivery(a,cfg)
    if bg and os.environ.get(DELIVER_SPAWN_ENV,'').strip()!='0':
        # One deliverer for this command's queue, started when it exits: after this request is saved, and also when it
        # is refused after the desk queued requests of its own (those landed before the request in the foreground flow).
        import atexit; atexit.register(spawn_if_queued,a.root)
    # The desk's own requests (a reviewer's standing request, a dialogue window's desk) are queued without a deliverer of
    # their own: this request queues after them, so nothing lands, and the board read here does not move, while it is built.
    if a.command=='request': run_request_desk(a,cfg,queue_only=bg)   # after the refusals above: a refused request raises nothing
    if cfg['audience']=='collaborators':
        # A board for one project's collaborators: its project and checkout are the defaults, and the only choice.
        if not a.policy: a.policy='ordinary'
        if a.policy!='ordinary': bc.check_post(cfg,a.root,project=None,policy=a.policy)  # refuse before building anything
        if not a.project and len(cfg['sources'])==1 and (a.command in {'request','touch','untouch'} or (a.command=='note' and not a.request)):
            a.project=cfg['sources'][0]
        if not a.source:
            top=bc.toplevel(a.root); key=a.project or (cfg['sources'][0] if len(cfg['sources'])==1 else None)
            if top and key and top.name==key: a.source=top
    if not a.source and a.project and a.project!='restricted': a.source=ws/a.project  # project key = checkout basename in the workspace
    if not a.source or not a.policy:
        # 足りない方だけを挙げる (= 両方を挙げると、 自動で決まる --source に誤った値を渡して詰まる)
        missing=[f for f,v in (('--source',a.source),('--policy',a.policy)) if not v]
        ap.error('posting requires '+' and '.join(missing))
    if (a.git_delivery or a.git_target) and a.policy!='ordinary':
        ap.error('--git-delivery and --git-target are for ordinary requests; record restricted work in its private spec')
    touch_cmd=a.command if a.command in {'touch','untouch'} else None
    if a.command=='handover':
        # CONTRACT: a handover replies to the request itself, so either flag names it (measured: --reply-to alone was refused
        # with "--request must identify an existing request", and --request alone with "missing reply_to"; a submission id in
        # --reply-to was refused only as "handover must name the request" = the reviewer had to guess the fix each time)
        if not a.request and a.reply_to: a.request=a.reply_to
        elif a.request and not a.reply_to: a.reply_to=a.request
        elif a.request and a.reply_to and a.request!=a.reply_to:
            ap.error(f'handover replies to the request itself: --reply-to must be the request id {a.request} '
                     f'(or leave it out), not {a.reply_to}')
    if touch_cmd and (a.policy!='ordinary' or a.request or not a.thread or not a.project):
        ap.error(f'{touch_cmd} needs --policy ordinary, --project and --thread (no --request): paths are metadata, restricted posts carry none')
    if a.command=='touch' and not a.path: ap.error('touch needs --path')
    if a.command in ('claim','touch'):
        ended=ended_poster(a)
        if ended:
            print(f'終わった窓の名前では {a.command} を書かない: 窓 {ended[:8]} はこの機械の記録で終わっている (CONTRACT.md#pickup-release)',file=sys.stderr)
            raise SystemExit(2)
    source_gate(a.source,a.policy) # before constructing an event or temporary files
    outbox=outbox_dir(a.root)
    if a.command=='retry':
        if not a.event_id or not re.fullmatch(r'[a-zA-Z0-9-]+',a.event_id): ap.error('retry requires --event-id')
        if a.ack_newer: ap.error('retry uses the saved acknowledgments; read the thread and prepare a fresh submit, accept or revise to name new posts')
        saved=outbox/(a.event_id+'.json')
        ev=json.loads(saved.read_text())
        if ev['source_policy']!=a.policy or ev['actor']['agent']!=a.agent or ev['actor']['session_id']!=a.session:
            raise ValueError('retry identity/policy differs from saved event')
        if (ev.get('details') or '').splitlines()[:1]==[EDIT_APPROVAL_HEAD]:
            # measured: an approval delivered by `retry` after a push race was refused at apply, because the guard counts
            # only the approve-edit whose own result shows `posted <event id>`
            raise ValueError('検収係の承認は retry では送らない: 守りの道具は、 approve-edit を打った結果そのものに posted が出た承認だけを'
                             f' 数える (規則 = {EDIT_APPROVAL_DOC})。 同じ approve-edit をもう 1 度打つ (新しい event id になる。'
                             ' この保存分は使わない)')
        proof=saved.with_suffix('.ack')
        try:
            receipt=json.loads(proof.read_text(encoding='utf-8'))
            if receipt is None: receipt={}
        except FileNotFoundError:
            receipt=None  # older outboxes; only an empty set of acknowledgments can be established
        except (OSError,ValueError):
            receipt={}  # an exact event already on the board is still idempotent
        print('posted '+post(a.root,ev,ack_receipt=receipt))
        # it landed: the deliverer's record of giving up on it no longer says anything true (a watch would end on it)
        (outbox/(a.event_id+FAILED_SUFFIX)).unlink(missing_ok=True)
        (outbox/(a.event_id+QUEUED_SUFFIX)).unlink(missing_ok=True)
        for fev,mark in saved_followups(a.root,a.event_id):   # what the failed command would have posted next
            print('posted '+post(a.root,fev)+f" ({fev['kind']} = この依頼の続き)"); mark.unlink(missing_ok=True)
        return
    labels={}
    if not a.session_name and a.policy!='encrypted-metadata-only': a.session_name=own_window_name(a)
    own_address=(a.session,a.session_name); standing_receipt=None; withdraw_by=None; moved_by=None
    for attempt in range(2):
      # A post's own read is optimistic (no fetch when this machine fetched or pushed within OPTIMISTIC_S); an event
      # that cannot be built against that read (a request not there yet) is rebuilt after a fresh fetch.
      with snapshot(a.root, optimistic=attempt==0 and not a.decision_for, fresh=attempt>0 or bool(a.decision_for)) as dest:
        events=read(dest)
        if bg: events=with_queued(events,a.root)   # built against what lands before it (the desk's queued requests)
        if touch_cmd:
            # The note restates the session's whole set in this thread (touch adds, untouch removes; nothing left = `(none)`).
            me=(a.agent,a.session); labels={norm_touch(x,ws):x for x in a.path}; want=list(labels)
            cur=list(touch_state(events,view.now_utc(),a.hours,project=a.project,thread=a.thread).get(me,{'paths':{}})['paths'])
            if touch_cmd=='touch':
                new=cur+[p for p in want if p not in cur]; released=[]
                a.summary=a.summary or ('触る: '+', '.join(want))[:1000]
            else:
                new=[p for p in cur if want and not any(touch_overlaps(p,w) for w in want)]; released=[p for p in cur if p not in new]
                a.summary=a.summary or ('手放す: '+(', '.join(released) or '(なし)'))[:1000]
            a.touch=new or [NONE_TOUCH]; a.command='note'
        try:
            a.session,a.session_name=own_address
            standing_receipt=standing_requester_address(a,events)
            if standing_receipt: a.session,a.session_name=standing_receipt
            withdraw_by=requester_withdraw_address(a,events)
            if withdraw_by: a.session,a.session_name=withdraw_by[:2]
            moved_by=requester_handover_address(a,events)
            if moved_by: a.session,a.session_name=moved_by[:2]
            ack_receipt={}
            ev=event_from(a,events,ack_receipt=ack_receipt)
            if withdraw_by: ev['details']='\n'.join(x for x in (ev.get('details'),REQUESTER_WITHDRAW_PREFIX+withdraw_by[2]) if x)[:4000]
            if moved_by: ev['details']='\n'.join(x for x in (REQUESTER_HANDOVER_PREFIX+moved_by[2],ev.get('details')) if x)[:4000]
            if a.decision_for:
                parent, submission, question = a.decision_for
                ev['decision'] = dict(parent=parent, submission=submission, question=question)
                ev['references'] = list(dict.fromkeys([*ev['references'], parent, submission]))
                reviewer = reviewer_for(a, cfg)
                ev['initial_reviewer'] = {'agent': a.agent, 'session_id': reviewer or a.session}
                if a.decision_purpose != 'judgment':
                    ev['decision'].update(purpose=a.decision_purpose, scope_digest=a.direction_digest)
                history = [item for item in events if item.get('request_id') == parent]
                name = reduce_workflow(history,view.now_utc()).get('receipt_profile')
                if name:
                    profile = receipts.profile_for(cfg, a.project, name)
                    ev['initial_reviewer'] = receipts.select_reviewer(profile, a, events, cfg, ev['actor'].get('instance',''), view.now_utc())
            elif a.routine_receipt and a.command == 'handover':
                ev['receipt_profile'] = a.routine_receipt
            elif a.routine_receipt:
                profile = receipts.profile_for(cfg, a.project, a.routine_receipt)
                ev['receipt_profile'] = a.routine_receipt
                ev['initial_reviewer'] = receipts.select_reviewer(profile, a, events, cfg, ev['actor'].get('instance',''), view.now_utc())
            if (ev.get('initial_reviewer') and separate_reviewer()
                    and same_session(ev['initial_reviewer'], ev['actor'])):
                raise ValueError('a separate reviewer is required for this request')
            if not edit_cmd and a.policy == 'ordinary' and a.command != 'note':
                routes.stamp_role(cfg, ev)
            if edit_cmd:
                ev['details']=edit_approval_details(a,events,cfg,ev)
                ev['reply_to']=ev.get('reply_to') or re.search(r'^submit: (\S+)$',ev['details'],re.M).group(1)
            if ev['kind']=='accept' and a.policy=='ordinary' and cfg.get('accept_review_form'):
                ev['details']='\n'.join(x for x in (review_form(a,events,cfg,ev),ev.get('details')) if x)[:4000]
            elif ev['kind']=='accept' and a.policy=='ordinary':
                selfl=self_review_line(a,events)   # the separate-reviewer refusal holds on a board without the form too
                if selfl: ev['details']='\n'.join(x for x in (ev.get('details'),selfl) if x)
            if ev['kind']=='accept' and a.policy=='ordinary' and cfg.get('audience')=='owner':
                unused=accept_approval_lines(a,events,ws)
                if unused: ev['details']='\n'.join(x for x in (ev.get('details'),*unused) if x)[:4000]
            if ev['kind']=='accept' and a.policy=='ordinary':
                try:
                    areq=next(e for e in events if e['event_id']==a.request and e['kind']=='request')
                    asub=next(e for e in events if e['event_id']==a.reply_to and e['kind']=='submit')
                    after=spec_changes_after(areq,asub,ws,own_sessions(a))
                except Exception: after=[]   # noqa: BLE001  a notice never stops a receipt
                if after:
                    print(f'📄 この提出の後に、 依頼書か依頼書が指す file に入った commit {len(after)} 件 (提出はこれを読んでいない = 受け取ってよいかを見る。'
                          ' 警告だけで、 止めない):\n'+'\n'.join(spec_change_lines(after)),file=sys.stderr)
            if ev['kind']=='note' and a.owner_ruling:
                ev['details']='\n'.join(x for x in (owner_reclassify_details(a,events,ev),ev.get('details')) if x)[:4000]
            if ev['kind']=='revise' and a.policy=='ordinary':
                mark=standing_mark_line(a,events)
                if mark: ev['details']='\n'.join(x for x in (ev.get('details'),mark) if x)[:4000]
            view.assert_writable(events, ev['project']['key'], ev['thread_id'], ev['event_id'])
        except ValueError:
            if attempt==0 and _REUSED: continue
            raise
      break
    if standing_receipt:
        print(f'ℹ️ 常駐の依頼の締めの提出を、 依頼元の窓 {standing_receipt[1].split(" ")[0][:8]} として受け取る = 検収役の id'
              f' {standing_receipt[0]} で投稿し、 印 {STANDING_RECEIPT_PREFIX.strip()} を残す (CONTRACT.md#standing-request)',file=sys.stderr)
    if withdraw_by:
        print(f'ℹ️ 依頼元の窓 {withdraw_by[2]} が自分の依頼を取り下げる = 検収役の id {withdraw_by[0]} で投稿し、'
              f' 印 {REQUESTER_WITHDRAW_PREFIX.strip()} を残す (CONTRACT.md#requester-withdraw)',file=sys.stderr)
    if moved_by:
        print(f'ℹ️ 依頼元の窓 {moved_by[2]} が、 検収の始まる前に検収役を {moved_by[0]} から {a.to_session} へ移す = 前の検収役の id で'
              f' 投稿し、 印 {REQUESTER_HANDOVER_PREFIX.strip()} を残す (CONTRACT.md#requester-handover)',file=sys.stderr)
    spec_hint=[]
    if ev['kind']=='submit' and a.policy=='ordinary':
        # The spec and the files it links, changed after the request was posted (CONTRACT.md#submit-spec-changes): a
        # warning and a record for the review, never a refusal.
        try:
            req=next(e for e in events if e['event_id']==a.request and e['kind']=='request')
            changes=spec_changes(req,ws,skip=ev.get('deliverables') or [],own_text=ev.get('summary') or '',own=own_sessions(a))
        except Exception: changes=[]   # noqa: BLE001  a warning never stops a post
        if changes:
            ev['details']='\n'.join(x for x in (ev.get('details'),*[f"spec-changed-after-request: {p} {h} {d}" for p,h,d,_ in changes])
                                    if x)[:4000]
            spec_hint=spec_change_hint(changes)
    # What the board's readers may see is checked before anything leaves this machine (owner boards pass).
    bc.check_post(cfg,a.root,project=ev['project']['key'],policy=a.policy,
        texts=[('--summary',ev.get('summary')),('--acceptance',ev.get('acceptance')),('--session-name',a.session_name)],
        refs=[('--reference',r) for r in ev.get('references') or []]+[('--deliverable',d) for d in ev.get('deliverables') or []],
        touches=[(t,labels.get(t,t)) for t in ev.get('touches') or [] if t!=NONE_TOUCH])
    if cfg['audience']=='owner' and a.policy=='ordinary':
        for b in bc.collaborator_boards_for(ev['project']['key'],ws):
            print(f"ℹ️ {ev['project']['key']} には共同研究者も読む掲示板がある ({str(b['root']).replace(str(Path.home()),'~')})。"
                  f" 共同研究者に見せる話なら --board {b['name']} で投稿する (この投稿は owner だけが読む)",file=sys.stderr)
    if a.command in {'request','handover'}:
        validate_native_address(a.to_session)
        # The addressed session's model can only be matched to the work before sending (switching later costs
        # the context and cache); a title tag is a recommendation, so read the transcript instead.
        note=target_model_note(a.to_session,a.expect_model,a.to,a.effort)
        if note: print(note)
    if a.command=='request':
        try: pnote=policy_stage_note(cfg,a)
        except Exception: pnote=''   # a notice never stops a post
        if pnote: print(pnote,file=sys.stderr)
        try:   # a page count without a value, or overfull boxes, in the acceptance (CONTRACT.md#acceptance-value-check)
            from board_acceptance import acceptance_value_note
            vnote=acceptance_value_note(a.acceptance)
        except Exception: vnote=''
        if vnote: print(vnote,file=sys.stderr)
    dnote=restricted_dropped_note(a)
    if dnote: print(dnote,file=sys.stderr)
    claim_model_check(a)   # a worker on another model than its request was launched for does not take the work (measured: the app started one on the requester's model)
    from board_schema import errors
    schema=json.loads(SCHEMA_PATH.read_text())
    probs=errors(ev,schema)
    if a.command=='request':
        reviewer=(ev['initial_reviewer']['session_id'] if ev.get('initial_reviewer') else reviewer_for(a,cfg))
        reviewer_agent=a.reviewer_agent or a.agent
        reviewer_binding=[]
        if a.reviewer_agent and (not reviewer or reviewer == ev['actor']['session_id']):
            raise ValueError('a separate native reviewer is required')
        if reviewer and not ev.get('initial_reviewer') and not a.routine_receipt and not a.decision_for:
            target,reviewer_binding=routes.new_review_receiver(cfg,events,ev,{'agent':reviewer_agent,'session_id':reviewer},
                                                               view.now_utc(),explicit=bool(a.reviewer),
                                                               closed=retired_window_closed)
            reviewer,reviewer_agent=target['session_id'],target['agent']
        if (not ev.get('initial_reviewer') and not a.routine_receipt and not a.decision_for
                and SEPARATE_REVIEWER_LINE in (ev.get('details') or '').splitlines()
                and requester_receives(reviewer,reviewer_agent,ev['actor'])):
            # The mark bars the requesting window from accepting, so that window as its reviewer leaves nobody who can
            # receive (CONTRACT.md#separate-reviewer). Same words as the initial-reviewer refusal above.
            raise ValueError('a separate reviewer is required for this request')
        require_codex_launch_reviewer(cfg, events, ev,
            {'agent':reviewer_agent,'session_id':reviewer} if reviewer else ev['actor'], view.now_utc())
        if reviewer:
            # Both preview and delivery must reject a bad handover target before saving or posting the request.
            probs+=errors({'agent':reviewer_agent,'session_id':reviewer},schema['properties']['target'],'reviewer')
    # A reviewer that may not approve a protected file, said once where the request's stage is known (reviewer_handover_notice)
    hrole,hdetails=None,None
    if a.command=='request' and reviewer:
        hrole,hdetails=reviewer,ev.get('details') or ''
    elif a.command=='handover' and a.role=='reviewer':
        borrowed=borrowed_reviewer_problem(a,events)
        if borrowed: raise ValueError(borrowed)
        if getattr(a,'takeover_notice',None):
            roles=(cfg.get('reviewer_takeover') or {}).get('roles') or []
            if a.session not in roles:
                raise ValueError(f'reviewer takeover: {a.session} は board.json の reviewer_takeover.roles に無い'
                                 f' (この掲示板で引き取れる役 = {", ".join(roles) or "無し"}、 CONTRACT.md#reviewer-takeover)')
        req=next((e for e in events if e['event_id']==a.request and e['kind']=='request'),None)
        hrole,hdetails=a.to_session,(req or {}).get('details') or ''
        routes.validate_receiver_handover(cfg,events,[req] if req else [],ev,view.now_utc(),closed=retired_window_closed)
    if hrole and cfg.get('audience')=='owner':
        note=reviewer_handover_notice(hrole,cfg,a.root,hdetails)
        if note: print(note,file=sys.stderr)
    if a.decision_for:
        if probs:
            raise ValueError('; '.join(probs))
        same = [e for e in events if e['project']['key'] == ev['project']['key'] and e['thread_id'] == ev['thread_id']]
        decisions.validate(ev, events, same, cfg, view.now_utc(), check_source_review)
    if a.command == 'request':
        receipts.validate_post(cfg, events, [], ev, view.now_utc())
    if a.preview:
        same=[e for e in events if e['project']['key']==ev['project']['key'] and e['thread_id']==ev['thread_id']]
        probs+=reduce_workflow(same+[ev],view.now_utc())['errors']
        if probs: raise ValueError('; '.join(probs))
        print(json.dumps(ev,ensure_ascii=False,indent=2))
        if a.command=='request':
            shown=f'{reviewer_agent}/{reviewer}' if a.reviewer_agent or reviewer_binding else reviewer or a.session
            print(f'提出を受け取る検収役 = {shown}', file=sys.stderr)
        if a.decision_for or a.routine_receipt:
            return
        _OUTBOX['dry']=True
        try: announce_launch(a,ev,cfg['audience'])   # shown, not run: the requester sees the command it will get
        finally: _OUTBOX['dry']=False
        if a.command=='request' and (a.to_session or '').startswith('role-'):
            print('  (preview = 上の hand-off 文・引数・起動の記録は outbox に書いていない。 投稿すると、 その投稿の request id の名前で書く)')
        return
    if probs: raise ValueError('; '.join(probs))
    same=[e for e in events if e['project']['key']==ev['project']['key'] and e['thread_id']==ev['thread_id']]
    w_before=reduce_workflow(same,view.now_utc()) if a.request else None
    # A transition the reducer refuses now is refused here, before its id is printed and saved for `retry`: it is not
    # a network outcome (measured: an answer aimed at an already answered blocker printed its event id, then ERROR).
    bad=[x for x in reduce_workflow(same+[ev],view.now_utc())['errors'] if x.startswith(ev['event_id']+':')]
    if bad: raise ValueError('; '.join(bad))

    def reviewer_handover_event():
        # The receipt right moves to a standing id now, as one more event (old readers understand a handover):
        # the requesting window may close before the submission arrives (measured: most receipts after a
        # window closed needed a hand-written handover first).
        import copy
        h=copy.copy(a); h.command='handover'; h.request=ev['event_id']; h.reply_to=ev['event_id']; h.to=reviewer_agent; h.to_session=reviewer
        h.role='reviewer'; h.event_id=None; h.touch=None; h.deliverable=[]; h.reference=reviewer_binding; h.acceptance=None
        h.summary=None if a.policy=='encrypted-metadata-only' else (
            f'検収役 = {reviewer} (常駐の依頼 = 締めの提出は依頼元 {a.session[:8]} の窓が自分の id で受け取る。 CONTRACT.md#standing-request)'
            if getattr(a,'standing',False) else
            f'検収役 = {reviewer} (依頼元 {a.session[:8]} とは別の窓 = 検収係が受け取る。 依頼元の窓は受け取らない = CONTRACT.md#separate-reviewer)'
            if separate_reviewer() else
            f'検収役 = {reviewer} (依頼元 {a.session[:8]} の window が閉じても受領できる id。 依頼元が生きていれば同じ id で受領する)')
        hev=event_from(h,events+[ev])
        hprobs=errors(hev,schema)+[x for x in reduce_workflow(same+[ev,hev],view.now_utc())['errors'] if x.startswith(hev['event_id']+':')]
        if hprobs: raise ValueError('reviewer handover: '+'; '.join(hprobs))
        return hev

    def reviewer_line(word, event_id):
        return (f'{word} '+event_id+(f' (検収役 = {reviewer_agent}/{reviewer}: 常駐の依頼 = 締めの提出はこの窓が自分の --session で accept / revise する。 CONTRACT.md#standing-request)'
                if getattr(a,'standing',False) else
                f' (検収役 = {reviewer_agent}/{reviewer}: 提出は inbox --session {reviewer} に載る。 受領は --session {reviewer} --session-name \'<native id 8 chars> (<model>)\' で accept / revise'
                +(' = 検収役の窓が打つ。 この窓は受け取らない)' if separate_reviewer() else ')')))

    # A request delivered in the background queues its reviewer handover right after it; both are built and checked now,
    # before anything is saved (a refused handover leaves no queued request without it).
    hev=reviewer_handover_event() if bg and reviewer else None
    outbox.mkdir(parents=True,exist_ok=True,mode=0o700)
    saved=outbox/(ev['event_id']+'.json')
    with saved.open('x',encoding='utf-8') as f:
        if ack_receipt:
            # Reserve the event id first. Write its local receipt before making the event readable to retry.
            proof=saved.with_suffix('.ack')
            with proof.open('x',encoding='utf-8') as af:
                proof.chmod(0o600)
                json.dump(ack_receipt,af)
        json.dump(ev,f,ensure_ascii=False,indent=2)
    saved.chmod(0o600)
    if bg:
        # CONTRACT.md#background-delivery: the start_session arguments need only the saved request; the deliverer this
        # command starts at exit posts the request, then its reviewer handover, while the requester starts the worker,
        # whose step 1 waits for the request to land.
        if hev:
            hsaved=outbox/(hev['event_id']+'.json')
            with hsaved.open('x',encoding='utf-8') as f: json.dump(hev,f,ensure_ascii=False,indent=2)
            hsaved.chmod(0o600)
        queue_event(a.root,ev)
        if hev: queue_event(a.root,hev)
        print('event_id='+ev['event_id']+'\ndelivery=queued (saved locally; this machine\'s background deliverer posts it'
              +(f", then the reviewer handover {hev['event_id']}" if hev else '')
              +' = the board does not have it yet. A failed delivery ends the watch below with 🔴 and the retry line;'
              f' the deliverer\'s log = {outbox/DELIVER_LOG})',flush=True)
        if hev: print(reviewer_line('queued',hev['event_id']))
        plan=announce_launch(a,ev,cfg['audience'])
        if plan and launch_now(a,cfg['audience']):
            print('→ 起動した: '+launch(*plan,cwd=bc.workspace(a.root)).replace('\n','\n  '))
        print(f"→ 相手の書き込みで起こされるように、 background で見張る (Claude = Bash の run_in_background。 配送に失敗したら、 この見張りが"
              f" 🔴 と送り直しの 1 行で終わる): python3 {Path(__file__).resolve()} watch --root {a.root} --agent {a.agent} --session {a.session}"
              f" --request {ev['event_id']}")
        hints=kind_hints(ev,w_before,(a.agent,a.session))+vanishing_path_hints(ev)+spec_hint+same_file_hints(ev,events,a)
        if hints:
            sys.stdout.flush(); print('\n'.join(hints),file=sys.stderr)
        return
    print('event_id='+ev['event_id']+'\ndelivery=pending (saved locally; wait for posted)',flush=True)
    landed=[]
    if cfg.get('audience')=='owner' and a.policy=='ordinary' and a.request and (edit_cmd or a.command in {'accept','revise','claim'}):
        mark_review_desk(a,a.root,review_desk_role(a,events))
    queues=lost_post_queues(a,cfg,edit=bool(edit_cmd),touch=bool(touch_cmd))
    try: done=post(a.root,ev,landed=landed,ack_receipt=ack_receipt)
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        # A git that ran out of time or lost the network drops a request's handover just as three lost pushes did, and may
        # have landed the event: the deliverer posts an event that is already on the board once (post returns its id).
        if not _network_failure(exc): raise
        if edit_cmd and not lost_post(exc): raise
        if edit_cmd:
            raise ValueError(f'検収係の承認が、 {POST_ATTEMPTS} 回続けてほかの投稿に先を越されて載らなかった。 retry では送れない ='
                             f' 同じ approve-edit をもう一度打つ (規則 = {EDIT_APPROVAL_DOC})。'+lost_reason(exc)) from exc
        hev=reviewer_handover_event() if a.command=='request' and reviewer else None
        if not queues:
            if hev:
                save_followup(a.root,ev['event_id'],hev)
                print(f"ℹ️ 検収役の引き継ぎ {hev['event_id']} も送信箱に残した = 依頼を retry で送り直すと、 続けて送る",file=sys.stderr)
            raise
        queue_lost(a.root,[ev]+([hev] if hev else []))
        print('\n'.join(lost_post_lines(a,ev,reviewer_line('queued',hev['event_id']) if hev else '',
                                        *(() if lost_post(exc) else (f'通信の失敗 ({type(exc).__name__})',)))))
        return
    print('posted '+done)
    print('Local view is a snapshot; use inbox --sync to read the latest remote state.')
    state=request_state_line(reduce_workflow(landed or same+[ev],view.now_utc()))
    if state: print(state)
    own=window_reviewer_note(a,ev,reviewer,events) if a.command=='request' else ''
    if own: print(own)
    if ev['kind']=='claim' and a.policy=='ordinary':
        try:
            who=own_sessions(a); creq=next(e for e in same if e['event_id']==a.request and e['kind']=='request')
            changed=[] if STANDING_LINE in (creq.get('details') or '').splitlines() else spec_changes(creq,ws,own=who)
        except Exception: changed=[]   # noqa: BLE001  a notice never stops a claim
        for line in claim_lines(landed or same+[ev],ev,(a.agent,a.session),changed): print(line)
    if touch_cmd:
        # Read again after the post: two sessions that declared one file within seconds learn here who came first.
        with snapshot(a.root) as root: events=read(root)
        me=(a.agent,a.session); state=touch_state(events,view.now_utc(),a.hours)
        if touch_cmd=='touch':
            lines,blocked=touch_verdict(state,me,[p for p in ev['touches'] if p!=NONE_TOUCH],labels)
            print('\n'.join(lines))
            if blocked: sys.exit(2)
            return
        for p in released:
            o=touch_owner(state,p)
            if o and o['who']!=me:
                print(f"→ {p} の次の持ち主 = {o['name'] or '—'} ({o['who'][0]}/{o['who'][1][:8]}): 生きていれば SendMessage で「手放した、 読み直してから書いてよい」 と 1 行")
        if not [w for w in touch_state(events,view.now_utc(),a.hours,project=a.project,thread=a.thread) if w!=me]:
            print(f'この thread ({a.project}/{a.thread}) で file を持つ session は他に居ない = 最後の 1 本。')
        return
    rid = ev['event_id'] if a.command=='request' else a.request
    if a.command=='request' and not (a.decision_for or a.routine_receipt):
        if reviewer:
            hev=reviewer_handover_event()
            try:
                reviewer_event=post(a.root,hev)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                if queues and _network_failure(exc):
                    # the request is on the board: its handover follows from the queue, and the command goes on
                    queue_lost(a.root,[hev]); reviewer_event=None
                elif not (a.reviewer_agent or reviewer_binding):
                    raise
                else:
                    raise ValueError(f"request {ev['event_id']} was published; reviewer handover {hev['event_id']} is unconfirmed. "
                                     f"Inspect this request with show --sync. Recheck the receiver and finish its handover before launch. {exc}") from exc
            print(reviewer_line('posted',reviewer_event) if reviewer_event else
                  reviewer_line('queued',hev['event_id'])+'\n  (押し負けか通信の失敗 = 背景の配送係が出し直す。 打ち直さない)')
        plan=announce_launch(a,ev,cfg['audience'])
        if plan and launch_now(a,cfg['audience']):
            if getattr(a,'_codex_launch',False): run_codex_launch(a,ev['event_id'],*plan)
            else: print('→ 起動した: '+launch(*plan,cwd=bc.workspace(a.root)).replace('\n','\n  '))
        elif plan and cfg['audience']!='owner' and os.environ.get(LAUNCH_DEFAULT_ENV,'').strip()=='1' and not a.no_launch:
            print(f'→ 起動していない: 共同研究者も読む掲示板では {LAUNCH_DEFAULT_ENV}=1 は効かない。'
                  ' 役割が依頼元の側なら上の 1 行を実行する (次からは --launch)')
    if rid and a.command in {'request','claim','submit','blocker','revise','update'}:
        # A post is a record, not a push: the other side's reply reaches this session only if it reads again.
        if a.agent=='codex':
            # A Codex tool call is synchronous: a foreground watch blocks the turn and wakes nothing.
            print("→ Codex は background の watch で起こされない。 相手が同じ機械なら、 相手の投稿の出力が出す"
                  " codex queue の 1 行でこの thread に新しい turn が届く。 別の機械なら次の inbox --sync で読む"
                  " (desktop ならこの task に heartbeat を付けて inbox を読み直す。 --sync は承認の画面を経るので、 claim・返事・投稿の直前だけ)")
        else:
            # After a submit the worker waits for the receipt (accept / revise) or a question; a note never moves the
            # request, so notes wait for that event and are printed with it (measured: the coordinators' pickup marks,
            # one every two hours while a submission waited, woke the worker's watch over and over; with --quiet-kind
            # note the watch woke once, at the receipt, with the marks printed alongside it).
            quiet=' --quiet-kind note' if a.command=='submit' else ''
            print(f"→ 相手の書き込みで起こされるように、 background で見張る (Claude = Bash の run_in_background):"
                  f" python3 {Path(__file__).resolve()} watch --root {a.root} --agent {a.agent} --session {a.session} --request {rid}{quiet}")
    if a.command in {'request','claim','submit','accept','blocker','revise','update','handover','release','abandoned'} or (a.command=='note' and a.request):
        note=counterpart_note((a.agent,a.session),ev,events,root=a.root)
        if note: print(note)
    hints=kind_hints(ev,w_before,(a.agent,a.session))+vanishing_path_hints(ev)+spec_hint+same_file_hints(ev,events,a)
    if hints:
        # last, on stderr: a caller that pipes stdout through `tail` still sees it, and `2>&1 | tail` keeps it
        sys.stdout.flush()
        print('\n'.join(hints),file=sys.stderr)

if __name__=='__main__':
    bc.utf8_stdio()
    try: main()
    except decisions.JoinedDecision as existing:
        print(f'joined {existing.request_id}')
    except (ValueError,OSError,subprocess.SubprocessError) as ex:
        print('ERROR: '+str(ex)+(WRAP_UNREAD if '--wrap-ready' in sys.argv[1:] else ''),file=sys.stderr); sys.exit(1)
