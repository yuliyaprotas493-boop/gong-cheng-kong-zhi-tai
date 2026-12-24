"""Deterministic canonical JSON, content addressing and secret-shape scan.

第 5 路（记忆、验证与连续性）公共底座，纯标准库。

- canonical_bytes: 键排序、无空白、UTF-8、拒绝 NaN/Inf、拒绝浮点数
  （浮点在不同语言间 repr 不一致，金额一律用整数微单位），因此同一
  逻辑对象在任何进程、任何模型宿主里得到逐字节相同的编码。
- digest: sha256(canonical_bytes)。
- find_secret_shapes: 胶囊/简报落盘前扫描疑似凭据，命中即拒绝写入。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

SCHEMA_VERSION = 1


class CanonicalError(ValueError):
    pass


def _check(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        if abs(value) > 2**63 - 1:
            raise CanonicalError(f"integer out of 64-bit range at {path}")
        return
    if isinstance(value, float):
        raise CanonicalError(f"float not allowed in canonical data at {path}")
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise CanonicalError(f"non-string key at {path}")
            _check(v, f"{path}.{k}")
        return
    if isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _check(v, f"{path}[{i}]")
        return
    raise CanonicalError(f"unsupported type {type(value).__name__} at {path}")


def canonical_bytes(value: Any) -> bytes:
    _check(value)
    if isinstance(value, tuple):
        value = list(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# 凭据形状：常见前缀 + 键值式赋值。宁可误拒，不可把密钥写进胶囊。
_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|access[_-]?token|token)\b\s*[:=]\s*['\"]?[A-Za-z0-9_\-\./+]{8,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-\.]{16,}"),
]


def find_secret_shapes(value: Any) -> list[str]:
    """Return JSON paths whose string content looks like a credential."""
    hits: list[str] = []

    def walk(v: Any, path: str) -> None:
        if isinstance(v, str):
            if any(p.search(v) for p in _SECRET_PATTERNS):
                hits.append(path)
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, f"{path}.{k}")
        elif isinstance(v, (list, tuple)):
            for i, x in enumerate(v):
                walk(x, f"{path}[{i}]")

    walk(value, "$")
    return hits
