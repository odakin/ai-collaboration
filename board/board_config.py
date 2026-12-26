"""board_config.py — one board's settings (board.json), which board a command means, the boards in a workspace, and the reader gate.

A board is a directory holding `board.json` and `events/`. It is either a whole repository (a companion repo,
or an owner-only board) or a subdirectory of a shared project repository (`<project>/board/`). Its readers are
exactly the members of that repository: Git's read boundary is the repository, so one board serves one audience.

board.json (format 1):

    {"board_format": 1, "audience": "owner" | "collaborators", "encryption": "git-crypt" | "none",
     "branch": "main", "sources": ["<project key>", ...], "readable": ["<checkout>", ...], "name": "...",
     "labels": {"codex": "..."}, "description": "...",
     "launch_effort_floor": {"effort": "low" | "medium" | "high" | "xhigh" | "max", "rule": "<where the rule is written>"},
     "launch_model_allow": {"tiers": ["opus", ...], "rule": "<where the rule is written>"},
     "launch_model_by_project": {"projects": {"<project>": {"tiers": ["opus", ...], "codex": ["sol", ...]}},
                                 "rule": "<where the rule is written>"},
     "launch_visible": {"card_agents": ["codex"], "rule": "<where the rule is written>"},
     "policy_stage_check": {"rule": "<where the rule is written>", "confirmed_words": ["<word>", ...]},
     "accept_review_form": {"rule": "<where the rule is written>"}}

- `audience: owner` — only the owner reads it; any source may post (still subject to source classification).
- `audience: collaborators` — the collaborators of the listed `sources` read it. Only those projects may post,
  only `ordinary` posts, and no path, link or summary may name a checkout outside them (`check_post`).
  `readable` lists further checkouts its readers can see anyway (public repositories): naming them passes,
  posting from them or touching their files does not.
- `encryption: git-crypt` — every event blob must be ciphertext before push; `none` — the repository's private
  visibility is the only boundary.
- `launch_effort_floor` (optional) — the lowest effort a Claude role's worker is started on from this board:
  `request` and `launch --request` refuse a lower one in one line naming `rule`, unless `--effort-quote` carries the
  owner's own words naming that effort. A Codex role's request is not refused; when it names no effort, its worker
  starts at the floor or at the machine's own Codex default, whichever is higher. Absent = no floor (the engine's default).
- `launch_model_allow` (optional) — the model tiers (`fable` / `opus` / `sonnet` / `haiku`) a Claude role's worker is
  started on from this board: `request` and `launch --request` refuse another tier in one line naming `rule`, unless
  `--model-quote` carries the owner's own words naming that model. Absent = every tier (the engine's default).
- `launch_model_by_project` (optional) — narrows the tiers for one project's requests: a Claude role's worker for a
  listed project starts only on a tier in that project's `tiers` (and in `launch_model_allow`'s when it is set), a Codex
  role's worker only on a family in its `codex` (`sol` / `astra`); the same refusal and `--model-quote` as above. A
  project not listed keeps the board-wide rule (CONTRACT.md#launch-model-by-project). Absent = no project narrows.
- `launch_visible` (optional, owner boards) — a Claude role's worker is started where the owner sees it: `--surface
  background` (listed nowhere in the owner's app) is refused in one line naming `rule`, unless `--background-quote`
  carries the owner's own words, and a request by one of `card_agents` (an agent that cannot open a Claude window, e.g.
  `codex`) starts nothing and is opened by a card the owner presses (CONTRACT.md#background-owner-words,
  CONTRACT.md#card-surface). It may stand in board.options.json. Absent = neither (the engine's default).
- `policy_stage_check` (optional) — `request` prints one notice line (never a refusal) for a request without a policy
  stage mark (`--stage`), an implementation quoting no confirmed policy, and a reply-drafting request with neither a
  policy stage nor a confirmed policy; `confirmed_words` adds the board's own words that say a policy was confirmed.
  Absent = no notice (the engine's default).
- `case_names` (optional) — `{"<project>": "<the words its windows show>"}`: the case in a standing window's name
  (`window_name.py`); a project that is not listed shows its own key.
- `case_joints` (optional) — `{"<project>": "<what stands between the case and the desk>"}`: の for a project that is not
  listed; `""` joins the two directly, `" の"` puts a space after a name in Latin letters. A table of its own beside
  `case_names`, because an engine that does not know it skips it and still makes a name (another shape inside
  `case_names` would stop every board command there).
- `codex_sections` (optional, owner boards) — `{"hosts": ["<machine>", ...], "folded": {"name": "<section>", "projects":
  ["<project>", ...]}, "rule": "<where the rule is written>"}`: on those machines a Codex worker's window puts itself in
  a section of the app's sidebar: the desks of a case (named by `case_names`) and that case's workers in one, the workers
  of the `folded` projects in the one the owner keeps folded (CONTRACT.md#codex-sections). Absent = no sections.
- `codex_app_project` (optional, owner boards) — `{"name": "<the app's local project>", "hosts": ["<machine>", ...],
  "rule": "<where the rule is written>"}`: a Codex worker started on one of `hosts` (absent = every machine) opens under
  that project in the Codex app: its window starts in the project's registered folder and writes only its work directory
  and the named ones (CONTRACT.md#codex-app-project). Absent = the window starts in its work directory and the app may
  list it outside every project.
- `upper_tier_note` (optional, board.options.json) — `{"text": "<the owner's own words>", "rule": "<where the rule is
  written>"}`: added as it stands to the starting text of every window on the upper model tier, after the engine's own
  line on what such a window does itself (CONTRACT.md#upper-tier-note). Absent = the engine's line alone.
- `reviewer_takeover` (optional) — `{"roles": ["role-…", ...], "rule": "<where the rule is written>"}`: the successor
  role ids that may take the reviewer role of a request whose reviewer is one native window gone quiet
  (CONTRACT.md#reviewer-takeover). Absent = no takeover from this board (the engine's default); the owner's `human`
  handover stays the way.
- `accept_review_form` (optional) — an ordinary `accept` needs the review form (CONTRACT.md#accept-review-form): at
  least one check the reviewer ran or compared (`--checked`), the conclusion picked again from the submission's own
  facts (`--verdict '<facts> → <option>'` or `'none: <why>'`), the submission's questions to the requester sorted
  (`--decided` / `--owner-ruling <ground>: …` / `--no-questions`); the engine adds the posts elsewhere that build on
  the request, and the reviewing window's count and compactions. A missing part is refused in one message naming
  `rule`. Absent = an accept needs one `--reference` only (the engine's default).

Adding a field: `validate` refuses a field of board.json it does not know, and every command reads board.json from the
remote, so a board.json that names a field newer than a machine's engine stops every board command on that machine
until its engine is pulled (measured). A new optional setting therefore goes into `board.options.json` beside it: an
object of the same fields, read by `load` on top of board.json. A name this engine does not know is skipped there, so
a machine with an older engine keeps working and only lacks the setting. `board_config.py options ROOT` lists the
skipped names (a misspelled one looks the same as a newer one, so run it after editing the file). Of the names this
engine knows, only those in SKIPPABLE may stand there: how things are shown and where windows open. The board's readers
and every check belong in board.json, where an engine that lacks one stops instead of letting a post through; so when
a new field is a check, leave it out of SKIPPABLE.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

ENGINE = Path(__file__).resolve().parent


def utf8_stdio():
    """Write stdout and stderr as UTF-8 (`errors='replace'`). Call it first in every entry point.

    Python on a Japanese-locale Windows writes a pipe in the locale's code page (cp932) unless UTF-8 mode is on, and the
    board's lines carry dashes and emoji cp932 cannot encode: the script dies with UnicodeEncodeError and a session-start
    hook that drops stderr shows nothing at all (measured by imitating cp932 with PYTHONIOENCODING). Fixing it here
    needs nothing from the reader's machine (no PYTHONUTF8 in their settings)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError, OSError):
            pass


