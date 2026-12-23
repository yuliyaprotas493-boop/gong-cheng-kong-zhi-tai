"""Host-only allocation of one charge to a phase and all step group ancestors."""
from dataclasses import dataclass
import json
import re

from spend_limits import amount, BudgetError

PHASES = {"consult", "plan", "replan", "construction", "review", "repair", "learning"}
STEP_PHASES = {"consult", "construction", "review", "repair"}
KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True)
class Allocation:
    scope: str
    stage: str
    step: str | None = None

    def __post_init__(self):
        if (self.stage not in PHASES or (self.stage in STEP_PHASES) != (self.step is not None)
                or self.step is not None and not KEY.fullmatch(self.step)):
            raise BudgetError("missing or invalid budget allocation")


def step_phase(key):
    # Reserved opinion keys from bot_continuity.deliberate retain their group.
    return "consult" if re.fullmatch(r"opinion_[0-9]{1,2}_[ab]", key) else "construction"


def task_allocation(scope, task, *, review=False):
    stage = "review" if review else "repair" if task.get("textAttemptHistory") else step_phase(task["goalStep"]["key"])
    return Allocation(scope, stage, task["goalStep"]["key"])


def parts(path):
    return (path.scope, path.stage, path.step) if isinstance(path, Allocation) else (path, None, None)


def _limit(item, extra):
    if not isinstance(item, dict) or "capMicros" not in item or item.keys() - {"capMicros", "maxCalls"} - extra:
        raise BudgetError("bad nested limit")
    if "maxCalls" in item:
        amount(item["maxCalls"])
    return amount(item["capMicros"])


def parse(item):
    """Compile group membership once, using descendants' immutable step keys."""
    if not item.keys() & {"stages", "groups"}:
        return None
    stages, groups = item.get("stages", {}), item.get("groups", [])
    if (not isinstance(stages, dict) or stages.keys() - PHASES or "stages" in item and not stages
            or not isinstance(groups, list) or len(groups) > 100 or "groups" in item and not groups):
        raise BudgetError("invalid stages or groups")
    retained = 0
    for rule in stages.values():
        cap = _limit(rule, {"retainMicros"})
        reserve = amount(rule.get("retainMicros", 0))
        if reserve > cap:
            raise BudgetError("retained amount exceeds stage cap")
        retained += reserve
    if retained > amount(item["capMicros"]):
        raise BudgetError("retained amounts exceed request cap")
    parents, owners, compiled = {}, {}, {}
    for rule in groups:
        cap = _limit(rule, {"key", "steps", "parent"})
        key, steps, parent = rule.get("key"), rule.get("steps"), rule.get("parent")
        if (not isinstance(key, str) or not KEY.fullmatch(key) or key in parents
                or parent is not None and not isinstance(parent, str) or not isinstance(steps, list)):
            raise BudgetError("bad group")
        parents[key] = parent
        compiled[key] = {"capMicros": cap, "maxCalls": rule.get("maxCalls"), "steps": []}
        for step in steps:
            if not isinstance(step, str) or not KEY.fullmatch(step) or step in owners or len(owners) >= 100:
                raise BudgetError("bad step membership")
            owners[step] = key
    for key in parents:
        seen = set()
        cursor = key
        while cursor is not None:
            if cursor not in parents or cursor in seen:
                raise BudgetError("missing or cyclic budget parent")
            seen.add(cursor)
            cursor = parents[cursor]
        for ancestor in seen:
            compiled[ancestor]["steps"].extend(step for step, owner in owners.items() if owner == key)
    return json.dumps({"stages": stages, "groups": compiled}, sort_keys=True, separators=(",", ":"))


def preserve(previous, replacement):
    """A new policy may add steps or change prices, never drop prior attribution."""
    if replacement is None:
        raise BudgetError("nested policy required")
    old, new = json.loads(previous), json.loads(replacement)
    if old["stages"] and not new["stages"]:
        raise BudgetError("stage policy required")
    # Compiled sets include descendants, so reparenting cannot reset an
    # ancestor's aggregate. Compare sets to permit harmless reordering.
    for key, group in old["groups"].items():
        current = new["groups"].get(key)
        if current is None or not set(group["steps"]) <= set(current["steps"]):
            raise BudgetError("group membership changed")


def require_attribution(db, scope, groups, *, proof_since=None):
    # Missing or unknown keys must never silently disappear from a group sum.
    assigned = {key for rule in groups.values() for key in rule["steps"]}
    # Admission includes hypothetical council reservations, whose temporary
    # view has no revision. Only read-only history checks may exempt old rows.
    query = "SELECT DISTINCT stage,step FROM charges WHERE scope=?"
    args = (scope,)
    if proof_since is not None:
        query += " AND (revision>=? OR stage IS NOT NULL OR step IS NOT NULL)"
        args += (proof_since,)
    for name, key in db.execute(query, args):
        Allocation(scope, name, key)
        if groups and key is not None and key not in assigned:
            raise BudgetError("unattributed step")


def remaining(db, request, allocation, available, publishing):
    if not request["rules"]:
        return available
    scope, stage, step = parts(allocation)
    rules = json.loads(request["rules"])
    stages, groups = rules["stages"], rules["groups"]
    if not stage or stages and stage not in stages:
        raise BudgetError("stage not authorized")
    require_attribution(db, scope, groups)

    def slack(rule, spent, count):
        if rule.get("maxCalls") is not None and count + int(not publishing) > rule["maxCalls"]:
            return -1
        return rule["capMicros"] - spent

    if stages:
        usage = {name: (used, count) for name, used, count in db.execute(
            "SELECT stage,sum(coalesce(actual,reserved)),count(*) FROM charges WHERE scope=? GROUP BY stage",
            (scope,))}
        # A verified charge or hold in a protected phase consumes its own
        # retained amount first. Siblings may use only the excess headroom.
        protected = sum(max(0, rule.get("retainMicros", 0) - usage.get(name, (0, 0))[0])
                        for name, rule in stages.items() if name != stage)
        available = min(available - protected, slack(stages[stage], *usage.get(stage, (0, 0))))
    if groups and step:
        lineage = [rule for rule in groups.values() if step in rule["steps"]]
        if not lineage:
            raise BudgetError("unassigned step")
        usage = {key: (used, count) for key, used, count in db.execute(
            "SELECT step,sum(coalesce(actual,reserved)),count(*) FROM charges WHERE scope=? GROUP BY step",
            (scope,))}
        for group in lineage:
            spent = sum(usage.get(key, (0, 0))[0] for key in group["steps"])
            count = sum(usage.get(key, (0, 0))[1] for key in group["steps"])
            available = min(available, slack(group, spent, count))
    return available
