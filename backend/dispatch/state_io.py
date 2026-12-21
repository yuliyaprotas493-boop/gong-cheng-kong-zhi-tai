#!/usr/bin/env python3
"""Dispatch state persistence (extracted from dispatch.py for size ratchet)."""
import json
import os as _os
import pathlib
import datetime
import subprocess
import sys
import threading
import tempfile

HERE = pathlib.Path(__file__).parent


def load_state():
    p = HERE / "state.json"
    return json.loads(p.read_text()) if p.exists() else {"parked": {}, "usage": {}}


def atomic_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with _os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=1)
            out.flush()
            _os.fsync(out.fileno())
        _os.replace(tmp, path)
    finally:
        if _os.path.exists(tmp):
            _os.unlink(tmp)


def save_state(s):
    atomic_json(HERE / "state.json", s)


OWN_BUCKET = set(filter(None, _os.environ.get("DISPATCH_OWN_BUCKET", "").split(",")))
EXCLUDE = set(filter(None, _os.environ.get("DISPATCH_EXCLUDE", "").split(",")))


def free_models():
    p = subprocess.run(["curl", "-fsS", "-m", "20", "https://opencode.ai/zen/v1/models"],
                       capture_output=True, text=True, check=True)
    ids = [m["id"] for m in json.loads(p.stdout)["data"]]
    return list(dict.fromkeys(i for i in ids if isinstance(i, str) and i.endswith("-free") and i not in EXCLUDE))



def next_reset():
    # Conservative historical default for this adapter only. Actual reset time
    # must be supplied by an authoritative provider adapter when available.
    return (datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            + datetime.timedelta(days=1)).timestamp()


_CC_LOCK = threading.Lock()
_CC_PREPARE = None


def _prepare_prompt(task, model):
    """Lazy-load context compiler hook; disable switch checked before import."""
    if _os.environ.get("CONTEXT_COMPILER_DISABLE", "").strip().lower() in ("1", "true", "yes"):
        return task["prompt"]
    global _CC_PREPARE
    if _CC_PREPARE is None:
        with _CC_LOCK:
            if _CC_PREPARE is None:
                root = str(HERE.parent.parent)
                if root not in sys.path:
                    sys.path.insert(0, root)
                from backend.context_compiler.dispatch_prompt_hook import prepare_prompt
                _CC_PREPARE = prepare_prompt
    return _CC_PREPARE(task, model)
