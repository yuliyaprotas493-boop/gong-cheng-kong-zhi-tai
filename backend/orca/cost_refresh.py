#!/usr/bin/env python3
"""费用按人真数据刷新: 跑 cost_by_person.py -> 原子写 cost-live.json (补 generatedAt/generatedBy)。
2026-12-15 升级: 先跑 cost_ledger.collect() 落 token 真账 (cost-ledger.jsonl),
再把 tokenAccount 摘要并进 cost-live.json。金额口径已定 (数据目录 cost_config.json, 示例见 cost_config.example.json): amountAccount 按渠道摊销/实价/credits 折算,估算明标,
待填渠道金额 null 不编;byPersonCostUsd 等旧字段原样保留。
接进 refresh.py 与 watchdog.py 巡检线, 只读本地 live 数据, 不碰凭据。
用法: python3 cost_refresh.py [--out PATH]
"""
import argparse, json, os, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
COST_PY = Path(os.environ.get("COST_BY_PERSON_PY", BACKEND / "scripts/cost_by_person.py"))
OUT = DATA / "cost-live.json"
sys.path.insert(0, str(HERE))
import cost_ledger  # noqa: E402
import cost_amount  # noqa: E402  金额口径层 (cost_config.json 摊销/实价/待填)
import cost_ccusage  # noqa: E402  ccusage 估算层 (6h 节流, 失败不拖垮刷新)
import snapshot_guard  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(COST_PY)], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            print(json.dumps({"ok": False, "err": (r.stderr or r.stdout or "")[-400:]}, ensure_ascii=False))
            return 1
        data = json.loads(r.stdout)
        # token 真账层: 采集失败不拖垮费用刷新, 但要在产出里明标
        try:
            collect_result = cost_ledger.collect(DATA)
            data["tokenAccount"] = cost_ledger.summary(DATA / "cost-ledger.jsonl")
            data["tokenAccount"]["collect"] = collect_result
        except Exception as e:
            data["tokenAccount"] = {"ok": False, "err": str(e)[:300],
                                    "note": "token 账本采集失败, 金额层随之不可用, 不估算"}
        # 金额口径层: 配置摊销/实价/credits; 失败明标不拖垮刷新
        try:
            data["amountAccount"] = cost_amount.summary(DATA)
        except Exception as e:
            data["amountAccount"] = {"ok": False, "err": str(e)[:300],
                                     "note": "金额层失败 (查 cost_config.json), token 真账不受影响"}
        # ccusage 估算层: 6h 内跑过跳过; 失败明标不拖垮费用刷新
        try:
            cc = cost_ccusage.ingest(DATA)
            data["costEstimate"] = cc.get("estimate") or \
                cost_ccusage.estimate_summary(DATA / "cost-ledger.jsonl")
            data["costEstimate"]["ingest"] = {k: cc.get(k) for k in
                                              ("ok", "appended", "skipped")}
        except Exception as e:
            data["costEstimate"] = {"ok": False, "err": str(e)[:300],
                                    "note": "ccusage 估算层失败, token 真账不受影响"}
        data["generatedAt"] = datetime.now(timezone.utc).isoformat()
        data["generatedBy"] = "scripts/cost_by_person.py"
        snapshot_guard.stamp(data, "cost-live", DATA)
        out = Path(a.out)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, out)
        ta = data.get("tokenAccount") or {}
        print(json.dumps({"ok": True, "out": str(out), "generatedAt": data["generatedAt"],
                          "ledgerRows": data.get("ledgerRows"),
                          "tokenLedgerRows": ta.get("ledgerRows"),
                          "tokenTotal": (ta.get("totals") or {}).get("total"),
                          "tokenAppended": (ta.get("collect") or {}).get("appended"),
                          "amountUnknownChannels": (data.get("amountAccount") or {})
                              .get("unknownAmountChannels"),
                          "amountReconciliationDiff": ((data.get("amountAccount") or {})
                              .get("reconciliation") or {}).get("diff"),
                          "seq": data.get("seq"),
                          "estimateUsdTotal": (data.get("costEstimate") or {})
                              .get("estimatedCostUsdTotal"),
                          "activityMessages": (data.get("activity") or {}).get("totalMessages"),
                          "sec": round(time.time() - t0, 2)}, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "err": str(e)[:400]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
