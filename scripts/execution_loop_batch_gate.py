"""execution_loop_batch_gate.py — execution_loop.py 第二十刀
抽出的批次门簇（外审修复27 批次门专项）。

自 scripts/execution_loop.py 逐字搬移（函数体零改动，拆前特征化
测试 scripts/test_execution_loop_batch_gate.py 19例先锁定现
行为）：可变全局 _BATCH_GATE_SELFTEST_BYPASS（指南落地11 批次
事前硬拦的仅自测开关，生产默认 False）+ _batch_gate_reason
（批次事前硬拦判定，只判不写账）+ _apply_batch_gate_to_plan
（refill 计划批次过滤）+ reserve_assessment（队列储备真口径
评估，探针/交卷 queue 共用）+ refill_plan（队列补满计划，只产
计划不真 spawn），共 5 名。前十九刀避开本簇的唯一原因是可变
全局被 _selftest 四处 global 重绑、整簇纯搬必漂移；本刀专项
接线定稿：本模块持有该可变全局（两判定函数仍读本模块全局，
逐字不变），execution_loop import 本模块别名
_batch_gate_module 并 re-export 4 函数（同一对象，调用方零
改），_selftest 四处重绑改走模块属性赋值
（_batch_gate_module._BATCH_GATE_SELFTEST_BYPASS = True/False，
含删原 global 声明一行），开关置位语义与拆前等价（同一进程
同一开关、生产默认 False、无 CLI/环境变量入口不变）。
execution_loop 不 re-export 该 bool 快照：快照恒停在 import 时
的 False 会 stale 误读并误导打桩；全仓 grep 该全局外部引用零
（仅原文件内部定义/两处读/_selftest 四处重绑/docstring），
旧名删除无调用方影响。依赖仅已切模块 helpers
（default_kill_switch/fmt_time/is_paused）/ledger_read
（read_ledger）/refill_facts（_dispatchable_from_refill/
_refill_decide/_refill_facts/_refill_skip_reason）/
reserve_candidates（non_glm_reserve_candidates）/rust_core
（_rust_refill_check）/supervisor_alerts（_batches_of）/workers
（HEARTBEAT_TTL_SEC/ledger_running_worker_ids/load_workers/
unledgered_running_warning/worker_state）+ stdlib Path，无循环
导入（依赖模块均不反向 import 本模块/execution_loop），import
时无副作用（仅开关置 False）。不牵 mutate_ledger 账本写：
reserve/refill 只读账本产评估/计划，批次门只判不写；文件读
仅入参账本/workers/quota/bindings/kill switch 存在性。
已知边界：monkeypatch/重绑 execution_loop 上的 4 函数名或依赖
名不会影响本模块内部互调（走本模块命名空间）；开关置位/打桩
须打 execution_loop_batch_gate._BATCH_GATE_SELFTEST_BYPASS，
打 execution_loop 同名只会新建影子属性、不影响判定（全仓零
此类打桩点）。日后打桩须打本模块路径并断言补丁生效。
"""
from pathlib import Path

from execution_loop_helpers import default_kill_switch, fmt_time, is_paused
from execution_loop_ledger_read import read_ledger
from execution_loop_refill_facts import (
    _dispatchable_from_refill, _refill_decide, _refill_facts,
    _refill_skip_reason,
)
from execution_loop_reserve_candidates import non_glm_reserve_candidates
from execution_loop_rust_core import _rust_refill_check
from execution_loop_supervisor_alerts import _batches_of
from execution_loop_workers import (
    HEARTBEAT_TTL_SEC, ledger_running_worker_ids, load_workers,
    unledgered_running_warning, worker_state,
)


# 指南落地11：批次事前硬拦的仅自测开关。生产默认 False 硬拦；只许
# _selftest() 在本进程内显式置 True（既有夹具未登记批次），无 CLI/
# 环境变量入口，生产命令无法置位；指南11专例关回 False 真测。
_BATCH_GATE_SELFTEST_BYPASS = False


