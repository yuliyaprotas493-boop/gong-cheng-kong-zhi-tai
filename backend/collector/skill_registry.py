#!/usr/bin/env python3
"""技能登记读数供给（加速学习7-B）：只读重放技能账本给界面。

真源：backend/data/learning/skills.jsonl（scripts/skill_lifecycle.py 的
store，本程序只读、绝不写该 store）。重放复用 skill_lifecycle 的
read_events/replay 同一口径（坏行/非法历史点名拒绝），不另立解析。

产物 backend/data/skill-registry-live.json（*-live.json 运行态，不入仓），
由 live_producers_loop 每轮生产、publish_web 发布到页面同源，前端
api.getSkillRegistry 只读。状态四分，不编数：
  unregistered  store 文件不存在（还没登记过）——total=null，不冒充真空 0
  empty         store 存在但 0 条事件——真空，total=0
  ok            重放成功——total/各状态数/最近登记（按 updated_at 倒序）
  error         store 损坏/重放拒绝/读失败——total=null + reason 点名
读侧 degraded 标志（加速学习24）：产物恒带 degraded/
degradedReasons/residualCounts 三字段。重放成功（ok/empty）时
degraded 为真布尔——复用 skill_lifecycle.read_degraded 计数
（legacy绝对/非规范相对/家目录残余/无哈希旧条目/哈希格式坏/
孤儿哈希任一>0 即 true，reasons 中文点名含计数，reason 字段
亦明标降级不背书），但不改变 state/total 计数。error/
unregistered 时 degraded=null（未知/不适用，不得 false 假绿）、
degradedReasons=[]、residualCounts=null。前端据此明标降级或
「降级状态未知」，旧供给缺字段同样按未知处理不假绿。
用法：python3 skill_registry.py [--store 路径] [--out 路径]
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DEFAULT_STORE = ROOT / "backend" / "data" / "learning" / "skills.jsonl"
DEFAULT_OUT = DATA / "skill-registry-live.json"
RECENT_MAX = 8

sys.path.insert(0, str(ROOT / "scripts"))
import skill_lifecycle as sl  # noqa: E402  只读复用 read_events/replay/STATUSES


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def collect(store):
    """读 store 重放计数；返回供给 dict（四态见头注），不抛业务异常。"""
    store = Path(store)
    doc = {
        "schema": "console-skill-registry/v1",
        "generatedAt": now_iso(),
        "source": "backend/collector/skill_registry.py 只读重放 "
                  "backend/data/learning/skills.jsonl（skill_lifecycle 口径）",
        "store": "backend/data/learning/skills.jsonl",
        "state": "error",
        "total": None,
        "byStatus": None,
        "recent": [],
        "eventCount": None,
        "storeMtime": "",
        "reason": "",
        # 加速学习24：默认未知（error/unregistered），重放成功后
        # 才填真布尔；null 不得被前端当 false 假绿。
        "degraded": None,
        "degradedReasons": [],
        "residualCounts": None,
    }
    if not store.exists():
        doc["state"] = "unregistered"
        doc["reason"] = "技能账本文件还不存在（尚未登记任何技能）"
        return doc
    try:
        doc["storeMtime"] = datetime.fromtimestamp(
            store.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _lines, events = sl.read_events(store)
        state = sl.replay(events, store=store)  # 口径由 store 位置定
    except sl.Reject as e:
        doc["reason"] = f"技能账本重放拒绝：{e}"
        return doc
    except OSError as e:
        doc["reason"] = f"技能账本读不到：{e}"
        return doc
    by_status = {s: 0 for s in sl.STATUSES}
    for s in state.values():
        by_status[s["status"]] += 1
    recent = sorted(state.values(),
                    key=lambda s: (s.get("updated_at", ""), s["name"]),
                    reverse=True)[:RECENT_MAX]
    deg = sl.read_degraded(events)
    doc.update(
        state="empty" if not state else "ok",
        total=len(state),
        byStatus=by_status,
        eventCount=len(events),
        recent=[{"name": s["name"], "version": s["version"],
                 "status": s["status"], "ownerSeat": s["owner_seat"],
                 "updatedAt": s.get("updated_at", "")} for s in recent],
        degraded=deg["degraded"],
        degradedReasons=deg["reasons"],
        residualCounts=deg["counts"],
    )
    if not state:
        doc["reason"] = "技能账本已建但尚无登记（真空）"
    if deg["degraded"]:
        # 明标降级不背书，但 state/total 计数照常不改（兼容读）。
        mark = ("降级兼容读（degraded，不背书）：账本残余 "
                + "、".join(deg["reasons"])
                + "；计数照常显示，残余走程序迁移清零后 check 才放行")
        doc["reason"] = f"{doc['reason']}；{mark}" if doc["reason"] \
            else mark
    return doc


def atomic_write(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="技能登记读数供给（只读重放）")
    ap.add_argument("--store", default=str(DEFAULT_STORE),
                    help="技能账本路径（默认 backend/data/learning/skills.jsonl）")
    ap.add_argument("--out", default=str(DEFAULT_OUT),
                    help="产物路径（默认 backend/data/skill-registry-live.json）")
    a = ap.parse_args(argv)
    doc = collect(a.store)
    atomic_write(a.out, doc)
    print(f"技能登记读数 state={doc['state']} total={doc['total']} "
          f"byStatus={doc['byStatus']} events={doc['eventCount']} "
          f"degraded={doc['degraded']}"
          + (f" reason={doc['reason']}" if doc["reason"] else "")
          + f" -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
