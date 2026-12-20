#!/usr/bin/env python3
"""指南 v3 §0.1 四指标只读计算（指南落地14，刑部审3条件返工后口径）。

纪律（指南 §0.1 口径纪律）：
- 只用账本/回执/额度已有字段，不新造统计系统；本脚本只读，永不写账本。
- 缺字段逐项明标 unknown + 缺口原因，绝不估算、不按零计、不拿代理数冒充定义值。
  可观测的代理计数只放在 observable 里并明标「非定义值」。
- 合格交付成本三列分列（现金/逐通道额度消耗/逐通道 usage），单位不同不加总，
  输出中不存在任何合成「总成本」字段。
- 合格 = 独审通过且送达，全量口径：审过件任一缺送达时间/送达早于回执 at/
  回执 at 缺失时序未知/完成件回执读不到或结论不可判 → 合格 value=None
  （有已证合格件为 partial、无为 unknown），gaps 点名缺数，逐件成本同步
  unknown；交付 excluded 计入审过但未进交付计算的件（含缺送达）。
- 回执 result 与 verdict 双读：任一含 conditional/暂缓/否定（未通过/不通过/
  封驳等）优先于 pass，冲突不判 pass。
- kind 判断一律大小写不敏感（strip+lower 单一 helper）：usage 排除 kind 含
  estimate 行（不论 countInTotals），cash 只认 kind=cash-bill（大小写变体
  同认）；cash 金额须非 bool 有限数且 ≥0（负数/退款未立净额口径判畸形
  不计、gaps 点名，不静默抵减），币种非空且归一大小写分列；干预次数
  须 ≥0、usage tokens 须 ≥0、额度剩余%负数畸形排除并明标；畸形行不计
  且 gaps 明标；usage 无通道字段时 gaps 明标现以模型分列、非逐通道。
- 指南落地16小补（承15复核建议，不改四指标定义）：kind=cash_bill
  （下划线写法）/非字符串 kind/未识别 kind 行不再静默忽略，gaps
  明标计数且不计现金；额度剩余%>100 与负数同口径畸形排除+gaps
  明标、不钳成100（lane 值在场但非有限数同明标）。
- 指南落地17送达一致性：送达时间/delivered_at/送达记录多处在场
  须互一致（记录取最晚条目 at 与送达时间比，record-delivery
  写入两处恒一致）；任一处不可解析或时刻互不一致判不一致，
  不计合格、gaps 点名、交付计 excluded，不许一处读到好值就
  假绿。单处在场（旧账本只有送达时间或只有送达记录）照旧
  可读，不追溯判坏。
- 指南落地18时区口径：parse_ts naive 按 +08、纯日期午夜 +08，
  与 execution_loop 写侧统一（原读侧 naive 按 UTC 差 8 小时）；
  存量写侧恒带 +08 偏移不受影响，naive 读侧字段实测存量为 0，
  仅手写/外部 naive 串读数较旧口径提前 8 小时（写侧原义）。
- 指南落地21 usage逐通道分列读侧：真读行带通道字段才逐通道
  汇总，只认 channel/通道 两键（2026-12-20 实测真成本账本
  119行无 channel/通道/provider 任一字段，旧读侧把 provider
  当通道字段系臆造别名，本批去掉不认）；双键并存 strip 后
  须一致，不一致判畸形不计入逐通道、不先到键遮蔽；通道值
  非非空字符串（空/纯空格/非字符串/None）判畸形排除逐通道
  归属+gaps 明标，tokens 真读仍计入模型分列与无有效通道
  单列（不整行剔除少计模型总量）；无通道行不冒充逐通道，
  混合时逐通道已知部分+无有效通道部分单列+gaps 明标覆盖，
  不假绿不估算；无通道存量口径不变（模型分列、partial、
  gaps 明标无通道字段非逐通道，逐通道为 None）。
- 指南落地20干预读侧逐条校验（承16残余）：干预记录/interventions
  条目逐条同写侧口径（dict、at 可解析 ISO 字符串、kind 原值
  白名单催办|纠错|改派|补信息|其他、by/note 非空字符串），
  任一条畸形整件 malformed 不计、gaps 明标，不再只数 len
  让垃圾条目照计；两键并存都非空（哪怕内容相同）或不一致
  （含干预记录空而 alias 非空）判 malformed 不遮蔽，空列表
  alias/None alias 放行与写侧一致，alias 单独在场照旧读；
  只有干预次数无记录的旧口径照旧 ok 不回退。
- 指南落地22额度起止双读数读侧：可选读 quota-history.jsonl
  （每行一快照，形状同 quota-live），统计期内每 provider 取
  最早/最晚有效读数（ok=true、provider 非空字符串、lanes
  有效剩余% 0-100 有限数取 min），消耗%=期初剩余-期末剩余；
  期末>期初疑似重置/口径变化判该 provider unknown 不报负数、
  gaps 点名；同 provider 同时刻多读数不一致判畸形整 provider
  unknown 不先到遮蔽（一致重复去重）；畸形行/畸形 lane 计数
  gaps 明标、不整列毒化；部分可算 status=partial 只列可算者、
  gaps 点名不可算者，全部可算且无畸形才 known；单读数/无
  历史文件/历史为空维持 unknown+null+原 gaps，不回填假历史、
  不折算现金不估算。ok 非 true 的 provider 条目不进可算
  宇宙（无读数不冒充、也不拖已知 provider 成 partial）。
  空 usage（无真读行）不再叠加无通道字段冗余 gaps，只留
  无真读行一条+时间对齐条；有真读行口径不变。
- 指南落地23 provider 名 strip 归一：额度列 live 快照与
  history 读数两处 provider 名 strip 后再归组（带空格与无
  空格同组），ok=true 且 strip 后空/非字符串判畸形计数
  gaps 明标（live 原静默丢弃，本批改明标）；写侧登记见
  scripts/quota_history.py。
- 指南落地24复发率读侧：只认 error_category/错误类别 双键
  （2026-12-20 实测 eval_cases 13行、回执563份、承诺867件
  均无 error_category/错误类别/category 任一字段，category
  等别名不臆造不认）；类别 strip 归一，双键并存须一致，
  非字符串/空/双键冲突/孤代理判畸形计数 gaps 明标、不计
  分子分母。已立类别集合只来自 eval_cases 结构化类别；
  返工（刑部封驳后）：分母单源化到派工承诺（统计期内带
  已立类别承诺数），回执只供分子事件与覆盖判定、不进分
  母，同一派工承诺+回执双登记不双计；每类别已立时刻=
  该类别 eval 行 created_at 最早可解析值，分子只计统计
  期内 at>已立时刻的带已立类别封驳回执，at≤已立时刻为
  立例前封驳不计分子（observable 单列、不降 partial），
  分母承诺创建时间≤已立时刻不计分母（observable 单列）；
  封驳回执 at 缺失/不可解析（全期模式同样）、类别无可
  解析 created_at、带已立类别承诺创建时间不可解析或已
  立时刻不可判，均时序不可判降 partial+gaps 点名，不报
  known；分子>分母降 partial+gaps 点名事件数超派工数，
  不钳1。无已立类别或分母无记录 value=None unknown（不
  写0%）；覆盖不全（eval/回执/承诺任一无类别或畸形、回
  执读不到、窗口期回执 at 不可判等）status=partial 明标
  覆盖数不冒充全量，全覆盖才 known。真数据无类别字段维
  持 unknown 不假绿。
- 输出只含聚合数，不输出本机路径、任务 id、名单、密钥。

用法：
  python3 scripts/guide_metrics.py [--json] [--days N] [--ledger PATH]
      [--receipts-dir PATH] [--data-dir PATH] [--now ISO]
  python3 scripts/guide_metrics.py --selftest   # 隔离夹具，不碰真账本
统计期默认全账本（period=all）；--days N（1..36500）时按承诺创建时间过滤
近 N 天闭区间 [now-N天, now]（未来创建时间件不计），成本行按其 ts 同窗
过滤，窗口基准为 --now（默认当前时间；
给了 --now 却解析失败直接 exit2，不回落当前时间）。
"""
import argparse
import json
import math
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PASS_RESULTS = {"pass", "passed", "通过", "无条件通过", "复核通过"}
CONDITIONAL_MARKERS = ("conditional", "有条件", "附条件", "带条件", "暂缓", "延期", "待定", "partial")
NEGATION_MARKERS = ("未通过", "不通过", "没通过", "不予通过", "尚未通过", "未获通过",
                    "not pass", "not passed", "failed", "rejected")
MAX_DAYS = 36500
INTERVENTION_KINDS = {"催办", "纠错", "改派", "补信息", "其他"}


TZ_PLUS8 = timezone(timedelta(hours=8))


def parse_ts(v):
    """ISO 时刻/日期 -> aware datetime；解析不了返回 None。

    指南落地18时区口径收口：naive 按 +08（与 execution_loop
    写侧 parse_time 一致，原读侧按 UTC 与写侧差 8 小时），
    纯日期为午夜 +08。存量影响评估：写侧落账恒带 +08 偏移
    （fmt_time），不受影响；仅 naive 字符串（手写/外部/旧
    数据的创建时间/迁移留痕/送达/回执 at/成本 ts/--now）
    读数较旧口径提前 8 小时——这正是写侧登记时认定的时刻。
    2026-12-20 实测生产账本 naive 时间串仅「派发日期」纯
    日期 11 处（本脚本不读），读侧字段 naive 存量为 0。
    不选拒绝 naive/纯日期：会把可读存量判 unknown 更破坏。"""
    if not isinstance(v, str) or not v.strip():
        return None
    s = v.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=TZ_PLUS8)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _classify_one(raw):
    """单字段结论分类。长 verdict 含「条件1闭环/无本批条件」不误判 conditional：
    conditional 只认有条件/附条件/conditional/partial/暂缓等明示词。"""
    s = raw.strip()
    low = s.lower()
    if low in PASS_RESULTS or s in PASS_RESULTS:
        return "pass"
    if any(m in low or m in s for m in CONDITIONAL_MARKERS):
        return "conditional"
    if any(m in low or m in s for m in NEGATION_MARKERS):
        return "rejected"
    if "封驳" in s and not any(m in s for m in ("未封驳", "不封驳", "没有封驳", "无封驳")):
        return "rejected"
    if low == "fail" or low.startswith("fail:") or low.startswith("fail "):
        return "rejected"
    if s.startswith("通过") or s.startswith("复核通过") or low.startswith("pass:") \
            or low.startswith("pass ") or low.startswith("pass（") or low.startswith("pass("):
        return "pass"
    return "other"


def classify_values(result, verdict):
    """result 与 verdict 双读合并：conditional > 否定/封驳 > pass > other。
    任一字段 conditional/否定即压过另一字段的 pass；一 pass 一 other 时
    other 只是未识别措辞，不压 pass（真回执 verdict 长句常见）。"""
    classes = [_classify_one(v) for v in (result, verdict)
               if isinstance(v, str) and v.strip()]
    if not classes:
        return "other"
    for want in ("conditional", "rejected", "pass"):
        if want in classes:
            return want
    return "other"


def classify_receipt(path_str, ledger_dir):
    """读审查回执的 result/verdict/at（只取这三字段）。返回 (类别, at)。"""
    if not isinstance(path_str, str) or not path_str.strip():
        return "missing", None
    p = Path(path_str)
    candidates = [p] if p.is_absolute() else [ROOT / p, ledger_dir / p, Path.cwd() / p]
    d = None
    for cand in candidates:
        d = load_json(cand)
        if isinstance(d, dict):
            break
    if not isinstance(d, dict):
        return "unreadable", None
    return classify_values(d.get("result"), d.get("verdict")), parse_ts(d.get("at"))


def claim_ts(item):
    for e in item.get("迁移留痕") or []:
        if isinstance(e, dict) and str(e.get("action", "")).startswith("claim"):
            return parse_ts(e.get("at"))
    return None


def done_ts(item):
    ts = None
    for e in item.get("迁移留痕") or []:
        if isinstance(e, dict) and "完成" in str(e.get("action", "")):
            t = parse_ts(e.get("at"))
            if t:
                ts = t
    return ts


def _delivered_source_ts(v):
    """单个送达来源的时刻：字符串直读、dict 取 at/时间、list 取全部
    条目最晚 at（record-delivery 同步送达时间=最晚记录 at）。任一条目
    形状坏/at 不可解析返回 None（该来源不可读，不挑好条目假绿）。"""
    if isinstance(v, list):
        if not v:
            return None
        stamps = [_delivered_source_ts(x) for x in v]
        return max(stamps) if all(stamps) else None
    if isinstance(v, dict):
        v = v.get("at") or v.get("时间")
    return parse_ts(v) if isinstance(v, str) else None


def delivered_assessment(item):
    """返回 (送达时刻或 None, 状态 ok/missing/inconsistent)。
    指南落地17：送达时间/delivered_at/送达记录在场来源须互一致；
    多处在场任一不可解析或时刻不等=inconsistent（不计合格、gaps
    点名），不许一处好值盖另一处坏值。单处在场照旧可读（旧账本
    只有送达时间不追溯判坏）；单处不可解析/全缺=missing。"""
    present = []
    for key in ("送达时间", "delivered_at", "送达记录"):
        v = item.get(key)
        if v is None or v == "" or v == []:
            continue
        present.append(_delivered_source_ts(v))
    if not present:
        return None, "missing"
    if len(present) == 1:
        return (present[0], "ok") if present[0] else (None, "missing")
    if any(t is None for t in present) or len(set(present)) != 1:
        return None, "inconsistent"
    return present[0], "ok"


def delivered_ts(item):
    return delivered_assessment(item)[0]


def _intervention_entry_ok(r):
    """单条干预记录形状，同 execution_loop 写侧 record-intervention
    既有条目校验口径：dict、at 可解析 ISO 字符串、kind 原值在
    白名单（带首尾空格不放行）、by/note 非空字符串。"""
    return isinstance(r, dict) \
        and isinstance(r.get("at"), str) and parse_ts(r.get("at")) is not None \
        and r.get("kind") in INTERVENTION_KINDS \
        and isinstance(r.get("by"), str) and bool(r.get("by").strip()) \
        and isinstance(r.get("note"), str) and bool(r.get("note").strip())


