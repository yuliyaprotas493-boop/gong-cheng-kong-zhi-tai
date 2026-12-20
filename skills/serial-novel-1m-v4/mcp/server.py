#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖 MCP stdio server：把写作脚本暴露成 MCP 工具。

启动（宿主配置里）：
    command: python
    args: ["<插件目录>/mcp/server.py"]

协议：JSON-RPC 2.0，每行一条消息（MCP stdio 传输）。
只实现 initialize / tools/list / tools/call / ping；不实现资源、提示词、采样。
stdout 只写协议消息，日志一律走 stderr。
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
PROTOCOL = "2024-11-05"
SERVER_NAME = "serial-novel-1m"
SERVER_VERSION = "6.2.0"

TOOLS = [
    {
        "name": "wc_chapter",
        "description": "统计一章的字数、段落、对话占比、句长、“的”密度。返回 JSON。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "正文 .md/.txt 路径"}},
            "required": ["path"],
        },
    },
    {
        "name": "check_style",
        "description": "检查 T1/T2/T3 与结构热源（章首起手、章尾套话、问答链），返回逐条命中与自检分。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "正文文件或目录"}},
            "required": ["path"],
        },
    },
    {
        "name": "check_foreshadow",
        "description": "校验伏笔台账八列；给 current 时检查超期未收。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "03_伏笔台账.md 路径"},
                "current": {"type": "integer", "description": "当前章号，用于查超期"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "new_chapter",
        "description": "生成一章三件套：细纲、正文骨架、台账。同章已有正文时不会重复生成。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "项目根目录"},
                "no": {"type": "integer", "description": "章号，≥1"},
                "title": {"type": "string", "description": "章名"},
                "force": {"type": "boolean", "description": "覆盖已存在文件，默认 false"},
            },
            "required": ["project", "no", "title"],
        },
    },
    {
        "name": "reindex",
        "description": "扫描正文目录重建章节索引；只更新标题与字数，章型/钩型/伏笔等人填字段保留。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prose": {"type": "string", "description": "正文目录"},
                "out": {"type": "string", "description": "输出索引路径"},
            },
            "required": ["prose", "out"],
        },
    },
    {
        "name": "audit_50",
        "description": "50 章审计：章型/钩型分布、最长同型连续、偏短偏长空章、伏笔超期，给建议不改文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "index": {"type": "string", "description": "05_章节索引.md 路径"},
                "ledger": {"type": "string", "description": "03_伏笔台账.md 路径，可选"},
                "from": {"type": "integer", "description": "起始章，可选"},
                "to": {"type": "integer", "description": "结束章，可选"},
            },
            "required": ["index"],
        },
    },
    {
        "name": "diff_outline",
        "description": "粗检正文对章纲的兑现率：地点/在场人/本章要办的事/章首/章尾/场景决定的关键词命中。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "outline": {"type": "string", "description": "细纲_第X章.md 路径"},
                "prose": {"type": "string", "description": "正文路径"},
            },
            "required": ["outline", "prose"],
        },
    },
    {
        "name": "migrate",
        "description": "把 v4 散落项目迁到 v5 五目录：建目录、归位文件、补缺失模板。建议先 dry_run。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "项目根目录"},
                "dry_run": {"type": "boolean", "description": "只打印动作，不落盘"},
            },
            "required": ["project"],
        },
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def run_script(script: str, args):
    path = SCRIPTS / script
    if not path.exists():
        return f"脚本不存在：{path}", True
    cmd = [sys.executable, str(path)] + args
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        return f"调用失败：{exc}", True
    text = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if not text:
        text = err or "（无输出）"
    return text, proc.returncode != 0


def call_tool(name: str, args: dict):
    if name == "wc_chapter":
        return run_script("wc_chapter.py", [args["path"], "--json"])
    if name == "check_style":
        return run_script("check_style.py", [args["path"], "--json"])
    if name == "check_foreshadow":
        cmd = [args["path"], "--json"]
        if args.get("current") is not None:
            cmd += ["--current", str(args["current"])]
        return run_script("check_foreshadow.py", cmd)
    if name == "new_chapter":
        cmd = ["--project", args["project"], "--no", str(args["no"]), "--title", args["title"]]
        if args.get("force"):
            cmd.append("--force")
        return run_script("new_chapter.py", cmd)
    if name == "reindex":
        return run_script("reindex.py", ["--prose", args["prose"], "--out", args["out"], "--json"])
    if name == "audit_50":
        cmd = ["--index", args["index"], "--json"]
        if args.get("ledger"):
            cmd += ["--ledger", args["ledger"]]
        if args.get("from") is not None:
            cmd += ["--from", str(args["from"])]
        if args.get("to") is not None:
            cmd += ["--to", str(args["to"])]
        return run_script("audit_50.py", cmd)
    if name == "diff_outline":
        return run_script("diff_outline.py", ["--outline", args["outline"], "--prose", args["prose"], "--json"])
    if name == "migrate":
        cmd = ["--project", args["project"]]
        if args.get("dry_run"):
            cmd.append("--dry-run")
        return run_script("migrate.py", cmd)
    return f"未知工具：{name}", True


def send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def ok(msg_id, result):
    send({"jsonrpc": "2.0", "id": msg_id, "result": result})


def fail(msg_id, code, message):
    send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def handle(msg: dict) -> None:
    method = msg.get("method")
    msg_id = msg.get("id")
    is_notification = "id" not in msg

    if method == "initialize":
        ok(msg_id, {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
        return

    if method == "notifications/initialized":
        return

    if method == "ping":
        ok(msg_id, {})
        return

    if method == "tools/list":
        ok(msg_id, {"tools": TOOLS})
        return

    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in TOOL_NAMES:
            fail(msg_id, -32602, f"未知工具：{name}")
            return
        missing = [k for k in next(t for t in TOOLS if t["name"] == name)["inputSchema"].get("required", []) if k not in args]
        if missing:
            fail(msg_id, -32602, f"缺少参数：{', '.join(missing)}")
            return
        text, is_error = call_tool(name, args)
        ok(msg_id, {"content": [{"type": "text", "text": text}], "isError": is_error})
        return

    if is_notification:
        # 未知通知按协议忽略
        return

    fail(msg_id, -32601, f"不支持的方法：{method}")


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    log(f"{SERVER_NAME} {SERVER_VERSION} 已启动（stdio）")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON 解析失败"}})
            continue
        if not isinstance(msg, dict):
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "请求必须是对象"}})
            continue
        try:
            handle(msg)
        except Exception as exc:  # noqa: BLE001
            log(f"处理异常：{exc}")
            if "id" in msg:
                fail(msg.get("id"), -32603, f"内部错误：{exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
