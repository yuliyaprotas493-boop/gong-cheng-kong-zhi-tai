"""Bounded local schedules that create review-only goal proposals.

Schedules reuse the configured mobile intake's authorization envelope. They never
activate or dispatch the proposals they create.

注册表校验判定单源为 Rust ``console-core goal-schedule-check
--stdin`` (backend/core-rust/src/goal_schedule.rs, 加速Rust16-A):
_validate_registry/_validate_row 全部判定 (键集/version/逐 row
字段类型范围枚举/repository 正则/paused 矛盾/id 重复/条件异常
短路顺序) 都在 Rust。本模块只提取事实: prompt 正文不入 stdin
只送 strip 非空/NUL/utf8 字节长/编码异常事实, id/policyDigest
只送 isStr/长度/全 hex 事实与 id 的 sha256 (重复判定用, 原文
不入), 额外键名以 __extra__ 占位保键集不等语义, 非数值字段
以类型占位送, repository 与数值/bool/state 类别为判定字段
送入; env 仅 PATH。IO/锁/原子写与 create/disable/pause/
resume/process_due 内联校验留 Python 明标未迁。原判定留
_validate_registry_python 作 oracle/回滚 (显式
GOAL_SCHEDULE_RUST_CHECK=0 纯 Python 降级非等价明标, 只许限时
应急, 恢复后立即切回, 先 cargo build --release)。fail-closed:
二进制缺失/超时/畸形/假 ok 护栏拒绝时抛 ScheduleError 并记
LAST_RUST_ERROR, 绝不回落 Python 造绿。假 verdict 护栏按单
事实类别拒与已提取事实矛盾的 ok (registry/row 形状、键集、
id/digest/prompt 事实、单字段类型/范围、state 枚举、
repository 正则、编码异常/不可哈希事实); duplicate verdict
须有非 None 的重复 id hash (hash 仅合法 hex64 id 计算, 两行
id 非法 hash=None 不得冒充重复) 且重复行此前各行单事实
合格; prompt_encode_error/state_unhashable verdict 须有
对应事实且此前各行单事实合格、目标行此前字段单事实合格
(顺序核到单事实层, 刑部加速Rust16 条件3 返工)。跨字段
类别 (nextSlot<=count、inFlight<count、paused 矛盾、id
重复的跨字段前置、异常短路顺序的跨字段部分) 属语义级
信任边界, guard 不重演全判定, 不宣称假 ok 全拦。
repository/state 孤立代理先试 utf-8 编码, 失败送
encodeError 类别事实 (原串不入 stdin), Rust 在 oracle
短路序该字段点判 invalid_record, 与 oracle 文案逐字一致
(条件2 返工); prompt 孤立代理经编码异常事实在短路点还原
原 UnicodeEncodeError。编码残余同既有判定核: 子类与基类
不可区分、__other_type 占位不保真; 生产输入为 JSON 域。
全量矩阵 scripts/matrix-goal-schedule-review.py (CI 跑 --quick)。
"""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

import goal_intake

MAX_INTERVAL = 30 * 24 * 60 * 60
MAX_COUNT = 100
MAX_ACTIVE = 20
MAX_TOTAL_REMAINING = 100
MAX_REGISTRY_BYTES = 2 * 1024 * 1024
MAX_POLICY_BYTES = 256 * 1024
REPOSITORY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")
RETRY_DELAYS = (5, 30, 120, 600, 1800)
STATES = {"active", "processing", "resource_waiting", "paused", "disabled", "completed",
          "failed", "authorization_changed", "authorization_expired"}


class ScheduleError(ValueError):
    """A schedule request or private registry failed validation."""


def registry_path(data_dir):
    root = Path(data_dir)
    if not root.is_absolute():
        raise ScheduleError("absolute data directory required")
    return root / ".orca-schedules.json"


def _safe_number(value):
    return type(value) in (int, float) and (type(value) is not float or math.isfinite(value))


def _validate_row_python(row, *, version=2):
    expected = {"id", "policyDigest", "prompt", "startAt", "intervalSeconds", "count", "createdAt",
                "enabled", "nextSlot", "inFlight", "attempts", "retryAt", "state", "skippedSlots",
                "lastProposalAt"}
    if version == 2:
        expected.add("repository")
    if not isinstance(row, dict) or set(row) != expected:
        raise ScheduleError("invalid schedule record")
    if (not isinstance(row["id"], str) or len(row["id"]) != 64
            or any(ch not in "0123456789abcdef" for ch in row["id"])
            or not isinstance(row["policyDigest"], str) or len(row["policyDigest"]) != 64
            or any(ch not in "0123456789abcdef" for ch in row["policyDigest"])
            or not isinstance(row["prompt"], str) or not row["prompt"].strip()
            or "\x00" in row["prompt"] or len(row["prompt"].encode("utf-8")) > 65536
            or type(row["startAt"]) is not int or row["startAt"] < 0
            or type(row["intervalSeconds"]) is not int or not 60 <= row["intervalSeconds"] <= MAX_INTERVAL
            or type(row["count"]) is not int or not 1 <= row["count"] <= MAX_COUNT
            or not _safe_number(row["createdAt"]) or row["createdAt"] < 0
            or type(row["enabled"]) is not bool
            or type(row["nextSlot"]) is not int or not 0 <= row["nextSlot"] <= row["count"]
            or (row["inFlight"] is not None and (type(row["inFlight"]) is not int
                                                   or not 0 <= row["inFlight"] < row["count"]))
            or type(row["attempts"]) is not int or not 0 <= row["attempts"] <= len(RETRY_DELAYS)
            or not _safe_number(row["retryAt"]) or row["retryAt"] < 0
            or row["state"] not in STATES
            or (row["state"] == "paused" and (row["enabled"] or row["inFlight"] is not None))
            or type(row["skippedSlots"]) is not int or row["skippedSlots"] < 0
            or (version == 2 and row["repository"] is not None and
                (not isinstance(row["repository"], str)
                 or not REPOSITORY_PATTERN.fullmatch(row["repository"])))
            or (row["lastProposalAt"] is not None and
                (not _safe_number(row["lastProposalAt"]) or row["lastProposalAt"] < 0))):
        raise ScheduleError("invalid schedule record")


