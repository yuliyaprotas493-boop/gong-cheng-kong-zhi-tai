#!/usr/bin/env python3
"""任务真源供给（加速前端12-A）：只读投影承诺账本给界面。

真源：backend/data/commitments.json（承诺账本唯一真相，本程序只读、
绝不写账本、不备份、不洗白）。指纹复算与 scripts/execution_loop.py
_ledger_fingerprint 同公式（sha256 规范化 version+daily_spawn+
commitments，含 batches/compass_baseline 键时同入指纹——指南落地4/13）；指纹不符、或非空账本缺指纹，一律 state=error 明标，
不静默重焊、不拿旧投影冒充。

产物 backend/data/tasks-live.json（*-live.json 运行态，不入仓），由
snapshot_loop 2e 步每轮生产（子进程跑本程序只读投影）并经
publish_web 唯一写者同源双发 public 与已存在的 dist；
live_producers_loop 只镜像读数、不生产 tasks（防双写者）。状态四分，不编数：
  unregistered  账本文件不存在——total=null，不冒充真空 0
  empty         账本存在且指纹过、0 条——真空，total=0
  ok            投影成功——total/原状态计数/映射计数/任务列表
  error         坏 JSON/形状不对/指纹不符或非空缺指纹——total=null
                + reason 点名，tasks=[] 不发半真数据
未知状态值（不在账本状态全集）不整表丢弃：逐条映射停滞/待输入，
顶层 warnings 点名 id 与原值，byStatus 仍按原值计数（和=total）。
空 id 条目跳过、重复 id 留首条跳后条（防前端 key 撞），均进 warnings
点名；total=投影条数、ledgerTotal=账本条数，两口径明标分开，
byStatus/byMappedStatus 只数投影条（和=total）。账本非空却全被跳过
→ state=error total=null 不冒充真空。

绝不输出：领取/token_hash、授权来源、任务书路径、指纹值、本机
绝对路径（证据路径只留文件名 basename；文本字段内嵌的常见绝对路径
/home|/Users|/root|/tmp|/var|/etc|/opt|/usr|/private|/mnt|/srv|
/Volumes 与 ~/、~用户/ 同样只留 basename）。
待批准是派发前审批闸：仅待派+待批准=true 时 status=待拍板；其余
状态+待批准保留原映射并进 warnings 点名组合异常（不掩盖在跑、
不把未知/阻塞推到用户面前拍板）。ledgerStatus 保留账本原状态。
用法：python3 tasks_live.py [--ledger 路径] [--out 路径]
"""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DEFAULT_LEDGER = DATA / "commitments.json"
DEFAULT_OUT = DATA / "tasks-live.json"

LEDGER_STATUSES = ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞", "未知"]
STATUS_MAP = {
    "待派": "READY",
    "在跑": "RUNNING",
    "待审": "VERIFYING",
    "封驳返工": "FAILED",
    "完成": "DONE",
    "阻塞": "BLOCKED",
    "未知": "停滞/待输入",
}
UNKNOWN_MAPPED = "停滞/待输入"
PENDING_APPROVAL = "待拍板"
MAPPED_STATUSES = ["READY", "RUNNING", "VERIFYING", "FAILED", "DONE",
                   "BLOCKED", UNKNOWN_MAPPED, PENDING_APPROVAL]

# 文本字段内嵌本机绝对路径只留 basename（证据路径另走 _basename）。
# 前缀扩到常见绝对路径与 ~/、~用户/（刑部条件8）；前置边界防误伤
# URL 内嵌段（https://x/tmp/f）与相对路径、分数等正常文本。
_ABS_PATH_RE = re.compile(
    r"(?<![\w/:.\-~])(?:~[\w.\-]*/|"
    r"/(?:home|Users|root|tmp|var|etc|opt|usr|private|mnt|srv|Volumes)/)"
    r"[^\s，。；：、）)\]】\"']+")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _basename(path_text):
    return path_text.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _s(value):
    """字符串字段：非字符串一律空串（不 repr 泄漏结构），内嵌绝对路径脱敏。"""
    if not isinstance(value, str):
        return ""
    return _ABS_PATH_RE.sub(lambda m: _basename(m.group(0)), value)


