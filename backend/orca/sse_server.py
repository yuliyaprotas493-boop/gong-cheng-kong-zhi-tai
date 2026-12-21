#!/usr/bin/env python3
"""sse_server.py — AG-UI 词表 SSE 推送，替掉前端 20 秒轮询（纯标准库）。

借鉴：AG-UI 协议 (MIT) 事件词表——STATE_SNAPSHOT / STATE_DELTA /
CUSTOM / RUN_ERROR 等命名与语义；不引其 SDK。传输是标准 SSE
(text/event-stream)，浏览器 EventSource 原生支持自动重连 +
Last-Event-ID 续传，零前端依赖。

机制：
  - 每事件带单调递增 seq，SSE `id:` 行即 seq。环形缓冲保留最近 N 条。
  - 断线重连带 Last-Event-ID：只补发 seq > 该值的事件，不重不漏。
  - 若 Last-Event-ID 已被环形缓冲淘汰（gap）：先发 CUSTOM
    {name:"resync_required"}，再逐通道发 STATE_SNAPSHOT 全量，
    客户端以快照为准——不假装续上了。
  - 无 Last-Event-ID 的新连接：逐通道 STATE_SNAPSHOT，再实时增量。
  - 通道变化发 STATE_DELTA，delta 是 JSON Patch (RFC 6902 子集
    add/remove/replace)；patch 过大（>200 ops）自动降级全量快照，
    避免增量比全量还大。客户端不会 patch 也能用：每条 DELTA 同时
    带 changedKeys，收到就去拉 /snapshot?channel= 亦可（但那又变轮询，
    推荐直接 apply patch，十几行）。
  - heartbeat：SSE 注释行 `: heartbeat`，EventSource 忽略，
    但能让代理/手机网络不掐空闲连接，也方便真测探活。
  - 服务端内部以 poll_interval（默认 0.5s）stat+hash 盯 live JSON 文件；
    这是本机文件系统检查，不是网络轮询，前端零轮询、变化即达。

直拉只读接口（2026-12-19，空间服务端回环直拉，数据不出机器）：
  GET /meta            {seq,hash,fast/slow 各字段 generatedAt/bytes/hash} ≤2KB
  GET /fast?since=<seq> 快车道 11 字段原文；已最新回 {unchanged:true}
  GET /slow            慢字段 7 个原文（空间存量 >10 分钟才拉）
  字段白名单写死、无路径参数；seq/hash 由快车道 11 字段真文件派生。
安全处置（刑部审 E2 条件 2）：普通 action 能摸回环后源 IP 校验失效——
  POST /publish 无真实调用方，已删除；/snapshot 无生产调用方，已删除；
  /sse 别名已删除；/events、/meta、/fast、/slow 一律加宿主私有令牌头
  X-Console-Token（令牌只存宿主私有文件 0600）+ Host 白名单校验
  （只认 127.0.0.1/localhost，带端口须等于本服务端口，防 DNS rebinding；
  外审修复2，2026-12-19）。直拉调用方（空间 action/doctor）须读令牌文件
  带头，未带头回 403、页面降级存量明标，不留无令牌临时通道；
  /healthz 只回状态无数据，保留给 watchdog/doctor，仍校验 Host。只绑 127.0.0.1，
  --host 传 ::1/localhost/0.0.0.0 一律拒绝（刑部条件 6 收紧）。
  载荷上限 stat 预检：/fast、/slow 先按文件大小合计判超限 413，
  /meta 单字段超限不读内容、明标 torn+oversize，不全读后才判。
  拉取者前提：供给与空间同机回环可达；查不到
  接口时 doctor 明标未接通、页面降级存量，不假装直拉。

通道默认对应控制台四个 live 文件：
  sessions=sessions-live.json quota=quota-live.json
  health=health-live.json    context=context-live.json

用法：
  python3 sse_server.py [--host 127.0.0.1] [--port 8765]
                        [--heartbeat 15] [--poll-interval 0.5]
                        [--watch channel=path ...]
前端：
  const es = new EventSource('/events');           // 或 ?channels=sessions,quota
  es.addEventListener('STATE_SNAPSHOT', e => applySnapshot(JSON.parse(e.data)));
  es.addEventListener('STATE_DELTA',    e => applyPatch(JSON.parse(e.data)));
  // 断线重连浏览器自动带 Last-Event-ID，无需手写。
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import secrets
import stat, sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

# AG-UI 事件词表（用到的子集，命名照搬其语义）
EV_SNAPSHOT = "STATE_SNAPSHOT"   # 通道全量状态
EV_DELTA = "STATE_DELTA"         # 通道增量，delta=JSON Patch ops
EV_CUSTOM = "CUSTOM"             # {name, value}，如 resync_required
EV_ERROR = "RUN_ERROR"           # 通道源文件解析失败等
# 直拉字段白名单（与空间 refreshFromWorkspace 快/慢车道同一口径）。
# 候选路径按序取第一个存在的真文件：本机生产布局（goals work +
# backend/data）与拉取者布局（backend/data）都认；env 可覆盖整表
# CONSOLE_HOST_FILES_JSON={"feed":"/abs/path",...}。
FAST_FIELDS = ("feed", "sessions", "context", "orcaLive", "quota", "cost",
               "infra", "watchdog", "queue", "realtime", "sansheng")
SLOW_FIELDS = ("taskpool", "consoleMd", "comms", "routes", "channel",
               "institution", "dashboard")
_FIELD_FILES = {
    "feed": ("u05-space-feed.json",),
    "sessions": ("sessions-live.json",),
    "context": ("context-live.json",),
    "orcaLive": ("orca-live.json",),
    "quota": ("quota-live.json",),
    "cost": ("cost-live.json",),
    "infra": ("console-infra.json",),
    "watchdog": ("watchdog-status.json",),
    "queue": ("messages.jsonl",),
    "realtime": ("realtime-search-live.json",),
    "sansheng": ("sansheng-live.json",),
    "taskpool": ("u05-fast-taskpool.json",),
    "consoleMd": ("u05-fast-console.md",),
    "comms": ("u05-comms.jsonl",),
    "routes": ("u05-agent-routes.json",),
    "channel": ("console-attention.json",),
    "institution": ("工程制度.md",),
    "dashboard": ("dashboard-live.json",),
}
FAST_MAX_BYTES = 2 * 1024 * 1024
SLOW_MAX_BYTES = 4 * 1024 * 1024

def _host_search_dirs(base: str) -> list[str]:
    dirs = []
    work = os.environ.get("CONSOLE_WORK_DIR") or os.path.expanduser(
        "~/workspace/goals/second-chance/work")
    data = os.environ.get("CONSOLE_DATA_DIR")
    repo_data = os.path.normpath(os.path.join(base, "..", "data"))
    console_data = os.path.expanduser(
        "~/workspace/console-cloud-latest/backend/data")
    for d in (data, work, os.path.join(work, "orca-trial"), repo_data,
              console_data, base):
        if d and d not in dirs:
            dirs.append(d)
    return dirs

def resolve_host_files(base: str) -> dict[str, Optional[str]]:
    override = {}
    raw = os.environ.get("CONSOLE_HOST_FILES_JSON")
    if raw:
        try:
            override = json.loads(raw)
        except ValueError:
            override = {}
    dirs = _host_search_dirs(base)
    out: dict[str, Optional[str]] = {}
    for field in FAST_FIELDS + SLOW_FIELDS:
        if isinstance(override.get(field), str):
            out[field] = override[field]
            continue
        found = None
        for d in dirs:
            for name in _FIELD_FILES[field]:
                cand = os.path.join(d, name)
                if os.path.isfile(cand):
                    found = cand
                    break
            if found:
                break
        out[field] = found
    return out


def default_token_file(base: str) -> str:
    env = os.environ.get("CONSOLE_HOST_TOKEN_FILE")
    if env:
        return env
    repo_data = os.path.normpath(os.path.join(base, "..", "data"))
    if os.path.basename(base) == "orca" and os.path.isdir(repo_data):
        return os.path.join(repo_data, ".sse-host-token")
    return os.path.join(base, ".sse-host-token")


def _open_token_parent_dir(dir_part: str) -> int:
    """逐级 dir_fd 打开 token 父目录，返回钉住的目录 fd。

    取舍（Gemini 止血采纳续）：父目录本身是 symlink 一律拒绝；祖先
    组件是 symlink 默认拒绝，只放行系统级链接——链接与所在目录均
    root 所有、所在目录 group/other 不可写，且非 root 进程时才以
    属主为据（root 进程下任何人造的链接都属 root，属主证明不了
    来源，只放行根目录下的系统链接如 macOS /tmp、/var）。放行时
    先 realpath 解析该前缀再从根逐级 O_NOFOLLOW 重走，解析后被
    换成链接会在重走时被拒。合法部署若把 workspace/data 做成
    用户 symlink，须改指真实路径（CONSOLE_HOST_TOKEN_FILE 指真实
    目录下的文件），否则 fail-closed 拒绝启动，不跟随到目录外写。
    ".." 不做词法消除，靠 dir_fd 相对打开由内核从钉住的目录上行，
    链接组件在到达 ".." 前已被逐级校验。
    """
    if not os.path.isabs(dir_part):
        dir_part = os.path.join(os.getcwd(), dir_part)
    components = [c for c in dir_part.split(os.sep) if c not in ("", ".")]
    flags = (os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
             | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    root_st = os.stat(os.sep)
    restarts = 0
    while True:
        fd = os.open(os.sep, flags)
        restart = False
        try:
            for i, comp in enumerate(components):
                st = os.stat(comp, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    if i == len(components) - 1:
                        raise OSError(
                            errno.ELOOP,
                            f"refusing symlink token parent directory: "
                            f"{dir_part}")
                    parent_st = os.fstat(fd)
                    at_root = (parent_st.st_dev, parent_st.st_ino) == (
                        root_st.st_dev, root_st.st_ino)
                    system_link = (
                        st.st_uid == 0 and parent_st.st_uid == 0
                        and not parent_st.st_mode & 0o022
                        and (os.geteuid() != 0 or at_root))
                    if not system_link or restarts >= 8:
                        raise OSError(
                            errno.ELOOP,
                            f"refusing symlink in token parent path: "
                            f"{comp} in {dir_part}")
                    restarts += 1
                    prefix = os.sep + os.sep.join(components[:i + 1])
                    resolved = os.path.realpath(prefix)
                    components = (
                        [c for c in resolved.split(os.sep)
                         if c not in ("", ".")]
                        + components[i + 1:])
                    restart = True
                    break
                next_fd = os.open(comp, flags, dir_fd=fd)
                os.close(fd)
                fd = next_fd
        except BaseException:
            os.close(fd)
            raise
        if not restart:
            return fd
        os.close(fd)


def load_or_create_token(path: str) -> str:
    # token 路径是符号链接一律拒读拒写（短/悬空/有效 token 链接都拒，
    # 不跟随读植入值、不截断链接目标）；父目录逐级 dir_fd 校验见
    # _open_token_parent_dir。读侧 O_PATH/O_NONBLOCK+fstat 拒 FIFO 等
    # 非普通文件与硬链接（不阻塞、不跟随）；写侧同目录临时文件
    # O_EXCL+O_NOFOLLOW 写后 os.replace 原子替换，永不截断既有
    # inode，硬链接另一名字不受影响。Gemini 止血 hunk1+刑部必改+续。
    if os.path.islink(path):
        raise OSError(f"refusing symlink token path: {path}")
    dir_part, base = os.path.split(path)
    if base in ("", ".", ".."):
        raise OSError(f"refusing invalid token path: {path}")
    dir_fd = _open_token_parent_dir(dir_part or ".")
    try:
        try:
            # O_PATH 先探类型不触发 FIFO/设备打开副作用；无 O_PATH
            # 平台退化为 O_NONBLOCK 打开后 fstat，FIFO 亦不阻塞。
            probe_st = None
            o_path = getattr(os, "O_PATH", 0)
            if o_path:
                pfd = os.open(
                    base,
                    o_path | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    dir_fd=dir_fd)
                try:
                    probe_st = os.fstat(pfd)
                finally:
                    os.close(pfd)
                if (not stat.S_ISREG(probe_st.st_mode)
                        or probe_st.st_nlink != 1):
                    raise OSError(
                        f"refusing non-regular or hardlinked token "
                        f"path: {path}")
            fd = os.open(
                base,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0)
                | getattr(os, "O_CLOEXEC", 0),
                dir_fd=dir_fd)
            try:
                st = os.fstat(fd)
                if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
                        or (probe_st is not None
                            and (st.st_dev, st.st_ino)
                            != (probe_st.st_dev, probe_st.st_ino))):
                    raise OSError(
                        f"refusing non-regular or hardlinked token "
                        f"path: {path}")
                with os.fdopen(fd, encoding="utf-8") as f:
                    fd = None
                    tok = f.read().strip()
            finally:
                if fd is not None:
                    os.close(fd)
        except FileNotFoundError:
            tok = ""
        except OSError as exc:
            if exc.errno == errno.ELOOP or os.path.islink(path):
                raise OSError(
                    f"refusing symlink token path: {path}") from None
            raise
        if len(tok) >= 32:
            return tok
        if os.path.islink(path):
            raise OSError(f"refusing symlink token path: {path}")
        tok = secrets.token_hex(32)
        tmp = None
        fd = None
        try:
            for _ in range(16):
                tmp = f".{base}.tmp-{secrets.token_hex(8)}"
                try:
                    fd = os.open(
                        tmp,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL
                        | getattr(os, "O_NOFOLLOW", 0)
                        | getattr(os, "O_CLOEXEC", 0),
                        0o600, dir_fd=dir_fd)
                    break
                except FileExistsError:
                    tmp = None
            if fd is None:
                raise OSError(f"cannot create token temp file in: {path}")
            # fchmod 绑已打开的 fd，防 chmod(path) 时路径已被换掉的 TOCTOU。
            os.fchmod(fd, 0o600)
            data = (tok + "\n").encode()
            while data:
                data = data[os.write(fd, data):]
            os.fsync(fd)
            os.close(fd)
            fd = None
            # 替换前复查目标：竞态中被换成链接/FIFO/硬链接则拒绝；
            # 复查与 replace 之间再被换，replace 也只换目录项本身，
            # 不跟随链接、不截断共享 inode。
            try:
                st = os.stat(base, dir_fd=dir_fd, follow_symlinks=False)
            except FileNotFoundError:
                st = None
            if st is not None and (not stat.S_ISREG(st.st_mode)
                                   or st.st_nlink != 1):
                raise OSError(
                    f"refusing non-regular or hardlinked token "
                    f"path: {path}")
            os.replace(tmp, base, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            tmp = None
            try:
                os.fsync(dir_fd)
            except OSError:
                pass  # 目录 fsync 只为耐久性，失败不否定已落盘 token
        finally:
            if fd is not None:
                os.close(fd)
            if tmp is not None:
                try:
                    os.unlink(tmp, dir_fd=dir_fd)
                except OSError:
                    pass
        return tok
    finally:
        os.close(dir_fd)


class HostFiles:
    """快/慢车道真文件只读供给。每次请求现读现算（回环、毫秒级），
    不缓存内容；seq=快字段最大 mtime 毫秒，hash=逐字段内容 hash 合成，
    非旧 4 频道字段变化同样触发。撕裂 JSON 的字段本轮省略并明标。"""

    def __init__(self, paths: dict[str, Optional[str]]):
        self.paths = dict(paths)
        self.hits = {"meta": 0, "fast": 0, "slow": 0}
        self._cache: dict[str, tuple] = {}  # path -> (fingerprint, result)

    def _stat_sizes(self, fields) -> tuple[dict, list]:
        """只 stat 不读内容：{field: size} + 缺失字段。载荷上限预检用，
        超限文件不全量读入内存才判 413（刑部条件 6）。"""
        sizes, missing = {}, []
        for f in fields:
            path = self.paths.get(f)
            try:
                sizes[f] = os.stat(path).st_size if path else None
            except OSError:
                sizes[f] = None
            if sizes[f] is None:
                missing.append(f)
        return sizes, missing

    def _read_field(self, field: str, cap: int):
        path = self.paths.get(field)
        if not path:
            return None
        for attempt in range(2):
            try:
                st = os.stat(path)
                if st.st_size > cap:
                    # 单字段超上限：stat 预检即判，不读内容；明标
                    # torn+oversize，本轮省略该字段（不缓存此态，
                    # 文件缩回上限内下轮自动恢复）。
                    return {"torn": True, "oversize": True,
                            "bytes": st.st_size}
                fp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
                hit = self._cache.get(path)
                if hit and hit[0] == fp:
                    return hit[1]
                with open(path, "rb") as f:
                    # 有界读：超 cap 即明标。
                    raw = f.read(cap + 1)
                if len(raw) > cap:
                    return {"torn": True, "oversize": True,
                            "bytes": len(raw)}
                st2 = os.stat(path)
            except OSError:
                return None
            if (st.st_size, st.st_mtime_ns) != (st2.st_size, st2.st_mtime_ns):
                continue  # 写一半：重试一次
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"torn": True, "bytes": len(raw)}  # 不缓存撕裂态
            gen = None
            if path.endswith(".json"):
                try:
                    doc = json.loads(text)
                except ValueError:
                    return {"torn": True, "bytes": len(raw)}
                if isinstance(doc, dict):
                    for k in ("generatedAt", "updated", "checkedAt", "heartbeat"):
                        if isinstance(doc.get(k), str) and doc[k]:
                            gen = doc[k]
                            break
            mtime_ms = st.st_mtime_ns // 1_000_000
            if gen is None:
                gen = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime))
            result = {"text": text, "bytes": len(raw), "mtimeMs": mtime_ms,
                      "generatedAt": gen,
                      "hash": hashlib.sha256(raw).hexdigest()[:12]}
            self._cache[path] = (fp, result)
            return result
        return {"torn": True, "bytes": 0}

    def _bundle(self, fields, cap: int) -> dict:
        got, missing, torn, oversize = {}, [], [], []
        for f in fields:
            r = self._read_field(f, cap)
            if r is None:
                missing.append(f)
            elif r.get("torn"):
                torn.append(f)
                if r.get("oversize"):
                    oversize.append(f)
            else:
                got[f] = r
        return {"got": got, "missing": missing, "torn": torn,
                "oversize": oversize}

    @staticmethod
    def _seq_hash(got: dict) -> tuple[int, str]:
        seq = max((r["mtimeMs"] for r in got.values()), default=0)
        h = hashlib.sha256()
        for f in sorted(got):
            h.update(f"{f}:{got[f]['bytes']}:{got[f]['hash']};".encode())
        return seq, h.hexdigest()[:16]

    def meta(self) -> dict:
        self.hits["meta"] += 1
        # 单字段 stat 预检，超限省略该字段，meta 保持 ≤2KB。
        fast = self._bundle(FAST_FIELDS, FAST_MAX_BYTES)
        slow = self._bundle(SLOW_FIELDS, SLOW_MAX_BYTES)
        seq, digest = self._seq_hash(fast["got"])
        compact = lambda b: {f: [r["generatedAt"], r["bytes"], r["hash"]]
                             for f, r in b["got"].items()}
        return {"seq": seq, "hash": digest,
                "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "fast": compact(fast), "slow": compact(slow),
                "missing": fast["missing"] + slow["missing"],
                "torn": fast["torn"] + slow["torn"],
                "oversize": fast["oversize"] + slow["oversize"]}

    def payload(self, kind: str) -> tuple[int, dict]:
        self.hits[kind] += 1
        fields = FAST_FIELDS if kind == "fast" else SLOW_FIELDS
        cap = FAST_MAX_BYTES if kind == "fast" else SLOW_MAX_BYTES
        # stat 预检：文件大小合计超限直接 413，一字节内容都不读
        # （刑部条件 6；旧版全读后才判）。oversize 列单字段超限者。
        sizes, missing = self._stat_sizes(fields)
        stat_total = sum(s for s in sizes.values() if s is not None)
        if stat_total > cap:
            return 413, {"error": f"{kind} payload {stat_total} over cap {cap}",
                         "bytes": stat_total, "cap": cap,
                         "missing": missing, "torn": [],
                         "oversize": [f for f, s in sizes.items()
                                      if s is not None and s > cap]}
        b = self._bundle(fields, cap)
        total = sum(r["bytes"] for r in b["got"].values())
        if total > cap:  # stat 后暴涨的竞态兜底（有界读已封顶单字段）
            return 413, {"error": f"{kind} payload {total} over cap {cap}",
                         "bytes": total, "cap": cap,
                         "missing": b["missing"], "torn": b["torn"],
                         "oversize": b["oversize"]}
        seq, digest = self._seq_hash(b["got"]) if kind == "fast" else (0, "")
        return 200, {"seq": seq, "hash": digest, "bytes": total,
                     "generatedAt": {f: r["generatedAt"] for f, r in b["got"].items()},
                     "files": {f: r["text"] for f, r in b["got"].items()},
                     "missing": b["missing"], "torn": b["torn"],
                     "oversize": b["oversize"]}


DEFAULT_CHANNELS = {
    "sessions": "sessions-live.json",
    "quota": "quota-live.json",
    "health": "health-live.json",
    "context": "context-live.json",
}
MAX_PATCH_OPS = 200


# ---------- JSON Patch diff (RFC 6902 子集) ----------
def _esc(key: str) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


def json_patch_diff(old: Any, new: Any, path: str = "") -> list[dict]:
    if old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        ops = []
        for k in old:
            if k not in new:
                ops.append({"op": "remove", "path": f"{path}/{_esc(k)}"})
        for k, v in new.items():
            if k not in old:
                ops.append({"op": "add", "path": f"{path}/{_esc(k)}", "value": v})
            else:
                ops += json_patch_diff(old[k], v, f"{path}/{_esc(k)}")
        return ops
    if isinstance(old, list) and isinstance(new, list):
        ops = []
        for i in range(min(len(old), len(new))):
            ops += json_patch_diff(old[i], new[i], f"{path}/{i}")
        for i in range(len(old) - 1, len(new) - 1, -1):
            ops.append({"op": "remove", "path": f"{path}/{i}"})
        for i in range(len(old), len(new)):
            ops.append({"op": "add", "path": f"{path}/{i}", "value": new[i]})
        return ops
    return [{"op": "replace", "path": path, "value": new}]


def apply_json_patch(doc: Any, ops: list[dict]) -> Any:
    """给客户端/测试用的参考实现（服务端只发 patch，不必 apply）。"""
    import copy
    doc = copy.deepcopy(doc)

    def unesc(s: str) -> str:
        return s.replace("~1", "/").replace("~0", "~")

    for op in ops:
        parts = [unesc(p) for p in op["path"].split("/")[1:]]
        if not parts:
            doc = copy.deepcopy(op.get("value"))
            continue
        parent = doc
        for p in parts[:-1]:
            parent = parent[int(p)] if isinstance(parent, list) else parent[p]
        last = parts[-1]
        if isinstance(parent, list):
            idx = len(parent) if last == "-" else int(last)
            if op["op"] == "remove":
                parent.pop(idx)
            elif op["op"] == "add":
                parent.insert(idx, copy.deepcopy(op["value"]))
            else:
                parent[idx] = copy.deepcopy(op["value"])
        else:
            if op["op"] == "remove":
                parent.pop(last, None)
            else:
                parent[last] = copy.deepcopy(op["value"])
    return doc


# ---------- 事件总线：seq + 环形缓冲 + 条件变量唤醒 ----------
class EventBus:
    def __init__(self, buffer_size: int = 1000, initial_seq: int = 0):
        self._cond = threading.Condition()
        self._buf: deque[dict] = deque(maxlen=buffer_size)
        self._seq = initial_seq
        self.last_publish_at: Optional[float] = None  # watchdog 假活判定用

    @property
    def latest_seq(self) -> int:
        with self._cond:
            return self._seq

    def publish(self, event_type: str, channel: str, data: Any) -> dict:
        with self._cond:
            self._seq += 1
            ev = {"seq": self._seq, "type": event_type, "channel": channel,
                  "ts": time.time(), "data": data}
            self.last_publish_at = ev["ts"]
            self._buf.append(ev)
            self._cond.notify_all()
            return ev

    def since(self, last_seq: int) -> tuple[list[dict], bool]:
        """返回 (seq>last_seq 的事件, 是否有 gap=中间事件已被淘汰)。"""
        with self._cond:
            if not self._buf:
                return [], last_seq != self._seq
            oldest = self._buf[0]["seq"]
            gap = last_seq < oldest - 1 or last_seq > self._seq
            return [e for e in self._buf if e["seq"] > last_seq], gap

    def wait_since(self, last_seq: int, timeout: float) -> list[dict]:
        with self._cond:
            self._cond.wait_for(lambda: self._seq > last_seq, timeout=timeout)
            return [e for e in self._buf if e["seq"] > last_seq]


# ---------- 通道状态 + 文件盯守 ----------
class ChannelStore:
    """持有各通道最新状态；文件变化 -> STATE_DELTA（或降级快照）。"""

    def __init__(self, bus: EventBus, watch: dict[str, str],
                 poll_interval: float = 0.5):
        self.bus = bus
        self.watch = dict(watch)
        self.poll_interval = poll_interval
        self._state: dict[str, Any] = {}
        self._hash: dict[str, str] = {}
        self._fingerprints: dict[str, tuple] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_scan_at: Optional[float] = None  # 盯文件线程心跳, watchdog 判假活

    def snapshot(self, channel: str) -> Any:
        with self._lock:
            return self._state.get(channel)

    def channels(self) -> list[str]:
        return list(self.watch)

    def snapshot_bundle(self, channels=None):
        """State and cursor captured under the publication lock."""
        with self._lock:
            return self.bus.latest_seq, {c: self._state.get(c) for c in (self.watch if channels is None else channels)}

    def set_state(self, channel: str, new: Any, *, publish: bool = True) -> Optional[dict]:
        """Keep state replacement and event ordering atomic across publishers."""
        with self._lock:
            old = self._state.get(channel)
            if old == new:
                return None
            self._state[channel] = new
            if not publish:
                return None
            if old is None:
                return self.bus.publish(EV_SNAPSHOT, channel, {"snapshot": new})
            ops = json_patch_diff(old, new)
            if len(ops) > MAX_PATCH_OPS:
                return self.bus.publish(EV_SNAPSHOT, channel, {"snapshot": new})
            changed = sorted({op["path"].split("/")[1] for op in ops if op["path"]})
            return self.bus.publish(EV_DELTA, channel, {"delta": ops, "changedKeys": changed})

    @staticmethod
    def _fingerprint(st):
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def _scan_once(self):
        self.last_scan_at = time.time()
        for channel, path in self.watch.items():
            try:
                fp = self._fingerprint(os.stat(path))
                if self._fingerprints.get(channel) == fp:
                    continue
                with open(path, "rb") as f:
                    before = self._fingerprint(os.fstat(f.fileno()))
                    raw = f.read()
                    after = self._fingerprint(os.fstat(f.fileno()))
                if before != after or after != self._fingerprint(os.stat(path)):
                    continue  # concurrent file replacement or write: retry
            except OSError:
                self._fingerprints.pop(channel, None)
                continue
            h = hashlib.sha256(raw).hexdigest()
            if self._hash.get(channel) != h:
                try:
                    data = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    continue  # retry partial writes
                self.set_state(channel, data)
                self._hash[channel] = h
            self._fingerprints[channel] = after

    def start(self):
        self._scan_once()  # 先灌初始状态，新连接快照才有货
        # 初始灌入由 set_state 首次发 SNAPSHOT，断线续传可补。
        def loop():
            while not self._stop.wait(self.poll_interval):
                try:
                    self._scan_once()
                except Exception:
                    pass  # 盯守线程永不死；单轮失败下轮重试
        self._thread = threading.Thread(target=loop, daemon=True,
                                        name="sse-file-watcher")
        self._thread.start()

    def stop(self):
        self._stop.set()


# ---------- HTTP / SSE ----------
def format_sse(ev: dict) -> bytes:
    payload = json.dumps({"seq": ev["seq"], "type": ev["type"],
                          "channel": ev["channel"], "ts": ev["ts"],
                          "data": ev["data"]}, ensure_ascii=False)
    return f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {payload}\n\n".encode()


class _Handler(BaseHTTPRequestHandler):
    server_version = "ConsoleSSE/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # 安静：控制台日志不刷访问行
        pass

    @property
    def app(self) -> "SSEServer":
        return self.server.app  # type: ignore[attr-defined]

    def _json(self, code: int, obj: Any):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _token_ok(self) -> bool:
        tok = self.app.token
        if not tok:
            return False
        given = self.headers.get("X-Console-Token") or ""
        # bytes 比较：非 ASCII 令牌不抛 TypeError 断连，一律 403。
        return secrets.compare_digest(given.encode("utf-8", "surrogatepass"),
                                      tok.encode("utf-8"))

    def _host_ok(self) -> bool:
        # 防 DNS rebinding：只认回环 Host，带端口须等于本服务端口；
        # 缺失/伪造/X-Forwarded-Host 一律不认。
        host = (self.headers.get("Host") or "").strip().lower()
        m = re.fullmatch(r"(127\.0\.0\.1|localhost)(?::([0-9]{1,5}))?", host)
        if not m:
            return False
        return m.group(2) is None or int(m.group(2)) == self.app.port

    def _data_auth_ok(self) -> bool:
        return self._host_ok() and self._token_ok()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/events", "/meta", "/fast", "/slow", "/shape"):
            if not self._data_auth_ok():
                return self._json(403, {"error": "requires host token"})
        elif not self._host_ok():
            return self._json(403, {"error": "bad host"})
        if parsed.path == "/events":
            self._serve_sse(parsed)
        elif parsed.path == "/shape":  # one-shot batch; resume via Last-Event-ID
            _h = os.path.dirname(os.path.abspath(__file__))
            sys.path.insert(0, _h) if _h not in sys.path else None
            import shape_http; shape_http.serve_shape_on_handler(self, parsed)
        elif parsed.path == "/meta":
            self._json(200, self.app.host.meta())
        elif parsed.path in ("/fast", "/slow"):
            kind = parsed.path[1:]
            if kind == "fast":
                qs = parse_qs(parsed.query)
                since_raw = (qs.get("since") or [None])[0]
                if since_raw is not None:
                    if not re.fullmatch(r"[0-9]{1,20}", since_raw):
                        return self._json(400, {"error": "since must be integer seq"})
                    meta = self.app.host.meta()
                    since = int(since_raw)
                    if since > meta["seq"]:
                        return self._json(400, {"error": "since ahead of seq",
                                                "seq": meta["seq"]})
                    hash_raw = (qs.get("hash") or [None])[0]
                    if since == meta["seq"] and (hash_raw is None or hash_raw == meta["hash"]):
                        return self._json(200, {"seq": meta["seq"],
                                                "hash": meta["hash"],
                                                "unchanged": True, "files": {}})
            code, body = self.app.host.payload(kind)
            self._json(code, body)
        elif parsed.path == "/healthz":
            now = time.time()
            self._json(200, {"ok": True, "seq": self.app.bus.latest_seq,
                             "channels": self.app.store.channels(),
                             "pid": os.getpid(),
                             "startedAt": self.app.started_at,
                             "uptimeSec": round(now - self.app.started_at, 1),
                             "heartbeatSec": self.app.heartbeat,
                             "pollIntervalSec": self.app.store.poll_interval,
                             "lastScanAt": self.app.store.last_scan_at,
                             "lastPublishAt": self.app.bus.last_publish_at,
                             "hostHits": dict(self.app.host.hits),
                             "watchFiles": {c: os.path.isfile(p)
                                            for c, p in self.app.store.watch.items()}})
        else:
            self._json(404, {"error": "not found",
                             "routes": ["/healthz", "/meta", "/fast", "/slow", "/events", "/shape"]})

    def do_POST(self):
        # POST /publish 已删除；POST 一律 404，Host 先校验。
        self.close_connection = True
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        return self._json(404, {"error": "not found"})

    def _serve_sse(self, parsed):
        qs = parse_qs(parsed.query)
        wanted = None
        if qs.get("channels"):
            wanted = {c.strip() for c in qs["channels"][0].split(",") if c.strip()}
        last_id_raw = self.headers.get("Last-Event-ID") or (qs.get("lastEventId") or [None])[0]
        try:
            last_seq = int(last_id_raw) if last_id_raw is not None else None
        except ValueError:
            last_seq = None

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")  # 反代别攒包
        self.end_headers()
        w = self.wfile

        def send(ev: dict):
            if wanted and ev["channel"] not in wanted and ev["type"] != EV_CUSTOM:
                return
            w.write(format_sse(ev))
            w.flush()

        try:
            w.write(b"retry: 3000\n\n")
            w.flush()
            def resync(previous=None):
                cursor, states = self.app.store.snapshot_bundle()
                if previous is not None:
                    send({"seq": cursor, "type": EV_CUSTOM, "channel": "", "ts": time.time(),
                          "data": {"name": "resync_required", "value": {"lastEventId": previous, "latestSeq": cursor}}})
                for ch, snap in states.items():
                    if snap is not None:
                        send({"seq": cursor, "type": EV_SNAPSHOT, "channel": ch,
                              "ts": time.time(), "data": {"snapshot": snap}})
                return cursor

            if last_seq is None:
                cursor = resync()
            else:
                events, gap = self.app.bus.since(last_seq)
                if gap:
                    cursor = resync(last_seq)
                else:
                    cursor = last_seq
                    for ev in events:
                        send(ev)
                        cursor = ev["seq"]
            while not self.app.stopping.is_set():
                self.app.bus.wait_since(cursor, timeout=self.app.heartbeat)
                events, gap = self.app.bus.since(cursor)
                if gap:
                    cursor = resync(cursor)
                    continue
                if not events:
                    w.write(f": heartbeat {int(time.time())}\n\n".encode())
                    w.flush()
                    continue
                for ev in events:
                    send(ev)
                    cursor = ev["seq"]
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # 客户端断了是常态，等它带 Last-Event-ID 回来


class SSEServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765,
                 watch: Optional[dict[str, str]] = None,
                 heartbeat: float = 15.0, poll_interval: float = 0.5,
                 buffer_size: int = 1000, base_dir: Optional[str] = None,
                 host_files: Optional[dict] = None,
                 token: Optional[str] = None):
        if host != "127.0.0.1":
            # 口径唯一：只绑 127.0.0.1，::1/localhost 也不许
            # （刑部条件 6；localhost 可能解析到 ::1 或被改 hosts）。
            raise ValueError(f"host 只许 127.0.0.1，拒绝 {host!r}")
        base = base_dir or os.path.dirname(os.path.abspath(__file__))
        if watch is None:
            # 通道对齐真文件：backend/data 优先、脚本目录兜底。
            watch = {}
            for c, f in DEFAULT_CHANNELS.items():
                cands = [os.path.normpath(os.path.join(base, "..", "data", f)),
                         os.path.join(base, f)]
                watch[c] = next((x for x in cands if os.path.isfile(x)), cands[0])
        self.host = HostFiles(host_files if host_files is not None
                              else resolve_host_files(base))
        self.token = token
        self.bus = EventBus(buffer_size=buffer_size, initial_seq=time.time_ns() // 1000)
        self.store = ChannelStore(self.bus, watch, poll_interval=poll_interval)
        self.heartbeat = heartbeat
        self.started_at = time.time()
        self.stopping = threading.Event()
        self.httpd = ThreadingHTTPServer((host, port), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.app = self  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self.store.start()
        self._thread = threading.Thread(target=self.httpd.serve_forever,
                                        daemon=True, name="sse-http")
        self._thread.start()
        return self

    def stop(self):
        self.stopping.set()
        self.store.stop()
        self.httpd.shutdown()
        self.httpd.server_close()


def main():
    ap = argparse.ArgumentParser(description="控制台 SSE 推送（替 20 秒轮询）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--heartbeat", type=float, default=15.0)
    ap.add_argument("--poll-interval", type=float, default=0.5,
                    help="服务端盯文件间隔（本机 stat，非前端轮询）")
    ap.add_argument("--watch", action="append", default=[],
                    help="channel=path，可重复；给了就只盯这些")
    args = ap.parse_args()
    watch = None
    if args.watch:
        watch = {}
        for item in args.watch:
            ch, _, path = item.partition("=")
            watch[ch.strip()] = path.strip()
    if args.host != "127.0.0.1":
        ap.error("--host 只许 127.0.0.1（::1/localhost/0.0.0.0 一律拒绝）")
    base = os.path.dirname(os.path.abspath(__file__))
    token = load_or_create_token(default_token_file(base))
    srv = SSEServer(args.host, args.port, watch=watch,
                    heartbeat=args.heartbeat, poll_interval=args.poll_interval,
                    token=token)
    srv.start()
    print(f"SSE on http://{args.host}:{srv.port}/events "
          f"channels={srv.store.channels()} heartbeat={args.heartbeat}s",
          flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
