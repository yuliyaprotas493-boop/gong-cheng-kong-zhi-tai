#!/usr/bin/env python3
"""工程控制台数据备份 (2026-12-15 低风险升级): 每小时快照 live json/messages/context-state。

范围: 默认数据目录 (CONSOLE_DATA_DIR 或 backend/data) 白名单文件
(*-live.json、console-*.json、commitments.json、seat-bindings.json、
organization.json、messages.jsonl、context-*.json、cost-ledger.jsonl 等)。
必备清单 REQUIRED_FILES 缺一即备份失败, 0 文件快照永不标已验证。
永不收: data/ 子树、密钥类文件名 (secret/key/token/password/credential/.env)、
*.pid/*.lock/*.log、backups/ 自身。疑似密钥内容命中的文件跳过并在 manifest 明标。

保留: 24h 内全留; 24h~7d 每天留最新一份; 超 7d 删除。只删 backups/ 内
形如 YYYYMMDD-HH[MM] 且带 manifest.json 的目录。
校验: 写入后逐文件 sha256 对账 + json/jsonl 可解析, 结果进 manifest 与 backup-status.json。
恢复演练: --drill 只读对账 (快照完整性 + 与现行文件差异), 绝不覆盖现行文件。
真恢复: --restore-to DIR 只许写到显式给的空目录 (拒绝本目录本身), 人工核对后再搬。
用法: backup.py [--once|--force|--verify|--drill|--status|--restore-to DIR]
"""
import argparse, fcntl, hashlib, json, os, re, shutil, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKUP_DIRNAME = "backups"
STATUS_NAME = "backup-status.json"
INCLUDE_GLOBS = ("*-live.json", "console-*.json", "watchdog-status.json",
                 "commitments.json", "channel-tasks.json",
                 "seat-bindings.json", "organization.json",
                 "relay-state.json", "messages.jsonl", "context-state.json",
                 "context-models.json", "context-policy.json",
                 "context-approvals.json", "cost-ledger.jsonl")
# 必备清单按丢了能否重建定 (2026-12-21 权威口径): commitments 唯一
# 投递账本、channel-tasks 渠道任务存储、messages/relay-state/
# seat-bindings 为权威数据缺一即失败; workers/tasks/sessions 等
# *-live 投影可重建, 收集但不设必备。空目录/扫错目录在此被拦。
REQUIRED_FILES = ("commitments.json", "channel-tasks.json", "messages.jsonl",
                  "relay-state.json", "seat-bindings.json")
AUTHORITY_FILES = frozenset(REQUIRED_FILES)


def default_base():
    """默认数据目录: CONSOLE_DATA_DIR 覆盖, 否则 backend/data。
    旧版默认脚本目录 backend/orca, 扫不到 live 数据却报已验证 (整改2路3)。"""
    return Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
EXCLUDE_NAME_RE = re.compile(r"(?i)(secret|api[_-]?key|password|credential|access[_-]?token|^\.env)")
SECRET_RES = [re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{16,}"),
              re.compile(r"Bearer\s+[A-Za-z0-9._-]{16,}"),
              re.compile(r"enc:v2:")]
SNAP_RE = re.compile(r"^\d{8}-\d{2}(\d{2})?$")  # YYYYMMDD-HH 或同小时冲突时 -HHMM
HOUR_SEC = 3600
KEEP_ALL_SEC = 24 * 3600
KEEP_MAX_SEC = 7 * 24 * 3600


def now_iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def parse_ok(name, data):
    """json 全解析; jsonl 逐行解析 (空行跳过)。返回 (ok, rows|None)。"""
    try:
        text = data.decode("utf-8")
    except Exception:
        return False, None
    if name.endswith(".jsonl"):
        rows = 0
        for ln in text.splitlines():
            if not ln.strip():
                continue
            try:
                json.loads(ln)
                rows += 1
            except Exception:
                return False, rows
        return True, rows
    try:
        json.loads(text)
        return True, None
    except Exception:
        return False, None