def _batch_gate_reason(doc, cid):
    """批次事前硬拦判定（指南落地11）：None=放行（属状态=进行中且
    监督真id非空的已登记批次），否则返回拒绝原因。监督中断拦（监督
    缺位未恢复）、已收口拦（封驳返工须新批重新登记）、未入任何批次
    拦；多批次含同一成员时任一进行中批次放行。只判不写账。"""
    if _BATCH_GATE_SELFTEST_BYPASS:
        return None
    mine = [b for b in _batches_of(doc) if isinstance(b, dict)
            and str(cid) in [str(x) for x in
                             (b.get("成员承诺ids") or [])]]
    for b in mine:
        if b.get("状态") == "进行中" \
                and str(b.get("监督真id") or "").strip():
            return None
    for b in mine:
        if b.get("状态") == "进行中":
            return (f"批次事前硬拦：承诺 {cid} 所属批次 "
                    f"{b.get('batch_id')} 状态=进行中但监督真id为空"
                    "（无监督席），拒绝派发，账本不变；须先 "
                    "batch-register 以新 batch_id 登记带监督席的新批次"
                    "后再 claim/dispatch-prepare/迁在跑")
        if b.get("状态") == "监督中断":
            return (f"批次事前硬拦：承诺 {cid} 所属批次 "
                    f"{b.get('batch_id')} 状态=监督中断（现任接替人 "
                    f"{b.get('监督真id')} 未恢复监督），拒绝派发，账本不变；"
                    "须先 supervisor-handover 接替对账（未接替时）+"
                    "接替人逐路核验发 supervisor-heartbeat 恢复进行中"
                    "后再 claim/dispatch-prepare/迁在跑")
    if mine:
        states = "、".join(f"{b.get('batch_id')}={b.get('状态')}"
                           for b in mine)
        return (f"批次事前硬拦：承诺 {cid} 所属批次均非进行中"
                f"（{states}），拒绝派发，账本不变；封驳返工/重走须以"
                "新 batch_id 先 batch-register 重新登记新批次+监督席"
                "（已收口批次不重开），登记后状态=进行中再派")
    return (f"批次事前硬拦：承诺 {cid} 未入任何已登记批次（无监督席），"
            "拒绝派发，账本不变；须先 batch-register 登记批次+监督席"
            "（成员含本承诺、状态=进行中）后再 "
            "claim/dispatch-prepare/迁在跑")


def _apply_batch_gate_to_plan(doc, plan):
    """refill 计划批次过滤（指南落地11）：recommend 与仅名额已满
    （refill_quota_full，本算可派储备）中未入进行中批次者移/改
    skipped 点名未入批不可派，不推荐、不计储备。原地改 plan。"""
    if plan is None or _BATCH_GATE_SELFTEST_BYPASS:
        return plan
    kept, moved = [], []
    for cid in plan.get("recommend") or []:
        reason = _batch_gate_reason(doc, cid)
        if reason is None:
            kept.append(cid)
        else:
            moved.append({"id": cid, "code": "batch_not_registered",
                          "precheck_coded": [], "detail": {},
                          "_reason": reason + "（refill 不推荐未入批者）"})
    plan["recommend"] = kept
    for e in plan.get("skipped") or []:
        if e.get("code") == "refill_quota_full":
            reason = _batch_gate_reason(doc, e.get("id"))
            if reason is not None:
                e["code"] = "batch_not_registered"
                e["_reason"] = reason + "（refill 不计可派储备）"
    plan["skipped"] = list(plan.get("skipped") or []) + moved
    return plan


