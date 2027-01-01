"""Version 2 request/receipt protocol. Pure reducer shared by readers and writer."""
from __future__ import annotations
import datetime as dt

KINDS = {'request', 'claim', 'submit', 'accept', 'revise', 'release', 'blocker', 'update', 'finding', 'abandoned', 'handover', 'note'}
LABELS = {'requested':'引受待ち', 'working':'作業中', 'submitted':'確認待ち', 'revision':'修正待ち', 'blocked':'相談待ち', 'stale':'担当期限切れ', 'accepted':'確認済み', 'abandoned':'取り下げ', 'invalid':'記録の要確認'}
COARSE = {'request':'Work requested.', 'submit':'Work submitted.', 'accept':'Work accepted.', 'revise':'Revision requested.', 'release':'Work released.', 'handover':'Work handed over.', 'note':'Status noted.'}

def timestamp(s):
    t = dt.datetime.fromisoformat(s.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError('timezone required')
    return t

def identity(e):
    a = e.get('actor', {})
    return a.get('agent'), a.get('session_id')

def address(actor):
    return {'agent': actor['agent'], 'session_id': actor['session_id']}

def participant_identity(actor):
    return actor.get('agent'), actor.get('session_id')

ROLE_PREFIXES = ('role-', 'resident-')
# A reviewer takeover (CONTRACT.md#reviewer-takeover): a successor role takes the reviewer role of a request whose
# reviewer is one native window that has gone quiet. The evidence rides in `details` (no schema field), as the
# requester's withdrawal mark does, so the event shape stays what every reader validates.
TAKEOVER_NOTICE_PREFIX = 'reviewer-takeover-notice: '
TAKEOVER_SILENCE = dt.timedelta(hours=24)
TAKEOVER_WAIT = dt.timedelta(minutes=30)

def is_role(session_id):
    """A role id (`role-<project>-<function>`, `resident-<host>-<agent>`): an address the owner mints, not one session."""
    return isinstance(session_id, str) and session_id.startswith(ROLE_PREFIXES)

def _pair(x):
    if x is None: return None
    if isinstance(x, dict): return x.get('agent'), x.get('session_id')
    return tuple(x)

def same_session(a, b):
    """Whether two addresses ((agent, session_id) pairs or {'agent', 'session_id'} dicts) name the same participant.

    A native id is one vendor's session, so agent and id must both match. A role id names whichever session the owner
    opens under it, of either vendor, so the id alone decides (CONTRACT.md#role-any-agent). Measured: requests to
    `claude` + a role went unseen while the session working under it was a Codex session, whose inbox and claim
    compared the agent too."""
    a, b = _pair(a), _pair(b)
    if a is None or b is None or a[1] != b[1]: return False
    return a[0] == b[0] or is_role(a[1])

def address_label(addr, sep=' / '):
    """One address for people and agents to read: a role id alone (either vendor may act under it), a native id with
    its agent."""
    if not addr: return '—'
    sid = addr.get('session_id') or ''
    return f"{sid} (Claude / Codex どちらでも)" if is_role(sid) else f"{addr.get('agent')}{sep}{sid}"

def _who(addr):
    """A string key for one participant (JSON-safe; a role id is one key whatever the agent)."""
    a, s = _pair(addr)
    return s if is_role(s) else f'{a}/{s}'

def takeover_notice(e):
    """The note id a reviewer takeover names in its details, else None."""
    for line in (e.get('details') or '').splitlines():
        if line.startswith(TAKEOVER_NOTICE_PREFIX):
            return line[len(TAKEOVER_NOTICE_PREFIX):].strip() or None
    return None

def takeover_problem(s, e, at):
    """Why a reviewer handover by a non-reviewer is refused ('' when it is a valid takeover). CONTRACT.md#reviewer-takeover.
    The old reviewer is a native id (a role id is received by whoever opens under it), the taker posts under a role id
    and hands the role to itself, its own note on this request named in the details is at least TAKEOVER_WAIT old, and
    the old reviewer has posted nothing on this request since that note nor for TAKEOVER_SILENCE."""
    notice_id = takeover_notice(e)
    if not notice_id:
        return 'only current reviewer or owner can hand over a request'
    if e.get('handover_role') != 'reviewer':
        return 'a takeover moves the reviewer role only'
    old = s['reviewer'] or {}
    if is_role(old.get('session_id')):
        return 'the reviewer is a role id: whoever opens under it receives, so no takeover'
    me = identity(e)
    if not is_role(me[1]):
        return 'a takeover is posted under the successor role id'
    if not same_session(e.get('target'), me):
        return 'a takeover hands the reviewer role to the posting role itself'
    notice = next((n for n in s['notes'] if n.get('event_id') == notice_id), None)
    if notice is None or not same_session(identity(notice), me):
        return f'takeover notice {notice_id} must be an earlier note on this request by the same role'
    noticed = timestamp(notice['created_at'])
    if at - noticed < TAKEOVER_WAIT:
        return f'wait {int(TAKEOVER_WAIT.total_seconds() // 60)} minutes after the takeover notice'
    last = s['last_by'].get(_who(old))
    if last is not None and timestamp(last) >= noticed:
        return 'the reviewer posted after the takeover notice'
    quiet_from = max(timestamp(x) for x in (last, s['reviewer_since']) if x)
    if at - quiet_from < TAKEOVER_SILENCE:
        return f'the reviewer has been quiet on this request for less than {int(TAKEOVER_SILENCE.total_seconds() // 3600)} hours'
    return ''

# The requesting window moves the reviewer role of its own request (CONTRACT.md#requester-handover): posted under the
# current reviewer's role id with this line, so readers of any age take it as that role's handover. board.py checks the
# whole rule before it goes up (board_reviewer_move.py); every reader that knows the line checks what this thread shows.
REQUESTER_HANDOVER_PREFIX = 'handover-by-requester: '
PICKUP = '引き受けた:'                              # the same words board.py writes (`pickup`, `pickup --release`)
PICKUP_RELEASE = '引き受けを手放した:'
RECEIVED_LINE = 'pickup-kind: received'            # pickup --received: a watcher's mark that the request arrived, nothing read yet

def only_arrived(e, waited):
    """Whether a post says nothing has been read yet: a pickup marked as an arrival, the release of a pickup, or a pickup
    taken while nothing had yet waited for the reviewer (`waited` = a submission or a question came before it)."""
    text = e.get('summary') or ''
    if e.get('kind') != 'note':
        return False
    return text.startswith(PICKUP_RELEASE) or (
        text.startswith(PICKUP) and (not waited or RECEIVED_LINE in (e.get('details') or '').splitlines()))

def requester_handover_native(e):
    """The requesting window's native 8 characters a reviewer handover names in its details, else ''."""
    if e.get('kind') != 'handover':
        return ''
    for line in (e.get('details') or '').splitlines():
        if line.startswith(REQUESTER_HANDOVER_PREFIX):
            return line[len(REQUESTER_HANDOVER_PREFIX):].strip()
    return ''

def requester_handover_problem(s, e):
    """Why a handover that carries the requester's mark is dropped by a reader, or '' (what this thread alone shows)."""
    old = s['reviewer'] or {}
    if e.get('handover_role') != 'reviewer':
        return 'a requester moves the reviewer role only'
    if not is_role(old.get('session_id')) or not is_role((e.get('target') or {}).get('session_id')):
        return 'a requester moves the review from one reviewer role to another'
    if same_session(e.get('target'), identity(s['request'])):
        return 'a requester does not take the review itself'
    if s['review'] is not None or s['passed_on'] or _who(old) in s['read_by']:
        return 'the review had begun: its reviewer hands it over'
    return ''

def request_first(events):
    """The order given, with a request moved ahead of the events written in the same second.

    created_at counts seconds and an event id ends in random characters. The board reads its history in commit order;
    every other reader sorts by (created_at, event_id), and half the time that puts the reviewer handover `request` posts
    together with a request before the request itself. It was then dropped as "request missing", the review stayed with
    the requester, and the desk's acceptance was refused: an accepted request read as submitted (measured). With this,
    both orders gave the same state for every request in the history measured."""
    out = []
    for e in events:
        at = len(out)
        if isinstance(e, dict) and e.get('kind') == 'request' and e.get('schema_version') == 2:
            while at and isinstance(out[at-1], dict) and out[at-1].get('created_at') == e.get('created_at'):
                at -= 1
        out.insert(at, e)
    return out

def _within_second(group):
    """The events of one second: each behind the event it replies to, and a claim behind the release that made room for it."""
    ids = {e['event_id']: k for k, e in enumerate(group) if e.get('event_id')}

    def before(k):
        e = group[k]
        if e.get('reply_to') in ids:
            yield ids[e['reply_to']]
        if e.get('kind') == 'claim':
            for n, x in enumerate(group):
                if x.get('kind') == 'release' and x.get('request_id') == e.get('request_id') and x.get('reply_to') != e.get('event_id'):
                    yield n
    out, put = [], set()

    def place(k):
        if k in put:
            return
        put.add(k)
        for n in before(k):
            place(n)
        out.append(group[k])
    for k in range(len(group)):
        place(k)
    return out

def replies_after(events):
    """The order given, with the events of one second put in the order they can have been written (_within_second).

    A claim and the submission that answers it can carry one second. A reader that sorts by (created_at, event_id) then
    puts the submission first half the time; it was dropped as the reply to an unknown claim, and a submitted request
    read as being worked on (reproduced). The same with a standing desk that renews its claim: the new claim answers the
    request, not the release before it, and read first it was dropped as a second claim, so the desk read as unclaimed
    (the closest pair in the history measured: two seconds). Events of different seconds and other events of one second
    keep their order; commit order comes back unchanged."""
    out, i = [], 0
    while i < len(events):
        at, j = events[i].get('created_at') if isinstance(events[i], dict) else None, i + 1
        while at and j < len(events) and isinstance(events[j], dict) and events[j].get('created_at') == at:
            j += 1
        out += _within_second(events[i:j]) if j - i > 1 else events[i:j]
        i = j
    return out

def reduce_workflow(events, now):
    state = {'status':'invalid', 'request':None, 'claim':None, 'submission':None,
             'blocker':None, 'question':None, 'answer':None, 'review':None,
             'waiting_on':None, 'next_action':'', 'claim_expired':False,
             'errors':[], 'accepted_ids':[], 'assigned_to':None, 'reviewer':None, 'notes':[], 'receipt_profile':None,
             'last_by':{}, 'read_by':{}, 'passed_on':False, 'reviewer_since':None, 'last_claim':None, 'last_release':None, 'withdrawal':None}
    seen = set()
    # Legacy (v1) events cannot move a request, so they are errors only once a v2 request exists in the
    # thread. Before that (v1 status thread later joined by v2 notes) they stay live and inert.
    events = replies_after(request_first(events))
    has_request = any(e.get('kind') == 'request' and e.get('schema_version') == 2 for e in events)
    waited = False   # a submission or a question has come: from here on an unmarked pickup may mean its window is reading
    for e in events:
        if e.get('schema_version') != 2 and not has_request:
            seen.add(e.get('event_id')); state['accepted_ids'].append(e.get('event_id')); continue
        try:
            apply(state, e, seen)
            seen.add(e['event_id'])
            state['accepted_ids'].append(e['event_id'])
            if state['request'] is not None and isinstance(e.get('actor'), dict) and not requester_handover_native(e):
                key, at = _who(identity(e)), e['created_at']
                if key not in state['last_by'] or timestamp(at) > timestamp(state['last_by'][key]):
                    state['last_by'][key] = at
                if not only_arrived(e, waited):
                    state['read_by'][key] = at
            waited = waited or e.get('kind') in ('submit', 'blocker')
        except (ValueError, KeyError, TypeError) as ex:
            state['errors'].append(f"{e.get('event_id', '?')}: {ex}")
    req = state['request']
    if not req:
        return state
    st = state['status']
    state['claim_expired'] = bool(state['claim'] and st not in {'accepted', 'abandoned'}
        and timestamp(state['claim']['lease_until']) <= now)
    # Lease expiry concerns the worker; it cannot answer a question or receipt
    # owed by the reviewer. Preserve that responsibility until an explicit reply.
    if st in {'working', 'revision'} and state['claim_expired']:
        state['status'] = st = 'stale'
    receiver = state['reviewer']
    state['waiting_on'] = None if st in {'accepted','abandoned'} else receiver if st in {'submitted','blocked'} else state['assigned_to']
    state['next_action'] = {'requested':'依頼と完了条件を読み、引き受ける', 'working':'成果物を作り、提出する',
        'submitted':'成果物と完了条件を照合し、確認済みか差し戻しを返す', 'revision':'指摘に対応し、再提出する',
        'blocked':'相談内容を確認して返答する', 'stale':'前の note と成果物を show --request で読んでから担当を取り直す。取り下げが必要なら依頼側に相談する',
        'accepted':'', 'abandoned':''}.get(st, '')
    return state

def apply(s, e, seen):
    def need(ok, msg):
        if not ok: raise ValueError(msg)
    eid, kind = e['event_id'], e['kind']
    need(eid not in seen, 'duplicate event_id')
    need(e.get('schema_version') == 2, 'legacy event cannot change a request workflow')
    need(kind in KINDS, 'unsupported workflow event (use submit, not done)')
    need(not e.get('supersedes'), 'workflow corrections use revise/release; supersedes is legacy-only')
    at = timestamp(e['created_at'])
    if kind == 'note':
        # Status sharing that never moves a request. Allowed before or after a request exists,
        # so agents do not fall back to hand-committed legacy v1 events (measured: sessions of both vendors did).
        # Notes after the request are kept for inbox/show: a requester narrows or widens the work in a note, and a
        # view that dropped them sent the worker to read events/ by hand (measured).
        if s['request'] is not None:
            s['notes'].append(e)
        return
    req = s['request']
    if kind == 'request':
        need(req is None, 'one request per thread')
        need(e['request_id'] == eid, 'request_id must equal request event_id')
        need(not same_session(e['assignee'], identity(e)), 'requester and assignee sessions must differ')
        need(bool(e['acceptance'].strip()), 'completion conditions required')
        receiver = e.get('initial_reviewer', address(e['actor']))
        need(not same_session(receiver, e['assignee']), 'worker and initial reviewer sessions must differ')
        s.update(request=e, status='requested', assigned_to=e['assignee'], reviewer=receiver,
                 receipt_profile=e.get('receipt_profile'), reviewer_since=e['created_at'])
        return
    need(req is not None, 'request missing')
    need(e['request_id'] == req['event_id'], 'wrong request_id')
    need(e['project'] == req['project'] and e['source_policy'] == req['source_policy'], 'request scope changed')
    need(s['status'] not in {'accepted','abandoned'},
         'request already closed: nothing to release (the claim ended with it)' if kind == 'release'
         else 'request already closed; create a new request')
    actor = e['actor']['agent']
    reviewer = same_session(identity(e), s['reviewer'])
    worker = same_session(identity(e), s['assigned_to'])
    claim = s['claim']
    if kind == 'handover':
        if not (reviewer or actor == 'human'):
            why = takeover_problem(s, e, at)
            need(not why, why)
        if requester_handover_native(e):
            why = requester_handover_problem(s, e)
            need(not why, why)
        need(e.get('reply_to') == req['event_id'], 'handover must name the request')
        target=e['target']; role=e['handover_role']
        other=s['reviewer'] if role=='assignee' else s['assigned_to']
        need(not same_session(target, other), 'worker and reviewer sessions must differ')
        if role=='assignee':
            need(s['status'] != 'submitted', 'review or return the current submission before handing over work')
            s.update(assigned_to=target, claim=None, status='blocked' if s['blocker'] else 'requested')
        elif role=='reviewer':
            name = e.get('receipt_profile')
            need(not name or s['receipt_profile'] in (None, name), 'receipt profile differs from the existing route')
            s['reviewer']=target
            s['reviewer_since']=e['created_at']
            # a handover that is neither the requester's nor marked as its move: the reviewer passed on what it saw, or the owner moved it
            s['passed_on'] = s['passed_on'] or not (requester_handover_native(e) or same_session(identity(e), identity(req)))
            if name:
                s['receipt_profile'] = name
        else: raise ValueError('unknown handover role')
    elif kind == 'abandoned':
        need(reviewer, 'only the reviewer session can withdraw (a window holding the reviewer role posts under that role id;'
                       ' the requesting window withdraws its own request under its own --session while no submission,'
                       ' question or live claim waits: CONTRACT.md#requester-withdraw)')
        s.update(status='abandoned', blocker=None, withdrawal=e)
    elif kind == 'claim':
        need(worker, 'only addressed session can claim')
        need(s['status'] != 'submitted', 'submission awaits receipt')
        need(timestamp(e['lease_until']) > at, 'lease must be in future')
        need(claim is None or timestamp(claim['lease_until']) <= at, 'another live claim exists; release it first')
        s.update(claim=e, last_claim=e, status='blocked' if s['blocker'] else 'working')
    elif kind in {'submit','release'}:
        need(claim is not None and same_session(identity(e), identity(claim)), 'only current claimant can submit/release')
        need(e.get('reply_to') == claim['event_id'], f"reply_to must identify current claim: {claim['event_id']}")
        if kind == 'release':
            need(s['status'] != 'submitted', 'cannot release a submitted result')
            s.update(claim=None, last_release=e, status='blocked' if s['blocker'] else 'requested')
        else:
            need(s['blocker'] is None, 'question awaits reviewer answer; cannot submit while blocked')
            need(timestamp(claim['lease_until']) > at, 'claim expired; reclaim before submission')
            need(s['status'] != 'submitted', 'already submitted')
            need(e['source_policy'] == 'encrypted-metadata-only' or bool(e.get('deliverables')), 'deliverable location required')
            s.update(submission=e, status='submitted', blocker=None)
    elif kind in {'accept','revise'}:
        need(reviewer, f"only designated reviewer session can review: post with --session {s['reviewer']['session_id']}")
        need(s['status'] == 'submitted', 'no submission awaiting receipt')
        need(e.get('reply_to') == s['submission']['event_id'], 'reply_to must identify latest submission')
        s.update(status='accepted' if kind == 'accept' else 'revision', blocker=None, review=e)
    elif kind == 'blocker':
        need(claim is not None and same_session(identity(e), identity(claim)), 'only current claimant can raise a blocker')
        need(s['status'] in {'working','revision','blocked'}, 'cannot block at this stage')
        s.update(status='blocked', blocker=e, question=e, answer=None)
    else:
        need(reviewer or (claim is not None and same_session(identity(e), identity(claim))),
             f"not a workflow participant: post with --session {s['reviewer']['session_id']} (the reviewer side)"
             + (f" or --session {claim['actor']['session_id']} (the current claimant)" if claim is not None else ''))
        if s['status'] == 'blocked' and kind == 'update' and reviewer:
            need(e.get('reply_to') == s['blocker']['event_id'],
                 f"reply_to must identify the blocker being answered: the open blocker is {s['blocker']['event_id']}"
                 f" (reply_to={e.get('reply_to') or 'none'}); answer it with update --reply-to {s['blocker']['event_id']}")
            s.update(status='working' if s['claim'] else 'requested', blocker=None, answer=e)
