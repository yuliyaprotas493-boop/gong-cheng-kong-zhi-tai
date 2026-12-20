#!/usr/bin/env python3
"""supervisor_liveness.py — 监督存活判定（工部 2026-12-19，确定性零模型只读）。

规格（绽 2026-12-19 Feed）：监督只认智能体实际动作记录，完全不看
自报状态文字；一直报告在干却什么都没改、超过按同类历史安静间隔
算出的时限，判疑似卡死。

实际动作事件只认三类（系统留痕，不是自报）：
  1. workers 登记 startedAt / finishedAt（系统登记动作）；
  2. 账本成员证据路径文件的 mtime（真落盘才动）；
  3. 账本成员「更新时间」（状态迁移/字段更新留痕）。
明确不认：
  - heartbeatAt 新鲜度（心跳新鲜不救：能发心跳只证进程/会话在，
    不证在干活）；
  - 任务/状态自报文字（task、目标、下一动作、核验 detail 里写
    「在干/已开工」一律不作进展证据）。账本「状态」只用于判定
    适用范围（在跑/封驳返工才判卡死；待审等审查、阻塞已声明、
    待派未开工的静默由既有超巡检/状态错位报警管，不在此重复），
    不作进展证据——状态写「在跑」本身不救任何人。

历史基线代理口径（诚实明标，不冒充真动作间隔）：
  workers 登记只有 startedAt/finishedAt 两个端点，没有逐动作
  时间线，算不出真「动作间隔/安静间隔」分布。本模块用已 finished
  同 fn（部门）工人的总时长（finishedAt-startedAt）分布作代理：
  典型同类活全程多久干完，静默超过这个量级仍无任何可观测动作，
  即疑似卡死。局限：①总时长含等待/审查/忘 finish 的尾巴，
  不是安静间隔，p90 会被长尾抬高（钳制上限兜底）；②历史工人
  中途可能有大量未登记动作，其总时长不代表它曾静默这么久，
  代理阈值偏宽松，漏报慢卡死；③fn 只是粗分类，同 fn 内任务
  量级差异大；④证据 mtime 只覆盖账本登记的那条证据路径，
  在别处落盘未登记证据的真进展看不见（误报靠监督核实处置，
  报警文案只称「疑似」）；⑤账本「更新时间」是条目级字段
  （非账本文件全局 mtime），但监督/统筹更新该条目也会刷新它，
  可能掩盖成员静默——规格指定认此留痕，监督核验时须看迁移
  留痕是谁动的。阈值 = 历史总时长 p90，钳制
  [600, 3600] 秒（下限对齐监督 10 分钟核验周期，防短任务分布
  把阈值压到误报区；上限防长尾许可一小时以上静默）。同 fn
  finished 样本 <20 时不用历史，默认阈值 1800 秒并明标
  baseline=insufficient。时长为负或 >24h 的登记（忘 finish/
  时钟坏）不入基线样本。

判定：quiet_sec = now - last_action（最近实际动作）。
  quiet_sec > threshold  -> suspected_stuck（恰等阈值不报，
  与既有心跳/核验过期「恰 ttl 不报」同口径）；
  quiet_sec <= threshold -> ok；
  三类实际动作证据全缺失/全不可解析/全在未来（超 60 秒容差）
  -> unknown（不判 ok 不判卡死，缺口由既有无登记/成员不存在
  报警点名）。注意：证据路径未落盘/文件不存在本身不判
  unknown——什么都没改正是要抓的情形，未落盘不能免检；
  只有连 startedAt/更新时间都没有时才无从判定。
  finished 短路判 ok 仅当全部成员 worker 均已 finished
  （finishedAt 可解析且不超未来容差、登记 id 无缺失），且账本
  更新时间与证据 mtime 均不晚于最晚 finishedAt+60 秒容差：
  收工是实际动作终点，之后无新动作的静默不是卡死（账本状态
  未跟上由既有状态错位报警管）。任一 worker 未 finished，或
  finished 后更新时间/证据又推进（迁回在跑/封驳返工后长期无
  动作），不短路，按 quiet/阈值正常判，finishedAt 仍作实际
  动作事件入列——旧 finished 不得掩盖其余 worker 真卡死
  （刑部审条件1，2026-12-19 返工）。账本状态不在
  在跑/封驳返工（含空状态）一律 applicable=False、
  verdict=unknown 并在 notes 点名状态值：空状态是账本畸形，
  归既有状态错位报警，不由存活判定冒充在跑点名（刑部审
  条件2，取与规格一致口径，非 fail-closed）。

本模块只读：不写账本/登记表/证据，不发包，不调模型。
免费池8（2026-12-19，刑部conditional返工后待复核）：CLI --json 每行附加 display 显示
字段（member_id_masked/quiet_text/threshold_text/
quiet_of_threshold_percent/quiet_of_threshold_text/
threshold_clamped_sec），由 freepool_utils 余五函数
mask_middle/fmt_dur/clamp_percent/pct_text/clamp_int 在判定完成后
lazy import 计算（判定链 execution_loop 导入本模块不受工具库
耦合）；display 只供人读、不回喂判定，计算异常（含工具库
import/计算抛 SystemExit，不捕 KeyboardInterrupt）明标 display_error
且不改 verdict/exit，文本模式逐字不变。
免费池10（2026-12-20，刑部conditional返工待复核）：display 新增
quiet_over_threshold_multiple=quiet/threshold 原始倍数（不钳制，
round 2 位；quiet/threshold 非数值/bool/非有限、threshold<=0，
或商非有限/溢出（如 1e308/1e-308、超大 int 10**400）时
percent 与 multiple 均 None，不抛错、不出 JSON Infinity），
补 percent 钳 100 不显超额倍数的残余；仍只供人读、
不回喂判定，assess_member 与文本模式不变。
免费池16（2026-12-20，施工待刑部独立审）：①ratio 有限极大
（如 1e308）时 ratio*100 溢出 inf 致 percent=None 与 multiple
并列，改 ratio>=1 直接 percent=100（与 clamp 语义等价，正常
输出不变）；②账本 member_id 含孤代理字符（JSON \\ud800 转义）
致 CLI 文本/--json 整行打印抛 UnicodeEncodeError，打印边界
递归替换 U+FFFD（判定/比较/存储仍用原串，verdict/exit 不变）。
免费池17（2026-12-20，施工待刑部独立审）：承免费池16残余，
_display_fields 直调时 member_id_masked 等文本字段仍可含孤代理，
改在其出口对返回 dict 递归替换 U+FFFD（复用打印边界同一函数）；
判定/verdict/exit 不变，无孤代理时正常输出逐字不变。
免费池18（2026-12-20，施工待刑部独立审）：账本证据路径含 NUL
字节（JSON \\u0000 转义）时 Path.stat() 抛 ValueError（非
OSError）原漏捕，CLI 文本/--json 整批 traceback 且 exit1 冒充
疑似卡死；_evidence_mtime 改捕 (OSError, ValueError) 回 None，
走既有证据缺失口径（evidence_missing 明标、不免检、其余实际
动作照判），正常路径输出逐字不变。
免费池19（2026-12-20，施工待刑部独立审）：账本/登记极端时刻
（如更新时间 9999-12-31T23:00:00+00:00、0001-01-01T00:00:00+14:00）
parse_time 可解析，但 fmt_time 换算 +08 越界抛 OverflowError，
CLI 文本/--json 整批 traceback 且 exit1 冒充疑似卡死；fmt_time
改捕 OverflowError 回原时区 isoformat（只影响展示串，判定/比较
仍用原 datetime，未来时刻照旧不参与判定、极端过去动作照判），
正常时刻输出逐字不变。
免费池20（2026-12-20，施工待刑部独立审）：证据文件 mtime
年≥10000（或早于公元1年）时 datetime.fromtimestamp 抛
ValueError（平台不同亦可 OverflowError/OSError）原漏捕，CLI
文本/--json 整批 traceback 且 exit1 冒充疑似卡死；
_evidence_mtime 改捕三类回 None，走既有证据缺失口径
（evidence_missing 明标、不免检、其余实际动作照判），
正常 mtime 输出逐字不变。
免费池21（2026-12-20，施工待刑部独立审）：畸形账本形状
doc=[]/null 等假值原被 (doc or {}) 吞成空账本、batches=
{}/"x"/[123] 原遍历跳过，CLI rc0 报「无进行中批次」假绿；
doc="x"/123 原 AttributeError traceback exit1 冒充疑似卡死。
CLI 加载入口加 _validate_ledger_shape 容器形状校验（顶层须
dict、commitments/batches 若存在须 list 且元素须 dict、批次
成员承诺ids 若存在且非 None 须 list；缺键仍按空处理），畸形
抛 ValueError 走既有读文件错误口径 exit2 明标、不进判定，
正常空 batches 与正常批次输出逐字不变，阈值/verdict 不变。
免费池21返工（刑部conditional，待复核）：同层补 commitments[i]
.id 若存在须 str（缺 id 保留 unknown）、成员承诺ids 元素须
str，嵌套 list 不可哈希 traceback 与数字 id 未明标同走 exit2。
用法：
  python3 scripts/supervisor_liveness.py --selftest
  python3 scripts/supervisor_liveness.py [--ledger 路径]
      [--workers 路径] [--now ISO] [--member 承诺id] [--json]
  缺省读真账本进行中批次成员逐个判定；无进行中批次明标。
退出码：0 无疑似卡死；1 有疑似卡死；2 用法/读文件错误。
"""
import argparse
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_LEDGER = REPO / "backend" / "data" / "commitments.json"
DEFAULT_WORKERS = REPO / "backend" / "data" / "workers-live.json"

