"""Language-specific symbols and references, including the small-file bypass."""
from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path
from typing import Any

SMALL_FILE_BYTES = 4096
EXTRACTOR_VERSION = 2
SUPPORTED_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".mjs", ".rs"})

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
