#!/usr/bin/env python3
"""heartbeat_projection.py — snapshot_loop 心跳脱敏白名单投影 (加速学习27).

病点: backend/data/snapshot-loop-live.json 是本机运行态心跳, 含 pid、
各 *Outs 的本机绝对路径、snapshot/published 路径、botQuotaTruthRefresh
指纹等, 严禁原样发布到 public/dist 同源根。本脚本只读心跳, 按白名单
投影出 backend/data/snapshot-loop-public.json (schema
snapshot-loop-public/v1), 再由 publish_web.py 唯一写者同源双发
public 与已存在的 dist (snapshot_loop 心跳写完后的 2g 步调用)。

白名单 (其余一律不透传, 含 pid/*Outs/snapshot/published/
botQuotaTruthRefresh/指纹/tasksByMappedStatus/lastError):
  generatedAt(投影时刻)/state/reasons、
  lastCycleAt/lastOkAt/lastGeneratedAt/cycles/consecutiveFailures/
  intervalSec/stale、healthAgeSec/healthError、
  botQuotaAgeSec/botQuotaStale/botQuotaError、
  skillRegistryGeneratedAt/AgeSec/State/ByStatus/EventCount/Degraded/
  DegradedReasons/ResidualCounts/Error、
  tasksGeneratedAt/AgeSec/State/Total/ByStatus/Error、
  advisoryGeneratedAt/AgeSec/State/Error、
  contextGeneratedAt/AgeSec/Error、
  degradedCounts{total,byType} (键不含路径才进 byType, 否则只计总数)。

脱敏: 所有字符串过 sanitize()——剥 /home/<user> 与仓根及常见绝对
路径 (含 /workspace/run/bin 等根、UNC、~user、引号内/含空格路径整段)、
Authorization/Cookie 整段值剥除、URL 内嵌凭据与 JWT 裸串打码、疑似
token/secret/password/bearer 等键值打码、长十六进制串 (指纹形) 打码、
控制字符去除、截断 <=200。
类型严校验: 源缺失/坏 UTF-8/坏 JSON/非对象/schema 不符 -> state=degraded
明标 reasons, 数值未知 null 不编数; bool 不冒充 int; 负数/超大计数/
非有限数/畸形 map 一律置 null + 明标, 不静默丢弃后报绿。

用法:
  python3 scripts/heartbeat_projection.py [--data-dir DIR] [--out FILE]
                                          [--now ISO]
exit: 0=ok 已写 / 1=degraded 已写 / 2=用法或写失败。
"""
import argparse
import json
import math
import os
import pathlib
import re
import sys
import tempfile
from datetime import datetime, timezone

SCHEMA = "snapshot-loop-public/v1"
SOURCE_SCHEMA = "snapshot-loop/v1"
REPO = pathlib.Path(__file__).resolve().parent.parent
MAX_COUNT = 2 ** 53 - 1
MAX_AGE_SEC = 31_536_000  # 1 年, 超出视为畸形
MIN_AGE_SEC = -300        # 时钟小幅超前容忍
RESIDUAL_KEYS = ("legacy", "noncanonical", "homeResidual",
                 "unbound", "invalid", "orphan")
SKILL_STATES = ("unregistered", "empty", "ok", "error")
_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
# byType 键更严形态 (返工4): 真实键恒 site[:行号]:ExcType[:logfail],
# 字母起头标识段 + 1~3 个 :段 (行号段纯数字); 无冒号裸长串/疑似
# token 键不进 byType 只计总数; 段长上限防整段凭据冒充类型名。
_DEGRADED_KEY_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_.\-]{0,31}"
    r"(?::(?:[A-Za-z][A-Za-z0-9_.\-]{0,31}|\d{1,6})){1,3}$")


def _token_like_key(k):
    """≥16 位纯 ASCII 字母数字混合键疑似裸 token, 不回显。"""
    return len(k) >= 16 and k.isascii() and k.isalnum() \
        and any(c.isdigit() for c in k) and any(c.isalpha() for c in k)