def reserve_assessment(doc, ledger_running_count, now, kill_on=False,
                       quota_live=None, seat_bindings=None, shared=None,
                       review_capacity=3, daily_spawn_limit=50,
                       unledgered_running_ids=()):
    """队列储备真口径评估（稳定收口7 条件1）：探针 queue 与交卷
    queue 共用，与 refill-plan 同一预检（family/quota precheck、
    依赖/写锁/审查容量/claim/暂停/待批准/kill/单日上限，Rust
    refill-check 单判定，REFILL_RUST_CHECK=0 回滚 Python 原判定
    明标 degraded）。

    纯计算：只吃调用方已读的 doc 与 quota/bindings 事实（shared
    可锁外预读传入，交卷锁内不重读账本/quota 文件、不写账）；
    shared=None 时只读 quota-live/seat-bindings 文件提取事实
    （与 refill 同源同默认路径），不读不写账本、不发包。
    quota 读不到/stale/绑定缺失走预检 coded 挡下，Rust 不可用
    fail-closed：dispatchable=0 明标，不造绿、不静默。

    target 取 running+池+1 使 want 只受 kill/单日上限封顶：
    名额已满类 skipped 按 refill 口径算真可派，储备数与
    refill-plan 对照一致（gap 不同只影响 recommend 切分）。
    reserve_needed 只认有账在跑（稳定收口10 盲区二）：
    ledger_running_count 由调用方按 ledger_running_worker_ids
    口径传（登记新鲜且账本在跑对应；交卷锁内无登记事实时传
    账本在跑条数）；无账在跑经 unledgered_running_ids 单独
    明标字段+warning，不得压 reserve_needed=false。
    唯一未完成是未知时不生成储备（先 adjudicate）。"""
    items = doc["commitments"]
    pool_ids = [str(i.get("id")) for i in items
                if i.get("状态") in ("待派", "封驳返工")]
    unfinished_ids = [str(i.get("id")) for i in items
                      if i.get("状态") != "完成" and not is_paused(i)]
    by_id = {str(i.get("id")): i for i in items}
    only_unknown = bool(unfinished_ids) and all(
        (by_id.get(cid) or {}).get("状态") == "未知"
        for cid in unfinished_ids)
    facts = None
    try:
        facts = _refill_facts(
            doc, int(ledger_running_count),
            int(ledger_running_count) + len(pool_ids) + 1, now,
            review_capacity=review_capacity,
            daily_spawn_limit=daily_spawn_limit, kill_on=kill_on,
            quota_live=quota_live, seat_bindings=seat_bindings,
            shared=shared)
        rust_check, rust = _rust_refill_check(facts)
        if rust_check == "disabled":
            plan = _refill_decide(facts)
        else:
            plan = rust
        _apply_batch_gate_to_plan(doc, plan)  # 指南11：未入批不计储备
    except ValueError as e:
        rust_check, plan = "fail_closed", None
        fail_reason = str(e)
    quota_facts = facts["quota"] if facts else {}
    quota_meta = facts["_quota_meta"] if facts else {}
    if plan is not None:
        dispatchable_ids = _dispatchable_from_refill(
            plan, kill_on, plan["daily_left"])
        # claim_active 文案 detail 回填事实（同 refill-plan），判定不变
        claim_by_id = {it["id"]: it["claim"] for it in facts["items"]}
        for entry in plan["skipped"]:
            if entry["code"] == "claim_active":
                claim = claim_by_id.get(entry["id"]) or {}
                entry["detail"] = {
                    "holder": claim.get("_holder"),
                    "expires_at": claim.get("_expiresAtRaw")}
        # skipped 带 reason（与 refill-plan 同一文案函数）：探针
        # actions 逐条点名挡因靠它，不另起一套挡因判定/文案。
        # refill_quota_full 且非 dispatchable（kill/单日已满封顶）
        # reason 同步点名真因，与 actions 逐字一致（刑部条件）。
        _dispatchable_set = set(dispatchable_ids)
        skipped = [{"id": e["id"], "code": e["code"],
                    "precheck_codes": [c for c, _m in
                                       e.get("precheck_coded") or []],
                    "reason": _refill_skip_reason(
                        e, kill_on=kill_on,
                        daily_left=plan["daily_left"],
                        dispatchable=e["id"] in _dispatchable_set)}
                   for e in plan["skipped"]]
        daily_left = plan["daily_left"]
    else:
        dispatchable_ids = []
        skipped = [{"id": cid, "code": "fail_closed",
                    "precheck_codes": [],
                    "reason": (f"预检判定不可用 fail-closed，不标可派"
                               f"（{fail_reason}）")}
                   for cid in pool_ids]
        daily_left = None
    dispatchable_pool_count = len(dispatchable_ids)
    nominal_pool_count = len(pool_ids)
    reserve_blocked = bool(unfinished_ids and not only_unknown
                           and dispatchable_pool_count == 0
                           and nominal_pool_count > 0)
    reserve_needed = bool(unfinished_ids and not only_unknown
                          and not ledger_running_count
                          and dispatchable_pool_count == 0)
    warning = ""
    if reserve_blocked and not reserve_needed:
        warning = (f"下一批储备全被挡：名义待派池 {nominal_pool_count} 条"
                   "无一可派（refill 预检口径，挡因见 queue.skipped），"
                   "下一批无可派储备；须拆可做子项或等挡因解除"
                   "（额度重置/依赖满足/审查容量释放）明标巡检，"
                   "不得静默")
    elif reserve_needed and reserve_blocked:
        warning = (f"队列储备全被挡：名义待派池 {nominal_pool_count} 条"
                   "无一可派（refill 预检口径，挡因见 queue.skipped）；"
                   "拆可做子项入账派发或等挡因解除明标报绽，不静默")
    unledgered_ids = list(unledgered_running_ids or ())
    unledgered_warning = unledgered_running_warning(unledgered_ids)
    if unledgered_warning:
        warning = (f"{warning}；{unledgered_warning}" if warning
                   else unledgered_warning)
    # 指南落地2：reserve_needed 且待派被额度挡时程序化生成不依赖
    # GLM 储备候选建议（与 refill-plan 同一函数同口径，探针 queue
    # 经本函数透传）；只吃已提取 quota/bindings 事实，纯计算不写账。
    candidates = non_glm_reserve_candidates(
        doc, plan["skipped"] if plan is not None else skipped,
        reserve_needed, quota_facts, quota_meta,
        facts.get("bindings") if facts else None,
        facts.get("_bindings_meta") if facts else None)
    return {
        "dispatchable_pool_count": dispatchable_pool_count,
        "dispatchable_ids": dispatchable_ids,
        "nominal_pool_count": nominal_pool_count,
        "reserve_blocked": reserve_blocked,
        "reserve_needed": reserve_needed,
        "ledger_running_counted": int(ledger_running_count),
        "unledgered_running_ids": unledgered_ids,
        "unledgered_running_count": len(unledgered_ids),
        "unledgered_running_warning": unledgered_warning,
        "reserve_basis": "dispatchable_refill_precheck",
        "non_glm_reserve_candidates": candidates,
        "warning": warning,
        "alert": warning,
        "skipped": skipped,
        "daily_left": daily_left,
        "kill_switch_on": bool(kill_on),
        "quota_state": quota_facts.get("state"),
        "quota_stale": quota_facts.get("stale"),
        "quota_source": quota_meta.get("source"),
        "quota_fetched_at": quota_meta.get("fetched_at"),
        "quota_age_sec": quota_meta.get("age_sec"),
        "rustCheck": rust_check,
        "engine": "rust" if rust_check == "ok" else "python",
        "degraded": rust_check != "ok",
        **({"fail_closed_reason": fail_reason}
           if rust_check == "fail_closed" else {}),
    }


