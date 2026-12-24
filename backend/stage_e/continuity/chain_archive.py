"""Archived-capsule index readers used by capsule.verify_chain.

Split out of capsule.py to respect the repository's 400-line ceiling for new files.
A missing or corrupted archive yields no prev entry, so the chain check reports a mismatch.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path


def archived_prev(root: Path, compute_integrity) -> dict:
    """prev hash of each archived capsule, read from the gzip archive and checked."""
    idx = Path(root) / "archive" / "index.jsonl"
    out: dict = {}
    if idx.exists():
        for line in idx.read_text("utf-8").splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            try:
                raw = gzip.decompress((Path(root) / "archive" / e["file"]).read_bytes())
                c = json.loads(raw)
            except (OSError, ValueError, KeyError):
                continue
            if hashlib.sha256(raw).hexdigest() != e.get("sha256_raw") or compute_integrity(c) != c.get("integrity"):
                continue
            out[int(e["seq"])] = c.get("prev")
    return out


def archived_index(root: Path) -> dict:
    idx = Path(root) / "archive" / "index.jsonl"
    out: dict = {}
    if idx.exists():
        for line in idx.read_text("utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                out[int(e["seq"])] = e["integrity"]
    return out
