#!/usr/bin/env python3
"""接班回路确定性探针（P1，no-agent 预检）：零模型 token、只读、幂等。

读三样：承诺账本 backend/data/commitments.json（唯一真相）、
relay-status.json 投影、workers-live.json 登记心跳。输出下一步动作清单 JSON，
供 15 分钟 watchdog cron 在唤醒智能体轮之前先判「有没有事」：

  exit 0  无事跳过：wake_agent=false，智能体轮可整轮跳过（宿主支持
          no-agent/wakeAgent 预检时零 token；宿主不支持时至少不再做后续动作）
  exit 1  有动作待处置：wake_agent=true，尚书轮按 actions 逐条走接班回路
          （读账本→reconcile→claim→dispatch-prepare→登记→独审→回写→refill）
  exit 2  坏账本/坏输入大声报警：stdout 仍出 JSON、stderr 打报警行，
          wake_agent=true，禁止按残缺账本派发，先人工对账

只读保证：本脚本不写账本/relay 投影/workers 登记、不发包（坏账本也
不备份——备份留证是 execution_loop 载入时的事）；唯一落盘是自有留痕
succession-probe.jsonl（默认账本同目录，--trace 改路径、--no-trace
关）：每轮追加一行带时间戳/caller/exit/判定/账本版本指纹/actions 摘要，
并读回上一行留痕把 prev（前轮 at/verdict/账本版本/seq）写进本轮输出与
留痕，形成跨轮接续链——无人值守轮次靠留痕时间与 cron 锚点对齐 +
caller 标记区分手动跑，探针本身不冒充无人触发。留痕写失败只 stderr
报警、不改 exit 口径（派发判定不受留痕影响）。--no-trace 时纯只读，
同一输入 + 同一 --now 两轮输出逐字节一致。判定口径复用
execution_loop 的纯函数（is_paused/claim_active/parse_time/指纹），
不另立一套、不改它。

分类（actions[].category）：
  待派可领   待派且与 queue 同一 refill 预检真可派（claim/待批准/依赖/
             写锁/审查容量/kill/单日上限/家族额度全过，quota 读不到/
             stale fail-closed 不标可领）才标、wake=true；逐条仍须
             dispatch-prepare 过注入+派活闸门，探针不冒充可 spawn
  待派受阻   待派但预检不过（待批准/依赖/写锁/kill/家族额度等，
             reason/next 点名挡因），wake=false 不唤醒领活；储备
             事实由 queue.reserve_needed/队列断档表达，不造假进展
  已领取跳过 活跃租约独占中，重复触发不双派
  阻塞待迁   阻塞/封驳返工：须先处置原因再 update-status 迁待派后 claim，
             直接 claim 会被拒；未超巡检只列明不唤醒（等条件闭环，
             防每 15 分钟重复派发阻塞条目），超巡检或封驳返工才唤醒
  未知待裁   状态=未知：禁止重派，只许 adjudicate 对账裁定
  待审超巡检 待审且已过巡检时间：独立审查席未交回执，唤醒催审/改派审查
             （审查人不参与施工）；未超巡检为「待审等待」不唤醒，
             防重复派审——派审应在施工交卷迁待审的同一轮完成，
             探针只是超巡检兜底
  在跑正常 / 在跑待核  在跑且登记心跳≤10 分钟 / 无活心跳（先核产物与
             会话，不自动判死亡、不自动重派）
  暂停跳过   暂停项目，永不领取
  队列断档   目标未完成（非暂停未完成条目存在）且无有账在跑（登记
             新鲜且账本在跑对应；无账在跑单独明标不计入）、无可派储备、
             且无其他唤醒动作：批次交完没人补位的断档，
             唤醒生成储备（至少一批待派入账），不许判无事跳过
             （2026-12-19 15:26 交批后断档至 16:19 教训）
  报警       relay 投影缺失/损坏/过期、登记表缺失/损坏、kill switch 生效
  无事跳过   无任何唤醒动作时的结论（verdict），actions 可含不唤醒的列明项

未证实（本探针不冒充）：无人值守真两轮、宿主 spawn 直连、目标唤醒登记
（goalWakeup=disabled 时 relay 报警照实透传）、宿主 cron 是否支持
no-agent 预检（现 mode=task，正文内先跑探针只能省后续动作，
智能体已被唤醒的那份 token 省不掉）。
"""
import argparse
import fcntl
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402  只用其纯判定函数，不调用写账本路径
from glm_queue_reserve import assess_from_counts  # noqa: E402  队列储备判定单判定（GLM编码2候选，刑部条件③接入）

DEFAULT_LEDGER = REPO / "backend" / "data" / "commitments.json"
DEFAULT_RELAY = REPO / "backend" / "data" / "relay-status.json"
DEFAULT_WORKERS = REPO / "backend" / "data" / "workers-live.json"
HEARTBEAT_TTL_SEC = el.HEARTBEAT_TTL_SEC  # 600，与 workers/collector 同口径
RELAY_MAX_AGE_MIN = 20  # 15 分钟 cron + 5 分钟余量，超此投影按过期报警

# 动作排序：先处置会烧钱/双派风险的，再派新活，最后列明等待项。
CATEGORY_ORDER = {
    "报警": 0, "监督报警": 1, "队列断档": 2, "未知待裁": 3, "在跑待核": 4,
    "待审超巡检": 5, "待派可领": 6, "阻塞待迁": 7, "待派受阻": 8,
    "待审等待": 9, "已领取跳过": 10, "在跑正常": 11, "暂停跳过": 12,
}
RESERVE_TARGET = 1  # 队列储备下限：任何时刻至少一批待派或在跑（批）