def _validate_registry_python(value):
    if not isinstance(value, dict) or set(value) != {"version", "schedules"}:
        raise ScheduleError("invalid schedule registry")
    if type(value["version"]) is not int or value["version"] not in (1, 2) or not isinstance(value["schedules"], list):
        raise ScheduleError("invalid schedule registry")
    seen = set()
    for row in value["schedules"]:
        _validate_row_python(row, version=value["version"])
        if row["id"] in seen:
            raise ScheduleError("duplicate schedule identity")
        seen.add(row["id"])


# ---- Rust 单判定薄壳（加速Rust16-A，工部施工） ----
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2
_org = None
_ROW_KEYS = {"id", "policyDigest", "prompt", "startAt", "intervalSeconds",
             "count", "createdAt", "enabled", "nextSlot", "inFlight",
             "attempts", "retryAt", "state", "skippedSlots",
             "lastProposalAt", "repository"}


class _RustUnavailable(Exception):
    pass


def _rust_disabled():
    """回滚开关动态读 env（免重启）；=0 时纯 Python 降级非等价明标。"""
    return os.environ.get("GOAL_SCHEDULE_RUST_CHECK", "").strip() == "0"


def _org_module():
    """复用 organization.py 的 _encode/_console_core_bin（同 enc
    口径不漂移）；goal_schedule 在 backend/orca、organization
    在 backend/collector，惰性导入并补路径。"""
    global _org
    if _org is None:
        try:
            import organization as org
        except ImportError:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "collector"))
            import organization as org
        _org = org
    return _org


def _key_cats(keys, known):
    return [k if isinstance(k, str) and k in known else "__extra__"
            for k in keys]


def _hex_fact(value, *, with_hash=False):
    is_str = isinstance(value, str)
    fact = {"isStr": is_str,
            "len": len(value) if is_str else 0,
            "allHex": bool(is_str and all(
                ch in "0123456789abcdef" for ch in value))}
    if with_hash:
        fact["hash"] = (hashlib.sha256(value.encode("utf-8")).hexdigest()
                        if fact["allHex"] and fact["len"] == 64 else None)
    return fact


def _prompt_fact(value):
    if not isinstance(value, str):
        return {"isStr": False, "stripNonempty": False, "hasNul": False,
                "utf8Len": 0, "encodeError": False}
    strip_nonempty = bool(value.strip())
    has_nul = "\x00" in value
    utf8_len, encode_error = 0, False
    if strip_nonempty and not has_nul:
        try:
            utf8_len = len(value.encode("utf-8"))
        except UnicodeEncodeError:
            encode_error = True
    return {"isStr": True, "stripNonempty": strip_nonempty,
            "hasNul": has_nul, "utf8Len": utf8_len,
            "encodeError": encode_error}


def _num_fact(org, value):
    """数值/bool/None 原样 enc；其余只送类型占位（值不入 stdin）。"""
    if value is None or type(value) in (bool, int, float):
        return org._encode(value)
    return {"__other_type": type(value).__name__}


def _encode_error(value):
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _state_fact(value):
    if isinstance(value, str):
        if _encode_error(value):
            # 孤立代理原串不入 stdin; Rust 在 state 点判
            # invalid_record (oracle: 不在 STATES 枚举内)
            return {"kind": "str", "value": "", "encodeError": True}
        return {"kind": "str", "value": value, "encodeError": False}
    if isinstance(value, set):
        # CPython set 成员判定对 set 参数不抛 TypeError（判不在内）
        return {"kind": "other"}
    try:
        hash(value)
    except TypeError as exc:
        # 不可哈希类型名以 hash 异常文案为准（tuple 含 list 时
        # 文案为 list，与 oracle 成员判定抛错逐字一致）
        msg = str(exc)
        name = (msg.split("'")[1] if msg.startswith("unhashable type: '")
                and msg.count("'") >= 2 else type(value).__name__)
        return {"kind": "unhashable", "type": name}
    return {"kind": "other"}


