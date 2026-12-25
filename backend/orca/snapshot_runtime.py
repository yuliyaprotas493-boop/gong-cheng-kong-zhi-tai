"""Bounded lifecycle and verified no-op publishing for the snapshot loop."""
from functools import lru_cache
import hashlib
import importlib.util
import json
import logging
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


def _signal_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        return  # Group exited. Caller still reaps the child and closes pipes.


def _cancel(proc):
    _signal_group(proc.pid, signal.SIGTERM)
    try:
        proc.communicate(timeout=0.5)
    except subprocess.TimeoutExpired:
        _signal_group(proc.pid, signal.SIGKILL)
        proc.wait(timeout=1)
    finally:
        proc.stdout.close()
        proc.stderr.close()


def _inprocess_publish(cmd, env):
    """publish_web.py invocations run in-process (same publish() code, same data dir, same exit semantics)
    instead of spawning a new interpreter per published file. Returns None when cmd is not a plain publish."""
    try:
        args = [str(c) for c in cmd]
        if len(args) < 2 or Path(args[1]).resolve() != WRITER.resolve() or Path(args[0]).name[:6] != "python":
            return None
        rest = args[2:]
        outs, files, i = [], None, 0
        while i < len(rest):
            if rest[i] == "--out" and i + 1 < len(rest):
                outs.append(rest[i + 1]); i += 2
            elif rest[i] == "--files":
                files = []; i += 1
                while i < len(rest) and not rest[i].startswith("--"):
                    files.append(rest[i]); i += 1
            else:
                return None
        if not files:
            return None
        start = time.monotonic()
        import importlib.util as _ilu
        global _PUBLISH_MOD
        if _PUBLISH_MOD is None:
            if str(WRITER.parent) not in sys.path:
                sys.path.insert(0, str(WRITER.parent))
            spec = _ilu.spec_from_file_location("publish_web_inprocess", WRITER)
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _PUBLISH_MOD = mod
        mod = _PUBLISH_MOD
        e = env if env is not None else os.environ
        data_dir = Path(e.get("CONSOLE_DATA_DIR") or mod.DATA)
        if not outs:
            outs = [e.get("CONSOLE_PRIVATE_OUT", str(Path.home() / ".local/share/console-private-web"))]
        saved = os.environ.get("CONSOLE_HEALTH_SRC")
        if env is not None:
            if "CONSOLE_HEALTH_SRC" in env:
                os.environ["CONSOLE_HEALTH_SRC"] = env["CONSOLE_HEALTH_SRC"]
            else:
                os.environ.pop("CONSOLE_HEALTH_SRC", None)
        try:
            rows, missing = mod.publish(files, outs, data_dir=data_dir)
        finally:
            if env is not None:
                if saved is None:
                    os.environ.pop("CONSOLE_HEALTH_SRC", None)
                else:
                    os.environ["CONSOLE_HEALTH_SRC"] = saved
        rc = 1 if missing else 0
        return dict(ok=rc == 0, rc=rc, sec=round(time.monotonic() - start, 2),
                    err="" if rc == 0 else ("missing: " + " ".join(missing))[-400:], inProcess=True)
    except Exception:
        return None  # fall back to the subprocess path


_PUBLISH_MOD = None


def run(cmd, timeout, env=None):
    if _STOP.is_set():
        raise Stopped
    local = _inprocess_publish(cmd, env)
    if local is not None:
        return local
    start = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env, start_new_session=True)
        remaining = timeout - (time.monotonic() - start)
        while True:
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
                remaining = timeout - (time.monotonic() - start)
        if _STOP.is_set():
            raise Stopped
        return dict(ok=proc.returncode == 0, rc=proc.returncode,
                    sec=round(time.monotonic() - start, 2),
                    err="" if proc.returncode == 0 else (err or out or "").strip()[-400:])
    except Stopped:
        raise
    except Exception as exc:
        return dict(ok=False, rc=None, sec=round(time.monotonic() - start, 2), err=str(exc)[:400])


