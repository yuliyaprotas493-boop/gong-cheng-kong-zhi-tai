#!/usr/bin/env python3
"""通用 ACP 客户端 + 七家真探 (2026-12-15, 用户令 ACP 铺六家; 2026-12-19 增 agy)。

协议: Agent Client Protocol = newline-delimited JSON-RPC 2.0 over stdio。
手写零依赖 (官方 SDK agent-client-protocol 为 Apache-2.0, 协议面一致, 后可换)。
借鉴/适配器许可证 (只用 Apache/MIT/BSD, AGPL 不碰):
  - Codex:  本体无 ACP 入口 (--help 无 acp), 用 @agentclientprotocol/codex-acp
            2.15.0 (Apache-2.0, npm 实查) -> 命令 codex-acp, 走 ChatGPT 登录态。
  - Claude: 本体无 ACP 入口 (--help 无 acp), 用 @agentclientprotocol/
            claude-agent-acp 0.117.1 (Apache-2.0, npm 实查) -> claude-agent-acp。
七家真实入口 (逐个 --help / 真发 initialize 实测, 不编):
  opencode   opencode acp                      (help 明示)
  gemini     gemini --acp --skip-trust -m ...  (help 明示 --acp; 模型走 API Key
             免费档 gemini-3.5-flash-lite
             (3.5-flash 当日免费额度已耗尽 429 实测), Key 从 ~/.config/gemini-api-cli/
             config.json 读入环境变量, 不打印不落盘)
  qoder-cn   qoderclicn --acp                  (help 未列, 真发 initialize 通;
             需 QODERCN_CONFIG_DIR=$QODERCN_CONFIG_DIR 才认 CN 登录态)
  mcode      mcode acp                         (help 明示, MiniMax 订阅)
  agy        agy acp                           (help 明示; 主号账号订阅,
             分身号禁用; 授权模型仅 gemini-*, effort 界 max<=high)
  codex      codex-acp                         (适配器, 见上)
  claude     claude-agent-acp                  (适配器, 见上; 本机未登录
             Anthropic, 探活如实报卡哪步, 不注入中转钥匙)
链路: initialize -> session/new (失败且有 authMethods 时 authenticate 后重试
一次; no_auto_auth 家 agy/mcode 除外——其登录态归 CLI 自管、agy 只许主号,
自动 authenticate 有触发登录流/错号风险, 直接 fail-closed 如实报错)
-> 按策略切便宜/免费模型并校验 -> session/prompt 一句话探活 ->
收 session/update 流式 (agent_message_chunk 拼文本) -> stopReason。
省钱铁律: OpenCode 切不成免费模型绝不发 prompt; 其余家只发一句
"只回复 ok", 优先选 flash/mini/lite/free 档, 不烧中转大额。
权限: session/request_permission 一律 reject_once/reject_always/cancelled,
探活不授权任何工具; 其他反向请求回 -32601 明说不支持。
用法: python3 acp_client.py [--only opencode,gemini] [--no-prompt]
      [--timeout 120] [--out acp-live.json]
退出码: 0 至少一家全通; 1 一家都没通 (细节看 JSON 每家 stage/err)。
"""
import argparse, json, os, queue, shutil, subprocess, sys, threading, time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# --- 结构化降级日志 (外审修复4, 2026-12-19): 静默吞错改计数+限流日志 ---
# 固定键 site:ExcType 防膨胀; 首次与每 100 次落一行 stderr JSON, 其余只计数;
# 日志自身失败只计数不连坐主流程。计数读取面: stderr 降级行 +
# run_all()/main() report (acp-live.json) 顶层 degradedCounts (外审修复6 状态面接线);
# 键 site:ExcType 无路径/原文/pid; 进程内计数, 重启清零不假装持久。
_DEGRADED_COUNTS = {}
def _degraded(site, exc):
    key = site + ":" + type(exc).__name__
    n = _DEGRADED_COUNTS.get(key, 0) + 1
    _DEGRADED_COUNTS[key] = n
    if n == 1 or n % 100 == 0:
        try:
            print(json.dumps({"degraded": True, "module": __name__,
                              "site": site, "error": type(exc).__name__,
                              "message": _degraded_msg(exc), "count": n,
                              "at": int(time.time())}, ensure_ascii=False),
                  file=sys.stderr, flush=True)
        except Exception:
            _DEGRADED_COUNTS[key + ":logfail"] = \
                _DEGRADED_COUNTS.get(key + ":logfail", 0) + 1

