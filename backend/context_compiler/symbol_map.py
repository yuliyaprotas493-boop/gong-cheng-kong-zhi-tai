#!/usr/bin/env python3
"""Zero-dependency AST/structural symbol map compiler with PageRank & SQLite cache.

Distills Aider (PageRank + binary-search token budget) + symbolgraph (SQLite Merkle/SHA-256
cache) with a mandatory 4KB small-file bypass gate (prevents tiny-file token inflation).

Budget contract (rework 2026-12-21, review step2-复审2):
- The returned ``map_text`` NEVER exceeds ``token_budget`` under ``estimate_tokens``
  (a heuristic estimator, not a model tokenizer -- see its docstring).
- A raw (small-file bypass) block that alone exceeds the budget is downgraded to
  symbol signatures; if that still exceeds, it is truncated with an explicit
  marker. Downgraded/truncated files are named in the result, never silent.
- ``token_budget == 0`` with files present, a negative budget, or a budget too
  small to hold even one truncated header raises :class:`BudgetExceededError`
  (budget 0 with an empty repo returns an empty map). No silent empty map.

Path contract:
- ``include_subdirs`` / ``focus_files`` must be repo-relative. Absolute paths
  (POSIX or Windows-drive) and any ``..`` component are rejected with
  :class:`PathBoundaryError`.
- Symlinks are never followed or read, wherever they point: an explicit
  ``include_subdirs`` / ``focus_files`` path whose final component *or any
  intermediate component* is a symlink (in-repo target, outside target, or
  broken) is rejected with :class:`PathBoundaryError` naming the link -- it
  is never silently resolved to its target and scanned under the target's
  identity. During scanning, discovered symlinked dirs/files are skipped
  and listed in ``skipped_symlinks``. Nothing outside the root is ever read.

Cache contract:
- Cache key is (rel_path, config_key) where config_key fingerprints every
  result-affecting setting (``small_file_bytes``, extractor version); the
  source SHA-256 must also match. Same file under a different threshold can
  never reuse a stale mode/summary.
- A legacy (pre-config_key) cache table is dropped and rebuilt: the cache is
  disposable by design. A corrupt cache file/row is recovered the same way
  and counted in ``cache_corrupt_recovered`` instead of crashing the compile.
"""
from __future__ import annotations

import ast
import errno
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path, PurePosixPath
from typing import Any

SMALL_FILE_BYTES = 4096
EXTRACTOR_VERSION = 2
SUPPORTED_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".mjs", ".rs"})
SKIP_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", "target", "dist", "build", ".venv", "venv",
})

_TS_SYM_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function\s+(\w+)\s*\([^)]*\)|class\s+(\w+)|interface\s+(\w+)|type\s+(\w+)\s*=|"
    r"const\s+(\w+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"
)
_TS_IMP_RE = re.compile(r"""(?:import|export)\s+[^'"]*?from\s+['"]([^'"]+)['"]""")

_RS_SYM_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?"
    r"(?:fn\s+(\w+)\s*(?:<[^>]*>)?\s*\([^)]*\)|struct\s+(\w+)|enum\s+(\w+)|trait\s+(\w+)|impl(?:<[^>]*>)?\s+([A-Za-z0-9_:]+))"
)
_RS_USE_RE = re.compile(r"^\s*(?:pub\s+)?(?:use|mod)\s+([A-Za-z0-9_:]+)")

