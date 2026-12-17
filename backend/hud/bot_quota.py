#!/usr/bin/env python3
"""BOT 席位额度接线：通用读取 -> 逐席判定 -> 自动替换。

quota.py 统一读各厂家额度（注册了跟随读取，没注册明标 pending_registration，
已注册但本轮读取失败明标 read_failed）。本模块把 quota.json 对照常驻 BOT 席位
绑定：主通道周剩低于一成、未注册、读取失败或不在本轮读取清单，自动替换到下一个
本轮已核实有额度的备用通道并告警；产出 bot-quota-live.json。
2026-12-17 v2 通道类型区分: channels 节逐通道输出 channelType (API密钥壳/账号
订阅)、status (真测可用/没登录/密钥失效/无额度/待注册/未核验) 与 action 操作入口
(去哪登录/填key/换钥匙)。台账单一事实源在 bots_map.CHANNEL_LEDGER，本轮真读 ok
的通道由 quota_auto 刷状态与周剩，真读不通保留最近真测口径并明标 basis。
消费方（真实接线，2026-12-17 工部）：collector 把本文件嵌进 sessions-live.json
quota 节，控制台经 SSE sessions 通道读取；refresh.py 接线清单校验其新鲜度；
core-rust 快照经 *-live.json 通配捎带。
两条不乱换铁律：候选必须本轮 ok 且周数读得到且有剩（读不到数字≠有额度，不得
作候选）；主通道查不到数字只标不替换。quota 数据本轮无法核实新鲜（fetched_at
过老/缺失）→ 整体标 stale，不出替换结论与告警，不拿陈旧数据出新结论。
"""
import datetime
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # bot_quota 单独被调用时保证同目录导入可用
    sys.path.insert(0, str(HERE))
import bots_map  # noqa: E402  通道类型台账 (CHANNEL_LEDGER) 单一事实源

QUOTA = pathlib.Path(os.environ.get("QUOTA_SRC", HERE / "quota.json"))
DATA = pathlib.Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
OUT = DATA / "bot-quota-live.json"
LOW_WEEK_PCT = 10  # 周剩低于一成即触发替换
# quota.py 步失败时 quota.json 可能仍是几分钟前的旧件：按 fetched_at 年龄自证
# 本轮新鲜度。watchdog 每 300s 触发全刷（refresh.py FILE_LINES quota），3 倍
# 周期仍不更新即不可信为"本轮核实"。可用 BOT_QUOTA_MAX_AGE_SEC 覆核调。
MAX_QUOTA_AGE_SEC = float(os.environ.get("BOT_QUOTA_MAX_AGE_SEC", 900))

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


def _num(v):
    """只认真数字；None/字符串/bool 一律不采信（B4：类型防御，不拿脏值判生死）。"""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def lane_remain(lane):
    """单条额度 lane 归一成周剩百分比；不认识/读不到返回 None（不编数）。
    覆盖 quota.py 全部产出形状（对照 backend/hud/quota.py 逐一核实）：
    - minimax: remain_week_pct（按模型分 lane，quota.py:95-102）
    - glm: unit==6 周维度 100-percentage（quota.py:118-127；实测
      backend/hud/quota.json 2026-12-17：unit=6 lane percentage=44，现盘
      bot-quota-live 记 glm 周剩 56，两侧一致，非魔数臆断）
    - opencode-go: window=="weekly" 的 used_pct 取反（quota.py:141-150）
    - kimi: window=="limit_7d" 的 used_ratio 取反（quota.py:309-320；
      接口给 0..1 小数比例，<=1 视作比例、>1 视作百分数，两种口径都能核）
    - qoder/qoder-cn: window=="credits" 用 remaining/total 折算（quota.py:176-192）
    """
    if not isinstance(lane, dict):
        return None
    w = lane.get("window")
    if w == "weekly":
        used = _num(lane.get("used_pct"))
        return None if used is None else 100 - used
    if w == "limit_7d":
        r = _num(lane.get("used_ratio"))
        if r is None:
            return None
        return 100 - (r * 100 if abs(r) <= 1 else r)
    if w == "credits":
        total = _num(lane.get("total"))
        rem = _num(lane.get("remaining"))
        used = _num(lane.get("used"))
        if rem is None and total is not None and used is not None:
            rem = total - used
        if not total or total <= 0 or rem is None:
            return None
        return rem / total * 100
    if "remain_week_pct" in lane:
        return _num(lane.get("remain_week_pct"))
    if lane.get("unit") == 6 and "percentage" in lane:
        p = _num(lane.get("percentage"))
        return None if p is None else 100 - p
    return None


