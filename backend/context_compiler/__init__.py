"""Wave 1 / Step 2: AST symbol map compiler & Prefix Cache freezer."""
from .symbol_map import (
    SMALL_FILE_BYTES,
    BudgetExceededError,
    PathBoundaryError,
    compile_repo_map,
    estimate_tokens,
    extract_file_symbols,
)
from .prefix_freezer import (
    ModelDriftError,
    PinStoreCorruptedError,
    PrefixCacheViolationError,
    PrefixChangedError,
    SeatMismatchError,
    assemble_prompt_blocks,
    lint_static_prefix,
    pin_session_model,
)

__all__ = [
    "SMALL_FILE_BYTES",
    "BudgetExceededError",
    "PathBoundaryError",
    "compile_repo_map",
    "estimate_tokens",
    "extract_file_symbols",
    "ModelDriftError",
    "PinStoreCorruptedError",
    "PrefixCacheViolationError",
    "PrefixChangedError",
    "SeatMismatchError",
    "assemble_prompt_blocks",
    "lint_static_prefix",
    "pin_session_model",
]
