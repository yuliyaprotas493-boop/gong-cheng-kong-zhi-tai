"""Shared, fail-closed filename policy for reviewed mobile artifacts.

判定单源为 Rust ``console-core artifact-check --stdin``
(backend/core-rust/src/artifact.rs): 策略 schema/取值/必需格式校验与
valid_attachment_name 判定都在 Rust; 本模块只做事实提取 (读
shared/orca-artifact-policy.json 并 json 解析、组装待判文件名、
非字符串按原 isinstance 口径直接判 False) 与结果组装。

fail-closed: 二进制缺失/超时/畸形/退出码异常时导入期抛 RuntimeError
(与原策略不可用同口径), 导入后判定一律 False 并记 LAST_RUST_ERROR,
绝不回落 Python 造绿。回滚只许显式 ARTIFACT_RUST_CHECK=0: 纯 Python
判定, 与 Rust 共读同一冻结码点表 shared/orca-artifact-word-
ranges.json (Python 3.12 re \\w / Unicode 15.0 一次冻结, 高端
审查 F4), 文件名判定等价、不依赖运行时 Unicode 分类, 仍以
ENGINE="python" + DEGRADED=True 明标降级, 只许限时应急, 恢复后
立即切回 (先 cargo build --release)。
全量矩阵 scripts/matrix-artifact-policy.py (任意 Python 版本
应 exit 0, CI 跑 --quick)。
"""
from __future__ import annotations

from bisect import bisect_right
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

_SHARED_DIR = Path(__file__).resolve().parents[2] / "shared"
_POLICY_PATH = _SHARED_DIR / "orca-artifact-policy.json"
_WORD_RANGES_PATH = _SHARED_DIR / "orca-artifact-word-ranges.json"
_EXTENSION = re.compile(r"[a-z0-9]{1,16}")
# 冻结 \\w 码点表锚 (高端审查 F4): 与 Rust artifact.rs 同表同锚,
# 改表须同步两侧计数/sha 并重跑矩阵全量, 不得按运行时 Unicode 重生成。
_WORD_RANGE_COUNT = 748
_WORD_CODEPOINT_COUNT = 137936
_WORD_RANGES_SHA256 = \
    "a728abc1b5f2758b2f3a6752d45165a9811a79fffca46917026826fa77fecb10"
_REQUIRED_KEYS = {"attachmentExtensions", "textPreviewExtensions"}
ARTIFACT_RUST_TIMEOUT_SEC = 2
LAST_RUST_ERROR = None


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return (Path(__file__).resolve().parents[1] / "core-rust" / "target"
            / "release" / "console-core")