MIN_SAMPLES = 20            # 同 fn finished 样本下限，不足用默认阈值
DEFAULT_THRESHOLD_SEC = 1800
THRESHOLD_FLOOR_SEC = 600
THRESHOLD_CEIL_SEC = 3600
BASELINE_QUANTILE = 0.90
MAX_BASELINE_DURATION_SEC = 24 * 3600
FUTURE_TOLERANCE_SEC = 60
JUDGED_STATUSES = ("在跑", "封驳返工")


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Asia/Shanghai")
    except Exception:
        return timezone(timedelta(hours=8))


def parse_time(s):
    """ISO 时刻/日期 -> aware datetime；解析不了返回 None。无时区按 +08。
    与 execution_loop.parse_time 同口径（本模块独立不反向依赖）。"""
    if not s:
        return None
    s = str(s).strip()
    try:
        if len(s) == 10:
            return datetime.fromisoformat(s).replace(tzinfo=_tz())
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=_tz())
    except ValueError:
        return None


def fmt_time(dt):
    try:
        return dt.astimezone(_tz()).isoformat(timespec="seconds")
    except OverflowError:
        # 免费池19：极端时刻（9999 年末 +00 / 0001 年初 +14 等）
        # 换算 +08 越界，原抛 OverflowError 整批 traceback exit1
        # 冒充卡死；回原时区 isoformat 只降展示口径，判定不变
        return dt.isoformat(timespec="seconds")


