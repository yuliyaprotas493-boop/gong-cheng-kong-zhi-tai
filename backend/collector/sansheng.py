#!/usr/bin/env python3
"""三省六部调度：任务流转状态机 + 尚书管家巡检 -> sansheng-live.json。

制度（2026-12-15 绽令，借 cft0808/edict MIT 机制不整搬）：
太子分拣（小事自动办/大事建任务）→ 中书规划 → 门下审查（封驳权，
驳回带理由退回中书）→ 尚书派发（调度管家：派活/催活/查落盘/额度）
→ 六部按专长执行 → 验收。绽定方向验收，Muse 中书不亲力亲为。

逐人职能名册 2026-12-15 绽批准落位：6 个占位席位（太子/门下/尚书/户部/吏部/刑部）
已换具体人，见 ROLES/DEPARTMENTS 的 who/backup。
账本：backend/data/sansheng-ledger.json（tasks 列表）；没有账本时
产出示例快照并明标 demo，不冒充真数据。
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
DATA = BACKEND / "data"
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
ROLES = [
    {"role": "绽", "duty": "定方向、验收", "who": "绽", "backup": "—"},
    {"role": "太子", "duty": "分拣：小事自动办，大事建任务写清验收", "who": "程序规则 + Muse 判断", "backup": "—"},
    {"role": "中书", "duty": "规划判断，不亲力亲为", "who": "Muse", "backup": "GPT-6.3（架构难题）"},
    {"role": "门下", "duty": "独立审方案，封驳带理由；作者不自审", "who": "Claude Opus 5.5", "backup": "GPT-6.3 / Sonnet（非作者时）"},
    {"role": "尚书", "duty": "调度管家：派活催活查落盘、卡住换人、额度分配、审批只提醒一次、更新记录入仓库", "who": "程序巡检 + GLM-5.3 处理异常", "backup": "DeepSeek Flash"},
]
DEPARTMENTS = [
    {"dept": "工部", "duty": "前端、界面、动画、排版落地", "who": "MiniMax M4", "backup": "Qwen4 Max / Sonnet"},
    {"dept": "兵部", "duty": "最难架构、核心研发，只许愿不定形", "who": "GPT-6.3 Astra", "backup": "Claude Opus 5.5"},
    {"dept": "户部", "duty": "费用账、额度读数、每日查余额、超限立刻报", "who": "账本程序 + GLM-5.3 核对", "backup": "DeepSeek Flash"},
    {"dept": "吏部", "duty": "名册、职能统计、奖惩榜、履历更新", "who": "SubQ Savant 1.4 Free 整理 + Muse 定稿", "backup": "DeepSeek Flash"},
    {"dept": "礼部", "duty": "文档、文本、审计报告", "who": "Gemini", "backup": "Kimi K3.1 Pro"},
    {"dept": "刑部", "duty": "审成品：密钥、权限、未真通明标、逐文件验", "who": "门下轮换（Opus 主、Sonnet 副）", "backup": "GPT-6.3"},
]
STUCK_MIN = 30  # 执行中超过 30 分钟无落盘活动，管家催活/建议换人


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
                          "text": "读不到最后活动，不冒充在跑"})
            continue
        age_min = (now - last).total_seconds() / 60
        if age_min > STUCK_MIN:
            notes.append({"task": t.get("title", ""), "kind": "stuck",
                          "text": f"{int(age_min)} 分钟无落盘，催活，无果换人"})
    return notes


def _now():
    return datetime.now(timezone.utc).isoformat()


def _parse(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def demo_tasks():
    return [
        {"id": "demo-1", "title": "示例：控制台三省六部看板", "stage": "executing",
         "dept": "工部", "who": "MiniMax M4", "lastActivityAt": _now(),
         "history": [], "rejections": []},
        {"id": "demo-2", "title": "示例：后端巡检优化", "stage": "review",
         "dept": "兵部", "who": "Claude Opus 5.5", "lastActivityAt": _now(),
         "history": [], "rejections": [{"reason": "示例封驳：没真测证据，退回补", "at": _now()}]},
        {"id": "demo-3", "title": "示例：费用账本核对", "stage": "planning",
         "dept": "户部", "who": "Muse", "lastActivityAt": _now(),
         "history": [], "rejections": []},
    ]


def snapshot():
    demo = True
    tasks = demo_tasks()
    if LEDGER.exists():
        try:
            data = json.loads(LEDGER.read_text(encoding="utf-8"))
            if isinstance(data.get("tasks"), list):
                tasks, demo = data["tasks"], False
        except Exception:
            pass  # 账本坏了回示例并明标，不编造
    counts = {s: sum(1 for t in tasks if t.get("stage") == s) for s in STAGES}
    return {
        "schema": "console-sansheng/v1",
        "generatedAt": _now(),
        "demo": demo,
        "roles": ROLES,
        "departments": DEPARTMENTS,
        "stages": [{"key": s, "label": STAGE_LABEL[s], "count": counts[s]} for s in STAGES],
        "tasks": tasks,
        "rejections": [
            {"task": t.get("title", ""), **r}
            for t in tasks for r in t.get("rejections", [])
        ],
        "patrol": butler_patrol(tasks),
        "stuckMin": STUCK_MIN,
    }


def main():
    snap = snapshot()
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, OUT)
    print(f"sansheng: demo={snap['demo']} tasks={len(snap['tasks'])} "
          f"patrol={len(snap['patrol'])} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
