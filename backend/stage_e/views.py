"""Stage E 集成 · 视图与 stage-e.genui/1 界面声明。

声明由服务端按当前真实工作状态确定性生成（origin=state-projection）。
注意：当前尚未接入真实线上大模型；这里的声明不是模型实时生成的，只是验证“声明 → 严格校验 → 渲染”这条协议通道。
外部模型生成的声明可通过同一字段 declaration 传入，前端同样严格校验。
前端仍用第 4 路 buildSurface 严格校验；任何不合规声明都会被拒绝并回退。
"""
from __future__ import annotations

from .orchestrator import Workbench, read_json, write_json

STATUS_LABEL = {"running": "执行中", "awaiting_decision": "等待你决定", "paused": "已暂停", "completed": "已完成",
                "blocked": "已停止（被拒绝或失败）", "rejected": "方案未通过内核准入",
                "needs_reconcile": "有结果不明的步骤，需核对",
                "paused_by_authority": "已被 D 阶段权威入口暂停/撤销，停止后续派发",
                "revoked_by_authority": "已被 D 阶段权威入口撤销，终态停止并禁止提交"}
UNIT_LABEL = {"pending": "待执行", "running": "执行中", "done": "已完成", "failed": "失败", "unknown": "结果不明",
              "cancelled": "已取消"}
PROTOCOL = "stage-e.genui/1"


def _n(type_, props=None, **extra):
    node = {"id": "", "type": type_}
    if props:
        node["props"] = props
    node.update(extra)
    return node


def _f(p):
    return {"$fact": p}


def _assign(node, prefix="root"):
    node["id"] = prefix
    for key in ("children", "item"):
        for i, c in enumerate(node.get(key) or []):
            _assign(c, f"{prefix}.{key[0]}{i}")
    return node


def _readonly_org_snapshot(org_root, gid):
    doc = read_json(org_root / "organization-state.json", None) or {}
    stations = [st for st in (doc.get("stations") or {}).values() if st.get("goalId") == gid]
    keys = ("id", "goalId", "key", "responsibility", "authoritySeat", "actions", "owns", "state", "resource",
            "pid", "generation", "waitingFor", "successor", "inheritedFrom", "staleIntent", "artifacts", "deliverable")
    return {"stations": [{k: st.get(k) for k in keys} for st in stations],
            "relations": [r for r in doc.get("relations") or [] if r.get("goalId") == gid],
            "board": [b for b in doc.get("board") or [] if b.get("goalId") == gid][-200:]}


