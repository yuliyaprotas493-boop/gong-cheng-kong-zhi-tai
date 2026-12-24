"""记忆压缩与防膨胀：旧胶囊 gzip 归档、保留哈希链可验证、孤儿 blob 回收。

原则（对齐 scripts/data_governance.py）：
- 活跃集只留最近 keep 个胶囊 + 链上第一个（创世）胶囊；
- 历史胶囊 gzip 进 archive/，index.jsonl 记录 seq/integrity/sha256/字节；
- 归档不丢链：verify_chain 把归档索引视作链上节点，prev 链仍可核对；
- 决策不丢：归档前把被归档胶囊中的全部 decisions 合并进
  archive/decisions-ledger.json（按 id 去重，保留 supersedes），
  接手时与最新胶囊 decisions 合并，已定决定不会因压缩消失；
- 默认 dry-run，apply=True 才落盘；删除前先写归档并回读校验。
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

from .canonical import canonical_bytes
from .capsule import atomic_write, list_capsules, load_capsule_file, root_lock


def _decisions_path(root: Path) -> Path:
    return Path(root) / "archive" / "decisions-ledger.json"


def archived_decisions(root: Path) -> list[dict]:
    p = _decisions_path(root)
    return json.loads(p.read_text("utf-8")) if p.exists() else []


def effective_decisions(root: Path, capsule: dict) -> list[dict]:
    merged: dict[str, dict] = {}
    for d in archived_decisions(root) + list(capsule.get("decisions", [])):
        merged[d["id"]] = d
    superseded = {d.get("supersedes") for d in merged.values() if d.get("supersedes")}
    return [merged[k] for k in sorted(merged) if k not in superseded]


def compact(root: Path, *, keep: int = 3, apply: bool = False) -> dict:
    root = Path(root)
    caps = list_capsules(root)
    if len(caps) <= keep + 1:
        return {"apply": apply, "archived": [], "kept": [p.name for p in caps], "reason": "below threshold"}
    victims = caps[1:len(caps) - keep]  # keep genesis + last `keep`
    plan = {"apply": apply, "archived": [p.name for p in victims],
            "kept": [caps[0].name] + [p.name for p in caps[len(caps) - keep:]],
            "bytes_before": sum(p.stat().st_size for p in caps)}
    if not apply:
        return plan
    with root_lock(root):
        arch = root / "archive"
        arch.mkdir(exist_ok=True)
        decisions = {d["id"]: d for d in archived_decisions(root)}
        index_lines = []
        freed = 0
        for p in victims:
            c = load_capsule_file(p)
            raw = p.read_bytes()
            gz = gzip.compress(raw, mtime=0)
            dest = arch / (p.name + ".gz")
            atomic_write(dest, gz)
            if gzip.decompress(dest.read_bytes()) != raw:
                raise RuntimeError(f"archive readback mismatch: {dest}")
            for d in c.get("decisions", []):
                decisions[d["id"]] = d
            index_lines.append(canonical_bytes({
                "seq": c["seq"], "integrity": c["integrity"], "file": dest.name,
                "sha256_raw": hashlib.sha256(raw).hexdigest(), "raw_bytes": len(raw),
                "gz_bytes": len(gz)}))
            freed += len(raw) - len(gz)
        with open(arch / "index.jsonl", "ab") as f:
            for line in index_lines:
                f.write(line + b"\n")
        atomic_write(_decisions_path(root), canonical_bytes([decisions[k] for k in sorted(decisions)]))
        for p in victims:
            p.unlink()
        plan["bytes_saved_vs_raw"] = freed
        plan["decisions_preserved"] = len(decisions)
    return plan


def restore_archived(root: Path, seq: int) -> dict:
    """Read an archived capsule back (verified against its recorded raw sha)."""
    root = Path(root)
    idx = root / "archive" / "index.jsonl"
    for line in idx.read_text("utf-8").splitlines() if idx.exists() else []:
        e = json.loads(line)
        if int(e["seq"]) == seq:
            raw = gzip.decompress((root / "archive" / e["file"]).read_bytes())
            if hashlib.sha256(raw).hexdigest() != e["sha256_raw"]:
                raise RuntimeError("archived capsule corrupted")
            return json.loads(raw)
    raise KeyError(seq)


def prune_orphan_blobs(root: Path, *, apply: bool = False) -> dict:
    """Blobs not referenced by any live or archived capsule are orphans."""
    root = Path(root)
    referenced: set[str] = set()

    def scan(c: dict) -> None:
        for s in c.get("steps", []):
            if s.get("output_blob"):
                referenced.add(s["output_blob"])
        for key in ("plan", "presentation"):
            v = c.get(key) or {}
            for kk in ("structure_blob", "spec_blob"):
                if v.get(kk):
                    referenced.add(v[kk])

    for p in list_capsules(root):
        scan(load_capsule_file(p))
    idx = root / "archive" / "index.jsonl"
    if idx.exists():
        for line in idx.read_text("utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                scan(json.loads(gzip.decompress((root / "archive" / e["file"]).read_bytes())))
    blobs = root / "blobs"
    orphans = sorted(p.name for p in blobs.iterdir() if p.is_file() and p.name not in referenced) \
        if blobs.exists() else []
    if apply:
        for name in orphans:
            (blobs / name).unlink()
    return {"apply": apply, "referenced": len(referenced), "orphans": orphans}


def footprint(root: Path) -> dict:
    root = Path(root)
    total = 0
    files = 0
    for p in root.rglob("*"):
        if p.is_file():
            total += p.stat().st_size
            files += 1
    return {"files": files, "bytes": total,
            "live_capsules": len(list_capsules(root)),
            "archived_capsules": sum(1 for _ in (root / "archive").glob("*.gz")) if (root / "archive").exists() else 0}
