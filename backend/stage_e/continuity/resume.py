"""新会话恢复协议：零解释接手 + 与权威来源对照 + 防重放。

恢复步骤（全部确定性，零模型调用）：
1. 校验胶囊链完整性（篡改、缺环、HEAD 漂移一律拒绝）。
2. 读取最新胶囊；可用 --seq 指定历史胶囊做差异对照。
3. 对照权威来源：
   - 产物文件重新哈希：changed / missing 明标；
   - git HEAD/分支变化明标（不自动判失败，交由接手者判断影响面）；
   - sources[] 中登记的权威文件（账本、预算库等）指纹变化明标。
4. 步骤分类：
   - done            → 已完成，禁止重做（消除重复劳动）；
   - ready           → 依赖全部 done，可继续；
   - waiting         → 依赖未完成；
   - needs_reconcile → running/unknown：结果不明，绝不自动重放（D5 口径）；
   - failed/blocked  → 需决定。
5. 调用分类：state 为 sent/unknown 的调用进入 needs_reconcile。
6. 生成接手简报（沿用 docs/通用交接简报.md 八节格式），新会话只需读简报。
"""
from __future__ import annotations

import json
from pathlib import Path

from .canonical import sha256_file
from .capsule import (IntegrityError, _safe_join, git_facts, list_capsules, load_capsule_file,
                      read_head, verify_chain)


class ResumeError(RuntimeError):
    pass


def load_latest(root: Path) -> dict:
    root = Path(root)
    chain = verify_chain(root)
    if not chain["ok"]:
        raise IntegrityError("capsule chain invalid: " + "; ".join(chain["problems"]))
    head = read_head(root)
    if not head:
        raise ResumeError("no capsule sealed yet")
    return load_capsule_file(root / "capsules" / head["capsule"])


def load_seq(root: Path, seq: int) -> dict:
    for p in list_capsules(Path(root)):
        if int(p.name.split("-", 1)[0]) == seq:
            return load_capsule_file(p)
    raise ResumeError(f"capsule seq {seq} not found (maybe archived)")


def classify_steps(capsule: dict) -> dict:
    steps = {s["id"]: s for s in capsule["steps"]}
    out = {"done": [], "ready": [], "waiting": [], "needs_reconcile": [], "failed": [], "blocked": []}
    for sid, s in steps.items():
        st = s["state"]
        if st == "done":
            out["done"].append(sid)
        elif st in ("running", "unknown"):
            out["needs_reconcile"].append(sid)
        elif st == "failed":
            out["failed"].append(sid)
        elif st == "blocked":
            out["blocked"].append(sid)
        else:
            deps = s.get("depends_on", [])
            if all(steps[d]["state"] == "done" for d in deps):
                out["ready"].append(sid)
            else:
                out["waiting"].append(sid)
    for k in out:
        out[k].sort()
    return out


def reconcile_artifacts(capsule: dict, base: Path) -> dict:
    base = Path(base)
    res = {"ok": [], "changed": [], "missing": [], "refused": []}
    for a in capsule.get("artifacts", []):
        try:
            p = _safe_join(base, a["path"])
        except ValueError:
            res["refused"].append(a["path"])
            continue
        if not p.is_file():
            res["missing"].append(a["path"])
        elif sha256_file(p) != a.get("sha256"):
            res["changed"].append(a["path"])
        else:
            res["ok"].append(a["path"])
    return res


def reconcile_sources(capsule: dict, source_base: Path | None) -> list[dict]:
    drift = []
    for s in capsule.get("sources", []):
        ref = s.get("ref")
        if not ref or s.get("kind") not in ("file", "ledger", "budget", "authorization"):
            continue
        p = Path(ref)
        if not p.is_absolute() and source_base is not None:
            p = Path(source_base) / ref
        if not p.exists():
            drift.append({"ref": ref, "status": "missing"})
        elif sha256_file(p) != s.get("sha256"):
            drift.append({"ref": ref, "status": "changed"})
    return drift


