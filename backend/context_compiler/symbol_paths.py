"""Validate explicit paths before scanning and reject symlinks during reads."""
from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

if __package__:
    from .symbol_extractors import SUPPORTED_EXTS
else:
    from symbol_extractors import SUPPORTED_EXTS

SKIP_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", "target", "dist", "build", ".venv", "venv",
})


class PathBoundaryError(ValueError):
    """Raised when include_subdirs/focus_files escape (or could escape) the repo root."""


_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _normalize_repo_rel(value: str, *, kind: str) -> str:
    """Normalize a caller-supplied repo-relative path or raise PathBoundaryError.

    Rejects: empty, absolute (POSIX ``/x``, Windows ``C:\\x`` / ``\\\\share``),
    and ANY ``..`` component (even one that would stay inside -- explicit is
    safer than clever). Collapses ``.`` and duplicate separators, converts
    backslashes. ``"."`` normalizes to ``""`` meaning the root itself.
    """
    if not isinstance(value, str) or not value.strip():
        raise PathBoundaryError(f"{kind} entry must be a non-empty repo-relative path, got {value!r}")
    raw = value.strip()
    if raw.startswith(("/", "\\")) or _WINDOWS_DRIVE_RE.match(raw):
        raise PathBoundaryError(f"{kind} entry must be repo-relative, not absolute: {value!r}")
    parts = [p for p in raw.replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise PathBoundaryError(f"{kind} entry must not contain '..': {value!r}")
    return PurePosixPath(*parts).as_posix() if parts else ""


def _validate_explicit_path(root: Path, rel: str, *, kind: str, original: str) -> Path:
    """Validate a caller-named path and return its *lexical* (unresolved) path.

    The lexical path is returned on purpose: resolving first would erase a
    symlink's identity, so an in-repo link would be scanned/read as its
    target. Instead, every component below ``root`` is checked with
    ``is_symlink()`` (which also catches broken links) *before* any
    resolution, and any symlink component -- final or intermediate, pointing
    inside or outside the repo -- is rejected by name. The resolve-inside
    check remains as belt-and-braces for non-symlink escapes. A path that
    simply does not exist (and crosses no symlink) is allowed through; the
    caller treats an absent include as an explicit no-op, as before.
    """
    candidate = root / rel if rel else root
    if rel:
        current = root
        walked: list[str] = []
        for part in PurePosixPath(rel).parts:
            current = current / part
            walked.append(part)
            if current.is_symlink():
                raise PathBoundaryError(
                    f"{kind} entry {original!r} traverses symlink "
                    f"{PurePosixPath(*walked).as_posix()!r}; symlinks are never "
                    "followed or read, wherever they point -- name the real "
                    "path explicitly if it is inside the repo"
                )
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise PathBoundaryError(
            f"{kind} entry {original!r} resolves outside the repo root (escape rejected)"
        )
    return candidate


def _read_bytes_nofollow(p: Path) -> bytes:
    """Read a regular file without following a final-component symlink.

    Scanning already excludes symlinks; O_NOFOLLOW closes the swap race
    between the scan check and the read (ELOOP if swapped). Platforms
    without O_NOFOLLOW fall back to a plain read.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(p, flags)
    with os.fdopen(fd, "rb") as fh:
        return fh.read()


def validate_paths(
    root: Path, include_subdirs: list[str] | None, focus_files: list[str] | None
) -> tuple[list[Path], list[str]]:
    scan_roots: list[Path] = []
    if include_subdirs:
        seen_roots: set[Path] = set()
        for sub in include_subdirs:
            rel = _normalize_repo_rel(sub, kind="include_subdirs")
            # Lexical path, NOT resolved: a symlink component is rejected
            # inside the validator, so the scan root keeps its own identity.
            candidate = _validate_explicit_path(root, rel, kind="include_subdirs", original=sub)
            if candidate not in seen_roots:
                seen_roots.add(candidate)
                scan_roots.append(candidate)
    else:
        scan_roots = [root]

    focus_rels: list[str] = []
    for f in focus_files or []:
        rel = _normalize_repo_rel(f, kind="focus_files")
        if not rel:
            raise PathBoundaryError(f"focus_files entry must name a file, got {f!r}")
        _validate_explicit_path(root, rel, kind="focus_files", original=f)
        focus_rels.append(rel)
    return scan_roots, focus_rels


def scan_files(root: Path, scan_roots: list[Path], skipped_symlinks: list[str]) -> list[Path]:
    files: list[Path] = []
    seen_files: set[Path] = set()
    for sr in scan_roots:
        if not sr.exists():
            continue  # inside-root but absent: explicit no-op, as before
        if sr.is_file():
            candidates = [sr]
        else:
            candidates = []
            for dirpath, dirnames, filenames in os.walk(sr, followlinks=False):
                kept_dirs = []
                for d in sorted(dirnames):
                    dp = Path(dirpath) / d
                    if dp.is_symlink():
                        # Listed even if the name is also a skip-dir name:
                        # a skipped link must never be silent.
                        skipped_symlinks.append(dp.relative_to(root).as_posix())
                        continue
                    if d in SKIP_DIRS:
                        continue
                    kept_dirs.append(d)
                dirnames[:] = kept_dirs
                for fn in sorted(filenames):
                    candidates.append(Path(dirpath) / fn)
        for p in candidates:
            if p.is_symlink():
                # Never read through a symlink, wherever it points.
                # Checked before the extension filter so every discovered
                # link (incl. broken / unsupported-ext) is listed.
                try:
                    skipped_symlinks.append(p.relative_to(root).as_posix())
                except ValueError:
                    skipped_symlinks.append(p.name)
                continue
            if p.suffix.lower() not in SUPPORTED_EXTS:
                continue
            resolved = p.resolve()
            if resolved != root and root not in resolved.parents:
                continue  # belt-and-braces; symlinks already excluded
            if resolved in seen_files:
                continue
            seen_files.add(resolved)
            files.append(resolved)
    return files
