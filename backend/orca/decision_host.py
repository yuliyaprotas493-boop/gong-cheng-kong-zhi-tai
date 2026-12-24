"""Host-only decision intake, private enrollment and authenticated owner responses."""
import json
import owner_session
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
        candidates=candidates, weights=spec["weights"], budget=budget, safety=spec.get("safety"),
        groups=decision_samples.group_ids(rule["request"], spec["document"], spec["family"]),
        inquiry=inquiry, opinions=opinions, independent_of=spec.get("independentOf", []),
        authorized=consult, planned=0, changes_action=spec.get("changesAction") is True)


def _materials(decision, culture):
    materials = []
    for view in (culture or {}).get("views", []):
        ref = ledger._digest("culture", decision["key"], view["source"], view["version"])
        materials.append(dict(view, ref=ref))
    index = [{k: v for k, v in item.items() if k != "interpretation"} for item in materials]
    return materials, ledger._json(index)


def _attach(db, row, decision, spec, prepared, path):
    materials, index = prepared
    goal, rule = row["id"], row["delegation"]
    audience = notes._audience(_scope(rule, "culture"))
    fields = (goal, row["enrollmentId"], intent_entry.digest(rule), decision["version"],
              ledger._text(spec["document"]), ledger._text(spec["family"]), index)
    with notes._store(db, goal, write=True, create=True) as conn:
        conn.execute(_SCHEMA)
        from decision_culture import bind_source
        bind_source(conn, goal, rule, path, materials)
        old = conn.execute("SELECT * FROM rooms WHERE goal=?", (goal,)).fetchone()
        if old:
            if tuple(old)[2:-1] != fields[2:]:
                raise ValueError("decision enrollment changed")
            if old["enrollment"] != row["enrollmentId"]:
                # The original observation, exposure, corrections and tombstones
                # all survive. Never move a room back to a superseded enrollment.
                conn.execute("""CREATE TABLE IF NOT EXISTS retired_rooms(
                    goal TEXT NOT NULL, enrollment TEXT NOT NULL,
                    PRIMARY KEY(goal,enrollment)) STRICT""")
                if conn.execute("SELECT 1 FROM retired_rooms WHERE goal=? AND enrollment=?",
                                (goal, row["enrollmentId"])).fetchone():
                    raise ValueError("retired enrollment")
                conn.execute("INSERT INTO retired_rooms VALUES(?,?)", (goal, old["enrollment"]))
                conn.execute("UPDATE rooms SET enrollment=? WHERE goal=?", (row["enrollmentId"], goal))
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
    import mobile_goal
    from task_snapshot import JsonSnapshot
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
    if "materialLease" in rule:
        raise ValueError("material lease must come from live host")
    now = int(time.time())
    if (rule["request"] != envelope["requestId"] or rule["channel"] != channel
            or rule["ledger"] != str(Path(db).resolve()) or rule["root"] != str(Path(config["dataDir"]).resolve())
            or rule["envelope"] != intent_entry.digest(envelope)
            or now >= min(rule["expires"], envelope["expiresAt"])):
        raise ValueError("decision scope changed")
    mode = spec["mode"]
    if mode not in ("suggest", "discuss", "execute") or rule["mode"] == "pause":
        return {"state": "needs_decision"}
    from decision_culture import require_separate_evidence
    require_separate_evidence(spec)
    grant = None
    if mode == "execute":
        if envelope.get("contextFiles"):
            from delegated_materials import prepare
            rule = dict(rule, materialLease=prepare(path, policy, config, envelope, rule))
        if rule["expires"] < envelope["expiresAt"] or not delegated_goal.permitted(config, rule, channel, envelope):
            return {"state": "needs_decision"}
        if command == "plan":
            return dict(state="mandate_ready", digest=intent_entry.digest(spec),
                        mandate=dict(project=rule["project"], unit=rule["unit"], cap=str(rule["cap"]),
                                     repairLimit=rule.get("repairLimit", 0),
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
        ledger.advice_seen(db, **_ids(rule, version), mark=True)
        from decision_culture import current_suggestions
        culture = current_suggestions(config, rule, culture, path=path, mode=mode, config_path=policy["config"])
        professional, consultation = decision_rooms.display_prediction(prediction)
        return dict(state="advice_only", advice=dict(
            professional=professional, culture=culture, consultation=consultation, personal=None))
    prepared = _materials(decision, culture)
    fingerprint = intent_entry.digest(spec)
    def current():
        live = path if isinstance(path, dict) else owner_session.read_policy(path)
        if (intent_entry.digest(live.get("decision")) != fingerprint
                or any(live.get(k) != policy.get(k) for k in ("config", "channel", "source", "authorization"))):
            raise ValueError("decision policy changed")
        return rule
    consultation = decision_rooms.bind_question(prediction["consultation"], spec["context"])
    result = delegated_goal.commission(policy["config"], channel, envelope, current=current,
                                       factory=factory, consultation=consultation)
    if result.get("state") == "enrolled":
        # Enrollment and the private projection are separate durable stores.
        # A retry repairs a missing projection without reissuing the plan.
        try:
            wake = policy["config"]
            with mobile_goal.runner.mr.lock(JsonSnapshot(wake).lock_path):
                row = next(r for r in mobile_goal.wake.read_config(wake)["goals"] if r["id"] == result["goalId"])
                live, _, _, _ = mobile_goal._access(wake, row["id"], row["authorizationDigest"], readonly=True)
                if (not mobile_goal.wake.enrollment_matches(live, config, row)
                        or row["delegation"] != current()):
                    raise ValueError("delegation changed")
                _attach(db, row, decision, spec, prepared, path)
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
        # Older clients already hold the original sealed version. Rotate
        # their response token on re-enrollment without re-keying the ledger.
        token = record["version"]
        if (conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retired_rooms'").fetchone()
                and conn.execute("SELECT 1 FROM retired_rooms WHERE goal=?", (goal,)).fetchone()):
            token = "rooms:" + ledger._digest(token, goal, record["enrollment"])
        return dict(record, response_token=token)


def _advice(db, row, record):
    """Share the visibility check across reads, feedback and cultural corrections."""
    rule = row["delegation"]
    ids = _ids(rule, record["version"])
    decision = _sealed(db, ids)
    if not decision:
        raise ValueError("missing decision observation")
    state = decision_samples.response_state(db, row["id"], _scope(rule), decision,
                                            document=record["document"], family=record["family"])
    responded = state in ("once", "project", "withdrawn")
    visible = bool(record["shown"] or responded or ledger.advice_seen(db, **ids))
    return decision, state, responded, visible


def project(db, row, brief, steps=(), *, config_path):
    from decision_culture import views, filter_notes
    record = _binding(db, row)
    if not record:
        return None
    rule = row["delegation"]
    decision, state, responded, visible = _advice(db, row, record)
    result = dict(options=decision["options"], version=record["response_token"],
                  responseState=state, responded=responded)
    materials = list(views(db, row, record, config_path=config_path)) if visible else []
    brief["memories"] = filter_notes(brief["memories"], record, materials, allow_withdraw=True)
    if not visible:
        return dict(result, blind=True)
    prediction = decision["prediction"]
    scope, now = _scope(rule), int(time.time())
    memory, refs = decision_samples.history(db, scope, now)
    bundle = memory.compile(scope, required=(), optional=refs, now=now, max_bytes=32768)
    current = set(bundle.refs).issuperset(map(tuple, decision["samples"]))
    professional, consultation = decision_rooms.display_prediction(prediction, steps)
    result.update(personal=prediction["personal"]["choice"] if current else None,
                  professional=professional, consultation=consultation)
    culture = decision_rooms.culture(enabled=True, materials=materials)
    if culture:
        result["culture"] = culture
    return result


def respond(path, config, row, body):
    import mobile_goal
    from task_snapshot import JsonSnapshot
    db, goal = config["db"], row["id"]
    if body["action"] == "decision-choice":
        # The comparison uses integer seconds. Wait outside the enrollment
        # lock, then revalidate authority and the sealed version in full.
        pre = _binding(db, row)
        if pre and pre["response_token"] == body.get("version"):
            obs = _sealed(db, _ids(row["delegation"], pre["version"]))
            wait = obs["sealed_at"] + 1 - time.time() if obs else 0
            if 0 < wait <= 1:
                time.sleep(wait)
    with mobile_goal.runner.mr.lock(JsonSnapshot(path).lock_path):
        live, _, _, _ = mobile_goal._access(path, goal, row["authorizationDigest"], readonly=True)
        if not mobile_goal.wake.enrollment_matches(live, config, row):
            raise ValueError("enrollment changed")
        record = _binding(db, row)
        if not record or body["version"] != record["response_token"]:
            raise ValueError("stale decision")
        action, rule = body["action"], row["delegation"]
        extra = set(body) - {"action", "id", "version"}
        ids = _ids(rule, record["version"])
        now = int(time.time())
        updated = True
        if action == "decision-reveal" and not extra:
            ledger.advice_seen(db, **ids, mark=True)
            with notes._store(db, goal, write=True) as conn:
                conn.execute("UPDATE rooms SET shown=1 WHERE goal=?", (goal,))
        elif action == "decision-recover" and not extra:
            updated = decision_samples.recover(db, goal, _scope(rule), _sealed(db, ids), now,
                                               document=record["document"], family=record["family"])
        elif action == "decision-choice" and extra == {"choice", "once"}:
            decision = _sealed(db, ids)
            if now <= decision["sealed_at"]:
                raise ValueError("choice must follow observation")
            shown = decision["options"] if record["shown"] or ledger.advice_seen(db, **ids) else ()
            # A retry after revealing the advice has the same original exposure.
            previous = decision_samples._event(db, goal, _scope(rule), decision, record["document"], record["family"])
            if previous is not None:
                shown = previous["shown"]
            updated = decision_samples.record(db, goal, _scope(rule), decision, body["choice"], now,
                                              shown=shown, document=record["document"],
                                              family=record["family"], once=body["once"])
        elif action == "decision-feedback" and extra == {"track", "source", "sourceVersion", "outcome"}:
            from decision_culture import views
            decision, _, _, visible = _advice(db, row, record)
            if not visible:
                raise ValueError("advice not viewed")
            materials = views(db, row, record, config_path=str(Path(path).resolve()))
            refs = {("culture", v["source"], v["version"]) for v in materials}
            if decision_rooms.display_prediction(decision["prediction"])[0]["recommendation"]:
                refs.add(("professional", "professional", 1))
            key = (body["track"], body["source"], ledger._time(body["sourceVersion"]))
            if key not in refs:
                raise ValueError("feedback source changed")
            updated = ledger.room_feedback(db, **ids, event_id=ledger._digest(key), track=key[0],
                                           source=key[1], source_version=key[2], outcome=body["outcome"], now=now)
        else:
            raise ValueError("invalid decision response")
    return {"updated": updated}
