#!/usr/bin/env python3
"""token 真账层 (2026-12-15 低风险升级): 只记真数, 不估算金额。

采集源 (都已在本目录, 不碰凭据不解密):
  sessions-live.json  每会话累计 tokens{input,output,cacheRead,cacheWrite,reasoning,total}
                      -> 按会话与账本上次累计做差, 落 delta 行; 首次见到落
                      initial-snapshot 行 (历史累计, 起始未知, 明标不可按日拆分)。
  context-state.json  压缩碎片 lastResult{before,after} 是上下文大小不是用量
                      -> 落 observation 行, countInTotals=false, 绝不混进 token 合计。
  context-live.json   cumulativeTokens 与 sessions total 同源同数 -> 只做对账, 不重复记。
落盘数据目录 cost-ledger.jsonl (新格式 v1), 每行:
  {schema, id, ts, collectedAt, who, agent, sessionId, model,
   tokens{input,output,cacheRead,cacheWrite,reasoning,total}, cumulativeTokens,
   sourceCostUsd(源里有才记, 无则 null), source, kind, coverage, countInTotals}
幂等: 同一累计值重复采集不落新行。金额口径见 cost_config.json/cost_amount.py
(订阅摊销/按量实价/credits,估算明标待填不编);本层只记 token 真数,
sourceCostUsd 只是源字段原样保存 (覆盖不全, 不可当总费用)。
用法: cost_ledger.py [--collect] [--summary]
"""
import argparse, fcntl, hashlib, json, os, sys, time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
LEDGER = DATA / "cost-ledger.jsonl"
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


def collect(base=None, ledger_path=None):
    """采集一轮, 返回 {appended, byKind, ledgerRows, reconciliation...}。"""
    base = Path(base) if base else DATA
    base.mkdir(parents=True, exist_ok=True)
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


def summary(ledger_path=None):
    """读账本出 token 账。金额见 cost_amount.amountAccount,本层不产出金额合计。"""
    ledger_path = Path(ledger_path) if ledger_path else LEDGER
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true")
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()
    out = {}
    if a.collect or not a.summary:
        out["collect"] = collect()
    if a.summary or not a.collect:
        out["summary"] = summary()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
