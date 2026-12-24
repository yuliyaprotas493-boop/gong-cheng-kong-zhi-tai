//! 生成式内核 · 编译流水线状态：各编译阶段共享的中间事实，以及查找/祖先/内存/问题序列化助手。

use crate::json::*;
use super::kernel_types::*;
use std::collections::{BTreeMap, BTreeSet};

pub(crate) struct CompileState {
    pub(crate) errors: Vec<Issue>,
    pub(crate) questions: Vec<Issue>,
    pub(crate) warnings: Vec<Issue>,
    pub(crate) goal: J,
    pub(crate) goal_id: String,
    pub(crate) objective: String,
    pub(crate) generation: u64,
    pub(crate) criteria: Vec<(String, String)>,
    pub(crate) deliverables: Vec<String>,
    pub(crate) auth: J,
    pub(crate) authorization_ref: String,
    pub(crate) allowed_effects: Vec<String>,
    pub(crate) forbidden_effects: Vec<String>,
    pub(crate) user_approvals: Vec<String>,
    pub(crate) allowed_caps: Vec<String>,
    pub(crate) allow_paid: bool,
    pub(crate) allow_subscription: bool,
    pub(crate) paused: bool,
    pub(crate) revoked: bool,
    pub(crate) budget: Option<u64>,
    pub(crate) spent: u64,
    pub(crate) committed: u64,
    pub(crate) max_units: usize,
    pub(crate) max_parallel: usize,
    pub(crate) memory_budget_mb: u64,
    pub(crate) now: Option<u64>,
    pub(crate) expires: Option<u64>,
    pub(crate) caps: BTreeMap<String, Capability>,
    pub(crate) proposal: J,
    pub(crate) units: Vec<Unit>,
    pub(crate) participants: BTreeMap<String, (String, Option<String>)>,
    pub(crate) formal_seats: Vec<String>,
    pub(crate) ids: BTreeSet<String>,
    pub(crate) waves: Vec<Vec<String>>,
    pub(crate) dag_ok: bool,
    pub(crate) total_cost: u64,
    pub(crate) cost_known: bool,
    pub(crate) unit_cost: BTreeMap<String, Option<u64>>,
    pub(crate) prior: J,
    pub(crate) prior_status: BTreeMap<String, Status>,
    pub(crate) prior_units: BTreeMap<String, J>,
    pub(crate) prior_spent_actual: u64,
    pub(crate) retained: Vec<String>,
    pub(crate) carried_running: Vec<String>,
    pub(crate) needs_reconcile: Vec<String>,
    pub(crate) already: u64,
    pub(crate) planned_new_cost: u64,
    pub(crate) relations: Vec<(String, String, String)>,
    pub(crate) wave_docs: Vec<J>,
    pub(crate) plan_units: Vec<J>,
    pub(crate) ready_now: Vec<String>,
    pub(crate) ok: bool,
    pub(crate) doc: J,
}

impl CompileState {
    pub(crate) fn new() -> Self {
        CompileState {
            errors: Vec::new(),
            questions: Vec::new(),
            warnings: Vec::new(),
            goal: J::Null,
            goal_id: String::new(),
            objective: String::new(),
            generation: 0,
            criteria: Vec::new(),
            deliverables: Vec::new(),
            auth: J::Null,
            authorization_ref: String::new(),
            allowed_effects: Vec::new(),
            forbidden_effects: Vec::new(),
            user_approvals: Vec::new(),
            allowed_caps: Vec::new(),
            allow_paid: false,
            allow_subscription: false,
            paused: false,
            revoked: false,
            budget: None,
            spent: 0,
            committed: 0,
            max_units: 0,
            max_parallel: 0,
            memory_budget_mb: 0,
            now: None,
            expires: None,
            caps: BTreeMap::new(),
            proposal: J::Null,
            units: Vec::new(),
            participants: BTreeMap::new(),
            formal_seats: Vec::new(),
            ids: BTreeSet::new(),
            waves: Vec::new(),
            dag_ok: false,
            total_cost: 0,
            cost_known: false,
            unit_cost: BTreeMap::new(),
            prior: J::Null,
            prior_status: BTreeMap::new(),
            prior_units: BTreeMap::new(),
            prior_spent_actual: 0,
            retained: Vec::new(),
            carried_running: Vec::new(),
            needs_reconcile: Vec::new(),
            already: 0,
            planned_new_cost: 0,
            relations: Vec::new(),
            wave_docs: Vec::new(),
            plan_units: Vec::new(),
            ready_now: Vec::new(),
            ok: false,
            doc: J::Null,
        }
    }

    pub(crate) fn unit_opt(&self, id: &str) -> Option<&Unit> {
        self.units.iter().find(|u| u.id == id)
    }

    pub(crate) fn unit(&self, id: &str) -> &Unit {
        self.unit_opt(id).expect("unit exists")
    }

    /// 祖先集合（用于审查独立性与失效传播）
    pub(crate) fn ancestors(&self, start: &str) -> BTreeSet<String> {
        let mut seen = BTreeSet::new();
        let mut stack = vec![start.to_string()];
        while let Some(x) = stack.pop() {
            if let Some(u) = self.unit_opt(&x) {
                for dd in &u.depends_on {
                    if seen.insert(dd.clone()) {
                        stack.push(dd.clone());
                    }
                }
            }
        }
        seen
    }

    pub(crate) fn unit_mem(&self, u: &Unit) -> u64 {
        u.memory_mb
            .or_else(|| u.capability.as_ref().and_then(|c| self.caps.get(c)).map(|c| c.memory_mb))
            .unwrap_or(0)
    }
}

pub(crate) fn issues_j(v: &Vec<Issue>) -> J {
    J::Arr(v.iter().map(|i| J::Obj(vec![("code".into(), s(i.code)), ("detail".into(), s(&i.detail))])).collect())
}