CACHE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS symbol_cache (
    rel_path TEXT NOT NULL,
    config_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    mode TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    refs_json TEXT NOT NULL,
    PRIMARY KEY (rel_path, config_key)
);
"""
_CACHE_COLUMNS = ["rel_path", "config_key", "sha256", "byte_size", "mode", "summary_text", "refs_json"]


class BudgetExceededError(ValueError):
    """Raised when token_budget cannot hold any usable map (0 / too small).

    Identifiable on purpose: callers must not mistake this for a successful
    empty compile. Carries the offending budget and scanned-file count.
    """

    def __init__(self, message: str, *, token_budget: int, total_scanned_files: int) -> None:
        super().__init__(message)
        self.token_budget = token_budget
        self.total_scanned_files = total_scanned_files


class PathBoundaryError(ValueError):
    """Raised when include_subdirs/focus_files escape (or could escape) the repo root."""


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 chars/token ASCII, ~1.5 CJK).

    HEURISTIC ONLY: it does not guarantee any specific model's token count.
    Production callers must calibrate against the real tokenizer; budget
    enforcement in this module is exact only w.r.t. this estimator.
    """
    if not text:
        return 0
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    non_ascii = len(text) - ascii_chars
    return max(1, (ascii_chars + 3) // 4 + int(non_ascii * 0.7))


def _config_key(small_file_bytes: int) -> str:
    payload = json.dumps(
        {"extractor_version": EXTRACTOR_VERSION, "small_file_bytes": small_file_bytes},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _connect_cache(p: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    # Probe: a non-SQLite/corrupt file raises DatabaseError here, not later.
    conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(symbol_cache)").fetchall()]
    if cols and cols != _CACHE_COLUMNS:
        # Legacy schema (no config_key): cached rows were keyed without the
        # config, so they are untrustworthy. Cache is disposable -> rebuild.
        conn.execute("DROP TABLE symbol_cache")
    conn.executescript(CACHE_SCHEMA_SQL)
    return conn


def _open_cache(db_path: str | Path) -> tuple[sqlite3.Connection, bool]:
    """Open cache; on corruption quarantine the bad file and start fresh.

    Returns (conn, recovered). Recovery is safe because every row is
    re-derivable from source + SHA; pins (prefix_freezer) do NOT do this.
    """
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        return _connect_cache(p), False
    except sqlite3.DatabaseError:
        quarantine = p.with_name(p.name + ".corrupt")
        n = 1
        while quarantine.exists():
            n += 1
            quarantine = p.with_name(f"{p.name}.corrupt{n}")
        for suffix in ("", "-wal", "-shm"):
            side = Path(str(p) + suffix)
            if side.exists():
                side.replace(Path(str(quarantine) + suffix))
        return _connect_cache(p), True


def _extract_python(text: str) -> tuple[list[str], list[str]]:
    sigs: list[str] = []
    refs: list[str] = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        for ln in text.splitlines():
            s = ln.strip()
            if s.startswith(("def ", "async def ", "class ")):
                sigs.append(s.rstrip(":"))
        return sigs, refs

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                refs.append(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                refs.append(node.module.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            sigs.append(f"{prefix} {node.name}({', '.join(args)})")
        elif isinstance(node, ast.ClassDef):
            methods = [
                f"{n.name}({', '.join(a.arg for a in n.args.args)})"
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("__")
            ]
            tail = f" :: {', '.join(methods[:8])}" if methods else ""
            sigs.append(f"class {node.name}{tail}")
    return sigs, refs


def _extract_ts_js(text: str) -> tuple[list[str], list[str]]:
    sigs: list[str] = []
    refs: list[str] = []
    for ln in text.splitlines():
        m = _TS_SYM_RE.match(ln)
        if m:
            sigs.append(ln.strip().rstrip("{").strip()[:120])
        for imp in _TS_IMP_RE.findall(ln):
            refs.append(Path(imp).stem)
    return sigs, refs


def _extract_rust(text: str) -> tuple[list[str], list[str]]:
    sigs: list[str] = []
    refs: list[str] = []
    for ln in text.splitlines():
        m = _RS_SYM_RE.match(ln)
        if m:
            sigs.append(ln.strip().rstrip("{").strip()[:120])
        um = _RS_USE_RE.match(ln)
        if um:
            parts = [p for p in um.group(1).split("::") if p not in ("crate", "super", "self")]
            if parts:
                refs.append(parts[0])
    return sigs, refs


def extract_file_symbols(
    rel_path: str,
    raw_bytes: bytes,
    *,
    small_file_bytes: int = SMALL_FILE_BYTES,
) -> dict[str, Any]:
    """Extract either raw text (<= small_file_bytes) or compact symbol signatures.

    ``small_file_bytes=0`` disables the raw bypass entirely. Negative values
    are rejected (internal downgrade passes 0 on a non-empty body instead).
    """
    if small_file_bytes < 0:
        raise ValueError("small_file_bytes must be >= 0")
    sha = hashlib.sha256(raw_bytes).hexdigest()
    text = raw_bytes.decode("utf-8", errors="replace")
    ext = Path(rel_path).suffix.lower()

    if raw_bytes and len(raw_bytes) <= small_file_bytes:
        _, refs = _extract_python(text) if ext == ".py" else (_extract_ts_js(text) if ext in (".ts", ".tsx", ".js", ".mjs") else _extract_rust(text))
        block = f"=== {rel_path} [raw {len(raw_bytes)}B] ===\n{text.strip()}"
        return {
            "rel_path": rel_path,
            "sha256": sha,
            "byte_size": len(raw_bytes),
            "mode": "raw",
            "summary_text": block,
            "refs": sorted(set(refs)),
        }

    if ext == ".py":
        sigs, refs = _extract_python(text)
    elif ext in (".ts", ".tsx", ".js", ".mjs"):
        sigs, refs = _extract_ts_js(text)
    elif ext == ".rs":
        sigs, refs = _extract_rust(text)
    else:
        sigs, refs = [], []

    body = "\n".join(f"  {s}" for s in sigs) if sigs else "  (no top-level symbols)"
    block = f"=== {rel_path} [symbols {len(sigs)} | raw {len(raw_bytes)}B] ===\n{body}"
    return {
        "rel_path": rel_path,
        "sha256": sha,
        "byte_size": len(raw_bytes),
        "mode": "symbols",
        "summary_text": block,
        "refs": sorted(set(refs)),
    }


def _pagerank(
    nodes: list[str],
    edges: dict[str, set[str]],
    focus_nodes: set[str],
    *,
    damping: float = 0.85,
    iterations: int = 20,
) -> dict[str, float]:
    n = len(nodes)
    if n == 0:
        return {}
    personal = {
        u: (1.0 / len(focus_nodes) if (focus_nodes and u in focus_nodes) else (0.0 if focus_nodes else 1.0 / n))
        for u in nodes
    }
    ranks = dict(personal)
    for _ in range(iterations):
        nxt = {u: (1.0 - damping) * personal[u] for u in nodes}
        dangling = 0.0
        for u in nodes:
            nbrs = edges.get(u)
            if not nbrs:
                dangling += ranks[u]
            else:
                share = damping * ranks[u] / len(nbrs)
                for v in nbrs:
                    nxt[v] += share
        if dangling > 0.0:
            for u in nodes:
                nxt[u] += damping * dangling * personal[u]
        ranks = nxt
    return ranks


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


_TRUNC_MARKER = "  ... [truncated to fit token budget]"


def _truncate_block(block: str, token_budget: int, *, rel: str, total: int) -> str:
    lines = block.splitlines() or [block]
    header = lines[0]
    minimal = f"{header}\n{_TRUNC_MARKER}"
    if estimate_tokens(minimal) > token_budget:
        raise BudgetExceededError(
            f"token_budget={token_budget} cannot hold even a truncated header for {rel!r} "
            f"({estimate_tokens(minimal)} tokens needed); raise the budget",
            token_budget=token_budget,
            total_scanned_files=total,
        )
    kept: list[str] = []
    for ln in lines[1:]:
        trial = "\n".join([header, *kept, ln, _TRUNC_MARKER])
        if estimate_tokens(trial) <= token_budget:
            kept.append(ln)
        else:
            break
    return "\n".join([header, *kept, _TRUNC_MARKER])


def _fit_entry_to_budget(
    entry: dict[str, Any], token_budget: int, *, total: int
) -> tuple[dict[str, Any], bool, bool]:
    """Return (effective_entry, downgraded, truncated) fitting the whole budget.

    Raw block over budget -> re-extract symbols from its body; still over ->
    truncate with marker. This is what stops the small-file bypass (or a huge
    caller-set small_file_bytes) from blowing the map budget.
    """
    block = entry["summary_text"]
    if estimate_tokens(block) <= token_budget:
        return entry, False, False
    downgraded = False
    if entry["mode"] == "raw":
        body = block.split("\n", 1)[1] if "\n" in block else ""
        sym = extract_file_symbols(entry["rel_path"], body.encode("utf-8"), small_file_bytes=0)
        # Preserve true byte_size/sha of the source file, not of the body text.
        sym = {**sym, "sha256": entry["sha256"], "byte_size": entry["byte_size"]}
        entry = {**entry, "mode": "symbols", "summary_text": sym["summary_text"]}
        downgraded = True
        if estimate_tokens(entry["summary_text"]) <= token_budget:
            return entry, downgraded, False
    truncated_text = _truncate_block(
        entry["summary_text"], token_budget, rel=entry["rel_path"], total=total
    )
    return {**entry, "summary_text": truncated_text}, downgraded, True


def compile_repo_map(
    repo_root: str | Path,
    *,
    focus_files: list[str] | None = None,
    token_budget: int = 2048,
    small_file_bytes: int = SMALL_FILE_BYTES,
    cache_db: str | Path | None = None,
    include_subdirs: list[str] | None = None,
) -> dict[str, Any]:
    """Compile a PageRank-ranked, budget-fitted repo map with SHA-256 SQLite caching.

    See module docstring for the budget / path / cache contracts. Result adds
    (backwards-compatible): ``token_budget``, ``budget_status``
    (ok|downgraded|truncated), ``downgraded_files``, ``truncated_files``,
    ``skipped_symlinks``, ``ignored_focus_files``, ``cache_corrupt_recovered``,
    ``token_estimate_is_heuristic``.
    """
    if token_budget < 0:
        raise BudgetExceededError(
            f"token_budget must be >= 0, got {token_budget}",
            token_budget=token_budget,
            total_scanned_files=0,
        )
    if small_file_bytes < 0:
        raise ValueError("small_file_bytes must be >= 0")
    root = Path(repo_root).resolve()
    if not root.is_dir():
        raise PathBoundaryError(f"repo_root is not an existing directory: {repo_root!r}")

    # --- path boundary validation (before any read) ---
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

    config_key = _config_key(small_file_bytes)
    conn: sqlite3.Connection | None = None
    cache_recovered = False
    if cache_db:
        conn, cache_recovered = _open_cache(cache_db)
    cache_hits = 0
    cache_misses = 0
    cache_corrupt = 1 if cache_recovered else 0
    entries: dict[str, dict[str, Any]] = {}
    skipped_symlinks: list[str] = []

    try:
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

        for p in files:
            rel = p.relative_to(root).as_posix()
            try:
                raw = _read_bytes_nofollow(p)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    # Swapped for a symlink after scanning: skip + list,
                    # never read through it.
                    skipped_symlinks.append(rel)
                    continue
                raise
            sha = hashlib.sha256(raw).hexdigest()
            cached = None
            if conn is not None:
                cached = conn.execute(
                    "SELECT * FROM symbol_cache WHERE rel_path = ? AND config_key = ? AND sha256 = ?",
                    (rel, config_key, sha),
                ).fetchone()
            item: dict[str, Any] | None = None
            if cached is not None:
                try:
                    refs = json.loads(cached["refs_json"])
                    if (
                        cached["mode"] not in ("raw", "symbols")
                        or not isinstance(cached["summary_text"], str)
                        or not cached["summary_text"]
                        or int(cached["byte_size"]) != len(raw)
                        or not isinstance(refs, list)
                        or not all(isinstance(r, str) for r in refs)
                    ):
                        raise ValueError("cache row failed validation")
                    item = {
                        "rel_path": rel,
                        "sha256": sha,
                        "byte_size": int(cached["byte_size"]),
                        "mode": cached["mode"],
                        "summary_text": cached["summary_text"],
                        "refs": refs,
                    }
                    cache_hits += 1
                except (ValueError, TypeError, json.JSONDecodeError):
                    # Corrupt row: recover by recomputing + overwriting below.
                    cache_corrupt += 1
                    item = None
            if item is None:
                cache_misses += 1
                item = extract_file_symbols(rel, raw, small_file_bytes=small_file_bytes)
                if conn is not None:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        conn.execute(
                            """
                            INSERT INTO symbol_cache
                                (rel_path, config_key, sha256, byte_size, mode, summary_text, refs_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(rel_path, config_key) DO UPDATE SET
                                sha256=excluded.sha256,
                                byte_size=excluded.byte_size,
                                mode=excluded.mode,
                                summary_text=excluded.summary_text,
                                refs_json=excluded.refs_json
                            """,
                            (
                                rel,
                                config_key,
                                item["sha256"],
                                item["byte_size"],
                                item["mode"],
                                item["summary_text"],
                                json.dumps(item["refs"]),
                            ),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
            entries[rel] = item
    finally:
        if conn is not None:
            conn.close()

    total = len(entries)
    if token_budget == 0 and total > 0:
        raise BudgetExceededError(
            f"token_budget=0 but {total} file(s) scanned; refusing to return a silent empty map",
            token_budget=0,
            total_scanned_files=total,
        )

    stem_to_paths: dict[str, list[str]] = {}
    for rel in entries:
        stem_to_paths.setdefault(Path(rel).stem, []).append(rel)

    edges: dict[str, set[str]] = {rel: set() for rel in entries}
    for rel, item in entries.items():
        for ref in item["refs"]:
            for target in stem_to_paths.get(ref, ()):
                if target != rel:
                    edges[rel].add(target)

    focus_set = {r for r in focus_rels if r in entries}
    ignored_focus = [r for r in focus_rels if r not in entries]
    ranks = _pagerank(sorted(entries.keys()), edges, focus_set)
    ordered = sorted(entries.keys(), key=lambda r: (-ranks.get(r, 0.0), r))

    # Fit every block to the full budget first (downgrade/truncate), then pick
    # the largest ranked prefix that fits. A single oversized file can no
    # longer inflate the map or silently yield an empty selection.
    downgraded_files: list[str] = []
    truncated_files: list[str] = []
    if total and token_budget > 0:
        for rel in ordered:
            fitted, was_downgraded, was_truncated = _fit_entry_to_budget(
                entries[rel], token_budget, total=total
            )
            entries[rel] = fitted
            if was_downgraded:
                downgraded_files.append(rel)
            if was_truncated:
                truncated_files.append(rel)

    blocks = [entries[r]["summary_text"] for r in ordered]
    lo, hi, best_k = 0, len(blocks), 0
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = "\n\n".join(blocks[:mid])
        if estimate_tokens(candidate) <= token_budget:
            best_k = mid
            lo = mid + 1
        else:
            hi = mid - 1

    selected = ordered[:best_k]
    map_text = "\n\n".join(blocks[:best_k])
    raw_bytes_total = sum(entries[r]["byte_size"] for r in selected)
    raw_tokens_est = max(1, raw_bytes_total // 4) if raw_bytes_total else 0
    map_tokens = estimate_tokens(map_text)
    assert map_tokens <= token_budget, "budget invariant violated"  # estimator-exact

    return {
        "map_text": map_text,
        "selected_files": selected,
        "total_scanned_files": total,
        "raw_mode_files": sum(1 for r in selected if entries[r]["mode"] == "raw"),
        "symbol_mode_files": sum(1 for r in selected if entries[r]["mode"] == "symbols"),
        "map_tokens": map_tokens,
        "token_budget": token_budget,
        "budget_status": "truncated" if truncated_files else ("downgraded" if downgraded_files else "ok"),
        "downgraded_files": downgraded_files,
        "truncated_files": truncated_files,
        "raw_tokens_est": raw_tokens_est,
        "savings_ratio": round(1.0 - (map_tokens / raw_tokens_est), 4) if raw_tokens_est > 0 else 0.0,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "cache_corrupt_recovered": cache_corrupt,
        "skipped_symlinks": sorted(set(skipped_symlinks)),
        "ignored_focus_files": ignored_focus,
        "token_estimate_is_heuristic": True,
    }
