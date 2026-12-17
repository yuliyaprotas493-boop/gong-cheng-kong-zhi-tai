#!/usr/bin/env python3
"""Agent 互发消息 MCP — 移植 jazzenchen/agent-hud-open (Apache-2.0) messaging 设计:
只传消息不交出会话; 投递落 journal, reply_to 串联, 回执可查。
stdio JSON-RPC MCP server, 工具: send_message / list_messages / reply_message。
集群聊天发送通道 = CONSOLE_MESSAGES / CONSOLE_DATA_DIR 下的 messages.jsonl，落盘不代表送达。"""
import json, sys, uuid, datetime, pathlib, os, fcntl
JOURNAL = pathlib.Path(os.environ.get("CONSOLE_MESSAGES", pathlib.Path(
    os.environ.get("CONSOLE_DATA_DIR", pathlib.Path(__file__).resolve().parent.parent / "data")) / "messages.jsonl"))
TOOLS = [
 {"name":"send_message","description":"给另一个 Agent 或集群群聊发消息,只传消息不交出会话",
  "inputSchema":{"type":"object","properties":{"to":{"type":"string"},"from":{"type":"string"},"text":{"type":"string"}},"required":["to","from","text"]}},
 {"name":"list_messages","description":"读收件箱消息(可按 to 过滤)",
  "inputSchema":{"type":"object","properties":{"to":{"type":"string"}}}},
 {"name":"reply_message","description":"回复一条消息,reply_to 串联",
  "inputSchema":{"type":"object","properties":{"reply_to":{"type":"string"},"from":{"type":"string"},"text":{"type":"string"}},"required":["reply_to","from","text"]}},
]
def load():
    if not JOURNAL.exists(): return []
    rows = []
    try:
        with JOURNAL.open(encoding="utf-8") as f:
            for line in f:
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        rows.append(value)
                except ValueError:
                    continue
    except FileNotFoundError:
        pass
    return rows
def append(m):
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    with open(str(JOURNAL) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # Cooperate with queue_bridge's atomic read/rewrite lock.
        with JOURNAL.open("a", encoding="utf-8") as f:
            f.write(json.dumps(m, ensure_ascii=False)+"\n")
            f.flush()
            os.fsync(f.fileno())
    return m
def call(name, a):
    if name == "send_message":
        return append({"id":uuid.uuid4().hex[:12],"to":a["to"],"from":a["from"],"text":a["text"],
                       "reply_to":None,"ts":datetime.datetime.now().astimezone().isoformat(),"delivered":False})
    if name == "list_messages":
        ms = load()
        return [m for m in ms if not a.get("to") or m.get("to")==a["to"]]
    if name == "reply_message":
        orig = next((m for m in load() if m.get("id")==a["reply_to"]), None)
        if not orig: return {"error":"原消息不存在"}
        return append({"id":uuid.uuid4().hex[:12],"to":orig["from"],"from":a["from"],"text":a["text"],
                       "reply_to":a["reply_to"],"ts":datetime.datetime.now().astimezone().isoformat(),"delivered":False})
    return {"error":"unknown tool"}
def main():
    for line in sys.stdin:
        if not line.strip(): continue
        req = json.loads(line); mid = req.get("id"); method = req.get("method","")
        if method == "initialize":
            res = {"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"console-messaging","version":"0.1"}}
        elif method == "tools/list": res = {"tools":TOOLS}
        elif method == "tools/call":
            p = req.get("params",{})
            res = {"content":[{"type":"text","text":json.dumps(call(p.get("name"),p.get("arguments",{})),ensure_ascii=False)}]}
        elif method.startswith("notifications/"): continue
        else: res = {}
        if mid is not None:
            print(json.dumps({"jsonrpc":"2.0","id":mid,"result":res},ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