# 路径尾段: 普通段 + 含空格段 (空格后须再跟 /段 才续, 防吞后文;
# 引号内路径另整段剥, 见 _QUOTED_PATH_RE)
_TAIL = r"(?:/[^\s\"',}\]]*| [^\s\"',}\]/]+(?=/[^\s\"',}\]]))*"
_SECRET_KV_RE = re.compile(
    r"(?i)\b(token|access[_-]?token|refresh[_-]?token|id[_-]?token|"
    r"api[_-]?key|apikey|secret|client[_-]?secret|password|passwd|pwd|"
    r"session[_-]?id|session|sid|auth|credential|private[_-]?key)"
    r"([\"']?\s*[:=]\s*[\"']?)(?:bearer\s+)?[^\s\"',}\]]+")
# Authorization/Cookie 整段值全剥 (返工2): 引号值剥到闭引号, 无引号
# 剥到行尾 (Basic 本体/Cookie 多段都在值内, 只打码首词必漏)。
# 返工2-1/2: 头名后无冒号空格分隔亦剥 (限 scheme/引号/键值形触发,
# 防 "authorization failed" 正常句误伤); 引号值后紧跟 ; 继续剥后续
# 段到行尾 (引号不提前收口), 引号后逗号 (JSON 下一字段) 不误吞。
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(authorization|cookie|set-cookie)"
    r"([\"']?\s*(?:[:=]\s*|\s+(?=(?:basic|bearer|digest|negotiate|ntlm|"
    r"token)\b|[\"']|[\w.\-]+=)))"
    r"(?:\"[^\"]*\"(?:\s*;[^\r\n]*)?|'[^']*'(?:\s*;[^\r\n]*)?"
    r"|[^\r\n]*)")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[^\s\"',}\]]+")
# 裸 Basic 本体 (无 Authorization 字样, 返工2自查): 限 base64 形且
# 大小写混合+数字/多大写, 防 "Basic setup/Configuration" 正常句误伤
_BASIC_BARE_RE = re.compile(
    r"\b[Bb]asic\s+(?-i:(?=[A-Za-z0-9+/]{8,}={0,2}(?![\w+/=]))"
    r"(?=[A-Za-z0-9+/]*[A-Z])(?=[A-Za-z0-9+/]*[a-z])"
    r"(?=[A-Za-z0-9+/]*(?:\d|(?:[A-Z][a-z]*){2}))"
    r"[A-Za-z0-9+/]+={0,2})")
# URL 内嵌凭据 (返工2-3): scheme 形 + 协议相对 //user:pass@host;
# 协议相对须含 : 与 @ 且 @ 前无 / (防 // 注释误伤)
_URL_CRED_RE = re.compile(
    r"(\b[A-Za-z][A-Za-z0-9+.\-]*://)[^/\s@\"']+@"
    r"|(/{2,})(?:[^/\s@\"':]+:[^/\s@\"']*|[^/\s@\"':]*:[^/\s@\"']+)@")
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{4,}\b")
_BARE_KEY_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{8,}|gh[pousr]_[A-Za-z0-9_\-]{8,}"
    r"|github_pat_[A-Za-z0-9_\-]{8,})\b")
_QUOTED_PATH_RE = re.compile(
    r"([\"'])[^\"']*(?:/(?:home|Users|root|tmp|var|etc|opt|usr|private|"
    r"mnt|data|srv|proc|sys|workspace|run|bin|sbin|lib|lib64|Volumes|"
    r"snap|boot|dev|media)/|[A-Za-z]:\\|~[A-Za-z0-9_.\-]*/|\\\\)"
    r"[^\"']*\1")
_HOME_RE = re.compile(r"(?<![\w/.\-])/(?:home|Users)/[^/\s\"']+" + _TAIL)
_ABS_PATH_RE = re.compile(
    r"(?<![\w/.\-])/(?:root|tmp|var|etc|opt|usr|private|mnt|data|srv|proc|sys|"
    r"workspace|run|bin|sbin|lib|lib64|Volumes|snap|boot|dev|media)"
    r"(?=/|\s|$|[\"',}\]])" + _TAIL)
_WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\[^\s\"',}\]]*"
                          r"(?: [^\s\"',}\]]+\\[^\s\"',}\]]*)*")
# UNC 含空格尾段续剥 (返工2-4): 空格后须再跟 \段 才续 (与 _TAIL
# 同口径防吞后文); 含 \\?\UNC\ 扩展前缀与服务器名含空格形
_UNC_PATH_RE = re.compile(
    r"\\\\[^\s\"',}\]]+(?: +[^\s\"',}\]\\]+\\[^\s\"',}\]]*)*")
_TILDE_PATH_RE = re.compile(r"(?:~[A-Za-z][A-Za-z0-9_.\-]*|~(?=/))"
                            + _TAIL)
_HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def sanitize(value, limit=200):
    """字符串脱敏: 密钥打码 -> 路径剥除 -> 指纹形打码 -> 截断。
    先脱敏后截断, 防密钥跨截断边界漏出半截。"""
    s = _CTRL_RE.sub(" ", str(value))
    s = _AUTH_HEADER_RE.sub(r"\1\2***", s)
    s = _BEARER_RE.sub("Bearer ***", s)
    s = _BASIC_BARE_RE.sub("Basic ***", s)
    s = _SECRET_KV_RE.sub(r"\1\2***", s)
    s = _URL_CRED_RE.sub(lambda m: (m.group(1) or m.group(2)) + "***@", s)
    s = _JWT_RE.sub("[jwt]", s)
    s = _BARE_KEY_RE.sub("[key]", s)
    s = _QUOTED_PATH_RE.sub("[path]", s)
    s = _UNC_PATH_RE.sub("[path]", s)
    s = _HOME_RE.sub("[path]", s)
    s = _ABS_PATH_RE.sub("[path]", s)
    s = _WIN_PATH_RE.sub("[path]", s)
    s = _TILDE_PATH_RE.sub("[path]", s)
    # 仓根/home 裸出现兜底 (须在路径正则后, 否则先换根留尾段 返工3)
    for root in (str(REPO), str(pathlib.Path.home())):
        if root and root != "/":
            s = s.replace(root, "[path]")
    s = _HEX_RE.sub("[hash]", s)
    return s[:limit]