def quantile(sorted_vals, q):
    """线性插值分位数（inclusive 口径），sorted_vals 非空升序。"""
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def baseline_for(fn, workers):
    """同 fn 已 finished 工人总时长 p90 -> 阈值（代理口径见模块头）。

    返回 {fn, baseline: history_p90|insufficient, sample_count,
    p90_sec（样本不足为 None）, threshold_sec, clamped}。"""
    durations = []
    for w in workers or []:
        if not isinstance(w, dict) or w.get("fn") != fn:
            continue
        start, fin = parse_time(w.get("startedAt")), \
            parse_time(w.get("finishedAt"))
        if start is None or fin is None:
            continue
        dur = (fin - start).total_seconds()
        if 0 <= dur <= MAX_BASELINE_DURATION_SEC:
            durations.append(dur)
    durations.sort()
    if len(durations) < MIN_SAMPLES:
        return {"fn": fn, "baseline": "insufficient",
                "sample_count": len(durations), "p90_sec": None,
                "threshold_sec": DEFAULT_THRESHOLD_SEC, "clamped": False}
    p90 = quantile(durations, BASELINE_QUANTILE)
    threshold = int(round(min(max(p90, THRESHOLD_FLOOR_SEC),
                              THRESHOLD_CEIL_SEC)))
    return {"fn": fn, "baseline": "history_p90",
            "sample_count": len(durations),
            "p90_sec": int(round(p90)), "threshold_sec": threshold,
            "clamped": threshold != int(round(p90))}


def worker_ids_of(item):
    raw = (item or {}).get("登记id") or (item or {}).get("id")
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    return [str(raw)] if raw else []


def _fn_of(item, member_workers):
    for w in member_workers:
        if w.get("fn"):
            return str(w["fn"])
    owner = str((item or {}).get("负责席") or "").strip()
    # 负责席形如「工部一席/刑部」：剥席位后缀对齐 workers fn 粗分类
    owner = re.sub(r"(一席|二席|席)$", "", owner)
    return owner


def _evidence_paths(item):
    raw = str((item or {}).get("证据路径") or "").strip()
    if not raw:
        return []
    return [p.strip().strip("\"'") for p in re.split(r"[;；\n]", raw)
            if p.strip()]


def _evidence_mtime(path_str):
    """证据路径 -> mtime datetime 或 None。相对路径依次按仓根、
    workspace 根、当前目录解析（账本实存形：绝对、../frontend-…、
    frontend-… 均有）。只 stat 不读内容。"""
    p = Path(path_str).expanduser()
    candidates = [p] if p.is_absolute() else [
        REPO / p, Path.home() / "workspace" / p, Path.cwd() / p]
    for cand in candidates:
        try:
            st = cand.stat()
        except (OSError, ValueError):
            # 免费池18：含 NUL 字节路径 stat 抛 ValueError
            # （embedded null byte，非 OSError），原漏捕整批
            # traceback exit1 冒充卡死；与不存在同口径回 None
            continue
        try:
            return datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            # 免费池20：mtime 年≥10000/早于公元1年 fromtimestamp
            # 抛 ValueError（平台不同亦可 OverflowError/OSError），
            # 原漏捕整批 traceback exit1 冒充卡死；时刻不可表示
            # 与不可解析同口径回 None 走证据缺失，不钳制造假时刻
            return None
    return None


