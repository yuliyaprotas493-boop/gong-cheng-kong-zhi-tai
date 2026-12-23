"""Linux offline integration benchmark. Run from the checkout with a release core.

Only the capacity readings and ACP clients are synthetic. Sum RSS is sampled,
counts shared pages per process, and can miss short-lived children. Python threads
share their host's RSS. No real model, network or cgroup configuration changes.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "backend/core-rust/target/release/console-core"
sys.path.insert(0, str(ROOT / "backend/orca"))
LIMITS = {"perSeat": 8, "reserveMiB": 1024, "workerMiB": 512}


def check(condition, context):
    if not condition:
        raise RuntimeError(context)


class Monitor:
    def __init__(self):
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run)
        self.samples = self.peak_children = self.peak_threads = self.peak_rss = 0
        self.proc_read_misses = 0
        self.spawns = Counter()
        self.errors = []
        self.children = []
        self.monitor_lock = threading.Lock()

    def observe(self):
        monitor = self

        class ObservedProcess(subprocess.Popen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                # Some kernels lack /proc/*/task/*/children. Observe direct
                # launches as well. The only permitted child here is Rust.
                with monitor.monitor_lock:
                    monitor.children.append(self)
                    monitor.snapshot()
        return patch.object(subprocess, "Popen", ObservedProcess)

    def audit(self, event, args):
        if event == "subprocess.Popen":
            if Path(args[0]).resolve() != CORE.resolve():
                raise RuntimeError("unexpected external program")
            self.spawns[args[1][1]] += 1
        if event in ("socket.connect", "socket.getaddrinfo", "os.system"):
            raise RuntimeError("not permitted in this offline benchmark")

    def snapshot(self):
        self.children = [proc for proc in self.children if proc.returncode is None]
        seen = set()
        todo = [os.getpid(), *(proc.pid for proc in self.children)]
        rss = threads = 0
        while todo:
            pid = todo.pop()
            if pid in seen:
                continue
            root = Path("/proc") / str(pid)
            try:
                fields = dict(line.split(":", 1) for line in (root / "status").read_text().splitlines())
                seen.add(pid)
                rss += int(fields.get("VmRSS", "0").split()[0])
                threads += int(fields["Threads"])
                # Linux exposes children per thread, including worker-thread launches.
                for path in (root / "task").glob("*/children"):
                    try:
                        todo.extend(map(int, path.read_text().split()))
                    except (FileNotFoundError, ProcessLookupError):
                        self.proc_read_misses += 1
            except (FileNotFoundError, ProcessLookupError):
                self.proc_read_misses += 1
        self.samples += 1
        self.peak_children = max(self.peak_children, len(seen) - 1)
        self.peak_threads = max(self.peak_threads, threads)
        self.peak_rss = max(self.peak_rss, rss)

    def run(self):
        try:
            while True:
                with self.monitor_lock:
                    self.snapshot()
                if self.stop.wait(.005):
                    break
        except Exception as exc:
            self.errors.append(exc)

    def finish(self):
        self.stop.set()
        self.thread.join()
        with self.monitor_lock:
            self.snapshot()
        check(self.peak_children >= 1 and not self.children, "invalid worker observation")
        if self.errors:
            raise self.errors[0]
        return dict(samplePeriodPlusWorkMs=5, samples=self.samples, procReadMisses=self.proc_read_misses,
                    sampledSumRssPeakKiB=self.peak_rss,
                    sampledChildrenPeak=self.peak_children, sampledThreadsPeak=self.peak_threads,
                    hostMaxRssKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    spawns=dict(self.spawns))


class Clients:
    """Simulate prompt latency and hold the first goal while the next enters."""
    def __init__(self):
        self.clients = []
        self.counts = Counter()
        self.lock = threading.Lock()
        self.active = self.peak = 0
        self.hold = False
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.cancel = None

    def factory(self, source, cwd):
        from test_model_resources import Fake
        client = Fake(source)
        self.clients.append(client)
        original = client.call
        reviewer = source["id"] == "review"

        def call(method, params, timeout):
            if method == "session/new" and self.cancel:
                cancel, self.cancel = self.cancel, None
                cancel()
            if method != "session/prompt":
                return original(method, params, timeout)
            with self.lock:
                self.counts["review" if reviewer else "construction"] += 1
                self.active += 1
                self.peak = max(self.peak, self.active)
                hold = self.hold
                if hold and self.active == 3:
                    self.arrived.set()
            try:
                if hold:
                    check(self.release.wait(10), "concurrency gate timeout")
                threading.Event().wait(.015)
                result = original(method, params, timeout)
                if reviewer:
                    client.text_parts = [json.dumps(dict(decision="approve", conditions=[],
                                                          evidence="offline simulated review"))]
                return result
            finally:
                with self.lock:
                    self.active -= 1

        client.call = call
        return client


def run(root):
    import elastic_host
    import elastic_schedule
    import goal_runner
    import model_resources as mr
    import resource_config as config
    from channel_tasks import ChannelTasks
    from test_model_resources import binding, policy

    db = root / "channel-tasks.json"
    store = ChannelTasks(db)
    store.create_channel("offline", "muse.1", members=["bing.1"], channel_id="work")
    workers = [(f"oc{i}", "opencode", f"oc/model{i}") for i in range(6)]
    reviewer = ("review", "codex", "review-model")
    bindings = [binding(*route) for route in workers]
    sources = [policy(name, adapter, f"pool{i}", model)
               for i, (name, adapter, model) in enumerate(workers + [reviewer])]
    version = config.snapshot(root, mr)[3]
    for options in [dict(sources=dict(version=1, sources=sources)),
                    dict(seat="bing.1", bindings=bindings),
                    dict(seat="menxia.1", bindings=[binding(*reviewer)]),
                    dict(agent_pool=dict(maxConcurrent=6, bindings=bindings))]:
        version = config.change(root, mr, version, **options)

    def create(n):
        contract = dict(requestId=f"offline-{n}", authorizationRef="synthetic-fixture",
                        originalInput="offline research", objective="verify isolated steps",
                        boundaries="text only", acceptance="review each step", expiresAt=time.time()+600,
                        maxDispatches=n, retryDelaySec=30, steps=[
                            dict(key=f"s{i}", seat="bing.1", action="research",
                                 instruction=f"Research {n}/{i}", effort="min", dependsOn=[])
                            for i in range(n)])
        return store.create_goal("work", contract)["id"]

    large, small, cancelled = map(create, (4, 2, 1))
    clients = Clients()
    proc = root / "mock-proc"
    group = root / "mock-group"
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_text("0::/\n")
    (proc / "meminfo").write_text("MemAvailable: 8388608 kB\n")
    group.mkdir()
    (group / "memory.max").write_text(str(8192 << 20))

    def capacity(mib):
        (group / "memory.current").write_text(str((8192 - mib) << 20))
        check(elastic_host.available_mib(proc, group) == mib, "capacity fixture mismatch")

    ticks = []

    def tick(goal, review=False, contenders=1):
        start = time.monotonic()
        try:
            return goal_runner.tick(db, root, goal, limit=6, contenders=contenders,
                                    elastic=LIMITS, auto_review=review, factory=clients.factory)
        finally:
            ticks.append(round(1000 * (time.monotonic() - start), 2))

    with patch.object(elastic_schedule, "available_mib", lambda: elastic_host.available_mib(proc, group)):
        capacity(1024)
        for goal in (large, small):
            report = tick(goal)
            check(report["dispatchCount"] == 0 and report["actions"][0]["reason"] == "memory_pressure"
                  and report["actions"][0]["claimIssued"] is False, report)
        check(not clients.clients, "ACP opened under pressure")
        capacity(1536)
        limited = tick(large)
        check(limited["dispatchCount"] == 1, limited)
        capacity(8192)
        ChannelTasks(db).pause(small)
        check(tick(small)["phase"] == "paused", "pause ignored")
        ChannelTasks(db).resume(small)
        clients.hold = True
        with ThreadPoolExecutor(1) as executor:
            wave = executor.submit(tick, large, False, 2)
            try:
                check(clients.arrived.wait(10), "large wave stalled")
                clients.hold = False
                second = tick(small, contenders=2)
                check(second["dispatchCount"] in (1, 2) and not wave.done(), second)
            finally:
                clients.release.set()
            first = wave.result()
            check(first["dispatchCount"] == 4, first)
        check(4 <= clients.peak <= 5, f"unexpected concurrency {clients.peak}")

        remainder = tick(small)
        check(remainder["dispatchCount"] == 2, remainder)
        clients.cancel = lambda: ChannelTasks(db).cancel(cancelled)
        tick(cancelled)
        check(ChannelTasks(db).get_task(cancelled)["state"] == "cancelled", "cancel ignored")
        check(not tick(cancelled)["actions"] and clients.counts["construction"] == 6,
              "cancelled prompt sent or retried")

        # Simulate interruption between the review receipt and the ledger update.
        class Interrupted(Exception):
            pass
        with patch.object(ChannelTasks, "record_text_review", side_effect=Interrupted) as record:
            try:
                tick(small, True)
            except Interrupted:
                record.assert_called_once()
            else:
                raise RuntimeError("review interruption not exercised")
        check(clients.counts["review"] == 1, clients.counts)
        for goal, n in [(small, 2), (large, 4)]:
            for _ in range(5):
                report = tick(goal, True)
                if report["phase"] == "waiting_user_acceptance":
                    break
            check(report["phase"] == "waiting_user_acceptance" and report["dispatchCount"] == n, report)
            for step in report["steps"]:
                task = ChannelTasks(db).get_task(step["id"])
                review = task["textExecution"]["review"]
                check(task["state"] == "completed" and review["approved"]
                      and review["reviewer"] == "menxia.1", step)
        check(clients.counts == {"construction": 6, "review": 6}, clients.counts)
        check(all(client.closed for client in clients.clients), "ACP client leaked")
        directory = root / "elastic-capacity"
        with mr.lock(directory / "allocate.lock"):
            live = elastic_host.active(directory, mr)
            check(not live and elastic_host.occupied(root, mr, live) == 0, "worker capacity leaked")
        return dict(goalSteps=[4, 2, 1], completedSteps=6, awaitingUserAcceptance=2,
                    cancelledDuringPreflight=1, resumed=1, interruptedReviewRecovered=1,
                    promptCounts=dict(clients.counts), promptPeak=clients.peak, simulatedLatencyMs=15,
                    logicalAvailableMiB=[1024, 1536, 8192], newDispatches=[0, limited["dispatchCount"], first["dispatchCount"] - 1 + second["dispatchCount"]],
                    dispatchedAfterRelease=remainder["dispatchCount"] - second["dispatchCount"],
                    ledgerBytes=db.stat().st_size, tickMs=ticks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-mib", type=int, choices=[256, 512], default=512)
    parser.add_argument("--verify-idle", action="store_true",
                        help="Also wait for default Rust worker idle retirement (about 10s)")
    args = parser.parse_args()
    if os.environ.get("MALLOC_ARENA_MAX") != "2":
        os.execve(sys.executable, [sys.executable, *sys.argv], {"PATH": os.defpath, "MALLOC_ARENA_MAX": "2"})
    os.environ.clear()
    os.environ["PATH"] = os.defpath
    limit = args.as_mib << 20
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    check(soft == resource.RLIM_INFINITY or soft >= limit, "existing address space limit is lower")
    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    monitor = Monitor()
    sys.addaudithook(monitor.audit)
    monitor.thread.start()
    start = time.monotonic()
    try:
        with monitor.observe(), tempfile.TemporaryDirectory(prefix="organization-offline-") as temp:
            data = run(Path(temp))
            data["elapsedMs"] = round(1000*(time.monotonic()-start), 2)
            stream = sys.modules["console_batch_check"]._stream
            check(stream.proc is not None, "expected a shared Rust process")
            worker = stream.proc
            if args.verify_idle:
                started = time.monotonic()
                stream.reaper.join(13)
                check(stream.proc is None, "idle Rust worker remained active")
                data["idleRetirementMs"] = round(1000 * (time.monotonic() - started), 2)
            else:
                stream.close()
            check(worker.returncode is not None, "Rust worker was not reaped")
    finally:
        batch = sys.modules.get("console_batch_check")
        if batch is not None:
            batch._stream.close()
        metrics = monitor.finish()
    print(json.dumps(dict(data, asLimitMiB=args.as_mib, **metrics), indent=2))


if __name__ == "__main__":
    main()