def intervention_assessment(item):
    """返回 (次数或 None, 状态 ok/missing/malformed)。
    无干预字段=missing（未知不按零）；字段在但畸形（负数/bool/非整数/
    记录与次数矛盾/条目形状坏/双键并存遮蔽）=malformed，不计且须
    gaps 明标。指南落地20：条目逐条校验，任一条畸形整件不计
    （不剔坏条目拿剩余条数假绿）；干预记录与 interventions
    两键并存都非空（内容相同亦然，写侧 alias 非空即拒绝登记）
    或不一致（含干预记录空、alias 非空）判 malformed，不许
    先到键遮蔽后到键；空列表 alias/None alias 放行与写侧一致，
    alias 单独在场（旧账本）照旧逐条校验后读；只有干预次数
    无记录的旧口径照旧 ok。"""
    records, alias = item.get("干预记录"), item.get("interventions")
    for v in (records, alias):
        if v is not None and not isinstance(v, list):
            return None, "malformed"
    if records is not None and alias is not None:
        if alias == []:
            chosen = records
        else:
            # alias 非空且干预记录在场：都非空或干预记录空而
            # alias 非空，皆不一致/遮蔽，先对账不计数。
            return None, "malformed"
    elif records is not None:
        chosen = records
    else:
        chosen = alias
    listed = None
    if chosen is not None:
        if any(not _intervention_entry_ok(r) for r in chosen):
            return None, "malformed"
        listed = len(chosen)
    counted = None
    if "干预次数" in item and item.get("干预次数") is not None:
        v = item["干预次数"]
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            return None, "malformed"
        counted = v
    if listed is not None and counted is not None and listed != counted:
        return None, "malformed"
    if listed is not None:
        return listed, "ok"
    if counted is not None:
        return counted, "ok"
    return None, "missing"


def _is_finite_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _kind_norm(row):
    """成本行 kind 唯一规范化入口：strip+lower，大小写变体同口径，
    防 daily-Estimate/ESTIMATE/Cash-Bill 等写法变体冒充真读或静默漏计。"""
    return str(row.get("kind", "")).strip().lower()


def _is_estimate_kind(row):
    return "estimate" in _kind_norm(row)


def _channel_assessment(row):
    """usage 真读行通道归属，返回 (通道名或 None, ok/missing/malformed)。
    指南落地21：只认 channel/通道 两键（真成本账本实测无通道
    字段，provider 等别名不臆造不认）；双键并存 strip 后须
    一致，不一致判 malformed 不计入逐通道、不先到键遮蔽；
    任一在场值非非空字符串（空/纯空格/非字符串/None）判
    malformed；两键皆不在场=missing（无通道，不冒充逐通道）。"""
    present = [row[k] for k in ("channel", "通道") if k in row]
    if not present:
        return None, "missing"
    if any(not isinstance(v, str) or not v.strip() for v in present):
        return None, "malformed"
    values = {v.strip() for v in present}
    if len(values) != 1:
        return None, "malformed"
    return values.pop(), "ok"


def _error_category_assessment(row):
    """结构化错误类别，返回 (类别或 None, ok/missing/malformed)。
    指南落地24：只认 error_category/错误类别 双键（category 等
    别名不臆造不认，实测真数据三处皆无类别字段）；strip 归一，
    双键并存 strip 后须一致，不一致判 malformed 不先到键遮蔽；
    任一在场值非非空字符串（空/纯空格/非字符串/None/含孤
    代理）判 malformed；两键皆不在场=missing。"""
    present = [row[k] for k in ("error_category", "错误类别") if k in row]
    if not present:
        return None, "missing"
    if any(not isinstance(v, str) or not v.strip()
           or any(0xD800 <= ord(c) <= 0xDFFF for c in v)
           for v in present):
        return None, "malformed"
    values = {v.strip() for v in present}
    if len(values) != 1:
        return None, "malformed"
    return values.pop(), "ok"


def _lane_remain(entry):
    """单 provider 条目的剩余%读数：lanes 有效值（0-100 有限数）
    取 min。返回 (min 或 None, 负数条数, >100 条数, 非有限数条数)；
    畸形 lane 排除不钳值、计数供 gaps 明标（现快照口径）。
    remain_week_pct 键在场取它（None 不回落 remain_pct）、不在场
    取 remain_pct；值 None 视为该 lane 无读数不计畸形；非 dict
    lane/lanes 非列表（非 None）计非有限数畸形。"""
    lanes = entry.get("lanes")
    if not isinstance(lanes, list):
        return None, 0, 0, (1 if lanes is not None else 0)
    values, negative, over100, invalid = [], 0, 0, 0
    for lane in lanes:
        if not isinstance(lane, dict):
            invalid += 1
            continue
        x = lane.get("remain_week_pct", lane.get("remain_pct"))
        if x is None:
            continue
        if not _is_finite_number(x):
            invalid += 1
        elif x < 0:
            negative += 1
        elif x > 100:
            over100 += 1
        else:
            values.append(x)
    return (min(values) if values else None), negative, over100, invalid


