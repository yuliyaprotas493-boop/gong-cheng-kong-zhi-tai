#!/usr/bin/env python3
"""隔离试备与恢复验收 (2026-12-21, 自 backup.py 抽出守棘轮)。
复用 backup 的清单/收集/校验单真源, 不复制口径。"""
import fcntl, json, os, shutil, time
from datetime import datetime, timezone
from pathlib import Path
import backup as bk
from backup import (AUTHORITY_FILES, BACKUP_DIRNAME, REQUIRED_FILES,
                    SECRET_RES, collect_sources, default_base,
                    latest_snapshot, now_iso, parse_ok, sha256_bytes,
                    verify_snapshot)

def trial_backup(base=None, trial_dir=None, now=None):
    """隔离试备: 写显式隔离目录, 不 prune、不写 backup-status 指针、
    不更新最近可恢复。短锁: 拿不到备份锁即退出明标, 不拖线上。"""
    base = Path(base) if base else default_base()
    trial_dir = Path(trial_dir)
    if trial_dir.resolve() == base.resolve() or \
            base.resolve() in trial_dir.resolve().parents and \
            trial_dir.name == BACKUP_DIRNAME:
        return {"ok": False, "err": "隔离目录不得是现行数据目录/其 backups"}
    now = now or time.time()
    root = base / BACKUP_DIRNAME
    lock_f = None
    if root.is_dir():
        lock_f = open(root / ".lock", "a+")
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_f.close()
            return {"ok": False, "action": "trial-skip-locked",
                    "err": "备份锁被占, 无共同检查点, 本轮不试备 (报警处置见报告)"}
    try:
        sources, skipped = collect_sources(base)
        have = {p.name for p in sources}
        missing_req = [n for n in REQUIRED_FILES if n not in have]
        if missing_req:
            return {"ok": False, "action": "trial-fail-missing-required",
                    "missingRequired": missing_req, "verified": False}
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d-%H%M%S")
        snap_dir = trial_dir / stamp
        tmp_dir = trial_dir / (stamp + ".tmp")
        trial_dir.mkdir(parents=True, exist_ok=True)
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        tmp_dir.mkdir()
        entries = []
        for src in sources:
            data = src.read_bytes()
            hits = sum(len(rx.findall(data.decode("utf-8", "ignore")))
                       for rx in SECRET_RES)
            if hits and src.name not in AUTHORITY_FILES:
                skipped.append({"name": src.name,
                                "reason": f"疑似密钥内容命中 {hits} 处, 跳过"})
                continue
            if hits:
                skipped.append({"name": src.name,
                                "reason": f"权威文件疑似密钥命中 {hits} 处, 私有快照保留"})
            (tmp_dir / src.name).write_bytes(data)
            pok, rows = parse_ok(src.name, data)
            entries.append({"name": src.name, "bytes": len(data),
                            "sha256": sha256_bytes(data),
                            "authority": src.name in AUTHORITY_FILES,
                            "parseOk": pok, "rows": rows})
        manifest = {"schema": "console-backup/v1", "trial": True,
                    "createdAt": now_iso(now), "createdAtEpoch": now,
                    "snapshot": stamp, "files": entries, "skipped": skipped}
        (tmp_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=1),
            encoding="utf-8")
        os.replace(tmp_dir, snap_dir)
        snap_dir.chmod(0o700)
        for f in snap_dir.iterdir():
            f.chmod(0o600)
        v = verify_snapshot(snap_dir)
        return {"ok": v["ok"], "action": "trial-created",
                "snapshot": str(snap_dir), "fileCount": len(entries),
                "verified": v["ok"], "pruned": [], "pointerWritten": False}
    finally:
        if lock_f:
            lock_f.close()


def restore_verify(base=None, target=None, snapshot=None):
    """隔离恢复验收: 恢复到空目录后对账。禁调度禁发送靠隔离目录与
    不注入密钥 (本函数不读密钥值、不起进程)。已完成仍完成、在途标
    待核对不重跑、commitments 与 channel-tasks id 对账。"""
    base = Path(base) if base else default_base()
    target = Path(target)
    if snapshot:
        snap = Path(snapshot)
        if not snap.is_dir():
            snap = base / BACKUP_DIRNAME / snapshot
    else:
        latest = latest_snapshot(base)
        snap = latest["dir"] if latest else None
    if not snap or not Path(snap).is_dir():
        return {"ok": False, "err": "无可用快照"}
    v = verify_snapshot(snap)
    if not v["ok"]:
        return {"ok": False, "err": "快照校验不过, 不恢复", "verify": v}
    if target.resolve() == base.resolve():
        return {"ok": False, "err": "拒绝恢复到现行目录"}
    if target.exists() and any(target.iterdir()):
        return {"ok": False, "err": f"目标目录非空: {target}"}
    target.mkdir(parents=True, exist_ok=True)
    man = json.loads((Path(snap) / "manifest.json").read_text(encoding="utf-8"))
    for entry in man.get("files", []):
        shutil.copy2(Path(snap) / entry["name"], target / entry["name"])
    def rows_of(name, keys):
        try:
            doc = json.loads((target / name).read_text(encoding="utf-8"))
        except Exception:
            return []
        if isinstance(doc, list):
            return doc
        for k in keys:
            if isinstance(doc.get(k), list):
                return doc[k]
            if isinstance(doc.get(k), dict):
                return [{"id": i, **(v if isinstance(v, dict) else {})}
                        for i, v in doc[k].items()]
        return []
    comm = rows_of("commitments.json", ("commitments", "tasks"))
    chan = rows_of("channel-tasks.json", ("tasks", "channelTasks"))
    done = [r for r in comm if str(r.get("状态") or r.get("status"))
            in ("完成", "completed", "done")]
    inflight = [r for r in comm if str(r.get("状态") or r.get("status"))
                in ("在跑", "待审", "待派", "running", "pending")]
    comm_ids = {str(r.get("id")) for r in comm if r.get("id")}
    chan_ids = {str(r.get("id")) for r in chan if r.get("id")}
    return {"ok": True, "restoredFrom": str(snap), "to": str(target),
            "files": [e["name"] for e in man.get("files", [])],
            "commitments": len(comm), "completedStillCompleted": len(done),
            "inflightNeedsVerify": len(inflight),
            "inflightNote": "在途进入核对, 不自动重跑",
            "channelTasks": len(chan),
            "idOverlap": len(comm_ids & chan_ids),
            "schedulerStarted": False, "sentAnything": False}