def utf8_env(env=None) -> dict:
    """The environment for a child Python whose output this process reads: UTF-8 mode on, so the child does not die on
    the reader's code page before utf8_stdio runs (a child of an older engine never calls it)."""
    out = dict(os.environ if env is None else env)
    out.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    return out
CONFIG = 'board.json'
OPTIONS = 'board.options.json'
GITCRYPT_MAGIC = b'\x00GITCRYPT'
AUDIENCES = {'owner', 'collaborators'}
ENCRYPTIONS = {'git-crypt', 'none'}
FIELDS = {'board_format', 'name', 'case_names', 'case_joints', 'codex_sections', 'audience', 'encryption', 'branch', 'sources', 'readable', 'labels', 'description', 'launch_effort_floor', 'launch_model_allow', 'launch_model_by_project', 'policy_stage_check', 'accept_review_form', 'request_desk', 'delegation_roles', 'ask_prior_search', 'title_fallback', 'owner_names', 'codex_model_policy', 'review_routes', 'review_claim_receipts', 'decision_requests', 'receipt_profiles', 'reviewer_takeover', 'codex_app_project', 'launch_visible', 'upper_tier_note'}
SKIPPABLE = {'name', 'case_names', 'case_joints', 'labels', 'description', 'title_fallback', 'codex_app_project', 'codex_sections', 'launch_visible', 'upper_tier_note'}   # what board.options.json may set
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')   # a worker's reasoning effort, lowest first
KEY_RE = re.compile(r'[a-z0-9][a-z0-9-]{1,63}')


