#!/usr/bin/env python3
"""ACP 真打通探针 (2026-12-15 低风险借鉴项1): opencode acp 手写 JSON-RPC stdio。

链路: initialize -> session/new -> session/set_config_option(切免费模型并校验
currentValue, 切不成绝不发 prompt, 不烧订阅) -> session/prompt("只回 ok")
-> 收 session/update 流式通知 (agent_message_chunk 拼文本) -> stopReason。
不装 SDK: ACP 是 newline-delimited JSON-RPC 2.0, 手写足够且零依赖
(官方 SDK agent-client-protocol Apache-2.0 可后换, 协议面一致)。
权限请求 session/request_permission: 一律选 reject_once / cancelled, 探针不授权任何工具。
用法: python3 acp_probe.py [--model 你的免费模型别名，或设 OPENCODE_FREE_MODEL] [--timeout 120]
退出码: 0 全通且收到流式文本; 1 卡在某步 (JSON 里 stage 说明卡哪步)。
"""
import argparse, json, os, queue, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FREE_DEFAULT = os.environ.get("OPENCODE_FREE_MODEL", "opencode/example-free-model")


def find_opencode():
    for cand in (Path.home() / ".opencode/bin/opencode",):
        if cand.exists():
            return str(cand)
    from shutil import which
    return which("opencode")


class Acp:
    def __init__(self, cwd):
        env = dict(os.environ)
        env["PATH"] = str(Path.home() / ".opencode/bin") + ":" + env.get("PATH", "")
        self.p = subprocess.Popen([find_opencode(), "acp"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, bufsize=1, env=env, cwd=cwd)
        self.q = queue.Queue()
        self.updates = []          # session/update 通知原文摘要
        self.text_parts = []       # agent_message_chunk 拼文本
        self.permission_requests = 0
        threading.Thread(target=self._reader, daemon=True).start()
        self._id = 0

    def _reader(self):
        for ln in self.p.stdout:
            self.q.put(ln)

    def send(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n")
        self.p.stdin.flush()

    def call(self, method, params, timeout):
        """发请求并等同 id 响应; 途中通知/反向请求就地处理。"""
        self._id += 1
        rid = self._id
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                ln = self.q.get(timeout=max(0.1, deadline - time.time()))
            except queue.Empty:
                break
            try:
                m = json.loads(ln)
            except Exception:
                continue
            if m.get("id") == rid and ("result" in m or "error" in m):
                return m
            if m.get("method") == "session/update":
                upd = (m.get("params") or {}).get("update") or {}
                kind = upd.get("sessionUpdate")
                self.updates.append(kind)
                if kind == "agent_message_chunk":
                    self.text_parts.append(((upd.get("content") or {}).get("text")) or "")
            elif m.get("method") == "session/request_permission" and "id" in m:
                self.permission_requests += 1
                opts = (m.get("params") or {}).get("options") or []
                reject = next((o for o in opts if o.get("kind") in
                               ("reject_once", "reject_always")), None)
                outcome = ({"outcome": "selected", "optionId": reject["optionId"]}
                           if reject else {"outcome": "cancelled"})
                self.send({"jsonrpc": "2.0", "id": m["id"],
                           "result": {"outcome": outcome}})
            elif "method" in m and "id" in m:  # 其他反向请求: 不支持就明说
                self.send({"jsonrpc": "2.0", "id": m["id"], "error": {
                    "code": -32601, "message": f"probe does not support {m['method']}"}})
        return None

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()


def probe(model=FREE_DEFAULT, timeout=120, cwd=None):
    t0 = time.time()
    out = {"ok": False, "stage": "spawn", "model": model}
    if not find_opencode():
        out["err"] = "opencode binary not found (~/.opencode/bin/opencode / PATH)"
        return out
    acp = Acp(cwd or str(HERE))
    try:
        out["stage"] = "initialize"
        r = acp.call("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "console-acp-probe", "version": "0.1"}}, 30)
        if not r or "error" in r:
            out["err"] = (r or {}).get("error") or "timeout"
            return out
        out["agent"] = (r["result"].get("agentInfo") or {})
        out["protocolVersion"] = r["result"].get("protocolVersion")

        out["stage"] = "session/new"
        r = acp.call("session/new", {"cwd": cwd or str(HERE), "mcpServers": []}, 60)
        if not r or "error" in r:
            out["err"] = (r or {}).get("error") or "timeout"
            return out
        sid = r["result"]["sessionId"]
        out["sessionId"] = sid
        opts = {o.get("id"): o for o in r["result"].get("configOptions") or []}
        out["defaultModel"] = (opts.get("model") or {}).get("currentValue")

        out["stage"] = "session/set_config_option"
        if "free" not in model:  # 探针只许免费模型, 防误烧
            out["err"] = f"refuse non-free model {model}"
            return out
        r = acp.call("session/set_config_option",
                     {"sessionId": sid, "configId": "model", "value": model}, 30)
        if not r or "error" in r:
            out["err"] = (r or {}).get("error") or "timeout"
            return out
        new_opts = {o.get("id"): o for o in (r["result"].get("configOptions") or [])}
        out["currentModel"] = (new_opts.get("model") or {}).get("currentValue")
        if out["currentModel"] != model:
            out["err"] = f"model switch not confirmed: {out['currentModel']}"
            return out

        out["stage"] = "session/prompt"
        r = acp.call("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": "只回复 ok 两个字母, 不要调用任何工具。"}]}, timeout)
        if not r or "error" in r:
            out["err"] = (r or {}).get("error") or "timeout"
            return out
        out["stopReason"] = r["result"].get("stopReason")
        out["updateKinds"] = acp.updates
        out["streamedText"] = "".join(acp.text_parts)
        out["permissionRequests"] = acp.permission_requests
        out["stage"] = "done"
        out["ok"] = bool(out["streamedText"].strip()) and \
            "agent_message_chunk" in acp.updates
        if not out["ok"]:
            out["err"] = "prompt returned but no agent_message_chunk streamed"
        return out
    finally:
        out["sec"] = round(time.time() - t0, 2)
        acp.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=FREE_DEFAULT)
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args()
    r = probe(a.model, a.timeout)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
