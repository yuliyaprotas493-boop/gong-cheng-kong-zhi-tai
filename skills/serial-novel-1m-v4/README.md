# 长篇连载写作协议 · 插件包 v6.2.0

一套给 AI 用的中文网络连载写作工作流：400 万字 / 2000 章量级，15 个题材，带台账、模板和检查脚本。

不是"一键生成小说"工具。它解决的是**写得下去、接得上、查得出**；写什么、为什么写、写到哪停，仍然由作者决定。

## 目录

```
serial-novel-1m-v4/
├── SKILL.md              入口：路由 + R1–R20 + 执行卡（约 210 行，每次加载）
├── README.md             本文件：包说明、脚本命令、边界
├── INSTALL.md            安装、宿主路径、MCP 接入、排错
├── MIGRATION.md          v4 单文件项目 → v5 五目录
├── CHANGELOG.md
├── LICENSE               MIT
├── plugin.json           通用元数据（分发用）
├── references/           按需加载：26 份分册（约 46 万字节）
│   ├── 00-identity.md    身份、R1–R20
│   ├── 01-intake.md      企划案
│   ├── 02-workflow.md    门控、模板、返工
│   ├── 03-craft.md       十二条创作铁律
│   ├── 04-voice.md       节奏、人物、对话、场景、视角
│   ├── 05-syntax.md      句法、感官、去 AI 腔
│   ├── 06-platform.md    频道、平台、类型、命名
│   ├── 07-structure.md   2000 章结构、六份记忆、审计
│   ├── 08-audit.md       验收、评分、合规
│   ├── 09-engine.md      单元剧引擎（西游记）
│   ├── genres/           14 份题材分册（封神到阅微）
│   ├── 10-exec-card.md   一页执行卡
│   └── 11-benchmark.md   外部工具对标
├── templates/            7 份：六份台账 + 章纲
├── scripts/              9 个零依赖 Python 脚本（8 写作 + 1 文档自检）
├── schemas/              3 份 JSON Schema：章 / 伏笔 / 人物
├── evals/                7 个自动用例 + 6 个人工用例 + 20 条触发用例
├── examples/minimal/     最小可跑项目（1 章 433 字）+ 一键 demo
└── mcp/                  可选 MCP server（8 个工具）+ 自测
```

## 60 秒上手

```bash
# 1. 验证包完好：6 个用例 + MCP 自测 + 示例项目
python evals/run_evals.py
python mcp/selftest.py
python examples/minimal/_run_demo.py

# 2. 复制 examples/minimal 成自己的项目，改设定
# 3. 对 Agent 说：开新书，都市怪谈，2000 章
```

三步都过，说明脚本、包结构、项目结构都能用。

## 安装

**方式一：复制目录**（通用）

把整个 `serial-novel-1m-v4/` 复制到宿主的 skills 目录，例如：

- Claude Code / Codex：`~/.claude/skills/serial-novel-1m-v4/`
- 豆包 / 本地 Agent：`<workspace>/.skills/serial-novel-1m-v4/`

确保 `SKILL.md` 在目录根下。

**方式二：软链**（改一处，全局生效）

```bash
ln -s /path/to/serial-novel-1m-v4 ~/.claude/skills/serial-novel-1m-v4
```

Windows：

```powershell
New-Item -ItemType SymbolicLink -Path "$env:USERPROFILE\.claude\skills\serial-novel-1m-v4" -Target "C:\path\to\serial-novel-1m-v4"
```

**方式三：只用主文件**

时间紧、只要铁律和路由：把 `SKILL.md` 单独放进 skills 目录，references 按需手动查。

完整步骤、各宿主路径、Windows 注意、MCP 接入与故障排查见 `INSTALL.md`。从 v4 单文件迁过来的看 `MIGRATION.md`。

## 用

- **开新书**：说"帮我开一本……"，Agent 读 `00/01/07` + 对应题材，出企划案。
- **写一章**：说"写第 N 章"，Agent 读 `00/03/04/07` + 题材 + 执行卡，走五问十三查。
- **修文**：说"这章太 AI 了"，Agent 读 `05/08`，先改结构再改词。
- **查连续性**：说"帮我查伏笔"，Agent 读 `07`，用 `templates/03` 与 `scripts/check_foreshadow.py`。

## 脚本

零依赖，Python 3.9+，Windows / macOS / Linux 通用。

```bash
# 字数、段落、对话占比、句长
python scripts/wc_chapter.py 正文/第001章.md

# T1/T2/T3 + 结构热源
python scripts/check_style.py 正文/第001章.md

# 伏笔台账校验（--current 查超期）
python scripts/check_foreshadow.py 台账/03_伏笔台账.md --current 137

# 生成一章三件套：细纲 + 正文骨架 + 台账
python scripts/new_chapter.py --project . --no 137 --title 门缝

# 扫描正文，重建章节索引（保留章型/钩型/伏笔等人工字段）
python scripts/reindex.py --prose 正文 --out 台账/05_章节索引.md

# 50 章审计：章型/钩型分布、字数异常、伏笔超期
python scripts/audit_50.py --index 台账/05_章节索引.md --ledger 台账/03_伏笔台账.md --from 101 --to 150

# 正文与章纲偏差（关键词粗检，不是文学判定）
python scripts/diff_outline.py --outline 大纲/细纲_第137章.md --prose 正文/第137章_门缝.md

# v4 散落目录 → v5 五目录；先跑 --dry-run 看动作
python scripts/migrate.py --project . --dry-run
```