def _ledger_fingerprint(doc):
    """与 scripts/execution_loop.py _ledger_fingerprint 同公式，勿改口径。"""
    payload = {"version": int((doc.get("meta") or {}).get("version", 0)),
               "daily_spawn": (doc.get("meta") or {}).get("daily_spawn", {}),
               "commitments": doc.get("commitments", [])}
    if "batches" in doc:  # 指南落地4：与 execution_loop 同口径
        payload["batches"] = doc.get("batches")
    if "compass_baseline" in doc:  # 指南落地13：罗盘基准同口径
        payload["compass_baseline"] = doc.get("compass_baseline")
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def _project(c, tid, warnings):
    ledger_status = c.get("状态") if isinstance(c.get("状态"), str) else ""
    if ledger_status not in STATUS_MAP:
        warnings.append(
            f"任务 {tid} 状态值不在账本全集："
            f"{ledger_status!r}，逐条映射{UNKNOWN_MAPPED}不丢弃")
        mapped = UNKNOWN_MAPPED
    else:
        mapped = STATUS_MAP[ledger_status]
    if c.get("待批准") is True:
        if ledger_status == "待派":
            mapped = PENDING_APPROVAL
        else:
            warnings.append(
                f"任务 {tid} 状态{ledger_status!r}+待批准=true 组合异常"
                f"（待批准只应在待派），保留原映射{mapped}不并入待拍板")
    updated = _s(c.get("更新时间"))
    depends = c.get("依赖")
    priority = c.get("优先级")
    return {
        "id": tid,
        "title": _s(c.get("目标")),
        "owner": _s(c.get("负责席")),
        "reviewer": _s(c.get("审查席")),
        "status": mapped,
        "ledgerStatus": ledger_status,
        "statusNote": _s(c.get("阻塞原因")) or _s(c.get("下一动作")),
        "nextAction": _s(c.get("下一动作")),
        "acceptance": _s(c.get("验收")),
        "dependsOn": [_s(d) for d in depends if isinstance(d, str)]
                     if isinstance(depends, list) else [],
        "line": _s(c.get("根目标及版本")),
        "priority": priority if isinstance(priority, int)
                    and not isinstance(priority, bool) else None,
        "createdAt": _s(c.get("创建时间")),
        "lastActivityAt": updated,
        "completedAt": updated if ledger_status == "完成" else "",
        "evidence": _basename(c["证据路径"])
                    if isinstance(c.get("证据路径"), str) else "",
        "branch": "",
        "worktree": "",
        "previewUrl": "",
        "diffText": "",
        "diffSummary": "",
        "spec": "",
        "body": "",
        "subject": "",
        "dispatchTo": "",
        "filesModified": [],
        "writePaths": [],
        "testCommands": [],
    }


