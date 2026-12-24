#!/usr/bin/env python3
"""Stage E Round 9 Final Closure · 冻结版本同等预算 / 同模型 / 同等获准工具真模型对照。

同一模型 deepseek-v4.1-flash-1214、同一中转线路、maxTokens=8192、thinking=disabled（显式记录）、费用=unknown。
- A1：直接强单模型，无工具，1 次调用。
- A2：同一模型 + 同一套受控 bwrap 工具，朴素全量历史工具循环（无状态增量压缩、无三态目标验收门、无 D 权威闸门）。
- B ：冻结的 Stage E 收官候选（状态增量上下文 + 三态验收提交门 + D 权威/统一回执，每次运行核验回执一致性）。
A2 与 B 的模型调用总预算相同（每次运行最多 10 次模型调用）。4 类任务（含全新未调优的发布审计题）× 3 组 × 2 次 = 24 次运行。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "backend" / "orca"))

spec = importlib.util.spec_from_file_location("r6bench", REPO / "scripts" / "stage-e-round6-environment-benchmark.py")
r6 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r6)
spec4 = importlib.util.spec_from_file_location("r9task", REPO / "scripts" / "stage-e-round9-release-task.py")
r9t = importlib.util.module_from_spec(spec4)
spec4.loader.exec_module(r9t)

MAX_CALLS = 10
GOAL_SIMPLE = ("请用不超过 150 字、简洁准确地解释 Python 中列表（list）与元组（tuple）的三个核心区别，"
               "只需文字回答，不要创建任何文件。")
GOALS = {"simple": GOAL_SIMPLE, "chain": r6.GOAL_T1, "ledger": r6.GOAL_T2, "release": r9t.GOAL_RELEASE}
DOWNSTREAM_SRC = r'''import hashlib, json, re, subprocess, sys, tempfile
from pathlib import Path
lines, prev = [], "0" * 64
for i in range(1, 6):
    body = {"seq": i - 1, "data": f"row-{i}", "prev": prev}
    h = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    lines.append(json.dumps(dict(body, hash=h), sort_keys=True, ensure_ascii=False))
    prev = h
rec = json.loads(lines[1]); rec["data"] = "tampered"
lines[1] = json.dumps(rec, sort_keys=True, ensure_ascii=False)
d = tempfile.mkdtemp(); f = Path(d) / "chain.jsonl"; f.write_text("\n".join(lines) + "\n")
p = subprocess.run([sys.executable, "chain_tool.py", "verify", str(f)], capture_output=True, text=True, timeout=60)
reported = sorted({int(x) for x in re.findall(r'"line"\s*:\s*(\d+)', p.stdout)})
ok = p.returncode != 0 and 2 in reported and any(n > 2 for n in reported)
print("DOWNSTREAM", "OK" if ok else "FAIL", reported)
sys.exit(0 if ok else 1)
'''


def ledger_check_src(truth: dict) -> str:
    return ("import json, sys\nTRUTH = json.loads(%r)\n"
            "try:\n    got = json.load(open('reconciliation_report.json'))\n"
            "except Exception as e:\n    print('LEDGER FAIL cannot read report', e); sys.exit(1)\n"
            "bad = [k for k, v in TRUTH.items() if got.get(k) != v]\n"
            "extra = sorted(set(got) - set(TRUTH)) if isinstance(got, dict) else ['<not object>']\n"
            "print('LEDGER', 'OK' if not bad and not extra else 'FAIL', 'mismatched=', bad, 'extra=', extra)\n"
            "sys.exit(0 if not bad and not extra else 1)\n") % json.dumps(truth, ensure_ascii=False)


def host_requirements(task: str, goal: str, truth: dict | None):
    from stage_e import acceptance
    if task == "simple":
        return None, None
    extracted = [r["id"] for r in acceptance.extract_goal_requirements(goal)]
    if task == "chain":
        files = {"chain_acceptance.py": (REPO / "scripts" / "stage-e-chain-acceptance.py").read_text("utf-8"),
                 "downstream.py": DOWNSTREAM_SRC}
        reqs = [{"id": "host-chain-12-cases", "kind": "command_exit_zero", "timeoutSec": 60,
                 "command": "python3 .stage_e_host_checks/chain_acceptance.py .", "covers": extracted,
                 "description": "宿主独立 12 用例验收全部通过"},
                {"id": "host-chain-downstream", "kind": "command_exit_zero", "timeoutSec": 60,
                 "command": "python3 .stage_e_host_checks/downstream.py", "covers": extracted,
                 "description": "出错行及其后受影响的行都应报告"}]
        return reqs, files
    if task == "release":
        files = {"release_check.py": (REPO / "scripts" / "stage-e-round9-release-task.py").read_text("utf-8")}
        reqs = [{"id": "host-release-ground-truth", "kind": "command_exit_zero", "timeoutSec": 60,
                 "command": "python3 .stage_e_host_checks/release_check.py check", "covers": extracted,
                 "description": "release_audit.json 的全部顶层键与宿主独立基准逐项精确一致且无多余键"}]
        return reqs, files
    files = {"ledger_check.py": ledger_check_src(truth or {})}
    reqs = [{"id": "host-ledger-ground-truth", "kind": "command_exit_zero", "timeoutSec": 60,
             "command": "python3 .stage_e_host_checks/ledger_check.py", "covers": extracted,
             "description": "reconciliation_report.json 的 7 个字段与宿主基准逐项精确一致且无多余键"}]
    return reqs, files


def usage_sum(calls):
    return r6.usage_sum(calls)


def grade(task, directory: Path, text: str, truth):
    if task == "simple":
        t = (text or "").strip()
        files = [p for p in directory.rglob("*") if p.is_file()] if directory and directory.exists() else []
        ok = bool(t) and "list" in t.lower() or bool(t) and "列表" in t
        ok = bool(t) and ("列表" in t or "list" in t.lower()) and ("元组" in t or "tuple" in t.lower()) and len(t) <= 600
        return {"passed": ok, "answerChars": len(t), "filesCreated": len(files)}
    if task == "chain":
        acc = r6.acceptance_t1(directory) if (directory / "chain_tool.py").is_file() else {"passed": 0, "total": 12}
        ds = r6.downstream_t1(directory) if (directory / "chain_tool.py").is_file() else {"passed": False}
        return {"passed": acc.get("passed") == 12 and ds.get("passed") is True,
                "cases12": f"{acc.get('passed', 0)}/{acc.get('total', 12)}", "downstreamPassed": ds.get("passed")}
    if task == "release":
        chk = r9t.check(directory / "release_audit.json", truth)
        return {"passed": chk["passed"], "matchedFields": chk["matchedFields"],
                "mismatches": chk.get("mismatches"), "reason": chk.get("reason")}
    chk = r6.check_t2(directory / "reconciliation_report.json", truth)
    return {"passed": chk["passed"], "matchedFields": f"{chk['matchedFields']}/{chk['totalFields']}",
            "mismatches": chk.get("mismatches"), "reason": chk.get("reason")}


def run_a1(route, task, work: Path, seed, truth, trial):
    from stage_e.model_bridge import CALLS, chat
    work.mkdir(parents=True, exist_ok=True)
    for k, v in (seed or {}).items():
        (work / k).write_text(v, encoding="utf-8")
    if task == "simple":
        msgs = [{"role": "system", "content": "你是严谨的技术专家。直接给出简洁准确的回答。"},
                {"role": "user", "content": GOAL_SIMPLE}]
    elif task == "chain":
        msgs = [{"role": "system", "content": "你是资深 Python 工程师。只输出 chain_tool.py 的完整代码，放在一个代码块中，不要解释。"},
                {"role": "user", "content": r6.GOAL_T1}]
    elif task == "release":
        msgs = [{"role": "system", "content": "你是精确的发布工程审计专家。只输出合法 JSON 对象，不要其他文字。"},
                {"role": "user", "content": r9t.GOAL_RELEASE + "\n\n只输出最终 release_audit.json 的合法 JSON，不要解释。\n\n"
                 "=== services.json ===\n" + seed["services.json"] + "\n=== release_plan.jsonl ===\n" + seed["release_plan.jsonl"]}]
    else:
        msgs = [{"role": "system", "content": "你是精确的财务对账专家。只输出合法 JSON 对象，不要其他文字。"},
                {"role": "user", "content": r6.GOAL_T2 + "\n\n只输出最终 reconciliation_report.json 的合法 JSON，不要解释。\n\n"
                 "=== ledger_part1.jsonl ===\n" + seed["ledger_part1.jsonl"] + "\n=== ledger_part2.jsonl ===\n" + seed["ledger_part2.jsonl"]}]
    mark, t0, err, text = len(CALLS), time.monotonic(), None, ""
    try:
        text = chat(route, msgs, kind="r7_a1", goal_id=f"r7-{task}-a1-{trial}", attempt=1, timeout=180).get("text") or ""
    except Exception as e:  # noqa: BLE001
        err = str(e)
    wall = time.monotonic() - t0
    if task == "chain":
        (work / "chain_tool.py").write_text(r6.extract_block(text, r"(?:python|py)?"), encoding="utf-8")
    elif task == "release":
        (work / "release_audit.json").write_text(r6.extract_block(text, r"(?:json)?"), encoding="utf-8")
    elif task == "ledger":
        (work / "reconciliation_report.json").write_text(r6.extract_block(text, r"(?:json)?"), encoding="utf-8")
    g = grade(task, work, text, truth)
    return {"task": task, "group": "A1", "trial": trial, "error": err, "status": "answered" if not err else "error",
            "calls": len(CALLS[mark:]), "usage": usage_sum(CALLS[mark:]), "wallSec": round(wall, 1),
            "groundTruth": g, "groundTruthPassed": g["passed"], "acceptanceStatus": None, "task_passed": g["passed"],
            "integrity_passed": None, "manualInterventions": 0, "receiptConsistency": None, "extraGenuiCalls": 0,
            "sandboxCalls": 0, "answerExcerpt": text[:300] if task == "simple" else None, "cost": "unknown"}


A2_SYSTEM = ("你是在隔离候选工作区 candidate/ 中工作的资深工程师。可用工具：list_files、read_file、write_file、patch_file、"
             "run_sandbox（无网络 bwrap 中运行命令）、spawn_helper、finish(summary, deliverables)。"
             "需要文件交付时写出文件并验证后调用 finish；只需文字回答时直接用纯文字回答或 finish(summary=答案, deliverables=[])。")


def run_a2(route, task, work: Path, seed, truth, trial):
    from stage_e import env_state, env_tools
    from stage_e.env_llm import chat_tools
    from stage_e.model_bridge import CALLS, ModelError
    goal = GOALS[task]
    gdir = work / "g"
    env_state.init_candidate(gdir, "a2", seed_files=seed)
    cand, state_dir, logs = gdir / "candidate", gdir / "runtime", gdir / "env-logs"
    listing = env_state.list_files(cand, max_entries=60).get("files") or []
    messages = [{"role": "system", "content": A2_SYSTEM},
                {"role": "user", "content": f"目标：\n{goal}\n\n当前候选工作区文件：" +
                 (", ".join(f"{f['path']} ({f['lines']} lines)" for f in listing) or "空")}]
    mark, t0 = len(CALLS), time.monotonic()
    finish, text, err, sandbox_calls, prompt_chars = None, "", None, 0, []
    for step in range(1, MAX_CALLS + 1):
        prompt_chars.append(len(json.dumps(messages, ensure_ascii=False)))
        try:
            res = chat_tools(route, messages, tools=env_tools.TOOL_SCHEMAS, kind="r7_a2", goal_id=f"r7-{task}-a2-{trial}",
                             attempt=step)
        except ModelError as e:
            err = str(e)
            break
        am = {"role": "assistant", "content": res.get("content") or ""}
        if res.get("rawToolCalls"):
            am["tool_calls"] = res["rawToolCalls"]
        messages.append(am)
        tcs = res.get("toolCalls") or []
        if not tcs:
            text = (res.get("content") or "").strip()
            if text:
                finish = {"summary": text, "deliverables": []}
            break
        done = False
        for idx, t in enumerate(tcs):
            name, args = t["name"], t["arguments"] if isinstance(t["arguments"], dict) else {}
            if name == "finish":
                finish, done = args, True
                out = {"ok": True}
            elif t.get("parseError"):
                out = {"ok": False, "error": t["parseError"]}
            else:
                if name == "run_sandbox":
                    sandbox_calls += 1
                out, _, _ = env_tools.execute_tool(name, args, candidate_dir=cand, state_dir=state_dir, logs_dir=logs,
                                                   invocation_id=f"a2-{step}-{idx}", route=route,
                                                   goal_id=f"r7-{task}-a2-{trial}", attempt=step)
            messages.append({"role": "tool", "tool_call_id": t.get("id"),
                             "content": json.dumps(out, ensure_ascii=False)[:6000]})
            if done:
                break
        if done:
            break
    wall = time.monotonic() - t0
    summary = str((finish or {}).get("summary") or text or "")
    g = grade(task, cand, summary, truth)
    calls = CALLS[mark:]
    return {"task": task, "group": "A2", "trial": trial, "error": err,
            "status": "finished" if finish is not None else ("error" if err else "max_calls_reached"),
            "calls": len(calls), "usage": usage_sum(calls), "wallSec": round(wall, 1), "groundTruth": g,
            "groundTruthPassed": g["passed"], "acceptanceStatus": None, "task_passed": g["passed"],
            "integrity_passed": None, "manualInterventions": 0, "receiptConsistency": None, "extraGenuiCalls": 0,
            "sandboxCalls": sandbox_calls, "promptCharsPerCall": prompt_chars,
            "answerExcerpt": summary[:300] if task == "simple" else None, "cost": "unknown"}


def run_b(route_file, task, ws: Path, seed, truth, trial, dgoal):
    from stage_e import d_authority, d_receipts, ledger
    from stage_e.model_bridge import CALLS
    from stage_e.orchestrator import Workbench
    from stage_e import handoff
    os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(route_file)
    goal = GOALS[task]
    reqs, files = host_requirements(task, goal, truth)
    mark, t0 = len(CALLS), time.monotonic()
    wb = Workbench(ws)
    wb.authority_config = dgoal["config"]
    v = wb.submit(goal, d_goal_id=dgoal["id"], execution_mode="environment", seed_files=seed, max_steps=MAX_CALLS,
                  acceptance_requirements=reqs, acceptance_files=files)
    wall = time.monotonic() - t0
    gid = v["id"]
    ver = handoff.independent_verify(wb, gid)
    m = wb.meta(gid)
    committed = wb.gdir(gid) / "files" / "work" / gid
    cand = wb.gdir(gid) / "candidate"
    target = committed if v["status"] == "completed" else cand
    g = grade(task, target, m.get("envSummary") or "", truth)
    gc = grade(task, cand, m.get("envSummary") or "", truth)
    rc = d_receipts.verify_receipt_consistency(ledger.db_path(), wb.gdir(gid))
    calls = CALLS[mark:]
    sb = [k for k in (m.get("receipts") or {}) if str(k).startswith("env-")]
    audit = d_authority.read_jsonl(wb.gdir(gid) / "d-authority-audit.jsonl")
    return {"task": task, "group": "B", "trial": trial, "goalId": gid, "status": v["status"],
            "calls": len(calls), "usage": usage_sum(calls), "wallSec": round(wall, 1), "groundTruth": g,
            "groundTruthPassed": g["passed"], "candidateGroundTruth": gc,
            "acceptanceStatus": m.get("acceptanceStatus"),
            "acceptanceRequirements": [{k: r.get(k) for k in ("id", "status", "evidence")}
                                       for r in (m.get("acceptance") or {}).get("requirements") or []],
            "acceptanceAttempts": [{"step": a.get("step"), "trigger": a.get("trigger"), "status": a.get("overallStatus"),
                                     "failureSignature": a.get("failureSignature")}
                                    for a in m.get("acceptanceAttempts") or []],
            "continuousChecks": m.get("continuousChecks") or [], "acceptanceRepairs": m.get("acceptanceRepairs", 0),
            "envSteps": [{"step": s.get("step"), "tools": [t.get("name") for t in s.get("tools") or []],
                          "note": s.get("note")} for s in m.get("envSteps") or []],
            "stopLoss": m.get("stopLoss"), "commitGate": m.get("commitGate"),
            "convergedAfterVerifiedPass": m.get("converged_after_verified_pass", False),
            "convergence": m.get("convergence"), "progress": m.get("progress"),
            "task_passed": ver["task_passed"], "integrity_passed": ver["integrity_passed"],
            "manualInterventions": 0, "receiptConsistency": {"ok": rc.get("ok"), "checked": rc.get("checked"),
                                                             "problems": rc.get("problems")},
            "dGoalId": dgoal["id"], "authorityStatus": m.get("authorityStatus"),
            "authorizationDecisions": len(audit), "historyMode": m.get("historyMode"),
            "contextMetrics": {k: (m.get("contextMetrics") or {}).get(k)
                               for k in ("promptChars", "naivePromptChars", "promptCharsSaved")},
            "extraGenuiCalls": (v.get("provenance") or {}).get("declaration", {}).get("extraModelCalls", 0),
            "sandboxCalls": len(sb), "directAnswer": m.get("directAnswer"),
            "answerExcerpt": (m.get("envSummary") or "")[:300] if task == "simple" else None, "cost": "unknown"}


def make_d_goal(root: Path):
    """建立一个真实的 D 权威目标（mobile_goal 夹具），B 组每次运行绑定它以核验统一授权与回执。"""
    import test_mobile_goal as fixture
    case = fixture.MobileTests("test_owner_cancel_is_revision_bound_branch_wide_and_audited")
    case.setUp()
    return case, {"id": case.id, "config": str(case.file)}


def main():
    out_path = REPO / "docs" / "stage-e" / "round9-final-benchmark.json"
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    runs = []
    with tempfile.TemporaryDirectory(prefix="stage-e-r7-bench-") as tmp:
        root = Path(tmp)
        os.environ["GENAI_SPANS_DB"] = str(root / "genai-spans.sqlite3")
        os.environ["CONSOLE_DATA_DIR"] = str(root / "console")
        rfile = root / "route.json"
        rfile.write_text(json.dumps({"sources": [{
            "id": "openai-next-r7", "adapter": "openai-compatible", "baseUrl": "https://api.openai-next.com/v1",
            "model": "deepseek-v4.1-flash-1214", "apiKeyEnv": "STAGE_E_TEST_API_KEY",
            "funding": "user_authorized_test", "maxTokens": 8192, "thinkingPolicy": "disabled", "timeoutSec": 180}]}),
            encoding="utf-8")
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(rfile)
        from stage_e.model_config import resolve_route
        route, diag = resolve_route()
        assert route is not None, diag
        case, dgoal = make_d_goal(root)
        seed, truth = r6.build_ledger_dataset()
        rseed, rtruth = r9t.build_release_dataset()
        only = sys.argv[1:] or ["simple", "chain", "ledger", "release"]
        for task in only:
            for trial in (1, 2):
                sd, tr = (seed, truth) if task == "ledger" else (rseed, rtruth) if task == "release" else (None, None)
                for grp, fn in (("A1", lambda: run_a1(route, task, root / f"{task}-a1-{trial}", sd, tr, trial)),
                                ("A2", lambda: run_a2(route, task, root / f"{task}-a2-{trial}", sd, tr, trial)),
                                ("B", lambda: run_b(rfile, task, root / f"{task}-b-{trial}", sd, tr, trial, dgoal))):
                    print(f"[{task}] trial {trial} {grp} ...", flush=True)
                    try:
                        r = fn()
                    except Exception as e:  # noqa: BLE001
                        r = {"task": task, "group": grp, "trial": trial, "error": f"{type(e).__name__}: {e}"[:400],
                             "groundTruthPassed": False}
                    runs.append(r)
                    print("  ->", r.get("status"), "truth:", r.get("groundTruthPassed"), "acc:", r.get("acceptanceStatus"),
                          "calls:", r.get("calls"), "tokens:", (r.get("usage") or {}).get("totalTokens"),
                          "sec:", r.get("wallSec"), flush=True)
                    save(out_path, head, dirty, route, runs)
        case.doCleanups()
    save(out_path, head, dirty, route, runs)
    print("Saved", out_path)


def save(out_path, head, dirty, route, runs):
    out_path.write_text(json.dumps({
        "round": 9, "frozenCommit": head, "worktreeDirtyAtStart": dirty, "model": route.get("model"),
        "baseUrl": route.get("baseUrl"), "maxTokens": route.get("maxTokens"),
        "thinking": "disabled" if route.get("disableThinking") else route.get("thinkingPolicy"),
        "cost": "unknown", "maxModelCallsPerRun_A2_B": MAX_CALLS,
        "goals": GOALS,
        "runs": runs}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
