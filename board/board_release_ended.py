#!/usr/bin/env python3
"""board_release_ended.py — the work claims and path declarations of this machine's closed windows, for `board.py release-ended`.

`release-ended` first ended only pickups (two hours at most). A closed window's work claim holds its request for the rest
of its lease (12 hours by default, days for a standing desk) and refuses the next worker; its path declaration makes
`touching --wait` wait as long. Both are the same leftover, so the same job hands them back.

What counts as closed is narrower here than for a pickup, because a wrongly released claim takes work from a window that
still has it. The process of an open desktop window stops too (the app restarts, or the computer does), and its
transcript is then as quiet as a closed one's. So the desktop app's own record decides:

- a window the app lists as archived is closed;
- a window the app lists and has not archived is open, whatever its process does;
- a window the app does not list is closed only when its transcript says it was not a desktop window (a terminal or a
  background session). A desktop window missing from the record is not understood: its lease ends by itself.

`board.py` passes its own functions in, so the tests can use this module without a board. Nothing here posts.
"""
from __future__ import annotations

import glob
import json
import os
import re
from pathlib import Path

BASIS = 'ended'                 # details `release-basis:` of a release or an untouch written for a closed window
TASK = 'board-janitor'          # actor.task of those events: never the closed window's own name
STATES = ('working', 'revision', 'blocked')     # a submitted request waits for its receipt: nothing to hand back
ENTRYPOINT = re.compile(rb'"entrypoint"\s*:\s*"([^"]+)"')


def app_records_dir():
    return os.environ.get('CLAUDE_DESKTOP_SESSIONS_DIR') or os.path.expanduser(
        '~/Library/Application Support/Claude/claude-code-sessions')


def app_archived(native, records=None):
    """'archived' / 'open' (the desktop app lists the window), 'none' (it does not), or 'unreadable'. An id the app
    lists twice counts as open while one of the entries is."""
    base = records or app_records_dir()
    if not os.path.isdir(base):
        return 'none'           # no desktop app on this machine
    paths = glob.glob(os.path.join(glob.escape(base), '*', '*', 'local_*.json'))
    read = 0
    seen = set()
    for p in paths:
        try:
            with open(p, encoding='utf-8') as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        read += 1
        if str(d.get('cliSessionId') or '').startswith(native):
            seen.add('archived' if d.get('isArchived') else 'open')
    if seen:
        return 'open' if 'open' in seen else 'archived'
    return 'none' if read == len(paths) else 'unreadable'


def entrypoint(paths):
    """How the session of these transcript files was started (the last `entrypoint` written), or ''."""
    for p in sorted(paths, key=os.path.getmtime, reverse=True):
        try:
            hits = ENTRYPOINT.findall(Path(p).read_bytes())
        except OSError:
            continue
        if hits:
            return hits[-1].decode('ascii', 'replace')
    return ''


def closed(native, *, state, transcripts, records=None):
    """(True, why) when the window `native` is closed on this machine, else (False, why not). `state` is board.py's
    session_state value; `transcripts(native)` lists its transcript files."""
    if len(native or '') < 8:
        return False, 'この event は窓を名指していない'
    if state != 'ended':
        return False, f'この機械の記録で {state}'
    app = app_archived(native, records)
    if app == 'archived':
        return True, 'アプリの一覧でアーカイブ済み'
    if app == 'open':
        return False, 'アプリに開いたまま在る = process だけが止まっている'
    if app == 'unreadable':
        return False, 'アプリの記録を読み切れない'
    how = entrypoint(transcripts(native))
    if how and how != 'claude-desktop':
        return True, f'終わった端末か背景の session ({how})'
    return False, 'アプリの記録に無い窓で、 端末や背景の session とも確かめられない'


def live_claims(events, me, now, *, reduce_workflow, parse_ts):
    """[(request, claim)] of the ordinary requests whose live claim was posted by a Claude window of machine `me` and
    whose work is still with that claim."""
    by = {}
    for e in events:
        by.setdefault(e.get('request_id'), []).append(e)
    out = []
    for req in events:
        if req.get('kind') != 'request' or req.get('source_policy') != 'ordinary' or req.get('schema_version') != 2:
            continue
        w = reduce_workflow(by.get(req['event_id'], []), now)
        c = w.get('claim')
        if not c or w.get('status') not in STATES or parse_ts(c['lease_until']) <= now:
            continue
        a = c.get('actor') or {}
        if a.get('agent') == 'claude' and a.get('instance') == me:
            out.append((req, c))
    return out


def held_touches(events, me, now, hours, *, parse_ts, none='(none)'):
    """[latest touch note] per (session, thread) of machine `me`'s Claude windows that still declares a path."""
    last = {}
    for e in events:
        a = e.get('actor') or {}
        if (e.get('kind') == 'note' and e.get('touches') and a.get('agent') == 'claude'
                and e.get('source_policy') == 'ordinary'):
            k = (str(a.get('session_id')), str((e.get('project') or {}).get('key')), str(e.get('thread_id')))
            if k not in last or e['created_at'] >= last[k]['created_at']:
                last[k] = e
    return [last[k] for k in sorted(last)
            if last[k]['actor'].get('instance') == me and any(p != none for p in last[k]['touches'])
            and (now - parse_ts(last[k]['created_at'])).total_seconds() < hours * 3600]


def details(native, me):
    return f'release-basis: {BASIS}\nended-window: {native}\nended-instance: {me}'


def actor(held, me):
    """Under the address of the claim or note it ends (the reducer takes a release only from the claimant, and a path
    set belongs to its session), named by TASK."""
    return {'agent': 'claude', 'task': TASK, 'instance': me, 'session_id': held['actor']['session_id']}


def release_event(template, claim, native, me, why):
    return dict(template, kind='release', schema_version=2, request_id=claim['request_id'], reply_to=claim['event_id'],
                lease_until=None, details=details(native, me), actor=actor(claim, me),
                summary=f"引き受けを返す: 担当の窓 {native[:8]} はこの機械で閉じた ({why})。"
                        " 途中までの記録 = この依頼の note と成果物。 続きは新しい窓が引き受ける")


def untouch_event(template, note, native, me, why, none='(none)'):
    held = ', '.join(p for p in note['touches'] if p != none)
    alone = note.get('request_id') in (None, note.get('event_id'))
    return dict(template, kind='note', schema_version=2, request_id=template['event_id'] if alone else note['request_id'],
                touches=[none], lease_until=None, details=details(native, me), actor=actor(note, me),
                summary=f"手放す: 窓 {native[:8]} はこの機械で閉じた ({why}): {held}"[:1000])


def release_problem(event, held, *, native, closed_now, quiet=''):
    """Why a post with `release-basis: ended` (a release of a claim, or an untouch) may not go up, or None. The engine
    asks on every attempt, on the posting machine. `held` = the claim or touch note it ends, as just read; `closed_now`
    = closed() of its window now; `quiet` = why a recent post under that window's name keeps it, or ''."""
    if held is None:
        return '返せない: 終わらせる引き受けか宣言が今は無い (もう動いたか、 切れた)'
    owner = (held.get('actor') or {}).get('instance')
    if owner != (event.get('actor') or {}).get('instance'):
        return f'返せない: {owner} の窓のもの (閉じたかを確かめられるのはその機械だけ)'
    ok, why = closed_now
    if not ok:
        return f"返せない: 窓 {(native or '?')[:8]} は閉じたと確かめられない ({why})"
    return quiet or None
