"""Thin formal HTTP bridge from Stage E to the existing mini-swe-agent adapter.

Runs live under <workbench root>/executor/<runId>. GET handlers only read files.
The model endpoint must be loopback; this bridge never selects a remote provider.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
RUNNER = BACKEND / "miniswe_adapter" / "runner.py"
RATCHET = REPO / "docs" / "size-ratchet.json"
VENV_PY = Path("/workspace/stage-f-evidence/indep/.venv/bin/python")
_LOCK = threading.Lock()
_PROCS: dict[str, subprocess.Popen] = {}


def _root(wb) -> Path:
    return Path(wb.root) / "executor"


def _dir(wb, rid: str) -> Path:
    if not rid or "/" in rid or rid.startswith("."):
        raise KeyError(rid)
    return _root(wb) / rid


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _python() -> str:
    return str(VENV_PY) if VENV_PY.is_file() else sys.executable


def _loopback_base(url: str) -> bool:
    u = urlparse(url)
    return u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost") and bool(u.port)


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=False, ignore=shutil.ignore_patterns(".git", "__pycache__", "target", "node_modules"))


def submit(wb, body: dict):
    text = str(body.get("text") or "").strip()
    source = Path(str(body.get("sourceDir") or ""))
    api = str(body.get("apiBase") or os.environ.get("MINISWE_API_BASE") or "")
    checks = body.get("checks")
    if not text:
        return 400, {"error": "text required"}, "json"
    if not source.is_absolute() or not source.is_dir():
        return 400, {"error": "sourceDir must be an existing absolute directory"}, "json"
    if not _loopback_base(api):
        return 400, {"error": "apiBase must be a loopback http endpoint"}, "json"
    if not isinstance(checks, list) or not checks or any(not isinstance(c, dict) or not c.get("command") for c in checks):
        return 400, {"error": "checks required"}, "json"
    try:
        max_tokens = int(body.get("maxTokens", 20000))
        max_steps = int(body.get("maxSteps", 8))
    except (TypeError, ValueError):
        return 400, {"error": "invalid budget"}, "json"
    if max_tokens < 1 or max_steps < 1:
        return 400, {"error": "budget must be positive"}, "json"
    rid = "x-" + uuid.uuid4().hex[:10]
    d = _dir(wb, rid)
    d.mkdir(parents=True)
    _copy_tree(source, d / "base")
    _copy_tree(source, d / "candidate")
    (d / "task.txt").write_text(text, encoding="utf-8")
    spec = {"runId": rid, "text": text, "sourceDir": str(source), "apiBase": api,
            "maxTokens": max_tokens, "maxSteps": max_steps, "checks": checks,
            "pauseAfterCalls": int(body.get("pauseAfterCalls") or 0)}
    _write(d / "spec.json", spec)
    _write(d / "status.json", {"status": "running"})
    _launch(d, resume=False)
    return 202, {"runId": rid, "goalId": rid, "status": "running"}, "json"


def resume(wb, rid: str):
    d = _dir(wb, rid)
    if not (d / "spec.json").is_file():
        return 404, {"error": "run not found"}, "json"
    st = _read(d / "status.json") or {}
    pid = st.get("pid")
    if st.get("status") == "running" and _alive(pid):
        return 409, {"error": "run still active"}, "json"
    if st.get("status") == "completed":
        return 200, view(wb, rid), "json"
    if _submitted(d) and not _alive(pid):
        _finalize(d)
        return 200, view(wb, rid), "json"
    _write(d / "status.json", {"status": "running"})
    _launch(d, resume=True)
    return 202, {"runId": rid, "goalId": rid, "status": "running", "resumed": True}, "json"


def _launch(d: Path, resume: bool) -> None:
    spec = _read(d / "spec.json")
    env = {k: v for k, v in os.environ.items() if k != "STAGE_E_TEST_API_KEY"}
    env.update({
        "MINISWE_API_BASE": spec["apiBase"],
        "MINISWE_KEY_ENV": "MINISWE_LOCAL_MOCK_KEY",
        "MINISWE_LOCAL_MOCK_KEY": "local-mock",
        "MINISWE_MAX_TOKENS": str(spec["maxTokens"]),
        "MINISWE_MAX_STEPS": str(spec["maxSteps"]),
        "MINISWE_E_GOAL_ID": spec["runId"],
        "MINISWE_PAUSE_AFTER_CALLS": str(spec.get("pauseAfterCalls") or 0),
        "MSWEA_SILENT_STARTUP": "1",
    })
    log = open(d / "runner.log", "ab")
    cmd = [_python(), str(RUNNER), str(d / "run"), str(d / "candidate"), str(d / "task.txt")]
    if resume:
        cmd.append("--resume")
    proc = subprocess.Popen(cmd, cwd=str(BACKEND), env=env, stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)
    _write(d / "status.json", {"status": "running", "pid": proc.pid, "resume": resume})
    with _LOCK:
        _PROCS[spec["runId"]] = proc
    threading.Thread(target=_watch, args=(d, proc), daemon=True).start()


def _watch(d: Path, proc: subprocess.Popen) -> None:
    proc.wait()
    with _LOCK:
        st = _read(d / "status.json") or {}
        if st.get("pid") != proc.pid or st.get("status") != "running":
            return
        if proc.returncode and proc.returncode < 0:
            _write(d / "status.json", {"status": "interrupted", "pid": proc.pid, "exitCode": proc.returncode})
            return
        submitted = _submitted(d)
    if submitted:
        _finalize(d)
    else:
        with _LOCK:
            st = _read(d / "status.json") or {}
            if st.get("pid") == proc.pid and st.get("status") == "running":
                _write(d / "status.json", {"status": "interrupted", "pid": proc.pid, "exitCode": proc.returncode})


def _submitted(d: Path) -> bool:
    traj = _read(d / "run" / "trajectory.json") or {}
    msgs = traj.get("messages") or []
    if not msgs or msgs[-1].get("role") != "exit":
        return False
    status = (msgs[-1].get("extra") or {}).get("exit_status")
    return status == "Submitted"


def _finalize(d: Path) -> None:
    from miniswe_adapter import host_acceptance
    spec = _read(d / "spec.json")
    result = host_acceptance.accept(d / "base", d / "candidate", spec["checks"], RATCHET)
    _write(d / "acceptance.json", result)
    files = d / "files"
    files.mkdir(exist_ok=True)
    diff = subprocess.run(["diff", "-ruN", str(d / "base"), str(d / "candidate")], capture_output=True, text=True)
    (files / "candidate.diff").write_text(diff.stdout or "", encoding="utf-8")
    report = ["# executor report", "passed=" + str(bool(result.get("passed"))),
              "revision=" + str(result.get("candidateRevision")), "", diff.stdout or ""]
    (files / "report.md").write_text("\n".join(report), encoding="utf-8")
    status = "completed" if result.get("passed") else "rejected"
    _write(d / "status.json", {"status": status, "accepted": bool(result.get("passed"))})


def _receipts(d: Path) -> list:
    p = d / "run" / "unified-receipts.jsonl"
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def view(wb, rid: str) -> dict:
    d = _dir(wb, rid)
    spec = _read(d / "spec.json")
    if not spec:
        raise KeyError(rid)
    st = _read(d / "status.json") or {}
    status = st.get("status") or "unknown"
    if status == "running" and st.get("pid") and not _alive(st.get("pid")):
        status = "interrupted"
    state = _read(d / "run" / "adapter-state.json") or {}
    calls = int(state.get("modelCalls") or 0)
    acc = _read(d / "acceptance.json")
    report = d / "files" / "report.md"
    present = report.is_file() and report.stat().st_size > 0
    if status == "completed":
        label = "真实任务通过 · 独立验收通过"
    elif status == "rejected":
        label = "独立验收未通过"
    elif status == "interrupted":
        label = "已中断，可从检查点恢复"
    else:
        label = "执行中"
    basis = "unknown_model_cost" if calls > 0 else "local_zero_cost"
    arts = []
    if (d / "files").is_dir():
        for f in sorted((d / "files").iterdir()):
            if f.is_file():
                arts.append({"path": f.name, "bytes": f.stat().st_size})
    return {
        "runId": rid, "goalId": rid, "status": status, "verdictLabel": label,
        "deliverable": {"path": "report.md" if present else "", "present": present,
                         "sizeBytes": report.stat().st_size if present else 0},
        "cost": {"spentMicros": None if calls > 0 else 0, "known": calls == 0},
        "costBasis": basis,
        "modelCalls": calls,
        "usage": {k: state.get(k) for k in ("modelCalls", "totalTokens", "tokensUnknownCalls", "sandboxActions")},
        "receipts": _receipts(d),
        "acceptance": acc,
        "artifacts": arts,
        "pid": st.get("pid"),
    }


def read_artifact(wb, rid: str, rel: str | None):
    d = _dir(wb, rid)
    if not (d / "spec.json").is_file():
        return 404, {"error": "run not found"}, "json"
    if not rel:
        return 400, {"error": "path required"}, "json"
    if "\0" in rel or rel.startswith("/") or ".." in Path(rel).parts or ".." in rel.split("/"):
        return 400, {"error": "invalid path"}, "json"
    root = (d / "files").resolve()
    target = root / rel
    if target.is_symlink():
        return 403, {"error": "symlink rejected"}, "json"
    try:
        resolved = target.resolve()
    except OSError:
        return 404, {"error": "artifact not found"}, "json"
    if resolved != root and root not in resolved.parents:
        return 403, {"error": "path escapes files directory"}, "json"
    if not resolved.is_file():
        return 404, {"error": "artifact not found"}, "json"
    limit = 256 * 1024
    with open(resolved, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        raw = f.read(limit + 1)
    return 200, {"goalId": rid, "path": rel, "sizeBytes": size,
                 "truncated": len(raw) > limit or size > limit,
                 "content": raw[:limit].decode("utf-8", errors="replace")}, "json"


def dispatch_get(wb, parts, query):
    # /api/stage-e/executor/runs/<id> or .../artifact
    if len(parts) >= 5 and parts[:4] == ["api", "stage-e", "executor", "runs"]:
        rid = parts[4]
        try:
            if len(parts) == 5:
                return 200, view(wb, rid), "json"
            if len(parts) == 6 and parts[5] == "artifact":
                rel = (query or {}).get("path", [""])[0]
                return read_artifact(wb, rid, rel)
        except KeyError:
            return 404, {"error": "run not found"}, "json"
    return None


def dispatch_post(wb, path, parts, body):
    if path == "/api/stage-e/executor/runs":
        return submit(wb, body)
    if len(parts) == 6 and parts[:4] == ["api", "stage-e", "executor", "runs"] and parts[5] == "resume":
        try:
            return resume(wb, parts[4])
        except KeyError:
            return 404, {"error": "run not found"}, "json"
    return None
