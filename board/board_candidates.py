#!/usr/bin/env python3
"""board_candidates.py — the candidate files a request's submission carries: which file of which repository each one stands for (CONTRACT.md#edit-approval).

One reading for every tool that looks at a submission's candidates: the ask ledger (board_asks.py, which writes their names
and values into a question) and claude-config's `scripts/reviewer-approval-precheck.py` (which tells a review desk's
command that writes one from a command that reads it).

A candidate is named flatly: `<repo>__<dir>__<file>`, optionally with a trailing `.txt`. Standard library only, Python 3.9+.
    python3 board_candidates.py --selftest
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

GIT_TIMEOUT = 30


def event_key(e):
    """Sort key for a thread read without the branch's commit order: a request before anything else of its second.
    Measured: a request and the reviewer handover are written within one second, and by id alone the handover came first,
    so the requester was read as the reviewer (CONTRACT.md#tools-reading-events)."""
    return str(e.get('created_at', '')), e.get('kind') != 'request', str(e.get('event_id', ''))


def thread_events(thread_dir, request_id=None):
    """The readable events of one thread directory in reading order (those of one request when named)."""
    out = []
    for f in Path(thread_dir).glob('*.json'):
        try:
            e = json.loads(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(e, dict) and e.get('event_id') and (request_id is None or e.get('request_id') == request_id):
            out.append(e)
    return sorted(out, key=event_key)


def flat_target(name, bases):
    """(repository dir, path in it) a flat candidate name stands for, or None when no base holds such a repository."""
    repo, sep, rest = name.partition('__')
    base = next((Path(b) for b in bases if sep and rest and (Path(b) / repo / '.git').exists()), None)
    if base is None:
        return None
    tails = [rest] + ([rest[:-4]] if rest.endswith('.txt') else [])
    for t in tails:
        if (base / repo / t.replace('__', '/')).is_file():
            return base / repo, t.replace('__', '/')
    try:                                                      # a name with `__` in it (`__init__.py`)
        got = subprocess.run(['git', 'ls-files', '-z'], cwd=base / repo, capture_output=True, timeout=GIT_TIMEOUT).stdout
        for p in got.decode('utf-8', 'replace').split('\0'):
            if p and p.replace('/', '__') in tails:
                return base / repo, p
    except (OSError, subprocess.SubprocessError):
        pass
    return base / repo, tails[-1].replace('__', '/')


def candidates(deliverables, bases):
    """[(repository dir, path in it, candidate file)] among a submission's deliverables that are on this machine. A
    relative deliverable is looked for under each base."""
    out = []
    for d in deliverables or []:
        p = Path(os.path.expanduser(str(d)))
        if not p.is_absolute():
            p = next((Path(b) / p for b in bases if (Path(b) / p).is_file()), p)
        hit = flat_target(p.name, bases) if p.is_file() else None
        if hit:
            out.append((hit[0], hit[1], p))
    return out


def selftest():
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            ok = False
            print('FAIL', msg)
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td).resolve()
        for rel in ('hooks/a.sh', 'pkg/__init__.py', 'notes.txt'):
            (ws / 'work' / rel).parent.mkdir(parents=True, exist_ok=True)
            (ws / 'work' / rel).write_text('x\n', encoding='utf-8')
        subprocess.run(['git', 'init', '-q'], cwd=ws / 'work', check=True)
        subprocess.run(['git', 'add', '-A'], cwd=ws / 'work', check=True)
        t = lambda n: flat_target(n, [ws / 'nowhere', ws])  # noqa: E731
        check(t('work__hooks__a.sh') == (ws / 'work', 'hooks/a.sh'), 'a flat name')
        check(t('work__hooks__a.sh.txt') == (ws / 'work', 'hooks/a.sh'), 'a trailing .txt is dropped')
        check(t('work__notes.txt') == (ws / 'work', 'notes.txt'), 'a real .txt stays')
        check(t('work__pkg____init__.py') == (ws / 'work', 'pkg/__init__.py'), 'a name with __ in it')
        check(t('work__hooks__new.sh') == (ws / 'work', 'hooks/new.sh'), 'a new file')
        check(t('other__a.sh') is None and t('README.md') is None and t('work__') is None, 'not a candidate')
        (ws / 'c').mkdir()
        (ws / 'c' / 'work__hooks__a.sh').write_text('y\n', encoding='utf-8')
        got = candidates([str(ws / 'c' / 'work__hooks__a.sh'), 'c/work__hooks__a.sh', str(ws / 'c' / 'work__gone.sh'), 'plans/x.md'], [ws])
        check([g[1:] for g in got] == [('hooks/a.sh', ws / 'c' / 'work__hooks__a.sh')] * 2, f'deliverables on this machine {got}')
        th = ws / 't'
        th.mkdir()
        for i, (eid, kind) in enumerate((('20000101T000000Z-claude-aaaaaa', 'handover'), ('20000101T000000Z-claude-ffffff', 'request'))):
            (th / f'{i}.json').write_text(json.dumps({'event_id': eid, 'kind': kind, 'created_at': '2000-01-01T00:00:00Z',
                                                      'request_id': 'r'}), encoding='utf-8')
        (th / 'broken.json').write_text('{', encoding='utf-8')
        check([e['kind'] for e in thread_events(th)] == ['request', 'handover'], 'a request comes first within its second')
        check(thread_events(th, 'other') == [], 'one request only')
    print('selftest:', 'OK' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(selftest() if sys.argv[1:] == ['--selftest'] else (print(__doc__) or 2))
