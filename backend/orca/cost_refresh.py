#!/usr/bin/env python3
"""费用按人真数据刷新: 跑 cost_by_person.py -> 原子写 cost-live.json (补 generatedAt/generatedBy)。
接进 refresh.py 与 watchdog.py 巡检线, 只读 agent.db/comms.jsonl/cost-ledger.jsonl, 不碰凭据。
用法: python3 cost_refresh.py [--out PATH]
"""
import argparse, json, os, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CONSOLE_DATA_DIR", HERE.parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
COST_PY = Path(os.environ.get("COST_BY_PERSON_PY", HERE.parent / "scripts/cost_by_person.py"))
OUT = DATA / "cost-live.json"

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
        data["generatedAt"] = datetime.now(timezone.utc).isoformat()
        data["generatedBy"] = str(COST_PY)
        out = Path(a.out)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, out)
        print(json.dumps({"ok": True, "out": str(out), "generatedAt": data["generatedAt"],
                          "ledgerRows": data.get("ledgerRows"),
                          "activityMessages": (data.get("activity") or {}).get("totalMessages"),
                          "sec": round(time.time() - t0, 2)}, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "err": str(e)[:400]}, ensure_ascii=False))
        return 1

if __name__ == "__main__":
    sys.exit(main())
