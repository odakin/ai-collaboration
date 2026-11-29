"""Registered destinations for an opt-in ordinary receipt on an owner board."""
import re

import board_review_routes as routes
from board_workflow import is_role, reduce_workflow, same_session


def native_address(addr):
    return (isinstance(addr, dict) and set(addr) == {"agent", "session_id"}
            and addr["agent"] in ("claude", "codex", "other")
            and isinstance(addr["session_id"], str) and bool(routes.UUID.fullmatch(addr["session_id"])))


def validate_profiles(profiles):
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("receipt_profiles requires project mappings")
    for project, profiles_for_project in profiles.items():
        if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,63}", project)
                or not isinstance(profiles_for_project, dict) or not profiles_for_project):
            raise ValueError("invalid receipt profile project")
        for name, profile in profiles_for_project.items():
            if (not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name) or not isinstance(profile, dict)
                    or set(profile) - {"operations", "judgment", "directions"}
                    or not all(native_address(profile.get(k)) for k in ("operations", "judgment"))
                    or same_session(profile["operations"], profile["judgment"])):
                raise ValueError("receipt profile requires two distinct native windows")
            directions = profile.get("directions", [])
            if not isinstance(directions, list):
                raise ValueError("receipt directions must be a list")
            seen = set()
            for item in directions:
                if (not isinstance(item, dict) or set(item) != {"parent", "submission", "question",
                        "purpose", "target", "assignment", "scope_digest"} or not native_address(item["target"])
                        or item["purpose"] not in ("owner", "explicit")
                        or not isinstance(item["scope_digest"],str)
                        or not re.fullmatch(r"[0-9a-f]{64}",item["scope_digest"])
                        or not all(isinstance(item[k],str) and re.fullmatch(
                            r"[0-9]{8}T[0-9]{6}Z-[a-z0-9][a-z0-9-]{5,63}",item[k])
                            for k in ("parent","submission","assignment"))
                        or not isinstance(item["question"],str)
                        or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}",item["question"])):
                    raise ValueError("invalid case-specific receipt direction")
                key = (item["parent"], item["submission"], item["question"])
                if key in seen:
                    raise ValueError("ambiguous receipt direction")
                seen.add(key)


def require_new_requests(cfg):
    if cfg.get("decision_requests") is not True:
        raise ValueError("decision requests are not enabled on this board")


def profile_for(cfg, project, name):
    """Resolve retained registration for both new and already published work."""
    profile = cfg.get("receipt_profiles", {}).get(project, {}).get(name)
    if cfg["audience"] != "owner" or not profile:
        raise ValueError("receipt profile unavailable; resolve at the operations desk")
    return profile


def resolve(addr, cfg, project, events, instance, now):
    """Generic role spelling or a short ID does not establish a physical window."""
    if native_address(addr):
        return addr
    roles = routes.catalog(cfg, project)
    role = roles.get(addr["session_id"])
    host = instance.partition("@")[2]
    if not role or role != ("desk", addr["agent"]) or not host:
        raise ValueError("receipt route has no verified native window")
    window, _ = routes.standing_window(events, roles, addr["agent"], addr["agent"]+"@"+host,
                                       now, pins=cfg.get("review_claim_receipts"))
    return {"agent":addr["agent"], "session_id":window}


def verify_role_holder(cfg, events, state, actor_event, now):
    role = state["reviewer"]
    if not is_role(role["session_id"]):
        return
    req = state["request"]
    native = resolve(role, cfg, req["project"]["key"], events, req["actor"].get("instance", ""), now)
    if native != {"agent":actor_event["actor"]["agent"], "session_id":routes.actor_window(actor_event)}:
        raise ValueError("current product window differs from the registered source desk")


def select_reviewer(profile, args, events, cfg, instance, now):
    expected = profile["operations"]
    if not args.reviewer or args.reviewer == expected["session_id"]:
        return dict(expected)
    roles = routes.catalog(cfg, args.project)
    product = roles.get(args.reviewer, (None, args.agent))[1]
    explicit = {"agent":product, "session_id":args.reviewer}
    if resolve(explicit,cfg,args.project,events,instance,now) != expected:
        raise ValueError("explicit reviewer differs from the registered operations window")
    return dict(expected)


def check_participants(cfg, events, state, profile, actor, worker, reviewer, now):
    project = state["project"]["key"]
    host = state["actor"].get("instance", "")
    resolve_here = lambda addr: resolve(addr,cfg,project,events,host,now)
    if resolve_here(reviewer) != profile["operations"]:
        raise ValueError("routine receipt must go to the registered operations reviewer")
    if resolve_here(worker) in (profile["operations"], profile["judgment"]):
        raise ValueError("routine worker cannot be the reviewer or the judgment window")
    if actor is not None and resolve_here(worker) == actor:
        raise ValueError("routine requester and worker must differ")


