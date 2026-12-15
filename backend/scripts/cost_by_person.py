#!/usr/bin/env python3
"""费用按人归因: 只认真实账,分不清的进 unknown,不按消息数摊钱冒充费用。
数据源(实测 2026-12-14):
 1) toolkit/agent.db ledger(id,model,cost,ts,note) —— 无 who 列时进 unknown。
 2) 约定新账本 cost-ledger.jsonl(数据目录): {ts,who,model,channel,costUsd,taskId,note}
    派活/查账时 append;who 用中文名。channel: subscription|free|metered|preset。
 3) comms.jsonl: 只有 from/model,无 cost/token 字段 —— 只出"活动量"(消息数/模型分布),
    明标 activity_not_cost,绝不换算成钱。
 4) snapshot costs.daily/models: 平台/模型口径总量,无 who —— 只作对账总额参考。
输出 JSON: byPerson(真账), unknownCostUsd, activityByPerson, reconciliation。
"""
import json, os, sqlite3, collections
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
AGENT_DB = Path(os.environ.get("AGENT_DB", HERE.parent / "toolkit/agent.db"))
COST_LEDGER = Path(os.environ.get("COST_LEDGER", DATA / "cost-ledger.jsonl"))
COMMS = Path(os.environ.get("COMMS_JSONL", DATA / "comms.jsonl"))
SNAPSHOT = Path(os.environ.get("COST_SNAPSHOT", DATA / "snapshot-payload.json"))

def from_agent_db(db=AGENT_DB):
    if not db.exists():
        return [], "missing"
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cols = [r[1] for r in c.execute("PRAGMA table_info(ledger)")]
    rows = c.execute("SELECT model,cost,ts,note FROM ledger").fetchall()
    return ([{"who": None, "model": m, "costUsd": cost, "ts": ts, "note": n,
              "source": "agent.db-ledger"} for m, cost, ts, n in rows],
            f"cols={cols} rows={len(rows)} has_who={'who' in cols}")

def from_cost_ledger(path=COST_LEDGER):
    if not path.exists():
        return [], "missing(还没人按新格式记账)"
    out, bad = [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue  # 空行与 # 约定文件头不算账行、不算 bad
        try:
            r = json.loads(line)
            assert isinstance(r["costUsd"], (int, float))
            out.append({"who": r.get("who") or None, "model": r.get("model", ""),
                        "channel": r.get("channel", ""), "costUsd": float(r["costUsd"]),
                        "ts": r.get("ts"), "taskId": r.get("taskId", ""),
                        "source": "cost-ledger.jsonl"})
        except Exception:
            bad += 1
    return out, f"rows={len(out)} bad={bad}"

def activity(path=COMMS):
    by = collections.defaultdict(lambda: {"messages": 0, "models": collections.Counter()})
    total = with_model = 0
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            total += 1
            who = r.get("from") or "未记录"
            by[who]["messages"] += 1
            m = r.get("model")
            if m and m != "未记录":
                with_model += 1
                by[who]["models"][m] += 1
    return ({"totalMessages": total, "withModel": with_model,
             "byPerson": {k: {"messages": v["messages"], "models": dict(v["models"])}
                          for k, v in sorted(by.items(), key=lambda x: -x[1]["messages"])[:20]}},
            "activity_not_cost: comms 无 cost/token 字段")

def snapshot_totals(path=SNAPSHOT):
    try:
        costs = json.loads(path.read_text(encoding="utf-8"))["snapshot"]["costs"]
        return {"checkedAt": costs.get("checkedAt"), "balanceUsd": costs.get("balanceUsd"),
                "daily": costs.get("daily", []),
                "modelsSpent": [{"name": m.get("name"), "spentUsd": m.get("spentUsd"),
                                 "channel": m.get("channel")} for m in costs.get("models", [])]}
    except Exception as e:
        return {"error": str(e)}

def main():
    db_rows, db_note = from_agent_db()
    cl_rows, cl_note = from_cost_ledger()
    act, act_note = activity()
    by_person, unknown = collections.defaultdict(float), 0.0
    for r in db_rows + cl_rows:
        if r["who"]:
            by_person[r["who"]] += r["costUsd"]
        else:
            unknown += r["costUsd"]
    print(json.dumps({
        "byPersonCostUsd": dict(by_person), "unknownCostUsd": round(unknown, 6),
        "ledgerRows": len(db_rows) + len(cl_rows),
        "sources": {"agentDb": db_note, "costLedger": cl_note, "comms": act_note},
        "activity": act, "snapshotTotalsForReconciliation": snapshot_totals(),
        "verdict": ("真账为空/无 who,按人费用现在算不出来;先按 cost-ledger.jsonl 记账,"
                    "或给 agent.db ledger 加 who/task_id 列。活动量不等于费用。")
        if not by_person else "byPerson 来自真实账行",
    }, ensure_ascii=False, indent=1))

if __name__ == "__main__":
    main()
