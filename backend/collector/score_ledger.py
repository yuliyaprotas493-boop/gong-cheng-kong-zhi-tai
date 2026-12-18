#!/usr/bin/env python3
"""score_ledger.py — 回执落盘自动记分 → backend/data/score-ledger.json（工部 2026-12-18）

闭环（AGENTS.md「把活必须分出去、干了自动记分做进程序」）：
  执行者把回执落盘到 $CONSOLE_DATA_DIR/receipts/（默认 backend/data/receipts，
  环境变量 CONSOLE_DATA_DIR 覆写）→ 本程序解析回执自动记分 → 原子写
  backend/data/score-ledger.json → backend/orca/refresh.py 每轮刷新、
  backend/hud/publish_web.py 发布同源 → 控制台奖惩榜（api.getAwards）直读。
  gate-dispatch.py 拦截派活违规时也会落 gate_violation 回执，同一条线扣分。

记分规则（固定口径，写进账本供 UI 显示，程序化不靠人盯）：
  完成·证据落盘·审查通过            +5
  完成·证据落盘·审查有条件通过        +4
  完成·证据落盘·审查结论未落盘        +3（只记交付分，未经真审查不加审查分）
  完成·证据未落盘/文件不存在          +1 并标 evidence_unverified（无落盘不算实锤）
  部分完成                          +1
  失败（如实报）                     0（记录不罚，瞒报才是问题）
  封驳返工（result=rejected）        -2
  派活闸门违规（kind=gate_violation）  -2（记在统筹名下）
  巡检超时（kind=patrol_timeout）     -1

回执格式（schema console-receipt/v1）——JSON：
  {"schema":"console-receipt/v1","kind":"receipt","task_id":"T1","seat":"工部",
   "route":"路1","level":"L1","result":"done","review":"pass",
   "evidence":["out/路1.md"],"at":"2026-12-18T10:00:00+08:00","notes":"…"}
  也支持 Markdown 回执：`---` frontmatter 内写 task_id/seat/result/review/
  evidence(逗号分隔)/at，正文自由。gate_violation 由 gate-dispatch.py 自动生成。

幂等：一份回执文件当前只计一条分——entry id 取 源路径+内容 sha256，文件改了
就替换旧条目，重跑不重复入账；删除的回执保留历史条目（账本为凭）。

用法：
  python3 backend/collector/score_ledger.py            # 扫一轮并写账本
  python3 backend/collector/score_ledger.py --dry-run  # 只打印不落盘
  python3 backend/collector/score_ledger.py --selftest # 沙箱自测
退出码：0 正常 / 1 有解析失败或写盘失败。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ledger_unify import default_task_ledger_path, load_tasks, reconcile  # noqa: E402

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", BACKEND / "data"))
RECEIPTS = DATA / "receipts"
OUT = DATA / "score-ledger.json"

SCHEMA = "console-score-ledger/v1"
RECEIPT_SCHEMA = "console-receipt/v1"
RESULTS = ("done", "partial", "failed", "rejected")
REVIEWS = ("pass", "conditional", "rejected", "")
RULES = [
    {"event": "receipt:done:pass", "points": 5, "basis": "完成·证据落盘·审查通过"},
    {"event": "receipt:done:conditional", "points": 4, "basis": "完成·证据落盘·审查有条件通过"},
    {"event": "receipt:done:noreview", "points": 3, "basis": "完成·证据落盘·审查结论未落盘（只记交付分）"},
    {"event": "receipt:done:noevidence", "points": 1, "basis": "完成但证据未落盘，标 evidence_unverified"},
    {"event": "receipt:partial", "points": 1, "basis": "部分完成"},
    {"event": "receipt:failed", "points": 0, "basis": "失败如实报：记录不罚"},
    {"event": "receipt:rejected", "points": -2, "basis": "门下封驳返工"},
    {"event": "gate_violation", "points": -2, "basis": "派活闸门拦截：任务书违规退回"},
    {"event": "patrol_timeout", "points": -1, "basis": "尚书巡检：超时无落盘"},
]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm_result(v):
    v = str(v or "").strip().lower()
    alias = {"完成": "done", "done": "done", "部分完成": "partial", "partial": "partial",
             "失败": "failed", "failed": "failed", "封驳": "rejected", "返工": "rejected",
             "退回": "rejected", "rejected": "rejected"}
    return alias.get(v, v if v in RESULTS else "")


def _norm_review(v):
    v = str(v or "").strip().lower()
    alias = {"通过": "pass", "pass": "pass", "有条件": "conditional", "有条件通过": "conditional",
             "conditional": "conditional", "封驳": "rejected", "rejected": "rejected",
             "未审": "", "": ""}
    return alias.get(v, v if v in REVIEWS else "")


def parse_md_receipt(text):
    """Markdown 回执：取 --- frontmatter 的键值（seat/task_id/result/review/evidence/at）。"""
    m = re.match(r"^---\n([\s\S]*?)\n---", text)
    body = m.group(1) if m else text
    fields = {}
    for line in body.splitlines():
        km = re.match(r"^\s*(?:[-*]\s*)?([A-Za-z_\u4e00-\u9fff]+)\s*[:：]\s*(.+?)\s*$", line)
        if km and km.group(1) not in fields:
            fields[km.group(1)] = km.group(2)
    ev = re.split(r"[,，、;；\s]+", fields.get("evidence", fields.get("证据", "")))
    return {
        "schema": RECEIPT_SCHEMA, "kind": fields.get("kind", "receipt"),
        "task_id": fields.get("task_id", fields.get("任务", "")),
        "seat": fields.get("seat", fields.get("席位", "")), "who": fields.get("who", ""),
        "level": fields.get("level", ""), "route": fields.get("route", ""),
        "result": _norm_result(fields.get("result", fields.get("结果", ""))),
        "review": _norm_review(fields.get("review", fields.get("审查", ""))),
        "evidence": [e for e in ev if e], "at": fields.get("at", ""),
        "notes": fields.get("notes", ""),
    }


def load_receipt(p: Path):
    """返回 (receipt dict | None, 错误说明)。"""
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return None, f"读不到：{e}"
    if p.suffix.lower() == ".json":
        try:
            d = json.loads(raw)
        except ValueError as e:
            return None, f"JSON 解析失败：{e}"
        if not isinstance(d, dict) or d.get("schema") != RECEIPT_SCHEMA:
            return None, f"schema 不是 {RECEIPT_SCHEMA}，跳过"
        d.setdefault("kind", "receipt")
        d["result"] = _norm_result(d.get("result"))
        d["review"] = _norm_review(d.get("review"))
        ev = d.get("evidence") or []
        d["evidence"] = [str(x) for x in ev] if isinstance(ev, list) else [str(ev)]
        return d, ""
    if p.suffix.lower() == ".md":
        r = parse_md_receipt(raw)
        if not r["seat"]:
            return None, "markdown 回执缺 seat/席位，跳过"
        return r, ""
    return None, f"不支持的后缀 {p.suffix}，跳过"


def evidence_ok(evidence, root: Path):
    """证据路径在 root 下真实存在才算落盘（AGENTS.md 现实状态高于叙述）。"""
    if not evidence:
        return False, []
    checked = []
    for e in evidence:
        pe = Path(e).expanduser()
        if not pe.is_absolute():
            pe = root / pe
        checked.append({"path": e, "exists": pe.is_file()})
    return any(c["exists"] for c in checked), checked


def score_one(r: dict, root: Path):
    """一条回执 → (points, reason, flags, event_key)。"""
    kind = r.get("kind", "receipt")
    if kind == "gate_violation":
        return -2, "派活闸门拦截：任务书违规退回，不得开跑", [], "gate_violation"
    if kind == "patrol_timeout":
        return -1, "尚书巡检：超时无落盘", ["timeout"], "patrol_timeout"
    result, review = r.get("result", ""), r.get("review", "")
    if result == "rejected":
        return -2, "门下封驳返工", [], "receipt:rejected"
    if result == "partial":
        return 1, "部分完成（如实报）", [], "receipt:partial"
    if result == "failed":
        return 0, "失败如实报：记录不罚", [], "receipt:failed"
    if result == "done":
        ev_ok, ev_checked = evidence_ok(r.get("evidence", []), root)
        if not ev_ok:
            return 1, "完成但证据未落盘/文件不存在", ["evidence_unverified"], "receipt:done:noevidence"
        if review == "pass":
            return 5, "完成·证据落盘·审查通过", [], "receipt:done:pass"
        if review == "conditional":
            return 4, "完成·证据落盘·审查有条件通过", [], "receipt:done:conditional"
        return 3, "完成·证据落盘·审查结论未落盘（未经真审查不加审查分）", ["review_unrecorded"], "receipt:done:noreview"
    return 0, "result 无法识别，只记录不记分", ["result_unknown"], "receipt:unknown"


def entry_from(r: dict, rel: str, raw: bytes, root: Path):
    points, reason, flags, event = score_one(r, root)
    who = r.get("who") or r.get("seat") or r.get("owner") or "未署名"
    if r.get("kind") == "gate_violation":
        who = r.get("who") or r.get("seat") or "尚书"  # 派活是尚书/统筹的职责线
    entry = {
        "id": "rc-" + hashlib.sha256(rel.encode() + b"\0" + raw).hexdigest()[:16],
        "source": rel,
        "ts": str(r.get("at") or now_iso()),
        "kind": r.get("kind", "receipt"),
        "task_id": str(r.get("task_id", "")),
        "who": who,
        "seat": str(r.get("seat", who)),
        "route": str(r.get("route", "")),
        "level": str(r.get("level", "")),
        "result": r.get("result", ""),
        "review": r.get("review", ""),
        "points": points,
        "reason": reason,
        "rule": event,
        "flags": flags,
        "evidence": r.get("evidence", []),
        "errors": r.get("errors", []),
        "auto": True,
    }
    return entry


def build_ledger(receipts_dir: Path, root: Path, tasks=None, task_ledger_why=""):
    entries, skipped = [], []
    files = sorted(receipts_dir.glob("*")) if receipts_dir.is_dir() else []
    for p in files:
        if p.name.startswith(".") or p.suffix.lower() not in (".json", ".md"):
            continue
        try:
            raw = p.read_bytes()
        except OSError as e:
            skipped.append({"source": str(p.relative_to(receipts_dir)), "why": f"读取失败：{e}"})
            continue
        r, err = load_receipt(p)
        rel = "receipts/" + p.name
        if r is None:
            skipped.append({"source": rel, "why": err})
            continue
        entries.append(entry_from(r, rel, raw, root))
    entries.sort(key=lambda e: (e["ts"], e["id"]))
    # 一份回执当前只计一条分：同 source 后写替换先写（文件改了不重复入账）。
    by_source = {}
    for e in entries:
        by_source[e["source"]] = e
    entries = sorted(by_source.values(), key=lambda e: (e["ts"], e["id"]))
    totals = {}
    for e in entries:
        t = totals.setdefault(e["who"], {"who": e["who"], "points": 0, "entries": 0,
                                         "penalties": 0, "lastAt": ""})
        t["points"] += e["points"]
        t["entries"] += 1
        if e["points"] < 0:
            t["penalties"] += 1
        if e["ts"] > t["lastAt"]:
            t["lastAt"] = e["ts"]
    total_rows = sorted(totals.values(), key=lambda t: (-t["points"], t["who"]))
    # 双账本对账：记分条目与任务账本按 ledgerKey=task_id|seat 对齐（ledger_unify 唯一口径）
    rec = reconcile(entries, tasks)
    rec["taskLedgerWhy"] = task_ledger_why
    return {
        "schema": SCHEMA, "generatedAt": now_iso(), "demo": False,
        "source": str(receipts_dir),
        "rules": RULES,
        "counts": {"entries": len(entries), "skipped": len(skipped),
                   "penalties": sum(1 for e in entries if e["points"] < 0),
                   "reconciled": rec["matched"],
                   "unreconciledTasks": rec["unreconciledCount"]},
        "reconcile": rec,
        "entries": entries,
        "totals": total_rows,
        "skipped": skipped,
    }


def atomic_write_json(path: Path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def print_summary(doc, out_path):
    print(f"回执目录 {doc['source']}：入账 {doc['counts']['entries']} 条"
          f"（罚 {doc['counts']['penalties']}），跳过 {doc['counts']['skipped']}")
    for s in doc["skipped"]:
        print(f"  ⚠ 跳过 {s['source']}：{s['why']}")
    for t in doc["totals"]:
        print(f"  {t['who']:　<6} 总分 {t['points']:+d}（{t['entries']} 条，罚 {t['penalties']}）")
    for e in doc["entries"]:
        flag = f" [{'，'.join(e['flags'])}]" if e["flags"] else ""
        print(f"    {e['ts']} {e['who']} {e['points']:+d} {e['reason']}{flag} ← {e['source']}")
    print(f"账本：{out_path}")


def _selftest():
    ok = True
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        rd = root / "receipts"
        rd.mkdir()
        (root / "out").mkdir()
        (root / "out" / "路1.md").write_text("产物在", encoding="utf-8")
        (rd / "r1.json").write_text(json.dumps({
            "schema": RECEIPT_SCHEMA, "kind": "receipt", "task_id": "T1", "seat": "工部",
            "route": "路1", "level": "L1", "result": "done", "review": "pass",
            "evidence": ["out/路1.md"], "at": "2026-12-18T10:00:00+08:00"}, ensure_ascii=False),
            encoding="utf-8")
        (rd / "r2.md").write_text(
            "---\ntask_id: T1\nseat: 兵部\nresult: 完成\nreview: 通过\n"
            "evidence: out/没有这个文件.md\nat: 2026-12-18T11:00:00+08:00\n---\n正文。\n",
            encoding="utf-8")
        (rd / "gate-violation-1.json").write_text(json.dumps({
            "schema": RECEIPT_SCHEMA, "kind": "gate_violation", "task_id": "任务书.md",
            "who": "尚书", "errors": ["施工未分路"], "at": "2026-12-18T12:00:00+08:00"},
            ensure_ascii=False), encoding="utf-8")
        (rd / "坏文件.json").write_text("{not json", encoding="utf-8")
        doc = build_ledger(rd, root)
        e1 = next(e for e in doc["entries"] if e["source"] == "receipts/r1.json")
        e2 = next(e for e in doc["entries"] if e["source"] == "receipts/r2.md")
        e3 = next(e for e in doc["entries"] if e["kind"] == "gate_violation")
        checks = [
            ("完成+证据+审查通过=+5", e1["points"] == 5),
            ("证据缺失降级+1并标未验证", e2["points"] == 1 and "evidence_unverified" in e2["flags"]),
            ("闸门违规=-2记统筹", e3["points"] == -2 and e3["who"] == "尚书"),
            ("坏文件跳过不炸", any("坏文件" in s["source"] for s in doc["skipped"])),
            ("totals 汇总正确", {t["who"]: t["points"] for t in doc["totals"]}
             == {"工部": 5, "兵部": 1, "尚书": -2}),
        ]
        # 幂等：重跑同目录，条目 id 与总分完全一致。
        doc2 = build_ledger(rd, root)
        checks.append(("重跑幂等", json.dumps(doc2["totals"], sort_keys=True)
                       == json.dumps(doc["totals"], sort_keys=True)
                       and [e["id"] for e in doc2["entries"]] == [e["id"] for e in doc["entries"]]))
        # 回执更新后重记：同 source 替换旧条目，不双计。
        (rd / "r1.json").write_text(json.dumps({
            "schema": RECEIPT_SCHEMA, "kind": "receipt", "task_id": "T1", "seat": "工部",
            "result": "rejected", "review": "rejected", "evidence": ["out/路1.md"],
            "at": "2026-12-18T13:00:00+08:00"}, ensure_ascii=False), encoding="utf-8")
        doc3 = build_ledger(rd, root)
        src1 = [e for e in doc3["entries"] if e["source"] == "receipts/r1.json"]
        checks.append(("同回执只留当前分", len(src1) == 1 and src1[0]["points"] == -2))
        # 双账本对账：T1 completed 对齐、T9 无回执明列、查无任务打 flag
        tasks = {"T1": {"id": "T1", "owner": "工部", "state": "completed"},
                 "T9": {"id": "T9", "owner": "兵部", "state": "completed"}}
        doc4 = build_ledger(rd, root, tasks)
        checks.append(("对账匹配补taskState/owner", any(
            e["taskState"] == "completed" and e["owner"] == "工部"
            and e["ledgerKey"] == "T1|工部" for e in doc4["entries"])))
        checks.append(("终态无回执明列", doc4["reconcile"]["unreconciledCount"] == 1
                       and doc4["reconcile"]["unreconciledTasks"][0]["task_id"] == "T9"))
        doc5 = build_ledger(rd, root, {})
        checks.append(("查无任务打flag", any("task_not_in_ledger" in e["flags"]
                                            for e in doc5["entries"] if e["kind"] == "receipt")))
        doc6 = build_ledger(rd, root, None, "未配置")
        checks.append(("账本不可用明标不误报", doc6["reconcile"]["taskLedgerAvailable"] is False
                       and all("task_not_in_ledger" not in e["flags"] for e in doc6["entries"])))
        for name, good in checks:
            print(f"[自测] {name} → {'PASS' if good else 'FAIL'}")
            ok = ok and good
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="回执落盘自动记分")
    ap.add_argument("--receipts", default=str(RECEIPTS))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--root", default=str(BACKEND.parent),
                    help="证据存在性核对的根（默认仓库根）")
    ap.add_argument("--task-ledger", default=None,
                    help="任务账本 channel-tasks.json 路径（默认 env CHANNEL_TASKS_DB）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    tl_path = Path(args.task_ledger) if args.task_ledger else default_task_ledger_path()
    tasks, tl_why = load_tasks(tl_path)
    doc = build_ledger(Path(args.receipts), Path(args.root), tasks, tl_why)
    if args.dry_run:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    atomic_write_json(Path(args.out), doc)
    print_summary(doc, args.out)
    return 0 if doc["counts"]["entries"] > 0 or not doc["skipped"] else 1


if __name__ == "__main__":
    sys.exit(main())