def assess_member(item, workers_by_id, all_workers, now):
    """单成员存活判定（核心函数，reconcile/探针经
    batch_supervisor_alerts 共用，不双判）。

    item: 账本承诺 dict 或 None；workers_by_id: 登记表 id->worker；
    all_workers: 全部登记列表（算历史基线）；now: aware datetime。
    返回 {member_id, worker_ids, fn, last_action, last_action_source,
    quiet_sec, threshold_sec, baseline, baseline_samples,
    baseline_p90_sec, verdict, applicable, evidence_missing,
    heartbeat_at（仅回显供文案点名，不参与判定）, notes[]}。"""
    workers_by_id = workers_by_id or {}
    notes = []
    if not isinstance(item, dict):
        return {"member_id": None, "worker_ids": [], "fn": "",
                "last_action": None, "last_action_source": None,
                "quiet_sec": None, "threshold_sec": DEFAULT_THRESHOLD_SEC,
                "baseline": "insufficient", "baseline_samples": 0,
                "baseline_p90_sec": None, "verdict": "unknown",
                "applicable": False, "evidence_missing": True,
                "heartbeat_at": None,
                "notes": ["成员承诺不在账本，无实际动作证据可判"]}
    wids = worker_ids_of(item)
    member_workers = [workers_by_id[w] for w in wids
                      if isinstance(workers_by_id.get(w), dict)]
    fn = _fn_of(item, member_workers)
    base = baseline_for(fn, all_workers)
    heartbeat_at = None
    for w in member_workers:
        if w.get("heartbeatAt"):
            heartbeat_at = str(w["heartbeatAt"])
            break

    # 实际动作事件：只认三类系统留痕，heartbeatAt/自报文字不入列
    events = []          # (datetime, source)
    finished_ats = []    # 不超未来容差的 finishedAt（短路判定用）
    for w in member_workers:
        start = parse_time(w.get("startedAt"))
        if start is not None:
            events.append((start, f"workers startedAt（{w.get('id')}）"))
        fin = parse_time(w.get("finishedAt"))
        if fin is not None:
            events.append((fin, f"workers finishedAt（{w.get('id')}）"))
            if (fin - now).total_seconds() <= FUTURE_TOLERANCE_SEC:
                finished_ats.append(fin)
    evidence_missing = False
    evidence_mtimes = []
    paths = _evidence_paths(item)
    if not paths:
        evidence_missing = True
        notes.append("证据路径未登记/未落盘（不免检，按其余实际动作判）")
    for path_str in paths:
        mtime = _evidence_mtime(path_str)
        if mtime is None:
            evidence_missing = True
            notes.append(f"证据文件不存在或不可 stat：{path_str}"
                         "（不免检，按其余实际动作判）")
        else:
            evidence_mtimes.append(mtime)
            events.append((mtime, f"证据文件 mtime（{path_str}）"))
    updated = parse_time(item.get("更新时间"))
    if updated is not None:
        events.append((updated, "账本更新时间（状态迁移留痕）"))
    # finished 短路（刑部审条件1）：全部登记 worker 均已 finished
    # （登记 id 缺失/任一未 finished/未来 finished 均不算），且
    # 更新时间与证据 mtime 无晚于最晚 finishedAt+60 秒者。
    all_finished = bool(wids) and len(member_workers) == len(wids) \
        and len(finished_ats) == len(member_workers)
    latest_finished = max(finished_ats) if all_finished else None
    later_actions = []
    if latest_finished is not None:
        deadline = latest_finished + timedelta(
            seconds=FUTURE_TOLERANCE_SEC)
        later_actions = [t for t in evidence_mtimes
                         + ([updated] if updated is not None else [])
                         if t > deadline]
    finished_shortcut = all_finished and not later_actions

    usable = [(t, s) for t, s in events
              if (t - now).total_seconds() <= FUTURE_TOLERANCE_SEC]
    future = [(t, s) for t, s in events
              if (t - now).total_seconds() > FUTURE_TOLERANCE_SEC]
    if future:
        notes.append("未来时刻实际动作不参与判定（时钟漂移/手填）："
                     + "、".join(f"{s}={fmt_time(t)}" for t, s in future))
    result = {"member_id": item.get("id"), "worker_ids": wids, "fn": fn,
              "last_action": None, "last_action_source": None,
              "quiet_sec": None,
              "threshold_sec": base["threshold_sec"],
              "baseline": base["baseline"],
              "baseline_samples": base["sample_count"],
              "baseline_p90_sec": base["p90_sec"],
              "verdict": "unknown", "applicable": True,
              "evidence_missing": evidence_missing,
              "heartbeat_at": heartbeat_at, "notes": notes}
    status = str(item.get("状态") or "").strip()
    if not usable:
        if status not in JUDGED_STATUSES:
            result["applicable"] = False
            notes.append(f"账本状态={status!r} 非在跑/封驳返工（含空状态），"
                         "本判定不适用")
        notes.append("三类实际动作证据全缺失/不可解析/在未来，判 unknown"
                     "（不判 ok 不判卡死）")
        return result
    last_t, last_src = max(usable, key=lambda e: e[0])
    quiet = max(0, int((now - last_t).total_seconds()))
    result.update({"last_action": fmt_time(last_t),
                   "last_action_source": last_src, "quiet_sec": quiet})
    if finished_shortcut:
        result["verdict"] = "ok"
        notes.append("全部成员 worker 已 finished 且其后无更新/证据动作，"
                     "收工后静默不判卡死")
        return result
    if finished_ats:
        # 有 finished 但不短路：点名原因，防旧 finished 掩盖真卡死
        if not all_finished:
            notes.append("部分成员 worker 已 finished 但未全员 finished"
                         "（或登记缺失），不短路，按 quiet/阈值判")
        elif later_actions:
            notes.append("全部 finished 后更新时间/证据 mtime 又推进"
                         f"（最晚 finishedAt={fmt_time(latest_finished)}"
                         "+60 秒后仍有动作），不短路，按 quiet/阈值判")
    if status not in JUDGED_STATUSES:
        result["applicable"] = False
        notes.append(f"账本状态={status!r} 非在跑/封驳返工（含空状态），"
                     "本判定不适用"
                     "（静默由既有超巡检/状态错位报警管；状态只作"
                     "适用范围，不作进展证据）")
        return result
    result["verdict"] = ("suspected_stuck"
                         if quiet > base["threshold_sec"] else "ok")
    return result


def _validate_ledger_shape(doc):
    """免费池21：CLI 加载入口账本容器形状校验（畸形明标不假绿）。

    只认容器形状，不判字段值语义（状态词表等归既有报警）：
    顶层须 dict；commitments/batches 若存在须 list 且元素须
    dict；批次「成员承诺ids」若存在且非 None 须 list（字符串
    原逐字遍历造假成员、数字原 TypeError traceback）。缺键仍
    按空处理，正常 {"batches":[]} 输出逐字不变。畸形抛
    ValueError，由 main 既有读文件错误口径 exit2 明标。
    免费池21返工（刑部conditional，待复核）：同层补用作字典键/
    查找键的 id 元素类型——commitments[i].id 若存在须 str
    （缺 id 保留现行 unknown 口径）、成员承诺ids 元素须 str；
    嵌套 list 原不可哈希 TypeError traceback exit1 冒充卡死、
    数字 id 原 rc0 unknown 未明标形状畸形，现同走 exit2。
    """
    if not isinstance(doc, dict):
        raise ValueError("账本形状不对：顶层应为对象，实为 "
                         f"{type(doc).__name__}")
    for key in ("commitments", "batches"):
        if key not in doc:
            continue
        val = doc[key]
        if not isinstance(val, list):
            raise ValueError(f"账本形状不对：{key} 应为数组，实为 "
                             f"{type(val).__name__}")
        for i, item in enumerate(val):
            if not isinstance(item, dict):
                raise ValueError(f"账本形状不对：{key}[{i}] 应为对象，"
                                 f"实为 {type(item).__name__}")
    for i, item in enumerate(doc.get("commitments") or []):
        if "id" in item and not isinstance(item["id"], str):
            raise ValueError("账本形状不对："
                             f"commitments[{i}].id 应为字符串，"
                             f"实为 {type(item['id']).__name__}")
    for i, batch in enumerate(doc.get("batches") or []):
        ids = batch.get("成员承诺ids")
        if ids is not None and not isinstance(ids, list):
            raise ValueError("账本形状不对："
                             f"batches[{i}].成员承诺ids 应为数组，"
                             f"实为 {type(ids).__name__}")
        for j, cid in enumerate(ids or []):
            if not isinstance(cid, str):
                raise ValueError(
                    "账本形状不对："
                    f"batches[{i}].成员承诺ids[{j}] 应为字符串，"
                    f"实为 {type(cid).__name__}")


