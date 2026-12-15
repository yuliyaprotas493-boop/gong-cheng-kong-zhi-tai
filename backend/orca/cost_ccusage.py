#!/usr/bin/env python3
"""费用账估算层 (2026-12-15 低风险借鉴项4): ccusage 读本地日志灌账。

ccusage (MIT, 经 npx 调用不复制其代码, npx ccusage daily --json --by-agent) 读 Claude Code / Codex /
OpenCode 等本地日志, 按日×模型出 token 分型 + 价格表估算成本。
灌进 cost-ledger.jsonl 的行:
  kind=ccusage-daily-estimate, cost_source=price_map_estimate,
  member/agent=来源 CLI, model, tokens{input,output,cacheRead,cacheWrite,total},
  estimatedCostUsd=ccusage 价格表估算, countInTotals=False
  (与 sessions-live token 真账重叠, 不计入 token 合计防双计;
   金额是估算不是实付, 订阅制实际支出以账单为准)。
幂等: id=hash(date|agent|model|tokens|cost), 同日同数重复跑不落新行;
当日数字长大 (新用量) 会落新行, summary 按 (date,agent,model) 取最新行汇总。
本地价格表骨架 price_map.json: ccusage 跑不通时的兜底估算口径
(estimate_cost), 无价模型返回 None 明标无价, 绝不编价。
遥测关闭: CCUSAGE_TELEMETRY_DISABLED=1。用法: cost_ccusage.py [--force]
"""
import argparse, fcntl, hashlib, json, os, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
sys.path.insert(0, str(HERE))
import cost_ledger  # noqa: E402

PRICE_MAP = HERE / "price_map.json"
MARKER = HERE / ".ccusage-last-ingest.json"
STALE_SEC = 6 * 3600  # cost_refresh 线上最多 6h 跑一次 ccusage, 不拖慢 300s 巡检


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_price_map(path=PRICE_MAP):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {"schema": "price-map/v1", "models": {}}


def estimate_cost(tokens, model, price_map=None):
    """本地价格表估算 (USD)。无该模型价 -> None (明标无价, 不编)。"""
    pm = price_map if price_map is not None else load_price_map()
    rate = (pm.get("models") or {}).get(model)
    if not rate:
        return None
    per = 1_000_000
    return round(
        (tokens.get("input", 0) * (rate.get("inputPer1M") or 0)
         + tokens.get("output", 0) * (rate.get("outputPer1M") or 0)
         + tokens.get("cacheRead", 0) * (rate.get("cacheReadPer1M") or 0)
         + tokens.get("cacheWrite", 0) * (rate.get("cacheWritePer1M") or 0)) / per, 6)


def rows_from_ccusage(data, collected_at=None):
    """ccusage daily --json (--by-agent) -> 账行列表。纯函数, 可测。

    兼容两种形态: agentBreakdowns[] (每 agent 一组 modelBreakdowns)
    或顶层 modelBreakdowns + metadata.agents。
    """
    collected_at = collected_at or now_iso()
    rows = []
    for day in data.get("daily") or []:
        date = day.get("period") or day.get("date")
        groups = []
        for ab in day.get("agentBreakdowns") or day.get("agents") or []:
            if isinstance(ab, dict) and ab.get("modelBreakdowns"):
                groups.append((ab.get("agent") or "unknown", ab["modelBreakdowns"]))
        if not groups and day.get("modelBreakdowns"):
            agents = (day.get("metadata") or {}).get("agents") or [day.get("agent") or "unknown"]
            groups.append(("+".join(agents), day["modelBreakdowns"]))
        for agent, breakdowns in groups:
            for mb in breakdowns:
                model = mb.get("modelName") or mb.get("model") or "unknown"
                tokens = {"input": int(mb.get("inputTokens") or 0),
                          "output": int(mb.get("outputTokens") or 0),
                          "cacheRead": int(mb.get("cacheReadTokens") or 0),
                          "cacheWrite": int(mb.get("cacheCreationTokens") or 0),
                          "reasoning": 0}
                tokens["total"] = sum(tokens.values())
                cost = mb.get("cost")
                rid = hashlib.sha256("|".join(str(x) for x in (
                    "ccusage", date, agent, model, tokens["input"], tokens["output"],
                    tokens["cacheRead"], tokens["cacheWrite"], cost)).encode()).hexdigest()[:16]
                rows.append({
                    "schema": "cost-ledger/v1", "id": rid,
                    "ts": f"{date}T00:00:00+08:00" if date else collected_at,
                    "date": date, "collectedAt": collected_at,
                    "who": agent, "member": agent, "agent": agent,
                    "sessionId": None, "model": model,
                    "tokens": tokens, "cumulativeTokens": None,
                    "sourceCostUsd": None,
                    "estimatedCostUsd": round(float(cost), 6) if cost is not None else None,
                    "cost_source": "price_map_estimate",
                    "source": "ccusage daily --json --by-agent (本地日志)",
                    "kind": "ccusage-daily-estimate",
                    "coverage": "ccusage 读本地 CLI 日志按价格表估算; 与 sessions token 真账重叠, "
                                "不计入 token 合计; 订阅制实付以账单为准",
                    "countInTotals": False})
    return rows