# isolated_checks.queue_plan 交叉核对（MiniMax编码4 生产接线）：
# 只作附加核对字段 queue.isolated_queue_plan，不改变 wake /
# reserve_needed / reserve_blocked 既有口径（glm_queue_reserve
# assess_from_counts + refill 预检仍是唯一判定来源，不双判）。
# target 取 RESERVE_TARGET=1 才与既有「至少一批」可比（queue_plan
# 默认 target=4 是另一口径，直比必然假不一致）。既有判定另有
# unfinished>0 且非 only_unknown 门控，交叉核对先套同一门控再比，
# 门控差异不误报 inconsistent。blocked 语义差（刑部审 C1）：既有
# reserve_blocked 不要求 running=0，isolated reserve_blocked 以
# gap>0（target=1，即 running=0 且 dispatchable=0）为前提，
# running>=1 时恒 False——直比必假不一致。故 consistent 只比
# needed，blocked 仅 gap>0（其定义域内、两式恒等）时比，
# gap=0 时 expected_reserve_blocked=None + blocked_compared=false
# 明标不比，语义差不报不一致。import/计算失败明标 degraded，
# 不崩探针、不造假绿（consistent=None 表示未核成，不是核过）。
_ISOLATED_BACKLOG_STATUSES = ("待审", "封驳返工", "阻塞")


def _isolated_queue_crosscheck(unfinished, now, dispatchable, nominal,
                               running, existing_needed, existing_blocked,
                               only_unknown):
    mapped, skipped_by_status = [], {}
    for it in unfinished or []:
        status = it.get("状态") if isinstance(it, dict) else None
        if status not in _ISOLATED_BACKLOG_STATUSES:
            key = status if isinstance(status, str) and status else "<invalid>"
            skipped_by_status[key] = skipped_by_status.get(key, 0) + 1
            continue
        patrol = el.parse_time(it.get("巡检时间"))
        mapped.append({
            "id": str(it.get("id")),
            "status": status,
            "blocked": status == "阻塞" or bool(
                str(it.get("阻塞原因") or "").strip()),
            "patrol_ts": patrol.timestamp() if patrol else None,
        })
    base = {"advisory_only": True, "target": RESERVE_TARGET,
            "mapped_count": len(mapped),
            "skipped_count": sum(skipped_by_status.values()),
            "skipped_by_status": dict(sorted(skipped_by_status.items())),
            "basis": ("isolated_checks.queue_plan 同 counts 交叉核对"
                      "（target=1 与既有储备下限同口径，套 unfinished/"
                      "only_unknown 门控后比）；既有 blocked 不要求 "
                      "running=0、isolated blocked 以 gap>0 为前提，"
                      "语义差不报不一致：consistent 只比 needed，"
                      "blocked 仅 gap>0 时比，gap=0 时 "
                      "expected_reserve_blocked=None 表示未比、非期望为假"
                      "（blocked_compared=false）；既有 assess/refill "
                      "预检为唯一判定，本字段不改 wake/reserve_needed")}
    try:
        from isolated_checks import queue_plan
        plan = queue_plan(dispatchable, nominal, running, mapped,
                          now.timestamp(), target=RESERVE_TARGET)
        reserve = plan["reserve"]
        gate = bool(unfinished) and not only_unknown
        expected_needed = bool(reserve["reserve_needed"]) and gate
        # blocked 仅 isolated gap>0 时可比（见文件头 C1 语义差）；
        # gap=0 不比，expected 置 None 明标未比、非期望为假。
        blocked_compared = reserve["gap"] > 0
        expected_blocked = (bool(reserve["reserve_blocked"]) and gate
                            if blocked_compared else None)
        consistent = (expected_needed == bool(existing_needed)
                      and (not blocked_compared
                           or expected_blocked == bool(existing_blocked)))
        return {**base, "ok": True, "degraded": False,
                "consistent": consistent,
                "warning": ("" if consistent else
                            "isolated queue_plan 与既有 assess 不一致"
                            f"（isolated needed={expected_needed} "
                            f"blocked={expected_blocked}"
                            f"（blocked_compared={blocked_compared}），既有 "
                            f"needed={bool(existing_needed)} "
                            f"blocked={bool(existing_blocked)}）；"
                            "以既有口径为准，须人工核 counts 来源"),
                "reserve": reserve, "need": plan["need"],
                "expected_reserve_needed": expected_needed,
                "expected_reserve_blocked": expected_blocked,
                "blocked_compared": blocked_compared,
                "ranked_top": [
                    {"id": row["item"]["id"], "score": row["score"],
                     "reasons": row["reasons"]}
                    for row in plan["ranked"][:10]]}
    except (Exception, SystemExit) as e:  # 缺失/畸形/恶意退出：降级不翻转
        return {**base, "ok": False, "degraded": True,
                "consistent": None,
                "warning": (f"isolated_checks queue_plan 交叉核对未做成"
                            f"（{type(e).__name__}: {e}）；既有判定照常，"
                            "本字段不作核过证据"),
                "reserve": None, "need": None, "ranked_top": [],
                "expected_reserve_needed": None,
                "expected_reserve_blocked": None,
                "blocked_compared": False}


