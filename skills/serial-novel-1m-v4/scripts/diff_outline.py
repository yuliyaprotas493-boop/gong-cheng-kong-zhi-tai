#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""正文与章纲偏差检查。

用法：
    python scripts/diff_outline.py --outline 大纲/细纲_第001章.md --prose 正文/第001章_初雪.md
    python scripts/diff_outline.py --outline ... --prose ... --json

提取章纲里的地点、在场人、本章要办的事、场景“决定”、章首/章尾，
在正文中查关键词命中率。只提示偏差，不判定文学质量。
"""

import argparse
import json
import re
import sys
from pathlib import Path

STOP = {
    "一个", "自己", "什么", "这个", "那个", "他们", "我们", "你们",
    "已经", "还是", "就是", "但是", "因为", "所以", "如果", "没有",
    "可以", "不能", "不是", "这样", "那样", "一下", "起来", "出来",
}
CJK = re.compile(r"[\u4e00-\u9fff]")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="gbk", errors="ignore")


def field(text: str, label: str) -> str:
    # 允许标签后跟括号说明，如“章首第一行（动作/对话/异常物件）：”
    # 冒号后只吃同一行的内容：模板里空字段的下一行是另一个字段名，不能被当成值
    m = re.search(
        rf"[-*][ \t]*{label}[ \t]*(?:（[^）]*）|\([^)]*\))?[ \t]*[：:][ \t]*([^\n]*)",
        text,
    )
    if not m:
        return ""
    value = m.group(1).strip()
    if not value or value.startswith(("-", "*", "（", "(")) or "填不出" in value:
        return ""
    return value


def decisions(text: str):
    out = []
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] in {"决定", "本章要办的事"}:
            v = cells[1]
            if not v or v.startswith("-"):
                continue
            # 模板占位符不是真实决定：括号说明、等号、斜杠枚举都跳过
            if re.search(r"[（(].*[）)]|=", v):
                continue
            out.append(v)
    return out


def strip_note(s: str) -> str:
    """去掉括号补充说明：“张队（电话）” → “张队”。"""
    return re.sub(r"[（(][^）)]*[）)]", "", s).strip()


def split_items(value: str):
    parts = re.split(r"[、，,；;。\n]+", value)
    return [strip_note(p).strip(" 　-—") for p in parts if len(strip_note(p).strip()) >= 2]


def bigrams(s: str):
    s = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", s)
    if len(s) <= 1:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def coverage(value: str, prose: str) -> float:
    """最长公共子串占条目长度的比例。

    整句硬匹配在真实正文上必然 0%（“擦监控屏”正文写成“擦屏”），
    只用 2 字滑窗又会把“商场一楼监控室”判死（正文只写“监控室”）。
    取最长公共子串，允许省略修饰语，但不允许语义整体缺失。
    """
    v = re.sub(r"\s+", "", value)
    p = re.sub(r"\s+", "", prose)
    if not v:
        return 0.0
    best = 0
    for i in range(len(v)):
        for j in range(i + best + 1, len(v) + 1):
            if v[i:j] in p:
                best = j - i
            else:
                break
    return best / len(v)


def keywords(value: str):
    return split_items(value)


def check(outline: Path, prose: Path):
    o = read_text(outline)
    p = read_text(prose)

    groups = {
        "地点": field(o, "地点"),
        "在场人": field(o, "在场人"),
        "本章要办的事": field(o, "本章要办的事"),
        "章首第一行": field(o, "章首第一行"),
        "章尾停在哪": field(o, "章尾停在哪"),
    }
    dec = decisions(o)
    if dec:
        groups["场景决定"] = "；".join(dec)

    report = {}
    THRESH = 0.4
    for name, value in groups.items():
        if not value:
            continue
        hits, misses = [], []
        for item in keywords(value):
            cov = coverage(item, p)
            if cov >= THRESH:
                hits.append(item)
            else:
                misses.append((item, round(cov * 100)))
        total = len(hits) + len(misses)
        report[name] = {
            "value": value[:80],
            "hits": hits,
            "misses": misses,
            "rate": round(len(hits) / total * 100, 1) if total else 0,
        }

    if not report:
        return {"error": "章纲未填可检查字段（地点/在场人/本章要办的事/章首第一行/场景决定）"}

    overall = round(sum(v["rate"] for v in report.values()) / len(report), 1)
    warnings = []
    for name, v in report.items():
        if v["rate"] < 50:
            detail = "、".join(f"{w}（覆盖 {c}%）" for w, c in v["misses"][:6])
            warnings.append(f"{name} 命中率 {v['rate']}%，正文可能没兑现：{detail}")

    return {"overall_rate": overall, "fields": report, "warnings": warnings}


def render(r: dict) -> str:
    if r.get("error"):
        return r["error"]
    out = [f"章纲兑现率：{r['overall_rate']}%（关键词粗检，不是文学判定）", ""]
    for name, v in r["fields"].items():
        out.append(f"{name}：{v['rate']}%｜命中 {len(v['hits'])}｜缺 {len(v['misses'])}")
        if v["misses"]:
            out.append("  未兑现：" + "、".join(f"{w}（覆盖 {c}%）" for w, c in v["misses"][:10]))
    if r["warnings"]:
        out.append("")
        out.append("偏差提示：")
        for w in r["warnings"]:
            out.append(f"  - {w}")
    return "\n".join(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="正文与章纲偏差检查")
    parser.add_argument("--outline", required=True)
    parser.add_argument("--prose", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    op, pp = Path(args.outline), Path(args.prose)
    if not op.exists():
        print(f"章纲不存在：{op}", file=sys.stderr)
        return 1
    if not pp.exists():
        print(f"正文不存在：{pp}", file=sys.stderr)
        return 1

    result = check(op, pp)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