def build_view(wb: Workbench, gid: str, persist: bool = True) -> dict:
    m = wb.meta(gid)
    plan = m.get("kernelPlan") or {}
    status = wb.kstatus(m) if plan.get("execution") else {}
    pinfo = {u["id"]: u for u in plan.get("execution", {}).get("units", [])}
    wave_of = {uid: w["wave"] for w in plan.get("execution", {}).get("waves", []) for uid in w["units"]}
    units = []
    for u in m["proposal"]["units"]:
        r = m["receipts"].get(u["id"], {})
        units.append({"id": u["id"], "purpose": u["purpose"], "kind": u.get("kind", "work"), "participant": u["participant"],
                      "dependsOn": u.get("dependsOn", []), "depsLabel": "依赖 " + "、".join(u["dependsOn"]) if u.get("dependsOn") else "无前置依赖",
                      "capability": u.get("capability"), "wave": wave_of.get(u["id"], 0),
                      "state": status.get(u["id"], "pending"), "stateLabel": UNIT_LABEL.get(status.get(u["id"], "pending")),
                      "action": pinfo.get(u["id"], {}).get("action", ""),
                      "receiptStatus": r.get("status", ""), "sandbox": str(r.get("sandbox") or ""),
                      "sandboxLabel": ("隔离运行环境" if str(r.get("sandbox") or "") == "in_process_confined" or "bwrap" in str(r.get("sandbox") or "") else (str(r.get("sandbox")) or "")),
                      "peakTreeRssKb": r.get("peakTreeRssKb") or 0, "durationMs": r.get("durationMs") or 0,
                      "exitCode": r.get("exitCode") if r.get("exitCode") is not None else -1,
                      "artifactsLabel": "；".join(f"{a['path']} ({a['sha256'][:12]})" for a in r.get("artifacts", []))})
    if not (wb.gdir(gid) / "org").exists():
        snap = {"stations": [], "board": [], "relations": []}
    elif persist:
        snap = wb.org(gid).snapshot(gid)
    else:  # GET: read organization state without creating the org lock file
        snap = _readonly_org_snapshot(wb.gdir(gid) / "org", gid)
    stations = [{"id": s["id"], "key": s["key"], "state": s["state"], "authoritySeat": s["authoritySeat"],
                 "ownsLabel": "、".join(s["owns"]) or "无", "resource": (s.get("resource") or {}).get("id", "") if isinstance(s.get("resource"), dict) else str(s.get("resource") or ""),
                 "artifacts": len(s.get("artifacts") or [])} for s in snap["stations"]]
    board = [{"kind": b["kind"], "from": b.get("fromKey", ""), "text": b["text"][:240]} for b in snap.get("board", [])][-30:]
    decisions = []
    for d in m["decisions"].values():
        decisions.append({"id": d["id"], "type": d["type"], "prompt": d["prompt"], "state": d["state"],
                          "pending": d["state"] == "pending", "approval": d["type"] == "approval",
                          "question": d["type"] == "question", "answer": d.get("answer") or "",
                          "answerKey": "answer:" + d["id"],
                          "stateLabel": {"pending": "待你决定", "approved": "已同意", "rejected": "已拒绝", "answered": "已回复"}.get(d["state"], d["state"]),
                          **{k: d[k] for k in ("recommendation", "reason", "consequence")
                             if isinstance(d.get(k), str) and d.get(k).strip()}})
    artifacts = []
    for r in m["receipts"].values():
        artifacts += [{"path": a["path"], "sha256": a["sha256"], "bytes": a["bytes"], "unitId": r.get("unitId", r.get("invocationId", ""))} for a in r.get("artifacts", [])]
    if m.get("executionMode") == "environment" and m["status"] == "completed":
        from .planner import sha256_file
        for d in m.get("deliverables") or []:
            f = wb.gdir(gid) / "files" / "work" / gid / d
            if f.is_file():
                artifacts.append({"path": f"work/{gid}/{d}", "sha256": sha256_file(f), "bytes": f.stat().st_size, "unitId": "env-commit"})
    deliver = wb.gdir(gid) / "files" / m.get("deliverable", "")
    deliver_text = deliver.read_text("utf-8")[:4000] if m.get("deliverable") and deliver.is_file() else ""
    review = read_json(wb.gdir(gid) / "files" / "work" / gid / "review.json")
    last = m["handoffs"][-1] if m["handoffs"] else None
    waves = plan.get("execution", {}).get("waves", [])
    view = {
        "id": gid, "goalId": gid, "text": m["text"], "status": m["status"],
        "statusLabel": STATUS_LABEL.get(m["status"], m["status"]), "shape": m["shape"], "planner": m["planner"],
        "generation": m["generation"], "paused": m["paused"],
        "kernel": {"verdict": plan.get("verdict"), "structureDigest": plan.get("structureDigest", ""),
                   "stateDigest": (m.get("kernelState") or {}).get("stateDigest", ""),
                   "waves": [{"wave": w["wave"], "unitsLabel": "、".join(w["units"]), "memoryMb": w["parallelPeakMemoryMb"]} for w in waves],
                   "waveCount": len(waves), "units": units, "unitCount": len(units),
                   "doneCount": sum(1 for s in status.values() if s == "done"),
                   "errors": plan.get("errors", []), "participants": plan.get("structure", {}).get("participants", []),
                   "relations": plan.get("structure", {}).get("relations", [])},
        "organization": {"contract": snap.get("contract", ""), "stations": stations, "stationCount": len(stations),
                         "board": board, "relations": snap.get("relations", [])},
        "runtime": {"receipts": list(m["receipts"].values()), "receiptCount": len(m["receipts"]),
                    "maxPeakTreeRssKb": max([r.get("peakTreeRssKb") or 0 for r in m["receipts"].values()] or [0]),
                    "sandboxes": "、".join(sorted({"隔离运行环境" if str(r.get("sandbox") or "") in ("in_process_confined",) or "bwrap" in str(r.get("sandbox")) else str(r.get("sandbox")) for r in m["receipts"].values()})) or "尚无"},
        "decisions": decisions, "pendingDecisionCount": sum(1 for d in decisions if d["pending"]),
        "artifacts": artifacts,
        "deliverable": {"path": m.get("deliverable", ""), "text": deliver_text, "present": bool(deliver_text),
                        "review": json_text(review), "sizeBytes": deliver.stat().st_size if m.get("deliverable") and deliver.is_file() else 0},
        "continuity": {"capsuleSeq": (m.get("capsule") or {}).get("seq", 0),
                       "capsuleIntegrity": (m.get("capsule") or {}).get("integrity", ""),
                       "sessions": m["sessions"], "sessionCount": len({s["session"] for s in m["sessions"]}),
                       "handoffCount": len(m["handoffs"]), "lastHandoff": last,
                       "lastHandoffLabel": handoff_label(last)},
        "log": m["log"][-10:],
    }
    view["unknownUnits"] = [{"id": u["id"], "purpose": u["purpose"], "answerKey": "reconcile.evidence:" + u["id"]}
                            for u in units if u["state"] == "unknown"]
    view["reconciliations"] = m.get("reconciliations", [])
    from .handoff import cost_facts
    view["cost"] = cost_facts(m, wb.gdir(gid))
    view["costLabel"] = ("0（仅本机零费用能力）" if view["cost"]["known"] else "unknown（费用未知，不按 0 计）")
    from .token_summary import call_summary
    model_calls = call_summary(m, wb.gdir(gid))["modelCalls"]
    if model_calls == 0 and view["cost"]["known"]:
        basis = "local_zero_cost"
    elif view["cost"]["known"]:
        basis = "known_model_cost"
    elif model_calls > 0:
        basis = "unknown_model_cost"
    else:
        basis = "unknown_cost"
    view["costBasis"] = basis
    view["cost"]["costBasis"] = basis
    from .handoff import split_verdicts
    from .handoff import integrity_report
    sv = split_verdicts(wb, m, integrity_report(wb, m, persist=persist))
    view["task_passed"] = sv["task_passed"]
    view["taskVerdict"] = sv["taskVerdict"]
    view["taskVerdictLabel"] = ("真实任务通过" if sv["task_passed"] else "真实任务未通过：" + "；".join(sv["taskVerdict"]["reasons"]))
    integ = (m.get("capsule") or {}).get("integrity")
    view["capsuleIntegrity"] = integ
    view["integrity_passed"] = sv["integrity_passed"]
    view["integrityVerdict"] = sv["integrityVerdict"]
    view["overall"] = sv["overall"]
    caps = [str(r.get("capabilityId") or "") for r in m.get("receipts", {}).values()]
    write_only = bool(caps) and all(c == "fn.fs.write" for c in caps)
    if m.get("status") == "completed" and write_only:
        honest = "已完成（仅写入文件，未执行命令校验）"
        view["taskVerdictLabel"] = honest
        view["verdictLabel"] = honest if sv["integrity_passed"] else honest + " · 现场完整性未通过/未核验"
    else:
        view["verdictLabel"] = (("真实任务通过" if sv["task_passed"] else "真实任务未通过")
                                + " · " + ("现场完整性通过" if sv["integrity_passed"] else "现场完整性未通过/未核验"))
    view["authority"] = ({"dGoalId": m["authority"].get("dGoalId"),
                          "revisions": [{k: r.get(k) for k in ("planRevision", "digest", "evidence", "appliedToPendingUnits")}
                                        for r in m["authority"].get("revisions", [])],
                          "blocked": m.get("authorityBlock")} if m.get("authority") else None)
    view["repairs"] = [{k: r.get(k) for k in ("unitId", "repair", "result", "skipped")}
                       | {"failedExitCode": (r.get("failureReceipt") or {}).get("exitCode"),
                          "rerunExitCode": (r.get("rerunReceipt") or {}).get("exitCode")}
                       for r in m.get("repairs", [])]
    view["workMode"] = m.get("workMode")
    if m.get("executionMode") == "environment":
        from . import d_authority as _da
        from . import d_receipts as _dr
        from . import ledger as _ledger
        g = wb.gdir(gid)
        view["acceptanceStatus"] = m.get("acceptanceStatus")
        view["acceptanceRequirements"] = [{k: r.get(k) for k in ("id", "kind", "description", "status", "evidence")}
                                         for r in ((m.get("acceptance") or {}).get("requirements") or [])]
        view["acceptanceHostChecks"] = (m.get("acceptance") or {}).get("hostChecks") or []
        view["acceptanceAttemptCount"] = len(m.get("acceptanceAttempts") or [])
        view["stopLoss"] = m.get("stopLoss")
        view["authorityStatus"] = m.get("authorityStatus") or ("unbound" if not m.get("authority") else None)
        view["invocationReceiptCount"] = len(_da.read_jsonl(g / _dr.RECEIPTS))
        try:
            rc = _dr.verify_receipt_consistency(_ledger.db_path(), g)
            view["receiptConsistency"] = {"ok": rc.get("ok"), "checked": rc.get("checked"),
                                        "problems": len(rc.get("problems") or [])}
        except Exception as e:  # noqa: BLE001
            view["receiptConsistency"] = {"ok": None, "error": type(e).__name__}
        view["historyMode"] = m.get("historyMode") or (m.get("contextMetrics") or {}).get("historyMode")
        _al = {"passed": "真实验收通过", "failed": "真实验收未通过", "unknown": "真实验收结果未知"}
        view["acceptanceLabel"] = (_al.get(view["acceptanceStatus"], "尚未验收")
                                  + f" · D 权威状态 {view['authorityStatus']} · 统一调用回执 {view['invocationReceiptCount']} 条"
                                  + ("（与 D 账本一致）" if (view.get("receiptConsistency") or {}).get("ok") else "（回执一致性未确认）")
                                  + (f" · 上下文模式 {view['historyMode']}" if view.get("historyMode") else ""))
    view["executionMode"] = m.get("executionMode", "task_graph")
    view["stateVersion"] = int(m.get("stateVersion", 0))
    from .phase_state import public_view as _phase_view
    _cp = _phase_view(wb.gdir(gid))
    if _cp is not None:
        view["phaseCheckpoint"] = _cp
    if m.get("evidenceProgress") is not None:
        view["evidenceProgress"] = m.get("evidenceProgress")
    view["stateVersion"] = m.get("stateVersion", 0)
    view["committedStateVersion"] = m.get("committedStateVersion")
    view["candidateDiff"] = m.get("candidateDiff")
    view["commitGate"] = m.get("commitGate")
    view["envSummary"] = m.get("envSummary", "")
    view["envStepCount"] = len(m.get("envSteps") or [])
    diff_sum = (m.get("candidateDiff") or {}).get("summary") or {}
    view["stateDiffLabel"] = f"v{m.get('stateVersion', 0)} · +{diff_sum.get('created', 0)} / ~{diff_sum.get('modified', 0)} / -{diff_sum.get('deleted', 0)}"
    if m.get("status") == "completed" and not view["deliverable"]["present"]:
        work = wb.gdir(gid) / "files" / "work" / gid
        found = []
        if work.is_dir():
            for f in sorted(work.rglob("*")):
                if f.is_file() and not f.is_symlink() and f.stat().st_size > 0:
                    found.append(f)
        if not found:
            for a in artifacts:
                f = wb.gdir(gid) / "files" / a["path"]
                if f.is_file() and not f.is_symlink() and f.stat().st_size > 0:
                    found.append(f)
        if found:
            f = found[0]
            with open(f, "rb") as fh:
                raw = fh.read(4000)
            view["deliverable"] = {"path": str(f.relative_to(wb.gdir(gid) / "files")),
                                    "text": raw.decode("utf-8", errors="replace"),
                                    "present": True, "review": view["deliverable"].get("review", ""),
                                    "sizeBytes": f.stat().st_size}
    if m.get("executionMode") == "environment" and m.get("envSummary") and not view["deliverable"]["present"]:
        view["deliverable"] = {"path": ", ".join(m.get("deliverables") or []), "text": m["envSummary"][:4000], "present": True, "review": ""}
    view["declaration"] = declare(view)
    from .view_foundation import declaration_origin, structured_views
    view["structuredViews"] = structured_views(view)
    view["provenance"] = {"planning": m.get("provenance") or {"origin": "local_deterministic"}}
    from .model_select import declaration_for
    view["declaration"], view["provenance"]["declaration"] = declaration_for(wb, gid, view, view["declaration"], action_ids(view), persist=persist)
    declaration_origin(view["provenance"]["declaration"])
    view["planner"] = m["planner"] + " · 规划来源 " + origin_text(view["provenance"]["planning"]) \
        + " · 界面声明来源 " + origin_text(view["provenance"]["declaration"])
    if persist:  # GET reads never write presentation or sync the SQLite ledger
        write_json(wb.gdir(gid) / "presentation.json", view["declaration"])
        from .ledger import sync_goal
        sync_goal(wb.meta(gid), view["provenance"]["declaration"].get("origin"), wb.gdir(gid))
    return view


