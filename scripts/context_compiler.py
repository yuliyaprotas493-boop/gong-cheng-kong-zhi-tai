#!/usr/bin/env python3
"""Context Compiler 第一刀（2026-12-20 蓝图）: 把 AGENTS 全文归档
编译成结构化规则库, 按席位+目标文件注入 <=3KB, 不再整份塞上下文。

- compile: 归档 md 按标题切规则条目 {id,title,body,tags,sha},
  tags 由关键词词典打标(席位/文件域), 落 docs/rules-compiled.json
- inject --seat 工部 --file src/App.tsx: 按 tag 相关度排序取条目,
  累计 <=3072 字节输出; 铁律条目恒优先。
根 AGENTS.md 封顶 200 行(见 check: 超限 exit 1)。
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "docs" / "AGENTS-全文归档-20261220.md"
RULES = ROOT / "docs" / "rules-compiled.json"
BUDGET = 3072
TAG_WORDS = {
    "工部": ["界面", "前端", "构建", "部署", "真机", "截图"],
    "刑部": ["审查", "封驳", "回执", "证据", "虚报"],
    "兵部": ["调研", "GitHub", "技能"],
    "尚书": ["派活", "调度", "额度", "巡检", "队列"],
    "户部": ["账本", "费用", "对账"],
    "礼部": ["报告", "口径", "落文"],
    "吏部": ["名册", "席位", "上岗"],
    "中书": ["规划", "目标", "战略"],
    "门下": ["审查", "封驳"],
    "太子": ["沟通", "审批", "用户"],
    "src/": ["界面", "前端", "底栏", "panel"],
    "scripts/": ["闸门", "脚本", "派活", "巡检"],
    "backend/": ["后端", "数据", "账本", "投影"],
    "铁律": ["铁律", "真通", "不编造", "明标"],
}


def compile_rules(src=ARCHIVE):
    text = src.read_text(encoding="utf-8")
    parts = re.split(r"(?m)^(#{1,3} .+)$", text)
    rules = []
    for i in range(1, len(parts), 2):
        title = parts[i].lstrip("# ").strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        # 长节再按段落切, 单条 <=1200 字保证可注入
        chunks = [body[j:j + 1200] for j in range(0, max(len(body), 1),
                                                  1200)] or [""]
        for k, chunk in enumerate(chunks):
            tags = [t for t, words in TAG_WORDS.items()
                    if any(w in title + chunk for w in words)]
            rules.append({
                "id": f"r{len(rules):04d}", "title": title,
                "part": k, "body": chunk, "tags": tags,
                "sha": hashlib.sha256(
                    (title + chunk).encode()).hexdigest()[:12]})
    return {"source": src.name, "source_sha256": hashlib.sha256(
        text.encode()).hexdigest(), "count": len(rules),
        "rules": rules}


def inject(seat="", target="", budget=BUDGET, rules=None):
    rules = rules or json.loads(RULES.read_text(encoding="utf-8"))["rules"]
    def score(r):
        s = 0
        if "铁律" in r["tags"]:
            s += 100
        if seat and seat in r["tags"]:
            s += 50
        for prefix in ("src/", "scripts/", "backend/"):
            if target.startswith(prefix) and prefix in r["tags"]:
                s += 40
        return s
    def cap(s):  # UTF-8 字节硬顶 (Gemini 版严格封顶, 取优吸收)
        return s.encode()[:budget].decode("utf-8", "ignore")
    picked, total = [], 0
    if not any(score(r) > 0 for r in rules):
        # 未映射兜底: 无匹配不许静默空注入, 回铁律+明标
        iron = [r for r in rules if "铁律" in r["tags"]][:2]
        head = "<!-- 未映射席位/文件: 兜底注入铁律, 须补tag词典 -->\n"
        return cap(head + "\n".join(
            f"## {r['title']}\n{r['body']}" for r in iron))
    for r in sorted(rules, key=score, reverse=True):
        if score(r) == 0:
            continue
        piece = f"## {r['title']}\n{r['body']}\n"
        sep = 1 if picked else 0  # join 分隔符计入预算, 防超 1 字节
        if total + sep + len(piece.encode()) > budget:
            piece = piece.encode()[:max(budget - total - sep, 0)].decode(
                "utf-8", "ignore")
            if piece.strip():
                picked.append(piece)
            break
        picked.append(piece)
        total += sep + len(piece.encode())
    return cap("\n".join(picked))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("compile")
    ij = sub.add_parser("inject")
    ij.add_argument("--seat", default="")
    ij.add_argument("--file", default="")
    sub.add_parser("check")   # 根 AGENTS 封顶 200 行
    a = ap.parse_args(argv)
    if a.cmd == "compile":
        doc = compile_rules()
        RULES.write_text(json.dumps(doc, ensure_ascii=False),
                         encoding="utf-8")
        print(json.dumps({"rules": doc["count"],
                          "source_sha256": doc["source_sha256"][:16]}))
        return 0
    if a.cmd == "inject":
        out = inject(a.seat, a.file)
        print(out)
        print(f"<!-- injected {len(out.encode())}B / {BUDGET}B -->",
              file=sys.stderr)
        return 0
    lines = len((ROOT / "AGENTS.md").read_text(
        encoding="utf-8").splitlines())
    print(json.dumps({"agents_lines": lines, "cap": 200}))
    return 0 if lines <= 200 else 1


if __name__ == "__main__":
    sys.exit(main())
