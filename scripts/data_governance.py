#!/usr/bin/env python3
"""组织信息防膨胀治理（2026-12-20 绽定：不能一直积累，信息庞大后面会崩）。

口径：
- 正式人数 = 三省六部制度席位 14；集群临时 Agent 是小弟，登记用完释放归档，
  不进正式人数、不在活跃集里累积。
- 活跃集与归档分离：活跃文件只留近期/未完，历史进 backend/data/archive/
  按日期 gzip 压缩 + index.jsonl 索引（sha256/条数/字节），可查可回滚。
- 账本 commitments.json 是唯一真相（版本+指纹），本程序绝不改账本；
  完成条目归档只出计划，须走 execution_loop 正规迁移另行批准。
- 默认 dry-run；--apply 才落盘。落盘前整文件备份 gzip 到
  archive/backup-<ts>/，原子替换（tmp+os.replace），workers 归档持
  workers-live.json.lock flock。
- 容量水位：inventory 对超阈值文件报警 exit 1，不静默。
- patrol（波6分片D 接入 15 分钟巡检）：ensure_loops 每轮调用，内部节流
  ——距上次真轮转 >=24h 或可轮转文件超水位才真跑 rotate+workers+prune，
  其余轮次只 stat 水位更新状态文件；轮转后仍超水位 exit 1。
  水位报警面：alarm_schedule governance 源读状态文件+水位进告警卡。
- 哨兵锁：轮转持 <文件>.gov-lock flock，写端（succession_probe /
  ensure_loops / relay_loop / quota_history / completion_hooks /
  patrol_tail_record / idle_refill_shadow 已接）append 前持同一
  哨兵锁且锁内开文件，根治轮转窗口新 append 落旧 inode 丢失；
  全局锁序 gov-lock→写端自有锁→open，禁反向。collector-watch.log
  写端是 collector 子进程长驻 stdout fd（"ab"=O_APPEND，无法逐行持锁），不走本程序
  原子替换轮转（换 inode 后写全落已删文件），归 health.py
  copytruncate 单轮转，本程序只留水位报警。
- backup manifest：每套 backup-<id>/manifest.json 增量记录
  （complete=false→一轮成功末尾 finalize 扫描校验翻 true）；
  prune 只删 complete=true 套，incomplete/无 manifest/损坏套保留
  明标（超 INCOMPLETE_KEEP_MAX 套报警待统筹，不自动删唯一备份）。
- 归档保留：backup-* 只留最近 3 套；按日归档目录满 30 天打包为
  archive/monthly/<YYYYMM>.tar.gz 后删原目录，index 记 prune 条目，
  防归档本身膨胀；archive 总量超 ARCHIVE_CAP 进水位报警。
"""
import argparse
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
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
    # collector-watch.log 不在此：长驻 fd 写端，health copytruncate
    # 单轮转（见头注），本程序原子替换会让后续写落已删 inode。
    "quota-history.jsonl": 500,
    "ensure-loops.jsonl": 200,         # ensure_watch 核近两锚点，200行足够
    "learning/learning-triggers.jsonl": 500,
    "patrol-summary-tail.jsonl": 200,
    "idle-refill-shadow.jsonl": 200,
    "governance-patrol.jsonl": 500,
    # archive/index.jsonl 不走通用轮转（轮转它会丢自身索引条目），
    # 由 prune_archive 单独裁尾。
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
    "governance-patrol.jsonl": 1_000_000,
}
# 超水位能靠轮转自愈的文件（其余如账本/投影超限只报警不触发轮转空转）
ROTATABLE_WATER = {"succession-probe.jsonl", "relay-alarms.jsonl",
                   "workers-live.json", "governance-patrol.jsonl"}
ARCHIVE_CAP = 64_000_000        # archive 总量水位，超了报警
PATROL_APPLY_INTERVAL = 24 * 3600   # 每日一轮真轮转
APPLY_COOLDOWN = 6 * 3600       # 波8分片A P0-2: 真轮转最小冷却(超水位
                                # 触发同受; 失败也记 attempt 防15分钟
                                # 空转刷备份; force 只绕冷却不绕校验)
