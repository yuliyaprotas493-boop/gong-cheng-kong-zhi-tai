#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""章节字数与节奏统计（零依赖）。

用法：
    python scripts/wc_chapter.py 正文/第001章.md
    python scripts/wc_chapter.py 正文/ --json
    python scripts/wc_chapter.py 正文/第001章.md --json

只统计，不改稿。字数按汉字计，不含标点。
"""

import argparse
import json
import re
import sys
from pathlib import Path

CJK = re.compile(r"[\u4e00-\u9fff]")
SENT_END = re.compile(r"[。！？…]+")
DIALOG_MARK = re.compile(r"[“”「」]")
MD_NOISE = [
    (re.compile(r"```.*?```", re.S), ""),
    (re.compile(r"^#{1,6}\s*", re.M), ""),
    (re.compile(r"\*\*|__|`|~~"), ""),
]


def clean_markdown(text: str) -> str:
    for pattern, repl in MD_NOISE:
        text = pattern.sub(repl, text)
    return text


def han_count(text: str) -> int:
    return len(CJK.findall(text))


def analyze(text: str) -> dict:
    raw = clean_markdown(text)
    paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    total = han_count(raw)
    para_lens = [han_count(p) for p in paras]

    dialog_paras = [p for p in paras if DIALOG_MARK.search(p)]
    dialog_chars = sum(han_count(p) for p in dialog_paras)

    sentences = [s for s in SENT_END.split(raw) if han_count(s) > 0]
    sent_lens = [han_count(s) for s in sentences]
    avg_sent = round(sum(sent_lens) / len(sent_lens), 1) if sent_lens else 0

    de_count = raw.count("的")
    de_density = round(de_count / total * 100, 2) if total else 0

    if total < 1800:
        verdict = "偏短"
    elif total > 2400:
        verdict = "偏长"
    else:
        verdict = "合格"

    return {
        "file": "",
        "han": total,
        "verdict": verdict,
        "paras": len(paras),
        "dialog_paras": len(dialog_paras),
        "dialog_para_ratio": round(len(dialog_paras) / len(paras) * 100, 1) if paras else 0,
        "dialog_char_ratio": round(dialog_chars / total * 100, 1) if total else 0,
        "sentences": len(sentences),
        "avg_sentence": avg_sent,
        "longest_para": max(para_lens) if para_lens else 0,
        "de_density_per_100": de_density,
        "avg_para": round(total / len(paras), 1) if paras else 0,
    }


def render(r: dict) -> str:
    lines = [
        f"文件：{r['file']}",
        f"汉字：{r['han']:,}（目标 1800–2400，{r['verdict']}）",
        f"段落：{r['paras']}｜对话段：{r['dialog_paras']}（{r['dialog_para_ratio']}%）"
        f"｜对话字数占比：{r['dialog_char_ratio']}%",
        f"句子：{r['sentences']}｜平均句长：{r['avg_sentence']} 字"
        f"｜最长段：{r['longest_para']} 字｜平均段长：{r['avg_para']} 字",
        f"“的”密度：{r['de_density_per_100']}/百字（估算，仅供参考）",
    ]
    return "\n".join(lines)


def iter_files(path: Path):
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.is_file() and p.suffix.lower() in {".md", ".txt"}:
                yield p
    elif path.is_file():
        yield path


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="章节字数与节奏统计")
    parser.add_argument("paths", nargs="+", help="文件或目录")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    results = []
    for raw_path in args.paths:
        path = Path(raw_path)
        if not path.exists():
            print(f"[跳过] 不存在：{path}", file=sys.stderr)
            continue
        for f in iter_files(path):
            try:
                text = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = f.read_text(encoding="gbk", errors="ignore")
            r = analyze(text)
            r["file"] = str(f)
            results.append(r)

    if not results:
        print("没有可统计的文件。", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for i, r in enumerate(results):
            if i:
                print("-" * 48)
            print(render(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
