#!/usr/bin/env python3
"""ACP 控制台客户端 (试点: OpenCode, 免费模型).
真协议: initialize -> session/new -> set_config_option(免费模型校验) -> session/prompt.
权限: session/request_permission 不自动批 —— 落 hook-inbox pending 卡 (与审批hook同一收件箱),
等控制台写 decisions/<id>.json; 决策 approver 必须在授权名单 (用户/小总/chief/频道负责人)
内才生效, 名单外/超时一律 reject_once (不授权). 归档 done/ 留证据.
判定单源 Rust（加速Rust29，工部施工待刑部独立审）：
_permission_selection 权限选择安全闸判定唯一来源
console-core permission-selection-check --stdin kind
permission（backend/core-rust/src/permission_selection.rs）。
本模块只提取布尔事实并保 oracle 访问/短路顺序（decision
非 dict 作 None、approver 默认 ""、storage_ready 真值求值
在 approver 名单检查之前、kind 提取在 authorized 之后、
opts 过滤逐字保留、approver/kind 原样返回、option 为原
dict 对象）：approver 原文、optionId、路径、密钥不入
stdin，env 仅 PATH；decision/opts 过滤、approver/kind
提取、按 selectedKind 取首个匹配 opt、outcome 组装与
hook-inbox IO 留 Python 明标未迁。原判定留
_permission_selection_python 作 oracle/回滚
（ACP_PERMISSION_RUST_CHECK=0 纯 Python 降级非等价明
标，只许限时应急）；二进制缺失/超时/畸形/假 verdict
全事实 expected 严格比对拒绝时 fail-closed：
authorized=False，只选 reject_once（有则选）否则
cancelled，绝不 allow，记 LAST_PERMISSION_RUST_ERROR，
不造绿。
用法: acp_console_client.py "<prompt>" [--cwd DIR] [--hold 120]
输出 JSON: ok/stage/sessionId/streamedText/permissionCards/stopReason."""
import argparse, hashlib, json, os, queue, secrets, stat, subprocess, sys, threading, time
from contextlib import contextmanager
from pathlib import Path

HOME = Path.home()
INBOX = Path(os.environ.get("CONSOLE_HOOK_INBOX", Path(os.environ.get("CONSOLE_DATA_DIR", Path(__file__).resolve().parent.parent / "data")) / "hook-inbox"))
AUTHORIZED = {"用户", "小总", "chief", "频道负责人"}
FREE_MODEL = os.environ.get("OPENCODE_FREE_MODEL", "opencode/example-free-model")
MAX_INBOX_RECORD_BYTES = 64 * 1024

def _open_dir_flags():
    if not getattr(os, "O_DIRECTORY", 0) or not getattr(os, "O_NOFOLLOW", 0):
        raise OSError("safe hook-inbox access requires O_DIRECTORY and O_NOFOLLOW")
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

def _open_private_path(path):
    """Open a directory path component-by-component without following symlinks."""
    path = Path(os.path.abspath(os.fspath(path)))
    parts = path.parts
    if not path.is_absolute() or len(parts) < 2:
        raise ValueError("hook-inbox must be a non-root directory")
    flags = _open_dir_flags()
    fd = os.open(os.sep, flags)
    try:
        for index, part in enumerate(parts[1:]):
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                os.mkdir(part, 0o700, dir_fd=fd)
                child = os.open(part, flags, dir_fd=fd)
            try:
                info = os.fstat(child)
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError("hook-inbox path component is not a directory")
                if index == len(parts[1:]) - 1:
                    if info.st_uid != os.geteuid():
                        raise ValueError("hook-inbox must be owned by the current user")
                    os.fchmod(child, 0o700)
            except Exception:
                os.close(child)
                raise
            os.close(fd)
            fd = child
        return fd
    except Exception:
        os.close(fd)
        raise

