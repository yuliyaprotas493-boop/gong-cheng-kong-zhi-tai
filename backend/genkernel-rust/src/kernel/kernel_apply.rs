//! 生成式内核 · 状态更新：把真实执行回执应用到已准入方案，产出可持久化、可跨会话接手的现场（含合法状态迁移、摘要校验、不重放）。

use crate::json::*;
use super::kernel_types::*;
use std::collections::BTreeMap;

pub fn apply(input: &J) -> CompileOutput {
    let mut errors: Vec<Issue> = Vec::new();
    let plan = input.get("plan").cloned().unwrap_or(J::Null);
    if plan.get("kind").and_then(|v| v.as_str()) != Some("genkernel.plan") {
        errors.push(issue("invalid_field", "plan 必须是 genkernel compile 的输出"));
    }
    if plan.get("verdict").and_then(|v| v.as_str()) != Some("admitted") {
        errors.push(issue("plan_not_admitted", "只有 admitted 的方案可以接收执行回执"));
    }
    let exec_units: Vec<J> = plan.get("execution").and_then(|e| e.get("units")).and_then(|u| u.as_arr()).map(|a| a.to_vec()).unwrap_or_default();
    let mut status: BTreeMap<String, Status> = BTreeMap::new();
    let mut cost: BTreeMap<String, u64> = BTreeMap::new();
    let mut artifacts: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut deps: BTreeMap<String, Vec<String>> = BTreeMap::new();
    for eu in &exec_units {
        let id = eu.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let st = match eu.get("state").and_then(|v| v.as_str()).unwrap_or("waiting") {
            "done" => Status::Done,
            "running" => Status::Running,
            "unknown" => Status::Unknown,
            "cancelled" => Status::Cancelled,
            _ => Status::Pending,
        };
        status.insert(id.clone(), st);
        deps.insert(id.clone(), str_list(eu.get("dependsOn"), "dependsOn", &mut errors));
        cost.insert(id, 0);
    }
    let goal_id = plan.get("goalId").and_then(|v| v.as_str()).unwrap_or("").to_string();
    let mut generation = plan.get("intentGeneration").and_then(|v| v.as_u64()).unwrap_or(1);
    let mut history: Vec<J> = Vec::new();
    if let Some(prev) = input.get("state") {
        if prev.get("kind").and_then(|v| v.as_str()) != Some("genkernel.state") {
            errors.push(issue("invalid_field", "state 必须是 genkernel.state"));
        }
        if prev.get("goalId").and_then(|v| v.as_str()) != Some(goal_id.as_str()) {
            errors.push(issue("prior_goal_mismatch", "state 与 plan 的 goalId 不一致"));
        }
        if let Some(g) = prev.get("intentGeneration").and_then(|v| v.as_u64()) {
            generation = generation.max(g);
        }
        if let Some(J::Arr(a)) = prev.get("units") {
            for pu in a {
                let id = pu.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                if let Some(st) = pu.get("status").and_then(|v| v.as_str()).and_then(Status::parse) {
                    // 现场状态优先于方案初始状态：已记录的事实不被方案覆盖
                    if status.contains_key(&id) {
                        status.insert(id.clone(), st);
                    }
                }
                cost.insert(id.clone(), pu.get("actualCostMicros").and_then(|v| v.as_u64()).unwrap_or(0));
                artifacts.insert(id, str_list(pu.get("artifactRefs"), "artifactRefs", &mut errors));
            }
        }
        if let Some(J::Arr(h)) = prev.get("history") {
            history = h.clone();
        }
        // 摘要校验：现场被改动则拒绝
        if let Some(d) = prev.get("stateDigest").and_then(|v| v.as_str()) {
            let mut body = prev.clone();
            if let J::Obj(m) = &mut body {
                m.retain(|(k, _)| k != "stateDigest");
            }
            if digest_of(&body) != d {
                errors.push(issue("state_digest_mismatch", "现场摘要不匹配，疑似被修改或损坏"));
            }
        }
    }
    let receipts = input.get("receipts").and_then(|v| v.as_arr()).map(|a| a.to_vec()).unwrap_or_default();
    let mut seq = history.len() as u64;
    for r in &receipts {
        let id = r.get("unitId").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let outcome = r.get("outcome").and_then(|v| v.as_str()).unwrap_or("");
        if !status.contains_key(&id) {
            errors.push(issue("unknown_unit", format!("回执指向不存在的单元 {}", id)));
            continue;
        }
        let cur = status[&id].clone();
        let next = match outcome {
            "started" => Some(Status::Running),
            "done" => Some(Status::Done),
            "failed" => Some(Status::Failed),
            "unknown" => Some(Status::Unknown),
            "cancelled" => Some(Status::Cancelled),
            _ => None,
        };
        let next = match next {
            Some(n) => n,
            None => {
                errors.push(issue("invalid_outcome", format!("回执 outcome 非法: {}", outcome)));
                continue;
            }
        };
        let allowed = match (&cur, &next) {
            (Status::Done, _) => false,                    // 已完成是事实，不可改写
            (Status::Unknown, Status::Running) => false,   // 结果未知不重放
            (Status::Unknown, Status::Done) | (Status::Unknown, Status::Failed) => true, // 对账后落定
            (Status::Pending, _) => {
                // 依赖必须已完成
                next != Status::Pending && deps[&id].iter().all(|d| status.get(d) == Some(&Status::Done))
            }
            (Status::Running, Status::Running) => false,
            (Status::Running, _) => true,
            (Status::Failed, Status::Running) => deps[&id].iter().all(|d| status.get(d) == Some(&Status::Done)),
            (Status::Cancelled, _) => false,
            _ => false,
        };
        if !allowed {
            errors.push(issue(
                "illegal_transition",
                format!("单元 {} 不能从 {} 变为 {}（依赖未完成、已完成不可改写或结果未知不重放）", id, cur.name(), next.name()),
            ));
            continue;
        }
        status.insert(id.clone(), next.clone());
        if let Some(c) = r.get("actualCostMicros").and_then(|v| v.as_u64()) {
            let e = cost.entry(id.clone()).or_insert(0);
            *e = e.saturating_add(c);
        }
        let arts = str_list(r.get("artifactRefs"), "artifactRefs", &mut errors);
        if !arts.is_empty() {
            artifacts.entry(id.clone()).or_default().extend(arts);
        }
        seq += 1;
        history.push(J::Obj(vec![
            ("seq".into(), n(seq)),
            ("unitId".into(), s(&id)),
            ("from".into(), s(cur.name())),
            ("to".into(), s(next.name())),
        ]));
    }
    let spent: u64 = cost.values().sum();
    let budget = plan.get("budget").and_then(|b| b.get("budgetMicros")).and_then(|v| v.as_u64());
    if let Some(bd) = budget {
        if spent > bd {
            errors.push(issue("budget_exceeded", format!("实际花费 {} 超过预算 {}", spent, bd)));
        }
    }
    let all_done = !status.is_empty() && status.values().all(|s| *s == Status::Done);
    let units_j: Vec<J> = exec_units
        .iter()
        .map(|eu| {
            let id = eu.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
            J::Obj(vec![
                ("id".into(), s(&id)),
                ("purpose".into(), eu.get("purpose").cloned().unwrap_or(J::Null)),
                ("capability".into(), eu.get("capability").cloned().unwrap_or(J::Null)),
                ("instruction".into(), J::Null),
                ("status".into(), s(status.get(&id).map(|x| x.name()).unwrap_or("pending"))),
                ("actualCostMicros".into(), n(*cost.get(&id).unwrap_or(&0))),
                ("artifactRefs".into(), arr_str(artifacts.get(&id).map(|v| v.as_slice()).unwrap_or(&[]))),
            ])
        })
        .collect();
    // 保存提案原文中的 instruction/capability，便于重规划比对已完成单元是否被改写
    let proposal_units = plan.get("proposal").and_then(|p| p.get("units")).and_then(|x| x.as_arr()).map(|a| a.to_vec()).unwrap_or_default();
    let units_j: Vec<J> = units_j
        .into_iter()
        .map(|uj| {
            let id = uj.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
            let pu = proposal_units.iter().find(|p| p.get("id").and_then(|v| v.as_str()) == Some(id.as_str()));
            if let J::Obj(mut m) = uj {
                for k in ["instruction", "capability", "purpose"] {
                    if let Some(v) = pu.and_then(|p| p.get(k)) {
                        if let Some(slot) = m.iter_mut().find(|(a, _)| a == k) {
                            slot.1 = v.clone();
                        }
                    }
                }
                J::Obj(m)
            } else {
                uj
            }
        })
        .collect();
    let ready: Vec<String> = status
        .iter()
        .filter(|(id, st)| {
            (**st == Status::Pending || **st == Status::Failed)
                && deps[*id].iter().all(|d| status.get(d) == Some(&Status::Done))
        })
        .map(|(id, _)| id.clone())
        .collect();
    let ok = errors.is_empty();
    let issues_j = J::Arr(errors.iter().map(|i| J::Obj(vec![("code".into(), s(i.code)), ("detail".into(), s(&i.detail))])).collect());
    let mut state = J::Obj(vec![
        ("schema".into(), s(SCHEMA)),
        ("kind".into(), s("genkernel.state")),
        ("goalId".into(), s(&goal_id)),
        ("intentGeneration".into(), n(generation)),
        ("structureDigest".into(), plan.get("structureDigest").cloned().unwrap_or(J::Null)),
        ("accepted".into(), b(ok)),
        ("errors".into(), issues_j),
        ("units".into(), J::Arr(units_j)),
        ("readyNow".into(), arr_str(&ready)),
        ("spentMicros".into(), n(spent)),
        ("allDone".into(), b(all_done)),
        ("history".into(), J::Arr(history)),
        ("proposal".into(), plan.get("proposal").cloned().unwrap_or(J::Null)),
    ]);
    let d = digest_of(&state);
    if let J::Obj(m) = &mut state {
        m.push(("stateDigest".into(), s(&d)));
    }
    CompileOutput { ok, doc: state }
}

pub fn parse_request(src: &str) -> Result<J, String> {
    if src.len() > MAX_INPUT_BYTES {
        return Err(format!("输入 {} 字节超过上限 {}", src.len(), MAX_INPUT_BYTES));
    }
    parse(src)
}