def git(root, *args, timeout=30):
    p = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, timeout=timeout)
    return p.stdout.strip() if p.returncode == 0 else ''


def toplevel(root) -> Path | None:
    t = git(root, 'rev-parse', '--show-toplevel')
    return Path(t) if t else None


def subdir(root) -> str:
    """The board's path inside its repository ('' when the board is the whole repository)."""
    return git(root, 'rev-parse', '--show-prefix').rstrip('/')


def workspace(root=None) -> Path:
    """The directory that holds the checkouts (project keys are their basenames).

    AGENT_BOARD_WORKSPACE (or the older AGENT_BOARD_PATH_BASE) wins; otherwise the parent of the board's
    repository, otherwise the parent of this engine's checkout (clone the engine next to your projects).
    """
    env = os.environ.get('AGENT_BOARD_WORKSPACE') or os.environ.get('AGENT_BOARD_PATH_BASE')
    if env:
        return Path(os.path.expanduser(env))
    if root is not None:
        top = toplevel(root)
        if top:
            return top.parent
    return ENGINE.parent.parent


def is_locked(root) -> bool:
    """board.json is ciphertext (or, with no board.json yet, the first event file is)."""
    root = Path(root)
    p = root / CONFIG
    if p.is_file():
        return p.read_bytes().startswith(GITCRYPT_MAGIC)
    first = next((root / 'events').rglob('*.json'), None) if (root / 'events').is_dir() else None
    return bool(first) and first.read_bytes().startswith(GITCRYPT_MAGIC)