# deepseek_hardened_checks.reserve_status 交叉核对（DeepSeek编码4
# 判定链接线，待刑部审）：只作附加字段 queue.deepseek_reserve，
# 不改 wake/reserve_needed/reserve_blocked（assess_from_counts +
# refill 预检仍唯一判定，不双判）。同 counts、target=RESERVE_TARGET
# =1（函数默认 4 是另一口径，直比假不一致，basis 明标）；套既有
# unfinished/only_unknown 门控后比 needed/blocked/gap——reserve_
# status 的 needed=running==0 且 dispatchable==0、blocked=
# dispatchable==0 且 nominal>0 与 assess 公式仅差门控，两项均可比
# （与 isolated blocked 语义差不同）。advisory 永不翻转权威：
# import/调用/形状校验失败（含恶意模块抛 SystemExit）转 degraded，
# 不捕 KeyboardInterrupt，os._exit 不可捕明标；输入深拷贝防污染。
def _deepseek_reserve_crosscheck(unfinished_count, dispatchable, nominal,
                                 running, existing_needed, existing_blocked,
                                 only_unknown):
    from copy import deepcopy
    base = {"advisory_only": True, "target": RESERVE_TARGET,
            "basis": ("deepseek_hardened_checks.reserve_status 同 counts "
                      "交叉核对（target=1 与既有储备下限同口径，函数默认 "
                      "target=4 不直比；套 unfinished/only_unknown 门控后"
                      "比 needed/blocked/gap）；既有 assess/refill 预检为"
                      "唯一判定，本字段不改 wake/reserve_needed/"
                      "reserve_blocked；advisory 异常/SystemExit 转 "
                      "degraded 不翻转权威，os._exit 不可捕")}
    try:
        from deepseek_hardened_checks import reserve_status
        args = deepcopy((dispatchable, nominal, running))
        out = reserve_status(*args, target=RESERVE_TARGET)
        if not isinstance(out, dict) \
                or type(out.get("reserve_needed")) is not bool \
                or type(out.get("reserve_blocked")) is not bool \
                or type(out.get("gap")) is not int \
                or out.get("dispatchable") != dispatchable \
                or out.get("nominal") != nominal \
                or out.get("running") != running:
            raise ValueError(f"reserve_status 返回形状不对：{out!r:.120}")
        gate = unfinished_count > 0 and not only_unknown
        expected_needed = out["reserve_needed"] and gate
        expected_blocked = out["reserve_blocked"] and gate
        expected_gap = max(0, RESERVE_TARGET - running - dispatchable)
        consistent = (expected_needed == bool(existing_needed)
                      and expected_blocked == bool(existing_blocked)
                      and out["gap"] == expected_gap)
        return {**base, "ok": True, "degraded": False,
                "consistent": consistent,
                "warning": ("" if consistent else
                            "deepseek reserve_status 与既有 assess 不一致"
                            f"（advisory needed={expected_needed} "
                            f"blocked={expected_blocked} gap={out['gap']}，"
                            f"既有 needed={bool(existing_needed)} "
                            f"blocked={bool(existing_blocked)} "
                            f"gap={expected_gap}）；以既有口径为准，"
                            "须人工核 counts 来源"),
                "reserve": {k: out[k] for k in
                            ("gap", "reserve_needed", "reserve_blocked",
                             "dispatchable", "nominal", "running")},
                "expected_reserve_needed": expected_needed,
                "expected_reserve_blocked": expected_blocked}
    except (Exception, SystemExit) as e:
        return {**base, "ok": False, "degraded": True, "consistent": None,
                "warning": (f"deepseek reserve_status 交叉核对未做成"
                            f"（{type(e).__name__}: {e}）；既有判定照常，"
                            "本字段不作核过证据"),
                "reserve": None, "expected_reserve_needed": None,
                "expected_reserve_blocked": None}


class ProbeCorrupt(Exception):
    """坏账本/坏输入：大声报警 exit 2，不静默、不按残缺数据派发。"""


def _read_json(path, what):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:
        raise ProbeCorrupt(f"{what}不可解析（{type(e).__name__}: {e}）：{path}")


def load_ledger(path):
    """只读载入+焊账本校验（指纹口径同 execution_loop._load_ledger，
    但不写备份文件）。返回 (doc 或 None=未启用, 说明)。"""
    path = Path(path)
    if not path.exists():
        return None, "账本不存在=未启用（同 relay 口径），无事跳过"
    doc = _read_json(path, "承诺账本")
    if not isinstance(doc, dict) or not isinstance(doc.get("commitments"), list):
        raise ProbeCorrupt(f"承诺账本形状不对（缺 commitments 列表）：{path}")
    meta = doc.get("meta", {})
    if not isinstance(meta, dict):
        raise ProbeCorrupt(f"承诺账本形状不对（meta 不是对象）：{path}")
    if "batches" in doc and not isinstance(doc.get("batches"), list):
        raise ProbeCorrupt(f"承诺账本形状不对（batches 不是列表）：{path}")
    if not isinstance(meta.get("daily_spawn", {}), dict):
        raise ProbeCorrupt(f"承诺账本 meta.daily_spawn 不是对象：{path}")
    try:
        version = int(meta.get("version", 0))
    except (TypeError, ValueError):
        raise ProbeCorrupt(f"承诺账本 meta.version 不是整数：{path}")
    fp = meta.get("fingerprint")
    nonempty = bool(doc["commitments"]) or version > 0 or bool(meta.get("daily_spawn"))
    if nonempty and not (isinstance(fp, str) and fp.strip()):
        raise ProbeCorrupt(
            "非空账本缺 meta.fingerprint：疑似删指纹绕过手改检出，拒绝按此派发；"
            "真旧账本走 execution_loop adopt-legacy 显式采纳")
    if fp and fp != el._ledger_fingerprint(doc):
        raise ProbeCorrupt(
            "账本指纹不符：commitments.json 被绕过机制改动，唯一真相被污染，"
            "拒绝按此派发，人工对账裁定")
    seen = set()
    for item in doc["commitments"]:
        if not isinstance(item, dict) or not str(item.get("id") or "").strip():
            raise ProbeCorrupt(f"账本条目缺 id 或不是对象：{item!r:.120}")
        cid = item["id"]
        if cid in seen:
            raise ProbeCorrupt(f"账本 id 重复：{cid}，拒绝按此派发")
        seen.add(cid)
        if item.get("状态") not in el.STATUSES:
            raise ProbeCorrupt(
                f"承诺 {cid} 状态={item.get('状态')!r} 不在状态机 {el.STATUSES}，"
                "拒绝按此派发")
        if item.get("状态") != "完成" and el.parse_time(item.get("巡检时间")) is None:
            raise ProbeCorrupt(
                f"承诺 {cid} 巡检时间不可解析：{item.get('巡检时间')!r}，"
                "拒绝按此派发")
    note = "" if fp else "空账本 meta 无 fingerprint（旧格式），下一次机制写入将焊上"
    return doc, note