def collect_sources(base):
    """白名单收集, 返回 (included[Path], skipped[{name,reason}])。不进子目录, 故 data/ 天然排除。"""
    included, skipped, seen = [], [], set()
    for pat in INCLUDE_GLOBS:
        for p in sorted(base.glob(pat)):
            if p.name in seen or not p.is_file():
                continue
            seen.add(p.name)
            if EXCLUDE_NAME_RE.search(p.name):
                skipped.append({"name": p.name, "reason": "密钥类文件名, 不备份"})
                continue
            included.append(p)
    # 权威文件分散多目录时显式配置额外源: BACKUP_EXTRA_SOURCES=
    # "messages.jsonl:/path/messages.jsonl,channel-tasks.json:/path/..."
    for pair in os.environ.get("BACKUP_EXTRA_SOURCES", "").split(","):
        if ":" not in pair:
            continue
        name, path = pair.split(":", 1)
        name, tp = name.strip(), Path(path.strip()).expanduser()
        if name and name not in seen and tp.is_file() \
                and not EXCLUDE_NAME_RE.search(name):
            seen.add(name)
            included.append(tp)
    env_tasks = os.environ.get("CHANNEL_TASKS_DB")
    if env_tasks and "channel-tasks.json" not in seen:
        tp = Path(env_tasks).expanduser()
        if tp.is_file():
            included.append(tp)
    return included, skipped


def list_snapshots(base):
    root = base / BACKUP_DIRNAME
    if not root.is_dir():
        return []
    out = []
    for d in sorted(root.iterdir()):
        if d.is_dir() and SNAP_RE.match(d.name) and (d / "manifest.json").is_file():
            try:
                man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
                ts = man.get("createdAtEpoch") or d.stat().st_mtime
            except Exception:
                man, ts = {}, d.stat().st_mtime
            out.append({"dir": d, "name": d.name, "createdAtEpoch": ts, "manifest": man})
    return sorted(out, key=lambda x: x["createdAtEpoch"])


def latest_snapshot(base):
    snaps = list_snapshots(base)
    return snaps[-1] if snaps else None


def verify_snapshot(snap_dir):
    """只读校验一份快照: manifest 在、逐文件 sha256 与可解析性对账。"""
    man_path = Path(snap_dir) / "manifest.json"
    if not man_path.is_file():
        return {"ok": False, "snapshot": str(snap_dir), "err": "manifest.json 缺失"}
    try:
        man = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception as e:
        return {"ok": False, "snapshot": str(snap_dir), "err": f"manifest 不可解析: {e}"}
    files, ok = [], True
    names = [e.get("name") for e in man.get("files", [])]
    if not names:
        return {"ok": False, "snapshot": Path(snap_dir).name,
                "err": "空快照 (0 文件), 不算已验证", "fileCount": 0,
                "files": [], "skipped": man.get("skipped", [])}
    missing_req = [n for n in REQUIRED_FILES if n not in names]
    if missing_req:
        ok = False
    for entry in man.get("files", []):
        p = Path(snap_dir) / entry["name"]
        if not p.is_file():
            files.append({"name": entry["name"], "ok": False, "err": "文件缺失"})
            ok = False
            continue
        data = p.read_bytes()
        pok, rows = parse_ok(entry["name"], data)
        good = sha256_bytes(data) == entry.get("sha256") and pok
        ok = ok and good
        files.append({"name": entry["name"], "ok": good, "bytes": len(data),
                      "shaMatch": sha256_bytes(data) == entry.get("sha256"),
                      "parseOk": pok, "rows": rows})
    return {"ok": ok, "snapshot": Path(snap_dir).name, "createdAt": man.get("createdAt"),
            "fileCount": len(files), "files": files, "skipped": man.get("skipped", []),
            "missingRequired": missing_req}


def prune(base, now=None):
    """24h 全留; 24h~7d 每天最新一份; >7d 删。返回被删快照名。"""
    now = now or time.time()
    snaps = list_snapshots(base)
    keep_daily = {}
    for s in snaps:  # 已按时间升序, 后写覆盖 = 当天最新
        age = now - s["createdAtEpoch"]
        if KEEP_ALL_SEC < age <= KEEP_MAX_SEC:
            day = datetime.fromtimestamp(s["createdAtEpoch"], timezone.utc).strftime("%Y%m%d")
            keep_daily[day] = s["name"]
    removed = []
    root = (base / BACKUP_DIRNAME).resolve()
    for s in snaps:
        age = now - s["createdAtEpoch"]
        drop = age > KEEP_MAX_SEC or (age > KEEP_ALL_SEC and s["name"] not in keep_daily.values())
        if not drop:
            continue
        target = s["dir"].resolve()
        if target.parent != root or not SNAP_RE.match(s["name"]):
            continue  # 安全闸: 只删 backups/ 直属的快照形目录
        shutil.rmtree(target)
        removed.append(s["name"])
    return removed