def compute(ledger_path, receipts_dir, data_dir, days=None, now=None):
    ledger = load_json(ledger_path)
    if not isinstance(ledger, dict) or not isinstance(ledger.get("commitments"), list):
        return {"schema": "guide-metrics/v1", "error": "账本读不到或形状不对，四指标全 unknown",
                "metrics": {}}
    raw_items = ledger["commitments"]
    items = [i for i in raw_items if isinstance(i, dict)]
    malformed_items = len(raw_items) - len(items)
    batches = ledger.get("batches") if isinstance(ledger.get("batches"), list) else []
    now = now or datetime.now(timezone.utc)
    cutoff = None
    if days:
        try:
            cutoff = now - timedelta(days=days)
        except OverflowError:
            cutoff = datetime.min.replace(tzinfo=timezone.utc)

    def in_period(ts):
        return cutoff is None or (ts is not None and cutoff <= ts <= now)

    scoped = [i for i in items if in_period(parse_ts(i.get("创建时间")))] if cutoff else list(items)
    ledger_dir = Path(ledger_path).resolve().parent

    # ---- 合格交付判定（独审通过且送达，全量口径）----
    done = [i for i in scoped if i.get("状态") == "完成"]
    receipt_class = {id(i): classify_receipt(i.get("审查回执"), ledger_dir) for i in done}
    pass_done = [i for i in done if receipt_class[id(i)][0] == "pass"]
    uncertain_done = [i for i in done
                      if receipt_class[id(i)][0] in ("missing", "unreadable", "other")]
    qualified, missing_delivered, at_missing, early_delivered = [], 0, 0, 0
    inconsistent_delivered = 0
    for i in pass_done:
        d, d_state = delivered_assessment(i)
        at = receipt_class[id(i)][1]
        if d_state == "inconsistent":
            inconsistent_delivered += 1
        elif d is None:
            missing_delivered += 1
        elif at is None:
            at_missing += 1
        elif d < at:
            early_delivered += 1
        else:
            qualified.append(i)
    has_delivered_field = any(delivered_ts(i) is not None for i in scoped)
    qualified_gaps = []
    if missing_delivered:
        qualified_gaps.append(
            f"审过完成件中{missing_delivered}件缺送达时间/不可解析"
            + ("（账本无送达时间/送达记录字段）" if not has_delivered_field else "")
            + "，合格件数未知，不按未送达计、不用完成+审过代理")
    if at_missing:
        qualified_gaps.append(
            f"审过完成件中{at_missing}件回执 at 缺失/不可解析，送达时序未知，不计合格")
    if early_delivered:
        qualified_gaps.append(
            f"审过完成件中{early_delivered}件送达时间早于回执 at，不计合格")
    if inconsistent_delivered:
        qualified_gaps.append(
            f"审过完成件中{inconsistent_delivered}件送达字段多处不一致"
            "（送达时间/delivered_at/送达记录时刻互不一致或一处不可解析），"
            "不计合格，须对账裁定不许挑一处好值假绿")
    if uncertain_done:
        qualified_gaps.append(
            f"完成件中{len(uncertain_done)}件回执缺失/读不到/结论不可判，合格件数未知")
    if malformed_items:
        qualified_gaps.append(f"账本有{malformed_items}行承诺非对象形状，合格件数未知")
    if qualified_gaps:
        qualified_value = None
        qualified_status = "partial" if qualified else "unknown"
    else:
        qualified_value, qualified_status = len(qualified), "known"
    qualified_block = {
        "status": qualified_status,
        "value": qualified_value,
        "definition": "独审通过且送达",
        "observable_not_definition": {
            "完成件数": len(done),
            "完成且回执判 pass 件数": len(pass_done),
            "已证合格件数(下限)": len(qualified),
            "审过缺送达件数": missing_delivered,
            "审过回执at缺失时序未知件数": at_missing,
            "审过送达早于回执件数": early_delivered,
            "审过送达字段不一致件数": inconsistent_delivered,
            "完成且回执 conditional 件数": sum(1 for i in done if receipt_class[id(i)][0] == "conditional"),
            "完成且回执封驳/否定件数": sum(1 for i in done if receipt_class[id(i)][0] == "rejected"),
            "完成但回执读不到/缺失/不可判件数": len(uncertain_done),
        },
        "gaps": qualified_gaps,
    }

    # ---- 指标1 干预次数 ----
    assessed = [intervention_assessment(i) for i in scoped]
    known_items = [c for c, s in assessed if s == "ok"]
    missing_items = sum(1 for _, s in assessed if s == "missing")
    malformed_iv = sum(1 for _, s in assessed if s == "malformed")
    if scoped and not missing_items and not malformed_iv and not malformed_items:
        total = sum(known_items)
        intervention = {"status": "known", "value": total, "unit": "次",
                        "per_commitment": round(total / len(scoped), 4),
                        "denominator_commitments": len(scoped), "gaps": []}
    else:
        iv_gaps = []
        if not scoped:
            iv_gaps.append("统计期内无承诺，干预次数无分母、未知")
        if missing_items:
            iv_gaps.append(
                f"{missing_items}件承诺无干预记录字段（催办/纠错/改派/补信息未登记），"
                "batches/监督席处置/太子转译无结构化干预记录；干预数未知，不估算不按零")
        if malformed_iv:
            iv_gaps.append(
                f"{malformed_iv}件承诺干预字段畸形（负数/bool/非整数/记录与次数矛盾/"
                "条目形状坏：at不可解析或kind白名单外或by/note空/"
                "干预记录与interventions双键并存不一致），"
                "畸形件不计，干预数未知")
        if malformed_items:
            iv_gaps.append(f"账本有{malformed_items}行承诺非对象形状，干预数未知")
        intervention = {
            "status": "unknown", "value": None, "unit": "次/批",
            "denominator_commitments": len(scoped),
            "denominator_batches": len(batches),
            "observable_not_definition": {"有干预字段的承诺数": len(known_items),
                                          "干预字段畸形承诺数": malformed_iv},
            "gaps": iv_gaps,
        }

    # ---- 指标2 同类错误复发率（指南落地24读侧，返工后口径）----
    # 已立类别集合只来自 eval_cases 结构化类别字段；分母单源化
    # 到派工承诺（统计期内带已立类别、且创建时间>该类别已立
    # 时刻的承诺数），回执只供分子事件与覆盖判定、不进分母，
    # 同一派工承诺+回执双登记不双计。已立时刻=该类别 eval 行
    # created_at 最早可解析值；分子只计 at>已立时刻的封驳回
    # 执，立例前封驳/立例前承诺 observable 单列不降 partial；
    # 时序不可判、分子>分母均降 partial+gaps 点名。无已立类
    # 别/分母无记录 unknown 不凑分母不写0%；覆盖不全 partial
    # 明标覆盖数，全覆盖才 known。
    eval_cases = eval_categorized = eval_missing_category = 0
    eval_malformed = 0
    established_categories = set()
    established_at = {}  # 类别 -> 最早可解析 created_at（无则缺席）
    eval_file_missing = False
    ec_path = Path(data_dir) / "learning" / "eval_cases.jsonl"
    try:
        with open(ec_path, encoding="utf-8") as f:
            eval_lines = f.readlines()
    except (OSError, UnicodeDecodeError):
        eval_lines, eval_file_missing = [], True
    for line in eval_lines:
        if not line.strip():
            continue
        eval_cases += 1
        try:
            row = json.loads(line)
        except ValueError:
            eval_malformed += 1
            continue
        if not isinstance(row, dict):
            eval_malformed += 1
            continue
        category, category_state = _error_category_assessment(row)
        if category_state == "ok":
            eval_categorized += 1
            established_categories.add(category)
            created = parse_ts(row.get("created_at"))
            if created is not None and (category not in established_at
                                        or created < established_at[category]):
                established_at[category] = created
        elif category_state == "missing":
            eval_missing_category += 1
        else:
            eval_malformed += 1
    rejected_receipts = 0
    total_receipts = 0
    receipts_in_period = receipts_categorized = 0
    receipts_missing_category = receipts_malformed_category = 0
    receipts_unreadable = receipts_period_unknown = 0
    receipts_categorized_nonreview = 0
    rejected_unestablished = rejected_unclassifiable = 0
    numerator = receipts_with_established_category = 0
    rejected_pre_establishment = rejected_timing_unknown = 0
    receipts_dir_missing = not (receipts_dir and Path(receipts_dir).is_dir())
    if not receipts_dir_missing:
        for f in sorted(Path(receipts_dir).glob("*.json")):
            d = load_json(f)
            if not isinstance(d, dict):
                receipts_unreadable += 1
                continue
            if d.get("result") is None and d.get("verdict") is None:
                if _error_category_assessment(d)[1] != "missing":
                    receipts_categorized_nonreview += 1
                continue
            total_receipts += 1
            cls = classify_values(d.get("result"), d.get("verdict"))
            if cls == "rejected":
                rejected_receipts += 1
            at = parse_ts(d.get("at"))
            if cutoff is not None:
                if at is None:
                    receipts_period_unknown += 1
                    continue
                if not in_period(at):
                    continue
            receipts_in_period += 1
            category, category_state = _error_category_assessment(d)
            if category_state == "missing":
                receipts_missing_category += 1
                continue
            if category_state == "malformed":
                receipts_malformed_category += 1
                continue
            receipts_categorized += 1
            if category not in established_categories:
                if cls == "rejected":
                    rejected_unestablished += 1
                continue
            # 回执不进分母（分母单源化到承诺），只供分子/覆盖
            receipts_with_established_category += 1
            if cls == "rejected":
                established = established_at.get(category)
                if at is None or established is None:
                    # 全期模式 at 坏同样时序不可判，不计分子降 partial
                    rejected_timing_unknown += 1
                elif at > established:
                    numerator += 1
                else:
                    # 立例前封驳是起源失败非复发，确定不计不降级
                    rejected_pre_establishment += 1
            elif cls == "other":
                rejected_unclassifiable += 1
    commitments_categorized = commitments_missing_category = 0
    commitments_malformed_category = denominator_commitments = 0
    commitments_pre_establishment = 0
    commitments_created_unknown = commitments_established_unknown = 0
    for i in scoped:
        category, category_state = _error_category_assessment(i)
        if category_state == "missing":
            commitments_missing_category += 1
        elif category_state == "malformed":
            commitments_malformed_category += 1
        else:
            commitments_categorized += 1
            if category in established_categories:
                created = parse_ts(i.get("创建时间"))
                established = established_at.get(category)
                if created is None:
                    # 全期模式同样：创建时间不可解析不计分母降 partial
                    # （窗口期此类件不在 scoped、另计 period_unknown）
                    commitments_created_unknown += 1
                elif established is None:
                    # 已立时刻不可判：是否立例后派工未知，计入已知
                    # 覆盖分母但降 partial，不冒充全量 known
                    commitments_established_unknown += 1
                    denominator_commitments += 1
                elif created > established:
                    denominator_commitments += 1
                else:
                    # 立例前派工不在复发暴露期，确定不计不降级
                    commitments_pre_establishment += 1
    commitments_period_unknown = 0
    if cutoff is not None:
        commitments_period_unknown = sum(
            1 for i in items if parse_ts(i.get("创建时间")) is None)
    denominator = denominator_commitments
    coverage_complete = (
        not eval_file_missing and eval_cases > 0
        and not eval_missing_category and not eval_malformed
        and not receipts_dir_missing and not receipts_unreadable
        and not receipts_period_unknown
        and not receipts_categorized_nonreview
        and not receipts_missing_category
        and not receipts_malformed_category
        and not commitments_missing_category
        and not commitments_malformed_category
        and not commitments_period_unknown
        and not rejected_timing_unknown
        and not commitments_created_unknown
        and not commitments_established_unknown
        and numerator <= denominator
        and not malformed_items and not rejected_unclassifiable)
    recurrence_gaps = []
    if eval_file_missing:
        recurrence_gaps.append(
            "eval_cases.jsonl 读不到，已立回归用例错误类别集合未知")
    elif not eval_cases:
        recurrence_gaps.append("eval_cases 无回归用例，已立错误类别集合为空")
    if eval_missing_category:
        recurrence_gaps.append(
            f"eval_cases {eval_missing_category}/{eval_cases}行无结构化错误类别字段"
            "（error_category/错误类别），已立类别集合不完整")
    if eval_malformed:
        recurrence_gaps.append(
            f"eval_cases {eval_malformed}行畸形（非JSON/非对象，或错误类别"
            "非非空字符串/双键冲突/孤代理），畸形行不进已立类别集合")
    if receipts_dir_missing:
        recurrence_gaps.append("回执目录读不到，封驳复发分子未知")
    if receipts_unreadable:
        recurrence_gaps.append(
            f"{receipts_unreadable}份回执文件读不到/非对象形状，未计入复发判定")
    if receipts_period_unknown:
        recurrence_gaps.append(
            f"{receipts_period_unknown}份回执 at 缺失/不可解析，统计期归属未知，"
            "未计入复发判定、不猜归期")
    if receipts_categorized_nonreview:
        recurrence_gaps.append(
            f"{receipts_categorized_nonreview}份带错误类别字段的文件无 result/verdict，"
            "非审查回执未计入复发判定")
    if receipts_missing_category:
        recurrence_gaps.append(
            f"统计期内{receipts_missing_category}/{receipts_in_period}份回执无结构化"
            "错误类别字段，复发分子覆盖不全")
    if receipts_malformed_category:
        recurrence_gaps.append(
            f"统计期内{receipts_malformed_category}份回执错误类别畸形"
            "（非非空字符串/双键冲突/孤代理），畸形回执不计分子")
    if commitments_missing_category:
        recurrence_gaps.append(
            f"统计期内{commitments_missing_category}/{len(scoped)}件承诺无结构化"
            "错误类别字段，同类派工分母覆盖不全")
    if commitments_malformed_category:
        recurrence_gaps.append(
            f"统计期内{commitments_malformed_category}件承诺错误类别畸形"
            "（非非空字符串/双键冲突/孤代理），畸形承诺不计分母")
    if commitments_period_unknown:
        recurrence_gaps.append(
            f"{commitments_period_unknown}件承诺创建时间缺失/不可解析，"
            "统计期归属未知，未计入分母、不猜归期")
    if malformed_items:
        recurrence_gaps.append(
            f"账本有{malformed_items}行承诺非对象形状，分母覆盖不全")
    if rejected_unclassifiable:
        recurrence_gaps.append(
            f"统计期内{rejected_unclassifiable}份带已立类别回执结论不可判，"
            "是否封驳复发未知")
    if rejected_timing_unknown:
        recurrence_gaps.append(
            f"统计期内{rejected_timing_unknown}份带已立类别封驳回执时序不可判"
            "（回执 at 缺失/不可解析，或该类别 eval 无可解析 created_at），"
            "是否立例后再次发生未知，未计入分子")
    if commitments_created_unknown:
        recurrence_gaps.append(
            f"统计期内{commitments_created_unknown}件带已立类别承诺创建时间"
            "缺失/不可解析，是否立例后派工时序不可判，未计入分母")
    if commitments_established_unknown:
        recurrence_gaps.append(
            f"统计期内{commitments_established_unknown}件带已立类别承诺所属类别"
            "eval 无可解析 created_at，已立时刻时序不可判，"
            "分母仅已知覆盖部分")
    if numerator > denominator:
        recurrence_gaps.append(
            f"复发分子事件数{numerator}超过同类派工分母{denominator}"
            "（多次封驳或承诺未登记），不钳1、不报全量")
    if not established_categories:
        recurrence_gaps.append(
            "无已立错误类别（eval_cases 未结构化登记类别），"
            "复发率未知，不拿总任务数凑分母")
    elif not denominator:
        recurrence_gaps.append(
            "统计期内无带已立类别且立例后的承诺同类派工记录，"
            "分母无记录，复发率未知，不拿总任务数凑分母、不写0%")
    if established_categories and denominator:
        recurrence_value = round(numerator / denominator, 6)
        recurrence_status = "known" if coverage_complete else "partial"
        if recurrence_status == "partial":
            recurrence_gaps.insert(
                0, f"复发率仅已知覆盖部分（分子{numerator}/分母{denominator}，"
                   f"回执类别覆盖{receipts_categorized}/{receipts_in_period}、"
                   f"承诺类别覆盖{commitments_categorized}/{len(scoped)}、"
                   f"eval类别覆盖{eval_categorized}/{eval_cases}），不冒充全量")
        recurrence_numerator, recurrence_denominator = numerator, denominator
    else:
        recurrence_value, recurrence_status = None, "unknown"
        recurrence_numerator = recurrence_denominator = None
    recurrence = {
        "status": recurrence_status, "value": recurrence_value,
        "unit": "复发次/同类任务次",
        "numerator": recurrence_numerator,
        "denominator": recurrence_denominator,
        "coverage": {
            "eval_cases": eval_cases,
            "eval_cases_with_category": eval_categorized,
            "established_category_count": len(established_categories),
            "receipts_in_period": receipts_in_period,
            "receipts_with_category": receipts_categorized,
            "commitments_in_period": len(scoped),
            "commitments_with_category": commitments_categorized,
            "receipts_with_established_category": receipts_with_established_category,
            "denominator_commitments": denominator_commitments,
        },
        "observable_not_definition": {
            "已立回归用例数(eval_cases)": eval_cases,
            "回执总数": total_receipts,
            "回执封驳数": rejected_receipts,
            "期内带已立类别封驳回执数(分子观测)": numerator,
            "期内带未立类别封驳回执数(不计分子)": rejected_unestablished,
            "立例前带已立类别封驳回执数(不计分子)": rejected_pre_establishment,
            "时序不可判带已立类别封驳回执数(不计分子)": rejected_timing_unknown,
            "立例前带已立类别承诺数(不计分母)": commitments_pre_establishment,
        },
        "gaps": recurrence_gaps,
    }

    # ---- 指标3 合格交付成本（三列分列，永不合成）----
    cost_rows, malformed_cost_lines = [], 0
    try:
        for line in open(Path(data_dir) / "cost-ledger.jsonl", encoding="utf-8"):
            if line.strip():
                try:
                    row = json.loads(line)
                except ValueError:
                    malformed_cost_lines += 1
                    continue
                if isinstance(row, dict):
                    cost_rows.append(row)
                else:
                    malformed_cost_lines += 1
    except OSError:
        pass
    cost_scoped = [r for r in cost_rows if in_period(parse_ts(r.get("ts")))] if cutoff else cost_rows
    malformed_scoped = malformed_cost_lines if not cutoff else 0
    # 现金列：只认真账单行（kind=cash-bill 大小写不敏感、金额非 bool 有限数
    # 且 ≥0、币种非空归一大小写）；负金额（退款未立净额口径）判畸形不计、
    # 不静默抵减；估算/快照行不计现金，畸形 cash-bill 行 gaps 明标。
    cash_by_currency, malformed_cash = {}, 0
    cash_bill_underscore, unrecognized_kind = 0, 0
    for r in cost_scoped:
        raw_kind = r.get("kind")
        if not isinstance(raw_kind, str) or not raw_kind.strip():
            # 非字符串/空 kind 不静默忽略：明标计数、不计现金
            # （usage 列仍按 countInTotals 独立判定，不在此吞行）。
            unrecognized_kind += 1
            continue
        if _kind_norm(r) == "cash_bill":
            # 下划线写法不认作 cash-bill（防变体冒充真账单），明标。
            cash_bill_underscore += 1
            continue
        if _kind_norm(r) != "cash-bill":
            if "estimate" not in _kind_norm(r) \
                    and _kind_norm(r) != "initial-snapshot":
                unrecognized_kind += 1
            continue
        amount, currency = r.get("amount"), r.get("currency")
        if _is_finite_number(amount) and amount >= 0 \
                and isinstance(currency, str) and currency.strip():
            cur = currency.strip().upper()
            cash_by_currency[cur] = cash_by_currency.get(cur, 0) + amount
        else:
            malformed_cash += 1
    estimate_rows = sum(1 for r in cost_scoped if _is_estimate_kind(r))
    cash_gaps = []
    if malformed_cash:
        cash_gaps.append(
            f"{malformed_cash}行 cash-bill 畸形（金额非有限非负数/bool/负数或币种空），"
            "畸形行不计现金")
    if cash_bill_underscore:
        cash_gaps.append(
            f"{cash_bill_underscore}行 kind=cash_bill（下划线写法）不认作 "
            "cash-bill，未计入现金列")
    if unrecognized_kind:
        cash_gaps.append(
            f"{unrecognized_kind}行成本行 kind 非字符串/空/未识别，"
            "未计入现金列")
    if malformed_scoped:
        cash_gaps.append(f"成本账本有{malformed_scoped}行不可解析/非对象形状，未计入任何成本列")
    if cash_by_currency:
        cash = {"status": "partial" if cash_gaps else "known",
                "by_currency": cash_by_currency, "gaps": cash_gaps}
    else:
        cash = {"status": "unknown", "by_currency": None,
                "observable_not_definition": {"估算行数(不计现金)": estimate_rows,
                                              "成本行总数": len(cost_scoped)},
                "gaps": cash_gaps + ["无现金账单真读行（现有行均为估算/初始快照），现金成本未知，不估算"]}
    # 额度列：当前剩余%快照（observable，非消耗）+ 历史双读数消耗。
    # 指南落地22：可选读 quota-history.jsonl（每行一快照，形状同
    # quota-live），统计期内每 provider 最早/最晚有效读数相减；
    # 无历史文件/为空/单读数维持 unknown+null+原 gaps，不报错、
    # 不回填假历史、不折算现金。
    quota = load_json(Path(data_dir) / "quota-live.json") or {}
    remain, negative_lanes, over100_lanes, invalid_lanes = {}, 0, 0, 0
    live_malformed_providers = 0
    for p in quota.get("providers", []) if isinstance(quota, dict) \
            and isinstance(quota.get("providers"), list) else []:
        if not isinstance(p, dict) or p.get("ok") is not True:
            continue
        # 指南落地23：provider 名 strip 后归组（与历史读数同口径），
        # strip 后空/非字符串判畸形计数 gaps 明标，不静默丢弃。
        if not isinstance(p.get("provider"), str) \
                or not p["provider"].strip():
            live_malformed_providers += 1
            continue
        value, neg, over, inv = _lane_remain(p)
        negative_lanes += neg
        over100_lanes += over
        invalid_lanes += inv
        if value is not None:
            remain[p["provider"].strip()] = value
    live_lane_gaps = []
    if live_malformed_providers:
        live_lane_gaps.append(
            f"当前快照{live_malformed_providers}条 provider 条目畸形"
            "（provider 非非空字符串），未计入快照")
    if negative_lanes:
        live_lane_gaps.append(f"{negative_lanes}条额度剩余%为负数畸形，已排除不进快照、不钳成0")
    if over100_lanes:
        live_lane_gaps.append(f"{over100_lanes}条额度剩余%>100畸形，已排除不进快照、不钳成100")
    if invalid_lanes:
        live_lane_gaps.append(f"{invalid_lanes}条额度剩余%在场但非有限数畸形，已排除不进快照")
    # 历史读数：provider -> {fetched_at: 剩余%}；同时刻不一致整
    # provider 畸形 unknown（不先到遮蔽），一致重复去重。畸形行
    # （非 JSON/非对象/fetched_at 不可解析/providers 非列表）计数
    # gaps 明标、不计入、不整列毒化；窗口期下无可解析时刻的畸形
    # 行同成本账本口径不计入本期（无法定窗），有时刻且在本期才计。
    readings, conflict_providers, no_valid_providers = {}, set(), set()
    malformed_history_lines, malformed_provider_entries = 0, 0
    hist_negative = hist_over100 = hist_invalid = 0
    history_seen = False
    try:
        history_lines = open(Path(data_dir) / "quota-history.jsonl",
                             encoding="utf-8").readlines()
    except (OSError, UnicodeDecodeError):
        history_lines = []
    for line in history_lines:
        if not line.strip():
            continue
        try:
            snap = json.loads(line)
        except ValueError:
            snap = None
        fetched = parse_ts(snap.get("fetched_at")) if isinstance(snap, dict) else None
        if not isinstance(snap, dict) or fetched is None \
                or not isinstance(snap.get("providers"), list):
            if cutoff is None or (fetched is not None and in_period(fetched)):
                malformed_history_lines += 1
                history_seen = True
            continue
        if not in_period(fetched):
            continue
        history_seen = True
        for p in snap["providers"]:
            if not isinstance(p, dict):
                malformed_provider_entries += 1
                continue
            if p.get("ok") is not True:
                # ok 非 true = 该快照无此 provider 读数，不进可算
                # 宇宙、不计畸形（真快照恒列多家 ok=false）。
                continue
            name = p.get("provider")
            if not isinstance(name, str) or not name.strip():
                malformed_provider_entries += 1
                continue
            name = name.strip()  # 指南落地23：strip 后归组同 live
            value, neg, over, inv = _lane_remain(p)
            hist_negative += neg
            hist_over100 += over
            hist_invalid += inv
            if value is None:
                no_valid_providers.add(name)
                continue
            by_ts = readings.setdefault(name, {})
            if fetched in by_ts and by_ts[fetched] != value:
                conflict_providers.add(name)
            else:
                by_ts[fetched] = value
    consumption, uncalculable = {}, []
    for name in sorted(set(readings) | no_valid_providers):
        by_ts = readings.get(name, {})
        if name in conflict_providers:
            uncalculable.append(
                f"{name} 同一 fetched_at 多读数不一致判畸形，消耗未知，不取先到读数")
        elif len(by_ts) < 2:
            reason = "无有效剩余%读数" if not by_ts else "统计期内只有一个有效读数"
            uncalculable.append(f"{name} {reason}，无起止两读数，消耗未知")
        else:
            first, last = by_ts[min(by_ts)], by_ts[max(by_ts)]
            if last > first:
                uncalculable.append(
                    f"{name} 期末剩余%高于期初，疑似额度重置/口径变化，"
                    "消耗未知，不报负数不按零")
            else:
                consumption[name] = round(first - last, 6)
    hist_lane_gaps = []
    if hist_negative:
        hist_lane_gaps.append(
            f"额度历史{hist_negative}条剩余%为负数畸形，已排除不进读数、不钳成0")
    if hist_over100:
        hist_lane_gaps.append(
            f"额度历史{hist_over100}条剩余%>100畸形，已排除不进读数、不钳成100")
    if hist_invalid:
        hist_lane_gaps.append(
            f"额度历史{hist_invalid}条剩余%在场但非有限数畸形，已排除不进读数")
    no_valid_but_calculable = sorted(no_valid_providers & set(consumption))
    history_malformed = bool(malformed_history_lines or malformed_provider_entries
                             or hist_negative or hist_over100 or hist_invalid
                             or conflict_providers or no_valid_but_calculable)
    if consumption and not uncalculable and not history_malformed \
            and not live_lane_gaps:
        quota_status, quota_gaps = "known", []
    elif consumption:
        quota_status = "partial"
        quota_gaps = [f"逐通道额度消耗仅已知部分（{len(consumption)}个 provider 可算），"
                      "不可算者单列缺口，不冒充全量"]
        quota_gaps += uncalculable
        if no_valid_but_calculable:
            quota_gaps.append(
                f"{'、'.join(no_valid_but_calculable)} 有快照无有效剩余%读数，"
                "该次读数未计入起止判定")
        if malformed_history_lines:
            quota_gaps.append(
                f"额度历史{malformed_history_lines}行畸形（非JSON/非对象/"
                "fetched_at不可解析/providers非列表），畸形行不计入读数")
        if malformed_provider_entries:
            quota_gaps.append(
                f"额度历史{malformed_provider_entries}条 provider 条目畸形"
                "（provider 非非空字符串），未计入读数")
        quota_gaps += hist_lane_gaps + live_lane_gaps
    else:
        quota_status, consumption = "unknown", None
        quota_gaps = ["额度只有单次剩余%快照，无统计期起止两读数，逐通道消耗比例未知，不折算现金"]
        if history_seen:
            quota_gaps += uncalculable
            if malformed_history_lines:
                quota_gaps.append(
                    f"额度历史{malformed_history_lines}行畸形（非JSON/非对象/"
                    "fetched_at不可解析/providers非列表），畸形行不计入读数")
            if malformed_provider_entries:
                quota_gaps.append(
                    f"额度历史{malformed_provider_entries}条 provider 条目畸形"
                    "（provider 非非空字符串），未计入读数")
            quota_gaps += hist_lane_gaps
        quota_gaps += live_lane_gaps
    quota_col = {"status": quota_status, "consumption_pct_by_channel": consumption,
                 "observable_not_definition": {"当前剩余%快照(非消耗)": remain,
                                               "快照时间": quota.get("fetched_at") if isinstance(quota, dict) else None},
                 "gaps": quota_gaps}
    # usage 列：逐模型 token 真读（仅 countInTotals 行，且 kind 含 estimate
    # 一律排除、不论 countInTotals，防估算冒充真读/重复计）；指南落地21
    # 带有效通道字段（channel/通道）的真读行另逐通道汇总，无通道/通道
    # 畸形行 tokens 单列无有效通道部分，不冒充逐通道、不估算拆分。
    usage_by_model, usage_by_channel = {}, {}
    malformed_usage, estimate_in_totals = 0, 0
    usage_rows_counted = usage_rows_with_channel = 0
    usage_rows_without_channel = usage_rows_malformed_channel = 0
    tokens_without_valid_channel = 0
    for r in cost_scoped:
        if r.get("countInTotals") is not True:
            continue
        if _is_estimate_kind(r):
            estimate_in_totals += 1
            continue
        tot = r["tokens"].get("total") if isinstance(r.get("tokens"), dict) else None
        if not _is_finite_number(tot) or tot < 0:
            malformed_usage += 1
            continue
        model = r.get("model")
        m = model.strip() if isinstance(model, str) and model.strip() else "未记录"
        usage_by_model[m] = usage_by_model.get(m, 0) + tot
        usage_rows_counted += 1
        channel, channel_state = _channel_assessment(r)
        if channel_state == "ok":
            usage_by_channel[channel] = usage_by_channel.get(channel, 0) + tot
            usage_rows_with_channel += 1
        else:
            tokens_without_valid_channel += tot
            if channel_state == "malformed":
                usage_rows_malformed_channel += 1
            else:
                usage_rows_without_channel += 1
    usage_gaps = []
    if not usage_by_model:
        usage_gaps.append("无 countInTotals 的 usage 真读行")
    if estimate_in_totals:
        usage_gaps.append(
            f"已排除{estimate_in_totals}行 estimate 行（不论 countInTotals），估算不进 usage 真读列")
    if malformed_usage:
        usage_gaps.append(
            f"{malformed_usage}行 usage 畸形（tokens.total 非有限非负数/bool/缺失），畸形行不计")
    if malformed_scoped:
        usage_gaps.append(f"成本账本有{malformed_scoped}行不可解析/非对象形状，未计入 usage")
    if usage_rows_malformed_channel:
        usage_gaps.append(
            f"{usage_rows_malformed_channel}行 usage 通道字段畸形"
            "（channel/通道双键不一致，或通道值非非空字符串），"
            "畸形行不计入逐通道，tokens 计入模型分列与无有效通道单列")
    # 指南落地22：无真读行时无通道字段条与「无真读行」冗余，不叠加；
    # 有真读行才判通道覆盖（时间对齐条照旧恒在）。
    if usage_rows_with_channel == 0 and usage_rows_counted:
        if usage_rows_malformed_channel:
            usage_gaps.append("usage 无有效通道字段，现以模型分列、非逐通道")
        else:
            usage_gaps.append("usage 行无通道字段，现以模型分列、非逐通道")
    elif usage_rows_without_channel or usage_rows_malformed_channel:
        usage_gaps.append(
            f"usage 逐通道仅已知部分（{usage_rows_with_channel}/{usage_rows_counted}行"
            f"带有效通道字段），无有效通道部分"
            f"{usage_rows_without_channel + usage_rows_malformed_channel}行单列、"
            "未按通道拆，不冒充逐通道全量")
    usage_gaps.append("usage 行时间与账本承诺期不完全对齐，逐件口径见 per_qualified")
    usage_col = {"status": "partial" if usage_by_model else "unknown",
                 "total_tokens_by_model": usage_by_model or None,
                 "total_tokens_by_channel": usage_by_channel or None,
                 "tokens_without_valid_channel":
                     tokens_without_valid_channel if usage_rows_counted else None,
                 "channel_coverage": {
                     "usage_rows_counted": usage_rows_counted,
                     "rows_with_channel": usage_rows_with_channel,
                     "rows_without_channel": usage_rows_without_channel,
                     "rows_malformed_channel": usage_rows_malformed_channel},
                 "gaps": usage_gaps}
    per_qualified = None
    if qualified_value:
        per_qualified = {
            "cash_by_currency_per_piece": {c: round(v / qualified_value, 6)
                                           for c, v in cash_by_currency.items()} or None,
            "usage_tokens_by_model_per_piece": {m: round(v / qualified_value, 2)
                                                for m, v in usage_by_model.items()} or None,
            "quota_consumption_pct_per_piece":
                {p: round(v / qualified_value, 6)
                 for p, v in consumption.items()} if consumption else None,
        }
    if qualified_value is None:
        cost_gaps = ["合格件数未知/部分未知（见 qualified_deliveries 缺口），"
                     "三列逐件值同步全未知；各列总量口径见分列"]
    elif qualified_value == 0:
        cost_gaps = ["合格件数为0，逐件成本无定义；各列总量口径见分列"]
    else:
        cost_gaps = []
    cost = {"status": "unknown" if qualified_value is None else "partial",
            "columns_separate_never_summed": {"cash": cash, "quota": quota_col, "usage": usage_col},
            "per_qualified_piece": per_qualified,
            "gaps": cost_gaps}

    # ---- 指标4 交付时间 ----
    durations = []
    for i in qualified:
        c, d = claim_ts(i), delivered_ts(i)
        if c and d and d >= c:
            durations.append((d - c).total_seconds())
    # excluded = 审过件中未进交付计算者（缺送达/at 缺失/送达早于回执/缺 claim 等）
    excluded = len(pass_done) - len(durations)
    # 可观测代理：完成件 claim→迁完成（非送达，明标）
    obs_durations = []
    for i in done:
        c, d = claim_ts(i), done_ts(i)
        if c and d and d >= c:
            obs_durations.append((d - c).total_seconds())
    delivery_gaps = []
    if missing_delivered:
        delivery_gaps.append(f"审过缺送达{missing_delivered}件未进交付计算（计 excluded）")
    if at_missing:
        delivery_gaps.append(f"审过回执 at 缺失时序未知{at_missing}件未进交付计算（计 excluded）")
    if early_delivered:
        delivery_gaps.append(f"审过送达早于回执{early_delivered}件未进交付计算（计 excluded）")
    if inconsistent_delivered:
        delivery_gaps.append(
            f"审过送达字段不一致{inconsistent_delivered}件未进交付计算（计 excluded）")
    claim_excluded = len(qualified) - len(durations)
    if claim_excluded:
        delivery_gaps.append(f"已证合格中{claim_excluded}件缺 claim 时间/送达早于 claim，未进交付计算（计 excluded）")
    if uncertain_done:
        delivery_gaps.append(f"完成件中{len(uncertain_done)}件回执缺失/读不到/不可判，未进交付计算")
    if durations:
        delivery = {"status": "known" if excluded == 0 and not uncertain_done else "partial",
                    "median_seconds": statistics.median(durations),
                    "max_seconds": max(durations), "n": len(durations),
                    "excluded_missing_timestamps": excluded, "gaps": delivery_gaps}
    else:
        if not pass_done and not uncertain_done:
            delivery_gaps.append("无审过合格件，交付时间无定义、未知")
        elif not delivery_gaps:
            delivery_gaps.append("无可算交付时长（缺 claim/送达时间戳），交付时间未知")
        delivery = {"status": "unknown", "median_seconds": None, "max_seconds": None,
                    "n": 0, "excluded_missing_timestamps": excluded,
                    "observable_not_definition": {
                        "完成件中claim到迁完成可算件数": len(obs_durations),
                        "该代理中位数秒": statistics.median(obs_durations) if obs_durations else None,
                        "该代理最长秒": max(obs_durations) if obs_durations else None},
                    "gaps": delivery_gaps +
                            ["代理值非定义值，不用投递/迁完成冒充送达"]}

    return {
        "schema": "guide-metrics/v1",
        "period": "all" if not days else f"last_{days}_days",
        "commitments_in_period": len(scoped),
        "qualified_deliveries": qualified_block,
        "metrics": {
            "interventions": intervention,
            "error_recurrence_rate": recurrence,
            "qualified_delivery_cost": cost,
            "delivery_time": delivery,
        },
    }