def _degraded_msg(exc):
    """落日志前脱敏 (刑部条件2): home 路径缩写 + 疑似令牌参数值打码。"""
    import re as _re
    msg = str(exc)[:400].replace(str(Path.home()), "~")
    msg = _re.sub(r"/home/[^/\s\"']+", "~", msg)
    msg = _re.sub(r"(?i)(bearer)([\"':= ]+)[^\s\"',}]+", r"\1\2***", msg)
    msg = _re.sub(r"(?i)(token|api[_-]?key|secret|password|passwd|"
                  r"authorization)([\"':= ]+)(?:bearer[\"':= ]+)?[^\s\"',}]+",
                  r"\1\2***", msg)
    return msg[:200]
def degraded_counts():
    return dict(_DEGRADED_COUNTS)


HERE = Path(__file__).resolve().parent
HOME = Path.home()
PROMPT_TEXT = "只回复 ok 两个字母, 不要调用任何工具。"
CHEAP_HINTS = ("free", "flash", "mini", "lite", "haiku", "nano", "small")
# Bound per-process buffering and per-prompt output; exceeding any limit aborts the transport.
MAX_ACP_FRAME_CHARS = 256 * 1024
MAX_ACP_QUEUED_MESSAGES = 16
MAX_ACP_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_ACP_UPDATES = 8192
MAX_ACP_STDERR_LINE_CHARS = 8192


def _which(*cands):
    for c in cands:
        p = Path(c).expanduser()
        if p.is_absolute() and p.exists():
            return str(p)
        w = shutil.which(c)
        if w:
            return w
    return None


def _gemini_env():
    env = {}
    cfg = HOME / ".config/gemini-api-cli/config.json"
    try:
        key = json.loads(cfg.read_text()).get("apiKey")
        if key:
            env["GEMINI_API_KEY"] = key  # 只进子进程环境, 永不打印/落盘
    except Exception as _degraded_exc:
        _degraded("acp_client._gemini_env:73", _degraded_exc)
    return env


@dataclass
class Provider:
    name: str
    label: str
    argv: list            # None 元素 = 二进制没找到
    env: dict = field(default_factory=dict)
    strict_free_model: str = None   # 设了则必须切到该免费模型才许 prompt
    note: str = ""
    no_auto_auth: bool = False      # True 时 session/new 失败不自动 authenticate


def providers():
    oc = _which("~/.opencode/bin/opencode", "opencode")
    gm = _which("~/.npm-global/bin/gemini", "gemini")
    qd = _which("~/.local/bin/qoderclicn", "qoderclicn")
    mc = _which("~/.npm-global/bin/mcode", "mcode")
    ag = _which("~/.local/bin/agy", "agy")
    cx = _which("codex-acp")
    cl = _which("claude-agent-acp")
    return [
        Provider("opencode", "OpenCode", [oc, "acp"],
                 strict_free_model=os.environ.get("OPENCODE_FREE_MODEL", ""),
                 note="本体 opencode acp; 强制免费模型"),
        Provider("gemini", "Gemini CLI",
                 [gm, "--acp", "--skip-trust", "-m", "gemini-3.5-flash-lite"],
                 env=_gemini_env(),
                 note="本体 gemini --acp; API Key 免费档 gemini-3.5-flash-lite"),
        Provider("qoder-cn", "Qoder CN", [qd, "--acp"],
                 env={"QODERCN_CONFIG_DIR": os.environ.get("QODERCN_CONFIG_DIR", str(HOME / ".qoder-cn"))},
                 note="本体 qoderclicn --acp (help 未列, 实测通); CN 登录态"),
        Provider("mcode", "MiniMax mcode", [mc, "acp"],
                 note="本体 mcode acp; MiniMax 订阅", no_auto_auth=True),
        Provider("agy", "Antigravity", [ag, "acp"],
                 note="本体 agy acp; 主号账号订阅(分身号禁用); "
                      "授权模型仅 gemini-*, effort 界 max<=high",
                 no_auto_auth=True),
        Provider("codex", "Codex", [cx],
                 note="本体无 ACP; @agentclientprotocol/codex-acp 2.15.0 "
                      "Apache-2.0 适配器; ChatGPT 登录态"),
        Provider("claude", "Claude Code", [cl],
                 note="本体无 ACP; @agentclientprotocol/claude-agent-acp "
                      "0.117.1 Apache-2.0 适配器; 本机未登录 Anthropic"),
    ]


