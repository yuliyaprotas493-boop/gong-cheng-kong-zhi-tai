"""Optional hard caps. Charges remain the only record of economic occupancy."""
import json
import re

MAX_AMOUNT = 10**15


class BudgetError(ValueError):
    """Do not disclose internal facts or a provider bill to the client."""


def amount(value):
    if type(value) is not int or not 0 <= value <= MAX_AMOUNT:
        raise BudgetError("expected non-negative integer micros")
    return value


def parse(raw):
    import spend_stages
    if (not isinstance(raw, dict) or not {"version", "requests"} <= raw.keys()
            or raw.keys() - {"version", "requests", "projects"}
            or type(raw["version"]) is not int or raw["version"] != 1):
        raise BudgetError("unsupported scope policy")
    result = {"rules": {}}
    for kind, key in (("projects", "projectId"), ("requests", "scope")):
        optional = {"stages", "groups"} if kind == "requests" else set()
        entries = raw.get(kind, [])
        if not isinstance(entries, list) or len(entries) > 4096:
            raise BudgetError("invalid limits")
        result[kind] = {}
        for item in entries:
            if (not isinstance(item, dict) or not {key, "capMicros"} <= item.keys()
                    or item.keys() - optional - {key, "capMicros", "maxCalls", "projectId"}):
                raise BudgetError("invalid limit")
            name = item[key]
            pattern = r"[0-9a-f]{64}" if kind == "requests" else r"[a-zA-Z0-9_.-]{1,100}"
            if not isinstance(name, str) or not re.fullmatch(pattern, name) or name in result[kind]:
                raise BudgetError("invalid or duplicate scope")
            project = item.get("projectId")
            if kind == "requests" and "projectId" in item and (
                    not isinstance(project, str) or project not in result["projects"]):
                raise BudgetError("unknown project")
            calls = amount(item["maxCalls"]) if "maxCalls" in item else None
            if kind == "requests":
                rules = spend_stages.parse(item)
                if rules:
                    result["rules"][name] = rules
            result[kind][name] = (amount(item["capMicros"]), calls, project)
    return result


def enabled(db):
    return db.execute("PRAGMA user_version").fetchone()[0] >= 2


def detailed(db):
    return db.execute("PRAGMA user_version").fetchone()[0] == 3


