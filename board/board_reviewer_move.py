#!/usr/bin/env python3
"""board_reviewer_move.py — whether the window that made a request may move its reviewer role to another of its own reviewer desks.

The rule = CONTRACT.md#requester-handover. A requesting window whose reviewer is a separate desk may, before that review
has begun, hand the review to another reviewer desk it raised itself; nothing else that a requester could not do before
becomes possible. `problem` gives the reason a move is refused, '' when it may go; board.py asks it when the command is
built and again on the board as just read before every push, so a review that begins in between still stops the move.
Pure functions over events: the callers give the reducer and how a window's native id is read from an actor.
"""
import re

from board_workflow import (REQUESTER_HANDOVER_PREFIX, identity, is_role, only_arrived, requester_handover_native, same_session,
                            timestamp)

STANDING_LINE = 'standing-request: yes'            # the same line board.py writes (request --standing)
REVIEW_DESK_LINE = 'standing-review-desk: yes'     # request --standing --review-desk: the standing request of a reviewer desk
SEPARATE_REVIEWER_LINE = 'review-separate: yes'    # the same line board.py writes (AGENT_BOARD_REVIEWER_SEPARATE)
MIN_REASON = 12


def lines(event):
    return ((event or {}).get('details') or '').splitlines()


def began(events, request_id, native_of):
    """The first event by which the review of `request_id` had begun, or None.

    Begun = any post under a reviewer's role id (a return above all), or by a window that is neither the requester's nor
    the worker's (a note, an answer, a pickup); a handover without the requester's mark (a reviewer that passes the
    review on has written what it saw into it, and the owner's own handover is not the requester's to undo). Not begun =
    the requester's and the worker's own posts, the requester's marked moves and the handover `request` posts with
    itself, and what only_arrived() names. A post this cannot place counts as begun: an unmarked pickup looks the same
    whether its window has read the submission or not, and a move that wrongly waits costs one message to the reviewer."""
    same = [e for e in events if e.get('request_id') == request_id]
    req = next((e for e in same if e.get('kind') == 'request'), None)
    if req is None:
        return None
    asker, workers, reviewers, waits = (native_of(req['actor']) or '')[:8], [req.get('assignee')], [], False
    their_windows = set()
    for e in same:
        kind, who, window = e.get('kind'), identity(e), (native_of(e.get('actor')) or '')[:8]
        if kind == 'handover':
            (workers if e.get('handover_role') == 'assignee' else reviewers).append(e.get('target'))
            if requester_handover_native(e) or same_session(who, identity(req)):
                continue
            return e
        ours = same_session(who, identity(req)) or (asker and window == asker)
        theirs = any(same_session(who, w) for w in workers) or (window and window in their_windows)
        if kind == 'claim' and theirs and window:
            their_windows.add(window)
        as_reviewer = any(same_session(who, r) for r in reviewers)   # whichever window wrote it: every reader counts it too
        if (as_reviewer or not (ours or theirs)) and not only_arrived(e, waits):
            return e
        waits = waits or kind in ('submit', 'blocker')   # what the reviewer answers with ends the search above
    return None


def worker_windows(events, request_id, worker, native_of, now):
    """The windows (native 8 characters) that do, or did, the work of `request_id`: each that claimed or submitted it,
    the addressee itself when it is one window's ID, and each that holds the addressee's role by a live claim on any
    request (a scribe that has not claimed this one yet). None in the set = a role post that does not name its window."""
    out = {(native_of(worker) or '')[:8]}
    for e in events:
        if e.get('kind') == 'claim' and same_session(identity(e), worker) and timestamp(e['lease_until']) > now:
            out.add((native_of(e.get('actor')) or '')[:8])
        if e.get('request_id') == request_id and e.get('kind') in ('claim', 'submit'):
            out.add((native_of(e.get('actor')) or '')[:8] or (None if is_role(e['actor'].get('session_id')) else ''))
    return out - {''}


def desk_problem(events, target, asker, native_of, reduce, now, workers=()):
    """Why the role `target` is not an open reviewer desk of the window `asker` (native 8 characters), held by a window
    other than the asker and `workers` (worker_windows), or ''."""
    why = 'この窓が立てた検収所の役でない (検収所の常駐の依頼が見つからない)'
    for req in events:
        if (req.get('kind') != 'request' or not {STANDING_LINE, REVIEW_DESK_LINE} <= set(lines(req))
                or not same_session(req.get('assignee'), target) or (native_of(req['actor']) or '')[:8] != asker):
            continue
        state = reduce([e for e in events if e.get('request_id') == req['event_id']], now)
        claim = state.get('claim')
        if state.get('status') in ('accepted', 'abandoned'):
            continue
        if claim is None or timestamp(claim['lease_until']) <= now:
            why = 'その検収所の窓が、 まだ常駐の依頼を引き受けていない (か、 引き受けの期限が切れている)'
            continue
        window = (native_of(claim['actor']) or '')[:8]
        if not re.fullmatch(r'[0-9a-f]{8}', window) or window == asker:
            why = 'その役を引き受けている窓が、 依頼を出した窓と別だと確かめられない'
            continue
        if window in workers or None in workers:
            why = 'その役を引き受けている窓が、 この依頼の担当の窓と別だと確かめられない (自分の仕事は受け取れない)'
            continue
        return ''
    return why


def problem(events, request_id, target, asker, native_of, reduce, now):
    """Why the window `asker` may not move the reviewer role of its request to `target`, or ''."""
    same = [e for e in events if e.get('request_id') == request_id]
    req = next((e for e in same if e.get('kind') == 'request'), None)
    if req is None:
        return '依頼が見つからない'
    if not re.fullmatch(r'[0-9a-f]{8}', asker or '') or (native_of(req['actor']) or '')[:8] != asker:
        return 'この依頼を出した窓でない'
    if SEPARATE_REVIEWER_LINE not in lines(req):
        return '依頼を出した窓が受け取らない印 (review-separate) の無い依頼は、 この道では移さない'
    state = reduce(same, now)
    if state.get('status') in ('accepted', 'abandoned', 'invalid'):
        return 'もう閉じた依頼'
    if not is_role((state.get('reviewer') or {}).get('session_id')):
        return '今の検収役が 1 つの窓の id の依頼は、 その窓が渡す'
    if not is_role((target or {}).get('session_id')) or same_session(target, identity(req)):
        return '移す先は、 この窓が立てた検収所の役だけ (自分には移せない)'
    if same_session(target, state.get('assigned_to')):
        return 'その依頼の担当の役には移せない'
    if same_session(target, state['reviewer']):
        return 'もうその役が検収役'
    first = began(events, request_id, native_of)
    if first is not None:
        who = (first.get('actor') or {}).get('session_id') or ''
        return (f"検収が始まっている ({first['kind']} {first['event_id']}、 {who}) = 今の検収役"
                f" {state['reviewer']['session_id']} の窓に、 見た所を書き残して渡してもらう")
    return desk_problem(events, target, asker, native_of, reduce, now,
                        worker_windows(events, request_id, state.get('assigned_to'), native_of, now))


def recheck(events, event, native_of, reduce, now):
    """The same question for an event about to go up (`events` = the board as just read, without it), or '' for one
    that carries no requester's mark."""
    asker = requester_handover_native(event)
    if not asker:
        return ''
    if (native_of(event.get('actor')) or '')[:8] != asker:
        return f'{REQUESTER_HANDOVER_PREFIX.strip()} の窓と、 書いた窓が違う'
    return problem(events, event.get('request_id'), event.get('target'), asker, native_of, reduce, now)
