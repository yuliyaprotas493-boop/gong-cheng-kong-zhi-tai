#!/usr/bin/env python3
"""Linux offline replay guard. Run five fault cases with two fresh readers each.

All jobs use local fake clients and a private resource directory. No input
directory, external connection or provider configuration is accepted.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CASES = ("before-both", "after-first", "after-both", "first-only", "exit-after-send")


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def worker(phase):
    """Run only in a fresh interpreter within the supervisor's temporary directory."""
    root = Path.cwd()
    require(sys.flags.isolated and root == Path.home() and root == Path(os.environ["TMPDIR"])
            and (root / ".offline-replay").is_file(), "expected isolated temporary workspace")
    sys.path.insert(0, str(ROOT / "backend/orca"))
    import model_resources as resources
    from test_model_resources import Fake, ResourceTests

    class Peer(Fake):
        def call(self, method, params, timeout):
            if method == "session/prompt":
                with (root / "submissions").open("a", encoding="ascii") as log:
                    print(self.source["id"], file=log)
                if phase == "exit-after-send":
                    os._exit(71)
            return super().call(method, params, timeout)

    original = resources.atomic_json
    receipt = root / "resource-receipts/job.json"
    faults = []
    limit = 0 if phase == "recover" else (1 if phase == "first-only" else 2)

    def write(path, row):
        if path == receipt and len(faults) < limit and row.get("state") in ("completed", "needs_review"):
            faults.append(row["state"])
            if phase == "after-both" or (phase == "after-first" and len(faults) == 1):
                original(path, row)
            raise BlockingIOError("simulated receipt write failure")
        return original(path, row)

    test = ResourceTests()
    test.setUp()
    test.root = root
    test.factory = lambda source, cwd: Peer(source)
    resources.atomic_json = write
    try:
        try:
            result = test.run_job()
        except BlockingIOError:
            require(len(faults) == 2, "unexpected blocked write")
        else:
            if phase == "recover":
                require(result["state"] in ("completed", "needs_review"), "unresolved recovery")
        require(faults == ["completed", "needs_review"][:limit], "missing fault injection")
    finally:
        resources.atomic_json = original
        test.doCleanups()


def trial(case, collect):
    with tempfile.TemporaryDirectory(prefix="receipt-restart-") as temp:
        root = Path(temp)
        (root / ".offline-replay").touch()
        env = {"HOME": temp, "TMPDIR": temp, "PATH": os.defpath}
        expected = "completed" if case == "after-first" else "needs_review"
        for phase in (case, "recover", "recover"):
            try:
                result = subprocess.run(
                    [sys.executable, "-IB", str(Path(__file__).resolve()), "--worker", phase],
                    cwd=root, env=env, timeout=20,
                )
            finally:
                collect()
            require(result.returncode == (71 if phase == "exit-after-send" else 0),
                    f"{case}: unexpected worker exit during {phase}")
            sent = (root / "submissions").read_text().splitlines()
            require(sent == ["oc"], f"{case}: expected exactly one submission, got {sent}")
            if phase == "recover":
                record = json.loads((root / "resource-receipts/job.json").read_text())
                require(record["state"] == expected, f"{case}: invalid recovery state")
        return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--worker", choices=(*CASES, "recover"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        return worker(args.worker)
    if args.rounds < 1:
        parser.error("rounds must be positive")
    if __package__:
        from .offline_processes import adopt_orphans, collect_orphans
    else:
        from offline_processes import adopt_orphans, collect_orphans
    adopt_orphans()
    states = {}
    for _ in range(args.rounds):
        for case in CASES:
            states[case] = trial(case, collect_orphans)
    print(json.dumps(dict(offline=True, rounds=args.rounds, submissions=args.rounds * len(CASES),
                          readsPerCase=2, recovered=states)))


if __name__ == "__main__":
    main()
