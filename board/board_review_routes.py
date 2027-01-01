"""Product-specific ordinary review routes on an opted-in owner board.

Historical workflow events keep their original interpretation. New writes use
the current assignment and the committed board configuration on every retry.
"""
import os
import re
import socket
import stat
from board_workflow import reduce_workflow, same_session, timestamp

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
PRODUCTS = ("claude", "codex")


def validate(routes):
    if not isinstance(routes, dict) or set(routes) != {"desk", "owner"}:
        raise ValueError("review_routes requires desk and owner role mappings")
    names = []
    for roles in routes.values():
        if not isinstance(roles, dict) or set(roles) != set(PRODUCTS):
            raise ValueError("each review route requires both product roles")
        for name in roles.values():
            if not isinstance(name, str) or not re.fullmatch("role-[a-z0-9-]+", name.replace("<project>", "p")):
                raise ValueError("invalid review role template")
            names.append(name)
    if len(set(names)) != len(names):
        raise ValueError("product-specific review role names must differ")


def catalog(cfg, project):
    result = {}
    for group, roles in cfg.get("review_routes", {}).items():
        for product, template in roles.items():
            role = template.replace("<project>", project)
            if role in result:
                raise ValueError("review role templates collide for this project")
            result[role] = (group, product)
    return result


def review_role(cfg, project, name, product, *, explicit):
    roles = catalog(cfg, project)
    if name not in roles:
        return name
    group, owner = roles[name]
    if product == owner:
        return name
    if explicit or product not in PRODUCTS:
        raise ValueError("review role is assigned to another product; specify its own role")
    return cfg["review_routes"][group][product].replace("<project>", project)


def scoped(roles, addr):
    name = (addr or {}).get("session_id", "")
    return bool(roles) and (name in roles or bool(UUID.fullmatch(name)))


def sees(roles, addr, reader):
    if scoped(roles, addr):
        route = roles.get(addr["session_id"])
        if route and route[1] != addr.get("agent"):
            return False
        return (addr["agent"], addr["session_id"]) == (reader.get("agent"), reader.get("session_id"))
    return same_session(addr, reader)


def native(actor):
    sid = actor.get("session_id", "")
    if UUID.fullmatch(sid):
        return sid
    label = (actor.get("task") or "").split()
    return label[0] if label and UUID.fullmatch(label[0]) else None


