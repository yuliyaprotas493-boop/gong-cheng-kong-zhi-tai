#!/usr/bin/env python3
"""组织信息防膨胀治理（2026-12-20 绽定：不能一直积累，信息庞大后面会崩）。

口径：
- 正式人数 = 三省六部制度席位 14；集群临时 Agent 是小弟，登记用完释放归档，
  不进正式人数、不在活跃集里累积。
- 活跃集与归档分离：活跃文件只留近期/未完，历史进 backend/data/archive/
  按日期 gzip 压缩 + index.jsonl 索引（sha256/条数/字节），可查可回滚。
- 账本 commitments.json 是唯一真相（版本+指纹），本程序绝不改账本；
  完成条目归档只出计划，须走 execution_loop 正规迁移另行批准。
- 默认 dry-run；--apply 才落盘。落盘前整文件备份到 archive/backup-<ts>/，
  原子替换（tmp+os.replace），workers 归档持 workers-live.json.lock flock。
- 容量水位：inventory 对超阈值文件报警 exit 1，不静默。
"""
import argparse
import fcntl
import gzip
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "backend" / "data"
ARCHIVE = DATA / "archive"

# 轮转策略：文件 -> 活跃集保留尾行数（尾行是各探针/看护的判定依据，必须留）
ROTATE = {
    "succession-probe.jsonl": 40,      # 每行约55KB，探针只读尾行
    "relay-alarms.jsonl": 1000,
    "collector-watch.log": 1000,
    "quota-history.jsonl": 500,
    "ensure-loops.jsonl": 200,         # ensure_watch 核近两锚点，200行足够
    "learning/learning-triggers.jsonl": 500,
    "patrol-summary-tail.jsonl": 200,
    "idle-refill-shadow.jsonl": 200,
}
# 水位阈值（字节）：超了 inventory 报警
WATER = {
    "succession-probe.jsonl": 4_000_000,
    "relay-alarms.jsonl": 2_000_000,
    "commitments.json": 6_000_000,
    "workers-live.json": 300_000,
    "tasks-live.json": 2_500_000,
    "sessions-live.json": 600_000,
    "collector-watch.log": 1_000_000,
}
WORKERS_KEEP_FINISHED = 50      # 已完成小弟活跃集最多留最近50条
WORKERS_KEEP_HOURS = 24         # 或24小时内完成/心跳的


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def archive_blob(name: str, payload: bytes, meta: dict, apply: bool) -> dict:
    """历史段 gzip 入归档 + 索引。返回索引条目。"""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    rel = f"{day}/{name}.{ts}.gz"
    entry = {"file": name, "archive": rel, "bytes": len(payload),
             "sha256": sha256(payload), "at": ts, **meta}
    if apply:
        dest = ARCHIVE / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(dest, "wb") as f:
            f.write(payload)
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        with open(ARCHIVE / "index.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def backup(path: Path, apply: bool) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rel = f"backup-{ts}/{path.name}"
    if apply and path.exists():
        dest = ARCHIVE / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(path.read_bytes())
    return rel


def atomic_write(path: Path, payload: bytes):
    tmp = path.with_suffix(path.suffix + ".gov-tmp")
    with open(tmp, "wb") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    dfd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def rotate_file(rel: str, keep: int, apply: bool) -> dict:
    path = DATA / rel
    if not path.exists():
        return {"file": rel, "missing": True}
    raw = path.read_bytes()
    if raw and not raw.endswith(b"\n"):
        # 残缺尾行=可能有写端正在 append，拒轮转防撕裂/丢写，下轮再来
        return {"file": rel, "skipped": "incomplete-tail-line",
                "bytes": len(raw)}
    lines = raw.splitlines(keepends=True)
    if len(lines) <= keep:
        return {"file": rel, "lines": len(lines), "bytes": len(raw),
                "rotated": 0}
    head, tail = b"".join(lines[:-keep]), b"".join(lines[-keep:])
    entry = archive_blob(rel.replace("/", "_"), head,
                         {"lines": len(lines) - keep, "kind": "log-rotate"},
                         apply)
    bak = backup(path, apply)
    if apply:
        atomic_write(path, tail)
    return {"file": rel, "lines_before": len(lines), "lines_after": keep,
            "bytes_before": len(raw), "bytes_after": len(tail),
            "archived": entry, "backup": bak}


def _parse_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0


def archive_workers(apply: bool, now=None) -> dict:
    path = DATA / "workers-live.json"
    now = now or time.time()
    lock_f = None
    if apply:
        lock_f = open(str(path) + ".lock", "a+")
        fcntl.flock(lock_f, fcntl.LOCK_EX)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        workers = doc.get("workers", [])
        finished = [w for w in workers if w.get("finishedAt")]
        active = [w for w in workers if not w.get("finishedAt")]
        finished.sort(key=lambda w: _parse_ts(w.get("finishedAt")), reverse=True)
        keep, drop = [], []
        for i, w in enumerate(finished):
            # 小弟用完释放：已完成只留最近50条供对账，其余归档（不按24h全留，
            # 否则一天几百条照样膨胀）
            (keep if i < WORKERS_KEEP_FINISHED else drop).append(w)
        result = {"file": "workers-live.json", "before": len(workers),
                  "active_unfinished": len(active), "keep_finished": len(keep),
                  "archive_finished": len(drop),
                  "bytes_before": path.stat().st_size}
        if drop:
            payload = json.dumps(drop, ensure_ascii=False).encode()
            result["archived"] = archive_blob(
                "workers-finished.json", payload,
                {"lines": len(drop), "kind": "workers-archive"}, apply)
            result["backup"] = backup(path, apply)
            if apply:
                doc["workers"] = active + keep
                atomic_write(path, json.dumps(doc, ensure_ascii=False).encode())
                result["bytes_after"] = path.stat().st_size
        return result
    finally:
        if lock_f:
            fcntl.flock(lock_f, fcntl.LOCK_UN)
            lock_f.close()


def inventory() -> dict:
    rows, alarms = [], []
    for rel, cap in WATER.items():
        p = DATA / rel
        size = p.stat().st_size if p.exists() else 0
        rows.append({"file": rel, "bytes": size, "cap": cap,
                     "over": size > cap})
        if size > cap:
            alarms.append(rel)
    total = sum(f.stat().st_size for f in DATA.rglob("*") if f.is_file()
                and "archive" not in f.parts)
    ledger = {}
    cp = DATA / "commitments.json"
    if cp.exists():
        c = json.loads(cp.read_text(encoding="utf-8"))
        items = c.get("commitments", [])
        from collections import Counter
        ledger = {"total": len(items),
                  "by_status": dict(Counter(x.get("状态") for x in items)),
                  "version": (c.get("meta") or {}).get("version"),
                  "note": "账本唯一真相，本程序不改；完成条目归档须走正规迁移"}
    return {"data_bytes_excl_archive": total, "files": rows,
            "alarms": alarms, "ledger": ledger,
            "archive_bytes": sum(f.stat().st_size for f in ARCHIVE.rglob("*")
                                 if f.is_file()) if ARCHIVE.exists() else 0}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["inventory", "rotate", "workers", "all"])
    ap.add_argument("--apply", action="store_true",
                    help="真落盘（默认 dry-run 只报计划）")
    args = ap.parse_args(argv)
    # 全局单实例锁：治理程序自身不双跑（哨兵文件永不替换）
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    lock_f = open(ARCHIVE / ".governance.lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"error": "governance already running"}))
        return 2
    out = {"apply": args.apply}
    if args.cmd in ("inventory", "all"):
        out["inventory"] = inventory()
    if args.cmd in ("rotate", "all"):
        out["rotate"] = [rotate_file(r, k, args.apply)
                         for r, k in ROTATE.items()]
    if args.cmd in ("workers", "all"):
        out["workers"] = archive_workers(args.apply)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if args.cmd == "inventory" and out["inventory"]["alarms"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
