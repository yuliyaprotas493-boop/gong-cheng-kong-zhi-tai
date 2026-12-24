"""Workspace Continuity Capsule（工作现场连续性胶囊）——捕获、封存、校验。

胶囊是**投影，不是账本**：每个事实都带指向权威来源的引用与哈希
（git 提交、账本文件、产物文件、D 阶段授权/预算记录）。新会话恢复时
必须重新对照权威来源，胶囊自身永远不产生新的执行权限。

存储布局（root 建议放 backend/data/stage-e-continuity/<goal_id>/，
该目录已被 .gitignore 忽略，真实运行数据不进公开仓）：

  root/
    blobs/<sha256>            内容寻址对象（步骤输出、长文本）
    capsules/<seq>-<sha>.json 封存胶囊（不可变，原子写入）
    ledger.jsonl              追加式交接账本（哈希链）
    HEAD                      最新胶囊指针
    workspace/                由调用方放置的工作产物
    archive/                  压缩归档（见 compact）
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from .chain_archive import archived_index, archived_prev
from .canonical import (SCHEMA_VERSION, canonical_bytes, digest, find_secret_shapes,
                        sha256_file)

CAPSULE_SCHEMA = "stage-e.continuity.capsule"
LEDGER_SCHEMA = "stage-e.continuity.ledger-entry"

# 步骤状态机（与 D5 恢复口径一致）：
#   pending   未开始
#   running   已领取/已发出，结果未知 —— 恢复时绝不自动重放
#   done      已完成且有产物哈希
#   failed    明确失败（可按授权重试，但需显式决定）
#   unknown   结果不明 —— 转人工核对，保留原预留
#   blocked   等待外部决定
STEP_STATES = ("pending", "running", "done", "failed", "unknown", "blocked")

REQUIRED_TOP = (
    "schema", "schema_version", "goal_id", "seq", "prev", "created_at",
    "producer", "goal", "decisions", "plan", "steps", "artifacts", "calls",
    "authorization", "budget", "organization", "presentation", "environment",
    "sources", "open_questions", "next_actions", "integrity",
)


class CapsuleError(ValueError):
    pass


class IntegrityError(CapsuleError):
    pass


# ---------------------------------------------------------------- storage

def ensure_root(root: Path) -> Path:
    root = Path(root)
    for sub in ("blobs", "capsules", "archive"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


@contextmanager
def root_lock(root: Path, timeout: float = 10.0):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError("continuity root lock timeout")
                time.sleep(0.02)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def atomic_write(path: Path, payload: bytes) -> None:
    path = Path(path)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def put_blob(root: Path, data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    import hashlib
    h = hashlib.sha256(data).hexdigest()
    p = Path(root) / "blobs" / h
    if not p.exists():
        atomic_write(p, data)
    return h


def get_blob(root: Path, h: str) -> bytes:
    p = Path(root) / "blobs" / h
    data = p.read_bytes()
    import hashlib
    if hashlib.sha256(data).hexdigest() != h:
        raise IntegrityError(f"blob corrupted: {h}")
    return data


# ---------------------------------------------------------------- git facts

def git_facts(repo: Path | None) -> dict:
    if repo is None:
        return {"available": False}
    repo = Path(repo)

    def run(*args: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *args], check=True,
                              capture_output=True, text=True, timeout=20).stdout.strip()

    try:
        head = run("rev-parse", "HEAD")
        branch = run("rev-parse", "--abbrev-ref", "HEAD")
        status = run("status", "--porcelain")
    except (subprocess.SubprocessError, OSError):
        return {"available": False}
    dirty = sorted(line[3:] for line in status.splitlines() if line.strip())
    return {"available": True, "head": head, "branch": branch,
            "dirty_paths": dirty[:200], "dirty_count": len(dirty)}


# ---------------------------------------------------------------- build

def new_capsule(goal_id: str, *, goal: dict, producer: dict) -> dict:
    """Create an unsealed draft. Callers fill sections, then seal()."""
    return {
        "schema": CAPSULE_SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "goal_id": goal_id,
        "seq": 0,
        "prev": None,
        "created_at": int(time.time()),
        "producer": dict(producer),   # {session, model, track} 仅记录，不作授权
        "goal": dict(goal),           # {text, intent_generation, acceptance[], boundaries[]}
        "decisions": [],              # [{id, text, by, at, supersedes?}] 已定决定，接手者不得重议
        "plan": {"structure": None, "generated_by": None},  # 第1/2路生成的工作结构（原样保存）
        "steps": [],                  # [{id, title, state, depends_on[], output_blob?, output_digest?, evidence[], attempts, call_id?}]
        "artifacts": [],              # [{path, sha256, bytes, role}]
        "calls": [],                  # [{call_id, kind, state: sent|completed|unknown|unsent, receipt_digest?, cost_micros?}]
        "authorization": {"boundaries": [], "allowed_write_roots": [], "forbidden_branches": ["main"],
                          "source_ref": None},
        "budget": {"unit": "micros", "cap_micros": None, "spent_micros": 0, "held_micros": 0,
                   "extra_paid_api": False, "source_ref": None},
        "organization": {"seats": [], "relations": []},   # 第2路工位与责任关系快照
        "presentation": {"spec": None, "spec_digest": None},  # 第4路生成界面规格
        "environment": {"git": {"available": False}, "capabilities": []},  # 第3路能力清单
        "sources": [],                # [{kind, ref, sha256}] 权威来源指纹
        "open_questions": [],         # 只有确实需要用户决定的事项
        "next_actions": [],
        "integrity": None,
    }


def _body(capsule: dict) -> dict:
    return {k: v for k, v in capsule.items() if k != "integrity"}


def compute_integrity(capsule: dict) -> str:
    return digest(_body(capsule))


def validate_shape(capsule: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(capsule, dict):
        return ["capsule is not an object"]
    for k in REQUIRED_TOP:
        if k not in capsule:
            errors.append(f"missing field: {k}")
    if errors:
        return errors
    if capsule["schema"] != CAPSULE_SCHEMA:
        errors.append("unknown schema")
    if capsule["schema_version"] != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version {capsule['schema_version']}")
    if not isinstance(capsule["seq"], int) or capsule["seq"] < 1:
        errors.append("seq must be >= 1")
    ids = set()
    for s in capsule["steps"]:
        if not isinstance(s, dict) or "id" not in s or s.get("state") not in STEP_STATES:
            errors.append(f"bad step: {s!r}"[:200])
            continue
        if s["id"] in ids:
            errors.append(f"duplicate step id {s['id']}")
        ids.add(s["id"])
    for s in capsule["steps"]:
        for d in s.get("depends_on", []) if isinstance(s, dict) else []:
            if d not in ids:
                errors.append(f"step {s.get('id')} depends on unknown {d}")
    for c in capsule["calls"]:
        if c.get("state") not in ("sent", "completed", "unknown", "unsent"):
            errors.append(f"bad call state: {c!r}"[:200])
    return errors


def seal(root: Path, draft: dict, *, repo: Path | None = None,
         artifacts_base: Path | None = None) -> dict:
    """Seal a draft as the next capsule in the chain and append the ledger.

    - seq 单调递增，prev 指向上一胶囊完整性哈希（哈希链）。
    - 产物列表按 artifacts_base 重新计算 sha256（不信任调用方申报）。
    - 含疑似凭据即拒绝。
    """
    root = ensure_root(root)
    with root_lock(root):
        head = read_head(root)
        capsule = json.loads(canonical_bytes({**draft, "integrity": None}))
        capsule["seq"] = (head["seq"] + 1) if head else 1
        capsule["prev"] = head["integrity"] if head else None
        if repo is not None:
            capsule.setdefault("environment", {})["git"] = git_facts(repo)
        if artifacts_base is not None:
            refreshed = []
            for a in capsule.get("artifacts", []):
                p = _safe_join(Path(artifacts_base), a["path"])
                if p.is_file():
                    refreshed.append({**a, "sha256": sha256_file(p), "bytes": p.stat().st_size,
                                      "present": True})
                else:
                    refreshed.append({**a, "sha256": None, "bytes": None, "present": False})
            capsule["artifacts"] = refreshed
        capsule["integrity"] = None
        errs = validate_shape({**capsule, "seq": max(1, capsule["seq"])})
        if errs:
            raise CapsuleError("; ".join(errs))
        hits = find_secret_shapes(_body(capsule))
        if hits:
            raise CapsuleError("secret-shaped content refused at: " + ", ".join(hits))
        capsule["integrity"] = compute_integrity(capsule)
        payload = canonical_bytes(capsule)
        name = f"{capsule['seq']:06d}-{capsule['integrity']}.json"
        atomic_write(root / "capsules" / name, payload)
        entry = {"schema": LEDGER_SCHEMA, "seq": capsule["seq"], "capsule": name,
                 "integrity": capsule["integrity"], "prev": capsule["prev"],
                 "created_at": capsule["created_at"],
                 "producer": capsule.get("producer", {})}
        entry["entry_hash"] = digest(entry)
        with open(root / "ledger.jsonl", "ab") as f:
            f.write(canonical_bytes(entry) + b"\n")
            f.flush()
            os.fsync(f.fileno())
        atomic_write(root / "HEAD", canonical_bytes(
            {"seq": capsule["seq"], "capsule": name, "integrity": capsule["integrity"]}))
        return capsule


def _safe_join(base: Path, rel: str) -> Path:
    if os.path.isabs(rel):
        raise CapsuleError(f"absolute artifact path refused: {rel}")
    p = (base / rel).resolve()
    b = base.resolve()
    if b != p and b not in p.parents:
        raise CapsuleError(f"artifact path escapes base: {rel}")
    return p


def read_head(root: Path) -> dict | None:
    p = Path(root) / "HEAD"
    if not p.exists():
        return None
    return json.loads(p.read_text("utf-8"))


def load_capsule_file(path: Path) -> dict:
    raw = Path(path).read_bytes()
    capsule = json.loads(raw)
    if canonical_bytes(capsule) != raw:
        raise IntegrityError(f"capsule not in canonical form: {path}")
    return capsule


def list_capsules(root: Path) -> list[Path]:
    d = Path(root) / "capsules"
    return sorted(d.glob("*-*.json")) if d.exists() else []


# ---------------------------------------------------------------- verify chain

def verify_chain(root: Path) -> dict:
    """Verify every capsule's integrity, canonical form, and the hash chain.

    也核对 ledger.jsonl 的 entry_hash 与 prev 链。返回结构化结果。
    """
    root = Path(root)
    problems: list[str] = []
    caps = []
    for p in list_capsules(root):
        try:
            c = load_capsule_file(p)
        except (IntegrityError, json.JSONDecodeError) as e:
            problems.append(f"{p.name}: {e}")
            continue
        if compute_integrity(c) != c.get("integrity"):
            problems.append(f"{p.name}: integrity mismatch (tampered)")
        if p.name != f"{c['seq']:06d}-{c.get('integrity')}.json":
            problems.append(f"{p.name}: filename does not match content")
        errs = validate_shape(c)
        problems.extend(f"{p.name}: {e}" for e in errs)
        caps.append(c)
    caps.sort(key=lambda c: c["seq"])
    archived = archived_index(root)
    arch_prev = archived_prev(root, compute_integrity)
    # 链节点 = 活跃胶囊 + 已归档胶囊（归档索引保留 seq→integrity）
    nodes: dict[int, tuple[str, str | None]] = {c["seq"]: (c["integrity"], c["prev"]) for c in caps}
    for sq, integ in archived.items():
        if sq in nodes:
            problems.append(f"seq {sq}: present both live and archived")
        nodes.setdefault(sq, (integ, arch_prev.get(sq)))
    prev = None
    for i, sq in enumerate(sorted(nodes), start=1):
        integ, prv = nodes[sq]
        if sq != i:
            problems.append(f"seq gap or duplicate at {sq} (expected {i})")
        if prv != prev:
            problems.append(f"seq {sq}: prev hash mismatch")
        prev = integ
    ledger = root / "ledger.jsonl"
    entries = []
    if ledger.exists():
        for n, line in enumerate(ledger.read_bytes().splitlines(), start=1):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                problems.append(f"ledger line {n}: invalid json")
                continue
            eh = e.pop("entry_hash", None)
            if digest(e) != eh:
                problems.append(f"ledger line {n}: entry_hash mismatch")
            entries.append(e)
    by_seq = {c["seq"]: c for c in caps}
    for e in entries:
        c = by_seq.get(e["seq"])
        if c is None:
            if archived.get(e["seq"]) != e["integrity"]:
                problems.append(f"ledger seq {e['seq']}: capsule missing and not archived")
        elif c["integrity"] != e["integrity"]:
            problems.append(f"ledger seq {e['seq']}: capsule integrity differs")
    head = read_head(root)
    if caps and (not head or head.get("integrity") != caps[-1]["integrity"]):
        problems.append("HEAD does not point at latest capsule")
    return {"ok": not problems, "capsules": len(caps), "ledger_entries": len(entries),
            "archived": len(archived), "problems": problems}
