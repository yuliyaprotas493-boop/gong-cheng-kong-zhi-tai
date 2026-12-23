#!/usr/bin/env python3
"""One isolated B1–B7 delegated project. Fake ACP, real loopback AG-UI and simulated invoices."""
from dataclasses import asdict
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import time
from unittest.mock import patch

ORCA = Path(__file__).resolve().parents[1] / "backend" / "orca"
BING_CONTEXT_MARKER = "PRIVATE_BING_CONTEXT"
TARGET = "PRIVATE_TARGET_BRIEF"
ADVICE = "ONLY_IN_TARGET_RECEIPT"
PRIVATE = ("文化注解", "传统资料", "干净重建", "复用缓存", "PRIVATE_RISK")


class CheckFailed(Exception):
    pass


def require(value, code):
    if not value:
        raise CheckFailed(code)


def clean(value, private, code):
    content = json.dumps(value, ensure_ascii=False)
    require(not any(x in content for x in private), code)


class Advisor(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        if self.path != "/advice" or not 0 < size <= 65536 or "Authorization" in self.headers:
            self.send_error(400)
            return
        packet = json.loads(self.rfile.read(size))
        self.server.calls.append(packet)
        ids = {key: packet[key] for key in ("threadId", "runId")}
        events = [dict(type="RUN_STARTED", **ids, metadata={"model": "writer"}),
                  dict(type="TEXT_MESSAGE_CHUNK", messageId="only", delta=ADVICE),
                  dict(type="RUN_FINISHED", **ids)]
        body = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def settle(root):
    import spend_account as account
    from channels.goal_contract import digest
    pending = account.status(root, pending=100)["pending"]
    for row in pending:
        name = row["invocation"]
        account.settle(root, name, 1, digest(["synthetic invoice", name]))
    return len(pending)


def handoff(case, home, status):
    import model_resources as mr
    import resource_config as cfg
    import spend_account as account
    import organization_handoff as bridge
    import test_model_resources as models
    from channel_tasks import ChannelTasks

    target, control = home / "target", home / "control"
    for folder in (target, control):
        folder.mkdir(mode=0o700)
    db = target / "tasks.json"
    seat = "li_ritual.1"
    ChannelTasks(db).create_channel("independent", "muse.1", instructions=TARGET, members=[seat], channel_id="other")
    source = ChannelTasks(case.db)
    goal = source.get_task(case.goal)["goalContract"]
    dep = source.get_task(goal["stepIds"]["a"])
    proof = dep["textExecution"]["outputDigest"]
    rule = case.row["delegation"]
    grant = bridge.Grant(
        bridge.Endpoint(rule["subject"], rule["project"], str(case.db), str(case.root), "oc/model"),
        bridge.Endpoint("乙", "独立建议", str(db), str(target), "writer"),
        case.goal, "b", status["planSnapshot"], rule["generation"], int(time.time())+60,
        evidence=(("a", proof),), enrollment_id=case.row["enrollmentId"])
    mr.atomic_json(control / "grant.json", asdict(grant))
    routes = target / "routes.json"

    def invoke(action, *, denied=False):
        command = [sys.executable, "-B", str(ORCA / "handoff_session.py"), action, str(control),
                   "--channel", "other", "--seat", seat]
        proc = subprocess.run(command, cwd=ORCA, timeout=20, capture_output=True)
        if denied:
            require(proc.returncode == 1 and not proc.stdout
                    and json.loads(proc.stderr) == {"error": "handoff_not_confirmed"}, "handoff_fail_closed")
            return
        require(proc.returncode == 0, "handoff_" + action)
        return json.loads(proc.stdout)

    with HTTPServer(("127.0.0.1", 0), Advisor) as server:
        server.calls = []
        url = f"http://127.0.0.1:{server.server_port}/advice"
        mr.atomic_json(routes, dict(agent=dict(url=url, model="writer", funding="free", reportsModel=True)))
        with patch.dict(os.environ, CONSOLE_AG_UI_ROUTES_FILE=str(routes)):
            route = models.policy("agent", "ag-ui", "pool", "writer", order=["default"])
            rev = cfg.change(target, mr, cfg.snapshot(target, mr)[3], sources=dict(version=1, sources=[route]))
            cfg.change(target, mr, rev, seat=seat,
                       bindings=[models.binding("agent", "ag-ui", "writer", "default", "default")])
            book = dict(unit="CNY", capMicros=20, routes=[
                dict(sourceId="agent", model="writer", funding="free", reserveMicros=10)],
                scopeLimits=dict(version=1, requests=[dict(**invoke("scope"), capMicros=10, maxCalls=1)]))
            account.configure(target, book, expected_revision=0)
            mr.atomic_json(target / "handoff-permit.json", invoke("describe"))
            before = case.db.read_bytes(), db.read_bytes(), account.status(case.root)
            thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                # A completed task row alone cannot authorize release to a new environment.
                run = dep["textExecution"]
                for marker in (run, run["autoReview"]):
                    path = case.root / "resource-receipts" / (marker["invocation"] + ".json")
                    saved = path.read_bytes()
                    try:
                        mr.atomic_json(path, dict(json.loads(saved), output="changed"))
                        invoke("run", denied=True)
                        require(not server.calls and not account.status(target)["heldMicros"], "unverified_release")
                    finally:
                        path.write_bytes(saved)
                first = invoke("run")
                require(first["state"] == "review_required" and first["advice"] == ADVICE, "target_result")
                require(invoke("run") == first and len(server.calls) == 1, "replay_sent")
            finally:
                server.shutdown()
                thread.join(2)
            require(not thread.is_alive(), "http_thread")
            require(before == (case.db.read_bytes(), db.read_bytes(), account.status(case.root)), "target_writeback")
            data = server.calls[0]
            require((data["tools"], data["context"], data["state"], data["forwardedProps"]) == ([], [], {}, {}),
                    "target_privileges")
            message, = data["messages"]
            body = json.loads(message["content"])
            require(set(data) == {"threadId", "runId", "state", "tools", "context", "forwardedProps", "messages"}
                    and set(body) == {"task", "purpose"} and message["role"] == "user", "message_scope")
            job = body["task"]
            require(set(job) == {"session", "version", "action", "instruction", "boundaries", "acceptance",
                                 "expires", "evidence"} and job["action"] == "document"
                    and job["instruction"] == case.steps[1]["instruction"] and job["expires"] == grant.expires
                    and job["boundaries"] == case.envelope["boundaries"]
                    and job["acceptance"] == case.envelope["acceptance"]
                    and job["evidence"] == [dict(text=dep["result"], digest=proof)], "dependency_scope")
            clean([job, data], (*PRIVATE, TARGET, BING_CONTEXT_MARKER, str(home), case.envelope["originalInput"]), "target_privacy")
            require(account.status(target)["heldMicros"] == 10 and settle(target) == 1, "target_hold")
            require(account.status(target)["spentMicros"] == 1, "target_cost")
            return dict(httpRequests=len(server.calls), replayRequests=len(server.calls)-1, deniedChanges=2,
                        directWriteback=False, transferredDependencies=len(job["evidence"]),
                        targetSettledMicros=account.status(target)["spentMicros"])


def enroll(c):
    import goal_intake
    import goal_web
    import goal_wakeup
    import intent_entry

    c.configure()
    files = {"bing.1/limited.txt": BING_CONTEXT_MARKER}
    c.policy["mobileFiles"] = list(files)
    c.envelope["contextFiles"] = files
    c.rule["envelope"] = intent_entry.digest(c.envelope)
    c.spec["safety"] = dict(source="PRIVATE_RISK", version=1, critical=False, mustEscalate=False, escalated=False)
    c.policy_path.touch(mode=0o600)
    c.policy_path.write_text(json.dumps(c.policy))
    text = json.dumps(dict(kind="orca.mobile-intake", version=1,
                           originalInput=c.envelope["originalInput"], files=files))
    dispatch = partial(goal_web.dispatch, c.path, c.policy_path)
    with patch.object(goal_intake, "process", partial(goal_intake.process, factory=c.factory)):
        preview = dispatch(dict(action="plan", text=text))
        require(preview["state"] == "mandate_ready" and not c.prompts()
                and not goal_wakeup.read_config(c.path)["goals"], "preview_side_effect")
        clean(preview, (*PRIVATE, BING_CONTEXT_MARKER), "preview_privacy")
        result = dispatch(dict(action="activate", text=text, digest=preview["digest"]))
    require(result["state"] == "enrolled" and len(c.prompts()) == 1, "confirmation")
    clean(c.prompts(), (*PRIVATE, BING_CONTEXT_MARKER), "planner_privacy")
    c.goal = result["goalId"]
    c.row, = goal_wakeup.read_config(c.path)["goals"]
    require("materialLease" in c.row["delegation"], "material_lease")
    rooms = c.api("detail")["brain"]["rooms"]
    c.version = rooms["version"]
    require(rooms["blind"], "not_blind")
    c.api("decision-choice", choice="干净重建", once=False)
    rooms = c.api("detail")["brain"]["rooms"]
    require(rooms["consultation"]["planned"] == 2 and rooms["culture"]["advisory_only"], "rooms")
    c.api("decision-feedback", track="culture", source="传统资料", sourceVersion=2, outcome="helpful")
    culture = next(item for item in c.api("memory-list")["memories"] if "options" not in item)
    c.api("memory-withdraw", ref=culture["id"], version=culture["version"])
    require("culture" not in c.api("detail")["brain"]["rooms"], "culture_withdrawal")


def run(case, home):
    import accepted_cost
    import decision_host
    import decision_samples
    import delegated_goal
    import goal_runner
    import goal_wakeup
    from channel_tasks import ChannelTasks
    from test_model_resources import Fake
    from test_goal_review import GoalReviewTests

    enroll(case)
    scope = decision_host._scope(case.rule)

    def cases():
        return decision_samples.cases(case.db, scope, int(time.time()))

    sample, = cases()
    require(sample.attributed and sample.assessed and sample.choice == "干净重建", "owner_sample")
    work = []
    case.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
    case.behaviors = {}

    def simulated(source, cwd):
        if source["id"] == "cx":
            return GoalReviewTests.factory(case, source, cwd)
        client = Fake(source)
        work.append(client)
        return client

    tick = partial(goal_runner.tick, factory=simulated)
    session, observed = None, []
    claim = goal_runner.leases_api.claim

    def capture(leases, graph, *args, **kwargs):
        result = claim(leases, graph, *args, **kwargs)
        observed.append(graph)
        return result

    with patch.object(goal_runner, "tick", tick), patch.object(goal_runner.leases_api, "claim", capture):
        for cycle in range(13):
            status = goal_runner.status(case.db, case.goal)
            states = {s["key"]: s["state"] for s in status["steps"]}
            if states["b"] == "ready" and session is None:
                session = handoff(case, home, status)
            if status["phase"] == "waiting_user_acceptance":
                break
            require(cycle < 12 and goal_wakeup.cycle(case.path)["state"] == "action_processed", "wakeup")
    require(session and len(work) == 4 and status["dispatchCount"] == 4, "source_dispatch")
    prompts = [(client.source["id"], json.loads(p["prompt"][0]["text"])) for client in work
               for method, p in client.calls if method == "session/prompt"]
    store = ChannelTasks(case.db)
    root = store.get_task(case.goal)
    authors = {step["instruction"]: step["seat"] for step in root["goalContract"]["contract"]["steps"]}
    protected = [p for _, p in prompts if BING_CONTEXT_MARKER in str(p)]
    require(len(prompts) == len(authors) == 4 and len(protected) == 2
            and {p["instruction"] for _, p in prompts} == set(authors), "construction_coverage")
    for source, prompt in prompts:
        allowed = authors[prompt["instruction"]] == "bing.1"
        require((BING_CONTEXT_MARKER in str(prompt)) == allowed and (not allowed or source == "oc")
                and prompt["goal"].get("contextFiles", {}) == ({"bing.1/limited.txt": BING_CONTEXT_MARKER} if allowed else {}),
                "scoped_material")
    reviews = [json.loads(p["prompt"][0]["text"]) for client in case.clients if client.source["id"] == "cx"
               for method, p in client.calls if method == "session/prompt"]
    require(len(reviews) == 4 and len(case.prompts()) == 5, "review_prompt_count")
    require(sorted(p["originalTask"]["instruction"] for p in reviews)
            == sorted(p["instruction"] for _, p in prompts), "review_prompt_coverage")
    for review in reviews:
        clean(review, (BING_CONTEXT_MARKER, "bing.1/limited.txt"), "review_scope")
        require("contextFiles" not in review["originalTask"]["goal"], "review_files")
    clean([prompts, case.prompts(), case.api("command", command="sync")], (*PRIVATE, ADVICE), "private_output")
    require(len(observed) == cycle and all(g.contract == root["goalContract"]["contract"]
            and {s for group in g.groups for s in group.steps} == set(states) for g in observed), "organization")
    groups = observed[0].groups
    proof = delegated_goal.evidence(goal_wakeup.read_config(case.path), case.row, root, readonly=True)
    items = proof["items"]
    require(proof["ready"] and len(items) == 4 and all(x["verified"] and x["authorFamily"] != x["reviewerFamily"]
            for x in items.values()) and items["opinion_0_a"]["authorFamily"] != items["opinion_0_b"]["authorFamily"],
            "independence")
    result = case.api("command", command="results")
    require(result["verified"] and len(result["checks"]) == 2 and all(x["verified"] for x in result["checks"]),
            "acceptance_mapping")
    case.api("command", command="accept " + result["token"] + " simulated local owner acceptance")
    signed = case.api("command", command="results")
    require(signed["verified"] and signed["acceptanceSnapshot"] == result["evidenceSnapshot"]
            and not signed["canAccept"], "historical_signoff")
    note, = case.api("memory-list")["memories"]
    case.api("memory-correct", ref=note["id"], version=note["version"], text="复用缓存")
    corrected, = cases()
    require(corrected.choice == "复用缓存" and corrected.event != sample.event, "correction")
    case.api("memory-withdraw", ref=note["id"], version=note["version"]+1)
    require(not cases() and not decision_samples.history(case.db, scope, int(time.time()))[1]
            and case.api("detail")["brain"]["rooms"]["responseState"] == "withdrawn", "withdrawal")
    clean(json.loads(case.db.read_bytes()), (*PRIVATE, ADVICE, TARGET), "ledger_privacy")
    pending = accepted_cost.report(case.path, "CNY")
    require(pending["pendingCount"] == 11 and pending["costPerAcceptedMicros"] is None, "pending_cost")
    require(settle(case.root) == 11, "source_settlement")
    report = accepted_cost.report(case.path, "CNY", cohort=pending["cohort"])
    stages = {k: v["settledCount"] for k, v in report["stages"].items()}
    require(report["accepted"] == 1 and report["costPerAcceptedMicros"] == "11"
            and stages == dict(plan=1, consult=2, construction=4, review=4), "source_cost")
    return dict(ok=True, simulated=True, mobileConfirmation=True, blindSamples=1, corrections=1, withdrawals=2,
                restrictedWorkerPrompts=len(protected), organizationGroups=len(groups), cycles=cycle, tasks=len(work),
                reviews=len(items), acceptanceChecks=len(result["checks"]), verifiedSignoffs=report["accepted"],
                privacyChecks=True, reviewPromptsChecked=len(reviews), handoff=session, sourceSettledMicros=report["settledMicros"],
                sourceStageCalls=stages, sourcePerAcceptedMicros=report["costPerAcceptedMicros"],
                includedRouteWarmups=2, unit=report["unit"], tokens=report["tokens"])


def main():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ORCA))
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "HOME": tmp, "TMPDIR": tmp, "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1"}, clear=True):
        with patch.object(tempfile, "tempdir", tmp):
            from test_real_councils import Councils
            case = Councils()
            try:
                case.setUp()
                return run(case, Path(tmp))
            finally:
                case.doCleanups()


if __name__ == "__main__":
    try:
        print(json.dumps(main(), sort_keys=True))
    except Exception as exc:
        print(json.dumps(dict(ok=False, reason=str(exc) if isinstance(exc, CheckFailed)
                              else type(exc).__name__)))
        sys.exit(1)