def choose_model(provider, model_option):
    """从 session/new 的 model configOption 里挑便宜档; 返回要切的值或 None。

    纯函数 (离线可测)。strict_free_model 优先; 否则在可选值里按
    CHEAP_HINTS 找第一个便宜档, 当前已是便宜档就不切; 没便宜档不切
    (用默认订阅档发一句话), 绝不往贵了切。
    """
    if provider.strict_free_model:
        return provider.strict_free_model
    if not model_option:
        return None
    current = str(model_option.get("currentValue") or "")
    if any(h in current.lower() for h in CHEAP_HINTS):
        return None
    values = []
    for o in model_option.get("options") or []:
        if isinstance(o, dict):
            if o.get("value"):
                values.append(str(o["value"]))
            for sub in o.get("options") or []:  # 分组选项
                if isinstance(sub, dict) and sub.get("value"):
                    values.append(str(sub["value"]))
        elif isinstance(o, str):
            values.append(o)
    for hint in CHEAP_HINTS:
        for v in values:
            if hint in v.lower():
                return v
    return None


class AcpClient:
    """一个 ACP agent 子进程的 JSON-RPC stdio 通道。"""

    def __init__(self, argv, env=None, cwd=None):
        full_env = dict(os.environ)
        full_env["PATH"] = ":".join(
            [str(HOME / ".npm-global/bin"), str(HOME / ".opencode/bin"),
             str(HOME / ".local/bin"), full_env.get("PATH", "")])
        full_env.update(env or {})
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True,
                                  bufsize=1, env=full_env,
                                  cwd=cwd or str(HERE))
        self.q = queue.Queue(maxsize=MAX_ACP_QUEUED_MESSAGES)
        self.updates = []
        self.text_parts = []
        self.response_text_bytes = 0
        self.response_update_count = 0
        self._reader_error = None
        self._reader_done = threading.Event()
        self.permission_requests = 0
        self.config_guard = None
        self.bound_session_id = None
        self.cancel_check = None
        self.cancel_requested = False
        self.cancel_sent = False
        self.cancel_check_failed = False
        self.cancel_phase = None
        self.cancel_error = None
        self.config_violation = False
        self.stderr_tail = []
        threading.Thread(target=self._reader, daemon=True).start()
        threading.Thread(target=self._err_reader, daemon=True).start()
        self._id = 0

    def _reader(self):
        try:
            while True:
                ln = self.p.stdout.readline(MAX_ACP_FRAME_CHARS + 1)
                if not ln:
                    break
                if len(ln) > MAX_ACP_FRAME_CHARS:
                    self._reader_error = "ACP JSON-RPC frame exceeded limit"
                    break
                try:
                    self.q.put_nowait(ln)
                except queue.Full:
                    self._reader_error = "ACP response queue exceeded limit"
                    break
        except Exception:
            self._reader_error = "ACP stdout reader failed"
        finally:
            self._reader_done.set()
            try:
                self.q.put_nowait(None)  # EOF 哨兵; 不得阻塞 reader
            except queue.Full as _degraded_exc:
                _degraded("acp_client._reader:210", _degraded_exc)

    def _err_reader(self):
        try:
            while True:
                ln = self.p.stderr.readline(MAX_ACP_STDERR_LINE_CHARS + 1)
                if not ln:
                    break
                self.stderr_tail = (self.stderr_tail +
                                    [ln[:MAX_ACP_STDERR_LINE_CHARS].rstrip()])[-8:]
        except Exception as _degraded_exc:
            _degraded("acp_client._err_reader:221", _degraded_exc)

    def send(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n")
        self.p.stdin.flush()

    def _cancelled(self):
        if not callable(self.cancel_check):
            return False
        try:
            result = self.cancel_check()
        except Exception:
            self.cancel_check_failed = True
            return True
        if type(result) is not bool:
            self.cancel_check_failed = True
            return True
        return result

    def _request_session_cancel(self, session_id):
        self.cancel_requested = True
        self.cancel_phase = "in_flight"
        if not session_id or session_id != self.bound_session_id:
            self.cancel_error = "session_binding_mismatch"
            return
        try:
            self.send({"jsonrpc": "2.0", "method": "session/cancel",
                       "params": {"sessionId": session_id}})
            self.cancel_sent = True
        except Exception:
            self.cancel_error = "send_failed"

    def _stream_limit_failure(self, method, params):
        """Stop a provider that exceeded a local response bound, not a user cancel."""
        reason = self._reader_error or "ACP response exceeded limit"
        if method == "session/prompt":
            session_id = params.get("sessionId") if isinstance(params, dict) else None
            if session_id and session_id == self.bound_session_id:
                try:
                    self.send({"jsonrpc": "2.0", "method": "session/cancel",
                               "params": {"sessionId": session_id}})
                except Exception as _degraded_exc:
                    _degraded("acp_client._stream_limit_failure:263", _degraded_exc)
        try:
            if self.p.poll() is None:
                self.p.terminate()
        except Exception as _degraded_exc:
            _degraded("acp_client._stream_limit_failure:268", _degraded_exc)
        return {"error": {"code": -32002, "message": reason}}

    def call(self, method, params, timeout):
        """发请求等同 id 响应; 途中通知/反向请求就地处理。超时/EOF 返回 None。"""
        if method == "session/prompt" and self._cancelled():
            self.cancel_requested = True
            self.cancel_phase = "before_prompt"
            return {"error": {"code": -32800,
                               "message": "local task cancellation requested"}}
        if method == "session/prompt":
            self.response_text_bytes = 0
            self.response_update_count = 0
        if self._reader_error:
            return self._stream_limit_failure(method, params)
        self._id += 1
        rid = self._id
        try:
            self.send({"jsonrpc": "2.0", "id": rid, "method": method,
                       "params": params})
        except Exception:
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            if method == "session/prompt" and self._cancelled():
                self._request_session_cancel(params.get("sessionId"))
                return {"error": {"code": -32800,
                                   "message": "local task cancellation requested"}}
            if self._reader_error:
                return self._stream_limit_failure(method, params)
            try:
                ln = self.q.get(timeout=min(0.2, max(0.01, deadline - time.time())))
            except queue.Empty:
                if self._reader_error:
                    return self._stream_limit_failure(method, params)
                if self._reader_done.is_set():
                    return None
                continue
            if ln is None:  # 子进程 stdout 关闭
                if self._reader_error:
                    return self._stream_limit_failure(method, params)
                return None
            try:
                m = json.loads(ln)
            except Exception as _degraded_exc:
                _degraded("acp_client.call:313", _degraded_exc)
                continue
            if not isinstance(m, dict):
                continue
            if m.get("id") == rid and ("result" in m or "error" in m):
                if self._reader_error:
                    return self._stream_limit_failure(method, params)
                return m
            if m.get("method") == "session/update":
                update_params = m.get("params") or {}
                if not isinstance(update_params, dict):
                    continue
                if self.bound_session_id is not None and update_params.get("sessionId") != self.bound_session_id:
                    continue
                upd = update_params.get("update") or {}
                if not isinstance(upd, dict):
                    continue
                kind = upd.get("sessionUpdate")
                self.response_update_count += 1
                if self.response_update_count > MAX_ACP_UPDATES:
                    self._reader_error = "ACP session update count exceeded limit"
                    return self._stream_limit_failure(method, params)
                self.updates.append(kind)
                if kind == "config_option_update" and self.config_guard is not None:
                    try:
                        allowed = self.config_guard(upd.get("configOptions"))
                    except Exception:
                        allowed = False
                    if not allowed:
                        self.config_violation = True
                        try:
                            self.send({"jsonrpc": "2.0", "method": "session/cancel",
                                       "params": {"sessionId": self.bound_session_id}})
                        except Exception as _degraded_exc:
                            _degraded("acp_client.call:346", _degraded_exc)
                        return {"error": {"code": -32000, "message": "bound model or effort violated"}}
                if kind == "agent_message_chunk":
                    content = upd.get("content") or {}
                    chunk = content.get("text") if isinstance(content, dict) else ""
                    if not isinstance(chunk, str):
                        chunk = ""
                    chunk_bytes = len(chunk.encode("utf-8"))
                    if self.response_text_bytes + chunk_bytes > MAX_ACP_RESPONSE_BYTES:
                        self._reader_error = "ACP response text exceeded byte limit"
                        return self._stream_limit_failure(method, params)
                    self.response_text_bytes += chunk_bytes
                    self.text_parts.append(chunk)
            elif m.get("method") == "session/request_permission" and "id" in m:
                self.permission_requests += 1
                opts = (m.get("params") or {}).get("options") or []
                reject = next((o for o in opts if o.get("kind") in
                               ("reject_once", "reject_always")), None)
                outcome = ({"outcome": "selected",
                            "optionId": reject["optionId"]}
                           if reject else {"outcome": "cancelled"})
                self._reply(m["id"], result={"outcome": outcome})
            elif "method" in m and "id" in m:
                self._reply(m["id"], error={
                    "code": -32601,
                    "message": f"console acp client does not support "
                               f"{m['method']}"})
        return None

    def _reply(self, rid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": rid}
        msg["result" if error is None else "error"] = \
            result if error is None else error
        try:
            self.send(msg)
        except Exception as _degraded_exc:
            _degraded("acp_client._reply:382", _degraded_exc)

    def close(self):
        try:
            self.p.stdin.close()
        except Exception as _degraded_exc:
            _degraded("acp_client.close:388", _degraded_exc)
        try:
            self.p.wait(timeout=5)
        except Exception:
            self.p.kill()
            try:
                self.p.wait(timeout=5)
            except Exception as _degraded_exc:
                _degraded("acp_client.close:396", _degraded_exc)
        for f in (self.p.stdout, self.p.stderr):
            try:
                f.close()
            except Exception as _degraded_exc:
                _degraded("acp_client.close:401", _degraded_exc)


def _err_of(resp):
    if resp is None:
        return "timeout or process exited"
    e = resp.get("error")
    if isinstance(e, dict):
        return f"{e.get('code')}: {e.get('message')}"[:500]
    return str(e)[:500]


def probe(provider, do_prompt=True, timeout=120, cwd=None):
    t0 = time.time()
    out = {"provider": provider.name, "label": provider.label,
           "command": " ".join(str(a) for a in provider.argv),
           "note": provider.note, "ok": False, "stage": "spawn"}
    if not provider.argv or not provider.argv[0]:
        out["err"] = "binary not found"
        out["sec"] = round(time.time() - t0, 2)
        return out
    try:
        acp = AcpClient(provider.argv, provider.env, cwd)
    except Exception as e:
        out["err"] = f"spawn failed: {e}"
        out["sec"] = round(time.time() - t0, 2)
        return out
    try:
        out["stage"] = "initialize"
        r = acp.call("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False},
            "clientInfo": {"name": "console-acp-client", "version": "1.0"}},
            30)
        if not r or "error" in r:
            out["err"] = _err_of(r)
            return out
        res = r.get("result") or {}
        out["agent"] = res.get("agentInfo") or {}
        out["protocolVersion"] = res.get("protocolVersion")
        auth_methods = res.get("authMethods") or []
        out["authMethods"] = [a.get("id") for a in auth_methods
                              if isinstance(a, dict)]

        out["stage"] = "session/new"
        r = acp.call("session/new",
                     {"cwd": cwd or str(HERE), "mcpServers": []}, 60)
        if (not r or "error" in r) and auth_methods and provider.no_auto_auth:
            # agy/mcode 登录态归 CLI 自管 (agy 只许主号): 自动 authenticate
            # 可能触发登录流或错号, fail-closed 如实报错, 不试。
            out["err"] = (f"session/new failed and auto-authenticate is "
                          f"disabled for {provider.name}: {_err_of(r)}")
            return out
        if (not r or "error" in r) and auth_methods:
            # 有些家 (如 Gemini) 先 authenticate 才给建会话; 挑最像
            # 已有登录态/API Key 的方法试一次, 再重试 session/new。
            pref = next((a for a in auth_methods if isinstance(a, dict) and
                         any(k in str(a.get("id", "")).lower()
                             for k in ("api-key", "api_key", "login",
                                       "oauth", "env"))),
                        auth_methods[0])
            out["stage"] = "authenticate"
            out["authMethodTried"] = pref.get("id")
            ra = acp.call("authenticate", {"methodId": pref.get("id")}, 30)
            if ra and "error" not in ra:
                out["stage"] = "session/new"
                r = acp.call("session/new",
                             {"cwd": cwd or str(HERE), "mcpServers": []}, 60)
            else:
                out["err"] = f"authenticate: {_err_of(ra)}"
                return out
        if not r or "error" in r:
            out["err"] = _err_of(r)
            return out
        res = r.get("result") or {}
        sid = res.get("sessionId")
        if not sid:
            out["err"] = "session/new returned no sessionId"
            return out
        out["sessionId"] = sid
        opts = {o.get("id"): o for o in res.get("configOptions") or []
                if isinstance(o, dict)}
        model_opt = opts.get("model")
        out["defaultModel"] = (model_opt or {}).get("currentValue")
        out["configOptionIds"] = sorted(k for k in opts if k)

        target = choose_model(provider, model_opt)
        out["currentModel"] = out["defaultModel"]
        if target and target != out["defaultModel"]:
            out["stage"] = "session/set_config_option"
            r = acp.call("session/set_config_option",
                         {"sessionId": sid, "configId": "model",
                          "value": target}, 30)
            if not r or "error" in r:
                out["err"] = _err_of(r)
                if provider.strict_free_model:
                    return out  # 切不成免费绝不发 prompt, 防烧订阅
                out["modelSwitchErr"] = out.pop("err")
            else:
                new_opts = {o.get("id"): o for o in
                            (r.get("result") or {}).get("configOptions") or []
                            if isinstance(o, dict)}
                out["currentModel"] = (new_opts.get("model") or {}).get(
                    "currentValue", target)
                if provider.strict_free_model and \
                        out["currentModel"] != provider.strict_free_model:
                    out["err"] = (f"free model switch not confirmed: "
                                  f"{out['currentModel']}")
                    return out
        elif provider.strict_free_model and \
                out["defaultModel"] != provider.strict_free_model and \
                not model_opt:
            out["err"] = "no model configOption, cannot guarantee free model"
            return out

        if not do_prompt:
            out["stage"] = "done-no-prompt"
            out["ok"] = True
            return out

        out["stage"] = "session/prompt"
        r = acp.call("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": PROMPT_TEXT}]}, timeout)
        out["updateKinds"] = acp.updates
        out["streamedText"] = "".join(acp.text_parts)[:500]
        out["permissionRequests"] = acp.permission_requests
        if not r or "error" in r:
            out["err"] = _err_of(r)
            return out
        out["stopReason"] = (r.get("result") or {}).get("stopReason")
        out["stage"] = "done"
        out["ok"] = bool(out["streamedText"].strip())
        if not out["ok"]:
            out["err"] = "prompt returned but no streamed text"
        return out
    finally:
        out["sec"] = round(time.time() - t0, 2)
        if acp.stderr_tail and not out.get("ok"):
            out["stderrTail"] = acp.stderr_tail[-4:]
        acp.close()