def stamp_role(cfg, event):
    """Record a verifiable full window ID for a new formal post under a configured role."""
    actor = event["actor"]
    if actor.get("session_id") not in catalog(cfg, event["project"]["key"]):
        return
    actual = os.environ.get({"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}.get(actor["agent"], ""), "")
    if not UUID.fullmatch(actual):
        return
    name = actor.get("task") or "workflow"
    first, sep, rest = name.partition(" ")
    if first == actual or UUID.fullmatch(first):
        return
    if re.fullmatch(r"[0-9a-f]{8}", first):
        if not actual.startswith(first):
            return
        name = rest
    actor["task"] = (actual + " " + name).strip()[:80]


def actor_window(event):
    actor = event["actor"]
    product = actor["agent"]
    variable = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}.get(product)
    actual = os.environ.get(variable, "") if variable else ""
    host = socket.gethostname().split(".")[0]
    if not UUID.fullmatch(actual) or actor.get("instance") != product + "@" + host:
        raise ValueError("current product window and host must be verified")
    if native(actor) != actual:
        raise ValueError("post as the current native ID or name the full window ID in --session-name")
    return actual


def standing_assignments(events, roles, product, instance, now):
    groups = {}
    for event in events:
        key = event.get("request_id")
        groups.setdefault(key, []).append(event)
    for thread in groups.values():
        req = next((e for e in thread if e["kind"] == "request"), None)
        if not req or "-reviewer-standing-" not in req["thread_id"]:
            continue
        if req["actor"].get("instance") != instance:
            continue
        state = reduce_workflow(thread, now)
        target = state["assigned_to"] or {}
        group = roles.get(target.get("session_id"))
        if not group or group[0] != "desk" or target.get("agent") != product:
            continue
        if state["status"] in {"accepted", "abandoned"}:
            continue
        yield req, state, target, group


BIND_OFFER = "standing-window-binding/v1/offer"
BIND_RECEIPT = "standing-window-binding/v1/receipt"


def binding_tag(event):
    refs = event.get("references") or []
    return refs[0] if event.get("kind") == "note" and refs and refs[0] in (BIND_OFFER, BIND_RECEIPT) else None


def old_claim_identity(state, full):
    req, claim = state["request"], state["claim"]
    if not req or not claim or state["errors"] or state["claim_expired"] or state["status"] not in {"working", "blocked"}:
        raise ValueError("binding requires the active standing claim")
    parent, holder = req["actor"], claim["actor"]
    role = state["assigned_to"]
    prefix = (holder.get("task") or "").split(" ", 1)[0]
    if ("-reviewer-standing-" not in req["thread_id"] or req.get("source_policy") != "ordinary"
            or role.get("agent") != "claude" or holder.get("agent") != "claude" or parent.get("agent") != "claude"
            or not role.get("session_id", "").startswith("role-") or holder.get("session_id") != role["session_id"]
            or not UUID.fullmatch(parent["session_id"]) or parent["session_id"] == full
            or holder.get("instance") != parent.get("instance") or not parent.get("instance","").startswith("claude@")
            or not re.fullmatch("[0-9a-f]{8}", prefix) or not UUID.fullmatch(full) or not full.startswith(prefix)):
        raise ValueError("standing identity, host, role, or recorded short label is inconsistent")
    return parent, claim


def binding_chain(state, history, full, require_receipt=True):
    parent, claim = old_claim_identity(state, full)
    rid = state["request"]["event_id"]
    # Only confirmations after this exact claim, in the same request and on its host, count.
    records = []
    started = False
    for e in history:
        if e["event_id"] == claim["event_id"]:
            started = True
        elif started and e.get("request_id") == rid and e.get("reply_to") == claim["event_id"] and binding_tag(e):
            records.append(e)
    offers = [e for e in records if binding_tag(e) == BIND_OFFER]
    if len(offers) != 1:
        raise ValueError("expected one independent conductor offer for this exact claim")
    offer = offers[0]
    if (offer["references"] != [BIND_OFFER, full] or offer["actor"]["session_id"] != parent["session_id"]
            or offer["actor"].get("agent") != "claude" or offer["actor"].get("instance") != parent["instance"]):
        raise ValueError("conductor did not offer this exact native window")
    receipts = [e for e in records[records.index(offer)+1:] if binding_tag(e) == BIND_RECEIPT]
    if not require_receipt:
        if receipts:
            raise ValueError("this binding already has a receipt")
        return offer["event_id"]
    if len(receipts) != 1:
        raise ValueError("expected one receipt from the incumbent native window")
    receipt = receipts[0]
    if (receipt["references"] != [BIND_RECEIPT, full, offer["event_id"]]
            or receipt["actor"].get("session_id") != full or receipt["actor"].get("agent") != "claude"
            or receipt["actor"].get("instance") != parent["instance"]):
        raise ValueError("incumbent receipt differs from the offered window or claim")
    return receipt["event_id"]


def validate_binding_post(cfg, history, event, now, live_sessions):
    refs = event["references"]
    if (cfg.get("audience") != "owner" or event.get("source_policy") != "ordinary" or len(refs) < 2
            or event.get("details") or event.get("touches") or event.get("deliverables") or event.get("supersedes")
            or (event.get("summary") or "").startswith("引き受けた:")):
        raise ValueError("binding requires a separate ordinary owner-board note")
    state = reduce_workflow(history, now)
    full = refs[1]
    parent, claim = old_claim_identity(state, full)
    actor = event["actor"]
    real = actor_window(event)
    if (actor.get("agent") != "claude" or actor.get("instance") != parent["instance"]
            or real != actor["session_id"] or event.get("reply_to") != claim["event_id"]):
        raise ValueError("binding must be posted by the named native Claude window on its original host")
    # Both parties verify an unambiguous current app registry entry; this is only corroboration.
    # Neither an eight-character match nor an unconfirmed proposal alone enrolls a window.
    registry = live_sessions()
    matches = [row for row in registry if row.get("sessionId","").startswith(full[:8])]
    if len(matches) != 1 or matches[0]["sessionId"] != full:
        raise ValueError("incumbent is not uniquely registered at a live Claude address")
    for expected in (parent["session_id"], full):
        row = next((s for s in registry if s.get("sessionId") == expected), {})
        addr = row.get("address", "")
        if not isinstance(row.get("pid"), int) or not addr.startswith("uds:/"):
            raise ValueError("live local Claude endpoint is unavailable")
        try:
            socket_stat = os.stat(addr[4:], follow_symlinks=False)
        except OSError as exc:
            raise ValueError("live local Claude endpoint is unavailable") from exc
        if socket_stat.st_uid != os.getuid() or not stat.S_ISSOCK(socket_stat.st_mode):
            raise ValueError("registered Claude endpoint is not a socket owned by this account")
    if binding_tag(event) == BIND_OFFER:
        if real != parent["session_id"] or refs != [BIND_OFFER, full]:
            raise ValueError("only the original conductor may offer the verified full ID")
        if any(binding_tag(e) == BIND_OFFER and e.get("reply_to") == claim["event_id"] for e in history):
            raise ValueError("a conductor offer exists; inspect it before retrying")
    else:
        offer = binding_chain(state, history, full, require_receipt=False)
        if real != full or refs != [BIND_RECEIPT, full, offer]:
            raise ValueError("only the offered native window may confirm")


def claimant_window(state, events, pins):
    claim = state["claim"] or {}
    window = native(claim.get("actor", {}))
    if window:
        return window
    pin = pins.get(claim.get("event_id"))
    if not pin:
        return None
    match = [e for e in events if e["event_id"] == pin and binding_tag(e) == BIND_RECEIPT]
    if len(match) != 1 or len(match[0]["references"]) != 3:
        raise ValueError("pinned claim receipt is absent")
    full = match[0]["references"][1]
    if binding_chain(state, events, full) != pin:
        raise ValueError("pinned claim receipt is inconsistent")
    return full


def standing_window(events, roles, product, instance, now, legacy=False, pins=None):
    seats = []
    for req, state, target, group in standing_assignments(events, roles, product, instance, now):
        if group[1] != product and not legacy:
            raise ValueError("active legacy standing desk must be migrated first")
        if req["actor"].get("agent") != product or not native(req["actor"]):
            raise ValueError("standing request lacks its conductor identity")
        claim = state["claim"] or {}
        who = claim.get("actor", {})
        window = claimant_window(state, events, pins or {})
        if (state["errors"] or state["claim_expired"] or state["status"] not in {"working", "blocked"}
                or who.get("agent") != product or who.get("instance") != instance
                or who.get("session_id") != target["session_id"] or not window):
            raise ValueError("standing review assignment is unresolved; check or transfer it first")
        seats.append((window, claim["event_id"]))
    if len(seats) != 1:
        raise ValueError("expected one active standing review assignment on this host")
    return seats[0]


def chronological(events):
    """Board events in the order every reader of a board thread uses (creation time, then event id).

    The reductions below read a history in this order whatever order the caller passed it in. Within one second the
    event id says nothing about what came first: reduce_workflow puts a reply behind what it answers, and a claim
    behind the release before it.
    """
    return sorted(events, key=lambda e: (timestamp(e["created_at"]), e.get("event_id") or ""))


def retired_alias(events, request, target, now, *, closed=None):
    """Is this a new review directed to the alias of a retired standing window on this host?

    Existing assignments keep their history. A role string or an acceptance alone does
    not establish which native window held the earlier standing assignment.

    closed(product, native) says whether that retired window is closed for good on this
    host (True), still open (False) or unknown (None). Only True ends the alias: a closed
    window has no closure left that a new duty on its role could hold up.
    """
    role = target.get("session_id", "")
    sender = request["actor"]
    product = target.get("agent")
    if ("decision" in request or "receipt_profile" in request
            or not role.startswith(("role-", "resident-")) or not product or not sender.get("instance", "").startswith(sender["agent"] + "@")
            or not UUID.fullmatch(sender.get("session_id", ""))
            or "review-separate: yes" not in (request.get("details") or "").splitlines()):
        return False
    host = sender["instance"].partition("@")[2]
    project = request["project"]["key"]
    seats = {}
    for e in events:
        if e.get("project", {}).get("key") != project or "-reviewer-standing-" not in e.get("thread_id", ""):
            continue
        seats.setdefault(e.get("request_id"), []).append(e)
    for history in seats.values():
        state = reduce_workflow(chronological(history), now)
        seat, claim, offer, receipt = (state.get(k) or {} for k in ("request","claim","submission","review"))
        old = (seat.get("assignee") or {}).get("agent")
        if (state["errors"] or state["status"] != "accepted" or not old
                or seat.get("source_policy") != "ordinary"
                or seat["assignee"] != {"agent": old, "session_id": role}
                or state["assigned_to"] != seat["assignee"] or seat["actor"].get("agent") != old
                or seat["actor"].get("instance") != old + "@" + host or not UUID.fullmatch(seat["actor"]["session_id"])):
            continue
        holder = claim.get("actor") or {}
        if (native(holder) and native(offer.get("actor") or {}) == native(holder)
                and all(e.get("actor", {}).get("session_id") == role and e["actor"].get("agent") == old
                        and e["actor"].get("instance") == old + "@" + host for e in (claim,offer))
                and offer.get("reply_to") == claim.get("event_id")
                and receipt.get("reply_to") == offer.get("event_id")
                and not same_session(receipt["actor"], holder)
                and (receipt["actor"].get("agent") != old or native(receipt["actor"]))
                and native(receipt["actor"]) != native(holder)
                and timestamp(receipt["created_at"]) <= timestamp(request["created_at"])
                and not (closed and closed(old, native(holder)) is True)):
            return True
    return False


def new_review_receiver(cfg, events, request, target, now, *, explicit, closed=None):
    if (cfg["audience"] != "owner" or request.get("source_policy") != "ordinary"
            or not retired_alias(events, request, target, now, closed=closed)):
        return target, []
    # Never promise a permanent role when only the identity of its current holder is known.
    message = ("retired shared reviewer: its retired window is not yet closed on this host; "
               "choose a distinct authorized native reviewer with --reviewer and --reviewer-agent")
    if explicit:
        raise ValueError(message)
    product = target["agent"]
    instance = product + "@" + request["actor"]["instance"].partition("@")[2]
    local = chronological(e for e in events if e["project"]["key"] == request["project"]["key"])
    seats = list(standing_assignments(local, {target["session_id"]: ("desk", product)}, product, instance, now))
    if len(seats) != 1:
        raise ValueError(message)
    seat, state, _, _ = seats[0]
    if not same_session(seat["actor"], request["actor"]) or not state["claim"]:
        raise ValueError(message)
    claim = state["claim"]["event_id"]
    history = [e for e in local if e.get("request_id") == seat["event_id"]]
    receipts = [e for e in history if binding_tag(e) == BIND_RECEIPT and e.get("reply_to") == claim]
    if len(receipts) != 1 or len(receipts[0]["references"]) != 3:
        raise ValueError(message)
    receiver = receipts[0]["references"][1]
    try:
        confirmation = binding_chain(state, history, receiver)
    except ValueError as exc:
        raise ValueError(message) from exc
    assignee = request["assignee"]
    if (not UUID.fullmatch(assignee["session_id"]) or receiver in {assignee["session_id"],request["actor"]["session_id"]}):
        raise ValueError(message)
    return {"agent":product, "session_id":receiver}, [STANDING_RECEIVER, target["session_id"], claim, confirmation]


STANDING_RECEIVER = "standing-review-receiver/v1"


def validate_receiver_handover(cfg, events, same, event, now, *, closed=None):
    if (cfg["audience"] != "owner" or event.get("source_policy") != "ordinary"
            or event["kind"] != "handover" or event.get("handover_role") != "reviewer"):
        return
    target = event["target"]
    refs = event.get("references") or []
    pinned = refs[:1] == [STANDING_RECEIVER]
    if not pinned and not target["session_id"].startswith(("role-", "resident-")):
        return
    request = next((e for e in same if e["kind"] == "request" and e["event_id"] == event["request_id"]), None)
    if request is None:
        raise ValueError("missing request for reviewer handover")
    if not pinned:
        if retired_alias(events, request, target, now, closed=closed):
            raise ValueError("retired shared reviewer: hand over to the authorized product and full native ID")
        return
    if len(refs) != 4 or not UUID.fullmatch(target["session_id"]):
        raise ValueError("invalid standing reviewer reference")
    expected, binding = new_review_receiver(cfg, events, request,
                      {"agent":target["agent"], "session_id":refs[1]}, now, explicit=False, closed=closed)
    if target != expected or refs != binding:
        raise ValueError("standing reviewer changed; resolve the receiver on this request before launching")


def pickup_references(state, last_id):
    subject = state["submission"] if state["status"] == "submitted" else state["blocker"] or state["request"]
    return list(dict.fromkeys([subject["event_id"], last_id]))


def validate_post(cfg, events, same, event, now, pickup_prefix, held, last_id, *, reviewing_source=False):
    if not cfg.get("review_routes") or event.get("source_policy") != "ordinary":
        return
    roles = catalog(cfg, event["project"]["key"])
    # Referring a submitted parent requires its review authority, including its
    # bound pickup where configured. This function only validates authority.
    kind, who = ("accept" if reviewing_source else event["kind"]), event["actor"]
    mark = kind == "note" and (event.get("summary") or "").startswith(pickup_prefix)
    if kind in {"request", "handover"}:
        target = event["assignee"] if kind == "request" else event["target"]
        review_role(cfg, event["project"]["key"], target["session_id"], target["agent"], explicit=True)
    if kind == "request":
        group = roles.get(target["session_id"])
        if group and group[0] == "desk" and "-reviewer-standing-" in event["thread_id"]:
            if who["agent"] != target["agent"]:
                raise ValueError("standing request must come from the same product conductor")
            actor_window(event)
            if any(standing_assignments(events, roles, who["agent"], who["instance"], now)):
                raise ValueError("standing desk already exists; inspect or formally transfer it")
        return
    if kind == "note" and not mark:
        return
    state = reduce_workflow(same, now)
    if mark:
        addr = state["waiting_on"]
    elif kind in {"accept", "revise", "handover", "abandoned"} or (
        kind == "update" and state["blocker"] and same_session(who, state["reviewer"])
    ):
        addr = state["reviewer"]
    elif kind in {"claim", "release", "blocker", "submit"}:
        addr = state["assigned_to"]
        if (addr or {}).get("session_id") not in roles:
            return
    else:
        return
    if mark and not (addr or {}).get("agent"):
        raise ValueError("pickup destination is unresolved")
    if not scoped(roles, addr):
        return
    if addr.get("agent") not in PRODUCTS:
        raise ValueError("review product is unresolved")
    if kind == "handover" and who["agent"] == "human":
        return  # the existing explicit owner handover is checked by the reducer
    if who["agent"] != addr["agent"]:
        raise ValueError("review route belongs to another product")
    sid = addr["session_id"]
    role = roles.get(sid)
    if role and role[1] != who["agent"] and kind not in {"handover", "release", "submit", "blocker"}:
        raise ValueError("legacy shared review role: a formal transfer is required")
    real = actor_window(event)
    if role and state["request"]["actor"].get("instance", "").partition("@")[2] != who["instance"].partition("@")[2]:
        raise ValueError("review role belongs to the originating host; transfer to a verified native window")
    if not role:
        if real != sid:
            raise ValueError("native destination differs from current window")
    elif kind in {"claim", "release", "submit", "blocker"} and not mark:
        if who["session_id"] != sid or event["actor"]["instance"] != state["request"]["actor"].get("instance"):
            raise ValueError("wrong standing assignee or host")
        if kind == "claim" and role[0] == "desk" and "-reviewer-standing-" in state["request"]["thread_id"]:
            seats = list(standing_assignments(events, roles, who["agent"], who["instance"], now))
            if len(seats) != 1 or seats[0][0]["event_id"] != state["request"]["event_id"]:
                raise ValueError("standing duty is ambiguous")
        previous = state["claim"]
        if kind != "claim" and (not previous or claimant_window(state, events, cfg.get("review_claim_receipts", {})) != real):
            raise ValueError("only the recorded claimant window can continue")
    elif mark and state["status"] in {"requested", "stale"}:
        if who["session_id"] != sid:
            raise ValueError("only the addressed role may reserve the standing assignment")
    else:
        if who["session_id"] not in {sid, real}:
            raise ValueError("reviewer address does not match")
        if role[0] == "desk":
            window, generation = standing_window(events, roles, who["agent"], who["instance"], now,
                                                 legacy=kind == "handover" and role[1] != who["agent"],
                                                 pins=cfg.get("review_claim_receipts"))
            if window != real:
                raise ValueError("current window differs from the standing claim")
        elif (native(state["request"]["actor"]) != real
              or state["request"]["actor"].get("instance") != who["instance"]):
            raise ValueError("owner review needs the original window or a formal transfer to a named window")
    if mark or kind in {"accept", "revise"}:
        refs = pickup_references(state, last_id)
        if role and role[0] == "desk" and state["status"] in {"submitted", "blocked"}:
            refs.append(generation)
        recorded = event if mark else held
        if not recorded or recorded.get("references") != refs:
            raise ValueError("a current pickup bound to this submission, transition and standing claim is required")
    if mark and held:
        raise ValueError("current stage already has a pickup; inspect or transfer it")
    if kind in {"accept", "revise"}:
        claimant = (state["claim"] or {}).get("actor", {})
        if claimant.get("agent") == who["agent"]:
            worker = native(claimant)
            prefix = (claimant.get("task") or "").split(" ", 1)[0]
            definitely_other = bool(re.fullmatch("[0-9a-f]{8}", prefix) and not real.startswith(prefix))
            if worker == real or (not worker and not definitely_other):
                raise ValueError("reviewer independence is unconfirmed")
        if not held or held["actor"]["agent"] != who["agent"] or native(held["actor"]) != real:
            raise ValueError("a current pickup by the same window is required")
        if held["actor"].get("instance") != who["instance"]:
            raise ValueError("pickup belongs to another host")
