"""Rank repository paths using import edges and focus-file personalization."""
from __future__ import annotations

from pathlib import Path
from typing import Any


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


def rank_files(
    entries: dict[str, dict[str, Any]], focus_rels: list[str]
) -> tuple[list[str], list[str]]:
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
    return ordered, ignored_focus