def assess_batch_members(doc, workers_by_id, now):
    """账本全部进行中批次成员判定：[{batch_id, **assess_member}]。
    已收口/监督中断批次不判（监督中断已有专报警，恢复进行中后
    再判成员存活）。"""
    all_workers = list((workers_by_id or {}).values())
    by_cid = {i.get("id"): i for i in (doc or {}).get("commitments", [])
              if isinstance(i, dict)}
    out = []
    for batch in (doc or {}).get("batches", []) or []:
        if not isinstance(batch, dict) or batch.get("状态") != "进行中":
            continue
        for cid in batch.get("成员承诺ids") or []:
            r = assess_member(by_cid.get(cid), workers_by_id,
                              all_workers, now)
            r["member_id"] = cid
            r["batch_id"] = batch.get("batch_id")
            out.append(r)
    return out


def _display_fields(row):
    """免费池8：CLI --json 附加显示字段（判定完成后算，不回喂判定）。

    lazy import freepool_utils 余五函数：execution_loop 导入本模块
    走判定链，不因工具库缺失/损坏连坐；只有 CLI --json 路径触发。
    quiet/threshold 非数值（bool 除外）或 threshold<=0 时占比为
    None/未知，不除零、不抛错。免费池10 新增（刑部conditional
    返工待复核）quiet_over_threshold_multiple：quiet/threshold
    原始倍数不钳制（round 2 位，超阈值 >1、恰等 1.0、未超 <1），
    与钳 100 的 percent 并列供人读；非数值/bool/非有限、
    threshold<=0，或商非有限/溢出（1e308/1e-308、10**400 等
    超大 int）时 percent 与 multiple 均 None，不抛错。
    threshold_clamped_sec 为阈值钳制
    [600,3600] 后的显示值（生产阈值本就在界内，恒等于
    threshold_sec；合成界外行只钳显示、不改判定阈值）。
    免费池17：出口对返回 dict 递归替换孤代理为 U+FFFD，
    直调本函数亦不漏（原仅 CLI 打印边界收口）；无孤代理
    时逐字不变，数值/None 不受影响。
    """
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    from freepool_utils import (clamp_int, clamp_percent, fmt_dur,
                                mask_middle, pct_text)
    quiet = row.get("quiet_sec")
    threshold = row.get("threshold_sec")
    percent = None
    multiple = None
    try:
        if (isinstance(quiet, (int, float))
                and not isinstance(quiet, bool)
                and isinstance(threshold, (int, float))
                and not isinstance(threshold, bool) and threshold > 0
                and math.isfinite(quiet) and math.isfinite(threshold)):
            ratio = quiet / threshold
            if math.isfinite(ratio):
                # 免费池16：ratio>=1 时 percent 恒钳 100，直接给值
                # 防 ratio*100 溢出 inf 被 clamp_percent 判 None
                # （与 multiple 并列显未知）；ratio<1 路径逐字不变
                percent = 100 if ratio >= 1 else clamp_percent(ratio * 100)
                multiple = round(ratio, 2)
    except (OverflowError, ZeroDivisionError):
        percent = None
        multiple = None
    # 免费池17：出口统一收口孤代理（_sanitize_surrogates 定义于
    # 本文件后段，调用时已加载）；键为固定 ASCII、数值原样透传
    return _sanitize_surrogates({
        "member_id_masked": mask_middle(row.get("member_id"), keep=4),
        "quiet_text": fmt_dur(quiet),
        "threshold_text": fmt_dur(threshold),
        "quiet_of_threshold_percent": percent,
        "quiet_of_threshold_text": pct_text(percent),
        "quiet_over_threshold_multiple": multiple,
        "threshold_clamped_sec": clamp_int(
            threshold, THRESHOLD_FLOOR_SEC, THRESHOLD_CEIL_SEC),
    })


