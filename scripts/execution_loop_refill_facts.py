"""execution_loop_refill_facts.py — execution_loop.py 第九刀抽出的 refill 事实/判定簇（外审修复16）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_refill_facts.py 先锁定现行为）：
_refill_item_facts/_refill_facts 事实提取、_refill_decide 纯判定、
_refill_skip_detail/_refill_skip_reason 跳过文案、
_dispatchable_from_refill 真可派口径，及常量 _QUOTA_BLOCK_CODES
（re-export 同一 set 对象，全仓无变异点）。依赖
execution_loop_helpers、execution_loop_claim_decide、
execution_loop_quota、execution_loop_transition、
execution_loop_prepare_facts 与 stdlib，均为已切模块；不读原文件
可变全局（批次门簇的 _BATCH_GATE_SELFTEST_BYPASS/find_item 依赖
不在本簇，批次门仍留原文件）。_rust_refill_check 已随第十一刀
抽至 execution_loop_rust_core，经该模块全局直引同一
_refill_skip_detail 对象。execution_loop import re-export 全部 7 名，
原入口与外部 import 路径不变。本模块不反向 import execution_loop，
无循环导入；import 时无副作用。
已知边界：monkeypatch/重绑 execution_loop 上的上述名字不会影响本模块
内部互调（函数 __globals__ 指向本模块，如 _refill_facts 调
_refill_item_facts；全仓 grep 零此类打桩/赋值点，同前八刀口径）；
_rust_refill_check 现经 execution_loop_rust_core 模块全局直引
同一 _refill_skip_detail 对象，打桩须打
execution_loop_rust_core._refill_skip_detail；打桩 execution_loop
同名对 Rust 路径与本模块内部均无效。日后打桩须打对应模块路径
并断言补丁生效。
"""
from execution_loop_claim_decide import _epoch_us, _string_pairs
from execution_loop_helpers import _tz, locks_conflict, normalize_lock
from execution_loop_prepare_facts import (
    DEFAULT_SEAT_BINDINGS, _claim_facts, _shared_precheck_facts,
)
from execution_loop_quota import _family_quota_decide, _precheck_item_facts
from execution_loop_transition import _transition_paused

def _refill_item_facts(item):
    priority = item.get("优先级", 100)
    if not isinstance(priority, (int, float)) or isinstance(priority, bool):
        priority = 100
    else:
        # NaN/Infinity 排序两侧口径不一且非合法 JSON 数; 超大整数
        # f64 舍入会改排序。提取端统一有限 float (同 claim 微秒口径:
        # 两侧同吃净化事实), 非有限按缺省 100。
        import math
        try:
            priority = float(priority)
        except OverflowError:
            priority = math.copysign(1.7976931348623157e308, priority)
        if not math.isfinite(priority):
            priority = 100.0
    depends = item.get("依赖", [])
    locks = item.get("写锁", [])
    facts = {
        "id": str(item.get("id") or ""),
        "status": str(item.get("状态") or ""),
        "priority": priority,
        "createdAt": str(item.get("创建时间") or ""),
        "pendingApproval": bool(item.get("待批准")),
        "fields": [list(pair) for pair in _string_pairs(item)],
        "claim": _claim_facts(item, None),
        "depends": [str(d) for d in depends] if isinstance(depends, list)
        else [],
        "locksNormalized": [normalize_lock(lk) for lk in locks]
        if isinstance(locks, list) else [],
        "dispatchable": bool(item.get("可派")),
        "_item": item,
    }
    facts.update(_precheck_item_facts(item))
    facts["reviewer"] = str(item.get("审查席") or "")
    return facts