def load_relay(path, now, max_age_min):
    """relay 投影只作参考，账本为准。返回 (摘要 dict, 报警 reason 或 None)。"""
    path = Path(path)
    if not path.exists():
        return {"exists": False}, f"relay-status 投影缺失：{path}（先跑 relay tick 只读巡检）"
    try:
        rs = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rs, dict):
            raise ValueError("不是对象")
    except Exception as e:
        return {"exists": True, "corrupt": True}, \
            f"relay-status 投影不可解析（{e}）：{path}，以账本为准并重跑 relay tick"
    at = el.parse_time(rs.get("at"))
    age_min = round((now - at).total_seconds() / 60, 1) if at else None
    summary = {
        "exists": True, "at": rs.get("at"), "age_min": age_min,
        "mode": rs.get("mode"), "ok": rs.get("ok"),
        "goal_wakeup": rs.get("goal_wakeup"),
        "ledger_corrupt": rs.get("ledger_corrupt"),
        "kill_switch_on": rs.get("kill_switch_on"),
        "alarms_new": [a.get("kind") for a in rs.get("alarms_new", [])
                       if isinstance(a, dict)],
    }
    if at is None:
        return summary, "relay-status 投影 at 不可解析，以账本为准并重跑 relay tick"
    if age_min > max_age_min:
        return summary, (f"relay-status 投影已过期 {age_min} 分钟"
                         f"（上限 {max_age_min}）：先跑 relay tick 刷新再处置")
    if rs.get("ledger_corrupt"):
        return summary, "relay 投影报账本损坏，与探针直读账本结果对账后再处置"
    return summary, None


def load_workers(path, now):
    """返回 (摘要, {id: worker}, 报警 reason 或 None)。"""
    path = Path(path)
    if not path.exists():
        return {"exists": False, "running_ids": []}, {}, \
            f"登记表缺失：{path}，无法核在跑心跳，不假装无人登记"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc.get("workers"), list):
            raise ValueError("缺 workers 列表")
    except Exception as e:
        return {"exists": True, "corrupt": True, "running_ids": []}, {}, \
            f"登记表不可解析（{e}）：{path}，无法核在跑心跳"
    by_id = {w.get("id"): w for w in doc["workers"] if isinstance(w, dict)}
    running = sorted(str(wid) for wid, w in by_id.items()
                     if el.worker_state(w, now, HEARTBEAT_TTL_SEC) == "running")
    return {"exists": True, "running_ids": running,
            "running_count": len(running)}, by_id, None


