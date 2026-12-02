"""Reconcile the child-side board gate with independently verified handoff receipts.

No app calls, Git operations or board posts. A missing companion or incomplete history
leaves the original stricter readiness check in effect.
"""
import importlib.util
from pathlib import Path
import re

from board_workflow import reduce_workflow


def companion():
    path = Path(__file__).resolve().parents[2] / 'claude-config/scripts/lib/close_settlement.py'
    spec = importlib.util.spec_from_file_location('board_close_settlement', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scope(workflow):
    request = workflow.get('request') or {}
    return ((request.get('project') or {}).get('key'), request.get('thread_id'), request.get('event_id'))


def signer(event):
    actor = (event or {}).get('actor') or {}
    return actor.get('agent'), actor.get('session_id'), actor.get('instance')


def label_agrees(event, native, pattern):
    label = str(((event or {}).get('actor') or {}).get('task') or '')
    ids = set(pattern.findall(label))
    short = re.match(r'^([0-9a-f]{8})(?![0-9a-z-])', label)
    return bool(native and (not ids or ids == {native}) and (not short or native.startswith(short[1])))


def native_claim(claim, pattern):
    """Only a native Codex address, or a role claim explicitly bound to a full native ID."""
    agent, address, host = signer(claim)
    if agent != 'codex' or not host or not host.startswith('codex@') or not host[6:]:
        return None
    label = (claim['actor'].get('task') or '').split()
    if pattern.fullmatch(address or ''):
        return address if label_agrees(claim, address, pattern) else None
    if address and address.startswith(('role-', 'resident-')) and label and pattern.fullmatch(label[0]):
        return label[0] if label_agrees(claim, label[0], pattern) else None
    return None


def accepted_successor(events, state, native, by_request, now, pattern):
    """An old worker may wrap after its own release and independent acceptance of the named successor."""
    if state['status'] != 'abandoned' or state.get('claim'):
        return None
    req = state['request']
    workflow = [event for event in events if event['kind'] != 'note']
    if len(workflow) < 2:
        return None
    release, terminal = workflow[-2:]
    if release['kind'] != 'release' or terminal['kind'] != 'abandoned' or len(release.get('references', [])) != 1:
        return None
    target = release['references'][0]
    successor = by_request.get((req['project']['key'], target))
    if not successor or successor['status'] != 'accepted' or target == req['event_id']:
        return None
    prior = reduce_workflow(events[:events.index(release)], now)
    old = prior.get('claim') or {}
    old_offer = prior.get('submission') or {}
    dest, claim, offer, receipt = (successor.get(k) or {} for k in ('request','claim','submission','review'))
    new_native = native_claim(claim, pattern)
    reviewer = state.get('reviewer') or {}
    worker = prior.get('assigned_to') or {}
    successor_worker = successor.get('assigned_to') or {}
    if (prior['errors'] or prior.get('blocker') or not pattern.fullmatch(signer(req)[1] or '')
            or not new_native or new_native == native or native_claim(old, pattern) != native
            or (worker.get('agent'), worker.get('session_id')) != signer(old)[:2]
            or (successor_worker.get('agent'), successor_worker.get('session_id')) != signer(claim)[:2]
            or successor.get('reviewer') != reviewer
            or (reviewer.get('agent'), reviewer.get('session_id')) != signer(receipt)[:2]
            or (reviewer.get('agent') == 'codex' and (not pattern.fullmatch(reviewer.get('session_id') or '')
                                                       or reviewer['session_id'] in (native, new_native)))
            or not all(label_agrees(e, native, pattern) for e in (release, old_offer))
            or not label_agrees(offer, new_native, pattern)
            or not all(label_agrees(e, signer(req)[1], pattern) for e in (req, dest))
            or signer(release) != signer(old) or release.get('reply_to') != old.get('event_id')
            or old_offer.get('reply_to') != old.get('event_id') or signer(old_offer) != signer(old)
            or not offer or offer.get('reply_to') != claim.get('event_id') or signer(offer) != signer(claim)
            or not receipt or receipt.get('kind') != 'accept' or receipt.get('reply_to') != offer.get('event_id')
            or signer(req) != signer(dest) or signer(terminal) != signer(receipt)
            or signer(terminal)[:2] in {signer(old)[:2], signer(claim)[:2], signer(req)[:2]}
            or signer(old)[2] != signer(claim)[2] or req['event_id'] not in dest.get('references', [])):
        return None
    ids = set(terminal.get('references', [])) | set(re.split(r'[^A-Za-z0-9_-]+', terminal.get('summary', '')))
    if (not {target, receipt['event_id']} <= ids
            or not old_offer['created_at'] <= dest['created_at'] <= release['created_at'] < receipt['created_at'] <= terminal['created_at']):
        return None
    return {'old_claim': old, 'receipt': receipt['event_id']}


def verified_handoffs(threads, now, native, *, audience, damaged, invalid_keys=(), corrections_for=None):
    if audience != 'owner' or damaged:
        return {}
    try:
        evidence = companion()
    except (ImportError, OSError, AttributeError):
        return {}
    if getattr(evidence, 'HANDOFF_RECEIPT_VERSION', None) != 2:
        return {}
    if not all(callable(getattr(evidence, name, None)) for name in
               ('receipt_for_worker', 'historical_review', 'reassigned_work', 'actor')):
        return {}
    if not evidence.NATIVE.fullmatch(native or ''):
        return {}

    states, cases = {}, {}
    seen = set()
    for (project, topic), entry in threads.items():
        events = entry['events']
        state = reduce_workflow(events, now)
        request = state.get('request')
        if not request:
            continue
        k = scope(state)
        if k[:2] != (project, topic) or k[2] in seen:
            return {}
        seen.add(k[2])
        if (project, topic) in invalid_keys or state['errors'] or request.get('source_policy') != 'ordinary':
            continue
        states[k] = (events, state)
        if state['status'] == 'accepted':
            recipient = (request.get('assignee') or {}).get('session_id') or ''
            record = evidence.receipt_for_worker(events, recipient, reduce_workflow, now)
            if record:
                cases.setdefault(project, []).append(record)

    released = {}
    by_request = {(project, rid): state for (project, _, rid), (_, state) in states.items()}
    by_project_id = {(project, rid): entry for (project, _, rid), entry in states.items()}
    for key, (events, state) in states.items():
        records = cases.get(key[0], ())
        if state['status'] == 'requested' and hasattr(evidence, 'corrected_unclaimed_request'):
            duplicate = evidence.corrected_unclaimed_request(
                events, state, native, lambda rid: by_project_id.get((key[0], rid)), corrections_for or 'codex')
            if duplicate:
                released[key] = dict(duplicate, old_claim=None, corrected_unclaimed=True)
                continue
        if corrections_for:
            continue
        if state['status'] == 'abandoned':
            proof = accepted_successor(events, state, native, by_request, now, evidence.NATIVE)
            if proof:
                released[key] = proof
                continue
        if state['status'] == 'submitted':
            mine = [r for r in records if evidence.actor(r[1]) == native]
            confirmations = {r[2]['event_id']:r for r in records}
            proof = evidence.historical_review(events, native, mine, confirmations, reduce_workflow, now)
            if proof:
                released[key] = {'receipt': proof['receipt'], 'old_claim': None}
        if key not in released:
            result = evidence.reassigned_work(events, native, records, reduce_workflow, now)
            if not result:
                continue
            proof, _ = result
            cut = next(i for i,e in enumerate(events) if e['event_id'] == proof['handover'])
            claim = reduce_workflow(events[:cut], now)['claim']
            if claim:
                released[key] = {'receipt': proof['receipt'], 'old_claim': claim}
    if not corrections_for and hasattr(evidence,'retired_role_scopes'):
        options = {}
        if getattr(evidence,'RETIREMENT_BOARD_READBACK',False):
            options['board_events'] = [e for entry in threads.values() for e in entry['events']]
        for key, retirement in evidence.retired_role_scopes(states,native,**options).items():
            released.setdefault(key, retirement)
    return released