BACKUP_KEEP = 3                 # backup-* 至少留最近3套
INCOMPLETE_KEEP_MAX = 5         # incomplete套保留上限, 超报警待统筹
APPLY_OVERDUE_GRACE = 3600      # due后宽限, 超+冷却仍未applied报警
BACKUP_MIN_AGE = 48 * 3600      # 且48h内套一律不删(防短时挤掉历史)
INDEX_MAX_LINES = 1000          # index 超此行数裁尾(裁前先归档头部)
INDEX_KEEP_LINES = 500          # 裁后留尾行数(滞回防每轮小裁)
LOCK_TIMEOUT = 30               # 哨兵锁最长等待秒, 超时抛错明标不死等
MONTHLY_PACK_AGE_DAYS = 30      # 按日归档满30天打包月度包
WORKERS_KEEP_FINISHED = 50      # 已完成小弟活跃集最多留最近50条
WORKERS_KEEP_HOURS = 24         # 或24小时内完成/心跳的
WORKER_HEARTBEAT_TTL = 7200     # 无心跳超时(秒): 未写 finishedAt 的小弟
                                # 心跳(无则 startedAt)超此龄强制标 expired 归档,
                                # 防崩溃僵尸永久撑爆活跃集/人数
MAX_ARCHIVE_RATIO = 0.9         # 单次归档熔断: 归档占比超此值且总量
                                # >=100 时拒执行(疑似误判), --force-large-archive 放行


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
        # 读回校验和: gzip 写完必须能解回且 sha256 与原文一致,
        # 否则抛错阻止调用方删活跃集(归档不可信=不许清源)
        with gzip.open(dest, "rb") as f:
            back = f.read()
        if sha256(back) != entry["sha256"]:
            raise IOError(f"archive verify failed: {rel}")
        entry["verified"] = True
        _index_append(entry)
    return entry


def new_backup_set() -> str:
    """一轮真轮转一个备份套 id（波8分片A P0-2/4）：同轮各文件进
    同一 backup-<id>/，不再按秒拆碎片套；uuid 后缀防同秒撞套。"""
    import uuid
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{ts}-{uuid.uuid4().hex[:8]}"


def _manifest_path(set_dir: Path) -> Path:
    return set_dir / "manifest.json"


def _read_manifest(set_dir: Path):
    doc, _corrupt = _manifest_state(set_dir)
    return doc


def _manifest_state(set_dir: Path):
    """(doc, corrupt)：缺失=(None,False)；损坏/非dict=(None,True)。
    损坏与缺失必须区分：损坏套 finalize 不得重建洗白 complete。"""
    mp = _manifest_path(set_dir)
    if not mp.exists():
        return None, False
    try:
        doc = json.loads(mp.read_text(encoding="utf-8"))
    except Exception:
        return None, True
    return (doc, False) if isinstance(doc, dict) else (None, True)


def _manifest_complete(set_dir: Path) -> bool:
    """prune 删套门：schema+complete+count==len(files) 全核。"""
    doc, corrupt = _manifest_state(set_dir)
    return bool(not corrupt and doc
                and doc.get("schema") == "backup-manifest/v1"
                and doc.get("complete") is True
                and isinstance(doc.get("files"), list)
                and type(doc.get("count")) is int
                and doc.get("count") == len(doc["files"]))


