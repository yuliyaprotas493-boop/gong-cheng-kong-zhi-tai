"""Shared, fail-closed filename policy for reviewed mobile artifacts.

判定单源为 Rust ``console-core artifact-check --stdin``
(backend/core-rust/src/artifact.rs): 策略 schema/取值/必需格式校验与
valid_attachment_name 判定都在 Rust; 本模块只做事实提取 (读
shared/orca-artifact-policy.json 并 json 解析、组装待判文件名、
非字符串按原 isinstance 口径直接判 False) 与结果组装。

fail-closed: 二进制缺失/超时/畸形/退出码异常时导入期抛 RuntimeError
(与原策略不可用同口径), 导入后判定一律 False 并记 LAST_RUST_ERROR,
绝不回落 Python 造绿。回滚只许显式 ARTIFACT_RUST_CHECK=0: 纯 Python
原判定, 降级运行非等价, ENGINE="python" + DEGRADED=True 明标,
只许限时应急, 恢复后立即切回 (先 cargo build --release)。
全量矩阵 scripts/matrix-artifact-policy.py (锚 Python 3.12 /
Unicode 15.0, 升级 Python 或 Rust 必重跑全量, CI 跑 --quick)。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

_POLICY_PATH = Path(__file__).resolve().parents[2] / "shared" / "orca-artifact-policy.json"
_EXTENSION = re.compile(r"[a-z0-9]{1,16}")
_FILENAME = re.compile(r"[\w-]{1,80}\.([A-Za-z0-9]{1,16})")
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
    """Python 原文件名判定, 仅供回滚与矩阵对照。"""
    if not isinstance(name, str):
        return False
    match = _FILENAME.fullmatch(name)
    return bool(match and match.group(1).lower() in attachments)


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
            "ARTIFACT_RUST_CHECK=0 纯Python降级非等价, 只许限时应急")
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
    # (孤代理非 \w 且非 ASCII 扩展名字符), 不送子进程免编码毒化整批。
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
