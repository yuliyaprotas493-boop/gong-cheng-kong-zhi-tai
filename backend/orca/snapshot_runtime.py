"""Bounded lifecycle and verified no-op publishing for the snapshot loop."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import threading
import time

BACKEND = Path(__file__).resolve().parents[1]
WRITER = BACKEND / "hud/publish_web.py"
GUARD = BACKEND / "hud/publish_guard.py"
PROJECTOR = BACKEND / "collector/realtime_public.py"
REALTIME = "realtime-search-live.json"
STABLE = frozenset(("skill-registry-live.json", "sansheng-live.json",
                    "dashboard-live.json", REALTIME, "advisory-live.json"))
_STOP = threading.Event()


class Stopped(Exception):
    """End this watch cycle without running any further stages."""


def _cancel(proc):
    # Each subprocess owns a separate session. Include descendants that may
    # still hold stdout/stderr open after a producer times out.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.communicate(timeout=0.5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=1)
    finally:
        proc.stdout.close()
        proc.stderr.close()


def run(cmd, timeout, env=None):
    if _STOP.is_set():
        raise Stopped
    start = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env, start_new_session=True)
        while True:
            remaining = timeout - (time.monotonic() - start)
            if _STOP.is_set() or remaining <= 0:
                _cancel(proc)
                if _STOP.is_set():
                    raise Stopped
                return dict(ok=False, rc=None, sec=round(time.monotonic() - start, 2),
                            err=f"超时 {timeout}s 已杀")
            try:
                out, err = proc.communicate(timeout=min(remaining, 0.5))
                break
            except subprocess.TimeoutExpired:
                continue
        if _STOP.is_set():
            raise Stopped
        return dict(ok=proc.returncode == 0, rc=proc.returncode,
                    sec=round(time.monotonic() - start, 2),
                    err="" if proc.returncode == 0 else (err or out or "").strip()[-400:])
    except Stopped:
        raise
    except Exception as exc:
        return dict(ok=False, rc=None, sec=round(time.monotonic() - start, 2), err=str(exc)[:400])


def watch_cycles(cycle, state, interval, max_backoff):
    _STOP.clear()

    def halt(*_):
        _STOP.set()

    handlers = {sig: signal.signal(sig, halt) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        while not _STOP.is_set():
            result = cycle(state)
            if not result["ok"] or state["cycles"] % 120 == 0:
                print(json.dumps(result, ensure_ascii=False), flush=True)
            delay = interval if result["ok"] else min(interval * (2 ** min(state["failures"], 4)), max_backoff)
            _STOP.wait(delay)
    except Stopped:
        pass
    finally:
        for sig, previous in handlers.items():
            signal.signal(sig, previous)
        _STOP.clear()


def defer_advisory(script):
    """Shed only the built-in optional diagnostic on a constrained Linux host."""
    if script != BACKEND.parent / "scripts/advisory_live.py":
        return False
    if not Path("/sys/fs/cgroup/cgroup.controllers").is_file():
        return False
    from elastic_host import available_mib
    return available_mib() < 512


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(64 * 1024), b""):
            result.update(chunk)
    return result.digest()


def expected_digest(writer, src):
    if writer != WRITER or src.name != REALTIME:
        return digest(src)
    # Never compare the public summary to private raw bytes. Use the exact
    # projection used by publish_web and fail closed if it cannot be loaded.
    spec = importlib.util.spec_from_file_location("realtime_public", PROJECTOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    public = module.public_projection(json.loads(src.read_text(encoding="utf-8")))
    return hashlib.sha256((json.dumps(public, ensure_ascii=False, indent=1) + "\n").encode()).digest()


def _stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("unstable publishing path")
    return (path.resolve(strict=True), info.st_dev, info.st_ino,
            info.st_ctime_ns, info.st_mtime_ns, info.st_size)


def _inputs(src, outs):
    dependencies = (src, WRITER, GUARD, PROJECTOR) if src.name == REALTIME else (src, WRITER, GUARD)
    boundary = (BACKEND.parent / "public", BACKEND.parent / "dist")
    return tuple(map(_stamp, dependencies)), tuple(o.resolve() for o in (*outs, *boundary))


class PublicationCache:
    """One verified stamp per eligible file. Neither data nor verdicts are cached."""

    def __init__(self):
        self.last = {}

    def publish(self, invoke, writer, data, outs, name):
        src = data / name
        paths = [out / name for out in outs]
        before = None
        previous = self.last.pop(name, None)
        if writer == WRITER and name in STABLE and outs:
            try:
                before = _inputs(src, outs)
                if previous and previous[0] == before and time.monotonic() < previous[2]:
                    if tuple(map(_stamp, paths)) == previous[1]:
                        self.last[name] = previous
                        return dict(ok=True, skipped=True, unchanged=True, rc=None, err="", sec=0)
            except (OSError, ValueError, RuntimeError):
                pass
        cmd = [sys.executable, str(writer)]
        for out in outs:
            cmd += ["--out", str(out)]
        cmd += ["--files", name]
        step = invoke(cmd, timeout=60, env={**os.environ, "CONSOLE_DATA_DIR": str(data)})
        if step["ok"] and before:
            try:
                outputs = tuple(map(_stamp, paths))
                expected = expected_digest(writer, src)
                if (all(digest(path) == expected for path in paths)
                        and outputs == tuple(map(_stamp, paths)) and before == _inputs(src, outs)):
                    self.last[name] = (before, outputs, time.monotonic() + 300)
            except Exception:
                # The caller always validates the current files and freshness,
                # including after a cache hit. Never retain a failed proof.
                pass
        return step