def diff_capsules(old: dict, new: dict) -> dict:
    """Structural delta between two capsules of the same goal."""
    if old["goal_id"] != new["goal_id"]:
        raise ResumeError("cannot diff capsules of different goals")
    o = {s["id"]: s for s in old["steps"]}
    n = {s["id"]: s for s in new["steps"]}
    step_changes = []
    for sid in sorted(set(o) | set(n)):
        if sid not in o:
            step_changes.append({"id": sid, "change": "added", "to": n[sid]["state"]})
        elif sid not in n:
            step_changes.append({"id": sid, "change": "removed", "from": o[sid]["state"]})
        elif o[sid]["state"] != n[sid]["state"] or o[sid].get("output_digest") != n[sid].get("output_digest"):
            step_changes.append({"id": sid, "change": "updated", "from": o[sid]["state"],
                                 "to": n[sid]["state"]})
    od = {d["id"]: d for d in old["decisions"]}
    nd = {d["id"]: d for d in new["decisions"]}
    lost = sorted(k for k in od if k not in nd and not any(
        d.get("supersedes") == k for d in new["decisions"]))
    return {
        "from_seq": old["seq"], "to_seq": new["seq"],
        "goal_changed": old["goal"] != new["goal"],
        "intent_generation": [old["goal"].get("intent_generation"), new["goal"].get("intent_generation")],
        "steps": step_changes,
        "decisions_added": sorted(k for k in nd if k not in od),
        "decisions_lost_without_supersede": lost,
        "artifacts_changed": sorted(
            a["path"] for a in new["artifacts"]
            if {x["path"]: x.get("sha256") for x in old["artifacts"]}.get(a["path"], "absent") != a.get("sha256")),
        # 任一侧费用未知（null）时，差额同样未知，不得按 0 计算
        "budget_spent_delta_micros": (None if new["budget"].get("spent_micros") is None or old["budget"].get("spent_micros") is None
                                      else new["budget"]["spent_micros"] - old["budget"]["spent_micros"]),
    }


def resume(root: Path, *, artifacts_base: Path, repo: Path | None = None,
           source_base: Path | None = None, since_seq: int | None = None) -> dict:
    capsule = load_latest(root)
    steps = classify_steps(capsule)
    arts = reconcile_artifacts(capsule, artifacts_base)
    calls_reconcile = sorted(c["call_id"] for c in capsule["calls"]
                             if c.get("state") in ("sent", "unknown"))
    git_drift = None
    if repo is not None:
        now = git_facts(repo)
        then = capsule.get("environment", {}).get("git", {})
        if now.get("available") and then.get("available"):
            if now["head"] != then.get("head") or now["branch"] != then.get("branch"):
                git_drift = {"sealed": {"head": then.get("head"), "branch": then.get("branch")},
                             "now": {"head": now["head"], "branch": now["branch"]}}
        elif then.get("available") and not now.get("available"):
            git_drift = {"sealed": then, "now": now}
    src_drift = reconcile_sources(capsule, source_base)
    delta = diff_capsules(load_seq(root, since_seq), capsule) if since_seq else None

    lost_decisions = delta["decisions_lost_without_supersede"] if delta else []
    blockers = []
    if arts["changed"] or arts["missing"] or arts["refused"]:
        blockers.append("artifact_drift")
    if steps["needs_reconcile"] or calls_reconcile:
        blockers.append("unknown_outcome_needs_manual_reconcile")
    if lost_decisions:
        blockers.append("decision_lost")

    if steps["needs_reconcile"] or calls_reconcile or steps["failed"] or steps["blocked"]:
        status = "needs_decision"
    elif steps["ready"]:
        status = "continue"
    elif steps["waiting"]:
        status = "waiting"
    else:
        status = "complete"
    if "artifact_drift" in blockers and status == "continue":
        status = "needs_decision"

    report = {
        "schema": "stage-e.continuity.resume",
        "goal_id": capsule["goal_id"],
        "capsule_seq": capsule["seq"],
        "capsule_integrity": capsule["integrity"],
        "status": status,
        "steps": steps,
        "artifacts": arts,
        "calls_needing_reconcile": calls_reconcile,
        "git_drift": git_drift,
        "source_drift": src_drift,
        "delta": delta,
        "blockers": blockers,
        "user_explanation_required": False,
        "do_not_redo": steps["done"],
        "do_not_replay": sorted(set(steps["needs_reconcile"]) | set(calls_reconcile)),
    }
    report["brief"] = render_brief(capsule, report)
    return report