def render_human(r):
    if "error" in r:
        return r["error"]
    m, q = r["metrics"], r["qualified_deliveries"]
    lines = [f"统计期: {r['period']}  承诺数: {r['commitments_in_period']}",
             f"合格交付(独审通过且送达): {q['value'] if q['value'] is not None else 'unknown'}"
             f"  可观测(非定义值): {q['observable_not_definition']}"]
    for gap in q["gaps"]:
        lines.append(f"  缺口: {gap}")
    iv = m["interventions"]
    lines.append(f"1 干预次数: {iv['value'] if iv['value'] is not None else 'unknown'}"
                 f" (分母承诺 {iv.get('denominator_commitments')})")
    for gap in iv["gaps"]:
        lines.append(f"  缺口: {gap}")
    rc = m["error_recurrence_rate"]
    lines.append(f"2 同类错误复发率: "
                 f"{rc['value'] if rc['value'] is not None else 'unknown'}"
                 f" ({rc['status']}; 分子={rc['numerator']} 分母={rc['denominator']}"
                 f" 覆盖={rc['coverage']})"
                 f"  可观测(非定义值): {rc['observable_not_definition']}")
    for gap in rc["gaps"]:
        lines.append(f"  缺口: {gap}")
    cols = m["qualified_delivery_cost"]["columns_separate_never_summed"]
    lines.append("3 合格交付成本(三列分列,不合成):")
    lines.append(f"  现金: {cols['cash']['by_currency'] or 'unknown'}")
    for gap in cols["cash"]["gaps"]:
        lines.append(f"  缺口: {gap}")
    lines.append(f"  逐通道额度消耗%: "
                 f"{cols['quota']['consumption_pct_by_channel'] or 'unknown'}"
                 f" ({cols['quota']['status']}; 当前剩余%快照非消耗: "
                 f"{cols['quota']['observable_not_definition']['当前剩余%快照(非消耗)']})")
    for gap in cols["quota"]["gaps"]:
        lines.append(f"  缺口: {gap}")
    lines.append(f"  逐模型usage tokens: {cols['usage']['total_tokens_by_model'] or 'unknown'}")
    lines.append(f"  逐通道usage tokens: {cols['usage']['total_tokens_by_channel'] or 'unknown'}"
                 f"  无有效通道单列: {cols['usage']['tokens_without_valid_channel']}"
                 f"  通道覆盖: {cols['usage']['channel_coverage']}")
    for gap in cols["usage"]["gaps"]:
        lines.append(f"  缺口: {gap}")
    lines.append(f"  逐合格件: {m['qualified_delivery_cost']['per_qualified_piece'] or 'unknown'}")
    for gap in m["qualified_delivery_cost"]["gaps"]:
        lines.append(f"  缺口: {gap}")
    dt = m["delivery_time"]
    lines.append(f"4 交付时间: 中位数={dt['median_seconds'] if dt['median_seconds'] is not None else 'unknown'}"
                 f" 最长={dt['max_seconds'] if dt['max_seconds'] is not None else 'unknown'}"
                 f" n={dt['n']} 剔除={dt['excluded_missing_timestamps']}")
    if "observable_not_definition" in dt:
        lines.append(f"  可观测代理(非定义值): {dt['observable_not_definition']}")
    for gap in dt["gaps"]:
        lines.append(f"  缺口: {gap}")
    return "\n".join(lines)