def _repository_fact(org, value):
    if isinstance(value, str) and _encode_error(value):
        # 孤立代理原串不入 stdin; Rust 在 repository 点判
        # invalid_record (oracle: 正则 ASCII 必不匹配)
        return {"value": org._encode(""), "encodeError": True}
    return {"value": (org._encode(value)
                      if value is None or isinstance(value, str)
                      else {"__other_type": type(value).__name__}),
            "encodeError": False}


def _row_fact(org, row):
    if not isinstance(row, dict):
        return {"shape": "non_dict"}
    get = lambda k: row.get(k)  # noqa: E731 - 缺键占位, 键集判定在 Rust
    repository = get("repository")
    return {"shape": "dict", "keys": _key_cats(row.keys(), _ROW_KEYS),
            "fields": {
                "id": _hex_fact(get("id"), with_hash=True),
                "policyDigest": _hex_fact(get("policyDigest")),
                "prompt": _prompt_fact(get("prompt")),
                "startAt": _num_fact(org, get("startAt")),
                "intervalSeconds": _num_fact(org, get("intervalSeconds")),
                "count": _num_fact(org, get("count")),
                "createdAt": _num_fact(org, get("createdAt")),
                "enabled": _num_fact(org, get("enabled")),
                "nextSlot": _num_fact(org, get("nextSlot")),
                "inFlight": _num_fact(org, get("inFlight")),
                "attempts": _num_fact(org, get("attempts")),
                "retryAt": _num_fact(org, get("retryAt")),
                "state": _state_fact(get("state")),
                "skippedSlots": _num_fact(org, get("skippedSlots")),
                "repository": _repository_fact(org, repository),
                "lastProposalAt": _num_fact(org, get("lastProposalAt")),
            }}


def _registry_fact(org, value):
    if not isinstance(value, dict):
        return {"shape": "non_dict"}
    schedules = value.get("schedules")
    return {"shape": "dict",
            "keys": _key_cats(value.keys(), {"version", "schedules"}),
            "version": _num_fact(org, value.get("version")),
            "schedules": ({"shape": "list",
                           "rows": [_row_fact(org, r) for r in schedules]}
                          if isinstance(schedules, list)
                          else {"shape": "non_list"})}


