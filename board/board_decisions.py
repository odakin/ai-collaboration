"""Coalesce requests for one judgment on one submitted version."""
import hashlib
import json
import re

from board_workflow import reduce_workflow, same_session, timestamp
import board_review_routes as routes
import board_receipts as receipts


class JoinedDecision(ValueError):
    """The existing request owns the turn. No post or reach instruction is due."""

    def __init__(self, request_id):
        self.request_id = request_id
        super().__init__(f"joined {request_id}")


def require_answers(events, source, acceptance):
    """A receipt cannot close while a decision on this submitted version remains open."""
    parent = acceptance["request_id"]
    version = acceptance.get("reply_to")
    relevant = {e["request_id"] for e in events if e.get("decision", {}).get("parent") == parent
                and e["decision"]["submission"] == version}
    if not relevant and not any(e.get("receipt_profile") for e in source):
        return
    project = acceptance["project"]["key"]
    if any(issue.unscoped or any(pk == project and topic.startswith("decision-") for pk,topic in issue.keys)
           for issue in events.invalid):
        raise ValueError("cannot establish decision status: damaged judgment history")
    if not relevant:
        return
    grouped = {child: [] for child in relevant}
    for item in events:
        child = item.get("request_id")
        if child in grouped:
            grouped[child].append(item)
    for child, history in grouped.items():
        state = reduce_workflow(history, timestamp(acceptance["created_at"]))
        if state["errors"] or state["status"] != "accepted":
            raise ValueError("source receipt is waiting for decision " + child)


def thread_for(project, parent, submission, question):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", question):
        raise ValueError("decision question needs a stable lowercase identifier")
    key = json.dumps([project, parent, submission, question], separators=(",", ":")).encode()
    return "decision-" + hashlib.sha256(key).hexdigest()


def validate(event, events, same, cfg, now, check_source_review):
    decision = event.get("decision")
    if decision is None:
        return
    if cfg["audience"] != "owner":
        raise ValueError("decision requests require an owner board")
    project = event["project"]["key"]
    parent, submission, question = (decision[name] for name in ("parent", "submission", "question"))
    if event["thread_id"] != thread_for(project, parent, submission, question):
        raise ValueError("decision thread does not match the question and source version")

    source = [item for item in events if item.get("request_id") == parent]
    state = reduce_workflow(source, now)
    req = state["request"]
    if (not req or state["errors"] or req["project"]["key"] != project
            or req["source_policy"] != "ordinary"):
        raise ValueError("decision source must be a healthy ordinary request in this project")
    if any(issue.unscoped or (project, req["thread_id"]) in issue.keys for issue in events.invalid):
        raise ValueError("decision source history is damaged")
    catalog = routes.catalog(cfg, project)
    receipts.verify_role_holder(cfg, events, state, event, now)
    if not routes.sees(catalog, state["reviewer"], event["actor"]):
        raise ValueError("only the source request's current reviewer can request this judgment")
    if not {parent, submission}.issubset(event["references"]):
        raise ValueError("decision request must reference its source request and submission")
    prior = next((item for item in same if item["kind"] == "request"), None)
    if prior:
        # A changed destination or changed question under an existing key is an
        # explicit conflict. Never start a second thread to get around it.
        evidence = {item["event_id"] for item in source
                    if item["kind"] == "note" and item.get("reply_to") == submission}
        if (prior.get("decision") != decision or prior["summary"] != event["summary"]
                or prior["acceptance"] != event["acceptance"]
                or prior.get("details") != event.get("details")
                or (set(prior["references"]) ^ set(event["references"])) - evidence
                or not routes.sees(catalog, prior["assignee"], event["assignee"])
                or not routes.sees(catalog, prior["initial_reviewer"], event["initial_reviewer"])):
            raise ValueError("existing decision has different terms or destination")
        raise JoinedDecision(prior["event_id"])
    receipts.require_new_requests(cfg)
    if (state["status"] != "submitted" or state["submission"]["event_id"] != submission):
        raise ValueError("decision source version is not awaiting review")
    receipts.check_decision_target(cfg, events, state, event, now)
    if cfg.get("review_routes"):
        receiver = event["initial_reviewer"]
        routes.review_role(cfg, project, receiver["session_id"], receiver["agent"], explicit=True)
        check_source_review(cfg, events, source, event, now)
    if same_session(event["assignee"], event["initial_reviewer"]):
        raise ValueError("judgment author and reviewer must differ")
