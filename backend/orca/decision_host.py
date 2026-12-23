"""Host-only decision intake, private enrollment and authenticated owner responses."""
import json
from pathlib import Path
import time
import sqlite3

import decision_observer
import decision_record as ledger
import decision_rooms
import decision_samples
from decision_tradeoff import Candidate, CallBudget, Inquiry, Opinion
import delegated_goal
import intent_entry
import owner_memory as notes
from scoped_memory import Scope

_SCHEMA = """CREATE TABLE IF NOT EXISTS rooms(
    goal TEXT PRIMARY KEY, enrollment TEXT NOT NULL, mandate TEXT NOT NULL,
    version TEXT NOT NULL, document TEXT NOT NULL, family TEXT NOT NULL,
    materials TEXT NOT NULL, shown INTEGER NOT NULL) STRICT"""


def _scope(rule, purpose="choice-history"):
    return Scope(rule["subject"], rule["project"], "zhongshu.1", purpose, rule["generation"], "personal")


def _ids(rule, version):
    return dict(subject=rule["subject"], project=rule["project"],
                request_id=rule["request"], version=version)


def _sealed(db, ids):
    path, key = ledger._identity(db, **ids)
    try:
        with ledger._open(path) as conn:
            row = conn.execute("SELECT body,sealed FROM decisions WHERE key=?", (key,)).fetchone()
    except FileNotFoundError:
        return None
    return dict(json.loads(row[0]), sealed_at=row[1]) if row else None


def _observe(db, rule, spec, now, version):
    ids = _ids(rule, version)
    previous = _sealed(db, ids)
    if previous:
        if previous["sealed_at"] > now:
            raise ValueError("invalid observation clock")
        return previous
    scope = _scope(rule)
    memory, refs = decision_samples.history(db, scope, now)
    candidates = [Candidate(**dict(c, evidence=tuple(ledger._strings(c["evidence"]))))
                  for c in spec["candidates"]]
    if len(candidates) != 2:
        raise ValueError("owner choice requires two options")
    budget = CallBudget(**spec["budget"]) if "budget" in spec else CallBudget(0, 0, 0, 0, 0, 0, 0)
    consult = spec.get("consult") is True and spec["mode"] == "execute"
    inquiry = Inquiry(spec["context"], rule["envelope"], spec["domain"])
    opinions = [Opinion(**dict(item, inquiry=Inquiry(**item["inquiry"]))) for item in spec.get("opinions", [])]
    return decision_observer.observe(
        db, **ids, now=now, input_version=rule["envelope"], policy_version=str(rule["generation"]),
        memory=memory, scope=scope, refs=refs, domain=spec["domain"], context=spec["context"],
        candidates=candidates, weights=spec["weights"], budget=budget,
        inquiry=inquiry, opinions=opinions, independent_of=spec.get("independentOf", []),
        authorized=consult, planned=2 if consult else 0, changes_action=spec.get("changesAction") is True)


def _materials(decision, culture):
    materials = []
    for view in (culture or {}).get("views", []):
        ref = ledger._digest("culture", decision["key"], view["source"], view["version"])
        materials.append(dict(view, ref=ref))
    index = [{k: v for k, v in item.items() if k != "interpretation"} for item in materials]
    return materials, ledger._json(index)


def _attach(db, row, decision, spec, prepared):
    materials, index = prepared
    goal, rule = row["id"], row["delegation"]
    audience = notes._audience(_scope(rule, "culture"))
    fields = (goal, row["enrollmentId"], intent_entry.digest(rule), decision["version"],
              ledger._text(spec["document"]), ledger._text(spec["family"]), index)
    with notes._store(db, goal, write=True, create=True) as conn:
        conn.execute(_SCHEMA)
        old = conn.execute("SELECT * FROM rooms WHERE goal=?", (goal,)).fetchone()
        if old:
            if tuple(old)[:-1] != fields:
                raise ValueError("decision enrollment changed")
            return
        count = conn.execute("SELECT count(*) FROM notes WHERE goal=? AND version=1", (goal,)).fetchone()[0]
        if count + len(materials) > 128:
            raise ValueError("owner memory capacity exceeded")
        conn.execute("INSERT INTO rooms VALUES(?,?,?,?,?,?,?,0)", fields)
        for item in materials:
            conn.execute("INSERT INTO notes VALUES(?,?,1,?,?,?,?,?)",
                         (goal, item["ref"], notes._text(item["source"], 128), "玄学咨询 · 仅本目标",
                          audience, item["interpretation"], int(time.time())))


