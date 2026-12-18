"""Other open requests that change the same file as a request or submit being posted (a notice; nothing is stopped).

Policy: claude-config conventions/multi-session-coordination.md#parallel-full-text-candidates (item 3): when two
requests leave candidates for one file, whoever posts the second names one integrator in both, and the later worker
hands its diff to that integrator instead of waiting for the first to land. The poster can do that only if the board
tells it that the other request exists. Measured: three requests changed the same board tool on one day, and the order
of applying and the rebuilding of the candidates on each other were found and decided by people after the fact.

The files of a request:
  - the paths that sessions declared with touch notes in its thread and still hold (board.py touch_state),
  - the deliverables of its submissions; a candidate kept as `<repo>__<dir>__<name>` + `.txt` / `.patch` stands for
    `<repo>/<dir>/<name>` (the form protected-file candidates are kept in),
  - for the request being posted only: the paths its summary and acceptance name that exist below the workspace.
    Other requests are matched by what was declared or delivered, not by what their text mentions (a request names
    the rules it follows and the files it reads; measured on the board's history, see the selftest notes).
Open = the request's workflow status is neither accepted nor abandoned.

board.py passes its own helpers in (touch_state, norm_touch, touch_overlaps), so paths are compared in one form
(`<repo>/<path>` below the workspace, `h:<hash>` for a git-crypt file) and this module stays free of board.py.
"""
from __future__ import annotations

import os
import re
import subprocess

from board_workflow import LABELS, reduce_workflow

CLOSED = {'accepted', 'abandoned'}
CANDIDATE_SUFFIXES = ('.patch.txt', '.txt', '.patch')
EXT = r'(?:md|py|sh|json|ya?ml|txt|tex|js|mjs|ts|toml|bib|csv|rules|html|css)'
# a path in free text: `dir/file.ext`, `/abs/dir/file.ext`, `~/dir/file.ext` (ASCII only: Japanese text runs on
# without a space, so a Unicode \w would glue it to the extension)
TEXT_PATH = re.compile(r'(?<![\w@./~-])((?:~/|/)?[\w.\-]+(?:/[\w.\-]+)*/[\w.\-]+\.' + EXT + r')(?![\w/.-])', re.A)
# `repo dir/file.ext` = a repository name, a space, then a path in it (how requests and deliverables often name files)
REPO_SPACE_PATH = re.compile(r'(?<![\w./~-])([\w.\-]+) +((?:[\w.\-]+/)+[\w.\-]+\.' + EXT + r')(?![\w/.-])', re.A)
COMMIT_REF = re.compile(r'[\w.\-]+(?:@| +)[0-9a-f]{7,40}', re.A)
MAX_REQUESTS = 4


def repos_in(ws) -> set:
    try:
        return {n for n in os.listdir(ws) if os.path.isdir(os.path.join(ws, n))}
    except OSError:
        return set()


def candidate_target(path: str, repos: set, ws=None):
    """`<repo>__<dir>__<name>` (as is, or with `.txt` / `.patch` / `.patch.txt` added) -> `<repo>/<dir>/<name>`;
    None for any other name. With a suffix added, the name without it is the target when it still has an extension
    (`x.md.txt` -> `x.md`); with the workspace `ws`, a reading whose file exists is preferred (`notes.txt` stays)."""
    base = os.path.basename(path.rstrip('/'))
    parts = base.split('__')
    if len(parts) < 2 or parts[0] not in repos or not all(parts):
        return None
    reads = ['/'.join(parts)[:-len(suf)] for suf in CANDIDATE_SUFFIXES
             if base.endswith(suf) and '.' in parts[-1][:-len(suf)]]
    reads.append('/'.join(parts))
    if ws is not None:
        for r in reads:
            if os.path.isfile(os.path.join(ws, r)):
                return r
    return reads[0]


def commit_files(ref: str, ws, repos: set, _cache={}) -> list:
    """`<repo>@<sha>` (or `<repo> <sha>`) -> the files that commit changed, as absolute paths; [] when unknown here."""
    m = COMMIT_REF.fullmatch(ref.split(' (', 1)[0].strip())
    if not m:
        return []
    repo, sha = re.split(r'@| +', m.group(0), maxsplit=1)
    if repo not in repos:
        return []
    key = (str(ws), repo, sha)
    if key not in _cache:
        try:
            r = subprocess.run(['git', '-C', os.path.join(ws, repo), 'show', '--name-only', '--format=', '--no-renames',
                                sha, '--'], capture_output=True, text=True, timeout=20)
            _cache[key] = [os.path.join(ws, repo, n) for n in r.stdout.splitlines() if n.strip()] if r.returncode == 0 else []
        except (OSError, subprocess.SubprocessError):
            _cache[key] = []
    return _cache[key]