def _bound_logs():
    """Each watch cycle: bound inherited-fd logs (snapshot-loop.log, context-worker.log) in the data dir."""
    try:
        import log_bound
        data = Path(os.environ.get("CONSOLE_DATA_DIR") or BACKEND / "data")
        log_bound.bound_runtime_logs(data, BACKEND / "orca")
    except Exception:
        logging.getLogger(__name__).warning("runtime log bound skipped")


def watch_cycles(cycle, state, interval, max_backoff):
    _STOP.clear()

    def halt(*_):
        _STOP.set()
    handlers = {sig: signal.signal(sig, halt) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        while not _STOP.is_set():
            _bound_logs()
            result = cycle(state)
            if not result["ok"] or state["cycles"] % 120 == 0:
                print(json.dumps(result, ensure_ascii=False), flush=True)
            delay = interval if result["ok"] else min(interval * (2 ** min(state["failures"], 4)), max_backoff)
            _STOP.wait(delay)
    except Stopped:
        return
    finally:
        for sig, previous in handlers.items():
            signal.signal(sig, previous)
        _STOP.clear()


def defer_advisory(script):
    """Defer only the built-in diagnostic."""
    if (script != BACKEND.parent / "scripts/advisory_live.py"
            or not Path("/sys/fs/cgroup/cgroup.controllers").is_file()):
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
    # Compare only the public projection, never private raw bytes.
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


@lru_cache(maxsize=2)
def _warn_once(message):
    logging.getLogger(__name__).warning(message)


def _norm(v):
    if isinstance(v, (list, tuple)):
        return tuple(_norm(x) for x in v)
    if isinstance(v, Path):
        return str(v)
    return v


class PublicationCache:
    """Only verified stamps, never contents or verdicts."""
    def __init__(self):
        self.last = {}
        self._loaded = set()

    def _disk(self, data):
        return Path(data) / ".snapshot-publication-cache.json"

    def _load(self, data):
        key = str(data)
        if key in self._loaded:
            return
        self._loaded.add(key)
        try:
            doc = json.loads(self._disk(data).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for name, rec in (doc.items() if isinstance(doc, dict) else []):
            try:
                before, outputs, expires = rec
                before = tuple(tuple(tuple(x) if isinstance(x, list) else x for x in part) for part in before)
                outputs = tuple(tuple(x) for x in outputs)
                self.last.setdefault(name, (before, outputs, ("wall", float(expires))))
            except (TypeError, ValueError):
                continue

    def _save(self, data):
        doc = {}
        for name, (before, outputs, exp) in self.last.items():
            wall = exp[1] if isinstance(exp, tuple) else time.time() + max(0.0, exp - time.monotonic())
            doc[name] = [before, outputs, wall]
        try:
            tmp = Path(str(self._disk(data)) + f".tmp{os.getpid()}")
            tmp.write_text(json.dumps(doc, default=str), encoding="utf-8")
            os.replace(tmp, self._disk(data))
        except (OSError, TypeError):
            pass

    @staticmethod
    def _fresh(previous):
        exp = previous[2]
        if isinstance(exp, tuple):
            return time.time() < exp[1]
        return time.monotonic() < exp

    def publish(self, invoke, writer, data, outs, name):
        src = data / name
        paths = [out / name for out in outs]
        before = None
        self._load(data)
        previous = self.last.pop(name, None)
        if writer == WRITER and name in STABLE and outs:
            try:
                before = _inputs(src, outs)
                if previous and _norm(previous[0]) == _norm(before) and self._fresh(previous):
                    if _norm(tuple(map(_stamp, paths))) == _norm(previous[1]) and \
                            all(digest(path) == expected_digest(writer, src) for path in paths):
                        self.last[name] = previous
                        return dict(ok=True, skipped=True, unchanged=True, rc=None, err="", sec=0)
            except (OSError, ValueError, RuntimeError):
                _warn_once("Snapshot stamp unavailable, publishing normally")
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
                    self._save(data)
            except Exception:
                _warn_once("Snapshot verification failed, leaving result uncached")
        return step
