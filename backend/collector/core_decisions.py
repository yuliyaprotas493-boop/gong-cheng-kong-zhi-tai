"""One transport for the local, pure Rust decision kernels.

Do not pass user text, credentials, environment or file paths to a decision.
Only select the legacy CLI before sending. Ambiguous replies fail closed.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


def _load():
    # The older channel and goal entry points load this module by absolute path.
    # Use their exact name so all surfaces share a single bounded process.
    name = "console_batch_check"
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).resolve().parents[1] / "batch_check.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return sys.modules.setdefault(name, module)


batch = _load()


def judge(binary, check, case, errors, timeout, unavailable):
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise unavailable(f"binary_missing_or_not_executable: {binary}")
    try:
        if batch is not None and hasattr(batch, "stream_single"):
            try:
                result = batch.stream_single(binary, check, case, errors, timeout)
            except batch.BatchUnavailable as exc:
                raise unavailable(str(exc)) from exc
            if result is not None:
                return result
        proc = subprocess.run([str(binary), check + "-check", "--stdin"],
                              input=json.dumps({"cases": [case]}, ensure_ascii=False),
                              capture_output=True, text=True, timeout=timeout,
                              env={"PATH": os.environ["PATH"]} if os.environ.get("PATH") else {})
    except subprocess.TimeoutExpired:
        raise unavailable(f"timeout_{timeout}s") from None
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise unavailable(f"spawn_or_encode_error: {type(exc).__name__}") from exc
    try:
        doc = json.loads(proc.stdout)
        if (proc.returncode == 0 and isinstance(doc, dict) and doc.get("ok") is True
                and isinstance(doc.get("results"), list) and len(doc["results"]) == 1
                and isinstance(doc["results"][0], dict)):
            return doc["results"][0]
    except (ValueError, RecursionError):
        raise unavailable(f"malformed_output: {check} rc={proc.returncode}") from None
    raise unavailable(f"malformed_output: {check} rc={proc.returncode}")
