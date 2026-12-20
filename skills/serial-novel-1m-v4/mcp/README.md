# MCP server

零依赖，JSON-RPC 2.0 over stdio。把 8 个写作脚本暴露成 MCP 工具，Agent 不用记命令行。

## 启动

```bash
python mcp/server.py
```

正常启动后 stderr 打印 `serial-novel-1m 6.2.0 已启动（stdio）`；stdout 只走协议消息。

客户端配置：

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

## 工具

| 工具 | 参数 | 对应脚本 |
|---|---|---|
| `wc_chapter` | `path` | `scripts/wc_chapter.py` |
| `check_style` | `path` | `scripts/check_style.py` |
| `check_foreshadow` | `path`、`current`? | `scripts/check_foreshadow.py` |
| `new_chapter` | `project`、`no`、`title`、`force`? | `scripts/new_chapter.py` |
| `reindex` | `prose`、`out` | `scripts/reindex.py` |
| `audit_50` | `index`、`ledger`?、`from`?、`to`? | `scripts/audit_50.py` |
| `diff_outline` | `outline`、`prose` | `scripts/diff_outline.py` |
| `migrate` | `project`、`dry_run`? | `scripts/migrate.py` |

所有工具返回 `content: [{type: "text", text: "<脚本原始输出>"}]`。脚本返回非零退出码时 `isError: true`，文本仍会带回，方便 Agent 读错误。

## 自测

```bash
python mcp/selftest.py
python mcp/selftest.py --verbose   # 打印每条请求/响应
```

自测覆盖：`initialize`、`notifications/initialized`、`tools/list`（8 个工具齐全）、`tools/call`（字数结果正确）、缺参返回 `-32602`、未知方法返回 `-32601`。

## 实现边界

- 只实现 `initialize`、`tools/list`、`tools/call`、`ping`；不实现 resources、prompts、sampling、roots。
- 同步处理，一次一条消息；脚本跑多久就等多久（`audit_50` 在几千章时可能几秒）。
- 不做沙箱：路径参数直接交给脚本，调用方自己保证路径可信。
- 不写日志到 stdout，避免污染协议；调试看 stderr。