# ---------------------------------------------------------------- 自测
def _selftest():
    ok = True
    count = [0]

    def check(name, cond, extra=""):
        nonlocal ok
        count[0] += 1
        print(f"[自测] {name}: {'PASS' if cond else 'FAIL'}{extra}")
        ok = ok and bool(cond)

    now = datetime(2026, 12, 19, 23, 0, 0, tzinfo=_tz())

    def hist(fn, durations):
        return [{"id": f"h-{fn}-{i}", "fn": fn,
                 "startedAt": fmt_time(now - timedelta(days=1)),
                 "finishedAt": fmt_time(now - timedelta(days=1)
                                        + timedelta(seconds=d))}
                for i, d in enumerate(durations)]

    def member(**kw):
        base = {"id": "M1", "登记id": "w1", "负责席": "工部一席",
                "状态": "在跑", "证据路径": "",
                "更新时间": fmt_time(now - timedelta(hours=3)),
                "目标": "自报在干", "下一动作": "正在施工马上交"}
        base.update(kw)
        return base

    # 历史基线：工部 25 样本总时长全 1200 秒 -> p90=1200 阈值 1200
    workers = hist("工部", [1200] * 25)
    # 1 心跳新鲜但无实际动作超阈值判卡死（startedAt/更新时间均 3h 前）
    w1 = {"id": "w1", "fn": "工部", "task": "正在干活别催",
          "startedAt": fmt_time(now - timedelta(hours=3)),
          "heartbeatAt": fmt_time(now)}
    r = assess_member(member(), {"w1": w1}, workers + [w1], now)
    check("心跳新鲜但无实际动作超阈值判 suspected_stuck",
          r["verdict"] == "suspected_stuck" and r["quiet_sec"] == 3 * 3600
          and r["threshold_sec"] == 1200 and r["baseline"] == "history_p90"
          and r["baseline_samples"] == 25,
          f" r={r}")
    # 2 自报文字不影响判定：改 task/目标/下一动作/状态文字 verdict 不变
    w1b = dict(w1, task="已完成 99% 马上交卷")
    r2 = assess_member(member(目标="进展顺利", 下一动作="收尾中"),
                       {"w1": w1b}, workers + [w1b], now)
    check("自报文字不影响判定",
          r2["verdict"] == r["verdict"]
          and r2["last_action"] == r["last_action"]
          and r2["quiet_sec"] == r["quiet_sec"])
    # 2b 心跳改旧/改新同样不影响
    w1c = dict(w1, heartbeatAt=fmt_time(now - timedelta(days=1)))
    r2b = assess_member(member(), {"w1": w1c}, workers + [w1c], now)
    check("heartbeatAt 新旧不影响判定",
          r2b["verdict"] == "suspected_stuck"
          and r2b["quiet_sec"] == r["quiet_sec"])
    with tempfile.TemporaryDirectory() as td:
        ev = Path(td) / "证据.md"
        ev.write_text("真落盘", encoding="utf-8")
        mtime = now - timedelta(minutes=5)
        os.utime(ev, (mtime.timestamp(), mtime.timestamp()))
        # 3 证据 mtime 新判 ok（其余动作均旧）
        r3 = assess_member(member(证据路径=str(ev)), {"w1": w1},
                           workers + [w1], now)
        check("证据 mtime 新判 ok",
              r3["verdict"] == "ok" and r3["quiet_sec"] == 300
              and "证据文件 mtime" in r3["last_action_source"],
              f" r={r3}")
        # 3b 证据 mtime 旧同样判卡死（落盘后长期没动）
        old = now - timedelta(hours=2)
        os.utime(ev, (old.timestamp(), old.timestamp()))
        r3b = assess_member(member(证据路径=str(ev),
                                   更新时间=fmt_time(old)),
                            {"w1": dict(w1, startedAt=fmt_time(old))},
                            workers, now)
        check("证据 mtime 旧判 suspected_stuck",
              r3b["verdict"] == "suspected_stuck"
              and r3b["quiet_sec"] == 7200)
    # 4 历史不足默认阈值明标 baseline=insufficient
    few = hist("兵部", [60] * 5)
    wb = {"id": "w1", "fn": "兵部",
          "startedAt": fmt_time(now - timedelta(minutes=20)),
          "heartbeatAt": fmt_time(now)}
    r4 = assess_member(member(负责席="兵部",
                              更新时间=fmt_time(now - timedelta(minutes=20))),
                       {"w1": wb}, few + [wb], now)
    check("历史样本不足默认阈值 1800 明标 insufficient",
          r4["baseline"] == "insufficient" and r4["baseline_samples"] == 5
          and r4["threshold_sec"] == DEFAULT_THRESHOLD_SEC
          and r4["verdict"] == "ok",
          f" r={r4}")
    # 5 证据缺失（无登记/无更新时间/证据文件不存在）判 unknown
    r5 = assess_member({"id": "M9", "登记id": "ghost", "负责席": "工部",
                        "状态": "在跑", "证据路径": "/nonexistent/证据.md",
                        "更新时间": "垃圾时刻"},
                       {}, workers, now)
    check("实际动作证据全缺失判 unknown 不判 ok 不判卡死",
          r5["verdict"] == "unknown" and r5["last_action"] is None
          and r5["quiet_sec"] is None and r5["evidence_missing"])
    r5b = assess_member(None, {}, workers, now)
    check("成员不在账本判 unknown", r5b["verdict"] == "unknown")
    # 5b 证据未落盘但 startedAt 久远：不免检，照判卡死
    r5c = assess_member(member(证据路径="/nonexistent/证据.md"),
                        {"w1": w1}, workers + [w1], now)
    check("证据文件不存在不免检（startedAt 久远照判卡死）",
          r5c["verdict"] == "suspected_stuck" and r5c["evidence_missing"])
    # 6 恰阈值边界：quiet == threshold 不报，+1 秒报
    edge = now - timedelta(seconds=1200)
    we = {"id": "w1", "fn": "工部", "startedAt": fmt_time(edge),
          "heartbeatAt": fmt_time(now)}
    r6 = assess_member(member(更新时间=fmt_time(edge)), {"w1": we},
                       workers + [we], now)
    edge1 = now - timedelta(seconds=1201)
    we1 = dict(we, startedAt=fmt_time(edge1))
    r6b = assess_member(member(更新时间=fmt_time(edge1)), {"w1": we1},
                        workers + [we1], now)
    check("恰阈值不报、超阈值 1 秒报",
          r6["verdict"] == "ok" and r6["quiet_sec"] == 1200
          and r6b["verdict"] == "suspected_stuck"
          and r6b["quiet_sec"] == 1201)
    # 7 阈值钳制：p90 极小钳下限 600，极大钳上限 3600
    lo = baseline_for("刑部", hist("刑部", [60] * 25))
    hi = baseline_for("监督", hist("监督", [20000] * 25))
    check("阈值钳制上下限",
          lo["threshold_sec"] == THRESHOLD_FLOOR_SEC and lo["clamped"]
          and lo["p90_sec"] == 60
          and hi["threshold_sec"] == THRESHOLD_CEIL_SEC and hi["clamped"]
          and hi["p90_sec"] == 20000,
          f" lo={lo} hi={hi}")
    # 8 已 finished 且其后无更新/证据动作判 ok（收工后静默不判卡死；
    # 返工修正夹具：原更新时间晚于 finishedAt 1 小时正是条件1要抓的
    # 「finished 后又推进」，改到 finishedAt 同刻代表无后续动作）
    wf = {"id": "w1", "fn": "工部",
          "startedAt": fmt_time(now - timedelta(hours=5)),
          "finishedAt": fmt_time(now - timedelta(hours=4)),
          "heartbeatAt": fmt_time(now - timedelta(hours=4))}
    r8 = assess_member(member(更新时间=fmt_time(now - timedelta(hours=4))),
                       {"w1": wf}, workers + [wf], now)
    check("已 finished 且无后续动作判 ok", r8["verdict"] == "ok")
    # 9 非在跑状态不适用（待审静默不判卡死，unknown 明标）
    r9 = assess_member(member(状态="待审"), {"w1": w1},
                       workers + [w1], now)
    check("待审成员不判卡死（unknown+不适用明标）",
          r9["verdict"] == "unknown" and not r9["applicable"])
    # 10 账本更新时间新判 ok（状态迁移留痕是实际动作）
    r10 = assess_member(member(更新时间=fmt_time(now - timedelta(minutes=2))),
                        {"w1": w1}, workers + [w1], now)
    check("账本更新时间新判 ok",
          r10["verdict"] == "ok" and r10["quiet_sec"] == 120
          and "账本更新时间" in r10["last_action_source"])
    # 11 未来动作时刻不救（超容差剔除，其余旧动作照判）
    wfuture = dict(w1, startedAt=fmt_time(now + timedelta(hours=1)))
    r11 = assess_member(member(), {"w1": wfuture},
                        workers + [wfuture], now)
    check("未来 startedAt 不参与判定不救卡死",
          r11["verdict"] == "suspected_stuck"
          and any("未来" in n for n in r11["notes"]))
    # 12 基线样本卫生：负时长/>24h/异 fn 不入样本
    dirty = hist("工部", [1200] * 25) + [
        {"id": "bad1", "fn": "工部",
         "startedAt": fmt_time(now), "finishedAt": fmt_time(now - timedelta(hours=1))},
        {"id": "bad2", "fn": "工部",
         "startedAt": fmt_time(now - timedelta(days=3)),
         "finishedAt": fmt_time(now)},
        {"id": "bad3", "fn": "刑部",
         "startedAt": fmt_time(now - timedelta(days=1)),
         "finishedAt": fmt_time(now - timedelta(days=1) + timedelta(seconds=60))}]
    b12 = baseline_for("工部", dirty)
    check("基线排除负时长/>24h/异 fn 样本",
          b12["sample_count"] == 25 and b12["threshold_sec"] == 1200)
    # 12b 优先级固定：全员 finished 无后续动作先于状态适用范围
    # （待审+finished=ok；夹具更新时间同 8 改到 finishedAt 同刻）
    r12b = assess_member(member(状态="待审",
                                更新时间=fmt_time(now - timedelta(hours=4))),
                         {"w1": wf}, workers + [wf], now)
    check("已 finished 优先于状态不适用判 ok",
          r12b["verdict"] == "ok" and r12b["applicable"])
    # 12c 容差内未来时刻 quiet clamp 0 不为负
    wtol = {"id": "w1", "fn": "工部",
            "startedAt": fmt_time(now + timedelta(seconds=30)),
            "heartbeatAt": fmt_time(now)}
    r12c = assess_member(
        member(更新时间=fmt_time(now + timedelta(seconds=30))),
        {"w1": wtol}, workers + [wtol], now)
    check("容差内未来动作 quiet clamp 0 判 ok",
          r12c["verdict"] == "ok" and r12c["quiet_sec"] == 0)
    # 13 批次口径：只判进行中，已收口/监督中断不判
    doc = {"commitments": [member()],
           "batches": [
               {"batch_id": "B-open", "状态": "进行中",
                "成员承诺ids": ["M1"]},
               {"batch_id": "B-closed", "状态": "已收口",
                "成员承诺ids": ["M1"]},
               {"batch_id": "B-down", "状态": "监督中断",
                "成员承诺ids": ["M1"]}]}
    rows = assess_batch_members(doc, {"w1": w1}, now)
    check("批次只判进行中（已收口/监督中断不判）",
          len(rows) == 1 and rows[0]["batch_id"] == "B-open"
          and rows[0]["verdict"] == "suspected_stuck")
    # 14 刑部审条件1：finished 短路不得掩盖真卡死
    # 14a 多登记一 finished 一超阈值静默（心跳新鲜）判卡死
    w0f = {"id": "w0", "fn": "工部",
           "startedAt": fmt_time(now - timedelta(hours=5)),
           "finishedAt": fmt_time(now - timedelta(hours=4))}
    r14a = assess_member(member(登记id=["w0", "w1"]),
                         {"w0": w0f, "w1": w1},
                         workers + [w0f, w1], now)
    check("多登记一 finished 一静默超阈值判 suspected_stuck",
          r14a["verdict"] == "suspected_stuck"
          and r14a["quiet_sec"] == 3 * 3600
          and any("未全员 finished" in n for n in r14a["notes"]),
          f" r={r14a}")
    # 14b finished 后更新时间推进、状态在跑、quiet 超阈值判卡死
    # （member 默认更新时间=3h 前，晚于 finishedAt=4h 前共 1 小时）
    r14b = assess_member(member(), {"w1": wf}, workers + [wf], now)
    check("finished 后更新推进在跑超阈值判 suspected_stuck",
          r14b["verdict"] == "suspected_stuck"
          and r14b["quiet_sec"] == 3 * 3600
          and any("又推进" in n for n in r14b["notes"]),
          f" r={r14b}")
    # 14c 全部 finished 且无后续动作仍 ok（更新在最晚 finished+60s 内）
    w1f = {"id": "w1", "fn": "工部",
           "startedAt": fmt_time(now - timedelta(hours=5)),
           "finishedAt": fmt_time(now - timedelta(hours=3, minutes=30))}
    latest_fin = now - timedelta(hours=3, minutes=30)
    r14c = assess_member(
        member(登记id=["w0", "w1"],
               更新时间=fmt_time(latest_fin + timedelta(seconds=60))),
        {"w0": w0f, "w1": w1f}, workers + [w0f, w1f], now)
    check("全部 finished 且更新不晚于最晚 finished+60s 判 ok",
          r14c["verdict"] == "ok", f" r={r14c}")
    # 14d 更新恰晚于最晚 finished+61s 不短路，quiet 超阈值判卡死
    r14d = assess_member(
        member(登记id=["w0", "w1"],
               更新时间=fmt_time(latest_fin + timedelta(seconds=61))),
        {"w0": w0f, "w1": w1f}, workers + [w0f, w1f], now)
    check("更新晚于最晚 finished+61s 不短路判 suspected_stuck",
          r14d["verdict"] == "suspected_stuck", f" r={r14d}")
    # 14e 证据 mtime 晚于 finished+60s 同样不短路
    with tempfile.TemporaryDirectory() as td:
        ev = Path(td) / "证据.md"
        ev.write_text("返工落盘", encoding="utf-8")
        ev_t = now - timedelta(hours=3)
        os.utime(ev, (ev_t.timestamp(), ev_t.timestamp()))
        r14e = assess_member(
            member(证据路径=str(ev),
                   更新时间=fmt_time(now - timedelta(hours=4))),
            {"w1": wf}, workers + [wf], now)
    check("证据 mtime 晚于 finished+60s 不短路判 suspected_stuck",
          r14e["verdict"] == "suspected_stuck"
          and r14e["quiet_sec"] == 3 * 3600, f" r={r14e}")
    # 15 刑部审条件2：空状态判 unknown 不适用（非 fail-closed 判卡死）
    r15 = assess_member(member(状态=""), {"w1": w1},
                        workers + [w1], now)
    r15b = assess_member(member(状态="  "), {"w1": w1},
                         workers + [w1], now)
    check("空状态判 unknown+不适用（notes 点名状态值）",
          r15["verdict"] == "unknown" and not r15["applicable"]
          and any("状态=''" in n for n in r15["notes"])
          and r15b["verdict"] == "unknown" and not r15b["applicable"],
          f" r={r15}")
    print(f"[自测] supervisor_liveness {count[0]} 项"
          f"{'全过' if ok else '有失败'}")
    return 0 if ok else 1


