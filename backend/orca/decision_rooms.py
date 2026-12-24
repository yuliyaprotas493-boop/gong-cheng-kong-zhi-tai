"""Local advice and read-only route selection. The host checks the live grant and source version on
every read. Cultural material never enters a decision, a budget or a plan.
"""
from decision_record import _text, _time
from decision_tradeoff import EVIDENCE_RULE, compare, consult, council_count, opinion_pairs, pending_sources


def research(*, inquiry, candidates, weights, budget, opinions=(), independent_of=(),
             planned=0, authorized=False, changes_action=False, council=None):
    """Use either a host's count or a registered (steps, record, step_key).
    Existing opinion steps are part of the same question, not extra capacity.
    """
    if council is not None:
        if planned != 0:
            raise ValueError("ambiguous existing consultations")
        planned = council_count(*council)
    result = compare(candidates, weights)
    plan = consult(result, inquiry=inquiry, budget=budget, opinions=opinions,
                   independent_of=independent_of, planned=planned, authorized=authorized,
                   changes_action=changes_action)
    return dict(professional=result, consultation=plan)


def display_prediction(prediction, steps=None):
    """Read old observations honestly without rewriting them or scheduling work."""
    original = prediction["professional"]
    professional = pending_sources(original)
    plan = prediction["consultation"]
    if steps is not None:
        plan = scheduled(plan, steps)
    if professional["reason"] == "unknown" and original["reason"] != "unknown":
        plan = dict(plan, reason="unknown", extra=0, independent_families=0)
    elif prediction.get("evidenceRule") != EVIDENCE_RULE:
        # The historical observation stored a count, not the cited opinions.
        plan = dict(plan, independent_families=0)
        if plan["reason"] == "covered":
            plan.update(reason="sources_unverified", extra=0)
    return professional, plan


def culture(*, enabled=False, materials=()):
    """Accept only the host's already scoped, currently readable materials.
    Project an allowlist, never copy raw profiles or missing-source guesses.
    """
    if enabled is not True or not materials:
        return None
    if type(materials) not in (tuple, list) or len(materials) > 16:
        raise ValueError("invalid cultural material list")
    views = {}
    for item in materials:
        if type(item) is not dict:
            continue
        try:
            view = {k: _text(item.get(k)) for k in
                    ("source", "method", "basis", "interpretation", "limitations")}
            view["version"] = _time(item.get("version"))
            if not view["version"]:
                continue
            conflict = item.get("disagreement")
            view["disagreement"] = None if conflict is None else _text(conflict)
        except ValueError:
            continue
        if views.setdefault(view["source"], view) != view:
            raise ValueError("ambiguous cultural source")
    return dict(views=list(views.values()), advisory_only=True) if views else None


def bind_question(plan, question):
    """Bind the sealed question without exporting personal choices to the planner."""
    from intent_entry import digest
    return dict(plan, questionDigest=digest(question.strip())) if _candidate(plan) else plan


def deliberate(steps, record):
    """Apply the host's single consultation plan to planner output.
    Only continuity can introduce reserved keys. Replans may keep an original
    opinion untouched, never add, rewrite or reassign one.
    """
    from bot_continuity import deliberate as expand
    from spend_stages import step_phase
    prior = {s["key"]: s for s in record.get("replanContext", {}).get("previousSteps", [])}
    for step in steps:
        if step_phase(step["key"]) == "consult" and prior.get(step["key"]) != step:
            raise ValueError("reserved consultation step")
    if not record.get("councils") or "replanContext" in record:
        return steps
    if "consultation" not in record:
        if record.get("originKind") == "delegated":
            return steps
        return expand(steps, record)
    plan = record["consultation"]
    # Old receipts are bound to the original pending-plan prompt.
    if "originKind" in record:
        if (not _candidate(plan) or "delegationBinding" not in record
                or not record.get("councilSlots")):
            return steps
    elif (type(plan) is not dict or plan.get("reason") != "pending"
          or any(type(plan.get(k)) is not int or plan[k] != expected
                 for k, expected in (("extra", 0), ("planned", 2), ("independent_families", 0)))):
        return steps
    # The existing planner protects one retry slot and consumes two slots per
    # consultation. Tighten only its local copy, never the signed envelope.
    envelope = record["envelope"]
    limited = dict(envelope, maxDispatches=min(envelope["maxDispatches"], len(steps) + 3))
    position = None
    if "questionDigest" in plan:
        from intent_entry import digest
        # Only a question already present verbatim in the authorized work can
        # be shared. Ambiguous matches do not authorize choosing a recipient.
        matches = [i for i, step in enumerate(steps)
                   if digest(step["instruction"].strip()) == plan["questionDigest"]]
        if len(matches) != 1:
            return steps
        position = matches[0]
    expanded = expand(steps, dict(record, envelope=limited), position=position)
    if "councilSlots" in record:
        for a, _ in opinion_pairs(expanded):
            slot = int(a.split("_")[1])
            if slot not in record["councilSlots"].get(steps[slot]["seat"], ()):
                return steps
    return expanded


