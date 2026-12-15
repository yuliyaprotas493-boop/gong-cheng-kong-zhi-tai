#!/usr/bin/env python3
"""token 真账层 (2026-12-15 低风险升级): 只记真数, 不估算金额。

采集源 (都已在本目录, 不碰凭据不解密):
  sessions-live.json  每会话累计 tokens{input,output,cacheRead,cacheWrite,reasoning,total}
                      -> 按会话与账本上次累计做差, 落 delta 行; 首次见到落
                      initial-snapshot 行 (历史累计, 起始未知, 明标不可按日拆分)。
  context-state.json  压缩碎片 lastResult{before,after} 是上下文大小不是用量
                      -> 落 observation 行, countInTotals=false, 绝不混进 token 合计。
  context-live.json   cumulativeTokens 与 sessions total 同源同数 -> 只做对账, 不重复记。
落盘 cost-ledger.jsonl (本目录, 新格式 v1), 每行:
  {schema, id, ts, collectedAt, who, agent, sessionId, model,
   tokens{input,output,cacheRead,cacheWrite,reasoning,total}, cumulativeTokens,
   sourceCostUsd(源里有才记, 无则 null), source, kind, coverage, countInTotals}
幂等: 同一累计值重复采集不落新行。金额口径见 cost_config.json/cost_amount.py
(订阅摊销/按量实价/credits,估算明标待填不编);本层只记 token 真数,
sourceCostUsd 只是源字段原样保存 (覆盖不全, 不可当总费用)。
用法: cost_ledger.py [--collect] [--summary]
      cost_ledger.py --aggregate [--by person|model|day|all]
                     [--person X] [--model Y] [--from YYYY-MM-DD]
                     [--to YYYY-MM-DD] [--csv PATH]
聚合 (aggregate, 借 ccusage 按日×模型口径): 按人/按模型/按日三维,
估算 (ccusage 价格表 estimatedCostUsd, 同日同人同模型取最新行防双计)
与实付分开标 -- 本账无账单实付数据接入, actualPaidUsd 恒 null 明标,
sourceCostUsd 只是源字段局部记录单列, 绝不冒充实付; 订阅摊销走
cost_amount/cost_config 口径 (月费摊 token, isEstimate 明标, 待填
渠道金额 null 不编)。按日只归 delta 行 (collectedAt 换算 Asia/
Shanghai 日期) 与 ccusage 估算行 (自带 date); initial/reset 快照
起始未知, 进「未归日」桶, 不硬拆到某天。
"""
import argparse, csv, fcntl, hashlib, io, json, os, sys, time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEDGER = HERE / "cost-ledger.jsonl"
TOKEN_KEYS = ("input", "output", "cacheRead", "cacheWrite", "reasoning", "total")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_ledger(path=LEDGER):
    rows, bad = [], 0
    p = Path(path)
    if not p.exists():
        return rows, bad
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln.strip():
            continue
        try:
            rows.append(json.loads(ln))
        except Exception:
            bad += 1
    return rows, bad


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _tokens(t):
    t = t or {}
    out = {k: int(_num(t.get(k)) or 0) for k in TOKEN_KEYS}
    if not out["total"]:
        out["total"] = out["input"] + out["output"]
    return out


