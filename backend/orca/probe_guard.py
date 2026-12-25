"""State-aware failure cooldown for the opencode model-window probe.

A failed opencode model probe used to be retried on every snapshot cycle. This module records the failure
(time + fingerprint of the probe executable resolution) so repeated cycles skip the probe while the failure
is fresh AND the probe conditions are unchanged. Re-probe happens when:
- the cooldown (TTL) expires,
- the probe conditions change (opencode appears/disappears, path, mtime, size, or PATH changes),
- the failure record is removed (explicit reset).
Failure semantics are unchanged: callers still fall back to the old cache or an empty result.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

FAIL_COOLDOWN_SEC = int(os.environ.get("OPENCODE_PROBE_FAIL_COOLDOWN_SEC", "300") or 300)


def fingerprint(path_env: str) -> str:
    exe = shutil.which("opencode", path=path_env)
    if not exe:
        return "missing|" + path_env
    try:
        st = os.stat(exe)
        return f"{exe}|{st.st_mtime_ns}|{st.st_size}|{path_env}"
    except OSError:
        return "missing|" + path_env


def _fail_path(cache_path) -> Path:
    return Path(str(cache_path) + ".probe-failure.json")


def should_skip(cache_path, path_env: str, now: float | None = None) -> bool:
    try:
        rec = json.loads(_fail_path(cache_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    now = time.time() if now is None else now
    failed_at = rec.get("failedAt")
    if not isinstance(failed_at, (int, float)) or now < failed_at:
        return False
    if now - failed_at >= FAIL_COOLDOWN_SEC:
        return False
    return rec.get("fingerprint") == fingerprint(path_env)


def note_failure(cache_path, path_env: str) -> None:
    p = _fail_path(cache_path)
    tmp = Path(str(p) + f".tmp{os.getpid()}")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"failedAt": time.time(), "fingerprint": fingerprint(path_env)}), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def clear_failure(cache_path) -> None:
    try:
        _fail_path(cache_path).unlink()
    except OSError:
        pass
