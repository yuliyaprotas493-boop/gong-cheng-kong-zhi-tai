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


def intervention_assessment(item):
    """返回 (次数或 None, 状态 ok/missing/malformed)。
    无干预字段=missing（未知不按零）；字段在但畸形（负数/bool/非整数/
    记录与次数矛盾）=malformed，不计且须 gaps 明标。"""
    listed = None
    for key in ("干预记录", "interventions"):
        v = item.get(key)
        if isinstance(v, list):
            listed = len(v)
            break
        if v is not None:
            return None, "malformed"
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
                f"{malformed_iv}件承诺干预字段畸形（负数/bool/非整数/记录与次数矛盾），"
                "畸形行不计，干预数未知")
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

    # ---- 指标2 同类错误复发率 ----
    eval_cases = 0
    ec_path = Path(data_dir) / "learning" / "eval_cases.jsonl"
    try:
        eval_cases = sum(1 for line in open(ec_path, encoding="utf-8") if line.strip())
    except OSError:
        pass
    rejected_receipts = 0
    total_receipts = 0
    if receipts_dir and Path(receipts_dir).is_dir():
        for f in Path(receipts_dir).glob("*.json"):
            d = load_json(f)
            if isinstance(d, dict) and (d.get("result") is not None or d.get("verdict") is not None):
                total_receipts += 1
                if classify_values(d.get("result"), d.get("verdict")) == "rejected":
                    rejected_receipts += 1
    recurrence = {
        "status": "unknown", "value": None, "unit": "复发次/同类任务次",
        "observable_not_definition": {
            "已立回归用例数(eval_cases)": eval_cases,
            "回执总数": total_receipts,
            "回执封驳数": rejected_receipts,
        },
        "gaps": ["错误类别未在账本/回执结构化登记（无类别字段），"
                 "同类任务分母无记录；复发率未知，不拿总任务数凑分母"],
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
    # 额度列：单次快照只有剩余%，无期初/期末两读数算不出统计期消耗
    quota = load_json(Path(data_dir) / "quota-live.json") or {}
    remain, negative_lanes, over100_lanes, invalid_lanes = {}, 0, 0, 0
    for p in quota.get("providers", []) if isinstance(quota, dict) else []:
        if isinstance(p, dict) and p.get("ok") and isinstance(p.get("provider"), str) and p["provider"]:
            lanes = [l.get("remain_week_pct", l.get("remain_pct"))
                     for l in p.get("lanes", []) if isinstance(l, dict)]
            negative_lanes += sum(1 for x in lanes if _is_finite_number(x) and x < 0)
            over100_lanes += sum(1 for x in lanes if _is_finite_number(x) and x > 100)
            invalid_lanes += sum(1 for x in lanes
                                 if x is not None and not _is_finite_number(x))
            lanes = [x for x in lanes if _is_finite_number(x) and 0 <= x <= 100]
            if lanes:
                remain[p["provider"]] = min(lanes)
    quota_gaps = ["额度只有单次剩余%快照，无统计期起止两读数，逐通道消耗比例未知，不折算现金"]
    if negative_lanes:
        quota_gaps.append(f"{negative_lanes}条额度剩余%为负数畸形，已排除不进快照、不钳成0")
    if over100_lanes:
        quota_gaps.append(f"{over100_lanes}条额度剩余%>100畸形，已排除不进快照、不钳成100")
    if invalid_lanes:
        quota_gaps.append(f"{invalid_lanes}条额度剩余%在场但非有限数畸形，已排除不进快照")
    quota_col = {"status": "unknown", "consumption_pct_by_channel": None,
                 "observable_not_definition": {"当前剩余%快照(非消耗)": remain,
                                               "快照时间": quota.get("fetched_at") if isinstance(quota, dict) else None},
                 "gaps": quota_gaps}
    # usage 列：逐模型 token 真读（仅 countInTotals 行，且 kind 含 estimate
    # 一律排除、不论 countInTotals，防估算冒充真读/重复计）
    usage_by_model, malformed_usage, estimate_in_totals = {}, 0, 0
    usage_rows_counted, usage_rows_with_channel = 0, 0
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
        if any(isinstance(r.get(k), str) and r[k].strip() for k in ("channel", "provider")):
            usage_rows_with_channel += 1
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
    if usage_rows_with_channel == 0:
        usage_gaps.append("usage 行无通道字段，现以模型分列、非逐通道")
    else:
        usage_gaps.append(
            f"usage 现以模型分列、非逐通道（{usage_rows_with_channel}/{usage_rows_counted}行带通道字段，未按通道拆）")
    usage_gaps.append("usage 行时间与账本承诺期不完全对齐，逐件口径见 per_qualified")
    usage_col = {"status": "partial" if usage_by_model else "unknown",
                 "total_tokens_by_model": usage_by_model or None,
                 "gaps": usage_gaps}
    per_qualified = None
    if qualified_value:
        per_qualified = {
            "cash_by_currency_per_piece": {c: round(v / qualified_value, 6)
                                           for c, v in cash_by_currency.items()} or None,
            "usage_tokens_by_model_per_piece": {m: round(v / qualified_value, 2)
                                                for m, v in usage_by_model.items()} or None,
            "quota_consumption_pct_per_piece": None,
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
    lines.append(f"2 同类错误复发率: unknown  可观测(非定义值): {rc['observable_not_definition']}")
    for gap in rc["gaps"]:
        lines.append(f"  缺口: {gap}")
    cols = m["qualified_delivery_cost"]["columns_separate_never_summed"]
    lines.append("3 合格交付成本(三列分列,不合成):")
    lines.append(f"  现金: {cols['cash']['by_currency'] or 'unknown'}")
    for gap in cols["cash"]["gaps"]:
        lines.append(f"  缺口: {gap}")
    lines.append(f"  逐通道额度消耗: unknown (当前剩余%快照非消耗: "
                 f"{cols['quota']['observable_not_definition']['当前剩余%快照(非消耗)']})")
    lines.append(f"  逐模型usage tokens: {cols['usage']['total_tokens_by_model'] or 'unknown'}")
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