def write_status(base, payload):
    tmp = base / (STATUS_NAME + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, base / STATUS_NAME)


def make_backup(base=None, force=False, now=None):
    """小时快照。最新快照 <1h 且校验过则跳过 (force 除外)。返回结果 dict。"""
    base = Path(base) if base else default_base()
    now = now or time.time()
    root = base / BACKUP_DIRNAME
    root.mkdir(parents=True, exist_ok=True)
    lock_f = open(root / ".lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return {"ok": True, "action": "skip-locked", "note": "另一备份进程在跑"}
    try:
        latest = latest_snapshot(base)
        if latest and not force and now - latest["createdAtEpoch"] < HOUR_SEC:
            v = verify_snapshot(latest["dir"])
            if v["ok"]:
                return {"ok": True, "action": "skip-fresh", "snapshot": latest["name"],
                        "snapshotAgeSec": round(now - latest["createdAtEpoch"], 1),
                        "verified": True, "fileCount": v["fileCount"]}
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d-%H")
        snap_dir = root / stamp
        if snap_dir.exists():  # 同小时已有但已过期/损坏/force: 用分钟后缀另建, 不覆盖
            snap_dir = root / datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d-%H%M")
        tmp_dir = root / (snap_dir.name + ".tmp")
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        tmp_dir.mkdir()
        sources, skipped = collect_sources(base)
        have = {p.name for p in sources}
        missing_req = [n for n in REQUIRED_FILES if n not in have]
        if missing_req:
            # 必备缺失 (含空目录/扫错目录): 不建快照、不标已验证, 状态明标失败
            result = {"ok": False, "action": "fail-missing-required",
                      "base": str(base), "missingRequired": missing_req,
                      "fileCount": len(sources), "verified": False,
                      "err": "必备文件缺失, 备份失败: " + ",".join(missing_req)}
            write_status(base, {"schema": "console-backup-status/v1",
                                "at": now_iso(now), "ok": False,
                                "missingRequired": missing_req,
                                "fileCount": len(sources)})
            return result
        entries = []
        for src in sources:
            data = src.read_bytes()
            hits = sum(len(rx.findall(data.decode("utf-8", "ignore"))) for rx in SECRET_RES)
            if hits and src.name not in AUTHORITY_FILES:
                skipped.append({"name": src.name, "reason": f"疑似密钥内容命中 {hits} 处, 跳过不备份"})
                continue
            if hits:
                # 权威账本跳过=不能接班; 本地私有快照(0700/0600)明标保留
                skipped.append({"name": src.name,
                                "reason": f"权威文件疑似密钥命中 {hits} 处, 私有快照保留"})
            (tmp_dir / src.name).write_bytes(data)
            pok, rows = parse_ok(src.name, data)
            entries.append({"name": src.name, "bytes": len(data), "sha256": sha256_bytes(data),
                            "sourceMtime": now_iso(src.stat().st_mtime),
                            "sourceAgeSec": round(now - src.stat().st_mtime, 1),
                            "authority": src.name in AUTHORITY_FILES,
                            "parseOk": pok, "rows": rows})
        manifest = {"schema": "console-backup/v1", "createdAt": now_iso(now),
                    "createdAtEpoch": now, "snapshot": snap_dir.name,
                    "files": entries, "skipped": skipped,
                    "excluded": "data/ 子树与密钥类文件永不备份",
                    "retention": "24h 全留, 24h~7d 每天最新一份, >7d 删除"}
        (tmp_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp_dir, snap_dir)
        snap_dir.chmod(0o700)
        for f in snap_dir.iterdir():
            f.chmod(0o600)
        v = verify_snapshot(snap_dir)
        removed = prune(base, now)
        result = {"ok": v["ok"], "action": "created", "snapshot": snap_dir.name,
                  "createdAt": manifest["createdAt"], "fileCount": len(entries),
                  "totalBytes": sum(e["bytes"] for e in entries),
                  "skipped": skipped, "verified": v["ok"], "pruned": removed,
                  "retainedSnapshots": [s["name"] for s in list_snapshots(base)]}
        write_status(base, {"schema": "console-backup-status/v1", "at": now_iso(now),
                            "lastSnapshot": snap_dir.name,
                            "lastSnapshotAt": manifest["createdAt"],
                            "lastSnapshotEpoch": now, "ok": v["ok"],
                            "fileCount": len(entries), "skipped": skipped,
                            "retainedSnapshots": result["retainedSnapshots"]})
        return result
    finally:
        lock_f.close()


def drill(base=None, snapshot=None):
    """恢复演练 (只读): 快照完整性 + 与现行文件逐项对账, 不写任何现行文件。"""
    base = Path(base) if base else default_base()
    snap = (base / BACKUP_DIRNAME / snapshot) if snapshot else (
        latest_snapshot(base) or {}).get("dir")
    if not snap or not Path(snap).is_dir():
        return {"ok": False, "err": "无可用快照"}
    v = verify_snapshot(snap)
    man = json.loads((Path(snap) / "manifest.json").read_text(encoding="utf-8"))
    diff = []
    for entry in man.get("files", []):
        live = base / entry["name"]
        if not live.is_file():
            diff.append({"name": entry["name"], "live": "缺失, 恢复会补回"})
            continue
        data = live.read_bytes()
        diff.append({"name": entry["name"],
                     "live": "与快照一致" if sha256_bytes(data) == entry["sha256"] else "已更新 (现行较新, 属正常)",
                     "liveBytes": len(data), "snapshotBytes": entry["bytes"],
                     "liveParseOk": parse_ok(entry["name"], data)[0]})
    return {"ok": v["ok"], "drill": "read-only, 未覆盖任何现行文件",
            "snapshot": Path(snap).name, "createdAt": man.get("createdAt"),
            "verify": {"ok": v["ok"], "fileCount": v["fileCount"]},
            "wouldRestore": [e["name"] for e in man.get("files", [])],
            "liveDiff": diff, "skipped": man.get("skipped", [])}


def restore_to(base, target):
    base, target = Path(base), Path(target)
    if target.resolve() == base.resolve():
        return {"ok": False, "err": "拒绝直接覆盖现行目录; 先恢复到空目录核对再人工搬"}
    latest = latest_snapshot(base)
    if not latest:
        return {"ok": False, "err": "无可用快照"}
    v = verify_snapshot(latest["dir"])
    if not v["ok"]:
        return {"ok": False, "err": "最新快照校验不过, 不恢复", "verify": v}
    if target.exists() and any(target.iterdir()):
        return {"ok": False, "err": f"目标目录非空: {target}"}
    target.mkdir(parents=True, exist_ok=True)
    man = json.loads((latest["dir"] / "manifest.json").read_text(encoding="utf-8"))
    for entry in man.get("files", []):
        shutil.copy2(latest["dir"] / entry["name"], target / entry["name"])
    return {"ok": True, "restoredFrom": latest["name"], "to": str(target),
            "files": [e["name"] for e in man.get("files", [])]}



def status(base=None):
    base = Path(base) if base else default_base()
    latest = latest_snapshot(base)
    snaps = list_snapshots(base)
    fresh = bool(latest) and time.time() - latest["createdAtEpoch"] < HOUR_SEC + 300
    verified = verify_snapshot(latest["dir"])["ok"] if latest else False
    return {"ok": fresh and verified, "verified": verified,
            "latestSnapshot": latest["name"] if latest else None,
            "latestAgeSec": round(time.time() - latest["createdAtEpoch"], 1) if latest else None,
            "snapshots": [s["name"] for s in snaps],
            "retention": "24h 全留, 24h~7d 每天最新一份, >7d 删除"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--drill", nargs="?", const="", default=None)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--restore-to")
    ap.add_argument("--trial", metavar="DIR",
                    help="隔离试备到 DIR (不轮转不写指针)")
    ap.add_argument("--restore-verify", metavar="DIR",
                    help="隔离恢复到空目录 DIR 并对账")
    ap.add_argument("--snapshot", help="快照名/路径 (restore-verify 用)")
    ap.add_argument("--data-dir", help="数据目录 (默认 CONSOLE_DATA_DIR 或 backend/data)")
    a = ap.parse_args()
    base = Path(a.data_dir) if a.data_dir else default_base()
    if a.status:
        r = status(base)
    elif a.verify:
        latest = latest_snapshot(base)
        r = verify_snapshot(latest["dir"]) if latest else {"ok": False, "err": "无快照"}
    elif a.drill is not None:
        r = drill(base, a.drill or None)
    elif a.trial:
        import backup_recovery as br
        r = br.trial_backup(base, a.trial)
    elif a.restore_verify:
        import backup_recovery as br
        r = br.restore_verify(base, a.restore_verify, a.snapshot)
    elif a.restore_to:
        r = restore_to(base, a.restore_to)
    else:
        r = make_backup(base, force=a.force)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
