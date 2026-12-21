#!/usr/bin/env python3
"""Production CLI for Libu-li (吏部) bi-temporal lessons & GEPA Pareto PR proposals (Cutover 4)."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "evolution"))

import bitemporal_lessons as bt  # noqa: E402
import gepa_pareto_evolver as gepa  # noqa: E402


def _require(spec: Any, fields: list[str], where: str) -> None:
    if not isinstance(spec, dict):
        raise ValueError(f"{where}: must be object")
    missing = [f for f in fields if f not in spec]
    if missing:
        raise ValueError(f"{where}: missing fields {missing}")


def _build_evaluated(spec: dict[str, Any]) -> gepa.EvaluatedCandidate:
    _require(spec, ["candidate_id", "seat", "version", "outcomes"], "candidate")
    if not isinstance(spec["outcomes"], list) or not spec["outcomes"]:
        raise ValueError("candidate.outcomes: must be non-empty list")
    for o in spec["outcomes"]:
        _require(o, ["case_id", "passed", "cost_usd", "latency_ms"], "outcome")
        if not isinstance(o["passed"], bool):
            raise ValueError("outcome.passed: must be bool")
        for k in ("cost_usd", "latency_ms"):
            try:
                finite = math.isfinite(float(o[k]))
            except (OverflowError, ValueError, TypeError):
                finite = False
            if isinstance(o[k], bool) or not isinstance(o[k], (int, float)) or not finite:
                raise ValueError(f"outcome.{k}: must be finite number")
        if float(o["cost_usd"]) < 0 or float(o["latency_ms"]) < 0:
            raise ValueError("outcome: cost_usd/latency_ms must be >= 0")
    cand = gepa.SkillCandidate(
        candidate_id=str(spec["candidate_id"]),
        seat=str(spec["seat"]),
        version=str(spec["version"]),
        prompt_text=str(spec.get("prompt_text", "")),
        parent_id=spec.get("parent_id"),
        mutation_note=str(spec.get("mutation_note", "")),
    )
    outcomes = [
        gepa.EvalOutcome(
            case_id=str(o["case_id"]),
            passed=bool(o["passed"]),
            cost_usd=float(o["cost_usd"]),
            latency_ms=int(o["latency_ms"]),
            trace_note=str(o.get("trace_note", "")),
        )
        for o in spec["outcomes"]
    ]
    return gepa.evaluate_candidate(cand, lambda _: outcomes)


def run_proposal_from_json(
    eval_json_path: str | Path,
    *,
    out_md_path: str | Path | None = None,
    min_pass_gain: float = 0.05,
    max_cost_ratio: float = 1.05,
) -> dict[str, Any]:
    data = json.loads(Path(eval_json_path).read_text(encoding="utf-8"))
    _require(data, ["baseline", "candidates"], "eval_json")
    if not isinstance(data["candidates"], list):
        raise ValueError("eval_json.candidates: must be list")
    baseline = _build_evaluated(data["baseline"])
    cands = [_build_evaluated(c) for c in data["candidates"]]
    decision = gepa.select_promotion_candidate(
        baseline, cands, min_pass_gain=min_pass_gain, max_cost_ratio=max_cost_ratio
    )
    pr_md = None
    if decision["approved"] and decision["winner"] is not None:
        pr_md = gepa.render_pr_proposal(baseline, decision["winner"])
        if out_md_path:
            Path(out_md_path).write_text(pr_md + "\n", encoding="utf-8")
    return {
        "approved": decision["approved"],
        "winner_id": decision["winner"].candidate.candidate_id if decision["winner"] else None,
        "frontier_ids": decision["frontier_ids"],
        "rejections": decision["rejections"],
        "pr_markdown": pr_md,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Libu-li bi-temporal lessons & GEPA evolution runner")
    ap.add_argument("--db", default=str(REPO_ROOT / "backend" / "evolution" / "bitemporal-lessons.sqlite3"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="Record a rejection/postmortem lesson")
    p_rec.add_argument("--seat", required=True)
    p_rec.add_argument("--category", required=True)
    p_rec.add_argument("--symptom", required=True)
    p_rec.add_argument("--fix-rule", required=True)
    p_rec.add_argument("--evidence-ref", default="")
    p_rec.add_argument("--supersedes", default=None)

    p_lst = sub.add_parser("list", help="List currently active lessons")
    p_lst.add_argument("--seat", default=None)

    p_pr = sub.add_parser("propose-pr", help="Run GEPA Pareto gate on an eval JSON")
    p_pr.add_argument("--eval-json", required=True)
    p_pr.add_argument("--out-md", default=None)

    args = ap.parse_args(argv)
    if args.cmd == "propose-pr":
        try:
            res = run_proposal_from_json(args.eval_json, out_md_path=args.out_md)
        except (ValueError, KeyError, TypeError, OSError, OverflowError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": f"invalid eval json: {exc}"}, ensure_ascii=False))
            return 2
        print(json.dumps({k: v for k, v in res.items() if k != "pr_markdown"}, ensure_ascii=False, indent=2))
        return 0 if res["approved"] else 2

    conn = bt.open_lessons_db(args.db)
    try:
        if args.cmd == "record":
            lid = bt.record_lesson(
                conn, seat=args.seat, category=args.category, symptom=args.symptom,
                fix_rule=args.fix_rule, evidence_ref=args.evidence_ref, supersedes_lesson_id=args.supersedes,
            )
            print(json.dumps({"lesson_id": lid}, ensure_ascii=False))
            return 0
        rows = bt.query_lessons(conn, seat=args.seat)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