def _load_policy():
    """事实提取: 只读文件+解析 JSON, 不做策略判定。"""
    try:
        return json.loads(_POLICY_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("artifact extension policy is unavailable") from exc


def _load_word_ranges():
    """冻结 \\w 码点白名单: 严格校验, 缺失/损坏/锚不符导入期抛错
    fail-closed, 绝不回落运行时 re \\w (版本差分叉, 高端审查 F4)。"""
    try:
        doc = json.loads(_WORD_RANGES_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("artifact word ranges are unavailable") from exc
    ranges = doc.get("ranges") if isinstance(doc, dict) else None
    ok = (
        isinstance(doc, dict)
        and set(doc) == {"format", "source", "unicodeVersion", "rangeCount",
                         "codepointCount", "rangesSha256", "ranges"}
        and doc["format"] == "orca-artifact-word-ranges/v1"
        and doc["unicodeVersion"] == "15.0.0"
        and doc["rangeCount"] == _WORD_RANGE_COUNT
        and doc["codepointCount"] == _WORD_CODEPOINT_COUNT
        and doc["rangesSha256"] == _WORD_RANGES_SHA256
        and isinstance(ranges, list)
        and len(ranges) == _WORD_RANGE_COUNT
        and all(isinstance(r, list) and len(r) == 2
                and all(type(v) is int for v in r)
                and 0 <= r[0] <= r[1] <= 0x10FFFF
                and not (r[0] <= 0xDFFF and r[1] >= 0xD800)
                for r in ranges)
        and all(ranges[i][0] > ranges[i - 1][1] + 1
                for i in range(1, len(ranges)))
        and sum(hi - lo + 1 for lo, hi in ranges) == _WORD_CODEPOINT_COUNT
        and hashlib.sha256(json.dumps(
            ranges, separators=(",", ":")).encode()).hexdigest()
        == _WORD_RANGES_SHA256
    )
    if not ok:
        raise RuntimeError("artifact word ranges are invalid")
    return tuple((lo, hi) for lo, hi in ranges)


_WORD_RANGES = _load_word_ranges()
_WORD_STARTS = tuple(lo for lo, _ in _WORD_RANGES)


def _is_word_char(char):
    cp = ord(char)
    idx = bisect_right(_WORD_STARTS, cp) - 1
    return idx >= 0 and cp <= _WORD_RANGES[idx][1]


def _validate_policy_python(policy):
    """Python 原策略校验, 仅供 ARTIFACT_RUST_CHECK=0 回滚与矩阵对照。"""
    if not isinstance(policy, dict) or set(policy) != _REQUIRED_KEYS:
        raise RuntimeError("artifact extension policy has an invalid schema")
    normalized = {}
    for key in _REQUIRED_KEYS:
        values = policy[key]
        if (not isinstance(values, list) or not values
                or any(not isinstance(value, str) or not _EXTENSION.fullmatch(value) for value in values)
                or len(values) != len(set(values))):
            raise RuntimeError("artifact extension policy contains invalid values")
        normalized[key] = frozenset(values)
    attachments = normalized["attachmentExtensions"]
    previews = normalized["textPreviewExtensions"]
    if (not previews <= attachments
            or not {"pdf", "png", "jpg", "jpeg", "md", "txt"} <= attachments
            or not {"md", "txt"} <= previews):
        raise RuntimeError("artifact extension policy violates required formats")
    return normalized


def _valid_python(name, attachments):
    """Python 文件名判定, 仅供回滚与矩阵对照: 茎部 1-80 字符,
    每字为 '-' 或冻结表 \\w 码点; 恰一个点; 扩展名 1-16 ASCII
    字母数字, 小写后须在 attachments 内。与 Rust 同表等价。"""
    if not isinstance(name, str):
        return False
    parts = name.split(".")
    if len(parts) != 2:
        return False
    stem, ext = parts
    if not 1 <= len(stem) <= 80:
        return False
    if not all(char == "-" or _is_word_char(char) for char in stem):
        return False
    if not 1 <= len(ext) <= 16 or not ext.isascii() or not ext.isalnum():
        return False
    return ext.lower() in attachments


def _run_rust(policy, names):
    """返回判定 dict; 策略不合法抛 RuntimeError(原错误串);
    Rust 不可用返回 (None, 错误明标)。"""
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary_missing_or_not_executable: {binp}"
    try:
        proc = subprocess.run(
            [str(binp), "artifact-check", "--stdin"],
            input=json.dumps({"policy": policy, "names": names},
                             ensure_ascii=False),
            capture_output=True, text=True,
            timeout=ARTIFACT_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return None, f"timeout_{ARTIFACT_RUST_TIMEOUT_SEC}s"
    except (OSError, UnicodeEncodeError) as exc:
        return None, f"spawn_error: {exc}"
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        return None, f"malformed_output: {(proc.stdout or '').strip()[:200]}"
    if proc.returncode == 1 and isinstance(doc, dict) \
            and doc.get("code") == "policy-invalid" \
            and isinstance(doc.get("error"), str):
        raise RuntimeError(doc["error"])
    if proc.returncode != 0 or not isinstance(doc, dict) \
            or doc.get("ok") is not True \
            or not isinstance(doc.get("attachmentExtensions"), list) \
            or not isinstance(doc.get("textPreviewExtensions"), list) \
            or not isinstance(doc.get("valid"), list) \
            or len(doc["valid"]) != len(names) \
            or any(type(v) is not bool for v in doc["valid"]):
        return None, (f"rc={proc.returncode}: "
                      f"{(proc.stderr or '').strip()[:200]} {str(doc)[:200]}")
    return doc, None


_POLICY_RAW = _load_policy()
if os.environ.get("ARTIFACT_RUST_CHECK", "").strip() == "0":
    ENGINE = "python"
    DEGRADED = True
    _POLICY = _validate_policy_python(_POLICY_RAW)
else:
    ENGINE = "rust"
    DEGRADED = False
    _doc, _err = _run_rust(_POLICY_RAW, [])
    if _err:
        raise RuntimeError(
            "artifact extension policy is unavailable: Rust artifact-check "
            f"单判定不可用 fail-closed ({_err}); 回滚法 "
            "ARTIFACT_RUST_CHECK=0 纯Python等价共享表回滚明标降级, 只许限时应急")
    _POLICY = {
        "attachmentExtensions": frozenset(_doc["attachmentExtensions"]),
        "textPreviewExtensions": frozenset(_doc["textPreviewExtensions"]),
    }
ATTACHMENT_EXTENSIONS = _POLICY["attachmentExtensions"]
TEXT_PREVIEW_EXTENSIONS = _POLICY["textPreviewExtensions"]


def valid_attachment_names(names):
    """批量判定 (一次 Rust 调用); 非字符串逐项 False;
    Rust 不可用整批 False (fail-closed), 不回落 Python。"""
    global LAST_RUST_ERROR
    names = list(names)
    if DEGRADED:
        return [_valid_python(name, ATTACHMENT_EXTENSIONS) for name in names]
    # 事实过滤: 非字符串与含孤代理字符的名字原判定恒 False
    # (孤代理不在冻结表内且非 ASCII 扩展名字符), 不送子进程免编码毒化整批。
    send = [i for i, name in enumerate(names)
            if isinstance(name, str)
            and not any(0xD800 <= ord(c) <= 0xDFFF for c in name)]
    out = [False] * len(names)
    if not send:
        return out
    doc, err = _run_rust(_POLICY_RAW, [names[i] for i in send])
    if err:
        LAST_RUST_ERROR = err
        return out
    LAST_RUST_ERROR = None
    for i, verdict in zip(send, doc["valid"]):
        out[i] = verdict
    return out


def valid_attachment_name(name):
    """Accept only a basename with an explicitly approved, case-insensitive extension."""
    if not isinstance(name, str):
        return False
    return valid_attachment_names([name])[0]