def classify(doc, workers_by_id, kill_on, now, dispatchable_ids=(),
             precheck_skipped=None, daily_left=None):
    """逐条承诺分类成动作。纯函数：同输入同输出，不写账本。

    dispatchable_ids/precheck_skipped 来自 reserve_assessment 同一
    refill 预检（与 queue 同口径）：待派不在 dispatchable_ids 内
    一律待派受阻 wake=false，挡因取 precheck_skipped[id].reason
    （家族/额度/依赖/写锁/审查容量/kill/单日上限/fail-closed），
    不再按 claim 口径单独标可领与 queue 自相矛盾。"""
    items = doc["commitments"]
    actions = []
    for it in items:
        cid, status = it["id"], it["状态"]
        if status == "完成":
            continue
        patrol = el.parse_time(it.get("巡检时间"))
        overdue = bool(patrol and patrol < now)
        base = {
            "id": cid, "status": status, "目标": it.get("目标"),
            "负责席": it.get("负责席"), "审查席": it.get("审查席"),
            "巡检时间": it.get("巡检时间"), "overdue": overdue,
            "账本次一动作": it.get("下一动作"),
        }

        def add(category, wake, next_step, reason):
            actions.append({**base, "category": category, "wake": wake,
                            "next": next_step, "reason": reason})

        if el.is_paused(it):
            add("暂停跳过", False, "不领取、不派发、不迁移",
                "暂停项目（is_paused 唯一判定），等恢复授权另行入账")
            continue
        if status == "未知":
            add("未知待裁", True,
                "查产物/会话/回执后 adjudicate 对账裁定（必填理由+证据文件），"
                "裁定前禁止 claim/prepare/refill 重派",
                "状态=未知，发送结果不明，自动重派有重复副作用风险")
        elif status == "在跑":
            wids = el.worker_ids_of(it)
            live = [workers_by_id[x] for x in wids if x in workers_by_id]
            running = [w for w in live
                       if el.worker_state(w, now, HEARTBEAT_TTL_SEC) == "running"]
            if running:
                add("在跑正常", False, "等交卷；交卷后迁待审并同轮派独立审查",
                    f"登记 {','.join(str(w.get('id')) for w in running)} 心跳≤10 分钟")
            else:
                desc = ("无登记" if not live else "；".join(
                    f"{w.get('id')} 状态={el.worker_state(w, now, HEARTBEAT_TTL_SEC)} "
                    f"心跳={w.get('heartbeatAt')}" for w in live))
                add("在跑待核", True,
                    "先查产物落盘与会话状态：真在跑补登记心跳，已交卷迁待审，"
                    "确认停摆迁阻塞/未知；不自动判死亡、不自动重派",
                    f"账本标在跑但无活心跳（{desc}）")
        elif status == "待审":
            if overdue:
                add("待审超巡检", True,
                    f"催/改派独立审查席（{it.get('审查席')}，不参与施工）交回执；"
                    "通过迁完成、封驳迁封驳返工，均须 --review-receipt 绑定",
                    f"待审已超巡检时间 {it.get('巡检时间')}")
            else:
                add("待审等待", False,
                    "等审查回执；回执到后同轮回写迁完成/封驳返工",
                    "待审未超巡检，不重复派审")
        elif status in ("阻塞", "封驳返工"):
            wake = overdue or status == "封驳返工"
            add("阻塞待迁", wake,
                "先处置阻塞原因/按封驳改法返工，再 update-status 迁待派，"
                "然后 claim 独占领取（直接 claim 会被拒）；条件未闭环保持阻塞、"
                "更新巡检时间与下一动作，不重复派发",
                (f"{status}已超巡检时间 {it.get('巡检时间')}" if overdue
                 else f"{status}未超巡检，等条件闭环：{it.get('阻塞原因') or '（未写明阻塞原因，巡检点名）'}"))
        elif status == "待派":
            if el.claim_active(it, now):
                c = el.claim_of(it)
                add("已领取跳过", False,
                    "只做 reconcile 对账，不重复 claim/派发",
                    f"已被 {c.get('holder')} 独占领取，租约至 {c.get('expires_at')}")
                continue
            if cid in dispatchable_ids:
                reclaimed = el.claim_expired(it, now)
                # 单日余量部分封顶（daily_left<可领池）不逐条宣称
                # 「单日上限全过」：可领池是预检口径，当日实际可
                # spawn 不超过余量，明标余量（刑部观察项）。
                daily_note = (
                    f"（单日 spawn 余量只剩 {daily_left}，可领池 "
                    f"{len(dispatchable_ids)} 条为预检口径，当日实际"
                    "可 spawn 不超过余量）"
                    if daily_left is not None
                    and daily_left < len(dispatchable_ids) else "")
                add("待派可领", True,
                    "claim 独占领取→dispatch-prepare（注入+派活闸门双过"
                    "才输出清单）→登记 workers 心跳→迁在跑→真派发；"
                    "prepare 不过标阻塞不放行",
                    "与 queue 同一 refill 预检真可派（家族/额度/依赖/写锁/"
                    "审查容量/kill 全过）" + daily_note
                    + ("（原领取租约已过期，可回收重领，旧 token 失效）"
                       if reclaimed else ""))
            else:
                # 预检不过不标可领、不唤醒领活（假进展修复）：挡因
                # 点名到 reason/next；储备缺口由 queue/队列断档唤醒
                # 生成补位，不靠逐条唤醒去领领不了的活。
                entry = (precheck_skipped or {}).get(cid) or {}
                reason = entry.get("reason") or (
                    "refill 预检未判可派（挡因见 queue.skipped），"
                    "fail-closed 不标可领")
                add("待派受阻", False,
                    f"不领取不派发：{reason}；处置挡因（等额度重置/拆"
                    "不依赖受阻通道的可做子项/改派不同家族/等依赖与"
                    "审查容量释放）后下一轮探针同口径再判，超巡检更新"
                    "巡检时间/下一动作并明标，不重复唤醒领活",
                    reason + ("（已超巡检，须更新巡检时间/下一动作）"
                              if overdue else ""))
    actions.sort(key=lambda a: (CATEGORY_ORDER.get(a["category"], 99),
                                str(a.get("id") or "")))
    return actions


