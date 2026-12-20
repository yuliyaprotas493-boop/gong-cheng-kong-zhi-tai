# -*- coding: utf-8 -*-
"""最小示例一键跑：验证 5 个脚本能读这个项目结构。

    python examples/minimal/_run_demo.py
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PY = sys.executable

STEPS = [
    ("字数统计", ["scripts/wc_chapter.py", str(HERE / "正文"), "--json"]),
    ("文风检查", ["scripts/check_style.py", str(HERE / "正文")]),
    ("伏笔台账", ["scripts/check_foreshadow.py", str(HERE / "台账" / "03_伏笔台账.md"), "--current", "1"]),
    ("章节审计", ["scripts/audit_50.py", "--index", str(HERE / "台账" / "05_章节索引.md"),
                  "--ledger", str(HERE / "台账" / "03_伏笔台账.md")]),
    ("章纲兑现", ["scripts/diff_outline.py", "--outline", str(HERE / "大纲" / "细纲_第001章.md"),
                  "--prose", str(HERE / "正文" / "第001章_雨夜.md")]),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(f"插件根：{ROOT}")
    print(f"示例项目：{HERE}\n")
    failed = 0
    for name, args in STEPS:
        cmd = [PY] + args
        shown = " ".join([args[0]] + [str(Path(a).relative_to(HERE)) if str(a).startswith(str(HERE)) else a for a in args[1:]])
        print("=" * 60)
        print(f"[{name}] python {shown}")
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
        out = (r.stdout or "").strip()
        if out:
            print(out)
        if r.returncode != 0:
            failed += 1
            print(f"!! 退出码 {r.returncode}")
            if r.stderr:
                print(r.stderr.strip()[:500])
    print("=" * 60)
    if failed:
        print(f"完成：{len(STEPS) - failed}/{len(STEPS)} 步成功，{failed} 步失败")
        return 1
    print(f"完成：{len(STEPS)}/{len(STEPS)} 步全部执行")
    print("注：示例章约 500 字，wc_chapter 判“偏短”是预期结果。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
