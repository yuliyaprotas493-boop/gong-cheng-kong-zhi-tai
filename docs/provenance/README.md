# 如何复核这些材料

先读[产品决策](../../开源溯源与产品决策.md)。这里是 2026-12-23 的取证快照。基线 `853619cea01b9c2e5e07206b9db9e0408d1aa496`，数据表均为 UTF-8 CSV，行号从 1 开始，摘要按原始字节计算。后续改动不应覆写当时的出处。

| 问题 | 查哪张表 | 解释 |
| --- | --- | --- |
| 某个产品与本仓是什么关系 | [上游许可与关系](upstream-licenses.csv) | 按仓名和提交查。每行只证明该文本或元数据，双许可会有多行。目录内的例外、数据和商标须单独看专题 |
| 这个判断是从哪段源码提炼的 | [固定源码与文档](sources.csv) · [组织机制定位](organization.csv) | 前一表覆盖 271 个文件位置和 4 个目录位置。目录不填文件哈希。后一表是组织笔记的快捷索引，两表重叠 |
| 是否拿过具体文件 | [前端](web.csv) · [技能正文](skills.csv) · [四个上游的文件比对](skill-copies.csv) | 看清比较范围。去头部或仅比路径数据与整文件一致要分开。技能清单和四仓逐件比对有交集 |
| 哪些包会随网页发出 | [构建产物](bundles.csv) · [依赖版本](npm-bun.csv) · [归档内声明](package-notices.csv) · [归档外补证](npm-upstream-licenses.csv) | 构建表只记录本轮非映射产物。映射中没出现的 CSS、图标和构建辅助代码参见[依赖报告](../../依赖许可与发布证据.md) |
| 已找到哪些许可原文 | [网页库](browser-licenses.txt) · [图形](graphics-licenses.txt) · [Emil](emil-MIT.txt) · [find-skills](find-skills-MIT.txt) | 仅作核对材料。原仓另有 [DS Bot 许可](../../src/dsbot/LICENSE) 和 [NOTICE](../../src/dsbot/NOTICE)、[dsh-context](../../src/dsh/LICENSE)、[仓颉](../../skills/cangjie-skill/LICENSE)、[连载插件](../../skills/serial-novel-1m-v4/LICENSE) |

本次从固定提交的原始文件地址再取一遍 `sources.csv`、`upstream-licenses.csv` 和 `npm-upstream-licenses.csv` 中有摘要的记录。相同文件 URL 去掉行号重复后共 337 个，逐份 SHA-256 均匹配。不能据此推定版本就是最初导入版本，亦不能推定技能、账号、模型或数据已获得分发授权。

## 复查本地证据

在仓库根目录运行。`git show` 从基线读取，不修改工作树。此段只校验本地文件证据。

~~~bash
python3 - <<'PY'
from pathlib import Path
import csv, hashlib, subprocess

data = Path("docs/provenance")
seen = {}
for name, path, sha in [
    ("web.csv", "本地文件", "本地整文件SHA256"),
    ("skills.csv", "路径", "SHA256"),
    ("skill-copies.csv", "path", "local_sha256"),
]:
    with (data / name).open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    for row in rows:
        key = row[path]
        if key not in seen:
            raw = subprocess.check_output(["git", "show", "853619c:" + key])
            seen[key] = hashlib.sha256(raw).hexdigest()
        if row[sha] != seen[key]:
            raise SystemExit(f"摘要不符 {key}")
    print(name, len(rows))
PY
~~~

复查上游时用固定提交和表内路径读取原始文件，避免用网页 HTML 或默认分支比较。npm 归档需先按 `archive_integrity` 校验完整性，再读取指定成员。内嵌项先校验父归档。清单变动、重新打包或更换模型时应按实际交付范围复核。