`wc_chapter`、`check_style`、`check_foreshadow`、`reindex`、`audit_50`、`diff_outline` 支持 `--json`，方便 Agent 解析。退出码：`check_foreshadow.py` 有 error 时返回 1，可直接接 CI；`audit_50.py` 索引不可读时返回 1。

## MCP（可选）

宿主支持 MCP 时，把脚本暴露成工具，Agent 可直接调，不必记命令：

```json
{
  "mcpServers": {
    "serial-novel": {
      "command": "python",
      "args": ["/absolute/path/to/serial-novel-1m-v4/mcp/server.py"]
    }
  }
}
```

8 个工具：`wc_chapter`、`check_style`、`check_foreshadow`、`new_chapter`、`reindex`、`audit_50`、`diff_outline`、`migrate`。零依赖，JSON-RPC over stdio；只实现 `initialize` / `tools/list` / `tools/call` / `ping`。细节见 `mcp/README.md`。

## 自测

```bash
python evals/run_evals.py           # 6 个自动用例
python mcp/selftest.py              # MCP 协议与 8 个工具
python examples/minimal/_run_demo.py  # 5 个脚本在示例项目上跑通
python scripts/check_docs.py        # 版本/清单/工具名/数量一致性
```

`run_evals.py` 期望 6/6：两个负例被抓住、一个合格样本达标（1800–2400 字 / 分 ≥70 / 结构 0）、一个过短被判偏短、一个平句被判 T3、三份 schema 结构自检通过。`selftest.py` 期望 8 个工具齐全、`initialize` / `tools/list` / `tools/call` / 缺参 / 未知方法都正常。`_run_demo.py` 期望 5/5 步执行，示例章 433 字被判偏短（预期）。达不到说明包或检测器退化了。

`evals/trigger.md` 是 20 条触发/不触发用例，人工对照，装机后复测宿主是否按 description 正确路由。

## 完整度清单

| 项 | 状态 | 位置 |
|---|---|---|
| 入口与路由 | 有 | `SKILL.md`（213 行，每次加载） |
| 分册知识 | 26 份 | `references/`（12 章 + 14 题材） |
| 模板 | 7 份 | `templates/` |
| 脚本 | 9 个，零依赖（8 写作 + 1 自检） | `scripts/` |
| 数据契约 | 3 份 JSON Schema | `schemas/` |
| 自动测试 | 6/6 | `evals/run_evals.py` |
| 触发测试 | 20 条人工用例 | `evals/trigger.md` |
| 可运行示例 | 5/5 步 | `examples/minimal/` |
| MCP | 8 工具，自测通过 | `mcp/` |
| 安装 / 迁移 / 升级 / 卸载 | 有 | `INSTALL.md`、`MIGRATION.md` |
| 元数据与许可 | `plugin.json` + MIT | 根目录 |
| 版本与变更 | 6.0.0 | `CHANGELOG.md` |
| CI | 3.9 / 3.12 双版本 | `.github/workflows/ci.yml`（不随包分发） |
| 真实跑测 | 10 章 1.8 万字，10/10 满分 | 外部项目，报告见 `CHANGELOG.md` 6.0.0 节 |

## 边界

- 不生成"一键全篇"，不承诺"日更万字"。
- 不把 AI 检测分数当文学标准；脚本只做诊断，不做终审。
- 不替作者定结局、价值观、人物底线。
- 引用公版书与外部工具只做方法转述，不复制原文；版权归原作者。
- 所有数量阈值都是默认值，按题材、文风、平台校准；与作者设定冲突时作者优先。

## 版本

v6.0.0（2026-12-03）：发行版。补 `LICENSE`（MIT）、`plugin.json` 的 triggers / permissions / compatibility / keywords、`examples/minimal` 最小可跑项目（1 章 + 一键 demo）、`evals/trigger.md` 20 条触发用例、README 60 秒上手与完整度清单。另修 `check_foreshadow` / `audit_50` 见“示例”就跳过真实条目的误杀（改为只跳模板示例行）。

v5.2.1（2026-12-03）：真实跑测校准。10 章 1.8 万字样本实跑，修 `check_style` 三处误报、`audit_50` 钩型计数、`diff_outline` 三处解析缺陷；复测 10/10 章满分。变更见 `CHANGELOG.md`。

v5.2.0（2026-12-03）：发布层。新增 `INSTALL.md`、`MIGRATION.md`、`plugin.json`、零依赖 MCP server（8 个工具）与协议自测、GitHub Actions CI。变更见 `CHANGELOG.md`。

v5.1.0（2026-12-03）：补齐契约与工具。新增 3 份 schema、5 个脚本、eval 运行器与 11 个新用例。

v5.0.0（2026-12-03）：插件化拆分。原文完整存档在项目根目录 `SKILL.full-v4.18.md`（不随包分发）。