def refill_plan(ledger_path, workers_path, target, now, review_capacity=3,
                daily_spawn_limit=50, kill_switch=None,
                ttl_sec=HEARTBEAT_TTL_SEC, quota_live=None,
                seat_bindings=None):
    """只产计划不真 spawn。护栏：依赖/待批准/家族额度预检/写锁（规范化+
    父目录+大小写，占用方含在跑与待审）/审查容量/单日上限/kill switch。
    家族/额度预检不过明标阻塞不推荐。判定（gap/want/池排序/逐项
    跳过与占用演化）为 Rust refill-check 单判定（补位续批B全量
    矩阵零不一致后由双判定切换），Python 只提取事实+组装文案；
    二进制缺失/超时/畸形/事实提取异常 fail-closed 不推荐明标；
    REFILL_RUST_CHECK=0 回滚纯 Python 降级非等价明标
    （rustCheck/engine/degraded 字段）。"""
    if ttl_sec is None or int(ttl_sec) <= 0 or int(ttl_sec) > HEARTBEAT_TTL_SEC:
        raise ValueError(f"心跳口径 {ttl_sec} 秒非法：只许 ≤{HEARTBEAT_TTL_SEC} 秒")
    if kill_switch is None:
        kill_switch = default_kill_switch(ledger_path)
    doc = read_ledger(ledger_path)
    workers, werr = load_workers(workers_path)
    workers = workers or []
    running_workers = [w for w in workers
                       if worker_state(w, now, ttl_sec) == "running"]
    # 盲区二：gap/储备只认有账在跑（登记新鲜且账本在跑对应）；
    # 无账在跑单独明标，不缩小 gap、不压 reserve_needed=false。
    counted_ids, unledgered_ids = ledger_running_worker_ids(
        doc, workers, now, ttl_sec)
    unledgered_warning = unledgered_running_warning(unledgered_ids)
    kill = Path(kill_switch).expanduser() if kill_switch else None
    kill_on = bool(kill and kill.exists())
    alerts, shrink_reasons = [], []
    if werr:
        alerts.append(werr)
    # 单判定：事实提取 -> Rust refill-check；回滚才走 Python 原判定。
    # 事实提取/Rust 不可用 fail-closed 本轮不推荐并明标，不回落造绿。
    facts = None
    plan = None
    try:
        facts = _refill_facts(
            doc, len(counted_ids), target, now,
            review_capacity=review_capacity,
            daily_spawn_limit=daily_spawn_limit, kill_on=kill_on,
            quota_live=quota_live, seat_bindings=seat_bindings)
        rust_check, rust = _rust_refill_check(facts)
        if rust_check == "disabled":
            plan = _refill_decide(facts)
        else:
            plan = rust
            # claim_active 文案 detail（领取人/租约至）按 id 回填事实，
            # 判定本身已由 Rust 给出。
            claim_by_id = {it["id"]: it["claim"] for it in facts["items"]}
            for entry in plan["skipped"]:
                if entry["code"] == "claim_active":
                    claim = claim_by_id.get(entry["id"]) or {}
                    entry["detail"] = {
                        "holder": claim.get("_holder"),
                        "expires_at": claim.get("_expiresAtRaw")}
    except ValueError as e:
        rust_check, plan = "fail_closed", None
        alerts.append(f"{e}；本轮不推荐补派（fail-closed）")
        shrink_reasons.append("Rust refill-check 不可用 fail-closed 不推荐")
    _apply_batch_gate_to_plan(doc, plan)  # 指南11：未入批不推荐
    spawned_today = facts["_spawned_today"] if facts else 0
    if plan is not None:
        gap, daily_left = plan["gap"], plan["daily_left"]
        recommend_ids = list(plan["recommend"])
        skipped_entries = plan["skipped"]
        pool_ids = plan.get("pool_ids") or [
            it["id"] for it in facts["items"]
            if it["status"] in ("待派", "封驳返工")]
    else:
        gap = max(0, int(target) - len(counted_ids))
        daily_left = None
        recommend_ids = []
        pool_items = [it for it in (facts["items"] if facts else [])
                      if it["status"] in ("待派", "封驳返工")]
        pool_items.sort(key=lambda i: (i["priority"], i["createdAt"],
                                       i["id"]))
        pool_ids = [it["id"] for it in pool_items]
        skipped_entries = [{
            "id": cid, "code": "fail_closed", "precheck_coded": [],
            "detail": {},
            "_reason": ("Rust refill-check 不可用 fail-closed，本轮不推荐"
                        "（REFILL_RUST_CHECK=0 回滚纯 Python 降级非等价）"),
        } for cid in pool_ids]
    if kill_on:
        alerts.append(f"kill switch 生效（{kill} 存在）：只告警不推荐补派，"
                      "人工确认后删该文件才恢复")
        shrink_reasons.append("kill switch 生效")
    if daily_left is not None and daily_left <= 0:
        alerts.append(f"单日 spawn 上限已满：今日已派 {spawned_today} ≥ "
                      f"上限 {daily_spawn_limit}，只告警不推荐（防烧额度凑假集群）")
        shrink_reasons.append("单日 spawn 上限已满")

    by_id = {}
    for it in doc["commitments"]:
        by_id[str(it.get("id") or "")] = it
    recommend = []
    for cid in recommend_ids:
        it = by_id.get(cid) or {}
        recommend.append({
            "id": it.get("id"), "目标": it.get("目标"),
            "负责席": it.get("负责席"),
            "审查席": it.get("审查席") or "", "状态": it.get("状态"),
            "优先级": it.get("优先级", 100), "写锁": it.get("写锁", []),
            "可派": bool(it.get("可派")),
            "下一动作": ("已过包装器，可按清单派" if it.get("可派")
                         else "先跑 dispatch-prepare 注入+过闸，双过才派"),
        })

    # dispatchable 先算（skipped 文案要用）：refill_quota_full 且非
    # dispatchable（kill/单日已满）reason 点名真因，与探针
    # queue.skipped/actions 同一文案函数同一口径（刑部条件）。
    dispatchable_ids = _dispatchable_from_refill(
        {"recommend": recommend_ids, "skipped": skipped_entries},
        kill_on, daily_left)
    _dispatchable_set = set(dispatchable_ids)
    skipped = [{"id": (by_id.get(e["id"]) or {}).get("id", e["id"]),
                "reason": _refill_skip_reason(
                    e, kill_on=kill_on, daily_left=daily_left,
                    dispatchable=e["id"] in _dispatchable_set)}
               for e in skipped_entries]

    # 队列断档（2026-12-19 15:26 交批断档教训）：目标未完成（非暂停）
    # 且无真在跑、无可派储备 = 储备为零，报警并生成补位动作，
    # 不许只报池空静默等用户追问。储备下限至少一批待派。
    # reserve 语义修复（刑部审稳定收口5 改法3）：储备以真正可派数为准，
    # 不以名义待派池为准。dispatchable = recommend + 仅因本轮补满名额
    # 已满/已达约定规模（code=refill_quota_full）被跳过的待派；被额度/
    # 家族预检、依赖、写锁、审查容量、活跃 claim、暂停、待批准、
    # fail-closed 挡下的不算可派储备（旧口径只剔暂停/待批准，待派全被
    # 额度挡时 reserve_needed=false 静默，属口径假阴性）。kill switch
    # 生效或单日上限已满时 want=0，refill_quota_full 不是真可派、不计。
    # reserve_blocked = 未完成非空、非仅未知、可派数=0 且名义待派池
    # 非空（有待派但全被挡）；唯一未完成是未知时不生成储备、先
    # adjudicate（条件 C2，与探针同口径）。
    unfinished_ids = [str(it.get("id")) for it in doc["commitments"]
                      if it.get("状态") != "完成" and not is_paused(it)]
    _by_id = {str(it.get("id")): it for it in doc["commitments"]}
    _only_unknown = bool(unfinished_ids) and all(
        (_by_id.get(cid) or {}).get("状态") == "未知"
        for cid in unfinished_ids)
    dispatchable_pool_count = len(dispatchable_ids)
    nominal_pool_count = len(pool_ids)
    reserve_blocked = bool(unfinished_ids and not _only_unknown
                           and dispatchable_pool_count == 0
                           and nominal_pool_count > 0)
    queue_starved = bool(unfinished_ids and not _only_unknown
                         and not counted_ids
                         and dispatchable_pool_count == 0)
    if queue_starved and not pool_ids:
        reserve_action = (
            "生成储备（待派池空）：先核登记/会话/落盘真在跑（有则补登记入账不重复生成）；"
            "确认无人后从未完成条目下一动作/阻塞原因拆可做子项（未知条目先 adjudicate、不从未知拆），任务书四要素"
            "落文件后 execution_loop add 入账至少一批待派，同轮 claim→"
            "dispatch-prepare→登记→迁在跑；全卡外部条件拆可做部分或更新阻塞"
            "原因+巡检并报绽一次，不静默")
    elif reserve_blocked:
        reserve_action = (
            f"储备全被挡：名义待派池 {nominal_pool_count} 条无一可派"
            "（挡因见 skipped 逐条：额度/依赖/锁/审查容量/claim/暂停/"
            "待批准），不生成重复储备冒充可派；先看 "
            "non_glm_reserve_candidates 程序化候选（不依赖 GLM 子项"
            "建议-only，不自动入账/派发），核对后拆不被挡的可做子项"
            "入账至少一批待派同轮派发，或等挡因解除（额度重置/"
            "依赖满足/审查容量释放）并更新阻塞原因+巡检时间明标报绽"
            "一次，不静默")
    else:
        reserve_action = ""
    # gap=0 且下一批储备全被挡：ok 可为 true（本轮规模已满），但必须
    # 带 warning 明标，不得只靠 skipped 一栏静默（刑部改法3）。
    warning = ""
    if reserve_blocked and gap == 0:
        warning = (f"下一批储备全被挡：有账真在跑已达约定规模，但名义待派池 "
                   f"{nominal_pool_count} 条无一可派（见 skipped），下一批"
                   "无可派储备；须拆可做子项或等挡因解除（额度重置/依赖"
                   "满足）明标巡检，不得静默")
    if unledgered_warning:
        warning = (f"{warning}；{unledgered_warning}" if warning
                   else unledgered_warning)
        shrink_reasons.append(unledgered_warning)
    if queue_starved:
        alerts.append("队列断档报警：目标未完成（"
                      + "、".join(unfinished_ids)
                      + "）但无有账在跑、无可派储备（"
                      + (f"名义待派池 {nominal_pool_count} 条全被挡，"
                         "见 skipped" if reserve_blocked else "待派池空")
                      + "），储备为零，须本轮生成补位储备")
    elif gap > 0 and dispatchable_pool_count == 0 and unfinished_ids \
            and not _only_unknown:
        alerts.append(
            f"储备全被挡报警：应补 {gap} 路但无可派储备（"
            + (f"名义待派池 {nominal_pool_count} 条全被挡，见 skipped"
               if reserve_blocked else "待派池空")
            + "），拆可做子项或等挡因解除明标，不静默")
    shortfall = gap - len(recommend)
    if gap == 0:
        shrink_reasons.append("真在跑已达约定规模，无需补派"
                              + ("；但下一批储备全被挡（见 warning）"
                                 if reserve_blocked else ""))
    elif shortfall > 0 and not kill_on:
        if not pool_ids:
            shrink_reasons.append("待派池空：无待派/封驳返工承诺可补（池空明报，不凑无用任务）"
                                  if not queue_starved else
                                  "队列断档：目标未完成但无在跑无待派，储备为零，"
                                  "须生成至少一批待派储备（见 reserve_action），"
                                  "不许池空静默")
        elif len(recommend) == 0:
            shrink_reasons.append("待派池全被护栏挡下（见 skipped 逐条原因）")
        else:
            shrink_reasons.append(f"待派池可派项不足：应补 {gap} 路只凑出 "
                                  f"{len(recommend)} 路（其余见 skipped）")
        if daily_left is not None and 0 < daily_left < gap:
            shrink_reasons.append(f"单日 spawn 余量只剩 {daily_left}，补派封顶")
    # 指南落地2：与 reserve_assessment/探针 queue 同一候选函数。
    candidates = non_glm_reserve_candidates(
        doc, skipped_entries, queue_starved,
        facts.get("quota") if facts else {},
        facts.get("_quota_meta") if facts else {},
        facts.get("bindings") if facts else None,
        facts.get("_bindings_meta") if facts else None)
    dual_note = {
        "ok": "refill判定=rust单判定；",
        "disabled": "refill判定=disabled（REFILL_RUST_CHECK=0 回滚纯 "
                    "Python，降级非等价）；",
        "fail_closed": "refill判定=fail-closed（Rust 不可用本轮不推荐）；",
    }[rust_check]
    return {
        "schema": "execution-loop-refill/v1",
        "at": fmt_time(now),
        "target_running": int(target),
        "workers_running": [w.get("id") for w in running_workers],
        "workers_running_count": len(running_workers),
        "ledger_running": [i.get("id") for i in doc["commitments"]
                           if i.get("状态") == "在跑"
                           and not is_paused(i)],
        "ledger_running_worker_ids": counted_ids,
        "ledger_running_counted": len(counted_ids),
        "unledgered_running_ids": unledgered_ids,
        "unledgered_running_count": len(unledgered_ids),
        "unledgered_running_warning": unledgered_warning,
        "running_count": len(counted_ids),
        "gap": gap,
        "recommend_count": len(recommend),
        "recommend": recommend,
        "skipped": skipped,
        "shrink_reasons": shrink_reasons,
        "alerts": alerts,
        "spawned_today": spawned_today,
        "daily_spawn_limit": daily_spawn_limit,
        "review_capacity": review_capacity,
        "kill_switch_on": kill_on,
        "queue_starved": queue_starved,
        "reserve_needed": queue_starved,
        "dispatchable_pool_count": dispatchable_pool_count,
        "dispatchable_ids": dispatchable_ids,
        "nominal_pool_count": nominal_pool_count,
        "reserve_blocked": reserve_blocked,
        "reserve_basis": "dispatchable_refill_precheck",
        "non_glm_reserve_candidates": candidates,
        "warning": warning,
        "target_reserve_batches": 1,
        "unfinished_ids": unfinished_ids,
        "reserve_action": reserve_action,
        "rustCheck": rust_check,
        "engine": "rust" if rust_check == "ok" else "python",
        "degraded": rust_check != "ok",
        "ok": shortfall <= 0 and not alerts,
        "note": "只产补满计划，不真 spawn 宿主子代理（宿主入口未接通）；"
                + dual_note
                + "推荐项仍须逐条过 dispatch-prepare 注入+闸门才许派；"
                "补满路数本身不是成功标准。",
    }