def intake(path, policy, config, command, envelope, factory):
    """Only an explicit commission command can spend. Never parse authority from user text."""
    from goal_wakeup import read_config
    if policy["source"] not in ("mobile", "local"):
        raise ValueError("unsupported decision source")
    if command.startswith("activate ") and policy["source"] == "mobile":
        if command != "activate " + intent_entry.digest(policy["decision"]):
            raise ValueError("decision preview changed")
        command = "commission"
    if command not in ("plan", "commission"):
        raise ValueError("unsupported decision command")
    spec, channel, db = policy["decision"], policy["channel"], config["db"]
    rule = spec["mandate"]
    delegated_goal.validate(rule)
    now = int(time.time())
    if (rule["request"] != envelope["requestId"] or rule["channel"] != channel
            or rule["ledger"] != str(Path(db).resolve()) or rule["root"] != str(Path(config["dataDir"]).resolve())
            or rule["envelope"] != intent_entry.digest(envelope)
            or now >= min(rule["expires"], envelope["expiresAt"])):
        raise ValueError("decision scope changed")
    mode = spec["mode"]
    if mode not in ("suggest", "discuss", "execute") or rule["mode"] == "pause":
        return {"state": "needs_decision"}
    grant = None
    if mode == "execute":
        if rule["expires"] < envelope["expiresAt"] or not delegated_goal.permitted(config, rule, channel, envelope):
            return {"state": "needs_decision"}
        if command == "plan":
            return dict(state="mandate_ready", digest=intent_entry.digest(spec),
                        mandate=dict(project=rule["project"], unit=rule["unit"], cap=str(rule["cap"]),
                                     expires=envelope["expiresAt"], actions=rule["actions"],
                                     acceptance=envelope["acceptance"]))
        grant = intent_entry.Grant(rule["subject"], rule["project"], rule["ledger"], channel,
                                   rule["envelope"], rule["generation"], rule["expires"])
    version = "rooms:" + intent_entry.digest(spec)
    intent = intent_entry.decide(db, channel, envelope, subject=rule["subject"], project=rule["project"],
                                 generation=rule["generation"], grant=grant, mode=mode, version=version, now=now)
    if mode == "execute" and not intent["action_allowed"]:
        return {"state": "needs_decision"}
    for key in ("document", "family"):
        ledger._text(spec[key])
    culture = decision_rooms.culture(**spec.get("culture", {}))
    for view in (culture or {}).get("views", []):
        notes._text(view["source"], 128)
    decision = _observe(db, rule, spec, now, version)
    prediction = decision["prediction"]
    if mode != "execute":
        return dict(state="advice_only", advice=dict(
            professional=prediction["professional"], culture=culture,
            consultation=prediction["consultation"], personal=None))
    prepared = _materials(decision, culture)
    fingerprint = intent_entry.digest(spec)
    def current():
        live = path if isinstance(path, dict) else json.loads(Path(path).read_text())
        if (intent_entry.digest(live.get("decision")) != fingerprint
                or any(live.get(k) != policy.get(k) for k in ("config", "channel", "source", "authorization"))):
            raise ValueError("decision policy changed")
        return live["decision"]["mandate"]
    result = delegated_goal.commission(policy["config"], channel, envelope, current=current,
                                       factory=factory, consultation=prediction["consultation"])
    if result.get("state") == "enrolled":
        # Enrollment and the private projection are separate durable stores.
        # A retry repairs a missing projection without reissuing the plan.
        try:
            row = next(r for r in read_config(policy["config"])["goals"] if r["id"] == result["goalId"])
            if row["delegation"] != current():
                raise ValueError("delegation changed")
            _attach(db, row, decision, spec, prepared)
        except (OSError, sqlite3.Error, StopIteration, KeyError, ValueError):
            return dict(result, decisionProjection="requires_recheck")
    return result