class Projector:
    def __init__(self, src, now_iso):
        self.src = src if isinstance(src, dict) else {}
        self.now_iso = now_iso
        self.reasons = []

    def bad(self, field, why):
        self.reasons.append(sanitize(f"{field} {why}"))

    def present(self, field):
        if field not in self.src:
            self.bad(field, "缺字段, 未知置 null")
            return False
        return True

    def timestamp(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, str) or len(v) > 64:
            self.bad(field, "非时间戳字符串, 置 null")
            return None
        try:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            self.bad(field, "时间戳不可解析, 置 null")
            return None
        return sanitize(v, 64)

    def count(self, field, lo=0, hi=MAX_COUNT):
        if not self.present(field):
            return None
        return self._count_value(field, self.src[field], lo, hi)

    def _count_value(self, field, v, lo=0, hi=MAX_COUNT):
        if isinstance(v, bool) or not isinstance(v, int):
            self.bad(field, "非整数计数 (bool 不算 int), 置 null")
            return None
        if not lo <= v <= hi:
            self.bad(field, f"计数 {v} 超出 [{lo},{hi}], 置 null")
            return None
        return v

    def age(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                or not math.isfinite(v):
            self.bad(field, "非有限数值年龄, 置 null")
            return None
        if not MIN_AGE_SEC <= v <= MAX_AGE_SEC:
            self.bad(field, f"年龄 {v}s 超出合理范围, 置 null")
            return None
        return round(float(v), 1)

    def boolean(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None or isinstance(v, bool):
            return v
        self.bad(field, "非布尔, 置 null")
        return None

    def error(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, str):
            self.bad(field, "非字符串错误, 置 null 不回显原值")
            return None
        return sanitize(v) or None

    def state(self, field, allowed=None):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, str) or not _STATE_RE.match(v) \
                or (allowed is not None and v not in allowed):
            self.bad(field, "状态值不在白名单, 置 null 不回显原值")
            return None
        return v

    def count_map(self, field, allowed_keys=None):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, dict):
            self.bad(field, "非对象计数表, 置 null")
            return None
        out = {}
        for k, val in v.items():
            if not isinstance(k, str) or not k or len(k) > 32 \
                    or "/" in k or "\\" in k or _CTRL_RE.search(k) \
                    or _token_like_key(k) \
                    or (allowed_keys is not None and k not in allowed_keys):
                self.bad(field, "计数表含非法键, 整表置 null 不静默丢弃")
                return None
            # reasons 只报字段名不回显键原文 (返工4, 键可能是裸 token)
            n = self._count_value(field, val)
            if n is None:
                return None
            out[sanitize(k, 32)] = n
        return out

    def reasons_list(self, field):
        if not self.present(field):
            return None
        v = self.src[field]
        if v is None:
            return None
        if not isinstance(v, list) \
                or not all(isinstance(x, str) for x in v):
            self.bad(field, "非字符串数组, 置 null")
            return None
        return [sanitize(x) for x in v[:20]]

    def degraded_counts(self):
        field = "degradedCounts"
        empty = {"total": None, "byType": {}}
        if not self.present(field):
            return empty
        v = self.src[field]
        if not isinstance(v, dict):
            self.bad(field, "非对象, total 置 null")
            return empty
        total, by_type = 0, {}
        for k, val in v.items():
            n = self._count_value(f"{field} 计数", val)
            if n is None:
                return empty
            total += n
            # 键不合更严形态 (路径/裸长串/疑似 token) 只计总数,
            # 不进 byType 不回显; 打码碰撞不覆盖合并 (返工4)
            if isinstance(k, str) and _DEGRADED_KEY_RE.match(k) \
                    and not any(_token_like_key(seg)
                                for seg in k.split(":")):
                key = sanitize(k, 80)
                if key not in by_type:
                    by_type[key] = n
        if total > MAX_COUNT:
            self.bad(field, "总数超大, 置 null")
            return empty
        if sum(by_type.values()) != total:
            self.bad(field, "byType 和与 total 不一致 "
                            "(含未回显键), 只认 total")
        return {"total": total, "byType": by_type}

    def project(self, source_reason=None):
        if source_reason:
            self.reasons.append(sanitize(source_reason))
        elif self.src.get("schema") != SOURCE_SCHEMA:
            self.bad("schema", f"不符 {SOURCE_SCHEMA}, 明标 degraded")
        doc = {
            "schema": SCHEMA,
            "generatedAt": self.now_iso,
            "state": "ok",  # reasons 非空时下方改 degraded
            "reasons": [],
            "lastCycleAt": self.timestamp("lastCycleAt"),
            "lastOkAt": self.timestamp("lastOkAt"),
            "lastGeneratedAt": self.timestamp("lastGeneratedAt"),
            "cycles": self.count("cycles"),
            "consecutiveFailures": self.count("consecutiveFailures"),
            "intervalSec": self.count("intervalSec", lo=1, hi=86400),
            "stale": self.boolean("stale"),
            "healthAgeSec": self.age("healthAgeSec"),
            "healthError": self.error("healthError"),
            "botQuotaAgeSec": self.age("botQuotaAgeSec"),
            "botQuotaStale": self.boolean("botQuotaStale"),
            "botQuotaError": self.error("botQuotaError"),
            "skillRegistryGeneratedAt":
                self.timestamp("skillRegistryGeneratedAt"),
            "skillRegistryAgeSec": self.age("skillRegistryAgeSec"),
            "skillRegistryState":
                self.state("skillRegistryState", SKILL_STATES),
            "skillRegistryByStatus":
                self.count_map("skillRegistryByStatus"),
            "skillRegistryEventCount":
                self.count("skillRegistryEventCount"),
            "skillRegistryDegraded": self.boolean("skillRegistryDegraded"),
            "skillRegistryDegradedReasons":
                self.reasons_list("skillRegistryDegradedReasons"),
            "skillRegistryResidualCounts":
                self.count_map("skillRegistryResidualCounts",
                               allowed_keys=set(RESIDUAL_KEYS)),
            "skillRegistryError": self.error("skillRegistryError"),
            "tasksGeneratedAt": self.timestamp("tasksGeneratedAt"),
            "tasksAgeSec": self.age("tasksAgeSec"),
            "tasksState": self.state("tasksState"),
            "tasksTotal": self.count("tasksTotal"),
            "tasksByStatus": self.count_map("tasksByStatus"),
            "tasksError": self.error("tasksError"),
            "advisoryGeneratedAt": self.timestamp("advisoryGeneratedAt"),
            "advisoryAgeSec": self.age("advisoryAgeSec"),
            "advisoryState": self.state("advisoryState"),
            "advisoryError": self.error("advisoryError"),
            "contextGeneratedAt": self.timestamp("contextGeneratedAt"),
            "contextAgeSec": self.age("contextAgeSec"),
            "contextError": self.error("contextError"),
            "degradedCounts": self.degraded_counts(),
        }
        doc["reasons"] = self.reasons[:20]
        doc["state"] = "degraded" if self.reasons else "ok"
        return doc