def probe(ledger_path, relay_path, workers_path, now, relay_max_age_min,
          quota_live=None, seat_bindings=None, review_capacity=3,
          daily_spawn_limit=50):
    kill_path = Path(ledger_path).expanduser().parent / "execution-loop.kill"
    kill_on = kill_path.exists()
    doc, ledger_note = load_ledger(ledger_path)
    relay, relay_alarm = load_relay(relay_path, now, relay_max_age_min)
    workers, workers_by_id, workers_alarm = load_workers(workers_path, now)
    actions = []
    queue = {"target_reserve_batches": RESERVE_TARGET, "ledger_running": 0,
             "ledger_pending": 0, "workers_running": workers.get("running_count", 0),
             "ledger_running_worker_ids": [], "ledger_running_counted": 0,
             "unledgered_running_ids": [], "unledgered_running_count": 0,
             "unledgered_running_warning": "",
             "unfinished_ids": [], "reserve_needed": False,
             "dispatchable_pool_count": 0, "nominal_pool_count": 0,
             "reserve_blocked": False, "warning": "", "alert": "",
             "reserve_basis": "dispatchable_refill_precheck",
             # 指南落地2：字段恒在，账本未启用/reserve_needed=false
             # 时 status=not_applicable 明标不生成。
             "non_glm_reserve_candidates": el.non_glm_reserve_candidates(
                 {"commitments": []}, [], False, {}, {}, None, None),
             # 账本未启用时交叉核对不适用，明标不冒充核过。
             "isolated_queue_plan": {
                 "ok": False, "degraded": False, "consistent": None,
                 "advisory_only": True, "target": RESERVE_TARGET,
                 "mapped_count": 0, "skipped_count": 0,
                 "skipped_by_status": {}, "reserve": None, "need": None,
                 "ranked_top": [], "expected_reserve_needed": None,
                 "expected_reserve_blocked": None,
                 "blocked_compared": False,
                 "warning": "账本未启用，isolated queue_plan 交叉核对不适用"},
             "deepseek_reserve": {
                 "ok": False, "degraded": False, "consistent": None,
                 "advisory_only": True, "target": RESERVE_TARGET,
                 "reserve": None, "expected_reserve_needed": None,
                 "expected_reserve_blocked": None,
                 "basis": "deepseek reserve_status advisory（target=1）",
                 "warning": "账本未启用，deepseek reserve_status 交叉核对不适用"}}
    if doc is None:
        # 账本未启用：投影/登记缺失不单独唤醒（新克隆空状态同口径）。
        by_status = {}
        ledger_summary = {"exists": False, "path": str(ledger_path),
                          "note": ledger_note}
    else:
        by_status = dict(sorted(Counter(
            i["状态"] for i in doc["commitments"]).items()))
        ledger_summary = {
            "exists": True, "path": str(ledger_path),
            "version": int(doc.get("meta", {}).get("version", 0)),
            "fingerprint": doc.get("meta", {}).get("fingerprint", ""),
            "fingerprint_ok": bool(doc.get("meta", {}).get("fingerprint")),
            "count": len(doc["commitments"]), "by_status": by_status,
            "batches": len(doc.get("batches") or []),
            "batches_open": [b.get("batch_id")
                             for b in (doc.get("batches") or [])
                             if isinstance(b, dict)
                             and b.get("状态") != "已收口"],
            "note": ledger_note,
        }
        # 队列断档（2026-12-19 教训程序化）：目标未完成却无在跑无待派
        # 无登记真在跑、且无其他唤醒动作时，旧口径判无事跳过，批次
        # 交完就断档等用户追问。现唤醒生成储备：至少一批待派入账。
        unfinished = [i for i in doc["commitments"]
                      if i["状态"] != "完成" and not el.is_paused(i)]
        # 可派储备只数真能派的（稳定收口7 条件1）：与 refill-plan
        # 同一预检真口径（family/quota precheck、依赖/写锁/审查
        # 容量/claim/暂停/待批准/kill/单日上限，Rust refill-check
        # 单判定），quota 事实与 refill 同源（quota-live/seat
        # bindings，默认同路径、--quota-live/--seat-bindings 可覆）；
        # 读不到/stale fail-closed dispatchable=0 明标不造绿。
        # 探针只读：reserve_assessment 只吃已读 doc+只读 quota
        # 事实，不写账本/投影/登记、不发包。
        # 盲区二：储备只认有账在跑（登记新鲜且账本在跑对应）；
        # 无账在跑单独明标，不得压 reserve_needed=false。
        _counted_ids, _unledgered_ids = el.ledger_running_worker_ids(
            doc, list(workers_by_id.values()), now, HEARTBEAT_TTL_SEC)
        _reserve = el.reserve_assessment(
            doc, len(_counted_ids), now, kill_on=kill_on,
            quota_live=quota_live, seat_bindings=seat_bindings,
            review_capacity=review_capacity,
            daily_spawn_limit=daily_spawn_limit,
            unledgered_running_ids=_unledgered_ids)
        # actions 与 queue 同口径（指南v3硬差距1 假进展修复）：
        # 先算同一 refill 预检，再分类——待派只有在 dispatchable
        # 集合内才标待派可领 wake=true，预检不过（家族/额度/
        # quota 缺失或 stale/依赖/写锁/审查容量/kill/单日上限/
        # fail-closed）标待派受阻 wake=false 并点名挡因。
        _dispatchable = set(_reserve["dispatchable_ids"])
        # skipped reason 已在 reserve_assessment 组装时点名真因
        # （refill_quota_full 且非 dispatchable 的 kill/单日已满
        # 同步点名，单一文案源 _refill_skip_reason），探针不再
        # 二次改写，actions 与 queue.skipped 逐字一致。
        _skipped_by_id = {_e["id"]: _e for _e in _reserve["skipped"]}
        actions = classify(doc, workers_by_id, kill_on, now,
                           dispatchable_ids=_dispatchable,
                           precheck_skipped=_skipped_by_id,
                           daily_left=_reserve.get("daily_left"))
        # 指南落地4：探针覆盖监督心跳——与 reconcile 共用
        # el.batch_supervisor_alerts 同一判定（不双判），逐批
        # wake=true 生成处置动作；心跳新鲜不生成进展动作（不造
        # 假进展），业务阻塞与监督失联文案在 detail 分开。
        for ba in el.batch_supervisor_alerts(
                doc, workers_by_id, now, HEARTBEAT_TTL_SEC):
            actions.append({
                "category": "监督报警", "id": ba.get("id"), "wake": True,
                "next": ("按 detail 处置：催办监督/补登记/安排接替人"
                         " supervisor-handover 先对账接替，处置写回"
                         "账本同一批次记录；不私下派活、不另立队列"),
                "reason": f"[{ba.get('type')}] {ba.get('detail')}"})
        for alarm in (relay_alarm, workers_alarm):
            if alarm:
                actions.append({"category": "报警", "id": None, "wake": True,
                                "next": "先修复投影/登记供给再处置账本动作，"
                                        "账本为唯一真相",
                                "reason": alarm})
        if kill_on:
            actions.append({"category": "报警", "id": None, "wake": True,
                            "next": "人工确认后删 kill switch 文件才恢复派发",
                            "reason": f"kill switch 生效（{kill_path} 存在）：只告警不派"})
        queue = {
            "target_reserve_batches": RESERVE_TARGET,
            "ledger_running": sum(1 for i in doc["commitments"]
                                  if i["状态"] == "在跑"
                                  and not el.is_paused(i)),
            "ledger_pending": sum(1 for i in doc["commitments"]
                                  if i["状态"] == "待派"
                                  and not el.is_paused(i)
                                  and not i.get("待批准")),
            "workers_running": workers.get("running_count", 0),
            "ledger_running_worker_ids": _counted_ids,
            "unfinished_ids": [i["id"] for i in unfinished],
            **_reserve,
            "reserve_note": ("dispatchable_pool_count 为 refill 预检"
                             "真可派（recommend+仅名额已满类，额度/依赖/"
                             "锁/审查容量/claim/暂停/待批准/kill/单日上限"
                             "挡不算）；储备只认有账在跑"
                             "（ledger_running_counted=登记新鲜且账本"
                             "在跑对应路数），无账在跑见 "
                             "unledgered_running_ids 单独明标不计入；"
                             "挡因逐条见 queue.skipped，"
                             "quota 读不到/stale fail-closed 不造绿；"
                             "reserve_needed 且待派被额度挡时 "
                             "queue.non_glm_reserve_candidates 给不依赖 "
                             "GLM 子项候选建议-only（真相源+quota 真读，"
                             "读不到/stale fail-closed 明标不可生成，"
                             "不自动入账/派发、不计 GLM 编码路数）"),
        }
        # reserve_needed 只表达储备事实，不随其他唤醒动作置 false
        # （刑部条件 C2，与 refill-plan 同口径）：只认有账在跑
        # （登记新鲜且账本在跑对应），在跑无心跳不算、无账在跑
        # 不算且单独明标；唯一未完成是未知时先 adjudicate、
        # 不生成储备（与未知禁止 refill 重派口径一致）。判定走
        # glm_queue_reserve 单判定，输入为真预检可派数。
        only_unknown = bool(unfinished) and all(
            i["状态"] == "未知" for i in unfinished)
        _assess = assess_from_counts(
            len(unfinished), only_unknown,
            queue["ledger_pending"], queue["ledger_running_counted"],
            dispatchable_pool_count=_reserve["dispatchable_pool_count"],
            nominal_pool_count=_reserve["nominal_pool_count"],
        )
        queue["reserve_needed"] = _assess["reserve_needed"]
        queue["reserve_blocked"] = _assess["reserve_blocked"]
        # MiniMax编码4：isolated queue_plan 同 counts 交叉核对
        # （附加字段，不改上面既有判定与 wake 口径）。
        queue["isolated_queue_plan"] = _isolated_queue_crosscheck(
            unfinished, now, _reserve["dispatchable_pool_count"],
            _reserve["nominal_pool_count"],
            queue["ledger_running_counted"],
            queue["reserve_needed"], queue["reserve_blocked"],
            only_unknown)
        # DeepSeek编码4：reserve_status 同 counts 交叉核对（附加字段）。
        queue["deepseek_reserve"] = _deepseek_reserve_crosscheck(
            len(unfinished), _reserve["dispatchable_pool_count"],
            _reserve["nominal_pool_count"],
            queue["ledger_running_counted"],
            queue["reserve_needed"], queue["reserve_blocked"],
            only_unknown)
        if queue["reserve_needed"] and not any(a["wake"] for a in actions):
            detail = "、".join(f"{i['id']}({i['状态']})" for i in unfinished)
            actions.append({
                "category": "队列断档", "id": None, "wake": True,
                "queue": queue,
                "next": ("生成补位储备（本轮内做完，不等下一轮）："
                         "①先核 workers 登记/会话/落盘，真有未登记在跑"
                         "先补登记入账、不重复生成；②确认无人后先看 "
                         "queue.non_glm_reserve_candidates 程序化候选"
                         "（待派被额度挡时基于 seat-bindings 真相源+"
                         "quota-live 真读给不依赖 GLM 子项建议-only，"
                         "fail-closed/不可拆逐条明标，不自动入账/派发、"
                         "不计 GLM 编码路数），再从未完成"
                         "条目的下一动作/阻塞原因拆出可做子项，按任务书"
                         "四要素落文件、execution_loop add 入账至少一批"
                         "待派（储备下限 1 批；全部卡外部条件也要拆可做"
                         "部分或更新阻塞原因+巡检时间并报绽一次，不许"
                         "静默）；③新待派同轮走 claim→dispatch-prepare→"
                         "登记→迁在跑真派发；④跑 refill-plan --target 4 "
                         "复核 reserve_needed=false 后收尾"),
                "reason": (f"目标未完成（{detail}）但无有账在跑、"
                           "无可派储备（"
                           + (f"名义待派池 {queue['nominal_pool_count']} "
                              "条全被挡" if queue["reserve_blocked"]
                              else "待派池空")
                           + "，refill 预检真口径、挡因见 queue.skipped）"
                           + (f"；无账在跑 "
                              f"{queue['unledgered_running_count']} 路"
                              f"（{'、'.join(queue['unledgered_running_ids'])}）"
                              "不计入储备，须先补账或收工对账"
                              if queue["unledgered_running_count"] else "")
                           + "：队列储备为零，批次"
                           "完成未自动补位即断档，禁止判无事跳过"),
            })
        actions.sort(key=lambda a: (CATEGORY_ORDER.get(a["category"], 99),
                                    str(a.get("id") or "")))
    wake = any(a["wake"] for a in actions)
    return {
        "schema": "succession-probe/v1",
        "at": el.fmt_time(now),
        "mode": "read-only-no-agent",
        "verdict": "有动作待处置" if wake else "无事跳过",
        "wake_agent": wake,
        "ledger": ledger_summary,
        "relay": relay,
        "workers": workers,
        "queue": queue,
        "kill_switch_on": kill_on,
        "summary": dict(sorted(Counter(a["category"] for a in actions).items())),
        "actions": actions,
        "notes": [
            "只读探针：不写账本/投影/登记、不发包；仅追加自有留痕 "
            "succession-probe.jsonl 并引用前轮（--no-trace 纯只读、"
            "同一输入同一时刻两轮逐字节一致）",
            "待派可领与 queue 同一 refill 预检口径（家族/额度全过才标、"
            "quota 读不到/stale fail-closed 受阻不唤醒）；dispatch-prepare "
            "的注入/闸门不过仍标阻塞，探针不冒充可 spawn",
            "未证实：无人值守真两轮、宿主 spawn 直连、目标唤醒登记；"
            "宿主 cron 现为 mode=task，no-agent 预检未接通前探针只能省后续动作",
        ],
    }


