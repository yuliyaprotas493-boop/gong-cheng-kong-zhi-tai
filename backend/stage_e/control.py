"""Stage E 集成 · 人工决定与控制流：审批同意/拒绝、提问回答、暂停/恢复、局部重规划。"""
from __future__ import annotations

import copy
import json
import time
import uuid

from genorg.organization import OrgError

from .orchestrator import ENVELOPE, TERMINAL_STATIONS, Workbench, activate, apply_stations, complete_finished_stations, station_for, write_json
from .planner import kernel_request, local_planner, run_kernel


def open_or_settle_decision(wb: Workbench, m, org, uid, unit) -> bool:
    """返回 True 表示需要停下等待用户。"""
    did = "d-" + uid
    run = unit.get("run") or {}
    if did in m["decisions"] and m["decisions"][did]["state"] != "pending":
        settle_decision_unit(wb, m, org, uid, m["decisions"][did])
        return False
    m["decisions"][did] = {"id": did, "unitId": uid, "type": run.get("decisionType", "approval"),
                           "prompt": run.get("prompt", unit["purpose"]), "state": "pending",
                           "answer": None, "at": int(time.time())}
    m["status"] = "awaiting_decision"
    wb.event(m["goalId"], "decision_requested", decisionId=did, type=run.get("decisionType"))
    from .handoff import seal
    seal(wb, m, "decision-requested")
    return True


def settle_decision_unit(wb: Workbench, m, org, uid, d) -> None:
    gid = m["goalId"]
    unit = wb.unit(m, uid)
    if d["state"] == "rejected":
        wb.apply_receipts(m, [{"unitId": uid, "outcome": "cancelled"}])
        return
    sid = station_for(wb, m, org, unit)
    if not activate(org, sid):
        raise RuntimeError("决定记录工位无法激活")
    rel = (unit.get("run") or {}).get("outputs", [f"work/{gid}/decision.json"])[0]
    chk = org.check_write(sid, rel)
    if not chk.get("ok"):
        raise RuntimeError("决定记录路径不在工位属主范围内: " + json.dumps(chk, ensure_ascii=False))
    f = wb.gdir(gid) / "files" / rel
    write_json(f, {"decisionId": d["id"], "type": d["type"], "state": d["state"], "answer": d.get("answer"),
                   "by": "user", "at": d.get("decidedAt")})
    d["artifact"] = rel
    wb.apply_receipts(m, [{"unitId": uid, "outcome": "started"}, {"unitId": uid, "outcome": "done", "artifactRefs": [rel]}])
    org.post(sid, "decision", f"用户决定 {d['id']}: {d['state']}" + (f"，回复：{d['answer'][:200]}" if d.get("answer") else ""))
    complete_finished_stations(wb, m, org)


def decide(wb: Workbench, gid: str, did: str, verdict: str, answer: str | None = None) -> dict:
    from .handoff import seal
    with wb.lock:
        m = wb.meta(gid)
        d = m["decisions"].get(did)
        if not d or d["state"] != "pending":
            raise ValueError("没有这个待决定事项，或它已经被决定")
        if d["type"] == "approval" and verdict not in ("approved", "rejected"):
            raise ValueError("审批只能同意或拒绝")
        if d["type"] == "question" and verdict != "answered":
            raise ValueError("提问需要回复")
        if verdict == "answered" and not (answer or "").strip():
            raise ValueError("回复不能为空")
        d.update({"state": verdict, "answer": (answer or "").strip() or None, "decidedAt": int(time.time())})
        settle_decision_unit(wb, m, wb.org(gid), d["unitId"], d)
        m["status"] = "blocked" if verdict == "rejected" else ("paused" if m["paused"] else "running")
        wb.event(gid, "decision_recorded", decisionId=did, verdict=verdict)
        wb.save(m)
        seal(wb, m, "decision-" + verdict)
    if verdict != "rejected":
        wb.advance(gid)
    return wb.view(gid)


def pause(wb: Workbench, gid: str) -> dict:
    from .handoff import seal
    with wb.lock:
        m = wb.meta(gid)
        if m["status"] in ("completed", "blocked", "rejected"):
            raise ValueError("目标已结束，不能暂停")
        m["paused"] = True
        if m["status"] != "awaiting_decision":
            m["status"] = "paused"
        wb.save(m)
        wb.event(gid, "paused")
        seal(wb, m, "paused")
    return wb.view(gid)


