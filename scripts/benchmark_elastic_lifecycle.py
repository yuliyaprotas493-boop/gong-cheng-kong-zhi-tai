"""Offline Linux lifecycle with 16 same-pool authors and a separate simulated reviewer.

Requires the checkout's benchmark_history_wave helpers and release console-core.
python3 scripts/benchmark_elastic_lifecycle.py --history 512 --parallel-reviews [--organization]
Use --profile for sampled PSS, response times and a verified grouping switch.

The real scheduler sees 7168 MiB of synthetic headroom. Only the Python worker
and its Rust children are sampled. RSS sums include shared pages per process
and may miss brief spikes. Timings exclude seeding and verification. Fake ACP
prompts prove routing and receipt identity, not model quality or family.
"""
import argparse
from collections import Counter
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile
import threading
from time import monotonic
from unittest.mock import patch

SCRIPT = Path(__file__).resolve()
AVAILABLE = 7168
TIMEOUT = 300


def setup(root, history, parallel, organization=False):
    import model_resources as mr
    import resource_config as cfg
    from benchmark_history_wave import seed
    from test_model_resources import binding, policy

    path, _ = seed(root, history)
    sources, _, _, revision = cfg.snapshot(root, mr)
    sources["sources"].append(policy("review", "codex", "review-pool", "review-model"))
    revision = cfg.change(root, mr, revision, sources=sources)
    route = binding("review", "codex", "review-model")
    cfg.change(root, mr, revision, seat="menxia.1", bindings=[route])
    config = json.loads(path.read_text())
    config["goals"][0]["autoReview"] = True
    if organization:
        config["organization"] = True
    if parallel:
        _, registry, _, revision = cfg.snapshot(root, mr)
        pool = registry["agentPool"]
        pool["bindings"].append(route)
        cfg.change(root, mr, revision, agent_pool=pool)
        config["elastic"]["poolSlots"]["review-pool"] = config["stepParallelism"]
    path.write_text(json.dumps(config))
    return path


class Prompts:
    def __init__(self, lanes, parallel):
        self.lock = threading.Lock()
        self.clients = []
        self.calls = Counter()
        self.arrivals = threading.Barrier(lanes, timeout=60)
        self.reviewers = threading.Barrier(lanes, timeout=60) if parallel else None
        self.peak = self.active = self.review_peak = 0
        self.sent = self.responded = None

    def factory(self, source, cwd):
        from benchmark_organization_runtime import check
        from test_model_resources import Fake

        client = Fake(source)
        with self.lock:
            self.clients.append(client)
        original = client.call

        def call(method, params, timeout):
            reply = original(method, params, timeout)
            if method != "session/prompt":
                return reply
            reviewer = source["id"] == "review"
            payload = json.loads(params["prompt"][0]["text"])
            instruction = (payload["originalTask"] if reviewer else payload)["instruction"]
            output = "offline:" + instruction
            with self.lock:
                self.sent = self.sent or monotonic()
                self.calls[("review" if reviewer else "construction", instruction)] += 1
                self.active += 1
                self.peak = max(self.peak, self.active)
                if reviewer:
                    self.review_peak = max(self.review_peak, self.active)
            try:
                if reviewer:
                    check(source["quotaPool"] == "review-pool" and client.model == "review-model",
                          "incorrect reviewer route")
                    check(payload["artifact"]["output"] == output, "wrong artifact for review")
                    if self.reviewers:
                        self.reviewers.wait()
                    client.text_parts = [json.dumps(dict(decision="approve", conditions=[],
                                                         evidence="checked:" + instruction))]
                else:
                    check(source["id"] == "lane0" and source["quotaPool"] == "pool0"
                          and client.model == "oc/model0", "incorrect author route")
                    client.text_parts = [output]
                    self.arrivals.wait()
                    with self.lock:
                        self.responded = self.responded or monotonic()
                return reply
            finally:
                with self.lock:
                    self.active -= 1

        client.call = call
        return client

    def counts(self):
        totals = Counter(construction=0, review=0)
        for (role, _), count in self.calls.items():
            totals[role] += count
        return totals


