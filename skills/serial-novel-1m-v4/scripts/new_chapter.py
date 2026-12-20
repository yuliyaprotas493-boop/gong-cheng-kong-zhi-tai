#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成一章三件套：细纲、正文骨架、台账。

用法：
    python scripts/new_chapter.py --project 我的书 --no 1 --title 初雪
    python scripts/new_chapter.py --project 我的书 --no 12 --title 断桥 --force

- 自动创建 大纲/ 正文/ 台账/ 目录。
- 已存在同名文件时默认跳过；--force 才覆盖。
- 生成的是空骨架，不含占位正文，避免被字数脚本误算。
"""

import argparse
import re
import sys
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"

BAD_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]')

OUTLINE_FALLBACK = """# 章纲：第 {no} 章《{title}》

## 五要素坐标（填不出不许落笔）

- 时间：
- 地点：
- 在场人：
- 本章要办的事：
- 章末变化（不可逆）：

## 场景表（3–6 场，每场六拍）

### 场景 1

| 拍 | 内容 |
|---|---|
| 目标 |  |
| 阻力 |  |
| 结果 | 成 / 败 / 半成 |
| 反应 |  |
| 两难 |  |
| 决定 |  |

## 信息差

- 读者知道、主角不知道：
- 主角知道、对手不知道：
- 对手知道、主角不知道：

## 爽点与代价

- 爽点：
- 代价：
- 余波落在第几章：

## 伏笔

- 本章埋：
- 本章收：

## 章首 / 章尾

- 章首第一行：
- 章尾停在哪：

## 禁忌与配额

- 字数目标：2000（1800–2400）
- 场景数：3–6
- 本章不许出现：
- 本章必须出现：
"""

PROSE_SKELETON = """# 第{no}章 {title}

<!-- 写前先读：细纲_第{no}章.md、上一章台账、03_伏笔台账.md。
     目标 2000 字（1800–2400），3–6 个场景，每场六拍。
     写完跑：python scripts/wc_chapter.py 本章.md
             python scripts/check_style.py 本章.md -->
"""

LEDGER_SKELETON = """# 台账：第 {no} 章《{title}》

## 状态同步（3–4 行）

- 位置 →
- 关系变化 →
- 资源 / 伤势 →
- 新增信息 / 新债 →

## 伏笔

- 本章埋：
- 本章收：

## 索引行（写完填回 05_章节索引.md）

| {no} | {title} |  |  |  |  |  |  |
"""


def safe_title(title: str) -> str:
    cleaned = BAD_CHARS.sub("", title).strip()
    return cleaned or "未命名"


def write_if_absent(path: Path, content: str, force: bool) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force:
        return f"[跳过] 已存在：{path}"
    path.write_text(content, encoding="utf-8", newline="\n")
    return f"[写入] {path}"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="生成一章三件套")
    parser.add_argument("--project", required=True, help="项目根目录")
    parser.add_argument("--no", type=int, required=True, help="章号")
    parser.add_argument("--title", required=True, help="章名")
    parser.add_argument("--force", action="store_true", help="覆盖已存在文件")
    args = parser.parse_args()

    if args.no < 1:
        print("章号必须 ≥1", file=sys.stderr)
        return 2

    root = Path(args.project).expanduser().resolve()
    no = f"{args.no:03d}"
    title = safe_title(args.title)

    tpl = TEMPLATE_DIR / "章纲_第X章.md"
    if tpl.exists():
        outline = tpl.read_text(encoding="utf-8")
        outline = outline.replace("第 X 章", f"第 {no} 章").replace("《章名》", f"《{title}》")
    else:
        outline = OUTLINE_FALLBACK.format(no=no, title=title)

    targets = [
        (root / "大纲" / f"细纲_第{no}章.md", outline),
        (root / "正文" / f"第{no}章_{title}.md", PROSE_SKELETON.format(no=no, title=title)),
        (root / "台账" / f"台账_第{no}章.md", LEDGER_SKELETON.format(no=no, title=title)),
    ]

    # 正文按章号判重：同一章已有任意标题的正文，就不再用新标题生成第二份
    existing_prose = sorted((root / "正文").glob(f"第{no}章_*.md"))
    for path, content in targets:
        if path.parent.name == "正文" and existing_prose and path not in existing_prose and not args.force:
            print(f"[跳过] 第{no}章已有正文：{existing_prose[0].name}（换标题请先删旧文件或用 --force）")
            continue
        print(write_if_absent(path, content, args.force))

    print("")
    print("下一步：先填 细纲，再写正文；写完跑 wc_chapter.py 与 check_style.py。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
