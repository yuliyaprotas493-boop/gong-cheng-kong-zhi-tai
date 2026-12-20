#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评测运行器：跑可自动判定的用例，列出需人工判定的用例。

用法：
    python evals/run_evals.py
    python evals/run_evals.py --json

自动用例只验证“机器能验的部分”：字数区间、T1 命中数、结构问题数、自检分。
语义质量（梗概是否合格、场景是否有决定）由 manual/ 下用例交给人工或 AI 按清单判定。
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
EVALS = Path(__file__).resolve().parent

STYLE = SCRIPTS / "check_style.py"
WC = SCRIPTS / "wc_chapter.py"


def run_json(script: Path, target: Path):
    proc = subprocess.run(
        [sys.executable, str(script), str(target), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if not proc.stdout.strip():
        return None, (proc.stderr or "无输出").strip()[:300]
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None, proc.stdout[:300]
    if isinstance(data, list):
        if not data:
            return None, "结果为空"
        data = data[0]
    return data, None


def case_negative_01():
    data, err = run_json(STYLE, EVALS / "negative-01-ai-style.md")
    if err:
        return False, f"脚本失败：{err}"
    t1 = len(data["t1"])
    st = len(data["structure"])
    ok = t1 >= 8 and st >= 3
    return ok, f"T1={t1}（需≥8） 结构={st}（需≥3） 分={data['score']}"


def case_negative_02():
    data, err = run_json(STYLE, EVALS / "auto" / "negative-02-report-style.md")
    if err:
        return False, f"脚本失败：{err}"
    t1 = len(data["t1"])
    st = len(data["structure"])
    ok = t1 >= 3 or st >= 1
    return ok, f"T1={t1} 结构={st}（需 T1≥3 或 结构≥1） 分={data['score']}"


def case_negative_03():
    data, err = run_json(STYLE, EVALS / "auto" / "negative-03-pose-style.md")
    if err:
        return False, f"脚本失败：{err}"
    t4 = len(data["t4"]["hits"])
    ok = t4 >= 4
    return ok, f"T4={t4}（需≥4） 分={data['score']}"


def case_prose_01():
    wc, err = run_json(WC, EVALS / "auto" / "prose-01-good.md")
    if err:
        return False, f"字数脚本失败：{err}"
    st, err2 = run_json(STYLE, EVALS / "auto" / "prose-01-good.md")
    if err2:
        return False, f"风格脚本失败：{err2}"
    han = wc["han"]
    score = st["score"]
    t1 = len(st["t1"])
    struct = len(st["structure"])
    t4 = len(st["t4"]["hits"])
    ok = 1800 <= han <= 2400 and score >= 70 and t1 <= 3 and struct == 0 and t4 == 0
    return ok, f"汉字={han}（需1800–2400） 分={score}（需≥70） T1={t1}（需≤3） 结构={struct}（需0） T4={t4}（需0）"


def case_prose_02():
    data, err = run_json(WC, EVALS / "auto" / "prose-02-short.md")
    if err:
        return False, f"脚本失败：{err}"
    han = data["han"]
    return han < 1800, f"汉字={han}（需<1800，判定偏短）"


def case_prose_03():
    data, err = run_json(STYLE, EVALS / "auto" / "prose-03-flat-sentences.md")
    if err:
        return False, f"脚本失败：{err}"
    joined = " ".join(data["t3"]["issues"] + data["structure"])
    ok = "连续" in joined
    return ok, f"T3={data['t3']['issues']} 结构={data['structure']}"


def case_schemas():
    files = [
        ROOT / "schemas" / "chapter.schema.json",
        ROOT / "schemas" / "foreshadow.schema.json",
        ROOT / "schemas" / "character.schema.json",
    ]
    problems = []
    for f in files:
        if not f.exists():
            problems.append(f"{f.name} 不存在")
            continue
        raw = f.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            problems.append(f"{f.name} 解析失败：{exc}")
            continue
        if "$schema" not in data:
            problems.append(f"{f.name} 缺 $schema")
        defs = data.get("$defs", {})
        for ref in sorted(set(re.findall(r"#/\$defs/([A-Za-z0-9_]+)", raw))):
            if ref not in defs:
                problems.append(f"{f.name} 引用缺失 $defs/{ref}")
        props = set(data.get("properties", {}))
        for req in data.get("required", []):
            if req not in props:
                problems.append(f"{f.name} required 里的 {req} 不在 properties")
    if problems:
        return False, "；".join(problems)
    return True, f"{len(files)} 份 schema 结构自检通过（JSON/引用/required）"


AUTO = [
    ("negative-01 AI 腔", case_negative_01),
    ("negative-02 汇报体", case_negative_02),
    ("negative-03 姿态体", case_negative_03),
    ("prose-01 合格样本", case_prose_01),
    ("prose-02 过短", case_prose_02),
    ("prose-03 平句", case_prose_03),
    ("schemas 三件套", case_schemas),
]


def manual_cases():
    out = []
    for p in sorted((EVALS / "manual").glob("*.md")):
        text = p.read_text(encoding="utf-8")
        has_id = "id:" in text
        has_expect = "expect:" in text
        out.append({"file": p.name, "ready": has_id and has_expect})
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="评测运行器")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    results = []
    passed = 0
    for name, fn in AUTO:
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"异常：{exc}"
        results.append({"case": name, "pass": ok, "detail": detail})
        passed += 1 if ok else 0

    manual = manual_cases()
    total = len(AUTO)

    if args.json:
        print(json.dumps(
            {"auto_passed": passed, "auto_total": total, "results": results, "manual": manual},
            ensure_ascii=False, indent=2,
        ))
    else:
        print(f"自动用例：{passed}/{total} 通过")
        print("")
        for r in results:
            mark = "PASS" if r["pass"] else "FAIL"
            print(f"[{mark}] {r['case']}")
            print(f"       {r['detail']}")
        print("")
        print(f"人工用例：{len(manual)} 个（按文件内“必须做到/不许出现”判定）")
        for m in manual:
            flag = "就绪" if m["ready"] else "缺字段"
            print(f"  - {m['file']}（{flag}）")

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
