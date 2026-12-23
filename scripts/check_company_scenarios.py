#!/usr/bin/env python3
"""Five offline gates. Only synthetic inputs in disposable private directories."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from unittest.mock import patch

ORCA = Path(__file__).resolve().parents[1] / "backend" / "orca"
sys.path.insert(0, str(ORCA))
if __package__:
    from . import company_scenario_extra as extra
else:
    import company_scenario_extra as extra
import decision_tradeoff as trade
import engineering_artifact as artifact
import engineering_worktree as worktree
import goal_runner
import goal_wakeup
import owner_memory
from outbox import Outbox
from scoped_memory import Scope, ScopedMemory
from test_goal_runner import GoalRunnerTests


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


# Only these fixed, byte-checked local samples may run, never arbitrary model output.
OLD = """import sys
total = 0
for value in sys.argv[1:]:
    total += int(value)
print(total)
"""
NEW = """import sys

def total(values):
    return sum(map(int, values))

if __name__ == "__main__":
    print(total(sys.argv[1:]))
"""
CASES = [((), "0"), (("13", "-5", "7"), "15"), (("0", "0"), "0"), (("-7",), "-7")]


def exercise(path, expected):
    require(path.is_file() and not path.is_symlink() and path.read_bytes() == expected.encode(),
            "unexpected executable")
    results = []
    for args, answer in CASES:
        run = subprocess.run([sys.executable, "-I", "-B", str(path), *args],
                             capture_output=True, text=True, timeout=5, cwd=path.parent, check=True)
        require(run.stdout == answer+"\n" and not run.stderr, "incorrect application output")
        results.append(run.stdout.strip())
    return results


def engineering(refactor):
    runner = GoalRunnerTests()
    try:
        runner.setUp()
        return deliver(runner, refactor)
    finally:
        require(runner.doCleanups(), "temporary runner cleanup failed")


def deliver(runner, refactor):
    repo = runner.root / "repo"
    repo.mkdir()
    def git(*args):
        env = dict(PATH=os.environ["PATH"], HOME=str(repo), GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null",
                                        "-c", "user.name=Scenario", "-c", "user.email=test@example.invalid",
                                        *args], text=True, cwd=repo, env=env, timeout=10).strip()

    git("init", "-q")
    original = repo / "total.py"
    baseline = []
    if refactor:
        original.write_text(OLD)
        baseline = exercise(original, OLD)
        git("add", "total.py")
    git("commit", "-qm", "offline base", "--allow-empty")
    base = git("rev-parse", "HEAD")
    objective = "将求和脚本提取为函数并保持命令行行为" if refactor else "从空仓库创建整数求和命令行应用"
    runner.contract.update(originalInput=objective, objective=objective, boundaries="仅交付 total.py，不发布",
                           acceptance="核对空输入、正负混合、零值与负值", steps=runner.contract["steps"][:1])
    runner.contract["steps"][0]["instruction"] = objective
    root = runner.create()
    output = json.dumps({"baseCommit":base, "changes":[{"path":"total.py", "content":NEW,
                        "beforeSha256":artifact.sha(OLD.encode()) if refactor else None}]})

    def factory(source, cwd):
        client = runner.factory(source, cwd)
        call = client.call
        def respond(method, params, timeout):
            reply = call(method, params, timeout)
            if method == "session/prompt":
                client.text_parts = [output]
            return reply
        client.call = respond
        return client

    goal_runner.tick(runner.db, runner.root, runner.id, factory=factory)
    require(len(runner.prompts()) == 1 and runner.prompts()[0]["goal"]["originalInput"] == objective,
            "goal did not reach simulated provider exactly once")
    runner.approve("a")
    phase = runner.tick()["phase"]
    require(phase == "waiting_user_acceptance", "unexpected acceptance state")
    policy = dict(taskId=runner.ids["a"], planDigest=root["goalContract"]["digest"], baseCommit=base,
                  repo=str(repo), destination=str(runner.root / "delivery"), allowedPaths=["total.py"])
    row = dict(id=runner.id, authorizationDigest=goal_wakeup.authorization_digest(runner.db, root),
               autoReview=False, repairLimit=0, engineering=policy)
    path = runner.root / "autorun.json"
    path.write_text(json.dumps(dict(version=1, db=str(runner.db), dataDir=str(runner.root), goals=[row])))
    with patch.object(goal_runner, "tick", side_effect=AssertionError("unexpected model dispatch")):
        require(goal_wakeup.cycle(path)["state"] == "action_processed", "engineering delivery blocked")
    require(len(runner.prompts()) == 1, "duplicate model dispatch")
    proof = runner.task("a")["engineeringDelivery"]
    require(proof["patchApplyVerified"] is True and proof["published"] is False, "invalid delivery evidence")
    candidate = worktree.manage(path, runner.id, proof["deliveryId"], "create")
    require(candidate["candidateIntact"], "candidate differs from delivery")
    results = exercise(Path(candidate["path"]) / "total.py", NEW)
    require(not refactor or baseline == results, "refactor regression")
    require(git("status", "--porcelain") == "" and git("rev-parse", "HEAD") == base, "base changed")
    counters = extra.revision(repo, base, output) if refactor else {}
    measured = ["goal_runner", "engineeringDelivery", "Git worktree", "Python CLI"]
    if refactor:
        measured.extend(["Git preimage", "plan revision", "dependency receipt"])
    return dict(**counters, measured=measured,
                simulated=["model output", "review approval"]+(["authorization expiry clock"] if refactor else []), phase=phase, deliveryId=proof["deliveryId"],
                patchSha256=proof["patchSha256"], baseCases=len(baseline), candidateCases=len(results),
                outputs=results, published=proof["published"])


def business():
    def option(name, short, long, veto=None):
        return trade.Candidate(name, short, long, True, ("模拟经营预测",), "预测失准", "季度复核", veto=veto)
    options = [option("短期促销", 90, 40), option("客户留存", 50, 80), option("超预算投放", 100, 100, "超预算")]
    swing = trade.compare(options, (2000, 8000))
    stable = trade.compare(options, (6500, 8000))
    require(swing["recommendation"] is None and swing["crossover"] == "1/2"
            and swing["reason"] == "sensitive", "ambiguous tradeoff was resolved")
    require(stable["recommendation"] == "客户留存" and stable["excluded"] == ["超预算投放"],
            "budget veto or long-term ranking failed")
    return dict(**extra.opinions(), measured=["decision_tradeoff.compare", "decision rooms", "culture withdrawal"],
                simulated=["scores", "budget veto", "owner choice", "model output", "culture material"],
                crossover=swing["crossover"], uncertain=swing["reason"], choice=stable["recommendation"],
                excluded=stable["excluded"])


def isolation():
    with tempfile.TemporaryDirectory() as directory:
        db = Path(directory)/"ledger"
        memory = ScopedMemory()
        scopes = [Scope("owner", p, "zhongshu.1", "decision", 1, "personal") for p in ("a", "b")]
        now = int(time.time())
        for scope in scopes:
            memory.grant(scope, expires_at=now+3600)
            owner_memory.import_item(db, scope.project, "same", source="本人确认", scope="偏好",
                                     text="项目"+scope.project, authorized=True, audience=scope)
        def recall(goal, scope):
            return owner_memory.recall(db, goal, memory=memory, scope=scope, now=int(time.time()),
                                       required=("same",)).model_input
        for own, foreign in (scopes, scopes[::-1]):
            require(recall(own.project, own) == "项目"+own.project, "wrong project memory")
            try:
                recall(own.project, foreign)
            except ValueError as error:
                require(str(error) == "required original unavailable", "unexpected recall error")
            else:
                raise AssertionError("cross-project disclosure")
        memory.revoke(scopes[0])
        try:
            recall("a", scopes[0])
        except PermissionError:
            require(recall("b", scopes[1]) == "项目b", "revocation leaked across projects")
        else:
            raise AssertionError("stale access after revocation")
        return dict(**extra.competition(), measured=["owner_memory", "ScopedMemory", "Rust project order", "SQLite reservations"],
                    simulated=["personal preferences", "model output", "free route quotes"],
                    projects=2, deniedCrossReads=2, revocationIsolated=True)


def recovery():
    # No external address. Crash after one durable dispatch fence and one untouched claim.
    with tempfile.TemporaryDirectory() as directory:
        db = str(Path(directory)/"queue.sqlite")
        with closing(Outbox(db, now_fn=lambda:10)) as queue:
            retry, _ = queue.enqueue("one", idempotency_key="retry")
            unknown, _ = queue.enqueue("two", idempotency_key="unknown")
        child = """
