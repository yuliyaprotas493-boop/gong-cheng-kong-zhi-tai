"""Stage E Closure · Track 2 真实验收（Goal-Bound Real Acceptance Commit Gate）。

把目标本身的可检验要求与候选提交门绑定：
- extract_goal_requirements：调用方显式结构化要求 + 从目标原文确定性抽取（交付文件名、CLI 子命令、
  JSON 顶层键、行为性语句、纯文字回答）。
- evaluate_candidate_acceptance：逐项独立核验候选副本的真实状态，给出严格三态
  passed / failed / unknown；unknown 绝不视作 passed。只有全部要求 passed 且无失败的验收沙箱运行，
  overallStatus 才为 passed，canCommit / taskPassed 才为 True。
- should_stop_loss：有界修复；达到修复上限或同一失败签名连续重复（无进展）即止损，并保留全部失败证据。

本模块不修改任何状态、不提交候选、不调用模型；由集成方把结论写入提交门。
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

from . import env_state

KINDS = ("file_exists", "command_exit_zero", "json_fields", "non_empty_answer", "pattern_match", "behavior")
FILE_RX = re.compile(r"(?<![\w./-])([\w-]+(?:/[\w-]+)*\.(?:py|json|jsonl|csv|txt|md|yaml|yml|toml|html|sh))\b")
DELIVER_CUE = re.compile(r"交付|输出|编写|生成|保存|写出|写入|创建|文件名|命名为|produce|deliver|write|create|output|save", re.I)
INPUT_CUE = re.compile(r"输入|读取|已有|当前工作区|read|input", re.I)
CLI_RX = re.compile(r"python3?\s+([\w./-]+\.py)\s+([a-z][a-z0-9_-]*)\b")
KEYS_RX = re.compile(r"(?:顶层键|字段|keys?|fields?)\s*[:：]\s*([^。\n]+)", re.I)
BEHAVIOR_CUE = re.compile(r"必须|都应|应当|应该|不得|不能|需要|确保|must|shall|should", re.I)
IDENT_RX = re.compile(r"\b[A-Za-z_]\w{3,}\b")
STOP_WORDS = {"python", "python3", "json", "jsonl", "true", "false", "bool", "stdout", "stderr", "utf"}


def _req(rid: str, desc: str, kind: str, evidence: str, spec: dict, source: str) -> dict:
    return {"id": rid, "description": desc, "kind": kind, "evidenceRequired": evidence,
            "checkSpec": spec, "source": source}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[。\n；;]", text or "") if s.strip()]


def _norm_explicit(item, idx: int) -> dict:
    if not isinstance(item, dict):
        item = {"description": str(item)}
    kind = str(item.get("kind") or "behavior")
    spec = dict(item.get("checkSpec") or {})
    for k in ("path", "command", "requiredKeys", "exact", "pattern", "target", "timeoutSec",
              "expectExitCode", "stdoutContains", "covers", "tokens"):
        if k in item and k not in spec:
            spec[k] = item[k]
    return _req(str(item.get("id") or f"explicit-{idx}"), str(item.get("description") or kind),
                kind if kind in KINDS else "behavior",
                str(item.get("evidenceRequired") or "deterministic check of " + kind), spec, "explicit")


def extract_goal_requirements(goal_text: str, explicit_requirements: list | None = None) -> list[dict]:
    text = str(goal_text or "")
    out: list[dict] = [_norm_explicit(x, i + 1) for i, x in enumerate(explicit_requirements or [])]
    covered_paths = {r["checkSpec"].get("path") for r in out}
    deliverables: list[str] = []
    sentences = _sentences(text)
    for s in sentences:
        for m in FILE_RX.finditer(s):
            name = m.group(1)
            if s[max(0, m.start() - 1):m.start()] == "<" or re.search(r"\.py\s+\S*$", s[:m.start()]):
                continue  # CLI 参数占位（如 verify <file.jsonl>）不是交付物
            tail = s[m.end():m.end() + 12]
            if re.search(r"^\s*(?:输入|不存在|作为输入)", tail) or (INPUT_CUE.search(s) and not DELIVER_CUE.search(s)):
                continue
            if DELIVER_CUE.search(s) and name not in deliverables:
                deliverables.append(name)
    for name in deliverables:
        if name in covered_paths:
            continue
        out.append(_req(f"deliverable:{name}", f"交付文件 {name} 必须存在、非空且格式有效", "file_exists",
                        f"candidate/{name} exists, size>0, parses (.py via ast, .json via json)",
                        {"path": name}, "goal_text"))
        if name.endswith(".json"):
            for s in sentences:
                km = KEYS_RX.search(s)
                if km and (name in s or "json" in s.lower()):
                    keys = [k for k in re.split(r"[,，、\s]+", km.group(1)) if re.fullmatch(r"[A-Za-z_]\w*", k)]
                    if keys:
                        exact = bool(re.search(r"精确|恰好|仅|只包含|exactly|only", s))
                        out.append(_req(f"json_fields:{name}", f"{name} 必须包含顶层键 {', '.join(keys)}",
                                        "json_fields", f"{name} parses as JSON object with required keys",
                                        {"path": name, "requiredKeys": keys, "exact": exact}, "goal_text"))
    subs: list[tuple[str, str]] = []
    for m in CLI_RX.finditer(text):
        pair = (Path(m.group(1)).name, m.group(2))
        if pair not in subs and pair[0] in deliverables:
            subs.append(pair)
    for fname, sub in subs:
        out.append(_req(f"cli:{fname}:{sub}", f"{fname} 必须支持子命令 {sub}（行为需真实执行验证）", "behavior",
                        f"sandbox run invoking '{fname} {sub}' with verified expectation; static presence alone is insufficient",
                        {"path": fname, "tokens": [sub], "covers": [f"cli:{fname}:{sub}"]}, "goal_text"))
    n = 0
    for s in sentences:
        if not BEHAVIOR_CUE.search(s) or CLI_RX.search(s) or KEYS_RX.search(s):
            continue
        if FILE_RX.search(s) and re.search(r"交付文件名|文件名必须", s):
            continue
        n += 1
        rid = f"behavior:{n}"
        toks = sorted({t for t in IDENT_RX.findall(s) if t.lower() not in STOP_WORDS and not t.endswith((".py", ".json"))})
        out.append(_req(rid, s[:200], "behavior",
                        "executed deterministic check covering this behavioral statement (exit code + assertion)",
                        {"statement": s[:400], "tokens": toks[:12], "covers": [rid]}, "goal_text"))
    if not deliverables and not out:
        out.append(_req("answer:non_empty", "目标要求给出非空文字回答", "non_empty_answer",
                        "non-empty finish summary", {}, "goal_text"))
    return out


def _safe(candidate_dir: Path, rel) -> Path | None:
    try:
        return env_state.resolve_in_dir(candidate_dir, str(rel or ""))[1]
    except (ValueError, OSError):
        return None


def _runs(sandbox_runs) -> list[dict]:
    if isinstance(sandbox_runs, dict):
        sandbox_runs = [dict(v, id=k) if isinstance(v, dict) else {"id": k} for k, v in sandbox_runs.items()]
    return [r for r in (sandbox_runs or []) if isinstance(r, dict)]


def _exit_ok(run: dict, expect) -> bool | None:
    status = run.get("status")
    if status in ("unknown", "timeout", "timed_out") or run.get("timedOut"):
        return None
    code = run.get("exitCode")
    if code is None and status is None:
        return None
    if status not in (None, "succeeded") and code in (0, None):
        return None
    return code == (0 if expect is None else int(expect)) if code is not None else status == "succeeded"


def _stdout(run: dict) -> str:
    return str(run.get("stdout") or run.get("stdoutTail") or run.get("stdout_tail") or "")


def _check_run(run: dict, spec: dict, label: str) -> tuple[str, str]:
    ok = _exit_ok(run, spec.get("expectExitCode"))
    if ok is None:
        return "unknown", f"{label}: 执行结果未知/超时 status={run.get('status')} exit={run.get('exitCode')}"
    if not ok:
        err = str(run.get("stderr") or run.get("stderrTail") or "").strip()
        out = _stdout(run).strip()
        diag = (f" stderr={err[-300:]}" if err else "") + (f" stdout={out[-500:]}" if out else "")
        refs = [str(run[k]) for k in ("stderrLog", "stdoutLog") if run.get(k)]
        return "failed", f"{label}: exit={run.get('exitCode')}{diag or ' (无输出)'}" + (f" log={','.join(refs)}" if refs else "")
    need = spec.get("stdoutContains")
    if need and str(need) not in _stdout(run):
        return "failed", f"{label}: 退出码符合但 stdout 缺少断言 {need!r}"
    return "passed", f"{label}: exit={run.get('exitCode')} 断言通过"


def _covering(runs: list[dict], req: dict) -> list[dict]:
    spec, rid = req["checkSpec"], req["id"]
    cmd = spec.get("command")
    toks = [str(t) for t in spec.get("tokens") or [] if str(t)]
    hits = []
    for r in runs:
        covers = r.get("covers") or r.get("coversRequirementIds") or []
        if r.get("hostCheck"):
            # Round 8：宿主检查只把结论归属到它自己的要求 id，以及它显式 covers 的要求；
            # 失败的宿主检查不把「未通过」扩散给其它要求（其它要求保留各自独立核验的状态与证据）。
            if rid == str(r.get("requirementId") or ""):
                hits.append(r)
            elif rid in covers and _exit_ok(r, r.get("expectExitCode")) is True:
                hits.append(r)
            continue
        if rid in covers or (cmd and str(r.get("command") or "").strip() == str(cmd).strip()):
            hits.append(r)
        elif not cmd and toks and all(re.search(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])", str(r.get("command") or "")) for t in toks):
            hits.append(r)
    return hits


def _eval_one(req: dict, cdir: Path, summary: str, runs: list[dict], run_fn) -> tuple[str, str]:
    kind, spec = req["kind"], req["checkSpec"]
    path = spec.get("path")
    target = _safe(cdir, path) if path else None
    if path and target is None:
        return "failed", f"非法路径 {path!r}"
    if kind == "file_exists":
        if not target.is_file():
            return "failed", f"缺少交付文件 {path}"
        if target.stat().st_size == 0:
            return "failed", f"交付文件为空 {path}"
        raw = target.read_text("utf-8", errors="replace")
        try:
            if str(path).endswith(".py"):
                ast.parse(raw, filename=str(path))
            elif str(path).endswith(".json"):
                json.loads(raw)
        except (SyntaxError, ValueError) as e:
            return "failed", f"{path} 解析失败: {type(e).__name__}: {str(e)[:200]}"
        return "passed", f"{path} 存在且非空（{target.stat().st_size} bytes），格式有效"
    if kind == "json_fields":
        if not target.is_file() or target.stat().st_size == 0:
            return "failed", f"缺少或为空的 JSON 交付文件 {path}"
        try:
            data = json.loads(target.read_text("utf-8", errors="replace"))
        except ValueError as e:
            return "failed", f"{path} JSON 损坏: {str(e)[:200]}"
        if not isinstance(data, dict):
            return "failed", f"{path} 顶层不是 JSON 对象"
        req_keys = [str(k) for k in spec.get("requiredKeys") or []]
        missing = [k for k in req_keys if k not in data]
        if missing:
            return "failed", f"{path} 缺少顶层键 {missing}"
        extra = sorted(set(data) - set(req_keys)) if spec.get("exact") and req_keys else []
        if extra:
            return "failed", f"{path} 含多余顶层键 {extra}"
        exp = spec.get("expected")
        if isinstance(exp, dict):
            bad = [k for k, v in exp.items() if data.get(k) != v]
            if bad:
                return "failed", f"{path} 字段值与期望不符 {bad}"
        return "passed", f"{path} 为合法 JSON 且包含要求的顶层键"
    if kind == "non_empty_answer":
        return ("passed", "回答摘要非空") if str(summary or "").strip() else ("failed", "回答摘要为空")
    if kind == "pattern_match":
        pat = str(spec.get("pattern") or "")
        if spec.get("target") == "summary" or not path:
            hay = str(summary or "")
        elif not target.is_file():
            return "failed", f"缺少待匹配文件 {path}"
        else:
            hay = target.read_text("utf-8", errors="replace")
        try:
            hit = re.search(pat, hay, re.M) is not None
        except re.error as e:
            return "unknown", f"非法正则: {e}"
        if spec.get("negate"):
            hit = not hit
        return ("passed", f"模式 {pat!r} 匹配符合要求") if hit else ("failed", f"模式 {pat!r} 匹配不符合要求")
    if kind == "behavior" and path:
        if not target.is_file():
            return "failed", f"缺少实现文件 {path}"
        if str(path).endswith(".py"):
            try:
                ast.parse(target.read_text("utf-8", errors="replace"))
            except SyntaxError as e:
                return "failed", f"{path} 语法错误: {str(e)[:200]}"
    # command_exit_zero 与 behavior：需要真实执行证据
    hits = _covering(runs, req)
    if kind == "command_exit_zero" and spec.get("command") and not hits and run_fn is not None:
        try:
            res = run_fn(str(spec["command"]), int(spec.get("timeoutSec") or 30))
            hits = [dict(res, command=spec["command"])] if isinstance(res, dict) else []
        except Exception as e:  # noqa: BLE001
            return "unknown", f"验收命令执行不可用: {type(e).__name__}: {str(e)[:200]}"
    if not hits:
        return "unknown", "没有覆盖该要求的已执行确定性检查；未验证不等于通过"
    results = [_check_run(h, spec, f"run {h.get('id') or h.get('command') or '?'}") for h in hits]
    return results[-1]


def evaluate_candidate_acceptance(candidate_dir, requirements: list | None = None, *, goal_text: str = "",
                                  candidate_diff: dict | None = None, deliverables: list | None = None,
                                  summary: str = "", sandbox_runs=None, run_sandbox_fn=None) -> dict:
    cdir = Path(candidate_dir)
    reqs = [r if isinstance(r, dict) and "checkSpec" in r else _norm_explicit(r, i + 1)
            for i, r in enumerate(requirements if requirements is not None
                                  else extract_goal_requirements(goal_text))]
    runs = _runs(sandbox_runs)
    results = []
    for req in reqs:
        status, evidence = _eval_one(req, cdir, summary, runs, run_sandbox_fn)
        results.append({"id": req["id"], "kind": req["kind"], "description": req["description"],
                        "status": status, "evidence": evidence})
    declared_missing = []
    for d in deliverables or []:
        t = _safe(cdir, d)
        if t is None or not t.is_file() or t.stat().st_size == 0:
            declared_missing.append(str(d))
    acceptance_runs = [r for r in runs if r.get("acceptance") or r.get("acceptanceCheck")]
    failed_checks = [str(r.get("id") or r.get("command")) for r in acceptance_runs
                     if _exit_ok(r, r.get("expectExitCode")) is False]
    unknown_checks = [str(r.get("id") or r.get("command")) for r in acceptance_runs
                      if _exit_ok(r, r.get("expectExitCode")) is None]
    counts = {s: sum(1 for x in results if x["status"] == s) for s in ("passed", "failed", "unknown")}
    if not results:
        overall = "unknown"
    elif counts["failed"] or declared_missing or failed_checks:
        overall = "failed"
    elif counts["unknown"] or unknown_checks:
        overall = "unknown"
    else:
        overall = "passed"
    can = overall == "passed" and len(results) > 0
    sig_src = sorted(f"{x['id']}={x['status']}:{x['evidence'][:80]}" for x in results if x["status"] != "passed")
    sig_src += [f"missing:{d}" for d in sorted(declared_missing)] + [f"check_failed:{c}" for c in sorted(failed_checks)]
    return {
        "overallStatus": overall, "canCommit": can, "taskPassed": can,
        "recommendedStatus": {"passed": "completed", "failed": "blocked", "unknown": "needs_reconcile"}[overall],
        "requirements": results, "counts": counts, "declaredDeliverablesMissing": declared_missing,
        "failedAcceptanceRuns": failed_checks, "unknownAcceptanceRuns": unknown_checks,
        "candidateDiffSummary": (candidate_diff or {}).get("summary") if isinstance(candidate_diff, dict) else None,
        "failureSignature": hashlib.sha256("\n".join(sig_src).encode()).hexdigest()[:16] if sig_src else None,
    }


def _attempt_signature(a) -> str | None:
    if not isinstance(a, dict):
        return str(a)
    if a.get("failureSignature"):
        return str(a["failureSignature"])
    if a.get("overallStatus") == "passed":
        return None
    parts = sorted(f"{x.get('id')}={x.get('status')}" for x in a.get("requirements") or [] if isinstance(x, dict)
                   and x.get("status") != "passed")
    parts += [str(x) for x in a.get("reasons") or []]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16] if parts else "unspecified_failure"


def should_stop_loss(attempt_history: list, max_repairs: int = 2) -> dict:
    hist = list(attempt_history or [])
    sigs = [_attempt_signature(a) for a in hist]
    failures = [a for a, s in zip(hist, sigs) if s is not None]
    repairs_used = max(0, len(hist) - 1)
    stop, reason = False, "continue"
    if hist and sigs[-1] is None:
        reason = "latest_attempt_passed"
    elif len(sigs) >= 2 and sigs[-1] is not None and sigs[-1] == sigs[-2]:
        stop, reason = True, f"repeated_failure_signature:{sigs[-1]}"
    elif repairs_used >= max(0, int(max_repairs)) and hist:
        stop, reason = True, f"max_repairs_reached:{repairs_used}/{max_repairs}"
    return {"stop_loss": stop, "reason": reason, "repairsUsed": repairs_used, "maxRepairs": int(max_repairs),
            "attemptSignatures": sigs, "failureEvidence": failures}
