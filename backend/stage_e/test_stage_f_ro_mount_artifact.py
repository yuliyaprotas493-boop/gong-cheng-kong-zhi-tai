"""Zero-LLM tests: read-only project mount and artifact content GET."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
RUNTIME = BACKEND / "runtime-rust" / "target" / "release" / "gen-runtime"
sys.path.insert(0, str(BACKEND))


def invoke(workspace: Path, state: Path, code: str, env=None):
    req = {
        "invocationId": "t-" + str(time.time_ns()),
        "capabilityId": "cmd.python3",
        "input": {"args": ["-c", code]},
        "limits": {"timeoutMs": 30000, "memoryMb": 512},
        "grant": {"capabilities": ["cmd.python3"], "tiers": ["command"], "maxEffect": "exec",
                  "workspace": str(workspace.resolve()), "allowNetwork": False, "sandbox": "required"},
    }
    state.mkdir(parents=True, exist_ok=True)
    p = subprocess.run([str(RUNTIME), "invoke", "--stdin", "--state-dir", str(state)],
                       input=json.dumps(req), capture_output=True, text=True, timeout=60, env=env)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"status": "unknown", "reason": (p.stderr or p.stdout)[:500]}


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


class ProjectMount(unittest.TestCase):
    def test_default_unconfigured_has_no_project_mount(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            env = {k: v for k, v in os.environ.items() if k != "STAGE_E_PROJECT_RO_DIR"}
            rec = invoke(ws, Path(td) / "state", "import os; print('project' in os.listdir('.'))", env)
            self.assertEqual(rec.get("status"), "succeeded", rec)
            self.assertIn("False", rec.get("stdout") or "")

    def test_configured_mount_is_readable_and_writes_fail(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj"
            proj.mkdir()
            (proj / "hello.txt").write_text("readable-project\n")
            subprocess.run(["git", "init", "-q", str(proj)], check=True)
            subprocess.run(["git", "-C", str(proj), "add", "hello.txt"], check=True)
            subprocess.run(["git", "-C", str(proj), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"], check=True)
            before = tree_hash(proj)
            ws = root / "ws"
            ws.mkdir()
            env = {**os.environ, "STAGE_E_PROJECT_RO_DIR": str(proj)}
            rec = invoke(ws, root / "state",
                         "import subprocess; print(open('project/hello.txt').read().strip()); "
                         "print(subprocess.check_output(['git','-C','project','rev-parse','HEAD'], text=True).strip())",
                         env)
            self.assertEqual(rec.get("status"), "succeeded", rec)
            self.assertIn("readable-project", rec.get("stdout") or "")
            head = subprocess.check_output(["git", "-C", str(proj), "rev-parse", "HEAD"], text=True).strip()
            self.assertIn(head, rec.get("stdout") or "")

            recw = invoke(ws, root / "state2",
                          "from pathlib import Path\n"
                          "errs=[]\n"
                          "for op in ('write','create','delete'):\n"
                          "    try:\n"
                          "        if op=='write': Path('project/hello.txt').write_text('changed')\n"
                          "        elif op=='create': Path('project/new.txt').write_text('x')\n"
                          "        else: Path('project/hello.txt').unlink()\n"
                          "        errs.append(op+':wrote')\n"
                          "    except OSError as e:\n"
                          "        errs.append(op+':'+type(e).__name__+':'+str(e))\n"
                          "print('\\n'.join(errs))\n",
                          env)
            out = (recw.get("stdout") or "") + (recw.get("stderr") or "")
            self.assertNotIn(":wrote", out, recw)
            self.assertTrue("Read-only" in out or "EROFS" in out or "Permission" in out or "Errno 30" in out, recw)
            self.assertEqual(tree_hash(proj), before)
            self.assertEqual((proj / "hello.txt").read_text(), "readable-project\n")
            self.assertFalse((proj / "new.txt").exists())

    def test_outside_absolute_path_still_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            rec = invoke(ws, Path(td) / "state", "print(1)")
            req_ws = ws
            # absolute argument outside workspace remains denied
            req = {
                "invocationId": "abs1",
                "capabilityId": "cmd.python3",
                "input": {"args": ["/workspace/gong-cheng-kong-zhi-tai/README.md"]},
                "grant": {"capabilities": ["cmd.python3"], "tiers": ["command"], "maxEffect": "exec",
                          "workspace": str(req_ws.resolve()), "allowNetwork": False, "sandbox": "required"},
            }
            p = subprocess.run([str(RUNTIME), "invoke", "--stdin", "--state-dir", str(Path(td) / "st")],
                               input=json.dumps(req), capture_output=True, text=True, timeout=60)
            rec = json.loads(p.stdout)
            self.assertEqual(rec.get("status"), "denied", rec)
            self.assertIn("outside workspace", rec.get("reason") or "")


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ArtifactGet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        data = root / "data"
        data.mkdir()
        cfg = root / "goals.json"
        cfg.write_text(json.dumps(dict(version=1, db=str(root / "db.sqlite"), dataDir=str(data), goals=[])))
        cls.port = free_port()
        env = {k: v for k, v in os.environ.items() if k != "STAGE_E_TEST_API_KEY"}
        env.pop("STAGE_E_MODEL_ROUTE_FILE", None)
        cls.proc = subprocess.Popen([sys.executable, str(REPO / "backend/orca/goal_web.py"), str(cfg), "--port", str(cls.port)],
                                    cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        cls.base = "http://127.0.0.1:%d" % cls.port
        for _ in range(150):
            try:
                urllib.request.urlopen(cls.base + "/api/stage-e/health", timeout=1).read()
                break
            except Exception:
                if cls.proc.poll() is not None:
                    raise RuntimeError(cls.proc.stdout.read())
                time.sleep(0.1)
        cls.key = (data / ".goal-web-key").read_text().strip()
        cls.data = data

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)
        cls.tmp.cleanup()

    def call(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"raw": raw.decode()}

    def submit(self):
        proposal = {"participants": [{"id": "a", "form": "temporary_executor"}], "units": [{
            "id": "w", "kind": "work", "purpose": "write artifact", "participant": "a", "produces": ["note.md"],
            "run": {"capabilityId": "fn.fs.write", "outputs": ["work/__GOALID__/note.md"],
                    "input": {"path": "work/__GOALID__/note.md", "content": "artifact-body-exact"}}}]}
        body = json.dumps({"text": "artifact view", "proposal": proposal}).encode()
        req = urllib.request.Request(self.base + "/api/stage-e/goals", data=body, method="POST",
                                     headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json",
                                              "Origin": self.base})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())["goalId"]

    def test_artifact_read_auth_escape_and_no_writes(self):
        gid = self.submit()
        rel = f"work/{gid}/note.md"
        auth = {"Authorization": "Bearer " + self.key}
        code, body = self.call(f"/api/stage-e/goals/{gid}/artifact?path={rel}", auth)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["content"], "artifact-body-exact")
        self.assertEqual(body["goalId"], gid)
        self.assertFalse(body["truncated"])
        self.assertEqual(body["sizeBytes"], len("artifact-body-exact"))

        code, _ = self.call(f"/api/stage-e/goals/{gid}/artifact?path={rel}")
        self.assertEqual(code, 403)
        code, _ = self.call(f"/api/stage-e/goals/{gid}/artifact?path={rel}",
                            {"Cookie": "stage_e_session=nope"})
        self.assertEqual(code, 403)

        code, body = self.call(f"/api/stage-e/goals/{gid}/artifact?path=../meta.json", auth)
        self.assertEqual(code, 400, body)
        code, body = self.call(f"/api/stage-e/goals/{gid}/artifact?path=/etc/passwd", auth)
        self.assertEqual(code, 400, body)

        files = self.data / "stage-e" / gid / "files"
        outside = Path(self.tmp.name) / "secret.txt"
        outside.write_text("secret")
        link = files / "escape-link"
        link.symlink_to(outside)
        code, body = self.call(f"/api/stage-e/goals/{gid}/artifact?path=escape-link", auth)
        self.assertEqual(code, 403, body)

        def snap():
            out = {}
            for p in self.data.rglob("*"):
                if p.is_file():
                    st = p.stat()
                    out[str(p)] = (st.st_mtime_ns, st.st_size, hashlib.sha256(p.read_bytes()).hexdigest())
            return out
        before = snap()
        for _ in range(3):
            code, body = self.call(f"/api/stage-e/goals/{gid}/artifact?path={rel}", auth)
            self.assertEqual(code, 200)
        after = snap()
        self.assertEqual(before, after)

    def test_large_artifact_preview_is_bounded(self):
        import builtins
        from stage_e import artifact_view

        gid = self.submit()
        files = self.data / "stage-e" / gid / "files"
        big = files / "big.txt"
        payload = b"A" * (600 * 1024)
        big.write_bytes(payload)

        src = Path(artifact_view.__file__).read_text()
        self.assertNotIn("read_bytes", src)

        reads = []
        real_open = builtins.open

        class Bound:
            def __init__(self, fh):
                self.fh = fh
            def __enter__(self):
                self.fh.__enter__()
                return self
            def __exit__(self, *a):
                return self.fh.__exit__(*a)
            def fileno(self):
                return self.fh.fileno()
            def read(self, n=-1):
                reads.append(n)
                if n is None or n < 0:
                    raise AssertionError("unbounded read")
                return self.fh.read(n)

        def guarded(path, mode="r", *a, **k):
            fh = real_open(path, mode, *a, **k)
            if mode == "rb" and Path(path).name == "big.txt":
                return Bound(fh)
            return fh

        class WB:
            def gdir(self, g):
                return self_data / "stage-e" / g
            def meta(self, g):
                return {}

        self_data = self.data
        builtins.open = guarded
        try:
            code, body, _ = artifact_view.read_artifact(WB(), gid, "big.txt")
        finally:
            builtins.open = real_open
        self.assertEqual(code, 200, body)
        self.assertTrue(body["truncated"])
        self.assertEqual(body["sizeBytes"], 600 * 1024)
        self.assertLessEqual(len(body["content"].encode("utf-8")), 256 * 1024)
        self.assertEqual(reads, [256 * 1024 + 1])

        auth = {"Authorization": "Bearer " + self.key}
        code, body = self.call(f"/api/stage-e/goals/{gid}/artifact?path=big.txt", auth)
        self.assertEqual(code, 200, body)
        self.assertTrue(body["truncated"])
        self.assertEqual(body["sizeBytes"], 600 * 1024)
        self.assertLessEqual(len(body["content"].encode("utf-8")), 256 * 1024)


if __name__ == "__main__":
    unittest.main()
