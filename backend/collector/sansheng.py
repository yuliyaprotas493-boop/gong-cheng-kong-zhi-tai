#!/usr/bin/env python3
"""三省六部调度：任务流转状态机 + 尚书管家巡检 -> sansheng-live.json。

制度（2026-12-15 绽令，借 cft0808/edict MIT 机制不整搬）：
太子分拣（小事自动办/大事建任务）→ 中书规划 → 门下审查（封驳权，
驳回带理由退回中书）→ 尚书派发（调度管家：派活/催活/查落盘/额度）
→ 六部按专长执行 → 验收。绽定方向验收，Muse 中书不亲力亲为。

固定十四席与职责来自 organization.py；模型绑定由本地组织注册表提供。
历史任务流转仅作兼容展示，不代表宿主已完成组织迁移。
账本：backend/data/sansheng-ledger.json（tasks 列表）；缺失或损坏时
标记未知，任务为空。资源状态通过现有本地配置读取，不发模型请求。
"""
import json
import os
import sys
import tempfile
import organization
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND / "orca"))
import model_resources
import resource_config
from goal_projection import read_projection

DATA = Path(os.environ.get("CONSOLE_DATA_DIR", BACKEND / "data"))
LEDGER = DATA / "sansheng-ledger.json"
OUT = DATA / "sansheng-live.json"

STAGES = ["triage", "planning", "review", "dispatch", "executing", "acceptance", "done"]
STAGE_LABEL = {
    "triage": "太子分拣", "planning": "中书规划", "review": "门下审查",
    "dispatch": "尚书派发", "executing": "六部执行", "acceptance": "验收", "done": "已完成",
}
# 合法流转：封驳 review->planning 必须带理由；小事 triage->executing 自动办。
TRANSITIONS = {
    "triage": {"planning", "executing"},
    "planning": {"review"},
    "review": {"dispatch", "planning"},
    "dispatch": {"executing"},
    "executing": {"acceptance"},
    "acceptance": {"done", "executing"},
    "done": set(),
}
DUTIES = {
    "Muse": "总指挥：战略、用人、监督",
    "太子": "用户沟通、分拣与反馈",
    "中书": "战略规划、任务拆解",
    "门下": "独立审查、封驳，作者不自审",
    "尚书": "执行调度、巡检与协调",
    "工部": "工程建设、前端、构建与部署",
    "兵部": "核心研发、架构攻坚",
    "户部": "费用、预算、额度",
    "吏部": "人才、名册、技能",
    "礼部": "文档与沟通",
    "刑部": "质量、验证与合规",
}
ROLES = ["Muse", "太子", "中书", "门下", "尚书"]
DEPARTMENTS = ["工部", "兵部", "户部", "吏部", "礼部", "刑部"]


def roster_rows(registry):
    """Keep v1 frontend row shape; never infer occupants from model names."""
    seats = organization.public_roster(registry)["seats"]

    def row(label, key):
        people = [s for s in seats if s["role"] == label]
        names = "、".join(s["displayName"] + ("（待绑定）" if s["status"] == "unbound"
                          else "（待核验）") for s in people)
        return {key: label, "duty": DUTIES[label], "who": names}

    return ([{"role": "用户", "duty": "定方向、验收", "who": "用户"}]
            + [row(label, "role") for label in ROLES],
            [row(label, "dept") for label in DEPARTMENTS])

STUCK_MIN = 30  # 执行中超过 30 分钟无落盘活动，管家催活/建议换人
STALE_AFTER_SEC = 600  # sansheng-live 快照过期阈值（邮箱意见P4 对齐）：
# 生产周期 live_producers_loop INTERVAL=120s（sleep120+cycle，dashboard
# 步偶发耗时拉长单轮），前端 30s 重拉；600=5 个生产周期，容单轮慢步与
# 发布/重拉延迟，又不把十几分钟旧数当现况（旧 1800=15 周期借催活
# 30 分钟口径，与采集周期不匹配）。读取方按 generatedAt 年龄超此值标
# stale，不拿旧快照冒充现况。


def transition(task, to, reason=""):
    """流转一格；非法流转或封驳无理由直接报错，不静默。"""
    cur = task.get("stage", "triage")
    if to not in TRANSITIONS.get(cur, set()):
        raise ValueError(f"非法流转 {cur} -> {to}")
    if cur == "review" and to == "planning" and not reason.strip():
        raise ValueError("门下封驳必须带理由")
    task.setdefault("history", []).append(
        {"from": cur, "to": to, "reason": reason, "at": _now()})
    task["stage"] = to
    if cur == "review" and to == "planning":
        task.setdefault("rejections", []).append({"reason": reason, "at": _now()})
    return task