def validate(cfg: dict) -> dict:
    if not isinstance(cfg, dict):
        raise ValueError(f'{CONFIG}: top level must be an object')
    problems = []
    unknown = set(cfg) - FIELDS
    if unknown: problems.append(f'unknown field(s) {sorted(unknown)}')
    if cfg.get('board_format') != 1: problems.append('board_format must be 1')
    if cfg.get('audience') not in AUDIENCES: problems.append(f'audience must be one of {sorted(AUDIENCES)}')
    if cfg.get('encryption') not in ENCRYPTIONS: problems.append(f'encryption must be one of {sorted(ENCRYPTIONS)}')
    sources = cfg.get('sources')
    if cfg.get('audience') == 'collaborators':
        if not isinstance(sources, list) or not sources or not all(isinstance(s, str) and KEY_RE.fullmatch(s) for s in sources):
            problems.append('a collaborators board lists its project keys in sources (non-empty)')
    elif sources is not None:
        problems.append('an owner board takes any source; omit sources')
    readable = cfg.get('readable', [])
    if not isinstance(readable, list) or not all(isinstance(s, str) and s and '/' not in s for s in readable):
        problems.append('readable is a list of checkout names')
    elif readable and cfg.get('audience') != 'collaborators':
        problems.append('readable is for collaborators boards')
    if not isinstance(cfg.get('branch', 'main'), str): problems.append('branch must be a string')
    if not isinstance(cfg.get('labels', {}), dict): problems.append('labels must be an object')
    if 'codex_model_policy' in cfg and (type(cfg['codex_model_policy']) is not bool or cfg.get('audience') != 'owner'):
        problems.append('codex_model_policy is a boolean for owner boards')
    if 'receipt_profiles' in cfg:
        if cfg.get('audience') != 'owner':
            raise ValueError('receipt profiles are available only on an owner board')
        from board_receipts import validate_profiles
        validate_profiles(cfg['receipt_profiles'])
    if 'decision_requests' in cfg and (type(cfg['decision_requests']) is not bool or cfg.get('audience') != 'owner'):
        problems.append('decision_requests is a boolean for owner boards')
    if 'review_claim_receipts' in cfg:
        pins = cfg['review_claim_receipts']
        event_id = re.compile(r'[0-9]{8}T[0-9]{6}Z-claude-[0-9a-z]+')
        if ('review_routes' not in cfg or not isinstance(pins, dict)
                or not all(isinstance(value, str) and event_id.fullmatch(value) for pair in pins.items() for value in pair)
                or len(set(pins.values())) != len(pins)):
            raise ValueError('review_claim_receipts maps exact legacy claims to distinct confirmed receipts')
    if 'review_routes' in cfg:
        from board_review_routes import validate as validate_routes
        if cfg.get('audience') != 'owner':
            raise ValueError('review_routes is available only on an owner board')
        validate_routes(cfg['review_routes'])
    names = cfg.get('case_names', {})
    if not isinstance(names, dict) or not all(KEY_RE.fullmatch(k) and isinstance(v, str) and v.strip() == v and 0 < len(v) <= 30 for k, v in names.items()):
        problems.append('case_names is {"<project>": "<the words its windows show, at most 30 characters>"}')
    joints = cfg.get('case_joints', {})
    if not isinstance(joints, dict) or not all(KEY_RE.fullmatch(k) and isinstance(v, str) and len(v) <= 4 and not re.search(r'[\[\]\r\n\t]', v) for k, v in joints.items()):
        problems.append('case_joints is {"<project>": "<what stands between the case and the desk, at most 4 characters, may be empty>"}')
    cap = cfg.get('codex_app_project')
    if cap is not None:
        if not (isinstance(cap, dict) and set(cap) <= {'name', 'hosts', 'rule'}
                and isinstance(cap.get('name'), str) and cap['name'].strip() == cap['name'] != ''
                and isinstance(cap.get('hosts', []), list)
                and all(isinstance(h, str) and h.strip() for h in cap.get('hosts', []))
                and isinstance(cap.get('rule', ''), str)):
            problems.append('codex_app_project is {"name": "<the app\'s local project>", "hosts": ["<machine>", ...], "rule": "<where the rule is written>"}')
        elif cfg.get('audience') != 'owner':
            problems.append("codex_app_project is for owner boards (it names a project in the owner's own app)")
    sec = cfg.get('codex_sections')
    if sec is not None:
        words = lambda v: isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)
        fold = sec.get('folded', {}) if isinstance(sec, dict) else None
        if not (isinstance(sec, dict) and set(sec) <= {'hosts', 'folded', 'rule'} and words(sec.get('hosts', [])) and isinstance(sec.get('rule', ''), str)
                and isinstance(fold, dict) and (not fold or set(fold) == {'name', 'projects'} and isinstance(fold['name'], str)
                                                and 0 < len(fold['name'].strip()) <= 30 and words(fold['projects']))):
            problems.append('codex_sections is {"hosts": ["<machine>", ...], "folded": {"name": "<section>", "projects": ["<project>", ...]}, "rule": "<where the rule is written>"}')
        elif cfg.get('audience') != 'owner':
            problems.append("codex_sections is for owner boards (it names sections in the owner's own app)")
    floor = cfg.get('launch_effort_floor')
    if floor is not None and not (isinstance(floor, dict) and set(floor) <= {'effort', 'rule'} and floor.get('effort') in EFFORTS
                                  and isinstance(floor.get('rule', ''), str)):
        problems.append(f'launch_effort_floor is {{"effort": one of {list(EFFORTS)}, "rule": "<where the rule is written>"}}')
    allow = cfg.get('launch_model_allow')
    if allow is not None and not (isinstance(allow, dict) and set(allow) <= {'tiers', 'rule'} and isinstance(allow.get('tiers'), list)
                                  and allow['tiers'] and all(isinstance(t, str) and t.strip() for t in allow['tiers'])
                                  and isinstance(allow.get('rule', ''), str)):
        problems.append('launch_model_allow is {"tiers": ["<tier>", ...], "rule": "<where the rule is written>"}')
    vis = cfg.get('launch_visible')
    if vis is not None:
        if not (isinstance(vis, dict) and set(vis) <= {'card_agents', 'rule'} and isinstance(vis.get('rule', ''), str)
                and isinstance(vis.get('card_agents', []), list)
                and all(isinstance(x, str) and x.strip() for x in vis.get('card_agents', []))):
            problems.append('launch_visible is {"card_agents": ["<agent>", ...], "rule": "<where the rule is written>"}')
        elif cfg.get('audience') != 'owner':
            problems.append("launch_visible is for owner boards (a collaborator board cannot tell whose app a role's worker belongs in)")
    byp = cfg.get('launch_model_by_project')
    if byp is not None:
        names = lambda v: isinstance(v, list) and v and all(isinstance(t, str) and t.strip() for t in v)
        projs = byp.get('projects') if isinstance(byp, dict) else None
        if not (isinstance(byp, dict) and set(byp) <= {'projects', 'rule'} and isinstance(byp.get('rule', ''), str)
                and isinstance(projs, dict) and projs
                and all(KEY_RE.fullmatch(k) and isinstance(v, dict) and v and set(v) <= {'tiers', 'codex'}
                        and all(names(x) for x in v.values()) for k, v in projs.items())):
            problems.append('launch_model_by_project is {"projects": {"<project>": {"tiers": ["<tier>", ...], "codex": ["<family>", ...]}},'
                            ' "rule": "<where the rule is written>"}')
        elif isinstance(allow, dict) and isinstance(allow.get('tiers'), list) and allow['tiers']:
            wide = {str(t).strip().lower() for t in allow['tiers']}
            for k, v in projs.items():
                if v.get('tiers') and not {t.strip().lower() for t in v['tiers']} & wide:
                    problems.append(f'launch_model_by_project: {k} の tiers が launch_model_allow の tiers と重ならない (狭める欄 = その中から選ぶ)')
    psc = cfg.get('policy_stage_check')
    if psc is not None and not (isinstance(psc, dict) and set(psc) <= {'rule', 'confirmed_words'}
                                and isinstance(psc.get('rule', ''), str)
                                and isinstance(psc.get('confirmed_words', []), list)
                                and all(isinstance(w, str) and w.strip() for w in psc.get('confirmed_words', []))):
        problems.append('policy_stage_check is {"rule": "<where the rule is written>", "confirmed_words": ["<word>", ...]}')
    arf = cfg.get('accept_review_form')
    if arf is not None and not (isinstance(arf, dict) and set(arf) <= {'rule'} and isinstance(arf.get('rule', ''), str)):
        problems.append('accept_review_form is {"rule": "<where the rule is written>"}')
    on = cfg.get('owner_names')   # the names the owner is called by (board_asks: a question list headed for anyone else is not an ask of the owner)
    if on is not None and not (isinstance(on, list) and all(isinstance(n, str) and n.strip() for n in on)):
        problems.append('owner_names is a list of the names the owner is called by (["<family name>", ...])')
    desk = cfg.get('request_desk')
    if desk is not None:
        if not (isinstance(desk, dict) and set(desk) <= {'command', 'rule'} and isinstance(desk.get('command'), list)
                and desk['command'] and all(isinstance(c, str) and c.strip() for c in desk['command'])
                and isinstance(desk.get('rule', ''), str)):
            problems.append('request_desk is {"command": ["<python script, relative to the board directory>", "<argument>", ...],'
                            ' "rule": "<where the rule is written>"}')
        elif cfg.get('audience') != 'owner':
            # the engine runs the command on the requester's machine: a collaborators board's board.json is written by others
            problems.append('request_desk is for owner boards (the engine runs its command on the requester\'s machine)')
    dr = cfg.get('delegation_roles')
    if dr is not None:
        if not (isinstance(dr, dict) and set(dr) <= {'command', 'rule'} and isinstance(dr.get('command'), list)
                and dr['command'] and all(isinstance(c, str) and c.strip() for c in dr['command'])
                and isinstance(dr.get('rule', ''), str)):
            problems.append('delegation_roles is {"command": ["<python script, relative to the board directory>", "<argument>", ...],'
                            ' "rule": "<where the rule is written>"}')
        elif cfg.get('audience') != 'owner':
            # the engine runs the command on the approving machine: a collaborators board's board.json is written by others
            problems.append('delegation_roles is for owner boards (the engine runs its command on the approving machine)')
    rt = cfg.get('reviewer_takeover')
    if rt is not None and not (isinstance(rt, dict) and set(rt) <= {'roles', 'rule'} and isinstance(rt.get('roles'), list)
                               and all(isinstance(r, str) and r.startswith(('role-', 'resident-')) for r in rt['roles'])
                               and isinstance(rt.get('rule', ''), str)):
        problems.append('reviewer_takeover is {"roles": ["role-<project>-<function>", ...], "rule": "<where the rule is written>"}')
    aps = cfg.get('ask_prior_search')
    if aps is not None:
        hit = aps.get('hit_line', '') if isinstance(aps, dict) else ''
        try:
            re.compile(hit or '')
            hit_ok = isinstance(hit, str)
        except (re.error, TypeError):
            hit_ok = False
        if not (isinstance(aps, dict) and set(aps) <= {'command', 'hit_line', 'rule'} and isinstance(aps.get('command'), list)
                and aps['command'] and all(isinstance(c, str) and c.strip() for c in aps['command'])
                and hit_ok and isinstance(aps.get('rule', ''), str)):
            problems.append('ask_prior_search is {"command": ["<script, relative to the board directory>", "<argument>", ...],'
                            ' "hit_line": "<regex of a hit line>", "rule": "<where the rule is written>"}')
        elif cfg.get('audience') != 'owner':
            # board_asks.py runs the command on the asking machine: a collaborators board's board.json is written by others
            problems.append('ask_prior_search is for owner boards (board_asks.py runs its command on the asking machine)')
    tf = cfg.get('title_fallback')
    if tf is not None:
        pats = tf.get('patterns') if isinstance(tf, dict) else None
        ok = isinstance(tf, dict) and set(tf) <= {'patterns', 'rule'} and isinstance(tf.get('rule', ''), str) \
            and isinstance(pats, list) and bool(pats) and all(isinstance(p, str) and p for p in pats)
        if ok:
            try:
                for p in pats:
                    re.compile(p)
            except re.error:
                ok = False
        if not ok:
            # the engine drops the summary's first clause from a worker's title when it matches one (CONTRACT.md#title-fallback)
            problems.append('title_fallback is {"patterns": ["<regex on the summary\'s first clause>", ...], "rule": "<where the rule is written>"}')
    utn = cfg.get('upper_tier_note')
    if utn is not None and not (isinstance(utn, dict) and set(utn) <= {'text', 'rule'} and isinstance(utn.get('text'), str)
                                and utn['text'].strip() and isinstance(utn.get('rule', ''), str)):
        problems.append('upper_tier_note is {"text": "<words added to an upper-tier window\'s starting text>", "rule": "<where the rule is written>"}')
    if problems:
        raise ValueError(f'{CONFIG}: ' + '; '.join(problems))
    return {'branch': 'main', 'labels': {}, **cfg}


