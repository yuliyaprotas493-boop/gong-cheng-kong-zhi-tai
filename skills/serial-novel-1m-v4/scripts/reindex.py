#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描正文目录，重建章节索引骨架。

用法：
    python scripts/reindex.py --prose 正文 --out 台账/05_章节索引.md
    python scripts/reindex.py --prose 正文 --out 台账/05_章节索引.md --json

规则：
- 文件名需匹配 `第001章_标题.md` 或 `第001章-标题.md`。
- 已有索引行的人工字段（章型、钩型、伏笔）保留，只更新标题与字数。
- 新章追加行，未填字段留空，不猜。
"""

import argparse
import json
import re
import sys
from pathlib import Path

CJK = re.compile(r"[\u4e00-\u9fff]")
NAME_RE = re.compile(r"^第\s*(\d{1,4})\s*章[\s_\-—]*(.*?)\.(md|txt)$", re.I)
HEADER = ["章", "标题", "一句话事件", "章型", "钩型", "字数", "新增伏笔", "回收伏笔"]


def han_count(text: str) -> int:
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    return len(CJK.findall(text))


def parse_index(path: Path):
    rows = {}
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2 or not cells[0].isdigit():
            continue
        try:
            no = int(cells[0])
        except ValueError:
            continue
        cells += [""] * (len(HEADER) - len(cells))
        rows[no] = dict(zip(HEADER, cells))
    return rows


def scan_prose(prose: Path):
    found = {}
    for p in sorted(prose.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in {".md", ".txt"}:
            continue
        m = NAME_RE.match(p.name)
        if not m:
            continue
        no = int(m.group(1))
        title = (m.group(2) or "").strip() or p.stem
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = p.read_text(encoding="gbk", errors="ignore")
        found[no] = {"title": title, "words": han_count(text), "file": str(p)}
    return found


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="重建章节索引")
    parser.add_argument("--prose", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    prose = Path(args.prose)
    out = Path(args.out)
    if not prose.exists():
        print(f"正文目录不存在：{prose}", file=sys.stderr)
        return 1

    old = parse_index(out)
    found = scan_prose(prose)
    if not found:
        print("未扫描到匹配的文件名（需 第001章_标题.md）。", file=sys.stderr)
        return 1

    merged = []
    for no in sorted(found):
        base = old.get(no, {k: "" for k in HEADER})
        base["章"] = str(no)
        base["标题"] = found[no]["title"]
        base["字数"] = str(found[no]["words"])
        merged.append(base)

    lines = [
        "# 05 章节索引",
        "",
        f"> 由 `scripts/reindex.py` 生成；共 {len(merged)} 章。人工字段（章型/钩型/伏笔）保留。",
        "",
        "| " + " | ".join(HEADER) + " |",
        "|" + "---|" * len(HEADER),
    ]
    for r in merged:
        lines.append("| " + " | ".join(r.get(k, "") for k in HEADER) + " |")
    lines.append("")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8", newline="\n")

    total = sum(f["words"] for f in found.values())
    avg = round(total / len(found), 1)
    summary = {
        "chapters": len(found),
        "total_words": total,
        "avg_words": avg,
        "short": sorted([n for n, f in found.items() if f["words"] < 1800]),
        "long": sorted([n for n, f in found.items() if f["words"] > 2400]),
        "out": str(out),
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"已写入：{out}")
        print(f"章数：{len(found)}｜总字数：{total:,}｜平均：{avg}")
        if summary["short"]:
            print(f"偏短（<1800）：{', '.join(map(str, summary['short']))}")
        if summary["long"]:
            print(f"偏长（>2400）：{', '.join(map(str, summary['long']))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