def render_brief(c: dict, r: dict) -> str:
    """八节交接简报（docs/通用交接简报.md 格式），供新会话直接接手。"""
    g = c["goal"]
    titles = {s["id"]: s.get("title", s["id"]) for s in c["steps"]}
    L = []
    L.append("---")
    L.append(f"handoff_id: {c['goal_id']}-{c['seq']:06d}")
    L.append(f"from: {c.get('producer', {}).get('session', '?')} / {c.get('producer', {}).get('model', '?')}")
    L.append("to: 下一会话（任意模型）")
    L.append(f"status: {r['status']}")
    L.append(f"capsule_integrity: {c['integrity']}")
    L.append("---")
    L.append("")
    L.append(f"# 交接简报：{c['goal_id']}")
    L.append("")
    L.append("## 1 目标")
    L.append(g.get("text", ""))
    if g.get("acceptance"):
        L.append("验收：" + "；".join(g["acceptance"]))
    if g.get("boundaries"):
        L.append("边界：" + "；".join(g["boundaries"]))
    L.append("")
    L.append("## 2 已定决定（不可推翻）")
    L.extend([f"- [{d['id']}] {d['text']}" for d in c["decisions"]] or ["- 无"])
    L.append("")
    L.append("## 3 已做（带证据，勿重做）")
    done = [s for s in c["steps"] if s["state"] == "done"]
    L.extend([f"- {s['id']} {titles[s['id']]} — 证据：{s.get('output_digest') or '；'.join(s.get('evidence', [])) or '无'}"
              for s in done] or ["- 无"])
    L.append("")
    L.append("## 4 未做与下一步")
    for sid in r["steps"]["ready"]:
        L.append(f"- [ ] {sid} {titles[sid]}（可继续）")
    for sid in r["steps"]["waiting"]:
        L.append(f"- [ ] {sid} {titles[sid]}（等待依赖）")
    for sid in r["do_not_replay"]:
        L.append(f"- [!] {sid} 结果不明：先核对回执，禁止自动重放")
    for a in c.get("next_actions", []):
        L.append(f"- [ ] {a}")
    if len(L) and L[-1] == "## 4 未做与下一步":
        L.append("- 无")
    L.append("")
    L.append("## 5 文件与产物")
    for a in c["artifacts"]:
        st = "ok" if a["path"] in r["artifacts"]["ok"] else "漂移/缺失"
        L.append(f"- {a['path']} — {a.get('role', '')} sha256={str(a.get('sha256'))[:16]} [{st}]")
    if not c["artifacts"]:
        L.append("- 无")
    L.append("")
    L.append("## 6 风险与卡点")
    risks = list(r["blockers"])
    if r["git_drift"]:
        risks.append("git 现场与封存时不同：" + json.dumps(r["git_drift"], ensure_ascii=False))
    for d in r["source_drift"]:
        risks.append(f"权威来源 {d['ref']} {d['status']}")
    L.extend([f"- {x}" for x in risks] or ["- 无"])
    for q in c.get("open_questions", []):
        L.append(f"- 待用户决定：{q}")
    L.append("")
    L.append("## 7 验收标准")
    L.extend([f"- {x}" for x in g.get("acceptance", [])] or ["- 见目标"])
    L.append("")
    L.append("## 8 回执要求")
    L.append(f"- 接手方核对胶囊链（seq {c['seq']}，integrity {c['integrity'][:16]}）后回执；"
             "不要求用户重新解释目标。")
    return "\n".join(L) + "\n"
