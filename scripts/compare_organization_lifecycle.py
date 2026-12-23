"""Offline Linux 16-lane lifecycle. Each arm runs in a new isolated worker.

python3 scripts/compare_organization_lifecycle.py --baseline d6f9120 --output /private/results.json
Use --smoke for a single unmeasured validation pass including receipt corruption.
Use --compare-claims for a paired comparison with grouping always enabled.
Omit --baseline for a two-arm comparison. A local historic checkout must have
the identical release core. Warming covers filesystem caches, not worker state.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "scripts/benchmark_elastic_lifecycle.py"
CORE = Path("backend/core-rust/target/release/console-core")
BASE = "d6f91200f4897cb62ab26c6bf5440c09dbbc21b6"
METRICS = ("firstSendMs", "firstResponseMs", "statusMs", "lifecycleMs", "shutdownMs",
           "wallMs", "hostMaxRssKiB", "sampledSumRssPeakKiB", "treePeakPssKiB",
           "sampledChildrenPeak", "childStarts", "idleChildren", "statusSpawns", "offsetCacheBytes")
PHASES = ("construction", "review", "finalize", "reentry")


def workload(db, row, history):
    from channel_tasks import ChannelTasks
    from benchmark_organization_runtime import check
    store = ChannelTasks(db)
    contract = store.get_task(row["id"])["goalContract"]["contract"].copy()
    contract.pop("expiresAt")
    tasks = store._data["tasks"]
    check(sum(t["channel_id"] == "other" for t in tasks.values()) == history, "wrong archive")
    digest = hashlib.sha256(json.dumps(contract, sort_keys=True).encode())
    for i in range(history):
        digest.update(json.dumps(tasks["unrelated-" + str(i)], sort_keys=True).encode())
    return digest.hexdigest()


def cache_size():
    # Python heap footprint of the ledger offset cache only. Shared objects
    # are counted once. This is not a process-wide accounting metric.
    import channel_tasks_offsets as cache
    seen = set()

    def size(item):
        if id(item) in seen:
            return 0
        seen.add(id(item))
        total = sys.getsizeof(item)
        if isinstance(item, dict):
            total += sum(size(k) + size(v) for k, v in item.items())
        if isinstance(item, (list, tuple)):
            total += sum(map(size, item))
        return total

    return size(cache._recent) + size(cache._complete)


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


@contextmanager
def checkouts(baseline, temp):
    arms = {}
    if baseline:
        if baseline == "d6f9120":
            old = temp / baseline
            with tempfile.TemporaryFile(dir=temp) as data:
                subprocess.run(["git", "archive", BASE, "backend", "scripts"], cwd=ROOT,
                               env=dict(os.environ, GIT_NO_LAZY_FETCH="1"), stdout=data, check=True)
                data.seek(0)
                with tarfile.open(fileobj=data) as files:
                    files.extractall(old, filter="data")
            (old / CORE).parent.mkdir(parents=True, exist_ok=True)
            (old / CORE).symlink_to(ROOT / CORE)
        else:
            old = Path(baseline).resolve(strict=True)
        if old == ROOT or sha(old / CORE) != sha(ROOT / CORE):
            raise ValueError("distinct baseline with identical release core required")
        arms["baseline"] = old
    arms.update(off=ROOT, on=ROOT)
    yield arms


def validate(row, label, reference):
    if not (row["passed"] is True and row["organization"] is (label == "on")
            and bool(row["organizationClaims"]) == (label == "on")
            and row["parallelReviews"] and row["simulatedACP"] and row["history"] == 512
            and row["availableMiB"] == 7168 and row["limitMiB"] == 1536 and len(row["affinity"]) == 4
            and row["noReplay"] and row["verifiedReceipts"] == 32 and row["dispatchCount"] == 16
            and row["promptCounts"] == dict(construction=16, review=16)
            and row["promptPeak"] == row["reviewPeak"] == 16
            and row["phase"] == "waiting_user_acceptance" and row["rootState"] in ("waiting", "queued")
            and row["stepStates"] == {f"s{i}": "accepted" for i in range(16)}
            and row["idleChildren"] == 0 and row["treePeakPssKiB"] > 0 and row["childStarts"] > 0
            and tuple(stage["stage"] for stage in row["rounds"]) == PHASES):
        raise ValueError(f"{label}: invalid lifecycle or resource evidence")
    for field in ("workloadDigest", "affinity", "elastic"):
        if row[field] != reference[field]:
            raise ValueError(f"{label}: inconsistent {field}")


def summarize(samples):
    result = {}
    for label in dict.fromkeys(row["arm"] for row in samples):
        rows = [row for row in samples if row["arm"] == label]
        values = {field: [row[field] for row in rows] for field in METRICS}
        for index, name in enumerate(PHASES):
            values[name + "Ms"] = [row["rounds"][index]["elapsedMs"] for row in rows]
        values["claimBatchCount"] = [len(row["claimBatches"]) for row in rows]
        result[label] = {field: dict(median=median(series), worst=max(series))
                         for field, series in values.items()}
    return result


def compare(args, report, temp):
    with checkouts(args.baseline, temp) as arms:
        labels = list(arms)
        reference = None
        for cycle in range(0 if not args.smoke else 1, report["rounds"] + 1):
            offset = max(cycle - 1, 0) % len(labels)
            for label in labels[offset:] + labels[:offset]:
                checkout = arms[label]
                if sha(checkout / CORE) != report["coreSha256"]:
                    raise ValueError("release changed during comparison")
                command = [sys.executable, "-IB", str(WORKER), "--checkout", str(checkout),
                           "--history", "512", "--parallel-reviews", "--profile"]
                if args.compare_claims:
                    command.extend(("--claim-join", str(int(label == "on"))))
                if label == "on" or args.compare_claims:
                    command.append("--organization")
                tamper = (cycle == 0 or args.smoke) and label == "on"
                if tamper:
                    command.append("--check-corruption")
                print(f"cycle={cycle} arm={label}", file=sys.stderr, flush=True)
                start = monotonic()
                job = subprocess.run(command, capture_output=True, text=True, cwd=temp,
                                     env=dict(HOME=str(temp), PATH=os.defpath, TMPDIR=str(temp)))
                row = dict(arm=label, cycle=cycle, exitCode=job.returncode,
                           wallMs=round((monotonic()-start)*1000, 3))
                report["samples"].append(row)
                if job.stderr:
                    row["stderr"] = job.stderr[-4000:]
                row.update(json.loads(job.stdout))
                if job.returncode or (tamper and row.get("tamperRejected") is not True):
                    raise ValueError(f"{label}: failed worker or corruption gate")
                reference = reference or row
                validate(row, "on" if args.compare_claims else label, reference)
                if args.compare_claims and (row.get("claimJoin") != str(int(label == "on"))
                                             or not row.get("claimBatches")):
                    raise ValueError("claim comparison missing mode or samples")
        samples = [r for r in report["samples"] if r["cycle"]]
        if len(samples) != len(labels) * report["rounds"]:
            raise ValueError("missing measured samples")
        if not args.smoke:
            report["summary"] = summarize(samples)
        report["passed"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--compare-claims", action="store_true")
    modes.add_argument("--baseline", help="d6f9120 or a local historical checkout path")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rounds", default=3, type=int)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if args.rounds < 3:
        parser.error("at least three measured rounds required; use --smoke for validation")
    report = dict(compareClaims=args.compare_claims, smoke=args.smoke, rounds=1 if args.smoke else args.rounds,
                  warmups=0 if args.smoke else 1, baseline=args.baseline, coreSha256=sha(ROOT / CORE),
                  python=sys.version.split()[0], simulatedACP=True, clientProcesses=0,
                  userAcceptedGoals=0, costPerAcceptedGoal=None, passed=False, samples=[])
    with args.output.open("x") as handle:
        os.fchmod(handle.fileno(), 0o600)
        try:
            with tempfile.TemporaryDirectory(dir=args.output.resolve().parent) as temp:
                compare(args, report, Path(temp))
        finally:
            json.dump(report, handle, indent=2)
            handle.write("\n")
    print(json.dumps(dict(output=str(args.output), passed=report["passed"], samples=len(report["samples"]))))


if __name__ == "__main__":
    main()
