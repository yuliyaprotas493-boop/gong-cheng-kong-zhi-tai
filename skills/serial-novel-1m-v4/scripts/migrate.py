#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 v4 的单文件项目迁移到 v5 的五目录结构。

用法：
    python scripts/migrate.py --project 我的书
    python scripts/migrate.py --project 我的书 --dry-run

做什么：
- 建 设定/ 大纲/ 正文/ 台账/ 研究/ 五个目录。
- 从 templates/ 复制六份台账模板（目标不存在才复制）。
- 把根目录或 memory/ 下散落的 00–05、细纲_、台账_、第XXX章 文件归位。
- 不覆盖任何已有文件；冲突时加 .migrated 后缀。

不做：不改正文内容，不合并台账，不猜缺失字段。
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"
DIRS = ["设定", "大纲", "正文", "台账", "研究"]
TEMPLATES = [
    "00_企划案.md",
    "01_设定圣经.md",
    "02_细纲.md",
    "03_伏笔台账.md",
    "04_状态同步.md",
    "05_章节索引.md",
]
CHAPTER_RE = re.compile(r"^第\s*\d{1,4}\s*章")


def target_dir(name: str):
    if name in {"00_企划案.md", "01_设定圣经.md"}:
        return "设定"
    if name == "02_细纲.md" or name.startswith("细纲_"):
        return "大纲"
    if name in {"03_伏笔台账.md", "04_状态同步.md", "05_章节索引.md"} or name.startswith("台账_"):
        return "台账"
    if CHAPTER_RE.match(name):
        return "正文"
    return None


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for i in range(1, 1000):
        candidate = path.with_name(f"{stem}.migrated{i}{suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{stem}.migrated{suffix}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="v4 → v5 项目目录迁移")
    parser.add_argument("--project", required=True)
    parser.add_argument("--templates", default=str(TEMPLATE_DIR))
    parser.add_argument("--dry-run", action="store_true", help="只打印，不落盘")
    args = parser.parse_args()

    root = Path(args.project).expanduser().resolve()
    if not root.exists():
        print(f"项目不存在：{root}", file=sys.stderr)
        return 1

    tpl_dir = Path(args.templates)
    actions = []

    for d in DIRS:
        p = root / d
        if not p.exists():
            actions.append(("创建目录", p, ""))
            if not args.dry_run:
                p.mkdir(parents=True, exist_ok=True)

    candidates = []
    for folder in [root, root / "memory"]:
        if folder.exists():
            for p in folder.iterdir():
                if p.is_file():
                    t = target_dir(p.name)
                    if t:
                        candidates.append((p, t))

    planned = set()  # dry-run 下记录“将要存在”的路径，避免模板判断误报覆盖
    for src, t in candidates:
        dst = root / t / src.name
        if dst.exists():
            dst = unique_path(dst)
        planned.add(str(dst))
        actions.append(("移动", src, str(dst)))
        if not args.dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))

    for name in TEMPLATES:
        src = tpl_dir / name
        dst = root / ("设定" if name in {"00_企划案.md", "01_设定圣经.md"} else "大纲" if name == "02_细纲.md" else "台账") / name
        if not src.exists():
            actions.append(("模板缺失", src, "跳过"))
            continue
        if dst.exists() or str(dst) in planned:
            actions.append(("已存在", dst, "跳过"))
            continue
        actions.append(("复制模板", dst, ""))
        if not args.dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    print(("【dry-run】" if args.dry_run else "") + f"项目：{root}")
    print(f"动作 {len(actions)} 条：")
    for kind, a, b in actions:
        print(f"  [{kind}] {a}" + (f" → {b}" if b else ""))
    if not actions:
        print("  无需迁移。")
    print("")
    print("迁移完成。下一步：逐项核对台账字段是否齐全；缺失字段不猜，标“待补”。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
