#!/usr/bin/env python3
"""费用金额口径层 (2026-12-15 用户令补齐): 配置驱动,估算明标,待填不编。

口径见数据目录 cost_config.json (可改,带生效日期; 仓内只有
cost_config.example.json 示例骨架, 真实月费/实价自己填, 不进公开仓):
  subscription  月费摊销到 token: amount=monthlyFee*tokens/allocationPeriodTokens
                (allocationPeriodTokens 未填=账本期该渠道 token,即整月费摊账本期)
  metered       按量实价分型: sum(typeTokens*ratesPer1M/1e6); 缺实价=null 待填
  credits       amount=credits*monthlyFee/monthlyCreditsAllowance; 缺=null 待填
  free          0 (真数)
数据源: cost-ledger.jsonl countInTotals 行 (token 真账) +
        sessions-live.json tokens.credits (qoder-cn 真数,token 被 provider 置 0)。
牌价估算 (price_map.json) 只作 listPriceEstimateUsd 参考列,绝不冒充实付。
对账: 金额层 token 合计 vs 账本 counted 合计 diff 应为 0;未匹配渠道单列。
用法: cost_amount.py [--config PATH]  # 打印 amountAccount JSON
"""
import argparse, json, sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
sys.path.insert(0, str(HERE))
import cost_ledger  # noqa: E402

TOKEN_KEYS = ("input", "output", "cacheRead", "cacheWrite", "reasoning", "total")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_config(path=None):
    if path:
        p = Path(path)
    elif (DATA / "cost_config.json").exists():
        p = DATA / "cost_config.json"
    else:  # 无真实配置时用示例骨架 (金额全待填, 不编)
        p = HERE / "cost_config.example.json"
    return json.loads(p.read_text(encoding="utf-8")), p


def _matches(ch, agent, model):
    m = ch.get("match") or {}
    agents = m.get("agents")
    if agents and agent not in agents:
        return False
    pats = m.get("modelContainsAny")
    if pats and not any(p.lower() in str(model or "").lower() for p in pats):
        return False
    return bool(agents or pats)


def channel_for(channels, agent, model):
    for ch in channels:  # 配置顺序即优先级 (free 在 opencode-go 前)
        if _matches(ch, agent, model):
            return ch
    return None


def _list_price_estimate(rows_tokens_by_model, price_map):
    """price_map 牌价估算 (参考列)。无价模型跳过并计数,不编。"""
    models = (price_map or {}).get("models") or {}
    total, priced, unpriced = 0.0, 0, []
    for model, t in rows_tokens_by_model.items():
        rate = models.get(model)
        if not rate:
            unpriced.append(model)
            continue
        priced += 1
        total += (t["input"] * (rate.get("inputPer1M") or 0)
                  + t["output"] * (rate.get("outputPer1M") or 0)
                  + t["cacheRead"] * (rate.get("cacheReadPer1M") or 0)
                  + t["cacheWrite"] * (rate.get("cacheWritePer1M") or 0)) / 1e6
    return {"usd": round(total, 6) if priced else None,
            "pricedModels": priced, "unpricedModels": sorted(unpriced),
            "note": "price_map.json 牌价骨架估算,待核对;不是实付,不进金额合计"}


