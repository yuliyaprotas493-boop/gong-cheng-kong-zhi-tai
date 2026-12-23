"""Measure context maps, accounting imports and test output in fresh processes.

Linux only. Run against a *trusted* local checkout. No provider, project
ledger, or user content is needed. The fixtures are generated in a private
temporary directory, outside the measured child processes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
from time import monotonic

SCRIPT = Path(__file__).resolve()
CASES = ("context", "accounting", "verifier")


def fixtures(home):
    root = home / "sources"
    root.mkdir()
    source = ("#" + "x"*4000 + "🚀\n").encode()
    for i in range(4096):
        (root / f"s{i:04}.py").write_bytes(source)
    delta = b'{"kind":"delta","seat":"a","tokens":{"input":1}}\n'
    observation = b'{"kind":"observation","seat":"abc","meta":"' + b'x'*200 + b'"}\n'
    with (home/"usage.jsonl").open("wb") as stream:
        for _ in range(1000):
            stream.write(delta + observation*99)
    (home/"test_chatter.py").write_text('''import unittest, sys
class Chatter(unittest.TestCase):
    def test_chatter(self):
        chunk = "v" * 16384
        for _ in range(4096):
            print(chunk)
            print(chunk, file=sys.stderr)
        self.assertTrue(True)
''', encoding="utf-8")


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def measure(case, checkout, cap):
    size = cap << 20
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    check(all(x == resource.RLIM_INFINITY or x >= size for x in (soft, hard)), "inherited limit too small")
    resource.setrlimit(resource.RLIMIT_AS, (size, size))
    sys.path.insert(0, str(checkout))
    sys.path.insert(0, str(checkout/"scripts"))
    sys.path.insert(0, str(checkout/"backend/orca"))

    def audit(event, args):
        if event in ("socket.connect", "socket.getaddrinfo", "os.system"):
            raise RuntimeError("unexpected external operation")
        if event == "subprocess.Popen" and (case != "verifier" or args[1][:3] != [sys.executable, "-I", "-c"]):
            raise RuntimeError("unexpected subprocess")

    sys.addaudithook(audit)
    if case == "context":
        from backend.context_compiler import symbol_map
        start = monotonic()
        result = symbol_map.compile_repo_map("sources", token_budget=2048)
        elapsed = monotonic()-start
        check(result["total_scanned_files"] == 4096 and 0 < result["map_tokens"] <= 2048, "map incomplete")
        digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
        details = dict(files=4096, selected=len(result["selected_files"]), mapSha256=digest)
    elif case == "accounting":
        import genai_spans as spans
        spans.utc_now_iso = lambda: "2026-12-19T12:34:00.000Z"
        db = spans.open_db(":memory:")
        try:
            start = monotonic()
            stats = spans.import_from_cost_ledger(db, Path("usage.jsonl"), price_map={})
            elapsed = monotonic()-start
            check(stats == dict(imported=1000, skipped_duplicate=0, skipped_non_delta=99000,
                                malformed=0, rejected=0), "incomplete accounting sample")
            digest = hashlib.sha256()
            count = 0
            for row in db.execute("SELECT * FROM spans ORDER BY span_id"):
                digest.update(json.dumps(tuple(row)).encode())
                count += 1
            check(count == 1000, "missing spans")
            details = dict(statistics=stats, rowsSha256=digest.hexdigest())
        finally:
            db.close()
    else:
        import trusted_verifier
        start = monotonic()
        result = trusted_verifier._run_one_test_file(Path("test_chatter.py").resolve(), 30)
        elapsed = monotonic()-start
        check(result["ok"] and result["ran_count"] == result["discovered_count"] == 1,
              "isolated runner failed the verbose test")
        details = dict(outputPayloadMiB=128, tests=result["ran_count"])
    who = resource.RUSAGE_CHILDREN if case == "verifier" else resource.RUSAGE_SELF
    return dict(**details, peakKiB=resource.getrusage(who).ru_maxrss, elapsedMs=round(elapsed*1000, 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=SCRIPT.parents[1])
    parser.add_argument("--as-mib", type=int, choices=(96, 128, 256, 512), default=96)
    parser.add_argument("--worker", choices=CASES, help=argparse.SUPPRESS)
    opts = parser.parse_args()
    tree = opts.checkout.resolve()
    if opts.worker:
        check(sys.flags.isolated, "use the front end of this benchmark")
        print(json.dumps(measure(opts.worker, tree, opts.as_mib)))
        return
    with tempfile.TemporaryDirectory(prefix="support-memory-") as tmp:
        fixtures(Path(tmp))
        report = {"asLimitMiB": opts.as_mib}
        for case in CASES:
            raw = subprocess.check_output(
                [sys.executable, "-IB", str(SCRIPT), "--checkout", str(tree),
                 "--as-mib", str(opts.as_mib), "--worker", case],
                cwd=tmp, env=dict(PATH=os.defpath, HOME=tmp, TMPDIR=tmp), timeout=120)
            report[case] = json.loads(raw)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