def butler_patrol(tasks, now=None):
    """尚书管家巡检：认落盘最后活动，卡住催活/建议换人，审批只提醒一次。"""
    now = now or datetime.now(timezone.utc)
    notes = []
    for t in tasks:
        if t.get("stage") != "executing":
            continue
        last = _parse(t.get("lastActivityAt", ""))
        if last is None:
            notes.append({"task": t.get("title", ""), "kind": "unknown",
                          "text": "读不到最后活动，状态未知"})
            continue
        age_min = (now - last).total_seconds() / 60
        if age_min < 0:
            notes.append({"task": t.get("title", ""), "kind": "unknown",
                          "text": "最后活动时间异常，状态未知"})
            continue
        if age_min > STUCK_MIN:
            notes.append({"task": t.get("title", ""), "kind": "stuck",
                          "text": f"{int(age_min)} 分钟无进展，催活，无果换人"})
    return notes


def _now():
    return datetime.now(timezone.utc).isoformat()


def _parse(s):
    try:
        value = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return value if value.tzinfo is not None else None
    except Exception:
        return None



def read_truth_reconcile(root):
    """org bindings 与席位绑定真相源对账投影（scripts/org_bindings_reconcile.py
    生成）；缺失/损坏/过期明标，不拿 org boundSeatCount=0 冒充无绑定，
    也不拿真相源 verified 冒充 org route 已登记，两口径分开计数。"""
    try:
        doc = json.loads((Path(root) / "org-bindings-reconcile.json")
                         .read_text(encoding="utf-8"))
        if doc.get("schema") != "org-bindings-reconcile/v1":
            raise ValueError("schema")
        summary = doc["summary"]
        at = _parse(doc.get("generatedAt", ""))
        stale = at is None or (datetime.now(timezone.utc) - at).total_seconds() > 26 * 3600
        return {"truthVerifiedSeatCount": summary["truthVerifiedSeatCount"],
                "truthUnverifiedSeatCount": summary["truthUnverifiedSeatCount"],
                "onboardedSeatCount": summary["onboardedSeatCount"],
                "memoryPlaceholderSeatCount": summary["memoryPlaceholderSeatCount"],
                "orgDiscrepancyCount": summary["discrepancyCount"],
                "truthReconcileAt": doc.get("generatedAt"),
                "truthStale": stale}
    except (OSError, ValueError, TypeError, KeyError):
        return {"truthVerifiedSeatCount": None, "truthUnverifiedSeatCount": None,
                "onboardedSeatCount": None, "memoryPlaceholderSeatCount": None,
                "orgDiscrepancyCount": None, "truthReconcileAt": None,
                "truthStale": True}


def read_resources(root, registry):
    """Only aggregate evidence enters the existing organization snapshot."""
    try:
        configuration = resource_config.snapshot(root, model_resources)
        report = resource_config.status(root, model_resources, configuration=configuration)
        summary = {"state": "configured" if report["sourceCount"] else "unconfigured",
                   "sourceCount": report["sourceCount"], "poolCount": report["poolCount"],
                   "coolingPoolCount": report["coolingPoolCount"], "catalogFresh": report["catalogFresh"],
                   "boundSeatCount": sum(bool(s["routes"]) for s in report["seats"]),
                   "agentLimit": report["agentPool"]["maxConcurrent"],
                   "agentRouteCount": len(report["agentPool"]["routes"]),
                   "promptVerified": False, "billingVerified": False,
                   **read_truth_reconcile(root)}
        return configuration[1], summary
    except (OSError, ValueError, TypeError, KeyError):
        # Resource configuration must not fabricate availability or erase the roster.
        return registry, {"state": "unknown", "promptVerified": False, "billingVerified": False}


def read_ledger(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], "missing"
    except (OSError, ValueError):
        return [], "invalid"
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list) or any(not isinstance(t, dict) or not isinstance(t.get("id"), str)
            or not t["id"] or t.get("stage") not in STAGES or not isinstance(t.get("rejections", []), list)
            or any(not isinstance(r, dict) for r in t.get("rejections", [])) for t in tasks):
        return [], "invalid"
    if len({t["id"] for t in tasks}) != len(tasks):
        return [], "invalid"
    return tasks, "loaded"