def _below_ws(rel: str, project: str, ws, repos: set, must_exist: bool):
    """A workspace-relative or absolute path -> an absolute path string below the workspace, or None."""
    if rel.startswith(('/', '~')):
        p = os.path.expanduser(rel)
        return p if (not must_exist or os.path.isfile(p)) else None
    first = rel.split('/', 1)[0]
    tries = ([os.path.join(ws, rel)] if first in repos else []) + (
        [os.path.join(ws, project, rel)] if project in repos else [])
    for p in tries:
        if not must_exist or os.path.isfile(p):
            return p
    return None


def deliverable_paths(d, project: str, ws, repos: set) -> list:
    """[(absolute path, where)] a deliverable or a submission's reference stands for: a candidate name -> its target
    ('候補'), a commit reference -> the files the commit changed ('commit'), a path -> itself ('提出')."""
    d = str(d).split(' (', 1)[0].strip()
    if not d or re.match(r'[a-z]+://', d):
        return []
    if COMMIT_REF.fullmatch(d):
        return [(p, 'commit') for p in commit_files(d, ws, repos)]
    m = re.fullmatch(r'([\w.\-]+) +(\S+)', d, re.A)
    if m and m.group(1) in repos:
        d = m.group(1) + '/' + m.group(2)
    elif ' ' in d:
        return []
    target = candidate_target(d, repos, ws)
    if target:
        return [(os.path.join(ws, target), '候補')]
    # an existing file or directory only: a deliverable field also carries event ids and notes (measured: two
    # requests that listed the same board event id came out as changing the same file)
    p = _below_ws(d, project, ws, repos, must_exist=False)
    return [(p, '提出')] if p and os.path.exists(p) else []


def text_paths(e, ws, repos: set) -> list:
    """The existing files the request's summary and acceptance name (its references = the spec it reads are left out).

    A path followed by `#anchor` cites a section and is left out: a request cites the rules it works under that way
    (measured on the board's history: standing desk requests matched through `…/conductor-and-workers.md#build-desk`),
    while the file it changes is named bare (`…/multi-session-coordination.md の 1 節`)."""
    project = (e.get('project') or {}).get('key') or ''
    text = ' '.join(str(x) for x in (e.get('summary'), e.get('acceptance')) if x)
    out = []
    for m in REPO_SPACE_PATH.finditer(text):
        repo, rel = m.group(1), m.group(2)
        if repo in repos and not text.startswith('#', m.end()):
            p = os.path.join(ws, repo, rel)
            if os.path.isfile(p):
                out.append(p)
    for m in TEXT_PATH.finditer(text):
        if text.startswith('#', m.end()):
            continue
        p = _below_ws(m.group(1), project, ws, repos, must_exist=True)
        if p:
            out.append(p)
    return out


def _tokens(paths, norm) -> set:
    """Normalized tokens (norm = board.py norm_touch); a path norm refuses (outside the workspace, no-post) is dropped.
    A bare repository (no `/`) is dropped too: it would overlap every file in that repository."""
    out = set()
    for p in paths:
        try:
            t = norm(p)
        except (ValueError, OSError):
            continue
        if t.startswith('h:') or '/' in t:
            out.add(t)
    return out


def _who(addr) -> str:
    if not addr:
        return '—'
    sid = addr.get('session_id') or ''
    return sid if sid.startswith('role-') else f"{addr.get('agent')}/{sid[:8]}"


def _held(thread_events, now, hours, touch_state) -> set:
    notes = [e for e in thread_events if e.get('kind') == 'note' and e.get('touches')]
    if not notes:
        return set()
    return {p for s in touch_state(notes, now, hours).values() for p in s['paths']}


def thread_files(thread_events, *, ws, repos, now, hours, touch_state, norm) -> dict:
    """{token: where} for one thread: touch declarations still held ('宣言'), and the deliverables and commit references
    of its submissions ('提出' / '候補' / 'commit')."""
    out = {}
    for t in _tokens(_held(thread_events, now, hours, touch_state), lambda x: x):
        out.setdefault(t, '宣言')
    for e in thread_events:
        if e.get('kind') != 'submit':
            continue
        project = (e.get('project') or {}).get('key') or ''
        for d in [*(e.get('deliverables') or []), *(e.get('references') or [])]:
            for p, where in deliverable_paths(d, project, ws, repos):
                for t in _tokens([p], norm):
                    out.setdefault(t, where)
    return out