def week_remain(provider):
    """通道级周剩 = 各 lane 最差值（取最小，B5：多模型 lane 首条不定生死）；
    全部读不到返回 None（不编数）。"""
    vals = [r for r in (lane_remain(l) for l in (provider or {}).get("lanes") or [])
            if r is not None]
    return round(min(vals), 1) if vals else None


def usable(provider):
    """替换候选门槛：本轮 ok 且周数读得到且有剩。读不到数字不等于有额度，
    未核实的通道不得被当成备用（门下放行条件1）。"""
    if not provider or not provider.get("ok"):
        return False
    remain = week_remain(provider)
    return remain is not None and remain >= LOW_WEEK_PCT


def quota_age_seconds(quota, now=None):
    """quota.json fetched_at 距今秒数；缺失/不可解析返回 None。
    无时区的历史时间戳按本机时区解释，有时区的直接比。"""
    s = quota.get("fetched_at") if isinstance(quota, dict) else None
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return (now or datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds()


def build_channels(quota, providers, stale_reason=None):
    """通道类型台账行：静态口径 (bots_map.CHANNEL_LEDGER: channelType/操作入口/
    最近真测状态) + 本轮 quota.json 真读刷新。规则：
    - 本轮真读 ok 且新鲜 → status=usable、周剩取真读数、basis 改 quota_auto；
    - 真读 ok 但周数解析不到 → 通道可用明标 week_unknown，不编百分比；
    - 真读不通/没接线 → 保留台账真测口径与 basis，quotaRead 明标失败形态；
      额度接口没接上 ≠ 通道不可用 (opencode 教训)，台账不因此降级；
    - quota 整体陈旧 → 只用台账口径，上轮数字放 lastAutoRead 标 asOf，
      不冒充本轮核实 (与席位判定的 stale 铁律同口径)。"""
    fetched = quota.get("fetched_at")
    rows = []
    for c in bots_map.CHANNEL_LEDGER:
        p = providers.get(c["provider"])
        read = ("not_tracked" if p is None else
                ("ok" if p.get("ok") else (p.get("status") or "read_failed")))
        row = {
            "provider": c["provider"],
            "label": c["label"],
            "channelType": c["channelType"],
            "channelTypeLabel": bots_map.CHANNEL_TYPE_LABELS.get(
                c["channelType"], c["channelType"]),
            "status": c["status"],
            "statusLabel": bots_map.CHANNEL_STATUS_LABELS.get(c["status"], c["status"]),
            "statusBasis": f"real_test:{c['verifiedAt']}",
            "verifiedAt": c["verifiedAt"],
            "weekRemainPct": None,
            "quotaRead": read,
            "connector": c.get("connector"),
            "action": dict(c["action"]),
            "flags": [],
            "note": c.get("note", ""),
        }
        if p is not None and not p.get("ok"):
            row["quotaReadDetail"] = str(p.get("detail") or p.get("needs") or "")[:200]
        if p is not None and p.get("ok"):
            remain = week_remain(p)
            if remain is not None:
                row["lastAutoRead"] = {"weekRemainPct": remain, "asOf": fetched}
            if stale_reason:
                row["flags"].append("auto_read_stale")
                row["note"] = ((row["note"] + "；") if row["note"] else "") + \
                    "quota 本轮无法核实新鲜，上次真读数字只作参考，状态沿用台账真测口径"
            else:
                row["status"] = "usable"
                row["statusLabel"] = bots_map.CHANNEL_STATUS_LABELS["usable"]
                row["statusBasis"] = f"quota_auto:{fetched}"
                row["verifiedAt"] = (fetched or "")[:10] or row["verifiedAt"]
                if remain is None:
                    row["flags"].append("week_unknown")
                else:
                    row["weekRemainPct"] = remain
                    if remain < LOW_WEEK_PCT:
                        row["flags"].append("low_quota")
                        row["note"] = ((row["note"] + "；") if row["note"] else "") + \
                            f"周剩{remain}%低于一成"
        rows.append(row)
    return rows


def evaluate(quota, stale_reason=None):
    providers = {p["provider"]: p for p in quota.get("providers", [])
                 if isinstance(p, dict) and p.get("provider")}
    seats, alerts = [], []
    for seat, candidates in SEATS:
        current = candidates[0]
        p = providers.get(current)
        remain = week_remain(p) if p else None
        bound = current
        if stale_reason:
            # 数据新鲜度无法核实：只如实标 stale，不出替换结论与告警
            seats.append({"seat": seat, "boundProvider": bound, "candidates": list(candidates),
                          "weekRemainPct": remain, "status": "stale", "note": stale_reason})
            continue
        status, cause = "ok", None
        if p is None:
            status, cause = "provider_missing", f"主通道{current}不在本轮额度读取清单"
        elif not p.get("ok"):
            # quota.py 分态透传（门下B2）：未注册≠读取失败，控制台文案不混用
            status = p.get("status") if p.get("status") in ("pending_registration",
                                                            "read_failed") else "read_failed"
            cause = (f"主通道{current}未注册读不到额度" if status == "pending_registration"
                     else f"主通道{current}已注册但本轮读取失败")
        elif remain is not None and remain < LOW_WEEK_PCT:
            status, cause = "low_quota", f"周额度剩{remain}%低于一成"
        if status != "ok":
            # 刑部B1/绽裁决：无额度/未注册与低额度同走替换分支，不再只标不换
            nxt = next((c for c in candidates[1:] if usable(providers.get(c))), None)
            if nxt:
                nxt_remain = week_remain(providers.get(nxt))
                bound = nxt
                status = "auto_replaced"
                alerts.append({"seat": seat, "from": current, "to": nxt, "cause": cause,
                               "reason": f"{cause}，自动替换到下一个已核实有额度通道{nxt}（周剩{nxt_remain}%）"})
            elif status == "low_quota":
                status = "low_no_fallback"
                alerts.append({"seat": seat, "from": current, "to": None, "cause": cause,
                               "reason": f"{cause}且无已核实备用通道，需用户定夺"})
            else:
                alerts.append({"seat": seat, "from": current, "to": None, "cause": cause,
                               "reason": f"{cause}且无已核实备用通道，需用户定夺"})
        seat_row = {"seat": seat, "boundProvider": bound, "candidates": list(candidates),
                    "weekRemainPct": remain, "status": status}
        if status == "auto_replaced":
            seat_row["boundWeekRemainPct"] = week_remain(providers.get(bound))
        seats.append(seat_row)
    return {"schema": "bot-quota/v2",
            "checkedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "quotaFetchedAt": quota.get("fetched_at"),
            "lowWeekPct": LOW_WEEK_PCT,
            "stale": bool(stale_reason), "staleReason": stale_reason,
            "seats": seats, "alerts": alerts,
            "channelTypeLabels": dict(bots_map.CHANNEL_TYPE_LABELS),
            "channelTypeNotes": dict(bots_map.CHANNEL_TYPE_NOTES),
            "channelStatusLabels": dict(bots_map.CHANNEL_STATUS_LABELS),
            "channels": build_channels(quota, providers, stale_reason)}


def main():
    try:
        quota = json.loads(QUOTA.read_text(encoding="utf-8"))
        if not isinstance(quota, dict):
            raise ValueError("quota.json 不是 JSON 对象")
    except Exception as e:
        # 上游读不到就 rc=1 明标失败，不写产物、不出结论
        print(f"ERROR {QUOTA} 不可读: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    age = quota_age_seconds(quota)
    if age is None:
        stale_reason = "quota.json 无可用 fetched_at，无法核实本轮新鲜度"
    elif age > MAX_QUOTA_AGE_SEC:
        stale_reason = f"额度数据已{int(age)}秒未更新，超过阈值{int(MAX_QUOTA_AGE_SEC)}秒，不拿陈旧数据出新结论"
    else:
        stale_reason = None
    result = evaluate(quota, stale_reason)
    result["quotaAgeSec"] = None if age is None else round(age, 1)
    result["maxQuotaAgeSec"] = MAX_QUOTA_AGE_SEC
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    try:  # 落盘自检（刑部B6）：写到哪、可解析、席位齐、通道台账齐，缺一即 rc=1
        back = json.loads(OUT.read_text(encoding="utf-8"))
        assert back.get("schema") == result["schema"]
        assert len(back.get("seats") or []) == len(result["seats"])
        assert len(back.get("channels") or []) == len(result["channels"])
        assert back.get("checkedAt") == result["checkedAt"]
    except Exception as e:
        print(f"ERROR {OUT} 落盘校验失败: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if stale_reason:
        print(f"STALE {stale_reason}")
    for a in result["alerts"]:
        print(f"ALERT {a['seat']}: {a['reason']}")
    print(f"wrote {OUT} seats={len(result['seats'])} alerts={len(result['alerts'])} "
          f"channels={len(result['channels'])} stale={bool(stale_reason)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