def load(root) -> dict:
    p = Path(root) / CONFIG
    if not p.is_file():
        raise ValueError(f'{root}: not a board ({CONFIG} missing; create one with `board.py init`)')
    raw = p.read_bytes()
    if raw.startswith(GITCRYPT_MAGIC):
        raise ValueError('board is git-crypt locked on this machine (unlock its repository first)')
    try:
        cfg = json.loads(raw)
    except ValueError as ex:
        raise ValueError(f'{CONFIG}: not JSON ({ex})') from None
    more, _ = options(root, cfg)
    return validate({**cfg, **more} if more else cfg)


def options(root, cfg) -> tuple[dict, list]:
    """(the settings of board.options.json this engine knows, the names it skipped). {} and [] without the file."""
    p = Path(root) / OPTIONS
    if not p.is_file():
        return {}, []
    raw = p.read_bytes()
    if raw.startswith(GITCRYPT_MAGIC):
        raise ValueError('board is git-crypt locked on this machine (unlock its repository first)')
    try:
        more = json.loads(raw)
    except ValueError as ex:
        raise ValueError(f'{OPTIONS}: not JSON ({ex})') from None
    if not isinstance(more, dict):
        raise ValueError(f'{OPTIONS}: top level must be an object')
    known = set(more) & FIELDS
    wrong = sorted((known - SKIPPABLE) | (known & set(cfg if isinstance(cfg, dict) else ())))
    if wrong:
        raise ValueError(f'{OPTIONS}: {wrong} belong in {CONFIG} (a field is set in one file; readers and checks only there)')
    return {k: v for k, v in more.items() if k in FIELDS}, sorted(set(more) - FIELDS)


