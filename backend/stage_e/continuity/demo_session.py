"""真实本地任务会话：用于跨会话接力的端到端验证（零模型、零付费）。

任务：对一份 CSV 销售数据做统计并产出 Markdown 报告 + JSON 摘要。
步骤（真实文件产物，逐步封存胶囊）：
  s1 读取并校验 CSV           -> workspace/s1-clean.json
  s2 按地区汇总               -> workspace/s2-by-region.json
  s3 按月份汇总               -> workspace/s3-by-month.json
  s4 生成报告                 -> workspace/report.md

每个会话是独立进程（可指定不同 model 标签模拟换模型）。会话启动时：
- 若已有胶囊：先 resume，只做 ready 步骤；done 步骤一律跳过并计数；
  needs_reconcile 步骤不重放，退出码 3。
- 每个步骤开始前把该步骤标为 running 并封存（模拟“已发出、结果未知”窗口），
  完成后写产物、标 done、记录输出 blob、封存。
--crash-after STEP 在该步骤标 running 后以 SIGKILL 自杀，模拟会话中断。
--stop-after STEP 在该步骤完成后正常退出（模拟主动交接）。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import signal
import sys
from collections import defaultdict
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "stage_e.continuity"

from .canonical import canonical_bytes, digest
from .capsule import new_capsule, put_blob, read_head, seal
from .resume import load_latest, resume

GOAL_ID = "demo-sales-report"
STEPS = [
    {"id": "s1", "title": "读取并校验 CSV", "depends_on": []},
    {"id": "s2", "title": "按地区汇总", "depends_on": ["s1"]},
    {"id": "s3", "title": "按月份汇总", "depends_on": ["s1"]},
    {"id": "s4", "title": "生成报告", "depends_on": ["s2", "s3"]},
]


def _log(work: Path, event: dict) -> None:
    with open(work / "session-log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


def _read_blob_json(root: Path, capsule: dict, sid: str):
    step = next(s for s in capsule["steps"] if s["id"] == sid)
    from .capsule import get_blob
    return json.loads(get_blob(root, step["output_blob"]))


def do_step(sid: str, root: Path, work: Path, capsule: dict, source: Path):
    if sid == "s1":
        rows = []
        with open(source, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.append({"date": r["date"], "region": r["region"], "amount": int(r["amount"])})
        out = work / "s1-clean.json"
        data = rows
    elif sid == "s2":
        rows = _read_blob_json(root, capsule, "s1")
        agg = defaultdict(int)
        for r in rows:
            agg[r["region"]] += r["amount"]
        data = dict(sorted(agg.items()))
        out = work / "s2-by-region.json"
    elif sid == "s3":
        rows = _read_blob_json(root, capsule, "s1")
        agg = defaultdict(int)
        for r in rows:
            agg[r["date"][:7]] += r["amount"]
        data = dict(sorted(agg.items()))
        out = work / "s3-by-month.json"
    elif sid == "s4":
        by_region = _read_blob_json(root, capsule, "s2")
        by_month = _read_blob_json(root, capsule, "s3")
        total = sum(by_region.values())
        lines = ["# 销售统计报告", "", f"总额：{total}", "", "## 按地区", ""]
        lines += [f"- {k}: {v}" for k, v in by_region.items()]
        lines += ["", "## 按月份", ""] + [f"- {k}: {v}" for k, v in by_month.items()]
        (work / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        data = {"total": total, "by_region": by_region, "by_month": by_month}
        out = work / "s4-summary.json"
    else:
        raise ValueError(sid)
    payload = canonical_bytes(data)
    out.write_bytes(payload)
    return out, payload


def draft_from(capsule: dict | None, session: str, model: str, source: Path) -> dict:
    if capsule is not None:
        d = json.loads(canonical_bytes(capsule))
        d["producer"] = {"session": session, "model": model, "track": "track-5"}
        return d
    d = new_capsule(GOAL_ID, goal={
        "text": "统计销售 CSV，产出按地区、按月份汇总与 Markdown 报告",
        "intent_generation": 1,
        "acceptance": ["report.md 存在且总额等于各地区之和", "s4-summary.json 与独立复算一致"],
        "boundaries": ["只读写本任务 workspace", "不调用付费 API", "不改 main"],
    }, producer={"session": session, "model": model, "track": "track-5"})
    d["decisions"] = [{"id": "d1", "text": "金额以整数最小单位存储，不用浮点", "by": "owner", "at": 0}]
    d["steps"] = [{**s, "state": "pending", "attempts": 0, "evidence": []} for s in STEPS]
    d["authorization"]["allowed_write_roots"] = ["workspace"]
    d["budget"] = {"unit": "micros", "cap_micros": 0, "spent_micros": 0, "held_micros": 0,
                   "extra_paid_api": False, "source_ref": "local-zero-cost"}
    d["sources"] = [{"kind": "file", "ref": str(source.resolve()), "sha256": __import__("hashlib").sha256(source.read_bytes()).hexdigest()}]
    return d


def set_state(draft: dict, sid: str, state: str, **kw) -> None:
    for s in draft["steps"]:
        if s["id"] == sid:
            s["state"] = state
            s.update(kw)


def refresh_artifacts(draft: dict, work: Path) -> None:
    arts = []
    for p in sorted(work.iterdir()):
        if p.is_file() and p.name not in ("session-log.jsonl",) and not p.name.startswith("."):
            arts.append({"path": p.name, "role": "task-output"})
    draft["artifacts"] = arts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--model", default="local-deterministic")
    ap.add_argument("--crash-after-running", dest="crash_running")
    ap.add_argument("--stop-after")
    a = ap.parse_args(argv)
    root = Path(a.root)
    work = root / "workspace"
    work.mkdir(parents=True, exist_ok=True)
    source = Path(a.source)
    session = a.session

    if read_head(root):
        rep = resume(root, artifacts_base=work)
        capsule = load_latest(root)
        _log(work, {"session": session, "model": a.model, "event": "resume", "status": rep["status"],
                    "done_skipped": rep["do_not_redo"], "ready": rep["steps"]["ready"],
                    "needs_reconcile": rep["do_not_replay"], "brief_bytes": len(rep["brief"].encode())})
        if rep["do_not_replay"]:
            _log(work, {"session": session, "event": "halt_unknown_outcome", "items": rep["do_not_replay"]})
            return 3
        if rep["blockers"]:
            _log(work, {"session": session, "event": "halt_blockers", "items": rep["blockers"]})
            return 4
    else:
        capsule = None
        _log(work, {"session": session, "model": a.model, "event": "start_fresh"})

    while True:
        draft = draft_from(capsule, session, a.model, source)
        states = {s["id"]: s["state"] for s in draft["steps"]}
        ready = [s["id"] for s in draft["steps"] if states[s["id"]] == "pending"
                 and all(states[d] == "done" for d in s["depends_on"])]
        if not ready:
            break
        sid = sorted(ready)[0]
        attempts = next(s for s in draft["steps"] if s["id"] == sid).get("attempts", 0) + 1
        set_state(draft, sid, "running", attempts=attempts)
        capsule = seal(root, draft, repo=None, artifacts_base=work)
        _log(work, {"session": session, "event": "step_running", "step": sid})
        if a.crash_running == sid:
            _log(work, {"session": session, "event": "crash_sigkill", "step": sid})
            os.kill(os.getpid(), signal.SIGKILL)
        out, payload = do_step(sid, root, work, capsule, source)
        blob = put_blob(root, payload)
        draft = draft_from(capsule, session, a.model, source)
        set_state(draft, sid, "done", output_blob=blob, output_digest=digest(json.loads(payload)),
                  evidence=[str(out.relative_to(root))])
        refresh_artifacts(draft, work)
        capsule = seal(root, draft, repo=None, artifacts_base=work)
        _log(work, {"session": session, "event": "step_done", "step": sid, "seq": capsule["seq"]})
        if a.stop_after == sid:
            _log(work, {"session": session, "event": "handoff_stop", "step": sid})
            return 0
    _log(work, {"session": session, "event": "finished",
                "all_done": all(s["state"] == "done" for s in (capsule or {"steps": []})["steps"])})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