def fingerprint(root, db):
    paths = [db, *(root / "resource-receipts").glob("*.json")]
    return {path: hashlib.sha256(path.read_bytes()).digest() for path in paths}


def verify(root, db, goal_id, prompts, result):
    import elastic_host
    import goal_review
    import goal_runner as runner
    import model_resources as mr
    import task_text
    from benchmark_history_wave import LANES
    from benchmark_organization_runtime import check
    from channel_tasks import ChannelTasks

    store = ChannelTasks(db)
    parent, goal, tasks = runner.load_goal(store, goal_id)
    check(parent["state"] in ("queued", "waiting") and goal["dispatchCount"] == LANES,
          "root acceptance or dispatch count incorrect")
    check(len(tasks) == LANES and prompts.peak == LANES, "construction wave incomplete")
    check(prompts.review_peak == (LANES if prompts.reviewers else 1), "wrong review concurrency")
    check(len(prompts.clients) == 2 * LANES and all(c.closed for c in prompts.clients), "client leak or retry")
    receipts = root / "resource-receipts"
    ids = set()
    expected = Counter()
    states = {}
    for task in tasks:
        instruction = task["instruction"]
        key = task["goalStep"]["key"]
        run = task["textExecution"]
        review = run["review"]
        evidence = review["modelEvidence"]
        output = task_text.read_output(root, task)
        goal_review.verify_model_review(store, root, task, output)
        states[key] = runner.step_state(store, task)
        check(task["state"] == "completed" and states[key] == run["status"] == "accepted"
              and task["result"] == output == "offline:" + instruction, ("wrong delivery", key))
        check(run["seat"] == "bing.1" and review["reviewer"] == "menxia.1"
              and review["method"] == "model" and review["approved"] is True
              and review["evidence"] == "checked:" + instruction
              and evidence["authorModel"]["model"] == "oc/model0"
              and evidence["actualModel"]["model"] == "review-model", ("wrong review", key))
        for role, marker in (("construction", run), ("review", run["autoReview"])):
            expected[role, instruction] += 1
            invocation = marker["invocation"]
            receipt = json.loads((receipts / (invocation + ".json")).read_text())
            check(receipt["dispatchGeneration"] == marker["dispatchGeneration"], ("generation changed", key))
            ids.add(invocation)
    check(len(states) == LANES and len(expected) == 2 * LANES and expected == prompts.calls, "prompts repeated")
    check(len(ids) == 2 * LANES and ids == {p.stem for p in receipts.glob("*.json")}, "receipt mismatch")
    directory = root / "elastic-capacity"
    with mr.lock(directory / "allocate.lock"):
        live = elastic_host.active(directory, mr)
        check(not live and elastic_host.occupied(root, mr, live) == 0, "worker capacity leaked")
    result.update(stepStates=states, verifiedReceipts=len(ids), ledgerBytesAfter=db.stat().st_size,
                  rootState=parent["state"], dispatchCount=goal["dispatchCount"])


def reject_tamper(root, db, goal, prompts):
    from channel_tasks import BlockedError, ChannelTasks
    from benchmark_organization_runtime import check
    store = ChannelTasks(db)
    first = next(iter(store.get_task(goal)["goalContract"]["stepIds"].values()))
    run = store.get_task(first)["textExecution"]
    path = root / "resource-receipts" / (run["invocation"] + ".json")
    before = fingerprint(root, db)
    original = path.read_bytes()
    try:
        path.write_text(json.dumps(dict(json.loads(original), output="corrupt")))
        try:
            verify(root, db, goal, prompts, {})
        except BlockedError as error:
            check("receipt output" in str(error), "unrelated rejection")
        else:
            raise RuntimeError("corrupted receipt accepted")
    finally:
        path.write_bytes(original)
    check(before == fingerprint(root, db), "tamper check failed to restore fixture")