_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _sanitize_surrogates(obj):
    """免费池16：打印边界递归替换孤代理字符为 U+FFFD。

    账本 JSON 的 \\ud800 类转义可造出孤代理 member_id/batch_id，
    原 CLI 文本/--json 整行 print 抛 UnicodeEncodeError 且
    exit1 冒充疑似卡死。只在输出边界替换，判定/比较/存储仍用
    原串；无代理字符时逐字不变。
    """
    if isinstance(obj, str):
        return _SURROGATE_RE.sub("\ufffd", obj)
    if isinstance(obj, dict):
        return {_sanitize_surrogates(k): _sanitize_surrogates(v)
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_surrogates(v) for v in obj]
    return obj


def main(argv=None):
    ap = argparse.ArgumentParser(description="监督存活判定（只读）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    ap.add_argument("--workers", default=str(DEFAULT_WORKERS))
    ap.add_argument("--now", default="")
    ap.add_argument("--member", default="", help="只判该承诺 id（不限批次）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    now = parse_time(args.now) if args.now else datetime.now(_tz())
    if now is None:
        print(f"--now 不是 ISO 时刻：{args.now!r}", file=sys.stderr)
        return 2
    try:
        doc = json.loads(Path(args.ledger).expanduser()
                         .read_text(encoding="utf-8"))
        _validate_ledger_shape(doc)  # 免费池21：畸形形状 exit2 不假绿
        wdoc = json.loads(Path(args.workers).expanduser()
                          .read_text(encoding="utf-8"))
        workers = wdoc["workers"]
    except Exception as e:
        print(f"账本/登记表读不了：{e}", file=sys.stderr)
        return 2
    by_id = {w.get("id"): w for w in workers if isinstance(w, dict)}
    if args.member:
        item = next((i for i in doc.get("commitments", [])
                     if isinstance(i, dict) and i.get("id") == args.member),
                    None)
        rows = [assess_member(item, by_id, workers, now)]
        rows[0]["member_id"] = args.member
    else:
        rows = assess_batch_members(doc, by_id, now)
    stuck = [r for r in rows if r["verdict"] == "suspected_stuck"]
    if args.json:
        for r in rows:  # 免费池8附加显示字段，异常明标不改判定/exit
            try:
                r["display"] = _display_fields(r)
            except (Exception, SystemExit) as e:  # noqa: BLE001 显示面不连坐判定面
                r["display"] = {"display_error": type(e).__name__}
        print(json.dumps(_sanitize_surrogates(
            {"now": fmt_time(now), "members": rows,
             "suspected_stuck": len(stuck)}),
            ensure_ascii=False, indent=1))
    elif not rows:
        print("无进行中批次成员可判（batches 为空或全已收口/监督中断），"
              "不假报全员存活")
    else:
        for r in rows:
            print(_sanitize_surrogates(
                f"{r.get('batch_id', '-')} {r['member_id']} "
                f"verdict={r['verdict']} last_action={r['last_action']}"
                f"（{r['last_action_source']}）quiet={r['quiet_sec']}s "
                f"threshold={r['threshold_sec']}s "
                f"baseline={r['baseline']} 样本={r['baseline_samples']}"))
    return 1 if stuck else 0


if __name__ == "__main__":
    raise SystemExit(main())