def load_source(path):
    """返回 (doc, source_reason): 缺失/坏 JSON/非对象明标不编数。
    异常原文含本机路径, 只报类型不回显。"""
    try:
        raw = pathlib.Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, "心跳源缺失, 投影未知不编数"
    except UnicodeDecodeError:
        # 坏 UTF-8 走 degraded 写降级文件 exit1, 不崩溃留旧投影 (返工1)
        return {}, "心跳源坏 UTF-8, 投影未知不编数"
    except OSError as e:
        return {}, f"心跳源读不到 ({type(e).__name__}), 投影未知不编数"
    try:
        doc = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return {}, "心跳源坏 JSON, 投影未知不编数"
    if not isinstance(doc, dict):
        return {}, "心跳源非对象, 投影未知不编数"
    return doc, None


def _reject_constant(name):
    raise ValueError(f"非有限常量 {name}")


def atomic_write_json(path, doc):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + "-",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def build(data_dir, now_iso):
    src, reason = load_source(pathlib.Path(data_dir)
                              / "snapshot-loop-live.json")
    return Projector(src, now_iso).project(source_reason=reason)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="snapshot_loop 心跳脱敏白名单投影")
    ap.add_argument("--data-dir", default=str(REPO / "backend" / "data"),
                    help="数据目录 (读 snapshot-loop-live.json)")
    ap.add_argument("--out", default=None,
                    help="投影输出 (默认 <data-dir>/snapshot-loop-public.json)")
    ap.add_argument("--now", default=None,
                    help="投影时刻 ISO (默认当前 UTC, 测试可注入)")
    a = ap.parse_args(argv)
    if a.now:
        try:
            now = datetime.fromisoformat(a.now.replace("Z", "+00:00"))
        except ValueError:
            print(f"--now 不可解析: {a.now}", file=sys.stderr)
            return 2
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now_iso = now.astimezone(timezone.utc).isoformat().replace(
            "+00:00", "Z")
    else:
        now_iso = datetime.now(timezone.utc).isoformat().replace(
            "+00:00", "Z")
    out = pathlib.Path(a.out) if a.out else \
        pathlib.Path(a.data_dir) / "snapshot-loop-public.json"
    doc = build(a.data_dir, now_iso)
    try:
        atomic_write_json(out, doc)
    except OSError as e:
        print(f"投影写失败 ({type(e).__name__})", file=sys.stderr)
        return 2
    print(f"heartbeat-projection state={doc['state']} "
          f"reasons={len(doc['reasons'])}")
    return 0 if doc["state"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
