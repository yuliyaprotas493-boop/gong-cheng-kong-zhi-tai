"""Validate local branch names consistently at enqueue and recovery time."""
from __future__ import annotations

import re

# git check-ref-format rules, reimplemented so enqueue can validate without a repo.
_FORBIDDEN_CHARS = set(" ~^:?*[\\")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class InvalidBranchError(ValueError):
    """Raised when a branch name is not a safe, valid local branch name."""


def validate_branch_name(branch: str) -> str:
    """Return the normalised short branch name, or raise InvalidBranchError.

    Accepts ``feat-x`` and ``refs/heads/feat-x`` (normalised to ``feat-x``).
    Rejects anything Git could read as an option or a non-branch ref:
    leading ``-``, other ``refs/...`` namespaces, ``..``, ``@{``, whitespace /
    control characters, and every other ``git check-ref-format`` violation.
    The raw input is never stripped: ``" feat-x "`` is rejected, not silently
    renamed to ``feat-x`` (a branch the caller did not name).
    """
    if not isinstance(branch, str):
        raise InvalidBranchError(f"branch must be str, got {type(branch).__name__}")
    if any(c.isspace() for c in branch):
        raise InvalidBranchError(f"branch name contains whitespace: {branch!r}")
    name = branch
    if name.startswith("refs/heads/"):
        name = name[len("refs/heads/"):]
    elif name.startswith("refs/") or name == "HEAD":
        raise InvalidBranchError(f"not a local branch ref: {branch!r}")
    if not name:
        raise InvalidBranchError("branch name is empty")
    if name.startswith("-"):
        raise InvalidBranchError(f"branch name must not start with '-': {branch!r}")
    if _CONTROL_RE.search(name) or any(c in _FORBIDDEN_CHARS for c in name):
        raise InvalidBranchError(f"branch name contains forbidden characters: {branch!r}")
    if ".." in name or "@{" in name or name == "@":
        raise InvalidBranchError(f"invalid branch name: {branch!r}")
    if name.startswith("/") or name.endswith("/") or "//" in name:
        raise InvalidBranchError(f"invalid branch name: {branch!r}")
    if name.endswith(".lock") or name.endswith("."):
        raise InvalidBranchError(f"invalid branch name: {branch!r}")
    for component in name.split("/"):
        if not component or component.startswith(".") or component.endswith(".lock"):
            raise InvalidBranchError(f"invalid branch name component: {branch!r}")
    return name