def _write_manifest(set_dir: Path, doc: dict):
    """manifest 原子写：tmp+fsync+replace+目录 fsync。"""
    import uuid
    dest = _manifest_path(set_dir)
    tmp = dest.with_name(
        f".manifest.json.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
        _fsync_dir(set_dir)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _manifest_add(set_dir: Path, set_id: str, entry: dict):
    """backup 每文件后增量登记 manifest（complete=false）。
    持 manifest 哨兵锁串行读-改-写；锁序 文件gov-lock→manifest锁
    →index锁，prune 只读 manifest 不反向持锁。"""
    lock_f = sentinel_lock(_manifest_path(set_dir))
    try:
        doc, corrupt = _manifest_state(set_dir)
        if corrupt or (doc is not None and (
                doc.get("schema") != "backup-manifest/v1"
                or not isinstance(doc.get("files"), list))):
            raise IOError(f"manifest.json 损坏/非法拒写不洗白: {set_dir}")
        doc = doc or {
            "schema": "backup-manifest/v1", "set": set_id,
            "complete": False, "files": [],
            "created_at": datetime.now(timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%SZ")}
        files = [f for f in doc.get("files") or []
                 if isinstance(f, dict)
                 and f.get("archive") != entry["archive"]]
        files.append(entry)
        doc["files"] = sorted(files, key=lambda f: f["archive"])
        doc["complete"] = False
        _write_manifest(set_dir, doc)
    finally:
        lock_f.close()


def finalize_backup_set(backup_set: str) -> dict:
    """一轮成功末尾封套：扫描目录 .gz 逐个解压校验 sha/bytes，
    manifest 缺登记的 gz（崩溃窗）重建登记，登记缺文件/sha 不符/
    残 tmp 则保持 incomplete 明标 problems，不抛错拖垮 patrol。
    空套（本轮无文件需备份）不建目录，complete=true count=0。"""
    set_dir = ARCHIVE / f"backup-{backup_set}"
    if not set_dir.is_dir():
        return {"set": backup_set, "complete": True, "count": 0,
                "problems": [], "note": "empty-set-no-dir"}
    lock_f = sentinel_lock(_manifest_path(set_dir))
    try:
        doc, corrupt = _manifest_state(set_dir)
        if corrupt or (doc is not None and (
                doc.get("schema") != "backup-manifest/v1"
                or not isinstance(doc.get("files"), list))):
            # 损坏/非法 manifest 不覆盖不重建洗白，保留现场待统筹
            return {"set": backup_set, "complete": False,
                    "count": len([f for f in set_dir.iterdir()
                                  if f.name.endswith(".gz")]),
                    "problems": ["manifest.json 损坏/非法，保持incomplete"],
                    "rebuilt": []}
        doc = doc or {
            "schema": "backup-manifest/v1", "set": backup_set,
            "complete": False, "files": []}
        problems, rebuilt = [], []
        entries = {f["archive"]: f for f in doc.get("files") or []
                   if isinstance(f, dict) and f.get("archive")}
        on_disk = sorted(f.name for f in set_dir.iterdir()
                         if f.is_file() and f.name.endswith(".gz"))
        for name in on_disk:
            rel = f"backup-{backup_set}/{name}"
            try:
                with gzip.open(set_dir / name, "rb") as fh:
                    raw = fh.read()
            except Exception as exc:
                problems.append(f"{name} 解压失败: {exc}")
                continue
            ent = entries.get(rel)
            if ent is None:  # gz已落位manifest未登记的崩溃窗, 重建
                entries[rel] = {"file": name[:-3], "archive": rel,
                                "bytes": len(raw),
                                "sha256": sha256(raw),
                                "verified": True, "rebuilt": True}
                rebuilt.append(name)
            elif ent.get("sha256") != sha256(raw) or \
                    ent.get("bytes") != len(raw):
                problems.append(f"{name} sha/bytes 与 manifest 不符")
        for rel in entries:
            if rel.rsplit("/", 1)[-1] not in on_disk:
                problems.append(f"{rel} manifest 登记但文件缺失")
        tmps = [f.name for f in set_dir.iterdir()
                if f.is_file() and f.name.endswith(".tmp")]
        if tmps:
            problems.append(f"残 tmp: {','.join(sorted(tmps))}")
        doc["files"] = [entries[k] for k in sorted(entries)]
        doc["complete"] = not problems
        doc["count"] = len(on_disk)
        if rebuilt:
            doc["rebuilt"] = rebuilt
        if doc["complete"]:
            doc["finished_at"] = datetime.now(timezone.utc) \
                .strftime("%Y-%m-%dT%H:%M:%SZ")
        _write_manifest(set_dir, doc)
        return {"set": backup_set, "complete": doc["complete"],
                "count": len(on_disk), "problems": problems,
                "rebuilt": rebuilt}
    finally:
        lock_f.close()


def backup(path: Path, apply: bool, backup_set: str = None) -> str:
    """整文件 gzip 备份：tmp 写+读回 sha256 校验+os.replace 落位，
    index 记条目（sha256/字节/套 id）；同套同文件已存在拒覆盖
    （宁抛错不毁已有备份）。校验不过抛错，调用方不得清源。"""
    set_id = backup_set or new_backup_set()
    rel = f"backup-{set_id}/{path.name}.gz"
    if apply and path.exists():
        dest = ARCHIVE / rel
        if dest.exists():
            raise FileExistsError(f"backup exists, refuse overwrite: {rel}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        raw = path.read_bytes()
        import uuid
        tmp = dest.with_name(
            f".{dest.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            with open(tmp, "wb") as fh:
                with gzip.GzipFile(fileobj=fh, mode="wb") as f:
                    f.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
            with gzip.open(tmp, "rb") as f:
                back = f.read()
            if sha256(back) != sha256(raw):
                raise IOError(f"backup verify failed: {rel}")
            os.replace(tmp, dest)
            _fsync_dir(dest.parent)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        _manifest_add(dest.parent, set_id,
                      {"file": path.name, "archive": rel,
                       "bytes": len(raw), "sha256": sha256(raw),
                       "verified": True})
        _index_append({"kind": "backup", "file": path.name,
                       "archive": rel, "bytes": len(raw),
                       "sha256": sha256(raw), "verified": True,
                       "at": datetime.now(timezone.utc)
                       .strftime("%Y%m%dT%H%M%SZ")})
    return rel


def flock_timeout(lock_f, timeout: float = LOCK_TIMEOUT):
    """带超时 flock（波8分片A P0-1）：非阻塞轮询，超时抛
    TimeoutError 明标，不无限死等拖垮巡检/探针。"""
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"flock timeout {timeout}s: {lock_f.name}")
            time.sleep(0.05)


def sentinel_lock(path: Path):
    """哨兵锁：永不被替换的 <文件>.gov-lock，轮转与写端共持。
    返回打开的文件对象（关即释放）；写端须持锁后才 open 目标文件。"""
    lock_f = open(str(path) + ".gov-lock", "a+")
    try:
        flock_timeout(lock_f)
    except Exception:
        lock_f.close()
        raise
    return lock_f


def atomic_write(path: Path, payload: bytes):
    import uuid
    tmp = path.with_name(
        f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.gov-tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    dfd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _circuit_break(total: int, drop: int, force: bool) -> bool:
    """单次超比例归档熔断: 总量>=100 且归档占比>MAX_ARCHIVE_RATIO
    视为疑似误判(如时间解析全错把活跃全判过期), 拒执行待人工确认。"""
    return (not force and total >= 20
            and drop / max(total, 1) > MAX_ARCHIVE_RATIO)


def rotate_file(rel: str, keep: int, apply: bool,
                force_large: bool = False, backup_set: str = None) -> dict:
    path = DATA / rel
    if not path.exists():
        return {"file": rel, "missing": True}
    # 真轮转全程持哨兵锁：已接写端 append 会等锁、锁后开新 inode，
    # 不丢写；dry-run 不持锁不挡写端（残缺尾行判定兜底）。
    lock_f = sentinel_lock(path) if apply else None
    try:
        return _rotate_locked(rel, keep, apply, path, force_large, backup_set)
    finally:
        if lock_f:
            lock_f.close()


def _rotate_locked(rel: str, keep: int, apply: bool, path: Path,
                   force_large: bool = False,
                   backup_set: str = None) -> dict:
    raw = path.read_bytes()
    if raw and not raw.endswith(b"\n"):
        # 残缺尾行=可能有写端正在 append，拒轮转防撕裂/丢写，下轮再来
        return {"file": rel, "skipped": "incomplete-tail-line",
                "bytes": len(raw)}
    lines = raw.splitlines(keepends=True)
    if len(lines) <= keep:
        return {"file": rel, "lines": len(lines), "bytes": len(raw),
                "rotated": 0}
    if _circuit_break(len(lines), len(lines) - keep, force_large):
        return {"file": rel, "skipped": "circuit-breaker-large-archive",
                "lines": len(lines), "would_archive": len(lines) - keep,
                "hint": "确认无误后 --force-large-archive 放行"}
    head, tail = b"".join(lines[:-keep]), b"".join(lines[-keep:])
    entry = archive_blob(rel.replace("/", "_"), head,
                         {"lines": len(lines) - keep, "kind": "log-rotate"},
                         apply)
    bak = backup(path, apply, backup_set)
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


def archive_workers(apply: bool, now=None,
                    force_large: bool = False,
                    backup_set: str = None) -> dict:
    path = DATA / "workers-live.json"
    now = now or time.time()
    if not path.exists():
        # 新环境/空数据目录: 无 workers 文件按空处理, 不抛错 (邮箱8)
        return {"file": "workers-live.json", "before": 0,
                "active_unfinished": 0, "keep_finished": 0,
                "archive_finished": 0, "expired_zombies": 0,
                "bytes_before": 0, "missing": True}
    lock_f = None
    try:
        if apply:
            lock_f = open(str(path) + ".lock", "a+")
            flock_timeout(lock_f)
        doc = json.loads(path.read_text(encoding="utf-8"))
        workers = doc.get("workers", [])
        finished = [w for w in workers if w.get("finishedAt")]
        active, expired = [], []
        for w in workers:
            if w.get("finishedAt"):
                continue
            # 僵尸小弟: 崩溃没写 finishedAt, 心跳(无则 startedAt)
            # 超 TTL 强制标 expired 归档; 无任何时间戳的不猜、留活跃明标
            last = _parse_ts(w.get("heartbeatAt")) or \
                _parse_ts(w.get("startedAt"))
            if last and not w.get("keepAlive") and now - last > WORKER_HEARTBEAT_TTL:
                expired.append({**w, "status": "expired",
                                "expiredReason": "heartbeat-ttl"})
            else:
                active.append(w)
        finished.sort(key=lambda w: _parse_ts(w.get("finishedAt")), reverse=True)
        keep, drop = [], []
        for i, w in enumerate(finished):
            # 小弟用完释放：已完成只留最近50条供对账，其余归档（不按24h全留，
            # 否则一天几百条照样膨胀）
            (keep if i < WORKERS_KEEP_FINISHED else drop).append(w)
        drop_all = drop + expired
        result = {"file": "workers-live.json", "before": len(workers),
                  "active_unfinished": len(active), "keep_finished": len(keep),
                  "archive_finished": len(drop),
                  "expired_zombies": len(expired),
                  "bytes_before": path.stat().st_size}
        if _circuit_break(len(workers), len(drop_all), force_large):
            result["skipped"] = "circuit-breaker-large-archive"
            result["hint"] = "确认无误后 --force-large-archive 放行"
            return result
        if drop_all:
            payload = json.dumps(drop_all, ensure_ascii=False).encode()
            result["archived"] = archive_blob(
                "workers-finished.json", payload,
                {"lines": len(drop_all), "kind": "workers-archive",
                 "expired": len(expired)}, apply)
            result["backup"] = backup(path, apply, backup_set)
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
    archive_bytes = sum(f.stat().st_size for f in ARCHIVE.rglob("*")
                        if f.is_file()) if ARCHIVE.exists() else 0
    if archive_bytes > ARCHIVE_CAP:
        alarms.append("archive/")
    return {"data_bytes_excl_archive": total, "files": rows,
            "alarms": alarms, "ledger": ledger,
            "archive_bytes": archive_bytes, "archive_cap": ARCHIVE_CAP}


def _fsync_dir(d: Path):
    dfd = os.open(d, os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _index_append(entry: dict, _locked: bool = False):
    """index 追加持 index.jsonl.gov-lock 哨兵锁（波8复审改法3：
    与 prune 裁尾共锁，防并发 append 被裁尾吞行）。_locked=True
    供已持锁的裁尾段调用，防自死锁。"""
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    idx = ARCHIVE / "index.jsonl"
    lock_f = None if _locked else sentinel_lock(idx)
    try:
        with open(idx, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    finally:
        if lock_f:
            lock_f.close()


def _incomplete_backup_names() -> list:
    if not ARCHIVE.exists():
        return []
    return sorted(d.name for d in ARCHIVE.iterdir()
                  if d.is_dir() and d.name.startswith("backup-")
                  and not _manifest_complete(d))


def prune_archive(apply: bool, now=None) -> dict:
    """归档保留策略：backup 只留最近 BACKUP_KEEP 套；按日目录满
    MONTHLY_PACK_AGE_DAYS 天打包 monthly/<YYYYMM>.tar.gz 后删原目录；
    index 裁尾 1000 行。删除前月度包须落盘可读才删（先包后删）。"""
    now = now or time.time()
    out = {"backups_deleted": [], "monthly_packed": [],
           "index_trimmed": 0}
    if not ARCHIVE.exists():
        return out
    backups = sorted((d for d in ARCHIVE.iterdir()
                      if d.is_dir() and d.name.startswith("backup-")),
                     key=lambda d: d.name, reverse=True)
    # 波8分片A P0-2：删套须同时满足 非最近BACKUP_KEEP套 且 套龄
    # >=BACKUP_MIN_AGE(48h)；48h内一律留，防空转短时刷光历史。
    # 套龄取目录名时间戳(backup-YYYYMMDDTHHMMSSZ[-uuid])，解析
    # 失败退 mtime；两者都判不出按年轻处理不删(fail-safe)。
    def _backup_age(d):
        m = re.match(r"backup-(\d{8}T\d{6}Z)", d.name)
        if m:
            try:
                ts = datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ") \
                    .replace(tzinfo=timezone.utc).timestamp()
                return now - ts
            except Exception:
                pass
        try:
            return now - d.stat().st_mtime
        except Exception:
            return 0
    incomplete = [d.name for d in backups
                  if not _manifest_complete(d)]
    if incomplete:
        out["backups_kept_incomplete"] = incomplete
        out["incomplete_over_cap"] = \
            len(incomplete) > INCOMPLETE_KEEP_MAX
    for d in backups[BACKUP_KEEP:]:
        if d.name in incomplete:
            continue  # incomplete/无manifest/损坏套不删, 明标待统筹
        if _backup_age(d) < BACKUP_MIN_AGE:
            out.setdefault("backups_kept_young", []).append(d.name)
            continue
        out["backups_deleted"].append(d.name)
        if apply:
            shutil.rmtree(d)
            _index_append({"kind": "prune-backup", "archive": d.name,
                           "at": datetime.now(timezone.utc)
                           .strftime("%Y%m%dT%H%M%SZ")})
    cutoff = now - MONTHLY_PACK_AGE_DAYS * 86400
    by_month = {}
    for d in ARCHIVE.iterdir():
        if d.is_dir() and re.fullmatch(r"\d{8}", d.name):
            day_ts = datetime.strptime(d.name, "%Y%m%d") \
                .replace(tzinfo=timezone.utc).timestamp()
            if day_ts < cutoff:
                by_month.setdefault(d.name[:6], []).append(d)
    for month, dirs in sorted(by_month.items()):
        rel = f"monthly/{month}.tar.gz"
        files = sorted(f for d in dirs for f in d.rglob("*") if f.is_file())
        entry = {"kind": "monthly-pack", "archive": rel,
                 "days": sorted(d.name for d in dirs),
                 "files": [str(f.relative_to(ARCHIVE)) for f in files],
                 "at": datetime.now(timezone.utc)
                 .strftime("%Y%m%dT%H%M%SZ")}
        out["monthly_packed"].append(entry)
        if apply:
            dest = ARCHIVE / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            mode = "a:gz" if dest.exists() else "w:gz"
            with tarfile.open(dest, mode) as tar:
                for f in files:
                    tar.add(f, arcname=str(f.relative_to(ARCHIVE)))
            with tarfile.open(dest, "r:gz") as tar:  # 包可读才删原目录
                assert tar.getnames(), rel
            for d in dirs:
                shutil.rmtree(d)
            _index_append(entry)
    idx = ARCHIVE / "index.jsonl"
    if idx.exists():
        lines = idx.read_bytes().splitlines(keepends=True)
        if len(lines) > INDEX_MAX_LINES:
            # 波8分片A P0-2：裁尾前头部先 gzip 归档+读回校验，
            # 校验不过抛错不裁（索引不静默丢）；裁后 index 记
            # prune 条目指向归档段。留 INDEX_KEEP_LINES 滞回。
            head = b"".join(lines[:-INDEX_KEEP_LINES])
            out["index_trimmed"] = len(lines) - INDEX_KEEP_LINES
            if apply:
                import uuid
                ts = datetime.now(timezone.utc) \
                    .strftime("%Y%m%dT%H%M%SZ")
                rel = f"index-trim-{ts}-{uuid.uuid4().hex[:8]}.jsonl.gz"
                dest = ARCHIVE / rel
                if dest.exists():
                    raise FileExistsError(
                        f"index trim exists, refuse overwrite: {rel}")
                tmp = dest.with_name(
                    f".{dest.name}.{os.getpid()}"
                    f".{uuid.uuid4().hex[:8]}.tmp")
                # 与 _index_append 共持 index 哨兵锁全程裁尾,
                # 防并发 append 落旧 inode 被裁吞行
                lock_f = sentinel_lock(idx)
                try:
                    # 持锁后重读, 以最新行数为准重算头部
                    lines = idx.read_bytes().splitlines(keepends=True)
                    if len(lines) <= INDEX_MAX_LINES:
                        out["index_trimmed"] = 0
                        return out
                    head = b"".join(lines[:-INDEX_KEEP_LINES])
                    out["index_trimmed"] = \
                        len(lines) - INDEX_KEEP_LINES
                    try:
                        with open(tmp, "wb") as fh:
                            with gzip.GzipFile(fileobj=fh,
                                               mode="wb") as f:
                                f.write(head)
                            fh.flush()
                            os.fsync(fh.fileno())
                        with gzip.open(tmp, "rb") as f:
                            if sha256(f.read()) != sha256(head):
                                raise IOError(
                                    f"index trim verify failed: {rel}")
                        os.replace(tmp, dest)
                        _fsync_dir(dest.parent)
                    except Exception:
                        tmp.unlink(missing_ok=True)
                        raise
                    atomic_write(idx,
                                 b"".join(lines[-INDEX_KEEP_LINES:]))
                    out["index_archived"] = rel
                    _index_append(
                        {"kind": "prune-index", "archive": rel,
                         "lines": out["index_trimmed"],
                         "sha256": sha256(head), "at": ts},
                        _locked=True)
                finally:
                    lock_f.close()
    return out


STATE = lambda: ARCHIVE / ".governance-state.json"  # noqa: E731
PATROL_LOG = lambda: DATA / "governance-patrol.jsonl"  # noqa: E731


def patrol(dry_run: bool = False, force: bool = False, now=None) -> dict:
    """巡检入口（ensure_loops 每 15 分钟调用）：节流真轮转+水位报警。
    返回 dict，alarms 非空时调用方 exit 1。状态文件每轮更新供
    alarm_schedule governance 源判停更；日志只记真轮转/报警轮。"""
    now = now or time.time()
    state = {}
    try:
        state = json.loads(STATE().read_text(encoding="utf-8"))
    except Exception:
        state = {}
    inv_before = inventory()
    rotatable_over = [a for a in inv_before["alarms"]
                      if a in ROTATABLE_WATER]
    last_apply = float(state.get("last_apply_at") or 0)
    last_attempt = float(state.get("last_attempt_at") or last_apply)
    due = last_apply <= 0 or now - last_apply >= PATROL_APPLY_INTERVAL
    # 波8分片A P0-2：超水位触发同受最小冷却——轮转后仍超水位
    # (行数保留下限)时不再每15分钟重跑刷备份；水位报警照常由
    # alarm_schedule 发，冷却只停空转不停报警。force 绕冷却。
    cooled = last_attempt <= 0 or now - last_attempt >= APPLY_COOLDOWN
    applied = bool((force or ((due or rotatable_over) and cooled))
                   and not dry_run)
    result = {"schema": "data-governance-patrol/v1",
              "at": datetime.fromtimestamp(now, timezone.utc)
              .strftime("%Y-%m-%dT%H:%M:%SZ"),
              "due": due, "rotatable_over": rotatable_over,
              "applied": applied, "dry_run": dry_run,
              "last_apply_at": last_apply or None,
              "next_due_at": (last_apply + PATROL_APPLY_INTERVAL
                              if last_apply else None),
              "cooldown_blocked": bool((due or rotatable_over)
                                       and not cooled and not force)}
    if applied:
        # attempt 先落盘：中途失败/被强杀也进冷却，不热循环重试；
        # last_apply_at 仅全程成功后推进（due 口径不被失败洗白）
        state["last_attempt_at"] = now
        state["manifest_complete"] = None
        state["backup_incomplete_count"] = None
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        atomic_write(STATE(), json.dumps(state, ensure_ascii=False)
                     .encode())
        backup_set = new_backup_set()
        result["backup_set"] = backup_set
        result["rotate"] = [rotate_file(r, k, True,
                                        backup_set=backup_set)
                            for r, k in ROTATE.items()]
        result["workers"] = archive_workers(True,
                                            backup_set=backup_set)
        # 波9独审必改1/2：先封套再prune（当轮套不误计incomplete）；
        # manifest不complete/任一skipped熔断时不推进last_apply
        # （失败轮不洗白，attempt冷却防刷，overdue报警兜底）
        result["backup_manifest"] = finalize_backup_set(backup_set)
        result["prune"] = prune_archive(True, now=now)
        skipped = [r for r in result["rotate"] if r.get("skipped")]
        apply_ok = bool(result["backup_manifest"].get("complete")
                        and not skipped
                        and not (result.get("workers") or {})
                        .get("skipped"))
        result["apply_ok"] = apply_ok
        state["manifest_complete"] = \
            result["backup_manifest"].get("complete")
        state["backup_incomplete_count"] = len(
            result["prune"].get("backups_kept_incomplete") or [])
        if apply_ok:
            state["last_apply_at"] = now
            state["next_due_at"] = now + PATROL_APPLY_INTERVAL
            result["last_apply_at"] = now
            result["next_due_at"] = state["next_due_at"]
    inv_after = inventory() if applied else inv_before
    result["alarms"] = list(inv_after["alarms"])
    if applied and (result.get("workers") or {}).get("skipped"):
        result["alarms"].append("workers-circuit-breaker")
    if applied and any(r.get("skipped") == "circuit-breaker-large-archive"
                       for r in result.get("rotate", [])):
        result["alarms"].append("rotate-circuit-breaker")
    if applied and not (result.get("backup_manifest") or {}) \
            .get("complete", True):
        result["alarms"].append("backup-manifest-incomplete")
    if applied and any(r.get("skipped") == "incomplete-tail-line"
                       for r in result.get("rotate", [])):
        result["alarms"].append("rotate-skipped-incomplete-tail")
    if applied and (result.get("prune") or {}) \
            .get("incomplete_over_cap"):
        result["alarms"].append("backup-incomplete-over-cap")
    if applied and not result.get("apply_ok", True):
        result["alarms"].append("apply-not-advanced")
    result["data_bytes_excl_archive"] = \
        inv_after["data_bytes_excl_archive"]
    result["archive_bytes"] = inv_after["archive_bytes"]
    state.update({"last_patrol_at": now, "alarms": result["alarms"],
                  "data_bytes_excl_archive":
                  result["data_bytes_excl_archive"],
                  "archive_bytes": result["archive_bytes"]})
    if not dry_run:
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        atomic_write(STATE(), json.dumps(state, ensure_ascii=False)
                     .encode())
        if applied or result["alarms"]:
            lock_f = sentinel_lock(PATROL_LOG())
            try:
                with open(PATROL_LOG(), "a", encoding="utf-8") as f:
                    f.write(json.dumps(
                        {k: result[k] for k in
                         ("schema", "at", "due", "applied", "alarms",
                          "data_bytes_excl_archive", "archive_bytes")},
                        ensure_ascii=False) + "\n")
            finally:
                lock_f.close()
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["inventory", "rotate", "workers",
                                    "all", "prune", "patrol"])
    ap.add_argument("--apply", action="store_true",
                    help="真落盘（默认 dry-run 只报计划）；patrol 强制真轮转")
    ap.add_argument("--dry-run", action="store_true",
                    help="patrol 只报不落盘")
    ap.add_argument("--force-large-archive", action="store_true",
                    help="放行单次超比例归档熔断(人工确认后)")
    args = ap.parse_args(argv)
    # 全局单实例锁：治理程序自身不双跑（哨兵文件永不替换）
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    lock_f = open(ARCHIVE / ".governance.lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"error": "governance already running"}))
        return 2
    if args.cmd == "patrol":
        result = patrol(dry_run=args.dry_run, force=args.apply)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 1 if result["alarms"] else 0
    out = {"apply": args.apply}
    if args.cmd in ("inventory", "all"):
        out["inventory"] = inventory()
    backup_set = new_backup_set()
    if args.cmd in ("rotate", "all"):
        out["rotate"] = [rotate_file(r, k, args.apply,
                                     args.force_large_archive,
                                     backup_set=backup_set)
                         for r, k in ROTATE.items()]
    if args.cmd in ("workers", "all"):
        out["workers"] = archive_workers(
            args.apply, force_large=args.force_large_archive,
            backup_set=backup_set)
    if args.apply and args.cmd in ("rotate", "all"):
        out["backup_manifest"] = finalize_backup_set(backup_set)
    if args.cmd in ("prune", "all"):
        out["prune"] = prune_archive(args.apply)
    if args.apply and args.cmd in ("rotate", "all"):
        try:
            _st = json.loads(STATE().read_text(encoding="utf-8"))
            if not isinstance(_st, dict):
                _st = {}
        except Exception:
            _st = {}
        _st["manifest_complete"] = \
            out["backup_manifest"].get("complete")
        _st["backup_incomplete_count"] = \
            len(_incomplete_backup_names())
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        atomic_write(STATE(), json.dumps(_st, ensure_ascii=False)
                     .encode())
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if args.cmd == "inventory" and out["inventory"]["alarms"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