def validate_post(cfg, events, same, event, now):
    project = event["project"]["key"]
    if event["kind"] == "request":
        if "receipt_profile" not in event:
            # Only projects explicitly enrolled in this pilot require a declared route.
            if (project in cfg.get("receipt_profiles", {}) and event["source_policy"] == "ordinary"
                    and "decision" not in event and event["actor"]["agent"] != "human"):
                raise ValueError("select a routine receipt profile or refer a submitted decision")
            return
        require_new_requests(cfg)
        profile = profile_for(cfg, project, event["receipt_profile"])
        actor = {"agent":event["actor"]["agent"], "session_id":event["actor"]["session_id"]}
        actor = resolve(actor,cfg,project,events,event["actor"].get("instance",""),now)
        check_participants(cfg, events, event, profile, actor, event["assignee"], event["initial_reviewer"], now)
    elif event["kind"] in ("claim", "handover", "submit", "accept"):
        req = next((item for item in same if item["kind"] == "request"), None)
        if not req or ("decision" not in req and event["kind"] != "handover"):
            return
        state = reduce_workflow(same, now)
        if "decision" in req:
            key = req["decision"]
            history = [item for item in events if item.get("request_id") == key["parent"]]
            source = reduce_workflow(history, now)
            if (source["errors"] or source["status"] != "submitted"
                    or source["submission"]["event_id"] != key["submission"]):
                raise ValueError("decision refers to a superseded parent submission")
            project_thread = (project, source["request"]["thread_id"])
            if any(issue.unscoped or project_thread in issue.keys for issue in events.invalid):
                raise ValueError("decision source history is damaged")
            destination = dict(req, assignee=state["assigned_to"], initial_reviewer=state["reviewer"])
            if event["kind"] == "handover":
                field = "assignee" if event["handover_role"] == "assignee" else "initial_reviewer"
                destination[field] = event["target"]
            check_decision_target(cfg, events, source, destination, now)
            return
        name = event.get("receipt_profile") or state.get("receipt_profile")
        if not name:
            return
        if event.get("receipt_profile") and event["actor"]["agent"] != "human":
            verify_role_holder(cfg, events, state, event, now)
        if not state.get("receipt_profile"):
            require_new_requests(cfg)
        profile = profile_for(cfg, project, name)
        worker = event["target"] if event["handover_role"] == "assignee" else state["assigned_to"]
        reviewer = event["target"] if event["handover_role"] == "reviewer" else state["reviewer"]
        check_participants(cfg, events, req, profile, None, worker, reviewer, now)


def check_decision_target(cfg, events, source, event, now):
    parent = source["request"]
    purpose = event["decision"].get("purpose", "judgment")
    name = source.get("receipt_profile")
    if not name:
        raise ValueError("no registered receipt profile for this parent; use a formal reviewer handover")
    project = parent["project"]["key"]
    profile = profile_for(cfg, project, name)
    target = resolve(event["assignee"],cfg,project,events,parent["actor"].get("instance",""),now)
    reviewer = resolve(event["initial_reviewer"],cfg,project,events,parent["actor"].get("instance",""),now)
    if reviewer != profile["operations"] or target == reviewer:
        raise ValueError("decision must return to a separate operations reviewer")
    if purpose == "judgment":
        if target != profile["judgment"]:
            raise ValueError("wrong registered judgment window")
        return
    # This is permission to deliver a question, never evidence of an owner's answer.
    key = event["decision"]
    direction = next((x for x in profile.get("directions", [])
                      if all(x[k] == key[k] for k in ("parent","submission","question","purpose"))), None)
    if (not direction or direction["target"] != target
            or direction["scope_digest"] != key.get("scope_digest")):
        raise ValueError("no matching case-specific direction")
    records = [item for item in events if item.get("request_id") == direction["assignment"]]
    assignment = reduce_workflow(records, now)
    req, claim = assignment["request"], assignment["claim"]
    if (not req or req["project"]["key"] != project or req["source_policy"] != "ordinary"
            or assignment["errors"] or assignment["status"] != "working" or not claim
            or assignment["assigned_to"] != target
            or any(issue.unscoped or (project,req["thread_id"]) in issue.keys for issue in events.invalid)
            or not same_session(claim["actor"], target)):
        raise ValueError("applying window lacks its active assignment")
