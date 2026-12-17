#!/usr/bin/env python3
"""控制台接线层: agentctl(scan/route/reflect/ledger) + evolution账本 + quota
-> 数据目录 console-infra.json (与 quota-live.json 同级)
六项: scan进待办 / route进派活 / reflect晋升守则 / evolution账本 / proactive todos / free dispatch
纯标准库, 只读真实落盘数据, 未真通明标, 编号不露(只给标题/中文名)。
"""
import json, os, sys, time, datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import agentctl as A

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
DB = Path(os.environ.get("AGENT_DB", HERE / "agent.db"))
OUT = DATA / "console-infra.json"
EVOL = Path(os.environ.get("EVOLUTION_DIR", HERE.parent / "evolution"))
RULES = Path(os.environ.get("COMMON_RULES", DATA / "COMMON-RULES.md"))
QUOTA = DATA / "quota-live.json"
REASON_ZH = {"overdue": "已逾期", "blocked": "被阻塞"}

def age_zh(ts):
    h = (time.time() - ts) / 3600
    return f"{h:.0f}小时前" if h >= 1 else f"{h*60:.0f}分钟前"

PRICE_CAP_PER_MTOK = 4.0  # 演示价格上限占位值: 接真账按自己的采购价配置, 不写私人细则

def dispatch_for(task, spent, budget=6.0):
    """route进派活: 按任务性质定最低等级, route()选最便宜够用 + 回退链 + 被滤原因。"""
    title, owner = task["title"], task.get("owner", "")
    if owner in ("用户", "user") or task["status"] == "waiting_user":
        return {"派给": "等用户定", "模型": None, "回退链": [], "被滤原因": ["需用户拍板, 不自动派"]}
    if any(k in title for k in ("架构", "重构", "审查")):
        tier, need = "mid", ["text", "tools"]
    elif any(k in title for k in ("查", "整理", "扫描", "统计", "索引")):
        tier, need = "limited", ["text"]
    else:
        tier, need = "mid", ["text", "tools"]
    r = A.route(A.DEFAULT_MODELS, tier, PRICE_CAP_PER_MTOK, need, spent, budget)
    chain = [m["name"] for m in sorted(
        (m for m in A.DEFAULT_MODELS if A.TIER_RANK[m["tier"]] >= A.TIER_RANK[tier]
         and m["cost_per_mtok"] <= PRICE_CAP_PER_MTOK and set(need) <= set(m["capabilities"])),
        key=lambda m: (A.TIER_RANK[m["tier"]], m["cost_per_mtok"]))]
    filtered = ["输出价超自设单价上限禁用", "预算达自设总上限停用", "单通道超各自单日封顶(阈值在配置, 不写死)"]
    if r["model"] and r["model"] != "free-flash":
        filtered.append("免费档等级不够" if tier != "limited" else "免费档能力不够")
    return {"派给": owner or "小弟池", "模型": r["model"], "理由": r["reason"],
            "回退链": chain, "被滤原因": filtered,
            "免费可派": bool(chain and chain[0] == "free-flash")}

def promote_reflections(c, rules_path=RULES):
    """reflect晋升守则: promoted=1 且未进守则的规则追加进 COMMON-RULES(去重)。"""
    text = rules_path.read_text() if rules_path.exists() else ""
    added = []
    for r in c.execute("SELECT * FROM reflections WHERE promoted=1"):
        if r["rule"] not in text:
            line = f"- {r['rule']}（reflect晋升: 复发{r['count']}次, {datetime.date.today()}）\n"
            with open(rules_path, "a") as f: f.write(line)
            text += line; added.append(r["rule"])
    return added

def build():
    c = A.db(DB)
    spent = c.execute("SELECT COALESCE(SUM(cost),0) s FROM ledger").fetchone()["s"]
    # 1+5 scan/proactive -> 待办
    scanned = {t["id"]: t for t in A.proactive_scan(c, stale_hours=24)}
    todos, proactive = [], []
    for r in c.execute("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') ORDER BY due"):
        t = dict(r); hit = scanned.get(t["id"])
        reasons = []
        if hit:
            reasons = [REASON_ZH.get(x, "久无活动" if x.startswith("stale") else x) for x in hit["reasons"]]
        card = {"标题": t["title"], "负责人": t["owner"] or "未派", "状态": t["status"],
                "最后活动": age_zh(t["updated"]), "提醒": reasons,
                "派活": dispatch_for(t, spent)}
        todos.append(card)
        if reasons: proactive.append({"一句话": f"{t['title']}：{'、'.join(reasons)}", **card})
    # quota告警进proactive(真数据)
    quota_alerts, quota_age = [], None
    if QUOTA.exists():
        q = json.loads(QUOTA.read_text())
        quota_age = q.get("fetched_at")
        for p in q.get("providers", []):
            for lane in p.get("lanes", []):
                if lane.get("remain_week_pct", 100) < 40:
                    quota_alerts.append(f"{p['provider']} 本周只剩{lane['remain_week_pct']}%")
        for name in q.get("pending", {}):
            quota_alerts.append(f"{name} 额度还没接上")
    # 4 evolution账本
    ledger = []
    lp = EVOL / "ledger.jsonl"
    if lp.exists():
        ledger = [json.loads(x) for x in lp.read_text().splitlines() if x.strip()]
    scores = {}
    for e in ledger: scores[e["who"]] = scores.get(e["who"], 0) + e["points"]
    # 3 reflect状态
    reflects = [{"规则": r["rule"], "复发": r["count"], "已晋升": bool(r["promoted"])}
                for r in c.execute("SELECT * FROM reflections ORDER BY count DESC")]
    promoted_now = promote_reflections(c)
    # 6 free dispatch数据
    free = [d for d in (t["派活"] for t in todos) if d.get("免费可派")]
    data = {
        "生成时间": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "数据来源": "agentctl agent.db + evolution/ledger.jsonl + quota-live.json 真实落盘",
        "待办": todos,
        "主动提醒": {"条数": len(proactive) + len(quota_alerts),
                     "一句话": (f"{len(proactive)}件任务要盯、{len(quota_alerts)}条额度提醒"
                                if proactive or quota_alerts else "暂时没要盯的"),
                     "任务提醒": proactive, "额度提醒": quota_alerts, "额度数据时间": quota_age},
        "派活路由": {"已花": spent, "预算上限": 6.0, "预算状态": A.budget_guard(spent, 6.0),
                     "模型池": A.DEFAULT_MODELS},
        "免费派活": {"可免费派条数": len(free), "说明": "免费档够用的活先派免费, 不够才上订阅",
                     "清单": [t["标题"] for t in todos if t["派活"].get("免费可派")]},
        "进化账本": {"分数": dict(sorted(scores.items(), key=lambda kv: -kv[1])),
                     "最近": ledger[-8:]},
        "纠错规则": {"全部": reflects, "本次新晋升守则": promoted_now},
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return data

if __name__ == "__main__":
    d = build()
    print(json.dumps({"待办": len(d["待办"]), "主动提醒": d["主动提醒"]["一句话"],
                      "免费可派": d["免费派活"]["可免费派条数"],
                      "进化分数": d["进化账本"]["分数"],
                      "新晋升": d["纠错规则"]["本次新晋升守则"],
                      "输出": str(OUT)}, ensure_ascii=False))
