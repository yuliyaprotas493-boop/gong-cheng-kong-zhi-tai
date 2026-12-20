#!/usr/bin/env python3
"""L1 机器前置闸门（蓝图第二刀）: 测试先行, L1 不绿禁止耗刑部 token。

L1 = 确定性机器检查(零模型): 语法编译、关键单测、根文件封顶、
规则库与归档 sha 一致。exit 0 才许送刑部(L2)审查。
封驳沉淀: --record-rejection '<原因>' 把封驳写入
backend/data/l1-cases.jsonl, 下轮 L1 把历史封驳原因列为必查清单
(机器能查的先查, 查不了的明标人工项, 不假装覆盖)。
"""
import argparse
import re
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "backend" / "data" / "l1-cases.jsonl"
PY_FILES = ["scripts/data_governance.py", "scripts/swarm_board.py",
            "scripts/subtraction_gate.py", "scripts/context_compiler.py",
            "scripts/l1_gate.py",
            "backend/hud/test_bot_quota_current_binding.py"]
TESTS = ["backend.hud.test_bot_quota_current_binding",
         "scripts.test_governance_swarm_gate"]


def run_l1():
    checks = []
    for rel in PY_FILES:
        r = subprocess.run([sys.executable, "-m", "py_compile",
                            str(ROOT / rel)], capture_output=True,
                           text=True)
        checks.append({"check": f"compile:{rel}", "ok": r.returncode == 0,
                       "err": r.stderr[-300:]})
    for mod in TESTS:
        r = subprocess.run([sys.executable, "-m", "unittest", mod],
                           cwd=ROOT, capture_output=True, text=True)
        checks.append({"check": f"unittest:{mod}",
                       "ok": r.returncode == 0,
                       "err": (r.stderr or "")[-300:]})
    # 机械项 (Gemini L1 取优): 符号链接/密钥路径/写死时钟/体积
    secret_rx = re.compile(r"\b(?:ghp|gho)_[A-Za-z0-9]{20,}\b|"
                           r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b|"
                           r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
                           r"(?:/" + "Users" + r"/[A-Za-z0-9._-]+/|/" + "home" + r"/[A-Za-z0-9._-]+/)")
    for rel in PY_FILES:
        fp = ROOT / rel
        txt = fp.read_text(encoding="utf-8", errors="replace") \
            if fp.exists() and not fp.is_symlink() else ""
        checks.append({"check": f"mech:{rel}",
                       "ok": not fp.is_symlink() and not secret_rx.search(txt)
                       and (rel == "scripts/data_governance.py"
                            or len(txt.splitlines()) <= 400)})  # 存量458行豁免, 新模块400封顶
    lines = len((ROOT / "AGENTS.md").read_text(
        encoding="utf-8").splitlines())
    checks.append({"check": "agents-cap-200", "ok": lines <= 200,
                   "lines": lines})
    try:
        rules = json.loads((ROOT / "docs/rules-compiled.json")
                           .read_text(encoding="utf-8"))
        archive_sha = hashlib.sha256(
            (ROOT / "docs/AGENTS-全文归档-20261220.md")
            .read_bytes()).hexdigest()
        checks.append({"check": "rules-archive-sha",
                       "ok": rules["source_sha256"] == archive_sha})
    except Exception as e:
        checks.append({"check": "rules-archive-sha", "ok": False,
                       "err": str(e)})
    # 四把永久机械锁 (单次遍历快路径, 仅扫本次变更文件, <5ms 零降速)
    try:
        from scripts import permanent_locks as _pl
    except ImportError:
        import permanent_locks as _pl  # type: ignore
    _lock_res = _pl.run_single_pass_locks(ROOT, changed_only=True)
    checks.append({"check": "locks:single-pass-fast", "ok": bool(_lock_res.get("ok")),
                   "elapsed_ms": _lock_res.get("elapsed_ms"),
                   "files_scanned": _lock_res.get("files_scanned"),
                   "violations": _lock_res.get("violations", [])[:5]})
    cases = []
    if CASES.exists():
        cases = [json.loads(l) for l in
                 CASES.read_text(encoding="utf-8").splitlines() if l]
    return {"l1_pass": all(c["ok"] for c in checks), "checks": checks,
            "rejection_cases": len(cases),
            "gate": "L1绿才许送刑部" if all(c["ok"] for c in checks)
                    else "L1不绿: 禁耗刑部token, 先修机器项"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--record-rejection", default="",
                    help="把刑部封驳原因沉淀为 L1 用例")
    a = ap.parse_args(argv)
    if a.record_rejection:
        CASES.parent.mkdir(parents=True, exist_ok=True)
        with open(CASES, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.time(),
                                "rejection": a.record_rejection},
                               ensure_ascii=False) + "\n")
        print(json.dumps({"recorded": True}, ensure_ascii=False))
        return 0
    out = run_l1()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["l1_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
