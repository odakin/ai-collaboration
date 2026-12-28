#!/usr/bin/env python3
"""board-post-reach-check.py — Stop hook: when a board post in this turn printed the next actor's direct address, was it
messaged? (CONTRACT.md#post-then-push: a post is a record, not a push; the rule said "send one line", the session forgot.)

What it reads: the session transcript named in the hook payload (`transcript_path`), only the current turn (after the
last real user message). A reach line is what `board.py` prints after a post whose next actor is alive on this machine:
`SendMessage の to = uds:…` (a Claude session, any config dir) or a `codex queue --thread …` command (a Codex thread).
Satisfied when, later in the same turn, a `SendMessage` / `send_message` tool call was made (for a Claude address) or a
Bash call containing `codex queue` (for a Codex thread). The sender's `to` is not matched against the printed address:
a peer in the same config dir may be messaged by name, and one message after the post is the whole obligation.

The other direction (kind `ack`): a cross-session message in this turn's user text that names a board request id hands
this session a turn (a revise, an answer, a request). Satisfied when the turn sends any message or posts on the board
(`board.py <posting command>` in a Bash call). Measured: a worker fixed a revise within two minutes and said so only in
its chat, which the requester cannot see; the requester saw an idle session for seven minutes and sent twice more.

The watch (kind `watch`, CONTRACT.md#codex-reach): a posting command or a watch that woke printed the line to watch the
request in the background (`background で見張る` / `続きを見張る (background)`), and the other side cannot message
this session: the same output named no live Claude counterpart (`SendMessage の to = uds:…`), and the board (this
machine's last fetch, no network) puts Codex or another machine on the request, or every other window on it has ended
(`counterpart_live`: who sits on a request, in which order it is decided). Satisfied when, later in the turn, a
background Bash call (or a Monitor) runs a watch for that request, when a watch for it is running on this machine
(`ps`), or when the request is closed. Measured: a requester answered a Codex worker's first question with `update`,
ended the turn without watching again, and the worker's second question waited about 85 minutes until the owner asked
(a Codex thread has no SendMessage; the board was the only path).

The session's own turn (kind `turn`): the board (each board in the workspace as this machine last fetched it,
board.turns_for) says the next move on an open request is this session's — a submission or a question waiting for it
as the requester or as the reviewer role it acts under, a revision or a request addressed to it. Told once per post
(state `<config dir>/state/board-post-reach/turn-notified.json`); a turn that already named the request id in a tool
call (show, a post) counts as told. Catches what reached the board while the session was not watching, whenever it next
ends a turn.

Modes (environment BOARD_POST_REACH_STOP; the owner's wiring sets it): `observe` (default) records each miss as one JSON
line under `<config dir>/state/board-post-reach/observe.jsonl` and never blocks; `block` returns
`{"decision": "block", "reason": …}` once per turn (loop guard: `stop_hook_active`); `off` does nothing. Raise to
`block` only after the observe log shows no false positives (same two-step as the first-reply stamp check).
BOARD_WATCH_REARM_STOP and BOARD_OWN_TURN_STOP set the mode of the kinds `watch` and `turn` alone (default: the mode
above). The boards the `turn` kind reads: BOARD_POST_REACH_BOARDS (`:`-separated board directories), else
AGENT_BOARD_ROOT, else every board in the workspace (board_config.discover); a locked or unfetched board is skipped.
The rows are cached per fetched commit under the board's cache directory (a read costs about half a second, a cached
one a few git calls).

Fail-open: an unreadable payload or transcript, or any exception, prints nothing and exits 0. The wiring (a Stop entry
in the owner's settings calling this script) belongs to the owner's layer; this file is the shared kernel.

    board-post-reach-check.py            # hook payload on stdin
    board-post-reach-check.py --selftest
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REACH_CLAUDE = re.compile(r'SendMessage の to = (uds:\S+)')
# The line board.py prints after a post and after a watch wakes: watch this request in the background.
WATCH_LINE = re.compile(r'(?:background で見張る|続きを見張る \(background\))[^\n]*?\swatch\s+--root\s+(\S+)\s+--agent\s+(\S+)'
                        r'\s+--session\s+(\S+)\s+--request\s+(\S+)')
TURN_TTL_S = 600   # a cached row list is recomputed after this long (a lease can expire without a post)
REACH_CODEX = re.compile(r'\bcodex queue\b')
SEND_TOOLS = {'SendMessage', 'mcp__ccd_session_mgmt__send_message'}
# The other direction: a cross-session message that names a board request hands this session a turn (a revise, an
# answer, a request). Answered when the turn sends a message or posts on the board; the sender sees neither chat text.
INBOUND = re.compile(r'<cross-session-message\b')
INBOUND_FROM = re.compile(r'<cross-session-message[^>]*\bfrom="([^"]+)"')
REQUEST_ID = re.compile(r'\b\d{8}T\d{6}Z-(?:claude|codex|human|other)-[0-9a-f]{6}\b')
BOARD_POST = re.compile(r'\bboard\.py\s+(?:request|claim|submit|accept|revise|release|blocker|update|handover|abandoned|note|touch|untouch|retry)\b')


def load_entries(path):
    out = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            try: e = json.loads(line)
            except Exception: continue
            if isinstance(e, dict): out.append(e)
    return out


def blocks(e):
    c = (e.get('message') or {}).get('content')
    return c if isinstance(c, list) else []


def is_real_user(e):
    if e.get('type') != 'user': return False
    c = (e.get('message') or {}).get('content')
    if isinstance(c, str): return True
    return not any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in c or [])


def current_turn(entries):
    start = 0
    for i, e in enumerate(entries):
        if is_real_user(e): start = i
    return entries[start:]


def text_of(block):
    c = block.get('content')
    if isinstance(c, str): return c
    if isinstance(c, list): return '\n'.join(str(x.get('text', '')) for x in c if isinstance(x, dict))
    return ''


def steps(turn):
    """The turn as a flat list of ('result', text) and ('call', tool name, input) in order."""
    out = []
    for e in turn:
        for b in blocks(e):
            if not isinstance(b, dict): continue
            if e.get('type') == 'user' and b.get('type') == 'tool_result': out.append(('result', text_of(b), None))
            elif e.get('type') == 'assistant' and b.get('type') == 'tool_use': out.append(('call', b.get('name') or '', b.get('input') or {}))
    return out


def handovers(turn):
    """Senders of cross-session messages in this turn's user text that name a board request: ['uds:…', …]."""
    out = []
    for e in turn:
        if not is_real_user(e): continue
        c = (e.get('message') or {}).get('content')
        text = c if isinstance(c, str) else '\n'.join(str(b.get('text', '')) for b in c if isinstance(b, dict)) if isinstance(c, list) else ''
        if INBOUND.search(text) and REQUEST_ID.search(text):
            m = INBOUND_FROM.search(text); out.append(m.group(1) if m else '(sender unknown)')
    return list(dict.fromkeys(out))