def run_ccusage(timeout=180):
    env = dict(os.environ, CCUSAGE_TELEMETRY_DISABLED="1")
    r = subprocess.run(["npx", "-y", "ccusage@latest", "daily", "--json",
                        "--by-agent", "--timezone", "Asia/Shanghai"],
                       capture_output=True, text=True, timeout=timeout, env=env)
    if r.returncode != 0:
        raise RuntimeError(f"ccusage rc={r.returncode}: {(r.stderr or '')[-300:]}")
    return json.loads(r.stdout)


def ingest(base=None, data=None, force=False):
    """跑 ccusage (或用传入 data) 灌账。6h 内跑过且非 force 则跳过。"""
    base = Path(base) if base else DATA
    base.mkdir(parents=True, exist_ok=True)
    marker = base / MARKER.name
    if data is None and not force and marker.exists():
        try:
            last = json.loads(marker.read_text(encoding="utf-8"))["atEpoch"]
            if time.time() - last < STALE_SEC:
                return {"ok": True, "skipped": "fresh", "appended": 0,
                        "lastIngestAgeSec": round(time.time() - last)}
        except Exception:
            pass
    # 并发防重: 独立 ingest 锁 (非阻塞), 别人正在跑就跳过本轮
    ingest_lock = None
    if data is None:
        ingest_lock = open(str(base / ".ccusage-ingest.lock"), "a+")
        try:
            fcntl.flock(ingest_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            ingest_lock.close()
            return {"ok": True, "skipped": "ingest-in-progress", "appended": 0}
        # 拿锁后复查 marker (等锁期间别人可能刚跑完)
        if not force and marker.exists():
            try:
                last = json.loads(marker.read_text(encoding="utf-8"))["atEpoch"]
                if time.time() - last < STALE_SEC:
                    ingest_lock.close()
                    return {"ok": True, "skipped": "fresh", "appended": 0,
                            "lastIngestAgeSec": round(time.time() - last)}
            except Exception:
                pass
    try:
        return _ingest_locked(base, data, marker)
    finally:
        if ingest_lock:
            ingest_lock.close()


def _ingest_locked(base, data, marker):
    if data is None:
        data = run_ccusage()
    rows = rows_from_ccusage(data)
    ledger_path = base / "cost-ledger.jsonl"
    lock_f = open(str(ledger_path) + ".lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        existing, _bad = cost_ledger.read_ledger(ledger_path)
        seen = {r.get("id") for r in existing}
        new = [r for r in rows if r["id"] not in seen]
        if new:
            with open(ledger_path, "a", encoding="utf-8") as f:
                for r in new:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
    finally:
        lock_f.close()
    marker.write_text(json.dumps({"at": now_iso(), "atEpoch": time.time(),
                                  "rowsSeen": len(rows), "appended": len(new)}),
                      encoding="utf-8")
    est = estimate_summary(base / "cost-ledger.jsonl")
    return {"ok": True, "appended": len(new), "rowsSeen": len(rows),
            "estimate": est}


def estimate_summary(ledger_path=None):
    """估算层汇总: (date,agent,model) 取最新 collectedAt 行, 防当日长大双计。"""
    ledger_path = Path(ledger_path) if ledger_path else DATA / "cost-ledger.jsonl"
    rows, _bad = cost_ledger.read_ledger(ledger_path)
    latest = {}
    for r in rows:
        if r.get("kind") != "ccusage-daily-estimate":
            continue
        key = (r.get("date"), r.get("agent"), r.get("model"))
        if key not in latest or (r.get("collectedAt") or "") >= \
                (latest[key].get("collectedAt") or ""):
            latest[key] = r
    by_member = {}
    total_cost, total_tokens = 0.0, 0
    for r in latest.values():
        slot = by_member.setdefault(r["agent"], {"member": r["agent"], "days": set(),
                                                  "estimatedCostUsd": 0.0, "totalTokens": 0})
        slot["days"].add(r.get("date"))
        slot["estimatedCostUsd"] += r.get("estimatedCostUsd") or 0
        slot["totalTokens"] += (r.get("tokens") or {}).get("total") or 0
        total_cost += r.get("estimatedCostUsd") or 0
        total_tokens += (r.get("tokens") or {}).get("total") or 0
    return {"schema": "cost-estimate/v1", "cost_source": "price_map_estimate",
            "note": "ccusage 价格表估算, 不是实付; 订阅制以账单为准; 不计入 token 真账合计",
            "ledgerEstimateRows": sum(1 for r in rows
                                      if r.get("kind") == "ccusage-daily-estimate"),
            "countedDayModelRows": len(latest),
            "estimatedCostUsdTotal": round(total_cost, 4),
            "totalTokens": total_tokens,
            "byMember": [{**v, "days": len(v["days"]),
                          "estimatedCostUsd": round(v["estimatedCostUsd"], 4)}
                         for v in sorted(by_member.values(),
                                         key=lambda x: -x["estimatedCostUsd"])]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    try:
        print(json.dumps(ingest(force=a.force), ensure_ascii=False, indent=1))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "err": str(e)[:400]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