def selftest():
    import contextlib
    import io
    import tempfile
    checks = []

    def chk(name, cond):
        checks.append((name, bool(cond)))

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "learning").mkdir()
        (td / "learning" / "eval_cases.jsonl").write_text('{"id":"e1"}\n', encoding="utf-8")
        (td / "r1.json").write_text(json.dumps({"result": "pass", "at": "2026-12-19T12:00:00+08:00"}))
        base = {"创建时间": "2026-12-19T10:00:00+08:00", "状态": "完成", "审查回执": "r1.json",
                "送达时间": "2026-12-19T13:00:00+08:00", "干预次数": 2,
                "迁移留痕": [{"action": "claim", "at": "2026-12-19T11:00:00+08:00"},
                             {"action": "adjudicate 待审→完成", "at": "2026-12-19T12:30:00+08:00"}]}
        item2 = dict(base, 干预次数=1, 送达时间="2026-12-19T15:00:00+08:00")
        ledger = {"commitments": [base, item2], "batches": []}
        (td / "commitments.json").write_text(json.dumps(ledger, ensure_ascii=False))
        (td / "cost-ledger.jsonl").write_text("\n".join(json.dumps(r) for r in [
            {"kind": "cash-bill", "amount": 10, "currency": "CNY", "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": 2, "currency": "USD", "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "ccusage-daily-estimate", "estimatedCostUsd": 99, "countInTotals": False,
             "model": "m1", "tokens": {"total": 999}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "initial-snapshot", "countInTotals": True, "model": "m1",
             "tokens": {"total": 1000}, "ts": "2026-12-19T12:00:00+08:00"},
        ]))
        (td / "quota-live.json").write_text(json.dumps(
            {"fetched_at": "2026-12-19T12:00:00Z",
             "providers": [{"provider": "glm", "ok": True, "lanes": [{"remain_week_pct": 0}]}]}))
        r = compute(td / "commitments.json", td, td)
        m = r["metrics"]
        chk("qualified known=2", r["qualified_deliveries"]["value"] == 2)
        chk("interventions=3 known", m["interventions"]["value"] == 3 and m["interventions"]["status"] == "known")
        chk("delivery median 3h", m["delivery_time"]["median_seconds"] == 3 * 3600)
        cols = m["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("cash per currency separate", cols["cash"]["by_currency"] == {"CNY": 10, "USD": 2})
        chk("estimate not in usage", cols["usage"]["total_tokens_by_model"] == {"m1": 1000})
        chk("quota consumption unknown", cols["quota"]["consumption_pct_by_channel"] is None)
        chk("per piece cash", m["qualified_delivery_cost"]["per_qualified_piece"]
            ["cash_by_currency_per_piece"] == {"CNY": 5.0, "USD": 1.0})
        chk("recurrence unknown", m["error_recurrence_rate"]["value"] is None)
        blob = json.dumps(r, ensure_ascii=False)
        chk("no summed total cost key", "total_cost" not in blob and "总成本" not in blob)
        chk("no abs path leaked", str(td) not in blob)
        chk("usage gap no-channel model-split",
            any("无通道字段" in g and "模型分列" in g for g in cols["usage"]["gaps"]))

        def run(items, cost_rows=None, receipts=None):
            for name, doc in (receipts or {}).items():
                (td / name).write_text(json.dumps(doc, ensure_ascii=False))
            (td / "commitments.json").write_text(
                json.dumps({"commitments": items, "batches": []}, ensure_ascii=False))
            if cost_rows is not None:
                (td / "cost-ledger.jsonl").write_text(
                    "\n".join(x if isinstance(x, str) else json.dumps(x) for x in cost_rows))
            return compute(td / "commitments.json", td, td)

        # 缺字段夹具：全 unknown 不按零
        r2 = run([{"创建时间": "2026-12-19T10:00:00+08:00", "状态": "完成",
                   "审查回执": "r1.json", "迁移留痕": []}])
        chk("missing delivered -> qualified unknown", r2["qualified_deliveries"]["value"] is None)
        chk("missing intervention -> unknown not 0", r2["metrics"]["interventions"]["value"] is None)
        chk("missing timestamps -> delivery unknown", r2["metrics"]["delivery_time"]["median_seconds"] is None)
        chk("human render has unknown", "unknown" in render_human(r2))
        chk("missing delivered excluded counts reviewed",
            r2["metrics"]["delivery_time"]["excluded_missing_timestamps"] == 1)

        # P1 部分送达：2件审过仅1件送达 -> partial value=None gaps点名 逐件unknown excluded=1
        no_deliver = {k: v for k, v in base.items() if k != "送达时间"}
        rp1 = run([base, no_deliver])
        q1 = rp1["qualified_deliveries"]
        chk("P1 partial delivered -> value None partial",
            q1["value"] is None and q1["status"] == "partial")
        chk("P1 gaps name missing count",
            any("缺送达" in g and "1件" in g for g in q1["gaps"]))
        chk("P1 per-piece cost unknown",
            rp1["metrics"]["qualified_delivery_cost"]["per_qualified_piece"] is None)
        d1 = rp1["metrics"]["delivery_time"]
        chk("P1 delivery partial excluded=1",
            d1["status"] == "partial" and d1["n"] == 1
            and d1["excluded_missing_timestamps"] == 1)

        # P2 送达早于回执 at -> 不计合格
        rp2 = run([dict(base, 送达时间="2026-12-19T11:30:00+08:00")])
        chk("P2 delivered before receipt -> value None",
            rp2["qualified_deliveries"]["value"] is None
            and any("早于回执" in g for g in rp2["qualified_deliveries"]["gaps"]))
        chk("P2 delivery unknown excluded=1",
            rp2["metrics"]["delivery_time"]["median_seconds"] is None
            and rp2["metrics"]["delivery_time"]["excluded_missing_timestamps"] == 1)
        # P2b 回执 at 缺失 -> 时序未知不计合格
        rp2b = run([dict(base, 审查回执="r-noat.json")],
                   receipts={"r-noat.json": {"result": "pass"}})
        chk("P2b receipt at missing -> value None timing unknown",
            rp2b["qualified_deliveries"]["value"] is None
            and any("时序未知" in g for g in rp2b["qualified_deliveries"]["gaps"])
            and rp2b["metrics"]["delivery_time"]["excluded_missing_timestamps"] == 1)

        # P3 双读冲突：result=pass + verdict 有条件/否定 -> 不判 pass 不计合格
        rp3 = run([dict(base, 审查回执="r-cond.json")],
                   receipts={"r-cond.json": {"result": "pass", "verdict": "有条件通过",
                                             "at": "2026-12-19T12:00:00+08:00"}})
        chk("P3 pass+conditional verdict -> not qualified",
            rp3["qualified_deliveries"]["value"] == 0
            and rp3["qualified_deliveries"]["observable_not_definition"]
                ["完成且回执 conditional 件数"] == 1)
        rp3b = run([dict(base, 审查回执="r-neg.json")],
                    receipts={"r-neg.json": {"result": "pass", "verdict": "未通过",
                                              "at": "2026-12-19T12:00:00+08:00"}})
        chk("P3b pass+negation verdict -> rejected not qualified",
            rp3b["qualified_deliveries"]["value"] == 0
            and rp3b["qualified_deliveries"]["observable_not_definition"]
                ["完成且回执封驳/否定件数"] == 1)
        chk("P3c classify dual-read table",
            classify_values("partial", "有条件通过") == "conditional"
            and classify_values("pass", "通过（条件1闭环，无本批条件）") == "pass"
            and classify_values("pass", "无条件通过") == "pass"
            and classify_values("暂缓通过", None) == "conditional"
            and classify_values("不通过", None) == "rejected"
            and classify_values("未封驳", None) == "other")

        # 条件2：estimate+countInTotals=true 不进 usage；cash bool/空币种畸形；
        # 负干预不报 known；畸形行 gaps 明标
        rp4 = run([dict(base, 干预次数=-5)], cost_rows=[
            {"kind": "ccusage-daily-estimate", "countInTotals": True, "model": "m1",
             "tokens": {"total": 999}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "initial-snapshot", "countInTotals": True, "model": "m1",
             "tokens": {"total": 1000}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": True, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": 5, "currency": "  ",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": float("inf"), "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
        ])
        cols4 = rp4["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P4 estimate countInTotals=true excluded from usage",
            cols4["usage"]["total_tokens_by_model"] == {"m1": 1000}
            and any("estimate" in g for g in cols4["usage"]["gaps"]))
        chk("P4 bool/blank-currency/inf cash not known",
            cols4["cash"]["by_currency"] is None and cols4["cash"]["status"] == "unknown"
            and any("畸形" in g for g in cols4["cash"]["gaps"]))
        chk("P4 negative intervention unknown malformed gap",
            rp4["metrics"]["interventions"]["value"] is None
            and any("畸形" in g for g in rp4["metrics"]["interventions"]["gaps"]))
        rp4b = run([base], cost_rows=[
            {"kind": "cash-bill", "amount": 10, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": "x", "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            "not-json{{{",
            {"kind": "initial-snapshot", "countInTotals": True, "model": "m1",
             "tokens": {"total": True}, "ts": "2026-12-19T12:00:00+08:00"},
        ])
        cols4b = rp4b["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P4b valid+malformed cash -> partial",
            cols4b["cash"]["status"] == "partial"
            and cols4b["cash"]["by_currency"] == {"CNY": 10})
        chk("P4b malformed usage/cost lines gaps",
            cols4b["usage"]["total_tokens_by_model"] is None
            and any("畸形" in g for g in cols4b["usage"]["gaps"]))

        # 复核条件：estimate 大小写不敏感（usage 排除与估算行计数两处）
        rp6 = run([base], cost_rows=[
            {"kind": "ESTIMATE-x", "countInTotals": True, "model": "m",
             "tokens": {"total": 555}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "initial-snapshot", "countInTotals": True, "model": "m",
             "tokens": {"total": 100}, "ts": "2026-12-19T12:00:00+08:00"},
        ])
        cols6 = rp6["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P6 ESTIMATE uppercase excluded from usage + counted estimate row",
            cols6["usage"]["total_tokens_by_model"] == {"m": 100}
            and cols6["cash"]["observable_not_definition"]["估算行数(不计现金)"] == 1)

        # 复核条件：窗口上界 cutoff<=ts<=now，承诺与成本行同窗（ts==now 计入）
        run([base, {"创建时间": "2020-01-01T00:00:00+00:00", "状态": "待派",
                    "干预次数": 0, "迁移留痕": []}],
            cost_rows=[
                {"kind": "cash-bill", "amount": 99, "currency": "CNY",
                 "ts": "2026-12-19T12:00:00+08:00"},
                {"kind": "cash-bill", "amount": 7, "currency": "CNY",
                 "ts": "2020-01-01T00:00:00+00:00"},
                {"kind": "cash-bill", "amount": 5, "currency": "CNY",
                 "ts": "2019-12-20T00:00:00+00:00"},
            ])
        rp7 = compute(td / "commitments.json", td, td, days=7,
                      now=parse_ts("2020-01-01T00:00:00+00:00"))
        cols7 = rp7["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P7 window upper bound commitments+cost same window ts==now in",
            rp7["commitments_in_period"] == 1
            and cols7["cash"]["by_currency"] == {"CNY": 7})

        # 指南15返工条件1/2+同类：estimate 大小写变体两处统一排除并 gaps 点名；
        # cash 负金额畸形不计不抵减；Cash-Bill kind 变体同认、币种归一合并
        rp8 = run([base], cost_rows=[
            {"kind": "daily-Estimate", "countInTotals": True, "model": "m1",
             "tokens": {"total": 999}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "ESTIMATE", "countInTotals": True, "model": "m1",
             "tokens": {"total": 888}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "initial-snapshot", "countInTotals": True, "model": "m1",
             "tokens": {"total": 1000}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": -30, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "Cash-Bill", "amount": 10, "currency": "cny",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": 5, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
        ])
        cols8 = rp8["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P8 estimate case variants excluded usage gaps name 2 rows",
            cols8["usage"]["total_tokens_by_model"] == {"m1": 1000}
            and any("已排除2行 estimate" in g for g in cols8["usage"]["gaps"]))
        chk("P8 negative cash malformed not offset, kind/currency case merged",
            cols8["cash"]["status"] == "partial"
            and cols8["cash"]["by_currency"] == {"CNY": 15}
            and any("1行 cash-bill 畸形" in g for g in cols8["cash"]["gaps"]))
        rp8b = run([base], cost_rows=[
            {"kind": "ESTIMATE", "countInTotals": False, "model": "m1",
             "tokens": {"total": 999}, "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash-bill", "amount": -30, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
        ])
        cols8b = rp8b["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P8b negative-only cash unknown malformed gap, ESTIMATE row counted",
            cols8b["cash"]["status"] == "unknown"
            and cols8b["cash"]["by_currency"] is None
            and any("畸形" in g for g in cols8b["cash"]["gaps"])
            and cols8b["cash"]["observable_not_definition"]["估算行数(不计现金)"] == 1)

        # 指南16小补：cash_bill/非字符串kind gaps明标不计现金；
        # 额度剩余%>100畸形排除+gaps（与负数同口径）
        rp9 = run([base], cost_rows=[
            {"kind": "cash_bill", "amount": 50, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": 123, "amount": 60, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": ["cash-bill"], "amount": 70, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"amount": 80, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "mystery-kind", "amount": 90, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
        ])
        cols9 = rp9["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P9 cash_bill/non-string/unknown kind not cash, gaps counted",
            cols9["cash"]["status"] == "unknown"
            and cols9["cash"]["by_currency"] is None
            and any("1行 kind=cash_bill" in g for g in cols9["cash"]["gaps"])
            and any("4行成本行 kind 非字符串" in g
                    for g in cols9["cash"]["gaps"]))
        rp9b = run([base], cost_rows=[
            {"kind": "cash-bill", "amount": 10, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
            {"kind": "cash_bill", "amount": 50, "currency": "CNY",
             "ts": "2026-12-19T12:00:00+08:00"},
        ])
        cols9b = rp9b["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        chk("P9b valid cash + cash_bill -> partial, underscore not summed",
            cols9b["cash"]["status"] == "partial"
            and cols9b["cash"]["by_currency"] == {"CNY": 10}
            and any("cash_bill" in g for g in cols9b["cash"]["gaps"]))
        _quota_before = (td / "quota-live.json").read_text(encoding="utf-8")
        (td / "quota-live.json").write_text(json.dumps(
            {"fetched_at": "2026-12-19T12:00:00Z", "providers": [
                {"provider": "glm", "ok": True,
                 "lanes": [{"remain_week_pct": 150},
                           {"remain_week_pct": 40}]},
                {"provider": "minimax", "ok": True,
                 "lanes": [{"remain_week_pct": 101}]},
                {"provider": "kimi", "ok": True,
                 "lanes": [{"remain_week_pct": True},
                           {"remain_week_pct": 30}]},
            ]}))
        rp9c = compute(td / "commitments.json", td, td)
        cols9c = rp9c["metrics"]["qualified_delivery_cost"]["columns_separate_never_summed"]
        _snap9 = cols9c["quota"]["observable_not_definition"]["当前剩余%快照(非消耗)"]
        chk("P9c quota >100 excluded gaps, all-over100 provider absent",
            _snap9 == {"glm": 40, "kimi": 30}
            and any("2条额度剩余%>100" in g for g in cols9c["quota"]["gaps"])
            and any("非有限数" in g for g in cols9c["quota"]["gaps"]))
        (td / "quota-live.json").write_text(_quota_before, encoding="utf-8")

        # 指南落地17：送达多处一致才计合格，不一致不假绿 gaps 点名
        rp10 = run([dict(base, 送达记录=[{"at": "2026-12-19T13:00:00+08:00",
                                          "channel": "主聊天",
                                          "evidence": "msg-1"}])])
        chk("P10 delivered both places consistent -> qualified",
            rp10["qualified_deliveries"]["value"] == 1)
        rp10b = run([dict(base, 送达记录=[{"at": "2026-12-19T14:00:00+08:00",
                                           "channel": "主聊天",
                                           "evidence": "msg-1"}])])
        q10b = rp10b["qualified_deliveries"]
        chk("P10b delivered places mismatch -> not qualified gaps excluded",
            q10b["value"] is None
            and any("不一致" in g and "1件" in g for g in q10b["gaps"])
            and q10b["observable_not_definition"]["审过送达字段不一致件数"] == 1
            and rp10b["metrics"]["delivery_time"]["median_seconds"] is None
            and rp10b["metrics"]["delivery_time"]
                ["excluded_missing_timestamps"] == 1)
        rp10c = run([dict(base, 送达时间="garbage",
                          送达记录=[{"at": "2026-12-19T13:00:00+08:00",
                                     "channel": "主聊天",
                                     "evidence": "msg-1"}])])
        chk("P10c one place garbage other good -> inconsistent not green",
            rp10c["qualified_deliveries"]["value"] is None
            and rp10c["qualified_deliveries"]["observable_not_definition"]
                ["审过送达字段不一致件数"] == 1)
        rp10d = run([dict(base, delivered_at="2026-12-19T15:00:00+08:00")])
        chk("P10d delivered_at alias mismatch -> inconsistent",
            rp10d["qualified_deliveries"]["value"] is None
            and any("不一致" in g
                    for g in rp10d["qualified_deliveries"]["gaps"]))
        _record_only = {k: v for k, v in base.items() if k != "送达时间"}
        rp10e = run([dict(_record_only,
                          送达记录=[{"at": "2026-12-19T13:00:00+08:00",
                                     "channel": "主聊天",
                                     "evidence": "msg-1"}])])
        chk("P10e record-only legacy single source still qualified",
            rp10e["qualified_deliveries"]["value"] == 1)
        rp10f = run([base, dict(base, 送达记录=[
            {"at": "2026-12-19T16:00:00+08:00", "channel": "主聊天",
             "evidence": "msg-2"}])])
        chk("P10f one qualified one inconsistent -> partial value None",
            rp10f["qualified_deliveries"]["value"] is None
            and rp10f["qualified_deliveries"]["status"] == "partial"
            and rp10f["metrics"]["delivery_time"]["n"] == 1
            and rp10f["metrics"]["delivery_time"]
                ["excluded_missing_timestamps"] == 1)

        # 条件3：CLI 边界 exit2 无堆栈（argparse error 以 SystemExit(2) 呈现）
        def cli_exit(argv):
            try:
                with contextlib.redirect_stderr(io.StringIO()), \
                        contextlib.redirect_stdout(io.StringIO()):
                    return main(argv)
            except SystemExit as e:
                return e.code
        chk("P5 days over limit exit2", cli_exit(["--days", "36501"]) == 2)
        chk("P5 days huge exit2 no overflow", cli_exit(["--days", "999999999"]) == 2)
        chk("P5 now garbage exit2 no fallback",
            cli_exit(["--now", "garbage", "--days", "7"]) == 2
            and cli_exit(["--now", "garbage"]) == 2)
        chk("P5 days at limit ok",
            cli_exit(["--days", "36500", "--ledger", str(td / "commitments.json"),
                      "--receipts-dir", str(td), "--data-dir", str(td), "--json"]) == 0)

        # 指南落地18时区口径：naive 按 +08（与写侧统一，原 UTC 差
        # 8 小时）、纯日期午夜 +08、Z/带偏移按时刻值不变
        chk("P11 naive parse_ts is +08 not UTC",
            parse_ts("2026-12-19T13:00:00")
            == parse_ts("2026-12-19T13:00:00+08:00")
            == parse_ts("2026-12-19T05:00:00Z")
            and parse_ts("2026-12-19T13:00:00")
            != parse_ts("2026-12-19T13:00:00+00:00"))
        chk("P11 pure date is midnight +08",
            parse_ts("2026-12-19")
            == parse_ts("2026-12-19T00:00:00+08:00")
            == parse_ts("2026-12-18T16:00:00Z"))
        # naive 送达 13:00 按 +08 晚于回执 12:00+08 合格；旧 UTC
        # 口径会读成 21:00+08 亦合格但交付时长多 8 小时——以
        # median 锁口径（claim 11:00+08 -> naive 送达 13:00+08
        # 共 2 小时，旧口径为 10 小时）
        rp11 = run([dict(base, 创建时间="2026-12-19T10:00:00",
                         送达时间="2026-12-19T13:00:00")])
        chk("P11 naive created/delivered +08 qualified median 2h",
            rp11["qualified_deliveries"]["value"] == 1
            and rp11["metrics"]["delivery_time"]["median_seconds"]
            == 2 * 3600)

        # 指南落地20：干预读侧逐条校验（同写侧口径）+双键不遮蔽
        _iv = {"at": "2026-12-19T12:00:00+08:00", "kind": "催办",
               "by": "尚书", "note": "催进度"}
        _iv2 = dict(_iv, kind="纠错", note="纠正口径")
        chk("P12 valid entries + count=len ok, count-only legacy ok",
            intervention_assessment({"干预记录": [_iv, _iv2],
                                     "干预次数": 2}) == (2, "ok")
            and intervention_assessment({"干预次数": 3}) == (3, "ok")
            and intervention_assessment({"干预记录": [_iv]}) == (1, "ok"))
        chk("P12 garbage dict/non-dict entry malformed whole item",
            intervention_assessment({"干预记录": [{}],
                                     "干预次数": 1}) == (None, "malformed")
            and intervention_assessment(
                {"干预记录": [_iv, "垃圾"], "干预次数": 2})
            == (None, "malformed"))
        chk("P12 at unparseable/non-string malformed",
            all(intervention_assessment(
                    {"干预记录": [dict(_iv, at=bad)], "干预次数": 1})
                == (None, "malformed")
                for bad in ("garbage", "", 123, None)))
        chk("P12 kind outside whitelist/with spaces malformed",
            all(intervention_assessment(
                    {"干预记录": [dict(_iv, kind=bad)], "干预次数": 1})
                == (None, "malformed")
                for bad in ("表扬", " 催办", "催办 ", "", None))
            and all(intervention_assessment(
                        {"干预记录": [dict(_iv, kind=k)], "干预次数": 1})
                    == (1, "ok")
                    for k in ("催办", "纠错", "改派", "补信息", "其他")))
        chk("P12 by empty/non-string, note non-string/empty malformed",
            all(intervention_assessment(
                    {"干预记录": [dict(_iv, **bad)], "干预次数": 1})
                == (None, "malformed")
                for bad in ({"by": ""}, {"by": "  "}, {"by": 123},
                            {"note": 123}, {"note": ""}, {"note": None})))
        chk("P12 dual keys both non-empty/inconsistent malformed",
            intervention_assessment({"干预记录": [_iv],
                                     "interventions": [_iv, _iv2],
                                     "干预次数": 1}) == (None, "malformed")
            and intervention_assessment({"干预记录": [_iv],
                                         "interventions": [dict(_iv)],
                                         "干预次数": 1})
            == (None, "malformed")
            and intervention_assessment({"干预记录": [],
                                         "interventions": [_iv],
                                         "干预次数": 1})
            == (None, "malformed")
            and intervention_assessment({"干预记录": [_iv],
                                         "interventions": "不是列表",
                                         "干预次数": 1})
            == (None, "malformed"))
        chk("P12 empty/None alias passes, alias-only legacy validated",
            intervention_assessment({"干预记录": [_iv],
                                     "interventions": [],
                                     "干预次数": 1}) == (1, "ok")
            and intervention_assessment({"干预记录": [],
                                         "interventions": [],
                                         "干预次数": 0}) == (0, "ok")
            and intervention_assessment({"干预记录": [_iv],
                                         "interventions": None,
                                         "干预次数": 1}) == (1, "ok")
            and intervention_assessment({"interventions": [_iv, _iv2],
                                         "干预次数": 2}) == (2, "ok")
            and intervention_assessment({"interventions": [{}],
                                         "干预次数": 1})
            == (None, "malformed"))
        rp12 = run([dict(base, 干预记录=[{}], 干预次数=1)])
        chk("P12 malformed entry -> interventions unknown gaps named",
            rp12["metrics"]["interventions"]["value"] is None
            and rp12["metrics"]["interventions"]
                ["observable_not_definition"]["干预字段畸形承诺数"] == 1
            and any("畸形" in g and "条目形状坏" in g
                    for g in rp12["metrics"]["interventions"]["gaps"]))
        rp12b = run([dict(base, 干预记录=[_iv, _iv2], 干预次数=2,
                          interventions=[])])
        chk("P12 valid history + empty alias -> known=2",
            rp12b["metrics"]["interventions"]["value"] == 2
            and rp12b["metrics"]["interventions"]["status"] == "known")

        # 指南落地21：usage 逐通道分列（channel/通道，只认真读行）
        def usage_row(tot, **kw):
            return dict({"kind": "initial-snapshot", "countInTotals": True,
                         "model": "m1", "tokens": {"total": tot},
                         "ts": "2026-12-19T12:00:00+08:00"}, **kw)

        def usage_col(rows):
            return run([base], cost_rows=rows)["metrics"][
                "qualified_delivery_cost"]["columns_separate_never_summed"]["usage"]

        u = usage_col([usage_row(100, channel="glm"),
                       usage_row(50, 通道="glm"),
                       usage_row(30, channel="minimax")])
        chk("P13 all-channel per-channel summed, model kept, no no-channel gap",
            u["total_tokens_by_channel"] == {"glm": 150, "minimax": 30}
            and u["total_tokens_by_model"] == {"m1": 180}
            and u["tokens_without_valid_channel"] == 0
            and u["channel_coverage"] == {"usage_rows_counted": 3,
                                          "rows_with_channel": 3,
                                          "rows_without_channel": 0,
                                          "rows_malformed_channel": 0}
            and not any("无通道" in g or "无有效通道" in g for g in u["gaps"])
            and u["status"] == "partial")
        u = usage_col([usage_row(100, channel="glm"), usage_row(40)])
        chk("P13 mixed known-channel + no-channel single column gaps",
            u["total_tokens_by_channel"] == {"glm": 100}
            and u["tokens_without_valid_channel"] == 40
            and u["total_tokens_by_model"] == {"m1": 140}
            and any("逐通道仅已知部分" in g and "1/2行" in g
                    and "不冒充逐通道全量" in g for g in u["gaps"]))
        u = usage_col([usage_row(70), usage_row(30, provider="glm")])
        chk("P13 no-channel stock unchanged, provider alias not recognized",
            u["total_tokens_by_channel"] is None
            and u["tokens_without_valid_channel"] == 100
            and u["total_tokens_by_model"] == {"m1": 100}
            and u["status"] == "partial"
            and any("usage 行无通道字段，现以模型分列、非逐通道" in g
                    for g in u["gaps"]))
        u = usage_col([usage_row(100, channel=" glm ", 通道="glm")])
        chk("P13 dual keys consistent after strip counted once",
            u["total_tokens_by_channel"] == {"glm": 100}
            and u["tokens_without_valid_channel"] == 0
            and u["channel_coverage"]["rows_malformed_channel"] == 0)
        u = usage_col([usage_row(100, channel="glm", 通道="minimax"),
                       usage_row(10, channel="glm")])
        chk("P13 dual keys inconsistent malformed not in channel, model kept",
            u["total_tokens_by_channel"] == {"glm": 10}
            and u["tokens_without_valid_channel"] == 100
            and u["total_tokens_by_model"] == {"m1": 110}
            and u["channel_coverage"]["rows_malformed_channel"] == 1
            and any("通道字段畸形" in g and "不计入逐通道" in g
                    for g in u["gaps"])
            and any("逐通道仅已知部分" in g for g in u["gaps"]))
        u = usage_col([usage_row(10, channel=""), usage_row(10, channel="  "),
                       usage_row(10, 通道=123), usage_row(10, channel=None),
                       usage_row(10, channel=["glm"]),
                       usage_row(10, channel=True),
                       usage_row(10, channel="glm", 通道="")])
        chk("P13 malformed channel values excluded from channel gaps named",
            u["total_tokens_by_channel"] is None
            and u["tokens_without_valid_channel"] == 70
            and u["total_tokens_by_model"] == {"m1": 70}
            and u["channel_coverage"]["rows_malformed_channel"] == 7
            and any("7行 usage 通道字段畸形" in g for g in u["gaps"])
            and any("无有效通道字段，现以模型分列、非逐通道" in g
                    for g in u["gaps"]))
        u = usage_col([dict(usage_row(999, channel="glm"),
                            kind="ccusage-daily-estimate"),
                       usage_row(100, channel="glm")])
        chk("P13 estimate row with channel not in per-channel",
            u["total_tokens_by_channel"] == {"glm": 100}
            and u["total_tokens_by_model"] == {"m1": 100}
            and u["channel_coverage"]["usage_rows_counted"] == 1
            and any("estimate" in g for g in u["gaps"]))
        chk("P13 channel assessment table",
            _channel_assessment({}) == (None, "missing")
            and _channel_assessment({"provider": "glm"}) == (None, "missing")
            and _channel_assessment({"channel": "GLM", "通道": "glm"})
            == (None, "malformed")
            and _channel_assessment({"通道": " glm "}) == ("glm", "ok"))
        # 指南落地22：额度起止双读数读侧 + 空 usage gaps 不冗余
        def snap(ts, *providers):
            return {"fetched_at": ts, "providers": list(providers)}

        def prov(name, pct, ok=True):
            return {"provider": name, "ok": ok,
                    "lanes": [{"remain_week_pct": pct}] if pct is not None else None}

        def quota_col(history=None, items=None, **kw):
            hist_path = td / "quota-history.jsonl"
            if history is None:
                hist_path.unlink(missing_ok=True)
            else:
                hist_path.write_text("\n".join(
                    x if isinstance(x, str) else json.dumps(x)
                    for x in history), encoding="utf-8")
            run(items or [base])
            r = compute(td / "commitments.json", td, td, **kw)
            return r, r["metrics"]["qualified_delivery_cost"][
                "columns_separate_never_summed"]["quota"]

        t1, t2 = "2026-12-19T10:00:00+08:00", "2026-12-19T18:00:00+08:00"
        # 双读数正常（乱序行+同时刻一致重复+ok=false 不拖 partial）
        rq, q = quota_col([
            snap(t2, prov("glm", 50), prov("minimax", 60), prov("kimi", None, ok=False)),
            snap(t1, prov("glm", 80), prov("minimax", 60)),
            snap(t1, prov("glm", 80)),
        ], items=[base, item2])
        chk("P14 dual readings consumption known, dup-consistent dedup, ok=false ignored",
            q["status"] == "known"
            and q["consumption_pct_by_channel"] == {"glm": 30, "minimax": 0}
            and q["gaps"] == [])
        chk("P14 per-piece quota consumption sync",
            rq["metrics"]["qualified_delivery_cost"]["per_qualified_piece"]
            ["quota_consumption_pct_per_piece"] == {"glm": 15.0, "minimax": 0.0})
        # 重置期末>期初：单 provider unknown 不报负；混合 partial 只列可算
        _, q = quota_col([snap(t1, prov("glm", 50)), snap(t2, prov("glm", 80))])
        chk("P14 reset final>first unknown no negative gaps named",
            q["status"] == "unknown" and q["consumption_pct_by_channel"] is None
            and any("glm" in g and "疑似额度重置" in g for g in q["gaps"]))
        _, q = quota_col([snap(t1, prov("glm", 50), prov("minimax", 90)),
                          snap(t2, prov("glm", 80), prov("minimax", 70))])
        chk("P14 reset mixed partial only calculable listed",
            q["status"] == "partial"
            and q["consumption_pct_by_channel"] == {"minimax": 20}
            and any("glm" in g and "重置" in g for g in q["gaps"]))
        # 单读数 / 无历史文件 / 历史为空：维持 unknown+null+原 gaps
        for label, hist in (("single", [snap(t1, prov("glm", 80))]),
                            ("no-file", None), ("empty", [])):
            _, q = quota_col(hist)
            chk(f"P14 {label} reading unknown null original gap",
                q["status"] == "unknown"
                and q["consumption_pct_by_channel"] is None
                and any("无统计期起止两读数" in g for g in q["gaps"]))
        _, q = quota_col([snap(t1, prov("glm", 80))])
        chk("P14 single reading gaps name provider",
            any("glm" in g and "只有一个有效读数" in g for g in q["gaps"]))
        # 畸形行计数不毒化：可算照列 partial
        _, q = quota_col([
            snap(t1, prov("glm", 80)), snap(t2, prov("glm", 50)),
            "not-json{{{", "[1,2]",
            {"fetched_at": "garbage", "providers": []},
            {"fetched_at": t1, "providers": {"glm": 1}},
        ])
        chk("P14 malformed history lines counted partial not poisoned",
            q["status"] == "partial"
            and q["consumption_pct_by_channel"] == {"glm": 30}
            and any("额度历史4行畸形" in g for g in q["gaps"]))
        # 同时刻不一致：整 provider unknown，另一 provider 照算 partial
        _, q = quota_col([
            snap(t1, prov("glm", 80), prov("minimax", 90)),
            snap(t1, prov("glm", 70)),
            snap(t2, prov("glm", 50), prov("minimax", 70)),
        ])
        chk("P14 same-ts inconsistent provider unknown not first-wins",
            q["status"] == "partial"
            and q["consumption_pct_by_channel"] == {"minimax": 20}
            and any("glm" in g and "不一致判畸形" in g for g in q["gaps"]))
        # 部分可算：单读数 provider 点名
        _, q = quota_col([snap(t1, prov("glm", 80), prov("kimi", 40)),
                          snap(t2, prov("glm", 50))])
        chk("P14 partial calculable gaps name uncalculable",
            q["status"] == "partial"
            and q["consumption_pct_by_channel"] == {"glm": 30}
            and any("kimi" in g and "只有一个有效读数" in g for g in q["gaps"]))
        # 畸形 lane：排除计数、有效 min 照算、降 partial；全畸形 provider 点名
        bad_lanes = {"provider": "glm", "ok": True, "lanes": [
            {"remain_week_pct": 150}, {"remain_week_pct": -5},
            {"remain_week_pct": "x"}, {"remain_week_pct": 80}]}
        _, q = quota_col([
            snap(t1, bad_lanes,
                 {"provider": "kimi", "ok": True,
                  "lanes": [{"remain_week_pct": 101}]}),
            snap(t2, prov("glm", 50)),
        ])
        chk("P14 malformed lanes counted excluded min kept partial",
            q["status"] == "partial"
            and q["consumption_pct_by_channel"] == {"glm": 30}
            and any("额度历史2条剩余%>100" in g for g in q["gaps"])
            and any("额度历史1条剩余%为负数" in g for g in q["gaps"])
            and any("额度历史1条剩余%在场但非有限数" in g for g in q["gaps"])
            and any("kimi" in g and "无有效剩余%读数" in g for g in q["gaps"]))
        # 窗口期：期外读数不进起止（期初取期内最早）
        _, q = quota_col([
            snap("2026-12-01T10:00:00+08:00", prov("glm", 99)),
            snap(t1, prov("glm", 80)), snap(t2, prov("glm", 50)),
        ], days=7, now=parse_ts("2026-12-19T20:00:00+08:00"))
        chk("P14 window excludes out-of-period reading",
            q["consumption_pct_by_channel"] == {"glm": 30})
        (td / "quota-history.jsonl").unlink(missing_ok=True)
        # 空 usage：只留无真读行+时间对齐，无通道冗余条；有行口径不变
        u = usage_col([])
        chk("P14 empty usage gaps not redundant",
            any("无 countInTotals 的 usage 真读行" in g for g in u["gaps"])
            and not any("无通道字段" in g or "无有效通道" in g
                        for g in u["gaps"])
            and any("时间与账本承诺期不完全对齐" in g for g in u["gaps"]))
        u = usage_col([dict(usage_row(999), kind="ccusage-daily-estimate")])
        chk("P14 estimate-only usage gaps not redundant",
            not any("无通道字段" in g for g in u["gaps"])
            and any("无 countInTotals 的 usage 真读行" in g for g in u["gaps"]))
        u = usage_col([usage_row(100)])
        chk("P14 usage rows without channel gap unchanged",
            any("usage 行无通道字段，现以模型分列、非逐通道" in g
                for g in u["gaps"]))
        # 指南落地23：provider 名 strip 归一（history+live 两处）
        _, q = quota_col([snap(t1, prov(" glm ", 80)),
                          snap(t2, prov("glm", 50))])
        chk("P15 history spaced provider same group known",
            q["status"] == "known"
            and q["consumption_pct_by_channel"] == {"glm": 30})
        _, q = quota_col([snap(t1, prov("glm", 80), prov("   ", 10)),
                          snap(t2, prov("glm", 50))])
        chk("P15 history blank provider malformed gaps partial",
            q["status"] == "partial"
            and q["consumption_pct_by_channel"] == {"glm": 30}
            and any("额度历史1条 provider 条目畸形" in g
                    for g in q["gaps"]))
        _live_before = (td / "quota-live.json").read_text(encoding="utf-8")
        (td / "quota-live.json").write_text(json.dumps(
            {"fetched_at": t2, "providers": [
                {"provider": " glm ", "ok": True,
                 "lanes": [{"remain_week_pct": 50}]},
                {"provider": "  ", "ok": True,
                 "lanes": [{"remain_week_pct": 10}]},
                {"provider": 7, "ok": True,
                 "lanes": [{"remain_week_pct": 10}]},
                {"provider": "  ", "ok": False, "lanes": []},
            ]}), encoding="utf-8")
        _, q = quota_col([snap(t1, prov("glm", 80)),
                          snap(t2, prov("glm", 50))])
        chk("P15 live spaced provider stripped blank malformed gaps",
            q["observable_not_definition"]["当前剩余%快照(非消耗)"]
            == {"glm": 50}
            and q["status"] == "partial"
            and any("当前快照2条 provider 条目畸形" in g
                    for g in q["gaps"]))
        (td / "quota-live.json").write_text(_live_before, encoding="utf-8")
        (td / "quota-history.jsonl").unlink(missing_ok=True)

        # 指南落地24：复发率读侧（隔离子目录，不与 td 回执累积混）
        def rec_run(name, eval_rows, receipts, items, **kw):
            sub = td / f"rec-{name}"
            (sub / "learning").mkdir(parents=True)
            if receipts is not None:
                (sub / "receipts").mkdir()
            if eval_rows is not None:
                (sub / "learning" / "eval_cases.jsonl").write_text(
                    "\n".join(x if isinstance(x, str)
                              else json.dumps(x, ensure_ascii=False)
                              for x in eval_rows), encoding="utf-8")
            for fname, doc in (receipts or {}).items():
                # ensure_ascii 默认转义孤代理夹具，落盘为 \ud800 串
                (sub / "receipts" / fname).write_text(
                    json.dumps(doc), encoding="utf-8")
            (sub / "commitments.json").write_text(
                json.dumps({"commitments": items, "batches": []},
                           ensure_ascii=False), encoding="utf-8")
            r = compute(sub / "commitments.json", sub / "receipts", sub, **kw)
            return r["metrics"]["error_recurrence_rate"]

        _at = "2026-12-19T12:00:00+08:00"
        _created = "2026-12-19T10:00:00+08:00"
        _eval_created = "2026-12-19T09:00:00+08:00"
        # 无类别：eval/回执/承诺皆无类别字段 -> unknown 不假绿
        rc = rec_run("nocat", [{"id": "e1", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at}},
                     [{"创建时间": _created}])
        chk("P16 no category anywhere unknown",
            rc["status"] == "unknown" and rc["value"] is None
            and rc["numerator"] is None and rc["denominator"] is None
            and rc["coverage"]["established_category_count"] == 0
            and any("无已立错误类别" in g for g in rc["gaps"]))
        # category 别名不认（不臆造字段名）
        rc = rec_run("alias", [{"id": "e1", "category": "类A", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "category": "类A"}},
                     [{"创建时间": _created, "category": "类A"}])
        chk("P16 category alias not recognized unknown",
            rc["status"] == "unknown" and rc["value"] is None
            and rc["coverage"]["established_category_count"] == 0)
        # 已立类别复发真算全覆盖 known：分子1/分母(只承诺2)=0.5，回执不进分母
        # 类别 strip 归一、双键一致计一次
        rc = rec_run("known", [{"id": "e1", "error_category": " 类A ", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "错误类别": "类A"},
                      "b.json": {"result": "pass", "at": _at,
                                 "error_category": "类A",
                                 "错误类别": " 类A "}},
                     [{"创建时间": _created, "error_category": "类A"},
                      {"创建时间": _created, "错误类别": "类A"}])
        chk("P16 established recurrence true calc known 1/2",
            rc["status"] == "known" and rc["value"] == 0.5
            and rc["numerator"] == 1 and rc["denominator"] == 2
            and rc["coverage"]["receipts_with_established_category"] == 2
            and rc["coverage"]["denominator_commitments"] == 2
            and rc["gaps"] == [])
        # 分母缺失：已立类别但无同类派工记录 -> unknown 不写0%
        rc = rec_run("nodenom", [{"id": "e1", "error_category": "类A", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at}},
                     [{"创建时间": _created}])
        chk("P16 denominator missing unknown not zero",
            rc["status"] == "unknown" and rc["value"] is None
            and rc["denominator"] is None
            and any("分母无记录" in g for g in rc["gaps"]))
        # 未立类别封驳不计分子也不计分母，全覆盖 known 0
        rc = rec_run("unestablished",
                     [{"id": "e1", "error_category": "类A", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类X"},
                      "b.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 unestablished rejected not numerator known 0/1",
            rc["status"] == "known" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and rc["observable_not_definition"]
                ["期内带未立类别封驳回执数(不计分子)"] == 1)
        # 畸形类别：非字符串/空/孤代理不计分子分母，partial gaps 点名
        rc = rec_run("malformed",
                     [{"id": "e1", "error_category": "类A", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"},
                      "b.json": {"result": "rejected", "at": _at,
                                 "error_category": 123},
                      "c.json": {"result": "pass", "at": _at,
                                 "错误类别": "  "},
                      "d.json": {"result": "rejected", "at": _at,
                                 "error_category": "\ud800"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 malformed categories excluded partial gaps",
            rc["status"] == "partial" and rc["value"] == 1.0
            and rc["numerator"] == 1 and rc["denominator"] == 1
            and any("3份回执错误类别畸形" in g for g in rc["gaps"])
            and any("仅已知覆盖部分" in g for g in rc["gaps"]))
        # 双键冲突判畸形不先到遮蔽
        rc = rec_run("dualconflict",
                     [{"id": "e1", "error_category": "类A", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A",
                                 "错误类别": "类B"},
                      "b.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 dual-key conflict malformed not numerator partial",
            rc["status"] == "partial" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and any("1份回执错误类别畸形" in g and "双键冲突" in g
                    for g in rc["gaps"]))
        # 统计期外排除：期外封驳回执/期外承诺不计，期内 known
        rc = rec_run("window",
                     [{"id": "e1", "error_category": "类A", "created_at": _eval_created}],
                     {"old.json": {"result": "rejected",
                                   "at": "2026-12-01T12:00:00+08:00",
                                   "error_category": "类A"},
                      "b.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": "2026-12-01T10:00:00+08:00",
                       "error_category": "类A"},
                      {"创建时间": _created, "error_category": "类A"}],
                     days=7, now=parse_ts("2026-12-19T20:00:00+08:00"))
        chk("P16 out-of-period excluded known 0/1",
            rc["status"] == "known" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and rc["coverage"]["receipts_in_period"] == 1)
        # 窗口期回执 at 不可判不猜归期 partial；部分覆盖明标覆盖数
        rc = rec_run("partial",
                     [{"id": "e1", "error_category": "类A", "created_at": _eval_created}, {"id": "e2", "created_at": _eval_created}],
                     {"a.json": {"result": "rejected",
                                 "error_category": "类A"},
                      "b.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"},
                      {"创建时间": _created}],
                     days=7, now=parse_ts("2026-12-19T20:00:00+08:00"))
        chk("P16 partial coverage marked not full",
            rc["status"] == "partial" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and any("仅已知覆盖部分" in g and "承诺类别覆盖1/2" in g
                    and "eval类别覆盖1/2" in g for g in rc["gaps"])
            and any("at 缺失/不可解析" in g for g in rc["gaps"]))
        # eval 畸形行已立集合不完整 partial；eval 文件缺失 unknown
        rc = rec_run("evalmalformed",
                     [{"id": "e1", "error_category": "类A", "created_at": _eval_created},
                      {"id": "e2", "error_category": 123, "created_at": _eval_created}, "not-json{{{"],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 eval malformed rows partial gaps",
            rc["status"] == "partial" and rc["value"] == 1.0
            and rc["numerator"] == 1 and rc["denominator"] == 1
            and any("eval_cases 2行畸形" in g for g in rc["gaps"]))
        rc = rec_run("noeval", None,
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 eval file missing unknown",
            rc["status"] == "unknown" and rc["value"] is None
            and any("eval_cases.jsonl 读不到" in g for g in rc["gaps"]))
        # 返工新例1：同一派工承诺+封驳回执双登记不双计分母 1/1
        rc = rec_run("dualreg",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "task_id": "T1", "error_category": "类A"}},
                     [{"id": "T1", "创建时间": _created,
                       "error_category": "类A"}])
        chk("P16 dual registration same dispatch known 1/1",
            rc["status"] == "known" and rc["value"] == 1.0
            and rc["numerator"] == 1 and rc["denominator"] == 1
            and rc["coverage"]["receipts_with_established_category"] == 1
            and rc["coverage"]["denominator_commitments"] == 1
            and rc["gaps"] == [])
        # 返工新例2：立例前（含等于已立时刻）封驳不计分子、承诺不计
        # 分母，observable 单列且不降 partial
        rc = rec_run("preestablish",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": "2026-12-19T11:00:00+08:00"}],
                     {"a.json": {"result": "rejected",
                                 "at": "2026-12-19T10:00:00+08:00",
                                 "error_category": "类A"},
                      "b.json": {"result": "rejected",
                                 "at": "2026-12-19T11:00:00+08:00",
                                 "error_category": "类A"},
                      "c.json": {"result": "pass",
                                 "at": "2026-12-19T13:00:00+08:00",
                                 "error_category": "类A"}},
                     [{"创建时间": "2026-12-19T10:30:00+08:00",
                       "error_category": "类A"},
                      {"创建时间": "2026-12-19T11:00:00+08:00",
                       "error_category": "类A"},
                      {"创建时间": "2026-12-19T12:00:00+08:00",
                       "error_category": "类A"}])
        chk("P16 pre-establishment rejected/commitment excluded known 0/1",
            rc["status"] == "known" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and rc["observable_not_definition"]
                ["立例前带已立类别封驳回执数(不计分子)"] == 2
            and rc["observable_not_definition"]
                ["立例前带已立类别承诺数(不计分母)"] == 2
            and rc["gaps"] == [])
        # 返工新例3：eval 无 created_at 已立时刻不可判 partial
        rc = rec_run("evalnocreated",
                     [{"id": "e1", "error_category": "类A"}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 eval no created_at timing unknown partial",
            rc["status"] == "partial" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and any("时序不可判" in g for g in rc["gaps"]))
        # 返工新例4：全期模式封驳回执 at 坏时序不可判 partial
        rc = rec_run("receiptatbad",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": "bad",
                                 "error_category": "类A"},
                      "b.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 receipt at bad full period timing unknown partial",
            rc["status"] == "partial" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and any("时序不可判" in g for g in rc["gaps"]))
        # 返工新例5：分子>分母 partial 点名不钳1
        rc = rec_run("numoverdenom",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"},
                      "b.json": {"result": "rejected",
                                 "at": "2026-12-19T13:00:00+08:00",
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 numerator over denominator partial not clamped",
            rc["status"] == "partial" and rc["value"] == 2.0
            and rc["numerator"] == 2 and rc["denominator"] == 1
            and any("超过同类派工分母" in g for g in rc["gaps"]))
        # 同类自查：全期带已立类别承诺创建时间坏不计分母 partial
        rc = rec_run("commitcreatedbad",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"},
                      {"创建时间": "bad", "error_category": "类A"}])
        chk("P16 commitment created bad full period partial",
            rc["status"] == "partial" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and any("创建时间" in g and "时序不可判" in g
                    for g in rc["gaps"]))
        # 同类自查：已立时刻取最早可解析值，坏 created_at 行不毒化
        rc = rec_run("earliestcreated",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": "2026-12-19T11:00:00+08:00"},
                      {"id": "e2", "error_category": "类A",
                       "created_at": _eval_created},
                      {"id": "e3", "error_category": "类A",
                       "created_at": "bad"}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 established at earliest parseable created_at known 1/1",
            rc["status"] == "known" and rc["value"] == 1.0
            and rc["numerator"] == 1 and rc["denominator"] == 1
            and rc["gaps"] == [])
        # 同类自查：每类别已立时刻独立门控
        rc = rec_run("percategory",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created},
                      {"id": "e2", "error_category": "类B",
                       "created_at": "2026-12-19T13:00:00+08:00"}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"},
                      "b.json": {"result": "rejected", "at": _at,
                                 "error_category": "类B"}},
                     [{"创建时间": _created, "error_category": "类A"},
                      {"创建时间": "2026-12-19T14:00:00+08:00",
                       "error_category": "类B"}])
        chk("P16 per-category established time gate known 1/2",
            rc["status"] == "known" and rc["value"] == 0.5
            and rc["numerator"] == 1 and rc["denominator"] == 2
            and rc["observable_not_definition"]
                ["立例前带已立类别封驳回执数(不计分子)"] == 1
            and rc["gaps"] == [])
        # 同类自查：分母0而分子>0 维持 unknown 不写0%且点名超分母
        rc = rec_run("denomzero",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "rejected", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类X"}])
        chk("P16 denominator zero numerator positive unknown gaps",
            rc["status"] == "unknown" and rc["value"] is None
            and rc["numerator"] is None and rc["denominator"] is None
            and any("分母无记录" in g for g in rc["gaps"])
            and any("超过同类派工分母0" in g for g in rc["gaps"]))
        # 同类自查：conditional 带已立类别不进分子也不进分母
        rc = rec_run("conditional",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "conditional", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 conditional established not numerator/denominator known",
            rc["status"] == "known" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and rc["gaps"] == [])
        # 同类自查：结论不可判带已立类别 partial，分母只承诺
        rc = rec_run("othercls",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "未知结论", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 other class established partial denominator commitments",
            rc["status"] == "partial" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and any("结论不可判" in g for g in rc["gaps"]))
        # 同类自查：带类别非审查文件 partial
        rc = rec_run("nonreview",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"at": _at, "error_category": "类A"},
                      "b.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 categorized nonreview file partial",
            rc["status"] == "partial" and rc["denominator"] == 1
            and any("非审查回执" in g for g in rc["gaps"]))
        # 同类自查：回执目录缺失 partial，分母只剩承诺
        rc = rec_run("noreceiptsdir",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     None,
                     [{"创建时间": _created, "error_category": "类A"}])
        chk("P16 receipts dir missing partial denominator commitments",
            rc["status"] == "partial" and rc["value"] == 0.0
            and rc["numerator"] == 0 and rc["denominator"] == 1
            and any("回执目录读不到" in g for g in rc["gaps"]))
        # 同类自查：承诺类别畸形 partial 不计分母
        rc = rec_run("commitmalformed",
                     [{"id": "e1", "error_category": "类A",
                       "created_at": _eval_created}],
                     {"a.json": {"result": "pass", "at": _at,
                                 "error_category": "类A"}},
                     [{"创建时间": _created, "error_category": "类A"},
                      {"创建时间": _created, "error_category": 123}])
        chk("P16 commitment malformed category partial",
            rc["status"] == "partial" and rc["denominator"] == 1
            and any("承诺错误类别畸形" in g for g in rc["gaps"]))
        chk("P16 category assessment table",
            _error_category_assessment({}) == (None, "missing")
            and _error_category_assessment({"category": "类A"})
            == (None, "missing")
            and _error_category_assessment({"error_category": " 类A "})
            == ("类A", "ok")
            and _error_category_assessment(
                {"error_category": "类A", "错误类别": "类A"})
            == ("类A", "ok")
            and _error_category_assessment(
                {"error_category": "类A", "错误类别": None})
            == (None, "malformed")
            and _error_category_assessment({"错误类别": True})
            == (None, "malformed"))

    failed = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'} {n}")
    print(f"selftest {len(checks) - len(failed)}/{len(checks)}")
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="指南§0.1四指标只读计算")
    ap.add_argument("--ledger", default=str(ROOT / "backend/data/commitments.json"))
    ap.add_argument("--receipts-dir", default=str(ROOT / "receipts"))
    ap.add_argument("--data-dir", default=str(ROOT / "backend/data"))
    ap.add_argument("--days", type=int, default=None,
                    help=f"统计期近N天（1..{MAX_DAYS}）；默认全账本")
    ap.add_argument("--now", default=None, help="窗口基准 ISO 时间；解析失败 exit2 不回落")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.days is not None and not 1 <= a.days <= MAX_DAYS:
        ap.error(f"--days 须为 1..{MAX_DAYS} 的整数")
    now = None
    if a.now is not None:
        now = parse_ts(a.now)
        if now is None:
            ap.error("--now 解析失败（须 ISO 时间），不回落当前时间")
    r = compute(a.ledger, a.receipts_dir, a.data_dir, days=a.days, now=now)
    print(json.dumps(r, ensure_ascii=False, indent=2) if a.json else render_human(r))
    return 0 if "error" not in r else 2


if __name__ == "__main__":
    sys.exit(main())
