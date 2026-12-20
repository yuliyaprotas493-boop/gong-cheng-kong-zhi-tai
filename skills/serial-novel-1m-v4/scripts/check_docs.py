#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档与元数据一致性检查。

    python scripts/check_docs.py

查 6 类漂移：版本号、files 清单、MCP 工具名、文档里的脚本引用、分册数量、许可文件。
只读，不改文件；发现不一致返回 1。
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="ignore")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    results = []

    def add(name, ok, detail=""):
        results.append((name, ok, detail))

    # 1. 版本号
    skill = read(ROOT / "SKILL.md")
    m = re.search(r"^version:\s*([\w.\-]+)", skill, re.M)
    v_skill = m.group(1) if m else "?"
    plugin = json.loads(read(ROOT / "plugin.json"))
    v_plugin = plugin.get("version", "?")
    v_mcp = "?"
    sm = re.search(r'SERVER_VERSION\s*=\s*"([\w.\-]+)"', read(ROOT / "mcp" / "server.py"))
    if sm:
        v_mcp = sm.group(1)
    v_readme = "?"
    rm = re.search(r"插件包 v([\w.\-]+)", read(ROOT / "README.md"))
    if rm:
        v_readme = rm.group(1)
    v_changelog = "?"
    cm = re.search(r"^## v([\w.\-]+)", read(ROOT / "CHANGELOG.md"), re.M)
    if cm:
        v_changelog = cm.group(1)
    vs = {v_skill, v_plugin, v_mcp, v_readme, v_changelog}
    add("版本号一致", len(vs) == 1, f"SKILL={v_skill} plugin={v_plugin} mcp={v_mcp} README={v_readme} CHANGELOG={v_changelog}")

    # 2. files 清单
    missing = [f for f in plugin.get("files", []) if not (ROOT / f).exists()]
    add("plugin.json files 均存在", not missing, "缺：" + ", ".join(missing) if missing else f"{len(plugin.get('files', []))} 项")

    # 3. MCP 工具名
    server = read(ROOT / "mcp" / "server.py")
    block = server.split("TOOLS = [", 1)[1].split("\n]", 1)[0] if "TOOLS = [" in server else ""
    tools_code = set(re.findall(r'"name":\s*"([a-z_0-9]+)"', block))
    tools_meta = set(plugin.get("mcp", {}).get("tools", []))
    add("MCP 工具名一致", tools_code == tools_meta,
        f"代码 {len(tools_code)} / 元数据 {len(tools_meta)}" + (f"，差：{sorted(tools_code ^ tools_meta)}" if tools_code != tools_meta else ""))

    # 4. 文档引用的脚本存在
    docs = "".join(read(ROOT / n) for n in ("README.md", "INSTALL.md") if (ROOT / n).exists())
    refs = set(re.findall(r"scripts/([a-z_0-9]+\.py)", docs))
    miss_scripts = [r for r in refs if not (ROOT / "scripts" / r).exists()]
    add("文档引用的脚本存在", not miss_scripts, "缺：" + ", ".join(sorted(miss_scripts)) if miss_scripts else f"{len(refs)} 个")

    # 5. 分册数量
    ref_files = [p for p in (ROOT / "references").rglob("*.md") if p.name != "README.md"]
    tpl_files = list((ROOT / "templates").glob("*.md"))
    schema_files = [p for p in (ROOT / "schemas").glob("*.json")]
    script_files = [p for p in (ROOT / "scripts").glob("*.py")]
    counts = (len(ref_files), len(tpl_files), len(script_files), len(schema_files))
    expect = (26, 7, 9, 3)
    add("分册数量符合声明", counts == expect, f"references={counts[0]}/26 templates={counts[1]}/7 scripts={counts[2]}/9（8 写作 + 1 自检） schemas={counts[3]}/3")

    # 6. 许可与示例
    add("LICENSE 存在", (ROOT / "LICENSE").exists())
    add("示例项目可跑", (ROOT / "examples" / "minimal" / "_run_demo.py").exists())

    print(f"检查目录：{ROOT}\n")
    fail = 0
    for name, ok, detail in results:
        flag = "PASS" if ok else "FAIL"
        if not ok:
            fail += 1
        print(f"[{flag}] {name}" + (f"｜{detail}" if detail else ""))
    print("")
    if fail:
        print(f"{fail} 项不一致，先修再发版。")
        return 1
    print(f"{len(results)} 项全部一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
