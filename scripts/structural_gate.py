#!/usr/bin/env python3
"""Millisecond anti-fake-green structural gate (Wave 2 / Step 3).

Zero-dependency Python AST scanner. The ast-grep rule pack in
scripts/rules/anti_fake_green.yml mirrors the same rule families for use
when ast-grep is available; this Python scanner is authoritative and the
two are kept consistent (same AFG rule ids and known bypass forms).

Fail-closed contract:
- A missing scan target, a non-Python explicit target, a symlinked target,
  an empty target list, or a scan that reaches zero Python files is a
  violation (AFG005), never a PASS. A typo'd or deleted path cannot
  silently shrink the scanned set to nothing.
- Any AFG001-AFG005 finding makes ``ok`` False; there is no warn-only mode.

Rule families:
- AFG000: file cannot be parsed, so it cannot be verified.
- AFG001: silent exception swallow (except: pass/continue/...).
- AFG002: skipped tests in any common form: unittest.skip/skipIf/
  skipUnless, pytest.mark.skip/skipif (qualified or bare), module/class
  ``pytestmark``/``__unittest_skip__``, runtime ``*.skipTest()``,
  ``pytest.skip()``, and raising ``SkipTest`` (bare or qualified).
- AFG003: fail-open unsafe env flags: getenv/environ.get (qualified or
  bare-imported) with a truthy default (positional or keyword),
  ``environ.setdefault``, ``environ[...] = <truthy>``, and
  ``<env read> or <truthy>`` fallbacks, for unsafe flag names.
- AFG004: production stub raising NotImplementedError / NotImplemented,
  including inside conditional/nested blocks and qualified names
  (e.g. builtins.NotImplementedError). Abstract methods and test files
  are exempt; nested functions are judged on their own, not double-counted.
- AFG005: scan target missing/empty/symlinked/non-Python, or zero files
  scanned.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

SKIP_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", "target", "dist", "build", ".venv", "venv",
})
UNSAFE_FLAG_NAMES = frozenset({"ALLOW_UNSAFE", "SKIP_VERIFY", "BYPASS_GATE", "DISABLE_AUTH", "SKIP_GATE"})
# Substrings that mark an env var name as an unsafe gate-bypass flag even
# when prefixed/suffixed (e.g. MY_ALLOW_UNSAFE_MODE, DISABLE_AUTH_CHECK).
UNSAFE_FLAG_SUBSTRINGS = (
    "ALLOW_UNSAFE", "SKIP_VERIFY", "SKIP_GATE", "BYPASS_GATE", "DISABLE_AUTH",
    "FORCE_PASS", "FAKE_GREEN", "BYPASS_AUTH", "DISABLE_VERIFY",
)
TRUTHY_DEFAULTS = frozenset({"1", "true", "yes", "on", "y", "t", "enabled"})
SKIP_DECORATOR_LEAVES = frozenset({"skip", "skipIf", "skipUnless", "skipif"})


def _is_test_file(path: Path) -> bool:
    name = path.name.lower()
    return name.startswith("test_") or name.endswith("_test.py") or "selftest" in name


def _is_silent_body(stmts: list[ast.stmt]) -> bool:
    if not stmts:
        return True
    if len(stmts) == 1:
        s = stmts[0]
        if isinstance(s, (ast.Pass, ast.Continue)):
            return True
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis:
            return True
    return False


def _dotted_name(node: ast.expr | None) -> str:
    """Dotted name for Name/Attribute/Call chains, '' for anything else."""
    if node is None:
        return ""
    if isinstance(node, ast.Call):
        return _dotted_name(node.func)
    if isinstance(node, ast.Attribute):
        base = _dotted_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _is_unsafe_flag_name(name: str) -> bool:
    upper = name.upper()
    return upper in UNSAFE_FLAG_NAMES or any(s in upper for s in UNSAFE_FLAG_SUBSTRINGS)


def _is_truthy_constant(node: ast.expr | None) -> bool:
    if not isinstance(node, ast.Constant):
        return False
    if node.value is True:
        return True
    if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value != 0
    if isinstance(node.value, str):
        return node.value.strip().lower() in TRUTHY_DEFAULTS
    return False


def _const_str(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _env_read_flag_name(node: ast.expr) -> str | None:
    """If node reads an unsafe env flag, return the flag name.

    Covers os.getenv / os.environ.get / bare getenv / environ.get with a
    constant string key, regardless of default (callers check defaults).
    """
    if not isinstance(node, ast.Call) or not node.args:
        return None
    cname = _dotted_name(node.func)
    if cname not in ("os.getenv", "getenv", "os.environ.get", "environ.get"):
        return None
    key = _const_str(node.args[0])
    if key is not None and _is_unsafe_flag_name(key):
        return key
    return None


def _finding(rule: str, rel: str, line: int, message: str) -> dict[str, Any]:
    return {"rule": rule, "file": rel, "line": line, "message": message}


def _check_afg004_body(stmts: list[ast.stmt], rel: str, func_name: str,
                       findings: list[dict[str, Any]]) -> None:
    """Walk a function body recursively (conditionals, try, loops, with),
    pruning nested function/class definitions, which are judged separately."""
    stack: list[ast.AST] = list(stmts)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Raise) and node.exc is not None:
            exc_name = _dotted_name(node.exc)
            leaf = exc_name.rsplit(".", 1)[-1] if exc_name else ""
            if leaf in ("NotImplementedError", "NotImplemented"):
                findings.append(_finding(
                    "AFG004", rel, node.lineno,
                    f"Production stub {func_name}() raises {exc_name}."))
        stack.extend(ast.iter_child_nodes(node))


def scan_python_file(path: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    rel = path.as_posix()
    text = path.read_text(encoding="utf-8", errors="replace")
    is_test = _is_test_file(path)
    lines = text.splitlines()

    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError as exc:
        findings.append(_finding(
            "AFG000", rel, exc.lineno or 1,
            f"SyntaxError prevents structural verification: {exc.msg}"))
        return findings

    for node in ast.walk(tree):
        # AFG001: silent except ...: pass / ... / continue (unless # noqa: AFG001)
        if isinstance(node, ast.ExceptHandler) and _is_silent_body(node.body):
            src_line = lines[node.lineno - 1] if 1 <= node.lineno <= len(lines) else ""
            if "noqa: AFG001" not in src_line:
                findings.append(_finding(
                    "AFG001", rel, node.lineno,
                    "Silent exception swallow (except: pass/continue/...) hides real failures."))

        # AFG002: skip decorators (unittest.*, pytest.mark.*, bare forms)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for dec in node.decorator_list:
                dname = _dotted_name(dec)
                leaf = dname.rsplit(".", 1)[-1] if dname else ""
                if leaf in SKIP_DECORATOR_LEAVES and (
                        "." not in dname or "mark" in dname.split(".")
                        or dname.split(".")[0] in ("unittest", "pytest", "nose", "unittest2")):
                    findings.append(_finding(
                        "AFG002", rel, dec.lineno,
                        f"Skipped test decorator @{dname} is forbidden under zero-fake-green policy."))
            # AFG004: production stub (outside abstract methods / tests)
            if not is_test and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                dec_leaves = {_dotted_name(d).rsplit(".", 1)[-1] for d in node.decorator_list}
                if "abstractmethod" not in dec_leaves:
                    _check_afg004_body(node.body, rel, node.name, findings)

        # AFG002: pytestmark / __unittest_skip__ assignments
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            for tgt in targets:
                tname = tgt.id if isinstance(tgt, ast.Name) else (
                    tgt.attr if isinstance(tgt, ast.Attribute) else "")
                if tname == "__unittest_skip__" and _is_truthy_constant(value):
                    findings.append(_finding(
                        "AFG002", rel, node.lineno,
                        "__unittest_skip__ = True skips tests under zero-fake-green policy."))
                elif tname == "pytestmark" and value is not None:
                    for sub in ast.walk(value):
                        sname = _dotted_name(sub) if isinstance(sub, (ast.Call, ast.Attribute, ast.Name)) else ""
                        if sname.rsplit(".", 1)[-1] in ("skip", "skipif") and "mark" in sname.split("."):
                            findings.append(_finding(
                                "AFG002", rel, node.lineno,
                                f"pytestmark = {sname}(...) skips tests under zero-fake-green policy."))
                            break
                # AFG003: os.environ["UNSAFE"] = <truthy>
                if isinstance(tgt, ast.Subscript):
                    base = _dotted_name(tgt.value)
                    if base in ("os.environ", "environ"):
                        key = _const_str(tgt.slice)
                        if key is not None and _is_unsafe_flag_name(key) and _is_truthy_constant(value):
                            findings.append(_finding(
                                "AFG003", rel, node.lineno,
                                f"Fail-open env flag {key!r} is set to an enabled value."))

        # AFG002: raise SkipTest (bare or qualified, call or bare name)
        if isinstance(node, ast.Raise) and node.exc is not None:
            exc_name = _dotted_name(node.exc)
            if exc_name.rsplit(".", 1)[-1] == "SkipTest":
                findings.append(_finding(
                    "AFG002", rel, node.lineno,
                    f"Runtime test skip raise {exc_name} is forbidden under zero-fake-green policy."))

        if isinstance(node, ast.Call):
            cname = _dotted_name(node.func)
            leaf = cname.rsplit(".", 1)[-1] if cname else ""
            # AFG002: runtime skips
            # (raise SkipTest is handled above; a bare SkipTest() call that
            # is never raised does not skip anything.)
            if leaf == "skipTest" or cname == "pytest.skip":
                findings.append(_finding(
                    "AFG002", rel, node.lineno,
                    f"Runtime test skip {cname}() is forbidden under zero-fake-green policy."))
            # AFG003: env read with truthy default (positional or keyword)
            flag = _env_read_flag_name(node)
            if flag is not None:
                default: ast.expr | None = node.args[1] if len(node.args) >= 2 else None
                if default is None:
                    for kw in node.keywords:
                        if kw.arg == "default":
                            default = kw.value
                if _is_truthy_constant(default):
                    findings.append(_finding(
                        "AFG003", rel, node.lineno,
                        f"Fail-open env flag {flag!r} defaults to enabled."))
            # AFG003: os.environ.setdefault("UNSAFE", <truthy>)
            if cname in ("os.environ.setdefault", "environ.setdefault") and len(node.args) >= 2:
                key = _const_str(node.args[0])
                if key is not None and _is_unsafe_flag_name(key) and _is_truthy_constant(node.args[1]):
                    findings.append(_finding(
                        "AFG003", rel, node.lineno,
                        f"Fail-open env flag {key!r} defaults to enabled via setdefault."))

        # AFG003: <env read of unsafe flag> or <truthy constant>
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            for i, part in enumerate(node.values[:-1]):
                flag = _env_read_flag_name(part)
                if flag is not None and any(_is_truthy_constant(v) for v in node.values[i + 1:]):
                    findings.append(_finding(
                        "AFG003", rel, node.lineno,
                        f"Fail-open env flag {flag!r} falls back to an enabled value."))
                    break

    return findings


def _collect(targets: list[str | Path]) -> tuple[list[Path], list[dict[str, Any]]]:
    files: list[Path] = []
    errors: list[dict[str, Any]] = []
    if not targets:
        errors.append(_finding("AFG005", "", 0, "No scan targets provided; refusing empty scan."))
        return files, errors
    for t in targets:
        p = Path(t)
        if p.is_symlink():
            errors.append(_finding("AFG005", p.as_posix(), 0,
                                   f"Scan target is a symlink; refusing: {p}"))
            continue
        if not p.exists():
            errors.append(_finding("AFG005", p.as_posix(), 0,
                                   f"Scan target does not exist; refusing to skip it: {p}"))
            continue
        if p.is_file():
            if p.suffix == ".py":
                files.append(p)
            else:
                errors.append(_finding("AFG005", p.as_posix(), 0,
                                       f"Explicit scan target is not a Python file: {p}"))
            continue
        if p.is_dir():
            found: list[Path] = []
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if d not in SKIP_DIRS and not (Path(dirpath) / d).is_symlink())
                for fn in sorted(filenames):
                    if fn.endswith(".py"):
                        fp = Path(dirpath) / fn
                        if fp.is_symlink():
                            errors.append(_finding("AFG005", fp.as_posix(), 0,
                                                   f"Symlinked Python file in scan tree; refusing: {fp}"))
                        else:
                            found.append(fp)
            if not found:
                errors.append(_finding("AFG005", p.as_posix(), 0,
                                       f"Scan target directory contains no Python files: {p}"))
            files.extend(found)
            continue
        errors.append(_finding("AFG005", p.as_posix(), 0,
                               f"Scan target is neither file nor directory: {p}"))
    return files, errors


def collect_py_files(targets: list[str | Path]) -> list[Path]:
    """Collect Python files, fail-closed: raises ValueError on any missing,
    symlinked, non-Python or empty target instead of silently skipping it."""
    files, errors = _collect(targets)
    if errors:
        raise ValueError("; ".join(e["message"] for e in errors))
    if not files:
        raise ValueError("Scan collected zero Python files; refusing empty scan.")
    return files


def scan_paths(targets: list[str | Path]) -> dict[str, Any]:
    t0 = time.monotonic()
    files, findings = _collect(targets)
    for f in files:
        findings.extend(scan_python_file(f))
    if not files and not any(f["rule"] == "AFG005" for f in findings):
        findings.append(_finding("AFG005", "", 0,
                                 "Zero Python files scanned; refusing empty scan."))
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "schema": "structural-gate/v1",
        "ok": len(findings) == 0 and len(files) > 0,
        "files_scanned": len(files),
        "violations_count": len(findings),
        "elapsed_ms": elapsed_ms,
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Anti-fake-green millisecond structural gate")
    ap.add_argument("paths", nargs="+", help="Files or directories to scan")
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    args = ap.parse_args(argv)

    res = scan_paths(args.paths)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        print(f"structural-gate: {status} ({res['files_scanned']} files, {res['violations_count']} violations, {res['elapsed_ms']}ms)")
        for f in res["findings"]:
            print(f"  [{f['rule']}] {f['file']}:{f['line']} - {f['message']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
