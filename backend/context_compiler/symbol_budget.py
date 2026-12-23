"""Token estimates, truncation and ranked prefix selection."""
from __future__ import annotations

from collections.abc import Iterable


class BudgetExceededError(ValueError):
    """Raised when token_budget cannot hold any usable map (0 / too small).

    Identifiable on purpose: callers must not mistake this for a successful
    empty compile. Carries the offending budget and scanned-file count.
    """

    def __init__(self, message: str, *, token_budget: int, total_scanned_files: int) -> None:
        super().__init__(message)
        self.token_budget = token_budget
        self.total_scanned_files = total_scanned_files


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 chars/token ASCII, ~1.5 CJK).

    HEURISTIC ONLY: it does not guarantee any specific model's token count.
    Production callers must calibrate against the real tokenizer; budget
    enforcement in this module is exact only w.r.t. this estimator.
    """
    if not text:
        return 0
    return _token_count(_ascii_count(text), len(text))


def _ascii_count(text: str) -> int:
    if text.isascii():
        return len(text)
    return len(text.encode("ascii", errors="ignore"))


def _token_count(ascii_chars: int, length: int) -> int:
    if not length:
        return 0
    non_ascii = length - ascii_chars
    return max(1, (ascii_chars + 3) // 4 + int(non_ascii * 0.7))


def ranked_prefix(blocks: Iterable[str], budget: int) -> tuple[int, str]:
    """Fit the longest prefix without materializing oversized candidate maps.

    Accumulate character counts before rounding, including both newlines
    between blocks. Summing individual token estimates would round too early.
    """
    selected: list[str] = []
    ascii_chars = length = 0
    for block in blocks:
        separator = 2 if selected else 0
        ascii_chars += separator + _ascii_count(block)
        length += separator + len(block)
        if _token_count(ascii_chars, length) > budget:
            break
        selected.append(block)
    return len(selected), "\n\n".join(selected)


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
    count, length = _ascii_count(minimal), len(minimal)
    for ln in lines[1:]:
        count += 1 + _ascii_count(ln)
        length += 1 + len(ln)
        if _token_count(count, length) > token_budget:
            break
        kept.append(ln)
    return "\n".join([header, *kept, _TRUNC_MARKER])