def run(root, history, meter, result, profile, tamper):
    import goal_runner as runner
    import goal_wakeup as wake
    from benchmark_history_wave import LANES, ms
    from benchmark_organization_runtime import check

    path = setup(root, history, result["parallelReviews"], result["organization"])
    config = wake.read_config(path)
    row, = config["goals"]
    db = Path(config["db"])
    result.update(elastic=config["elastic"], ledgerBytesBefore=db.stat().st_size)
    prompts = Prompts(LANES, result["parallelReviews"])
    if profile:
        # Use the same profiling code even for an archived checkout.
        sys.path.append(str(SCRIPT.parent))
        from compare_organization_lifecycle import cache_size, workload
        result["workloadDigest"] = workload(db, row, history)
    phases = [
        ("construction", "ready", "review_required"),
        ("review", "auto_review", "ready_finalize"),
        ("finalize", "ready_finalize", "accepted"),
        ("reentry", None, "accepted"),
    ]
    import organization_leases as leases
    import dispatch_wave
    perform = dispatch_wave.DispatchWave._perform
    result.update(claimJoin=os.environ.get("CONSOLE_CLAIM_JOIN", "default"), claimBatches=[])

    def measure(wave, group, phase, generation):
        perform(wave, group, phase, generation)
        if phase == "claim":
            result["claimBatches"].append(len(group))

    claim = leases.claim
    result["organizationClaims"] = 0

    def counted(*args, **kwargs):
        result["organizationClaims"] += 1
        return claim(*args, **kwargs)

    with patch.object(dispatch_wave.DispatchWave, "_perform", measure), patch.object(leases, "claim", counted), patch.object(runner, "tick", partial(runner.tick, factory=prompts.factory)), \
            patch.object(runner.elastic_schedule, "available_mib", return_value=AVAILABLE):
        for name, action, state in phases:
            if name == "reentry":
                before = fingerprint(root, db)
                config = wake.read_config(path)
                row, = config["goals"]
            prior = prompts.counts()
            with meter.monitor_lock:
                meter.round_peak = 0
                meter.snapshot()
            spawns = sum(meter.spawns.values())
            start = monotonic()
            report = wake.advance_goal(config, row, config_path=path)
            elapsed = ms(start)
            with meter.monitor_lock:
                meter.snapshot()
                peak = meter.round_peak
            actions = report["actions"]
            counts = Counter(a["action"] for a in actions)
            states = Counter(step["state"] for step in report["steps"])
            delta = prompts.counts()
            delta.subtract(prior)
            result["rounds"].append(dict(stage=name, elapsedMs=elapsed, sampledSumRssPeakKiB=peak,
                                         phase=report["phase"], actions=counts, stepStates=states,
                                         promptCounts=delta))
            if profile:
                result["rounds"][-1]["spawns"] = sum(meter.spawns.values()) - spawns
                if name == "construction" and prompts.responded:
                    result.update(firstSendMs=round(1000 * (prompts.sent - start), 3),
                                  firstResponseMs=round(1000 * (prompts.responded - start), 3))
            result.update(promptCounts=prompts.counts(), promptPeak=prompts.peak, reviewPeak=prompts.review_peak)
            expected = {action: LANES} if action else {}
            check(counts == expected and states == {state: LANES} and report["dispatchCount"] == LANES,
                  (name, "unexpected transition", actions[:2]))
            check(+delta == ({name: LANES} if name in ("construction", "review") else {}),
                  (name, "unexpected prompt count"))
            if state == "accepted":
                check(report["phase"] == "waiting_user_acceptance", "goal must await user acceptance")
    check(bool(result["organizationClaims"]) == result["organization"], "organization switch ignored")
    if profile:
        spawns = sum(meter.spawns.values())
        start = monotonic()
        status = runner.status(db, row["id"])
        result.update(statusMs=ms(start), statusSpawns=sum(meter.spawns.values()) - spawns,
                      offsetCacheBytes=cache_size())
        check(status["phase"] == report["phase"], "inconsistent final status")
        check(workload(db, row, history) == result["workloadDigest"], "contract or archive changed")
    check(before == fingerprint(root, db), "ledger or receipts changed on reentry")
    result.update(noReplay=True, phase=report["phase"],
                  lifecycleMs=round(sum(r["elapsedMs"] for r in result["rounds"][:-1]), 3))
    verify(root, db, row["id"], prompts, result)
    if tamper:
        reject_tamper(root, db, row["id"], prompts)
        result["tamperRejected"] = True