def _refill_facts(doc, running_count, target, now, review_capacity=3,
                  daily_spawn_limit=50, kill_on=False, quota_live=None,
                  seat_bindings=None, shared=None):
    if shared is None:
        shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)
    quota_facts, quota_meta, bindings_facts, bindings_meta = shared
    day = now.astimezone(_tz()).date().isoformat()
    meta = doc.get("meta") if isinstance(doc, dict) else None
    daily = meta.get("daily_spawn") if isinstance(meta, dict) else None
    try:
        spawned = int(daily.get(day, 0)) if isinstance(daily, dict) else 0
    except (TypeError, ValueError):
        raise ValueError(
            "账本 meta.daily_spawn 当日已派数畸形，fail-closed 不推荐补派；"
            "人工核对账本后重试")
    return {
        "now": int(now.timestamp()),
        "nowUs": str(_epoch_us(now)),
        "target": int(target),
        "runningCount": int(running_count),
        "killOn": bool(kill_on),
        "dailySpawnLimit": int(daily_spawn_limit)
        if daily_spawn_limit is not None else None,
        "spawnedToday": spawned,
        "reviewCapacity": int(review_capacity)
        if review_capacity is not None else None,
        "quota": quota_facts,
        "bindings": bindings_facts,
        "items": [_refill_item_facts(it) for it in doc["commitments"]],
        "quotaMeta": {"source": quota_meta["source"],
                      "errorType": quota_meta["error_type"] or ""},
        "bindingsMeta": ({"source": bindings_meta["source"],
                          "errorType": bindings_meta["error_type"] or ""}
                         if bindings_meta else None),
        "_quota_meta": quota_meta,
        "_bindings_meta": bindings_meta,
        "_spawned_today": spawned,
    }


def _refill_decide(facts):
    """Python refill 原判定（与 Rust prepare::refill_check 同口径
    同顺序，仅供回滚与矩阵对照）：返回 dict(gap/want/daily_left/recommend/skipped)，
    skipped 每项 {id, code, precheck_coded, detail}，detail 供
    原因文案（领取人/未满足依赖/写锁冲突/审查负载）。"""
    items = facts["items"]
    gap = max(0, facts["target"] - facts["runningCount"])
    limit = facts["dailySpawnLimit"]
    daily_left = limit - facts["spawnedToday"] if limit is not None else None
    if facts["killOn"] or (daily_left is not None and daily_left <= 0):
        want = 0
    elif daily_left is not None:
        want = min(gap, daily_left)
    else:
        want = gap
    status_by_id = {}
    for it in items:
        status_by_id[it["id"]] = it["status"]
    held_locks = []  # [(规范化锁, 占用承诺id, 状态)]
    for it in items:
        if it["status"] in ("在跑", "待审"):
            for nl in it["locksNormalized"]:
                if nl:
                    held_locks.append((nl, it["id"], it["status"]))
    review_load = {}
    for it in items:
        if it["status"] == "待审" and it["reviewer"]:
            review_load[it["reviewer"]] = \
                review_load.get(it["reviewer"], 0) + 1
    pool = [i for i in items if i["status"] in ("待派", "封驳返工")]
    pool.sort(key=lambda i: (i["priority"], i["createdAt"], i["id"]))
    recommend, skipped = [], []
    for it in pool:
        cid = it["id"]

        def skip(code, coded=None, detail=None):
            skipped.append({"id": cid, "code": code,
                            "precheck_coded": coded or [],
                            "detail": detail or {}})

        if it["pendingApproval"]:
            skip("pending_approval")
            continue
        if _transition_paused([tuple(p) for p in it["fields"]]):
            skip("paused")
            continue
        claim = it["claim"]
        _exp_us = claim.get("expiresAtUs")
        _exp_us = int(_exp_us) if _exp_us is not None else (
            claim["expiresAt"] * 1_000_000
            if claim["expiresAt"] is not None else None)
        _now_us = int(facts["nowUs"]) if facts.get("nowUs") is not None \
            else facts["now"] * 1_000_000
        if claim["tokenHash"] and _exp_us is not None and _exp_us > _now_us:
            skip("claim_active", detail={
                "holder": claim["_holder"],
                "expires_at": claim["_expiresAtRaw"]})
            continue
        _ok, coded, _detail = _family_quota_decide(
            it, facts["quota"], facts["_quota_meta"],
            facts["bindings"], facts["_bindings_meta"])
        if coded:
            skip("family_quota_blocked", coded=coded)
            continue
        unmet = [d for d in it["depends"]
                 if status_by_id.get(d) != "完成"]
        if unmet:
            skip("dependency_unmet", detail={"unmet": unmet})
            continue
        clash = []
        for lk in it["locksNormalized"]:
            for held, owner, ostatus in held_locks:
                if locks_conflict(lk, held):
                    clash.append((lk, held, owner, ostatus))
        if clash:
            skip("lock_conflict", detail={"clash": clash})
            continue
        reviewer = it["reviewer"]
        capacity = facts["reviewCapacity"]
        if reviewer and capacity is not None \
                and review_load.get(reviewer, 0) >= capacity:
            skip("review_capacity_full", detail={
                "reviewer": reviewer, "capacity": capacity,
                "load": review_load.get(reviewer, 0)})
            continue
        if len(recommend) >= want:
            skip("refill_quota_full")
            continue
        recommend.append(cid)
        for nl in it["locksNormalized"]:
            if nl:
                held_locks.append((nl, cid, "已推荐"))
        if reviewer:
            review_load[reviewer] = review_load.get(reviewer, 0) + 1
    return {"gap": gap, "want": want, "daily_left": daily_left,
            "recommend": recommend, "skipped": skipped,
            "pool_ids": [i["id"] for i in pool]}


