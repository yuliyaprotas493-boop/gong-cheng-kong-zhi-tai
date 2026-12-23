"""Offline simultaneous ACP benchmark. One isolated run per invocation.
The CPU affinity is real. By default the scheduler sees 8192 MiB of simulated
capacity. --host-memory uses actual Linux and cgroup headroom instead.
The workers are local ACP peers, not LLMs. No real accounts or services.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import resource
import select
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from benchmark_organization_runtime import Monitor, check

PEER = Path(__file__).resolve().with_name("muse_lane_fixture.py")


class Meter(Monitor):
    envelope = None
    host_threads = 0

    def audit(self, event, args):
        if event == "subprocess.Popen" and self.envelope:
            self.envelope.require_ticket()
        if event == "subprocess.Popen" and args[1][:3] == [sys.executable, "-IS", str(PEER)]:
            self.spawns["localACP"] += 1
            return
        super().audit(event, args)

    def observe(self):
        monitor = self

        class Tracked(subprocess.Popen):
            def __init__(self, *args, **kwargs):
                bounds = monitor.envelope
                if bounds is None:
                    super().__init__(*args, **kwargs)
                    with monitor.monitor_lock:
                        monitor.children.append(self)
                    return
                bounds.reserve(monitor)
                proc = None
                try:
                    super().__init__(*args, **kwargs)
                    proc = self
                finally:
                    bounds.release(monitor, proc)

        return patch.object(subprocess, "Popen", Tracked)

    def snapshot(self):
        # All children are direct leaf processes. Avoid walking 3N task dirs
        # on every sample, which would compete with the benchmark itself.
        self.children = [p for p in self.children if p.returncode is None]
        rss = threads = count = 0
        for pid in [os.getpid(), *(p.pid for p in self.children)]:
            try:
                fields = dict(row.split(":", 1) for row in Path(f"/proc/{pid}/status").read_text().splitlines())
                rss += int(fields.get("VmRSS", "0").split()[0])
                threads += int(fields["Threads"])
                if pid == os.getpid():
                    self.host_threads = max(self.host_threads, int(fields["Threads"]))
                count += 1
            except (FileNotFoundError, ProcessLookupError):
                self.proc_read_misses += 1
        self.samples += 1
        self.peak_children = max(self.peak_children, count - 1)
        self.peak_threads = max(self.peak_threads, threads)
        self.peak_rss = max(self.peak_rss, rss)
        return rss


def configure(root, db, lanes, shared):
    import model_resources as mr
    import resource_config as cfg
    from channel_tasks import ChannelTasks
    from test_model_resources import binding, policy
    sources = []
    routes = []
    seats = ["bing.1"] if shared else ["bing.1", "bing.2"]
    store = ChannelTasks(db)
    store.create_channel("offline", "muse.1", members=seats, channel_id="work")
    steps = []
    for i in range(1 if shared else lanes):
        source, model = f"lane{i}", f"oc/model{i}"
        sources.append(policy(source, "opencode", f"pool{i}", model))
        routes.append(binding(source, "opencode", model))
    for i in range(lanes):
        steps.append(dict(key=f"s{i}", seat=seats[i % len(seats)], action="research", instruction=f"Research {i}",
                          effort="min", dependsOn=[]))
    rev = cfg.snapshot(root, mr)[3]
    rev = cfg.change(root, mr, rev, sources=dict(version=1, sources=sources))
    for i, seat in enumerate(seats):
        rev = cfg.change(root, mr, rev, seat=seat, bindings=routes[i::len(seats)])
    cfg.change(root, mr, rev, agent_pool=dict(maxConcurrent=lanes, bindings=routes))
    goal = store.create_goal("work", dict(requestId="offline", authorizationRef="synthetic-fixture",
        originalInput="offline research", objective="independent steps", boundaries="text only",
        acceptance="review each step", expiresAt=time.time()+600, maxDispatches=lanes,
        retryDelaySec=30, steps=steps))
    probe = None
    if shared:
        probe = store.create_goal("work", dict(requestId="cooldown-check", authorizationRef="synthetic-fixture",
            originalInput="offline probe", objective="test backoff", boundaries="text only",
            acceptance="never send", expiresAt=time.time()+600, maxDispatches=1,
            retryDelaySec=30, steps=steps[:1]))["id"]
    return goal["id"], probe


def arrivals(fd, future, n, start, observe):
    threshold = 1
    data = b""
    while data.count(b"\n") < n:
        if future.done():
            actions = future.result()["actions"]
            raise RuntimeError(("short wave", len(actions), actions[:2]))
        count = data.count(b"\n")
        check(time.monotonic_ns() - start < 55_000_000_000, f"barrier timeout: {count}/{n}")
        if select.select([fd], [], [], .1)[0]:
            data += os.read(fd, 4096)
            if threshold <= data.count(b"\n") < n:
                observe()
                threshold += n // 4
    rows = [tuple(map(int, line.split())) for line in data.splitlines()]
    check(len(rows) == n and all(start <= b <= r <= t for _, b, r, t in rows), "invalid timing")
    profile = {
        "lastPeerStartMs": round((max(b for _, b, _, _ in rows)-start)/1e6, 2),
        "lastPayloadReadyMs": round((max(r for _, _, r, _ in rows)-start)/1e6, 2),
        "slowestPayloadMs": round(max((r-b)/1e6 for _, b, r, _ in rows), 2),
        "slowestPeerAfterPayloadMs": round(max((t-r)/1e6 for _, _, r, t in rows), 2),
    }
    return {pid: stamp for pid, _, _, stamp in rows}, profile


def run(root, n, amount, meter, shared, host_memory, worker_mib):
    import worker_memory
    import pool_capacity
    import acp_client
    import elastic_host
    import elastic_schedule as es
    import goal_runner as runner
    import task_text
    import model_resources as mr
    from channel_tasks import ChannelTasks

    db = root / "tasks.json"
    goal, probe = configure(root, db, n, shared)
    pool_path = root / "resource-pools/pool0.json"
    backoff = None
    policy = dict(perSeat=max(20, (n+1)//2), reserveMiB=1024, workerMiB=worker_mib)
    if shared:
        policy.update(perSeat=n, maxWorkers=max(20, n), poolSlots={"pool0": n})
    elif n > 20:
        policy["maxWorkers"] = n
    proc = root / "synthetic-proc"
    group = root / "synthetic-cgroup"
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_text("0::/\n")
    (proc / "meminfo").write_text("MemAvailable: 8388608 kB\n")
    group.mkdir()
    (group / "memory.max").write_text(str(8192 << 20))
    (group / "memory.current").write_text(str(1024 << 20))
    def available():
        return elastic_host.available_mib() if host_memory else elastic_host.available_mib(proc, group)

    initial = available()
    check(host_memory or initial == 7168, "invalid injected capacity")
    needed = policy["reserveMiB"] + worker_mib*n
    check(initial >= needed, f"insufficient initial headroom ({initial} MiB available, {needed} MiB needed)")
    peers = []
    warming = []

    def sample_during_launch():
        begin = time.monotonic_ns()
        view = runner.status(db, goal)
        warming.append(round((time.monotonic_ns()-begin)/1e6, 2))
        check(0 < view["dispatchCount"] <= n and len(view["steps"]) == n, view)

    def factory(source, cwd):
        model, = source["models"]
        if shared:
            check((source["id"], source["quotaPool"], model) ==
                  ("lane0", "pool0", "oc/model0"), "shared route changed")
        peer = acp_client.AcpClient([sys.executable, "-IS", str(PEER), str(root), model, str(amount)], cwd=cwd)
        peers.append(peer)
        return peer

    os.mkfifo(root / "arrivals", 0o600)
    reads = []
    with open(root / "gate", "wb") as gate, open(root / "arrivals", "r+b", buffering=0) as fifo, \
            patch.object(es, "available_mib", available), ThreadPoolExecutor(1) as pool:
        fcntl.flock(gate, fcntl.LOCK_EX)
        # CPU charged to all host threads, including the sampler. Excludes
        # local ACP and Rust children. Track separately from elapsed time.
        cpu = time.process_time_ns()
        start = time.monotonic_ns()
        work = pool.submit(runner.tick, db, root, goal, limit=n, elastic=policy, factory=factory)
        try:
            reached, profile = arrivals(fifo.fileno(), work, n, start, sample_during_launch)
            check(len(reached) == n and set(reached) == {c.p.pid for c in peers}, "missing ACP arrivals")
            check(all(c.p.poll() is None for c in peers), "agent exited before barrier")
            with meter.monitor_lock:
                barrier_rss = meter.snapshot()
            if meter.envelope:
                bounds = meter.envelope.report(peers, amount)
                check(barrier_rss >= (n * amount << 10), "worker payload missing from RSS")
            with mr.lock(root / "elastic-capacity/allocate.lock"):
                live = elastic_host.active(root / "elastic-capacity", mr)
                check(len(live) == n, "lease count mismatch")
                private = worker_memory.resident_mib(live)
            for _ in range(5):
                begin = time.monotonic_ns()
                view = runner.status(db, goal)
                reads.append((time.monotonic_ns()-begin)/1e6)
                check(view["dispatchCount"] == n and len(view["steps"]) == n, view)
            check(not work.done(), "premature completion")
            if shared:
                try:
                    with pool_capacity.acquire(pool_path, n):
                        raise RuntimeError("overflow acquired an extra slot")
                except BlockingIOError as exc:
                    if exc.args != ("quota pool full",):
                        raise
        finally:
            release = time.monotonic_ns()
            fcntl.flock(gate, fcntl.LOCK_UN)
        report = work.result()
        end = time.monotonic_ns()
        host_cpu = time.process_time_ns() - cpu
        if shared:
            # An exclusive legacy route can only enter after all slots release.
            with pool_capacity.acquire(pool_path):
                pool_capacity.extend_cooldown(pool_path, time.time() + 300)
            attempted = []
            def reject(*args):
                attempted.append(True)
                raise RuntimeError("ACP opened during cooldown")
            result = runner.tick(db, root, probe, limit=n, elastic=policy, factory=reject)
            action, = result["actions"]
            check(not attempted and result["dispatchCount"] == 0 and action["claimIssued"] is False
                  and action["state"] == "resource_waiting", result)
            backoff = dict(reason=action["reason"], sent=0, claimIssued=False)

    failed = [(c.p.returncode, c.cancel_phase, c.cancel_check_failed) for c in peers
              if c.p.returncode != 0 or c.cancel_requested]
    check(len(peers) == n and not failed, ("ACP failed", failed))
    check(report["dispatchCount"] == n and len(report["actions"]) == n, "dispatch count")
    store = ChannelTasks(db)
    receipts = set()
    outputs = set()
    for step in report["steps"]:
        task = store.get_task(step["id"])
        check(step["state"] == "review_required", step)
        run_info = task["textExecution"]
        receipts.add(run_info["invocation"])
        output, instruction = task_text.read_output(root, task).split(":", 1)
        check(instruction == task["instruction"], "prompt/receipt transposition")
        outputs.add(output)
    check(outputs == {f"lane-{pid}" for pid in reached}, "wrong task output")
    found = list((root / "resource-receipts").glob("*.json"))
    check(len(receipts) == n == len(found) and receipts == {f.stem for f in found}, "receipt mismatch")
    directory = root / "elastic-capacity"
    with mr.lock(directory / "allocate.lock"):
        live = elastic_host.active(directory, mr)
        check(not live and elastic_host.occupied(root, mr, live) == 0, "capacity leaked")
    return dict(**profile, **({"envelope": bounds} if meter.envelope else {}), lanes=n, sharedPool=shared, cooldownProbe=backoff, touchedMiBPerPeer=amount,
                memoryMode="host" if host_memory else "injected", workerPrivateLowerBoundMiB=private,
                logicalCapacityMiB=None if host_memory else 8192, logicalAvailableMiB=initial, elastic=policy, duringLaunchReadMs=warming,
                simultaneousPrompts=len(reached), receipts=len(receipts), waitingReview=n,
                firstPromptMs=round((min(reached.values())-start)/1e6, 2),
                allPromptsMs=round((max(reached.values())-start)/1e6, 2),
                releaseMs=round((release-start)/1e6, 2), tickMs=round((end-start)/1e6, 2),
                hostCpuMs=round(host_cpu/1e6, 2), hostCpuMsPerReceipt=round(host_cpu/1e6/n, 3),
                barrierSumRssKiB=barrier_rss, statusReads=len(reads),
                statusMedianMs=round(statistics.median(reads), 2), statusMaxMs=round(max(reads), 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lanes", type=int, choices=(4,8,16,20,24,32,40,48,50), default=16)
    parser.add_argument("--touch-mib", type=int, default=8, help="Real private payload per local ACP process")
    parser.add_argument("--bounded-8g", action="store_true",
                        help="Limit all test processes together to <=6144 MiB of user address space")
    parser.add_argument("--host-memory", action="store_true", help="Use real Linux pressure and headroom")
    parser.add_argument("--worker-mib", type=int, default=192, help="Per-worker reservation (64 to 65536 MiB)")
    parser.add_argument("--shared-pool", action="store_true",
                        help="One seat, source, model, quota pool and binding. Also test overflow and cooldown.")
    args = parser.parse_args()
    if not 64 <= args.worker_mib <= 65536:
        parser.error("--worker-mib must be in [64,65536]")
    if not 0 <= args.touch_mib <= (384 if args.bounded_8g else 20):
        parser.error("payload must be 0–20 MiB or 0–384 MiB with --bounded-8g")
    arenas = "1" if args.bounded_8g else "2"
    if os.environ.get("MALLOC_ARENA_MAX") != arenas:
        os.execve(sys.executable, [sys.executable, *sys.argv], {"PATH": os.defpath, "MALLOC_ARENA_MAX": arenas})
    os.environ.clear()
    os.environ["PATH"] = os.defpath
    cores = sorted(os.sched_getaffinity(0))[:4]
    os.sched_setaffinity(0, cores)
    threading.stack_size((512 if args.bounded_8g else 1024) * 1024)
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    if soft == resource.RLIM_INFINITY or soft > 512 << 20:
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, hard))
    meter = Meter()
    if args.bounded_8g:
        import signal
        signal.alarm(90)
        from muse_memory_envelope import Envelope
        meter.envelope = Envelope(args.lanes, args.touch_mib, args.worker_mib)
    sys.addaudithook(meter.audit)
    meter.thread.start()
    try:
        with meter.observe(), tempfile.TemporaryDirectory(prefix="muse-offline-") as directory:
            os.environ["HOME"] = directory
            result = run(Path(directory), args.lanes, args.touch_mib, meter, args.shared_pool,
                         args.host_memory, args.worker_mib)
    finally:
        batch = sys.modules.get("console_batch_check")
        if batch:
            batch._stream.close()
        failed = sys.exc_info()[0] is not None
        try:
            metrics = meter.finish()
        except RuntimeError:
            if not failed:
                raise
    metrics["sampledHostThreadsPeak"] = meter.host_threads
    if meter.envelope:
        result["envelope"].update(meter.envelope.finish(meter))
    print(json.dumps(dict(result, affinity=cores, **metrics), indent=2))


if __name__ == "__main__":
    main()