def misses(turn):
    """Reach lines of this turn that no later direct message or codex queue answered, and board hand-over messages
    this turn neither answered nor acted on with a post: [(kind, address)] with kind claude / codex / ack."""
    flat = steps(turn); out = []
    senders = handovers(turn)
    if senders:
        replied = any(s[0] == 'call' and s[1] in SEND_TOOLS for s in flat)
        posted = any(s[0] == 'call' and s[1] == 'Bash' and BOARD_POST.search(str((s[2] or {}).get('command', ''))) for s in flat)
        if not replied and not posted: out.extend(('ack', a) for a in senders)
    for i, step in enumerate(flat):
        if step[0] != 'result': continue
        later = flat[i + 1:]
        for addr in REACH_CLAUDE.findall(step[1]):
            if not any(s[0] == 'call' and s[1] in SEND_TOOLS for s in later): out.append(('claude', addr))
        if REACH_CODEX.search(step[1]) and 'inbox --agent codex' in step[1]:
            if not any(s[0] == 'call' and s[1] == 'Bash' and REACH_CODEX.search(str((s[2] or {}).get('command', ''))) for s in later):
                out.append(('codex', 'codex queue'))
    seen, uniq = set(), []
    for m in out:
        if m not in seen: seen.add(m); uniq.append(m)
    return uniq


# ---------------------------------------------------------------- the board (watch / turn kinds)
# Providers are module globals so the selftest can stand in for the board, `ps` and the live registry.

def _engine():
    sys.path.insert(0, str(HERE))
    import board, board_config as bc, board_transport as bt
    return board, bc, bt


def board_events(root):
    """Events of one board as this machine last fetched it (no network); [] when unfetched or locked."""
    board, bc, bt = _engine()
    if bc.is_locked(root): return []
    repo = bt.Repo(root); sha = repo.remote_sha()
    return board.read(repo.board_at(sha)) if sha else []


def board_roots():
    env = os.environ.get('BOARD_POST_REACH_BOARDS') or os.environ.get('AGENT_BOARD_ROOT')
    if env: return [Path(os.path.expanduser(p)) for p in env.split(':') if p]
    _, bc, _ = _engine()
    return [b['root'] for b in bc.discover() if b.get('config') and not b.get('locked')]


def board_turns(root):
    """board.turn_rows of one board, cached per fetched commit (TURN_TTL_S) in the board's cache directory."""
    board, bc, bt = _engine()
    if bc.is_locked(root): return []
    repo = bt.Repo(root); sha = repo.remote_sha()
    if not sha: return []
    cache = repo.cache_dir() / f'turns-{sha}.json'
    try:
        got = json.loads(cache.read_text())
        if time.time() - got['at'] < TURN_TTL_S: return got['rows']
    except (OSError, ValueError, KeyError, TypeError): pass
    rows = board.turn_rows(board.read(repo.board_at(sha)))
    try:
        tmp = cache.with_name(cache.name + f'.{os.getpid()}.tmp'); tmp.write_text(json.dumps({'at': time.time(), 'rows': rows}))
        os.replace(tmp, cache)
        for old in sorted(repo.cache_dir().glob('turns-*.json'), key=lambda p: p.stat().st_mtime)[:-4]:
            if old != cache: old.unlink(missing_ok=True)
    except OSError: pass
    return rows


WATCH_PROC = re.compile(r'^\S*[Pp]ython[0-9.]*\s+(?:-\S+\s+)*\S*board\.py\s+watch\s')
# A watcher of another layer says which request it watches in its own command line (CONTRACT.md#declared-watcher).
DECLARED_PROC = re.compile(r'^\S*[Pp]ython[0-9.]*\s+(?:-\S+\s+)*\S+\.py\s(?:.*\s)?--watches-request\s+\S')


def running_watches():
    """The command lines of the board watches running on this machine: a python process whose script is board.py and
    whose first argument is `watch` (measured: a shell whose command text quoted a watch line was counted as one; the
    macOS framework python shows as `…/Python.app/Contents/MacOS/Python`). A python script of another layer that carries
    `--watches-request <id>` counts too: it declares that a post on that request ends it."""
    p = subprocess.run(['ps', '-axww', '-o', 'command='], capture_output=True, text=True, timeout=10)
    return [l for l in p.stdout.splitlines() if WATCH_PROC.search(l) or DECLARED_PROC.search(l)]


def watching(rid, running):
    option = lambda l: '--watches-request' if DECLARED_PROC.search(l) else '--request'
    return any(re.search(r'(?:^|\s)' + option(l) + r'\s+' + re.escape(rid) + r'(?:\s|$)', l) for l in running)


# The window a post names in its label: `<8 hex> (model)`, `<title> <8 hex>`, `subagent of <8 hex> (model)`.
LABEL_WINDOW = re.compile(r'(?:^|\s)([0-9a-f]{8})(?=$|[\s(])')


def on_this_machine(board, actor):
    return (actor or {}).get('agent') == 'claude' and board.same_host(actor.get('instance'), board.this_host())