def _refill_skip_detail(code, detail, clash):
    """Rust detail 按跳过码只留相关键（与 Python 原判定 detail 同形）。"""
    if code == "dependency_unmet":
        return {"unmet": [str(d) for d in detail.get("unmet") or []
                          if isinstance(d, str)]}
    if code == "lock_conflict":
        return {"clash": [[str(v) for v in row] for row in clash
                          if isinstance(row, list) and len(row) == 4]
                if isinstance(clash, list) else []}
    if code == "review_capacity_full":
        return {
            "reviewer": detail.get("reviewer")
            if isinstance(detail.get("reviewer"), str) else "",
            "capacity": int(detail["capacity"])
            if isinstance(detail.get("capacity"), (int, float)) else None,
            "load": int(detail["load"])
            if isinstance(detail.get("load"), (int, float)) else 0,
        }
    return {}


def _refill_skip_reason(entry, kill_on=False, daily_left=None,
                        dispatchable=True):
    """refill 跳过挡因文案唯一口径：refill-plan 与 reserve_assessment
    （探针 queue.skipped/actions）共用，不各写一套。entry 形状
    {code, precheck_coded, detail}，_reason 显式覆盖优先。
    refill_quota_full 且非 dispatchable（want 被 kill/单日上限封顶
    为 0、不是真可派）点名真因，不写「名额已满留待下一批」误导
    只看 skipped 的读者；dispatchable 的名额已满类仍写名额已满。"""
    if entry.get("_reason"):
        return entry["_reason"]
    code, detail = entry["code"], entry.get("detail") or {}
    if code == "refill_quota_full" and not dispatchable:
        if kill_on:
            return "kill switch 生效，只告警不派"
        if daily_left is not None and daily_left <= 0:
            return "单日 spawn 上限已满，只告警不派"
    if code == "pending_approval":
        return "待批准（审批默认开，不先斩后奏）"
    if code == "paused":
        return "暂停项目不领取（规范化全字段匹配）"
    if code == "claim_active":
        return (f"已被 {detail.get('holder')} 独占领取"
                f"（租约至 {detail.get('expires_at')}），重复触发不双派")
    if code == "family_quota_blocked":
        return ("家族/额度预检阻塞："
                + "；".join(msg for _c, msg in entry["precheck_coded"]))
    if code == "dependency_unmet":
        return f"依赖未满足：{'、'.join(detail['unmet'])} 未完成/不存在"
    if code == "lock_conflict":
        return "写锁冲突不并行（规范化后判）：" + "；".join(
            f"{lk} 与 {held} 冲突，已被 {owner}（{ostatus}）占用"
            for lk, held, owner, ostatus in detail["clash"])
    if code == "review_capacity_full":
        return (f"审查席 {detail['reviewer']} 待审已达容量上限 "
                f"{detail['capacity']}（现 {detail['load']}）")
    if code == "batch_not_registered":
        return "未入进行中监督批次不可派（先 batch-register 登记监督席）"
    if code == "fail_closed":
        return "预检判定不可用 fail-closed，不标可派"
    return "本轮补满名额已满，留待下一批"


def _dispatchable_from_refill(plan, kill_on, daily_left):
    """refill 计划 → 真可派 id（reserve 语义唯一口径）：recommend +
    仅因补满名额已满（refill_quota_full）跳过者；kill 生效或单日
    上限已满时名额已满不是真可派、不计。额度/依赖/锁/审查容量/
    claim/暂停/待批准/fail-closed 挡一律不算。"""
    quota_full_ok = not kill_on and not (
        daily_left is not None and daily_left <= 0)
    return list(plan["recommend"]) + [
        e["id"] for e in plan["skipped"]
        if e.get("code") == "refill_quota_full" and quota_full_ok]


_QUOTA_BLOCK_CODES = {
    "remain_exhausted", "remain_unknown", "provider_missing",
    "provider_not_ok", "quota_missing", "quota_unreadable",
    "quota_bad_structure", "quota_stale", "quota_fetched_missing",
    "quota_fetched_future", "quota_fetched_stale",
}
