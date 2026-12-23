"""Offline comparison of forced full fallback and normal proof reads.

Run with python3 -IB scripts/benchmark_goal_proof_projection.py.
The comparison forces the current reader's canonical fallback on the same
ledger. This is not an emulation of any historical revision.
"""
import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
from time import perf_counter_ns
from unittest.mock import patch


def offline(event, args):
    if event == "socket.connect":
        raise AssertionError("network disabled")
    if event == "subprocess.Popen" and Path(args[0]).name != "console-core":
        raise AssertionError("only the existing local console-core is allowed")


def count_reads(projection, db, call, expected):
    """Instrument a separate, untimed repeat. Count successful projections only."""
    counts = dict(fullReads=0, projections=0, offsetHits=0)
    read = projection.JsonSnapshot.read
    project = projection._try_projection
    lookup = projection.lookup

    def full(snapshot):
        if snapshot.path == db:
            counts["fullReads"] += 1
        return read(snapshot)

    def narrow(cls, path, *args, **kwargs):
        result = project(cls, path, *args, **kwargs)
        if path == db and result is not None:
            counts["projections"] += 1
        return result

    def cached(key, *args, **kwargs):
        result = lookup(key, *args, **kwargs)
        if key[0] == db and result is not None:
            counts["offsetHits"] += 1
        return result

    with patch.object(projection.JsonSnapshot, "read", full), \
            patch.object(projection, "_try_projection", narrow), \
            patch.object(projection, "lookup", cached):
        if call() != expected:
            raise AssertionError("instrumented result changed")
    if not counts["fullReads"] + counts["projections"]:
        raise AssertionError("no ledger read observed")
    return counts


def compare(projection, db, call, expected, rounds):
    timings = {"fullFallback": [], "normal": []}

    def mode(name):
        if name == "normal":
            return nullcontext()
        return patch.object(projection, "_try_projection", lambda *a, **kw: None)

    # Untimed warmup, then alternate order to limit first-reader bias.
    for i in range(rounds + 1):
        for name in list(timings)[::1 if i % 2 else -1]:
            with mode(name):
                start = perf_counter_ns()
                result = call()
                elapsed = perf_counter_ns() - start
            if result != expected:
                raise AssertionError("proof output changed")
            if i:
                timings[name].append(elapsed)
    report = {}
    for name, values in timings.items():
        with mode(name):
            counts = count_reads(projection, db, call, expected)
        report[name] = dict(medianMs=round(median(values)/1e6, 3), **counts)
    return report


def benchmark(rounds):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "orca"))
    import test_goal_proof_projection as fixture
    from channel_tasks import ChannelTasks
    import goal_wakeup as wake

    with fixture.finished_goal() as case:
        cfg = wake.read_config(case.path)
        root = ChannelTasks(case.db).get_task(case.goal)
        contract = root["goalContract"]["contract"]
        actions = dict(
            plan=lambda: fixture.accepted_cost.receipts_match(
                case.db, case.root, contract, [], unit="CNY", keys=set(), goal_id=case.goal),
            dispatch=lambda: fixture.delegated_goal.dispatchable(cfg, case.row, root),
            evidence=lambda: fixture.delegated_goal.evidence(cfg, case.row, root, readonly=True),
            status=lambda: case.command("status"))
        baseline = {}
        results = []
        for history in (0, 512):
            if history:
                fixture.add_archive(case, history)
            before = fixture.ledger_state(case.db)
            if not history:
                baseline = {key: call() for key, call in actions.items()}
                if not (baseline["plan"] and baseline["dispatch"] and baseline["evidence"]["ready"]
                        and baseline["status"]["canAccept"]):
                    raise AssertionError("fixture did not reach verified delivery")
            measured = {name: compare(fixture.projection, case.db, call, baseline[name], rounds)
                        for name, call in actions.items()}
            if before != fixture.ledger_state(case.db):
                raise AssertionError("channel ledger changed")
            results.append(dict(history=history, bytes=len(before[-1]), operations=measured,
                                outputsMatch=True, channelLedgerUnchanged=True))
    return dict(rounds=rounds, countsPerUntimedCall=True, results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 100:
        parser.error("--rounds must be in [1, 100]")
    sys.addaudithook(offline)
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
        print(json.dumps(benchmark(args.rounds), indent=2))


if __name__ == "__main__":
    main()
