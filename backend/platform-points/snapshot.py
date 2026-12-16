#!/usr/bin/env python3
"""平台积分状态快照（我们自己的代码，不含上游代码）。

控制台只读 points-live.json：一家一行——平台名、今天签没签、
今天领了多少、余额、连续天数、要不要绽重新登录。
上游未接通前如实标「未接通」，不编造已领积分。
接通后由上游记账结果填充同一口径，界面不用改。
"""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

# 13 家全装清单（顺序按绽已有账号优先，其余逐个接）
SERVICES = [
    ("qoder", "Qoder", "已有账号，优先接通"),
    ("minimax", "MiniMax Code", "已有订阅，优先接通"),
    ("doubao", "豆包", "已有账号，优先接通"),
    ("workbuddy", "腾讯 WorkBuddy", "到时请绽本人登录一次"),
    ("lingxi", "WPS 灵犀", "逐个接通"),
    ("dumate", "百度 DuMate", "逐个接通"),
    ("astudio", "AStudio", "逐个接通"),
    ("trae", "Trae", "逐个接通"),
    ("codearts", "华为 CodeArts", "逐个接通"),
    ("xiaohuanxiong", "商汤小浣熊", "逐个接通"),
    ("teleagent", "天翼 AI", "逐个接通"),
    ("officeace", "OfficeAce", "逐个接通"),
    ("epic", "Epic 免费游戏", "逐个接通"),
]


def build(state: dict | None = None) -> dict:
    state = state or {}
    rows = []
    for sid, name, note in SERVICES:
        s = state.get(sid, {})
        rows.append({
            "id": sid,
            "name": name,
            "note": note,
            "connected": bool(s.get("connected", False)),
            "checkedInToday": s.get("checkedInToday"),
            "todayPoints": s.get("todayPoints"),
            "balance": s.get("balance"),
            "streakDays": s.get("streakDays"),
            "needsRelogin": bool(s.get("needsRelogin", False)),
            "statusText": s.get("statusText", "未接通，不用你管"),
        })
    bj = timezone(timedelta(hours=8))
    return {
        "generatedAt": datetime.now(bj).isoformat(timespec="seconds"),
        "mode": "只领积分看余额，不调模型",
        "services": rows,
        "summary": {
            "total": len(rows),
            "connected": sum(1 for r in rows if r["connected"]),
            "needsRelogin": sum(1 for r in rows if r["needsRelogin"]),
        },
    }


if __name__ == "__main__":
    out = Path(__file__).with_name("points-live.json")
    out.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(out)