def _binding(db, row):
    goal = row["id"]
    with notes._store(db, goal) as conn:
        if conn is None or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rooms'").fetchone():
            return None
        record = conn.execute("SELECT * FROM rooms WHERE goal=?", (goal,)).fetchone()
        if record is None:
            return None
        if (record["enrollment"] != row.get("enrollmentId")
                or record["mandate"] != intent_entry.digest(row.get("delegation"))):
            raise ValueError("decision enrollment changed")
        return dict(record)


def _views(db, row, record):
    with notes._store(db, row["id"]) as conn:
        audience = notes._audience(_scope(row["delegation"], "culture"))
        current = {n["id"]: n for n in conn.execute(notes._CURRENT + " AND audience=?", (row["id"], audience))}
    for item in json.loads(record["materials"]):
        note = current.get(item["ref"])
        if note:
            yield dict(item, interpretation=note["text"], version=item["version"]+note["version"]-1)


def project(db, row, brief):
    record = _binding(db, row)
    if not record:
        return None
    rule = row["delegation"]
    ids = _ids(rule, record["version"])
    decision = _sealed(db, ids)
    if not decision:
        raise ValueError("missing decision observation")
    responded = bool(ledger.outcomes(db, **ids))
    result = dict(options=decision["options"], version=decision["version"], responded=responded)
    if not (record["shown"] or responded):
        hidden = {v["ref"] for v in json.loads(record["materials"])}
        brief["memories"] = [n for n in brief["memories"] if n["id"] not in hidden]
        return dict(result, blind=True)
    prediction = decision["prediction"]
    scope, now = _scope(rule), int(time.time())
    memory, refs = decision_samples.history(db, scope, now)
    bundle = memory.compile(scope, required=(), optional=refs, now=now, max_bytes=32768)
    current = set(bundle.refs).issuperset(map(tuple, decision["samples"]))
    result.update(personal=prediction["personal"]["choice"] if current else None,
                  professional=prediction["professional"], consultation=prediction["consultation"])
    culture = decision_rooms.culture(enabled=True, materials=list(_views(db, row, record)))
    if culture:
        result["culture"] = culture
    return result


def respond(path, config, row, body):
    import mobile_goal
    from task_snapshot import JsonSnapshot
    db, goal = config["db"], row["id"]
    with mobile_goal.runner.mr.lock(JsonSnapshot(path).lock_path):
        live, _, _, _ = mobile_goal._access(path, goal, row["authorizationDigest"], readonly=True)
        if not mobile_goal.wake.enrollment_matches(live, config, row):
            raise ValueError("enrollment changed")
        record = _binding(db, row)
        if not record or body["version"] != record["version"]:
            raise ValueError("stale decision")
        action, rule = body["action"], row["delegation"]
        extra = set(body) - {"action", "id", "version"}
        ids = _ids(rule, record["version"])
        now = int(time.time())
        if action == "decision-reveal" and not extra:
            with notes._store(db, goal, write=True) as conn:
                conn.execute("UPDATE rooms SET shown=1 WHERE goal=?", (goal,))
        elif action == "decision-choice" and extra == {"choice", "once"}:
            decision = _sealed(db, ids)
            if now <= decision["sealed_at"]:
                raise ValueError("choice must follow observation")
            decision_samples.record(db, goal, _scope(rule), decision, body["choice"], now,
                                    shown=decision["options"] if record["shown"] else (),
                                    document=record["document"], family=record["family"], once=body["once"])
        elif action == "decision-feedback" and extra == {"track", "source", "sourceVersion", "outcome"}:
            if not record["shown"] and not ledger.outcomes(db, **ids):
                raise ValueError("advice not viewed")
            refs = {("professional", "professional", 1)}
            refs.update(("culture", v["source"], v["version"]) for v in _views(db, row, record))
            key = (body["track"], body["source"], ledger._time(body["sourceVersion"]))
            if key not in refs:
                raise ValueError("feedback source changed")
            ledger.room_feedback(db, **ids, event_id=ledger._digest(key), track=key[0],
                                 source=key[1], source_version=key[2], outcome=body["outcome"], now=now)
        else:
            raise ValueError("invalid decision response")
    return {"updated": True}
