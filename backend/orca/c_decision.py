"""Authenticated owner view only. No dispatch, permission inference or history writes."""
from pathlib import Path
import time

import decision_host as host
import decision_samples
import owner_memory as notes


# Exact host domains, never instructions or the contents of personal notes.
_DOMAINS = {
    "战略": ("战略", "长期方向", "长期收益与当前行动一致或差异已明确"),
    "技术": ("技术", "工程", "复现实测已覆盖关键约束"),
    "商业": ("商业", "经营", "收益、成本及承受上限已核实"),
    "用户": ("用户", "体验", "用户证据已能区分备选方案"),
    "组织": ("组织", "协作", "责任、授权与交接条件已明确"),
}
_STOP = {
    "stable": "权重区间内结论稳定，无需追加咨询",
    "blocked": "没有可行方案，先处理硬约束",
    "unknown": "缺少评估数据，先补证据",
    "covered": "已有可复用的独立意见",
    "no_change": "不会改变行动",
    "unauthorized": "未授权追加咨询",
    "limit": "预留执行和复核额度后，咨询余量不足",
    "pending": "合同已登记咨询步骤，交付状态以任务回执为准",
    "no_peer": "没有登记可用的独立咨询组合",
    "check": "仅有咨询候选，尚未核对登记",
}


_QUESTIONS = {
    "战略": "长期优先时，选择会怎样改变？",
    "技术": "相同输入下，哪种方案能复现结果且满足关键约束？",
    "商业": "计入失败和返工成本后，哪种方案仍有净收益？",
    "用户": "哪些使用记录足以区分两种方案的实际体验？",
    "组织": "哪种方案的执行、独审与交接都有明确负责人？",
}


def _cap(rule):
    whole, fraction = divmod(rule["cap"], 1_000_000)
    amount = f"{whole}.{fraction:06d}".rstrip("0").rstrip(".")
    unit = {"CNY": "元", "USD": "美元", "CREDIT": "额度单位"}[rule["unit"]]
    return f"{amount} {unit}"


def _routes(domain, rooms, safety, rule=None):
    """Explain the sealed professional comparison without using personal choices."""
    professional = rooms["professional"]
    plan = rooms["consultation"]
    stop = _STOP[plan["reason"]]
    result = []
    items = professional["assessments"]
    names = {c["name"]: f"方案{i}" if rooms.get("responseState") in ("once", "withdrawn")
             else c["name"] for i, c in enumerate(items, 1)}
    options = "与".join(f"「{name}」" for name in names.values())
    recommendation = professional["recommendation"]
    excluded = professional["excluded"]
    cost = "查看建议不新增调用或费用。"
    if rule:
        cost += f"整份委托上限 {_cap(rule)}，本建议不增加额度。"
    if plan.get("planned"):
        cost += f"合同内已登记 {plan['planned']} 个咨询步骤。"

    def add(name, reason, condition, question, focus, change=None):
        evidence = [f"{names[c['name']]}依据「{'、'.join(c['evidence'])}」" for c in focus]
        failures = [f"{names[c['name']]}被否决的依据是{c['veto']}" if c.get("veto")
                    else f"{names[c['name']]}的潜在失败情形为「{c['failure']}」" for c in focus]
        changes = [f"{names[c['name']]}遇到「{c['reopen']}」时重新评估" for c in focus]
        result.append(dict(name=name + "研究院", reason=reason, stop=condition, question=question,
                           evidence=evidence, counterexample="。".join(failures) or None,
                           changeIf=change or "。".join(changes) or None, cost=cost))

    change = None
    if professional.get("boundaries"):
        change = "。".join(f"长期权重越过 {b['weight']} 时，重新比较「{names[b['before']]}」和「{names[b['after']]}」"
                           for b in professional["boundaries"] if b["before"] in names and b["after"] in names)
    add("选择与取舍", "核对可行方案的短期、长期收益与反转条件", stop,
        f"{options}之间的取舍，会因哪些证据而改变？", items, change)
    if professional["reason"] == "sensitive" or excluded:
        focus = [c for c in items if c["name"] in excluded] or items
        add("反方", "权重可能改变结论或有方案被排除，核查反例", stop,
            f"哪些证据足以推翻对{options}的原判断？", focus, change)
    vetoed = [c for c in items if c.get("veto")]
    if professional["reason"] in ("blocked", "unknown") or vetoed or (
            safety and (safety["critical"] or safety.get("mustEscalate"))):
        escalate = safety and safety.get("mustEscalate") and not safety.get("escalated")
        add("风险", "应升级的风险尚未登记处理" if escalate else "存在证据缺口、硬约束或关键风险",
            "风险已排除或已转交有权人处理", f"{options}各有哪些不可接受的失败条件？",
            vetoed or items, "转交有权人处理，核实处理记录后再评估" if escalate else None)
    for name, (primary, alias, condition) in _DOMAINS.items():
        if domain in (primary, alias) or (
                name == "战略" and professional["long_term"] and professional["long_term"] != recommendation):
            add(name, "核对本领域的方案依据，未接入独立研究结果" if domain in (primary, alias)
                else "长期最优与当前建议有差异", condition + "时停止",
                f"比较{options}，{_QUESTIONS[name]}", items, change if name == "战略" else None)
    views = rooms.get("culture", {}).get("views")
    if views:
        # No cultural material may influence the professional routes or their budgets.
        result.append(dict(name="玄学研究院", reason="仅参考已授权的文化资料，独立于专业判断",
                           stop="资料失效或撤回即停止", question="哪些文化解释有来源，适用限制是什么？",
                           evidence=[f"{v['source']}（第 {v['version']} 版）" for v in views],
                           counterexample="。".join(v["disagreement"] for v in views if v.get("disagreement")) or None,
                           changeIf=None, cost="仅查看现有资料，不进入执行与预算。"))
    return result