def seat(board, addr, events, launch_host=''):
    """Where one participant of a request sits, as the board knows it: ('here', native id) a Claude window of this
    machine, ('unopened', '') a Claude role whose window is still to be started here, ('away', '') anything else = a
    Codex thread, another machine, or a window or a machine the board does not name (never taken for a Claude window of
    this machine). A role resolves through the posts under it on the whole board, newest first: on a fresh request the
    desk it is addressed to has not posted yet, and most posts carry no window id in their label."""
    away, unopened, addr = ('away', ''), ('unopened', ''), addr or {}
    sid = str(addr.get('session_id') or '')
    if launch_host and not board.same_host(launch_host, board.this_host()): return away
    newest = sorted((e for e in events if (e.get('actor') or {}).get('session_id') == sid),
                    key=lambda e: e.get('created_at', ''), reverse=True)
    if not board.is_role(sid):
        if addr.get('agent') != 'claude': return away
        if newest: return ('here', sid) if on_this_machine(board, newest[0]['actor']) else away
        return ('here', sid) if board.live_address('claude', sid, []) else away
    raised = [e for e in events if e.get('kind') == 'request' and (e.get('assignee') or {}).get('session_id') == sid
              and board.standing_request(e) and (not newest or e['created_at'] > newest[0]['created_at'])]
    if raised:                                                  # a desk being started (again) under this role
        r = max(raised, key=lambda e: e['created_at'])
        return unopened if r['assignee'].get('agent') == 'claude' and on_this_machine(board, r['actor']) else away
    if not newest: return unopened if addr.get('agent') == 'claude' else away
    for e in newest:
        if not on_this_machine(board, e['actor']): break
        named = LABEL_WINDOW.search(str(e['actor'].get('task') or ''))
        if named: return 'here', named.group(1)
    return away


def counterpart_live(root, agent, session, rid, events, window=''):
    """Whether the other side of request `rid`, seen from agent/session (this window's native id = `window`), can message
    this session, so that no watch is needed; None when the request is closed or unknown. The seats are the requester,
    the worker (the claimant, else the addressee) and the reviewer (the requester's own review role is the requester);
    a seat this window holds is not another side. In this order:
    1. a post on the request from Codex or another machine, or a seat not known to be a Claude window of this machine
       (`seat`: away) → False, whoever else is alive;
    2. a standing request → True (its work comes as other requests, handed over by a message);
    3. a live Claude window on another seat, or no other seat at all → True;
    4. this window asked and nobody has picked the request up yet → True (it starts that window itself);
    5. every other window has ended → False.
    Measured over two weeks: of 88 send-backs whose other side was a Claude window of the same machine, the watch told
    something useful before the message did in one; those with Codex or another machine on a seat are kept."""
    board, _, _ = _engine()
    same = [e for e in events if e.get('request_id') == rid or e.get('event_id') == rid]
    if not same: return None
    key = (same[0]['project']['key'], same[0]['thread_id'])
    thread = [e for e in events if (e['project']['key'], e['thread_id']) == key]
    w = board.reduce_workflow(thread, board.view.now_utc())
    req, held = w.get('request'), w.get('claim')
    if not req or w.get('status') in ('accepted', 'abandoned'): return None
    if not all(on_this_machine(board, e.get('actor')) for e in same): return False
    window, lines = window or ('' if board.is_role(session) else session), (req.get('details') or '').splitlines()
    host = '' if held else next((l.split(':', 1)[1].strip() for l in lines if l.startswith('launch-host:')), '')
    seats = [('requester', req['actor'], ''), ('worker', held['actor'] if held else w.get('assigned_to'), host)]
    reviewer, standing = w.get('reviewer') or {}, board.standing_request(req)
    own = standing or (reviewer.get('session_id') == f'role-{key[0]}-owner-review' and board.SEPARATE_REVIEWER_LINE not in lines)
    if not own or any(board.same_session(e['actor'], reviewer) for e in same): seats.append(('reviewer', reviewer, ''))
    others, asked = [], False
    for name, addr, at in seats:
        mine = board.same_session(addr, (agent, session))
        where, native = ('here', window) if mine else seat(board, addr, events, at)
        if mine or (where == 'here' and board._native_match(native, window)): asked = asked or name == 'requester'
        else: others.append((where, native))
    if any(where == 'away' for where, _ in others): return False
    if standing or not others: return True
    if any(where == 'here' and board.live_address('claude', native, []) for where, native in others): return True
    return asked and not held


EVENTS = board_events
WATCHES = running_watches
LIVE = counterpart_live


def watch_misses(turn, window=''):
    """Requests whose watch line this turn printed while the other side cannot message this session, and no watch for
    them started later in the turn or runs on this machine: [('watch', request id)]."""
    flat = steps(turn); want = {}
    for i, step in enumerate(flat):
        if step[0] != 'result': continue
        for root, agent, session, rid in WATCH_LINE.findall(step[1]):
            if not REQUEST_ID.fullmatch(rid): continue         # the line quoted from a source or a manual, not printed for a request
            if REACH_CLAUDE.search(step[1]): continue          # a live Claude counterpart: it messages this session
            later = flat[i + 1:]
            started = any(s[0] == 'call' and ((s[1] == 'Bash' and (s[2] or {}).get('run_in_background') and
                                               ' watch ' in f" {(s[2] or {}).get('command', '')} " and rid in str((s[2] or {}).get('command', '')))
                                              or (s[1] == 'Monitor' and rid in json.dumps(s[2] or {})))
                          for s in later)
            if not started: want[rid] = (root, agent, session)
            else: want.pop(rid, None)
    if not want: return []
    try: running = WATCHES()
    except Exception: running = []
    out, events_of = [], {}
    for rid, (root, agent, session) in want.items():
        if watching(rid, running): continue
        try:
            if root not in events_of: events_of[root] = EVENTS(Path(root))
            live = LIVE(Path(root), agent, session, rid, events_of[root], window)
        except Exception:
            live = False
        if live is None or live: continue                       # closed / the other side can message this session
        out.append(('watch', rid))
    return out


