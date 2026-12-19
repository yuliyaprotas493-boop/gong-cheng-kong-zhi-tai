#!/usr/bin/env python3
"""learning eval 锚点脆弱性只读校验（不改用例/基线/pass-fail 语义）。

背景：file_contains 用例只判子串在目标文件全文出现。实现拆到新模块后，
锚点词可能只剩目标文件头部 docstring/注释里的属实描述——用例仍绿，
但 docstring 精简或再拆分即同因回归（LEARN-004 曾因此新失败）。
本脚本提前点名这类脆弱锚点：pattern 的全部出现位置仅在注释/docstring
判 fragile；任一出现在代码/字符串字面量/文档正文判 strong；缺失判
missing；目标为巨型文件（>2000 行，拆分高风险）另报 giant_target 信息。

用法：
  python3 scripts/eval_anchor_audit.py [--repo-root DIR] [--cases FILE]
  python3 scripts/eval_anchor_audit.py --strict   # fragile/missing/解析失败 exit 1
默认只报告 exit 0。learning_loop eval-run 输出 anchor_warnings 字段引用
同一判定（警告不改变 pass/fail 与基线语义）。
"""
import argparse
import bisect
import ast
import hashlib
import io
import json
import sys
import token
import tokenize
from pathlib import Path

GIANT_LINES = 2000
FRAGILE_CATEGORIES = ("comment", "docstring")
DOC_SUFFIXES = {".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".toml"}
CLIKE_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".rs",
                  ".go", ".java", ".c", ".h", ".cpp", ".css"}


def _line_starts(text):
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def _offset(starts, text, row, col_chars):
    if row - 1 >= len(starts):
        return len(text)
    return min(starts[row - 1] + col_chars, len(text))


def _byte_col_to_char(line_text, byte_col):
    # ast col_offset 是 UTF-8 字节偏移，tokenize 是字符偏移，中文须换算
    return len(line_text.encode("utf-8")[:byte_col].decode("utf-8",
                                                           errors="ignore"))