INGEST_LIST_CAP = 500  # 空间 sanshengDataSchema 对 tasks/rejections/
# patrol 的数组上限（zod .max(500)）：2026-12-20 实测 tasks 涨到 1080
# 后 ingest 每轮整类拒收、console_live.sansheng 停更约 10 小时而宿主
# 文件新鲜。生产者投影必须先封顶，stages 计数仍按全量，截断明标
# note/tasksTotal，不静默丢数冒充全量。


def _cap_text(value, cap):
    text = value if isinstance(value, str) else ""
    return text if len(text) <= cap else text[:cap - 1] + "…"


def project_lists(tasks):
    """按 ingest 上限投影 tasks/rejections/patrol（只投影不改账本）。

    tasks 未完成全量优先、已完成按最后活动倒序补足；单任务 title/
    rejections 与 rejections/patrol 文本按 schema 长度上限截断，
    防单个字段超限整类拒收。返回 (tasks, rejections, patrol, note)。
    """
    ordered = sorted(tasks, key=lambda t: str(t.get("lastActivityAt") or ""),
                     reverse=True)
    ordered.sort(key=lambda t: t.get("stage") == "done")
    projected = []
    for t in ordered[:INGEST_LIST_CAP]:
        row = dict(t)
        row["title"] = _cap_text(t.get("title", ""), 1000)
        row["rejections"] = [
            {**r, "reason": _cap_text(r.get("reason", ""), 2000)}
            for r in t.get("rejections", [])[-50:]]
        projected.append(row)
    rejections = sorted(
        ({"task": _cap_text(t.get("title", ""), 1000), **r,
          "reason": _cap_text(r.get("reason", ""), 2000)}
         for t in tasks for r in t.get("rejections", [])),
        key=lambda r: str(r.get("at") or ""), reverse=True)
    patrol = [{"task": _cap_text(n.get("task", ""), 1000),
               "kind": n.get("kind", ""),
               "text": _cap_text(n.get("text", ""), 2000)}
              for n in butler_patrol(tasks)]
    parts = []
    if len(projected) < len(tasks):
        parts.append(f"tasks 投影 {len(projected)}/{len(tasks)}"
                     "（未完成优先+已完成按最后活动倒序，"
                     "stages 计数为全量）")
    if len(rejections) > INGEST_LIST_CAP:
        parts.append(f"rejections 投影 {INGEST_LIST_CAP}/{len(rejections)}"
                     "（按时间倒序）")
    if len(patrol) > INGEST_LIST_CAP:
        parts.append(f"patrol 投影 {INGEST_LIST_CAP}/{len(patrol)}")
    note = ("；".join(parts) + "；空间 ingest 上限 500，超限整类拒收"
            if parts else "")
    return (projected, rejections[:INGEST_LIST_CAP],
            patrol[:INGEST_LIST_CAP], note)


def snapshot(data_dir=None):
    root = Path(data_dir) if data_dir is not None else DATA
    registry = organization.load_or_initialize(root)
    registry, resources = read_resources(root, registry)
    roles, departments = roster_rows(registry)
    tasks, ledger_status = read_ledger(root / "sansheng-ledger.json")
    counts = {s: sum(1 for t in tasks if t.get("stage") == s) if ledger_status == "loaded" else None for s in STAGES}
    projected, rejections, patrol, note = project_lists(tasks)
    return {
        "schema": "console-sansheng/v1",
        "generatedAt": _now(),
        "ledgerStatus": ledger_status,
        "note": note,
        "goalRuntime": read_projection(),
        "resources": resources,
        "roles": roles,
        "departments": departments,
        "organization": organization.public_roster(registry),
        "stages": [{"key": s, "label": STAGE_LABEL[s], "count": counts[s]} for s in STAGES],
        "tasks": projected,
        "tasksTotal": len(tasks),
        "tasksTruncated": len(projected) < len(tasks),
        "rejections": rejections,
        "patrol": patrol,
        "stuckMin": STUCK_MIN,
        "staleAfterSec": STALE_AFTER_SEC,
    }


def main():
    snap = snapshot()
    DATA.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DATA, prefix=".sansheng-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(snap, stream, ensure_ascii=False, indent=1)
        os.replace(tmp, OUT)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print(f"sansheng: ledger={snap['ledgerStatus']} tasks={len(snap['tasks'])} "
          f"patrol={len(snap['patrol'])} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