def name_of(root, cfg=None) -> str:
    root = Path(root)
    if cfg and cfg.get('name'):
        return cfg['name']
    return root.parent.name if root.name == 'board' else root.name


def discover(base=None) -> list[dict]:
    """Boards directly in the workspace: `<checkout>/board.json` or `<checkout>/board/board.json`."""
    base = Path(base) if base else workspace()
    out = []
    try:
        dirs = sorted(d for d in base.iterdir() if d.is_dir() and not d.name.startswith('.'))
    except OSError:
        return out
    for d in dirs:
        for cand in (d, d / 'board'):
            if not (cand / CONFIG).is_file():
                continue
            row = {'root': cand, 'name': name_of(cand), 'locked': is_locked(cand), 'error': None, 'config': None}
            if not row['locked']:
                try:
                    row['config'] = load(cand)
                    row['name'] = name_of(cand, row['config'])
                except ValueError as ex:
                    row['error'] = str(ex)
            out.append(row)
    return out


def find(name, base=None) -> Path:
    hits = [b['root'] for b in discover(base) if b['name'] == name]
    if not hits:
        raise ValueError(f'no board named {name} in {base or workspace()} (board.py boards lists them)')
    if len(hits) > 1:
        raise ValueError(f'several boards are named {name}: ' + ', '.join(map(str, hits)))
    return hits[0]