def _py_spans(text):
    """返回 (spans, parse_error)。spans: [(start, end, category)] 字符偏移。"""
    starts = _line_starts(text)
    lines = text.splitlines()
    spans = []
    parse_error = None
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        parse_error = f"ast 解析失败：{e}"
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Module, ast.FunctionDef,
                                     ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            body = getattr(node, "body", [])
            if not body:
                continue
            first = body[0]
            if (isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                v = first.value
                s = _offset(starts, text, v.lineno, _byte_col_to_char(
                    lines[v.lineno - 1], v.col_offset))
                e = _offset(starts, text, v.end_lineno, _byte_col_to_char(
                    lines[v.end_lineno - 1], v.end_col_offset))
                spans.append((s, e, "docstring"))
    try:
        toks = tokenize.generate_tokens(io.StringIO(text).readline)
        for tok in toks:
            cat = None
            if tok.type == token.COMMENT:
                cat = "comment"
            elif tok.type == token.STRING or (
                    hasattr(token, "FSTRING_MIDDLE")
                    and tok.type == token.FSTRING_MIDDLE):
                cat = "string_literal"
            if cat:
                s = _offset(starts, text, tok.start[0], tok.start[1])
                e = _offset(starts, text, tok.end[0], tok.end[1])
                spans.append((s, e, cat))
    except (tokenize.TokenError, IndentationError, SyntaxError) as e:
        parse_error = parse_error or f"tokenize 失败：{e}"
    return spans, parse_error


def _clike_spans(text):
    """C 系/TS 粗扫：// /* */ 注释与 ' " ` 字符串（模板串内 ${} 不细分）。"""
    spans = []
    i, n = 0, len(text)
    while i < n:
        two = text[i:i + 2]
        if two == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            spans.append((i, j, "comment"))
            i = j
        elif two == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            spans.append((i, j, "comment"))
            i = j
        elif text[i] in "'\"`":
            q = text[i]
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == q or (q != "`" and text[j] == "\n"):
                    break
                j += 1
            j = min(j + 1, n)
            spans.append((i, j, "string_literal"))
            i = j
        else:
            i += 1
    return spans, None


def _category_at(spans, span_starts, start, end, default):
    # spans 已按 start 排序；含该位置的 span 必在 start 之前最近若干个内
    # （注释/字符串/docstring 互不嵌套，唯 docstring 与其 string token 同域）
    best = default
    idx = bisect.bisect_right(span_starts, start)
    for s, e, cat in spans[max(0, idx - 8):idx]:
        if s <= start and end <= e:
            if cat == "docstring":
                return cat
            best = cat
    return best


# 缓存键必须用内容键：id(text) 在 text 释放后可被新字符串复用，
# 旧 span 命中会误判（刑部探针双向实测：强锚点误判 fragile、
# docstring-only 误判 strong 假绿）。上限防无界增长，FIFO 淘汰最旧。
_SPAN_CACHE = {}
_SPAN_CACHE_MAX = 64


def _spans_for(text, suffix):
    key = (suffix, len(text),
           hashlib.sha256(text.encode("utf-8")).hexdigest())
    if key not in _SPAN_CACHE:
        if suffix == ".py":
            spans, err, default = *_py_spans(text), "code"
        elif suffix in CLIKE_SUFFIXES:
            spans, err, default = *_clike_spans(text), "code"
        elif suffix in DOC_SUFFIXES:
            spans, err, default = [], None, "document"
        else:
            spans, err, default = [], None, "code"
        spans = sorted(spans)
        while len(_SPAN_CACHE) >= _SPAN_CACHE_MAX:
            _SPAN_CACHE.pop(next(iter(_SPAN_CACHE)))
        _SPAN_CACHE[key] = (spans, [sp[0] for sp in spans], err, default)
    return _SPAN_CACHE[key]


def classify_pattern(text, suffix, pattern):
    """单 pattern 全部出现位置分类 -> (verdict, occurrences, parse_error)。"""
    spans, span_starts, parse_error, default = _spans_for(text, suffix)
    starts = _line_starts(text)
    occurrences = []
    pos = text.find(pattern)
    while pos >= 0:
        cat = _category_at(spans, span_starts, pos, pos + len(pattern), default)
        occurrences.append({"line": bisect.bisect_right(starts, pos),
                            "category": cat})
        pos = text.find(pattern, pos + 1)
    if not occurrences:
        verdict = "missing"
    elif all(o["category"] in FRAGILE_CATEGORIES for o in occurrences):
        verdict = "fragile"
    else:
        verdict = "strong"
    return verdict, occurrences, parse_error


def audit_cases(cases, repo_root):
    """只读审计 file_contains 用例。返回 {cases, warnings, summary}。"""
    repo_root = Path(repo_root)
    rows, warnings = [], []
    cache = {}
    for case in cases:
        if case.get("check_type") != "file_contains":
            continue
        target_file = case.get("target_file", "")
        patterns = case.get("patterns") or (
            [case["pattern"]] if case.get("pattern") else [])
        if target_file not in cache:
            path = repo_root / target_file
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                cache[target_file] = (text, text.count("\n") + 1)
            else:
                cache[target_file] = (None, 0)
        text, nlines = cache[target_file]
        giant = nlines > GIANT_LINES
        pattern_rows = []
        for pattern in patterns:
            if text is None:
                verdict, occ, parse_error = "missing", [], "目标文件不存在"
            else:
                verdict, occ, parse_error = classify_pattern(
                    text, Path(target_file).suffix.lower(), pattern)
            pattern_rows.append({"pattern": pattern, "verdict": verdict,
                                 "occurrences": occ})
            if verdict in ("fragile", "missing"):
                warnings.append({
                    "case_id": case.get("id"), "target_file": target_file,
                    "pattern": pattern, "kind": verdict,
                    "occurrences": occ,
                    "detail": ("锚点仅剩注释/docstring，拆分或精简即回归；"
                               "改指实现文件须他席审重吸基线"
                               if verdict == "fragile" else
                               "锚点已不在目标文件（eval 将判失败）")})
            if parse_error:
                warnings.append({
                    "case_id": case.get("id"), "target_file": target_file,
                    "pattern": pattern, "kind": "parse_error",
                    "occurrences": occ, "detail": parse_error})
        if giant:
            warnings.append({
                "case_id": case.get("id"), "target_file": target_file,
                "pattern": None, "kind": "giant_target",
                "occurrences": [],
                "detail": f"目标 {nlines} 行 > {GIANT_LINES}，拆分高风险，"
                          "拆前先跑本校验 --strict 并核锚点去向"})
        rows.append({"case_id": case.get("id"), "target_file": target_file,
                     "target_lines": nlines, "giant_target": giant,
                     "patterns": pattern_rows})
    summary = {
        "file_contains_cases": len(rows),
        "patterns": sum(len(r["patterns"]) for r in rows),
        "fragile": sum(1 for w in warnings if w["kind"] == "fragile"),
        "missing": sum(1 for w in warnings if w["kind"] == "missing"),
        "parse_error": sum(1 for w in warnings
                           if w["kind"] == "parse_error"),
        "giant_target_cases": sum(1 for r in rows if r["giant_target"]),
    }
    return {"cases": rows, "warnings": warnings, "summary": summary}


def load_cases(cases_path):
    rows = []
    for line in Path(cases_path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description="learning eval 锚点脆弱性只读校验")
    ap.add_argument("--repo-root", default=str(
        Path(__file__).resolve().parent.parent))
    ap.add_argument("--cases", default=None,
                    help="eval_cases.jsonl 路径（默认 repo 内 backend/data/learning/）")
    ap.add_argument("--strict", action="store_true",
                    help="fragile/missing/parse_error 时 exit 1（giant 仅信息）")
    args = ap.parse_args(argv)
    repo_root = Path(args.repo_root).resolve()
    cases_path = Path(args.cases) if args.cases else (
        repo_root / "backend/data/learning/eval_cases.jsonl")
    if not cases_path.is_file():
        print(json.dumps({"ok": False,
                          "error": f"用例文件不存在：{cases_path}"},
                         ensure_ascii=False))
        return 1
    report = audit_cases(load_cases(cases_path), repo_root)
    bad = [w for w in report["warnings"]
           if w["kind"] in ("fragile", "missing", "parse_error")]
    report["ok"] = not bad
    report["strict"] = bool(args.strict)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    for w in bad:
        print(f"锚点警告[{w['kind']}] {w['case_id']} {w['target_file']} "
              f"pattern={w['pattern']!r}：{w['detail']}", file=sys.stderr)
    return 1 if (args.strict and bad) else 0


if __name__ == "__main__":
    sys.exit(main())
