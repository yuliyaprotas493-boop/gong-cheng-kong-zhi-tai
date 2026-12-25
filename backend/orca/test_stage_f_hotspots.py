"""Zero-LLM acceptance for Stage F hotspots: bounded logs, probe cooldown, spawn/scan reduction."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import log_bound  # noqa: E402
import probe_guard  # noqa: E402

WORKER = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
import log_bound
path, wid, n, cap = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
for i in range(n):
    log_bound.append_bounded(path, json.dumps({"w": wid, "i": i, "pad": "y" * 60}), cap=cap, keep=int(sys.argv[6]))
'''


def _records(path: Path):
    recs, bad = [], 0
    files = [path] + sorted(p for p in path.parent.glob(path.name + ".*") if p.suffix[1:].isdigit())
    for f in files:
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                recs.append(json.loads(line))
            except ValueError:
                bad += 1
    return recs, bad, files


class LogBoundTests(unittest.TestCase):
    def test_rotation_keeps_lines_and_bounds_total(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "context-log.jsonl"
            cap, keep = 4096, 3
            for i in range(400):
                log_bound.append_bounded(p, json.dumps({"i": i, "pad": "z" * 50}), cap=cap, keep=keep)
            sizes = [f.stat().st_size for f in [p] + list(p.parent.glob(p.name + ".*")) if f.suffix != ".lock" and f.exists()]
            self.assertLessEqual(p.stat().st_size, cap)
            self.assertLessEqual(log_bound.total_bytes(p), (keep + 1) * cap)
            gens = [f for f in p.parent.glob(p.name + ".*") if f.suffix[1:].isdigit()]
            self.assertLessEqual(len(gens), keep)
            self.assertTrue(sizes)

    def test_multiprocess_concurrent_rotation_loses_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "context-log.jsonl"
            workers, per, cap, keep = 8, 300, 8192, 64
            wpath = Path(td) / "w.py"
            wpath.write_text(WORKER)
            procs = [subprocess.Popen([sys.executable, str(wpath), str(HERE), str(p), str(w), str(per), str(cap), str(keep)])
                     for w in range(workers)]
            for pr in procs:
                self.assertEqual(pr.wait(timeout=120), 0)
            recs, bad, files = _records(p)
            ids = [(r["w"], r["i"]) for r in recs]
            expected = {(w, i) for w in range(workers) for i in range(per)}
            self.assertEqual(bad, 0, "corrupted lines")
            self.assertEqual(len(ids), len(set(ids)), "duplicated records")
            self.assertEqual(set(ids), expected, "lost records")
            self.assertGreater(len([f for f in files if f.exists()]), 1, "rotation must have happened")
            self.assertLessEqual(p.stat().st_size, cap + 200)
            self.assertLessEqual(log_bound.total_bytes(p), (keep + 1) * (cap + 200))

    def test_multiprocess_bounded_when_retention_exceeded(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "context-log.jsonl"
            workers, per, cap, keep = 6, 400, 4096, 3
            wpath = Path(td) / "w.py"
            wpath.write_text(WORKER)
            procs = [subprocess.Popen([sys.executable, str(wpath), str(HERE), str(p), str(w), str(per), str(cap), str(keep)])
                     for w in range(workers)]
            for pr in procs:
                self.assertEqual(pr.wait(timeout=120), 0)
            recs, bad, files = _records(p)
            ids = [(r["w"], r["i"]) for r in recs]
            self.assertEqual(bad, 0)
            self.assertEqual(len(ids), len(set(ids)))
            gens = [f for f in p.parent.glob(p.name + ".*") if f.suffix[1:].isdigit()]
            self.assertLessEqual(len(gens), keep)
            self.assertLessEqual(log_bound.total_bytes(p), (keep + 1) * (cap + 200))
            # retention is bounded, so a slow worker's last record may already be rotated out;
            # whatever survives must be intact records that were actually written
            self.assertTrue(set(ids) <= {(w, i) for w in range(workers) for i in range(per)})
            self.assertTrue(ids)

    def test_startup_enforces_cap_on_existing_oversized_log(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "context-log.jsonl"
            with p.open("w") as f:
                i = 0
                while p.stat().st_size < 530_000:
                    f.write(json.dumps({"event": "seed", "i": i, "pad": "x" * 80}) + "\n")
                    i += 1
            env = {**os.environ, "CONSOLE_DATA_DIR": td}
            r = subprocess.run([sys.executable, str(HERE / "context_guard.py"), "--read-only"], env=env,
                               capture_output=True, text=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            self.assertLessEqual(p.stat().st_size, 512 * 1024)
            self.assertTrue(Path(str(p) + ".1").exists())
            self.assertGreater(Path(str(p) + ".1").stat().st_size, 512 * 1024)


class ProbeGuardTests(unittest.TestCase):
    def test_cooldown_state_change_ttl_and_reset(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td) / "context-models.json"
            bindir = Path(td) / "bin"
            bindir.mkdir()
            path_env = str(bindir)
            self.assertFalse(probe_guard.should_skip(cache, path_env))
            probe_guard.note_failure(cache, path_env)
            self.assertTrue(probe_guard.should_skip(cache, path_env))
            # state change: opencode appears
            exe = bindir / "opencode"
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
            self.assertFalse(probe_guard.should_skip(cache, path_env))
            probe_guard.note_failure(cache, path_env)
            self.assertTrue(probe_guard.should_skip(cache, path_env))
            # TTL expiry
            self.assertFalse(probe_guard.should_skip(cache, path_env, now=time.time() + probe_guard.FAIL_COOLDOWN_SEC + 1))
            # explicit reset
            probe_guard.clear_failure(cache)
            self.assertFalse(probe_guard.should_skip(cache, path_env))




class ProbeCycleTests(unittest.TestCase):
    def test_failed_probe_runs_once_then_reprobes_on_reset_and_state_change(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data, bindir = root / "data", root / "bin"
            data.mkdir(); bindir.mkdir()
            calls = root / "calls"
            exe = bindir / "opencode"
            exe.write_text("#!/bin/sh\necho call >> " + str(calls) + "\nexit 1\n")
            exe.chmod(0o755)
            env = {**os.environ, "CONSOLE_DATA_DIR": str(data), "PATH": str(bindir) + ":" + os.environ.get("PATH", "")}

            def cycle():
                r = subprocess.run([sys.executable, str(HERE / "context_guard.py"), "--read-only"], env=env,
                                   capture_output=True, text=True, timeout=180)
                self.assertEqual(r.returncode, 0, r.stderr[-400:])

            def ncalls():
                return len(calls.read_text().splitlines()) if calls.exists() else 0

            for _ in range(5):
                cycle()
            self.assertEqual(ncalls(), 1, "5 cycles with unchanged failing probe must probe once")
            (data / "context-models.json.probe-failure.json").unlink()
            cycle()
            self.assertEqual(ncalls(), 2, "explicit reset must re-probe")
            cycle()
            self.assertEqual(ncalls(), 2)
            time.sleep(0.01)
            exe.write_text("#!/bin/sh\necho call >> " + str(calls) + "\nexit 1\n# changed\n")
            exe.chmod(0o755)
            cycle()
            self.assertEqual(ncalls(), 3, "probe executable change must re-probe")
            rec = data / "context-models.json.probe-failure.json"
            doc = json.loads(rec.read_text())
            doc["failedAt"] = time.time() - probe_guard.FAIL_COOLDOWN_SEC - 5
            rec.write_text(json.dumps(doc))
            cycle()
            self.assertEqual(ncalls(), 4, "TTL expiry must re-probe")


class DataDirTests(unittest.TestCase):
    def test_default_data_dir_resolution(self):
        code = "import context_guard, snapshot_loop; print(context_guard.DATA); print(snapshot_loop.DATA)"
        env = {k: v for k, v in os.environ.items() if k != "CONSOLE_DATA_DIR"}
        r = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        lines = r.stdout.strip().splitlines()
        self.assertEqual(Path(lines[0]).resolve(), (HERE.parent / "data").resolve())
        self.assertEqual(Path(lines[1]).resolve(), (HERE.parent / "data").resolve())

if __name__ == "__main__":
    unittest.main()