def json_text(v) -> str:
    import json
    return "" if v is None else json.dumps(v, ensure_ascii=False)


def handoff_label(h) -> str:
    if not h:
        return "尚未发生跨会话接力"
    return (f"第 {h['capsuleSeq']} 次保存后接手：恢复状态 {h['resumeStatus']}，与保存时差异：{'无' if not h['drift'] else '、'.join(h['drift'])}，"
            f"接手后续跑 {len(h.get('continuedUnits', []))} 个步骤，重做已完成步骤 {len(h.get('rerunCompletedUnits', []))} 个，"
            f"需要用户重新解释：{'是' if h.get('userExplanationRequired') else '否'}")


def declare(v: dict) -> dict:
    """按目标形态与现场状态生成界面声明：待决定事项置顶；比较类先展示并行测量；完成后展示交付物。"""
    kids = [_n("Row", {"gap": 2}, children=[
        _n("Button", {"label": "返回目标列表", "tone": "ghost"}, action={"$action": "goal.close"}),
        _n("Button", {"label": "刷新现场", "tone": "ghost"}, action={"$action": "workspace.refresh"})]),
        _n("Heading", {"text": _f("text"), "level": 1}),
        _n("Row", {"gap": 2}, children=[_n("Status", {"text": _f("statusLabel")}),
                                        _n("Field", {"label": "工作形态", "value": _f("shape")}),
                                        _n("Field", {"label": "规划来源", "value": _f("planner")}),
                                        _n("Field", {"label": "状态版本与变更", "value": _f("stateDiffLabel")}),
                                        _n("Field", {"label": "判定口径", "value": _f("verdictLabel")}),
                                        _n("Field", {"label": "费用", "value": _f("costLabel")})])]
    if v.get("unknownUnits"):
        kids.append(_n("Section", {"title": "有结果不明的步骤，需要你核对后再继续", "tone": "attention"}, children=[
            _n("Text", {"text": "这些步骤在执行中被中断，结果未知，系统不会自动重做。请核对已生成的文件和执行记录后确认实际结果。"}),
            _n("Repeat", {"source": "unknownUnits"}, item=[
                _n("Stack", {"gap": 1}, children=[
                    _n("Text", {"text": _f("$item.id"), "tone": "strong"}),
                    _n("Text", {"text": _f("$item.purpose")}),
                    _n("TextInput", {"name": "$item.answerKey", "label": "核对依据（看到了什么文件或执行记录）", "multiline": True}),
                    _n("Row", {"gap": 2}, children=[
                        _n("Button", {"label": "核对为已完成", "tone": "primary"}, action={"$action": "unit.reconcile.done:$item.id"}),
                        _n("Button", {"label": "核对为失败", "tone": "secondary"}, action={"$action": "unit.reconcile.failed:$item.id"})])])])]))
    if v["pendingDecisionCount"]:
        kids.append(_n("Section", {"title": "需要你决定", "tone": "attention"}, children=[
            _n("Repeat", {"source": "decisions"}, item=[
                _n("Stack", {"gap": 1}, when={"fact": "$item.pending", "truthy": True}, children=[
                    _n("Text", {"text": _f("$item.prompt"), "tone": "strong"}),
                    _n("Row", {"gap": 2}, when={"fact": "$item.approval", "truthy": True}, children=[
                        _n("Button", {"label": "同意", "tone": "primary"}, action={"$action": "decision.approve:$item.id"}),
                        _n("Button", {"label": "拒绝", "tone": "secondary"}, action={"$action": "decision.reject:$item.id"})]),
                    _n("Stack", {"gap": 1}, when={"fact": "$item.question", "truthy": True}, children=[
                        _n("TextInput", {"name": "$item.answerKey", "label": "你的回复", "multiline": True}),
                        _n("Button", {"label": "提交回复", "tone": "primary"}, action={"$action": "decision.answer:$item.id"})]),
                ])])]))
    emphasis = v["shape"]
    kernel_section = _n("Section", {"title": "任务步骤与进度", "tone": "surface"}, children=[
        _n("Row", {"gap": 2}, children=[_n("Field", {"label": "准入结论", "value": _f("kernel.verdict")}),
                                        _n("Progress", {"label": "已完成步骤", "done": _f("kernel.doneCount"), "total": _f("kernel.unitCount")})]),
        _n("Repeat", {"source": "kernel.waves"}, item=[_n("Field", {"label": "同批步骤", "value": _f("$item.unitsLabel")})]),
        _n("Repeat", {"source": "kernel.units"}, item=[_n("Stack", {"gap": 0}, children=[
            _n("Row", {"gap": 2}, children=[_n("Text", {"text": _f("$item.id"), "tone": "strong"}),
                                            _n("Text", {"text": _f("$item.purpose")}),
                                            _n("Status", {"text": _f("$item.stateLabel")})]),
            _n("Text", {"text": _f("$item.depsLabel"), "tone": "muted"}),
            _n("Text", {"text": _f("$item.artifactsLabel"), "tone": "muted"}, when={"fact": "$item.artifactsLabel", "truthy": True})])])])
    runtime_section = _n("Section", {"title": "执行记录", "tone": "surface"}, children=[
        _n("Row", {"gap": 2}, children=[_n("Metric", {"label": "步骤峰值内存", "value": _f("runtime.maxPeakTreeRssKb"), "unit": "KB"}),
                                        _n("Field", {"label": "运行环境", "value": _f("runtime.sandboxes")})]),
        _n("Repeat", {"source": "runtime.receipts", "empty": "尚无执行记录"}, item=[_n("Row", {"gap": 2}, children=[
            _n("Text", {"text": _f("$item.unitId"), "tone": "strong"}), _n("Text", {"text": _f("$item.capabilityId")}),
            _n("Status", {"text": _f("$item.status")}), _n("Field", {"label": "峰值 KB", "value": _f("$item.peakTreeRssKb")}),
            _n("Field", {"label": "耗时 ms", "value": _f("$item.durationMs")}),
            _n("Field", {"label": "运行环境", "value": _f("$item.sandboxLabel")})])])])
    if emphasis == "compare":
        kids += [runtime_section, kernel_section]
    else:
        kids += [kernel_section, runtime_section]
    kids.append(_n("Section", {"title": "分工与协作记录", "tone": "surface"}, children=[
        _n("Repeat", {"source": "organization.stations"}, item=[_n("Row", {"gap": 2}, children=[
            _n("Text", {"text": _f("$item.key"), "tone": "strong"}), _n("Status", {"text": _f("$item.state")}),
            _n("Field", {"label": "负责角色", "value": _f("$item.authoritySeat")}),
            _n("Field", {"label": "负责范围", "value": _f("$item.ownsLabel")})])]),
        _n("Disclosure", {"title": "协作记录", "open": False}, children=[
            _n("Repeat", {"source": "organization.board", "empty": "暂无协作记录"}, item=[_n("Text", {"text": _f("$item.text")})])])]))
    if v["deliverable"]["present"]:
        kids.append(_n("Section", {"title": "交付物", "tone": "surface"}, children=[
            _n("Field", {"label": "路径", "value": _f("deliverable.path")}),
            _n("Code", {"text": _f("deliverable.text"), "label": "交付物内容"}),
            _n("Field", {"label": "独立复核", "value": _f("deliverable.review")}, when={"fact": "deliverable.review", "truthy": True})]))
    kids.append(_n("Section", {"title": "进度保存与跨会话继续", "tone": "surface"}, children=[
        _n("Row", {"gap": 2}, children=[_n("Field", {"label": "保存序号", "value": _f("continuity.capsuleSeq")}),
                                        _n("Field", {"label": "保存完整性", "value": _f("continuity.capsuleIntegrity")})]),
        _n("Text", {"text": _f("continuity.lastHandoffLabel")}),
        _n("Button", {"label": "在新会话中继续", "tone": "secondary"}, action={"$action": "workspace.handoff"})]))
    controls = []
    if v["status"] not in ("completed", "blocked", "rejected"):
        if v["paused"]:
            controls.append(_n("Button", {"label": "恢复执行", "tone": "primary"}, action={"$action": "goal.resume"}))
        else:
            controls.append(_n("Button", {"label": "暂停", "tone": "secondary"}, action={"$action": "goal.pause"}))
        controls.append(_n("Button", {"label": "按当前目标重新规划", "tone": "ghost"}, action={"$action": "goal.replan"}))
    if controls:
        kids.append(_n("Row", {"gap": 2}, children=controls))
    return {"protocol": PROTOCOL, "basedOn": "server", "origin": "state-projection", "title": v["text"][:60],
            "root": _assign(_n("Stack", {"gap": 3}, children=kids))}