def _judge(org, case, guard):
    """单 case spawn Rust 判定；故障抛 _RustUnavailable（调用方
    收敛 ScheduleError fail-closed）。guard(verdict) 结构护栏。"""
    binp = org._console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        raise _RustUnavailable(f"binary_missing_or_not_executable: {binp}")
    env = {}
    if os.environ.get("PATH"):
        env["PATH"] = os.environ["PATH"]
    try:
        payload = json.dumps({"cases": [case]}, ensure_ascii=False)
    except (ValueError, RecursionError) as exc:
        raise _RustUnavailable(f"encode_error: {type(exc).__name__}: {exc}")
    try:
        proc = subprocess.run(
            [str(binp), "goal-schedule-check", "--stdin"],
            input=payload, capture_output=True, text=True, env=env,
            timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        raise _RustUnavailable(f"timeout_{_RUST_TIMEOUT_SEC}s")
    except (OSError, UnicodeEncodeError) as exc:
        raise _RustUnavailable(f"spawn_error: {type(exc).__name__}: {exc}")
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        raise _RustUnavailable(
            f"malformed_output: {(proc.stdout or '').strip()[:200]}")
    if (proc.returncode != 0 or not isinstance(doc, dict)
            or doc.get("ok") is not True
            or not isinstance(doc.get("results"), list)
            or len(doc["results"]) != 1
            or not isinstance(doc["results"][0], dict)):
        raise _RustUnavailable(
            f"rc={proc.returncode}: {(proc.stderr or '').strip()[:200]} "
            f"{str(doc)[:200]}")
    result = doc["results"][0]
    if result.get("status") != "ok" or not isinstance(result.get("value"), str):
        raise _RustUnavailable(f"malformed_result: {str(result)[:200]}")
    verdict = result["value"]
    guard(verdict)
    return verdict


def _repr_cmp(repr_text, bound):
    """十进制 repr 与小整数 bound 比较（免 int() digit 上限）。"""
    neg = repr_text.startswith("-")
    digits = repr_text[1:] if neg else repr_text
    if bound < 0:
        return 1 if not neg else -_repr_cmp(digits, -bound)
    if neg:
        return -1
    bound_text = str(bound)
    if len(digits) != len(bound_text):
        return 1 if len(digits) > len(bound_text) else -1
    return (digits > bound_text) - (digits < bound_text)


def _enc_is_int(enc, lo, hi):
    return (isinstance(enc, dict) and enc.get("__pnum") is True
            and enc.get("kind") == "int"
            and _repr_cmp(enc["repr"], lo) >= 0
            and _repr_cmp(enc["repr"], hi) <= 0)


def _enc_int_ge0(enc):
    return (isinstance(enc, dict) and enc.get("__pnum") is True
            and enc.get("kind") == "int"
            and _repr_cmp(enc["repr"], 0) >= 0)


def _enc_safe_ge0(enc):
    if not isinstance(enc, dict) or enc.get("__pnum") is not True:
        return False
    if enc.get("kind") == "int":
        return _repr_cmp(enc["repr"], 0) >= 0
    return (enc.get("kind") == "float" and "special" not in enc
            and enc.get("value", -1) >= 0)


def _row_single_fact_ok(row, version_repr):
    """单行单事实类别核 (只拒不放行); 跨字段类别不在此重演。"""
    expected = sorted(_ROW_KEYS if version_repr == "2"
                      else _ROW_KEYS - {"repository"})
    if row.get("shape") != "dict" or sorted(row["keys"]) != expected:
        return False
    f = row["fields"]
    for name in ("id", "policyDigest"):
        h = f[name]
        if not (h["isStr"] and h["len"] == 64 and h["allHex"]):
            return False
    prompt = f["prompt"]
    if not (prompt["isStr"] and prompt["stripNonempty"]
            and not prompt["hasNul"] and not prompt["encodeError"]
            and prompt["utf8Len"] <= 65536):
        return False
    if not _enc_int_ge0(f["startAt"]):
        return False
    if not _enc_is_int(f["intervalSeconds"], 60, MAX_INTERVAL):
        return False
    if not _enc_is_int(f["count"], 1, MAX_COUNT):
        return False
    if not _enc_safe_ge0(f["createdAt"]):
        return False
    if not isinstance(f["enabled"], bool):
        return False
    if not _enc_int_ge0(f["nextSlot"]):
        return False
    if f["inFlight"] is not None and not _enc_int_ge0(f["inFlight"]):
        return False
    if not _enc_is_int(f["attempts"], 0, len(RETRY_DELAYS)):
        return False
    if not _enc_safe_ge0(f["retryAt"]):
        return False
    if not (f["state"].get("kind") == "str"
            and not f["state"].get("encodeError")
            and f["state"].get("value") in STATES):
        return False
    if not _enc_int_ge0(f["skippedSlots"]):
        return False
    if version_repr == "2":
        repo = f["repository"]
        if repo.get("encodeError"):
            return False
        repo_value = repo.get("value")
        if repo_value is not None and not (
                isinstance(repo_value, str)
                and REPOSITORY_PATTERN.fullmatch(repo_value)):
            return False
    if f["lastProposalAt"] is not None and not _enc_safe_ge0(
            f["lastProposalAt"]):
        return False
    return True


def _registry_prefix(fact):
    """registry 层单事实核; 合格返回 version repr, 否则 None。"""
    if fact.get("shape") != "dict":
        return None
    if sorted(fact["keys"]) != ["schedules", "version"]:
        return None
    version = fact["version"]
    if not (isinstance(version, dict) and version.get("kind") == "int"
            and version.get("repr") in ("1", "2")):
        return None
    if fact["schedules"].get("shape") != "list":
        return None
    return version["repr"]


def _guard_ok_fact(fact):
    """ok verdict 的单事实类别核对（只拒不放行）；跨字段类别
    属语义级信任边界不在此重演。返回 True 表示无单事实矛盾。"""
    version_repr = _registry_prefix(fact)
    if version_repr is None:
        return False
    return all(_row_single_fact_ok(row, version_repr)
               for row in fact["schedules"]["rows"])


def _prev_rows_ok(rows, index, version_repr):
    return all(_row_single_fact_ok(r, version_repr)
               for r in rows[:index])


def _hex64_ok(fact):
    return fact["isStr"] and fact["len"] == 64 and fact["allHex"]


def _validate_registry(value):
    """Rust 单判定；语义 verdict 映射回 oracle 异常文案，判定
    故障 fail-closed 抛 ScheduleError。回滚
    GOAL_SCHEDULE_RUST_CHECK=0 纯 Python 降级非等价。"""
    global LAST_RUST_ERROR
    if _rust_disabled():
        return _validate_registry_python(value)
    try:
        org = _org_module()
        fact = _registry_fact(org, value)
    except Exception as exc:  # noqa: BLE001 - 事实提取故障 fail-closed
        LAST_RUST_ERROR = f"fact_error: {type(exc).__name__}: {exc}"
        raise ScheduleError("schedule registry validation unavailable")
    rows = (fact.get("schedules", {}).get("rows", [])
            if fact.get("shape") == "dict" else [])

    def guard(verdict):
        if verdict == "ok":
            if not _guard_ok_fact(fact):
                raise _RustUnavailable(
                    "malformed_result: ok verdict contradicts facts")
            return
        if verdict in ("invalid_registry", "invalid_record"):
            return
        version_repr = _registry_prefix(fact)
        if verdict == "duplicate":
            # 重复 hash 须非 None (hash 仅合法 hex64 id 计算;
            # 两行 id 非法 hash=None 不得冒充重复), 且重复行
            # 此前各行单事实合格 (oracle 逐行校验后才判重)
            seen = {}
            dup_index = None
            for i, r in enumerate(rows):
                h = (r["fields"]["id"].get("hash")
                     if r.get("shape") == "dict" else None)
                if h is not None and h in seen:
                    dup_index = i
                    break
                if h is not None:
                    seen[h] = i
            if (version_repr is None or dup_index is None
                    or not _prev_rows_ok(rows, dup_index + 1,
                                         version_repr)):
                raise _RustUnavailable(
                    "malformed_result: duplicate verdict without "
                    "non-null dup id hash / valid prefix rows")
            return
        if verdict == "prompt_encode_error":
            # 目标行: 此前各行单事实合格, 本行键集/id/digest/
            # prompt 前缀合格且确有编码异常 (oracle 短路序)
            ok = False
            if version_repr is not None:
                expected = sorted(
                    _ROW_KEYS if version_repr == "2"
                    else _ROW_KEYS - {"repository"})
                for i, r in enumerate(rows):
                    if r.get("shape") != "dict":
                        continue
                    f = r["fields"]
                    prompt = f["prompt"]
                    if (sorted(r["keys"]) == expected
                            and _hex64_ok(f["id"])
                            and _hex64_ok(f["policyDigest"])
                            and prompt["isStr"]
                            and prompt["stripNonempty"]
                            and not prompt["hasNul"]
                            and prompt["encodeError"]
                            and _prev_rows_ok(rows, i, version_repr)):
                        ok = True
                        break
            if not ok:
                raise _RustUnavailable(
                    "malformed_result: encode verdict without "
                    "fact / valid prefix")
            return
        if verdict.startswith("state_unhashable:"):
            # 目标行: 此前各行单事实合格, 本行 state 此前
            # 字段单事实合格, 不可哈希类型与事实一致
            want_type = verdict.split(":", 1)[1]
            ok = False
            if version_repr is not None:
                expected = sorted(
                    _ROW_KEYS if version_repr == "2"
                    else _ROW_KEYS - {"repository"})
                for i, r in enumerate(rows):
                    if r.get("shape") != "dict":
                        continue
                    f = r["fields"]
                    prompt = f["prompt"]
                    if (sorted(r["keys"]) == expected
                            and _hex64_ok(f["id"])
                            and _hex64_ok(f["policyDigest"])
                            and prompt["isStr"]
                            and prompt["stripNonempty"]
                            and not prompt["hasNul"]
                            and not prompt["encodeError"]
                            and prompt["utf8Len"] <= 65536
                            and _enc_int_ge0(f["startAt"])
                            and _enc_is_int(f["intervalSeconds"], 60,
                                            MAX_INTERVAL)
                            and _enc_is_int(f["count"], 1, MAX_COUNT)
                            and _enc_safe_ge0(f["createdAt"])
                            and isinstance(f["enabled"], bool)
                            and _enc_int_ge0(f["nextSlot"])
                            and (f["inFlight"] is None
                                 or _enc_int_ge0(f["inFlight"]))
                            and _enc_is_int(f["attempts"], 0,
                                            len(RETRY_DELAYS))
                            and _enc_safe_ge0(f["retryAt"])
                            and f["state"].get("kind") == "unhashable"
                            and f["state"].get("type") == want_type
                            and _prev_rows_ok(rows, i, version_repr)):
                        ok = True
                        break
            if not ok:
                raise _RustUnavailable(
                    "malformed_result: unhashable verdict without "
                    "fact / valid prefix")
            return
        raise _RustUnavailable(
            f"malformed_result: unknown verdict {verdict!r}")

    try:
        verdict = _judge(org, {"kind": "validate_registry",
                               "registry": fact}, guard)
    except _RustUnavailable as exc:
        LAST_RUST_ERROR = str(exc)
        raise ScheduleError("schedule registry validation unavailable")
    LAST_RUST_ERROR = None
    if verdict == "ok":
        return
    if verdict == "invalid_registry":
        raise ScheduleError("invalid schedule registry")
    if verdict == "duplicate":
        raise ScheduleError("duplicate schedule identity")
    if verdict == "prompt_encode_error":
        # 在 oracle 短路点还原原 UnicodeEncodeError（首个编码
        # 异常 prompt；此前 row 若已非法 Rust 已先报 invalid）
        for row, row_fact in zip(value["schedules"], rows):
            if row_fact.get("shape") != "dict":
                continue
            fields = row_fact["fields"]
            if not (fields["id"]["allHex"] and fields["id"]["len"] == 64
                    and fields["policyDigest"]["allHex"]
                    and fields["policyDigest"]["len"] == 64
                    and fields["prompt"]["encodeError"]):
                continue
            row["prompt"].encode("utf-8")
        raise ScheduleError("invalid schedule record")
    if verdict.startswith("state_unhashable:"):
        raise TypeError(
            f"unhashable type: '{verdict.split(':', 1)[1]}'")
    raise ScheduleError("invalid schedule record")


def _read(path):
    path = Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return {"version": 2, "schedules": []}
    except OSError as exc:
        raise ScheduleError("schedule registry cannot be opened safely") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ScheduleError("private regular schedule registry required")
        if info.st_size > MAX_REGISTRY_BYTES:
            raise ScheduleError("schedule registry exceeds size limit")
        data = bytearray()
        while len(data) <= MAX_REGISTRY_BYTES:
            chunk = os.read(fd, min(65536, MAX_REGISTRY_BYTES + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_REGISTRY_BYTES:
            raise ScheduleError("schedule registry exceeds size limit")
        value = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ScheduleError("schedule registry is corrupt") from exc
    except OSError as exc:
        raise ScheduleError("schedule registry cannot be read safely") from exc
    finally:
        os.close(fd)
    _validate_registry(value)
    if value["version"] == 1:
        return {"version": 2, "schedules": [dict(row, repository=None) for row in value["schedules"]]}
    return value


@contextmanager
def _lock(path, *, nonblocking=False):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ScheduleError("private regular schedule lock required")
        with os.fdopen(fd, "a+") as stream:
            fd = -1
            fcntl.flock(stream, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            yield
    finally:
        if fd >= 0:
            os.close(fd)


def _write(path, value):
    _validate_registry(value)
    if value["version"] != 2:
        raise ScheduleError("schedule registry must be migrated before writing")
    path = Path(path)
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n"
    if len(data) > MAX_REGISTRY_BYTES:
        raise ScheduleError("schedule registry exceeds size limit")
    fd, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        dfd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def _policy_digest(policy):
    fixed = {key: policy[key] for key in ("config", "channel", "authorization")}
    if "context" in policy:
        fixed["context"] = policy["context"]
    raw = json.dumps(fixed, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _validate_intake(policy, now):
    if (not isinstance(policy, dict) or policy.get("source") != "mobile"
            or not isinstance(policy.get("config"), str) or not Path(policy["config"]).is_absolute()
            or not isinstance(policy.get("channel"), str) or not policy["channel"]
            or not isinstance(policy.get("authorization"), dict)):
        raise ScheduleError("current mobile intake policy required")
    expires = policy["authorization"].get("expiresAt")
    if not _safe_number(expires) or expires <= now:
        raise ScheduleError("mobile intake authorization expired")
    try:
        goal_intake.request(policy, "mobile", "schedule authorization validation", now)
    except Exception as exc:
        raise ScheduleError("mobile intake authorization is invalid") from exc
    return _policy_digest(policy)


def load_policy(policy_source, config_path, *, now=None):
    if isinstance(policy_source, dict):
        policy = policy_source
    else:
        source = Path(policy_source)
        if not source.is_absolute():
            raise ScheduleError("private mobile intake policy required")
        try:
            fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError as exc:
            raise ScheduleError("mobile intake policy unavailable") from exc
        except OSError as exc:
            raise ScheduleError("mobile intake policy cannot be opened safely") from exc
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                    or info.st_uid != os.geteuid() or info.st_size > MAX_POLICY_BYTES):
                raise ScheduleError("private regular mobile intake policy required")
            data = bytearray()
            while len(data) <= MAX_POLICY_BYTES:
                chunk = os.read(fd, min(65536, MAX_POLICY_BYTES + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            if len(data) > MAX_POLICY_BYTES:
                raise ScheduleError("mobile intake policy exceeds size limit")
        except OSError as exc:
            raise ScheduleError("mobile intake policy cannot be read safely") from exc
        finally:
            os.close(fd)
        try:
            policy = json.loads(data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ScheduleError("mobile intake policy is corrupt") from exc
    if (not isinstance(policy, dict) or policy.get("source") != "mobile"
            or policy.get("config") != str(Path(config_path).resolve())
            or not isinstance(policy.get("channel"), str) or not policy["channel"]
            or not isinstance(policy.get("authorization"), dict)):
        raise ScheduleError("intake config changed")
    config = goal_intake.wake.read_config(config_path)
    goal_intake.ChannelTasks(config["db"]).get_channel(policy["channel"])
    return policy


def policy_available(policy_source, config_path, *, now=None):
    current = time.time() if now is None else now
    try:
        _validate_intake(load_policy(policy_source, config_path), current)
        return True
    except Exception:
        return False


def _public(row, now):
    next_at = row["startAt"] + row["nextSlot"] * row["intervalSeconds"]
    return {"id": row["id"], "prompt": row["prompt"], "repository": row["repository"], "startAt": row["startAt"],
            "intervalSeconds": row["intervalSeconds"], "count": row["count"],
            "enabled": row["enabled"], "state": row["state"], "nextSlot": row["nextSlot"],
            "skippedSlots": row["skippedSlots"], "inProgress": row["inFlight"] is not None,
            "nextAt": next_at if row["enabled"] and row["nextSlot"] < row["count"] else None,
            "retryAt": row["retryAt"] or None, "createdAt": row["createdAt"],
            "lastProposalAt": row["lastProposalAt"]}


def list_schedules(path, *, now=None):
    current = time.time() if now is None else now
    with _lock(path):
        rows = _read(Path(path))["schedules"]
    return {"enabled": True, "schedules": [_public(row, current) for row in rows]}


def create(path, policy, *, prompt, start_at, interval_seconds, count, repository=None, now=None):
    current = time.time() if now is None else now
    policy_digest = _validate_intake(policy, current)
    auth = policy["authorization"]
    expires = auth.get("expiresAt")
    if (not isinstance(prompt, str) or not prompt.strip() or "\x00" in prompt
            or len(prompt.encode("utf-8")) > 65536
            or (repository is not None and (not isinstance(repository, str)
                                             or not REPOSITORY_PATTERN.fullmatch(repository)))
            or type(start_at) is not int
            or type(interval_seconds) is not int or not 60 <= interval_seconds <= MAX_INTERVAL
            or type(count) is not int or not 1 <= count <= MAX_COUNT
            or not _safe_number(expires) or start_at + (count - 1) * interval_seconds >= expires):
        raise ScheduleError("invalid or out-of-authorization schedule")
    identity = {"policyDigest": policy_digest, "prompt": prompt, "repository": repository, "startAt": start_at,
                "intervalSeconds": interval_seconds, "count": count}
    schedule_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        existing = next((row for row in registry["schedules"] if row["id"] == schedule_id), None)
        if existing is not None:
            return {"created": False, "schedule": _public(existing, current)}
        if start_at < current + 60:
            raise ScheduleError("schedule must start at least 60 seconds in the future")
        active = [row for row in registry["schedules"] if row["enabled"]]
        if len(active) >= MAX_ACTIVE or sum(row["count"] - row["nextSlot"] for row in active) + count > MAX_TOTAL_REMAINING:
            raise ScheduleError("active schedule capacity reached")
        row = {"id": schedule_id, "policyDigest": policy_digest, "prompt": prompt, "repository": repository,
               "startAt": start_at, "intervalSeconds": interval_seconds, "count": count,
               "createdAt": current, "enabled": True, "nextSlot": 0, "inFlight": None,
               "attempts": 0, "retryAt": 0, "state": "active", "skippedSlots": 0,
               "lastProposalAt": None}
        registry["schedules"].append(row)
        _write(path, registry)
    return {"created": True, "schedule": _public(row, current)}


def disable(path, schedule_id, *, now=None):
    current = time.time() if now is None else now
    if not isinstance(schedule_id, str) or len(schedule_id) != 64 or any(ch not in "0123456789abcdef" for ch in schedule_id):
        raise ScheduleError("invalid schedule id")
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None:
            raise ScheduleError("schedule not found")
        if row["enabled"]:
            row["enabled"] = False
            row["state"] = "disabled"
            _write(path, registry)
    return {"disabled": True, "schedule": _public(row, current)}


def pause(path, schedule_id, *, now=None):
    current = time.time() if now is None else now
    if not isinstance(schedule_id, str) or len(schedule_id) != 64 or any(ch not in "0123456789abcdef" for ch in schedule_id):
        raise ScheduleError("invalid schedule id")
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None:
            raise ScheduleError("schedule not found")
        if row["state"] == "paused":
            return {"paused": False, "schedule": _public(row, current)}
        if not row["enabled"]:
            raise ScheduleError("only an active schedule can be paused")
        if row["inFlight"] is not None:
            raise ScheduleError("wait for the claimed slot to finish before pausing")
        row["enabled"] = False
        row["state"] = "paused"
        row["retryAt"] = 0
        _write(path, registry)
    return {"paused": True, "schedule": _public(row, current)}


def resume(path, schedule_id, policy, *, now=None):
    current = time.time() if now is None else now
    policy_digest = _validate_intake(policy, current)
    if not isinstance(schedule_id, str) or len(schedule_id) != 64 or any(ch not in "0123456789abcdef" for ch in schedule_id):
        raise ScheduleError("invalid schedule id")
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None:
            raise ScheduleError("schedule not found")
        if row["state"] != "paused":
            raise ScheduleError("only a paused schedule can be resumed")
        if row["policyDigest"] != policy_digest:
            raise ScheduleError("schedule authorization changed")
        if row["inFlight"] is not None:
            raise ScheduleError("schedule has a claimed slot")
        if current >= row["startAt"] + row["count"] * row["intervalSeconds"]:
            row["skippedSlots"] += row["count"] - row["nextSlot"]
            row["nextSlot"] = row["count"]
            row["state"] = "completed"
            _write(path, registry)
            return {"resumed": False, "schedule": _public(row, current)}
        if current >= row["startAt"]:
            current_slot = int((current - row["startAt"]) // row["intervalSeconds"])
            row["skippedSlots"] += max(0, current_slot - row["nextSlot"])
            row["nextSlot"] = max(row["nextSlot"], current_slot)
        active = [item for item in registry["schedules"] if item["enabled"]]
        if (len(active) >= MAX_ACTIVE
                or sum(item["count"] - item["nextSlot"] for item in active)
                + row["count"] - row["nextSlot"] > MAX_TOTAL_REMAINING):
            raise ScheduleError("active schedule capacity reached")
        row["enabled"] = True
        row["state"] = "active"
        _write(path, registry)
    return {"resumed": True, "schedule": _public(row, current)}


def _update(path, schedule_id, slot, *, success=None, retry_at=None, terminal=None, now):
    path = Path(path)
    with _lock(path):
        registry = _read(path)
        row = next((item for item in registry["schedules"] if item["id"] == schedule_id), None)
        if row is None or row["inFlight"] != slot:
            return
        was_enabled = row["enabled"]
        row["inFlight"] = None
        row["retryAt"] = 0
        if success:
            row["nextSlot"] = max(row["nextSlot"], slot + 1)
            row["attempts"] = 0
            row["lastProposalAt"] = now
            if was_enabled:
                row["enabled"] = row["nextSlot"] < row["count"]
                row["state"] = "active" if row["enabled"] else "completed"
            else:
                row["state"] = "disabled"
        elif retry_at is not None:
            row["attempts"] += 1
            if row["attempts"] > len(RETRY_DELAYS):
                row["enabled"] = False
                row["state"] = "failed"
            else:
                row["retryAt"] = retry_at
                row["state"] = "resource_waiting"
                row["inFlight"] = slot
        else:
            row["enabled"] = False
            row["state"] = terminal or "failed"
        _write(path, registry)


def _stop_active(path, state):
    with _lock(path):
        registry = _read(Path(path))
        changed = False
        for row in registry["schedules"]:
            if row["enabled"] or row["inFlight"] is not None:
                row["enabled"] = False
                row["inFlight"] = None
                row["retryAt"] = 0
                row["state"] = state
                changed = True
        if changed:
            _write(path, registry)


def process_due(path, policy, *, now=None, process=None):
    """Run at most one due slot; missed slots are skipped, never burst-replayed."""
    current = time.time() if now is None else now
    path = Path(path)
    try:
        with _lock(path.with_name(path.name + ".worker"), nonblocking=True):
            try:
                digest = _validate_intake(policy, current)
            except ScheduleError:
                expires = policy.get("authorization", {}).get("expiresAt") if isinstance(policy, dict) else None
                state = "authorization_expired" if _safe_number(expires) and expires <= current else "authorization_changed"
                _stop_active(path, state)
                return True
            with _lock(path):
                registry = _read(path)
                claimed = None
                changed = False
                for row in registry["schedules"]:
                    if not row["enabled"] and row["inFlight"] is None:
                        continue
                    if row["policyDigest"] != digest:
                        row["enabled"] = False
                        row["inFlight"] = None
                        row["retryAt"] = 0
                        row["state"] = "authorization_changed"
                        changed = True
                        continue
                    if row["inFlight"] is not None:
                        if row["retryAt"] > current:
                            continue
                        claimed = dict(row)
                        break
                    if not row["enabled"]:
                        continue
                    if current < row["startAt"]:
                        continue
                    if current >= row["startAt"] + row["count"] * row["intervalSeconds"]:
                        row["enabled"] = False
                        row["skippedSlots"] += row["count"] - row["nextSlot"]
                        row["nextSlot"] = row["count"]
                        row["state"] = "completed"
                        changed = True
                        continue
                    slot = int((current - row["startAt"]) // row["intervalSeconds"])
                    if slot < row["nextSlot"]:
                        continue
                    row["skippedSlots"] += slot - row["nextSlot"]
                    row["inFlight"] = slot
                    row["retryAt"] = 0
                    row["state"] = "processing"
                    claimed = dict(row)
                    changed = True
                    break
                if changed:
                    _write(path, registry)
            if claimed is None:
                return False
            expires = policy["authorization"].get("expiresAt")
            if not _safe_number(expires) or expires <= current:
                _update(path, claimed["id"], claimed["inFlight"], terminal="authorization_expired", now=current)
                return True
            try:
                digest = _validate_intake(policy, current)
            except ScheduleError:
                _update(path, claimed["id"], claimed["inFlight"], terminal="authorization_changed", now=current)
                return True
            if digest != claimed["policyDigest"]:
                _update(path, claimed["id"], claimed["inFlight"], terminal="authorization_changed", now=current)
                return True
            slot = claimed["inFlight"]
            scheduled_policy = {"source": "schedule", "config": policy["config"], "channel": policy["channel"],
                                "authorization": dict(policy["authorization"]), "prompt": claimed["prompt"],
                                "start": claimed["startAt"], "intervalSeconds": claimed["intervalSeconds"],
                                "count": claimed["count"]}
            if claimed["repository"] is not None:
                scheduled_policy["repository"] = claimed["repository"]
            if "context" in policy:
                scheduled_policy["context"] = policy["context"]
            auth = scheduled_policy["authorization"]
            auth["requestId"] = "sched_" + claimed["id"][:50]
            auth["authorizationRef"] = "schedule-" + claimed["id"][:16]
            scheduled_at = claimed["startAt"] + slot * claimed["intervalSeconds"]
            runner = process or goal_intake.process
            try:
                result = runner(scheduled_policy, "plan", claimed["prompt"], now=scheduled_at)
                if result.get("state") == "proposal_ready":
                    _update(path, claimed["id"], slot, success=True, now=current)
                elif result.get("state") == "resource_waiting":
                    _update(path, claimed["id"], slot, retry_at=current + 60, now=current)
                else:
                    _update(path, claimed["id"], slot, terminal="failed", now=current)
            except Exception:
                attempts = claimed["attempts"] + 1
                if attempts > len(RETRY_DELAYS):
                    _update(path, claimed["id"], slot, terminal="failed", now=current)
                else:
                    _update(path, claimed["id"], slot,
                            retry_at=current + RETRY_DELAYS[attempts - 1], now=current)
            return True
    except BlockingIOError:
        return False


def _load_policy(policy_path, config_path):
    return load_policy(policy_path, config_path)


def serve(path, policy_path, config_path, stop, *, poll_seconds=5):
    """Poll active schedules while the local goal web server remains online."""
    while not stop.is_set():
        try:
            policy = _load_policy(policy_path, config_path)
        except Exception:
            try:
                _stop_active(path, "authorization_changed")
            except Exception:
                pass
        else:
            try:
                process_due(path, policy)
            except Exception:
                pass
        stop.wait(poll_seconds)