def run_all(only=None, do_prompt=True, timeout=120):
    results = []
    for p in providers():
        if only and p.name not in only:
            continue
        print(f"[acp] probing {p.name} ...", file=sys.stderr, flush=True)
        r = probe(p, do_prompt=do_prompt, timeout=timeout)
        print(f"[acp] {p.name}: ok={r['ok']} stage={r['stage']} "
              f"sec={r['sec']} err={r.get('err', '')}", file=sys.stderr,
              flush=True)
        results.append(r)
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "summary": {"total": len(results),
                    "ok": sum(1 for r in results if r["ok"]),
                    "okProviders": [r["provider"] for r in results if r["ok"]],
                    "failedProviders": [r["provider"] for r in results
                                        if not r["ok"]]},
        "providers": results,
        "degradedCounts": degraded_counts(),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="",
                    help="逗号分隔 provider 名, 缺省七家全探")
    ap.add_argument("--no-prompt", action="store_true",
                    help="只探到 session/new + 切模型, 不发 prompt")
    ap.add_argument("--timeout", type=int, default=120,
                    help="单家 prompt 超时秒")
    ap.add_argument("--out", default=str(HERE / "acp-live.json"))
    a = ap.parse_args()
    only = {s.strip() for s in a.only.split(",") if s.strip()} or None
    report = run_all(only=only, do_prompt=not a.no_prompt, timeout=a.timeout)
    if only and Path(a.out).exists():
        try:
            old = {r["provider"]: r for r in
                   json.loads(Path(a.out).read_text()).get("providers", [])}
            old.update({r["provider"]: r for r in report["providers"]})
            order = [p.name for p in providers()]
            merged = [old[n] for n in order if n in old]
            report["providers"] = merged
            report["summary"] = {
                "total": len(merged),
                "ok": sum(1 for r in merged if r["ok"]),
                "okProviders": [r["provider"] for r in merged if r["ok"]],
                "failedProviders": [r["provider"] for r in merged
                                    if not r["ok"]]}
        except Exception as _degraded_exc:
            _degraded("acp_client.main:594", _degraded_exc)
    report["degradedCounts"] = degraded_counts()
    Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["summary"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
