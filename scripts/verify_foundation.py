#!/usr/bin/env python3
"""Repeat the Linux foundation acceptance suite without any live providers.

Default workload includes 16 local ACP subprocesses and two fresh-process
crash recoveries. --stress adds large resident payloads and longer ledgers.
Run from an installed checkout with the project's Rust, JS and browser tools.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from time import monotonic

if __package__:
    from .offline_processes import adopt_orphans, collect_orphans
else:
    from offline_processes import adopt_orphans, collect_orphans

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "backend/core-rust/Cargo.toml"
MATRICES = ("org", "resource-config", "model-resources", "goal-schedule-review",
            "goal-contract", "batch-check", "batch-goal-issue", "branch-attention",
            "route-attention", "receipt-recovery")
EXTRA_MATRICES = ("artifact-policy", "guard-evidence", "bot-quota", "issue-event", "channel-task",
                  "wake-dedup", "after-child-terminal", "goal-replan", "cost-amount", "context-guard",
                  "seat-selection", "seat-usage", "bot-continuity", "goal-projection", "issue-inbox-summary",
                  "public-model-candidate", "engineering-record", "rollover-note", "permission-selection",
                  "safe-path", "image-dimensions", "context-text", "session-id")


def isolated(root):
    """Use the installed toolchains, exclude provider and production settings."""
    home = root / "home"
    data = root / "data"
    for directory in (home, data):
        directory.mkdir(mode=0o700)
    env = {
        "PATH": os.environ.get("PATH", os.defpath), "HOME": str(home),
        "CARGO_HOME": os.environ.get("CARGO_HOME", str(Path.home() / ".cargo")),
        "RUSTUP_HOME": os.environ.get("RUSTUP_HOME", str(Path.home() / ".rustup")),
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "LC_ALL": "C.UTF-8", "NO_COLOR": "1",
        "CONSOLE_DATA_DIR": str(data), "CONSOLE_HOOK_INBOX": str(data / "hook-inbox"),
        "npm_config_offline": "true", "npm_config_audit": "false", "npm_config_fund": "false",
    }
    for key in ("CHROMIUM_PATH", "PLAYWRIGHT_BROWSERS_PATH", "RUSTUP_TOOLCHAIN"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def commands(stress, upgrade=False):
    py = sys.executable
    for op in ("build", "test"):
        yield "rust-" + op, ["cargo", op, "--release", "--offline", "--locked", "--manifest-path", MANIFEST]
    if upgrade:
        yield "origin-upgrade", [py, "scripts/check_goal_origin_upgrade.py"]
        yield "decision-upgrade", [py, "scripts/check_decision_upgrade.py"]
        yield "organization-upgrade", [py, "scripts/check_organization_upgrade.py"]
        yield "spend-upgrade", [py, "-IB", "scripts/check_spend_upgrade.py"]
    yield "rules", [py, "scripts/context_compiler.py", "check"]
    yield "push-scan-selftest", [py, "scripts/gate-push-scan.py", "--selftest"]
    yield "field-cases", [py, "scripts/test_field_cases.py", "-v"]
    yield "field-handoff", [py, "scripts/test_field_handoff.py", "-v"]
    yield "company-tests", [py, "scripts/test_company_scenarios.py", "-v"]
    yield "company-scenarios", [py, "scripts/check_company_scenarios.py"]
    yield "owner-journey", [py, "-IB", "scripts/check_owner_journey.py"]
    yield "decision-evidence", [py, "-m", "unittest", "discover", "-s", "backend/orca", "-p", "*_test.py", "-v"]
    yield "goal-chain", ["bash", "scripts/verify-goal-chain.sh"]
    yield "context", [py, "-m", "unittest", "backend.context_compiler.test_context_compiler",
                      "backend.context_compiler.test_dispatch_prompt_hook", "backend.evolution.test_evolution_wave3"]
    yield "dispatch", [py, "-m", "unittest", "discover", "-s", "backend/dispatch", "-p", "test_*.py"]
    for suite in ("trusted_verifier", "cutover3_gate_verifier", "cutover4_runners"):
        yield suite, [py, f"scripts/test_{suite}.py"]
    tests = sorted(str(p.relative_to(ROOT)) for p in (ROOT/"scripts").glob("test-*-ui.mjs"))
    tests.extend("scripts/test-" + part + ".mjs" for part in (
        "sse-refresh", "goal-spend", "web-distribution", "tasks-live-behavior"))
    yield "field-ui", ["node", "--test", "scripts/test-field-intent.mjs",
                       "src/c-stage/comparison/comparisonLogic.test.mjs",
                       "src/c-stage/graph/graphLogic.test.mjs", "src/c-stage/graph/fieldRender.test.mjs"]
    yield "field-copy", [py, "scripts/check_field_copy.py", "--browser"]
    yield "ui", ["node", "--test", *tests]
    yield "distribution", ["node", "scripts/verify-pages-build.mjs"]
    yield "goal-brief", [py, "scripts/test-goal-brief-browser.py"]
    yield "field-restart", [py, "scripts/test-field-restart.py"]
    yield "company-desk", [py, "scripts/test-company-desk-browser.py"]
    yield "owner-workspace", [py, "scripts/test-owner-workspace-browser.py"]
    for script in ("mobile-sse-refresh", "console-boot-browser"):
        yield script, [py, "scripts/test-" + script + ".py", "dist"]
    for task in ("test:institution-check", "check:evolution"):
        yield task.replace(":", "-"), ["npm", "run", task]
    for suite in (MATRICES + EXTRA_MATRICES if stress else MATRICES):
        name = "matrix-" + suite
        yield name, [py, "scripts/" + name + ".py", "--quick"]
    yield "acceptance-tests", [py, "scripts/test_verify_foundation.py"]
    yield "elastic-limits", [py, "scripts/check_elastic_limits.py"]
    yield "envelope", [py, "scripts/test_muse_memory_envelope.py"]
    yield "support-memory", [py, "scripts/benchmark_support_memory.py", "--as-mib", "96"]
    yield "idle", [py, "scripts/benchmark_organization_runtime.py", "--as-mib", "256", "--verify-idle"]
    for name, script in (("goal-status", "goal_status"), ("sse-replay", "replay"), ("short-goal", "goal_stream")):
        yield name, ["prlimit", "--as=268435456", py, f"scripts/benchmark_{script}.py",
                     *(["auto"] if name == "short-goal" else [])]
    for rows, limit in ([(8192, 128), (32768, 96)] if stress else [(8192, 128)]):
        for cut in ("normal", "receipts", "reviews"):
            args = [py, "scripts/benchmark_active_ledger.py", "--parallel-reviews",
                    "--history", str(rows), "--as-mib", str(limit)]
            if cut != "normal":
                args.append("--interrupt-after-" + cut)
            yield f"history-{rows}-{cut}", args
    trials = [(16, 8, 192)]
    if stress:
        trials.extend([(16, 256, 304), (20, 192, 240), (24, 160, 208), (32, 112, 160), (50, 64, 112)])
    for count, amount, reserve in trials:
        yield f"acp-{count}-{amount}", [
            py, "scripts/benchmark_muse_lanes.py", "--bounded-8g", "--shared-pool",
            "--lanes", str(count), "--touch-mib", str(amount), "--worker-mib", str(reserve)]

    yield "field-delivery", [py, "scripts/test-field-delivery.py"]


def require(condition, error):
    if not condition:
        raise ValueError(error)


_UNITTEST = {"field-cases", "field-handoff", "company-tests", "decision-evidence", "decision-upgrade", "organization-upgrade", "origin-upgrade", "goal-chain", "context", "dispatch", "trusted_verifier", "cutover3_gate_verifier",
             "cutover4_runners", "envelope", "acceptance-tests"}


def verify(name, log):
    if name in _UNITTEST:
        counts = re.findall(r"^Ran (\d+) tests? in ", log, re.MULTILINE)
        require(len(counts) == (3 if name == "goal-chain" else 1) and all(int(n) for n in counts),
                "missing Python test suite")
        require(len(re.findall(r"^OK$", log, re.MULTILINE)) == len(counts),
                "missing clean Python result or skipped tests")
        if name in ("field-cases", "field-handoff"):
            minimum = 9 if name == "field-cases" else 12
            require(int(counts[0]) >= minimum, "incomplete field suite")
        if name == "company-tests":
            expected = {"test_end_to_end", "test_partial_or_failed_cannot_pass", "test_changed_candidate_never_executes",
                        "test_project_monopoly_is_detected", "test_replay_regression_is_detected"}
            seen = re.findall(r"^(test_\w+) \([^)]*Scenarios\.[^)]+\) \.\.\. ok$", log, re.MULTILINE)
            require(expected <= set(seen) and len(seen) == len(set(seen)) == int(counts[0]), "incomplete company suite")
        if name == "decision-evidence":
            modules = {"decision_learning_test", "decision_observer_test", "decision_record_test", "delivery_evidence_test"}
            seen = re.findall(r"^test_\w+ \((\w+)\.[^)]+\) \.\.\. ok$", log, re.MULTILINE)
            require(modules <= set(seen) and len(seen) == int(counts[0]) >= 29,
                    "missing decision or delivery evidence suite")
        if name == "decision-upgrade":
            require(int(counts[0]) >= 2 and all("test_" + case + " (" in log for case in (
                "choice_order", "legacy_culture")), "missing private data upgrade coverage")
        if name == "organization-upgrade":
            require(int(counts[0]) >= 4 and all("test_" + case + " (" in log for case in (
                "unbound_graph", "manual", "finalize", "changed")), "missing organization upgrade coverage")
        if name == "origin-upgrade":
            require(int(counts[0]) >= 11 and all("test_" + case + " (" in log for case in (
                "task_restore_keeps_orphaned_legacy_receipts", "review_claim", "inventory", "unbound", "accept", "bound", "signed", "manual", "materials", "replan", "revise")),
                "missing legacy upgrade coverage")
        return dict(pythonTests=sum(map(int, counts)))
    if name == "spend-upgrade":
        record = json.loads(log)
        require(record.get("baseline") == "d6f9120" and record.get("offline") is True
                and record.get("versions") == [1, 2, 3] and all(type(n) is int for n in record["versions"])
                and record.get("stages") == ["seed", "migrate", "reject_old", "resume"],
                "incomplete account upgrade")
        return record
    if name == "owner-journey":
        record = json.loads(log)
        transfer = dict(httpRequests=1, replayRequests=0, deniedChanges=2, directWriteback=False,
                        transferredDependencies=1, targetSettledMicros=1, independentApprovals=True,
                        withheldBeforeRelease=True, separateRecords=True, blockedStalePermit=True,
                        explicitAcceptance=True, states=["target_review_required", "source_review_required",
                                                        "advice_accepted"])
        require(all(record.get(key) is True for key in ("ok", "simulated", "mobileConfirmation", "privacyChecks"))
                and record.get("tasks") == record.get("reviews") == record.get("organizationGroups") == 4
                and record.get("reviewPromptsChecked") == 4 and record.get("sourceSettledMicros") == "11"
                and record.get("acceptanceChecks") == record.get("restrictedWorkerPrompts") == 2
                and record.get("verifiedSignoffs") == record.get("blindSamples") == record.get("corrections") == 1
                and record.get("withdrawals") == 2 and record.get("sourcePerAcceptedMicros", 0) is None
                and record.get("sourceSettledPart") == "11" and record.get("completeAccounting") is False
                and record.get("unknownCharges") == record.get("unknownInvocations") == 2
                and record.get("sourceStageCalls") == dict(plan=1, consult=2, construction=4, review=4)
                and record.get("includedRouteWarmups") == 2 and record.get("tokens", 0) is None
                and json.dumps(record.get("handoff"), sort_keys=True) == json.dumps(transfer, sort_keys=True),
                "incomplete owner journey")
        return record
    if name == "field-delivery":
        marks = [f"{w} real loopback reject/repair/review/replan/sign-off passed (synthetic provider)"
                 for w in (390, 1440)]
        require(all(log.splitlines().count(mark) == 1 for mark in marks), "missing or duplicate delivery loop")
        return dict(viewports=2, syntheticSignoffs=2)
    if name == "field-restart":
        expected = [f"{width} {case}" for width in (390, 1440) for case in
                    ("reply draft recovered and isolated", "restart 412, cleared, reconnected")]
        require(log.splitlines() == expected, "missing real host restart")
        return dict(viewports=2, restarts=2, replyRecoveries=2)
    if name == "company-desk":
        marks = [f"{width} 目标工作台及五入口 passed" for width in (390, 1440)]
        require(all(log.splitlines().count(m) == 1 for m in marks), "incomplete company desk")
        return {"viewports": 2}
    if name == "company-scenarios":
        if __package__:
            from .company_proof import verify as verify_company
        else:
            from company_proof import verify as verify_company
        return verify_company(log)
    if name == "owner-workspace":
        expected = [f"{width} {mode} passed" for width in (390, 1440)
                    for mode in ("总览", "沟通", "任务", "动态", "更多", "同一连接切换与项目失效")]
        require(all(log.splitlines().count(mark) == 1 for mark in expected),
                "missing or duplicated root workspace path")
        return {"viewports": 2, "paths": len(expected)}
    if name == "goal-brief":
        require(all(mark in log for mark in ("Authenticated loopback owner changes persisted",
                "Rejected approval remains paused without a resume or replan action",
                "Workspace change disconnected the old page",
                "Hidden source withdrawn, stale recovery rejected",
                "Mobile engineering cache cleared and independent step advanced with restricted review",
                "Owner feedback recovered, expired memory withdrawn, signed evidence rechecked",
                "390×844: all five goal views", "1440×900: all five goal views")),
                "missing authenticated owner or five-entry browser coverage")
        return {"viewports": 2}
    if name == "rust-test":
        matches = re.findall(r"^test result: ok\. (\d+) passed", log, re.MULTILINE)
        require(matches and sum(map(int, matches)), "missing Rust tests")
        require(not re.search(r"\b[1-9]\d* (?:ignored|filtered out|failed)\b", log),
                "incomplete Rust tests")
        return dict(rustTests=sum(map(int, matches)))
    if name == "field-copy":
        require("02 structure only: 46 checks; 09 current copy: 40 source matches" in log.splitlines()
                and "02 keyboard replay: 50 focus transitions in 10 views" in log.splitlines(),
                "incomplete field copy or keyboard checks")
        return dict(copy=40, checklist=46, focusTransitions=50)
    if name in ("ui", "test-institution-check", "field-ui"):
        tests = re.search(r"^(?:ℹ|#) pass (\d+)$", log, re.MULTILINE)
        require(tests and int(tests[1]), "missing Node tests")
        require(not re.search(r"^(?:ℹ|#) (?:fail|cancelled|skipped|todo) [1-9]", log, re.MULTILINE),
                "incomplete Node tests")
        if name == "field-ui":
            require(int(tests[1]) >= 32, "incomplete field UI")
        return dict(passed=int(tests[1]))
    if name.startswith("matrix-"):
        cases = re.search(r"\b(?:pool|sum)=\s*(\d+)|\b(\d+) cases\b", log)
        count = int(cases[1] or cases[2]) if cases else 0
        results = re.findall(r"\b(?:mismatches|fails)[=:]\s*(\d+)\b|\b(\d+) mismatches\b(?![=:])", log)
        require(count and results and all(int(left or right) == 0 for left, right in results)
                and not re.search(r"\bSKIP\b", log),
                "missing matrix comparison or skipped tests")
        return dict(cases=count)
    if not (name.startswith(("history-", "acp-")) or name in ("idle", "short-goal", "goal-status", "sse-replay", "support-memory")):
        return {}
    data = json.loads(log)
    if name.startswith("history-"):
        _, rows, cut = name.split("-")
        limit = {8192: 128, 32768: 96}[int(rows)]
        require(data["history"] == int(rows) and data["processLimitMiB"] == limit
                and data["parallelReviews"] and data["simulatedACP"] and data["passed"]
                and data["verifiedReceipts"] == 32 and data["foreignDataIntact"]
                and data["noReplay"] and data["dispatchCount"] == 16
                and data["promptCounts"] == {"construction": 16, "review": 16}
                and data["cycles"][-1]["outcome"] == "idle", "ledger verification failed")
        if cut != "normal":
            expected = {"receipts": 16, "reviews": 32}[cut]
            require(data["recoveryProviderOpens"] == 0 and data["priorProcess"]["exitCode"] == 71
                    and data["priorProcess"]["completedReceipts"] == expected, "recovery evidence missing")
        else:
            require("priorProcess" not in data, "unexpected restart")
    if name.startswith("acp-"):
        bounds = data["envelope"]
        n, amount = map(int, name.split("-")[1:])
        require(data["simultaneousPrompts"] == n == data["receipts"] == data["lanes"] == data["waitingReview"]
                and data["statusReads"] == 5 and data["touchedMiBPerPeer"] == amount
                and data["sharedPool"] and data["logicalAvailableMiB"] == 7168
                and data["memoryMode"] == "injected" and data["cooldownProbe"]["sent"] == 0
                and data["cooldownProbe"]["claimIssued"] is False and data["spawns"]["localACP"] == n
                and bounds["checkedHostAndPeers"] == n + 1 and bounds["processTreeAddressCeilingMiB"] <= 6144
                and bounds["registeredStarts"] == sum(data["spawns"].values())
                and bounds["maxConcurrentIncludingStarts"] <= bounds["processCap"]
                and bounds["peerAnonymousRssKiB"] >= n * data["touchedMiBPerPeer"] * 1024, "ACP verification failed")
    if name == "support-memory":
        require(data["asLimitMiB"] == 96 and data["context"]["files"] == 4096
                and data["context"]["selected"] > 0 and data["accounting"]["statistics"]["imported"] == 1000
                and data["verifier"]["outputPayloadMiB"] == 128 and data["verifier"]["tests"] == 1,
                "incomplete support-memory test")
        # Fixed generated fixtures and accounting clock. Check full output
        # against the pre-refactor results, not just the number of records.
        require(data["context"]["mapSha256"] == "033cf79466992eaa1ae4467d328313f9ad286148e88257082d35fd034c5ea988"
                and data["accounting"]["rowsSha256"] == "c70de198fad05952402ff919a395d84f6d01c2baab0ae99915707e913eb5ab5d",
                "support-memory output changed")
    if name == "idle":
        require(data.get("idleRetirementMs", 0) > 0 and data["asLimitMiB"] == 256
                and data["cancelledDuringPreflight"] == data["resumed"] == data["interruptedReviewRecovered"] == 1,
                "missing idle or recovery evidence")
    if name == "goal-status":
        require(data["steps"] == 100 and data["subprocesses"] == [0] * 5,
                "unexpected status reads or child processes")
    if name == "sse-replay":
        require(data["events"] == 700 and data["subscribers"] == 4 and data["deliveryBytes"] > 0
                and 0 < data["cachedBytes"] <= (8 << 20), "incomplete or unbounded SSE replay")
    if name == "short-goal":
        modes = (data["manual"], data["automatic"])
        require(all(mode["rounds"] == 5 and mode["medianMs"] > 0 for mode in modes),
                "incomplete short-goal test")
        require(modes[0]["spawns"].get("batch-stream") == 1 and
                sum(sum(mode["spawns"].values()) for mode in modes) == 2,
                "unexpected Rust launches")
    return data


def run(name, argv, env, logs):
    print(f"  {name}", flush=True)
    start = monotonic()
    log = logs / (name + ".log")
    error_log = logs / (name + ".stderr")
    with log.open("xb") as out, error_log.open("xb") as err:
        with subprocess.Popen(argv, cwd=ROOT, env=env, stdout=out, stderr=err, start_new_session=True) as child:
            try:
                code = child.wait(timeout=1200)
            except BaseException:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                raise
    require(code == 0, f"{name} exited {code}. See {log} and {error_log}")
    output = log.read_text()
    if name in _UNITTEST:
        # unittest uses stderr. JSON benchmarks must only parse stdout.
        output += "\n" + error_log.read_text()
    return dict(seconds=round(monotonic()-start, 2), result=verify(name, output))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stress", action="store_true", help="Write up to 4 GiB across local clients")
    parser.add_argument("--upgrade", action="store_true", help="Require real local 7ecd519 and d6f9120 ledger upgrades")
    opts = parser.parse_args()
    if sys.platform != "linux":
        parser.error("Linux with /proc and cgroup v2 readings is required")
    if not (ROOT/"node_modules").is_dir():
        parser.error("install project dependencies first")
    for tool in ("cargo", "node", "npm", "git", "bash", "prlimit", "python3"):
        if not shutil.which(tool):
            parser.error(f"missing command {tool}")
    adopt_orphans()
    logs = Path(tempfile.mkdtemp(prefix="console-foundation-"))
    print(f"Local test results in {logs}", flush=True)
    report = dict(passed=False, stress=opts.stress, upgrade=opts.upgrade, offline=True, tests={})
    start = monotonic()
    with tempfile.TemporaryDirectory(prefix="console-test-home-") as home:
        env = isolated(Path(home))
        try:
            for name, argv in commands(opts.stress, opts.upgrade):
                report["lastStep"] = name
                try:
                    result = run(name, argv, env, logs)
                finally:
                    reaped = collect_orphans()
                report["tests"][name] = dict(result, adoptedDescendants=reaped)
            report["passed"] = True
        finally:
            report["seconds"] = round(monotonic()-start, 2)
            (logs/"summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f'Passed {len(report["tests"])} checks in {report["seconds"]} seconds')


if __name__ == "__main__":
    main()
