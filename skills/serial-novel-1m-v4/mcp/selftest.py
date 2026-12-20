#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""不依赖 MCP 客户端的最小自测：起 server，走一遍 initialize → tools/list → tools/call。

用法：
    python mcp/selftest.py
    python mcp/selftest.py --verbose
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = Path(__file__).resolve().parent / "server.py"


def main() -> int:
    verbose = "--verbose" in sys.argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    proc = subprocess.Popen(
        [sys.executable, str(SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )

    def send(payload):
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def recv():
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("server 无输出（可能已退出）")
        if verbose:
            print("<-", line.strip())
        return json.loads(line)

    failures = []

    send({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                   "clientInfo": {"name": "selftest", "version": "0.1"}},
    })
    init = recv()
    if init.get("result", {}).get("serverInfo", {}).get("name") != "serial-novel-1m":
        failures.append("initialize 返回的 serverInfo 不对")
    if "tools" not in init.get("result", {}).get("capabilities", {}):
        failures.append("initialize 未声明 tools 能力")

    send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    listing = recv()
    tools = listing.get("result", {}).get("tools", [])
    names = {t["name"] for t in tools}
    expect = {"wc_chapter", "check_style", "check_foreshadow", "new_chapter",
              "reindex", "audit_50", "diff_outline", "migrate"}
    if names != expect:
        failures.append(f"工具列表不符：缺 {expect - names}，多 {names - expect}")

    sample = ROOT / "evals" / "auto" / "prose-02-short.md"
    send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
          "params": {"name": "wc_chapter", "arguments": {"path": str(sample)}}})
    called = recv()
    text = "".join(c.get("text", "") for c in called.get("result", {}).get("content", []))
    try:
        payload = json.loads(text)
        if isinstance(payload, list):
            payload = payload[0]
        if payload.get("han") != 160:
            failures.append(f"tools/call 字数不符：{payload.get('han')}（期望 160）")
    except json.JSONDecodeError:
        failures.append(f"tools/call 返回不是 JSON：{text[:120]}")
    if called.get("result", {}).get("isError"):
        failures.append("tools/call 被标记为 isError")

    send({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
          "params": {"name": "wc_chapter", "arguments": {}}})
    bad = recv()
    if "error" not in bad:
        failures.append("缺参数时未返回 JSON-RPC error")

    send({"jsonrpc": "2.0", "id": 5, "method": "no/such"})
    unknown = recv()
    if unknown.get("error", {}).get("code") != -32601:
        failures.append("未知方法未返回 -32601")

    proc.stdin.close()
    proc.wait(timeout=10)

    if failures:
        print("自测失败：")
        for f in failures:
            print(" -", f)
        return 1
    print(f"自测通过：8 个工具；initialize / tools.list / tools.call / 缺参 / 未知方法 均正常")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