def action_ids(view: dict) -> list[str]:
    """与前端 workbenchFacts 生成的动作 id 一致，用于校验模型声明引用的 $action。"""
    ids = ["workspace.refresh", "goal.submit", "goal.close", "workspace.handoff", "workspace.verify"]
    if view["status"] not in ("completed", "blocked", "rejected"):
        ids.append("goal.resume" if view["paused"] else "goal.pause")
        ids.append("goal.replan")
    for u in view.get("unknownUnits", []):
        ids += ["unit.reconcile.done:" + u["id"], "unit.reconcile.failed:" + u["id"]]
    for d in view["decisions"]:
        if d["pending"]:
            ids += (["decision.approve:" + d["id"], "decision.reject:" + d["id"]] if d["approval"]
                    else ["decision.answer:" + d["id"]])
    return ids


def origin_text(p: dict) -> str:
    o = (p or {}).get("originDetail") or (p or {}).get("origin", "local_deterministic")
    label = {"model": "真实模型", "protocol_test_harness": "协议测试桩（非模型）",
             "local_deterministic": "本地确定性回退", "external": "外部提案"}.get(o, o)
    if o == "model" and p.get("model"):
        label += "（" + str(p.get("model")) + "）"
    if p and p.get("fallbackReason"):
        label += "，原因 " + str(p["fallbackReason"])
    return label


_DELTA_DOMAINS = (
    ("decision", "decisions"), ("authority", "authority"), ("paused", "authority"), ("revision", "authority"),
    ("acceptance", "acceptance"), ("phase", "phases"), ("commit", "deliverables"), ("handoff", "continuity"),
    ("env_tool", "candidate"), ("env_started", "status"), ("evidence", "progress"), ("receipt", "receipts"),
)


def event_delta(wb, gid: str, kind: str, fields: dict | None = None) -> dict:
    """SSE change 事件的轻量增量元数据：goalId、stateVersion、changedDomains。只描述变化域，不携带正文。"""
    domains = sorted({dom for token, dom in _DELTA_DOMAINS if token in str(kind)}) or ["status"]
    sv = (fields or {}).get("stateVersion")
    if sv is None:
        try:
            sv = int((read_json(wb.gdir(gid) / "meta.json", {}) or {}).get("stateVersion", 0))
        except Exception:  # noqa: BLE001
            sv = 0
    return {"goalId": gid, "stateVersion": int(sv or 0), "changedDomains": domains, "kind": kind}