def _cognition(db, rule, goal, decision, rooms, memories):
    facts = {
        "目标": "本次委托验收要求：" + "、".join(dict.fromkeys(c["criterion"] for c in rule["criteria"])),
        "偏好": "可用历史不足、冲突或已失效，暂不推断。",
        "取舍": "未保留本次项目选择。",
        "边界": f"本次文本委托授权上限 {_cap(rule)}，允许返工 {rule.get('repairLimit', 0)} 次。",
        "经验": "没有已授权的经验笔记。",
    }
    refs = {name: [] for name in facts}
    annotated = set()
    personal = rooms.get("personal")
    if personal:
        sample = decision["prediction"]["personal"]
        facts["偏好"] = (f"封存时推测倾向「{personal}」，依据同类选择 {sample['examples']} 次，"
                       f"其中反例 {sample['counterexamples']} 次。仅供参考。")
    review = {"once": "仅此次选择，不纳入学习。", "withdrawn": "选择已撤回，不参与复盘。"
              }.get(rooms["responseState"], "暂无可复盘的独立选择。")
    # Intersect with the filtered owner view. Scope labels alone never grant recall.
    allowed = {(n["id"], n["version"]) for n in memories if not n.get("withdrawOnly")}
    audience = notes._audience(host._scope(rule, "cognition"))
    choice = host.ledger._digest("choice", decision["key"])
    current = int(time.time())
    if rooms["responseState"] == "project":
        scope = host._scope(rule)
        rows = decision_samples._rows(db, scope, current, request=rule["request"])
        if rows and rows[0]["goal"] == goal and rows[0]["id"] == choice and (choice, rows[0]["version"]) in allowed:
            # Use the same exposure checks as offline evaluation, including legacy receipts.
            path, _ = host.ledger._partition(db, scope.owner, scope.project)
            with host.ledger._open(path) as ledger:
                case = decision_samples._case(ledger, rows[0], scope)
            facts["取舍"] = "本次项目选择：" + case.choice
            refs["取舍"].append(choice)
            if case.influenced:
                review = "选择前看过建议或曝光记录不完整，不计入独立命中率。"
            elif case.corrected:
                review = "本人已纠正选择，仅作后续参考，不计入独立命中率。"
            elif personal:
                review = "个人预测与盲选" + ("一致。" if personal == case.choice else "不同，保留为反例。")
            else:
                review = "已保留盲选，缺少有效个人预测，无法比较。"
    with notes._store(db, goal) as conn:
        for note in conn.execute(notes._CURRENT + " AND audience=? AND known<=? ORDER BY known DESC,id",
                                 (goal, audience, current)):
            name = note["scope"]
            if name in facts and (note["id"], note["version"]) in allowed:
                if name not in annotated:
                    refs[name].append(note["id"])
                    annotated.add(name)
                    annotation = f"{note['source']}（第 {note['version']} 版）：{note['text']}"
                    if name in ("目标", "边界") or (name == "取舍" and choice in refs[name]):
                        facts[name] += "；个人记录：" + annotation
                    else:
                        facts[name] = annotation
    return [dict(name=k, basis=v, refs=refs[k]) for k, v in facts.items()], review


def project(config, row, *, rooms=None, memories=None):
    """Reuse a fresh trusted owner_brief view, or reload it for a standalone local read."""
    rule, db = row.get("delegation"), config["db"]
    if (not rule or rule["mode"] != "execute" or rule["expires"] <= time.time()
            or Path(rule["ledger"]).resolve() != Path(db).resolve()
            or Path(rule["root"]).resolve() != Path(config["dataDir"]).resolve()):
        return None
    if rooms is None:
        from channel_tasks import ChannelTasks
        import mobile_goal
        root = ChannelTasks.goal_view(db, row["id"]).get_task(row["id"])
        path = root["goalContract"]["delegationBinding"]["config"]
        live, enrolled, _, loaded = mobile_goal._access(
            path, row["id"], row["authorizationDigest"], readonly=True, observe_only=True)
        if live != config or enrolled != row:
            return None
        brief = dict(memories=notes.list_items(db, row["id"]))
        rooms = host.project(db, row, brief, loaded[1]["contract"]["steps"], config_path=path)
        memories = brief["memories"]
    if not rooms or rooms.get("blind"):
        return None
    record = host._binding(db, row)
    if not record or record["response_token"] != rooms["version"]:
        return None
    decision, state, _, visible = host._advice(db, row, record)
    if not visible or state != rooms["responseState"]:
        return None
    cognition, review = _cognition(db, rule, row["id"], decision, rooms, memories or ())
    import research_evidence
    consultation = research_evidence.project(config, row, rooms["consultation"]["planned"])
    return dict(cognition=cognition, consultation=consultation, research=_routes(decision["prediction"]["domain"], rooms,
                                                      decision.get("safety"), rule), review=review)
