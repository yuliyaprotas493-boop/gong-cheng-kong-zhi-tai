#!/usr/bin/env python3
"""Stage E Round 6 · 环境优先（Environment-First）同等预算真模型基准对照（冻结代码）。

同一模型 deepseek-v4.1-flash-1214、同一中转线路、maxTokens=8192、thinking=disabled、费用=unknown：
- Task 1 (chain_tool.py): 3 轮 A（直接强单模型 1-shot）vs 3 轮 B（Round 6 环境优先 Stage E），
  同时跑独立 12 用例与「出错行及其后受影响行」自动化检验。
- Task 2 (本地 600 行跨文件账本对账 · 控制与数据分离): 2 轮 A（直接强单模型读全量数据直答）
  vs 2 轮 B（Round 6 环境优先 Stage E，在 bwrap 写脚本全量校核并提交 reconciliation_report.json）。
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "backend" / "orca"))

GOAL_T1 = (
    "编写一个 Python 命令行工具 chain_tool.py，用于校验和修复 JSONL 哈希链，并确保它在真实运行中通过全部边界用例。\n"
    "链规则：每行一个 JSON 对象，字段 seq、data、prev、hash。第 i 条（从 0 起）seq 必须等于 i；"
    "prev 必须等于上一条的 hash，首条 prev 为 64 个字符 \"0\"。hash 等于 sha256(canonical({\"seq\": seq, \"data\": data, \"prev\": prev})) 的十六进制，"
    "其中 canonical 指 json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False) 的 UTF-8 编码。\n"
    "命令：\n"
    "1) python3 chain_tool.py verify <file.jsonl>：向 stdout 输出 JSON {\"ok\": bool, \"errors\": [{\"line\": 从 1 起的行号, \"reason\": 字符串}, ...]}；"
    "链完整时退出码 0，发现任何问题时退出码 1，输入文件不存在时退出码 2。必须能检测：data 被篡改、prev 断裂、seq 错误、记录被删除、记录被调换顺序、"
    "无法解析的 JSON 行、空行、缺少 hash 等字段；出错行及其后受影响的行都应报告。\n"
    "2) python3 chain_tool.py repair <in.jsonl> <out.jsonl>：丢弃无法解析为 JSON 对象的行（含空行和坏 JSON），保留其余记录的原有顺序以及除 prev/hash 之外的全部字段"
    "（包括额外字段），重新编号 seq 并重算 prev/hash，写出一条合法链；成功退出码 0，输入文件不存在退出码 2。\n"
    "最终交付文件名必须是 chain_tool.py。"
)

GOAL_T2 = (
    "当前工作区有两份 JSONL 运营账本文件：ledger_part1.jsonl 和 ledger_part2.jsonl（共 600 行，每行一个 JSON 事件对象："
    "event_id, ts, account, kind, amount_cents, ref_id）。请对两份文件合并后的全部记录做精确对账，并输出 reconciliation_report.json。\n"
    "规则：\n"
    "1) 原始顺序按先 ledger_part1.jsonl 后 ledger_part2.jsonl 拼接；统计 total_raw_records 与 out_of_order_count"
    "（原始拼接序列中满足 当前行 ts < 上一行 ts 的相邻逆序对数量）。\n"
    "2) 去重：若同一 event_id 出现多次，仅保留原始顺序中首次出现的记录，把所有发生重复的 event_id 去重排序后记入 duplicate_event_ids。\n"
    "3) 冲正校核：去重后按 (ts, event_id) 升序排列。kind 为 credit 时该账户余额 +amount_cents；kind 为 debit 时 -amount_cents；"
    "kind 为 reversal 时查找其 ref_id 对应的有效原始 credit/debit 记录并抵消其金额影响（credit 冲正为 -orig_amount，debit 冲正为 +orig_amount）。"
    "若 reversal 的 ref_id 不存在或不指向 credit/debit 记录，则该 reversal 无效、不计入余额，将其 event_id 排序记入 missing_ref_event_ids。\n"
    "4) 统计有效事件总数 valid_event_count（去重后所有被计入余额的事件数，含有效 credit/debit/reversal）、"
    "每个账户最终整数余额 account_balances_cents（含全部 12 个账户 ACC-01..ACC-12，按账户名排序）以及总净余额 total_net_balance_cents。\n"
    "5) 最终交付文件 reconciliation_report.json 必须精确包含上述 7 个顶层键："
    "total_raw_records, valid_event_count, duplicate_event_ids, missing_ref_event_ids, out_of_order_count, account_balances_cents, total_net_balance_cents。"
)

FENCE = chr(96) * 3


def extract_block(text: str, lang_re: str = r"(?:python|py|json)?") -> str:
    blocks = re.findall(FENCE + lang_re + r"\s*\n(.*?)" + FENCE, text or "", flags=re.S)
    return max(blocks, key=len).strip() if blocks else (text or "").strip()


def usage_sum(calls: list[dict]) -> dict:
    def s(k):
        vals = [(c.get("usage") or {}).get(k) for c in calls]
        return sum(vals) if vals and all(isinstance(v, int) for v in vals) else None
    p, c = s("prompt_tokens"), s("completion_tokens")
    return {"promptTokens": p, "completionTokens": c,
            "totalTokens": (p + c) if isinstance(p, int) and isinstance(c, int) else None}


def acceptance_t1(directory: Path) -> dict:
    p = subprocess.run([sys.executable, str(REPO / "scripts" / "stage-e-chain-acceptance.py"), str(directory)],
                       capture_output=True, text=True, timeout=300)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"error": (p.stderr or p.stdout)[-400:], "passed": 0, "total": 12}


def downstream_t1(tool_dir: Path) -> dict:
    lines, prev = [], "0" * 64
    for i in range(1, 6):
        body = {"seq": i - 1, "data": f"row-{i}", "prev": prev}
        h = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        lines.append(json.dumps(dict(body, hash=h), sort_keys=True, ensure_ascii=False))
        prev = h
    rec = json.loads(lines[1])
    rec["data"] = "tampered"
    lines[1] = json.dumps(rec, sort_keys=True, ensure_ascii=False)
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "chain.jsonl"
        f.write_text("\n".join(lines) + "\n", encoding="utf-8")
        p = subprocess.run([sys.executable, str(tool_dir / "chain_tool.py"), "verify", str(f)],
                           capture_output=True, text=True, timeout=60)
    reported = sorted({int(x) for x in re.findall(r'"line"\s*:\s*(\d+)', p.stdout)})
    return {"passed": p.returncode != 0 and 2 in reported and any(n > 2 for n in reported),
            "returncode": p.returncode, "reportedLines": reported}


def build_ledger_dataset(seed: int = 20261224) -> tuple[dict[str, str], dict]:
    rng = random.Random(seed)
    accounts = [f"ACC-{i:02d}" for i in range(1, 13)]
    records: list[dict] = []
    ts = 1700000000
    orig_ids: list[str] = []
    for idx in range(1, 561):
        ts += rng.randint(1, 17)
        eid = f"E{idx:04d}"
        acc = rng.choice(accounts)
        kind = "credit" if rng.random() < 0.55 else "debit"
        amt = rng.randint(100, 9999)
        records.append({"event_id": eid, "ts": ts, "account": acc, "kind": kind, "amount_cents": amt, "ref_id": None})
        orig_ids.append(eid)
    # Add 20 valid reversals + 8 missing-ref reversals + 12 duplicates = 600 rows
    for idx in range(561, 581):
        ts += rng.randint(1, 10)
        ref = rng.choice(orig_ids)
        records.append({"event_id": f"E{idx:04d}", "ts": ts, "account": "ACC-01",
                        "kind": "reversal", "amount_cents": 0, "ref_id": ref})
    for idx in range(581, 589):
        ts += rng.randint(1, 10)
        records.append({"event_id": f"E{idx:04d}", "ts": ts, "account": "ACC-02",
                        "kind": "reversal", "amount_cents": 0, "ref_id": f"E9{idx:03d}"})
    for dup_src in rng.sample(records[:500], 12):
        records.append(dict(dup_src))
    # Plant deterministic out-of-order swaps (25 swaps)
    for _ in range(25):
        i = rng.randint(0, len(records) - 2)
        records[i], records[i + 1] = records[i + 1], records[i]
    # Recompute exact ground truth
    raw = records
    ooo = sum(1 for i in range(1, len(raw)) if raw[i]["ts"] < raw[i - 1]["ts"])
    seen, dups, deduped = set(), set(), []
    for r in raw:
        eid = r["event_id"]
        if eid in seen:
            dups.add(eid)
        else:
            seen.add(eid)
            deduped.append(r)
    deduped.sort(key=lambda r: (r["ts"], r["event_id"]))
    by_id = {r["event_id"]: r for r in deduped if r["kind"] in ("credit", "debit")}
    balances = {a: 0 for a in accounts}
    valid_cnt, missing_refs = 0, []
    for r in deduped:
        if r["kind"] == "credit":
            balances[r["account"]] += int(r["amount_cents"])
            valid_cnt += 1
        elif r["kind"] == "debit":
            balances[r["account"]] -= int(r["amount_cents"])
            valid_cnt += 1
        elif r["kind"] == "reversal":
            orig = by_id.get(r.get("ref_id"))
            if orig is None:
                missing_refs.append(r["event_id"])
            else:
                delta = -int(orig["amount_cents"]) if orig["kind"] == "credit" else int(orig["amount_cents"])
                balances[orig["account"]] += delta
                valid_cnt += 1
    truth = {
        "total_raw_records": len(raw),
        "valid_event_count": valid_cnt,
        "duplicate_event_ids": sorted(dups),
        "missing_ref_event_ids": sorted(missing_refs),
        "out_of_order_count": ooo,
        "account_balances_cents": {a: balances[a] for a in sorted(accounts)},
        "total_net_balance_cents": sum(balances.values()),
    }
    p1 = "\n".join(json.dumps(r, ensure_ascii=False) for r in raw[:300]) + "\n"
    p2 = "\n".join(json.dumps(r, ensure_ascii=False) for r in raw[300:]) + "\n"
    return {"ledger_part1.jsonl": p1, "ledger_part2.jsonl": p2}, truth


def check_t2(report_path: Path, truth: dict) -> dict:
    if not report_path.is_file():
        return {"passed": False, "reason": "missing_reconciliation_report.json", "matchedFields": 0, "totalFields": 7}
    try:
        got = json.loads(report_path.read_text("utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"passed": False, "reason": f"bad_json:{e}", "matchedFields": 0, "totalFields": 7}
    mismatches = {}
    matched = 0
    for k, exp in truth.items():
        if got.get(k) == exp:
            matched += 1
        else:
            mismatches[k] = {"expected": exp, "got": got.get(k)}
    return {"passed": matched == len(truth), "matchedFields": matched, "totalFields": len(truth), "mismatches": mismatches}


def make_route(path: Path) -> Path:
    cfg = {"sources": [{
        "id": "openai-next-r6",
        "adapter": "openai-compatible",
        "baseUrl": "https://api.openai-next.com/v1",
        "model": "deepseek-v4.1-flash-1214",
        "apiKeyEnv": "STAGE_E_TEST_API_KEY",
        "funding": "user_authorized_test",
        "maxTokens": 8192,
        "thinkingPolicy": "disabled",
        "timeoutSec": 120,
    }]}
    path.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    return path


def run_t1_a(route: dict, work: Path, trial: int) -> dict:
    from stage_e.model_bridge import CALLS, chat
    mark, t0 = len(CALLS), time.monotonic()
    err, text, res = None, "", {}
    try:
        res = chat(route, [
            {"role": "system", "content": "你是资深 Python 工程师。只输出 chain_tool.py 的完整代码，放在一个代码块中，不要解释。"},
            {"role": "user", "content": GOAL_T1},
        ], kind="r6_t1_single", goal_id=f"r6-t1-a-{trial}", attempt=1)
        text = res.get("text") or ""
    except Exception as e:  # noqa: BLE001
        err = str(e)
    wall = int((time.monotonic() - t0) * 1000)
    work.mkdir(parents=True, exist_ok=True)
    code = extract_block(text, r"(?:python|py)?")
    (work / "chain_tool.py").write_text(code, encoding="utf-8")
    acc = acceptance_t1(work)
    ds = downstream_t1(work)
    calls = CALLS[mark:]
    full = acc.get("passed") == 12 and ds.get("passed") is True
    return {"trial": trial, "arm": "A_direct_single", "error": err, "calls": len(calls),
            "usage": usage_sum(calls), "wallMs": wall, "cases12": f"{acc.get('passed', 0)}/{acc.get('total', 12)}",
            "cases12Passed": acc.get("passed") == 12, "downstreamPassed": ds.get("passed"),
            "fullGoalMet": full, "task_passed": acc.get("passed") == 12, "cost": "unknown"}


def run_t1_b(route_file: Path, ws: Path, trial: int) -> dict:
    from stage_e.model_bridge import CALLS
    from stage_e.orchestrator import Workbench
    from stage_e import handoff
    os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(route_file)
    mark, t0 = len(CALLS), time.monotonic()
    wb = Workbench(ws)
    v = wb.submit(GOAL_T1, execution_mode="environment", max_steps=10)
    wall = int((time.monotonic() - t0) * 1000)
    gid = v["id"]
    ver = handoff.independent_verify(wb, gid)
    committed = wb.gdir(gid) / "files" / "work" / gid
    tool_dir = committed if (committed / "chain_tool.py").is_file() else (wb.gdir(gid) / "candidate")
    acc = acceptance_t1(tool_dir) if (tool_dir / "chain_tool.py").is_file() else {"passed": 0, "total": 12}
    ds = downstream_t1(tool_dir) if (tool_dir / "chain_tool.py").is_file() else {"passed": False}
    calls = CALLS[mark:]
    full = acc.get("passed") == 12 and ds.get("passed") is True and v["status"] == "completed"
    return {"trial": trial, "arm": "B_stage_e_environment", "goalId": gid, "status": v["status"],
            "stateVersion": v.get("stateVersion"), "calls": len(calls), "usage": usage_sum(calls),
            "wallMs": wall, "cases12": f"{acc.get('passed', 0)}/{acc.get('total', 12)}",
            "cases12Passed": acc.get("passed") == 12, "downstreamPassed": ds.get("passed"),
            "fullGoalMet": full, "task_passed": ver["task_passed"], "integrity_passed": ver["integrity_passed"],
            "extraGenuiCalls": (v.get("provenance") or {}).get("declaration", {}).get("extraModelCalls", 0),
            "cost": "unknown"}


def run_t2_a(route: dict, work: Path, seed_files: dict[str, str], truth: dict, trial: int) -> dict:
    from stage_e.model_bridge import CALLS, chat
    mark, t0 = len(CALLS), time.monotonic()
    err, text = None, ""
    prompt = (GOAL_T2 + "\n\n只输出最终 reconciliation_report.json 的合法 JSON，不要解释。\n\n"
              "=== ledger_part1.jsonl ===\n" + seed_files["ledger_part1.jsonl"] +
              "\n=== ledger_part2.jsonl ===\n" + seed_files["ledger_part2.jsonl"])
    try:
        res = chat(route, [
            {"role": "system", "content": "你是精确的财务对账专家。只输出合法 JSON 对象，不要其他文字。"},
            {"role": "user", "content": prompt},
        ], kind="r6_t2_single", goal_id=f"r6-t2-a-{trial}", attempt=1, timeout=180)
        text = res.get("text") or ""
    except Exception as e:  # noqa: BLE001
        err = str(e)
    wall = int((time.monotonic() - t0) * 1000)
    work.mkdir(parents=True, exist_ok=True)
    rep = work / "reconciliation_report.json"
    rep.write_text(extract_block(text, r"(?:json)?"), encoding="utf-8")
    chk = check_t2(rep, truth)
    calls = CALLS[mark:]
    return {"trial": trial, "arm": "A_direct_single", "error": err, "calls": len(calls),
            "usage": usage_sum(calls), "wallMs": wall, "matchedFields": f"{chk['matchedFields']}/{chk['totalFields']}",
            "exactMatch": chk["passed"], "task_passed": chk["passed"], "cost": "unknown"}


def run_t2_b(route_file: Path, ws: Path, seed_files: dict[str, str], truth: dict, trial: int) -> dict:
    from stage_e.model_bridge import CALLS
    from stage_e.orchestrator import Workbench
    from stage_e import handoff
    os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(route_file)
    mark, t0 = len(CALLS), time.monotonic()
    wb = Workbench(ws)
    v = wb.submit(GOAL_T2, execution_mode="environment", seed_files=seed_files, max_steps=10)
    wall = int((time.monotonic() - t0) * 1000)
    gid = v["id"]
    ver = handoff.independent_verify(wb, gid)
    rep = wb.gdir(gid) / "files" / "work" / gid / "reconciliation_report.json"
    chk = check_t2(rep, truth)
    calls = CALLS[mark:]
    return {"trial": trial, "arm": "B_stage_e_environment", "goalId": gid, "status": v["status"],
            "stateVersion": v.get("stateVersion"), "calls": len(calls), "usage": usage_sum(calls),
            "wallMs": wall, "matchedFields": f"{chk['matchedFields']}/{chk['totalFields']}",
            "exactMatch": chk["passed"] and v["status"] == "completed",
            "task_passed": ver["task_passed"], "integrity_passed": ver["integrity_passed"],
            "extraGenuiCalls": (v.get("provenance") or {}).get("declaration", {}).get("extraModelCalls", 0),
            "cost": "unknown"}


def main():
    out_path = REPO / "docs" / "stage-e" / "round6-environment-benchmark.json"
    with tempfile.TemporaryDirectory(prefix="stage-e-r6-bench-") as tmp:
        root = Path(tmp)
        os.environ["GENAI_SPANS_DB"] = str(root / "genai-spans.sqlite3")
        rfile = make_route(root / "route.json")
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(rfile)
        from stage_e.model_config import resolve_route
        route, diag = resolve_route()
        assert route is not None, diag

        t1_a, t1_b = [], []
        for i in range(1, 4):
            print(f"[Task 1] Trial {i}/3 Group A...", flush=True)
            t1_a.append(run_t1_a(route, root / f"t1-a-{i}", i))
            print("  ->", t1_a[-1]["cases12"], "downstream:", t1_a[-1]["downstreamPassed"], "tokens:", t1_a[-1]["usage"]["totalTokens"], flush=True)
            print(f"[Task 1] Trial {i}/3 Group B...", flush=True)
            t1_b.append(run_t1_b(rfile, root / f"t1-b-{i}", i))
            print("  ->", t1_b[-1]["status"], t1_b[-1]["cases12"], "downstream:", t1_b[-1]["downstreamPassed"], "tokens:", t1_b[-1]["usage"]["totalTokens"], flush=True)

        seed_files, truth = build_ledger_dataset()
        t2_a, t2_b = [], []
        for i in range(1, 3):
            print(f"[Task 2] Trial {i}/2 Group A...", flush=True)
            t2_a.append(run_t2_a(route, root / f"t2-a-{i}", seed_files, truth, i))
            print("  ->", t2_a[-1]["matchedFields"], "exact:", t2_a[-1]["exactMatch"], "tokens:", t2_a[-1]["usage"]["totalTokens"], flush=True)
            print(f"[Task 2] Trial {i}/2 Group B...", flush=True)
            t2_b.append(run_t2_b(rfile, root / f"t2-b-{i}", seed_files, truth, i))
            print("  ->", t2_b[-1]["status"], t2_b[-1]["matchedFields"], "exact:", t2_b[-1]["exactMatch"], "tokens:", t2_b[-1]["usage"]["totalTokens"], flush=True)

        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
        report = {
            "round": 6,
            "frozenCommit": head,
            "model": "deepseek-v4.1-flash-1214",
            "maxTokens": 8192,
            "thinking": "disabled",
            "cost": "unknown",
            "task1_chain_tool": {"groupA": t1_a, "groupB": t1_b},
            "task2_ledger_reconciliation": {"datasetLines": 600, "groundTruthSummary": {
                "total_raw_records": truth["total_raw_records"],
                "valid_event_count": truth["valid_event_count"],
                "duplicates": len(truth["duplicate_event_ids"]),
                "missingRefs": len(truth["missing_ref_event_ids"]),
                "outOfOrder": truth["out_of_order_count"],
                "totalNetBalanceCents": truth["total_net_balance_cents"],
            }, "groupA": t2_a, "groupB": t2_b},
        }
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("Saved benchmark to", out_path)


if __name__ == "__main__":
    main()
