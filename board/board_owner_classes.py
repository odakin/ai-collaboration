#!/usr/bin/env python3
"""board_owner_classes.py — which questions of an accepted request the reviewer gave to the owner.

The rule = CONTRACT.md#owner-reclassify. The reviewer sorts the questions of a submission on the acceptance
(`review-owner: <ground>: <question>`). A reviewer that left one out adds it afterwards with
`note --request <id> --owner-ruling '<ground>: <question>'`: a closed request cannot be accepted again. Measured: the
owner-asks ledger refused such a question and named a note as the way out, but read no note, so nothing got through.

Only the reviewer that accepted may add one: the requester asks the owner, so a requester that could write the line
itself would pass its own question. `why_not` is asked by board.py before it posts and by the readers again, so an event
that reached the board another way is not counted either. Pure functions over events: the callers give how a window's
native id is read from an actor.
"""
import re

from board_workflow import identity, same_session

OWNER_PREFIX = 'review-owner: '
RECLASSIFY_PREFIX = 'review-reclassified: '    # + the id of the acceptance the note adds to
WINDOW_PREFIX = 'review-window: '              # the same line an acceptance carries


def _lines(event):
    return ((event or {}).get('details') or '').splitlines()


def _order(event):
    return str(event.get('created_at') or ''), str(event.get('event_id') or '')


def window(event, native_of):
    """The native 8 characters of the window that wrote an event: its actor, else its review-window line, else ''."""
    found = [(native_of(event.get('actor') or {}) or '')[:8]]
    found += [x[len(WINDOW_PREFIX):].strip()[:8] for x in _lines(event) if x.startswith(WINDOW_PREFIX)]
    return next((x for x in found if re.fullmatch(r'[0-9a-f]{8}', x)), '')


def last_accept(events, request_id):
    return max((e for e in events if e.get('kind') == 'accept' and e.get('request_id') == request_id), key=_order, default=None)


def asking_side(events, request_id, native_of):
    """The windows that made the request, claimed it or submitted to it, less the one that accepted it (a window may
    accept its own request where the board lets it, and then sorts its questions too)."""
    same = [e for e in events if e.get('request_id') == request_id and e.get('kind') in ('request', 'claim', 'submit')]
    accept = last_accept(events, request_id)
    return {window(e, native_of) for e in same} - {'', window(accept, native_of) if accept else ''}


def why_not(events, request_id, note, native_of):
    """Why `note` may not add an owner question to the latest acceptance of the request, or ''."""
    accept = last_accept(events, request_id)
    if accept is None:
        return 'この依頼にはまだ受け取りが無い (受け取りの票の --owner-ruling に書く)'
    if not same_session(identity(note), identity(accept)):
        return f"受け取った検収係 ({identity(accept)[1]}) だけが足せる"
    mine = window(note, native_of)
    if not mine:
        return "どの窓が書いたかが分からない (--session-name '<窓の id の頭 8 字> (<model>)' を付ける)"
    if mine in asking_side(events, request_id, native_of):
        return 'この窓は、 依頼を出した窓か担当の窓 (役の名を借りても、 自分の問いは分類できない)'
    return ''


def owner_lines(events, request_id, native_of):
    """The '<ground>: <question>' lines the reviewer gave to the owner: the latest acceptance's, then those its reviewer
    added by note. None when the request has no acceptance."""
    accept = last_accept(events, request_id)
    if accept is None:
        return None
    out = [x[len(OWNER_PREFIX):] for x in _lines(accept) if x.startswith(OWNER_PREFIX)]
    for e in sorted((e for e in events if e.get('kind') == 'note' and e.get('request_id') == request_id), key=_order):
        if RECLASSIFY_PREFIX + accept['event_id'] in _lines(e) and not why_not(events, request_id, e, native_of):
            out += [x[len(OWNER_PREFIX):] for x in _lines(e) if x.startswith(OWNER_PREFIX)]
    return list(dict.fromkeys(out))