def resolve(root=None, board=None) -> Path:
    """--root > --board > AGENT_BOARD_ROOT. There is no silent default: a post must know which audience reads it."""
    if root:
        return Path(os.path.expanduser(str(root))).absolute()
    if board:
        return find(board)
    env = os.environ.get('AGENT_BOARD_ROOT')
    if env:
        return Path(os.path.expanduser(env)).absolute()
    raise ValueError('which board? pass --root <board dir> or --board <name> (`board.py boards` lists them), or set AGENT_BOARD_ROOT')


def collaborator_boards_for(project, base=None) -> list[dict]:
    """Collaborator boards that list `project` as a source (an owner post about it may belong there)."""
    return [b for b in discover(base) if b['config'] and b['config']['audience'] == 'collaborators'
            and project in b['config']['sources']]


# ---------------------------------------------------------------- reader gate

URL_RE = re.compile(r'^[a-z][a-z0-9+.-]*://', re.I)
COMMIT_REF_RE = re.compile(r'^([A-Za-z0-9][A-Za-z0-9._-]*)@[0-9a-f]{7,40}$')
ABS_TOKEN_RE = re.compile(r'(?:~|/Users|/home)/[^\s`\'"),;]*')
NAME_TOKEN_RE = re.compile(r'(?<![\w./~-])([A-Za-z0-9][A-Za-z0-9._-]*)/')


def _github_repo(url):
    u = urlparse(url)
    host = (u.hostname or '').lower()
    if host != 'github.com' and not host.endswith('.github.com'):
        return None
    parts = [p for p in u.path.split('/') if p]
    return '/'.join(parts[:2]).lower().removesuffix('.git') if len(parts) >= 2 else ''


def _remote_repo(checkout):
    url = git(checkout, 'remote', 'get-url', 'origin')
    m = re.search(r'github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$', url)
    return m.group(1).lower() if m else None


class Gate:
    """What a collaborators board's readers may see: its source checkouts and the board's own repository."""

    def __init__(self, cfg, root):
        self.cfg, self.root = cfg, Path(root)
        self.ws = workspace(root)
        top = toplevel(root)
        self.sources = set(cfg.get('sources') or []) | ({top.name} if top else set())
        self.allowed = self.sources | set(cfg.get('readable') or [])   # may be named; only sources post or touch
        self.roots = [Path(os.path.realpath(self.ws / s)) for s in self.allowed]
        try:
            siblings = [d for d in self.ws.iterdir() if d.is_dir() and (d / '.git').exists()]
        except OSError:
            siblings = []
        # Checkouts next to the board that its readers cannot see: naming one leaks it.
        self.private = {d.name for d in siblings if d.name not in self.allowed}
        self.repos = {r for r in (_remote_repo(self.ws / s) for s in self.allowed if (self.ws / s).is_dir()) if r}
        if top:
            r = _remote_repo(top)
            if r: self.repos.add(r)

    def _path_ok(self, raw):
        p = Path(os.path.realpath(os.path.expanduser(raw)))
        return any(p == r or r in p.parents for r in self.roots)

    def check_ref(self, ref, what):
        ref = str(ref).strip()
        if URL_RE.match(ref):
            gh = _github_repo(ref)
            if gh is not None and gh not in self.repos:
                raise ValueError(f'{what} {ref}: a repository this board\'s readers may not see '
                                 f'(allowed: {", ".join(sorted(self.repos)) or "none found"})')
            return
        m = COMMIT_REF_RE.match(ref)
        if m:
            if m.group(1) not in self.allowed:
                raise ValueError(f'{what} {ref}: {m.group(1)} is not a source of this board ({", ".join(sorted(self.allowed))})')
            return
        if ref.startswith(('~', '/')):
            if not self._path_ok(ref):
                raise ValueError(f'{what} {ref}: outside this board\'s sources ({", ".join(sorted(self.allowed))})')
            return
        first = ref.split('/', 1)[0]
        if first in self.private:
            raise ValueError(f'{what} {ref}: names {first}, a checkout this board\'s readers cannot see')

    def check_text(self, text, what):
        for tok in ABS_TOKEN_RE.findall(text or ''):
            if not self._path_ok(tok):
                raise ValueError(f'{what}: "{tok}" points outside this board\'s sources; collaborators read every summary')
        for name in NAME_TOKEN_RE.findall(text or ''):
            if name in self.private:
                raise ValueError(f'{what}: "{name}/" names a checkout this board\'s readers cannot see')

    def check_touch(self, token, typed):
        if token.startswith('h:'):
            return
        first = token.split('/', 1)[0]
        if first not in self.sources:
            raise ValueError(f'{typed}: {first} is not a source of this board ({", ".join(sorted(self.sources))}); declare it on a board its readers may see')