def resume_goal(wb: Workbench, gid: str) -> dict:
    from .handoff import seal
    with wb.lock:
        m = wb.meta(gid)
        m["paused"] = False
        if m["status"] == "paused":
            m["status"] = "running"
        wb.save(m)
        wb.event(gid, "resumed")
        seal(wb, m, "resumed")
    wb.advance(gid)
    return wb.view(gid)


def sync_authority(wb: Workbench, gid: str) -> dict:
    """D 权威状态变化后由宿主/用户触发 E 重新读取权威状态：解除则继续，仍受限则保持停止。"""
    wb.advance(gid)
    return wb.view(gid)


def replan(wb: Workbench, gid: str, new_text: str | None = None, proposal: dict | None = None) -> dict:
    with wb.lock:
        m = wb.meta(gid)
        status = wb.kstatus(m)
        done = {u for u, s in status.items() if s == "done"}
        text = (new_text or m["text"]).strip()
        gen = m["generation"] + (1 if text != m["text"] else 0)
        old = {u["id"]: u for u in m["proposal"]["units"]}
        if proposal is None:
            planned = local_planner(text, gid)
            new_prop, new_specs, shape = planned["proposal"], planned["stations"], planned["shape"]
            # 已完成单元原样保留（内核要求 purpose/capability/instruction 不变，且不得丢弃）
            new_prop["units"] = [copy.deepcopy(old[u["id"]]) if u["id"] in done and u["id"] in old else u
                                 for u in new_prop["units"]]
            present = {u["id"] for u in new_prop["units"]}
            new_prop["units"] = [copy.deepcopy(old[u]) for u in sorted(done - present) if u in old] + new_prop["units"]
        else:
            new_prop, new_specs, shape = proposal, proposal.get("stations", m["stationSpecs"]), m["shape"]
        req = kernel_request(gid, text, gen, new_prop, prior=m.get("kernelState"))
        _, plan = run_kernel("compile", req)
        write_json(wb.gdir(gid) / f"kernel-replan-{int(time.time())}.json", {"request": req, "plan": plan})
        if plan.get("verdict") != "admitted":
            wb.event(gid, "replan_rejected", errors=plan.get("errors"))
            return {"ok": False, "verdict": plan.get("verdict"), "errors": plan.get("errors"), "view": wb.view(gid)}
        org = wb.org(gid)
        if gen != m["generation"]:
            org.open_goal(gid, gen, ENVELOPE)
        new_keys = {u["participant"] for u in new_prop["units"]}
        stations = org.snapshot(gid)["stations"]
        for s in stations:
            if s["state"] in ("proposed", "waiting", "active") and s["key"] not in new_keys:
                org.retire(s["id"], "revoked", "replan")
        existing = {s["key"] for s in org.snapshot(gid)["stations"] if s["state"] not in TERMINAL_STATIONS}
        add = [s for s in new_specs if s["key"] not in existing and not all(
            status.get(u["id"]) == "done" for u in new_prop["units"] if u["participant"] == s["key"])]
        if add:
            try:
                apply_stations(wb, m, org, add, "p-replan-" + uuid.uuid4().hex[:6])
            except OrgError as e:
                m["log"].append({"replanOrgError": e.as_dict()})
        old_state = m.get("kernelState")
        m.update({"text": text, "generation": gen, "proposal": new_prop, "kernelPlan": plan,
                  "stationSpecs": new_specs, "shape": shape, "kernelState": None})
        write_json(wb.gdir(gid) / "kernel-plan.json", plan)
        retained = sorted(u for u in done if u in {x["id"] for x in new_prop["units"]})
        if old_state:  # 把旧现场（已完成事实）带到新方案上，不重复记账
            _, st = run_kernel("apply", {"schema": "genkernel.workspace.v1", "plan": plan, "state": old_state, "receipts": []})
            if not st.get("accepted"):
                raise RuntimeError("replan state carry rejected: " + json.dumps(st.get("errors"), ensure_ascii=False)[:300])
            m["kernelState"] = st
            write_json(wb.gdir(gid) / "kernel-state.json", st)
        if m["status"] in ("blocked", "completed"):
            m["status"] = "running"
        wb.event(gid, "replanned", retained=retained, evolution=plan.get("evolution"))
        wb.save(m)
    wb.advance(gid)
    return {"ok": True, "retained": retained, "evolution": plan.get("evolution"), "view": wb.view(gid)}
