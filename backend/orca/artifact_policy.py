"""Shared, fail-closed filename policy for reviewed mobile artifacts."""
from __future__ import annotations

import json
from pathlib import Path
import re

_POLICY_PATH = Path(__file__).resolve().parents[2] / "shared" / "orca-artifact-policy.json"
_EXTENSION = re.compile(r"[a-z0-9]{1,16}")
_FILENAME = re.compile(r"[\w-]{1,80}\.([A-Za-z0-9]{1,16})")
_REQUIRED_KEYS = {"attachmentExtensions", "textPreviewExtensions"}


def _read_policy():
    try:
        policy = json.loads(_POLICY_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("artifact extension policy is unavailable") from exc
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


_POLICY = _read_policy()
ATTACHMENT_EXTENSIONS = _POLICY["attachmentExtensions"]
TEXT_PREVIEW_EXTENSIONS = _POLICY["textPreviewExtensions"]


def valid_attachment_name(name):
    """Accept only a basename with an explicitly approved, case-insensitive extension."""
    if not isinstance(name, str):
        return False
    match = _FILENAME.fullmatch(name)
    return bool(match and match.group(1).lower() in ATTACHMENT_EXTENSIONS)