def _row_id(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def collect(base=HERE, ledger_path=None):
    """采集一轮, 返回 {appended, byKind, ledgerRows, reconciliation...}。"""
    base = Path(base)
    ledger_path = Path(ledger_path) if ledger_path else base / "cost-ledger.jsonl"
    lock_f = open(str(ledger_path) + ".lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        rows, _bad = read_ledger(ledger_path)
        seen_ids = {r.get("id") for r in rows}
        last_cum = {}  # (agent,sessionId) -> cumulativeTokens dict
        for r in rows:
            if r.get("countInTotals") and r.get("cumulativeTokens"):
                last_cum[(r.get("agent"), r.get("sessionId"))] = r["cumulativeTokens"]
        new_rows = []
        collected_at = now_iso()

        # 1) sessions-live 累计 -> delta / initial-snapshot
        sessions_total = 0
        try:
            sessions = json.loads((base / "sessions-live.json").read_text(encoding="utf-8"))
        except Exception:
            sessions = {"sessions": []}
        for s in sessions.get("sessions", []):
            cum = _tokens(s.get("tokens"))
            sessions_total += cum["total"]
            if cum["total"] <= 0 and all(cum[k] <= 0 for k in TOKEN_KEYS):
                continue  # 零用量会话不落账 (qoder 等无 token 数据, 明标在 summary 覆盖里)
            key = (s.get("agent"), s.get("sessionId"))
            prev = last_cum.get(key)
            if prev is None:
                delta, kind = cum, "initial-snapshot"
                coverage = "历史累计快照: 起始时间未知, 不可按日拆分, 只代表采集时点前总量"
            else:
                delta = {k: cum[k] - int(prev.get(k) or 0) for k in TOKEN_KEYS}
                if all(v == 0 for v in delta.values()):
                    continue  # 幂等: 无新增不落行
                kind = "delta"
                coverage = "自上次采集的增量"
                if delta["total"] < 0:  # 累计回退 (会话重建/源重置): 明标, 不记负账
                    delta, kind = cum, "reset-snapshot"
                    coverage = "源累计回退后重新快照: 与此前行可能重叠, 合计需谨慎"
            rid = _row_id("sessions", key[0], key[1], cum["total"], cum["input"], cum["output"])
            if rid in seen_ids:
                continue
            new_rows.append({
                "schema": "cost-ledger/v1", "id": rid,
                "ts": s.get("lastActivityAt") or collected_at,
                "collectedAt": collected_at,
                "who": s.get("agent") or "未记录", "agent": s.get("agent"),
                "sessionId": s.get("sessionId"),
                "model": s.get("model") or "未记录",
                "tokens": delta, "cumulativeTokens": cum,
                "sourceCostUsd": _num((s.get("tokens") or {}).get("costUsd")),
                "source": "sessions-live.json", "kind": kind,
                "coverage": coverage, "countInTotals": True})

        # 2) context-state 压缩碎片 -> observation (不计入合计)
        model_by_session = {s.get("sessionId"): s.get("model")
                            for s in sessions.get("sessions", [])}
        try:
            state = json.loads((base / "context-state.json").read_text(encoding="utf-8"))
        except Exception:
            state = {"sessions": {}}
        for key, v in (state.get("sessions") or {}).items():
            lr = (v or {}).get("lastResult") or {}
            before, after = _num(lr.get("before")), _num(lr.get("after"))
            if before is None and after is None:
                continue
            agent, _, sid = key.partition(":")
            rid = _row_id("ctxstate", key, v.get("lastAttemptAtMs"), before, after)
            if rid in seen_ids:
                continue
            ts_ms = v.get("lastAttemptAtMs") or v.get("lastCompactAtMs")
            ts = (datetime.fromtimestamp(ts_ms / 1000, timezone.utc)
                  .isoformat(timespec="seconds").replace("+00:00", "Z")) if ts_ms else collected_at
            new_rows.append({
                "schema": "cost-ledger/v1", "id": rid, "ts": ts,
                "collectedAt": collected_at,
                "who": agent or "未记录", "agent": agent or None, "sessionId": sid,
                "model": model_by_session.get(sid) or "未记录",
                "tokens": {"contextBefore": before, "contextAfter": after, "total": None},
                "cumulativeTokens": None,
                "sourceCostUsd": _num(lr.get("costUsd")),
                "source": "context-state.json", "kind": "context-compact-observation",
                "coverage": "上下文压缩前后大小, 不是用量, 不计入 token 合计",
                "countInTotals": False})

        if new_rows:
            with open(ledger_path, "a", encoding="utf-8") as f:
                for r in new_rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")

        # 3) 对账: context-live cumulative 与 sessions total 应同数 (同源, 只验不记)
        ctx_total = None
        try:
            ctx = json.loads((base / "context-live.json").read_text(encoding="utf-8"))
            ctx_total = sum(int(s.get("cumulativeTokens") or 0) for s in ctx.get("sessions", []))
        except Exception:
            pass
        by_kind = defaultdict(int)
        for r in new_rows:
            by_kind[r["kind"]] += 1
        return {"ok": True, "appended": len(new_rows), "byKind": dict(by_kind),
                "ledgerRows": len(rows) + len(new_rows),
                "reconciliation": {"sessionsLiveTotalTokens": sessions_total,
                                   "contextLiveCumulativeTokens": ctx_total,
                                   "diff": (sessions_total - ctx_total) if ctx_total is not None else None,
                                   "note": "两源同源重复, 账本只记 sessions 一份不双计; "
                                           "diff 非零多为两文件刷新时差/会话窗口滚动, 账本按会话增量不受影响"}}
    finally:
        lock_f.close()


def summary(ledger_path=LEDGER):
    """读账本出 token 账。金额见 cost_amount.amountAccount,本层不产出金额合计。"""
    rows, bad = read_ledger(ledger_path)
    counted = [r for r in rows if r.get("countInTotals")]
    by_who_model = {}
    totals = {k: 0 for k in TOKEN_KEYS}
    kinds = defaultdict(lambda: {"rows": 0, "totalTokens": 0})
    recorded_cost, recorded_cost_rows = 0.0, 0
    for r in counted:
        t = _tokens(r.get("tokens"))
        for k in TOKEN_KEYS:
            totals[k] += t[k]
        kinds[r.get("kind")]["rows"] += 1
        kinds[r.get("kind")]["totalTokens"] += t["total"]
        key = f"{r.get('who')} / {r.get('model')}"
        slot = by_who_model.setdefault(key, {"who": r.get("who"), "model": r.get("model"),
                                             "rows": 0, **{k: 0 for k in TOKEN_KEYS}})
        slot["rows"] += 1
        for k in TOKEN_KEYS:
            slot[k] += t[k]
        if _num(r.get("sourceCostUsd")) is not None:
            recorded_cost += float(r["sourceCostUsd"])
            recorded_cost_rows += 1
    ts_list = sorted(r["ts"] for r in counted if r.get("ts"))
    return {
        "schema": "token-account/v1",
        "ledgerFile": str(ledger_path), "ledgerRows": len(rows), "badRows": bad,
        "countedRows": len(counted),
        "observationRows": len(rows) - len(counted),
        "totals": totals,
        "byWhoModel": sorted(by_who_model.values(), key=lambda x: -x["total"]),
        "byKind": dict(kinds),
        "coverage": {
            "firstTs": ts_list[0] if ts_list else None,
            "lastTs": ts_list[-1] if ts_list else None,
            "note": "initial-snapshot 是历史累计 (起始未知, 不可按日拆分); "
                    "delta 才是采集启动后的增量; 零 token 会话 (qoder/zcode 等无用量数据) 未入账, 不代表没花钱",
        },
        "amount": {
            "status": "口径已定,见 amountAccount",
            "note": "订阅月费摊销/按量实价/credits折算 (cost_config.json,2026-12-15生效),"
                    "估算明标,待填渠道金额null不编;本层只记token真数",
            "sourceCostUsdRecordedPartial": round(recorded_cost, 6),
            "sourceCostUsdRows": recorded_cost_rows,
            "sourceCostUsdNote": "源字段原样保存的局部数 (覆盖不全), 不是总费用, 不可直接引用为花费",
        },
    }


UNDATED = "未归日(历史累计快照,起始未知)"
_SHANGHAI = timezone(timedelta(hours=8))  # Asia/Shanghai 无夏令时, 固定 +08


def _row_day(r):
    """行归属日: ccusage 估算行用自带 date; delta 用 collectedAt 换算
    上海日期; initial/reset 快照起始未知 -> UNDATED, 不硬拆。"""
    if r.get("kind") == "ccusage-daily-estimate":
        return r.get("date") or UNDATED
    if r.get("kind") == "delta":
        raw = r.get("collectedAt") or r.get("ts") or ""
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(_SHANGHAI).date().isoformat()
        except ValueError:
            return UNDATED
    return UNDATED


def _slot():
    return {"rows": 0, **{k: 0 for k in TOKEN_KEYS},
            "estimateRows": 0, "estimateTotalTokens": 0,
            "estimatedCostUsd": 0.0, "estimatedCostRows": 0,
            "recordedSourceCostUsdPartial": 0.0,
            "recordedSourceCostRows": 0,
            "actualPaidUsd": None,
            "actualPaidStatus": "无账单实付数据接入,不编"}


def _finish_slot(s):
    s["estimatedCostUsd"] = round(s["estimatedCostUsd"], 6) \
        if s["estimatedCostRows"] else None
    s["recordedSourceCostUsdPartial"] = \
        round(s["recordedSourceCostUsdPartial"], 6) \
        if s["recordedSourceCostRows"] else None
    return s


def aggregate(ledger_path=LEDGER, by="all", person=None, model=None,
              date_from=None, date_to=None, config_path=None, base=None):
    """按人/按模型/按日聚合查询。token 只加 countInTotals 真账行;
    ccusage 估算行 (同 date×agent×model 取最新) 只进 estimate 列,
    不双计 token; observation 行不进任何合计。估算/源记录/实付
    三列分开, 实付无数据恒 null。订阅摊销见 channels (cost_amount
    口径, 配置文件缺失时明标不可用不编)。"""
    if by not in ("all", "person", "model", "day"):
        raise ValueError(f"by must be all/person/model/day, got {by!r}")
    ledger_path = Path(ledger_path)
    rows, bad = read_ledger(ledger_path)

    def _keep(r):
        if person is not None and (r.get("who") or r.get("agent")) != person:
            return False
        if model is not None and r.get("model") != model:
            return False
        if date_from or date_to:
            day = _row_day(r)
            if day == UNDATED:
                return False  # 未归日行无法判断是否在区间内, 明标排除
            if date_from and day < date_from:
                return False
            if date_to and day > date_to:
                return False
        return True

    counted = [r for r in rows if r.get("countInTotals") and _keep(r)]
    # ccusage 估算去重: (date,agent,model) 取最新 collectedAt, 防当日长大双计
    latest_est = {}
    for r in rows:
        if r.get("kind") != "ccusage-daily-estimate":
            continue
        key = (r.get("date"), r.get("agent"), r.get("model"))
        if key not in latest_est or (r.get("collectedAt") or "") >= \
                (latest_est[key].get("collectedAt") or ""):
            latest_est[key] = r
    estimates = [r for r in latest_est.values() if _keep(r)]
    observations = sum(1 for r in rows if not r.get("countInTotals")
                       and r.get("kind") != "ccusage-daily-estimate")

    dims = {"person": lambda r: r.get("who") or r.get("agent") or "未记录",
            "model": lambda r: r.get("model") or "未记录",
            "day": _row_day}
    wanted = list(dims) if by == "all" else [by]
    out_dims = {}
    for dim in wanted:
        slots = {}
        for r in counted:
            s = slots.setdefault(dims[dim](r), _slot())
            t = _tokens(r.get("tokens"))
            s["rows"] += 1
            for k in TOKEN_KEYS:
                s[k] += t[k]
            if _num(r.get("sourceCostUsd")) is not None:
                s["recordedSourceCostUsdPartial"] += float(r["sourceCostUsd"])
                s["recordedSourceCostRows"] += 1
        for r in estimates:
            s = slots.setdefault(dims[dim](r), _slot())
            s["estimateRows"] += 1
            s["estimateTotalTokens"] += int(
                (r.get("tokens") or {}).get("total") or 0)
            if _num(r.get("estimatedCostUsd")) is not None:
                s["estimatedCostUsd"] += float(r["estimatedCostUsd"])
                s["estimatedCostRows"] += 1
        rows_out = []
        for key, s in slots.items():
            row = {"key": key, **_finish_slot(s)}
            rows_out.append(row)
        if dim == "day":
            rows_out.sort(key=lambda x: (x["key"] == UNDATED, x["key"]))
        else:
            rows_out.sort(key=lambda x: -(x["total"] or 0))
        out_dims[dim] = rows_out

    totals = _slot()
    for r in counted:
        t = _tokens(r.get("tokens"))
        totals["rows"] += 1
        for k in TOKEN_KEYS:
            totals[k] += t[k]
        if _num(r.get("sourceCostUsd")) is not None:
            totals["recordedSourceCostUsdPartial"] += float(r["sourceCostUsd"])
            totals["recordedSourceCostRows"] += 1
    for r in estimates:
        totals["estimateRows"] += 1
        totals["estimateTotalTokens"] += int(
            (r.get("tokens") or {}).get("total") or 0)
        if _num(r.get("estimatedCostUsd")) is not None:
            totals["estimatedCostUsd"] += float(r["estimatedCostUsd"])
            totals["estimatedCostRows"] += 1
    _finish_slot(totals)

    # 订阅摊销/按量/credits 渠道口径 (cost_amount + cost_config)
    channels, amortization = None, None
    cfg = Path(config_path) if config_path else ledger_path.parent / "cost_config.json"
    if cfg.exists():
        try:
            import cost_amount  # 延迟导入防循环 (cost_amount 导入本模块)
            amt = cost_amount.summary(base=base or ledger_path.parent,
                                      config_path=cfg,
                                      ledger_path=ledger_path)
            channels = amt["channels"]
            amortization = {
                "basis": amt.get("basis"),
                "method": (amt.get("amortization") or {}).get("method"),
                "effectiveFrom": amt.get("effectiveFrom"),
                "isEstimate": True,
                "note": "订阅月费摊销到 token 的估算口径,不是账单实付;"
                        "待填渠道 amount=null 不编;不同币种不相加",
                "totalsByCurrencyComputedOnly":
                    amt.get("totalsByCurrencyComputedOnly"),
                "unknownAmountChannels": amt.get("unknownAmountChannels"),
                "reconciliationDiff": (amt.get("reconciliation") or {}).get("diff"),
            }
        except Exception as exc:  # 配置坏了明标, 不拖垮聚合
            amortization = {"ok": False, "err": str(exc)[:300],
                            "note": "摊销口径不可用 (查 cost_config.json), 不编"}
    else:
        amortization = {"ok": False, "note": f"无配置文件 {cfg}, 摊销不编"}

    return {
        "schema": "cost-aggregate/v1",
        "ledgerFile": str(ledger_path), "ledgerRows": len(rows),
        "badRows": bad, "countedRows": len(counted),
        "estimateRowsDeduped": len(estimates),
        "observationRowsExcluded": observations,
        "filters": {"person": person, "model": model,
                    "dateFrom": date_from, "dateTo": date_to},
        "basis": {
            "tokens": "countInTotals 真账行合计; ccusage 估算 token 单列 "
                      "estimateTotalTokens 不双计",
            "estimatedCostUsd": "ccusage 价格表估算 (price_map_estimate), "
                                "不是实付",
            "recordedSourceCostUsdPartial": "源字段 sourceCostUsd 局部记录, "
                                            "覆盖不全, 不是实付",
            "actualPaidUsd": "无账单实付数据接入, 恒 null 明标, 不编",
            "day": "delta 按 collectedAt 上海日期; 估算按 ccusage date; "
                   "initial/reset 快照起始未知进未归日桶",
        },
        "totals": totals,
        "byPerson": out_dims.get("person"),
        "byModel": out_dims.get("model"),
        "byDay": out_dims.get("day"),
        "channels": channels,
        "amortization": amortization,
    }


CSV_FIELDS = ("dimension", "key", "rows", "input", "output", "cacheRead",
              "cacheWrite", "reasoning", "totalTokens", "estimateRows",
              "estimateTotalTokens", "estimatedCostUsd",
              "recordedSourceCostUsdPartial", "actualPaidUsd",
              "actualPaidStatus", "basis")


def export_csv(agg, out_path=None):
    """聚合结果导出 CSV (人/模型/日/渠道四维同表, dimension 列区分;
    渠道行金额是摊销估算明标 basis, 实付列恒空)。返回 CSV 文本。"""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    w.writeheader()
    for dim, rows_out in (("person", agg.get("byPerson")),
                          ("model", agg.get("byModel")),
                          ("day", agg.get("byDay"))):
        for r in rows_out or []:
            w.writerow({
                "dimension": dim, "key": r["key"], "rows": r["rows"],
                "input": r["input"], "output": r["output"],
                "cacheRead": r["cacheRead"], "cacheWrite": r["cacheWrite"],
                "reasoning": r["reasoning"], "totalTokens": r["total"],
                "estimateRows": r["estimateRows"],
                "estimateTotalTokens": r["estimateTotalTokens"],
                "estimatedCostUsd": r["estimatedCostUsd"],
                "recordedSourceCostUsdPartial":
                    r["recordedSourceCostUsdPartial"],
                "actualPaidUsd": r["actualPaidUsd"],
                "actualPaidStatus": r["actualPaidStatus"],
                "basis": "token真账;estimatedCostUsd=ccusage价格表估算非实付",
            })
    for ch in agg.get("channels") or []:
        t = ch.get("tokens") or {}
        w.writerow({
            "dimension": "channel", "key": ch["id"], "rows": ch.get("rows"),
            "input": t.get("input"), "output": t.get("output"),
            "cacheRead": t.get("cacheRead"), "cacheWrite": t.get("cacheWrite"),
            "reasoning": t.get("reasoning"), "totalTokens": t.get("total"),
            "estimateRows": "", "estimateTotalTokens": "",
            "estimatedCostUsd": ch.get("amount"),
            "recordedSourceCostUsdPartial":
                ch.get("recordedSourceCostUsdPartial"),
            "actualPaidUsd": "",
            "actualPaidStatus": "无账单实付数据接入,不编",
            "basis": f"{ch.get('billingType')}/{ch.get('currency')}: "
                     f"{ch.get('amountStatus')}; 摊销估算非实付",
        })
    text = buf.getvalue()
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8", newline="")
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--aggregate", action="store_true")
    ap.add_argument("--by", default="all",
                    choices=["all", "person", "model", "day"])
    ap.add_argument("--person", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--from", dest="date_from", default=None)
    ap.add_argument("--to", dest="date_to", default=None)
    ap.add_argument("--csv", default=None, help="聚合导出 CSV 路径")
    a = ap.parse_args()
    if a.aggregate or a.csv:
        agg = aggregate(by=a.by, person=a.person, model=a.model,
                        date_from=a.date_from, date_to=a.date_to)
        if a.csv:
            export_csv(agg, a.csv)
            agg = {**agg, "csvWritten": a.csv}
        print(json.dumps(agg, ensure_ascii=False, indent=1))
        return 0
    out = {}
    if a.collect or not a.summary:
        out["collect"] = collect()
    if a.summary or not a.collect:
        out["summary"] = summary()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
