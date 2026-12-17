#!/usr/bin/env python3
"""BOT 席位额度接线：通用读取 -> 逐席判定 -> 自动替换。

quota.py 统一读各厂家额度（注册了跟随读取，没注册明标待注册）。
本模块把 quota.json 对照常驻 BOT 席位绑定：哪席额度不够
（周剩低于一成/无额度），自动替换到下一个本轮已核实有额度的
备用通道，产出 bot-quota-live.json 供控制台与提醒读取。
查不到数字不乱换；候选必须本轮核实可用，不许先绑后查。
"""
import datetime
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
QUOTA = HERE / "quota.json"
OUT = HERE.parent / "data" / "bot-quota-live.json"
LOW_WEEK_PCT = 10

# 席位 -> 候选通道顺序（provider 名与 quota.py 一致；无额度通道不入列）
SEATS = [
    ("太子", ["opencode-go", "glm", "minimax"]),
    ("星辰", ["opencode-go", "glm", "qoder-cn"]),
    ("大地", ["qoder-cn", "glm", "opencode-go"]),
    ("Opus", ["glm", "minimax"]),
    ("尚书", ["glm", "minimax"]),
    ("吏部", ["opencode-go", "glm"]),
    ("户部", ["glm", "minimax"]),
    ("礼部", ["glm", "opencode-go"]),
    ("反重力", ["glm", "minimax"]),
    ("深求", ["qoder-cn", "opencode-go", "glm"]),
    ("Kimi", ["kimi", "glm"]),
    ("审美把关", ["minimax", "opencode-go", "glm"]),
    ("Sonnet", ["glm", "minimax"]),
]


def week_remain(provider):
    """周剩百分比；读不到返回 None（不编数）。"""
    for lane in provider.get("lanes") or []:
        if "remain_week_pct" in lane:
            return lane["remain_week_pct"]
        if lane.get("unit") == 6 and "percentage" in lane:
            return 100 - lane["percentage"]
    return None


def usable(provider):
    if not provider or not provider.get("ok"):
        return False
    remain = week_remain(provider)
    return remain is None or remain >= LOW_WEEK_PCT


def evaluate(quota):
    providers = {p["provider"]: p for p in quota.get("providers", [])}
    seats, alerts = [], []
    for seat, candidates in SEATS:
        current = candidates[0]
        p = providers.get(current)
        remain = week_remain(p) if p else None
        status = "ok"
        bound = current
        if p is None or not p.get("ok"):
            status = "pending_registration"
        elif remain is not None and remain < LOW_WEEK_PCT:
            nxt = next((c for c in candidates[1:] if usable(providers.get(c))), None)
            if nxt:
                bound, status = nxt, "auto_replaced"
                alerts.append({"seat": seat, "from": current, "to": nxt,
                               "reason": f"周额度剩{remain}%低于一成，自动替换到下一个有额度通道"})
            else:
                status = "low_no_fallback"
                alerts.append({"seat": seat, "from": current, "to": None,
                               "reason": f"周额度剩{remain}%且无可用备用通道，需用户定夺"})
        seats.append({"seat": seat, "boundProvider": bound, "candidates": candidates,
                      "weekRemainPct": remain, "status": status})
    return {"schema": "bot-quota/v1",
            "checkedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "quotaFetchedAt": quota.get("fetched_at"),
            "seats": seats, "alerts": alerts}


def main():
    quota = json.loads(QUOTA.read_text(encoding="utf-8"))
    result = evaluate(quota)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    for a in result["alerts"]:
        print(f"ALERT {a['seat']}: {a['reason']}")
    print(f"wrote {OUT} seats={len(result['seats'])} alerts={len(result['alerts'])}")
    return result


if __name__ == "__main__":
    main()
