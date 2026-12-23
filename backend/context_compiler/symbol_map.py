#!/usr/bin/env python3
"""Zero-dependency AST/structural symbol map compiler with PageRank & SQLite cache.

Distills Aider (PageRank + ranked token budget) + symbolgraph (SQLite Merkle/SHA-256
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

import errno
import sqlite3
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Any

if __package__:
    from . import symbol_cache
    from .symbol_budget import BudgetExceededError, _truncate_block, estimate_tokens, ranked_prefix
    from .symbol_extractors import EXTRACTOR_VERSION, SMALL_FILE_BYTES, SUPPORTED_EXTS, extract_file_symbols
    from .symbol_paths import SKIP_DIRS, PathBoundaryError, _read_bytes_nofollow, scan_files, validate_paths
    from .symbol_ranking import rank_files
else:
    import symbol_cache
    from symbol_budget import BudgetExceededError, _truncate_block, estimate_tokens, ranked_prefix
    from symbol_extractors import EXTRACTOR_VERSION, SMALL_FILE_BYTES, SUPPORTED_EXTS, extract_file_symbols
    from symbol_paths import SKIP_DIRS, PathBoundaryError, _read_bytes_nofollow, scan_files, validate_paths
    from symbol_ranking import rank_files


CACHE_SCHEMA_SQL = symbol_cache.CACHE_SCHEMA_SQL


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
    scan_roots, focus_rels = validate_paths(root, include_subdirs, focus_files)

    with SpooledTemporaryFile(max_size=1 << 20) as summaries:
        config_key = symbol_cache._config_key(small_file_bytes)
        conn: sqlite3.Connection | None = None
        cache_recovered = False
        if cache_db:
            conn, cache_recovered = symbol_cache._open_cache(cache_db)
        cache_hits = 0
        cache_misses = 0
        cache_corrupt = 1 if cache_recovered else 0
        entries: dict[str, dict[str, Any]] = {}
        skipped_symlinks: list[str] = []

        try:
            files = scan_files(root, scan_roots, skipped_symlinks)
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
                item = None
                if conn is not None:
                    item, corrupt = symbol_cache.lookup(conn, rel, config_key, raw)
                    cache_corrupt += int(corrupt)
                if item is not None:
                    cache_hits += 1
                else:
                    cache_misses += 1
                    item = extract_file_symbols(rel, raw, small_file_bytes=small_file_bytes)
                    if conn is not None:
                        symbol_cache.store(conn, rel, config_key, item)
                # PageRank only needs references. Store a private UTF-8 snapshot
                # so that a later source edit cannot affect this compilation.
                text = item.pop("summary_text")
                encoded = text.encode("utf-8", errors="surrogatepass")
                item["block"] = (summaries.tell(), len(encoded))
                if summaries.write(encoded) != len(encoded):
                    raise OSError("incomplete context snapshot")
                entries[rel] = item
                del text, raw, encoded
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

        ordered, ignored_focus = rank_files(entries, focus_rels)

        downgraded_files: list[str] = []
        truncated_files: list[str] = []

        def fitted_blocks():
            for rel in ordered:
                entry = entries[rel]
                offset, size = entry.pop("block")
                summaries.seek(offset)
                data = summaries.read(size)
                if len(data) != size:
                    raise OSError("incomplete context snapshot")
                text = data.decode("utf-8", errors="surrogatepass")
                fitted, downgraded, truncated = _fit_entry_to_budget(
                    {**entry, "summary_text": text}, token_budget, total=total
                )
                entry["mode"] = fitted["mode"]
                if downgraded:
                    downgraded_files.append(rel)
                if truncated:
                    truncated_files.append(rel)
                yield fitted["summary_text"]

        blocks = fitted_blocks()
        best_k, map_text = ranked_prefix(blocks, token_budget)
        # Diagnostics and budget errors cover every scanned file, including
        # unselected entries. Keep only the selected prefix in memory.
        for _ in blocks:
            pass

    selected = ordered[:best_k]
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