def worker(root, history, parallel, organization, profile, tamper):
    from benchmark_muse_lanes import Meter
    from benchmark_organization_runtime import Monitor

    class RoundMeter(Meter):
        round_peak = pss_peak = pss_samples = 0

        def snapshot(self):
            self.round_peak = max(self.round_peak, super().snapshot())
            if profile and self.samples % 4 == 0:
                total = 0
                for pid in [os.getpid(), *(p.pid for p in self.children)]:
                    try:
                        with open(f"/proc/{pid}/smaps_rollup") as handle:
                            total += next(int(s.split()[1]) for s in handle if s.startswith("Pss:"))
                    except (FileNotFoundError, ProcessLookupError, StopIteration):
                        if pid == os.getpid():
                            raise
                self.pss_peak = max(self.pss_peak, total)
                self.pss_samples += 1

    resource.setrlimit(resource.RLIMIT_AS, (1536 << 20, 1536 << 20))
    cores = sorted(os.sched_getaffinity(0))[:4]
    os.sched_setaffinity(0, cores)
    threading.stack_size(1 << 20)
    meter = RoundMeter()
    sys.addaudithook(partial(Monitor.audit, meter))
    result = dict(affinity=cores, history=history, availableMiB=AVAILABLE, limitMiB=1536,
                  simulatedACP=True, parallelReviews=parallel, organization=organization, rounds=[], passed=False)
    meter.thread.start()
    try:
        with meter.observe():
            run(root, history, meter, result, profile, tamper)
    finally:
        try:
            batch = sys.modules.get("console_batch_check")
            start = monotonic()
            if batch:
                batch._stream.close()
            result.update(meter.finish())
            if profile:
                result.update(shutdownMs=round(1000 * (monotonic() - start), 3),
                              treePeakPssKiB=meter.pss_peak, pssSamples=meter.pss_samples,
                              idleChildren=len(meter.children), childStarts=sum(meter.spawns.values()))
            result["passed"] = sys.exc_info()[0] is None
        finally:
            print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=SCRIPT.parents[1])
    parser.add_argument("--history", type=int, choices=(0, 512, 2048, 8192), default=0)
    parser.add_argument("--parallel-reviews", action="store_true")
    parser.add_argument("--organization", action="store_true")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--claim-join", choices=("0", "1"))
    parser.add_argument("--check-corruption", action="store_true")
    args = parser.parse_args()
    checkout = args.checkout.resolve()
    for relative in ("scripts/benchmark_history_wave.py", "scripts/benchmark_organization_runtime.py",
                     "scripts/benchmark_muse_lanes.py", "backend/orca/goal_wakeup.py",
                     "backend/core-rust/target/release/console-core"):
        if not (checkout / relative).is_file():
            parser.error(f"missing checkout file: {checkout / relative}")
    if sys.flags.isolated and os.environ.get("LIFECYCLE_WORKER") == "1":
        sys.path.insert(0, str(checkout / "scripts"))
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as root:
            worker(Path(root), args.history, args.parallel_reviews, args.organization, args.profile, args.check_corruption)
        return
    with tempfile.TemporaryDirectory(prefix="elastic-lifecycle-") as directory:
        env = dict(HOME=directory, TMPDIR=directory, PATH=os.defpath, MALLOC_ARENA_MAX="2", LIFECYCLE_WORKER="1")
        if args.claim_join is not None:
            env["CONSOLE_CLAIM_JOIN"] = args.claim_join
        command = [sys.executable, "-IB", str(SCRIPT), "--checkout", str(checkout), "--history", str(args.history)]
        for flag in ("parallel_reviews", "organization", "profile", "check_corruption"):
            if getattr(args, flag):
                command.append("--" + flag.replace("_", "-"))
        with subprocess.Popen(command, cwd=directory, env=env, start_new_session=True) as job:
            try:
                sys.exit(job.wait(timeout=TIMEOUT))
            except subprocess.TimeoutExpired:
                os.killpg(job.pid, signal.SIGKILL)
                print(json.dumps(dict(history=args.history, passed=False, timeoutSec=TIMEOUT)))
                sys.exit(124)


if __name__ == "__main__":
    main()