import os, signal, socket, sys
sys.path.insert(0,sys.argv[1])
from outbox import Outbox
queue = Outbox(sys.argv[2], now_fn=lambda:11, lease_seconds=5)
retry, unknown = queue.claim("worker", limit=2)
sender, receiver = socket.socketpair()
receiver.close()
if not queue.begin_dispatch(unknown.id, unknown.lease_token):
    raise RuntimeError("missing dispatch fence")
try:
    sender.sendall(unknown.payload.encode())
except BrokenPipeError:
    os.kill(os.getpid(), signal.SIGKILL)
"""
        result = subprocess.run([sys.executable, "-I", "-B", "-c", child, str(ORCA), db],
                                cwd=directory, timeout=10)
        require(result.returncode == -signal.SIGKILL, "worker did not crash after stream disconnect")
        clock = [20]
        with closing(Outbox(db, now_fn=lambda:clock[0])) as queue:
            require(queue.get(retry.id).state == queue.get(unknown.id).state == "sending",
                    "interrupted state not durable")
            reclaimed = queue.reclaim_expired()
            require(reclaimed == dict(reclaimed=2, to_dead=1, to_failed=1), "unsafe recovery")
            require(queue.get(unknown.id).state == "dead" and queue.requeue_dead() == 0,
                    "uncertain delivery became retryable")
            require(queue.claim("early") == [], "backoff bypassed")
            clock[0] = 30
            message, = queue.claim("replacement")
            require(message.id == retry.id and queue.begin_dispatch(message.id, message.lease_token),
                    "wrong message reclaimed")
            sender, receiver = socket.socketpair()
            with sender, receiver:
                sender.settimeout(2)
                receiver.settimeout(2)
                sender.sendall(message.payload.encode())
                require(receiver.recv(32) == b"one", "wrong receiver payload")
                receiver.sendall(b"ACK")
                require(sender.recv(32) == b"ACK" and queue.ack(message.id, message.lease_token),
                        "delivery not acknowledged")
        with closing(Outbox(db, now_fn=lambda:100)) as queue:
            same, created = queue.enqueue("one", idempotency_key="retry")
            require(not created and same.id == retry.id and same.state == "delivered", "duplicate delivery")
            require(not queue.claim("restart") and queue.get(unknown.id).state == "dead",
                    "unknown outcome replayed")
            return dict(**extra.reroute(), measured=["quota routing", "budget stop", "socketpair disconnect", "SIGKILL", "SQLite outbox", "local ACK"],
                        simulated=["lease clock", "local recipient", "provider quota and response", "free route quotes"], reclaimed=reclaimed,
                        delivered=same.state, uncertain=queue.get(unknown.id).state, replayed=False)


EXPECTED = frozenset(("create_app", "refactor", "business", "isolation", "recovery"))
SCENARIOS = {"create_app": lambda:engineering(False), "refactor": lambda:engineering(True),
             "business": business, "isolation": isolation, "recovery": recovery}


def run():
    results = {}
    for name, scenario in SCENARIOS.items():
        start = time.monotonic()
        try:
            evidence = scenario()
            require(evidence.get("measured") and evidence.get("simulated"), "scenario missing evidence")
            evidence = dict(ok=True, **evidence)
        except Exception as error:
            evidence = dict(ok=False, error=type(error).__name__, detail=str(error)[:240])
        results[name] = dict(evidence, elapsedMs=round((time.monotonic()-start)*1000, 2))
    return dict(schema="company-scenarios/v1", offline=True, ok=results.keys()==EXPECTED and
                all(item["ok"] for item in results.values()), scenarios=results)


if __name__ == "__main__":
    report = run()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["ok"] else 1)
