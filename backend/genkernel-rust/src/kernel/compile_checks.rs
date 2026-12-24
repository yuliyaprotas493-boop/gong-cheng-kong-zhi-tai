//! 生成式内核 · 编译阶段：事实核验：能力/授权/费用（费用未知不按 0 计）、prior 现场保留与不重放、预算、验收覆盖与交付物、协作关系与独立审查。

use crate::json::*;
use super::kernel_types::*;
use super::compile_state::{issues_j, CompileState};
use std::collections::{BTreeMap, BTreeSet};

impl CompileState {
    pub(crate) fn run_checks(&mut self, input: &J) {
    // ---------- 能力 / 授权 / 费用 ----------
    self.total_cost = 0;
    self.cost_known = true;
    self.unit_cost = BTreeMap::new();
    for u in &self.units {
        let mut effects: BTreeSet<String> = u.effects.iter().cloned().collect();
        let mut cost = u.estimated_cost;
        match &u.capability {
            Some(cid) => match self.caps.get(cid) {
                None => self.errors.push(issue("unknown_capability", format!("单元 {} 使用未登记能力 {}", u.id, cid))),
                Some(c) => {
                    if !c.available {
                        self.errors.push(issue("capability_unavailable", format!("单元 {} 的能力 {} 当前不可用", u.id, cid)));
                    }
                    if !self.allowed_caps.is_empty() && !self.allowed_caps.iter().any(|x| x == cid) {
                        self.errors.push(issue("capability_not_authorized", format!("能力 {} 不在授权能力清单内（单元 {}）", cid, u.id)));
                    }
                    for e in &c.effects {
                        effects.insert(e.clone());
                    }
                    if c.billing == "metered" && !self.allow_paid {
                        self.errors.push(issue("paid_not_authorized", format!("单元 {} 使用计费能力 {}，但未授权付费", u.id, cid)));
                    }
                    if c.billing == "subscription" && !self.allow_subscription {
                        self.errors.push(issue("subscription_not_authorized", format!("单元 {} 使用订阅能力 {}，但未授权订阅", u.id, cid)));
                    }
                    if cost.is_none() {
                        cost = c.cost_micros;
                    }
                    if c.billing == "metered" && cost.is_none() {
                        self.cost_known = false;
                        self.errors.push(issue("cost_unknown", format!("计费能力 {} 费用未知，不按 0 计（单元 {}）", cid, u.id)));
                    }
                    if c.billing != "metered" && cost.is_none() {
                        cost = Some(0);
                    }
                    let _ = &c.carrier;
                }
            },
            None => {
                if cost.is_none() {
                    cost = Some(0);
                }
            }
        }
        for e in &effects {
            if self.forbidden_effects.iter().any(|x| x == e) {
                self.errors.push(issue("effect_forbidden", format!("单元 {} 需要被禁止的效果 {}", u.id, e)));
            } else if !self.allowed_effects.iter().any(|x| x == e) {
                self.errors.push(issue("effect_not_authorized", format!("单元 {} 需要未授权效果 {}", u.id, e)));
            }
            if RESERVED_USER_EFFECTS.contains(&e.as_str()) && !self.user_approvals.iter().any(|x| x == e) {
                self.questions.push(issue("user_decision_required", format!("单元 {} 的效果 {} 属于留给用户决定的事项", u.id, e)));
            }
        }
        if let Some(c) = cost {
            self.total_cost = self.total_cost.saturating_add(c);
        }
        self.unit_cost.insert(u.id.clone(), cost);
    }

    // ---------- 之前的现场（重规划/续接） ----------
    self.prior = input.get("prior").cloned().unwrap_or(J::Null);
    self.prior_status = BTreeMap::new();
    self.prior_units = BTreeMap::new();
    self.prior_spent_actual = 0;
    if matches!(self.prior, J::Obj(_)) {
        if let Some(pg) = self.prior.get("goalId").and_then(|v| v.as_str()) {
            if pg != self.goal_id {
                self.errors.push(issue("prior_goal_mismatch", format!("prior.goalId={} 与 self.goal.goalId={} 不一致", pg, self.goal_id)));
            }
        }
        if let Some(pg) = self.prior.get("intentGeneration").and_then(|v| v.as_u64()) {
            if self.generation < pg {
                self.errors.push(issue("stale_intent_generation", format!("intentGeneration {} 落后于现场 {}", self.generation, pg)));
            }
        }
        if let Some(J::Arr(a)) = self.prior.get("units") {
            for pu in a {
                let id = pu.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                let st = pu.get("status").and_then(|v| v.as_str()).and_then(Status::parse);
                match st {
                    Some(s) => {
                        self.prior_status.insert(id.clone(), s);
                    }
                    None => self.errors.push(issue("invalid_field", format!("prior 单元 {} 状态非法", id))),
                }
                self.prior_spent_actual = self.prior_spent_actual.saturating_add(pu.get("actualCostMicros").and_then(|v| v.as_u64()).unwrap_or(0));
                self.prior_units.insert(id, pu.clone());
            }
        }
    }

    // 已完成成果必须保留：done 单元若在新提案中缺失或被改写 → 拒绝。
    self.retained = Vec::new();
    self.carried_running = Vec::new();
    for (id, st) in &self.prior_status {
        match st {
            Status::Done => {
                match self.unit_opt(id) {
                    None => self.errors.push(issue("completed_work_dropped", format!("已完成单元 {} 在新结构中被丢弃", id))),
                    Some(u) => {
                        let p = &self.prior_units[id];
                        let same = ["purpose", "capability", "instruction"].iter().all(|k| {
                            p.get(k).and_then(|v| v.as_str()).unwrap_or("") == u.raw.get(k).and_then(|v| v.as_str()).unwrap_or("")
                        });
                        if same {
                            self.retained.push(id.clone());
                        } else {
                            self.errors.push(issue("completed_work_rewritten", format!("已完成单元 {} 被改写；应保留成果并新增单元", id)));
                        }
                    }
                }
            }
            Status::Running | Status::Unknown => {
                if !self.ids.contains(id) {
                    self.errors.push(issue("inflight_work_dropped", format!("执行中/结果未知单元 {} 不能从结构中移除", id)));
                } else {
                    self.carried_running.push(id.clone());
                }
            }
            _ => {}
        }
    }
    // 不重放：done 不再派发；unknown 不自动重试。
    self.needs_reconcile = Vec::new();

    // ---------- 预算 ----------
    self.already = self.spent.saturating_add(self.committed).saturating_add(self.prior_spent_actual);
    self.planned_new_cost = 0u64;
    for u in &self.units {
        if matches!(self.prior_status.get(&u.id), Some(Status::Done) | Some(Status::Running) | Some(Status::Unknown)) {
            continue;
        }
        self.planned_new_cost = self.planned_new_cost.saturating_add(self.unit_cost.get(&u.id).copied().flatten().unwrap_or(0));
    }
    if let Some(b) = self.budget {
        if self.already.saturating_add(self.planned_new_cost) > b {
            self.errors.push(issue(
                "budget_exceeded",
                format!("已花+承诺 {} + 新计划 {} 超过预算 {}", self.already, self.planned_new_cost, b),
            ));
        }
    } else if self.planned_new_cost > 0 {
        self.errors.push(issue("budget_missing", "计划包含费用但 authority 未给 budgetMicros"));
    }
    let new_unit_count = self.units.iter().filter(|u| !self.prior_status.contains_key(&u.id)).count()
        + self.units.iter().filter(|u| matches!(self.prior_status.get(&u.id), Some(Status::Failed) | Some(Status::Cancelled) | Some(Status::Pending))).count();
    if new_unit_count > self.max_units {
        self.errors.push(issue("unit_cap_exceeded", format!("需派发单元 {} 超过上限 {}", new_unit_count, self.max_units)));
    }

    // ---------- 验收覆盖与交付物 ----------
    let mut covered: BTreeSet<String> = BTreeSet::new();
    for u in &self.units {
        for a in &u.acceptance {
            if !self.criteria.iter().any(|(id, _)| id == a) {
                self.errors.push(issue("unknown_acceptance", format!("单元 {} 引用不存在的验收条目 {}", u.id, a)));
            }
            covered.insert(a.clone());
        }
    }
    for (id, _) in &self.criteria {
        if !covered.contains(id) {
            self.errors.push(issue("acceptance_uncovered", format!("验收条目 {} 没有任何单元负责", id)));
        }
    }
    let produced: BTreeSet<String> = self.units.iter().flat_map(|u| u.produces.iter().cloned()).collect();
    for d in &self.deliverables {
        if !produced.contains(d) {
            self.errors.push(issue("deliverable_unproduced", format!("交付物 {} 没有任何单元产出", d)));
        }
    }

    // ---------- 协作关系（开放关系名）与独立审查 ----------
    self.relations = Vec::new();
    if let Some(J::Arr(a)) = self.proposal.get("relations") {
        if a.len() > MAX_RELATIONS {
            self.errors.push(issue("too_large", "relations 过多"));
        }
        for r in a.iter().take(MAX_RELATIONS) {
            let f = req_str(r, "from", "relation", &mut self.errors);
            let t = req_str(r, "to", "relation", &mut self.errors);
            let k = req_str(r, "kind", "relation", &mut self.errors);
            for x in [&f, &t] {
                if !self.ids.contains(x) && !self.participants.contains_key(x) {
                    self.errors.push(issue("relation_endpoint_missing", format!("关系端点 {} 不是单元或参与者", x)));
                }
            }
            self.relations.push((f, t, k));
        }
    }
    let independent_review_required = self.goal.get("independentReview").and_then(|v| v.as_bool()).unwrap_or(false);
    let reviewers: Vec<&Unit> = self.units.iter().filter(|u| u.reviews.is_some()).collect();
    for r in &reviewers {
        let target = r.reviews.clone().unwrap();
        if !self.ids.contains(&target) {
            self.errors.push(issue("review_target_missing", format!("审查单元 {} 的对象 {} 不存在", r.id, target)));
            continue;
        }
        if !self.ancestors(&r.id).contains(&target) {
            self.errors.push(issue("review_not_after_target", format!("审查单元 {} 必须（传递）依赖被审查单元 {}", r.id, target)));
        }
        let t = self.unit(&target);
        match (&r.participant, &t.participant) {
            (Some(a), Some(b)) if a == b => {
                self.errors.push(issue("review_not_independent", format!("审查单元 {} 与被审查单元 {} 是同一执行者 {}", r.id, target, a)));
            }
            (None, _) | (_, None) => {
                self.warnings.push(issue("review_independence_unproven", format!("审查单元 {} 或对象 {} 未标明执行者，独立性需宿主核对", r.id, target)));
            }
            _ => {}
        }
    }
    if independent_review_required {
        // 每个交付物的产出单元都须被某个独立审查单元覆盖
        for d in &self.deliverables {
            let producers: Vec<&Unit> = self.units.iter().filter(|u| u.produces.iter().any(|x| x == d)).collect();
            for p in producers {
                if !reviewers.iter().any(|r| r.reviews.as_deref() == Some(p.id.as_str())) {
                    self.errors.push(issue("independent_review_missing", format!("交付物 {} 的产出单元 {} 缺少独立审查", d, p.id)));
                }
            }
        }
        if self.deliverables.is_empty() && reviewers.is_empty() {
            self.errors.push(issue("independent_review_missing", "目标要求独立审查，但结构中没有审查单元"));
        }
    }

    }
}