def _notified_path():
    return state_dir() / 'turn-notified.json'


def turn_misses(turn, session):
    """Open requests whose next move is this session's, not told before and not named in this turn's tool calls:
    [('turn', one line)]. Marks them told (once per post)."""
    if not session: return []
    board, _, _ = _engine()
    rows = []
    for root in board_roots():
        try: rows += [dict(r, board=str(root)) for r in TURNS(root) if board._native_match(r.get('native'), session)]
        except Exception: continue
    if not rows: return []
    calls = ' '.join(json.dumps(s[2] or {}, ensure_ascii=False) for s in steps(turn) if s[0] == 'call')
    try: told = json.loads(_notified_path().read_text())
    except (OSError, ValueError): told = {}
    mine = set(told.get(session, []))
    out, now_told = [], []
    for r in rows:
        key = f"{r['board']}:{r['event_id']}"
        if key in mine: continue
        now_told.append(key)
        if r['request_id'] in calls: continue                   # the turn already read or answered it
        out.append(('turn', f"{r['project']}/{r['thread_id']} [{r['label']}] {r['kind']} by {r['by']} "
                            f"{str(r.get('created_at') or '')[:16]}Z request {r['request_id']} (--root {r['board']})"))
    if now_told:
        told[session] = (list(mine) + now_told)[-200:]
        if len(told) > 300: told = dict(list(told.items())[-300:])
        try:
            tmp = _notified_path().with_suffix('.tmp'); tmp.write_text(json.dumps(told)); os.replace(tmp, _notified_path())
        except OSError: pass
    return out


TURNS = board_turns


def state_dir():
    base = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')
    d = base / 'state' / 'board-post-reach'; d.mkdir(parents=True, exist_ok=True); return d


def modes_from_env():
    base = os.environ.get('BOARD_POST_REACH_STOP', 'observe').strip().lower() or 'observe'
    return {'claude': base, 'codex': base, 'ack': base,
            'watch': os.environ.get('BOARD_WATCH_REARM_STOP', '').strip().lower() or base,
            'turn': os.environ.get('BOARD_OWN_TURN_STOP', '').strip().lower() or base}


def block_reason(found):
    acks = [a for k, a in found if k == 'ack']; posts = [f'{k}: {a}' for k, a in found if k in ('claude', 'codex')]
    watches = [a for k, a in found if k == 'watch']; turns = [a for k, a in found if k == 'turn']
    parts = []
    if posts:
        parts.append('📮 掲示板に投稿し、 次に動く session がこの機械で生きている (' + '; '.join(posts) + ') のに、 この turn に SendMessage '
                     '(Codex なら codex queue) が無い。 投稿は push でない (CONTRACT#post-then-push): 今 1 行送る (thread id + 書いた中身)')
    if acks:
        parts.append('📨 掲示板の番を渡す message を受けた (' + '; '.join(acks) + ') のに、 この turn に返事 (SendMessage) も掲示板への投稿も無い。 '
                     '相手に見えるのは投稿と message だけ (chat は見えない): 「受け取った・何をする・いつ submit する」 の 1 行を SendMessage で返す')
    if watches:
        parts.append('👁 投稿か見張りの出力が「background で見張る」 を求めた依頼 (' + '; '.join(watches) + ') に、 見張りが動いていない '
                     '(この turn の run_in_background の watch も、 この機械で動いている watch も無い)。 Codex か別の機械の窓が関わるか、 相手の窓が全部終わっている = '
                     '次の書き込みはこの session に届かない (CONTRACT#codex-reach): 出力のその 1 行を Bash の run_in_background で今打つ')
    if turns:
        parts.append('📮 掲示板でこの session の番の依頼がある: ' + ' / '.join(turns) + '。 show --request <id> --sync で読み、 '
                     '答える・検収する・引き受ける (中身に本人の判断が要るなら本人に 1 行)。 この知らせは 1 件 1 回')
    return {'decision': 'block', 'reason': ' / '.join(parts) + '。 送らない理由 (相手が自分 / 既に別の経路で伝えた / 知らせだけで番が動かない) なら短い追記に 1 行。 返事の本文は出し直さない'}


def decide(payload, mode, modes=None):
    modes = modes or {k: mode for k in ('claude', 'codex', 'ack', 'watch', 'turn')}
    if all(m == 'off' for m in modes.values()) or payload.get('stop_hook_active'): return None
    path = payload.get('transcript_path')
    if not path or not os.path.isfile(path): return None
    turn = current_turn(load_entries(path))
    found = [m for m in misses(turn) if modes.get(m[0]) != 'off']
    if modes.get('watch') != 'off':
        try: found += watch_misses(turn, str(payload.get('session_id') or ''))
        except Exception: pass
    if modes.get('turn') != 'off':
        try: found += turn_misses(turn, str(payload.get('session_id') or ''))
        except Exception: pass
    if not found: return None
    seen = [m for m in found if modes.get(m[0]) == 'observe']
    if seen:
        try:
            with (state_dir() / 'observe.jsonl').open('a', encoding='utf-8') as f:
                f.write(json.dumps({'at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'session': (payload.get('session_id') or '')[:8],
                                    'misses': [f'{k}: {a}' for k, a in seen], 'transcript': str(path)}, ensure_ascii=False) + '\n')
        except OSError: pass
    blocking = [m for m in found if modes.get(m[0]) == 'block']
    return block_reason(blocking) if blocking else None


def main():
    if '--selftest' in sys.argv: return _selftest()
    try:
        payload = json.loads(sys.stdin.read() or '{}')
        if not isinstance(payload, dict): return 0
        modes = modes_from_env()
        out = decide(payload, modes['claude'], modes)
        if out: print(json.dumps(out, ensure_ascii=False))
    except Exception:
        return 0
    return 0


