"""Pure, local advice. The host checks the live grant and source version on
every read. Cultural material never enters a decision, a budget or a plan.
"""
from decision_record import _text, _time
from decision_tradeoff import compare, consult, council_count


def research(*, inquiry, candidates, weights, budget, opinions=(), independent_of=(),
             planned=0, authorized=False, changes_action=False, council=None):
    """Use either a host's count or its unexpanded (steps, record, step_key).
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
        return expand(steps, record)
    plan = record["consultation"]
    if (type(plan) is not dict or plan.get("reason") != "pending"
            or any(type(plan.get(k)) is not int or plan[k] != expected
                   for k, expected in (("extra", 0), ("planned", 2), ("independent_families", 0)))):
        return steps
    # The existing planner protects one retry slot and consumes two slots per
    # consultation. Tighten only its local copy, never the signed envelope.
    envelope = record["envelope"]
    limited = dict(envelope, maxDispatches=min(envelope["maxDispatches"], len(steps) + 3))
    return expand(steps, dict(record, envelope=limited))
