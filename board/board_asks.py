#!/usr/bin/env python3
"""board_asks.py — questions an agent puts to the board's owner, and the owner's answers. See CONTRACT.md#owner-asks.

Why: an agent that asks its owner several things in one reply labels them itself (1 2 3, A B C), and labels it
invents restart in every reply. The owner answers by label or by position ("1 and 2 OK"), often to an earlier reply
than the latest, and the same question re-asked in another window gets a different label each time. The agent then
binds the answer to the wrong item and acts on it in the same turn (measured). Answers also fade: a context
compaction folds answered questions into a one-line "done" (measured).

What it is:
- An **ask** is one question the owner must answer. The board, not the agent, gives it a label: a letter fixed per
  machine plus that machine's running number (`H12`), never reused, so the same question keeps one label in every
  window and on every day. The ask carries the question, the recommended answer, why it needs the owner (the
  **ground**), and keys naming the question (`todo:<repo>:<id>` = the one question a TODO carries, `plan:<path>#<item>`,
  `request:<id>`, `session:<id>`). **A key names one question**: an open ask with the same key is shown again under its
  label (`--reword` with what changed keeps the label for the same question in other words), and a question already
  answered under that key is not asked again (the earlier answer is printed; `--reask` with a reason asks anew).
  A reword names the question it rewords by that key or by its label (`--label`, for an ask without a key: an open ask
  this session made or showed), and a reword that names no open question is refused instead of making a new label
  (measured: a reword whose value was a label, on asks without a key, made a new label each time and left the earlier
  ask open, so the owner's "send it" to the reworded draft matched the earlier ask too and needed a second confirmation).
  The ask block puts the question first and the label after it; the owner is never asked to type a label.
- Before an ask is made it passes a **gate**: the ground must be one the owner alone can decide (GROUNDS); a policy
  check before implementation is asked once per piece of work (`request:<id>`, or `session:<own id>` for a window
  without a board request) and is refused from a worker of that request (its assignee or claimant) unless the request
  is a research dialogue window's (`worker-kind: dialogue` in its details: that window talks with the owner directly);
  and a change named by `--evidence` is judged by a validator whatever the ground but outbound — a change that needs no
  ruling is refused ("apply it and report"), including asks to ratify such a change (measured). An outbound ask (a
  send's approval, not a ruling on a change) takes its evidence as the draft file and only checks that it exists
  (measured: asks to approve a mail were refused as "a change that needs no ruling"). The validator is a separate program
  (`BOARD_ASKS_VALIDATOR`, default = `owner-ask-validate.py` in a sibling `claude-config/scripts/`) so this engine does
  not depend on any one user's protection engines: without one, such asks are made and the output says the gate could
  not judge. An ask (and a reword) with a recommended answer also passes a **direction check**: an answer whose verb
  the question negates in its final predicate ("…にしないようにしますか" recommended "する") is refused, because the
  owner cannot tell which way the answer goes (measured); `--negation-reason '<why>'` makes it and keeps the reason.
  The check is language-specific, so it is a separate module loaded by path (`BOARD_ASKS_DIRECTION`, default =
  `ja_question_direction.py` in a sibling `claude-config/scripts/lib/`; `none` turns it off); without it the asks are
  made (silently when the module is absent, with a note when it fails). A reword keeps the earlier text and the
  earlier recommended answer in the ask's `rewords` (`show`).
- An **answer** records the owner's words verbatim, the labels it was bound to and how: `label` (the owner wrote a
  label this session showed), `order` (a position in the only ask block of the latest reply), `content` (a short line
  with an answer word named one open question this session showed by two or more words only that question has:
  content_named), `confirmed` (the owner confirmed the reading the agent stated), or `guess` (no safe binding:
  candidates listed). A line that asks back or
  asks to hear something again ("…？", "…聞かせて") is not read as an answer by number, position or affirmation, and
  a label written in it makes a guess with that ask as the candidate instead of binding (owner's ruling). An
  answer that only defers ("H2 は後で") is recorded and leaves the ask open. While a session's latest answer is a guess
  with an open candidate, the tool check stops effective actions (sending, recording a decision, messaging or starting
  another session, closing a session; reading this engine's source or the ledger is not one); only the owner's next
  words settle it (the CLI refuses a settling answer while
  a guess is pending; the binding hook records the owner's words): a message that only confirms, after the agent's
  confirming line ("…進めてよいですか (H12)", "…と読みました") named one candidate, binds it (`confirmed`, the quote = the guessed words, the
  confirmation kept as `confirm`); "答えではない", or a confirmation of a reading that the words were not an answer,
  drops the guess (`dismissed`, the asks stay open); an answer by label or order is recorded after a `dismissed` for
  the guess, and a new guess keeps the earlier words (`earlier`). The ways are named in the messages from
  SETTLE_AFFIRM / SETTLE_DISMISS, and the selftest tries each one. The words read are the owner's own: the app's notices
  joined before a message are taken off (owner_words), and words the prompt hook never read are read from the
  transcript when an action is stopped (missed_words).
- A grouped confirmation starts from the single complete displayed list. The agent may mark eligible internal
  choices and preparatory policies with --groupable. group-reading prints the exact line the owner sees.
  One reply can confirm all the items in that line. Their revisions and the pending answer are checked under
  the ledger lock. Sending and protected approval still need a separate owner turn. A scope no grouped line can
  confirm is an ordinary guess, and a short yes to a reply with a one-question reading line and no grouped line
  settles that one question (_group_formable).
- Every new ask says **what it is about** (`--about`: one sentence on where the matter came from = who, when, which
  case, in the owner's words: no file names, paths, flags, English identifiers, commit heads or labels) and may say
  **what changes** if the owner decides it (`--effect`); the block is composed in that order, then the question.
  Measured: questions without their origin were answered "what is this?".
- An ask whose ground is in PRIOR_GROUNDS (a choice, an outbound send) carries the **prior record**: the words searched
  (`--prior-term`, one or more) and one line of the earlier decisions, amounts and promises on the matter with where
  they are (`--prior`, or "無し (見た範囲 = …)"). An owner board may name a search (board.json `ask_prior_search` =
  `{"command": [<script relative to the board>, <argument>...], "hit_line": <regex>, "rule": …}`, run with the words
  appended); the engine runs it, shows the hits to the asking side (stderr), records the words and the number of hits,
  and says so when hits carry amounts or decisions while the prior record says none. Fail-open (no field, a missing
  script, an error: the ask is made with a note). Measured: a recommended answer was built from the newest mails only,
  went out, and contradicted an earlier decision and quote that one search found. A prior record that names something
  without a word for the earlier decision's premise (its reason, whether it still holds) gets a warning on the asking
  side; the ask still stands (`prior_premise_note`, claude-config conventions/actor-attribution.md 17).
- An **approval ask** (a question whose predicate applies a candidate to a protected file: "…を候補のとおり当ててよいですか")
  is composed by the tool, not typed: the engine reads the candidates of the request its key names (the flat names
  `<repo>__<dir>__<file>` among the latest submission's deliverables) or `--candidate`, keeps the files the validator
  says need the owner, writes each file's name and the head of the candidate's SHA-256 into the block, sets the ground
  to the rule / protected one, and adds the in-window phrase for a file only the window the owner is talking to may
  apply. Without a candidate the ask is refused with the two ways out (ask after the candidate exists, or ask the
  policy: that answer does not apply anything). Measured: the owner answered approvals that carried no name and value, or
  carried them under a ground the Stop check does not watch, and the write-time guard could not take the answer, so
  the owner was asked again (CONTRACT.md#approval-asks).
- A **withdraw** closes an ask decided elsewhere. **shown** records which asks a session displayed.

Store: an append-only JSON-lines ledger local to the board checkout and shared by every session on the machine
(`<board>/.local/asks.jsonl`, else `<git common dir>/board-asks/<board subdir>.jsonl`; `BOARD_ASKS_LEDGER` overrides).
Readers need no network: a board post fetches and pushes (seconds each), which a check on every prompt cannot afford.
Mirroring the ledger to other machines is not in this version. The label letter is `BOARD_ASKS_PREFIX`; the hook entry
passes it and the engine keeps it next to the ledger (`<ledger>.prefix`), so an `ask` run by hand uses the same letter;
without either, Q.

CLI:
    python3 board_asks.py ask      --root <board> --about '<what it is about>' [--effect '<what changes>']
                                   --text '<question>' --recommend '<answer>' --ground <g> [--key K]...
                                   [--prior-term <word>... --prior '<earlier decisions, amounts, promises and where>']
                                   [--evidence <repo>@<rev>:<path>] [--applied] [--denied '<guard's reason>']
                                   [--reask '<what changed>'] [--reword '<what changed>' [--label H12]]
                                   [--negation-reason '<why>']
                                   [--candidate <repo>:<path>=<absolute path of the full text>]... [--not-apply '<why>']
                                   [--project P] [--json]
    python3 board_asks.py answer   --root <board> --label H12 [--label …] --quote '<owner words>'
                                   --binding label|order|content|confirmed|guess
                                   [--reading '<one line>'] [--recorded <path or repo@commit>]
    python3 board_asks.py withdraw --root <board> --label H12 --reason '<why>'
    python3 board_asks.py list     --root <board> [--open] [--session S] [--json]
    python3 board_asks.py group-reading --root <board> [--label H12 ...] [--session S]
    python3 board_asks.py show     --root <board> --label H12
    python3 board_asks.py digest   --root <board> --session S [--max-chars 8000]
    python3 board_asks.py hook-prompt|hook-pretool|hook-stop|hook-precompact|hook-sessionstart --root <board>
                                   (Claude Code hook JSON on stdin, hook JSON or text on stdout; the hook entry files call these)
    python3 board_asks.py --selftest
Grounds: protected | rule | outbound | choice | policy | fact (meanings in GROUNDS). Exit of `ask`: 0 = at least one
ask made or shown again, 3 = none (refused by the gate, or already answered: the earlier answer is printed instead).
The session is `--session`, else CLAUDE_CODE_SESSION_ID / CODEX_THREAD_ID. Effective actions are configurable
(BOARD_ASKS_EFFECT_TOOLS / _BASH / _PATHS, newline-separated regexes that replace the defaults).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board_candidates as bcand  # noqa: E402
import board_ask_limits as limits  # noqa: E402
import board_owner_classes as owner_classes  # noqa: E402

try:
    import fcntl
except ImportError:  # Windows: no advisory lock; appends stay small
    fcntl = None

HERE = Path(__file__).resolve().parent
GROUNDS = {
    'protected': '本人の文書の保護された箇所 (原稿の題・要旨・序論・結論・式など)',
    'rule': '規則の文書の変更で事前の裁定が要るもの・設定・hook',
    'outbound': '外への発信 (送信・投稿・公開) の承認',
    'choice': '本人が選ぶもの (共同研究者の提案を採るか・案の間の好み・お金・家庭・人に連絡する・常駐させる)',
    'policy': '実装の前の方針の確認 (1 つの作業に 1 回。 その依頼の worker からは立てない。 研究の対話係の依頼の worker は立てる)',
    'fact': '本人しか知らない事実',
}
JUDGED = ('rule', 'protected')
# Asks whose recommended answer can undo an earlier decision, amount or promise: they carry the prior record (the
# words searched and one line of what was found, with where). Measured: a recommended answer built from the newest
# mails only, with the earlier decision and quote on other records, went out as mails that contradicted it.
PRIOR_GROUNDS = ('choice', 'outbound')
MAX_ABOUT = 200
PRIOR_SEARCH_TIMEOUT = 60
PRIOR_SHOW_LINES = 30
PRIOR_HIT_DEFAULT = r'^[^\s:]+:\d+:'          # grep's "path:line:" form (the hit, not its context lines)
PRIOR_HIT_PARTS = re.compile(r'^([^\s:]+):(\d+):')
# The hit lines go to the asking side's stderr and --json, so into its conversation log. A search over a checkout where
# git-crypt files are decrypted prints their values (measured: a bare surname as the searched word printed membership
# numbers from an encrypted ledger). Lines from such files, and lines whose file cannot be decided, keep only
# "path:line:" (claude-config conventions/confidential-repo-boundary.md#decrypted-echo); the counts are unchanged.
PRIOR_MASKED = '〔暗号化した file か判定できない file の行 = 本文を伏せた。 要るならこの行を開いて読む〕'
PRIOR_MASKED_SHAPE = '〔行の形 (path:行:) を読めず本文を伏せた〕'
PRIOR_NONE_RE = re.compile(r'^\s*[（(]?\s*(?:無し|なし|none)', re.I)
PRIOR_WEIGHTY_RE = re.compile(r'(?:US\$|USD|\$)\s?\d|\d[\d,.]*\s?(?:ドル|円|万円|\$|USD|EUR|€)|決定|決め|承認|それでよい|合意|約束'
                              r'|\bdecided\b|\bagreed\b|\bpromised\b', re.I)
# the words that carry the premise of an earlier decision in the prior record (its reason, and whether it still holds)
PRIOR_PREMISE_RE = re.compile(r'前提|理由|成り立|確かめられない|\bpremise\b|\breason\b|\bstill holds?\b', re.I)
# work-side words the owner cannot read in "what this is about" (measured: questions that named a ledger file, an
# English identifier or a case without its origin were answered "what is this?")
ABOUT_WORKSIDE = (
    (re.compile(r'(?<![A-Za-z0-9_.~-])~?/?[A-Za-z0-9_.~-]*[A-Za-z][A-Za-z0-9_.~-]*/[A-Za-z0-9_./-]*[A-Za-z]'), 'path'),
    (re.compile(r'[A-Za-z0-9_-]+\.(?:py|md|ya?ml|json|jsonl|sh|tex|txt|pdf|js|mjs|csv|xlsx|docx)(?![A-Za-z0-9])', re.I), 'file の名'),
    (re.compile(r'(?<![0-9A-Za-z])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![0-9A-Za-z])'), 'commit の頭'),
    (re.compile(r'(?<![\w-])--?[a-z][\w-]*'), 'flag'),
    (re.compile(r'(?<![A-Za-z0-9])[a-z][a-z0-9]*(?:[_-][a-z0-9]+)+(?![A-Za-z0-9])'), '英語の識別子'),
    (re.compile(r'(?<![A-Za-z0-9])[a-z]+[A-Z][A-Za-z0-9]*'), '英語の識別子'),
    (re.compile(r'(?<![A-Za-z0-9])[A-Z]\d{1,5}(?![0-9])'), '問いの印'),
)
# names in everyday use that have the shape of an identifier (measured: an ask about a paper on arXiv was refused for
# naming arXiv, the owner's own word for it)
ABOUT_EVERYDAY = frozenset(('arXiv', 'bioRxiv', 'iPhone', 'iPad', 'iMac', 'iOS', 'iPadOS', 'macOS', 'iCloud', 'eSIM', 'eBay',
                            'e-mail', 'e-tax', 'wi-fi', 'eV', 'keV', 'pH'))
# what stands before a number of a paper's own ("式番号「D2」", "図 F6"): then it is no question label (measured: refused as one)
ABOUT_NUMBERED = re.compile(r'(?:式|式番号|図|表|節|付録|定理|補題|命題|系)\s*[「『(（]?\s*$')
BINDINGS = ('label', 'order', 'content', 'confirmed', 'guess', 'dismissed')
SETTLED = ('label', 'order', 'content', 'confirmed')
LABEL_RE = re.compile(r'(?<![A-Za-z0-9])([A-Z])(\d{1,5})(?![0-9])')
# The tool prints 〔問 H12〕; a note inside the brackets (〔問 H12、番号は台帳のものです〕) is the same tag. Measured: such a tag
# was not read as one, so the owner's 送って after that reply was tied to no question and had to be confirmed. A second
# label inside the brackets is not a note: the tag is then not read (binding only the first would drop the other).
BLOCK_RE = re.compile(r'〔問\s*([A-Z]\d{1,5})(?:[、,，](?:(?![A-Z]\d)[^〔〕\n]){0,40})?\s*〕')
MAX_TEXT = 600
MAX_QUOTE = 1500
VALIDATOR_TIMEOUT = 30


# ---------- store ----------

def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def ledger_path(root=None):
    env = os.environ.get('BOARD_ASKS_LEDGER')
    if env:
        return Path(os.path.expanduser(env))
    root = Path(root or '.').expanduser().resolve()
    sub = ''
    with contextlib.suppress(Exception):
        sys.path.insert(0, str(HERE))
        import board_config as bc
        sub = bc.subdir(root) or ''
    if not sub and (root / '.local').is_dir():
        return root / '.local' / 'asks.jsonl'
    common = subprocess.run(['git', '-C', str(root), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                            capture_output=True, text=True)
    if common.returncode:
        raise ValueError(f'{root}: not a board checkout (no .local/ and not a git repository); set BOARD_ASKS_LEDGER')
    return Path(common.stdout.strip()) / 'board-asks' / ((sub.replace('/', '_') or 'root') + '.jsonl')


@contextlib.contextmanager
def _locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + '.lock', 'a') as lock:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(lock, fcntl.LOCK_UN)


def load(path):
    out = []
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                with contextlib.suppress(ValueError):
                    rec = json.loads(line)
                    if isinstance(rec, dict) and rec.get('type'):
                        out.append(rec)
    except FileNotFoundError:
        pass
    return out


def _append(path, recs):
    if not recs:
        return
    with open(path, 'a', encoding='utf-8') as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def prefix(path=None):
    """The machine's label letter: BOARD_ASKS_PREFIX (kept next to the ledger when given), else the kept letter, else Q.
    Not the host name's letter: hosts named Mac… give M, and chip names (M4, M5) then read as labels (measured)."""
    p = (os.environ.get('BOARD_ASKS_PREFIX') or '').strip().upper()
    keep = Path(str(path) + '.prefix') if path else None
    if re.fullmatch(r'[A-Z]', p):
        if keep:
            with contextlib.suppress(OSError):
                if not keep.exists() or keep.read_text().strip() != p:
                    keep.parent.mkdir(parents=True, exist_ok=True)
                    keep.write_text(p)
        return p
    if keep:
        with contextlib.suppress(OSError):
            kept = keep.read_text().strip().upper()
            if re.fullmatch(r'[A-Z]', kept):
                return kept
    return 'Q'


def _next_label(recs, pfx):
    n = 0
    for r in recs:
        m = LABEL_RE.fullmatch(r.get('label') or '')
        if r.get('type') == 'ask' and m and m.group(1) == pfx:
            n = max(n, int(m.group(2)))
    return f'{pfx}{n + 1}'


def state(recs):
    """label -> ask record + status (open | answered | withdrawn) + answers (in order)."""
    asks = {}
    for r in recs:
        t = r.get('type')
        if t == 'ask':
            asks[r['label']] = dict(r, status='open', answers=[])
        elif t == 'answer':
            for lb in (r.get('labels') or []) + (r.get('candidates') or []):
                a = asks.get(lb)
                if a is None or r in a['answers']:
                    continue
                a['answers'].append(r)
                if (r.get('binding') in SETTLED and not r.get('defer') and lb in (r.get('labels') or [])
                        and a['status'] == 'open'):
                    a['status'] = 'answered'
        elif t == 'withdraw':
            a = asks.get(r.get('label'))
            if a is not None and a['status'] == 'open':
                a['status'] = 'withdrawn'
        elif t == 'reword':
            a = asks.get(r.get('label'))
            if a is not None and a['status'] == 'open':
                # the earlier recommended answer too (measured: a question reworded because its button ran against its
                # negation could not be reproduced from the ledger's view, which kept only the earlier text)
                a.setdefault('rewords', []).append({'from': a['text'], 'from_recommend': a.get('recommend', ''),
                                                    'reason': r.get('reason', ''), 'created_at': r.get('created_at', '')})
                a['text'] = r.get('text') or a['text']
                for k in ('recommend', 'about', 'effect', 'prior', 'prior_terms', 'prior_hits', 'while_waiting', 'files', 'evidence', 'ground'):
                    if r.get(k):
                        a[k] = r[k]
                a['groupable'] = r.get('groupable') is True
    return asks


def shown_by(recs, session):
    """Labels this session made, showed again, printed or answered, in first-seen order."""
    out = []
    for r in recs:
        if r.get('session') != session:
            continue
        if r.get('type') == 'ask':
            labels = [r['label']]
        elif r.get('type') in ('shown', 'answer'):
            labels = (r.get('labels') or []) + (r.get('candidates') or [])
        else:
            continue
        for lb in labels:
            if lb not in out:
                out.append(lb)
    return out


def _mine(recs, session):
    """Labels this session made, showed again, printed or answered (a session id or its first 8 characters)."""
    out = set()
    for r in recs:
        if not _same_session(r.get('session'), session):
            continue
        if r.get('type') == 'ask':
            out.add(r['label'])
        elif r.get('type') in ('shown', 'answer'):
            out.update((r.get('labels') or []) + (r.get('candidates') or []))
    return out


def sibling_note(st, mine, ground):
    """The asking side's note when this session already has open asks of the same ground (stderr / JSON, not the
    owner's block): a reword made as a new ask changes the owner's handle and leaves the earlier ask open, and the
    owner's next answer then matches both. Asks on other matters stand side by side, so this only notes."""
    same = [lb for lb, a in reversed(list(st.items()))
            if lb in mine and a['status'] == 'open' and a.get('ground') == ground][:3]
    if not same:
        return ''
    return (f'この窓が出した同じ理由 ({ground}) の問いが開いている: {", ".join(same)}。 同じ問いの言い直しなら、'
            ' 新しい印を立てずに --label <その印> --reword \'<何を変えたか>\' で言い直す (新しい印では前の問いが開いたまま残り、'
            ' 本人の次の答えが両方に当たる)。 別の件なら、 このままでよい')


def pending_guess(recs, session, st=None):
    """This session's latest answer when it is a guess with at least one candidate still open (None otherwise)."""
    last = None
    for r in recs:
        if r.get('type') == 'answer' and r.get('session') == session:
            last = r
    if not last or last.get('binding') != 'guess':
        return None
    st = st if st is not None else state(recs)
    if not any(st.get(lb, {}).get('status') == 'open' for lb in last.get('candidates') or []):
        return None   # every candidate was answered or withdrawn elsewhere: nothing is left to bind
    return last


def _last_settled(a):
    return next((x for x in reversed(a.get('answers') or [])
                 if x.get('binding') in SETTLED and not x.get('defer') and a['label'] in (x.get('labels') or [])), {})


# ---------- the gate ----------

def _validator():
    env = os.environ.get('BOARD_ASKS_VALIDATOR')
    if env:
        return Path(os.path.expanduser(env))
    return HERE.parent.parent / 'claude-config' / 'scripts' / 'owner-ask-validate.py'


def _direction_path(direction=None):
    if direction is not None:
        return Path(direction) if direction else None
    env = os.environ.get('BOARD_ASKS_DIRECTION')
    if env is not None:
        return None if env.strip().lower() in ('', 'none', 'off', '0') else Path(os.path.expanduser(env))
    return HERE.parent.parent / 'claude-config' / 'scripts' / 'lib' / 'ja_question_direction.py'


def direction_gate(text, recommend, reason='', direction=None):
    """(ok, message, flagged) of the direction check: the question's final predicate must not negate the verb of the
    recommended answer's first word (the module answers in the owner's language; this engine only passes the two
    strings). The module is loaded by path (functions leading_answer / flipped / notice). Absent module or no
    recommendation = ok and silent; a module that fails = ok with a note; `reason` (--negation-reason) makes a flagged
    ask with the reason (flagged = True: the reason is kept on the ask)."""
    p = _direction_path(direction)
    if not (recommend or '').strip() or p is None or not p.exists():
        return True, '', False
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location('board_asks_direction', str(p))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        first = mod.leading_answer(recommend)
        hits = mod.flipped(text or '', [first] if first else [])
        if not hits:
            return True, '', False
        msg = str(mod.notice(text or '', hits))
    except Exception as e:   # noqa: BLE001 (the check could not judge = the ask is made, with a note)
        return True, f'⚠️ 向きの部品が答えない ({e.__class__.__name__}) = 問いと推す答えの向きを確かめずに立てた', False
    if (reason or '').strip():
        return True, f'打ち消しで聞く理由: {reason.strip()[:200]}', True
    return False, (msg + ' (打ち消しで聞くのが正しいなら --negation-reason \'<理由>\' を付けて立て直す)'), False


def _resolve_evidence(evidence, root=None):
    """(evidence, error). A relative repo dir in `<repo>@<rev>:<path>` is resolved against the board root and its parents
    (the work root holding the repos), then the current dir, and handed to the validator as an absolute path. A repo
    found nowhere is an error (the ask is refused: fix the evidence). Measured: the validator ran `git -C <repo>` from the
    asking shell's directory, so the same evidence judged "no ruling needed" from the work root and "unreadable, asked
    anyway" from a repo directory, and the unreadable branch let asks through that needed no ruling."""
    repo, sep, rest = (evidence or '').partition('@')
    if not sep or not repo:
        return evidence, ''          # malformed: the validator reports it
    p = Path(os.path.expanduser(repo))
    if p.is_absolute():
        return (evidence, '') if p.is_dir() else (evidence, f'在りかの repo {repo} が無い (在りかを直して立て直す。 repo の dir の絶対 path が確か)')
    bases = []
    if root:
        r = Path(root).expanduser().resolve()
        bases += [r, *r.parents]
    bases.append(Path.cwd())
    for b in bases:
        if (b / p).is_dir():
            return f'{(b / p).resolve()}@{rest}', ''
    return evidence, (f'在りかの repo {repo} が掲示板の root の上の dir にも作業 dir にも無い = 判定の道具が読めず、 裁定の要否を'
                      ' 確かめないまま立ててしまう (在りかを直して立て直す。 repo の dir の絶対 path が確か)')


def _session_transcript(session):
    """The asking session's Claude Code transcript (BOARD_ASKS_TRANSCRIPT overrides, for the selftest), or None."""
    env = os.environ.get('BOARD_ASKS_TRANSCRIPT')
    if env:
        return Path(os.path.expanduser(env))
    if not session or session == 'unknown' or not re.fullmatch(r'[0-9a-f-]{8,64}', session):
        return None
    import glob
    hits = glob.glob(os.path.expanduser(f'~/.claude*/projects/*/{session}.jsonl'))
    return Path(max(hits, key=os.path.getmtime)) if hits else None


def _denied_seen(session, denied):
    """True = the start of `denied` is in a tool result of the asking session's transcript (the guard's own refusal was
    copied), False = the transcript was read and the text is absent (a paraphrase, or something that happened in another
    window), None = no transcript to read. Measured: a conductor wrote its own account ("the reviewer did not approve")
    into --denied, and the validator's "no ruling needed" was overridden by it."""
    t = _session_transcript(session)
    if t is None or not t.is_file():
        return None
    want = _norm(denied)[:40]
    if not want:
        return False
    try:
        with open(t, encoding='utf-8', errors='replace') as f:
            for line in f:
                if '"tool_result"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                content = (rec.get('message') or {}).get('content')
                for c in content if isinstance(content, list) else []:
                    if not (isinstance(c, dict) and c.get('type') == 'tool_result'):
                        continue
                    body = c.get('content')
                    text = body if isinstance(body, str) else ' '.join(
                        x.get('text', '') for x in body or [] if isinstance(x, dict))
                    if want in _norm(text):
                        return True
    except OSError:
        return None
    return False


REVIEW_GATED = ('choice', 'protected', 'rule', 'outbound')   # grounds a reviewer's accept classifies (policy and fact are not)
ORIGIN_KEYS = ('request:', 'todo:', 'plan:', 'session:')     # keys that name where a question came from
REVIEW_WINDOW_H = 24


def _request_file(root, request_id):
    if not root or not request_id:
        return None
    hits = list(Path(root).expanduser().glob(f'events/*/*/*--{request_id}.json'))
    return hits[0] if hits else None


def _request_events(root, request_id):
    f = _request_file(root, request_id)
    out = []
    for g in f.parent.glob('*.json') if f else ():
        with contextlib.suppress(OSError, ValueError):
            e = json.loads(g.read_text(encoding='utf-8'))
            if e.get('request_id') == request_id:
                out.append(e)
    return out


def _review_classes(root, request_id):
    """The owner-ruling classes the reviewer gave a request on this board: the `review-owner: <class>: …` lines of the
    latest accept and of the notes by which the same reviewer added one later (board_owner_classes.py). An empty set
    when there are none, or None when the request has no accept here."""
    import board
    lines = owner_classes.owner_lines(_request_events(root, request_id), request_id, board._native8)
    return None if lines is None else {x.split(':', 1)[0] for x in lines if ':' in x}


def _reclassify_command(root, request_id, ground):
    """The one command by which the reviewer that accepted a request adds a question for the owner (shown in the refusal)."""
    events = _request_events(root, request_id)
    actor = (owner_classes.last_accept(events, request_id) or {}).get('actor') or {}
    project = next((e['project'].get('key') for e in events if isinstance(e.get('project'), dict)), '') or '<project>'
    return (f"python3 {shlex.quote(str(HERE / 'board.py'))} note --root {shlex.quote(str(Path(root).expanduser().resolve()))}"
            f" --agent {actor.get('agent', 'claude')} --session {actor.get('session_id', '<検収係の役 id>')}"
            f" --session-name '<窓の id の頭 8 字> (<model>)' --policy ordinary --project {project} --request {request_id}"
            f" --owner-ruling '{ground}: <本人に回す問い>' --summary '<受け取りの票に書き落とした訳>'")


def _recent_reviewed(root, me, hours=REVIEW_WINDOW_H):
    """Request ids posted by this session whose accept (by a reviewer's form) is newer than `hours` on this board."""
    if not root or not me or me == 'unknown':
        return []
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime('%Y%m%dT%H%M%SZ')
    out = []
    for g in Path(root).expanduser().glob('events/*/*/*.json'):
        if g.name[:16] < cutoff:
            continue
        with contextlib.suppress(OSError, ValueError):
            e = json.loads(g.read_text(encoding='utf-8'))
            if e.get('kind') != 'accept' or 'review-' not in str(e.get('details') or ''):
                continue
            rid = e.get('request_id') or ''
            req = next(iter(g.parent.glob(f'*--{rid}.json')), None) if rid else None   # same thread dir (a board-wide glob per accept took seconds)
            if req is None:
                continue
            actor = json.loads(req.read_text(encoding='utf-8')).get('actor') or {}
            if any(_same_session(x, me) for x in _ids_of(actor, actor.get('task'))):
                out.append(rid)
    return out


def _draft_present(evidence):
    """(ok, message) for an outbound ask's evidence: the draft file (`<repo>@worktree:<path>`, `<repo>@<commit>:<path>` or
    `<repo>@candidate=<absolute path>:<path>`) exists. Its change is not judged (an outbound ask approves a send)."""
    repo, sep, rest = (evidence or '').partition('@')
    rev, sep2, rel = rest.partition(':')
    if not (sep and sep2 and repo and rel):
        return False, ('在りかの形が読めない (<repo>@worktree:<path> / <repo>@<commit>:<path> /'
                       ' <repo>@candidate=<全文の絶対 path>:<path>)')
    if rev.startswith('candidate='):
        ok = Path(os.path.expanduser(rev.split('=', 1)[1])).is_file()
    elif rev == 'worktree':
        ok = (Path(repo) / rel).is_file()
    else:
        try:
            ok = subprocess.run(['git', '-C', repo, 'cat-file', '-e', f'{rev}:{rel}'], capture_output=True,
                                timeout=VALIDATOR_TIMEOUT).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
    if not ok:
        return False, f'在りかの下書きの file が無い ({evidence[:160]}。 下書きの file を指して立て直す)'
    return True, '外への発信の在りかは下書きの file として受けた (変更の裁定の要否は判定しない)'


def gate(ground, evidence=None, *, applied=False, validator=None, session=None, denied='', root=None):
    """(ok, message). ok=False = do not ask; the message says why and what to do instead. A change named by evidence is
    judged whatever the ground (a rule change asked under another ground passes the same validator). The asking session
    goes to the validator (the write-time guard's refusal net reads that session). `denied` = the reason the write-time
    guard gave when it stopped this very change: the validator's "no ruling needed" then does not refuse the ask (the two
    disagree only where the validator cannot see what the guard saw), and the reason is kept on the ask."""
    if ground not in GROUNDS:
        return False, f'裁定が要る理由が無い・一覧に無い ({ground!r})。 理由 = {", ".join(GROUNDS)}。 どれでもなければ問わずに決めて報告する'
    if not evidence:
        if ground in JUDGED:
            return False, (f'理由 {ground} には変更の在りか (--evidence <repo>@<commit>:<path> か <repo>@worktree:<path>、 当てる前の候補なら <repo>@candidate=<候補の全文の絶対 path>:<path>) が要る'
                           ' (裁定の要否を機械で判定するため)')
        return True, ''
    evidence, err = _resolve_evidence(evidence, root)
    if err:
        return False, err
    if ground == 'outbound':
        # 外への発信の承認は file の変更の裁定でなく送信の承認 = 判定の道具 (その変更に本人の裁定が要るか) に回さない。 在りかは
        # 下書きの file として受け、 在るかだけを確かめる (実測: メールの下書き・受信の記録・TODO を在りかに置いた送信の承認の問いが
        # 「本人の裁定の要らない変更」 と読まれて断られ続けた。 判定の道具は問いを断る側の網なので、 外しても承認の抜け道にならない)
        return _draft_present(evidence)
    kind = ground if ground in JUDGED else ('protected' if re.search(r'\.tex$', evidence) else 'rule')
    v = Path(validator) if validator else _validator()
    if not v.exists():
        return True, f'⚠️ 判定の道具が無い ({v}) = 裁定の要否を確かめずに立てた'
    args = ([sys.executable, str(v), '--ground', kind, '--evidence', evidence] + (['--applied'] if applied else [])
            + (['--session', session] if session and session != 'unknown' else []))
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=VALIDATOR_TIMEOUT)
        res = json.loads((p.stdout or '').strip().splitlines()[-1] if (p.stdout or '').strip() else '{}')
    except (subprocess.TimeoutExpired, ValueError, OSError) as e:
        return True, f'⚠️ 判定の道具が答えない ({e.__class__.__name__}) = 裁定の要否を確かめずに立てた'
    if res.get('error'):
        return False, f'変更の在りかを判定できない: {res["error"]} (在りかを直して立て直す)'
    if 'ok' not in res:
        return True, f'⚠️ 判定の道具の出力が読めない = 裁定の要否を確かめずに立てた ({(p.stderr or "")[:200]})'
    ok, msg = bool(res['ok']), str(res.get('message') or '')
    if not ok and denied:
        seen = _denied_seen(session, denied)
        if seen is False:
            return False, ('--denied は、 この窓で書く時の守りが止めたときの理由をそのまま写す欄 (この窓の会話記録の tool の結果に'
                           ' 無い文 = 言い換えか、 別の窓で起きたこと)。 当てる前の候補の承認なら、 候補を在りかにして立て直す'
                           ' (--evidence <repo>@candidate=<候補の全文の絶対 path>:<path> = 判定の道具が候補の中身で判定する)')
        warn = '' if seen else ' ⚠️ --denied を会話記録と照らせなかった (この窓の会話記録が見つからない)'
        return True, f'書く時の守りが止めた: {denied[:300]} (判定の道具は「要らない」: {msg[:160]}){warn}'
    if not ok:
        msg += ' (当てた時に書く時の守りが止めたら、 止めた理由を --denied \'<理由>\' に写して立て直す)'
    return ok, msg


def _ids_of(addr, task=''):
    """A board address's session id and the 8-hex native ids kept in its task field (a post made under a role id)."""
    ids = [(addr or {}).get('session_id') or '']
    ids += re.findall(r'(?<![0-9a-f])[0-9a-f]{8}(?![0-9a-f])', str(task or ''))
    return [i for i in ids if i]


DIALOGUE_LINE = 'worker-kind: dialogue'   # board.py の同名の行 = request --dialogue (研究の対話係の依頼) の details に書く印


def _request_parties(root, request_id):
    """(authors, workers, dialogue) of a request on this board or a board beside it, or None when its event cannot be
    found. authors = the session that posted it; workers = its assignee, sessions it was handed over to as assignee, and
    the sessions that claimed it (each with the native ids in the task field); dialogue = the request is a research
    dialogue window's (its details carry DIALOGUE_LINE)."""
    if not root or not request_id:
        return None
    root = Path(root).expanduser()
    roots = [root]
    with contextlib.suppress(Exception):
        sys.path.insert(0, str(HERE))
        import board_config as bc
        roots += [b['root'] for b in bc.discover(root.parent) if Path(b['root']).resolve() != root.resolve()]
    for f in [f for r in roots for f in Path(r).glob(f'events/*/*/*--{request_id}.json')]:
        with contextlib.suppress(OSError, ValueError):
            ev = json.loads(f.read_text(encoding='utf-8'))
            if ev.get('kind') != 'request':
                continue
            actor = ev.get('actor') or {}
            authors = _ids_of(actor, actor.get('task'))
            workers = _ids_of(ev.get('assignee'))
            for g in f.parent.glob('*.json'):
                with contextlib.suppress(OSError, ValueError):
                    e = json.loads(g.read_text(encoding='utf-8'))
                    if e.get('request_id') != request_id:
                        continue
                    if e.get('kind') == 'claim':
                        workers += _ids_of(e.get('actor'), (e.get('actor') or {}).get('task'))
                    elif e.get('kind') == 'handover' and e.get('handover_role') == 'assignee':
                        workers += _ids_of(e.get('target'))
            return authors, workers, DIALOGUE_LINE in str(ev.get('details') or '').splitlines()
    return None


def _request_authors(root, request_id):
    """Ids that stand for the session that posted this request ([] when it cannot be read here)."""
    parties = _request_parties(root, request_id)
    return parties[0] if parties else []


def _same_session(a, b):
    a, b = a or '', b or ''
    return bool(a) and bool(b) and (a == b or a[:8] == b[:8])


def _norm(t):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', t or ''))


# ---------- what the question is about / the prior record ----------

def about_problem(about, text=''):
    """'' when `about` can stand first in the owner's block: one sentence that says where the matter came from (who,
    when, which case), without file names, paths, flags, English identifiers, commit heads or question labels."""
    a = (about or '').strip()
    if not a:
        return ('何の話か (--about) が要る = どこから来た話か (誰・いつ・何の件) の 1 文。 本人はこの 1 文を最初に読み、'
                ' 次に「変えると何が変わるか」 (--effect)、 最後に問い (--text) を読む')
    if len(a) > MAX_ABOUT:
        return f'何の話か (--about) は 1 文 ({MAX_ABOUT} 字まで、 今 {len(a)} 字)'
    if len([s for s in re.split(r'[。！？!?]', unquoted(a)) if s.strip()]) > 1:   # a full stop inside a quote ends no sentence here
        return '何の話か (--about) は 1 文 (句点で 2 文以上に分かれている)'
    if text and _norm(a) == _norm(text):
        return '何の話か (--about) が問いの文と同じ = どこから来た話かを書く (問いは --text)'
    for rx, what in ABOUT_WORKSIDE:
        m = next((x for x in rx.finditer(a) if x.group(0) not in ABOUT_EVERYDAY
                  and not (what == '問いの印' and ABOUT_NUMBERED.search(a[:x.start()]))), None)
        if m:
            return (f'何の話か (--about) に作業側の語 ({what}「{m.group(0)}」) がある = 本人の語で、 相手・時期・件の名で書く'
                    ' (file の名・path・英語の識別子・commit の頭・問いの印は書かない)')
    return ''


def prior_problem(ground, prior, terms):
    """'' when an ask on a PRIOR_GROUNDS ground carries its prior record: the words searched and one line of the
    earlier decisions, amounts and promises with where they are (or "無し (見た範囲 = …)")."""
    if ground not in PRIOR_GROUNDS:
        return ''
    terms = [t for t in (terms or []) if (t or '').strip()]
    p = (prior or '').strip()
    if not terms or not p:
        return (f'理由 {ground} の問いには前の記録が要る: 同じ件の主題の語で記録を 1 回引き (--prior-term <語>、 複数可)、'
                ' 前の決定 (誰の発言か・日付)・前の見積の額・相手との約束を出どころつきで 1 行に (--prior)。'
                ' 推す答えが前の決定を変えるならそう書く。 無ければ --prior \'無し (見た範囲 = …)\'')
    if len(p) > MAX_TEXT:
        return f'前の記録 (--prior) は 1 行 ({MAX_TEXT} 字まで、 今 {len(p)} 字)'
    if PRIOR_NONE_RE.match(p) and '範囲' not in p:
        return '前の記録が無いときは見た範囲を書く (--prior \'無し (見た範囲 = …)\')'
    return ''


def prior_search(root, terms):
    """Run the board's prior-record search (board.json `ask_prior_search`) with the searched words.
    -> {configured, ok, hits, weighty, lines, note}. Fail-open: no board.json, no field, a missing script, an error or a
    timeout leaves the ask as it is, with a note for the asking side (the owner's block does not show it)."""
    out = {'configured': False, 'ok': False, 'hits': None, 'weighty': 0, 'lines': [], 'note': ''}
    if not root:
        out['note'] = '掲示板の root が渡されず前の記録の検索を回していない = 引いた語だけを残した'
        return out
    try:
        sys.path.insert(0, str(HERE))
        import board_config as bc
        cfg = bc.load(root)
    except Exception as exc:   # not a board / locked / bad JSON
        out['note'] = f'掲示板の設定を読めず前の記録の検索を回していない ({type(exc).__name__})'
        return out
    spec = cfg.get('ask_prior_search')
    if not spec or cfg.get('audience') != 'owner':
        out['note'] = 'この掲示板は前の記録の検索 (board.json の ask_prior_search) を名指していない = 引いた語だけを残した'
        return out
    out['configured'] = True
    cmd = list(spec.get('command') or [])
    rootp = Path(root).expanduser().resolve()
    script = rootp / cmd[0]
    if not script.is_file():
        out['note'] = f'前の記録の検索の script が無い ({script}) = 検索を回していない'
        return out
    argv = ([sys.executable] if script.suffix == '.py' else []) + [str(script), *cmd[1:], *terms]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=PRIOR_SEARCH_TIMEOUT, cwd=str(rootp))
    except (OSError, subprocess.TimeoutExpired) as exc:
        out['note'] = f'前の記録の検索を回せなかった ({type(exc).__name__}) = 当たりを見ていない'
        return out
    if p.returncode not in (0, 1):
        out['note'] = f'前の記録の検索が exit {p.returncode} で終わった = 当たりを見ていない'
        return out
    hit_re = re.compile(spec.get('hit_line') or PRIOR_HIT_DEFAULT)
    lines = (p.stdout or '').splitlines()
    hits = [ln for ln in lines if hit_re.search(ln)]
    out.update(ok=True, hits=len(hits), weighty=sum(1 for ln in hits if PRIOR_WEIGHTY_RE.search(ln)),
               lines=mask_prior_lines(hits[:PRIOR_SHOW_LINES], rootp))
    return out


def _crypt_or_unknown(path, cwd):
    """True when `path` is filtered by git-crypt, or when that cannot be decided (no such file, outside a work tree, git
    fails): fail closed, as #decrypted-echo asks of every tool that shows sample lines."""
    p = Path(path)
    if not p.is_absolute():
        p = Path(cwd) / p
    if not p.is_file():
        return True
    try:
        r = subprocess.run(['git', '-C', str(p.parent), 'check-attr', 'filter', '--', p.name],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return r.returncode != 0 or 'git-crypt' in (r.stdout or '')


def mask_prior_lines(lines, cwd):
    """The hit lines to show: a line from a plain file as it is, else "path:line:" and PRIOR_MASKED (see above)."""
    cache, out = {}, []
    for ln in lines:
        m = PRIOR_HIT_PARTS.match(ln)
        if not m:
            out.append(PRIOR_MASKED_SHAPE)
            continue
        if m.group(1) not in cache:
            cache[m.group(1)] = _crypt_or_unknown(m.group(1), cwd)
        out.append(f'{m.group(0)} {PRIOR_MASKED}' if cache[m.group(1)] else ln)
    return out


def prior_premise_note(prior):
    """'' unless the prior record names something (not "none") without a word for the premise of the earlier decision.
    A warning only, the ask still stands (claude-config conventions/actor-attribution.md 17 and #premise-before-rank:
    an earlier decision is listed with its reason and whether that reason still holds; stopping would fill the field
    with a token "premise: still holds", so the count is watched first)."""
    p = (prior or '').strip()
    if not p or PRIOR_NONE_RE.match(p) or PRIOR_PREMISE_RE.search(p):
        return ''
    return ('⚠️ 前の記録に前の決定があるなら、 その理由 (前提) と今も成り立つかを 1 句添える'
            ' (--label <その印> --reword で --prior に「前提 = …、 今も成り立つ / 成り立たない / 確かめられない」)。'
            ' 額・約束だけなら要らない。 警告だけで、 問いは立てた')


def prior_note(prior, found):
    """The asking side's line after the search (stderr / JSON, not the owner's block)."""
    premise = prior_premise_note(prior)
    if not found.get('ok'):
        base = found.get('note') or ''
    elif found['weighty'] and PRIOR_NONE_RE.match(prior or ''):
        base = (f'⚠️ 前の記録を「無し」 としたが、 当たり {found["hits"]} 行のうち {found["weighty"]} 行に額・決定の語がある ='
                ' 当たりを読み、 前の決定・額・約束なら問いを --label <その印> --reword で言い直して --prior に書く')
    else:
        base = f'前の記録の検索: 当たり {found["hits"]} 行 (額・決定の語のある行 {found["weighty"]})'
    return ' '.join(x for x in (base, premise) if x)


# ---------- operations ----------

def _me(session):
    return session or os.environ.get('CLAUDE_CODE_SESSION_ID') or os.environ.get('CODEX_THREAD_ID') or 'unknown'


# ---------- asks that apply a candidate to a protected file (CONTRACT.md#approval-asks) ----------
#
# The write-time guard records the owner's answer as the approval of a candidate only when the reply before the answer
# shows the file's name and the head of the candidate's SHA-256. Measured: answers could not be
# recorded (no name and value, values typed under a ground the Stop check does not watch, a re-listing that dropped
# them, a question outside the ledger) and the owner answered each of them again. So the tool reads the candidates and
# writes the names and values; a question with no candidate yet is refused before the owner sees it.

# 当てる・差し替える・適用する = 候補を当てる語。 入れる・足す・直す … は、 候補の話だと分かるときだけ当てる形に数える
_APPLY = r'(?:当て|差し替え|差しかえ|適用し?)'
_PUT = r'(?:入れ|足し?|直し?|書き換え|置き換え|反映し?|加え|変え)'
_MAY = r'(?:て(?:も)?(?:よい|良い|いい|よろしい)(?:です)?か|(?:す|る|ます|します|する)か(?![らたもなし]))'
APPLY_PRED = re.compile(_APPLY + _MAY)
PUT_PRED = re.compile(_PUT + _MAY)
APPLY_WORD = re.compile(r'(?<!割り)(?<!引き)(?:当てる|当てて|当てます|差し替え)')
# what makes such a predicate a question about a protected file's candidate ("声の大きさを揃える処理を当てるか" is not one)
APPLY_CONTEXT = re.compile(r'候補|SHA-?256|守りの道具|守られた|保護された|規則の文書|(?:CLAUDE|AGENTS)\.md|settings[\w.-]*\.json'
                           r'|配線|\bhooks?\b|\bguard\b', re.I)
# a manuscript's protected part may be shown as a table of edits instead of a value (agent-rule-ownership.md
# #owner-answer-in-another-window 4 b), so a question about one without a candidate is left as it is
MANUSCRIPT = re.compile(r'原稿(?:に|の|を)|\.tex(?![A-Za-z])')
# "この窓で当ててよいか": the phrase an owner's window reads as the permission to apply there; the verb follows it closely
HERE_FORM = re.compile(r'(?:この窓|ここ)(?:の中)?で(?!は)[^。？?\n、を]{0,12}?(?:' + _APPLY[3:-1] + '|' + _PUT[3:-1] + ')')
HERE_EITHER = re.compile(r'それとも|または|worker|ワーカー|子の窓|別の窓', re.I)
# a value typed for a file or a candidate (not a window's or a commit's id elsewhere in the sentence)
TYPED_VALUE = re.compile(r'(?:SHA-?256(?:\s*の頭)?\s*(?:は|=|＝|:|：)?\s*|候補(?:の(?:頭|全文|SHA-?256)(?:の頭)?)?\s*(?:は|=|＝|:|：)?\s*'
                         r'|[\w-]\.(?:py|sh|md|json|ya?ml|toml|tex|rules|conf)\s*(?:[(（]\s*)?(?:=|＝|:|：)?\s*)([0-9a-f]{8,64})(?![0-9A-Za-z])')
APPROVAL_HEAD_LINE = 'edit-approval: 1'      # board.py approve-edit: a reviewer's approval of one candidate
JUDGE_WORKERS = 6


def _shas(a):
    """The candidates an ask names, as a comparable set (empty for an ask that applies nothing)."""
    return {f"{f.get('repo')}/{f.get('path')}@{f.get('sha')}" for f in (a.get('files') or []) if isinstance(f, dict)}


def approval_need(a):
    """(file names, SHA-256 heads) an approval ask's reply must show: the tool's own list, else the ones typed in the text
    (an ask made before the tool wrote them)."""
    files = [f for f in (a.get('files') or []) if isinstance(f, dict)]
    if files:
        return (list(dict.fromkeys(os.path.basename(str(f.get('path') or '')) for f in files)),
                [str(f.get('sha') or '')[:12] for f in files])
    return approval_parts(a.get('text', ''))


def apply_form(text, live=False):
    """Whether the question asks to apply a candidate. `live` = the request it names has candidates waiting."""
    t = unquoted(text or '')
    ctx = bool(APPLY_CONTEXT.search(t)) or bool(approval_parts(t)[1])
    if APPLY_PRED.search(t):
        return ctx or live
    if not PUT_PRED.search(t):
        return False
    if APPLY_WORD.search(t) and ctx:
        return True          # "守りの道具 2 つを直してよいですか (… の後に当てる)": the answer would be used to apply
    return bool(re.search(r'候補|SHA-?256', t)) or bool(approval_parts(t)[1]) or (live and bool(re.search('入れ' + _MAY, t)))


def _bases(root):
    """Directories that may hold the repositories a candidate's flat name begins with: the board root's parents."""
    if not root:
        return [Path.cwd()]
    r = Path(root).expanduser().resolve()
    return list(r.parents)[:3] or [r]


def request_candidates(root, request_id):
    """([(repo dir, path, candidate file)], SHA-256 values a reviewer already approved, why there is none) of the latest
    submission of a request on this board that still stands (not sent back since)."""
    f = _request_file(root, request_id)
    if f is None:
        return [], set(), f'依頼 {request_id} の event が手元の掲示板に無い'
    evs = bcand.thread_events(f.parent, request_id)
    last = next((i for i in range(len(evs) - 1, -1, -1) if evs[i].get('kind') == 'submit'), None)
    if last is None:
        return [], set(), 'この依頼には提出がまだ無い'
    if any(e.get('kind') in ('revise', 'abandoned') for e in evs[last + 1:]):
        return [], set(), 'この依頼の最後の提出は差し戻されている (直した候補の提出がまだ無い)'
    out = bcand.candidates(evs[last].get('deliverables'), _bases(root))
    ok = {m.group(1) for e in evs[last + 1:] if (e.get('details') or '').startswith(APPROVAL_HEAD_LINE)
          for m in [re.search(r'^candidate-sha256: ([0-9a-f]{64})$', e['details'], re.M)] if m}
    return out, ok, '' if out else '最後の提出に候補の全文 (`<repo>__<dir>__<file>` の名の file) が無い'


def _candidate_args(given, bases):
    """--candidate values -> [(repo dir, path, file)]: `<repo>:<path>=<file>`, or a file with a flat name."""
    out = []
    for g in given:
        head, sep, cand = g.partition('=')
        repo, sep2, rel = head.partition(':')
        if sep and sep2 and repo and rel:
            p = Path(os.path.expanduser(cand))
            base = Path(os.path.expanduser(repo)) if os.path.isabs(os.path.expanduser(repo)) else \
                next((b / repo for b in bases if (b / repo / '.git').exists()), None)
            hit = (base, rel.lstrip('/')) if base is not None else None
        else:
            p = Path(os.path.expanduser(g))
            hit = bcand.flat_target(p.name, bases)
        if hit is None or not p.is_absolute() or not p.is_file():
            raise ValueError(f'--candidate「{g[:160]}」 は <repo>:<repo の中の path>=<候補の全文の絶対 path> か、'
                             ' `<repo>__<dir>__<file>` の名の候補の絶対 path')
        out.append((hit[0], hit[1], p))
    return out


def _text_of(p):
    """A file's text with newlines unified, as the guard reads a candidate (None when it is not UTF-8 text)."""
    try:
        return Path(p).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None


def _judge_candidate(v, repo, rel, cand, session):
    """The validator's answer about one candidate ({} when it cannot judge: the file then stays in the question)."""
    if not v.exists():
        return {}
    args = [sys.executable, str(v), '--ground', 'rule', '--evidence', f'{repo}@candidate={cand}:{rel}']
    args += ['--session', session] if session and session != 'unknown' else []
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=VALIDATOR_TIMEOUT)
        d = json.loads((p.stdout or '').strip().splitlines()[-1])
        return d if isinstance(d, dict) else {}
    except (subprocess.TimeoutExpired, ValueError, OSError, IndexError):
        return {}


NO_CANDIDATE = ('当てる候補が見つからない ({why})。 この形のまま答えをもらっても、 守りの道具は承認として受けない (本人が最後に話してから後の返事の'
                ' どれか 1 つに、 file の名と候補の SHA-256 の頭が要る = 本人がもう 1 度答えることになる)。 次のどれかにする: (1) 候補ができてから 1 回で'
                ' 問う = --key request:<依頼の id> (提出の候補を道具が読む) か --candidate <repo>:<path>=<候補の全文の絶対 path> /'
                ' (2) 候補の前に形を決めてもらう = --ground policy で「〜の形に直す方針でよいですか」 と聞く (当てる・差し替えると'
                '書かない。 その答えは候補を当てる承認には使えない) / (3) 守られた file を当てる話でない = --not-apply \'<何の話か>\'')


def approval_item(root, it, st=None, session=None, validator=None):
    """(item, refusal). An ask that applies a candidate gets its files, values, ground, evidence and in-window phrase from
    the candidates themselves; any other ask comes back as it is. An ask whose earlier wording carried files keeps them
    under a reword (the new text may not repeat the verb)."""
    text = (it.get('text') or '').strip()
    if it.get('ground') == 'outbound' or (it.get('not_apply') or '').strip():
        return it, ''
    old = (st or {}).get(it.get('target') or '') or {}
    keys = [k for k in (it.get('keys') or old.get('keys') or []) if k]
    if it.get('reword') and not old:
        old = next((a for a in (st or {}).values() if a.get('status') == 'open' and keys and set(keys) & set(a.get('keys') or [])), {})
    bases = _bases(root)
    rid = next((k.split(':', 1)[1].split('#', 1)[0].split(':', 1)[0] for k in keys if k.startswith('request:')), '')
    evidence = it.get('evidence') or ''
    cands, approved, why = [], set(), '依頼の key も --candidate も無い'
    try:
        cands = _candidate_args(it.get('candidates') or [], bases)
    except ValueError as e:
        return it, str(e)
    if not cands and rid:
        cands, approved, why = request_candidates(root, rid)
    live = bool(cands)
    if not cands and (m := re.fullmatch(r'(.+?)@candidate=(.+):([^:]+)', evidence)):
        resolved, err = _resolve_evidence(evidence, root)
        if not err:
            m = re.fullmatch(r'(.+?)@candidate=(.+):([^:]+)', resolved)
            cands = [(Path(m.group(1)), m.group(3), Path(os.path.expanduser(m.group(2))))]
    if not cands and old.get('files'):
        cands = [(next((b / f['repo'] for b in bases if (b / f['repo'] / '.git').exists()), bases[0] / f['repo']), f['path'],
                  Path(f['candidate'])) for f in old['files'] if Path(str(f.get('candidate') or '')).is_file()]
    if not (it.get('candidates') or old.get('files') or apply_form(text, live)):
        return it, ''
    if not cands:
        if MANUSCRIPT.search(unquoted(text)) or evidence.endswith('.tex'):
            return it, ''
        return it, NO_CANDIDATE.format(why=why)
    v = Path(validator) if validator else _validator()
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(JUDGE_WORKERS) as ex:
        verdicts = list(ex.map(lambda c: _judge_candidate(v, *c, session), cands))
    files, free, reviewed, landed, unread = [], [], [], [], []
    for (repo, rel, cand), d in zip(cands, verdicts):
        name, body = f'{repo.name}/{rel}', _text_of(cand)
        if body is None:
            unread.append(name)
            continue
        sha = hashlib.sha256(body.encode('utf-8')).hexdigest()
        if _text_of(repo / rel) == body:
            landed.append(name)
        elif sha in approved:
            reviewed.append(name)
        elif d.get('ok') is False and not it.get('denied'):
            free.append(name)
        else:
            files.append({'repo': repo.name, 'path': rel, 'sha': sha, 'candidate': str(cand),
                          'own_window': d.get('own_window') is True, '_evidence': f'{repo}@candidate={cand}:{rel}'})
    side = [s for s in (free and '本人の裁定の要らない file (問わずに当てる): ' + '・'.join(free),
                        reviewed and '検収係が承認した file (その承認で当てる): ' + '・'.join(reviewed),
                        landed and 'もう当たっている file: ' + '・'.join(landed),
                        unread and '⚠️ text として読めない候補 (問いに入れていない): ' + '・'.join(unread)) if s]
    if not files:
        return it, ('本人に当ててよいかを問う file が残らない。 ' + ' / '.join(side)
                    + (' / この窓の書く時の守りがその file を止めたのなら、 止めた窓でだけ、 止めた理由を --denied \'<理由>\' に写して'
                       '立て直せる (別の窓では使えない = 止められた窓で聞く)' if free else ''))
    # a value typed in the text must be one of the candidates (measured: a question named two files and gave the
    # evidence of one)
    typed = TYPED_VALUE.findall(unicodedata.normalize('NFKC', text))
    stray = [h for h in typed if not any(f['sha'].startswith(h) for f in files)]
    if stray:
        return it, (f'文に書いた値 {" ".join(stray[:3])} が、 どの候補の SHA-256 とも合わない (候補 = '
                    + '、 '.join(f"{f['repo']}/{f['path']} {f['sha'][:12]}" for f in files)
                    + ')。 値は道具が問いに入れるので、 文には書かない。 ほかの file も当てるなら --candidate に足す')
    if it.get('candidates'):
        # the candidate's own directory holds another file that is not in the question (measured: the answer covered the
        # tool and not its test, and the owner answered once more)
        known = {Path(c).resolve() for _, _, c in cands}
        near = sorted({x.name for _, _, c in cands for x in c.parent.iterdir()
                       if x.is_file() and x.resolve() not in known and not x.name.startswith('.')})
        if near and len(near) <= 12:
            side.append('⚠️ 候補の置き場に、 この問いに入っていない file がある (同じ答えで当てるなら --candidate に足して --reword): '
                        + '・'.join(near))
    own = [f for f in files if f['own_window']]
    if own and not HERE_FORM.search(unquoted(text)):
        names = '・'.join(dict.fromkeys(os.path.basename(f['path']) for f in own))
        text = text.rstrip('。？? 　') + (f'。 そのうち {names} は、 この窓で当ててよいですか' if len(own) < len(files) else
                                        f'。 {names} は、 この窓で当ててよいですか')
    if own and HERE_EITHER.search(unquoted(text)):
        return it, ('この窓でしか当てられない file (' + '・'.join(f"{f['repo']}/{f['path']}" for f in own) + ') があるのに、 文に「worker」'
                    '「別の窓」 の類の語がある = 「この窓で当ててよい」 という答えと読めなくなる。 だれが当てるかを文から外して立て直す')
    ground = it.get('ground') if it.get('ground') in JUDGED else (
        'protected' if all(f['path'].endswith('.tex') for f in files) else 'rule')
    if it.get('ground') not in (ground, None, ''):
        side.append(f'理由を {it.get("ground")} から {ground} に替えた (候補を当てる承認の問い)')
    first = files[0]['_evidence']
    return dict(it, text=text, ground=ground, evidence=first, approval_note=' / '.join(side),
                files=[{k: x for k, x in f.items() if not k.startswith('_')} for f in files]), ''


REWORD_LABEL_ONLY = re.compile(r'\s*〔?(?:問\s*)?([A-Z]\d{1,5})〕?\s*')


def _reword_target(st, it, keys, same, mine):
    """The open ask a reword names, or a refusal message. A reword names its ask by the same key (`same`) or by its
    label (`target`): an ask without a key can be reworded only by its label (measured: a reword on asks without a key
    made a new label each time and left the earlier ask open). Returns (ask or None, message or '')."""
    target = (it.get('target') or '').strip()
    if not target:
        if same is not None or not it.get('reword'):
            return same, ''
        m = REWORD_LABEL_ONLY.fullmatch(unicodedata.normalize('NFKC', it['reword']))
        lb = m.group(1) if m else ''
        if lb and st.get(lb, {}).get('status') == 'open':
            return None, (f'--reword の値は「何を変えたか」 で、 印ではない。 {lb} を言い直すなら'
                          f' --label {lb} --reword \'<何を変えたか>\' で打ち直す (新しい印は立てていない)')
        return None, ('言い直す開いた問いが見つからない (--key が無いか、 その key の開いた問いが無い)。'
                      ' --label <言い直す問いの印> --reword \'<何を変えたか>\' で名指す (key のある問いは同じ --key でもよい)。'
                      ' 新しい問いなら --reword を外す (新しい印は立てていない)')
    if not it.get('reword'):
        return None, 'ask の --label は、 言い直す問いを名指すときだけ --reword \'<何を変えたか>\' と一緒に使う'
    named = st.get(target)
    if named is None or named['status'] != 'open':
        return None, (f'名指した問い {target} は開いていない (無い・答え済み・取り下げ済み)。'
                      ' 新しい問いなら --label と --reword を外して立てる')
    if mine is not None and target not in mine:
        return None, f'{target} はこの窓が立てた・出した問いでない。 言い直しは、 その問いを出した窓がする'
    if same is not None and same['label'] != target:
        return None, f'--key の開いた問いは {same["label"]}、 --label は {target} で食い違う。 言い直す問いを 1 つに決める'
    if keys and not set(keys) & set(named.get('keys') or []):
        return None, f'名指した問い {target} はその --key を持たない。 key を外すか、 その key の問いを名指す'
    return named, ''


def _split_key(st, taken):
    """`<key>#N` with the first N (2, 3, …) that no question in the ledger holds, for the key `taken` an earlier question
    already holds = the documented way to ask a second question out of the same request or TODO."""
    used = {k for a in st.values() for k in (a.get('keys') or [])}
    base = re.sub(r'#\d+$', '', taken)
    n = 2
    while f'{base}#{n}' in used:
        n += 1
    return f'{base}#{n}'


def _decide(root, st, it, me, mine=None):
    """What to do with one item before the gate: (status, payload). status = answered-before | reused | refused | ask.
    mine = labels this session made or showed (a reword by label names only one of these; None = not checked)."""
    text = (it.get('text') or '').strip()[:MAX_TEXT]
    keys = [k for k in (it.get('keys') or []) if k]
    prior = [a for a in st.values() if a['status'] == 'answered' and keys and set(keys) & set(a.get('keys') or [])]
    if it.get('files'):
        # an approval is for the candidates it names: an answer given before, to the policy or to another candidate, is
        # not this question's answer, so the same request key does not stop it
        prior = [a for a in prior if _shas(a) == _shas(it)]
    if prior and not it.get('reask'):
        a = max(prior, key=lambda a: _last_settled(a).get('created_at', ''))
        ans = _last_settled(a)
        if _norm(a['text']) == _norm(text):
            return 'answered-before', {'status': 'answered-before', 'label': a['label'], 'text': a['text'], 'quote': ans.get('quote', ''),
                                       'message': ('同じ問い (同じ key・同じ文) に本人の答えが既にある = 問わずにその答えで進める。'
                                                   ' 状況が変わって問い直すなら --reask \'<何が変わったか>\'')}
        hit = next((k for k in keys if k in (a.get('keys') or [])), keys[0])
        # the way out goes first in the printed line (measured: a requester cut this refusal to its first
        # 160 characters, missed the key split, and the owner's action it meant to ask had no carrier after that)
        return 'refused', {'status': 'refused', 'text': text, 'label': a['label'], 'quote': ans.get('quote', ''),
                           'next': f"別の問いなら --key '{_split_key(st, hit)}' で立て直す (前提が変わった問い直しなら --reask)", 'message': (
            f'同じ key の前の問い 〔問 {a["label"]}〕 「{a["text"][:80]}」 に本人の答え「{ans.get("quote", "")[:120]}」 がある。'
            ' その答えで足りるなら問わずに進める。 別の問いなら key を問いごとに分ける (例: <key>#2)。'
            ' 前提が変わった問い直しなら --reask \'<何が変わったか>\'')}
    if it.get('ground') == 'policy':
        # One policy check per piece of work. It is refused only from a worker of that request: a worker's choices are
        # settled at the requester's review. The requester, a conductor that took over the requester's work, and the
        # reviewer may put it (measured: requiring the posting session refused a conductor's successor). A window
        # without a board request names its own work with session:<its id>.
        rids = [k.split(':', 1)[1] for k in keys if k.startswith('request:')]
        sids = [k.split(':', 1)[1] for k in keys if k.startswith('session:')]
        if not rids and not sids:
            return 'refused', {'status': 'refused', 'text': text, 'message': (
                '方針の確認の問いには、 掲示板の依頼の作業なら --key request:<依頼の id>、 掲示板の依頼の無い窓の作業なら'
                ' --key session:<この窓の session id> が要る (1 つの作業に 1 回だけ)')}
        if sids and not _same_session(sids[0], me):
            return 'refused', {'status': 'refused', 'text': text, 'message': (
                f'session:{sids[0][:24]} はこの窓の id でない。 方針の確認は、 その作業をしている窓が自分の id で立てる')}
        if rids:
            parties = _request_parties(root, rids[0])
            if not parties:
                return 'refused', {'status': 'refused', 'text': text, 'message': (
                    f'依頼 {rids[0]} の event を手元の掲示板 (--root と、 その隣の掲示板) で見つけられない ='
                    ' その依頼の worker かを確かめられない。 依頼の掲示板を最新にしてから立て直す')}
            authors, workers, dialogue = (tuple(parties) + (False,))[:3]
            # 研究の対話係の依頼 (request --dialogue) の worker は本人と直接話す窓 = 方針の確認も本人に立てる (実測: 対話係の窓が
            # 本人に方針を問うと Stop の網が台帳の印を求め、 台帳は worker からは立てないと断り、 問う口が無かった)
            if (not dialogue and any(_same_session(x, me) for x in workers)
                    and not any(_same_session(x, me) for x in authors)):
                return 'refused', {'status': 'refused', 'text': text, 'message': (
                    '方針の確認の問いは、 その依頼の worker (宛先・claim した session) からは立てない。'
                    ' 方針の中の選択は依頼元に submit して検収で決める (本人に立てない)')}
    same = next((a for a in st.values() if a['status'] == 'open' and keys and set(keys) & set(a.get('keys') or [])), None)
    same, why = _reword_target(st, it, keys, same, mine)
    if why:
        return 'refused', {'status': 'refused', 'text': text, 'message': why}
    if same:
        if _norm(same['text']) == _norm(text) and _shas(same) != _shas(it) and not it.get('reword'):
            return 'refused', {'status': 'refused', 'text': text, 'label': same['label'], 'message': (
                f'同じ文の承認の問い 〔問 {same["label"]}〕 が開いているが、 候補の中身が変わった = 前に見せた値への答えは使えない。'
                ' --reword \'候補を作り直した\' を付けて、 新しい値で出し直す')}
        if _norm(same['text']) == _norm(text) and not it.get('reword'):
            return 'reused', {'status': 'reused', 'label': same['label'], 'text': same['text'], 'recommend': same.get('recommend', ''),
                              'ground': same.get('ground', ''), 'about': same.get('about', ''), 'effect': same.get('effect', ''),
                              'prior': same.get('prior', ''), 'while_waiting': same.get('while_waiting', ''),
                              'files': same.get('files') or [],
                              'message': '同じ問い (同じ key・同じ文) が開いている = 新しく立てずにその印で問う'}
        if it.get('reword'):
            # the same question in other words keeps its label (measured: re-asking under a new label changed the
            # owner's handle for the same matter twice in one morning). A reword is shown to the owner again, so it
            # carries what the question is about and, on PRIOR_GROUNDS, the prior record (its own or the ask's)
            about = (it.get('about') or same.get('about') or '').strip()
            prior = (it.get('prior') or same.get('prior') or '').strip()
            terms = [t for t in (it.get('prior_terms') or same.get('prior_terms') or []) if t]
            waiting = (it.get('while_waiting') or same.get('while_waiting') or '').strip()
            effect = (it.get('effect') or same.get('effect') or '').strip()
            prob = (about_problem(about, text) or prior_problem(same.get('ground'), prior, terms)
                    or limits.limit_problem(same.get('ground'), text, effect, prior, terms, owner_names(root))
                    or limits.waiting_problem(same.get('ground'), waiting, about_problem)
                    or limits.stance_problem(same.get('ground'), text, prior, waiting))
            if prob:
                return 'refused', {'status': 'refused', 'text': text, 'label': same['label'], 'message': prob}
            return 'reworded', {'status': 'reworded', 'label': same['label'], 'text': text,
                                'ground': it['ground'] if it.get('files') else same.get('ground', ''),
                                'files': it.get('files') or [], 'approval_note': it.get('approval_note') or '',
                                'groupable': it.get('groupable') is True,
                                'evidence': it['evidence'] if it.get('files') else same.get('evidence'),
                                'denied': same.get('denied'), 'applied': same.get('applied'),
                                'recommend': (it.get('recommend') or same.get('recommend') or '').strip()[:MAX_TEXT],
                                'about': about, 'effect': effect[:MAX_TEXT],
                                'prior': prior, 'prior_terms': terms, 'while_waiting': waiting,
                                'reason': it['reword'], 'message': f'言い直した (同じ印のまま。 変えたこと: {it["reword"][:120]})'}
        hit = next((k for k in keys if k in (same.get('keys') or [])), keys[0])
        return 'refused', {'status': 'refused', 'text': text, 'label': same['label'],
                           'next': (f"別の問いなら --key '{_split_key(st, hit)}' で立て直す"
                                    " (同じ問いの言い直しなら --reword '<何を変えたか>')"), 'message': (
            f'同じ key の問い 「{same["text"][:80]}」 〔問 {same["label"]}〕 が開いている。'
            ' 同じ問いの言い直しなら --reword \'<何を変えたか>\' (同じ印のまま文を変える)。'
            ' 別の問いなら key を問いごとに分ける (例: <key>#2)')}
    if not text:
        return 'refused', {'status': 'refused', 'text': '', 'message': '問いの文が空'}
    if it.get('ground') in REVIEW_GATED and root:
        # A question that comes out of a reviewer's accept goes to the owner only when the reviewer classified it as the
        # owner's (`review-owner: <class>:`); what the reviewer decided (`review-decided:`) is not asked again. Measured:
        # a conductor re-asked as the owner's choice a question its reviewer had decided, and asked the owner to approve
        # files the reviewer had not classified as the owner's. Policy checks before implementation are not gated here.
        # `request:<id>#2` names a second question out of the same request (the documented way to split keys)
        rids = [k.split(':', 1)[1].split('#', 1)[0] for k in keys if k.startswith('request:')]
        if rids:
            classes = _review_classes(root, rids[0])
            if classes is not None and it['ground'] not in classes and not (it.get('files') and classes & set(JUDGED)):
                return 'refused', {'status': 'refused', 'text': text, 'message': (
                    f'依頼 {rids[0]} の検収係の受け取りは、 本人に回す問いとして {it["ground"]} を挙げていない'
                    f' (挙げたのは: {", ".join(sorted(classes)) or "なし"})。 検収係が決めた答え (受け取りの review-decided) で進める。'
                    ' 本人のものだったなら、 受け取った検収係に、 検収係の窓で次の 1 行を打ってもらう (ほかの窓が打っても、 この形でない'
                    ' note でも足りない。 閉じた依頼は受け取り直せない = CONTRACT.md#owner-reclassify):\n  '
                    + _reclassify_command(root, rids[0], it['ground']))}
        elif not any(k.startswith(ORIGIN_KEYS) for k in keys) and not (it.get('not_from_review') or '').strip():
            recent = _recent_reviewed(root, me)
            if recent:
                return 'refused', {'status': 'refused', 'text': text, 'message': (
                    f'この窓が出した依頼に、 最近 {REVIEW_WINDOW_H} 時間の検収係の受け取りがある (例: {recent[0]})。'
                    ' 検収係の受け取りから出す問いには --key request:<依頼 id> を付ける (受け取りが本人のものと分類した問いだけが立つ)。'
                    ' 受け取りから出したのでない問いなら、 どこから出たかの key (todo:<repo>:<id> / plan:<path>#<item> / session:<id>)'
                    ' か --not-from-review \'<1 行>\' を付ける')}
    prob = (about_problem(it.get('about'), text) or prior_problem(it.get('ground'), it.get('prior'), it.get('prior_terms'))
            or limits.limit_problem(it.get('ground'), text, it.get('effect'), it.get('prior'), it.get('prior_terms') or [],
                                    owner_names(root))
            or limits.waiting_problem(it.get('ground'), it.get('while_waiting'), about_problem)
            or limits.stance_problem(it.get('ground'), text, it.get('prior'), it.get('while_waiting')))
    if prob:
        return 'refused', {'status': 'refused', 'text': text, 'message': prob}
    note = it.get('_note') or ''
    if it.get('ground') != 'policy' and re.search(r'方針|\bpolicy\b', text, re.I) and '--ground policy' not in note:
        note = ' '.join(x for x in (note, '⚠️ 方針の確認なら --ground policy (1 つの作業に 1 回、 依頼の worker からは立てない)') if x)
    return 'ask', dict(it, text=text, keys=keys, _note=note)


def ask(root, items, *, session=None, agent='claude', project='', path=None, validator=None, direction=None):
    """items = [{text, recommend, ground, keys, evidence, applied, reask, reword, target, negation_reason}]
    (target = the label of the ask a reword names, for an ask without a key)
    -> [{status: made|reused|answered-before|refused, label?, message}].
    The validator runs outside the ledger lock (it may take seconds); the lock covers only the decision and the append.
    `direction` = the direction module's path ('' = off; default = _direction_path())."""
    p = Path(path) if path else ledger_path(root)
    me = _me(session)
    pre = []
    recs0 = load(p)
    st0 = state(recs0)
    mine0 = _mine(recs0, me)
    for it in items:
        it, why = approval_item(root, it, st0, me, validator=validator)
        if why:
            pre.append(('refused', {'status': 'refused', 'text': (it.get('text') or '').strip()[:MAX_TEXT], 'message': why}, None, None))
            continue
        kind, payload = _decide(root, st0, it, me, mine0)
        if kind in ('ask', 'reworded'):
            if payload.get('groupable') and not _groupable(payload):
                refused = dict(payload, status='refused', message=GROUPABLE_HELP)
                pre.append(('refused', refused, None, None))
                continue
            nreason = (it.get('negation_reason') or '').strip()
            dok, dmsg, flagged = direction_gate(payload.get('text'), payload.get('recommend'), nreason, direction)
            if not dok:
                refused = {'status': 'refused', 'text': payload.get('text', ''), 'message': dmsg}
                if payload.get('label'):
                    refused['label'] = payload['label']
                pre.append(('refused', refused, None, None))
                continue
            payload = dict(payload, _dir_note=dmsg, negation_reason=nreason[:MAX_TEXT] if flagged else '')
            if kind == 'reworded' and dmsg:
                payload['message'] = f"{payload['message']} {dmsg}"
        if kind in ('ask', 'reworded') and (payload.get('ground') in PRIOR_GROUNDS or payload.get('prior_terms')):
            found = prior_search(root, payload.get('prior_terms') or [])
            payload = dict(payload, prior_hits=found['hits'], prior_weighty=found['weighty'],
                           prior_lines=found['lines'], prior_note=prior_note(payload.get('prior'), found))
        if kind == 'ask':
            ok, msg = gate(payload.get('ground'), payload.get('evidence'), applied=bool(payload.get('applied')),
                           validator=validator, session=me, denied=payload.get('denied') or '', root=root)
            note = payload.get('_note')
            msg = ' '.join(x for x in (msg, note, payload.get('_dir_note')) if x)
            payload = dict(payload, sibling_note=sibling_note(st0, mine0, payload.get('ground')))
            pre.append(('ask', payload, ok, msg))
        else:
            pre.append((kind, payload, None, None))
    out = []
    with _locked(p):
        recs = load(p)
        st = state(recs)
        mine = _mine(recs, me)
        pfx = prefix(p)
        new = []
        for kind, payload, ok, msg in pre:
            if kind == 'ask':
                again, re_payload = _decide(root, st, payload, me, mine)   # another session may have asked it meanwhile
                if again != 'ask':
                    kind, payload = again, re_payload
            if kind == 'reused':
                new.append({'type': 'shown', 'labels': [payload['label']], 'session': me, 'created_at': now_iso()})
                out.append(payload)
                continue
            if kind == 'reworded':
                if payload.get('groupable') and not _groupable(payload):
                    out.append(dict(payload, status='refused', message=GROUPABLE_HELP))
                    continue
                new.append({'type': 'reword', 'label': payload['label'], 'text': payload['text'], 'recommend': payload['recommend'],
                            'about': payload.get('about', ''), 'effect': payload.get('effect', ''),
                            'prior': payload.get('prior', ''), 'prior_terms': payload.get('prior_terms') or [],
                            'prior_hits': payload.get('prior_hits'), 'while_waiting': payload.get('while_waiting', ''),
                            'reason': payload['reason'][:MAX_TEXT], 'session': me, 'created_at': now_iso()})
                if payload.get('groupable'):
                    new[-1]['groupable'] = True
                if payload.get('files'):
                    new[-1].update(files=payload['files'], evidence=payload['evidence'], ground=payload['ground'])
                if payload.get('negation_reason'):
                    new[-1]['negation_reason'] = payload['negation_reason']
                new.append({'type': 'shown', 'labels': [payload['label']], 'session': me, 'created_at': now_iso()})
                out.append(payload)
                continue
            if kind in ('answered-before', 'refused'):
                out.append(payload)
                continue
            if not ok:
                out.append({'status': 'refused', 'text': payload['text'], 'message': msg})
                continue
            label = _next_label(recs + new, pfx)
            rec = {'type': 'ask', 'label': label, 'text': payload['text'], 'recommend': (payload.get('recommend') or '').strip()[:MAX_TEXT],
                   'ground': payload['ground'], 'keys': payload['keys'], 'evidence': payload.get('evidence') or '',
                   'applied': bool(payload.get('applied')), 'reask': payload.get('reask') or '', 'gate': msg,
                   'denied': (payload.get('denied') or '')[:MAX_TEXT],
                   'about': (payload.get('about') or '').strip(), 'effect': (payload.get('effect') or '').strip()[:MAX_TEXT],
                   'session': me, 'agent': agent, 'project': project, 'created_at': now_iso()}
            if payload['ground'] in PRIOR_GROUNDS or (payload.get('prior') or '').strip():
                # kept on every ground: on the others it was dropped without a word (measured: the line that called a
                # limit the work side's own went in on a policy ask, and the owner read the question without it)
                rec.update(prior=(payload.get('prior') or '').strip(),
                           prior_terms=[t for t in (payload.get('prior_terms') or []) if t],
                           prior_hits=payload.get('prior_hits'), prior_weighty=payload.get('prior_weighty'))
            if (payload.get('while_waiting') or '').strip():
                rec['while_waiting'] = payload['while_waiting'].strip()
            if payload.get('negation_reason'):
                rec['negation_reason'] = payload['negation_reason']
            if payload.get('groupable'):
                rec['groupable'] = True
            if payload.get('files'):
                rec['files'] = payload['files']
            if payload.get('not_apply'):
                rec['not_apply'] = payload['not_apply'][:MAX_TEXT]
            new.append(rec)
            out.append({'status': 'made', 'label': label, 'text': rec['text'], 'recommend': rec['recommend'], 'message': msg,
                        'ground': rec['ground'], 'about': rec['about'], 'effect': rec['effect'], 'prior': rec.get('prior', ''),
                        'prior_note': payload.get('prior_note', ''), 'prior_lines': payload.get('prior_lines') or [],
                        'while_waiting': rec.get('while_waiting', ''),
                        'files': rec.get('files') or [], 'approval_note': payload.get('approval_note', ''),
                        'sibling_note': payload.get('sibling_note', '')})
        _append(p, new)
    return out


def format_block(results):
    lines = []
    for r in results:
        if r['status'] in ('made', 'reused', 'reworded'):
            # the content first and the label after it: the owner reads the question, the label is only a handle
            # (measured: a label at the head of the line was then used like a number, "H3・H12・H13 は…").
            # Order = what this is about -> what changes -> what to decide (measured: questions without where they came
            # from were answered "what is this?"), then the prior record and the recommendation
            if r.get('about'):
                lines.append(r['about'])
            if r.get('effect'):
                lines.append(f"　変えると: {r['effect']}")
            lines.append(f"{r['text']} 〔問 {r['label']}〕")
            if r.get('files'):
                # the guard takes an answer as the approval of a candidate only when the reply before it shows the file's
                # name and 8 or more characters of this value (claude-config agent-rule-ownership.md#approval)
                lines.append('　当てる file と、 候補の SHA-256 の頭:')
                lines += [f"　- {f['repo']}/{f['path']} = {f['sha'][:12]}" for f in r['files']]
            if r.get('prior'):
                lines.append(f"　前の記録: {r['prior']}")
            if r.get('recommend'):
                lines.append(f"　おすすめ: {r['recommend']}")
            if limits.waiting_line(r.get('while_waiting')):
                lines.append(limits.waiting_line(r['while_waiting']))
            if '⚠️' in r.get('message', '') or '別の問い' in r.get('message', '') or r['status'] == 'reworded':
                lines.append(f"　({r['message']})")
        elif r['status'] == 'answered-before':
            lines.append(f"(問わない) {r['text'][:80]} 〔問 {r['label']}〕 は本人が答え済み: 「{r.get('quote', '')[:200]}」 — {r['message']}")
        else:
            nxt = f"→ {r['next']} — " if r.get('next') else ''
            lines.append(f"(立てない) {nxt}{r.get('text', '')[:80]} — {r['message']}")
    return '\n'.join(lines)


class StaleGroup(ValueError):
    pass


def answer(root, labels, quote, binding, *, reading='', recorded='', session=None, candidates=None, path=None,
           from_hook=False, defer=False, confirm='', earlier=None, group=None, expected_guess=None):
    """Record an answer. A settling answer while this session has a pending guess comes only from the binding hook
    (the owner's words); a hand-written one is refused. `dismissed` (the guess is dropped, its asks stay open: the
    guessed words were not an answer, or the owner answered otherwise) comes only from the hook. `confirm` = the owner's
    words that confirmed or dropped a guess (the quote is then the guessed words, the answer itself); `earlier` = the
    owner's words of the guesses this one replaced, oldest first."""
    if binding not in BINDINGS:
        raise ValueError(f'binding は {BINDINGS} のどれか')
    if binding == 'dismissed' and not from_hook:
        raise ValueError('推定を捨てる記録は本人の発言 (hook) だけが書く')
    p = Path(path) if path else ledger_path(root)
    me = _me(session)
    with _locked(p):
        recs = load(p)
        st = state(recs)
        unknown = [lb for lb in list(labels) + list(candidates or []) if lb not in st]
        if unknown:
            raise ValueError(f'台帳に無い印: {unknown}')
        if binding not in ('guess', 'dismissed') and not labels:
            raise ValueError('結んだ印が無い (--label)')
        if binding in SETTLED and not from_hook and pending_guess(recs, me, st):
            raise ValueError('結び先の決まらない本人の答えがある間は、 確定の記録は本人の次の発言 (hook) だけが書く。'
                             ' 本人に「〜と読みました。よいですか」 と確かめる')
        if expected_guess is not None:
            pending = pending_guess(recs, me, st)
            if (pending != expected_guess or not from_hook or binding != 'confirmed'
                    or not reading or reading != _group_reading(pending, st, labels)):
                raise StaleGroup(GROUP_CHANGED)
        if group is not None and (not from_hook or binding != 'guess'):
            raise ValueError('まとめ確認の候補は本人の発言 (hook) だけが書く')
        rec = {'type': 'answer', 'labels': list(labels) if binding not in ('guess', 'dismissed') else [],
               'quote': (quote or '')[:MAX_QUOTE], 'binding': binding,
               'reading': (reading or '') if expected_guess is not None else (reading or '')[:MAX_TEXT],
               'recorded': recorded, 'candidates': list(candidates or []), 'session': me, 'created_at': now_iso()}
        if confirm:
            rec['confirm'] = confirm[:MAX_QUOTE]
        if earlier:
            rec['earlier'] = [(e or '')[:MAX_QUOTE] for e in earlier][-5:]
        if defer:
            rec['defer'] = True
        if group is not None:
            rec['group'] = group
        marker = guess_marker(me)
        if binding == 'guess':
            marker.write_text(rec['created_at'])
        if expected_guess is not None:
            _group_turn_marker(me).write_text(json.dumps([_key('prompt', confirm), _key('reading', reading)]))
        _append(p, [rec])
        if binding != 'guess':
            with contextlib.suppress(FileNotFoundError):
                marker.unlink()
    return rec


def withdraw(root, label, reason, *, session=None, path=None):
    p = Path(path) if path else ledger_path(root)
    with _locked(p):
        if label not in state(load(p)):
            raise ValueError(f'台帳に無い印: {label}')
        rec = {'type': 'withdraw', 'label': label, 'reason': reason, 'session': _me(session), 'created_at': now_iso()}
        _append(p, [rec])
    return rec


def mark_shown(root, labels, *, session=None, path=None):
    p = Path(path) if path else ledger_path(root)
    with _locked(p):
        recs = load(p)
        known = state(recs)
        me = _me(session)
        already = set(shown_by(recs, me))
        labels = [lb for lb in labels if lb in known and lb not in already]
        if labels:
            _append(p, [{'type': 'shown', 'labels': labels, 'session': me, 'created_at': now_iso()}])
    return labels


# ---------- binding the owner's words ----------

AFFIRM_ONLY = re.compile(r'^\s*(はい|うん|ok|okay|おけ|いいよ|いいです|よし|了解|それで(いい|よい|ok)?|おすすめ(で|どおり)?|推しで|'
                         r'送って|進めて|当てて|入れて)'
                         r'\s*(で|です|ね|よ|。|！|!|、|お願い(します)?|ください)*\s*$', re.I)
# Confirming a reading the agent stated (only while a guess is pending; an answer to an ask still needs AFFIRM_ONLY:
# "そうですね" also opens a hesitation, measured in review as closing a single shown ask). A few words in a row and on
# separate lines count ("はい、合ってる", "なるほど\nはい"); a filler alone does not. Measured: "よいです！" and "合ってる"
# stayed bound to nothing, turn after turn. Not 大丈夫: it also declines ("要りますか" "大丈夫です").
CONFIRM_WORD = (r'(?:はい|うん|ok|okay|おけ|いいよ|いいです|いいね|よい|良い|よし|了解|そう|その(?:とおり|通り)|正しい|それ|'
                r'問題(?:ない|ありません|なし)|(?:その)?(?:理解|読み)で(?:いい|よい|ok|合って(?:る|ます|います))|'
                r'合って(?:る|ます|います)|あって(?:る|ます|います)|それで(?:いい|よい|ok)?|おすすめ(?:で|どおり)?|推しで|'
                r'送って|進めて|当てて|入れて)')
CONFIRM_FILLER = r'(?:なるほど|ありがとう(?:ございます)?|どうも)'
CONFIRM_TAIL = r'(?:\s*(?:で|です|だ|ね|よ|。|！|!|、|,|お願い(?:します)?|ください))*'
CONFIRM_SEQ = re.compile(rf'^\s*(?:(?:{CONFIRM_WORD}|{CONFIRM_FILLER}){CONFIRM_TAIL}\s*)+$', re.I)


def is_confirm(text):
    """The owner's whole message only confirms (one or more confirming words, fillers allowed, any lines)."""
    t = '、'.join(ln.strip() for ln in unicodedata.normalize('NFKC', text or '').splitlines() if ln.strip())
    return bool(t) and bool(CONFIRM_SEQ.match(t)) and bool(re.search(CONFIRM_WORD, t, re.I))


# A line that asks back or asks to hear something again is not an answer: it is left out of the reading by number,
# position and affirmation, and a label written in it makes a guess, not an answer. Measured: a question about one option ("3 は…？")
# and a request to hear one again ("2 をもう一回聞かせて") were bound as answers, and after a reply with one ask
# block such a request closed the second ask. A line that mixes an answer and a question ("1 OK、2 は？") binds nothing.
QUERY_LINE = re.compile(r'(?:[?？]|(?:聞かせて|説明して|教えて|言い直して|聞き直(?:して|したい))'
                        r'(?:ください|下さい|ほしい|欲しい|くれ(?:る|ない)?|もらえる)?|ですか|ますか|でしょうか|かな|っけ)'
                        r'[\s。．.！!…笑wｗ)）」』]*$')
# While a guess is pending: the owner saying that the words were not an answer (not in a question: "まだ答えてない
# 問いは？" asks something else), and the agent's confirming line reading them as not an answer
# ("<question> (H12) への答えではない (聞き直しの頼み) と読みました"). Either drops the guess.
NOT_ANSWER_OWNER = re.compile(r'答え(?:では|じゃ)(?:な|あり)|質問(?:し)?(?:た|てる|ている)だけ|聞い(?:た|てる|ている)だけ')
NOT_ANSWER_READ = re.compile(r'答え(?:では|じゃ)(?:な|あり)')
# The owner turning down the agent's reading that the words were not an answer: the guess stays, to be confirmed as an answer
DENIES_READ = re.compile(r'^[\s「]*(?:いや|いえ|いいえ|ちが[うっい]|違[うっい]|そう(?:じゃ|では)な|答え(?:だ|です|の(?:つもり|こと)))')
# The agent's reading ("…と読みました"); "<question> のメールを読みました" is a report, not a reading
READ_LINE = re.compile(r'と読(?:みました|んだ|んでいます)')
# The plain confirming line ("〈何の件か〉 を、 進めてよいですか (H12)"): it asks back, the label comes at the end
CONFIRM_LINE = re.compile(r'(?:よい|良い|いい)(?:です|でしょう)か[\s。．.？?]*[(（〔]')
# What may follow a candidate's label in a message that only names which one ("H12 のこと", "H12 の方です")
LABEL_ONLY_REST = re.compile(r'[\s、。,!！]*(?:(?:の(?:こと|方|ほう)|への答え|へ|に|で|です|だ|だよ|ね|よ)[\s、。,!！]*)*')
# The ways a pending guess settles, named in the guess messages and tried one by one by the selftest (so the messages
# never name a way the code does not take: measured, the stop's message said an answer "in content" settles it).
SETTLE_AFFIRM = ('はい', '合ってる', 'よいです')
SETTLE_DISMISS = ('答えではない',)
# The words are the owner's, not the tool's: measured, the line "〈問い〉 (H12) への答えと読みました。よいですか" at the head of
# several replies was answered "what are you saying?", and a stop explained as "your rule" was answered "there is no such rule".
CONFIRM_HOW = ('候補を 1 つだけ問いの中身で名指し、 印は後ろに添えて、 普通の文で確かめる: 答えと読んだら「〈何の件か〉 を、 〈本人の答えのとおり〉'
               ' 進めてよいですか (H12)」、 答えでない (問い返し・聞き直しの頼み) と読んだら「いまの言葉は、 〈何の件か〉 への答えではなく'
               ' 〈何の頼みか〉 と読みました。 よいですか (H12)」。 話はその 1 つだけにし、 道具の言い方 (結ぶ・推定・問いへの答えと読んだ)'
               ' を本人に見せない。 止めているのは道具なので、 本人の決めた決まりのように言わない。')
SETTLE_HOW = (' 本人の短い肯定 (' + ''.join(f'「{w}」' for w in SETTLE_AFFIRM) + ' など) で、 確かめの 1 行が名指した 1 つに結ぶ'
              ' (答えではないと読んだ 1 行なら推定を捨てる)。 本人が' + ''.join(f'「{w}」' for w in SETTLE_DISMISS)
              + ' と言っても推定を捨てる (問いは開いたまま)。 本人に印を打つよう頼まない。')
# The same confirmation is not shown a third time: a question shown again in its own block takes a short answer directly.
RETRY_MAX = 2
RETRY_HOW = ('同じ確かめをもう出さない。 問いを 1 つだけ、 道具が出した問いの段 (〔問 H12〕 の付いた段) のまま、 送信なら宛先・件名・本文・'
             '添付も添えて出し直す (その段への短い答えはそのまま結ばれる)。 本人が答えたのにまだ止まるなら道具の読み落とし ='
             ' 本人に聞き直さず、 依頼元か雑用の指揮役に、 本人の語と時刻を添えて 1 行で知らせる。')
DEFER_RE = re.compile(r'後で|あとで|保留|待って|考える|考えさせて|まだ決め|検討する|今度')
ORDINAL_RE = re.compile(r'^\s*([0-9]{1,2}|[①-⑳])')
POSITION_RE = re.compile(r'^\s*(上の|下の|前者|後者|最初の|最後の|[一二三四五1-9]つ目|[1-9]番目)')
QTY_RE = re.compile(r'^\s*[0-9]{1,2}\s*(つ|通|か所|箇所|点|件|本|個|人|回|日|時|分|月|年|週|枚|頁|行|章|節|円|%)')
NOT_ORDINAL_AFTER = re.compile(r'^[0-9]{1,2}\s*([/:]|[.][0-9])')
CIRCLED = ''.join(chr(0x2460 + i) for i in range(20))   # circled digits one to twenty

# The group grammar reads the whole message. An action word by itself cannot confirm a reading.
GROUP_ALL = re.compile(
    r'(?:(?P<count>[1-9][0-9]?)\s*(?:つ|通|か所|箇所|点|件|本|個)\s*(?:とも|全部|ぜんぶ|すべて)'
    r'|(?P<pair>両方)|全部|ぜんぶ|すべて|全て|どれも|いずれも)'
    r'\s*(?:(?:おすすめ|推し)(?:どおり)?\s*|案どおり\s*)?(?:で\s*)?(?:(?:進めて|当てて)\s*)?'
    r'(?:いい(?:です)?|よい(?:です)?|良い(?:です)?|よし|ok)?[。.!！]*', re.I)
GROUP_INTENT = re.compile(r'(?:それで|おすすめで?|推しで|当てて|進めて)[。.!！]*')
GROUP_AFFIRM = re.compile(
    r'(?:はい|うん|okay?|おけ|いい(?:です|よ)|よい(?:です)?|良い(?:です)?|よし|了解|合って(?:る|ます)|その(?:通り|とおり))'
    r'[\s、,.。！!]*(?:(?:お願いします|進めて(?:ください)?)[\s、,.。！!]*)?', re.I)
GROUP_LATIN_AFFIRM = re.compile(r'yoi[。.!！]*', re.I)


# Naming a question by its content ("<the matter's words> はやって"): the owner answers by what the question is about,
# not by its label (measured: two answers that named one shown question by the words of its matter, with an action
# word, bound nothing: the gate read only labels, positions and bare affirmations, so the stop stayed on). A line names
# a question when it is short (CONTENT_MAX_LINE), carries an answer word, and has at least CONTENT_MIN_WORDS words that
# are in that question and in no other question this session showed and is still open. A message that asks anything
# anywhere (a question mark inside a line, っけ, 〜んじゃない) names none, nor does a line that names one question by
# fewer words while it names another. Words are runs of kanji / katakana (2+) and latin words (3+, as whole words:
# "code" is not in "Codex"), less the words of the work itself (CONTENT_STOP). Words in two lines are not added up.
# Calibrated on the owner's past messages to sessions with open asks they showed: a looser first form (no length limit,
# a question mark only at a line's end, the whole message read as one, few stop words) also bound a long message on
# another matter, a reply made of work words, and a question asking to see drafts; this form bound only right ones on
# the same messages (the conditions were tuned on them, so the rate on new messages is not measured).
CONTENT_WORD_RE = re.compile(r'[一-龥々〆ヵヶァ-ヴー]{2,}|[A-Za-z][A-Za-z0-9]{2,}')
CONTENT_STOP = frozenset((
    '全部', '両方', '全て', '本人', '今日', '明日', '昨日', '今夜', '今回', '前回', '次回', '本当', '問い', '答え', '返事', '確認',
    '記録', '推す', '指揮所', '指揮役', '雑用', '依頼', '依頼書', '掲示板', '窓', 'セッション', '道具', '正本', '参照', '検収',
    '検収係', '検収所', '方針', '実装', '規則', '文書', '一覧', '検査', '試験', '作業', '仕事', '予定', '理由', '必要', '範囲',
    '場合', '問題', '内容', '結果', '返信', '送信', '文面', '修正', '変更', '追加', '削除', '提案', '候補', '判断', '決定', '裁定',
    '承認', '報告', '連絡', '研究', '物理', 'それ', 'これ', 'session', 'worker', 'and', 'the', 'for'))
CONTENT_MIN_WORDS = 2
CONTENT_MAX_LINE = 80
ASKS_ANYWHERE_RE = re.compile(r'[?？]|ですか|ますか|でしょうか|っけ|かな(?:[\s。、!！]|$)|(?:ん|の)じゃ(?:ない|ね)')
# "やってます" / "送っていました" report what someone does (measured: a remark that made a question needless was bound as its answer)
ANSWER_WORD_RE = re.compile(r'やって(?!い?(?:ます|まし|る|た(?!だ)))|やる|やろう|入れ(?:る|て|よう)|当て(?:る|て)|送(?:って(?!い?(?:ます|まし|る|た(?!だ)))|る|ろう|信して)|進め(?:る|て(?!い?(?:ます|まし|る|た(?!だ))))|'
                            r'お願い|頼(?:む|みます)|よろしく|よし|いい(?:よ|です)|よい|良い|(?<![a-z])ok(?![a-z])|はい|了解|採(?:る|用)|'
                            r'それで|推しで|おすすめ(?:で|どおり)|やめ|不要|要らな|いらな|却下|しない|しなくて|見送|'
                            r'後で|あとで|保留|待って', re.I)


# file names, paths and joined identifiers are not words of the matter (measured: "code" inside a file name of another
# question made the owner's "code" name two questions)
CONTENT_PATHLIKE_RE = re.compile(r'[A-Za-z0-9~#]*[A-Za-z0-9](?:[/._-]+[A-Za-z0-9~#]+)+[/]?')


def _content_text(text):
    return CONTENT_PATHLIKE_RE.sub(' ', unicodedata.normalize('NFKC', text or '')).casefold()


def _content_blob(ask):
    return _content_text('\n'.join(ask.get(k) or '' for k in ('about', 'effect', 'text', 'recommend')))


def _content_terms(text):
    return set(CONTENT_WORD_RE.findall(_content_text(text))) - CONTENT_STOP


def _term_in(term, blob):
    if term[:1].isascii():
        return bool(re.search(rf'(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])', blob))
    return term in blob


def _named_in(text, pool, blobs):
    """The asks of pool that this text names by their content words (see CONTENT_WORD_RE), in pool order."""
    t = _content_text(text)
    terms = _content_terms(t)
    for lb in pool:
        terms |= {w for w in _content_terms(blobs[lb]) if _term_in(w, t)}
    hits = {w: [lb for lb in pool if _term_in(w, blobs[lb])] for w in terms}
    own = {lb: {w for w, h in hits.items() if h == [lb]} for lb in pool}
    # a word inside another of the same question's words counts once ("数式" in "数式描画")
    own = {lb: {w for w in ws if not any(w != v and w in v for v in ws)} for lb, ws in own.items()}
    strong = [lb for lb in pool if len(own[lb]) >= CONTENT_MIN_WORDS]
    weak = [lb for lb in pool if 0 < len(own[lb]) < CONTENT_MIN_WORDS]
    return strong if strong and not weak else []


def _content_lines(text, pool, st):
    """(labels named by content, the other lines that carry an answer word) of the owner's words (see CONTENT_WORD_RE).
    A message that asks anything names none."""
    t = unicodedata.normalize('NFKC', text or '')
    pool = [lb for lb in dict.fromkeys(pool) if st.get(lb, {}).get('status') == 'open']
    if not pool or ASKS_ANYWHERE_RE.search(t) or any(QUERY_LINE.search(ln) for ln in t.splitlines()):
        return [], []
    blobs = {lb: _content_blob(st[lb]) for lb in pool}
    named, rest = [], []
    for ln in t.splitlines():
        if not ln.strip() or not ANSWER_WORD_RE.search(ln):
            continue
        hit = _named_in(ln, pool, blobs) if len(ln.strip()) <= CONTENT_MAX_LINE else []
        named += [lb for lb in hit if lb not in named]
        if not hit:
            rest.append(ln.strip())
    return named, rest


def content_named(text, pool, st):
    """Labels of the open asks in pool that the owner's words name by content, with an answer word on the same line."""
    return _content_lines(text, pool, st)[0]


def _whole_count(text):
    """None for other messages, 0 for 'all', or the explicitly stated group size."""
    match = GROUP_ALL.fullmatch(unicodedata.normalize('NFKC', text or '').strip())
    if match:
        return 2 if match.group('pair') else int(match.group('count') or 0)
    return None


# "1〜3 以外は送って", "1 のうち…", "H1 じゃなくて H2": the words after the name take it out or take a part of it
EXCEPT_TAIL = r'(?:\s*[.)])?\s*(?:番目?|つ目|件目)?\s*(?:の)?\s*(?:以外|うち(?!に)|中で|中から|[をは]除|(?:じゃ|では?)な[くい]|抜き|を抜)'
EXCEPT_RE = re.compile(rf'[0-9①-⑳]{EXCEPT_TAIL}')
# circled digits as "1." before NFKC makes them bare digits ("①それでいい ②送って" would read "1それでいい 2送って")
CIRCLED_RE = re.compile(r'[①-⑳]')
_ORD, _DOT = r'[0-9]{1,2}(?![0-9])', r'(?:\s*[.)](?![0-9]))?'
_UNIT = r'\s*(?:つ(?!目)|通|か所|箇所|点|件|本|個|人|回|日|時|分|秒|月|年|週|枚|頁|ページ|行|章|節|円|万|%|限|号|階|歳|種|版|倍|割|名|部|曲|位|段|か月|ヶ月|カ月|[/:]|[.][0-9])'
# "1 と 3 は送って", "1 も 2 も OK": the positions listed at the head of a line
ORD_LIST_RE = re.compile(rf'^\s*{_ORD}{_DOT}(?:\s*(?:と|や|も|、|,|・|&|および)\s*{_ORD}(?!{_UNIT}){_DOT}|\s+{_ORD}(?!{_UNIT}){_DOT})+')
# "1 は送らず 2 を送って": another position with words of its own later in the line (not "図 2 を", "3 月は")
ORD_LATER_RE = re.compile(rf'(?<![0-9A-Za-z/:.〜~‐–—−-])(?<![図表式節章案第頁行版項])(?<![図表式節章案第頁行版項]\s)'
                          rf'[0-9]{{1,2}}(?![0-9])(?:\s*(?:番目?|つ目)?\s*(?:は|を|も|だけ|が|いい|よい|ok|だめ|なし|やめ|待)'
                          rf'|(?<=[\s、。][0-9])(?!{_UNIT})(?=[ぁ-んァ-ヶ一-龥])|(?<=[\s、。][0-9])\s*[.)](?![0-9]))', re.I)
RANGE_RE = re.compile(r'^\s*([0-9]{1,2})\s*([〜~‐–—−-])\s*([0-9]{1,2})(?![0-9])')


# A count at the head of a line is not a position: a unit comes right after it, or it has three digits or more (measured: the
# first two digits of a three-digit count were read as a position no question had, so the message became a guess, and
# every sending stopped until the owner's next short yes). The unit is read first: with three questions shown, a count
# whose digits are all positions ("213本") would otherwise be confirmed, and "3,000円" or "2ページ" would bind silently to
# question 3 or 2. One character that also begins a word (名前, 部品, 段落) is a unit only when no other kanji follows.
_COUNT_UNIT = _UNIT.replace('|名|部|曲|位|段|', '|(?:名|部|曲|位|段|版|種|割)(?![一-龥々])|').replace('|種|版|倍|割|', '|倍|')
COUNT_RE = re.compile(r'^\s*([0-9]+(?:,[0-9]{3})*)')


def _is_count(line, n):
    """The number at the head of the (NFKC) line counts something. Digits without a unit that are each a different position
    within the n shown ("123 全部") stay an answer to confirm."""
    m = COUNT_RE.match(line)
    if not m:
        return False
    if re.match(_COUNT_UNIT, line[m.end():]):
        return True
    digits = m.group(1)
    return len(digits.replace(',', '')) >= 3 and not (
        digits.isdigit() and len(set(digits)) == len(digits) and all(1 <= int(x) <= n for x in digits))


def _ordinals(text, n):
    """Positions named at the start of lines (NFKC text): "1 はい / 3 いいえ" = 1 and 3. A two-digit token is a single
    position when it is within the shown count, split into its digits ("１２OK" = 1 and 2) only when both digits are
    distinct positions within the count and the rest of the line is a bare affirmation ("12は違う" may name item 12 of
    another list), and kept whole otherwise (then it is outside the block and the answer is a guess)."""
    nums = []
    for line in text.splitlines():
        m = ORDINAL_RE.match(line)
        if not m or NOT_ORDINAL_AFTER.match(line.strip()) or QTY_RE.match(line) or _is_count(line, n):
            continue
        if EXCEPT_RE.search(line):
            nums.append(n + 1)   # an answer to the others, or to a part (found in review: it was bound to the ones named)
            continue
        heads = ORD_LIST_RE.match(line)
        if ORD_LATER_RE.search(line, (heads or m).end()):
            nums.append(n + 1)   # "1 は送らず 2 を送って": two answers in one line (found in review: the first was closed with
            continue             # the words of the second)
        if heads:
            listed = [int(x) for x in re.findall(_ORD, heads.group(0))]
            rest = line[heads.end():]
            answers = bool(ANSWER_WORD_RE.search(rest)) or not rest.strip(' 。、.!！')
            nums.extend(listed if answers and max(listed) <= n else [n + 1])   # "1 と 3 は送って": both, not the first only
            continue
        r = RANGE_RE.match(line)
        if r:
            lo, hi = int(r.group(1)), int(r.group(3))
            answers = bool(ANSWER_WORD_RE.search(line)) or not line[r.end():].strip(' 。、.!！')
            dash = r.group(2) not in '〜~'
            if lo < hi <= n and answers:
                nums.extend(range(lo, hi + 1))   # "1〜3 は送って": all three (measured: only the first was bound)
                continue
            if dash and (lo >= hi or lo > n) and not answers:
                continue   # "5-2の裏面も": a form's number or a date in another request (measured: read as an answer to the
                # one ask, and every sending stopped until the owner's next short yes)
            if dash or lo < hi <= n:
                nums.append(n + 1)   # "12-24 に送って", "1-2 の裏面も": not clear which positions, if any: confirm it
                continue
        tok = m.group(1)
        if tok in CIRCLED:
            nums.append(CIRCLED.index(tok) + 1)
            continue
        v = int(tok)
        if len(tok) == 2 and v > n:
            a, b = int(tok[0]), int(tok[1])
            rest = line.strip()[len(tok):].strip()
            if 1 <= a <= n and 1 <= b <= n and a != b and (not rest or AFFIRM_ONLY.match(rest)):
                nums.extend([a, b])
                continue
        nums.append(v)
    return [x for i, x in enumerate(nums) if x not in nums[:i]]


ALL_HEAD_RE = re.compile(r'(?:両方|どちらも|どっちも|全部|ぜんぶ|すべて|全て|どれも|いずれも|[1-9][0-9]?\s*(?:つ|件|点)\s*とも)')


def bind(text, shown_now, shown_prev, open_labels, other_numbered_now=False, known=None, asks=None, other_asks_now=None):
    """Bind the owner's words to asks.
    other_numbered_now = the replies hold numbered lines besides the ask blocks: an answer by number or "all" may mean
    those. other_asks_now = beside such lines the replies also ask something outside the ask blocks (asks_outside_blocks):
    only then can a bare affirmation ("送って") mean something else than the one ask shown (default = other_numbered_now);
    shown_now / shown_prev = labels displayed in the latest reply / the one before (display order);
    known = labels this session showed at any time (a label the owner writes binds only when it is one of these);
    asks = the ledger's state (label -> ask): with it, words that name a question by its content bind it (content_named).
    Returns {'binding': 'label'|'order'|'content'|'guess'|'none', 'labels': [...], 'candidates': [...], 'defer': bool}."""
    t = unicodedata.normalize('NFKC', CIRCLED_RE.sub(lambda m: f' {CIRCLED.index(m.group()) + 1}. ', text or ''))
    open_set = set(open_labels)
    knownset = set(known or []) | set(shown_now) | set(shown_prev)
    named, asked, taken_out = [], [], False
    for line in t.splitlines():
        # a label in a line that asks back ("H12 ってどういう意味？") does not bind: it may be a question about that
        # ask or a rhetorical answer, so it becomes a guess with that ask as the candidate (owner's ruling)
        into = asked if QUERY_LINE.search(line) else named
        for m in LABEL_RE.finditer(line):   # upper case only: "v3" is a version, not a label (measured)
            lb = m.group(1) + str(int(m.group(2)))
            if lb in open_set and lb in knownset and lb not in into:
                into.append(lb)
            taken_out |= into is named and lb in named and bool(re.match(EXCEPT_TAIL, line[m.end():]))
    first = t.strip().splitlines()[0] if t.strip() else ''
    if taken_out:   # "H1 以外は送って": which ones is for the owner to confirm
        others = [lb for lb in list(shown_now) + list(shown_prev) if lb in open_set]
        return {'binding': 'guess', 'labels': [], 'candidates': list(dict.fromkeys(others + named)), 'defer': False}
    if len(named) > 1 and _label_confirmation(t):
        return {'binding': 'guess', 'labels': [], 'candidates': named, 'defer': False}
    if named:
        return {'binding': 'label', 'labels': named, 'candidates': [], 'defer': bool(DEFER_RE.search(first))}
    if asks is not None and not asked:
        hit = content_named(text, [lb for lb in list(known or []) + list(shown_now) + list(shown_prev) if lb in open_set],
                            asks)
        if hit and ALL_HEAD_RE.match(t.strip()) and len(hit) < len([lb for lb in shown_now if lb in open_set]):
            hit = []   # "両方はい (先方も同意)": the remark names one question, the answer is to all (measured: one was closed)
        if hit:
            return {'binding': 'content', 'labels': hit, 'candidates': [], 'defer': bool(DEFER_RE.search(first))}
    t = '\n'.join(ln for ln in t.strip().splitlines() if not QUERY_LINE.search(ln))   # asking back is not answering
    first = t.strip().splitlines()[0] if t.strip() else ''
    defer = bool(DEFER_RE.search(first))
    now = [lb for lb in shown_now if lb in open_set]
    prev = [lb for lb in shown_prev if lb in open_set and lb not in now]
    whole = _whole_count(text)
    wants_all = whole is not None
    nums = _ordinals(t, len(now))
    positional = bool(POSITION_RE.match(first))
    affirm = bool(AFFIRM_ONLY.match(first))
    if not (nums or wants_all or positional or affirm):
        if asked:
            return {'binding': 'guess', 'labels': [], 'candidates': asked, 'defer': False}
        return {'binding': 'none', 'labels': [], 'candidates': [], 'defer': False}
    if not now and not prev:
        return {'binding': 'none', 'labels': [], 'candidates': [], 'defer': False}
    if other_asks_now is None:
        other_asks_now = other_numbered_now
    safe = bool(now) and not other_numbered_now and not prev and not positional
    alone = bool(now) and not prev and not positional   # one place an affirmation can point to, whatever lists are around
    if safe and nums and max(nums) <= len(now):
        return {'binding': 'order', 'labels': [now[k - 1] for k in nums], 'candidates': [], 'defer': defer}
    if not nums and len(now) == 1 and ((safe and whole in (0, 1)) or (alone and affirm and not other_asks_now)):
        return {'binding': 'order', 'labels': list(now), 'candidates': [], 'defer': defer}
    return {'binding': 'guess', 'labels': [], 'candidates': now + prev, 'defer': False}


NUMBERED_LINE = re.compile(r'^\s*(?:#{1,6}\s*)?(?:[-*]\s*)?(?:\*\*)?(?:[0-9]{1,2}\s*[.)、]|[(][0-9]{1,2}[)]|[①-⑳])'
                           r'|^\s*\|\s*(?:\*\*)?[0-9]{1,2}(?:\*\*)?\s*\|')


def numbered_outside_blocks(text):
    """True when the text has a numbered list, numbered heading or numbered table row besides the ask block lines
    (code excluded; full-width digits and brackets are read as ASCII)."""
    in_code = False
    for line in (text or '').splitlines():
        if line.strip().startswith('```'):
            in_code = not in_code
            continue
        if in_code or BLOCK_RE.search(line):
            continue
        if NUMBERED_LINE.match(unicodedata.normalize('NFKC', line)):
            return True
    return False


# a question with neither か nor a question mark ("1 と 2 のどちらを先にするのがよいでしょう。", found in review)
OPEN_ASK_RE = re.compile(r'(?:どちら|どっち|どれ|どの|どう|いつ|何|だれ|誰)[^。\n]{0,60}(?:でしょう|だろう)(?![かっ])')


def asks_outside_blocks(text):
    """True when the replies ask the owner something outside the ask blocks (also without か or a question mark: OPEN_ASK_RE), in any paragraph (code, quoted lines and phrases
    in quotes excluded). Beside a numbered list such a question may be what a bare affirmation answers: it may stand over
    the list, in it, after it ("この順で進めてよいですか？"), or in a reply of its own. A list of steps with no question
    anywhere is not a second target (measured: the steps in a reply eight minutes before the ask was shown again made the
    owner's "送って" a guess, with that ask as the only candidate)."""
    for para in paragraphs(prose_only(text)):
        if BLOCK_RE.search(para):
            continue
        u = unquoted(para)
        if (ASKS_ANYWHERE_RE.search(u) or OPEN_ASK_RE.search(u) or any(QUERY_LINE.search(ln) for ln in u.splitlines())
                or owner_ask_in(para) or one_word_ask(para)):
            return True
    return False


# ---------- transcripts (hooks) ----------

NOT_HUMAN = ('<', 'Stop hook feedback', 'Another Claude session sent a message', '[Request interrupted', 'Caveat:',
             'This session is being continued', 'Base directory for this skill',
             '[SYSTEM NOTIFICATION',
             # the hand-off text of a window another session started: it often quotes the owner's words
             'Background (from the session that started this one)')
# What the app wraps around the owner's words. The desktop app puts its notices (a child window's report, the list of
# linked windows) before the owner's next message, and the prompt a hook gets is all the parts joined into one string.
# Measured: every answer that came with such a notice was dropped as "not the owner's" because the string starts with
# '<', so a pending guess never settled and the owner was asked the same thing again and again. The app neutralizes
# these tags in the text a notice quotes, and its own closing tag comes last: the owner's words are what follows the
# last closing tag, and an answer word quoted in a notice sits before it.
NOTICE_OPEN, NOTICE_CLOSE = '<system-reminder>', '</system-reminder>'
# the note the app appends when the owner names another window in the message
MENTIONS_NOTE = re.compile(r'\s*<system-reminder>\n<session-mentions>\[[^<]*\]</session-mentions>\n[^<]*</system-reminder>\s*\Z')
# text the owner pasted at the head of the message: the words after it are the owner's (both tags carry the same id)
PASTE_HEAD = re.compile(r'\A\s*<pasted_content id="([0-9A-Za-z]+)">.*?</pasted_content id="\1">\s*', re.S)
# heads that are never the owner's answer (events, other sessions, commands); any other tag is reported, not dropped
KNOWN_TAGS = ('system-reminder', 'side-sessions-event', 'task-notification', 'cross-session-message', 'agent-message',
              'ci-monitor-event', 'command-', 'local-command', 'bash-', 'pasted_content')


def _unwrap(prompt):
    t = MENTIONS_NOTE.sub('', prompt or '')
    if t.lstrip().startswith(NOTICE_OPEN):
        t = t.rpartition(NOTICE_CLOSE)[2].strip()
    while (m := PASTE_HEAD.match(t)):
        t = t[m.end():]
    return t


def owner_words(prompt):
    """The words the owner typed in a prompt, without the app's notices and a paste at its head; '' when nobody typed any
    (a notice alone, an event, another session's message, a hand-off text, a command)."""
    t = _unwrap(prompt)
    return '' if not t.strip() or t.lstrip().startswith(NOT_HUMAN) else t


def unknown_head(prompt):
    """The tag at the head of a prompt that is dropped and that this engine does not know, or ''."""
    m = re.match(r'<([A-Za-z][\w-]*)', _unwrap(prompt).lstrip())
    return m.group(1) if m and not m.group(1).startswith(KNOWN_TAGS) else ''


def _texts(rec):
    t = rec.get('type')
    if t == 'attachment':
        a = rec.get('attachment') or {}
        if a.get('type') == 'queued_command':
            p = a.get('prompt')
            if isinstance(p, str):
                return 'user', [p]
            if isinstance(p, list):
                return 'user', [b.get('text', '') for b in p if isinstance(b, dict) and b.get('type') == 'text']
        return None, []
    if t not in ('user', 'assistant'):
        return None, []
    c = (rec.get('message') or {}).get('content')
    if isinstance(c, str):
        return t, [c]
    if isinstance(c, list):
        if t == 'user' and any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in c):
            return None, []
        return t, [b.get('text', '') for b in c if isinstance(b, dict) and b.get('type') == 'text']
    return None, []


def windows(transcript, tail_bytes=4 << 20, *, include_controls=False, before=''):
    """(latest window, previous window) of assistant text, split at the owner's messages (read from the file's tail).
    before = an ISO time: records from that time on are left out (the windows as they were when a message came)."""
    rows = []
    try:
        with open(transcript, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return '', ''
    for line in data:
        with contextlib.suppress(ValueError):
            rec = json.loads(line)
            if not isinstance(rec, dict) or rec.get('isSidechain') or (before and (rec.get('timestamp') or '') >= before):
                continue
            role, texts = _texts(rec)
            if include_controls and role == 'assistant':
                content = (rec.get('message') or {}).get('content')
                if isinstance(content, list) and any(
                        isinstance(b, dict) and b.get('type') == 'tool_use'
                        and str(b.get('name', '')).casefold().endswith(
                            ('wrap_up', 'askuserquestion', 'ask_user_question', 'send_user_message_question',
                             'request_user_input', 'request_user_input_async', 'request_permissions'))
                        for b in content):
                    texts.append('[owner-asks: visible question or approval control]')
            for tx in texts:
                if role == 'user' and (not tx.strip() or tx.lstrip().startswith(NOT_HUMAN)):
                    continue
                if role:
                    rows.append((role, tx))
    hum = [i for i, (r, _) in enumerate(rows) if r == 'user']
    last = hum[-1] if hum else -1
    prev = hum[-2] if len(hum) > 1 else -1
    # separate reply blocks are separate paragraphs (a single line break would merge an earlier turn's last paragraph
    # with the next turn's first one, and the Stop check would read the pair as a new paragraph)
    w0 = '\n\n'.join(tx for r, tx in rows[last + 1:] if r == 'assistant')
    w1 = '\n\n'.join(tx for r, tx in rows[prev + 1:last] if r == 'assistant') if last >= 0 else ''
    return w0, w1


def missed_words(session, transcript, since, tail_bytes=4 << 20):
    """[(time, words)] of what the owner typed after `since` (ISO) that hook_prompt never read, oldest first. Only records
    the app marked as typed by a person (origin.kind = human) count: a notice, another session's message and hook
    feedback never do."""
    out = []
    read = [k for k, t in _read_log(session) if t > since]   # one entry is one message: the same word said twice is two
    try:
        with open(transcript, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - tail_bytes))
            data = f.read().decode('utf-8', 'replace').splitlines()
    except (OSError, TypeError):
        return out
    for line in data:
        if '"human"' not in line:
            continue
        with contextlib.suppress(ValueError):
            rec = json.loads(line)
            if not isinstance(rec, dict) or rec.get('isSidechain') or rec.get('isMeta'):
                continue
            when = rec.get('timestamp') or ''
            origin = rec.get('origin') or (rec.get('attachment') or {}).get('origin') or {}
            role, texts = _texts(rec)
            if role != 'user' or origin.get('kind') != 'human' or when <= since:
                continue
            words = owner_words('\n'.join(texts)).strip()
            if words and _key('prompt', words) in read:
                read.remove(_key('prompt', words))
            elif words:
                out.append((when, words))
    return out


def labels_in(text):
    out = []
    for m in BLOCK_RE.finditer(text or ''):
        if m.group(1) not in out:
            out.append(m.group(1))
    return out


def bare_labels(text, labels):
    """Which of these labels the text names (block or bare form, e.g. "H1 と読みました")."""
    t = unicodedata.normalize('NFKC', text or '')
    return [lb for lb in labels if re.search(rf'(?<![A-Za-z0-9]){re.escape(lb)}(?![0-9])', t)]


EFFECT_TOOLS_DEFAULT = [r'^SendMessage$', r'send_email$', r'send_message$',
                        r'^mcp__ccd_session_mgmt__(archive|stop|delete|clear)_session$', r'^mcp__ccd_session__start_session$']
EFFECT_BASH_DEFAULT = [r'send_mail\.py\b[^\n]*--send\b', r'discord-post\.py\b[^\n]*--send\b',
                       r'record-reply\.py\b[^\n]*--apply\b', r'yaml-set-top-keys\.py\b',
                       r'(>{1,2}|\btee\b)[^\n|;&]*(/|^)todo/[^/\s]+\.ya?ml\b',
                       r'(\brm\b|\bmv\b|\bcp\b|>{1,2}|\btee\b|\btruncate\b|\bsed\s+-i)[^\n|;&]*(board-asks|asks\.jsonl)']
EFFECT_PATH_DEFAULT = [r'/todo/[^/]+\.ya?ml$', r'(^|/)DESIGN\.md$', r'rulings\.md$', r'decisions?\.md$',
                       r'/board-asks/', r'asks\.jsonl$']
BOARD_CMDS = ('accept', 'request', 'revise', 'handover', 'claim', 'submit', 'note', 'show', 'inbox', 'watch', 'touch',
              'touching', 'untouch', 'release', 'blocker', 'update', 'finding', 'abandoned', 'launch', 'pickup', 'init', 'boards')
BOARD_EFFECT_CMDS = ('accept', 'request', 'revise', 'handover')
ASKS_FREE_CMDS = ('ask', 'list', 'show', 'digest', 'group-reading')


def _segments(cmd):
    return [s.strip() for s in re.split(r'\|\||&&|[;|\n]', cmd or '') if s.strip()]


def _tokens(seg):
    try:
        return shlex.split(seg, posix=True)
    except ValueError:
        return seg.split()


# A segment whose command reads a file only (grep, sed without -i, cat, git log...): it names this engine or the ledger
# as an argument and runs nothing (measured: a grep of this engine's source while a guess was pending was stopped as an
# answer typed by hand, so the agent could not even read how the stop settles).
READ_COMMANDS = frozenset(('grep', 'egrep', 'fgrep', 'rg', 'ugrep', 'ag', 'cat', 'head', 'tail', 'less', 'more', 'wc', 'nl',
                           'cut', 'sort', 'uniq', 'diff', 'cmp', 'file', 'stat', 'ls', 'sed', 'awk', 'jq', 'bat', 'od'))
CMD_PREFIXES = frozenset(('command', 'builtin', 'exec', 'time', 'nice', 'nohup', 'env'))
INTERPRETER_RE = re.compile(r'(?:python|pypy)\d*(?:\.\d+)?')


def _command_head(tokens):
    """Index of the command word of a segment (after variable assignments and prefixes such as `command`), or None."""
    i = 0
    while i < len(tokens) and (tokens[i] in CMD_PREFIXES or re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', tokens[i])):
        i += 1
    return i if i < len(tokens) else None


def _reads_only(tokens):
    """The segment's command only reads its arguments (sed with -i / --in-place writes; awk is left out, it can write)."""
    i = _command_head(tokens)
    if i is None:
        return False
    head = os.path.basename(tokens[i])
    if head not in READ_COMMANDS or head == 'awk':
        return False
    return not (head == 'sed' and any(t.startswith(('-i', '--in-place')) for t in tokens[i + 1:]))


def _runs_script(tokens, script):
    """The segment runs the script: the script is the command word, or the first argument of a Python that is not an
    option. `-c` / `-m` are left to the caller's pattern on the segment (code given inline)."""
    i = _command_head(tokens)
    if i is None:
        return False
    if tokens[i].endswith(script):
        return True
    if not INTERPRETER_RE.fullmatch(os.path.basename(tokens[i])):
        return False
    for t in tokens[i + 1:]:
        if t in ('-c', '-m'):
            return False
        if not t.startswith('-'):
            return t.endswith(script)
    return False


def _subcommand(tokens, script):
    i = next((k for k, t in enumerate(tokens) if t.endswith(script)), None)
    if i is None:
        return None
    for k in range(i + 1, len(tokens)):
        t = tokens[k]
        prev = tokens[k - 1]
        if t.startswith('-'):
            continue
        if prev.startswith('--') and '=' not in prev and k - 1 > i:
            continue   # the value of an option (e.g. `--request <id>`)
        return t
    return None


def effect(tool, inp):
    """A short name of the effective action this tool call is, or None."""
    def env_list(name, default):
        v = os.environ.get(name)
        return [x for x in v.split('\n') if x.strip()] if v else default
    if any(re.search(p, tool or '') for p in env_list('BOARD_ASKS_EFFECT_TOOLS', EFFECT_TOOLS_DEFAULT)):
        return tool
    if tool == 'Bash':
        cmd = (inp or {}).get('command') or ''
        pats = env_list('BOARD_ASKS_EFFECT_BASH', EFFECT_BASH_DEFAULT)
        for seg in _segments(cmd):
            toks = _tokens(seg)
            if _reads_only(toks) and not re.search(r'(?<![<>])>{1,2}', seg):
                continue   # grep / sed -n / cat of the engine or the ledger reads, it settles nothing
            if _runs_script(toks, 'board_asks.py'):
                sub = _subcommand(toks, 'board_asks.py')
                if sub is None or sub in ASKS_FREE_CMDS:
                    continue   # asking, listing, reading the ledger and --selftest / --help are never stopped
                return 'Bash (board_asks.py)'   # answer / withdraw / a hook run by hand would settle a pending guess
            if re.search(r'board_asks\b[^\n]*\b(answer|withdraw)\b', seg):
                return 'Bash (board_asks)'
            if _runs_script(toks, 'board.py') and _subcommand(toks, 'board.py') in BOARD_EFFECT_CMDS:
                return 'Bash (board.py)'
            if any(re.search(p, seg) for p in pats):
                return 'Bash'
        return None
    if tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'):
        fp = (inp or {}).get('file_path') or ''
        return f'{tool} {fp}' if any(re.search(p, fp) for p in env_list('BOARD_ASKS_EFFECT_PATHS', EFFECT_PATH_DEFAULT)) else None
    return None


def approval_effect(tool, inp):
    """Operations that need their own authority after a grouped decision."""
    if re.search(r'__(?:send_email|send_message|post_message|publish)$', tool):
        return tool
    if tool != 'Bash':
        return None
    for segment in _segments((inp or {}).get('command')):
        tokens = _tokens(segment)
        if any(_subcommand(tokens, script) in ('approve', 'apply')
               for script in ('agent-rule-guard.py', 'manuscript-claim-guard.py')):
            return '保護された変更の承認の記録・適用'
        if _subcommand(tokens, 'board.py') == 'approve-edit':
            return '掲示板の変更承認'
        if re.search(r'(?:send_mail|send-inline-image-mail|send-announce|discord-post)\.py\b[^\n]*\s--send(?:\s|$)', segment):
            return '外への送信'
        if _subcommand(tokens, 'codex-mail.py') == 'send' and '--dry-run' not in tokens:
            return '外への送信'
    return None


ASK_RE = re.compile(r'決めてほしい|決めてください|答えてください|教えてください|してよいですか|でよいですか|よいですか|いいですか|どうしますか|はい\s*[/／]\s*直す|ご判断')
# An asking phrase that does not ask the owner here (each measured in a send-back of the Stop check):
# reported words ("worker が決めてほしいと言った細かい 4 つは、 検収で決まり…"),
REPORTED_AFTER = re.compile(r'^\s*(?:と(?:言|い[っうわ]|書|頼|求|伝|聞|尋|問|申|返|あ|の)|という|との|って)')
# the owner sent to another window ("その worker の窓から確認が出るので、 そこで答えてください"; "この窓で" still asks),
ROUTED_RE = re.compile(r'(?<!こ)の\s*(?:窓|ウィンドウ|セッション|session|画面)\s*(?:で|から|を開いて|に出)', re.I)
# an instruction on how to answer, with no question in the sentence ("本人は普段の言葉で答えてください"),
MANNER_ASKS = ('答えてください', '教えてください')
QUESTION_CONTENT = re.compile(r'か[、。\s」]|かを|かどうか|？|\?|どちら|どっち|どれ|どう|いつ|何|誰|おすすめ|推す|よいか|いいか')
# and a heading line ("**本人に決めてほしいもの**"), which is read together with the paragraph after it.
HEADING_PARA = re.compile(r'^\s*(?:#{1,6}\s\S.*|(?:[-*]\s*)?\*\*[^*\n]+\*\*\s*[:：]?|[^\n]{1,60}[:：])\s*$')
# Labels used as numbers for the owner (rule: a label is only appended to the content = claude-config
# conventions/concise-output.md#decision-questions, "作業側の符号だけで聞かない"; measured: the owner was told to
# answer "「H14 送って」" and "番号で", labels were listed without content ("H3・H12・H13 は…"), and put at line heads).
TYPE_VERB = r'(?:返して|返事して|答えて|お答え|言って|教えて|送って|打って|書いて|伝えて|選んで|どうぞ)'
QUOTE_TYPE_RE = re.compile(rf'「([^「」\n]*)」\s*(?:と|で|か)\s*(?:「([^「」\n]*)」\s*(?:と|で)\s*)?{TYPE_VERB}')
# only a request form ("番号で教えてください"), not the name of a matter ("番号で答えが返ってくる件") or a line number (行番号)
BY_NUMBER_RE = re.compile(r'(?<!行)(?:番号|印|記号|符号|ラベル)\s*で\s*(?:答えて|教えて|返して|お答え|お返事|どうぞ|選んで|指定して|伝えて|書いて|打って)')
NEGATED_AFTER = re.compile(r'^.{0,12}?(?:やめ|ない|不要|要ら|しな|なくて|ません|ず[、。])')
# the verb goes on in a past or ongoing form = a report of what someone did, not a request to the owner
# ("…本人が実際に番号で答えていた返事も含まれていました" was sent back, measured); "答えていただけますか" still asks
REPORTED_TAIL = re.compile(r'^(?:い(?:た(?!だ)|る|ます|まし)|お(?:り|ら))')
# a heading over questions for someone other than the owner ("<共同研究者の名>さんに聞くこと" over the questions the owner will put
# to a collaborator in a meeting) heads no ask of the owner (measured). The addressee is a role word, or a person with
# an honorific who is none of the owner's names (board.json `owner_names` / env BOARD_ASKS_OWNER_NAMES); without the
# owner's names a person is still counted (the owner is called by a family name with さん too, measured)
LIST_HEAD_RE = re.compile(r'^\s*(?:#{1,6}\s*)?(?:[-*・]\s*)?(?:\*\*)?\s*(?P<who>[^\n*:：「」]{1,24}?)\s*(?:に|へ)\s*'
                          r'(?:聞く|聞きたい|尋ねる|確かめる|確認する|伺う|質問する|問う|決めてほしい|答えてほしい)'
                          r'(?:こと|事|もの|点|質問)?\s*(?:\*\*)?\s*[:：]?\s*(?:\*\*)?\s*$')
THIRD_PARTY_ROLES = re.compile(r'共同研究者|共著者|先方|編集者|編集部|査読者|\breferee|\beditor|依頼元|検収係|指揮役|\bworker', re.I)
HONORIFIC_TAIL = re.compile(r'(?:さん|先生|氏|様|くん|君)$')
LIST_ITEM_RE = re.compile(r'^\s*(?:[-*・]|\d{1,2}\s*[.)、]|[(（]\d{1,2}[)）]|[①-⑳])\s*')
ORDINAL_TOKEN = re.compile(r'\d{1,2}\s*(?:つ目|番目|番)')
OWN_MARK = 'board-asks:'   # the start of this hook's Stop reasons (the app records them as "Stop hook feedback: board-asks: …")
SEEN_MAX = 400


def _state_dir():
    d = Path(os.environ.get('BOARD_ASKS_STATE_DIR') or (Path.home() / '.claude' / 'state' / 'board-asks'))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(session):
    return re.sub(r'[^A-Za-z0-9_-]', '_', session or 'unknown')[:80]


def _state_file(session):
    return _state_dir() / f'{_safe(session)}.json'


def guess_marker(session):
    """A file that exists while this session's latest answer is a guess: a hook can test it before starting Python."""
    return _state_dir() / f'{_safe(session)}.guess'


def _group_turn_marker(session):
    return _state_dir() / f'{_safe(session)}.group-answer'


def _advance_group_turn(session, prompt, reply):
    marker = _group_turn_marker(session)
    # An answer to a displayed group line must stay separate from an approval even if another
    # window already closed every candidate while this reply was visible.
    text = unicodedata.normalize('NFKC', prompt).strip()
    if (GROUP_AFFIRM.fullmatch(text) or GROUP_LATIN_AFFIRM.fullmatch(text) or _whole_count(text) is not None):
        if any(line.startswith(GROUP_PREFIX) and line.endswith(GROUP_SUFFIX) for line in reply.splitlines()):
            marker.write_text(json.dumps([_key('prompt', prompt), _key('reading', reply.strip())]))
            return
    if not marker.exists():
        return
    with contextlib.suppress(FileNotFoundError, ValueError):
        prompt_key, reading_key = json.loads(marker.read_text())
        if prompt_key != _key('prompt', prompt) or (reply.strip() and reading_key != _key('reading', reply.strip())):
            marker.unlink()


def _read_file(session):
    return _state_dir() / f'{_safe(session)}.read'


def _read_log(session):
    """[(key, time)] of the last prompts hook_prompt read in this session."""
    try:
        return [(str(k), str(t)) for k, t in json.loads(_read_file(session).read_text())['read']]
    except (OSError, ValueError, TypeError, KeyError):
        return []


def _note_read(session, words, when):
    """Keep what hook_prompt read and when it began, so that a message it never saw can be told from one it could not
    bind. The time is the one before the words were bound: the message that made a guess is not newer than the guess."""
    with contextlib.suppress(OSError):
        _read_file(session).write_text(json.dumps({'read': _read_log(session)[-199:] + [(_key('prompt', words), when)]}))


def _unsettled(session, guess, add=0):
    """How many of the owner's messages have left this guess unsettled."""
    f = _state_dir() / f'{_safe(session)}.unsettled'
    n = 0
    with contextlib.suppress(OSError, ValueError, AttributeError, TypeError):
        rec = json.loads(f.read_text())
        n = int(rec.get('n') or 0) if rec.get('guess') == guess.get('created_at') else 0
    if add:
        n += add
        with contextlib.suppress(OSError):
            f.write_text(json.dumps({'guess': guess.get('created_at'), 'n': n}))
    return n


def confirms_shown(transcript, guess, tail_bytes=4 << 20):
    """How many replies since this guess showed the owner a line that confirms one of its candidates."""
    seen, cands, since = set(), guess.get('candidates') or [], guess.get('created_at') or ''
    try:
        with open(transcript, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - tail_bytes))
            data = f.read().decode('utf-8', 'replace').splitlines()
    except (OSError, TypeError):
        return 0
    for line in data:
        with contextlib.suppress(ValueError):
            rec = json.loads(line)
            if not isinstance(rec, dict) or rec.get('isSidechain') or (rec.get('timestamp') or '') <= since:
                continue
            role, texts = _texts(rec)
            for tx in texts if role == 'assistant' else ():   # a reply is written again as it grows: the same text is one
                if any(_is_confirm_line(ln) and bare_labels(ln, cands) for ln in prose_only(tx).splitlines()):
                    seen.add(((rec.get('message') or {}).get('id') or rec.get('timestamp'), tx.strip()))
    return len(seen)


def _is_confirm_line(ln):
    return not BLOCK_RE.search(ln) and bool(READ_LINE.search(ln) or CONFIRM_LINE.search(unicodedata.normalize('NFKC', ln)))


def _bound_file(session):
    return _state_dir() / f'{_safe(session)}.bound'


QUOTED_RE = re.compile(r'「[^「」\n]*」|『[^『』\n]*』|`[^`\n]*`|"[^"\n]*"')


def unquoted(text):
    """The text without phrases in Japanese brackets, inline code and double quotes: prose that explains a rule quotes
    the asking phrase without asking anyone (measured). Nested brackets are removed from the inside out (measured: an
    RCA citing 「「H14 送って」 と返して」 left the outer remainder in the prose)."""
    t, prev = text or '', None
    while prev != t:
        prev, t = t, QUOTED_RE.sub('', t)
    return t


def prose_only(text):
    """The reply without fenced code and quoted lines: drafts for third parties (mail, posts) sit there (measured)."""
    out, in_code = [], False
    for line in (text or '').splitlines():
        if line.strip().startswith('```'):
            in_code = not in_code
            continue
        if not in_code and not line.lstrip().startswith('>'):
            out.append(line)
    return '\n'.join(out)


def _sentence_at(text, i):
    """The sentence (between 。！？ or line breaks) that holds position i."""
    start = max(text.rfind(c, 0, i) for c in '。！？!?\n') + 1
    ends = [j for j in (text.find(c, i) for c in '。！？!?\n') if j >= 0]
    return text[start:(min(ends) + 1 if ends else len(text))]


# A paragraph put to another session: its heading or first line names a session's role as the one asked ("指揮所に決めてほしい
# こと", "決めてほしいこと (指揮所へ)"). Measured: workers and reviewers wrote such lines to the window that asked for the
# work, and each was sent back as a question to the owner without a label. A line that also names the owner still counts.
DESK = r'(?:指揮所|指揮役|検収所|検収係|書記所|書記係|依頼元)(?:さん)?'
# the phrase that hands the decision over ("指揮所に決めてほしいこと", "検収で決めてほしい 5 点", "指揮所が決めること"): a noun, a
# count or the end follows; "指揮所に決めてもらう前に" is no such phrase
DESK_ASK_RE = re.compile(rf'(?:検収で|{DESK}\s*に\s*(?:は|も)?)\s*(?:決めて|判断して|答えて|選んで)\s*(?:ほしい|もらう|もらいたい)'
                         rf'(?=\s*(?:こと|点|問い|件|の(?:は|が)|と(?:挙|し)|必要|[0-9０-９*(（:：]|$))|{DESK}\s*が\s*決める(?=こと|点)', re.M)
# the addressee of a whole heading: "決めてほしいこと (指揮所へ)" / "指揮所へ:"
DESK_LINE_RE = re.compile(rf'[(（]\s*[^()（）\n]{{0,12}}{DESK}\s*(?:へ|宛て?|に聞いてい[^()（）\n]{{0,6}})\s*[)）]'
                          rf'|^[\s*#>・-]*[^\n:：]{{0,8}}{DESK}\s*(?:へ|への申し送り|への問い|宛て?)\s*(?:[*(（:：]|$)', re.M)


def to_desk(para, names=()):
    """The paragraph hands its question to another session's role. Counted as the owner's all the same: a first line that
    names the owner, a paragraph that asks politely or with a question mark anywhere (found in review: "この件は指揮所が決める
    形にしてよいですか？" asks the owner), and a first line that asks something besides."""
    u = unquoted(para or '')
    first = next((ln for ln in u.splitlines() if ln.strip()), '')
    if '本人' in first or any(n in first for n in names) or ASKS_ANYWHERE_RE.search(u) or OPEN_ASK_RE.search(u):
        return False
    if not (DESK_ASK_RE.search(first) or DESK_LINE_RE.search(first)):
        return False
    rest = ''.join('' if DESK_LINE_RE.search(p) else DESK_ASK_RE.sub('', p) for p in re.split(r'(?<=。)', first))
    return not owner_ask_in(rest) and not one_word_ask(rest)


def owner_ask_in(para):
    """The asking phrase by which this paragraph asks the owner here, or None. Not counted: phrases in quotes, reported
    words, an owner sent to answer in another window, and an instruction on how to answer with no question in it."""
    u = unquoted(para)
    for m in ASK_RE.finditer(u):
        if REPORTED_AFTER.match(u[m.end():]):
            continue
        sent = _sentence_at(u, m.start())
        if ROUTED_RE.search(sent):
            continue
        if m.group(0) in MANNER_ASKS and not QUESTION_CONTENT.search(sent):
            continue
        return m.group(0)
    return None


def owner_names(root=None):
    """The names the owner is called by: env BOARD_ASKS_OWNER_NAMES (comma separated), else board.json `owner_names` of
    the board at root, else none (fail-open: an unreadable board names none)."""
    env = os.environ.get('BOARD_ASKS_OWNER_NAMES')
    if env is not None:
        return [n.strip() for n in env.split(',') if n.strip()]
    if not root:
        return []
    try:
        sys.path.insert(0, str(HERE))
        import board_config as bc
        return [n for n in (bc.load(root).get('owner_names') or []) if isinstance(n, str) and n.strip()]
    except Exception:
        return []


def third_party_list(para, names=()):
    """True when the paragraph is a list of questions headed for someone other than the owner (LIST_HEAD_RE on its first
    line): the addressee is a role word, or a person with an honorific who is none of the owner's names (names)."""
    lines = (para or '').strip().splitlines()
    m = LIST_HEAD_RE.match(lines[0]) if lines else None
    if not m:
        return False
    who = m.group('who').strip()
    if '本人' in who or any(n in who for n in names):
        return False
    return bool(THIRD_PARTY_ROLES.search(who)) or (bool(names) and bool(HONORIFIC_TAIL.search(who)))


def paragraphs(text):
    """Paragraphs split at blank lines; a one-line heading is joined to the paragraph after it (the heading may carry the
    asking phrase and the list under it the questions, or the list may carry the labels), and over one paragraph of
    introduction that asks nothing to the ask block after it (measured: "決めてほしいこと", an introduction and the tool's
    block were sent back as a question without a label)."""
    raw = [p for p in re.split(r'\n\s*\n', text or '') if p.strip()]
    out, i = [], 0
    while i < len(raw):
        p = raw[i]
        if '\n' not in p.strip() and HEADING_PARA.match(p.strip()) and i + 1 < len(raw):
            intro = raw[i + 1]
            over = (i + 2 < len(raw) and BLOCK_RE.search(raw[i + 2]) and not BLOCK_RE.search(intro)
                    and not ASKS_ANYWHERE_RE.search(unquoted(intro)) and not owner_ask_in(intro) and not one_word_ask(intro))
            out.append('\n'.join(raw[i:i + 3]) if over else p + '\n' + intro)
            i += 3 if over else 2
            continue
        out.append(p)
        i += 1
    return out


def _key(kind, text):
    return kind + ':' + hashlib.sha256(_norm(text).encode('utf-8')).hexdigest()[:16]


def turn_window(transcript, tail_bytes=4 << 20):
    """(assistant text written since the previous Stop, whether the previous Stop was this hook's send-back).
    The desktop app writes a `system` / `stop_hook_summary` record after every Stop's hooks have finished, so at Stop
    time the last such record belongs to the previous Stop. (None, None) when the tail holds none (first Stop of a
    session, or a harness that does not write it): the caller then reads the text since the owner's last words."""
    rows = []
    try:
        with open(transcript, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return None, None
    for line in data:
        with contextlib.suppress(ValueError):
            rec = json.loads(line)
            if not isinstance(rec, dict) or rec.get('isSidechain'):
                continue
            if rec.get('type') == 'system' and rec.get('subtype') == 'stop_hook_summary':
                rows.append(('stop', ''))
                continue
            role, texts = _texts(rec)
            for tx in texts:
                if role == 'assistant':
                    rows.append(('reply', tx))
                elif role == 'user' and tx.lstrip().startswith('Stop hook feedback'):
                    rows.append(('feedback', tx))
    stops = [i for i, (k, _) in enumerate(rows) if k == 'stop']
    if not stops:
        return None, None
    last = stops[-1]
    prev = stops[-2] if len(stops) > 1 else -1
    text = '\n\n'.join(tx for k, tx in rows[last + 1:] if k == 'reply')
    own = any(k == 'feedback' and OWN_MARK in tx for k, tx in rows[prev + 1:last])
    return text, own


# the reply says the owner's answer is awaited, or says which word to answer with
WAITING_RE = re.compile(r'答え(?:を|の)?\s*(?:お)?待|答えをお願い|待っている問い|返事を?待|承認待ち|承認が(?:要|必要)|で答えて(?:ください|もらえ)|お答えください')
# "これも含めてよければ 「それも」 と一言ください。 当てます": a word to answer with, in a paragraph about applying something,
# asks the owner whatever its sentence looks like (the same form asks to close a window far more often: those are left out)
ONE_WORD_RE = re.compile(r'「[^「」\n]{1,20}」\s*(?:と|で|を)?\s*(?:一言|ひとこと)(?:だけ)?\s*(?:ください|下さい|お願い|いただ|もらえ)')
ONE_WORD_APPLY = re.compile(r'当て(?:る|て|ます)|差し替え(?:る|ます)|入れ(?:る|ます)')


def reply_parts(transcript, tail_bytes=4 << 20):
    """(parts, boxes, key) since the owner's last words: each assistant text and each question box (its recap and ask) as
    one part, the boxes' asks, and a key of those words. One part is the unit the write-time guard reads: a file's name in
    one reply and its value in the next do not make an approval."""
    parts, boxes, key = [], [], ''
    try:
        with open(transcript, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            data = f.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return parts, boxes, key
    for line in data:
        with contextlib.suppress(ValueError):
            rec = json.loads(line)
            if not isinstance(rec, dict) or rec.get('isSidechain'):
                continue
            role, texts = _texts(rec)
            if role == 'user' and any(tx.strip() and not tx.lstrip().startswith(NOT_HUMAN) for tx in texts):
                parts, boxes, key = [], [], str(rec.get('timestamp') or rec.get('uuid') or '') + _norm(' '.join(texts))[:80]
            if role != 'assistant':
                continue
            parts += [tx for tx in texts if tx.strip()]
            content = (rec.get('message') or {}).get('content')
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get('type') == 'tool_use' and str(b.get('name', '')).endswith('wrap_up'):
                    inp = b.get('input') if isinstance(b.get('input'), dict) else {}
                    parts.append(' '.join(str(inp.get(k) or '') for k in ('recap', 'ask')))
                    if str(inp.get('ask') or '').strip():
                        boxes.append(str(inp['ask']))
    return parts, boxes, key


def one_word_ask(para):
    return bool(ONE_WORD_RE.search(para) and ONE_WORD_APPLY.search(unquoted(para)) and not ROUTED_RE.search(unquoted(para)))


def approval_unshown(a, parts):
    """What no single part shows of an approval ask's file names and values ([] = one part shows them all, or the ask
    carries none)."""
    names, heads = approval_need(a)
    if not heads:
        return []
    best = None
    for part in parts or ['']:
        t = unicodedata.normalize('NFKC', part)
        miss = [n for n in names if n not in t] + [h[:8] for h in heads if h[:8] not in t.lower()]
        if not miss:
            return []
        best = miss if best is None or len(miss) < len(best) else best
    return best


def _content_words(text):
    """Words that name an ask's content (runs of kanji / katakana of 2+, latin words of 3+, dates) from its first 60 chars."""
    t = unicodedata.normalize('NFKC', text or '')[:60]
    return {w for w in re.findall(r'[一-龥々ァ-ヶー]{2,}|[A-Za-z]{3,}|\d{1,2}/\d{1,2}', t)}


def label_usage(text, labels, heads):
    """Places where the reply uses ask labels as numbers for the owner: [(kind, snippet)]. kind = type (the owner is told
    to answer by a label, a number or an ordinal), bare (two or more labels in a sentence without their content), head
    (a label at the head of a line). labels = labels this session may name; heads = label -> the ask's text."""
    t = unicodedata.normalize('NFKC', prose_only(text))
    u = unquoted(t)   # labels and phrases inside quotes are cited, not used (measured: an RCA quoting "H3・H12・H13 は")
    known = sorted({lb for lb in labels if lb in heads}, key=len, reverse=True)
    kl = '(?<![A-Za-z0-9])(?:' + '|'.join(map(re.escape, known)) + ')(?![0-9])' if known else None
    out = []
    for m in QUOTE_TYPE_RE.finditer(t):
        inner = ' '.join(x for x in m.groups() if x)
        before = t[t.rfind('\n', 0, m.start()) + 1:m.start()]
        if before.count('「') > before.count('」'):
            continue   # inside an outer quote = a cited example (measured: an RCA quoting 「「H14 送って」 と返してください」)
        if ORDINAL_TOKEN.search(inner) or (kl and re.search(kl, inner)):
            out.append(('type', m.group(0)))
    for m in BY_NUMBER_RE.finditer(u):
        if not NEGATED_AFTER.match(u[m.end():]) and not REPORTED_TAIL.match(u[m.end():]):
            out.append(('type', _sentence_at(u, m.start()).strip()))
    if kl:
        flat = BLOCK_RE.sub(r' \1 ', u)
        run = re.compile(rf'{kl}(?:\s*(?:[・、,，〜~]|と|\s)\s*{kl})+')
        for m in run.finditer(flat):
            sent = _sentence_at(flat, m.start())
            named = re.findall(kl, m.group(0))
            # a label whose ask has no content word to look for is not judged (nothing to compare)
            if any(_content_words(heads[lb]) and not any(w in sent for w in _content_words(heads[lb])) for lb in named):
                out.append(('bare', sent.strip()))
        head_re = re.compile(rf'^[ \t]*(?:[-*・][ \t]*)?(?:\*\*)?[ \t]*(?:〔問[ \t]*)?{kl}[ \t]*(?:〕)?[ \t]*(?:\*\*)?(?=[\s:：、.)）]|$)', re.M)
        src, prev = t, None
        while prev != src:   # blank quotes from the inside out, keeping positions (line starts stay where they are)
            prev, src = src, QUOTED_RE.sub(lambda x: ' ' * len(x.group(0)), src)
        for m in head_re.finditer(src):
            end = src.find('\n', m.start())
            out.append(('head', t[m.start():end if end >= 0 else len(t)].strip()))
    seen, uniq = set(), []
    for kind, snip in out:
        if (kind, snip) not in seen:
            seen.add((kind, snip))
            uniq.append((kind, snip))
    return uniq


GROUPABLE_HELP = ('--groupable は内向きの choice か政策・作業方針の検討の policy で、 おすすめがあり、'
                  ' 送信・公開・支払い・候補の適用・道具の許可など別の承認を兼ねない問いだけに使える。')
GROUP_CHANGED = 'まとめ確認の問いか推す答えが変わった。 いま開いている問いを改めて示す。'
GROUP_PREFIX = 'まとめ確認 — '
GROUP_SUFFIX = '。以上をこの案で進めると読みました。よいですか'
GROUP_HELP = ('まとめるなら、 掲示板の問いとおすすめをそのまま使う。'
              ' board_asks.py group-reading (--label で対象を選べる) の一行だけを本人に見せ、'
              '「はい」「よい」「yoi」 のいずれかで確かめる。 別の承認の表示・問い・箱は別の返事で扱う。')
GROUP_LIMIT = 3000
GROUP_ITEM_LABEL = re.compile(r' \(([A-Z]\d{1,5})\)」')
GROUP_BLOCKED_WORDS = re.compile(
    r'送(?:信|る|って|付)|発送|公開|投稿|支払|決済|振込|承認|認可|権限|保護|設定|規則|添付|返信|メール|連絡|約束|'
    r'フック|道具の許可|@|[¥$€]\s*\d|\d\s*(?:円|万円|ドル)|'
    r'\b(?:send|sending|email|mail|publish|publication|post|pay|payment|approve|approval|permission|'
    r'protected|guard|hook|config|settings|sha-?256)\b', re.I)


def _groupable(ask):
    if (ask.get('groupable') is not True or ask.get('ground') not in ('choice', 'policy')
            or not (ask.get('recommend') or '').strip()
            or any(ask.get(key) for key in ('evidence', 'denied', 'applied'))):
        return False
    text = unicodedata.normalize('NFKC', '\n'.join(
        ask.get(key) or '' for key in ('about', 'effect', 'text', 'recommend', 'prior')))
    return not (GROUP_BLOCKED_WORDS.search(text) or _FILE_TOKEN.search(text.lower()) or _HEAD_TOKEN.search(text.lower()))


def _group_revision(ask):
    # Include the reword history so changing something and then putting it back still invalidates the display.
    payload = {key: val for key, val in ask.items() if key != 'answers'}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _group_display(reply, previous, st, session):
    """The single complete output of list --open --block, visible as the latest assistant reply."""
    labels = labels_in(reply)
    others = set(labels_in(prose_only(previous))) - set(labels)
    if not labels or any(st.get(lb, {}).get('status') == 'open' for lb in others):
        return []
    rows = [st.get(lb, {}) for lb in labels]
    if any(a.get('status') != 'open' or not _same_session(a.get('session'), session) for a in rows):
        return []
    displayed = format_block([dict(a, status='made', message='') for a in rows])
    return labels if reply.strip() == displayed.strip() else []


def _group_reading(guess, st, labels):
    if not guess or not labels or len(set(labels)) != len(labels):
        return ''
    group = guess.get('group') or {}
    versions = group.get('versions') or {}
    if group.get('whole') and (set(labels) != set(versions) or group.get('count') not in (0, len(labels))):
        return ''
    if any(lb not in versions or lb not in (guess.get('candidates') or []) for lb in labels):
        return ''
    pieces = []
    for lb in labels:
        a = st.get(lb, {})
        if a.get('status') != 'open' or not _groupable(a) or versions[lb] != _group_revision(a):
            return ''
        question, recommendation = (' '.join(a[key].split()) for key in ('text', 'recommend'))
        pieces.append(f'「{question} → {recommendation} ({lb})」')
    line = GROUP_PREFIX + '、'.join(pieces) + GROUP_SUFFIX
    if len(line) <= GROUP_LIMIT and GROUP_ITEM_LABEL.findall(line) == list(labels):
        return line
    return ''


def _group_formable(guess, st):
    """A grouped confirmation line can be made for this guess's scope: all of it for an answer to the whole list, at
    least one question for an answer to some. A scope no line can confirm (questions that may not be grouped, a list
    that was not displayed whole) waits for nothing: the single-question confirmation settles it (measured: an answer
    to "all" over questions that needed their own approval kept every action stopped, and the owner's "はい" to the
    agent's one-question reading line was read as an answer to a grouped line that the tool refused to make)."""
    group = (guess or {}).get('group') or {}
    versions = list(group.get('versions') or {})
    if not versions:
        return False
    if group.get('whole'):
        return bool(_group_reading(guess, st, versions))
    return any(_group_reading(guess, st, [lb]) for lb in versions)


def _label_confirmation(text):
    rest = LABEL_RE.sub(' ', text)
    return LABEL_ONLY_REST.fullmatch(rest) or is_confirm(re.sub(r'^[\sではがを、。,]*', '', rest))


def _group_prompt(prompt, w0, w1, res, guess, st, session):
    """A grouped result and its displayed reading, or None to use the ordinary single-question path."""
    t = unicodedata.normalize('NFKC', prompt).strip()
    group = (guess or {}).get('group') or {}
    whole = _whole_count(t)
    affirmed = GROUP_AFFIRM.fullmatch(t) or GROUP_LATIN_AFFIRM.fullmatch(t)
    reply = w0.strip()
    if group and GROUP_PREFIX not in reply and (affirmed or is_confirm(t)):
        # The owner confirms the kind of confirmation the agent showed last: with no grouped line in the reply, a
        # short yes goes to the one-question reading line, and with no line that could be made it does too.
        _, single = _confirm_line(w0, guess.get('candidates') or [])
        if len(single) == 1 or not _group_formable(guess, st):
            return None, '', ''
    repeated = group.get('whole') and t == unicodedata.normalize('NFKC', guess['quote']).strip()
    if group and (affirmed or repeated):
        labels = GROUP_ITEM_LABEL.findall(reply)
        if reply.startswith(GROUP_PREFIX) and reply == _group_reading(guess, st, labels):
            return dict(binding='confirmed', labels=labels, candidates=[], defer=False), reply, ''
        if group.get('whole') or GROUP_PREFIX in reply or GROUP_LATIN_AFFIRM.fullmatch(t):
            return None, '', GROUP_CHANGED if GROUP_PREFIX in reply else GROUP_HELP
    # A command such as "send" or a mixed assent cannot use the old one-question fallback on a group line.
    if (group and (GROUP_PREFIX in reply or group.get('whole')) and is_confirm(t)
            and (not GROUP_INTENT.fullmatch(t) or res['binding'] != 'guess')):
        return None, '', GROUP_HELP
    if whole is None and not (res['binding'] == 'guess' and GROUP_INTENT.fullmatch(t)):
        return None, '', ''
    if res['binding'] == 'order' and not guess:
        return None, '', ''  # ordinary answer to a single displayed question

    visible = _group_display(w0, w1, st, session)
    versions = {lb: _group_revision(st[lb]) for lb in visible}
    if whole is not None and not visible and group.get('versions'):
        prev_versions = group['versions']
        if not set(bare_labels(reply, st)) - set(prev_versions):
            versions = prev_versions
    candidates = list(versions) or res['candidates'] or (guess or {}).get('candidates') or []
    if not candidates:
        return None, '', ''
    if whole is None and not versions:
        if len(candidates) != 1 or candidates[0] not in labels_in(prose_only(w0)):
            return None, '', ''
        a = st[candidates[0]]
        if not _same_session(a.get('session'), session):
            return None, '', ''
        versions = {candidates[0]: _group_revision(a)}
    scope = {'versions': versions, 'whole': whole is not None, 'count': whole}
    if not _group_formable({'group': scope, 'candidates': candidates}, st):
        return None, '', ''   # no grouped line can confirm this scope: an ordinary guess, settled one question at a time
    earlier = ((guess.get('earlier') or []) + [guess['quote']]) if guess else []
    return dict(binding='guess', labels=[], candidates=candidates, defer=False, group=scope, earlier=earlier), '', ''


def _confirm_line(w0, cands):
    """The agent's confirming line in its latest reply and the candidates it names. Ask blocks shown again
    (〔問 H12〕) are questions, not readings, and are skipped. The confirming line is a line that says what it read
    ("…と読みました") or asks back with the label at its end ("…進めてよいですか (H12)"); when several such lines name
    candidates, all the candidates they name are returned (two readings settle nothing). A line that only mentions a candidate ("H5 は後で聞きます", "H5 のメールを読みました") is not the
    reading. With no reading line that names one, the first line that names one stands in; with none, the first
    reading line (it names no label)."""
    lines = [ln for ln in prose_only(w0).splitlines() if ln.strip() and not BLOCK_RE.search(ln)]
    named = [(ln, bare_labels(ln, cands)) for ln in lines]
    named = [(ln, nm) for ln, nm in named if nm]
    reads = [(ln, nm) for ln, nm in named if _is_confirm_line(ln)]
    if reads:
        return reads[0][0], list(dict.fromkeys(lb for _, nm in reads for lb in nm))
    if named:
        return named[0]
    return next((ln for ln in lines if READ_LINE.search(ln)), ''), []


def _settle(g, res, prompt, w0, open_labels):
    """Read the owner's words while guess g is pending. Returns (res, why, drop):
    res = `confirmed` (bound to the one candidate the agent's reading line named, or to the only candidate when a
    reading line names none), `dismissed` (the guessed words were not an answer), or bind()'s own result (an answer by
    label or order, a new guess, or nothing); why = what to tell the agent when the words settle nothing ('' when
    there is nothing to say); drop = the owner answered otherwise (by label or order): the guess is dropped on the
    record before that answer is recorded, and the agent is told. `moved` = the agent's line read the guessed words as not an
    answer and the owner went on without turning that down: the guess is dropped and binds nothing."""
    original = g.get('candidates') or []
    cands = [lb for lb in original if lb in open_labels]
    t = unicodedata.normalize('NFKC', prompt or '').strip()
    first = t.splitlines()[0] if t else ''
    answered = res['binding'] in ('label', 'order', 'content')
    if NOT_ANSWER_OWNER.search(unquoted(first)) and not QUERY_LINE.search(first):
        if answered:
            return res, '', True   # "前のは答えじゃない。 H26 は延ばさない": drop the guess, record the answer
        return {'binding': 'dismissed', 'labels': [], 'candidates': cands, 'defer': False}, '', False
    if res['binding'] == 'label' and set(res['labels']) & set(cands):
        # "H34 です" / "H34 のこと" / "H34 の方" / "H34 で合ってる" only say which one: they confirm the reading
        if _label_confirmation(t):
            if len(res['labels']) != 1 or (g.get('group') or {}).get('whole'):
                return dict(binding='none', labels=[], candidates=[], defer=False), GROUP_HELP, False
            return dict(res, binding='confirmed'), '', False
        return res, '', True   # "H34 は延ばさない" is the owner's own answer: it replaces the guess
    if not is_confirm(t):
        if answered:
            return res, '', True
        line, named = _confirm_line(w0, original)
        one = (len(named) == 1 and named[0] in cands) or (not named and len(original) == len(cands) == 1 and bool(line))
        if one and NOT_ANSWER_READ.search(unquoted(line)):
            if DENIES_READ.search(first):
                return ({'binding': 'none', 'labels': [], 'candidates': [], 'defer': False},
                        '本人は、 答えではないという読みを断った。 今度は答えと読んで確かめる。', False)
            return res, '', 'moved'
        if res['binding'] == 'guess':
            return dict(res, earlier=(g.get('earlier') or []) + [g.get('quote') or '']), '', False
        return res, '本人の今の発言は、 確かめへの答え (短い肯定か、 答えではないという語) に読めなかった。', False
    line, named = _confirm_line(w0, original)
    if (len(named) == 1 and named[0] in cands) or (not named and len(original) == len(cands) == 1 and line):
        if NOT_ANSWER_READ.search(unquoted(line)):
            return {'binding': 'dismissed', 'labels': [], 'candidates': cands, 'defer': False}, '', False
        return {'binding': 'confirmed', 'labels': named or cands, 'candidates': [], 'defer': False}, '', False
    if answered:
        return res, '', True   # an answer to an ask block of the latest reply
    # the affirmation is not recorded as a new guess (it would replace the guessed words, the answer itself)
    why = (f'本人は肯定したが、 確かめの行 (「…と読みました」) が候補を 1 つに名指していない (名指した候補 {len(named)} 個)。'
           if named or line else '本人は肯定したが、 返事に確かめの行 (「…と読みました」) が無い。')
    return {'binding': 'none', 'labels': [], 'candidates': [], 'defer': False}, why, False


def hook_prompt(root, data, path=None, before=''):
    """UserPromptSubmit: bind the owner's words, record the answer, return what to tell the agent (or None).
    before = the time the words came, for words read late (hook_pretool)."""
    session = data.get('session_id') or _me(None)
    raw = data.get('prompt') or ''
    prompt = owner_words(raw)
    if not prompt:
        return _unread_note(root, session, raw, path)
    began = now_iso()
    out = _bind_prompt(root, session, prompt, data.get('transcript_path') or '', path, before)
    _note_read(session, prompt, began)
    return out


def _unread_note(root, session, raw, path):
    """A prompt under a tag this engine does not know is not read as an answer, and the agent is told so at once while a
    question is open here (measured: answers dropped without a word were noticed only when a later action was stopped)."""
    tag = unknown_head(raw)
    if not tag:
        return None
    recs = load(Path(path) if path else ledger_path(root))
    st = state(recs)
    open_here = [lb for lb in shown_by(recs, session) if st.get(lb, {}).get('status') == 'open']
    if not open_here:
        return None
    heads = '; '.join(f"{st[lb]['text'][:40]} ({lb})" for lb in open_here[-3:])
    return (f'⚠️ board-asks: 頭に <{tag}> の付いた発言を、 本人の答えとして読んでいない (この道具の知らない印。 開いた問い: {heads})。'
            ' 本人が答えた発言なら道具の読み落としなので、 本人に聞き直さず、 印の名を添えて依頼元か雑用の指揮役に 1 行で知らせる')


def _bind_prompt(root, session, prompt, transcript, path, before):
    p = Path(path) if path else ledger_path(root)
    prefix(p)   # keep the configured letter next to the ledger for hand-run asks
    recs = load(p)
    w0, w1 = windows(transcript, include_controls=True, before=before)
    _advance_group_turn(session, prompt, w0)
    st = state(recs)
    open_labels = [lb for lb, a in st.items() if a['status'] == 'open']
    if not open_labels:
        return None
    known = shown_by(recs, session)
    now, prev = labels_in(w0), labels_in(w1)
    g = pending_guess(recs, session, st)
    listed = numbered_outside_blocks(w0)
    res = bind(prompt, now, prev, open_labels, listed, known=known, asks=st, other_asks_now=listed and asks_outside_blocks(w0))
    quote, confirm, earlier, drop = prompt, '', [], False
    grouped, reading, group_why = _group_prompt(prompt, w0, w1, res, g, st, session)
    if group_why:
        return f'🔒 board-asks: まとめ確認の答えはまだ結んでいない。 {group_why}'
    if grouped:
        res = grouped
        if reading:
            quote, confirm, earlier = g['quote'], prompt, g.get('earlier') or []
        else:
            earlier = res.get('earlier') or []
    elif g:
        res, why, drop = _settle(g, res, prompt, w0, open_labels)
        if res['binding'] in ('confirmed', 'dismissed'):
            quote, confirm = g.get('quote') or '', prompt   # the guessed words are the answer; these confirmed them
            earlier = g.get('earlier') or []
        elif res['binding'] == 'guess':
            earlier = res.get('earlier') or []   # a new guess keeps the words of the one it replaces
        elif res['binding'] == 'none' and why:
            c = ', '.join(lb for lb in (g.get('candidates') or []) if lb in open_labels)
            n = _unsettled(session, g, add=1)
            how = ('返事の 1 行目で、 ' + CONFIRM_HOW + SETTLE_HOW if n < RETRY_MAX else f'本人の発言 {n} 回で解けていない。 ' + RETRY_HOW)
            return (f'🔒 board-asks: 本人の答え「{(g.get("quote") or "")[:60]}」 の推定はまだ解けていない (候補 {c})。 {why}'
                    ' 送る・決定を記録する・別の session に頼む・session を起こす・畳む操作は止まったまま。 ' + how)
    settles_nothing = res['binding'] == 'none' or (res['binding'] == 'guess' and not res['candidates'])
    if settles_nothing and not drop:
        return None
    dropped = ''
    if drop:
        answer(root, [], g.get('quote') or '', 'dismissed', session=session, path=p, from_hook=True, confirm=prompt,
               candidates=[lb for lb in (g.get('candidates') or []) if lb in open_labels], earlier=g.get('earlier'),
               reading='答えではないと読み、 本人が話を進めた' if drop == 'moved' else
               '本人が中身の名指しで別に答えた' if res['binding'] == 'content' else '本人が印か並びで別に答えた')
        why = '答えではないと読み、 本人が話を進めた' if drop == 'moved' else '本人が別に答えた'
        dropped = (f'推定「{(g.get("quote") or "")[:60]}」 は、 {why}ので捨てた (その候補の問いは開いたまま)。 ')
    if settles_nothing:
        return (f'board-asks: {dropped}止めを解いた。 本人の今の発言は、 どの問いにも結んでいない = 問いへの答えなら、 いつもどおり'
                ' answer で記録する')
    try:
        pending = answer(root, res['labels'], quote, res['binding'], session=session, candidates=res['candidates'],
                         path=p, from_hook=True, defer=res.get('defer', False), confirm=confirm, earlier=earlier,
                         reading=reading, group=res.get('group'), expected_guess=g if reading else None)
    except StaleGroup:
        return f'board-asks: {GROUP_CHANGED}'
    if res['binding'] == 'dismissed':
        return (f'board-asks: 本人の語「{quote[:60]}」 は答えでないと確かめた。 推定を捨て、 止めを解いた'
                ' (問いは開いたまま、 答えとしては記録していない)。 本人の頼み (問い返し・聞き直し) に答える')
    if res['binding'] == 'guess':
        heads = '; '.join(f"{st[lb]['text'][:40]} ({lb})" for lb in res['candidates'][:6])
        extra = ' 返事の中に問いの段のほかにも番号つきの見出し・一覧がある。' if numbered_outside_blocks(w0) else ''
        scope = res.get('group')
        if scope:
            line = _group_reading(pending, st, res['candidates'])
            how = GROUP_HELP
            if scope['whole'] and not line:
                how = CONFIRM_HOW + SETTLE_HOW   # no grouped line can be made: the one-question way settles it
        else:
            line = ''
            how = CONFIRM_HOW + SETTLE_HOW
        return (f'🔒 board-asks: {dropped}本人の答えの結び先が決まらない (候補: {heads}).{extra}'
                ' 送る・決定を記録する・別の session に頼む・session を起こす・畳む操作は止まる。 返事の 1 行目で、 '
                + how + ' 読む・調べる・下書きは止めない' + (f'\n{line}' if line else ''))
    heads = '; '.join(f"{st[lb]['text'][:40]} ({lb})" for lb in res['labels'])
    with contextlib.suppress(OSError):
        _bound_file(session).write_text(json.dumps(res['labels']))
    if res.get('defer'):
        return (f'board-asks: {dropped}本人の答えは {heads} の先送り (問いは開いたまま)。'
                ' 返事の 1 行目に問いの中身を書き、 印は後ろに添える')
    how = {'label': '印で', 'order': '直前の返事の問いの並びで', 'content': '問いの中身の名指しで',
           'confirmed': '確かめた読みで'}[res['binding']]
    words = (f' 本人の答えの語 =「{quote[:200]}」 (確かめの語「{confirm[:60]}」 は答えでない)。' if res['binding'] == 'confirmed'
             else '')
    if res['binding'] == 'content':
        rest = _content_lines(prompt, res['labels'], st)[1]
        if rest:   # a line with an answer that named no question: the agent confirms which one it answers
            words += (' 次の行はどの問いにも結んでいない (どの問いへの答えかは、 その問いの中身で名指して確かめる): '
                      + ' / '.join(f'「{ln[:60]}」' for ln in rest[:3]) + '。')
    return (f'board-asks: {dropped}本人の答えを {heads} に結んだ ({how})。{words} 返事の 1 行目に結んだ問いの中身を書き、'
            ' 印は後ろに添える (例: 「〈何の件か〉 を、 〈答えのとおり〉 進めます (H12)」)。'
            ' 本人の裁定なら、 その問いの key の記録 (TODO の decided など) に本人の答えの語のまま書く')


def hook_pretool(root, data, path=None):
    """PreToolUse: while this session's latest answer is an open guess, stop effective actions. A deny reason or None."""
    session = data.get('session_id') or _me(None)
    tool, inp = data.get('tool_name') or '', data.get('tool_input') or {}
    if _group_turn_marker(session).is_file() and (what := approval_effect(tool, inp)):
        return (f'🔒 board-asks: まとめ確認への答えを別の承認に使えないため、 {what} は止めた。 '
                '送る内容や保護された候補を別の返事で示し、その承認を受ける。')
    p = Path(path) if path else ledger_path(root)
    recs = load(p)
    g = pending_guess(recs, session)
    if not g:
        with _locked(p):
            g = pending_guess(load(p), session)
            if not g:
                with contextlib.suppress(FileNotFoundError):
                    guess_marker(session).unlink()   # settled elsewhere: let the entry stop starting Python
                return None
    eff = (approval_effect(tool, inp) if g.get('group') else None) or effect(tool, inp)
    if not eff:
        return None
    read_late = _read_missed(root, session, g, data.get('transcript_path') or '', path)
    if read_late:
        return read_late
    c = ', '.join(g.get('candidates') or [])
    # the way that can settle this guess (a grouped scope no line can confirm settles one question at a time)
    advice = GROUP_HELP if _group_formable(g, state(recs)) else CONFIRM_HOW + SETTLE_HOW
    head = (f'🔒 board-asks: 本人の答え「{(g.get("quote") or "")[:60]}」 の結び先が決まっていない (候補 {c}) ので、 {eff} は止めた。')
    shown = confirms_shown(data.get('transcript_path') or '', g)
    if shown >= RETRY_MAX:
        return (head + f' 確かめはもう {shown} 回見せた。 本人がまだ答えていないなら、 この操作は後に回して答えを待つ'
                ' (返事のたびに同じ確かめを書かない)。 答えたのに止まっているなら、 ' + RETRY_HOW)
    return head + ' 先に返事の 1 行目で、 ' + advice


def _later(iso, seconds):
    """An ISO time some seconds later, to the second ('' when it cannot be read)."""
    try:
        t = dt.datetime.fromisoformat(str(iso).replace('Z', '+00:00')) + dt.timedelta(seconds=seconds)
    except ValueError:
        return ''
    return t.strftime('%Y-%m-%dT%H:%M:%S')


def _read_missed(root, session, g, transcript, path):
    """Read the owner's words that came after this guess and that hook_prompt never read (the hook failed, or the app
    changed how it wraps a message), with the replies as they stood when each came. The agent is told what was read and
    repeats the stopped action: it sees the binding before anything runs."""
    notes = []
    for when, words in missed_words(session, transcript, g.get('created_at') or ''):
        if when[:19] <= _later(g.get('created_at'), 5) and _key('prompt', words) == _key('prompt', g.get('quote') or ''):
            continue   # the guessed answer itself, stamped a moment after the guess
        out = hook_prompt(root, {'session_id': session, 'prompt': words, 'transcript_path': transcript}, path=path, before=when)
        if out:
            notes.append(f'「{words[:60]}」 → {out}')
    if not notes:
        return None
    return ('🔒 board-asks: 本人の発言のうち、 道具が読み落としていた分をいま読んだ: ' + ' / '.join(notes)
            + ' この操作は 1 回だけ止めた。 上の読みで答えが結ばれていれば、 同じ操作をもう一度打つ')


def _first_line(text):
    return next((ln for ln in (text or '').splitlines() if ln.strip()), '')


def _seen(sf):
    try:
        return list(json.loads(sf.read_text()).get('seen') or [])
    except (OSError, ValueError, AttributeError):
        return []


_HEAD_TOKEN = re.compile(r'(?<![0-9A-Za-z])[0-9a-f]{8,64}(?![0-9A-Za-z])')
_FILE_TOKEN = re.compile(r'[\w./~-]*[\w-]\.(?:py|sh|md|json|jsonl|txt|ya?ml|toml|js|ts|tex|rules|conf)(?![\w])')


def approval_parts(text):
    """An approval ask's file names and candidate SHA-256 heads (hex of 8+ characters with a letter in it), as written in
    the ask. Empty heads = not an ask the guard approves by file and head."""
    t = unicodedata.normalize('NFKC', text or '')
    heads = [h for h in dict.fromkeys(_HEAD_TOKEN.findall(t)) if re.search('[a-f]', h)]
    names = list(dict.fromkeys(os.path.basename(m) for m in _FILE_TOKEN.findall(t)))
    return names, heads


def mentioned_labels(text, labels):
    """Which of these labels the text names: bare or block form, and ranges ("H193〜H195", "H193-195")."""
    t = unicodedata.normalize('NFKC', text or '')
    out = list(bare_labels(t, labels))
    for m in re.finditer(r'(?<![A-Za-z0-9])([A-Za-z]+)(\d+)\s*〕?\s*[〜~-]\s*(?:〔問\s*)?(?:\1)?(\d+)(?![0-9])', t):
        lo, hi = int(m.group(2)), int(m.group(3))
        if lo < hi <= lo + 50:
            for k in range(lo, hi + 1):
                lb = f'{m.group(1)}{k}'
                if lb in labels and lb not in out:
                    out.append(lb)
    return out


def approval_gaps(text, st):
    """[(label, [missing names and heads])] for each open approval ask (ground rule / protected, with candidate heads in
    its text) the reply names without the file names and heads its text carries. The guard records the owner's answer
    as an approval only when one reply since the owner's previous words shows each file's name and the head of the
    candidate's SHA-256 (claude-config conventions/agent-rule-ownership.md#approval); measured: the asks carried both,
    the reply re-listing them summed them up in one line, and the owner's answers could not be recorded. It reads this
    one reply; hook_stop leaves out the only open ask an earlier reply of the same stretch already showed whole."""
    t = unicodedata.normalize('NFKC', text or '')
    tl = t.lower()
    open_judged = [lb for lb, a in st.items() if a.get('status') == 'open' and a.get('ground') in JUDGED]
    gaps = []
    for lb in mentioned_labels(t, open_judged):
        names, heads = approval_need(st[lb])
        if not heads:
            continue
        miss = [n for n in names if n not in t] + [h[:8] for h in heads if h[:8] not in tl]
        if miss:
            gaps.append((lb, miss))
    return gaps


# Added to the send-backs that ask for an addendum with a question or a way to answer: the turn-closing box was shown
# before the addendum and still holds its own question (measured: an addendum's answer word was the box's button word
# for another question, and the owner's one word answer could be read as either; claude-config
# conventions/concise-output.md#question-button-same-words 4). The send-back's own judgement is unchanged.
BOX_WORDS_NOTE = ('turn の終わりの箱 (次の一手の欄) が別の問いで開いているなら、 追記の答え方の語を箱のボタンと違う語にするか、'
                  ' その問いで箱を出し直す')


def hook_stop(root, data, path=None):
    """Stop: record the ask labels the reply printed; send back once (a) a reply that asks the owner in a paragraph
    without an ask label, (b) a reply after a bound answer whose first line does not name the bound label, (c) a reply
    that uses labels as numbers for the owner (tells the owner to answer by a label or a number, lists labels without
    their content, or puts a label at the head of a line).
    It reads only the text written since the previous Stop (turn_window), and never sends back the same paragraph or
    sentence twice (its key is kept in the session's state file): the first version read everything since the
    owner's last words and keyed the send-back on the tail of that text, so each later turn started by a task
    notice or another session's message sent the same earlier paragraph back again (measured, many times in one window).
    A continuation after another hook's send-back is judged (its addendum is new text); one after this hook's own
    send-back, or of an unknown shape, is not (hook-authoring.md#stop-hook-active-other-hooks)."""
    session = data.get('session_id') or _me(None)
    p = Path(path) if path else ledger_path(root)
    tp = data.get('transcript_path') or ''
    w0, _ = windows(tp)
    labels = labels_in(w0)
    if labels:
        mark_shown(root, labels, session=session, path=p)
    bf = _bound_file(session)
    bound = []
    with contextlib.suppress(OSError, ValueError):
        bound = json.loads(bf.read_text())
    with contextlib.suppress(FileNotFoundError):
        bf.unlink()
    turn, own = turn_window(tp)
    if data.get('stop_hook_active') and (own is None or own):
        return None
    text = w0 if turn is None else turn
    sf = _state_file(session)
    seen = _seen(sf)
    new = []
    msgs = []
    recs = load(p)
    st = state(recs)
    first_line = _first_line(w0)
    named = bare_labels(first_line, bound)
    missing_content = []
    if len(bound) > 1:
        for lb in bound:
            question = ' '.join(st.get(lb, {}).get('text', '').split())
            if not question or (question not in first_line and not (_content_words(question) & _content_words(first_line))):
                missing_content.append(lb)
    if bound and not data.get('stop_hook_active') and (set(named) != set(bound) or missing_content):
        k = _key('bound', ','.join(bound) + _first_line(w0))
        if k not in seen:
            new.append(k)
            msgs.append(f'返事の 1 行目に、 本人の答えを結んだ問いの中身と、 その後ろに印 ({", ".join(bound)}) を書いていない'
                        ' (例: 「〈何の件か〉 を、 〈答えのとおり〉 進めます (H12)」)')
    known = [lb for lb in shown_by(recs, session) if lb in st] + [lb for lb in labels if lb in st]
    g = pending_guess(recs, session, st)
    allowed = set(known) | set((g or {}).get('candidates') or [])
    loose = []
    names = owner_names(root)
    under_third = False   # inside a question list headed for someone else (its heading, then its list items)
    for para in paragraphs(prose_only(text)):
        first = para.strip().splitlines()[0] if para.strip() else ''
        if LIST_HEAD_RE.match(first):
            under_third = third_party_list(para, names)
        elif not (under_third and LIST_ITEM_RE.match(first)):
            under_third = False
        if ((owner_ask_in(para) or one_word_ask(para)) and not BLOCK_RE.search(para) and not bare_labels(para, sorted(allowed))
                and not under_third):
            if to_desk(para, names):
                continue
            k = _key('loose', para)
            if k not in seen and k not in new:
                new.append(k)
                loose.append(para.strip().splitlines()[0][:60])
    if loose:
        here = Path(__file__).resolve()
        msgs.append('本人に答えを求める段に、 掲示板の問いの印 (〔問 H12〕 の形) が付いていない'
                    f' (「{loose[0]}」 ほか)。 立場 (前提・定義・読みの確かめ) の話なら、 問いは立てず、 その文を「仮にこう置いた」 に直す'
                    f' (claude-config/conventions/concise-output.md#thinking-not-asked)。 許しか、 人に見せる物の形か、 事務の選びなら、 問いを立ててから (python3 {here} ask --root <掲示板> --about \'<何の話か 1 文>\''
                    ' --effect \'<変えると何が変わるか>\' --text … --recommend … --ground <理由>、'
                    f' 理由が {" か ".join(PRIOR_GROUNDS)} なら --prior-term <引いた語> --prior \'<前の決定・額・約束と出どころ>\'、'
                    f' 理由が {"・".join(limits.WAITING_GROUNDS)} なら {limits.WAITING_FORM})、'
                    ' 短い追記に「上の問いを台帳に立てた」 の 1 行と、'
                    ' 道具が出した問いの段 (中身が先、 印は後ろ) を貼る。 本人に印や番号で答えるよう求める文は書かない'
                    ' (「上の番号は使わない」 は本人に印を使えと言う文に読まれた = 実測)。'
                    ' 本人の裁定が要らない問いなら、 問わずに決めて報告する追記にする')
    heads = {lb: a.get('text', '') for lb, a in st.items()}
    uses = []
    for kind, snip in label_usage(text, sorted(allowed), heads):
        k = _key('use', kind + snip)
        if k not in seen and k not in new:
            new.append(k)
            uses.append((kind, snip))
    if uses:
        what = {'type': '本人に印・番号で答えさせる文', 'bare': '中身の無い印の並び', 'head': '行の頭に置いた印'}
        kinds = []
        for kind, _ in uses:
            if what[kind] not in kinds:
                kinds.append(what[kind])
        msgs.append(f'問いの印を番号のように使っている ({"・".join(kinds)}: 「{uses[0][1][:60]}」 ほか)。 印は問いの中身の後ろに添えるだけにし、'
                    ' 本人に印や番号を打たせない (答え方を示すなら「送って」「推しで」 のような中身を知らなくても言える語で)。'
                    ' 該当の文だけを、 問いの中身で言い直す短い追記にする (前の返事は出し直さない。 正本 ='
                    ' claude-config/conventions/concise-output.md#decision-questions の「作業側の符号だけで聞かない」)')
    parts, boxes, owner_key = reply_parts(tp)
    approvals = [lb for lb in shown_by(recs, session) if lb in st and st[lb].get('ground') in JUDGED and approval_need(st[lb])[1]]
    mine = [lb for lb in approvals if st[lb].get('status') == 'open']
    gaps = []
    for lb, miss in approval_gaps(text, st):
        # shown whole since the owner last spoke: nothing to paste again (measured: the same ask was written out more than
        # ten times in a night of notice turns). With two open approvals one short answer would bind to either, so the
        # last reply shows the one that is asked now
        if mine == [lb] and approval_unshown(st[lb], parts) == []:
            continue
        k = _key('approval', lb + ',' + ','.join(miss))
        if k not in seen and k not in new:
            new.append(k)
            gaps.append((lb, miss))
    if gaps:
        here = Path(__file__).resolve()
        shown = '、 '.join(f'{st[lb]["text"][:40]}… ({lb}) に {" ".join(m)}' for lb, m in gaps[:3])
        msgs.append(f'守られた file の承認を待つ問いを返事に出したのに、 その問いの file の名と候補の SHA-256 の頭が同じ返事に無い'
                    f' ({shown})。 このままでは本人が答えても承認として記録できない (守りの道具は、 本人が最後に話してから後の返事のどれか 1 つに'
                    f' file ごとの名と頭があるときだけ、 答えを承認と読む)。 python3 {here} list --block --label <印> が出す問いの段を'
                    ' 要約せずに貼る短い追記にする。 開いた承認の問いが 1 つなら 1 度出せば足り、 書き直さない。 2 つ以上なら、'
                    ' いま答えを求める 1 つの段だけを最後の返事に貼る (CONTRACT.md#owner-asks)')
    here = Path(__file__).resolve()
    asked = [b for b in boxes if apply_form(b) and not MANUSCRIPT.search(unquoted(b))]
    if asked and not mine and not any(approval_unshown(st[lb], parts) == [] for lb in approvals):   # answered in this turn
        # measured: a box asked whether to apply one file by its value, the same change's test was not named, and the
        # owner's one word could not be recorded for it
        k = _key('box', asked[-1])
        if k not in seen and k not in new:
            new.append(k)
            msgs.append(f'次の一手の欄で、 候補を当ててよいかを聞いている (「{asked[-1][:60]}」) のに、 台帳に承認の問いが無い。'
                        f' 当てる file の名と値は道具が入れる: python3 {here} ask --root <掲示板> --about \'…\' --text'
                        ' \'…を候補のとおり当ててよいですか\' --recommend 当てる --ground rule と、 --key request:<依頼の id> か'
                        ' --candidate <repo>:<path>=<候補の全文の絶対 path> (全部の file)。 出た段を短い追記に貼り、 箱を出し直す'
                        ' (CONTRACT.md#approval-asks)')
    late = []
    named = {lb for lb, _ in approval_gaps(text, st)}     # sent back above (once) by the label the reply names
    if asked or WAITING_RE.search(unquoted(prose_only(text)) + '\n' + '\n'.join(p for p in parts[-2:])):
        for lb in mine:
            miss = approval_unshown(st[lb], parts)
            k = _key('wait', lb + ',' + owner_key + ',' + ','.join(miss))
            if miss and lb not in named and k not in seen and k not in new:
                new.append(k)
                late.append((lb, miss))
    if late:
        shown = '、 '.join(f'{st[lb]["text"][:40]}… ({lb}) の {" ".join(m[:6])}' for lb, m in late[:3])
        msgs.append(f'当ててよいかの答えを待っていると書いたが、 本人が最後に話した後の返事のどれにも、 その問いの file の名と候補の SHA-256 の'
                    f'頭がそろっていない ({shown})。 今答えをもらっても、 守りの道具は承認と読まない (見るのは本人の前の発言より後の返事'
                    f'だけ)。 python3 {here} list --root <掲示板> --block ' + ' '.join(f'--label {lb}' for lb, _ in late[:6])
                    + ' が出す段を、 要約せずに短い追記に貼る (CONTRACT.md#approval-asks)')
    if loose or uses:
        msgs.append(BOX_WORDS_NOTE)
    if not msgs:
        return None
    with contextlib.suppress(OSError):
        sf.write_text(json.dumps({'seen': (seen + new)[-SEEN_MAX:]}))
    return OWN_MARK + ' ' + ' / '.join(msgs)


def digest(root, session, max_chars=8000, path=None):
    recs = load(Path(path) if path else ledger_path(root))
    st = state(recs)
    mine = shown_by(recs, session)
    opened = [st[lb] for lb in mine if lb in st and st[lb]['status'] == 'open']
    answered = [st[lb] for lb in mine if lb in st and st[lb]['status'] == 'answered']
    if not opened and not answered:
        return ''
    lines = ['📌 この session の本人への問い (掲示板の問いの台帳 = board_asks.py。 依頼・調べを出す前に、 同じ問いがあれば前の答えを読む。'
             ' 本人の裁定は TODO の decided・DESIGN に記録したかを確かめる)',
             '　本人に問うときは、 番号を振らずに先に台帳に立てる (ask)。 問いの段は中身が先・印は後ろ、 本人に印や番号を打たせない。'
             ' 問いを言い直すときは同じ印のまま (--label <その印> --reword \'<何を変えたか>\'。 key のある問いは同じ --key でもよい)']
    for a in sorted(answered, key=lambda a: _last_settled(a).get('created_at', ''), reverse=True):
        ans = _last_settled(a)
        lines.append(f"✅ {a['text'][:200]} ({a['label']}) → 本人「{(ans.get('quote') or '')[:300]}」"
                     + (f" (その前の本人の語「{' / '.join(e[:60] for e in ans['earlier'])}」)" if ans.get('earlier') else '')
                     + (f" (確かめ「{ans['confirm'][:80]}」)" if ans.get('confirm') else '')
                     + (f" 読み: {ans['reading'][:150]}" if ans.get('reading') else ''))
    for a in opened:
        lines.append(f"❓ {(a['about'][:120] + ' → ') if a.get('about') else ''}{a['text'][:200]} ({a['label']})"
                     + (f" / 前の記録: {a['prior'][:150]}" if a.get('prior') else '')
                     + f" / おすすめ: {a.get('recommend', '')[:150]}"
                     + (f" / 答えが無い間: {a['while_waiting'][:200]}" if a.get('while_waiting') else ''))
    out, n = [], 0
    for i, ln in enumerate(lines):
        if n + len(ln) > max_chars:
            out.append(f'… ほか {len(lines) - i} 件 (全部 = board_asks.py list --session {session})')
            break
        out.append(ln)
        n += len(ln) + 1
    return '\n'.join(out)


def precompact_text(root, data, path=None):
    session = data.get('session_id') or _me(None)
    recs = load(Path(path) if path else ledger_path(root))
    st = state(recs)
    labels = [lb for lb in shown_by(recs, session) if lb in st]
    if not labels:
        return ''
    heads = ' / '.join(f"{lb}: {st[lb]['text'][:60]} ({st[lb]['status']})" for lb in labels)
    return ('要約の中に、 この会話で本人に問うた問いと本人の答えを、 本人の語のまま「問い → 答え → した事」 の対で残す。'
            '「済み」 の 1 行に畳まない。 問いの印 = ' + heads)[:9000]


# ---------- CLI ----------

def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description='questions to the board owner and the owner answers (CONTRACT.md#owner-asks)')
    ap.add_argument('cmd', nargs='?', choices=['ask', 'answer', 'withdraw', 'list', 'show', 'digest', 'group-reading', 'hook-prompt',
                                               'hook-pretool', 'hook-stop', 'hook-precompact', 'hook-sessionstart'])
    ap.add_argument('--root', default='.')
    ap.add_argument('--session')
    ap.add_argument('--agent', default='claude')
    ap.add_argument('--project', default='')
    ap.add_argument('--text', action='append', default=[])
    ap.add_argument('--recommend', action='append', default=[])
    ap.add_argument('--ground', action='append', default=[])
    ap.add_argument('--key', action='append', default=[], help='one question only (with several --text, call once per question)')
    ap.add_argument('--evidence', action='append', default=[])
    ap.add_argument('--about', action='append', default=[],
                    help='何の話か = どこから来た話か (誰・いつ・何の件) の 1 文。 問い 1 つに 1 つ (全部の問いに要る)。'
                         ' file の名・path・英語の識別子・commit の頭・問いの印は書かない')
    ap.add_argument('--effect', action='append', default=[], help='変えると何が変わるか (問い 1 つに 1 つ、 任意)')
    ap.add_argument('--prior', action='append', default=[],
                    help=f'前の記録 = 前の決定 (誰・日付)・前の見積の額・相手との約束を出どころつきで 1 行。 理由が {"/".join(PRIOR_GROUNDS)}'
                         ' の問いに要る。 無ければ \'無し (見た範囲 = …)\'')
    ap.add_argument('--prior-term', action='append', default=[],
                    help='前の記録を引いた主題の語 (複数可、 全部の問いに共通)。 掲示板が名指す検索をこの語で回す')
    ap.add_argument('--while-waiting', action='append', default=[],
                    help=f'答えが無い間に止まる仕事と進める仕事 (問い 1 つに 1 つ、 理由が {"/".join(limits.WAITING_GROUNDS)} の問いに要る)。'
                         f' 形 = {limits.WAITING_FORM}。 止まる仕事が在るときだけ本人の段に 1 行出る')
    ap.add_argument('--candidate', action='append', default=[], metavar='<repo>:<path>=<file>',
                    help='当てる承認の問いの候補 (<repo>:<repo の中の path>=<候補の全文の絶対 path>、 複数可)。 file の名と SHA-256 の頭は道具が'
                         '問いに入れる。 --key request:<id> の提出に候補が在れば要らない')
    ap.add_argument('--not-apply', default='', help='候補を当てる承認の問いに読める文だが、 そうでない理由 (問いに残す)')
    ap.add_argument('--applied', action='store_true')
    ap.add_argument('--groupable', action='store_true', help=GROUPABLE_HELP)
    ap.add_argument('--reask', default='', help='同じ問いに本人の答えが既にあっても問い直す理由 (何が変わったか)')
    ap.add_argument('--reword', default='',
                    help='開いた問いを同じ印のまま言い直す (値 = 何を変えたか。 言い直す問いは --label <印> か同じ --key で名指す。'
                         ' 名指した開いた問いが無ければ断る = 新しい印は立てない)')
    ap.add_argument('--denied', default='', help='その変更を書く時の守りが止めた理由 (判定の道具が「要らない」 と言っても立てる)')
    ap.add_argument('--negation-reason', default='',
                    help='問いの述語の打ち消しと推す答えの向きが逆でも、 打ち消しで聞く理由 (向きの門を通して問いに残す)')
    ap.add_argument('--not-from-review', default='',
                    help='検収係の受け取りから出したのでない問いの印 (この窓の依頼に最近の受け取りがあるとき、 request: などの key が無ければ要る)')
    ap.add_argument('--label', action='append', default=[],
                    help='answer・withdraw・show・group-reading の問いの印。 ask では --reword と一緒に、 言い直す問いの印 (問い 1 つ)')
    ap.add_argument('--quote', default='')
    ap.add_argument('--binding', default='label')
    ap.add_argument('--reading', default='')
    ap.add_argument('--recorded', default='')
    ap.add_argument('--reason', default='')
    ap.add_argument('--open', action='store_true')
    ap.add_argument('--block', action='store_true',
                    help='list: 問いを本人が読む段のまま出す (何の話か・変えると・問い 〔問 H12〕・前の記録・おすすめ、 要約しない)。'
                         ' 答え待ちの問いを並べ直す返事にはこの段を貼る (承認の問いは file の名と候補の頭を持つ)')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--max-chars', type=int, default=8000)
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        if a.cmd == 'ask':
            n = len(a.text)
            if not n or len(a.ground) not in (1, n) or len(a.recommend) not in (0, n) or len(a.evidence) not in (0, 1, n):
                raise ValueError('--text を 1 つ以上。 --ground は 1 つ (全部に同じ) か --text と同じ数、 --recommend は --text と同じ数')
            if n > 1 and a.candidate:
                raise ValueError('--candidate は問い 1 つずつに付ける (--text を 1 つにして呼び分ける)')
            if n > 1 and a.key:
                raise ValueError('key は問い 1 つずつに付ける (--text を 1 つにして呼び分ける)')
            if any(len(v) not in (0, n) for v in (a.about, a.effect, a.prior, a.while_waiting)):
                raise ValueError('--about / --effect / --prior / --while-waiting は問い 1 つに 1 つ (--text と同じ数。 --effect は無くてもよい)')
            if a.label and (n > 1 or len(a.label) > 1):
                raise ValueError('ask の --label は言い直す問い 1 つの印 (--text を 1 つにして、 --reword と一緒に)')
            items = [{'text': t, 'recommend': a.recommend[i] if a.recommend else '',
                      'ground': a.ground[i] if len(a.ground) == n else a.ground[0], 'keys': a.key,
                      'evidence': (a.evidence[i] if len(a.evidence) == n else (a.evidence[0] if a.evidence else '')),
                      'about': a.about[i] if a.about else '', 'effect': a.effect[i] if a.effect else '',
                      'prior': a.prior[i] if a.prior else '', 'prior_terms': a.prior_term,
                      'while_waiting': a.while_waiting[i] if a.while_waiting else '',
                      'candidates': a.candidate, 'not_apply': a.not_apply,
                      'applied': a.applied, 'groupable': a.groupable, 'reask': a.reask, 'denied': a.denied, 'reword': a.reword,
                      'target': a.label[0] if a.label else '',
                      'not_from_review': a.not_from_review, 'negation_reason': a.negation_reason}
                     for i, t in enumerate(a.text)]
            res = ask(a.root, items, session=a.session, agent=a.agent, project=a.project)
            _print(res) if a.json else print(format_block(res))
            if not a.json:
                # the asking side's notes on the prior-record search (stderr: the block on stdout is what the owner reads)
                for r in res:
                    if r.get('prior_note'):
                        print(f"〔問 {r.get('label', '?')}〕 {r['prior_note']}", file=sys.stderr)
                        for ln in r.get('prior_lines') or []:
                            print(f'　{ln[:200]}', file=sys.stderr)
                    if r.get('approval_note'):
                        print(f"〔問 {r.get('label', '?')}〕 {r['approval_note']}", file=sys.stderr)
                    if r.get('sibling_note'):
                        print(f"〔問 {r.get('label', '?')}〕 {r['sibling_note']}", file=sys.stderr)
            return 0 if any(r['status'] in ('made', 'reused', 'reworded') for r in res) else 3
        if a.cmd == 'answer':
            _print(answer(a.root, a.label, a.quote, a.binding, reading=a.reading, recorded=a.recorded, session=a.session))
            return 0
        if a.cmd == 'withdraw':
            if not a.label:
                raise ValueError('--label が要る')
            _print(withdraw(a.root, a.label[0], a.reason, session=a.session))
            return 0
        if a.cmd in ('list', 'show'):
            recs = load(ledger_path(a.root))
            st = state(recs)
            rows = [st[lb] for lb in a.label if lb in st] if a.cmd == 'show' else list(st.values())
            if a.cmd == 'list' and a.label:
                rows = [r for r in rows if r['label'] in a.label]
            if a.open:
                rows = [r for r in rows if r['status'] == 'open']
            if a.session:
                mine = set(shown_by(recs, a.session))
                rows = [r for r in rows if r['label'] in mine]
            if a.json or a.cmd == 'show':
                _print(rows)
            elif a.block:
                # the asks as the owner reads them (about -> effect -> question 〔問 H12〕 -> prior -> recommendation), whole:
                # an approval ask keeps each file's name and the candidate's head, which the guard looks for in the reply
                # (CONTRACT.md#owner-asks; measured: a one-line summary of three approval asks dropped both)
                print(format_block([dict(r, status='made', message='') for r in rows]))
            else:
                for r in rows:
                    # an approval ask is printed whole (its file names and heads are what the reply must show)
                    print(f"{r['label']:6} {r['status']:9} {r.get('ground', ''):9} "
                          f"{r['text'] if r.get('ground') in JUDGED else r['text'][:80]}")
            return 0
        if a.cmd == 'digest':
            print(digest(a.root, _me(a.session), a.max_chars))
            return 0
        if a.cmd == 'group-reading':
            recs = load(ledger_path(a.root))
            st = state(recs)
            guess = pending_guess(recs, _me(a.session), st)
            line = _group_reading(guess, st, a.label or (guess or {}).get('candidates') or [])
            if not line:
                raise ValueError('選んだ問いはまとめて確かめられない。 ' + GROUP_CHANGED)
            print(line)
            return 0
        data = json.loads(sys.stdin.read() or '{}')
        if a.cmd == 'hook-prompt':
            msg = hook_prompt(a.root, data)
            if msg:
                print(json.dumps({'hookSpecificOutput': {'hookEventName': 'UserPromptSubmit', 'additionalContext': msg}}, ensure_ascii=False))
        elif a.cmd == 'hook-pretool':
            msg = hook_pretool(a.root, data)
            if msg:
                print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                                         'permissionDecisionReason': msg}}, ensure_ascii=False))
        elif a.cmd == 'hook-stop':
            msg = hook_stop(a.root, data)
            if msg:
                print(json.dumps({'decision': 'block', 'reason': msg}, ensure_ascii=False))
        elif a.cmd == 'hook-precompact':
            out = precompact_text(a.root, data)
            if out:
                print(out)
        elif a.cmd == 'hook-sessionstart':
            prefix(ledger_path(a.root))
            out = digest(a.root, data.get('session_id') or _me(None), a.max_chars)
            if out:
                print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': out}}, ensure_ascii=False))
        return 0
    except ValueError as e:
        print(f'board_asks: {e}', file=sys.stderr)
        return 1


# ---------- selftest ----------

def _group_selftest(check):
    def fixture(path, count=3, change=None):
        path.mkdir()
        ledger, transcript = path / 'asks.jsonl', path / 'turns.jsonl'
        os.environ['BOARD_ASKS_STATE_DIR'] = str(path / 'state')
        session = 'group-test'
        labels = [f'Q{i + 1}' for i in range(count)]
        questions = ('資料を日付順に並べるか', '見出しを短くするか', '別表を一枚にまとめるか')
        items = [dict(type='ask', label=lb, text=question, recommend='その案で進める',
                      ground='choice', groupable=True, session=session)
                 for lb, question in zip(labels, questions)]
        if change:
            items[-1].update(change)
        _append(ledger, items)
        args = {'session_id': session, 'transcript_path': str(transcript)}

        def message(role, words):
            _append(transcript, [{'type': role, 'message': {'role': role, 'content': words}}])

        def records():
            return load(ledger)

        def prompt(text):
            out = hook_prompt(path, dict(args, prompt=text), path=ledger)
            message('user', text)
            return out or ''

        def guess():
            return pending_guess(records(), session)

        def reading(selected=None):
            return _group_reading(guess(), state(records()), selected or labels)

        def deny(tool='SendMessage', **tool_input):
            return hook_pretool(path, dict(args, tool_name=tool, tool_input=tool_input), path=ledger)

        message('user', '問いを見せて')
        shown = format_block([dict(item, status='made') for item in items])
        return labels, shown, ledger, message, prompt, records, guess, reading, deny, args

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        labels, shown, led, msg, prompt, records, guess, reading, deny, args = fixture(root / 'main')
        msg('assistant', shown)
        prompt('それで')
        check(bool(deny()) and bool(reading()), 'まとめ確認前は三問を候補に残し、操作を止める')
        msg('assistant', reading())
        prompt('全部おすすめでいい')
        text = reading()
        check(bool(text) and guess()['earlier'] == ['それで'], '全部の答えを元の推定から更新する')
        check(not reading(labels[:2]), '全部の答えでは対象の一部だけを選べない')
        try:
            answer(root, labels, 'はい', 'confirmed', session=args['session_id'], path=led)
        except ValueError:
            cli_denied = True
        else:
            cli_denied = False
        check(cli_denied, '手入力 CLI から未確定のまとめ答えを確定できない')
        msg('assistant', text)
        result = prompt('はい。お願いします。')
        final = records()[-1]
        check(final.get('labels') == labels and final.get('confirm') == 'はい。お願いします。'
              and final.get('quote') == '全部おすすめでいい' and final.get('reading') == text
              and all(lb in result for lb in labels), '一行の確かめで答え、確認、読み、全件を一度に記録する')
        guarded = 'python3 /synthetic/agent-rule-guard.py approve --latest'
        check(not deny() and deny('Bash', command=guarded) and deny('mcp__gmail-test__send_email'),
              'まとめ確定の後は通常の作業を進め、保護承認と送信は別に確認する')
        msg('assistant', '資料を日付順に並べるか (Q1) の答えを記録しました。')
        check('Q2' in (hook_stop(root, args, path=led) or ''), 'Stop は確定した問いを一部だけ言った返事を差し戻す')
        msg('assistant', '今回の作業をまとめました。')
        prompt('次の案を見せて')
        check(not deny('Bash', command=guarded), '別の本人入力が来れば次の承認への引き継ぎを妨げない')

        negatives = [
            ('quoted', lambda line: '> ' + line, 'はい'),
            ('code', lambda line: '~~~\n' + line + '\n~~~', 'はい'),
            ('two-lines', lambda line: line + '\n' + line, 'はい'),
            ('labels', lambda line: 'Q1、Q2、Q3 への答えと読みました。', 'はい'),
            ('label-repeated', lambda line: line.replace('(Q2)', '(Q1)'), 'はい'),
            ('approval', lambda line: line + '\n候補 sample.md の a3b4c5d6 を承認しますか', 'はい'),
            ('question', lambda line: line, '全部でいい？'),
            ('negation', lambda line: line, '全部ではない'),
            ('defer', lambda line: line, 'よい、でも保留'),
            ('ask-again', lambda line: line, 'yoi、でも二つ目は聞き直して'),
            ('bare-command', lambda line: line, '進めて'),
        ]
        for name, edit, words in negatives:
            _, shown, _, msg, prompt, records, guess, reading, deny, _ = fixture(root / name)
            msg('assistant', shown)
            prompt('全部おすすめで')
            msg('assistant', edit(reading()))
            prompt(words)
            check(bool(guess()) and bool(deny()) and not any(r.get('binding') == 'confirmed' for r in records()),
                  f'まとめ確認の範囲を広げない: {name}')

        for count, displayed, acceptance in ((3, '全部おすすめで', 'ＹＯＩ！'), (2, '両方', 'はい'), (3, '全部おすすめで', '全部おすすめで')):
            path = root / f'positive-{count}-{acceptance}'
            labels, shown, _, msg, prompt, records, _, reading, _, _ = fixture(path, count)
            msg('assistant', shown)
            prompt(displayed)
            msg('assistant', reading())
            prompt(acceptance)
            prompt(acceptance)
            check(sum(r.get('binding') == 'confirmed' and r.get('labels') == labels for r in records()) == 1,
                  f'まとめ答えの別表現・再送時の二重記録を防ぐ: {displayed} / {acceptance}')

        for count, words in ((2, '三件とも'), (2, '3件とも'), (3, '両方')):
            _, shown, _, msg, prompt, records, _, reading, _, _ = fixture(root / f'count-{words}', count)
            msg('assistant', shown)
            prompt(words)
            check(not reading() and not any(r.get('labels') for r in records() if r.get('type') == 'answer'),
                  f'答えにある件数を守る: {words}')

        for name, unsafe in (
                ('outbound', {'ground': 'outbound'}),
                ('rule', {'ground': 'rule'}),
                ('protected', {'ground': 'protected'}),
                ('legacy', {'groupable': False}),
                ('external-choice', {'recommend': '先方へ連絡する'}),
                ('wrong-session', {'session': 'other-window'})):
            labels, shown, _, msg, prompt, records, guess, reading, deny, _ = fixture(root / name, change=unsafe)
            msg('assistant', shown)
            prompt('全部おすすめで')
            check(not reading() and not reading(labels[:2]), f'混在する一括指定から一部を黙って落とさない: {name}')
            msg('assistant', 'Q1、Q2、Q3 への答えと読みました。')
            prompt('はい')
            check(bool(guess()) and bool(deny()) and not any(r.get('binding') == 'confirmed' for r in records()),
                  f'別の承認の問いは閉じない: {name}')

        labels, shown, led, msg, prompt, records, guess, reading, deny, _ = fixture(root / 'race')
        msg('assistant', shown)
        prompt('全部')
        text = reading()
        msg('assistant', text)
        _append(led, [{'type': 'reword', 'label': labels[1], 'text': '見出しを残すか', 'groupable': True}])
        prompt('はい')
        check(bool(guess()) and bool(deny()) and not any(r.get('binding') == 'confirmed' for r in records()),
              '表示後の言い直しで古い版へのまとめ確定を止める')
        _append(led, [{'type': 'reword', 'label': labels[1], 'text': '見出しを短くするか', 'groupable': True}])
        try:
            answer(root, labels, guess()['quote'], 'confirmed', session='group-test', path=led, from_hook=True,
                   reading=text, expected_guess=guess(), confirm='はい')
        except StaleGroup:
            saw_stale = True
        else:
            saw_stale = False
        check(saw_stale, '読み合わせ後の版を台帳の書き込みロック内でも照合する')
        msg('assistant', text)
        prompt('はい')
        check(bool(guess()) and bool(deny()) and not any(r.get('binding') == 'confirmed' for r in records()),
              '言い直しから元の文に戻っても古い表示で確定しない')
        withdraw(root, labels[2], '他の窓で取り下げ', path=led)
        msg('assistant', text)
        prompt('はい')
        check(bool(guess()) and bool(deny()), '取り下げ後に残りだけ確定しない')

        labels, shown, led, msg, prompt, records, guess, reading, deny, args = fixture(root / 'subset')
        msg('assistant', shown)
        prompt('それで')
        msg('assistant', reading(labels[:1]))
        prompt('yoi')
        st = state(records())
        check(st[labels[0]]['status'] == 'answered' and st[labels[1]]['status'] == 'open',
              '一問を明示した読み合わせにも yoi が使え、他の問いを閉じない')
        msg('assistant', format_block([dict(st[labels[1]], status='made')]))
        prompt('yoi')
        check(state(records())[labels[1]]['status'] == 'open', '推定も確かめの行も無い一問に yoi を結ばない')

        _, shown, _, msg, prompt, records, guess, _, _, _ = fixture(root / 'two-displays')
        blocks = shown.splitlines()
        msg('assistant', '\n'.join(blocks[:2]))
        msg('user', 'もう一つ見せて')
        msg('assistant', '\n'.join(blocks[2:]))
        prompt('全部')
        check(guess() and not (guess().get('group') or {}).get('versions'), '別々に見せた並びを「全部」で合わせない')


def _count_selftest(check):
    """Plan 1 and 2 of the measured stop: a count read as a position, and a guess kept after the agent read it as no answer."""
    for text, n, want in (
            ('250本を私が運ぶのは無理。 業者に頼んで', 1, []), ('213本は取ってよい', 3, []), ('3,000円でいい', 3, []),
            ('2ページを直して', 3, []), ('30秒でいい', 3, []), ('12万円までなら出す', 2, []), ('4015の部屋は広いの', 2, []),
            ('123 全部当てて', 3, [12]), ('123 全部当てて', 2, []), ('2 と 3 は送って', 3, [2, 3]), ('12 ok', 3, [1, 2]),
            ('4は要らない', 3, [4]), ('1はい', 3, [1]), ('2 部品の表を直して', 3, [2]), ('3 名前を替えて', 3, [3]), ('3名で行く', 3, [])):
        got = _ordinals(unicodedata.normalize('NFKC', text), n)
        check(got == want, f'数の読み: 「{text}」 (問い {n} つ) → {want} {got if got != want else ""}'.rstrip())
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        ask_rec = dict(type='ask', label='Q1', ground='outbound', about='倉庫の箱', text='空の箱を片づけてよいですか', recommend='片づける')
        no_line = '「前の語」 は、 空の箱を片づけるか (Q1) への答えではなく、 別の箱の頼みと読みました。 よいですか'

        def fixture(name, guess='上の箱は業者に頼んで', line=no_line, more=()):
            path = root / name
            path.mkdir()
            ledger, transcript = path / 'asks.jsonl', path / 'turns.jsonl'
            os.environ['BOARD_ASKS_STATE_DIR'] = str(path / 'state')
            _append(ledger, [dict(ask_rec, session=name)] + [dict(r, session=name) for r in more])
            args = {'session_id': name, 'transcript_path': str(transcript)}

            def message(role, words):
                _append(transcript, [{'type': role, 'message': {'role': role, 'content': words}}])

            def prompt(text):
                out = hook_prompt(path, dict(args, prompt=text), path=ledger)
                message('user', text)
                return out or ''
            message('user', '問いを見せて')
            message('assistant', format_block([dict(r, status='made') for r in (ask_rec, *more)]))
            message('user', guess)
            answer(None, [], guess, 'guess', session=name, candidates=['Q1'] + [r['label'] for r in more], path=ledger, from_hook=True)
            message('assistant', line)
            return (prompt, message, lambda: hook_pretool(path, dict(args, tool_name='SendMessage', tool_input={}), path=ledger),
                    lambda: [r for r in load(ledger) if r.get('type') == 'answer'], lambda: state(load(ledger))['Q1']['status'])
        prompt, _, deny, answers, status = fixture('moved')
        check(bool(deny()), '答えではないと読んだ直後は、 まだ止めている')
        out = prompt('空のを残す理由が無い')
        check('捨てた' in out and '止めを解いた' in out and not deny() and answers()[-1]['binding'] == 'dismissed' and status() == 'open',
              f'答えではないと読んだ推定は、 本人が話を進めたら捨てる (問いは開いたまま) {out}')
        check(len(answers()) == 2 and not answers()[-1]['labels'], '話を進めた発言は、 どの問いにも結ばない')
        for i, words in enumerate(('違う、 それが答え', 'いや、 片づけていい', 'いいえ', '答えのつもり')):
            prompt, _, deny, answers, _ = fixture(f'denied{i}')
            out = prompt(words)
            check('読みを断った' in out and deny() and answers()[-1]['binding'] == 'guess', f'「{words}」 = 読みを断る返事では捨てず、 確かめ直す {out[:60]}')
        prompt, _, deny, answers, _ = fixture('read-as-answer', line='空の箱を片づけるか (Q1) への答えと読みました。 よいですか')
        prompt('ほかの棚も見ておいて')
        check(deny() and answers()[-1]['binding'] == 'guess', '答えと読んだ推定は、 本人が話を進めても残す')
        prompt, _, deny, answers, _ = fixture('no-line', line='棚を見ています。')
        prompt('ほかの棚も見ておいて')
        check(deny() and answers()[-1]['binding'] == 'guess', '確かめの行が無ければ、 推定を残す')
        two = (dict(type='ask', label='Q2', ground='outbound', about='棚の札', text='札を貼り替えてよいですか', recommend='貼り替える'),)
        prompt, _, deny, answers, _ = fixture('two', line='空の箱を片づけるか (Q1) と札を貼り替えるか (Q2) への答えではなく、 別の頼みと読みました。 よいですか', more=two)
        prompt('ほかの棚も見ておいて')
        check(deny() and answers()[-1]['binding'] == 'guess', '確かめの行が候補を 2 つ名指せば、 推定を残す')
        prompt, _, deny, answers, status = fixture('answer-next')
        out = prompt('Q1 は片づけて')
        check('結んだ' in out and not deny() and status() == 'answered', f'続きが問いを名指した答えなら、 推定を捨てて結ぶ {out[:80]}')


def _deadlock_selftest(check):
    """The shape of a measured dead end, in synthetic words: an answer to "all" over questions that may not be grouped,
    then answers that name one question by its content, short confirmations of a one-question reading line, and reads of
    the engine's source, each of which the gate refused; and the short answers that must still be confirmed."""
    asks = [
        dict(label='Q1', ground='policy', about='今日、 印刷した週報の表で罫線が消えた件 (Code 表示でも同じ)', text='罫線の直しを 3 つとも入れますか',
             recommend='3 つとも入れる'),
        dict(label='Q2', ground='policy', about='週報の集計で引き継ぎが漏れた件 (Codex の締め)', effect='当てると、 集計の方針と正本の記録が変わる',
             text='集計の直しの案を推す範囲で当てますか',
             recommend='推す範囲で当てる'),
        dict(label='Q3', ground='outbound', about='講演会の告知の件', effect='文面 = notes/layout-rules.md の 2 通',
             text='告知 2 通を、 この文面のまま送りますか',
             recommend='送る'),
    ]
    reading_q1 = '「全部当てて」 は、 罫線の直しを 3 つとも入れるか (Q1) への答えと読みました。よいですか'

    def fixture(path, legacy_group=False, groupable=False, shown=None):
        path.mkdir()
        ledger, transcript = path / 'asks.jsonl', path / 'turns.jsonl'
        os.environ['BOARD_ASKS_STATE_DIR'] = str(path / 'state')
        session = 'deadlock-test'
        _append(ledger, [dict(a, type='ask', session=session, groupable=groupable) for a in asks])
        args = {'session_id': session, 'transcript_path': str(transcript)}

        def message(role, words):
            _append(transcript, [{'type': role, 'message': {'role': role, 'content': words}}])

        def prompt(text):
            out = hook_prompt(path, dict(args, prompt=text), path=ledger)
            message('user', text)
            return out or ''

        def deny(tool='SendMessage', **tool_input):
            return hook_pretool(path, dict(args, tool_name=tool, tool_input=tool_input), path=ledger)

        def last():
            return ([r for r in load(ledger) if r.get('type') == 'answer'] or [{}])[-1]

        message('user', '問いを見せて')
        message('assistant', format_block([dict(a, status='made') for a in (shown or asks)]))
        if legacy_group:   # the record an earlier engine wrote: a grouped scope that no line can confirm
            _append(ledger, [{'type': 'answer', 'labels': [], 'quote': '全部当てて', 'binding': 'guess', 'reading': '',
                              'recorded': '', 'candidates': ['Q1', 'Q2', 'Q3'], 'session': session,
                              'created_at': now_iso(), 'group': {'versions': {}, 'whole': True, 'count': 0}}])
            guess_marker(session).write_text('x')
            message('user', '全部当てて')
        return ledger, message, prompt, deny, last, session

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        led, msg, prompt, deny, last, session = fixture(root / 'all')
        out = prompt('全部当てて')
        g = pending_guess(load(led), session)
        check(bool(g) and not g.get('group') and '候補を 1 つだけ問いの中身で名指し' in out and 'group-reading' not in out,
              '行き止まり: まとめられない問いへの「全部」 は普通の推定にし、 一問ずつ確かめる道を示す')
        check(bool(deny()) and '候補を 1 つだけ' in deny() and 'group-reading' not in deny(),
              '行き止まり: 推定の間の止めの文も、 解ける道 (一問ずつの確かめ) だけを示す')
        reads = ('command grep -n "AFFIRM" /x/ai-collaboration/board/board_asks.py | head -5',
                 "sed -n '1,40p' /x/board/board_asks.py", 'cat /x/.local/asks.jsonl | wc -l', 'git -C /x log -1 -- board/board_asks.py',
                 'grep -n "board_asks.py answer" /x/board/CONTRACT.md', 'cp /x/board/board_asks.py /tmp/engine-copy.py')
        check(all(not deny('Bash', command=c) for c in reads), '行き止まり: 道具の source と台帳を読むだけの操作は止めない')
        writes = ('python3 /x/board/board_asks.py answer --root /x --label Q1 --quote 送って --binding label',
                  'python3 -c "import board_asks; board_asks.answer(1)"', "sed -i '' s/a/b/ /x/.local/asks.jsonl",
                  'grep x /x/board/board_asks.py > /x/.local/asks.jsonl', 'python3 /x/board/board_asks.py hook-prompt --root /x')
        check(all(deny('Bash', command=c) for c in writes), '推定の間、 手で答えを記録する・台帳に書く操作は今までどおり止める')
        check(not deny('Bash', command='python3 /x/board/board_asks.py --selftest')
              and not deny('Bash', command='python3 /x/board/board_asks.py list --open'), '推定の間も selftest と一覧は止めない')
        msg('assistant', '今回の作業の状況です。')
        prompt('はい')
        check(bool(pending_guess(load(led), session)) and bool(deny()),
              '名指しの無い短い肯定は、 確かめの 1 行が無ければ今までどおり結ばない')
        msg('assistant', reading_q1)
        prompt('よい')
        r = last()
        check(r.get('binding') == 'confirmed' and r.get('labels') == ['Q1'] and r.get('quote') == '全部当てて'
              and r.get('confirm') == 'よい' and not deny(), '行き止まり: 一問の確かめの 1 行への「よい」 はその問いに結ぶ')

        # the record an earlier engine left (a grouped scope with nothing in it): a short yes to a one-question reading
        led, msg, prompt, deny, last, session = fixture(root / 'legacy', legacy_group=True)
        check(bool(deny()) and '候補を 1 つだけ' in deny(), '前の版の空のまとめの推定でも、 止めの文は一問ずつの道を示す')
        msg('assistant', reading_q1)
        prompt('はい')
        r = last()
        check(r.get('binding') == 'confirmed' and r.get('labels') == ['Q1'] and not deny(),
              '行き止まり: 前の版の空のまとめの推定も、 一問の確かめの 1 行への「はい」 で解ける')

        # a grouped scope that can be confirmed, while the agent showed a one-question reading line instead
        led, msg, prompt, deny, last, session = fixture(root / 'kind', groupable=True, shown=asks[:2])
        prompt('全部おすすめで')
        g = pending_guess(load(led), session)
        msg('assistant', '「全部おすすめで」 は、 罫線の直しを 3 つとも入れるか (Q1) への答えと読みました。よいですか')
        prompt('よい')
        r = last()
        check(bool(g and g.get('group')) and r.get('binding') == 'confirmed' and r.get('labels') == ['Q1'],
              '「よい」 は直前に出した確かめの種類 (一問の読みの行) に合わせて読む')

        # answers that name the question by its content
        led, msg, prompt, deny, last, session = fixture(root / 'content')
        prompt('全部当てて')
        msg('assistant', reading_q1)
        out = prompt('印刷の罫線の直しはお願い。やって')
        recs = load(led)
        r = last()
        check(r.get('binding') == 'content' and r.get('labels') == ['Q1'] and r.get('quote') == '印刷の罫線の直しはお願い。やって'
              and any(x.get('binding') == 'dismissed' for x in recs) and not deny() and '問いの中身の名指しで' in out,
              '行き止まり: 問いの中身を名指した答えはその問いに結び、 推定を捨てて止めを解く')
        led, msg, prompt, deny, last, session = fixture(root / 'content2')
        prompt('全部当てて')
        out = prompt('両方とも送ってよい。\n印刷の罫線の直しも 3 つとも入れる')
        r = last()
        check(r.get('binding') == 'content' and r.get('labels') == ['Q1'] and '両方とも送ってよい' in out and not deny(),
              '行き止まり: 2 行の答えの名指した行を結び、 結ばなかった行を agent に伝える')
        led, msg, prompt, deny, last, session = fixture(root / 'content3')
        prompt('全部当てて')
        prompt('答えではない')
        check(last().get('binding') == 'dismissed' and not deny(), '「答えではない」 は今までどおり推定を捨てる')
        for name, words in (('latin-word', 'code の罫線をやって'), ('path-word', 'layout の罫線の印刷をやって')):
            led, msg, prompt, deny, last, session = fixture(root / f'pos-{name}')
            prompt(words)
            check(last().get('binding') == 'content' and last().get('labels') == ['Q1'],
                  f'中身の語は英字を語ごとに、 file 名の中の語は数えずに照らす: {name}')

        # what must still be confirmed
        for name, words in (('bare-command', 'やって'), ('one-word', '罫線やって'), ('two-asks-one-word', '罫線と集計を当てて'),
                            ('asks-back', '罫線の直しって何を入れるんだっけ'), ('question-mark', '印刷の罫線の直しは入れる？'),
                            ('mid-question', '印刷の罫線の直しは入れてと言ったっけ？まだなら見せて'),
                            ('strong-and-weak', '印刷の罫線の直しと集計をやって'),
                            ('suggestion', '印刷の罫線の直しは入れてもいいんじゃないの'),
                            ('shared-words', '週報の集計の印刷をやって'),
                            ('work-words', '方針の確認と正本の記録をやって'),
                            ('long-line', '印刷の罫線の直しについては、 いろいろ考えたけれど今はまだ決めきれないので、 来週の会議で'
                                          'ほかの人の意見も聞いてから決めることにしたい、 それまでは今のままでよい')):
            led, msg, prompt, deny, last, session = fixture(root / f'neg-{name}')
            prompt(words)
            recs = [x for x in load(led) if x.get('type') == 'answer']
            check(not any(x.get('binding') in SETTLED for x in recs),
                  f'名指しの無い短い答え・名指しの弱い答え・問い返しは今までどおり結ばない: {name}')


def _approval_selftest(check):
    """Approval asks (CONTRACT.md#approval-asks): the shapes of the answers that could not be recorded, as inputs."""
    import io
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td).resolve() / 'ws'
        root, led, cdir, tr = ws / 'board', Path(td) / 'asks.jsonl', Path(td).resolve() / 'cand', Path(td) / 'tr.jsonl'
        env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.invalid', GIT_COMMITTER_NAME='t',
                   GIT_COMMITTER_EMAIL='t@example.invalid')

        def put(p, text):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding='utf-8')
            return p
        for rel in ('hooks/a-guard.py', 'hooks/a-guard.test.sh', 'CLAUDE.md', 'notes.md', 'pkg/__init__.py'):
            put(ws / 'work' / rel, 'old\n')
        for a in (['init', '-q'], ['add', '-A'], ['commit', '-qm', 'a', '--no-verify']):
            subprocess.run(['git', '-C', str(ws / 'work'), *a], check=True, env=env, capture_output=True)
        # a stand-in for the validator: files under hooks/ and CLAUDE.md need the owner, CLAUDE.md only in this window
        v = put(Path(td) / 'validator.py', 'import json, sys\n'
                'ev = sys.argv[sys.argv.index("--evidence") + 1]\nrel = ev.rsplit(":", 1)[1]\n'
                'print(json.dumps({"ok": rel.startswith("hooks/") or rel == "CLAUDE.md", "message": "m", "own_window": rel == "CLAUDE.md"}))\n')
        rid = '20000101T000000Z-claude-r00001'
        th = root / 'events' / 'work' / 't1'

        def ev(i, kind, **kw):
            e = dict({'event_id': rid if kind == 'request' else f'20000101T00000{i}Z-claude-e0000{i}', 'kind': kind, 'request_id': rid,
                      'created_at': f'2000-01-01T00:00:0{i}Z', 'actor': {'agent': 'claude', 'session_id': 'boss'}}, **kw)
            put(th / f"{e['event_id']}--{e['event_id']}.json", json.dumps(e))
        names = {'guard': 'work__hooks__a-guard.py', 'test': 'work__hooks__a-guard.test.sh', 'claude': 'work__CLAUDE.md',
                 'notes': 'work__notes.md', 'init': 'work__pkg____init__.py'}
        cand = {k: put(cdir / n, f'new {k}\n') for k, n in names.items()}
        sha = {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in cand.items()}
        ev(0, 'request', assignee={'agent': 'claude', 'session_id': 'role-w'})

        def one(text, **kw):
            it = dict({'text': text, 'ground': 'policy', 'recommend': '当てる', 'keys': ['request:' + rid], 'about': '守りの道具の直しの件',
                       'while_waiting': '止まる = なし / 進める = なし'}, **kw)
            return ask(root, [it], session='boss', path=led, validator=v)[0]
        # 実測の形 (値の無い「N file を当ててよいか」・「直してよいか (… の後に当てる)」) = 候補がまだ無ければ、 問う前に断る
        for t in ('守りの道具の 7 file を当て、 配線の 3 file をこの窓で当ててよいですか', '守りの道具 2 つを直してよいですか (検収係の確かめの後に当てる)',
                  '守りの道具の 6 file (名と値は返事の本文に並べる) を、 候補に差し替えてよいですか'):
            r = one(t)
            check(r['status'] == 'refused' and '候補ができてから 1 回で' in r['message'] and '--ground policy' in r['message'],
                  f'候補の無い承認の問いは断り、 2 つの道を出す {r}')
        pol = one('守りの道具 2 本に、 速くする・自分で止めるの 2 つを入れてよいですか')
        check(pol['status'] == 'made' and not load(led)[-1].get('files'), f'候補の前の方針の問いは立ち、 file を付けない {pol}')
        _append(led, [{'type': 'answer', 'labels': [pol['label']], 'quote': '入れて', 'binding': 'order', 'session': 'boss', 'created_at': now_iso()}])
        ev(1, 'submit', deliverables=[str(p) for p in cand.values()] + [str(cdir / 'README.md')])
        r = one('見せた 3 つの直しを、 この候補のとおり当ててよいですか', ground='choice')
        blk = format_block([r])
        check(r['status'] == 'made' and r['ground'] == 'rule' and [f['path'] for f in r['files']] == ['hooks/a-guard.py', 'hooks/a-guard.test.sh', 'CLAUDE.md'],
              f'依頼の候補のうち裁定の要る file だけを、 道具が問いに入れる {r}')
        check(all(f'{n} = {sha[k][:12]}' in blk for n, k in (('work/hooks/a-guard.py', 'guard'), ('work/CLAUDE.md', 'claude'))) and 'notes.md' not in blk,
              f'問いの段に名と SHA-256 の頭が出る {blk}')
        check('そのうち CLAUDE.md は、 この窓で当ててよいですか' in r['text'] and bool(HERE_FORM.search(r['text'])), f'この窓で当てる file には語を足す {r["text"]}')
        check('notes.md' in r['approval_note'] and 'choice から rule' in r['approval_note'], f'問わない file と替えた理由を立てる側に出す {r["approval_note"]}')
        rec = [x for x in load(led) if x['type'] == 'ask'][-1]
        check(_shas(rec) and approval_need(rec)[1][0] == sha['guard'][:12] and rec['evidence'].endswith(':hooks/a-guard.py'), '値は台帳に残る')
        again = one('見せた 3 つの直しを、 この候補のとおり当ててよいですか', ground='choice')
        check(again['status'] == 'reused' and again['files'] == r['files'], f'同じ候補の同じ問いは同じ印で、 値つきで出る {again}')
        put(cand['guard'], 'newer\n')
        changed = one('見せた 3 つの直しを、 この候補のとおり当ててよいですか', ground='choice')
        check(changed['status'] == 'refused' and '候補の中身が変わった' in changed['message'], f'候補が変わったら前の問いのまま出さない {changed}')
        re1 = one('直した 3 つを入れてよいですか', ground='choice', reword='候補を作り直した')
        st = state(load(led))[r['label']]
        check(re1['status'] == 'reworded' and re1['label'] == r['label'] and approval_need(st)[1][0] == hashlib.sha256(b'newer\n').hexdigest()[:12],
              f'言い直しは新しい値に替わる {re1}')
        # この窓で当てる file があるのに「worker」 の語 = 「この窓で」 の答えと読めない
        bad = one('3 つを worker が当て、 CLAUDE.md をこの窓で当ててよいですか', keys=['request:' + rid + '#2'])
        check(bad['status'] == 'refused' and 'だれが当てるか' in bad['message'], f'二択に読める語を断る {bad}')
        # 検収係が承認した file は問わない / もう当たった file も問わない
        ev(2, 'note', details=f"{APPROVAL_HEAD_LINE}\nrequest: {rid}\ncandidate-sha256: {sha['test']}")
        put(ws / 'work' / 'CLAUDE.md', 'new claude\n')
        r2 = one('残りを候補のとおり当ててよいですか', keys=['request:' + rid + '#3'])
        check([f['path'] for f in r2.get('files') or []] == ['hooks/a-guard.py'] and '検収係が承認した file' in r2['approval_note']
              and 'もう当たっている file' in r2['approval_note'], f'検収係の承認と当て済みは問わない {r2}')
        put(cand['guard'], 'old\n')
        r3 = one('残りを候補のとおり当ててよいですか', keys=['request:' + rid + '#4'])
        check(r3['status'] == 'refused' and '残らない' in r3['message'], f'問う file が残らなければ立てない {r3}')
        check("--denied '<理由>'" in r3['message'], f'守りに止められた窓が立て直す口を、 断る文に書く {r3}')
        same = put(Path(td).resolve() / 'same' / 'a-guard.py', 'old\n')
        r3b = one('a-guard.py の候補を当ててよいですか', candidates=[f'work:hooks/a-guard.py={same}'], keys=['session:boss#same'])
        check(r3b['status'] == 'refused' and '残らない' in r3b['message'] and '--denied' not in r3b['message'],
              f'もう当たっている file だけなら、 立て直す口を出さない {r3b}')
        put(cand['guard'], 'new guard\n')
        ev(3, 'revise', reply_to='20000101T000001Z-claude-e00001')
        r4 = one('残りを候補のとおり当ててよいですか', keys=['request:' + rid + '#5'])
        check(r4['status'] == 'refused' and '差し戻されている' in r4['message'], f'差し戻した提出の候補では問わない {r4}')
        # 依頼の無い窓 = --candidate。 置き場の残りを知らせる (実測: 本体だけを見せ、 試験の分をもう 1 度聞いた)
        two = put(Path(td).resolve() / 'mine' / 'a-guard.py', 'mine\n')
        put(two.parent / 'a-guard.test.sh', 'mine test\n')
        free = dict(keys=['session:boss'], ground='choice')
        r5 = one('a-guard.py の候補を当ててよいですか', candidates=[f'work:hooks/a-guard.py={two}'], **free)
        check(r5['status'] == 'made' and r5['files'][0]['sha'] == hashlib.sha256(b'mine\n').hexdigest()
              and 'a-guard.test.sh' in r5['approval_note'], f'候補を渡せば値が入り、 置き場の残りを知らせる {r5}')
        r6 = one('候補 2 つを当ててよいですか', candidates=[f'work:hooks/a-guard.py={two}', f'{ws}/work:hooks/a-guard.test.sh={two.parent}/a-guard.test.sh'],
                 keys=['session:boss#2'], ground='protected')
        check(len(r6.get('files') or []) == 2 and r6['ground'] == 'protected' and '⚠️' not in r6['approval_note'], f'全部渡せば知らせは出ない {r6}')
        for c in ('work:hooks/a-guard.py', 'nowhere:a.py=' + str(two), 'work:hooks/a-guard.py=relative.py'):
            x = one('候補を当ててよいですか', candidates=[c], keys=['session:boss#9'], ground='choice')
            check(x['status'] == 'refused' and '--candidate' in x['message'], f'形の違う --candidate を断る {x}')
        x = one('a-guard.py (候補 deadbeef) を当ててよいですか', candidates=[f'work:hooks/a-guard.py={two}'], keys=['session:boss#9'], ground='choice')
        check(x['status'] == 'refused' and 'deadbeef' in x['message'], f'文に打った値が候補と合わなければ断る {x}')
        x = one('窓 0a1b2c3d の候補を当ててよいですか', candidates=[f'work:hooks/a-guard.py={two}'], keys=['session:boss#9'], ground='choice')
        check(x['status'] == 'made', f'窓の id は値と読まない {x}')
        ev2 = one('候補を当ててよいですか', evidence=f'work@candidate={two}:hooks/a-guard.py', keys=['session:boss#8'], ground='rule')
        check(ev2['status'] == 'made' and ev2['files'][0]['path'] == 'hooks/a-guard.py', f'在りかの候補からも値を入れる {ev2}')
        # 当てる話でない文 = 今までどおり
        for t, kw in (('宛先の候補を 2 つに絞りますか', {}), ('声の大きさを揃える処理を、 どの回に当てるか', {}),
                      ('方針の file を直しますか', {}), ('見せた文で送ってよいですか', dict(ground='outbound')),
                      ('組み替えの候補を原稿に当てますか', {}), ('候補の時間割を当ててよいですか', dict(not_apply='時間割の仮置きの話'))):
            it = dict({'text': t, 'ground': 'choice', 'keys': ['session:boss#7']}, **kw)
            got, why = approval_item(root, it, {}, 'boss', validator=v)
            check(got is it and not why, f'当てる承認でない問いは変えない {t} {why}')
        # 承認の問いは、 方針への前の答えでは止まらず、 検収係の受け取りが protected を挙げていれば rule でも立つ
        led2 = Path(td) / 'asks2.jsonl'
        _append(led2, [{'type': 'ask', 'label': 'Q1', 'text': '方針でよいか', 'ground': 'policy', 'keys': ['request:' + rid], 'session': 'boss', 'created_at': now_iso()},
                       {'type': 'answer', 'labels': ['Q1'], 'quote': 'おすすめで', 'binding': 'order', 'session': 'boss', 'created_at': now_iso()}])
        ev(4, 'submit', deliverables=[str(cand['guard'])])
        ev(5, 'accept', details='review-owner: protected: 当ててよいか')
        r7 = ask(root, [{'text': '候補を当ててよいですか', 'ground': 'policy', 'recommend': '当てる', 'keys': ['request:' + rid], 'about': '守りの道具の件'}],
                 session='boss', path=led2, validator=v)[0]
        check(r7['status'] == 'made' and r7['files'], f'方針への答えは承認の問いを止めない {r7}')
        _append(led2, [{'type': 'answer', 'labels': [r7['label']], 'quote': '当てて', 'binding': 'order', 'session': 'boss', 'created_at': now_iso()}])
        r8 = ask(root, [{'text': '候補を当ててよいですか', 'ground': 'policy', 'recommend': '当てる', 'keys': ['request:' + rid], 'about': '守りの道具の件'}],
                 session='boss', path=led2, validator=v)[0]
        check(r8['status'] == 'answered-before' and r8['quote'] == '当てて', f'同じ候補への答えがあれば問わない {r8}')

        # ---- 返事の側
        def write_tr(*rows):
            out = []
            for i, (role, body) in enumerate(rows):
                if role == 'box':
                    content, role = [{'type': 'tool_use', 'id': f'w{i}', 'name': 'mcp__x__wrap_up', 'input': body}], 'assistant'
                else:
                    content = [{'type': 'text', 'text': body}]
                out.append(json.dumps({'type': role, 'timestamp': f'2000-01-01T00:00:{i:02d}Z', 'message': {'role': role, 'content': content}}, ensure_ascii=False))
            tr.write_text('\n'.join(out) + '\n', encoding='utf-8')
        n = [0]

        def stop(path=led2, sess=None):
            n[0] += 1
            return hook_stop(None, {'session_id': sess or f'fresh{n[0]}', 'transcript_path': str(tr)}, path=path) or ''
        led3 = Path(td) / 'asks3.jsonl'
        boss = ask(root, [{'text': '候補を当ててよいですか', 'ground': 'rule', 'recommend': '当てる', 'keys': ['request:' + rid], 'about': '守りの道具の件'}],
                   session='boss', path=led3, validator=v)[0]
        block = format_block([boss])
        # 実測: 問いの段を見せた後に本人が別の件で話し、 次の返事が「答えを待っている」 とだけ書いた = その答えは承認にならない
        write_tr(('user', '始めて'), ('assistant', block), ('user', '別の件だけど'), ('assistant', '済ませました。 答えを待っている問いは、 あと 1 つです。'))
        g = stop(led3, 'boss')
        check('list --root' in g and f"--label {boss['label']}" in g and 'a-guard.py' in g, f'値の無い「答え待ち」 を差し戻す {g}')
        check(stop(led3, 'boss') == '', '同じ本人の発言の後では 1 回だけ')
        write_tr(('user', '始めて'), ('assistant', block), ('user', 'もう 1 つ別の件'), ('assistant', 'はい。 承認待ちが 1 つあります。'))
        check('list --root' in stop(led3, 'boss'), '本人がまた話した後は、 もう 1 度知らせる')
        write_tr(('user', '始めて'), ('assistant', block), ('assistant', '済ませました。 答えを待っている問いは、 あと 1 つです。'))
        check(stop(led3, 'boss') == '', '本人の発言の後のどれか 1 つの返事に値があれば足りる')
        write_tr(('user', '別の件'), ('assistant', '答えを待っている問いは、 あと 1 つです。'))
        check(stop(led3, 'other') == '', '問いを立ても見せもしていない窓は見ない')
        write_tr(('user', '別の件'), ('assistant', '済ませました。'))
        check(stop(led3, 'boss') == '', '答え待ちに触れない返事は差し戻さない')
        write_tr(('user', '別の件'), ('box', {'recap': '守られた 10 本を当てるかは、 まだ答えを待っています。'}))
        check('a-guard.py' in stop(led3, 'boss'), '次の一手の欄の文も読む')
        half = block.replace(boss['files'][0]['sha'][:12], '')
        write_tr(('user', '始めて'), ('assistant', half), ('assistant', f"答えを待っています。 {boss['files'][0]['sha'][:8]}"))
        check('list --root' in stop(led3, 'boss'), '名と値が別々の返事に分かれていれば足りない')
        # 実測: 台帳を通らずに、 次の一手の欄で 1 つの file だけを値つきで聞いた
        write_tr(('user', '直して'), ('box', {'recap': '候補の承認待ちです。', 'ask': 'scripts/setup.sh の候補 1a2b3c4d を当ててよいですか？'}))
        g = stop(led3)
        check('台帳に承認の問いが無い' in g and '--candidate' in g, f'台帳を通らない承認の欄を差し戻す {g}')
        write_tr(('user', '直して'), ('assistant', block), ('box', {'recap': '', 'ask': 'この候補を当ててよいですか？'}))
        check('台帳に承認の問いが無い' not in stop(led3, 'boss'), '台帳の承認の問いがあれば、 欄で聞いてよい')
        _append(led3, [{'type': 'answer', 'labels': [boss['label']], 'quote': '当てて', 'binding': 'order', 'session': 'boss', 'created_at': now_iso()}])
        check('台帳に承認の問いが無い' not in stop(led3, 'boss'), '同じ turn のうちに答えの付いた問いの欄は差し戻さない')
        write_tr(('user', '直して'), ('box', {'recap': '', 'ask': 'この案で進めてよいですか？'}))
        check(stop(led3) == '', '当てる承認でない欄は見ない')
        # 実測: 「それも」 と一言ください = 印の無い問い
        write_tr(('user', '直して'), ('assistant', 'もう 1 つ小さな直しが残っています。 これも含めてよければ、 「それも」 と一言ください。 当てます。'))
        check('掲示板の問いの印' in stop(led3), '答えの語を 1 つ求める文も、 印の無い問いに数える')
        write_tr(('user', '直して'), ('assistant', '閉じるボタンは出せませんでした。 閉じるなら、 この窓で「閉じて」 と一言ください。'))
        check('掲示板の問いの印' not in stop(led3), '窓を閉じる語の案内は数えない')
        write_tr(('user', '直して'), ('assistant', '残り 2 file は止められています。 もう一言だけください。'))
        check('掲示板の問いの印' not in stop(led3), '語を示さない「もう一言」 は数えない')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()) as err:
            os.environ['BOARD_ASKS_LEDGER'] = str(Path(td) / 'asks4.jsonl')
            os.environ['BOARD_ASKS_VALIDATOR'] = str(v)
            try:
                rc = main(['ask', '--root', str(root), '--session', 'boss', '--about', '守りの道具の件', '--text', '候補を当ててよいですか', '--recommend', '当てる',
                           '--ground', 'choice', '--key', 'session:boss', '--candidate', f'work:hooks/a-guard.py={two}'])
            finally:
                os.environ.pop('BOARD_ASKS_LEDGER')
                os.environ.pop('BOARD_ASKS_VALIDATOR')
        check(rc == 0 and 'work/hooks/a-guard.py = ' in out.getvalue() and 'a-guard.test.sh' in err.getvalue(), f'CLI でも同じ {out.getvalue()} {err.getvalue()}')


def _send_word_selftest(check, ask):
    """The owner's one word 送って after a reply that showed an ask (the shapes were measured, the words are made up)."""
    with tempfile.TemporaryDirectory() as td:
        os.environ['BOARD_ASKS_STATE_DIR'] = str(Path(td) / 'state')
        led, tr = Path(td) / 'asks.jsonl', Path(td) / 't.jsonl'
        jargon = 'Stop hook feedback:\n🗣 本人への問いに作業側の語が入っています'

        def run(name, *turns):
            """turns = (user text, reply) with {q} for the new ask's label; the owner then says 送って."""
            lb = ask(None, [{'text': f'この文面で、 担当者に送ってよいですか ({name})', 'ground': 'choice', 'keys': [f'k:{name}']}],
                     session=name, path=led)[0]['label']
            rows = []
            for u, a_ in turns:
                rows.append({'type': 'user', 'message': {'role': 'user', 'content': u}})
                rows.append({'type': 'assistant', 'message': {'role': 'assistant',
                                                              'content': [{'type': 'text', 'text': a_.replace('{q}', lb)}]}})
            tr.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in rows) + '\n', encoding='utf-8')
            data = {'session_id': name, 'transcript_path': str(tr)}
            hook_stop(None, data, path=led)
            hook_prompt(None, dict(data, prompt='送って'), path=led)
            last = [r for r in load(led) if r.get('type') == 'answer' and r.get('session') == name]
            return lb, (last[-1]['binding'], last[-1]['labels'] or last[-1]['candidates']) if last else ('none', [])

        shown = '下書きです。\n\nこの文面で、 担当者に送ってよいですか〔問 {q}〕'
        lb, got = run('note', ('文面を見せて', shown), ('もう少し短く', '短くしました。\n\n**この文面で担当者に送ってよいですか**'
                      '〔問 {q}、番号は台帳のものです〕。 おすすめは、 送るです。'), (jargon, '番号には説明を添えてあります。'))
        check(got == ('order', [lb]), f'括弧の中に説明のある印を読み、 差し戻しの追記が続いても「送って」 を結ぶ {got}')
        lb, got = run('aside', ('はい', '**この文面で送ってよいですか**〔問 {q}〕（番号は台帳のものです）'), (jargon, '番号には説明を添えてあります。'))
        check(got == ('order', [lb]), f'印の後ろに括弧の説明があり、 印の無い追記が続いても「送って」 を結ぶ {got}')
        lb, got = run('again', ('文面を見せて', shown), ('言い回しを直して', '直しました。\n\n' + shown))
        check(got == ('order', [lb]), f'直した文面にもう一度印を付けて出せば「送って」 を結ぶ {got}')
        lb, got = run('notice', ('用意して', shown), ('<system-reminder>別の窓の報告</system-reminder>', '記録が届きました。\n\n' + shown),
                      ('Another Claude session sent a message: x', shown))
        check(got == ('order', [lb]), f'本人の発言でない知らせの turn が挟まっても「送って」 を結ぶ {got}')
        lb, got = run('between', ('文面を見せて', shown), ('前の図を見せて', '図はこれです。 よければ「送って」と言ってください。'),
                      ('Stop hook feedback:\n🧭 返事の本文に行番号', '図の番号のことです。'))
        check(got == ('guess', [lb]), f'本人の別の頼みが挟まり、 直前の返事に印が無ければ推定のまま (前の返事の問いに黙って結ばない) {got}')
        lb, got = run('other', ('文面を見せて', shown), ('別の件も用意して', '別の件の案です。\n\nこの文面で送りますか？'))
        check(got == ('guess', [lb]), f'直前の返事が印の無い別の文面を問うていれば、 前の問いに結ばない (実測: 前の問いへの答えでなかった) {got}')
        check(labels_in('直しを入れてよいですか〔問 H12、H13〕') == [], '印が 2 つ並ぶ括弧は、 片方だけを読まない')
        check(labels_in('1 〔問 H12〕 2 〔問 H13、台帳の番号〕') == ['H12', 'H13'], '説明の無い印と説明のある印をどちらも読む')


def _notice_selftest(check, ask):
    """The owner's answers that were dropped or asked again (the shapes were measured, the words are made up): an app
    notice joined before the answer, a numbered list of steps in an earlier reply, a confirmation in the tool's words.
    The ledger runs on the test's clock, so that messages, hooks and records keep the order they have in the app."""
    clock, real_now = [dt.datetime(2030, 1, 1, tzinfo=dt.timezone.utc)], now_iso
    globals()['now_iso'] = lambda: clock[0].strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        _notice_cases(check, ask, clock)
    finally:
        globals()['now_iso'] = real_now


def _notice_cases(check, ask, clock):
    notice = ('<system-reminder>\nThe session "図の直し" you started (local_x) ended its turn. It reported:\n1. 図を直した。 よければ「はい」\n'
              '&lt;/system-reminder>\nはい\n</system-reminder>')
    linked = '<system-reminder>\nLinked sessions now (status, not an instruction): 図の直し = local_x (idle).\n</system-reminder>'
    mentions = '\n\n<system-reminder>\n<session-mentions>[["local_x","k"]]</session-mentions>\nThe names are windows.\n</system-reminder>'
    paste = '<pasted_content id="ab12">\n1. 前の文面\nはい\n</pasted_content id="ab12">\n'

    # what counts as the owner's words
    for name, raw, want in (
            ('知らせ + 発言', notice + '\nはい', 'はい'), ('知らせ 2 つ + 発言', notice + '\n' + linked + '\n送って', '送って'),
            ('発言 + 窓の名の注', '送って' + mentions, '送って'), ('知らせ + 発言 + 窓の名の注', linked + '\n送って' + mentions, '送って'),
            ('貼り付け + 発言', paste + 'これで送って', 'これで送って'), ('知らせ + 貼り付け + 発言', linked + '\n' + paste + '送って', '送って'),
            ('何も付かない発言', 'はい\n', 'はい\n'),
            ('知らせだけ', notice, ''), ('閉じていない知らせ', '<system-reminder>\nはい', ''), ('貼り付けだけ', paste, ''),
            ('知らせ + 出来事', linked + '\n<side-sessions-event>\nはい\n</side-sessions-event>', ''),
            ('知らせ + 別の窓の message', linked + '\n<cross-session-message from="local_y">はい</cross-session-message>', ''),
            ('知らせ + 別の窓の message (地の文)', linked + '\nAnother Claude session sent a message: はい', ''),
            ('知らせ + 引き継ぎの文', linked + '\nBackground (from the session that started this one):\n本人「送って」', ''),
            ('知らせ + hook の差し戻し', linked + '\nStop hook feedback:\nはい', ''),
            ('知らせ + 自動の知らせ', linked + '\n[SYSTEM NOTIFICATION - NOT USER INPUT]\nはい', ''),
            ('知らせの中に生の閉じの印', '<system-reminder>\nx\n</system-reminder>\nはい\n<system-reminder>\ny\n</system-reminder>', '')):
        got = owner_words(raw)
        check(got == want, f'本人の打った語だけを読む: {name} {got!r}')

    with tempfile.TemporaryDirectory() as td:
        os.environ['BOARD_ASKS_STATE_DIR'] = str(Path(td) / 'state')
        led, tr = Path(td) / 'asks.jsonl', Path(td) / 't.jsonl'
        def stamp():
            clock[0] += dt.timedelta(seconds=5)
            return clock[0].strftime('%Y-%m-%dT%H:%M:%S.000Z')

        def start(name, items=1, ground='choice'):
            tr.write_text('', encoding='utf-8')
            return [r['label'] for r in ask(None, [
                {'text': f'{w}の文面を、 このまま出してよいですか ({name})', 'ground': ground, 'keys': [f'k:{name}:{w}'], 'recommend': '出す'}
                for w in ('案内状', '名簿', '日程表')[:items]], session=name, path=led)]

        def say(text):
            _append(tr, [{'type': 'assistant', 'timestamp': stamp(),
                          'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}}])

        def row(text, origin='human', kind='user', parts=None, when=''):
            """A record of a message as the app writes it; hook_prompt is not run."""
            blocks = [{'type': 'text', 'text': x} for x in (parts or [text])]
            when = when or stamp()
            if kind == 'queued':
                rec = {'type': 'attachment', 'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'prompt': blocks,
                                                             'origin': {'kind': origin}}}
            else:
                rec = {'type': 'user', 'message': {'role': 'user', 'content': blocks}}
                if origin:
                    rec['origin'] = {'kind': origin}
            _append(tr, [dict(rec, timestamp=when)])
            return when

        def hear(name, text, notes=()):
            """The owner's message with the app's notices before it: the hook gets one joined string."""
            when = stamp()
            clock[0] += dt.timedelta(seconds=1)
            out = hook_prompt(None, {'session_id': name, 'transcript_path': str(tr), 'prompt': '\n'.join([*notes, text])}, path=led)
            row(text, parts=[*notes, text], when=when)
            return out or ''

        def deny(name, tool='SendMessage'):
            return hook_pretool(None, {'session_id': name, 'tool_name': tool, 'tool_input': {}, 'transcript_path': str(tr)}, path=led) or ''

        def last(name):
            return ([r for r in load(led) if r.get('type') == 'answer' and r.get('session') == name] or [{}])[-1]

        # (A) one ask, a numbered list of steps in an earlier reply of the same window, short replies after the ask
        shown = '案内状の下書きです。\n\n案内状の文面を、 このまま出してよいですか 〔問 {q}〕'
        steps = '先にこの順で進めます。\n\n1. 差分を作り直す\n2. 検収が照らす\n3. 揃ったら知らせる'
        [q] = start('steps')
        row('ちょっと待って')
        for t in (steps, shown.replace('{q}', q), '図の窓から知らせが届きました。', '続きを待っています。'):
            say(t)
        out = hear('steps', '送って')
        check(last('steps').get('binding') == 'order' and last('steps').get('labels') == [q] and not deny('steps'),
              f'候補が 1 つなら、 前の返事に段取りの番号があっても「送って」 を結ぶ {out[:80]}')
        ask_ = shown
        for name, replies, word in (
                ('asks-in-list', ('次の 2 つです。\n\n1. 名簿は今日でよいですか\n2. 日程は来週でよいですか', ask_), '送って'),
                ('asks-over-list', ('どちらの形で出しますか？\n\n1. 縦書き\n2. 横書き', ask_), 'はい'),
                ('asks-under-list', (steps + '\n\nこの順で進めてよいですか？', ask_), 'はい'),
                ('asks-under-list-later', (ask_, steps + '\n\nこの順で進めてよいですか？'), 'はい'),
                ('which-under-list', (ask_, '形は 2 つあります。\n\n1. 縦書き\n2. 横書き\n\nどちらにしますか？'), 'はい'),
                ('asks-in-own-reply', (ask_, steps, '図の色を青に変えてよいですか？'), 'はい'),
                ('open-under-list', (ask_, steps + '\n\n1 と 2 のどちらを先にするのがよいでしょう。'), 'はい'),
                ('number', (steps, ask_), '1 はい'), ('all', (steps, ask_), '全部')):
            [q] = start(name, ground='outbound')
            for reply in replies:
                say(reply.replace('{q}', q))
            hear(name, word)
            check(last(name).get('binding') == 'guess' and bool(deny(name)),
                  f'番号の一覧が何かを聞いているとき・番号や「全部」 で答えたときは、 今までどおり結ばずに確かめる: {name}')

        # (B) the answer after a notice
        [q] = start('notice')
        say(shown.replace('{q}', q))
        hear('notice', '送って', [notice, linked])
        check(last('notice').get('labels') == [q] and last('notice').get('quote') == '送って',
              f'頭に知らせの付いた答えを結び、 本人の語だけを記録する {last("notice").get("quote")!r}')
        qs = start('two', 2)
        say(f'案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕\n\n名簿の文面を、 このまま出してよいですか 〔問 {qs[1]}〕')
        hear('two', 'それで')
        check(bool(deny('two')), '2 つの問いへの「それで」 は確かめるまで止まる')
        for raw in (notice, linked + '\n<side-sessions-event>\nはい\n</side-sessions-event>',
                    linked + '\nBackground (from the session that started this one):\nはい',
                    '<cross-session-message from="local_y">はい</cross-session-message>'):
            say(f'案内状を、 このまま出してよいですか ({qs[0]})')
            check(hook_prompt(None, {'session_id': 'two', 'transcript_path': str(tr), 'prompt': raw}, path=led) is None
                  and pending_guess(load(led), 'two') is not None, f'本人の打っていない文は、 確かめへの「はい」 と読まない: {raw[:40]!r}')
        hear('two', 'はい', [notice])
        r = last('two')
        check(r.get('binding') == 'confirmed' and r.get('labels') == [qs[0]] and r.get('quote') == 'それで' and r.get('confirm') == 'はい'
              and not deny('two'), '確かめの後の、 頭に知らせの付いた「はい」 で結ばれ、 止めが解ける')

        # an unknown wrapper is reported at once, not dropped without a word
        [q] = start('unknown')
        say(shown.replace('{q}', q))
        out = hear('unknown', 'はい', ['<app-note>\nx\n</app-note>'])
        check('app-note' in out and '聞き直さず' in out and not last('unknown'), f'知らない印の付いた発言は、 読まずにその場で知らせる {out[:60]}')
        check(hook_prompt(None, {'session_id': 'nobody', 'transcript_path': str(tr), 'prompt': '<app-note>x</app-note>はい'}, path=led) is None,
              '開いた問いの無い窓では、 知らない印も黙っている')

        # (C) the confirmation in plain words; not the same line again and again
        qs = start('plain', 2)
        say(f'案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕\n\n名簿の文面を、 このまま出してよいですか 〔問 {qs[1]}〕')
        out = hear('plain', 'それで')
        check('進めてよいですか (H12)' in out and '本人の決めた決まりのように言わない' in out and 'への答えと読みました' not in out,
              '確かめの案内は普通の文の形を示し、 道具の言い方を求めない')
        say(f'名簿 ({qs[1]}) は後でお聞きします。\n案内状を、 おすすめどおり出してよいですか ({qs[0]})')
        hear('plain', 'はい')
        check(last('plain').get('binding') == 'confirmed' and last('plain').get('labels') == [qs[0]],
              '普通の文の確かめ (印は末尾) への「はい」 を、 その問いに結ぶ')
        qs = start('plain-not', 2)
        say(f'案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕\n\n名簿の文面を、 このまま出してよいですか 〔問 {qs[1]}〕')
        hear('plain-not', 'それで')
        say(f'いまの言葉は、 案内状への答えではなく 前の図の頼みと読みました。 よいですか ({qs[0]})')
        hear('plain-not', 'はい', [linked])
        check(last('plain-not').get('binding') == 'dismissed' and not deny('plain-not'), '普通の文の「答えではなく」 の確かめで、 推定を捨てる')

        qs = start('again', 2)
        say(f'案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕\n\n名簿の文面を、 このまま出してよいですか 〔問 {qs[1]}〕')
        hear('again', 'それで')
        say(f'案内状を、 おすすめどおり出してよいですか ({qs[0]})')
        check('もう' not in deny('again'), '1 回目の確かめの後の止めは、 今までの案内')
        first = hear('again', '何の話？')
        say(f'案内状を、 おすすめどおり出してよいですか ({qs[0]})')
        stop = deny('again')
        second = hear('again', 'さっき言ったよ')
        check('同じ確かめをもう出さない' not in first and '同じ確かめをもう出さない' in second and '発言 2 回' in second,
              f'2 回目で解けなければ、 同じ確かめをやめて問いの段を出し直す案内に変わる {second[:80]}')
        check('もう 2 回見せた' in stop and '後に回して答えを待つ' in stop, f'同じ確かめを 2 回見せた後の止めは、 繰り返させない {stop[:80]}')
        say(f'案内状の下書きです。\n\n案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕')
        hear('again', 'はい')
        check(last('again').get('labels') == [qs[0]] and not deny('again'), '問いの段を 1 つだけ出し直せば、 「はい」 がそのまま結ばれて止めが解ける')

        # words the hook never saw are read when an action is stopped, and only the owner's
        for kind in ('user', 'queued'):
            name = f'missed-{kind}'
            qs = start(name, 2)
            say(f'案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕\n\n名簿の文面を、 このまま出してよいですか 〔問 {qs[1]}〕')
            hear(name, 'それで')
            say(f'案内状を、 おすすめどおり出してよいですか ({qs[0]})')
            for origin in ('peer', 'task-notification', ''):
                row('はい', origin=origin, kind=kind)
            row('', kind=kind, parts=[notice])
            check('読み落とし' not in deny(name)[:60] and pending_guess(load(led), name) is not None,
                  f'本人の打っていない行は、 止めの時にも本人の答えと読まない: {kind}')
            say(f'案内状を、 おすすめどおり出してよいですか ({qs[0]})')
            row('はい', kind=kind, parts=[linked, 'はい'])
            say('受けました。 送ります。')
            out = deny(name)
            check('読み落としていた分をいま読んだ' in out and last(name).get('labels') == [qs[0]] and last(name).get('confirm') == 'はい',
                  f'hook が見なかった本人の「はい」 を、 止めの時に会話記録から読む: {kind} {out[:80]}')
            check(not deny(name), f'同じ操作をもう一度打てば通る: {kind}')

        # the same word twice: one the hook read (nothing to bind it to then), one it never saw
        qs = start('twice', 2)
        say(f'案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕\n\n名簿の文面を、 このまま出してよいですか 〔問 {qs[1]}〕')
        hear('twice', 'それで')
        say('今の状況です。')
        hear('twice', 'はい')
        say(f'案内状を、 おすすめどおり出してよいですか ({qs[0]})')
        check('読み落としていた分' not in deny('twice'), 'hook が読んだ発言は、 止めの時に読み直さない')
        row('はい')
        out = deny('twice')
        check('読み落としていた分をいま読んだ' in out and last('twice').get('labels') == [qs[0]] and not deny('twice'),
              f'同じ「はい」 が 2 回あり、 hook が 1 回しか見ていなければ、 残りの 1 回を読む {out[:60]}')
        # words that settle nothing are read once, and the stop's own advice comes back
        qs = start('once', 2)
        say(f'案内状の文面を、 このまま出してよいですか 〔問 {qs[0]}〕\n\n名簿の文面を、 このまま出してよいですか 〔問 {qs[1]}〕')
        hear('once', 'それで')
        row('何の話？')
        clock[0] += dt.timedelta(seconds=1)
        one, two = deny('once'), deny('once')
        check('読み落としていた分をいま読んだ' in one and '読み落としていた分' not in two and '結び先が決まっていない' in two,
              '結べない発言を読み直すのは 1 回だけで、 止めの案内に戻る')


def _desk_selftest(check):
    """Questions put to another session's desk, positions written with a hyphen or a range, and everyday names (the shapes
    were measured, the words are made up)."""
    names = ['甲野']
    for line in ('**指揮所に決めてほしいこと**', '**決めてほしいこと (指揮所へ)**: 道具を直すか', '決めてほしいこと（検収所に聞いています）: 図の注',
                 '依頼元に決めてほしいことが 2 つ残ります。', '**雑用の指揮所が決めること**', '**指揮所へ**: 表の置き場を決めてください',
                 '**検収で決めてほしい点**', '依頼元に決めてほしいと挙げた 2 件は、 手当て済みです。', '**検収で決めてほしい 5 点**'):
        check(to_desk(line + '\n\n- 表の色を青にするか、 赤にするか', names), f'別の窓の役への問いと読む: {line}')
        check(not to_desk(line + '\n\n1. 表の色を青に変えてよいですか？', names), f'役への見出しの下でも、 丁寧な問いが在れば数える: {line}')
    for line in ('甲野さんに決めてほしいこと', '指揮所から甲野さんに決めてほしいこと', '本人に決めてほしいこと (指揮所から)',
                 '指揮所が決めることと、 甲野さんに決めてほしいこと', '指揮所の作業で、 決めてほしいことが 1 つあります。', '検収が済みました。 どちらにするか決めてください。',
                 '「指揮所に決めてほしいこと」 という見出しの下の案で進めてよいですか', 'この件は指揮所が決める形にしてよいですか？',
                 '指揮所に決めてほしいこと (甲野さんにも聞きたい点を含む)',
                 '検収所が判断する範囲を広げてよいですか。', '書記所に聞いてから当てますか？', '指揮所へ: この文面で送ってよいですか？',
                 '次から検収係が決める、 でよいですか？', '検収で決めてほしい点を 2 つに絞りました。 どちらにしますか？',
                 '指揮役に判断してもらう前に、 青か赤かを決めてください。', '**決めてほしいこと** (指揮所に渡す前に): 青か赤か',
                 '指揮所に決めてほしいことは送りました。 残りの 1 つは、 青か赤かを決めてください。'):
        check(not to_desk(line, names), f'本人への問いは、 役の語が在っても今までどおり数える: {line}')
    with tempfile.TemporaryDirectory() as td:
        os.environ['BOARD_ASKS_STATE_DIR'] = str(Path(td) / 'state')
        tr, saved = Path(td) / 't.jsonl', os.environ.get('BOARD_ASKS_OWNER_NAMES')
        os.environ['BOARD_ASKS_OWNER_NAMES'] = '甲野'

        def stop(sid, reply):
            tr.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in (
                {'type': 'user', 'message': {'role': 'user', 'content': 'x'}},
                {'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': reply}]}})) + '\n',
                encoding='utf-8')
            return hook_stop(None, {'session_id': sid, 'transcript_path': str(tr)}, path=Path(td) / 'asks.jsonl') or ''
        try:
            check(stop('d1', '**指揮所に決めてほしいこと**: 表の置き場をどこにするか') == '', '役への問いの段は差し戻さない')
            check('の印' in stop('d2', '指揮所の件で、 甲野さんに決めてほしいことが 1 つあります。 どちらにしますか'),
                  '本人の名の在る段は、 役の語が在っても差し戻す')
        finally:
            if saved is None:
                os.environ.pop('BOARD_ASKS_OWNER_NAMES', None)
            else:
                os.environ['BOARD_ASKS_OWNER_NAMES'] = saved
    ten = [f'H{k}' for k in range(1, 11)]
    for text, n, want in (('5-2の裏面も', 1, ('none', [])), ('５－２の裏面も', 3, ('none', [])), ('12-24 に送って', 3, ('guess', [])),
                          ('12-24 に送って', 1, ('guess', [])), ('3-1 は送って', 3, ('guess', [])), ('12-24 の表も', 1, ('none', [])),
                          ('1-2の裏面も', 3, ('guess', [])), ('1-2', 3, ('order', ten[:2])), ('1〜2の表も', 3, ('guess', [])),
                          ('1〜3 で', 3, ('guess', [])), ('1〜3 以外は送って', 3, ('guess', [])), ('1〜3 のうち 2 だけ送って', 3, ('guess', [])),
                          ('1 以外は送って', 3, ('guess', [])), ('1と3以外は送って', 3, ('guess', [])), ('1 じゃなくて 2 を送って', 3, ('guess', [])),
                          ('①を除いて送って', 3, ('guess', [])), ('H1 以外は送って', 3, ('guess', [])), ('H1 じゃなくて H2 を送って', 3, ('guess', [])),
                          ('1 は送らず 2 を送って', 3, ('guess', [])), ('1は送らず2を送って', 3, ('guess', [])),
                          ('1 は先週のうちに送ったので、 2 を送って', 3, ('guess', [])), ('1 は入れる。 3 は残す。', 3, ('guess', [])),
                          ('①それでいい ②commit してよし、 進めて', 3, ('guess', [])), ('1) はい 2) いいえ', 3, ('guess', [])),
                          ('② で', 3, ('order', ['H2'])), ('③', 3, ('order', ['H3'])), ('1 はい 2 いいえ', 3, ('guess', [])),
                          ('1〜2 は送って、 3 は待って', 3, ('guess', [])), ('1 は送らず 5 を送って', 3, ('guess', [])),
                          ('1 と 3 は送って', 3, ('order', ['H1', 'H3'])), ('1、3', 3, ('order', ['H1', 'H3'])),
                          ('1 も 2 も OK、 足して', 3, ('order', ['H1', 'H2'])), ('①と③を送って', 3, ('order', ['H1', 'H3'])),
                          ('1 2 はい', 3, ('order', ['H1', 'H2'])), ('1 と 5 は送って', 3, ('guess', [])), ('1 と 3 の表も', 3, ('guess', [])),
                          ('1 は 3 月に送って', 3, ('order', ['H1'])), ('1 は来週 3限の後に送って', 3, ('order', ['H1'])), ('1 は図 2 を直してから送って', 3, ('order', ['H1'])),
                          ('1、 3 件とも送って', 3, ('order', ['H1'])), ('1 は 10/21 に送って', 3, ('order', ['H1'])),
                          ('1 だけ送って', 3, ('order', ['H1'])), ('H2 は今週のうちに送って', 3, ('label', ['H2'])),
                          ('1 は今日のうちに送って', 3, ('order', ['H1'])),
                          ('1〜3 は送って', 3, ('order', ten[:3])), ('1-2 は送って', 3, ('order', ten[:2])), ('1~5は送ってよし', 1, ('order', ten[:1])),
                          ('1-6 は送って', 3, ('guess', [])), ('3 も送って', 3, ('order', ['H3'])), ('３はメールで', 1, ('guess', [])),
                          ('1-6 の様式も', 1, ('guess', []))):
        r = bind(text, ten[:n], [], ten[:n], False, known=ten[:n])
        check((r['binding'], r['labels']) == want, f'番号の範囲と、 様式の番号・日付: {text} (問い {n} つ) {r}')
    check(about_problem('昨日の「一覧を先に。 表は後で。」 という話の続き') == '', '何の話か: 引用の中の句点は、 文の区切りに数えない')
    check('1 文' in about_problem('昨日の表の件。 「後で」 の話もある'), '何の話か: 引用の外の句点で分かれた 2 文は、 今までどおり断る')
    block = '名簿の並びを変えますか 〔問 H1〕\n　おすすめ: 変える'
    for name, reply, asks_ in (('前置き', '## 決めてほしいこと\n\nこの問いは一覧に載せてあります。\n\n' + block, False),
                               ('段なし', '## 決めてほしいこと\n\nこの問いは一覧に載せてあります。\n\n表は後で作ります。', True),
                               ('前置きが聞く', '## 決めてほしいこと\n\n図の色を青に変えてよいですか？\n\n' + block, True)):
        check(any(owner_ask_in(p) and not BLOCK_RE.search(p) for p in paragraphs(reply)) == asks_, f'見出しと問いの段の間の前置き: {name}')
    st = {'H1': {'label': 'H1', 'status': 'open', 'about': '発表会の案内状の件', 'text': '案内状の宛名を直しますか', 'recommend': '直す'},
          'H2': {'label': 'H2', 'status': 'open', 'about': '会場の業者の件', 'text': '椅子の追加を頼みますか', 'recommend': '頼む'}}
    for text, want in (('案内状の宛名は先方がやってます。', ('none', [])), ('案内状の宛名はもう送っていました', ('none', [])),
                       ('案内状の宛名はやって', ('content', ['H1'])), ('案内状の宛名は送ってください', ('content', ['H1'])),
                       ('両方はい（椅子の追加は業者も同意）', ('none', [])), ('椅子の追加は業者に頼む、 よろしく', ('content', ['H2']))):
        r = bind(text, ['H1', 'H2'], [], ['H1', 'H2'], False, known=['H1', 'H2'], asks=st)
        check((r['binding'], r['labels']) == want, f'中身の名指しは、 報告とまとめの答えを 1 つに結ばない: {text} {r}')
    check(about_problem('arXiv に載せた論文の訂正の件') == '' and about_problem('iPhone の通知の件') == '', '本人も使う名 (arXiv など) は断らない')
    for about in ('式番号「D2」 の付け替えの話', '論文の図 F6 の色の件', '付録の式 (B12) の係数の件'):
        check(about_problem(about) == '', f'何の話か: 論文の側の番号は、 問いの印と読まない: {about}')
    for about in ('H12 の話の続き', '式の話で、 H12 の件'):
        check('問いの印' in about_problem(about), f'何の話か: 裸の問いの印は、 今までどおり断る: {about}')
    check('sessionId' in about_problem('arXiv の一覧の sessionId の件'), '通す名と並んでも、 作業側の識別子は断る')


def _reword_selftest(check, ask):
    """Rewording an ask that has no key, in synthetic words (measured: a reword whose value was a label, on asks without
    a key, made a new label each time and left the earlier ask open, so the owner's short "send it" to the reworded
    draft matched both and needed a second confirmation)."""
    with tempfile.TemporaryDirectory() as td:
        os.environ['BOARD_ASKS_STATE_DIR'] = str(Path(td) / 'state')
        led, tr = Path(td) / 'asks.jsonl', Path(td) / 't.jsonl'
        base = {'ground': 'outbound', 'recommend': 'この下書きのまま送る', 'keys': []}
        n_asks = lambda: len([x for x in load(led) if x.get('type') == 'ask'])
        r0 = ask(None, [dict(base, text='研究会の案内の下書きを送ってよいですか')], session='rw-a', path=led)
        lb = r0[0]['label']
        check(r0[0].get('sibling_note') == '', '言い直し: 同じ理由の開いた問いが無ければ注意を出さない')
        r = ask(None, [dict(base, text='日付を直した研究会の案内の下書きを送ってよいですか', reword=lb)], session='rw-a', path=led)
        check(r[0]['status'] == 'refused' and f'--label {lb}' in r[0]['message'] and n_asks() == 1,
              f'言い直し: 値が印だけで key が無いと断り、 新しい印を立てない {r}')
        r = ask(None, [dict(base, text='別の文の案内を送ってよいですか', reword='日付を直した')], session='rw-a', path=led)
        check(r[0]['status'] == 'refused' and '--label' in r[0]['message'] and n_asks() == 1,
              f'言い直し: 言い直す相手の無い言い直しは断る {r}')
        r = ask(None, [dict(base, text='日付を直した研究会の案内の下書きを送ってよいですか', reword='日付を直した', target=lb)],
                session='rw-a', path=led)
        st = state(load(led))
        check(r[0]['status'] == 'reworded' and r[0]['label'] == lb and n_asks() == 1
              and [x for x, a in st.items() if a['status'] == 'open'] == [lb]
              and st[lb]['text'].startswith('日付を直した') and (st[lb].get('rewords') or [{}])[-1].get('reason') == '日付を直した',
              f'言い直し: key の無い問いを印で名指して同じ印のまま言い直す {r}')
        check(ask(None, [dict(base, text='印だけの問い', target=lb)], session='rw-a', path=led)[0]['status'] == 'refused',
              '言い直し: ask の --label は言い直しのときだけ')
        check(ask(None, [dict(base, text='無い印の言い直し', reword='直した', target='H999')], session='rw-a',
                  path=led)[0]['status'] == 'refused', '言い直し: 開いていない印は断る')
        check(ask(None, [dict(base, text='別の窓からの言い直し', reword='直した', target=lb)], session='rw-b',
                  path=led)[0]['status'] == 'refused', '言い直し: 別の窓の問いは言い直さない')
        rk = ask(None, [dict(base, text='名簿の写しを送ってよいですか', keys=['todo:rw:1'])], session='rw-a', path=led)
        check(lb in rk[0].get('sibling_note', '') and 'この窓が出した同じ理由' not in format_block(rk),
              f'言い直し: 同じ理由の開いた問いがあれば依頼側にだけ注意を出す (本人の段には出さない) {rk}')
        check(ask(None, [dict(base, text='名簿の写しを直して送ってよいですか', keys=['todo:rw:1'], reword='直した', target=lb)],
                  session='rw-a', path=led)[0]['status'] == 'refused', '言い直し: key の問いと印が食い違えば断る')
        check(ask(None, [dict(base, text='案内に key を付けて送ってよいですか', keys=['todo:rw:2'], reword='直した', target=lb)],
                  session='rw-a', path=led)[0]['status'] == 'refused', '言い直し: 名指した問いの持たない key は断る')

        def write_tr(*turns):
            lines = []
            for u, a_ in turns:
                lines.append({'type': 'user', 'message': {'role': 'user', 'content': u}})
                lines.append({'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': a_}]}})
            tr.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in lines) + '\n', encoding='utf-8')

        def block(*labels):
            s = state(load(led))
            return format_block([dict(s[x], status='made', message='') for x in labels])

        def last_answer(session):
            return ([x for x in load(led) if x.get('type') == 'answer' and x.get('session') == session] or [{}])[-1]
        # the measured shape after the fix: the reply before showed the question, the latest reply the same label
        # reworded, and a short "send it" binds without a second confirmation
        a1 = ask(None, [dict(base, text='面談の日程の返事を送ってよいですか')], session='rw-c', path=led)[0]['label']
        before = block(a1)
        a1r = ask(None, [dict(base, text='結びを短くした面談の日程の返事を送ってよいですか', reword='結びを短くした', target=a1)],
                  session='rw-c', path=led)[0].get('label') or ''
        write_tr(('返事の下書きを見せて', before), ('結びを短くして', block(a1r) if a1r else ''))
        msg = hook_prompt(None, {'session_id': 'rw-c', 'transcript_path': str(tr), 'prompt': '送って'}, path=led) or ''
        ans = last_answer('rw-c')
        check(a1r == a1 and '結んだ' in msg and ans.get('binding') == 'order' and ans.get('labels') == [a1],
              f'言い直し: 同じ印で言い直した問いへの「送って」 は 1 回で結ぶ {msg[:120]} {ans}')
        # another matter's open question in the reply before: the confirmation stays (the guard against binding the
        # answer to the wrong ask)
        b1 = ask(None, [dict(base, text='挨拶の一斉メールを送ってよいですか')], session='rw-d', path=led)[0]['label']
        b2 = ask(None, [dict(base, text='断りの返事を送ってよいですか')], session='rw-d', path=led)[0]['label']
        before = block(b1, b2)
        b2r = ask(None, [dict(base, text='最後の文を消した断りの返事を送ってよいですか', reword='最後の文を消した', target=b2)],
                  session='rw-d', path=led)[0].get('label') or ''
        write_tr(('2 通の下書きを見せて', before), ('断りの最後の文を消して', block(b2r) if b2r else ''))
        msg = hook_prompt(None, {'session_id': 'rw-d', 'transcript_path': str(tr), 'prompt': '送って'}, path=led) or ''
        ans = last_answer('rw-d')
        check(b2r == b2 and '結び先が決まらない' in msg and ans.get('binding') == 'guess'
              and set(ans.get('candidates') or []) == {b1, b2},
              f'言い直し: 前の返事に別の件の開いた問いがあれば確かめを残す {msg[:120]} {ans}')


def _limits_selftest(check, full_ask):
    """The source of a limit, what stops meanwhile, and the approval block that an earlier reply already showed. The
    wording checks themselves are board_ask_limits.py's own cases; here is what the ledger does with them."""
    with tempfile.TemporaryDirectory() as td:
        os.environ['BOARD_ASKS_STATE_DIR'] = str(Path(td) / 'state')
        led, tr = Path(td) / 'asks.jsonl', Path(td) / 't.jsonl'
        idle = '止まる = なし / 進める = 下調べ'

        def one(sid='lim', **kw):   # a policy ask needs the key of its work, and one work asks its policy once
            it = dict({'keys': [] if kw.get('target') or kw.get('ground') == 'choice' else [f'session:{sid}'],
                       'text': '下調べの方針でよいですか', 'ground': 'policy', 'recommend': 'その形で', 'about': '会場選びの件',
                       'while_waiting': idle}, **kw)
            return full_ask(None, [it], session=sid, path=led)[0]
        # the prior record on a policy ask (it was dropped without a word)
        own = '本人が読むまで写さない、 という作業の側の約束'
        r = one('lim-a', prior=own, prior_terms=['写さない'])
        rec = load(led)[-1]
        check(r['status'] == 'made' and rec.get('prior') == own and rec.get('prior_terms') == ['写さない']
              and f'　前の記録: {own}' in format_block([r]), f'方針の問いでも、 渡した前の記録が台帳と本人の段に残る {r}')
        r = one('lim-b', text='下見の方針でよいですか')
        check(r['status'] == 'made' and 'prior' not in load(led)[-1] and '前の記録' not in format_block([r]),
              '方針の問いに前の記録を求めはしない (渡さなければ、 段も今までと同じ)')
        # the measured case: lifting a promise the work side made
        lift = {'text': '結果を、 共有の置き場に置いてよいですか', 'effect': '本人が読むまで写さない、 という今の約束を、 この分だけ外します',
                'recommend': '置く'}
        r = one('lim-c', prior=own, prior_terms=['写さない'], **lift)
        check(r['status'] == 'refused' and '出どころが無い' in r['message'], f'作業の側の約束を外す問いは立てない {r}')
        r = one('lim-c', ground='choice', prior='無し (見た範囲 = 台帳と会話の記録)', prior_terms=['写さない'], **lift)
        check(r['status'] == 'made', f'引いて見つからなければ、 語と範囲を書いて立つ {r}')
        r2 = one('lim-c', ground='choice', reword='文を短くした', target=r['label'], prior=own, **dict(lift, text='結果を共有の置き場に置いてよいですか'))
        check(r2['status'] == 'refused' and '出どころが無い' in r2['message'], '言い直しで、 出どころを作業の側の約束に替えた物も立てない')
        # a position nobody waits for (claude-config conventions/concise-output.md#thinking-not-asked)
        p = dict(text='連続な場合も同じ置き方とする、 で決めてよいですか', ground='choice', prior='無し (見た範囲 = 台帳)', prior_terms=['置き方'])
        r = one(**p)
        check(r['status'] == 'refused' and '分かれ道' in r['message'], f'立場を決めさせる問いは、 止まる仕事が無ければ立てない {r}')
        r = one(**dict(p, while_waiting='止まる = 締め切りの在る 1 節 / 進める = なし'))
        check(r['status'] == 'made', f'止まる仕事が在れば、 立場の問いも立つ {r}')
        r2 = one(**dict(p, text='置き方を同じにする、 で決めてよいですか', reword='短くした', target=r['label'], while_waiting=idle))
        check(r2['status'] == 'refused' and '分かれ道' in r2['message'], '言い直しで止まる仕事が無くなった立場の問いも立てない')
        # what stops while there is no answer
        r = one(text='題を決めてよいですか', ground='choice', prior='無し (見た範囲 = 台帳)', prior_terms=['題'], while_waiting='')
        check(r['status'] == 'refused' and '--while-waiting' in r['message'], '止まる仕事の欄が無い選ぶ問いは立てない')
        q = dict(text='題を決めてよいですか', ground='choice', prior='無し (見た範囲 = 台帳)', prior_terms=['題'])
        plain = one(**q)
        block = format_block([plain]).splitlines()
        check(plain['status'] == 'made' and block == ['会場選びの件', f"題を決めてよいですか 〔問 {plain['label']}〕",
                                                      '　前の記録: 無し (見た範囲 = 台帳)', '　おすすめ: その形で'],
              f'止まる仕事が無ければ、 本人の段は 1 字も変わらない {block}')
        r = one(**dict(q, text='題を決めてよいか', reword='題の案を足した', target=plain['label'], while_waiting='止まる = 2 人の議論 / 進める = なし'))
        now = state(load(led))[plain['label']]
        check(r['status'] == 'reworded' and format_block([r]).splitlines()[4] == '　答えが無い間、 止まる仕事: 2 人の議論'
              and now.get('while_waiting') == '止まる = 2 人の議論 / 進める = なし', f'言い直しで止まる仕事を書けば、 段と台帳に出る {r}')
        r = one(**dict(q, text='題を決めますか', reword='語尾', target=plain['label'], while_waiting=''))
        check(r['status'] == 'reworded' and r.get('while_waiting') == '止まる = 2 人の議論 / 進める = なし', '言い直しは前の欄を引き継ぐ')
        r = one(**dict(q, text='名を決めてよいですか', while_waiting='止まる = tools/x.py の直し / 進める = なし'))
        check(r['status'] == 'refused' and '本人が読む' in r['message'], '止まる仕事に作業側の語があれば断る (本人の段に出る)')
        check('答えが無い間' in digest(None, 'lim', path=led), '圧縮の後の一覧にも、 止まる仕事と進める仕事が残る')
        # the approval block: one reply since the owner last spoke is enough, and two open approvals need the last one
        files = lambda h: [{'repo': 'work', 'path': 'tools/a.py', 'sha': h * 64}]   # noqa: E731
        ap = Path(td) / 'ap.jsonl'

        def rows(*recs):
            tr.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in recs))
        say = lambda role, t: {'type': role, 'message': {'role': role, 'content': [{'type': 'text', 'text': t}]}}   # noqa: E731
        owner = {'type': 'user', 'origin': {'kind': 'human'}, 'message': {'role': 'user', 'content': 'はい'}}
        notice = say('user', '<task-notification>終わった</task-notification>')
        ended = {'type': 'system', 'subtype': 'stop_hook_summary'}   # what the app writes after a Stop: the reply before it was judged then
        n = [0]

        def stop(open_labels, *recs):
            n[0] += 1
            _append(ap, [{'type': 'ask', 'label': lb, 'ground': 'rule', 'text': '候補のとおり当ててよいですか', 'files': files(h),
                          'session': f'ap{n[0]}', 'created_at': now_iso()} for lb, h in open_labels])
            rows(*recs)
            return hook_stop(None, {'session_id': f'ap{n[0]}', 'transcript_path': str(tr)}, path=ap) or ''
        full = lambda lb, h: f'候補のとおり当ててよいですか 〔問 {lb}〕\n　当てる file と、 候補の SHA-256 の頭:\n　- work/tools/a.py = {h * 12}'   # noqa: E731
        out = stop([('H71', 'a')], owner, say('assistant', full('H71', 'a')), ended, notice, say('assistant', '作業が 1 つ済んだ。 (H71) はそのまま。'))
        check('同じ返事に無い' not in out, f'先の返事に名と値が出ていれば、 後の返事を差し戻さない {out[:200]}')
        out = stop([('H72', 'b')], owner, say('assistant', '作業が 1 つ済んだ。 候補を当てる件 (H72) はそのまま。'))
        check('H72' in out and '同じ返事に無い' in out, f'どの返事にも出ていなければ、 今までどおり差し戻す {out[:200]}')
        out = stop([('H73', 'c')], say('assistant', full('H73', 'c')), ended, owner, say('assistant', '作業が 1 つ済んだ。 (H73) はそのまま。'))
        check('同じ返事に無い' in out, f'本人の前の発言より前の返事は数えない {out[:200]}')
        out = stop([('H74', 'd'), ('H75', 'e')], owner, say('assistant', full('H74', 'd') + '\n\n' + full('H75', 'e')), ended, notice,
                   say('assistant', '作業が 1 つ済んだ。 (H74) はそのまま。'))
        check('H74' in out and '1 つの段だけ' in out, f'開いた承認の問いが 2 つなら、 最後の返事に無いと差し戻す {out[:300]}')
        out = stop([('H76', 'f')], owner, say('assistant', '当てる file は tools/a.py。 (H76)'), ended, notice,
                   say('assistant', f'値は {"f" * 12}。 (H76) はそのまま。'))
        check('同じ返事に無い' in out, '名と値が別々の返事に分かれている物は、 出ていると数えない')


def selftest():
    ok = True
    verbose = bool(os.environ.get('BOARD_ASKS_SELFTEST_VERBOSE'))   # PASS lines too (board_asks.mutants.json reads them)
    full_ask = globals()['ask']

    def real_ask(root, items, **kw):
        # the cases of the about / prior-record fields; what stops meanwhile has its own cases, which call full_ask
        return full_ask(root, [dict({'while_waiting': '止まる = なし / 進める = なし'}, **it) for it in items], **kw)

    def ask(root, items, **kw):
        # the cases older than the about / prior-record fields fill them (those fields have their own cases below,
        # which call real_ask)
        return real_ask(root, [dict({'about': '試験のための話', 'prior': '無し (見た範囲 = 試験の台帳)',
                                     'prior_terms': ['試験']}, **it) for it in items], **kw)

    def check(cond, msg):
        nonlocal ok
        if not cond:
            ok = False
            print('FAIL', msg)
        elif verbose:
            print('PASS', msg)
    saved = {k: os.environ.get(k) for k in ('BOARD_ASKS_PREFIX', 'BOARD_ASKS_STATE_DIR')}
    try:
        with tempfile.TemporaryDirectory() as td:
            led = Path(td) / 'asks.jsonl'
            os.environ['BOARD_ASKS_PREFIX'] = 'H'
            os.environ['BOARD_ASKS_STATE_DIR'] = str(Path(td) / 'state')
            r = ask(None, [{'text': '問い一', 'recommend': 'はい', 'ground': 'choice', 'keys': ['todo:x:1']},
                           {'text': '問い二', 'recommend': 'いいえ', 'ground': 'fact'}], session='s1', path=led)
            check([x['label'] for x in r] == ['H1', 'H2'], f'印 = 機械ごとの字 + 通し番号 {r}')
            os.environ.pop('BOARD_ASKS_PREFIX')
            check(prefix(led) == 'H', '一度渡された字は台帳の隣に残り、 手で打つ ask も同じ字を使う')
            check(prefix(Path(td) / 'other.jsonl') == 'Q', '字の設定が無ければ Q (機械の名の頭字は M4・M5 と重なる)')
            os.environ['BOARD_ASKS_PREFIX'] = 'H'
            r2 = ask(None, [{'text': '問い一', 'ground': 'choice', 'keys': ['todo:x:1']}], session='s2', path=led)
            check(r2[0]['status'] == 'reused' and r2[0]['label'] == 'H1' and '別の問い' not in r2[0]['message'],
                  '同じ key の開いた問いはその印で出し直す')
            r2b = ask(None, [{'text': '全然ちがう問い', 'ground': 'choice', 'keys': ['todo:x:1']}], session='s2', path=led)
            check(r2b[0]['status'] == 'refused' and '別の問い' in r2b[0]['message'] and 'H1' in r2b[0]['message'],
                  '同じ key で文が違う問いは、 前の問いの印で出し直さずに断り、 key を分けるよう言う')
            check(format_block(r2b).splitlines()[-1].startswith("(立てない) → 別の問いなら --key 'todo:x:1#2' で立て直す"),
                  f'断りの行の頭に、 key を分けた立て直しの形が出る (切った出力でも読める) {format_block(r2b)}')
            # an answered question holds the key: a second question out of the same request is refused, and the printed
            # line starts with the split key (measured: the cut refusal hid it and the ask had no carrier)
            led2 = Path(td) / 'asks-split.jsonl'
            q1 = ask(None, [{'text': '当ててよいですか', 'recommend': 'はい', 'ground': 'choice', 'keys': ['request:r1']}],
                     session='sp', path=led2)
            answer(None, [q1[0]['label']], 'はい', 'confirmed', session='sp', path=led2)
            q2 = ask(None, [{'text': '見出しを 1 回押してもらえますか', 'recommend': '押す', 'ground': 'choice', 'keys': ['request:r1']}],
                     session='sp', path=led2)
            check(q2[0]['status'] == 'refused' and format_block(q2).splitlines()[-1].startswith(
                "(立てない) → 別の問いなら --key 'request:r1#2' で立て直す"),
                  f'答え済みの問いと同じ key の別の問い = 断りの行の頭に #2 の立て直し {format_block(q2)}')
            q3 = ask(None, [{'text': '見出しを 1 回押してもらえますか', 'recommend': '押す', 'ground': 'choice',
                             'keys': ['request:r1#2']}], session='sp', path=led2)
            q4 = ask(None, [{'text': 'もう 1 つ別の操作を頼めますか', 'recommend': '頼む', 'ground': 'choice', 'keys': ['request:r1']}],
                     session='sp', path=led2)
            check(q3[0]['status'] == 'made' and "'request:r1#3'" in (q4[0].get('next') or ''),
                  f'#2 を持つ問いがあれば、 次の立て直しは #3 {q3} {q4}')
            check(ask(None, [{'text': '理由なし', 'ground': 'nothing'}], session='s1', path=led)[0]['status'] == 'refused',
                  '理由の無い問いは立てない')
            r4 = ask(None, [{'text': '規則', 'ground': 'rule'}], session='s1', path=led)
            check(r4[0]['status'] == 'refused' and 'evidence' in r4[0]['message'], '規則の理由には変更の在りかが要る')
            rr = Path(td) / 'r'   # the evidence's repo dir must exist (the gate resolves and refuses a missing one)
            rr.mkdir()
            stub = Path(td) / 'validator.py'
            stub.write_text('import json,sys\nev=sys.argv[sys.argv.index("--evidence")+1].split("@",1)[1]\n'
                            'print(json.dumps({"error": "読めない"} if "bad" in ev else {"ok": "needs" in ev, "message": "stub"}))\n',
                            encoding='utf-8')
            r5 = ask(None, [{'text': '要らない規則', 'ground': 'rule', 'evidence': f'{rr}@HEAD:free'}], session='s1', path=led, validator=stub)
            r6 = ask(None, [{'text': '要る規則', 'ground': 'rule', 'evidence': f'{rr}@HEAD:needs'}], session='s1', path=led, validator=stub)
            check(r5[0]['status'] == 'refused' and r6[0]['status'] == 'made' and r6[0]['label'] == 'H3', f'判定の道具が要らないと言えば立てない {r5} {r6}')
            r5b = ask(None, [{'text': '理由を選び直した規則', 'ground': 'choice', 'evidence': f'{rr}@HEAD:free'}], session='s1', path=led, validator=stub)
            check(r5b[0]['status'] == 'refused', '変更の在りかがあれば理由に依らず判定の道具を通す')
            # outbound = a send's approval: the evidence is the draft file (judged by the stub it would be "needs no ruling")
            (rr / 'draft-free.txt').write_text('メールの下書き\n', encoding='utf-8')
            ro = ask(None, [{'text': 'この下書きのメールを事務に送るか', 'ground': 'outbound', 'keys': ['todo:x:mail'],
                             'evidence': f'{rr}@worktree:draft-free.txt'}], session='s1', path=led, validator=stub)
            check(ro[0]['status'] == 'made' and '下書きの file' in ro[0]['message'],
                  f'外への発信の問いは在りかを下書きの file として受け、 判定の道具に回さない {ro}')
            ro2 = ask(None, [{'text': '無い下書きのメールを送るか', 'ground': 'outbound', 'keys': ['todo:x:mail2'],
                              'evidence': f'{rr}@worktree:no-such-draft.txt'}], session='s1', path=led, validator=stub)
            check(ro2[0]['status'] == 'refused' and '下書きの file が無い' in ro2[0]['message'],
                  f'外への発信の在りかの下書きの file が無ければ立てない {ro2}')
            check(_draft_present(f'{rr}@candidate={rr / "draft-free.txt"}:x.txt')[0] and not _draft_present('nonsense')[0],
                  '候補の写しの形の在りかも受け、 形の読めない在りかは断る')
            r5c = ask(None, [{'text': '在りかの誤り', 'ground': 'rule', 'evidence': f'{rr}@HEAD:bad'}], session='s1', path=led, validator=stub)
            check(r5c[0]['status'] == 'refused' and '読めない' in r5c[0]['message'], '判定の道具の誤りを理由として返す')
            r5d = ask(None, [{'text': '守りが止めた規則', 'ground': 'rule', 'evidence': f'{rr}@HEAD:free', 'denied': '断った件の網'}],
                      session='s1', path=led, validator=stub)
            check(r5d[0]['status'] == 'made' and '書く時の守りが止めた' in r5d[0]['message'],
                  '書く時の守りが止めた変更は、 判定の道具が要らないと言っても立てる')
            check('--denied' in r5[0]['message'], '要らないと断る時は、 守りが止めた時の立て直し方を添える')
            r7 = ask(None, [{'text': '道具なし', 'ground': 'rule', 'evidence': f'{rr}@HEAD:x'}], session='s1', path=led,
                     validator=Path(td) / 'missing.py')
            check(r7[0]['status'] == 'made' and r7[0]['message'].startswith('⚠️'), '判定の道具が無ければ立てて、 確かめていないと言う')
            # the evidence's relative repo dir is resolved from the board root's parents, not from the asking shell's dir
            # (measured: the same relative evidence judged "no ruling needed" from the work root and "unreadable, asked
            # anyway" from a repo dir)
            work = Path(td) / 'work'
            (work / 'repoA').mkdir(parents=True)
            (work / 'board').mkdir()
            echo = Path(td) / 'echo.py'
            echo.write_text('import json,sys\nev=sys.argv[sys.argv.index("--evidence")+1]\n'
                            'print(json.dumps({"ok": True, "message": "saw " + ev}))\n', encoding='utf-8')
            cwd0 = os.getcwd()
            try:
                os.chdir(rr)
                rv = ask(work / 'board', [{'text': '相対の在りか', 'ground': 'rule', 'evidence': 'repoA@HEAD:x.md'}],
                         session='s1', path=led, validator=echo)
            finally:
                os.chdir(cwd0)
            check(rv[0]['status'] == 'made' and f'saw {(work / "repoA").resolve()}@HEAD:x.md' in rv[0]['message'],
                  f'在りかの相対の repo の名は、 掲示板の root の上の dir から解いて絶対 path で判定の道具に渡す {rv}')
            rm = ask(work / 'board', [{'text': '無い repo の在りか', 'ground': 'rule', 'evidence': 'nowhere@HEAD:x.md'}],
                     session='s1', path=led, validator=echo)
            check(rm[0]['status'] == 'refused' and '無い' in rm[0]['message'],
                  f'在りかの repo がどこにも無ければ立てない (判定できないまま立てない) {rm}')
            # --denied is the guard's own refusal copied from this window's tool results, not an account of it
            trp = Path(td) / 'denied-transcript.jsonl'
            trp.write_text(json.dumps({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content':
                           '🛑 guard: 本人の具体的な裁定が無い保護領域の変更です。適用しない。'}]}}, ensure_ascii=False) + '\n',
                           encoding='utf-8')
            os.environ['BOARD_ASKS_TRANSCRIPT'] = str(trp)
            try:
                rd1 = ask(None, [{'text': '守りが止めた (写し)', 'ground': 'rule', 'evidence': f'{rr}@HEAD:free',
                                  'denied': '本人の具体的な裁定が無い保護領域の変更です。'}], session='s1', path=led, validator=stub)
                rd2 = ask(None, [{'text': '守りが止めた (言い換え)', 'ground': 'rule', 'evidence': f'{rr}@HEAD:free',
                                  'denied': '検収係が委任の承認を出さなかった'}], session='s1', path=led, validator=stub)
            finally:
                os.environ.pop('BOARD_ASKS_TRANSCRIPT', None)
            check(rd1[0]['status'] == 'made' and '⚠️ --denied' not in rd1[0]['message'],
                  f'--denied が会話記録の守りの理由の写しなら立てる {rd1}')
            check(rd2[0]['status'] == 'refused' and 'candidate=' in rd2[0]['message'],
                  f'--denied が会話記録に無い言い換えなら立てず、 候補を在りかにするよう言う {rd2}')
            check('⚠️ --denied' in r5d[0]['message'], '会話記録が見つからなければ立てて、 照らせなかったと添える')
            # a question out of a reviewer's accept: only the classes the accept gave to the owner; decided ones are not asked
            bd = Path(td) / 'rboard'
            thr = bd / 'events' / 'proj' / '2026-01-01-x'
            thr.mkdir(parents=True)
            tsn = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            rq = '20260101T000000Z-claude-req001'
            (thr / f'20260101T000000Z--{rq}.json').write_text(json.dumps({'kind': 'request', 'event_id': rq, 'request_id': rq,
                'actor': {'agent': 'claude', 'session_id': 'cond-1111-aaaa'}}), encoding='utf-8')
            (thr / f'{tsn}--20260101T000100Z-claude-acc001.json').write_text(json.dumps({'kind': 'accept', 'request_id': rq,
                'event_id': '20260101T000100Z-claude-acc001', 'created_at': now_iso(),
                'details': 'review-verdict: ok\nreview-decided: 形を全部止めるか => 止める (理由)\nreview-owner: outbound: 送るか'}),
                encoding='utf-8')
            ra = ask(bd, [{'text': '検収係が決めた問い', 'ground': 'choice', 'keys': [f'request:{rq}']}], session='cond-1111-aaaa', path=led)
            check(ra[0]['status'] == 'refused' and 'review-decided' in ra[0]['message'],
                  f'受け取りが本人のものと分類しなかった理由の問いは立てない (検収係が決めた答えで進める) {ra}')
            rb = ask(bd, [{'text': '送るか', 'ground': 'outbound', 'keys': [f'request:{rq}#2']}], session='cond-1111-aaaa', path=led)
            check(rb[0]['status'] == 'made', f'受け取りが本人のものと分類した理由の問いは立てる {rb}')
            rb2 = ask(bd, [{'text': '同じ依頼の 3 つ目', 'ground': 'choice', 'keys': [f'request:{rq}#3']}], session='cond-1111-aaaa', path=led)
            check(rb2[0]['status'] == 'refused' and 'review-decided' in rb2[0]['message'],
                  f'key を分けた同じ依頼の問い (request:<id>#3) も、 その依頼の受け取りで判定する {rb2}')
            rc = ask(bd, [{'text': '鍵なしの問い', 'ground': 'choice', 'keys': ['free-form-key']}], session='cond-1111-aaaa', path=led)
            check(rc[0]['status'] == 'refused' and 'request:' in rc[0]['message'],
                  f'最近の受け取りのある依頼元の、 どこから出たかの key の無い問いは立てない {rc}')
            rc2 = ask(bd, [{'text': '受け取りと別の問い', 'ground': 'choice', 'keys': ['free-form-key2'],
                            'not_from_review': '本人の予定の問い'}], session='cond-1111-aaaa', path=led)
            rc3 = ask(bd, [{'text': 'TODO の問い', 'ground': 'choice', 'keys': ['todo:x:9']}], session='cond-1111-aaaa', path=led)
            check(rc2[0]['status'] == 'made' and rc3[0]['status'] == 'made',
                  '受け取りから出したのでない問いは --not-from-review か、 どこから出たかの key で立つ')
            rp = ask(bd, [{'text': '方針でよいか', 'ground': 'policy', 'keys': [f'session:cond-1111-aaaa']}], session='cond-1111-aaaa', path=led)
            check(rp[0]['status'] == 'made', f'実装の前の方針の確認は、 この門では止めない (規則 18 は本人の裁定のまま) {rp}')
            rn = ask(bd, [{'text': '別の窓の問い', 'ground': 'choice', 'keys': ['free-form-key3']}], session='other-2222-bbbb', path=led)
            check(rn[0]['status'] == 'made', f'受け取りの無い窓の問いは、 今までどおり立つ {rn}')
            blk = format_block(r)
            check('問い一 〔問 H1〕' in blk and 'おすすめ: はい' in blk and not blk.startswith('〔'), '問いの段の形 (中身が先、 印は後ろ)')
            check(shown_by(load(led), 's2') == ['H1'], '出し直した問いも見せた問いに数える')
            # binding
            o2 = ['H1', 'H2']
            check(bind('H2 OK', o2, [], o2) == {'binding': 'label', 'labels': ['H2'], 'candidates': [], 'defer': False}, '印で答えた')
            check(bind('Ｈ２　ＯＫ', o2, [], o2)['labels'] == ['H2'], '全角の印も読む')
            check(bind('H9 OK', ['H1'], [], ['H1', 'H9'])['binding'] == 'none', 'この session が見せていない印には結ばない')
            check(bind('H9 OK', ['H1'], [], ['H1', 'H9'], known=['H9'])['labels'] == ['H9'], '前に見せた印なら前の返事の問いでも結ぶ')
            check(bind('M5 の Mac でやって', ['M4'], [], ['M4', 'M5'])['binding'] == 'none', '見せていない機種名の類は印にしない')
            b = bind('H2 は後で考える', o2, [], o2)
            check(b['binding'] == 'label' and b['defer'], '先送りの答えは印に結ぶが閉じない')
            check(bind('１２OK', o2, [], o2)['labels'] == ['H1', 'H2'], '並びの番号 (連記) = 直前の返事の問いの段だけなら確定')
            check(bind('12は違う', o2, [], o2)['binding'] == 'guess', '連記の後が肯定の語だけでなければ推定 (別の一覧の 12 番かもしれない)')
            check(bind('arxiv v3 で', ['V3'], [], ['V3'])['binding'] == 'none', '小文字の v3 は印でない')
            check(bind('１　はい\n２　来週でいい', o2, [], o2)['labels'] == ['H1', 'H2'], '行ごとの番号')
            check(bind('10はいらない', o2, [], o2)['binding'] == 'guess', '問いの数を越える 2 桁は分けない (推定)')
            check(bind('11は後で', o2, [], o2)['binding'] == 'guess', '同じ字の 2 桁は分けない')
            check(bind('１はメールで伝えよう', o2, [], o2, other_numbered_now=True)['binding'] == 'guess', '番号つきの見出しもあれば推定')
            b = bind('1 OK', ['H3'], ['H1'], ['H1', 'H3'])
            check(b['binding'] == 'guess' and b['candidates'] == ['H3', 'H1'], f'前の返事にも開いた問いがあれば推定 {b}')
            check(bind('3 OK', o2, [], o2)['binding'] == 'guess', '並びの外の番号は推定')
            check(bind('全部おすすめで', o2, [], o2)['candidates'] == o2, '全部 = 直前の問いを候補にする')
            check(bind('3 つとも案どおり', ['H1', 'H2', 'H4'], [], ['H1', 'H2', 'H4'])['candidates'] == ['H1', 'H2', 'H4'],
                  '「3 つとも」 は数を明示したまとめ答えの候補')
            check(bind('2件メールが来てるので見て', o2, [], o2)['binding'] == 'none', '「2件…」 は答えでない')
            check(bind('1つだけ聞きたいんだけど', o2, [], o2)['binding'] == 'none', '「1つだけ…」 は答えでない')
            check(bind('それで、どうなった？', ['H1'], [], ['H1'])['binding'] == 'none', '肯定の語で始まる問い返しは答えでない')
            check(bind('送ってほしい資料がある', ['H1'], [], ['H1'])['binding'] == 'none', '肯定の語で始まる依頼は答えでない')
            check(bind('12/24でいいよ', ['H1'], [], ['H1'])['binding'] == 'none', '日付は番号でない')
            check(bind('それより先にメールを見て', ['H1'], [], ['H1'])['binding'] == 'none', '答えでない発言は結ばない')
            check(bind('はい', ['H1'], [], ['H1'])['labels'] == ['H1'], '問い 1 つへの「はい」')
            check(bind('はい', o2, [], o2)['binding'] == 'guess', '問い 2 つへの「はい」 は推定')
            for txt in ('### 1. 報告', '| 1 | 案 |', '(1) 案', '１．案', '1、案', '（１）案'):
                check(numbered_outside_blocks(txt + '\n〔問 H1〕 x\n'), f'番号の形を拾う: {txt}')
            check(not numbered_outside_blocks('〔問 H1〕 x\n```\n1. code\n```'), '問いの段と code の中は数えない')
            # answers and the stop on effective actions
            answer(None, [], '1 OK', 'guess', session='s1', candidates=['H1', 'H3'], path=led, from_hook=True)
            check(guess_marker('s1').exists(), '推定のあいだは印の file がある')
            deny = lambda tool, inp=None, s='s1': hook_pretool(None, {'session_id': s, 'tool_name': tool, 'tool_input': inp or {}}, path=led)
            check(deny('SendMessage'), '推定のあいだは別の session への message を止める')
            check(deny('mcp__ccd_session_mgmt__send_message'), 'app の別 session への message も止める')
            check(deny('mcp__ccd_session__start_session'), 'session を起こすのも止める')
            check(deny('Read') is None, '読むのは止めない')
            check(deny('Edit', {'file_path': '/r/todo/a.yaml'}), 'TODO の記録も止める')
            check(deny('Edit', {'file_path': '/r/review/author-decisions.md'}), '決定の台帳も止める')
            check(deny('Bash', {'command': 'python3 send_mail.py --to x --send'}), '送信の道具も止める')
            check(deny('Bash', {'command': 'python3 board_asks.py list --root b; python3 send_mail.py --send'}),
                  '台帳の道具と ; でつないだ送信も止める')
            check(deny('Bash', {'command': "cat <<'EOF' > ~/r/todo/a.yaml\nx\nEOF"}), 'heredoc で TODO に書くのも止める')
            check(deny('Bash', {'command': 'rm ~/.claude/state/board-asks/s1.guess'}), '推定の印の file を消すのも止める')
            check(deny('Bash', {'command': 'cat ~/b/.local/asks.jsonl'}) is None, '台帳を読むのは止めない')
            check(deny('Bash', {'command': 'python3 board_asks.py answer --label H1 --binding confirmed'}), '台帳の答えを手で書くのは止める')
            check(deny('Bash', {'command': 'python3 board_asks.py ask --root b --text x --ground fact'}) is None, '問いを立てるのは止めない')
            check(deny('Bash', {'command': 'python3 board.py show --root b --request R1'}) is None, '掲示板を読むのは止めない (--request の値)')
            check(deny('Bash', {'command': 'python3 board.py claim --root b --request R1'}) is None, 'claim は止めない')
            check(deny('Bash', {'command': 'python3 board.py accept --root b --request R1'}), '受け取りは止める')
            check(deny('SendMessage', s='s2') is None, '別の session は止めない')
            try:
                answer(None, ['H1'], '自分で', 'confirmed', session='s1', path=led)
                check(False, '推定のあいだ手で確定は書けない')
            except ValueError:
                pass
            answer(None, ['H1'], 'H1 です', 'confirmed', session='s1', path=led, from_hook=True)
            check(deny('SendMessage') is None and not guess_marker('s1').exists(), '確かめた後は解け、 印の file も消える')
            st = state(load(led))
            check(st['H1']['status'] == 'answered' and st['H2']['status'] == 'open', '答えの状態')
            answer(None, ['H2'], 'H2 は後で', 'label', session='s1', path=led, from_hook=True, defer=True)
            check(state(load(led))['H2']['status'] == 'open', '先送りでは閉じない')
            withdraw(None, 'H2', '他で決まった', session='s1', path=led)
            check(state(load(led))['H2']['status'] == 'withdrawn', '取り下げ')
            # a guess whose candidates were all closed elsewhere does not stop forever
            answer(None, [], '2 OK', 'guess', session='s4', candidates=['H2'], path=led, from_hook=True)
            check(deny('SendMessage', s='s4') is None and not guess_marker('s4').exists(), '候補が全部閉じた推定では止めない')
            # an earlier decision: the same question already answered is not asked again
            rb = ask(None, [{'text': '問い一', 'ground': 'choice', 'keys': ['todo:x:1']}], session='s5', path=led)
            check(rb[0]['status'] == 'answered-before' and rb[0]['label'] == 'H1' and rb[0]['quote'] == 'H1 です',
                  f'同じ key に本人の答えがあれば問わずにその答えを返す {rb}')
            check('(問わない) 問い一 〔問 H1〕' in format_block(rb), '答え済みの印と本人の語を出す')
            rb2 = ask(None, [{'text': '別の問い', 'ground': 'choice', 'keys': ['todo:x:1']}], session='s5', path=led)
            check(rb2[0]['status'] == 'refused' and '別の問いなら key' in rb2[0]['message'] and 'H1 です' in rb2[0]['message'],
                  '同じ key の別の文の問いには前の答えを答えとして返さず、 前の答えを見せて断る')
            rr = ask(None, [{'text': '問い一 (前提が変わった)', 'ground': 'choice', 'keys': ['todo:x:1'], 'reask': '期日が変わった'}],
                     session='s5', path=led)
            check(rr[0]['status'] == 'made', '理由つきなら問い直せる')
            # one policy check per piece of work; refused from a worker of the request (native id in actor.task too)
            board = Path(td) / 'board'
            (board / 'events' / 'proj' / 'th').mkdir(parents=True)
            rid = '20260101T000000Z-claude-abc123'
            (board / 'events' / 'proj' / 'th' / f'R1--{rid}.json').write_text(json.dumps(
                {'kind': 'request', 'event_id': rid, 'request_id': rid, 'assignee': {'agent': 'claude', 'session_id': 'role-x-worker'},
                 'actor': {'agent': 'claude', 'session_id': 'role-x-y', 'task': 'deadbeef (opus)'}}), encoding='utf-8')
            (board / 'events' / 'proj' / 'th' / 'C1--20260101T000100Z-claude-def456.json').write_text(json.dumps(
                {'kind': 'claim', 'event_id': '20260101T000100Z-claude-def456', 'request_id': rid,
                 'actor': {'agent': 'claude', 'session_id': 'role-x-worker', 'task': 'feedf00d (opus)'}}), encoding='utf-8')
            pk = [f'request:{rid}']
            check(ask(board, [{'text': '方針でよいか', 'ground': 'policy'}], session='deadbeef-1', path=led)[0]['status'] == 'refused',
                  '方針の確認には依頼か窓の key が要る')
            check(ask(None, [{'text': '方針でよいか', 'ground': 'policy', 'keys': ['request:nowhere']}], session='deadbeef-1',
                      path=led)[0]['status'] == 'refused', '依頼の event を確かめられなければ方針の確認は立てない')
            rw = ask(None, [{'text': '方針の中の選択をどうするか', 'ground': 'choice'}], session='worker-9', path=led)
            check(rw[0]['status'] == 'made' and '--ground policy' in rw[0]['message'], '方針の語を別の理由で問うと注意を添える')
            rwk = ask(board, [{'text': '方針の中の選択', 'ground': 'policy', 'keys': pk}], session='feedf00d-2222', path=led)
            check(rwk[0]['status'] == 'refused' and 'worker' in rwk[0]['message'], f'その依頼の worker (claim した session) は方針の確認を立てない {rwk}')
            # a research dialogue window's request (worker-kind: dialogue): its worker talks with the owner = may put the policy check
            drid = '20260101T000200Z-claude-d1a10g'
            (board / 'events' / 'proj' / 'th2').mkdir(parents=True)
            (board / 'events' / 'proj' / 'th2' / f'R1--{drid}.json').write_text(json.dumps(
                {'kind': 'request', 'event_id': drid, 'request_id': drid, 'assignee': {'agent': 'claude', 'session_id': 'role-x-dialogue'},
                 'details': 'policy-stage: exempt\nworker-kind: dialogue', 'actor': {'agent': 'claude', 'session_id': 'role-x-y', 'task': 'deadbeef (opus)'}}),
                encoding='utf-8')
            (board / 'events' / 'proj' / 'th2' / 'C1--20260101T000300Z-claude-d1a20g.json').write_text(json.dumps(
                {'kind': 'claim', 'event_id': '20260101T000300Z-claude-d1a20g', 'request_id': drid,
                 'actor': {'agent': 'claude', 'session_id': 'role-x-dialogue', 'task': 'ab12cd34 (fable)'}}), encoding='utf-8')
            rdl = ask(board, [{'text': '対話係の窓の方針でよいか', 'ground': 'policy', 'keys': [f'request:{drid}']}], session='ab12cd34-5555', path=led)
            check(rdl[0]['status'] == 'made', f'研究の対話係の依頼の worker は方針の確認を立てられる {rdl}')
            check(_request_parties(board, rid)[2] is False and _request_parties(board, drid)[2] is True,
                  '対話係の印は依頼の details の行で読む (印の無い依頼の worker は今どおり断る = 上の試験)')
            rp = ask(board, [{'text': '方針でよいか', 'ground': 'policy', 'keys': pk}], session='deadbeef-1111', path=led)
            check(rp[0]['status'] == 'made', f'role id で出した依頼でも、 task の中の native id の session は立てられる {rp}')
            check(ask(board, [{'text': '方針でよいか', 'ground': 'policy', 'keys': pk}], session='deadbeef-1111', path=led)[0]['status'] == 'reused',
                  '同じ依頼の方針の確認は 1 回だけ (2 回目は同じ印)')
            check(ask(board, [{'text': '方針でよいか', 'ground': 'policy', 'keys': pk}], session='cafe1234-3333', path=led)[0]['status'] == 'reused',
                  '依頼元を引き継いだ session (作者でも worker でもない) も門を通る (同じ問いなので同じ印)')
            rs = ask(None, [{'text': '窓の作業の方針でよいか', 'ground': 'policy', 'keys': ['session:abcd0123-4444']}],
                     session='abcd0123-4444', path=led)
            check(rs[0]['status'] == 'made', f'掲示板の依頼の無い窓は自分の id の key で方針の確認を立てられる {rs}')
            check(ask(None, [{'text': '別の窓の方針', 'ground': 'policy', 'keys': ['session:0000ffff-5555']}], session='abcd0123-4444',
                      path=led)[0]['status'] == 'refused', '別の窓の id の key では立てない')
            # rewording keeps the label
            rr0 = ask(None, [{'text': '研究会に行くか', 'ground': 'choice', 'keys': ['ev:1']}], session='s11', path=led)
            rr1 = ask(None, [{'text': '研究会 (11/16、 配信あり) に行くか', 'ground': 'choice', 'keys': ['ev:1'], 'reword': '日付と配信を足した'}],
                      session='s11', path=led)
            check(rr1[0]['status'] == 'reworded' and rr1[0]['label'] == rr0[0]['label']
                  and state(load(led))[rr0[0]['label']]['text'].startswith('研究会 (11/16'), f'言い直しは同じ印のまま文を変える {rr1}')
            check('--reword' in ask(None, [{'text': '研究会に行くかどうか', 'ground': 'choice', 'keys': ['ev:1']}], session='s11',
                                    path=led)[0]['message'], '同じ key の別の文は、 言い直しの道を添えて断る')
            check('H1' in precompact_text(None, {'session_id': 's1'}, path=led), '圧縮の前の指示に印を出す')
            d = digest(None, 's1', path=led)
            check('✅ 問い一 (H1)' in d and 'H1 です' in d and '番号を振らずに' in d, f'開始・圧縮の後の出力 {d[:160]}')
            check(digest(None, 'nobody', path=led) == '', '問いの無い session には何も出さない')
            # hooks on a transcript
            tr = Path(td) / 't.jsonl'

            def write_tr(*turns):
                lines = []
                for u, a_ in turns:
                    lines.append({'type': 'user', 'message': {'role': 'user', 'content': u}})
                    lines.append({'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': a_}]}})
                tr.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in lines) + '\n', encoding='utf-8')
            r8 = ask(None, [{'text': '問い八', 'ground': 'choice'}, {'text': '問い九', 'ground': 'choice'}], session='s9', path=led)
            l8, l9 = r8[0]['label'], r8[1]['label']
            write_tr(('RCA を見せて', f'### 1. 報告\n\n問い八 〔問 {l8}〕\n\n問い九 〔問 {l9}〕'))
            w0, w1 = windows(str(tr))
            check(labels_in(w0) == [l8, l9] and w1 == '', '直前の窓の問いの印')
            check(hook_stop(None, {'session_id': 's9', 'transcript_path': str(tr)}, path=led) is None, '印つきの問いは差し戻さない')
            msg = hook_prompt(None, {'session_id': 's9', 'transcript_path': str(tr), 'prompt': '１はメールで伝えよう'}, path=led)
            check(msg and '🔒' in msg and '中身' in msg, f'見出しの番号と問いの段が並ぶ返事への「１は…」 は推定 {msg}')
            check(hook_pretool(None, {'session_id': 's9', 'tool_name': 'SendMessage', 'tool_input': {}}, path=led), '推定で止まる')
            write_tr(('RCA を見せて', f'### 1. 報告\n\n問い八 〔問 {l8}〕\n\n問い九 〔問 {l9}〕'),
                     ('１はメールで伝えよう', f'問い八 ({l8}) と読みました。よいですか'))
            check(hook_stop(None, {'session_id': 's9', 'transcript_path': str(tr)}, path=led) is None,
                  '候補を中身で名指し、 印を後ろに添えた確かめの文は差し戻さない')
            msg = hook_prompt(None, {'session_id': 's9', 'transcript_path': str(tr), 'prompt': 'はい'}, path=led)
            check(msg and '確かめた読み' in msg and l8 in msg, f'確かめの文が名指した印に「はい」 が結ぶ {msg}')
            check(hook_pretool(None, {'session_id': 's9', 'tool_name': 'SendMessage', 'tool_input': {}}, path=led) is None, '解ける')
            write_tr(('x', f'{l9} は残っています。\n\nこれで進めてよいですか'))
            stop = hook_stop(None, {'session_id': 's9', 'transcript_path': str(tr)}, path=led)
            check(stop and '印' in stop and '1 行目' in stop, f'結んだ印を 1 行目に書かない返事と、 印の無い問いの段を差し戻す {stop}')
            write_tr(('x', f'〔問 {l9}〕 問い九\n\nもう一つ、 こちらも決めてください'))
            stop = hook_stop(None, {'session_id': 's8', 'transcript_path': str(tr)}, path=led)
            check(stop and '印' in stop, '印のある問いと並んでも、 印の無い問いの段は差し戻す')
            check(BOX_WORDS_NOTE in stop, '問いの追記を求める差し戻しは、 開いた箱のボタンと違う答えの語にする 1 句を添える')
            check(hook_stop(None, {'session_id': 's8', 'transcript_path': str(tr)}, path=led) is None, '同じ返事は繰り返し差し戻さない')
            write_tr(('x', '下書きです。\n```\n担当者様\nこの形で進めてよいですか。\n```\n> 引用: よいですか\n'))
            check(hook_stop(None, {'session_id': 's6', 'transcript_path': str(tr)}, path=led) is None,
                  '下書き (code block) と引用の中の問いは本人への問いに数えない')
            # a question list headed for someone else (questions the owner will put to a collaborator) is not an ask of the
            # owner; the owner's own heading, and an ask after the list, are still sent back (names here are fictional)
            stop_s = lambda sid: hook_stop(None, {'session_id': sid, 'transcript_path': str(tr)}, path=led) or ''
            third = ('会議で話す骨組みです。\n\n### 乙山さんに聞くこと\n\n- 境界の扱いはこの形でよいですか\n\n'
                     '- 次の会議はいつがいいですか\n')
            saved_on = os.environ.pop('BOARD_ASKS_OWNER_NAMES', None)
            os.environ['BOARD_ASKS_OWNER_NAMES'] = '甲野'
            try:
                write_tr(('x', third))
                check(stop_s('tp1') == '', '本人の呼び名でない人に聞く一覧 (見出しとその下の箇条書きの段) は本人への問いに数えない')
                write_tr(('x', '### 甲野さんに決めてほしいこと\n\n- 境界の扱いはこの形でよいですか\n'))
                check('の印' in stop_s('tp2'), '本人の呼び名の見出しの下の問いは差し戻す')
                write_tr(('x', third + '\n上の順で聞いてよいですか\n'))
                check('の印' in stop_s('tp3'), '一覧の後の箇条書きでない段の本人への問いは差し戻す')
                write_tr(('x', '**本人に聞くこと**\n- 境界の扱いはこの形でよいですか\n'))
                check('の印' in stop_s('tp4'), '「本人に聞くこと」 の見出しの下の問いは差し戻す')
            finally:
                os.environ.pop('BOARD_ASKS_OWNER_NAMES', None)
            write_tr(('x', third))
            check('の印' in stop_s('tp5'), '本人の呼び名が無ければ、 人に聞く一覧も今どおり差し戻す (本人も名字とさんで呼ばれる)')
            write_tr(('x', '**共同研究者に聞くこと**\n- 境界の扱いはこの形でよいですか\n'))
            check(stop_s('tp6') == '', '役の語 (共同研究者・依頼元など) の宛先の一覧は、 本人の呼び名が無くても数えない')
            ob = Path(td) / 'owner-board'
            ob.mkdir()
            (ob / 'board.json').write_text(json.dumps({'board_format': 1, 'audience': 'owner', 'encryption': 'none',
                                                        'owner_names': ['甲野']}), encoding='utf-8')
            check(owner_names(ob) == ['甲野'] and owner_names(Path(td) / 'nowhere') == [] and owner_names(None) == [],
                  '本人の呼び名は掲示板の設定から読み、 読めなければ無し')
            if saved_on is not None:
                os.environ['BOARD_ASKS_OWNER_NAMES'] = saved_on
            check(hook_prompt(None, {'session_id': 's7', 'transcript_path': str(tr), 'prompt': '<system-reminder>x'}, path=led) is None,
                  '注入の文は答えに数えない')
            write_tr(('x', '規則は「送る前に よいですか と聞く」 です。 説明だけです。'))
            check(hook_stop(None, {'session_id': 's10', 'transcript_path': str(tr)}, path=led) is None,
                  '規則を説明する地の文の中の、 鉤括弧で引いた問いの語は数えない')
            # paragraphs that do not ask the owner here (forms measured in send-backs; the sentences are synthetic)
            for i, txt in enumerate((
                    '- **済んだこと**: 試験が通りました。 worker が決めてほしいと言った細かい 4 つは、 検収で決まりました。',
                    '承認がまだです。 本人にはその worker の窓から確認が出るので、 そこで答えてください。',
                    '今から印で答えを頼むのをやめます。 本人は普段の言葉で答えてください。',
                    '決めてほしいことは、 それぞれの窓を開いて答えてください。',
                    '**本人に決めてほしいもの**\n\n- 面接と重なる予定をどうするか 〔問 %s〕' % l8)):
                write_tr(('x', txt))
                check(hook_stop(None, {'session_id': f'fp{i}', 'transcript_path': str(tr)}, path=led) is None,
                      f'本人にこの窓で問うていない段は差し戻さない: {txt[:30]}')
            # real questions are still sent back
            for i, txt in enumerate(('どちらの案で進めるか、 決めてください。',
                                     'A と B のどちらで送るか、 この窓で答えてください。',
                                     '**本人に決めてほしいこと**\n\n- 研究会に行くか\n- 予定をずらすか',
                                     'これで進めてよいですか')):
                write_tr(('x', txt))
                check(bool(hook_stop(None, {'session_id': f'tp{i}', 'transcript_path': str(tr)}, path=led)),
                      f'本当の問いは今までどおり差し戻す: {txt[:30]}')

            # the window = the text since the previous Stop; the same paragraph is never sent back twice
            def write_raw(*rows):
                lines = []
                for kind, text_ in rows:
                    if kind == 'stop':
                        lines.append({'type': 'system', 'subtype': 'stop_hook_summary'})
                    elif kind == 'user':
                        lines.append({'type': 'user', 'message': {'role': 'user', 'content': text_}})
                    elif kind == 'meta':
                        lines.append({'type': 'user', 'isMeta': True, 'message': {'role': 'user', 'content': text_}})
                    else:
                        lines.append({'type': 'assistant', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': text_}]}})
                tr.write_text('\n'.join(json.dumps(x, ensure_ascii=False) for x in lines) + '\n', encoding='utf-8')
            old_ask = 'このあと、 A と B のどちらにするか決めてください。'
            write_raw(('user', '状況は？'), ('reply', old_ask), ('stop', ''),
                      ('user', '<task-notification>done</task-notification>'), ('reply', '背景の作業が終わりました。 問いはありません。'))
            check(turn_window(str(tr))[0] == '背景の作業が終わりました。 問いはありません。', '今の窓 = 前の Stop の後の返事')
            check(hook_stop(None, {'session_id': 'tw1', 'transcript_path': str(tr)}, path=led) is None,
                  '前の Stop で判定を通った段を、 後の turn (背景の知らせで始まる) で読み直さない')
            write_raw(('user', '状況は？'), ('reply', old_ask))
            first = hook_stop(None, {'session_id': 'tw2', 'transcript_path': str(tr)}, path=led)
            write_raw(('user', '状況は？'), ('reply', old_ask), ('user', 'Another Claude session sent a message: x'),
                      ('reply', '別の窓の知らせを読みました。'))
            again = hook_stop(None, {'session_id': 'tw2', 'transcript_path': str(tr)}, path=led)
            check(bool(first) and again is None, f'窓の印の無い会話記録でも、 一度差し戻した段は次の turn で差し戻さない {again}')
            write_raw(('user', 'x'), ('reply', '返事'), ('meta', 'Stop hook feedback: 🧭 別の hook の差し戻し'), ('stop', ''),
                      ('reply', '追記です。 これで送ってよいですか'))
            check(bool(hook_stop(None, {'session_id': 'tw3', 'transcript_path': str(tr), 'stop_hook_active': True}, path=led)),
                  '別の hook の差し戻しの後の追記は判定する')
            write_raw(('user', 'x'), ('reply', '返事'), ('meta', 'Stop hook feedback: board-asks: 本人に答えを求める段に…'), ('stop', ''),
                      ('reply', '追記です。 これで送ってよいですか'))
            check(hook_stop(None, {'session_id': 'tw4', 'transcript_path': str(tr), 'stop_hook_active': True}, path=led) is None,
                  '自分が差し戻した続きは判定しない')
            write_raw(('user', 'x'), ('reply', '返事です。 これで送ってよいですか'))
            check(hook_stop(None, {'session_id': 'tw5', 'transcript_path': str(tr), 'stop_hook_active': True}, path=led) is None,
                  '続きの形が分からない (Stop の記録が無い) ときは判定しない')
            # labels used as numbers for the owner (a session that showed two asks with content words)
            r12 = ask(None, [{'text': '研究会の出欠を出すか', 'ground': 'choice'}, {'text': '面接と重なる家庭の予定をどうするか', 'ground': 'choice'}],
                      session='s12', path=led)
            la, lb_ = r12[0]['label'], r12[1]['label']
            stop12 = lambda: hook_stop(None, {'session_id': 's12', 'transcript_path': str(tr)}, path=led) or ''
            write_tr(('x', f'研究会の出欠を出すか 〔問 {la}〕\n\nどれか 1 つなら「{la} 送って」 と返してください。'))
            u = stop12()
            check('印・番号で答えさせる' in u, f'本人に印を打たせる文を差し戻す {u}')
            # the line the unlabeled-ask nudge tells the session to add must not be refused by the label-usage check below
            # (measured: the nudge's suggested line carried 「番号で答えてもらっても…」 and the next check refused it)
            write_tr(('x', '研究会の出欠を出すか、 決めてください。 おすすめ: 出す'))
            nudge = hook_stop(None, {'session_id': 's13', 'transcript_path': str(tr)}, path=led) or ''
            sug = re.search(r'短い追記に「([^」]*)」 の 1 行', nudge)
            check(bool(sug), f'印の無い問いの段に、 足す 1 行を勧める {nudge[:80]}')
            write_tr(('x', (sug.group(1) if sug else '') + f'\n\n研究会の出欠を出すか 〔問 {la}〕 おすすめ: 出す'))
            check('番号で答えさせる' not in stop12(), '勧めどおりの追記は、 印を番号のように使う検査に当たらない')
            write_tr(('x', '違う所があれば、 番号で教えてください。'))
            check('番号で答えさせる' in stop12(), '「番号で教えて」 を差し戻す')
            write_tr(('x', '違う所があれば、 番号で答えていただけますか。'))
            check('番号で答えさせる' in stop12(), '「番号で答えていただけますか」 を差し戻す (報告の形「答えていた」 と分ける)')
            write_tr(('x', f'答えは「{la} 1 つ目」 か「{la} 2 つ目」 でどうぞ。'))
            check('番号で答えさせる' in stop12(), '序数の答え方を差し戻す')
            # approval asks re-listed without their file names and heads (measured: the owner's answers could not be recorded)
            ap_recs = [{'type': 'ask', 'label': f'H9{k}', 'ground': 'rule', 'session': 'sap', 'created_at': now_iso(),
                        'text': f'守りの道具 x-guard{k}.py の候補 (SHA-256 の頭 {h}) を当てるか'}
                       for k, h in ((1, '7b0162c3a1cc329c'), (2, '0123abcd4567ef89'), (3, 'deadbeef00112233'))]
            ap_recs.append({'type': 'ask', 'label': 'H94', 'ground': 'rule', 'session': 'sap', 'created_at': now_iso(),
                            'text': '規則の文書の言い直しを、 この窓で当ててよいか (候補なし)'})
            _append(led, ap_recs)
            stap = lambda sid: hook_stop(None, {'session_id': sid, 'transcript_path': str(tr)}, path=led) or ''  # noqa: E731
            write_tr(('x', '答え待ち: 守りの道具と規則の文書の直し 3 つ 〔問 H91〕〜〔問 H93〕 も待っています。'))
            g = stap('sap1')
            check('SHA-256 の頭' in g and '7b0162c3' in g and 'x-guard2.py' in g and 'list --block' in g,
                  f'承認の問いを名と頭なしで並べ直した返事を差し戻す (範囲の印も読む) {g[:120]}')
            check(stap('sap1') == '', '同じ返事を重ねて差し戻さない')
            write_tr(('x', 'H91〜H93 は答え待ちです。'))
            check('x-guard3.py' in stap('sap2'), '印の範囲 (H91〜H93) の真ん中の問いも見る')
            write_tr(('x', '守りの道具 x-guard1.py の候補 (SHA-256 の頭 7b0162c3a1cc) を当てるか 〔問 H91〕'))
            check(stap('sap3') == '', 'file の名と頭 8 字以上を書いた返事は差し戻さない')
            write_tr(('x', '規則の文書の言い直しを、 この窓で当ててよいか (候補なし) 〔問 H94〕'))
            check('SHA-256' not in stap('sap4'), '頭を持たない問い = この網の外')
            _append(led, [{'type': 'answer', 'labels': ['H92'], 'quote': '当てて', 'binding': 'label', 'session': 'sap',
                           'created_at': now_iso()}])
            write_tr(('x', '〔問 H92〕 は答えをもらいました。'))
            check('SHA-256' not in stap('sap5'), '答えの済んだ問いを名指しても差し戻さない')
            check(sorted(mentioned_labels('H91-93 と H5', ['H91', 'H92', 'H93', 'H5'])) == ['H5', 'H91', 'H92', 'H93'],
                  '印の範囲 (H91-93) を読む')
            check(approval_parts('CLAUDE.md §6 の 1 文 (頭 20261116) と scripts/a.py (頭 7b0162c3)') == (['CLAUDE.md', 'a.py'], ['7b0162c3']),
                  '数字だけの 8 字 (日付) は頭に数えない')
            import io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                os.environ['BOARD_ASKS_LEDGER'] = str(led)
                try:
                    main(['list', '--block', '--label', 'H91', '--label', 'H92'])
                finally:
                    os.environ.pop('BOARD_ASKS_LEDGER', None)
            lst = buf.getvalue()
            check('7b0162c3a1cc329c' in lst and '〔問 H91〕' in lst and 'H93' not in lst,
                  f'list --block --label = 問いの段を名と頭ごと出す {lst[:80]}')
            write_tr(('x', f'{la}・{lb_} は、 検収係が決めます。'))
            check('中身の無い印の並び' in stop12(), '中身の無い印の並びを差し戻す')
            write_tr(('x', f'- **{la}** 研究会の出欠を出すか\n'))
            check('行の頭に置いた印' in stop12(), '行の頭の印を差し戻す')
            for i, txt in enumerate((f'研究会の出欠 ({la}) と面接の予定 ({lb_}) は、 検収係が決めます。',
                                     f'{la}・{lb_} (研究会の出欠と面接の予定) は、 検収係が決めます。',
                                     '今から印で答えを頼むのをやめます。 印で答えてもらうのは、 もうしません。',
                                     '本人は「送って」 と返せば足ります。',
                                     f'本人は「{la} 1 つ目」 と返した。',
                                     '番号で答えが返ってくる件を調べる worker を起こしました。',
                                     '番号で答えを求めていた返事や、 本人が実際に番号で答えていた返事も含まれていました。',
                                     '本人の「いまだに行番号で答えを返してくる」 の件です。',
                                     f'返事が中身を書かずに印だけで呼んだ (「{la}・{lb_} は…」)。',
                                     # lb_ (not la): a key already sent back above would hide a send-back here
                                     f'本人に印で答えるよう頼んでいた (「「{lb_} 送って」 と返して」、 「答えるときは番号でどうぞ」)。')):
                write_tr(('x', txt))
                check(stop12() == '', f'中身つきの印・やめる宣言・印の無い答え方・過去の報告は差し戻さない: {txt[:30]}')
            # asking back is not answering; a pending guess settles in the ways its messages name (measured forms:
            # a question about one option, a request to hear one again, confirmations "よいです！" "合ってる")
            check(bind('２をもう一回聞かせて', o2, [], o2)['binding'] == 'none',
                  '聞き直しの頼みは答えに数えない (問いの段 1 つの後でも 2 つ目の問いを閉じない)')
            check(bind('３はどういう意味？', ['H1'], [], ['H1'], other_numbered_now=True)['binding'] == 'none',
                  '選択肢の中身の問い返しは推定にしない')
            check(bind('1 OK\n2 はどういう意味？', o2, [], o2)['labels'] == ['H1'], '問い返しの行だけを外し、 答えの行は読む')
            check(bind('H2 はどういう意味？', o2, [], o2) == {'binding': 'guess', 'labels': [], 'candidates': ['H2'], 'defer': False},
                  '問い返しの行の印は答えに結ばず、 その問いを候補にした推定にする')
            check(bind('H2 OK\nH1 はどういう意味？', o2, [], o2)['labels'] == ['H2'], '答えの行の印は読み、 問い返しの行の印は数えない')
            for w in ('２をもう一度聞かせてもらえますか', '２はどういう意味ですか', '２は？笑', '２は？）'):
                check(bind(w, o2, [], o2)['binding'] == 'none', f'問い返しの言い方の幅: {w}')
            for w in ('合ってる', '合ってます', 'よいです！', 'はい、合ってる', 'そうです', 'その通り', 'それです', '合ってる、ありがとう',
                      'その理解で合ってる', 'うん、それ', '問題ないです', 'なるほど\nはい', 'OK'):
                check(is_confirm(w), f'確かめの語: {w!r}')
            for w in ('大丈夫です', 'なるほど', 'それより先にメールを見て', '合ってる\n少し考えさせて', 'はい？'):
                check(not is_confirm(w), f'確かめの語でない: {w!r}')
            for w in ('そうですね\n少し考えさせて', 'そうだね', 'よい', 'いいね\nあとで'):
                check(bind(w, ['H1'], [], ['H1'])['binding'] == 'none', f'確かめの語は問いへの答えの肯定には数えない: {w!r}')
            gq = ask(None, [{'text': f'方式の選び方 (案 {i})', 'ground': 'choice'} for i in range(24)], session='g0', path=led)
            gl = [x['label'] for x in gq]
            gt = [x['text'] for x in gq]
            gdeny = lambda s: hook_pretool(None, {'session_id': s, 'tool_name': 'SendMessage', 'tool_input': {}}, path=led)
            gprompt = lambda s, words: hook_prompt(None, {'session_id': s, 'transcript_path': str(tr), 'prompt': words}, path=led)
            last_answer = lambda s: [x for x in load(led) if x.get('type') == 'answer' and x.get('session') == s][-1]
            write_tr(('x', f'### 1. 比べ\n\n{gt[0]} 〔問 {gl[0]}〕\n\n{gt[1]} 〔問 {gl[1]}〕'))
            check(gprompt('g1', '２をもう一回聞かせて') is None and gdeny('g1') is None, '聞き直しの頼みは推定にせず、 何も止めない')
            # a guess on a request to hear again (as before the fix): the confirming line reads it as not an answer
            answer(None, [], '２をもう一回聞かせて', 'guess', session='g1', candidates=[gl[1]], path=led, from_hook=True)
            write_tr(('x', f'### 1. 比べ\n\n{gt[0]} 〔問 {gl[0]}〕\n\n{gt[1]} 〔問 {gl[1]}〕'),
                     ('２をもう一回聞かせて', f'{gt[1]} ({gl[1]}) への答えではない (聞き直しの頼み) と読みました。よいですか'))
            m = gprompt('g1', '合ってる')
            check(m and '答えでない' in m and gdeny('g1') is None and last_answer('g1')['binding'] == 'dismissed'
                  and state(load(led))[gl[1]]['status'] == 'open',
                  f'聞き直しの頼みの推定は、 答えでないと読んだ確かめに「合ってる」 で捨てる (問いは開いたまま) {m}')
            # an ambiguous answer: confirmed, the guessed words are the answer and the confirmation is kept beside them
            write_tr(('x', f'### 1. 比べ\n\n{gt[0]} 〔問 {gl[0]}〕\n\n{gt[1]} 〔問 {gl[1]}〕'))
            check('🔒' in (gprompt('g2', '１はメールで') or ''), '見出しの番号と並ぶ問いの段への「１は…」 は推定')
            write_tr(('x', f'### 1. 比べ\n\n{gt[0]} 〔問 {gl[0]}〕\n\n{gt[1]} 〔問 {gl[1]}〕'),
                     ('１はメールで', f'{gt[0]} ({gl[0]}) への答えと読みました。よいですか'))
            m = gprompt('g2', 'よいです！')
            ga = _last_settled(state(load(led))[gl[0]])
            check(m and '確かめた読み' in m and gdeny('g2') is None and ga.get('quote') == '１はメールで'
                  and ga.get('confirm') == 'よいです！',
                  f'推定を「よいです！」 で確かめると、 答えは元の語のまま、 確かめの語は別の欄に残る {ga}')
            check('確かめ「よいです！」' in digest(None, 'g2', path=led), '開始・圧縮後の一覧に確かめの語も出す')
            # the owner says the words were not an answer
            answer(None, [], '上の', 'guess', session='g3', candidates=[gl[2], gl[3]], path=led, from_hook=True)
            write_tr(('x', f'{gt[2]} ({gl[2]}) への答えと読みました。よいですか'))
            check(gprompt('g3', 'いや、答えではない') and gdeny('g3') is None and last_answer('g3')['binding'] == 'dismissed',
                  '本人が「答えではない」 と言えば推定を捨てる')
            # an affirmation the confirming line does not tie to one candidate keeps the guess (and its words)
            answer(None, [], '前者で', 'guess', session='g4', candidates=[gl[2], gl[3]], path=led, from_hook=True)
            write_tr(('x', f'{gt[2]} 〔問 {gl[2]}〕\n\n{gt[3]} 〔問 {gl[3]}〕'),   # the blocks before: a bare はい is a new guess
                     ('前者で', f'{gt[2]} ({gl[2]}) と {gt[3]} ({gl[3]}) のどちらへの答えか、 まだ読めていません。'))
            m = gprompt('g4', 'はい')
            check(m and 'まだ解けていない' in m and gdeny('g4') and last_answer('g4')['quote'] == '前者で',
                  f'肯定だけでは前の推定を置き換えず、 まだ解けていないと伝える {m}')
            check('まだ解けていない' in (gprompt('g4', 'それより先にメールを見て') or '') and gdeny('g4'),
                  '確かめに答えていない発言の間も、 推定が残っていると伝える')
            write_tr(('x', f'{gt[2]} ({gl[2]}) への答えと読みました。よいですか\n\n{gt[3]} ({gl[3]}) は後で聞きます。'))
            gprompt('g4', 'はい')
            check(gdeny('g4') is None and last_answer('g4').get('labels') == [gl[2]],
                  '確かめの文が候補を 2 つ名指せば、 1 行目の名指しに結ぶ')
            answer(None, [], '上の', 'guess', session='g9', candidates=[gl[3], gl[7]], path=led, from_hook=True)
            write_tr(('x', f'{gt[3]} 〔問 {gl[3]}〕\n{gt[7]} 〔問 {gl[7]}〕\n\n{gt[7]} ({gl[7]}) で合っていますか'))   # no 「と読みました」
            gprompt('g9', 'はい')
            check(gdeny('g9') is None and last_answer('g9').get('labels') == [gl[7]],
                  '問いの段を貼り直した返事でも、 確かめの行の名指しに結ぶ (段の行は読みでない)')
            try:
                answer(None, [], 'x', 'dismissed', session='g5', candidates=[gl[3]], path=led)
                check(False, '推定を捨てる記録を手で書けない')
            except ValueError:
                pass
            # every way the stop's message names settles a guess (the message is built from the same words)
            answer(None, [], '上の', 'guess', session='g6', candidates=[gl[3]], path=led, from_hook=True)
            dm = gdeny('g6') or ''
            named_ways = set(re.findall(r'「([^「」〈]*)」', dm.split('は止めた。', 1)[-1]))
            check(named_ways == set(SETTLE_AFFIRM + SETTLE_DISMISS) and '中身か印' not in dm,
                  f'止めた理由の文が挙げる解き方は、 下で 1 つずつ試す語だけ {sorted(named_ways)}')
            for i, w in enumerate(SETTLE_AFFIRM):
                s, lb = f'g7{i}', gl[4 + i]
                answer(None, [], '上の', 'guess', session=s, candidates=[lb, gl[3]], path=led, from_hook=True)
                write_tr(('x', f'{gt[4 + i]} ({lb}) への答えと読みました。よいですか'))
                gprompt(s, w)
                check(gdeny(s) is None and last_answer(s).get('labels') == [lb], f'止めた理由の文が挙げる語で解ける: {w}')
            for i, w in enumerate(SETTLE_DISMISS):
                s = f'g8{i}'
                answer(None, [], '上の', 'guess', session=s, candidates=[gl[3]], path=led, from_hook=True)
                write_tr(('x', f'{gt[3]} ({gl[3]}) への答えと読みました。よいですか'))
                gprompt(s, w)
                check(gdeny(s) is None and last_answer(s)['binding'] == 'dismissed', f'止めた理由の文が挙げる語で推定を捨てる: {w}')
            # the forms a review found (synthetic sentences): a candidate's label with the owner's own answer
            answers_of = lambda s: [x for x in load(led) if x.get('type') == 'answer' and x.get('session') == s]
            answer(None, [], '上の', 'guess', session='g10', candidates=[gl[8], gl[9]], path=led, from_hook=True)
            write_tr(('x', f'{gt[8]} ({gl[8]}) への答えと読みました。よいですか'))
            gprompt('g10', f'{gl[8]} は延ばさない')
            a10 = answers_of('g10')
            check(gdeny('g10') is None and a10[-1]['binding'] == 'label' and a10[-1]['quote'] == f'{gl[8]} は延ばさない'
                  and a10[-2]['binding'] == 'dismissed', '推定の候補の印に本人の答えが続けば、 その語を答えにし、 推定は捨てる')
            answer(None, [], '上の', 'guess', session='g11', candidates=[gl[10], gl[11]], path=led, from_hook=True)
            m = gprompt('g11', f'{gl[10]} です')
            check(gdeny('g11') is None and last_answer('g11')['binding'] == 'confirmed' and last_answer('g11')['quote'] == '上の'
                  and '本人の答えの語 =「上の」' in (m or ''),
                  '候補の印だけの確かめは、 推定の語を答えにし、 その語を agent に伝える')
            answer(None, [], '上の', 'guess', session='g19', candidates=[gl[9], gl[12]], path=led, from_hook=True)
            gprompt('g19', f'{gl[9]} のこと')
            check(last_answer('g19')['binding'] == 'confirmed' and last_answer('g19')['quote'] == '上の',
                  '「〈印〉 のこと」 はどれかを言い直すだけの確かめ')
            # a question naming an ask's label: a guess on that ask, dropped when the agent reads it as not an answer
            write_tr(('x', f'{gt[22]} 〔問 {gl[22]}〕'))
            m = gprompt('g20', f'{gl[22]} ってどういう意味？')
            check('🔒' in (m or '') and gdeny('g20') and state(load(led))[gl[22]]['status'] == 'open',
                  '問いの印を名指す問い返しは、 その問いを閉じずに推定にする')
            write_tr(('x', f'{gt[22]} 〔問 {gl[22]}〕'),
                     (f'{gl[22]} ってどういう意味？', f'{gt[22]} ({gl[22]}) への答えではない (意味の問い) と読みました。よいですか'))
            gprompt('g20', 'はい')
            check(gdeny('g20') is None and last_answer('g20')['binding'] == 'dismissed' and state(load(led))[gl[22]]['status'] == 'open',
                  '問い返しの推定は、 答えでないと読んだ確かめへの「はい」 で捨てる')
            # "not an answer" with an answer to another ask in the same words; and in a question it is not a dismissal
            answer(None, [], '上の', 'guess', session='g12', candidates=[gl[12]], path=led, from_hook=True)
            write_tr(('x', f'{gt[13]} 〔問 {gl[13]}〕'))
            m = gprompt('g12', f'前のは答えじゃない。 {gl[13]} は延ばさない')
            a12 = answers_of('g12')
            check(a12[-1]['labels'] == [gl[13]] and a12[-2]['binding'] == 'dismissed' and '捨てた' in (m or ''),
                  '「答えではない」 と別の問いの答えが並べば、 推定を捨て、 答えも記録する')
            answer(None, [], '上の', 'guess', session='g13', candidates=[gl[14]], path=led, from_hook=True)
            m = gprompt('g13', 'まだ答えてない問いはどれ？')
            check('まだ解けていない' in (m or '') and gdeny('g13'), '「まだ答えてない問い」 では推定を捨てない')
            m = gprompt('g13', 'どれが答えじゃないの？')
            check('まだ解けていない' in (m or '') and gdeny('g13'), '問い返しの中の「答えじゃない」 では推定を捨てない')
            gprompt('g13', '質問しただけ')
            check(gdeny('g13') is None and last_answer('g13')['binding'] == 'dismissed', '「質問しただけ」 で推定を捨てる')
            # an answer to another ask drops the guess on the record and says so
            answer(None, [], '上の', 'guess', session='g14', candidates=[gl[15]], path=led, from_hook=True)
            write_tr(('x', f'{gt[16]} 〔問 {gl[16]}〕'))
            m = gprompt('g14', 'はい')
            a14 = answers_of('g14')
            check(a14[-1]['labels'] == [gl[16]] and a14[-2]['binding'] == 'dismissed' and '捨てた' in (m or ''),
                  '推定の間に別の問いに答えれば、 推定を捨てたと記録して伝える')
            # a new ambiguous answer replaces the guess and keeps the earlier words
            answer(None, [], '上の', 'guess', session='g15', candidates=[gl[17], gl[18]], path=led, from_hook=True)
            blocks = f'### 1. 比べ\n\n{gt[17]} 〔問 {gl[17]}〕\n\n{gt[18]} 〔問 {gl[18]}〕'
            write_tr(('x', blocks))
            gprompt('g15', '1 です')
            check(last_answer('g15')['binding'] == 'guess' and last_answer('g15').get('earlier') == ['上の'],
                  '推定の間の新しい推定は、 前の推定の語を残す')
            write_tr(('x', blocks), ('1 です', f'{gt[17]} ({gl[17]}) への答えと読みました。よいですか'))
            m = gprompt('g15', 'はい')
            a15 = last_answer('g15')
            check(a15['binding'] == 'confirmed' and a15['quote'] == '1 です' and a15.get('earlier') == ['上の']
                  and 'その前の本人の語「上の」' in digest(None, 'g15', path=led),
                  '確かめた答えに、 置き換えた推定の語も残り、 一覧に出る')
            # a bare affirmation with no reading line does not confirm a single candidate
            answer(None, [], '上の', 'guess', session='g16', candidates=[gl[19]], path=led, from_hook=True)
            write_tr(('x', '別の件です。 これで進めます。'))
            m = gprompt('g16', 'はい')
            check(gdeny('g16') and '確かめの行' in (m or ''), '確かめの行が無い返事への「はい」 は、 候補が 1 つでも結ばない')
            # the reading line is the one that says "…と読みました"; a status line naming another candidate is not it
            answer(None, [], '上の', 'guess', session='g17', candidates=[gl[20], gl[21]], path=led, from_hook=True)
            write_tr(('x', f'{gt[20]} ({gl[20]}) は後で聞きます。\n{gt[20]} ({gl[20]}) のメールを読みました。\n'
                           f'{gt[21]} ({gl[21]}) への答えと読みました。よいですか'))
            gprompt('g17', 'はい')
            check(gdeny('g17') is None and last_answer('g17').get('labels') == [gl[21]],
                  '候補を名指す状況の行が先にあっても、 「と読みました」 の行の名指しに結ぶ')
            answer(None, [], '上の', 'guess', session='g18', candidates=[gl[22], gl[23]], path=led, from_hook=True)
            write_tr(('x', f'{gt[22]} ({gl[22]}) への答えと読みました。\n{gt[23]} ({gl[23]}) への答えと読みました。'))
            m = gprompt('g18', 'はい')
            check(gdeny('g18') and 'まだ解けていない' in (m or ''), '読みの行が別々の候補を名指せば、 肯定では結ばない')
        # ---- what the question is about, and the prior record (2026-11-16) ----
        def io_run(fn, argv):
            import io
            o, e = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
                try:
                    code = fn(argv)
                except SystemExit as x:
                    code = x.code
            return (code, o.getvalue()), e.getvalue()

        with tempfile.TemporaryDirectory() as td:
            led = Path(td) / 'asks.jsonl'
            os.environ['BOARD_ASKS_PREFIX'] = 'P'
            good = '先月に貸し会場から届いた机の手配の案内 (1 台 800 円/日) の件'
            check(about_problem(good) == '', f'何の話か: 日付・額・斜線の入った本人の語の 1 文は通す ({about_problem(good)})')
            for bad, what in (('', '要る'), ('odakin-prefs/plans/x.md の件', 'path'), ('send_mail の件', '識別子'),
                              ('問い H12 の言い直し', '印'), ('版 c0ffee12 の件', 'commit'), ('board.json の欄の件', 'file'),
                              ('会場の件。 業者の件。', '1 文'), ('--ack-newer の件', 'flag')):
                check(what in about_problem(bad), f'何の話か: 「{bad}」 は {what} で断る ({about_problem(bad)})')
            check('問いの文と同じ' in about_problem('業者の机を断るか', '業者の机を断るか'), '何の話か: 問いの文と同じなら断る')
            r = real_ask(None, [{'text': '事実を一つ聞く', 'ground': 'fact'}], session='p1', path=led)
            check(r[0]['status'] == 'refused' and '何の話か' in r[0]['message'], '何の話かの無い問いは、 理由が何でも立てない')
            r = real_ask(None, [{'text': '机を誰に頼むか', 'ground': 'choice', 'about': good}], session='p1', path=led)
            check(r[0]['status'] == 'refused' and '前の記録' in r[0]['message'] and '--prior-term' in r[0]['message'],
                  '選ぶ問いに前の記録が無ければ立てず、 引く語と 1 行を求める')
            r = real_ask(None, [{'text': '机を誰に頼むか', 'ground': 'outbound', 'about': good, 'prior_terms': ['机'],
                                 'prior': '無し'}], session='p1', path=led)
            check(r[0]['status'] == 'refused' and '見た範囲' in r[0]['message'], '前の記録が「無し」 なら見た範囲を求める')
            r = real_ask(None, [{'text': '事実を一つ聞く', 'ground': 'fact', 'about': good}], session='p1', path=led)
            check(r[0]['status'] == 'made', '事実の問いは前の記録なしで立つ (選ぶ問いと送る問いだけに求める)')
            r = real_ask(None, [{'text': '会場の机を誰に頼むか', 'ground': 'choice', 'keys': ['todo:x:p1'], 'about': good,
                                 'effect': '会場と業者のどちらに払うかが決まる', 'prior_terms': ['机の手配', 'desk rental'],
                                 'prior': '2/3 本人「会場の机で」 (会議の台帳)、 2/4 1 台 900 円 (会場の TODO)', 'recommend': '業者'}],
                         session='p1', path=led)
            blk = format_block(r).splitlines()
            check(r[0]['status'] == 'made' and blk[0] == good and blk[1].startswith('　変えると:') and '〔問 P' in blk[2]
                  and blk[3].startswith('　前の記録:') and blk[4].startswith('　おすすめ:'),
                  f'問いの段 = 何の話か → 変えると → 問い → 前の記録 → おすすめ の順 {blk}')
            rec = [x for x in load(led) if x.get('type') == 'ask'][-1]
            check(rec.get('about') == good and rec.get('prior_terms') == ['机の手配', 'desk rental'] and rec.get('prior')
                  and rec.get('prior_hits') is None, '台帳に何の話か・引いた語・前の記録が残る (検索の名指しが無ければ当たりの数は空)')
            check('引いた語だけを残した' in (r[0].get('prior_note') or ''), '検索を名指さない (掲示板の無い) 問いでは、 問う側にその旨を 1 行')
            lb = r[0]['label']
            r2 = real_ask(None, [{'text': '会場の机を誰に頼むか', 'ground': 'choice', 'keys': ['todo:x:p1']}], session='p2', path=led)
            check(r2[0]['status'] == 'reused' and format_block(r2).splitlines()[0] == good, '出し直しの段にも何の話かが先に出る')
            r3 = real_ask(None, [{'text': '会場の机と椅子を誰に頼むか', 'ground': 'choice', 'keys': ['todo:x:p1'],
                                  'reword': '机と椅子に分けた'}], session='p2', path=led)
            check(r3[0]['status'] == 'reworded' and r3[0]['label'] == lb and r3[0].get('about') == good and r3[0].get('prior'),
                  '言い直しは前の何の話か・前の記録を引き継ぐ')
            check(state(load(led))[lb]['text'] == '会場の机と椅子を誰に頼むか' and state(load(led))[lb].get('about') == good,
                  '言い直しの後も台帳の問いに何の話かが残る')
            # an ask made before the fields existed: a reword shown to the owner again needs what it is about
            _append(led, [{'type': 'ask', 'label': 'P90', 'text': '古い問い', 'ground': 'fact', 'keys': ['todo:x:old'],
                           'session': 'p0', 'created_at': now_iso()}])
            r4 = real_ask(None, [{'text': '古い問いの言い直し', 'ground': 'fact', 'keys': ['todo:x:old'], 'reword': '語を変えた'}],
                          session='p2', path=led)
            check(r4[0]['status'] == 'refused' and '何の話か' in r4[0]['message'], '欄の無い古い問いの言い直しには何の話かを求める')
            # a board that names a search: the engine runs it with the words, counts the hits and says when the prior
            # record is "none" while hits carry amounts or decisions
            board = Path(td) / 'board'
            board.mkdir()
            # the hits come from a work tree with one git-crypt file (decrypted here) and one plain file
            src = Path(td) / 'src'
            src.mkdir()
            genv = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
            git_ok = subprocess.run(['git', 'init', '-q'], cwd=src, env=genv, capture_output=True).returncode == 0
            (src / '.gitattributes').write_text('vault.yaml filter=git-crypt diff=git-crypt\n')
            (src / 'inbox.yaml').write_text('x\n')
            (src / 'vault.yaml').write_text('x\n')
            (board / 'search.py').write_text(
                f'import sys\nprint("{src}/inbox.yaml-1-  summary: |")\n'
                f'print("{src}/inbox.yaml:2:    desk rental USD 12 per day " + " ".join(sys.argv[1:]))\n'
                f'print("{src}/vault.yaml:9:    携帯 000-0000-0000")\n')
            (board / 'board.json').write_text(json.dumps({'board_format': 1, 'audience': 'owner', 'encryption': 'none',
                                                          'ask_prior_search': {'command': ['search.py'], 'rule': 'r'}}))
            r5 = real_ask(str(board), [{'text': '机の便を送るか', 'ground': 'outbound', 'about': good, 'prior_terms': ['机'],
                                        'prior': '無し (見た範囲 = 受信の台帳)'}], session='p3', path=led)
            rec = [x for x in load(led) if x.get('type') == 'ask'][-1]
            check(r5[0]['status'] == 'made' and rec.get('prior_hits') == 2 and rec.get('prior_weighty') == 1,
                  f'検索の当たり (path:行: の行) を数え、 額・決定の語の行も数えて台帳に残す {rec.get("prior_hits")} {rec.get("prior_weighty")}')
            check('⚠️' in (r5[0].get('prior_note') or '') and any('机' in ln for ln in r5[0].get('prior_lines') or []),
                  '前の記録が「無し」 で額の当たりがあれば、 問う側に知らせ、 引いた語で回した当たりを見せる')
            if git_ok:
                shown = r5[0].get('prior_lines') or []
                check(not any('000-0000-0000' in ln for ln in shown)
                      and any(ln.endswith(PRIOR_MASKED) and 'vault.yaml:9:' in ln for ln in shown),
                      '前の記録の当たり: git-crypt の file の行は path:行: だけを残して本文を伏せる')
            check(mask_prior_lines(['nowhere/ledger.yaml:3:    値 123'], td) == [f'nowhere/ledger.yaml:3: {PRIOR_MASKED}'],
                  '前の記録の当たり: file が無く判定できない行も伏せる')
            check(mask_prior_lines(['形の違う行 値 123'], td) == [PRIOR_MASKED_SHAPE],
                  '前の記録の当たり: path:行: の形を読めない行は丸ごと伏せる')
            check('⚠️' not in format_block(r5), '検索の知らせは本人の段に出さない (問う側だけ)')
            (board / 'search.py').unlink()
            r6 = real_ask(str(board), [{'text': '別の便を送るか', 'ground': 'outbound', 'about': good, 'prior_terms': ['机'],
                                        'prior': '2/3 本人「会場の机で」'}], session='p3', path=led)
            check(r6[0]['status'] == 'made' and 'script が無い' in (r6[0].get('prior_note') or ''),
                  '検索の script が無くても問いは立ち (fail-open)、 問う側にその旨')
            # the premise of an earlier decision (actor-attribution 17): a warning to the asking side, never a refusal
            check('前提' in (r6[0].get('prior_note') or '') and '⚠️' not in format_block(r6),
                  '前の決定を並べて前提の 1 句が無ければ、 問う側に警告 (本人の段には出さない)')
            r7 = real_ask(str(board), [{'text': '三つ目の便を送るか', 'ground': 'outbound', 'about': good,
                                        'prior_terms': ['机'],
                                        'prior': '2/3 本人「会場の机で」 (前提 = 会場が机を貸す、 今も成り立つ)'}],
                          session='p3', path=led)
            check(r7[0]['status'] == 'made' and '前提) と今も' not in (r7[0].get('prior_note') or ''),
                  '前提の 1 句がある前の記録には警告しない')
            check(prior_premise_note('無し (見た範囲 = 台帳)') == '' and prior_premise_note('') == '',
                  '前の記録が無し・空なら前提の警告は出さない')
            # the CLI: --about is required, and the per-question flags come one per --text
            os.environ['BOARD_ASKS_LEDGER'] = str(led)
            out, err = io_run(main, ['ask', '--root', td, '--text', 'CLI の問い', '--ground', 'fact'])
            check(out[0] == 3 and '何の話か' in out[1], f'CLI: --about の無い問いは exit 3 で立てない {out}')
            out, err = io_run(main, ['ask', '--root', td, '--text', 'CLI の問い', '--ground', 'fact', '--about', good,
                                     '--while-waiting', '止まる = 名簿の整理 / 進める = なし'])
            check(out[0] == 0 and out[1].splitlines()[0] == good, f'CLI: --about があれば立ち、 段の 1 行目が何の話か {out}')
            out, err = io_run(main, ['ask', '--root', td, '--text', '一', '--text', '二', '--ground', 'fact', '--about', good])
            check(out[0] == 1 and '問い 1 つに 1 つ' in err, 'CLI: 問いが 2 つで --about が 1 つなら引数の誤り')
            os.environ.pop('BOARD_ASKS_LEDGER', None)
            # the direction check (a stub module: the engine only passes the two strings; the language part is elsewhere)
            dled = Path(td) / 'dir.jsonl'
            dmod = Path(td) / 'dir_stub.py'
            dmod.write_text('def leading_answer(t):\n    return t.split(" ")[0]\n'
                            'def flipped(q, answers):\n'
                            '    return [{"answer": a, "verb": a, "negated": a[:-1] + "ない"} for a in answers if a[:-1] + "ない" in q]\n'
                            'def notice(q, hits):\n    return "向きが逆: " + hits[0]["negated"]\n')
            bad = Path(td) / 'dir_bad.py'
            bad.write_text('def leading_answer(t):\n    raise RuntimeError("x")\n')
            neg_q, pos_q = '見出しに当てないようにしますか', '見出しにも本人の OK が要るようにしますか'
            r = ask(None, [{'text': neg_q, 'recommend': '当てる (理由)', 'ground': 'choice'}], session='s1', path=dled,
                    direction=str(dmod))
            check(r[0]['status'] == 'refused' and '向きが逆' in r[0]['message'] and '--negation-reason' in r[0]['message'],
                  f'向き: 問いの打ち消し × 推す答えの肯定形は立てず、 打ち消しで聞く理由の欄を言う {r}')
            r = ask(None, [{'text': neg_q, 'recommend': '当てる (理由)', 'ground': 'choice', 'negation_reason': '打ち消しが正しい'}],
                    session='s1', path=dled, direction=str(dmod))
            rec = [x for x in load(dled) if x.get('type') == 'ask'][-1]
            check(r[0]['status'] == 'made' and rec.get('negation_reason') == '打ち消しが正しい' and '理由' in r[0]['message'],
                  f'向き: 打ち消しで聞く理由を書けば立ち、 理由を問いに残す {r}')
            r = ask(None, [{'text': pos_q, 'recommend': 'そうする', 'ground': 'choice'}], session='s1', path=dled,
                    direction=str(dmod))
            check(r[0]['status'] == 'made' and 'negation_reason' not in [x for x in load(dled) if x.get('type') == 'ask'][-1],
                  '向き: 肯定で聞いた問いは立つ (理由は残さない)')
            r = ask(None, [{'text': neg_q + '?', 'recommend': '当てる', 'ground': 'choice'}], session='s1', path=dled,
                    direction=str(bad))
            check(r[0]['status'] == 'made' and '⚠️' in r[0]['message'], f'向き: 部品が答えないときは立てて添える {r}')
            r = ask(None, [{'text': neg_q + '??', 'recommend': '当てる', 'ground': 'choice'}], session='s1', path=dled,
                    direction='')
            check(r[0]['status'] == 'made', '向き: 部品を切れば見ない')
            r = ask(None, [{'text': '言い直す前の問い', 'recommend': '残す', 'ground': 'choice', 'keys': ['todo:d:1']}],
                    session='s1', path=dled, direction=str(dmod))
            lb = r[0]['label']
            r = ask(None, [{'text': neg_q + '!', 'recommend': '当てる', 'ground': 'choice', 'keys': ['todo:d:1'],
                            'reword': '向きを直す'}], session='s1', path=dled, direction=str(dmod))
            check(r[0]['status'] == 'refused' and r[0].get('label') == lb, f'向き: 言い直しも同じ門を通す {r}')
            r = ask(None, [{'text': pos_q + '!', 'recommend': 'そうする', 'ground': 'choice', 'keys': ['todo:d:1'],
                            'reword': '何が要るかの側から'}], session='s1', path=dled, direction=str(dmod))
            rw = (state(load(dled))[lb].get('rewords') or [{}])[-1]
            check(r[0]['status'] == 'reworded' and rw.get('from') == '言い直す前の問い' and rw.get('from_recommend') == '残す',
                  f'言い直しの記録に前の文と前の推す答えを残す {rw}')
            real = _direction_path(None)
            if real and real.exists():
                r = ask(None, [{'text': '校正の例外を見出しにだけ当てないようにしますか', 'recommend': '当てる (理由)',
                                'ground': 'choice'}], session='s1', path=dled)
                check(r[0]['status'] == 'refused', f'向き: 既定の部品 (隣の claude-config) でも止まる {r}')
            else:
                print('skip: 隣の claude-config に向きの部品が無い = 既定の部品の試験を回していない')
        _group_selftest(check)
        _approval_selftest(check)
        _count_selftest(check)
        _deadlock_selftest(check)
        _reword_selftest(check, ask)
        _limits_selftest(check, full_ask)
        _send_word_selftest(check, ask)
        _notice_selftest(check, ask)
        _desk_selftest(check)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print('selftest:', 'OK' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
