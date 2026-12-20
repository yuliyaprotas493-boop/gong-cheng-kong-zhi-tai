# 安装

> 目标：把 `serial-novel-1m-v4/` 放进宿主能读到的 skills 目录，让 Agent 在“写小说 / 续写 / 修文 / 查连续性”时自动路由进来。

## 依赖

- Python 3.9+（脚本零第三方依赖）
- 不需要 Node、不需要数据库、不需要联网

## 方式一：复制目录（推荐）

把整个目录复制到宿主的 skills 根目录，确保 `SKILL.md` 在目录根下：

```
<skills-root>/serial-novel-1m-v4/
├── SKILL.md
├── references/
├── templates/
├── scripts/
├── schemas/
├── evals/
└── mcp/
```

常见宿主的 skills 根：

| 宿主 | 路径 |
|---|---|
| Claude Code | `~/.claude/skills/` |
| Codex CLI | `~/.codex/skills/` |
| Cursor | `~/.cursor/skills/`（或项目内 `.cursor/skills/`） |
| 豆包 / 本地 Agent | `<workspace>/.skills/` |
| 自建 Agent | 你的 skill loader 扫描的目录 |

## 方式二：软链（改一处，全局生效）

macOS / Linux：

```bash
ln -s /path/to/serial-novel-1m-v4 ~/.claude/skills/serial-novel-1m-v4
```

Windows（PowerShell，管理员或开发者模式）：

```powershell
New-Item -ItemType SymbolicLink `
  -Path "$env:USERPROFILE\.claude\skills\serial-novel-1m-v4" `
  -Target "C:\path\to\serial-novel-1m-v4"
```

## 方式三：只用主文件

时间紧、只要路由和铁律：把 `SKILL.md` 单独放进 skills 目录。`references/` 留在手边，需要时按路由表查。此时脚本、模板、schema 都不可用。

## 验证

```bash
cd <插件目录>
python evals/run_evals.py
```

期望 `自动用例：6/6 通过`。再跑：

```bash
python mcp/selftest.py
```

期望 `自测通过：8 个工具`。再跑：

```bash
python scripts/check_docs.py
```

期望 `7 项全部一致`。三步都过，说明脚本、包结构、文档版本都对得上。

## 接入 MCP（可选）

宿主支持 MCP 时，把脚本暴露成工具，Agent 可以直接调 `wc_chapter`、`check_style` 等，不必手敲命令。

Claude Desktop / Cursor 一类客户端的配置：

```json
{
  "mcpServers": {
    "serial-novel": {
      "command": "python",
      "args": ["C:/path/to/serial-novel-1m-v4/mcp/server.py"]
    }
  }
}
```

macOS / Linux 把 `python` 换成 `python3`，路径用绝对路径。配置后重启客户端，工具列表里应出现 8 个工具（`wc_chapter`、`check_style`、`check_foreshadow`、`new_chapter`、`reindex`、`audit_50`、`diff_outline`、`migrate`）。

## Windows 注意

- 脚本按 UTF-8 读写；用 PowerShell 7 或 Python 3.9+，不要用系统自带 PowerShell 5.1 跑含中文的管道。
- 路径含空格时，MCP 配置里的 `args` 用正斜杠或双反斜杠。
- 若 `python` 指向 Microsoft Store 的占位程序，改用 `py -3` 或完整解释器路径。

## 升级

1. 备份旧目录（或 `git tag`）。
2. 覆盖新版本，保留你的项目目录（正文/台账不在插件目录里）。
3. 重跑 `python evals/run_evals.py`。
4. 看 `CHANGELOG.md` 的“破坏性变更”一节；没有就可直接用。

## 卸载

删除 skills 目录下的 `serial-novel-1m-v4/` 即可。项目目录里的正文、台账、细纲不受影响。

## 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| Agent 不路由进来 | `SKILL.md` 不在目录根，或 description 被截断 | 确认根下有 `SKILL.md`，前 3 行 frontmatter 完整 |
| `python: command not found` | 未装 Python 或不在 PATH | 装 3.9+，或用 `py -3` |
| 脚本输出乱码 | 终端不是 UTF-8 | `chcp 65001`（Windows）或设 `PYTHONIOENCODING=utf-8` |
| MCP 工具列表为空 | 客户端没重启 / 路径错 | 看客户端日志；先手动跑 `python mcp/selftest.py` |
| `run_evals.py` 有 FAIL | 样本或检测器退化 | 先看 FAIL 详情，再决定改样本还是改阈值 |