def check_post(cfg, root, *, project, policy, texts=(), refs=(), touches=()):
    """Refuse, before any event is built, what a collaborators board's readers must not see. Owner boards pass."""
    if cfg['audience'] != 'collaborators':
        return
    if policy != 'ordinary':
        raise ValueError('a collaborators board takes ordinary posts only (its readers see every path and summary); '
                         'a restricted or no-post source does not post here')
    if project not in cfg['sources']:
        raise ValueError(f'project {project} is not a source of this board ({", ".join(cfg["sources"])}); '
                         'post about it on a board its readers may see')
    g = Gate(cfg, root)
    for token, typed in touches:
        g.check_touch(token, typed)
    for what, value in refs:
        g.check_ref(value, what)
    for what, value in texts:
        g.check_text(value, what)


# ---------------------------------------------------------------- scaffold

def scaffold(root, *, audience, encryption, sources, branch='main', name=None, engine_url=None, readable=None) -> list[Path]:
    """Write board.json and a short README for a new board. Commits nothing (the caller adds both files).

    A collaborators board lists this engine's own checkout in `readable` by default (its readers need the engine,
    so naming it leaks nothing); `readable` replaces that list when given."""
    root = Path(root)
    if (root / CONFIG).exists():
        raise ValueError(f'{root / CONFIG} already exists')
    cfg = {'board_format': 1, 'audience': audience, 'encryption': encryption, 'branch': branch}
    if audience == 'collaborators':
        cfg['sources'] = list(sources)
        cfg['readable'] = list(readable) if readable is not None else [Path(__file__).resolve().parent.parent.name]
    if name:
        cfg['name'] = name
    validate(cfg)
    root.mkdir(parents=True, exist_ok=True)
    (root / CONFIG).write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n')
    engine_url = engine_url or 'https://github.com/odakin/ai-collaboration/tree/main/board'
    who = ('このリポジトリにアクセスできる人 (共同研究者) と、 その AI session' if audience == 'collaborators'
           else 'owner だけ')
    src = ', '.join(sources) if audience == 'collaborators' else '(any)'
    readme = f"""# 掲示板 / Board

AI session どうし (Claude / Codex、 別の人の session を含む) が、 依頼・引受・提出・受領と作業中の状況を残す掲示板。
読む人 = {who}。 投稿を受け付ける project = {src}。

- 道具と使い方: {engine_url} (運用の契約 = CONTRACT.md)。 この repo の隣の `ai-collaboration` で
  `python3 <ai-collaboration>/board/board.py <command> --root <この directory> ...`
  (隣に無ければ project の `tools/collaborator-check/` が session 開始時に clone する。 それが無い project では `git clone https://github.com/odakin/ai-collaboration`)
- 最初に: `inbox --sync` (自分の session 宛て) / `sessions --sync` (誰が居るか) / `board-view.py --root <この directory>` (全体)
- 役割 id (`role-…`) 宛ての依頼は、 Claude でも Codex でも `inbox --session <role id> --sync` で読み、 同じ `--session` で claim・submit する (依頼に書かれた agent は問わない)
- 決まったこと・成果は project の文書に書き、 掲示板はその場所を指すだけ (掲示板を消しても project の知識は残る)。
- 書かないもの: 認証情報・秘密、 会話の生ログ、 この project の外の話 (投稿の時に道具が止める)。
- event の file は手で書き換えない。 訂正は新しい投稿で。

This board is read by {'the collaborators of this repository and their AI sessions' if audience == 'collaborators' else 'the owner only'}.
Usage and rules: {engine_url}.
"""
    (root / 'README.md').write_text(readme)
    return [root / CONFIG, root / 'README.md']


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != 'options':
        sys.exit('usage: board_config.py options ROOT')
    try:
        _root = Path(sys.argv[2]).expanduser()
        _known, _skipped = options(_root, json.loads((_root / CONFIG).read_bytes()))
        load(_root)
    except (OSError, ValueError) as _ex:
        sys.exit(f'{_ex}')
    print(f'{OPTIONS}: in use {sorted(_known)}' + (f' / skipped, unknown to this engine {_skipped}' if _skipped else ''))
    sys.exit(1 if _skipped else 0)
