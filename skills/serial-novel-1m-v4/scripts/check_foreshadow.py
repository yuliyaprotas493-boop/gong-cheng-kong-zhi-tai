#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""伏笔台账校验（零依赖）。

用法：
    python scripts/check_foreshadow.py 台账/03_伏笔台账.md
    python scripts/check_foreshadow.py 台账/03_伏笔台账.md --current 137 --json

校验：七列齐全、编号唯一、类型/状态枚举、章号格式、已废有原因、超期未收。
只报告，不改台账。
"""

import argparse
import json
import re
import sys
from pathlib import Path

FIELDS = ["编号", "内容", "类型", "埋设章", "计划回收章", "支撑哪次反转", "状态"]
TYPES = {"短", "中", "长"}
STATUS = {"未收", "已收", "已废"}
ID_RE = re.compile(r"^F-\d{3}$")
CH_RE = re.compile(r"^\d{1,4}([–\-~]\d{1,4})?$")


def parse_table(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = []
    header = None
    for line in lines:
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            if "编号" in cells and "状态" in cells:
                header = cells
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if len(cells) < len(header):
            cells += [""] * (len(header) - len(cells))
        rows.append(dict(zip(header, cells)))
    return header, rows


def chapter_num(value: str):
    m = re.match(r"^(\d{1,4})", value.strip())
    return int(m.group(1)) if m else None


def validate(header, rows, current=None):
    issues = []
    seen = {}

    if header is None:
        return [{"level": "error", "row": 0, "msg": "未找到表头（需含“编号”“状态”）"}], {}

    for col in FIELDS:
        if col not in header:
            issues.append({"level": "error", "row": 0, "msg": f"缺列：{col}"})

    stats = {"total": 0, "未收": 0, "已收": 0, "已废": 0, "overdue": 0, "跨卷": 0}

    for i, row in enumerate(rows, 1):
        # 只跳过模板自带的示例行（内容以“示例：”开头，或备注写“示例行”）。
        # 不能见“示例”就跳过：真实条目在备注里写“示例条目”“参考示例”会被误杀。
        if row.get("内容", "").strip().startswith("示例") or "示例行" in row.get("备注", ""):
            continue
        fid = row.get("编号", "")
        if not fid:
            issues.append({"level": "warn", "row": i, "msg": "空行/缺编号，已跳过"})
            continue
        stats["total"] += 1

        if not ID_RE.match(fid):
            issues.append({"level": "error", "row": i, "msg": f"编号格式应为 F-001：{fid}"})
        if fid in seen:
            issues.append({"level": "error", "row": i, "msg": f"编号重复：{fid}（首次在第 {seen[fid]} 行）"})
        else:
            seen[fid] = i

        ftype = row.get("类型", "")
        if ftype not in TYPES:
            issues.append({"level": "error", "row": i, "msg": f"类型应为 短/中/长：{ftype}"})

        status = row.get("状态", "")
        if status not in STATUS:
            issues.append({"level": "error", "row": i, "msg": f"状态应为 未收/已收/已废：{status}"})
        else:
            stats[status] += 1

        for col in ("埋设章", "计划回收章"):
            v = row.get(col, "")
            if not CH_RE.match(v):
                issues.append({"level": "error", "row": i, "msg": f"{col} 应为章号或区间：{v}"})

        if not row.get("内容", "").strip():
            issues.append({"level": "warn", "row": i, "msg": "内容为空"})
        if not row.get("支撑哪次反转", "").strip():
            issues.append({"level": "warn", "row": i, "msg": "未标支撑哪次反转（不支撑任何反转的伏笔考虑删）"})

        if status == "已废" and not row.get("备注", "").strip():
            issues.append({"level": "error", "row": i, "msg": "已废伏笔必须在备注写原因"})

        if "跨卷" in row.get("备注", ""):
            stats["跨卷"] += 1

        due = chapter_num(row.get("计划回收章", ""))
        if current and status == "未收" and due and due < current:
            stats["overdue"] += 1
            issues.append({"level": "error", "row": i, "msg": f"超期未收：计划第 {due} 章，当前第 {current} 章（{fid}）"})

    return issues, stats


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="伏笔台账校验")
    parser.add_argument("ledger", help="03_伏笔台账.md 路径")
    parser.add_argument("--current", type=int, default=None, help="当前章号，用于查超期")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    path = Path(args.ledger)
    if not path.exists():
        print(f"文件不存在：{path}", file=sys.stderr)
        return 1

    header, rows = parse_table(path)
    issues, stats = validate(header, rows, args.current)

    errors = [x for x in issues if x["level"] == "error"]
    warns = [x for x in issues if x["level"] == "warn"]

    if args.json:
        print(json.dumps({"stats": stats, "errors": errors, "warnings": warns}, ensure_ascii=False, indent=2))
    else:
        print(f"台账：{path}")
        print(f"总条数：{stats.get('total', 0)}｜未收：{stats.get('未收', 0)}｜"
              f"已收：{stats.get('已收', 0)}｜已废：{stats.get('已废', 0)}｜"
              f"跨卷：{stats.get('跨卷', 0)}｜超期未收：{stats.get('overdue', 0)}")
        print("")
        if errors:
            print(f"错误 {len(errors)} 条：")
            for x in errors:
                print(f"  [行{x['row']}] {x['msg']}")
        else:
            print("错误：0")
        if warns:
            print(f"提醒 {len(warns)} 条：")
            for x in warns:
                print(f"  [行{x['row']}] {x['msg']}")
        else:
            print("提醒：0")
        if not args.current:
            print("")
            print("提示：加 --current 当前章号 可检查超期未收。")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
