"""Stage E Round 6 · 状态原生工作区与版本化候选副本（State over Action）。

- 每个目标拥有已提交工作区 files/work/<goalId>/ 与隔离候选副本 candidate/。
- 全部文件读写与补丁操作严格限制在 candidate/ 路径牢笼内（拒绝 ..、绝对路径与符号链接逃逸）。
- 仅当确定性提交门通过后，promote_candidate 才会把候选副本的净变更提交到正式工作区。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

IGNORE_DIRS = {"__pycache__", ".pytest_cache", ".env-internal"}
IGNORE_EXTS = {".pyc", ".pyo"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def count_lines(path: Path) -> int:
    try:
        with path.open("rb") as f:
            data = f.read()
        return 0 if not data else data.count(b"\n") + (0 if data.endswith(b"\n") else 1)
    except OSError:
        return 0


def safe_rel(raw: str) -> str:
    p = str(raw or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or p.startswith("/") or p in (".", ".."):
        raise ValueError(f"非法相对路径: {raw!r}")
    parts = [seg for seg in p.split("/") if seg]
    if not parts or any(seg in (".", "..") for seg in parts):
        raise ValueError(f"路径不得越界或包含父目录引用: {raw!r}")
    return "/".join(parts)


def resolve_in_dir(root: Path, rel_path: str) -> tuple[str, Path]:
    rel = safe_rel(rel_path)
    root_res = root.resolve()
    target = (root_res / rel).resolve()
    if target != root_res and root_res not in target.parents:
        raise ValueError(f"路径越出工作区边界: {rel_path!r}")
    return rel, target


def snapshot_dir(root: Path) -> dict[str, dict]:
    snap: dict[str, dict] = {}
    if not root.is_dir():
        return snap
    root_res = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_res):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS)
        for name in sorted(filenames):
            if Path(name).suffix in IGNORE_EXTS:
                continue
            full = Path(dirpath) / name
            if not full.is_file() or full.is_symlink():
                continue
            rel = full.relative_to(root_res).as_posix()
            snap[rel] = {"sha256": sha256_file(full), "bytes": full.stat().st_size, "lines": count_lines(full)}
    return snap


def init_candidate(gdir: Path, gid: str, seed_files: dict[str, str] | None = None) -> dict:
    committed = gdir / "files" / "work" / gid
    candidate = gdir / "candidate"
    logs_dir = gdir / "env-logs"
    committed.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    if candidate.exists():
        shutil.rmtree(candidate)
    shutil.copytree(committed, candidate)
    if isinstance(seed_files, dict):
        for raw_rel, content in seed_files.items():
            rel, target = resolve_in_dir(candidate, raw_rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8")
            # Seed files also exist in committed base so diff only shows agent mutations
            _, base_target = resolve_in_dir(committed, rel)
            base_target.parent.mkdir(parents=True, exist_ok=True)
            base_target.write_text(str(content), encoding="utf-8")
    base_manifest = snapshot_dir(committed)
    (gdir / "state-base.json").write_text(json.dumps(base_manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return base_manifest


def load_base_manifest(gdir: Path) -> dict[str, dict]:
    p = gdir / "state-base.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text("utf-8"))
    except json.JSONDecodeError:
        return {}


def compute_diff(base_manifest: dict[str, dict], candidate_dir: Path) -> dict:
    now = snapshot_dir(candidate_dir)
    created, modified, deleted = [], [], []
    for rel, info in sorted(now.items()):
        if rel not in base_manifest:
            created.append({"path": rel, **info})
        elif base_manifest[rel].get("sha256") != info["sha256"]:
            modified.append({"path": rel, **info, "prevSha256": base_manifest[rel].get("sha256")})
    for rel, info in sorted(base_manifest.items()):
        if rel not in now:
            deleted.append({"path": rel, "prevSha256": info.get("sha256"), "prevBytes": info.get("bytes", 0)})
    return {
        "created": created,
        "modified": modified,
        "deleted": deleted,
        "summary": {"created": len(created), "modified": len(modified), "deleted": len(deleted)},
    }


def list_files(candidate_dir: Path, subdir: str = "", max_entries: int = 200) -> dict:
    base = candidate_dir.resolve()
    target = base if not subdir or subdir in (".", "./") else resolve_in_dir(base, subdir)[1]
    if not target.is_dir():
        return {"ok": False, "error": f"目录不存在: {subdir!r}", "files": []}
    snap = snapshot_dir(target)
    prefix = "" if target == base else target.relative_to(base).as_posix() + "/"
    entries = [{"path": prefix + rel, "bytes": info["bytes"], "lines": info["lines"]}
               for rel, info in sorted(snap.items())[:max_entries]]
    return {"ok": True, "total": len(snap), "truncated": len(snap) > max_entries, "files": entries}


def read_file_slice(candidate_dir: Path, logs_dir: Path, rel_path: str, offset: int = 1, limit: int = 120) -> dict:
    raw = str(rel_path or "").strip()
    if raw.startswith("env-logs/"):
        rel, target = resolve_in_dir(logs_dir, raw[len("env-logs/"):])
        display = "env-logs/" + rel
    else:
        rel, target = resolve_in_dir(candidate_dir, raw)
        display = rel
    if not target.is_file():
        return {"ok": False, "error": f"文件不存在: {display}"}
    text = target.read_text("utf-8", errors="replace")
    lines = text.splitlines()
    start = max(1, int(offset or 1))
    lim = max(1, min(int(limit or 120), 400))
    slice_lines = lines[start - 1:start - 1 + lim]
    content = "\n".join(f"{start + i}: {ln}" for i, ln in enumerate(slice_lines))
    if len(content) > 16000:
        content = content[:16000] + "\n...[truncated]"
    return {"ok": True, "path": display, "totalLines": len(lines), "offset": start,
            "returnedLines": len(slice_lines), "truncated": (start - 1 + lim) < len(lines), "content": content}


def write_candidate_file(candidate_dir: Path, rel_path: str, content: str) -> dict:
    rel, target = resolve_in_dir(candidate_dir, rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = str(content)
    target.write_text(text, encoding="utf-8")
    return {"ok": True, "path": rel, "bytes": target.stat().st_size,
            "lines": count_lines(target), "sha256": sha256_file(target)}


def patch_candidate_file(candidate_dir: Path, rel_path: str, old_text: str, new_text: str,
                         replace_all: bool = False) -> dict:
    rel, target = resolve_in_dir(candidate_dir, rel_path)
    if not target.is_file():
        return {"ok": False, "error": f"文件不存在: {rel}"}
    src = target.read_text("utf-8")
    if not old_text:
        return {"ok": False, "error": "old_text 不能为空"}
    cnt = src.count(old_text)
    if cnt == 0:
        return {"ok": False, "error": "未找到匹配的 old_text；请用 read_file 核对精确文本后再修补"}
    if cnt > 1 and not replace_all:
        return {"ok": False, "error": f"old_text 出现 {cnt} 次且 replace_all=false；请提供更多上下文或设 replace_all=true"}
    updated = src.replace(old_text, new_text) if replace_all else src.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    return {"ok": True, "path": rel, "replacements": cnt if replace_all else 1,
            "bytes": target.stat().st_size, "lines": count_lines(target), "sha256": sha256_file(target)}


def promote_candidate(candidate_dir: Path, committed_dir: Path, base_manifest: dict[str, dict]) -> dict:
    diff = compute_diff(base_manifest, candidate_dir)
    committed_dir.mkdir(parents=True, exist_ok=True)
    for item in diff["created"] + diff["modified"]:
        rel = item["path"]
        _, src = resolve_in_dir(candidate_dir, rel)
        _, dst = resolve_in_dir(committed_dir, rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    for item in diff["deleted"]:
        rel = item["path"]
        _, dst = resolve_in_dir(committed_dir, rel)
        if dst.is_file():
            dst.unlink()
    return diff
