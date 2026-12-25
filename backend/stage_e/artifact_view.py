"""Read-only artifact content view for one Stage E goal."""
from __future__ import annotations

import os
from pathlib import Path

MAX_PREVIEW = 256 * 1024


def read_artifact(wb, gid: str, rel: str | None):
    if not rel:
        return 400, {"error": "path required"}, "json"
    if "\0" in rel or "\x00" in rel:
        return 400, {"error": "invalid path"}, "json"
    if rel.startswith("/") or rel.startswith("\\"):
        return 400, {"error": "absolute path rejected"}, "json"
    parts = Path(rel).parts
    if any(p == ".." for p in parts) or ".." in rel.split("/"):
        return 400, {"error": "parent traversal rejected"}, "json"
    try:
        root = (wb.gdir(gid) / "files").resolve()
        wb.meta(gid)
    except KeyError:
        return 404, {"error": "workspace not found"}, "json"
    cur = root
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            try:
                target = cur.resolve()
            except OSError:
                return 403, {"error": "symlink rejected"}, "json"
            if target != root and root not in target.parents:
                return 403, {"error": "symlink escapes files directory"}, "json"
    target = (root / rel)
    try:
        resolved = target.resolve()
    except OSError:
        return 404, {"error": "artifact not found"}, "json"
    if resolved != root and root not in resolved.parents:
        return 403, {"error": "path escapes files directory"}, "json"
    if not resolved.is_file():
        return 404, {"error": "artifact not found"}, "json"
    with open(resolved, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        raw = f.read(MAX_PREVIEW + 1)
    truncated = len(raw) > MAX_PREVIEW or size > MAX_PREVIEW
    text = raw[:MAX_PREVIEW].decode("utf-8", errors="replace")
    return 200, {"goalId": gid, "path": rel, "sizeBytes": size, "truncated": truncated, "content": text}, "json"
