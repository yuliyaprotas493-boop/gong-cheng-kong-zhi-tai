//! 生成式内核 · 编译阶段：输入解析：请求 schema、目标与验收条目、宿主授权边界（保留效果默认禁止、暂停/撤销/过期）、能力目录事实、模型生成的提案单元与参与者。

use crate::json::*;
use super::kernel_types::*;
use super::compile_state::{issues_j, CompileState};
use std::collections::{BTreeMap, BTreeSet};

impl CompileState {
    pub(crate) fn parse_intake(&mut self, input: &J) {

    if !matches!(input, J::Obj(_)) {
        self.errors.push(issue("malformed", "请求必须是 JSON 对象"));
    }
    match input.get("schema").and_then(|v| v.as_str()) {
        Some(SCHEMA) => {}
        Some(other) => self.errors.push(issue("schema_mismatch", format!("schema 应为 {}，收到 {}", SCHEMA, other))),
        None => self.errors.push(issue("schema_mismatch", format!("缺少 schema={}", SCHEMA))),
    }

    // ---------- 目标 ----------
    self.goal = input.get("goal").cloned().unwrap_or(J::Null);
    self.goal_id = req_str(&self.goal, "goalId", "goal", &mut self.errors);
    self.objective = req_str(&self.goal, "objective", "goal", &mut self.errors);
    self.generation = match self.goal.get("intentGeneration") {
        None => 1,
        Some(v) => v.as_u64().unwrap_or_else(|| {
            self.errors.push(issue("invalid_field", "goal.intentGeneration 必须是非负整数"));
            0
        }),
    };
    self.criteria = match self.goal.get("acceptance") {
        Some(J::Arr(a)) if !a.is_empty() => a
            .iter()
            .map(|c| {
                let id = req_str(c, "id", "acceptance", &mut self.errors);
                let st = c.get("statement").and_then(|v| v.as_str()).unwrap_or("").to_string();
                (id, st)
            })
            .collect(),
        Some(J::Str(s)) if !s.trim().is_empty() => vec![("acceptance".to_string(), s.clone())],
        _ => {
            self.errors.push(issue("missing_field", "goal.acceptance 必须是非空文本或 [{id,statement}]"));
            vec![]
        }
    };
    {
        let mut seen = BTreeSet::new();
        for (id, _) in &self.criteria {
            if !seen.insert(id.clone()) {
                self.errors.push(issue("duplicate_entry", format!("验收条目重复 {}", id)));
            }
        }
    }
    self.deliverables = str_list(self.goal.get("deliverables"), "goal.deliverables", &mut self.errors);

    // ---------- 授权边界（来自 D 阶段授权事实，内核不自行扩大） ----------
    self.auth = input.get("authority").cloned().unwrap_or(J::Null);
    if !matches!(self.auth, J::Obj(_)) {
        self.errors.push(issue("missing_field", "缺少 authority（授权边界必须由宿主提供，提案不能自带授权）"));
    }
    self.authorization_ref = req_str(&self.auth, "authorizationRef", "authority", &mut self.errors);
    self.allowed_effects = str_list(self.auth.get("allowedEffects"), "authority.allowedEffects", &mut self.errors);
    self.forbidden_effects = str_list(self.auth.get("forbiddenEffects"), "authority.forbiddenEffects", &mut self.errors);
    for e in RESERVED_USER_EFFECTS {
        if !self.forbidden_effects.iter().any(|x| x == e) && !self.allowed_effects.iter().any(|x| x == e) {
            // 未明确授权的保留效果默认禁止
            self.forbidden_effects.push(e.to_string());
        }
    }
    self.user_approvals = str_list(self.auth.get("userApprovals"), "authority.userApprovals", &mut self.errors);
    self.allowed_caps = str_list(self.auth.get("allowedCapabilities"), "authority.allowedCapabilities", &mut self.errors);
    self.allow_paid = self.auth.get("allowPaid").and_then(|v| v.as_bool()).unwrap_or(false);
    self.allow_subscription = self.auth.get("allowSubscription").and_then(|v| v.as_bool()).unwrap_or(false);
    self.paused = self.auth.get("paused").and_then(|v| v.as_bool()).unwrap_or(false);
    self.revoked = self.auth.get("revoked").and_then(|v| v.as_bool()).unwrap_or(false);
    self.budget = opt_u64(&self.auth, "budgetMicros", "authority", &mut self.errors);
    self.spent = opt_u64(&self.auth, "spentMicros", "authority", &mut self.errors).unwrap_or(0);
    self.committed = opt_u64(&self.auth, "committedMicros", "authority", &mut self.errors).unwrap_or(0);
    self.max_units = opt_u64(&self.auth, "maxUnits", "authority", &mut self.errors).unwrap_or(100) as usize;
    self.max_parallel = opt_u64(&self.auth, "maxParallel", "authority", &mut self.errors).unwrap_or(4).max(1) as usize;
    self.memory_budget_mb = opt_u64(&self.auth, "memoryBudgetMb", "authority", &mut self.errors).unwrap_or(6144);
    self.now = opt_u64(&self.auth, "nowEpochSec", "authority", &mut self.errors);
    self.expires = opt_u64(&self.auth, "expiresAtEpochSec", "authority", &mut self.errors);
    if self.revoked {
        self.errors.push(issue("authorization_revoked", "授权已撤销，拒绝生成执行方案"));
    }
    if self.paused {
        self.errors.push(issue("paused", "目标已暂停，拒绝生成执行方案"));
    }
    if let (Some(n), Some(e)) = (self.now, self.expires) {
        if n >= e {
            self.errors.push(issue("authorization_expired", format!("授权已过期 now={} expiresAt={}", n, e)));
        }
    }
    if self.expires.is_some() && self.now.is_none() {
        self.errors.push(issue("missing_field", "authority 有 expiresAtEpochSec 时必须提供 nowEpochSec"));
    }

    // ---------- 能力目录（第 3 路执行环境提供；内核只读取事实） ----------
    self.caps = BTreeMap::new();
    match input.get("capabilities") {
        Some(J::Arr(a)) => {
            for c in a {
                let id = req_str(c, "id", "capability", &mut self.errors);
                if self.caps.contains_key(&id) {
                    self.errors.push(issue("duplicate_entry", format!("能力重复 {}", id)));
                }
                let billing = c.get("billing").and_then(|v| v.as_str()).unwrap_or("free").to_string();
                if !["free", "subscription", "metered"].contains(&billing.as_str()) {
                    self.errors.push(issue("invalid_field", format!("能力 {} billing 须为 free|subscription|metered", id)));
                }
                self.caps.insert(
                    id.clone(),
                    Capability {
                        id,
                        carrier: c.get("carrier").and_then(|v| v.as_str()).unwrap_or("function").to_string(),
                        effects: str_list(c.get("effects"), "capability.effects", &mut self.errors),
                        cost_micros: opt_u64(c, "costMicros", "capability", &mut self.errors),
                        billing,
                        available: c.get("available").and_then(|v| v.as_bool()).unwrap_or(true),
                        memory_mb: opt_u64(c, "memoryMb", "capability", &mut self.errors).unwrap_or(0),
                    },
                );
            }
        }
        None => {}
        _ => self.errors.push(issue("invalid_field", "capabilities 必须是数组")),
    }

    // ---------- 提案（由模型生成） ----------
    self.proposal = input.get("proposal").cloned().unwrap_or(J::Null);
    if self.proposal.get("authority").is_some() || self.proposal.get("authorizationRef").is_some() {
        self.errors.push(issue("proposal_claims_authority", "提案不得自带授权字段；授权只能来自宿主 authority"));
    }
    self.units = Vec::new();
    match self.proposal.get("units") {
        Some(J::Arr(a)) if !a.is_empty() => {
            if a.len() > MAX_UNITS {
                self.errors.push(issue("too_large", format!("单元数 {} 超过内核上限 {}", a.len(), MAX_UNITS)));
            }
            for u in a.iter().take(MAX_UNITS) {
                let id = req_str(u, "id", "unit", &mut self.errors);
                let ctx = format!("unit {}", id);
                if !id.is_empty() && !valid_key(&id) {
                    self.errors.push(issue("invalid_field", format!("单元 id 非法: {}", id)));
                }
                if self.units.iter().any(|x| x.id == id) {
                    self.errors.push(issue("duplicate_entry", format!("单元 id 重复 {}", id)));
                }
                self.units.push(Unit {
                    id,
                    kind: u.get("kind").and_then(|v| v.as_str()).unwrap_or("work").to_string(),
                    purpose: req_str(u, "purpose", &ctx, &mut self.errors),
                    instruction: u.get("instruction").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                    depends_on: str_list(u.get("dependsOn"), &format!("{}.dependsOn", ctx), &mut self.errors),
                    capability: u.get("capability").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    participant: u.get("participant").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    effects: str_list(u.get("effects"), &format!("{}.effects", ctx), &mut self.errors),
                    estimated_cost: opt_u64(u, "estimatedCostMicros", &ctx, &mut self.errors),
                    memory_mb: opt_u64(u, "memoryMb", &ctx, &mut self.errors),
                    produces: str_list(u.get("produces"), &format!("{}.produces", ctx), &mut self.errors),
                    acceptance: str_list(u.get("acceptance"), &format!("{}.acceptance", ctx), &mut self.errors),
                    reviews: u.get("reviews").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    raw: u.clone(),
                });
            }
        }
        _ => self.errors.push(issue("missing_field", "proposal.units 必须是非空数组（结构由模型生成，内核不代填模板）")),
    }

    // ---------- 参与者（执行者形态由提案决定：单模型、临时执行者、正式席位、外部工具……） ----------
    self.participants = BTreeMap::new();
    if let Some(J::Arr(a)) = self.proposal.get("participants") {
        if a.len() > MAX_PARTICIPANTS {
            self.errors.push(issue("too_large", "participants 过多"));
        }
        for p in a {
            let id = req_str(p, "id", "participant", &mut self.errors);
            let form = p.get("form").and_then(|v| v.as_str()).unwrap_or("unspecified").to_string();
            let seat = p.get("seatRef").and_then(|v| v.as_str()).map(|s| s.to_string());
            if form == "formal_seat" && seat.is_none() {
                self.errors.push(issue("invalid_field", format!("正式席位参与者 {} 必须引用 seatRef", id)));
            }
            if form != "formal_seat" && seat.is_some() {
                self.errors.push(issue("temporary_claims_seat", format!("临时执行者 {} 不得冒用正式席位 {:?}", id, seat)));
            }
            if self.participants.insert(id.clone(), (form, seat)).is_some() {
                self.errors.push(issue("duplicate_entry", format!("参与者重复 {}", id)));
            }
        }
    }
    self.formal_seats = str_list(self.auth.get("formalSeats"), "authority.formalSeats", &mut self.errors);
    for (id, (form, seat)) in &self.participants {
        if form == "formal_seat" {
            if let Some(sr) = seat {
                if !self.formal_seats.iter().any(|x| x == sr) {
                    self.errors.push(issue("unknown_seat", format!("参与者 {} 引用的席位 {} 不在授权正式席位内", id, sr)));
                }
            }
        }
    }

    self.ids = self.units.iter().map(|u| u.id.clone()).collect();
    }
}