def _seat_cases(board):
    """[(name, the board's events, live windows, wanted counterpart_live)] seen from the window ME: who sits on a request."""
    here, far = f'claude@{board.this_host()}', 'claude@other-mac-of-the-owner'
    ME, CHIEF, DESK, KID = (f'{x * 4}{i * 4}-0000-4000-8000-000000000001' for x, i in (('a', '1'), ('b', '2'), ('c', '3'), ('d', '4')))
    count = [0]

    def ev(kind, sid, thread='t', *, agent='claude', at=here, label='workflow', **kw):
        count[0] += 1; n = count[0]
        e = {'schema_version': 2, 'event_id': f'20990101T{n // 60:02d}{n % 60:02d}00Z-{agent}-{n:06x}', 'thread_id': thread,
             'project': {'key': 'p', 'repo': None}, 'source_policy': 'ordinary', 'kind': kind, 'summary': 'x', 'details': '', 'supersedes': [],
             'created_at': f'2099-01-01T{n // 60:02d}:{n % 60:02d}:00Z', 'lease_until': '2099-12-31T00:00:00Z' if kind == 'claim' else None,
             'actor': {'agent': agent, 'session_id': sid, 'instance': at.replace('claude@', f'{agent}@'), 'task': label}, **kw}
        if kind == 'request': e.update(request_id=e['event_id'], acceptance='y')
        return e

    def asked(by, to, review='role-p-reviewer', *, to_agent='claude', details='review-separate: yes', **kw):
        return ev('request', by, assignee={'agent': to_agent, 'session_id': to}, initial_reviewer={'agent': 'claude', 'session_id': review}, details=details, **kw)

    def took(req, sid, **kw): return ev('claim', sid, request_id=req['event_id'], **kw)
    def desk(sid='role-p-reviewer', window=DESK, **kw): return ev('note', sid, 'desk', label=f'{window[:8]} (opus)', **kw)
    def standing(by, to, **kw): return asked(by, to, 'role-p-owner-review', details='standing-request: yes', **kw)
    cases = []

    def case(name, live, want, req, *more, before=()): cases.append((name, [*before, req, *more], {w[:8] for w in live}, want, req['event_id']))
    r = standing(CHIEF, 'role-p-defender')
    case('standing: a desk posts under its own standing request, nobody else is open → no watch', [], True, r, took(r, 'role-p-defender', label=f'{ME[:8]} (opus)'))
    r = asked(ME, 'role-p-check', 'role-p-owner-review', details='')
    case('inner agent: a request to an agent of this window, picked up by it → no watch', [], True, r, took(r, 'role-p-check', label=f'subagent of {ME[:8]} (opus)'))
    d, w = desk(), desk('role-p-build-desk', KID)
    r = asked(ME, 'role-p-build-desk')
    case('live desk: a fresh request to a desk known from another thread → no watch', [KID, DESK], True, r, before=[d, w, ev('note', 'role-p-build-desk', 'desk')])
    r = asked(CHIEF, 'role-p-work')
    case('live requester: a reviewer nobody has opened is no window → no watch', [CHIEF], True, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'))
    r = asked(ME, 'role-p-work')
    case('to be started: this window asked and nobody picked it up → no watch', [], True, r)
    old, up = desk(at=far), ev('request', ME, 'desk2', assignee={'agent': 'claude', 'session_id': 'role-p-reviewer'}, details='standing-request: yes',
                               initial_reviewer={'agent': 'claude', 'session_id': 'role-p-owner-review'})
    r = asked(ME, 'role-p-work')
    case('desk started again here after one on another machine → no watch', [], True, r, before=[old, up])
    old = desk('role-p-owner-review', at=far)
    r = asked(CHIEF, 'role-p-work', 'role-p-owner-review', details='')
    case('own review role: it is the requester, whoever used the role before → no watch', [CHIEF], True, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'), before=[old])
    r = asked(ME, 'role-p-work')
    case('closed request → nothing to ask', [DESK], None, r, ev('abandoned', 'role-p-reviewer', request_id=r['event_id']))

    d = desk(); r = asked(ME, 'role-p-codex', to_agent='codex')
    case('Codex picked it up, the Claude reviewer is alive → watch', [DESK], False, r, took(r, 'role-p-codex', agent='codex'), before=[d])
    d = desk(); r = asked(ME, 'role-p-codex', to_agent='codex')
    case('Codex addressed, not picked up yet, the reviewer is alive → watch', [DESK], False, r, before=[d])
    d = desk(); r = asked(ME, 'role-p-work', details='launch-host: other-mac-of-the-owner')
    case('to be started on another machine, the reviewer is alive → watch', [DESK], False, r, before=[d])
    d = desk(); r = asked(CHIEF, 'role-p-work', at=far)
    case('the requester is on another machine → watch', [DESK], False, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'), before=[d])
    d = desk(at=far); r = asked(CHIEF, 'role-p-work')
    case('the reviewer desk is on another machine → watch', [CHIEF], False, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'), before=[d])
    r = standing(ME, 'role-p-codex', to_agent='codex')
    case('a standing request picked up by Codex → watch', [], False, r, took(r, 'role-p-codex', agent='codex'))
    r = standing(ME, 'role-p-codex', to_agent='codex')
    case('a standing request addressed to Codex, the order decides → watch', [], False, r)
    r = asked(CHIEF, 'role-p-work')
    case('a window of another machine wrote a note on it → watch', [CHIEF], False, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'),
         ev('note', KID, at=far, request_id=r['event_id']))
    d = desk(); r = asked(CHIEF, 'role-p-work')
    case('every other window has ended → watch', [], False, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'), before=[d])
    r = asked(ME, 'role-p-work', 'role-p-owner-review', details='')
    case('the window that picked it up has ended → watch', [], False, r, took(r, 'role-p-work', label=f'{KID[:8]} (opus)'))
    d = ev('note', 'role-p-reviewer', 'desk'); r = asked(CHIEF, 'role-p-work')
    case('unknown window: posts under the reviewer role name none → watch', [CHIEF], False, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'), before=[d])
    r = asked(CHIEF, 'role-p-work', KID)
    case('unknown machine: a reviewer id nobody posted under → watch', [CHIEF], False, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'))
    r = asked(ME, 'role-p-codex', 'role-p-owner-review', to_agent='codex', details='')
    c = took(r, 'role-p-codex', agent='codex')
    b = ev('blocker', 'role-p-codex', agent='codex', request_id=r['event_id'], reply_to=c['event_id'])
    case('the origin: a Codex worker asked, this window answered with update → watch', [], False, r, c, b,
         ev('update', 'role-p-owner-review', label=f'{ME[:8]} (opus)', request_id=r['event_id'], reply_to=b['event_id']))
    d = desk(); r = asked(ME, 'role-p-codex', to_agent='codex')
    case('Codex on this machine with a window id in its label → watch', [DESK, KID], False, r,
         took(r, 'role-p-codex', agent='codex', label=f'{KID[:8]} (sol)'), before=[d])
    d = desk(); r = asked(ME, 'role-p-work', details='launch-host: other-mac-of-the-owner')
    case('picked up here although it was to start elsewhere → no watch', [DESK, KID], True, r, took(r, 'role-p-work', label=f'{KID[:8]} (opus)'), before=[d])
    r = asked(CHIEF, 'role-p-work', 'role-p-owner-review', details='')
    case('another window wrote as the own review role, it counts → no watch', [KID], True, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'),
         ev('note', 'role-p-owner-review', label=f'{KID[:8]} (opus)', request_id=r['event_id']))
    d = [desk(), ev('note', 'role-p-reviewer', 'desk', at=far)]; r = asked(CHIEF, 'role-p-work')
    case('the reviewer role went on on another machine → watch', [CHIEF, DESK], False, r, took(r, 'role-p-work', label=f'{ME[:8]} (opus)'), before=d)
    d = [desk(), ev('note', KID, 'other', at=far)]; r = asked(ME, KID)
    case('a window id that posts from another machine → watch', [DESK], False, r, before=d)
    return ME, cases


def _selftest_seats():
    """The rule on the real engine (board.reduce_workflow and its helpers); the live registry is a stand-in. One line per case."""
    import tempfile
    board, _, _ = _engine()
    registry = set()
    board._session_model = lambda: type('S', (), {'live_address': staticmethod(lambda sid: {'address': 'uds:/x'} if sid[:8] in registry else None)})
    me, cases = _seat_cases(board)
    failed = 0
    for name, events, live, want, rid in cases:
        registry.clear(); registry.update(live | {me[:8]})
        try: got = counterpart_live(Path('/b'), 'claude', me, rid, events, me)
        except Exception as ex: got = f'{type(ex).__name__}: {ex}'
        ok = got is want; failed += not ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ('' if ok else f' (got {got}, want {want})'))
    # the whole way: the printed line names the role, the hook payload names the window
    name, events, live, _, rid = next(c for c in cases if c[0].startswith('inner agent'))
    line = f'→ 相手の書き込みで起こされるように、 background で見張る: python3 /e/board.py watch --root /b --agent claude --session role-p-owner-review --request {rid}\n'
    rows = [{'type': 'user', 'message': {'content': 'go'}}, {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': line}]}}]
    registry.clear()
    globals().update(EVENTS=lambda root: events, LIVE=counterpart_live, WATCHES=lambda: [])
    with tempfile.TemporaryDirectory() as td:
        os.environ['CLAUDE_CONFIG_DIR'] = td
        p = Path(td) / 't.jsonl'; p.write_text('\n'.join(json.dumps(r) for r in rows) + '\n')
        ask = lambda sid: decide({'transcript_path': str(p), 'session_id': sid}, 'block', {'watch': 'block', 'turn': 'off'})
        ok = ask(me) is None and rid in str(ask('eeee5555-0000-4000-8000-000000000001'))
    print(f"[{'PASS' if ok else 'FAIL'}] payload window: the watch kind passes this window's id on")
    failed += not ok
    quoted = [dict(r, message={'content': [{'type': 'tool_result', 'content': line.replace(rid, "{rid}\\n'")}]}) for r in rows[1:]]
    globals()['EVENTS'] = lambda root: (_ for _ in ()).throw(OSError('no board at the quoted path'))
    ok = watch_misses(quoted, me) == []
    print(f"[{'PASS' if ok else 'FAIL'}] quoted line: a source text shown on screen names no request → no watch")
    return failed + (not ok)


def _selftest():
    import tempfile
    reach = 'event_id=x\nposted x\n→ 次に動く claude/56706b91 はこの機械で生きている: SendMessage の to = uds:/tmp/cc-socks/1.sock で thread id と書いた中身を 1 行\n'
    codex = 'posted y\n→ 次に動く codex/01a00000 に知らせる (生きている): codex queue --thread 01a0 --message \'掲示板 p/t: 書き込みあり。 inbox --agent codex --session 01a0 --sync で読む\'\n'
    inbound = ('Another Claude session sent a message:\n<cross-session-message from="uds:/tmp/cc-socks/7.sock" from-session="local_x" from-name="n" from-mode="prompting">\n'
               '依頼 20260101T000000Z-claude-abcdef に revise を出しました。 直したら submit してください。\n</cross-session-message>')
    def u(text): return {'type': 'user', 'message': {'content': text}}
    def res(text): return {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': text}]}}
    def call(name, inp=None): return {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': name, 'input': inp or {}}]}}
    def text(t): return {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': t}]}}
    cases = {
        'post then no message → miss': ([u('go'), call('Bash'), res(reach), text('done')], [('claude', 'uds:/tmp/cc-socks/1.sock')]),
        'post then SendMessage → ok': ([u('go'), call('Bash'), res(reach), call('SendMessage', {'to': 'x', 'message': 'm'}), text('done')], []),
        'post then desktop send_message → ok': ([u('go'), call('Bash'), res(reach), call('mcp__ccd_session_mgmt__send_message', {'session_id': 'x', 'message': 'm'})], []),
        'message before the post does not count': ([u('go'), call('SendMessage', {'to': 'x', 'message': 'm'}), call('Bash'), res(reach)], [('claude', 'uds:/tmp/cc-socks/1.sock')]),
        'reach in an earlier turn only → ok': ([u('go'), call('Bash'), res(reach), u('next'), call('Bash'), res('posted z\n')], []),
        'codex thread then codex queue via Bash → ok': ([u('go'), call('Bash'), res(codex), call('Bash', {'command': "codex queue --thread 01a0 --message 'x'"})], []),
        'codex thread, no queue → miss': ([u('go'), call('Bash'), res(codex)], [('codex', 'codex queue')]),
        'no post → ok': ([u('go'), call('Bash'), res('ok\n'), text('done')], []),
        'two posts, one message → ok': ([u('go'), call('Bash'), res(reach), call('Bash'), res(reach), call('SendMessage', {'to': 'x'})], []),
        # the other direction: a hand-over message answered by a reply, by a board post, or not at all
        'hand-over message, no reply, no post → ack miss': ([u(inbound), call('Bash', {'command': 'git status'}), text('直します')], [('ack', 'uds:/tmp/cc-socks/7.sock')]),
        'hand-over message + SendMessage → ok': ([u(inbound), call('SendMessage', {'to': 'x', 'message': '受け取った'}), text('ok')], []),
        'hand-over message + board post → ok': ([u(inbound), call('Bash', {'command': 'python3 scripts/board.py submit --root b --request x'}), text('ok')], []),
        'cross-session chat without a request id → ok': ([u('<cross-session-message from="uds:/tmp/cc-socks/7.sock">お疲れさま</cross-session-message>'), text('ok')], []),
        'request id outside a cross-session message → ok': ([u('request 20260101T000000Z-claude-abcdef を見て'), text('ok')], []),
        'hand-over message in an earlier turn only → ok': ([u(inbound), call('SendMessage', {'to': 'x'}), u('next'), call('Bash'), text('ok')], []),
    }
    # the board, ps and the live registry stand-ins (the watch and turn kinds below set their own)
    os.environ['BOARD_POST_REACH_BOARDS'] = '/fixture-board'
    globals().update(TURNS=lambda root: [], WATCHES=lambda: [], LIVE=lambda *a: False, EVENTS=lambda root: [])
    with tempfile.TemporaryDirectory() as td:
        os.environ['CLAUDE_CONFIG_DIR'] = td
        for name, (entries, want) in cases.items():
            p = Path(td) / 'tr.jsonl'
            p.write_text('\n'.join(json.dumps(e) for e in entries) + '\n')
            got = misses(current_turn(load_entries(p)))
            assert got == want, (name, got, want)
            out = decide({'transcript_path': str(p), 'session_id': 'abcdef12'}, 'block')
            assert bool(out) == bool(want), (name, out)
            assert decide({'transcript_path': str(p), 'stop_hook_active': True}, 'block') is None, name
            assert decide({'transcript_path': str(p)}, 'off') is None, name
            assert decide({'transcript_path': str(p), 'session_id': 'abcdef12'}, 'observe') is None, name
        log = (Path(td) / 'state' / 'board-post-reach' / 'observe.jsonl').read_text().splitlines()
        assert len(log) == sum(1 for _, (e, w) in cases.items() if w), len(log)
        assert all('uds:' in l or 'codex' in l for l in log)
        assert sum('"ack: ' in l for l in log) == 1, log
        blocked = decide({'transcript_path': str(p), 'session_id': 'abcdef12'}, 'block')   # p = the last case written (ok) → None
        assert blocked is None
        p.write_text('\n'.join(json.dumps(e) for e in cases['hand-over message, no reply, no post → ack miss'][0]) + '\n')
        r = decide({'transcript_path': str(p), 'session_id': 'abcdef12'}, 'block')['reason']
        assert '📨' in r and 'uds:/tmp/cc-socks/7.sock' in r and '📮' not in r, r
        assert decide({'transcript_path': str(Path(td) / 'missing.jsonl')}, 'block') is None   # fail-open

        # ---- watch: the output asked for a background watch and the other side cannot message this session
        rid = '20990101T010203Z-claude-a1b2c3'
        asked = ('posted u\n📋 この依頼の今: [作業中] 番 = codex/0a0a0a0a / 開いた blocker なし\n'
                 f'→ 相手の書き込みで起こされるように、 background で見張る (Claude = Bash の run_in_background): python3 /e/board.py watch --root /b --agent claude --session role-p-owner-review --request {rid}\n'
                 "→ 次に動く codex/0a0a0a0a に知らせる (生きている): codex queue --thread 0a0a --message 'x inbox --agent codex --session r --sync'\n")
        woke = (f'📮 p/t blocker 2099-01-01T01:15 from codex/role-p-w: 相談\n→ 続きを見張る (background): python3 /e/board.py watch --root /b'
                f' --agent claude --session role-p-owner-review --request {rid} --since E2\n')
        bg = call('Bash', {'command': f'python3 /e/board.py watch --root /b --agent claude --session role-p-owner-review --request {rid}', 'run_in_background': True})
        fg = call('Bash', {'command': f'python3 /e/board.py watch --root /b --agent claude --session role-p-owner-review --request {rid}'})
        queued = call('Bash', {'command': "codex queue --thread 0a0a --message 'x'"})
        wcases = {
            'answer to a Codex question, no watch → miss': ([u('go'), call('Bash'), res(asked), queued, text('答えた')], [('watch', rid)], {}),
            'answer + background watch → ok': ([u('go'), call('Bash'), res(asked), queued, bg, text('見張る')], [], {}),
            'answer + foreground watch → miss': ([u('go'), call('Bash'), res(asked), queued, fg], [('watch', rid)], {}),
            'a live Claude counterpart named in the output → ok': ([u('go'), call('Bash'), res(asked.replace('codex queue', 'x') + reach), call('SendMessage', {'to': 'x'})], [], {}),
            'a watch already running here → ok': ([u('go'), call('Bash'), res(asked), queued], [], {'WATCHES': lambda: [f'python3 /e/board.py watch --request {rid}']}),
            'a watcher of another layer declares the request → ok': ([u('go'), call('Bash'), res(asked), queued], [], {'WATCHES': lambda: [f'python3 -B /l/desk.py --loop --watches-request {rid} -- r']}),
            'a watcher that names the request only for its lease → miss': ([u('go'), call('Bash'), res(asked), queued], [('watch', rid)], {'WATCHES': lambda: [f'python3 -B /l/desk.py --loop --lease {rid} --watches-request other -- r']}),
            'the board names a live Claude counterpart → ok': ([u('go'), call('Bash'), res(asked), queued], [], {'LIVE': lambda *a: True}),
            'the request is closed → ok': ([u('go'), call('Bash'), res(asked), queued], [], {'LIVE': lambda *a: None}),
            'a watch woke and was read, not re-armed → miss': ([u('<task-notification>done</task-notification>'), call('Read'), res(woke), text('読んだ')], [('watch', rid)], {}),
            'a watch woke and was re-armed → ok': ([u('<task-notification>done</task-notification>'), call('Read'), res(woke), bg], [], {}),
        }
        assert WATCH_PROC.search(f'/usr/bin/python3 /e/board.py watch --root /b --request {rid}') and \
            WATCH_PROC.search(f'python3 -u board.py watch --request {rid}') and \
            WATCH_PROC.search(f'/Library/Frameworks/Python3.framework/Versions/3.9/Resources/Python.app/Contents/MacOS/Python /e/board.py watch --request {rid}')
        assert not WATCH_PROC.search(f"/bin/zsh -c python3 - <<'EOF' … board.py watch --request {rid}")   # a shell quoting the line
        assert watching(rid, [f'python3 /e/board.py watch --request {rid} --since E']) and not watching(rid, [f'python3 b.py watch --request {rid}x'])
        assert DECLARED_PROC.search(f'/x/Python -B /l/desk.py --loop --watches-request {rid}') and \
            not DECLARED_PROC.search(f'python3 -B /l/desk.py --loop --lease {rid}') and \
            not DECLARED_PROC.search(f'/bin/zsh -c python3 /l/desk.py --watches-request {rid}')   # a shell quoting the line
        for name, (entries, want, stand) in wcases.items():
            saved = {k: globals()[k] for k in stand}; globals().update(stand)
            try:
                p = Path(td) / 'w.jsonl'; p.write_text('\n'.join(json.dumps(e) for e in entries) + '\n')
                got = watch_misses(current_turn(load_entries(p)))
                assert got == want, (name, got, want)
                out = decide({'transcript_path': str(p), 'session_id': 'abcdef12'}, 'block')
                assert bool(out) == bool(want) and (not want or '👁' in out['reason']), (name, out)
            finally:
                globals().update(saved)

        # ---- turn: the board says this session's move is due; told once per post
        me = 'abcdef12-0000-4000-8000-000000000001'
        row = {'request_id': rid, 'project': 'p', 'thread_id': 't', 'status': 'blocked', 'label': '相談待ち', 'native': 'abcdef12',
               'event_id': '20990101T011500Z-codex-d4e5f6', 'kind': 'blocker', 'created_at': '2099-01-01T01:15:00Z', 'by': 'codex', 'title': 'x'}
        other = dict(row, native='99999999', event_id='E-other', request_id='20990101T000000Z-claude-000001')
        globals()['TURNS'] = lambda root: [row, other]
        p = Path(td) / 't.jsonl'; p.write_text('\n'.join(json.dumps(e) for e in [u('物理の話'), text('答え')]) + '\n')
        out = decide({'transcript_path': str(p), 'session_id': me}, 'block')
        assert out and '📮 掲示板でこの session の番' in out['reason'] and rid in out['reason'] and 'E-other' not in out['reason'] \
            and '20990101T000000Z-claude-000001' not in out['reason'], out
        assert decide({'transcript_path': str(p), 'session_id': me}, 'block') is None   # told once per post
        row2 = dict(row, event_id='20990101T020000Z-codex-aaaaaa', kind='submit', status='submitted', label='確認待ち')
        globals()['TURNS'] = lambda root: [row2]
        p.write_text('\n'.join(json.dumps(e) for e in [u('go'), call('Bash', {'command': f'board.py show --request {rid} --sync'}), text('読んだ')]) + '\n')
        assert decide({'transcript_path': str(p), 'session_id': me}, 'block') is None   # named in this turn = told, and marked
        p.write_text('\n'.join(json.dumps(e) for e in [u('next'), text('x')]) + '\n')
        assert decide({'transcript_path': str(p), 'session_id': me}, 'block') is None   # not again
        row3 = dict(row, event_id='20990101T030000Z-codex-bbbbbb')
        globals()['TURNS'] = lambda root: [row3]
        modes = {'claude': 'block', 'codex': 'block', 'ack': 'block', 'watch': 'block', 'turn': 'observe'}
        assert decide({'transcript_path': str(p), 'session_id': me}, 'block', modes) is None   # observe: recorded, not blocked
        log = (Path(td) / 'state' / 'board-post-reach' / 'observe.jsonl').read_text()
        assert '"turn: p/t [相談待ち] blocker by codex' in log, log[-300:]
        assert decide({'transcript_path': str(p), 'session_id': me}, 'block', dict(modes, turn='off')) is None
        globals()['TURNS'] = lambda root: (_ for _ in ()).throw(OSError('locked'))
        assert decide({'transcript_path': str(p), 'session_id': me}, 'block') is None   # a board that cannot be read = quiet
    if _selftest_seats(): return 1
    print('board-post-reach-check selftest: ok')
    return 0


if __name__ == '__main__':
    sys.exit(main())