def _open_private_child(parent_fd, name):
    try:
        os.mkdir(name, 0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    fd = os.open(name, _open_dir_flags(), dir_fd=parent_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise ValueError("hook-inbox state directory must be owned by the current user")
        os.fchmod(fd, 0o700)
        return fd
    except Exception:
        os.close(fd)
        raise

@contextmanager
def _private_inbox_dirs():
    """Keep shared hook records private; this is local file safety, not identity auth."""
    root_fd = _open_private_path(INBOX)
    dirs = {}
    try:
        for name in ("pending", "decisions", "done"):
            dirs[name] = _open_private_child(root_fd, name)
        yield dirs
    finally:
        for fd in dirs.values():
            os.close(fd)
        os.close(root_fd)

def _atomic_json_at(dir_fd, name, value):
    if not name or "/" in name or name in (".", ".."):
        raise ValueError("invalid hook-inbox record name")
    raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_INBOX_RECORD_BYTES:
        raise ValueError("hook-inbox record exceeds size limit")
    temp = f".{name}.{secrets.token_hex(12)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp, flags, 0o600, dir_fd=dir_fd)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(raw)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write to hook-inbox record")
            view = view[written:]
        os.fsync(fd)
    except Exception:
        os.close(fd)
        os.unlink(temp, dir_fd=dir_fd)
        raise
    os.close(fd)
    try:
        os.replace(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        os.fsync(dir_fd)
    except Exception:
        try:
            os.unlink(temp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        raise

def _read_json_at(dir_fd, name):
    if not name or "/" in name or name in (".", ".."):
        raise ValueError("invalid hook-inbox record name")
    nonblock = getattr(os, "O_NONBLOCK", 0)
    if not nonblock:
        raise OSError("safe hook-inbox reads require O_NONBLOCK")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | nonblock, dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_size > MAX_INBOX_RECORD_BYTES):
            raise ValueError("unsafe hook-inbox decision record")
        os.fchmod(fd, 0o600)
        chunks, size = [], 0
        while True:
            chunk = os.read(fd, min(8192, MAX_INBOX_RECORD_BYTES + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_INBOX_RECORD_BYTES:
                raise ValueError("hook-inbox decision exceeds size limit")
        value = json.loads(b"".join(chunks).decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("hook-inbox decision must be a JSON object")
        return value
    finally:
        os.close(fd)

def _unlink_at(dir_fd, name):
    try:
        os.unlink(name, dir_fd=dir_fd)
        os.fsync(dir_fd)
    except FileNotFoundError:
        pass

def _permission_selection_python(decision, opts, storage_ready):
    decision = decision if isinstance(decision, dict) else None
    approver = (decision or {}).get("approver", "")
    authorized = bool(storage_ready and isinstance(approver, str)
                       and approver in AUTHORIZED)
    kind = (decision or {}).get("kind")
    if not isinstance(opts, list) or len(opts) > 128:
        opts = []
    opts = [option for option in opts
            if isinstance(option, dict) and isinstance(option.get("kind"), str)
            and isinstance(option.get("optionId"), str)
            and 0 < len(option["optionId"]) <= 1024]
    want = "allow_once" if (authorized and kind == "allow") else \
           "allow_always" if (authorized and kind == "always") else "reject_once"
    opt = next((o for o in opts if o.get("kind") == want), None) or \
          next((o for o in opts if o.get("kind") == "reject_once"), None)
    outcome = {"outcome": "selected", "optionId": opt["optionId"]} if opt \
        else {"outcome": "cancelled"}
    return {"approver": approver, "authorized": authorized, "kind": kind,
            "option": opt, "outcome": outcome}

# ---- Rust 单判定薄壳（_permission_selection）----
LAST_PERMISSION_RUST_ERROR = None
_PERMISSION_RUST_TIMEOUT_SEC = 5


class _PermissionRustUnavailable(Exception):
    pass


def _permission_rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("ACP_PERMISSION_RUST_CHECK", "").strip() == "0"


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (Path(__file__).resolve().parent.parent / "core-rust"
            / "target" / "release" / "console-core")


def _permission_canon(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _permission_expected_for(case):
    """全事实 expected（护栏只拒不放行）；与 Rust 同语义复算。"""
    authorized = bool(case["storageReady"]
                      and case["approverAuthorized"] is True)
    want = "allow_once" if (authorized
                            and case["kindAllow"] is True) else \
           "allow_always" if (authorized
                              and case["kindAlways"] is True) else \
           "reject_once"
    has = {"allow_once": case["hasAllowOnce"],
           "allow_always": case["hasAllowAlways"],
           "reject_once": case["hasRejectOnce"]}
    selected = want if has[want] else \
        "reject_once" if case["hasRejectOnce"] else "cancelled"
    return _permission_canon({"authorized": authorized, "want": want,
                              "selectedKind": selected})


def _permission_judge(case):
    """spawn Rust 判定一例；故障/假 verdict 抛不可用异常。"""
    global LAST_PERMISSION_RUST_ERROR
    try:
        expected = _permission_expected_for(case)
    except Exception:  # noqa: BLE001 - expected 算不出恒拒收敛 fail-closed
        expected = None
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _PermissionRustUnavailable(
            "binary_missing_or_not_executable")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _PermissionRustUnavailable(
            f"encode_error: {type(exc).__name__}")
    try:
        proc = subprocess.run(
            [str(binp), "permission-selection-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_PERMISSION_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _PermissionRustUnavailable(
            f"timeout_{_PERMISSION_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _PermissionRustUnavailable(
            f"spawn_error: {type(exc).__name__}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _PermissionRustUnavailable(
            "malformed_output: stdout 不是 JSON")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)
            or doc["results"][0].get("status") != "ok"
            or not isinstance(doc["results"][0].get("value"), str)):
        raise _PermissionRustUnavailable(
            f"malformed_result: rc={proc.returncode}")
    verdict = doc["results"][0]["value"]
    if expected is None or verdict != expected:
        raise _PermissionRustUnavailable(
            "malformed_result: verdict contradicts facts")
    LAST_PERMISSION_RUST_ERROR = None
    return json.loads(verdict)


def _permission_selection(decision, opts, storage_ready):
    """权限选择判定唯一来源 Rust permission-selection-check
    kind permission；Rust 不可用 fail-closed：authorized
    =False，只选 reject_once（有则选）否则 cancelled，绝
    不 allow，记 LAST_PERMISSION_RUST_ERROR。事实提取保
    oracle 访问/短路顺序，异常原样抛出；approver 原文/
    optionId 不入 stdin。"""
    if _permission_rust_disabled():
        return _permission_selection_python(decision, opts, storage_ready)
    global LAST_PERMISSION_RUST_ERROR
    decision = decision if isinstance(decision, dict) else None
    approver = (decision or {}).get("approver", "")
    storage_ready_fact = bool(storage_ready)
    approver_authorized_fact = None if not storage_ready_fact else \
        bool(isinstance(approver, str) and approver in AUTHORIZED)
    authorized_fact = bool(storage_ready_fact
                           and approver_authorized_fact)
    kind = (decision or {}).get("kind")
    if not isinstance(opts, list) or len(opts) > 128:
        opts = []
    opts = [option for option in opts
            if isinstance(option, dict) and isinstance(option.get("kind"), str)
            and isinstance(option.get("optionId"), str)
            and 0 < len(option["optionId"]) <= 1024]
    # kind 比较在 opts 过滤之后（oracle want 求值点），保异常顺序。
    kind_allow_fact = None if not authorized_fact else \
        bool(kind == "allow")
    kind_always_fact = None if (not authorized_fact
                                or kind_allow_fact) else \
        bool(kind == "always")
    case = {"kind": "permission",
            "storageReady": storage_ready_fact,
            "approverAuthorized": approver_authorized_fact,
            "kindAllow": kind_allow_fact,
            "kindAlways": kind_always_fact,
            "hasAllowOnce": any(o.get("kind") == "allow_once"
                                for o in opts),
            "hasAllowAlways": any(o.get("kind") == "allow_always"
                                  for o in opts),
            "hasRejectOnce": any(o.get("kind") == "reject_once"
                                 for o in opts)}
    try:
        verdict = _permission_judge(case)
    except _PermissionRustUnavailable as exc:
        LAST_PERMISSION_RUST_ERROR = str(exc)
        authorized = False
        selected_kind = "reject_once" if case["hasRejectOnce"] \
            else "cancelled"
    else:
        authorized = verdict["authorized"]
        selected_kind = verdict["selectedKind"]
    opt = next((o for o in opts if o.get("kind") == selected_kind),
               None) if selected_kind != "cancelled" else None
    outcome = {"outcome": "selected", "optionId": opt["optionId"]} if opt \
        else {"outcome": "cancelled"}
    return {"approver": approver, "authorized": authorized, "kind": kind,
            "option": opt, "outcome": outcome}

def find_opencode():
    cand = HOME / ".opencode/bin/opencode"
    return str(cand) if cand.exists() else "opencode"

class AcpConsole:
    def __init__(self, cwd, hold):
        env = dict(os.environ)
        env["PATH"] = str(HOME / ".opencode/bin") + ":" + env.get("PATH", "")
        self.p = subprocess.Popen([find_opencode(), "acp"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, bufsize=1, env=env, cwd=cwd)
        self.q = queue.Queue(); self.updates = []; self.text = []
        self.cards = []; self.hold = hold; self._id = 0
        threading.Thread(target=lambda: [self.q.put(ln) for ln in self.p.stdout],
                         daemon=True).start()

    def send(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n"); self.p.stdin.flush()

    def on_permission(self, m):
        params = m.get("params") or {}
        opts = params.get("options") or []
        tool = (params.get("toolCall") or {}).get("title") or "tool"
        now = int(time.time() * 1000)
        rid = hashlib.sha256(f"acp\0{params.get('sessionId')}\0{now}\0{tool}".encode()).hexdigest()[:16]
        card = {"id": rid, "kind": "permission", "agent": "opencode-acp",
                "sessionId": params.get("sessionId"), "toolName": tool,
                "summary": tool, "detail": json.dumps(params, ensure_ascii=False)[:4000],
                "questions": None, "plan": None, "cwd": None, "createdAtMs": now,
                "expiresAtMs": now + self.hold * 1000, "answerable": True,
                "answerHow": f"写 decisions/{rid}.json 即回写 (approver 须在授权名单)",
                "evidence": "live ACP session/request_permission"}
        decision, storage_ready = None, False
        try:
            with _private_inbox_dirs() as dirs:
                filename = f"{rid}.json"
                _atomic_json_at(dirs["pending"], filename, card)
                deadline = time.time() + self.hold
                while time.time() < deadline:
                    try:
                        decision = _read_json_at(dirs["decisions"], filename)
                    except FileNotFoundError:
                        time.sleep(0.25)
                        continue
                    except (OSError, ValueError, UnicodeError):
                        decision = None
                    break
                choice = _permission_selection(decision, opts, True)
                try:
                    _unlink_at(dirs["pending"], filename)
                except OSError:
                    rejected = _permission_selection(None, opts, False)
                    _atomic_json_at(dirs["done"], filename, {
                        **card, "decision": None, "authorized": False,
                        "appliedOptionKind": (rejected["option"].get("kind")
                                              if rejected["option"] else None),
                        "settledAtMs": int(time.time() * 1000),
                        "storageError": "pending_cleanup_failed"})
                    raise
                _atomic_json_at(dirs["done"], filename, {
                    **card, "decision": decision,
                    "authorized": choice["authorized"],
                    "appliedOptionKind": (choice["option"].get("kind")
                                          if choice["option"] else None),
                    "settledAtMs": int(time.time() * 1000)})
                storage_ready = True
        except (OSError, ValueError, TypeError):
            # Unsafe or unavailable local storage must never become an approval.
            decision, storage_ready = None, False
        choice = _permission_selection(decision, opts, storage_ready)
        self.cards.append({"id": rid, "tool": tool, "decision": choice["kind"],
                           "approver": choice["approver"],
                           "authorized": choice["authorized"],
                           "applied": choice["option"].get("kind")
                           if choice["option"] else None,
                           "storageReady": storage_ready})
        self.send({"jsonrpc": "2.0", "id": m["id"],
                   "result": {"outcome": choice["outcome"]}})

    def call(self, method, params, timeout):
        self._id += 1; rid = self._id
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.time() + timeout
        while time.time() < deadline:
            try: ln = self.q.get(timeout=max(0.1, deadline - time.time()))
            except queue.Empty: break
            try: m = json.loads(ln)
            except Exception: continue
            if m.get("id") == rid and ("result" in m or "error" in m):
                return m
            if m.get("method") == "session/update":
                upd = (m.get("params") or {}).get("update") or {}
                self.updates.append(upd.get("sessionUpdate"))
                if upd.get("sessionUpdate") == "agent_message_chunk":
                    self.text.append(((upd.get("content") or {}).get("text")) or "")
            elif m.get("method") == "session/request_permission" and "id" in m:
                self.on_permission(m)
            elif "method" in m and "id" in m:
                self.send({"jsonrpc": "2.0", "id": m["id"], "error": {
                    "code": -32601, "message": f"console client does not support {m['method']}"}})
        return None

    def close(self):
        try: self.p.stdin.close()
        except Exception: pass
        try: self.p.wait(timeout=5)
        except Exception: self.p.kill()

def run(prompt, cwd, hold=120, timeout=180):
    t0 = time.time(); out = {"ok": False, "stage": "spawn", "model": FREE_MODEL}
    acp = AcpConsole(cwd, hold)
    try:
        out["stage"] = "initialize"
        r = acp.call("initialize", {"protocolVersion": 1,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False},
            "clientInfo": {"name": "console-acp", "version": "0.1"}}, 30)
        if not r or "error" in r:
            out["err"] = (r or {}).get("error") or "timeout"; return out
        out["agent"] = r["result"].get("agentInfo") or {}
        out["stage"] = "session/new"
        r = acp.call("session/new", {"cwd": cwd, "mcpServers": []}, 60)
        if not r or "error" in r:
            out["err"] = (r or {}).get("error") or "timeout"; return out
        sid = r["result"]["sessionId"]; out["sessionId"] = sid
        out["stage"] = "session/set_config_option"
        r = acp.call("session/set_config_option",
                     {"sessionId": sid, "configId": "model", "value": FREE_MODEL}, 30)
        opts = {o.get("id"): o for o in ((r or {}).get("result") or {}).get("configOptions") or []}
        out["currentModel"] = (opts.get("model") or {}).get("currentValue")
        if out["currentModel"] != FREE_MODEL:
            out["err"] = f"model switch not confirmed: {out['currentModel']}"; return out
        out["stage"] = "session/prompt"
        r = acp.call("session/prompt", {"sessionId": sid,
                     "prompt": [{"type": "text", "text": prompt}]}, timeout)
        if not r or "error" in r:
            out["err"] = (r or {}).get("error") or "timeout"; return out
        out["stopReason"] = r["result"].get("stopReason")
        out["updateKinds"] = acp.updates
        out["streamedText"] = "".join(acp.text)
        out["permissionCards"] = acp.cards
        out["stage"] = "done"; out["ok"] = bool(out["streamedText"].strip())
        return out
    finally:
        out["sec"] = round(time.time() - t0, 2); acp.close()

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("prompt")
    ap.add_argument("--cwd", default="/tmp"); ap.add_argument("--hold", type=int, default=120)
    a = ap.parse_args()
    r = run(a.prompt, a.cwd, a.hold)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    sys.exit(0 if r["ok"] else 1)
