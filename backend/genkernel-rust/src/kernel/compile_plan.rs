//! 生成式内核 · 编译阶段：执行方案生成：波次并行内存峰值（8GB 单机）、各单元状态与动作（done 保留、unknown 待核对不重放）、裁决与方案文档。

use crate::json::*;
use super::kernel_types::*;
use super::compile_state::{issues_j, CompileState};
use std::collections::{BTreeMap, BTreeSet};

impl CompileState {
    pub(crate) fn build_plan(&mut self, _input: &J) -> CompileOutput {
    // ---------- 内存（8GB 单机）：同一波次并行内存之和 ----------
    self.wave_docs = Vec::new();
    for (i, w) in self.waves.iter().enumerate() {
        // 并行宽度受 maxParallel 限制，按宽度切批估算峰值
        let mut mems: Vec<u64> = w.iter().filter_map(|id| self.unit_opt(id).map(|u| self.unit_mem(u))).collect();
        mems.sort_unstable_by(|a, b| b.cmp(a));
        let peak: u64 = mems.iter().take(self.max_parallel).sum();
        if peak > self.memory_budget_mb {
            self.errors.push(issue("memory_budget_exceeded", format!("第 {} 波并行峰值内存 {}MB 超过 {}MB", i + 1, peak, self.memory_budget_mb)));
        }
        self.wave_docs.push(J::Obj(vec![
            ("wave".into(), n(i as u64 + 1)),
            ("units".into(), arr_str(w)),
            ("parallelPeakMemoryMb".into(), n(peak)),
        ]));
    }

    // ---------- 执行方案 ----------
    self.plan_units = Vec::new();
    self.ready_now = Vec::new();
    let done_set: BTreeSet<String> = self.prior_status.iter().filter(|(_, s)| **s == Status::Done).map(|(k, _)| k.clone()).collect();
    for u in &self.units {
        let prior_s = self.prior_status.get(&u.id).cloned();
        let (state, action) = match &prior_s {
            Some(Status::Done) => ("done", "retain"),
            Some(Status::Running) => ("running", "await_result"),
            Some(Status::Unknown) => {
                self.needs_reconcile.push(u.id.clone());
                ("unknown", "reconcile_do_not_replay")
            }
            Some(Status::Cancelled) => ("cancelled", "do_not_dispatch"),
            _ => {
                let blocked_by: Vec<&String> = u.depends_on.iter().filter(|d| !done_set.contains(*d)).collect();
                let dep_failed = u.depends_on.iter().any(|d| {
                    matches!(self.prior_status.get(d), Some(Status::Failed) | Some(Status::Cancelled) | Some(Status::Unknown))
                });
                if dep_failed {
                    ("blocked", "blocked_by_failed_or_unknown_dependency")
                } else if blocked_by.is_empty() {
                    self.ready_now.push(u.id.clone());
                    ("ready", if matches!(prior_s, Some(Status::Failed)) { "retry_allowed_after_known_failure" } else { "dispatch" })
                } else {
                    ("waiting", "wait_dependencies")
                }
            }
        };
        let cap = u.capability.as_ref().and_then(|c| self.caps.get(c));
        self.plan_units.push(J::Obj(vec![
            ("id".into(), s(&u.id)),
            ("kind".into(), s(&u.kind)),
            ("purpose".into(), s(&u.purpose)),
            ("dependsOn".into(), arr_str(&u.depends_on)),
            ("capability".into(), u.capability.as_deref().map(s).unwrap_or(J::Null)),
            ("carrier".into(), cap.map(|c| s(&c.carrier)).unwrap_or(J::Null)),
            ("participant".into(), u.participant.as_deref().map(s).unwrap_or(J::Null)),
            ("state".into(), s(state)),
            ("action".into(), s(action)),
            ("estimatedCostMicros".into(), self.unit_cost.get(&u.id).copied().flatten().map(n).unwrap_or(J::Null)),
            ("memoryMb".into(), n(self.unit_mem(u))),
            ("produces".into(), arr_str(&u.produces)),
            ("acceptance".into(), arr_str(&u.acceptance)),
            ("reviews".into(), u.reviews.as_deref().map(s).unwrap_or(J::Null)),
        ]));
    }
    self.ready_now.truncate(self.max_parallel);

    let structure_digest = digest_of(&self.proposal);
    let ok = self.errors.is_empty() && self.questions.is_empty();
    self.ok = ok;
    let verdict = if !self.errors.is_empty() {
        "rejected"
    } else if !self.questions.is_empty() {
        "needs_user_decision"
    } else {
        "admitted"
    };

    // 变化说明（供前端/连续性路呈现）：相对 prior 新增、保留、移除
    let added: Vec<String> = self.units.iter().filter(|u| !self.prior_units.contains_key(&u.id)).map(|u| u.id.clone()).collect();
    let removed: Vec<String> = self.prior_units.keys().filter(|k| !self.ids.contains(*k)).cloned().collect();

    self.doc = J::Obj(vec![
        ("schema".into(), s(SCHEMA)),
        ("kind".into(), s("genkernel.plan")),
        ("goalId".into(), s(&self.goal_id)),
        ("objective".into(), s(&self.objective)),
        ("intentGeneration".into(), n(self.generation)),
        ("authorizationRef".into(), s(&self.authorization_ref)),
        ("verdict".into(), s(verdict)),
        ("structureDigest".into(), s(&structure_digest)),
        ("errors".into(), issues_j(&self.errors)),
        ("userDecisions".into(), issues_j(&self.questions)),
        ("warnings".into(), issues_j(&self.warnings)),
        (
            "budget".into(),
            J::Obj(vec![
                ("budgetMicros".into(), self.budget.map(n).unwrap_or(J::Null)),
                ("alreadySpentOrCommittedMicros".into(), n(self.already)),
                ("plannedNewCostMicros".into(), n(self.planned_new_cost)),
                ("costFullyKnown".into(), b(self.cost_known)),
            ]),
        ),
        (
            "execution".into(),
            J::Obj(vec![
                ("waves".into(), J::Arr(self.wave_docs.clone())),
                ("readyNow".into(), arr_str(if ok { &self.ready_now[..] } else { &[] })),
                ("maxParallel".into(), n(self.max_parallel as u64)),
                ("units".into(), J::Arr(self.plan_units.clone())),
                ("needsReconcile".into(), arr_str(&self.needs_reconcile)),
            ]),
        ),
        (
            "structure".into(),
            J::Obj(vec![
                ("unitCount".into(), n(self.units.len() as u64)),
                ("participantCount".into(), n(self.participants.len() as u64)),
                (
                    "relations".into(),
                    J::Arr(self.relations.iter().map(|(f, t, k)| J::Obj(vec![("from".into(), s(f)), ("to".into(), s(t)), ("kind".into(), s(k))])).collect()),
                ),
                ("participants".into(), self.proposal.get("participants").cloned().unwrap_or(J::Arr(vec![]))),
            ]),
        ),
        (
            "evolution".into(),
            J::Obj(vec![
                ("retainedCompleted".into(), arr_str(&self.retained)),
                ("carriedInFlight".into(), arr_str(&self.carried_running)),
                ("added".into(), arr_str(&added)),
                ("removed".into(), arr_str(&removed)),
            ]),
        ),
        ("proposal".into(), self.proposal.clone()),
    ]);
    CompileOutput { ok: self.ok, doc: self.doc.clone() }
}

}
