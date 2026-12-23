"""Read-only admission for optional opinions, before and after the planner call."""
from functools import lru_cache
import json
import sqlite3

import spend_account as account
from spend_stages import Allocation, step_phase


def construction_registry(registry, record):
    """Elastic construction must be possible in the host's actual agent pool.
    Planning and serial review retain their formal seat bindings.
    """
    from goal_wakeup import read_config
    config = read_config(record["delegationBinding"]["config"])
    if "elastic" not in config:
        return registry
    pool = registry["agentPool"]
    routes = pool["bindings"] if pool["maxConcurrent"] else []
    seats = dict(registry["seats"])
    for seat in record["eligible"]:
        if seat in seats:
            seats[seat] = dict(seats[seat], bindings=[b for b in seats[seat]["bindings"] if b in routes])
    return dict(registry, seats=seats)


class _Trial:
    """Overlay hypothetical holds on one read-only SQLite snapshot.

    Keep scope, project, retained stages and compiled ancestor rules in the
    same remaining() path used at reservation. Never issue a real hold here.
    """
    def __init__(self, db, scope, registry, index, subscription, families, *, construction=None):
        import model_resources as mr
        import goal_review
        from review_families import independent

        self.db, self.scope = db, scope
        row = account._balance(db)
        self.available = row["cap"] - row["held"] - row["spent"]
        db.execute("CREATE TEMP TABLE trial(scope,stage,step,reserved,actual)")
        detail = "stage,step" if account.limits.detailed(db) else "NULL,NULL"
        db.execute(f"""CREATE TEMP VIEW charges AS
                       SELECT scope,{detail},reserved,actual FROM main.charges
                       UNION ALL SELECT * FROM trial""")
        attestations = {tuple(row[:3]): row[3] for row in families}
        if len(attestations) != len(families):
            raise ValueError("ambiguous family")

        def priced(bindings):
            # run_bound removes unpriced routes before any client is opened.
            # Do not assume that its preferred binding will be the one used.
            for binding in bindings:
                source = index[binding["sourceId"]]
                model = source["models"].get(binding["model"])
                if (source["platform"] != binding["platform"] or not model
                        or "text" not in model["capabilities"]):
                    continue
                cost = account._price(db, binding, source)[1]
                if cost is not None:
                    yield binding, cost

        @lru_cache(None)
        def quote(seat, planning=False):
            routes = registry if planning or construction is None else construction
            bindings = mr.goal_bindings(routes["seats"][seat]["bindings"], index, subscription)
            authors = list(priced(bindings))
            ceiling = max(cost for _, cost in authors)
            if planning:
                return ceiling
            if not mr.org.permits("menxia.1", "review", author_seat=seat):
                raise ValueError("no independent review")
            review_ceiling = 0
            for author, _ in authors:
                reviewers = goal_review.routes(registry, index, "menxia.1", author["model"],
                                               allow_subscription=subscription)
                costs = [cost for reviewer, cost in priced(reviewers)
                         if independent(attestations, author, reviewer)]
                if not costs:
                    raise ValueError("no independent review for author route")
                review_ceiling = max(review_ceiling, max(costs))
            return ceiling, review_ceiling

        self.quote = quote

    def fits(self, steps, *, planning=False):
        self.db.execute("DELETE FROM trial")
        left = self.available

        def add(stage, key, cost):
            nonlocal left
            allocation = Allocation(self.scope, stage, key)
            if cost is None or cost > account.limits.remaining(self.db, allocation, left):
                return False
            self.db.execute("INSERT INTO trial VALUES(?,?,?,?,NULL)", (self.scope, stage, key, cost))
            left -= cost
            return True

        try:
            if planning and not add("plan", None, self.quote("muse.1", True)):
                return False
            for key, seat in steps:
                author, review = self.quote(seat)
                if not add(step_phase(key), key, author) or not add("review", key, review):
                    return False
            return True
        except (ValueError, KeyError, TypeError):
            return False


def positions(root, scope, registry, index, subscription, families, pairs, candidates, *, construction=None):
    """Before the lead position is known, check each possible pair as a unit."""
    try:
        with account._connection(root) as db:
            trial = _Trial(db, scope, registry, index, subscription, families, construction=construction)
            # Only group membership can distinguish two otherwise identical
            # slots. With no groups, a single trial covers every position.
            grouped = False
            if account.limits.detailed(db):
                rules = db.execute("SELECT rules FROM requests WHERE scope=?", (scope,)).fetchone()
                grouped = bool(rules and rules[0] and json.loads(rules[0])["groups"])
            eligible = {}
            for lead, slots in candidates.items():
                check = slots if grouped else slots[:1]
                valid = [i for i in check if trial.fits(
                    [(f"opinion_{i}_a", lead), (f"opinion_{i}_b", pairs[lead])], planning=True)]
                if valid:
                    eligible[lead] = valid if grouped else slots
            return eligible
    except (ValueError, KeyError, TypeError, sqlite3.Error, OSError):
        return {}


def after_plan(db, root, record, receipt, families):
    """Only narrow initial slots. The caller seals the result once with the receipt."""
    if not (record.get("councils") and record.get("councilSlots")
            and record.get("originKind") == "delegated" and "delegationBinding" in record):
        return {}
    import goal_planner as planner
    from decision_tradeoff import opinion_pairs

    denied = {"councilSlots": {}}
    try:
        if receipt["state"] != "completed" or receipt["invocation"] != record["invocation"]:
            return denied
        contract = planner.parse_plan(receipt["output"], record)
        steps = contract["steps"]
        if not opinion_pairs(steps):
            return {}
        scope = account.scope(db, contract)
        _, registry, index, _ = planner.cfg.snapshot(root, planner.mr)
        construction = construction_registry(registry, record)
        with account._connection(root) as conn:
            # Planning has already consumed its hold. Never subtract it twice.
            if not conn.execute("SELECT 1 FROM main.charges WHERE invocation=? AND scope=?",
                                (record["invocation"], scope)).fetchone():
                return denied
            trial = _Trial(conn, scope, registry, index, planner.gc.allows_subscription(contract), families,
                           construction=construction)
            if trial.fits((step["key"], step["seat"]) for step in steps):
                return {}
    except (ValueError, KeyError, TypeError, sqlite3.Error, OSError, RecursionError):
        pass
    return denied