def own_files(events, ev, *, ws, repos, now, hours, touch_state, norm) -> set:
    """The files of the event being posted: a request = the paths its text names; a submit = its deliverables and the
    paths held in its thread."""
    if ev.get('kind') == 'request':
        refs = _tokens([p for r in ev.get('references') or []
                        for p, _ in deliverable_paths(r, (ev.get('project') or {}).get('key') or '', ws, repos)], norm)
        return _tokens(text_paths(ev, ws, repos), norm) - refs
    key = ((ev.get('project') or {}).get('key'), ev.get('thread_id'))
    mine = [e for e in events if ((e.get('project') or {}).get('key'), e.get('thread_id')) == key]
    if ev not in mine:
        mine.append(ev)
    return set(thread_files(mine, ws=ws, repos=repos, now=now, hours=hours, touch_state=touch_state, norm=norm))


def overlapping_requests(events, ev, *, ws, now, touch_state, norm, overlaps, hours=12) -> list:
    """[(request event, workflow state, [(own token, other token, where), ...]), ...] for the other open requests."""
    if ev.get('kind') not in ('request', 'submit') or ev.get('source_policy', 'ordinary') != 'ordinary':
        return []
    repos = repos_in(ws)
    mine = own_files(events, ev, ws=ws, repos=repos, now=now, hours=hours, touch_state=touch_state, norm=norm)
    if not mine:
        return []
    own_key = ((ev.get('project') or {}).get('key'), ev.get('thread_id'))
    threads = {}
    for e in events:
        k = ((e.get('project') or {}).get('key'), e.get('thread_id'))
        if k != own_key:
            threads.setdefault(k, []).append(e)
    out = []
    for k, evs in threads.items():
        if not any(e.get('kind') in ('submit', 'note') for e in evs):
            continue
        req = next((e for e in evs if e.get('kind') == 'request'), None)
        if req is None or req.get('source_policy', 'ordinary') != 'ordinary':
            continue
        # the status first: it is read from the events alone, while the files call git (most threads are closed)
        w = reduce_workflow(sorted(evs, key=lambda e: e.get('created_at') or ''), now)
        if (w or {}).get('status') in CLOSED:
            continue
        theirs = thread_files(evs, ws=ws, repos=repos, now=now, hours=hours, touch_state=touch_state, norm=norm)
        hits = [(a, b, where) for a in sorted(mine) for b, where in sorted(theirs.items()) if overlaps(a, b)]
        if hits:
            out.append((req, w, hits))
    return sorted(out, key=lambda x: x[0].get('created_at') or '')


def notice_lines(events, ev, *, ws, now, touch_state, norm, overlaps, hours=12, max_requests=MAX_REQUESTS) -> list:
    """The notice for board.py to print after a request or submit (empty when no other open request overlaps)."""
    found = overlapping_requests(events, ev, ws=ws, now=now, touch_state=touch_state, norm=norm,
                                 overlaps=overlaps, hours=hours)
    if not found:
        return []
    lines = ['ℹ️ 同じ file を変える別の開いた依頼がある (知らせだけ。 止めない)。 当てていない候補が重なるなら、 まとめて当てる'
             '担当を 1 人決めて両方の依頼に書く (claude-config conventions/multi-session-coordination.md'
             '#parallel-full-text-candidates の 3):']
    for req, w, hits in found[:max_requests]:
        files = sorted({b for _, b, _ in hits})
        where = '・'.join(sorted({x for _, _, x in hits}))
        claim = (w or {}).get('claim')
        who = _who(claim.get('actor')) if claim else _who((w or {}).get('waiting_on'))
        shown = ', '.join(files[:2]) + (f' ほか {len(files) - 2}' if len(files) > 2 else '')
        st = (w or {}).get('status')
        lines.append(f"  - {(req.get('project') or {}).get('key')}/{req.get('thread_id')} = request {req['event_id']}"
                     f" ({LABELS.get(st, st)}、 担当 {who}): {shown} ({where})")
    if len(found) > max_requests:
        lines.append(f'  ほか {len(found) - max_requests} 件')
    return lines
