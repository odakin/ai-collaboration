"""Read the posting host's unsent board work before closing a native Codex window."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


EVENT_FILE = re.compile(r'\d{8}T\d{6}Z-[a-zA-Z0-9-]+\.json')
NATIVE = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
REPLACED = 'local-outbox-submit-reconciled/v1'


def confirmed_replacement(saved, raw, history, native, reduce_workflow):
    """A sender can account for a failed submit only after its replacement has an independent receipt."""
    if saved.get('kind') != 'submit' or saved.get('source_policy') != 'ordinary' or not reduce_workflow:
        return False
    state = reduce_workflow(history, datetime.now(timezone.utc))
    if state['errors'] or state['status'] != 'accepted':
        return False
    worker, final, acceptance = (state[k] or {} for k in ('claim', 'submission', 'review'))
    def signer(e):
        a = e.get('actor') or {}
        return (a.get('agent'), a.get('session_id'), a.get('instance'))
    original = signer(saved)
    names = (worker.get('actor', {}).get('task') or '').split()
    if (original[0] != 'codex' or original != signer(worker) or original != signer(final)
            or (original[1] != native and names[:1] != [native])
            or saved.get('reply_to') != worker.get('event_id') or final.get('reply_to') != worker.get('event_id')
            or acceptance.get('reply_to') != final.get('event_id')
            or signer(acceptance)[:2] in {original[:2], ('codex', native)}
            or not saved.get('deliverables') or not set(saved['deliverables']) <= set(final.get('deliverables') or [])):
        return False
    notes = [e for e in history if e['kind'] == 'note' and (e.get('references') or [])[:2] == [REPLACED, saved['event_id']]]
    if len(notes) != 1:
        return False
    note = notes[0]
    refs = note['references']
    if (len(refs) != 6 or refs[2] != hashlib.sha256(raw).hexdigest()
            or refs[4:] != [final['event_id'], acceptance['event_id']] or note.get('reply_to') != acceptance['event_id']
            or signer(note) != ('codex', native, original[2]) or note.get('source_policy') != 'ordinary'
            or note['created_at'] <= acceptance['created_at']
            or any(e.get('reply_to') == note['event_id'] or note['event_id'] in (e.get('supersedes') or [])
                   for e in history)):
        return False
    first = next((e for e in history if e['event_id'] == refs[3]), None)
    return bool(first and first['kind'] == 'submit' and signer(first) == original
                and first.get('reply_to') == worker['event_id']
                and saved['created_at'] < first['created_at'] <= final['created_at']
                and set(saved['deliverables']) <= set(first.get('deliverables') or [])
                and (first is final or first['event_id'] == final['event_id'] or any(
                     e['kind'] == 'revise' and e.get('reply_to') == first['event_id']
                     and first['created_at'] <= e['created_at'] <= final['created_at'] for e in history)))


# A post whose input was fixed and posted again leaves the first attempt in the outbox under its own id (CONTRACT.md:
# "the attempts that did not land stay in the outbox as duplicates of the one that does"). That copy is not unsent work
# when the same poster later published the same event apart from these fields (measured: a window that had reposted a
# note with a corrected reference was kept open by the copy of its first attempt).
REPOSTED_FIELDS = {'event_id', 'created_at', 'references', 'lease_until'}


def _content(event):
    return json.dumps({k: v for k, v in event.items() if k not in REPOSTED_FIELDS and not k.startswith('_')},
                      sort_keys=True, ensure_ascii=False)


def posted_again(saved, later):
    """Whether `saved` (an outbox copy that is not on the board) was published again: `later` maps an event's content
    without REPOSTED_FIELDS to the creation times of the published events with it. A submit has its own, stricter
    reconciliation (confirmed_replacement)."""
    return saved.get('kind') != 'submit' and any(t >= saved.get('created_at', '') for t in later.get(_content(saved), ()))


def directory(root, *, allow_plain=False):
    """Use the same outbox for retries, the child gate and the parent gate."""
    root = Path(root)
    result = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-prefix'],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        if (allow_plain or (root / '.local').is_dir()) and not (root / '.git').exists() and 'not a git repository' in result.stderr:
            return root / '.local/outbox'  # Plain local board; it has no Git common directory.
        raise OSError('cannot determine the local board repository')
    sub = result.stdout.strip().rstrip('/')
    if not sub and (root / '.local').is_dir():
        return root / '.local/outbox'
    common = subprocess.check_output(['git', '-C', str(root), 'rev-parse', '--path-format=absolute',
                                      '--git-common-dir'], text=True).strip()
    return Path(common) / 'board-outbox' / (sub.replace('/', '_') or 'root')


def pending_for_window(root, published, native, reduce_workflow=None):
    """Return IDs only. An outbox receipt does not establish that the corresponding work reached the board."""
    if not NATIVE.fullmatch(native or ''):
        raise ValueError('a full native session ID is required')
    by_id = {}
    roles = {}
    for event in published:
        by_id[event['event_id']] = event
        actor = event.get('actor') or {}
        role = actor.get('session_id') or ''
        label = (actor.get('task') or '').split()
        if (event.get('kind') == 'claim' and actor.get('agent') == 'codex'
                and role.startswith(('role-', 'resident-')) and label and label[0] in (native, native[:8])):
            key = (role, actor.get('instance'))
            when = event['created_at']
            roles[key] = min(when, roles.get(key, when))

    def relevant(event):
        actor = event.get('actor') or {}
        if any(isinstance(event.get(k), dict) and event[k].get('agent') == 'codex'
               and event[k].get('session_id') == native for k in ('assignee', 'target', 'initial_reviewer')):
            return True
        if actor.get('agent') != 'codex':
            return False
        sid = actor.get('session_id') or ''
        if sid == native:
            return True
        if not sid.startswith(('role-', 'resident-')):
            return False
        words = (actor.get('task') or '').split()
        if words and NATIVE.fullmatch(words[0]):
            return words[0] == native
        if words and re.fullmatch(r'[0-9a-f]{8}', words[0]):
            return words[0] == native[:8]
        claim = by_id.get(event.get('reply_to')) or {}
        holder = claim.get('actor') or {}
        if (event.get('kind') in ('submit', 'release', 'blocker') and claim.get('kind') == 'claim'
                and (claim.get('project'), claim.get('thread_id'), claim.get('request_id'))
                == (event.get('project'), event.get('thread_id'), event.get('request_id'))
                and all(holder.get(k) == actor.get(k) for k in ('agent', 'session_id', 'instance'))):
            bound = (holder.get('task') or '').split()
            if bound and NATIVE.fullmatch(bound[0]):
                return bound[0] == native
        start = roles.get((sid, actor.get('instance')))
        # A shared legacy role with no surviving native binding is ambiguous during this window's tenure.
        # Preserve such an unsent event for custody review. Earlier postings are not attributed to it.
        return bool(start and event.get('created_at', '') >= start)

    later = {}
    for event in by_id.values():
        later.setdefault(_content(event), []).append(event.get('created_at', ''))
    folder = directory(root, allow_plain=True)
    if folder.is_symlink():
        raise OSError('cannot verify a symlinked board outbox')
    try:
        entries = os.scandir(folder)
    except FileNotFoundError:
        return []
    pending = []
    with entries:
        for entry in entries:
            if not EVENT_FILE.fullmatch(entry.name):
                continue  # Launch data and retry sidecars are not pending posts.
            event_id = entry.name[:-5]
            if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                raise OSError('cannot verify a saved board event')
            raw = Path(entry.path).read_bytes()
            saved = json.loads(raw)
            if not isinstance(saved, dict) or saved.get('event_id') != event_id or not isinstance(saved.get('actor'), dict):
                raise ValueError('cannot identify the author of a saved board event')
            if relevant(saved):
                seen = by_id.get(event_id, {})
                if saved == {k: v for k, v in seen.items() if not k.startswith('_')}:
                    continue
                if not seen and not (folder / f'{event_id}.queued').exists() and posted_again(saved, later):
                    continue    # its deliverer will not post it later (no queue mark); the board has it already
                if not seen and saved.get('kind') == 'submit':
                    history = [e for e in by_id.values() if e.get('request_id') == saved.get('request_id')
                               and e.get('thread_id') == saved.get('thread_id')
                               and (e.get('project') or {}).get('key') == (saved.get('project') or {}).get('key')]
                    if confirmed_replacement(saved, raw, history, native, reduce_workflow):
                        continue
                pending.append(event_id)
    return sorted(pending)
