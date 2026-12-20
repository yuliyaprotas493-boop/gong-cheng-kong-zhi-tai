#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""50 章审计：章节索引 + 伏笔台账汇总。

用法：
    python scripts/audit_50.py --index 台账/05_章节索引.md --ledger 台账/03_伏笔台账.md
    python scripts/audit_50.py --index ... --ledger ... --from 51 --to 100 --json

只汇总，不修改文件。发现问题给建议，不替作者做决定。
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path


def parse_table(path: Path, must_have: str):
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = None
    rows = []
    for line in lines:
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            if must_have in cells:
                header = cells
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if len(cells) < len(header):
            cells += [""] * (len(header) - len(cells))
        rows.append(dict(zip(header, cells)))
    return rows


def to_int(value: str):
    m = re.search(r"\d+", value or "")
    return int(m.group()) if m else None


def audit(index_path: Path, ledger_path: Path, start=None, end=None):
    chapters = parse_table(index_path, "章")
    items = []
    for row in chapters:
        no = to_int(row.get("章", ""))
        if no is None:
            continue
        if start and no < start:
            continue
        if end and no > end:
            continue
        items.append(
            {
                "no": no,
                "title": row.get("标题", ""),
                "type": row.get("章型", "").strip() or "未填",
                "hook": row.get("钩型", "").strip() or "未填",
                "words": to_int(row.get("字数", "")) or 0,
            }
        )

    if not items:
        return {"error": "索引中没有可审计的章节", "chapters": 0}

    items.sort(key=lambda x: x["no"])
    words = [x["words"] for x in items if x["words"] > 0]
    total = sum(words)
    avg = round(total / len(words), 1) if words else 0

    type_dist = Counter(x["type"] for x in items)
    hook_dist = Counter(x["hook"] for x in items)

    max_run = 1
    run = 1
    run_hook = items[0]["hook"]
    for prev, cur in zip(items, items[1:]):
        if cur["hook"] == prev["hook"]:
            run += 1
            if run > max_run:
                max_run = run
                run_hook = cur["hook"]
        else:
            run = 1

    short = [x["no"] for x in items if 0 < x["words"] < 1800]
    long = [x["no"] for x in items if x["words"] > 2400]
    zero = [x["no"] for x in items if x["words"] == 0]

    fores = parse_table(ledger_path, "编号")
    f_stats = Counter()
    overdue = []
    last_ch = items[-1]["no"]
    for r in fores:
        if r.get("内容", "").strip().startswith("示例") or "示例行" in r.get("备注", ""):
            continue
        status = r.get("状态", "").strip()
        f_stats[status or "未填"] += 1
        due = to_int(r.get("计划回收章", ""))
        if status == "未收" and due and due < last_ch:
            overdue.append({"id": r.get("编号", ""), "due": due})

    advice = []
    if zero:
        advice.append(f"有 {len(zero)} 章字数为 0，先确认正文是否为空：{zero[:10]}")
    if words and len(short) / len(items) > 0.2:
        advice.append(f"偏短章占比 {len(short)/len(items):.0%}，检查是否场景不足或水线删过头")
    if max_run >= 3:
        advice.append(f"钩型“{run_hook}”连续 {max_run} 章，建议换钩型（§5.8）")
    if type_dist.get("未填", 0) > len(items) * 0.5:
        advice.append("过半章节未填章型，先补索引再做结构判断")
    if overdue:
        advice.append(f"有 {len(overdue)} 条伏笔超期未收，优先处理：{', '.join(x['id'] for x in overdue[:8])}")
    if not advice:
        advice.append("本期无明显结构问题；继续按章纲推进。")

    return {
        "range": [items[0]["no"], items[-1]["no"]],
        "chapters": len(items),
        "total_words": total,
        "avg_words": avg,
        "min_words": min(words) if words else 0,
        "max_words": max(words) if words else 0,
        "short_chapters": short,
        "long_chapters": long,
        "empty_chapters": zero,
        "type_dist": dict(type_dist),
        "hook_dist": dict(hook_dist),
        "max_same_hook_run": max_run,
        "max_same_hook": run_hook,
        "foreshadow": dict(f_stats),
        "overdue": overdue,
        "advice": advice,
    }


def render(r: dict) -> str:
    if r.get("error"):
        return r["error"]
    out = [
        f"审计范围：第 {r['range'][0]}–{r['range'][1]} 章，共 {r['chapters']} 章",
        f"总字数：{r['total_words']:,}｜平均：{r['avg_words']}"
        f"｜最短：{r['min_words']}｜最长：{r['max_words']}",
        f"章节状态：偏短 {len(r['short_chapters'])}｜偏长 {len(r['long_chapters'])}｜空章 {len(r['empty_chapters'])}",
        "",
        "章型分布：" + "｜".join(f"{k} {v}" for k, v in r["type_dist"].items()),
        "钩型分布：" + "｜".join(f"{k} {v}" for k, v in r["hook_dist"].items()),
        f"最长同型钩：{r['max_same_hook']} × {r['max_same_hook_run']} 章",
        "",
        "伏笔：" + ("｜".join(f"{k} {v}" for k, v in r["foreshadow"].items()) if r["foreshadow"] else "台账无有效条目（示例行已跳过或未填）"),
        "",
        "建议：",
    ]
    for a in r["advice"]:
        out.append(f"- {a}")
    return "\n".join(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="50 章审计")
    parser.add_argument("--index", required=True)
    parser.add_argument("--ledger", default=None)
    parser.add_argument("--from", dest="start", type=int, default=None)
    parser.add_argument("--to", dest="end", type=int, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    idx = Path(args.index)
    if not idx.exists():
        print(f"索引不存在：{idx}", file=sys.stderr)
        return 1
    ledger = Path(args.ledger) if args.ledger else Path("__none__")

    result = audit(idx, ledger, args.start, args.end)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render(result))
    return 1 if result.get("error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
