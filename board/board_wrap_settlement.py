"""Reconcile the child-side board gate with independently verified handoff receipts.

No app calls, Git operations or board posts. A missing companion or incomplete history
leaves the original stricter readiness check in effect.
"""
import importlib.util
from pathlib import Path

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


def verified_handoffs(threads, now, native, *, audience, damaged, invalid_keys=()):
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
    for key, (events, state) in states.items():
        records = cases.get(key[0], ())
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
    return released