def install(db, limits):
    """DDL must stay inside configure's BEGIN IMMEDIATE, including the version bump."""
    if limits is None:
        if enabled(db):
            raise BudgetError("scope policy required")
        return
    starts = {}
    if not enabled(db):
        # Old executables reject user_version=2. A v1 connection that already
        # read user_version before waiting on BEGIN must also fail its INSERT.
        db.execute("ALTER TABLE charges ADD COLUMN published INTEGER CHECK(published IN (0,1))")
        db.execute("""CREATE TRIGGER require_v2 BEFORE INSERT ON charges
                      WHEN NEW.published IS NULL OR NEW.scope IS NULL
                      BEGIN SELECT RAISE(ABORT, 'scope required'); END""")
        db.execute("CREATE TABLE projects(id TEXT PRIMARY KEY, cap INTEGER NOT NULL, calls INTEGER) STRICT")
        db.execute("""CREATE TABLE requests(scope TEXT PRIMARY KEY, cap INTEGER NOT NULL, calls INTEGER,
                    project TEXT REFERENCES projects(id)) STRICT""")
        db.execute("CREATE INDEX membership ON requests(project)")
        db.execute("PRAGMA user_version=2")
    else:
        # A removed project member could erase spend from its parent's
        # aggregate. Revoke with a zero cap while retaining attribution.
        for row in db.execute("SELECT scope,project FROM requests WHERE project IS NOT NULL"):
            item = limits["requests"].get(row["scope"])
            if not item or item[2] != row["project"]:
                raise BudgetError("project membership changed")
        if detailed(db):
            import spend_stages
            for row in db.execute("SELECT scope,rules FROM requests WHERE rules IS NOT NULL"):
                spend_stages.preserve(row["rules"], limits["rules"].get(row["scope"]))
                # Pre-cutover policies carry no proof of an earlier flat period.
                starts[row["scope"]] = json.loads(row["rules"]).get("detailedSince", 1)
        db.execute("DELETE FROM requests")
        db.execute("DELETE FROM projects")
    if limits["rules"] and not detailed(db):
        db.execute("ALTER TABLE requests ADD COLUMN rules TEXT")
        db.execute("ALTER TABLE charges ADD COLUMN stage TEXT")
        db.execute("ALTER TABLE charges ADD COLUMN step TEXT")
        db.execute("PRAGMA user_version=3")
    db.executemany("INSERT INTO projects VALUES(?,?,?)",
                   ((key, cap, calls) for key, (cap, calls, _) in limits["projects"].items()))
    db.executemany("INSERT INTO requests(scope,cap,calls,project) VALUES(?,?,?,?)",
                   ((key, *item) for key, item in limits["requests"].items()))

    if limits["rules"]:
        # configure() already advanced the revision under BEGIN IMMEDIATE.
        # Record the first detailed policy per scope, never the latest edit.
        # The offline schema probe installs an empty balance with dummy rules.
        row = db.execute("SELECT revision FROM balance WHERE id=1").fetchone()
        revision = row[0] if row else 1
        for name, rules in limits["rules"].items():
            compiled = json.loads(rules)
            compiled["detailedSince"] = starts.get(name, revision)
            db.execute("UPDATE requests SET rules=? WHERE scope=?",
                       (json.dumps(compiled, sort_keys=True, separators=(",", ":")), name))


def remaining(db, path, available, *, publishing=False, aggregate=False):
    """Return the minimum slack. At publication the current hold is already included."""
    if not enabled(db):
        return available
    import spend_stages
    key = spend_stages.parts(path)[0]
    request = db.execute("SELECT * FROM requests WHERE scope=?", (key,)).fetchone()
    if not request or db.execute("SELECT 1 FROM charges WHERE scope IS NULL LIMIT 1").fetchone():
        raise BudgetError("missing or unattributable scope")

    def slack(row, where, identity):
        used, calls, excess = db.execute(
            "SELECT coalesce(sum(coalesce(actual,reserved)),0), count(*), max(actual>reserved) "
            "FROM charges WHERE " + where, (identity,)).fetchone()
        if excess or (row["calls"] is not None and calls + int(not publishing) > row["calls"]):
            return -1
        return amount(row["cap"]) - used

    available = min(available, slack(request, "scope=?", key))
    if request["project"]:
        project = db.execute("SELECT * FROM projects WHERE id=?", (request["project"],)).fetchone()
        if not project:
            raise BudgetError("project missing")
        available = min(available, slack(project, "scope IN (SELECT scope FROM requests WHERE project=?)",
                                         request["project"]))
    if not aggregate and detailed(db):
        return spend_stages.remaining(db, request, path, available, publishing)
    return available


def projection(db, key, used):
    if not enabled(db):
        return {}
    item = db.execute("SELECT cap,calls FROM requests WHERE scope=?", (key,)).fetchone()
    if not item:
        return {"availableMicros": "0"}
    # Never report project/account slack through a single owner's view.
    if db.execute("SELECT 1 FROM charges WHERE scope IS NULL LIMIT 1").fetchone():
        raise BudgetError("unattributable spending")
    count, frozen = db.execute("SELECT count(*),max(actual>reserved) FROM charges WHERE scope=?", (key,)).fetchone()
    remaining = max(0, item["cap"] - used)
    if frozen or item["calls"] is not None and count >= item["calls"]:
        remaining = 0
    return {"capMicros": str(item["cap"]), "availableMicros": str(remaining),
            "overrunMicros": str(max(0, used - item["cap"])), "frozen": bool(frozen)}