def collect(ledger):
    """读账本只读投影；返回供给 dict（四态见头注），不抛业务异常。"""
    ledger = Path(ledger)
    doc = {
        "schema": "console-tasks/v1",
        "generatedAt": now_iso(),
        "source": "backend/collector/tasks_live.py 只读投影 "
                  "backend/data/commitments.json（承诺账本唯一真相，"
                  "指纹复算校验，只读不写账本）",
        "ledger": "backend/data/commitments.json",
        "state": "error",
        "total": None,
        "ledgerTotal": None,
        "byStatus": None,
        "byMappedStatus": None,
        "tasks": [],
        "ledgerVersion": None,
        "ledgerUpdatedAt": "",
        "warnings": [],
        "reason": "",
    }
    if not ledger.exists():
        doc["state"] = "unregistered"
        doc["reason"] = "承诺账本文件还不存在（任务真源未登记）"
        return doc
    try:
        raw = ledger.read_text(encoding="utf-8")
    except OSError as e:
        doc["reason"] = f"承诺账本读不到：{e.strerror or type(e).__name__}"
        return doc
    try:
        book = json.loads(raw)
    except ValueError as e:
        doc["reason"] = f"承诺账本 JSON 损坏：{e}"
        return doc
    if not isinstance(book, dict) \
            or not isinstance(book.get("commitments"), list):
        doc["reason"] = "承诺账本形状不对（缺 commitments 列表）"
        return doc
    meta = book.get("meta", {})
    if not isinstance(meta, dict):
        doc["reason"] = "承诺账本形状不对（meta 不是对象）"
        return doc
    for i, c in enumerate(book["commitments"]):
        if not isinstance(c, dict):
            doc["reason"] = f"承诺账本形状不对（commitments[{i}] 不是对象）"
            return doc
    try:
        version = int(meta.get("version", 0))
    except (TypeError, ValueError):
        doc["reason"] = "承诺账本 meta.version 不是整数，拒绝投影待人工对账"
        return doc
    if isinstance(meta.get("version", 0), bool):
        doc["reason"] = "承诺账本 meta.version 不是整数，拒绝投影待人工对账"
        return doc
    fingerprint = meta.get("fingerprint")
    nonempty = bool(book["commitments"]) or version > 0 \
        or bool(meta.get("daily_spawn")) or bool(book.get("batches")) \
        or bool(book.get("compass_baseline"))
    if nonempty and not (isinstance(fingerprint, str)
                         and fingerprint.strip()):
        doc["reason"] = ("非空账本缺 meta.fingerprint：疑似删指纹绕过"
                         "手改检出，拒绝投影待人工对账裁定")
        return doc
    if fingerprint and fingerprint != _ledger_fingerprint(book):
        doc["reason"] = ("账本指纹不符：commitments.json 被绕过机制改动"
                         "（手改/投影回写），唯一真相被污染，"
                         "拒绝投影待人工对账裁定")
        return doc
    warnings = []
    tasks = []
    seen_ids = set()
    for i, c in enumerate(book["commitments"]):
        tid = _s(c.get("id")).strip()
        if not tid:
            warnings.append(
                f"commitments[{i}] id 为空，跳过该条不投影"
                f"（total 按投影条数，账本条数见 ledgerTotal）")
            continue
        if tid in seen_ids:
            warnings.append(
                f"任务 {tid} id 重复（commitments[{i}]），"
                f"留首条跳过该条不投影")
            continue
        seen_ids.add(tid)
        tasks.append(_project(c, tid, warnings))
    ledger_total = len(book["commitments"])
    if ledger_total and not tasks:
        doc.update(ledgerTotal=ledger_total, ledgerVersion=version,
                   ledgerUpdatedAt=_s(meta.get("updated_at")),
                   warnings=warnings,
                   reason=f"承诺账本 {ledger_total} 条全因空/重复 id "
                          f"被跳过，无可投影条目，拒绝冒充真空待人工对账")
        return doc
    by_status = {s: 0 for s in LEDGER_STATUSES}
    for t in tasks:
        by_status[t["ledgerStatus"]] = by_status.get(t["ledgerStatus"], 0) + 1
    by_mapped = {s: 0 for s in MAPPED_STATUSES}
    for t in tasks:
        by_mapped[t["status"]] += 1
    doc.update(
        state="empty" if not tasks else "ok",
        total=len(tasks),
        ledgerTotal=ledger_total,
        byStatus=by_status,
        byMappedStatus=by_mapped,
        tasks=tasks,
        ledgerVersion=version,
        ledgerUpdatedAt=_s(meta.get("updated_at")),
        warnings=warnings,
    )
    if not tasks:
        doc["reason"] = "承诺账本已建但尚无任务（真空）"
    return doc


def atomic_write(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="任务真源供给（只读投影承诺账本）")
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER),
                    help="承诺账本路径（默认 backend/data/commitments.json）")
    ap.add_argument("--out", default=str(DEFAULT_OUT),
                    help="产物路径（默认 backend/data/tasks-live.json）")
    a = ap.parse_args(argv)
    doc = collect(a.ledger)
    atomic_write(a.out, doc)
    print(f"任务真源 state={doc['state']} total={doc['total']} "
          f"ledgerTotal={doc['ledgerTotal']} "
          f"byStatus={doc['byStatus']} byMappedStatus={doc['byMappedStatus']}"
          + (f" warnings={len(doc['warnings'])}" if doc["warnings"] else "")
          + (f" reason={doc['reason']}" if doc["reason"] else "")
          + f" -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