def summary(base=None, config_path=None):
    base = Path(base) if base else DATA
    cfg, cfg_path = load_config(config_path or (base / "cost_config.json"
                                 if (base / "cost_config.json").exists() else None))
    channels_cfg = cfg.get("channels") or []
    rows, bad = cost_ledger.read_ledger(base / "cost-ledger.jsonl")
    counted = [r for r in rows if r.get("countInTotals")]

    agg = {}
    for ch in channels_cfg:
        agg[ch["id"]] = {"cfg": ch, "rows": 0, "models": defaultdict(
            lambda: {k: 0 for k in TOKEN_KEYS}),
            "tokens": {k: 0 for k in TOKEN_KEYS},
            "recordedSourceCostUsd": 0.0, "recordedSourceCostRows": 0,
            "credits": 0.0, "creditsSessions": 0}
    unmatched = {"rows": 0, "tokens": {k: 0 for k in TOKEN_KEYS}, "keys": set()}
    ledger_total = 0
    for r in counted:
        t = cost_ledger._tokens(r.get("tokens"))
        ledger_total += t["total"]
        ch = channel_for(channels_cfg, r.get("agent") or r.get("who"), r.get("model"))
        if ch is None:
            unmatched["rows"] += 1
            unmatched["keys"].add(f"{r.get('agent')}/{r.get('model')}")
            for k in TOKEN_KEYS:
                unmatched["tokens"][k] += t[k]
            continue
        a = agg[ch["id"]]
        a["rows"] += 1
        for k in TOKEN_KEYS:
            a["tokens"][k] += t[k]
            a["models"][r.get("model") or "未记录"][k] += t[k]
        if isinstance(r.get("sourceCostUsd"), (int, float)):
            a["recordedSourceCostUsd"] += float(r["sourceCostUsd"])
            a["recordedSourceCostRows"] += 1

    # credits 真数 (qoder 等 token 置 0 不入账本;从 sessions-live 读)
    try:
        sessions = json.loads((base / "sessions-live.json").read_text(encoding="utf-8"))
    except Exception:
        sessions = {"sessions": []}
    sessions_total = 0
    for s in sessions.get("sessions", []):
        tok = s.get("tokens") or {}
        sessions_total += int(tok.get("total") or 0)
        credits = tok.get("credits")
        if isinstance(credits, (int, float)):
            ch = channel_for(channels_cfg, s.get("agent"), s.get("model"))
            if ch is not None:
                agg[ch["id"]]["credits"] += float(credits)
                agg[ch["id"]]["creditsSessions"] += 1

    price_map = {}
    for cand in (base / "price_map.json", HERE / "price_map.json"):
        try:
            price_map = json.loads(cand.read_text(encoding="utf-8"))
            break
        except Exception:
            pass

    out_channels, totals, unknown_channels = [], defaultdict(float), []
    amount_layer_total = unmatched["tokens"]["total"]
    for ch in channels_cfg:
        a = agg[ch["id"]]
        amount_layer_total += a["tokens"]["total"]
        bt, cur = ch.get("billingType"), ch.get("currency")
        amount, status, missing = None, ch.get("status"), []
        per_token_rate = None
        if bt == "free":
            amount, status = 0.0, "免费(真数)"
        elif bt == "metered":
            rates = ch.get("ratesPer1M") or {}
            missing = [k for k in TOKEN_KEYS[:-1]
                       if a["tokens"][k] > 0 and rates.get(k) is None]
            if not missing and a["rows"]:
                amount = round(sum(a["tokens"][k] * rates[k]
                                   for k in TOKEN_KEYS[:-1]) / 1e6, 6)
                status = "按量实价计算(估算,账单为准)"
            elif a["rows"]:
                status = f"待填实价:{','.join(missing)}"
        elif bt == "subscription":
            fee = ch.get("monthlyFee")
            if fee is None:
                if a["rows"]:
                    status = "待填实付月费"
                    missing = ["monthlyFee"]
            elif a["tokens"]["total"] > 0:
                denom = ch.get("allocationPeriodTokens") or a["tokens"]["total"]
                per_token_rate = fee / denom
                amount = round(fee * a["tokens"]["total"] / denom, 6)
                status = ("月费摊销(账本期=摊销期,整月费摊账本期用量)"
                          if not ch.get("allocationPeriodTokens")
                          else "月费摊销(按配置摊销期token)")
            else:
                status = "本期无用量行"
        elif bt == "credits":
            fee, allow = ch.get("monthlyFee"), ch.get("monthlyCreditsAllowance")
            if fee is None or allow is None:
                if a["creditsSessions"] or a["rows"]:
                    status = "待填月费/月credits额度"
                    missing = [k for k, v in (("monthlyFee", fee),
                               ("monthlyCreditsAllowance", allow)) if v is None]
            else:
                amount = round(a["credits"] * fee / allow, 6)
                status = "credits折算(估算,账单为准)"
        if amount is not None:
            totals[cur] += amount
        elif a["rows"] or a["creditsSessions"]:
            unknown_channels.append(ch["id"])
        out_channels.append({
            "id": ch["id"], "label": ch.get("label"), "billingType": bt,
            "currency": cur, "effectiveFrom": ch.get("effectiveFrom"),
            "rows": a["rows"],
            "models": sorted(a["models"].keys()),
            "tokens": a["tokens"],
            "creditsUsed": round(a["credits"], 6) if a["creditsSessions"] else None,
            "creditsSessions": a["creditsSessions"],
            "amount": amount, "amountStatus": status,
            "missingConfig": missing,
            "isEstimate": bt != "free",
            "perTokenRate": per_token_rate,
            "recordedSourceCostUsdPartial": (
                round(a["recordedSourceCostUsd"], 6)
                if a["recordedSourceCostRows"] else None),
            "recordedSourceCostRows": a["recordedSourceCostRows"],
            "listPriceEstimate": _list_price_estimate(a["models"], price_map)
            if a["rows"] else None,
            "referencePrice": ch.get("referencePrice"),
            "note": ch.get("note"),
        })

    return {
        "schema": "amount-account/v1",
        "generatedAt": now_iso(),
        "configFile": cfg_path.name,
        "effectiveFrom": cfg.get("effectiveFrom"),
        "basis": cfg.get("basis"),
        "amortization": cfg.get("amortization"),
        "isEstimate": True,
        "estimateNote": "金额为配置口径下的摊销/折算估算,不是账单实付;待填渠道金额为null不编,"
                        "合计只加已算渠道,不是总花费。",
        "channels": out_channels,
        "totalsByCurrencyComputedOnly": {k: round(v, 6) for k, v in totals.items()},
        "unknownAmountChannels": unknown_channels,
        "unmatched": {"rows": unmatched["rows"], "tokens": unmatched["tokens"],
                      "keys": sorted(unmatched["keys"])},
        "reconciliation": {
            "ledgerCountedRows": len(counted), "ledgerBadRows": bad,
            "ledgerCountedTotalTokens": ledger_total,
            "amountLayerTotalTokens": amount_layer_total,
            "diff": amount_layer_total - ledger_total,
            "sessionsLiveTotalTokens": sessions_total,
            "sessionsVsLedgerDiff": sessions_total - ledger_total,
            "note": "diff应为0(金额层全覆盖账本counted行);sessionsVsLedgerDiff非零为"
                    "60会话窗口滚动/刷新时差,账本initial-snapshot含已滚出窗口会话。",
        },
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    a = ap.parse_args()
    print(json.dumps(summary(config_path=a.config), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
