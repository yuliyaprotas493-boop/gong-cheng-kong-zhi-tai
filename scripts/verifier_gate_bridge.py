#!/usr/bin/env python3
"""Consumer bridge connecting gate-complete.py -> trusted_verifier.py (Cutover 3).

Fail-closed production verification:
- Refuses missing, symlinked, or repo-escaping verdict paths.
- Delegates acceptance to trusted_verifier.receipt_acceptable(..., production=production),
  so production mode rejects unsigned_dev_only, missing VERIFIER_HMAC_KEY, tampered HMAC,
  or any non-PASS verdict.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import trusted_verifier  # noqa: E402


def verify_trusted_receipt_file(
    root: Path,
    rel_path: object,
    *,
    production: bool = True,
    hmac_key: str | None = None,
) -> list[str]:
    """Validate a trusted_verifier verdict JSON file inside `root`. Returns error list."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return ["缺少独立验证器回执路径（verifier_receipt），生产模式拒绝口头放行"]

    root_res = root.resolve()
    raw_p = Path(rel_path)
    target = raw_p if raw_p.is_absolute() else (root_res / raw_p)

    # Refuse symlinked target or any symlink parent inside root
    probe = target
    while True:
        if probe.is_symlink():
            return [f"拒绝软链接独立验证器回执：{rel_path}"]
        if probe == root_res or probe.parent == probe:
            break
        probe = probe.parent
    try:
        resolved = target.resolve()
        resolved.relative_to(root_res)
    except ValueError:
        return [f"拒绝仓库外独立验证器回执路径：{rel_path}"]

    if not resolved.is_file():
        return [f"独立验证器回执文件不存在：{rel_path}"]

    try:
        receipt = json.loads(resolved.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"独立验证器回执 JSON 解析失败（{type(exc).__name__}）：{rel_path}"]

    if not isinstance(receipt, dict) or receipt.get("schema") != "trusted-verifier/v1":
        return [f"独立验证器回执 schema 无效（需 trusted-verifier/v1）：{rel_path}"]

    sg = receipt.get("structural_gate")
    if not isinstance(sg, dict) or sg.get("ok") is not True:
        return [f"独立验证器结构门禁未通过：{rel_path}"]

    key = hmac_key if hmac_key is not None else (os.environ.get("VERIFIER_HMAC_KEY") or None)
    if production and not key:
        return ["生产模式缺少 VERIFIER_HMAC_KEY 环境变量，拒绝未验签的独立验证器回执"]

    if not trusted_verifier.receipt_acceptable(receipt, hmac_key=key, production=production):
        mode = receipt.get("signature_mode")
        status = receipt.get("status")
        return [
            f"独立验证器回执未通过生产验签（status={status!r}, signature_mode={mode!r}）：{rel_path}"
        ]
    return []