def _candidate(plan):
    return (type(plan) is dict and plan.get("reason") == "check"
            and all(type(plan.get(k)) is int and plan[k] == expected
                    for k, expected in (("extra", 1), ("planned", 0), ("independent_families", 0))))


def peer_config(root, runtime, registry, index, subscription, record, families, scope):
    """Freeze only pairs with disjoint quota pools AND attested model families."""
    from types import SimpleNamespace
    import bot_continuity
    allowed = record["eligible"]
    if "delegationBinding" not in record and "consultation" not in record:
        pairs = bot_continuity.councils(root, runtime, registry, index, allowed, subscription)
        return {"councils": pairs} if pairs else {}
    if ("delegationBinding" not in record or not _candidate(record.get("consultation"))
            or "questionDigest" not in record["consultation"] or not families):
        return {}
    import council_budget
    formal = registry
    registry = council_budget.construction_registry(formal, record)
    from delivery_evidence import _family
    from spend_stages import Allocation
    # Before planning the exact lead position is unknown. Keep only positions
    # where both primary routes fit their respective consultation groups.
    positions = range(min(record["envelope"]["maxDispatches"] - 3, 98))
    slots = {key: Allocation(scope, "consult", key) for i in positions
             for key in (f"opinion_{i}_a", f"opinion_{i}_b")}
    if not slots:
        return {}
    book, failure = runtime.spend_account.routing_snapshot(root, scope, slots)
    if failure or not book:
        return {}

    def price(binding):
        return book.quote(binding, index[binding["sourceId"]])

    def fits(key, cost):
        return cost is not None and cost <= book.per_step.get(key, book.available)

    def wait(root, index, bindings, subscription):
        cost = price(bindings[0])
        allocation = next((value for key, value in slots.items() if fits(key, cost)), None)
        if allocation is None:
            return "budget_unavailable"
        return runtime.goal_quota_wait(root, index, bindings, subscription, spend_scope=allocation)

    scoped = SimpleNamespace(org=runtime.org, identifier=runtime.identifier,
                             goal_bindings=runtime.goal_bindings, goal_quota_wait=wait)
    pairs = bot_continuity.councils(root, scoped, registry, index, allowed, subscription)
    attestations = {tuple(row[:3]): row[3] for row in families}
    if len(attestations) != len(families):
        return {}
    routes, costs = {}, {}
    for seat in set(pairs) | set(pairs.values()):
        bindings = runtime.goal_bindings(registry["seats"][seat]["bindings"], index, subscription)
        try:
            routes[seat] = {_family(attestations, b) for b in bindings}
            if bindings:
                costs[seat] = price(bindings[0])
        except ValueError:
            routes[seat] = set()
    eligible = {}
    for a, b in pairs.items():
        if not (routes[a] and routes[b] and routes[a].isdisjoint(routes[b])):
            continue
        valid = [i for i in positions if fits(f"opinion_{i}_a", costs[a])
                 and fits(f"opinion_{i}_b", costs[b]) and costs[a] + costs[b] <= book.available]
        if valid:
            eligible[a] = valid
    if eligible:
        eligible = council_budget.positions(root, scope, formal, index, subscription, families, pairs, eligible,
                                            construction=registry)
    if not eligible:
        return {}
    return dict(councils={a: pairs[a] for a in eligible}, councilSlots=eligible)


def scheduled(plan, steps):
    """Only a registered contract proves scheduling. This is not proof of delivery."""
    if plan["reason"] == "pending":
        # A legacy reservation predates family checks. Preserve its receipt
        # without presenting the unverified pair as independent.
        return dict(plan, reason="no_peer", extra=0, planned=0)
    if not _candidate(plan):
        return dict(plan, planned=0, extra=0)
    count = len(opinion_pairs(steps))
    return dict(plan, reason="pending" if count else "no_peer", extra=0, planned=2 * count)