def read_prev_trace(trace_path):
    """读留痕最后一行作前轮引用。返回 (prev 摘要或 None, 说明)。
    留痕缺失=首轮；尾行损坏不崩探针，明标后照常追加新行。"""
    path = Path(trace_path)
    if not path.exists():
        return None, "无前轮留痕（首轮或留痕被清）"
    try:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines()
                 if ln.strip()]
    except Exception as e:
        return None, f"留痕不可读（{type(e).__name__}: {e}），本轮 prev 置空"
    if not lines:
        return None, "留痕文件为空（首轮）"
    try:
        last = json.loads(lines[-1])
        if not isinstance(last, dict):
            raise ValueError("尾行不是对象")
    except Exception as e:
        return None, f"留痕尾行损坏（{e}），本轮 prev 置空、照常追加"
    return {
        "seq": last.get("seq"), "at": last.get("at"),
        "caller": last.get("caller"), "exit_code": last.get("exit_code"),
        "verdict": last.get("verdict"),
        "ledger_version": (last.get("ledger") or {}).get("version"),
    }, ""


def append_trace(trace_path, out, exit_code, caller, prev):
    """追加一行留痕（flock 防并发交错）。失败抛异常由调用方报警，
    不改探针 exit 口径。返回本轮 seq。"""
    path = Path(trace_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    seq = (prev.get("seq") + 1) if prev and isinstance(
        prev.get("seq"), int) else 1
    ledger = out.get("ledger") or {}
    record = {
        "schema": "succession-probe-trace/v1",
        "seq": seq, "at": out.get("at"), "caller": caller,
        "exit_code": exit_code, "verdict": out.get("verdict"),
        "wake_agent": out.get("wake_agent"),
        "ledger": {"exists": ledger.get("exists"),
                   "version": ledger.get("version"),
                   "fingerprint": ledger.get("fingerprint"),
                   "count": ledger.get("count"),
                   "by_status": ledger.get("by_status")},
        "relay": {"at": (out.get("relay") or {}).get("at"),
                  "goal_wakeup": (out.get("relay") or {}).get("goal_wakeup"),
                  "ok": (out.get("relay") or {}).get("ok")},
        "summary": out.get("summary") or {},
        "queue": out.get("queue"),
        "actions": [{"id": a.get("id"), "category": a.get("category"),
                     "wake": a.get("wake")}
                    for a in out.get("actions") or []],
        "alarm": out.get("alarm"),
        "prev": prev,
    }
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(line)
        f.flush()
    return seq


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="接班回路确定性探针：只读账本+relay投影+workers心跳，"
                    "输出下一步动作 JSON；exit 0 无事跳过/1 有动作/2 坏账本报警")
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    ap.add_argument("--relay-status", default=str(DEFAULT_RELAY))
    ap.add_argument("--workers", default=str(DEFAULT_WORKERS))
    ap.add_argument("--now", default=None,
                    help="ISO 时刻覆写（隔离测试用，缺省真时钟 Asia/Shanghai）")
    ap.add_argument("--relay-max-age-min", type=float, default=RELAY_MAX_AGE_MIN)
    ap.add_argument("--trace", default=None,
                    help="留痕 jsonl 路径（缺省账本同目录 succession-probe.jsonl）")
    ap.add_argument("--no-trace", action="store_true",
                    help="关留痕：纯只读，同一输入同一时刻两轮逐字节一致")
    ap.add_argument("--quota-live", default=None,
                    help="额度真读文件（缺省 backend/data/quota-live.json，"
                         "与 refill-plan 同源）")
    ap.add_argument("--seat-bindings", default=None,
                    help="席位绑定真相源（缺省 backend/data/"
                         "seat-bindings.json，与 refill-plan 同源）")
    ap.add_argument("--review-capacity", type=int, default=3,
                    help="储备预检审查容量（与 refill-plan 同口径）")
    ap.add_argument("--daily-spawn-limit", type=int, default=50,
                    help="储备预检单日上限（与 refill-plan 同口径）")
    ap.add_argument("--caller", default="manual",
                    help="调用方标记写入留痕（cron 第6步应传 watchdog-cron，"
                         "手动跑默认 manual，不冒充无人触发）")
    args = ap.parse_args(argv)
    now = el.now_dt(args.now)
    trace_path = None if args.no_trace else (
        Path(args.trace) if args.trace
        else Path(args.ledger).expanduser().parent / "succession-probe.jsonl")
    prev, prev_note = (read_prev_trace(trace_path) if trace_path
                       else (None, "--no-trace 纯只读，未读留痕"))
    try:
        out = probe(args.ledger, args.relay_status, args.workers, now,
                    args.relay_max_age_min, quota_live=args.quota_live,
                    seat_bindings=args.seat_bindings,
                    review_capacity=args.review_capacity,
                    daily_spawn_limit=args.daily_spawn_limit)
        exit_code = 1 if out["wake_agent"] else 0
    except ProbeCorrupt as e:
        out = {
            "schema": "succession-probe/v1", "at": el.fmt_time(now),
            "mode": "read-only-no-agent", "verdict": "坏账本报警",
            "wake_agent": True, "alarm": str(e), "actions": [],
            "notes": ["禁止按残缺账本派发；人工对账后修复，探针不写备份不静默覆盖"],
        }
        exit_code = 2
    out["caller"] = args.caller
    out["prev_trace"] = prev
    if prev_note:
        out["prev_trace_note"] = prev_note
    if trace_path:
        try:
            out["trace"] = {"path": str(trace_path),
                            "seq": append_trace(trace_path, out, exit_code,
                                                args.caller, prev)}
        except Exception as e:  # 留痕失败大声报警但不改派发判定
            out["trace"] = {"path": str(trace_path), "error": str(e)}
            print(f"!!! 接班探针留痕写入失败（判定不变）：{e}",
                  file=sys.stderr)
    print(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True))
    if exit_code == 2:
        print(f"!!! 接班探针报警：{out['alarm']}", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
