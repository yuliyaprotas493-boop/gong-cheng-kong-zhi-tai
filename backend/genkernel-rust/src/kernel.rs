//! 生成式内核核心：把「模型按目标生成的工作结构提案」编译成经过确定性校验的执行方案。
//!
//! 分工原则（与总纲第二节一致）：
//! - 结构由智能生成：单元数量、种类、依赖、协作关系、执行者形态全部由提案决定，
//!   内核不预设组织、流程、角色或模式枚举；种类/关系名是开放字符串。
//! - 事实由内核判定：依赖图合法性、能力存在与可用、授权效果、预算、并发/内存上限、
//!   验收覆盖、独立审查、成果保留。提案本身不产生任何执行权限。
//! - 不明确即拒绝（fail-closed）：付费能力费用未知、结果未知的单元一律不放行/不重放。

use crate::json::*;
use crate::sha256::sha256_hex;
use std::collections::{BTreeMap, BTreeSet};

pub const SCHEMA: &str = "genkernel.workspace.v1";
const MAX_UNITS: usize = 256;
const MAX_RELATIONS: usize = 1024;
const MAX_PARTICIPANTS: usize = 64;
const MAX_INPUT_BYTES: usize = 4 * 1024 * 1024;

/// 已知会改变外部世界或产生不可逆后果的效果；提案声明这些效果时必须在授权内，
/// 且若属于「留给用户决定」集合则必须有逐项用户批准。
const RESERVED_USER_EFFECTS: [&str; 5] = ["pay", "publish", "deploy", "delete_irreversible", "share_external"];

#[derive(Debug, Clone)]
pub struct Issue {
    pub code: &'static str,
    pub detail: String,
}

fn issue(code: &'static str, detail: impl Into<String>) -> Issue {
    Issue { code, detail: detail.into() }
}

fn valid_key(k: &str) -> bool {
    !k.is_empty()
        && k.len() <= 64
        && k.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-' || c == b'.' || c == b':')
}

fn str_list(v: Option<&J>, field: &str, errs: &mut Vec<Issue>) -> Vec<String> {
    match v {
        None | Some(J::Null) => vec![],
        Some(J::Arr(a)) => {
            let mut out = Vec::new();
            for x in a {
                match x.as_str() {
                    Some(s) if !s.trim().is_empty() => {
                        if out.iter().any(|y| y == s) {
                            errs.push(issue("duplicate_entry", format!("{} 含重复项 {}", field, s)));
                        }
                        out.push(s.to_string());
                    }
                    _ => errs.push(issue("invalid_field", format!("{} 必须是非空字符串数组", field))),
                }
            }
            out
        }
        _ => {
            errs.push(issue("invalid_field", format!("{} 必须是数组", field)));
            vec![]
        }
    }
}

fn req_str(o: &J, k: &str, ctx: &str, errs: &mut Vec<Issue>) -> String {
    match o.get(k).and_then(|v| v.as_str()) {
        Some(s) if !s.trim().is_empty() => s.to_string(),
        _ => {
            errs.push(issue("missing_field", format!("{} 缺少非空字段 {}", ctx, k)));
            String::new()
        }
    }
}

fn opt_u64(o: &J, k: &str, ctx: &str, errs: &mut Vec<Issue>) -> Option<u64> {
    match o.get(k) {
        None | Some(J::Null) => None,
        Some(v) => match v.as_u64() {
            Some(n) => Some(n),
            None => {
                errs.push(issue("invalid_field", format!("{} 的 {} 必须是非负整数", ctx, k)));
                None
            }
        },
    }
}

#[derive(Debug, Clone)]
struct Capability {
    id: String,
    carrier: String,
    effects: Vec<String>,
    cost_micros: Option<u64>,
    billing: String,
    available: bool,
    memory_mb: u64,
}

#[derive(Debug, Clone)]
struct Unit {
    id: String,
    kind: String,
    purpose: String,
    instruction: String,
    depends_on: Vec<String>,
    capability: Option<String>,
    participant: Option<String>,
    effects: Vec<String>,
    estimated_cost: Option<u64>,
    memory_mb: Option<u64>,
    produces: Vec<String>,
    acceptance: Vec<String>,
    reviews: Option<String>,
    raw: J,
}

#[derive(Debug, Clone, PartialEq)]
enum Status {
    Pending,
    Running,
    Done,
    Failed,
    Unknown,
    Cancelled,
}

impl Status {
    fn name(&self) -> &'static str {
        match self {
            Status::Pending => "pending",
            Status::Running => "running",
            Status::Done => "done",
            Status::Failed => "failed",
            Status::Unknown => "unknown",
            Status::Cancelled => "cancelled",
        }
    }
    fn parse(s: &str) -> Option<Status> {
        Some(match s {
            "pending" => Status::Pending,
            "running" => Status::Running,
            "done" => Status::Done,
            "failed" => Status::Failed,
            "unknown" => Status::Unknown,
            "cancelled" => Status::Cancelled,
            _ => return None,
        })
    }
}

pub struct CompileOutput {
    pub ok: bool,
    pub doc: J,
}

fn digest_of(v: &J) -> String {
    let mut c = String::new();
    canonical(v, &mut c);
    sha256_hex(c.as_bytes())
}

/// 编译入口。input 为 genkernel 请求 JSON（见 docs/stage-e/track-1-kernel.md）。
pub fn compile(input: &J) -> CompileOutput {
    let mut errors: Vec<Issue> = Vec::new();
    let mut questions: Vec<Issue> = Vec::new(); // 需要用户决定的事项
    let mut warnings: Vec<Issue> = Vec::new();

    if !matches!(input, J::Obj(_)) {
        errors.push(issue("malformed", "请求必须是 JSON 对象"));
    }
    match input.get("schema").and_then(|v| v.as_str()) {
        Some(SCHEMA) => {}
        Some(other) => errors.push(issue("schema_mismatch", format!("schema 应为 {}，收到 {}", SCHEMA, other))),
        None => errors.push(issue("schema_mismatch", format!("缺少 schema={}", SCHEMA))),
    }

    // ---------- 目标 ----------
    let goal = input.get("goal").cloned().unwrap_or(J::Null);
    let goal_id = req_str(&goal, "goalId", "goal", &mut errors);
    let objective = req_str(&goal, "objective", "goal", &mut errors);
    let generation = match goal.get("intentGeneration") {
        None => 1,
        Some(v) => v.as_u64().unwrap_or_else(|| {
            errors.push(issue("invalid_field", "goal.intentGeneration 必须是非负整数"));
            0
        }),
    };
    let criteria: Vec<(String, String)> = match goal.get("acceptance") {
        Some(J::Arr(a)) if !a.is_empty() => a
            .iter()
            .map(|c| {
                let id = req_str(c, "id", "acceptance", &mut errors);
                let st = c.get("statement").and_then(|v| v.as_str()).unwrap_or("").to_string();
                (id, st)
            })
            .collect(),
        Some(J::Str(s)) if !s.trim().is_empty() => vec![("acceptance".to_string(), s.clone())],
        _ => {
            errors.push(issue("missing_field", "goal.acceptance 必须是非空文本或 [{id,statement}]"));
            vec![]
        }
    };
    {
        let mut seen = BTreeSet::new();
        for (id, _) in &criteria {
            if !seen.insert(id.clone()) {
                errors.push(issue("duplicate_entry", format!("验收条目重复 {}", id)));
            }
        }
    }
    let deliverables = str_list(goal.get("deliverables"), "goal.deliverables", &mut errors);

    // ---------- 授权边界（来自 D 阶段授权事实，内核不自行扩大） ----------
    let auth = input.get("authority").cloned().unwrap_or(J::Null);
    if !matches!(auth, J::Obj(_)) {
        errors.push(issue("missing_field", "缺少 authority（授权边界必须由宿主提供，提案不能自带授权）"));
    }
    let authorization_ref = req_str(&auth, "authorizationRef", "authority", &mut errors);
    let allowed_effects = str_list(auth.get("allowedEffects"), "authority.allowedEffects", &mut errors);
    let mut forbidden_effects = str_list(auth.get("forbiddenEffects"), "authority.forbiddenEffects", &mut errors);
    for e in RESERVED_USER_EFFECTS {
        if !forbidden_effects.iter().any(|x| x == e) && !allowed_effects.iter().any(|x| x == e) {
            // 未明确授权的保留效果默认禁止
            forbidden_effects.push(e.to_string());
        }
    }
    let user_approvals = str_list(auth.get("userApprovals"), "authority.userApprovals", &mut errors);
    let allowed_caps = str_list(auth.get("allowedCapabilities"), "authority.allowedCapabilities", &mut errors);
    let allow_paid = auth.get("allowPaid").and_then(|v| v.as_bool()).unwrap_or(false);
    let allow_subscription = auth.get("allowSubscription").and_then(|v| v.as_bool()).unwrap_or(false);
    let paused = auth.get("paused").and_then(|v| v.as_bool()).unwrap_or(false);
    let revoked = auth.get("revoked").and_then(|v| v.as_bool()).unwrap_or(false);
    let budget = opt_u64(&auth, "budgetMicros", "authority", &mut errors);
    let spent = opt_u64(&auth, "spentMicros", "authority", &mut errors).unwrap_or(0);
    let committed = opt_u64(&auth, "committedMicros", "authority", &mut errors).unwrap_or(0);
    let max_units = opt_u64(&auth, "maxUnits", "authority", &mut errors).unwrap_or(100) as usize;
    let max_parallel = opt_u64(&auth, "maxParallel", "authority", &mut errors).unwrap_or(4).max(1) as usize;
    let memory_budget_mb = opt_u64(&auth, "memoryBudgetMb", "authority", &mut errors).unwrap_or(6144);
    let now = opt_u64(&auth, "nowEpochSec", "authority", &mut errors);
    let expires = opt_u64(&auth, "expiresAtEpochSec", "authority", &mut errors);
    if revoked {
        errors.push(issue("authorization_revoked", "授权已撤销，拒绝生成执行方案"));
    }
    if paused {
        errors.push(issue("paused", "目标已暂停，拒绝生成执行方案"));
    }
    if let (Some(n), Some(e)) = (now, expires) {
        if n >= e {
            errors.push(issue("authorization_expired", format!("授权已过期 now={} expiresAt={}", n, e)));
        }
    }
    if expires.is_some() && now.is_none() {
        errors.push(issue("missing_field", "authority 有 expiresAtEpochSec 时必须提供 nowEpochSec"));
    }

    // ---------- 能力目录（第 3 路执行环境提供；内核只读取事实） ----------
    let mut caps: BTreeMap<String, Capability> = BTreeMap::new();
    match input.get("capabilities") {
        Some(J::Arr(a)) => {
            for c in a {
                let id = req_str(c, "id", "capability", &mut errors);
                if caps.contains_key(&id) {
                    errors.push(issue("duplicate_entry", format!("能力重复 {}", id)));
                }
                let billing = c.get("billing").and_then(|v| v.as_str()).unwrap_or("free").to_string();
                if !["free", "subscription", "metered"].contains(&billing.as_str()) {
                    errors.push(issue("invalid_field", format!("能力 {} billing 须为 free|subscription|metered", id)));
                }
                caps.insert(
                    id.clone(),
                    Capability {
                        id,
                        carrier: c.get("carrier").and_then(|v| v.as_str()).unwrap_or("function").to_string(),
                        effects: str_list(c.get("effects"), "capability.effects", &mut errors),
                        cost_micros: opt_u64(c, "costMicros", "capability", &mut errors),
                        billing,
                        available: c.get("available").and_then(|v| v.as_bool()).unwrap_or(true),
                        memory_mb: opt_u64(c, "memoryMb", "capability", &mut errors).unwrap_or(0),
                    },
                );
            }
        }
        None => {}
        _ => errors.push(issue("invalid_field", "capabilities 必须是数组")),
    }

    // ---------- 提案（由模型生成） ----------
    let proposal = input.get("proposal").cloned().unwrap_or(J::Null);
    if proposal.get("authority").is_some() || proposal.get("authorizationRef").is_some() {
        errors.push(issue("proposal_claims_authority", "提案不得自带授权字段；授权只能来自宿主 authority"));
    }
    let mut units: Vec<Unit> = Vec::new();
    match proposal.get("units") {
        Some(J::Arr(a)) if !a.is_empty() => {
            if a.len() > MAX_UNITS {
                errors.push(issue("too_large", format!("单元数 {} 超过内核上限 {}", a.len(), MAX_UNITS)));
            }
            for u in a.iter().take(MAX_UNITS) {
                let id = req_str(u, "id", "unit", &mut errors);
                let ctx = format!("unit {}", id);
                if !id.is_empty() && !valid_key(&id) {
                    errors.push(issue("invalid_field", format!("单元 id 非法: {}", id)));
                }
                if units.iter().any(|x| x.id == id) {
                    errors.push(issue("duplicate_entry", format!("单元 id 重复 {}", id)));
                }
                units.push(Unit {
                    id,
                    kind: u.get("kind").and_then(|v| v.as_str()).unwrap_or("work").to_string(),
                    purpose: req_str(u, "purpose", &ctx, &mut errors),
                    instruction: u.get("instruction").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                    depends_on: str_list(u.get("dependsOn"), &format!("{}.dependsOn", ctx), &mut errors),
                    capability: u.get("capability").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    participant: u.get("participant").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    effects: str_list(u.get("effects"), &format!("{}.effects", ctx), &mut errors),
                    estimated_cost: opt_u64(u, "estimatedCostMicros", &ctx, &mut errors),
                    memory_mb: opt_u64(u, "memoryMb", &ctx, &mut errors),
                    produces: str_list(u.get("produces"), &format!("{}.produces", ctx), &mut errors),
                    acceptance: str_list(u.get("acceptance"), &format!("{}.acceptance", ctx), &mut errors),
                    reviews: u.get("reviews").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    raw: u.clone(),
                });
            }
        }
        _ => errors.push(issue("missing_field", "proposal.units 必须是非空数组（结构由模型生成，内核不代填模板）")),
    }

    // ---------- 参与者（执行者形态由提案决定：单模型、临时执行者、正式席位、外部工具……） ----------
    let mut participants: BTreeMap<String, (String, Option<String>)> = BTreeMap::new();
    if let Some(J::Arr(a)) = proposal.get("participants") {
        if a.len() > MAX_PARTICIPANTS {
            errors.push(issue("too_large", "participants 过多"));
        }
        for p in a {
            let id = req_str(p, "id", "participant", &mut errors);
            let form = p.get("form").and_then(|v| v.as_str()).unwrap_or("unspecified").to_string();
            let seat = p.get("seatRef").and_then(|v| v.as_str()).map(|s| s.to_string());
            if form == "formal_seat" && seat.is_none() {
                errors.push(issue("invalid_field", format!("正式席位参与者 {} 必须引用 seatRef", id)));
            }
            if form != "formal_seat" && seat.is_some() {
                errors.push(issue("temporary_claims_seat", format!("临时执行者 {} 不得冒用正式席位 {:?}", id, seat)));
            }
            if participants.insert(id.clone(), (form, seat)).is_some() {
                errors.push(issue("duplicate_entry", format!("参与者重复 {}", id)));
            }
        }
    }
    let formal_seats = str_list(auth.get("formalSeats"), "authority.formalSeats", &mut errors);
    for (id, (form, seat)) in &participants {
        if form == "formal_seat" {
            if let Some(sr) = seat {
                if !formal_seats.iter().any(|x| x == sr) {
                    errors.push(issue("unknown_seat", format!("参与者 {} 引用的席位 {} 不在授权正式席位内", id, sr)));
                }
            }
        }
    }

    let ids: BTreeSet<String> = units.iter().map(|u| u.id.clone()).collect();
    let by_id: BTreeMap<String, &Unit> = units.iter().map(|u| (u.id.clone(), u)).collect();

    // ---------- 依赖图 ----------
    for u in &units {
        for d in &u.depends_on {
            if d == &u.id {
                errors.push(issue("self_dependency", format!("单元 {} 依赖自身", u.id)));
            } else if !ids.contains(d) {
                errors.push(issue("missing_dependency", format!("单元 {} 依赖不存在的 {}", u.id, d)));
            }
        }
        if let Some(p) = &u.participant {
            if !participants.contains_key(p) {
                errors.push(issue("unknown_participant", format!("单元 {} 引用未声明参与者 {}", u.id, p)));
            }
        }
    }
    // 拓扑分层（Kahn）。环 → 报错并给出环上节点。
    let mut indeg: BTreeMap<&str, usize> = units.iter().map(|u| (u.id.as_str(), 0)).collect();
    let mut succ: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    for u in &units {
        for d in &u.depends_on {
            if ids.contains(d) && d != &u.id {
                *indeg.get_mut(u.id.as_str()).unwrap() += 1;
                succ.entry(d.as_str()).or_default().push(u.id.as_str());
            }
        }
    }
    let mut waves: Vec<Vec<String>> = Vec::new();
    let mut placed = 0usize;
    let mut frontier: Vec<&str> = units.iter().map(|u| u.id.as_str()).filter(|k| indeg[k] == 0).collect();
    let mut indeg_work = indeg.clone();
    while !frontier.is_empty() {
        let mut next = Vec::new();
        for k in &frontier {
            placed += 1;
            if let Some(ss) = succ.get(k) {
                for s in ss {
                    let e = indeg_work.get_mut(s).unwrap();
                    *e -= 1;
                    if *e == 0 {
                        next.push(*s);
                    }
                }
            }
        }
        waves.push(frontier.iter().map(|s| s.to_string()).collect());
        frontier = next;
    }
    let dag_ok = placed == units.len();
    if !dag_ok && !units.is_empty() {
        let cyc: Vec<String> = indeg_work.iter().filter(|(_, v)| **v > 0).map(|(k, _)| k.to_string()).collect();
        errors.push(issue("dependency_cycle", format!("依赖成环，涉及: {}", cyc.join(", "))));
    }

    // 祖先集合（用于审查独立性与失效传播）
    let ancestors = |start: &str| -> BTreeSet<String> {
        let mut seen = BTreeSet::new();
        let mut stack = vec![start.to_string()];
        while let Some(x) = stack.pop() {
            if let Some(u) = by_id.get(&x) {
                for d in &u.depends_on {
                    if seen.insert(d.clone()) {
                        stack.push(d.clone());
                    }
                }
            }
        }
        seen
    };

    // ---------- 能力 / 授权 / 费用 ----------
    let mut total_cost: u64 = 0;
    let mut cost_known = true;
    let mut unit_cost: BTreeMap<String, Option<u64>> = BTreeMap::new();
    for u in &units {
        let mut effects: BTreeSet<String> = u.effects.iter().cloned().collect();
        let mut cost = u.estimated_cost;
        match &u.capability {
            Some(cid) => match caps.get(cid) {
                None => errors.push(issue("unknown_capability", format!("单元 {} 使用未登记能力 {}", u.id, cid))),
                Some(c) => {
                    if !c.available {
                        errors.push(issue("capability_unavailable", format!("单元 {} 的能力 {} 当前不可用", u.id, cid)));
                    }
                    if !allowed_caps.is_empty() && !allowed_caps.iter().any(|x| x == cid) {
                        errors.push(issue("capability_not_authorized", format!("能力 {} 不在授权能力清单内（单元 {}）", cid, u.id)));
                    }
                    for e in &c.effects {
                        effects.insert(e.clone());
                    }
                    if c.billing == "metered" && !allow_paid {
                        errors.push(issue("paid_not_authorized", format!("单元 {} 使用计费能力 {}，但未授权付费", u.id, cid)));
                    }
                    if c.billing == "subscription" && !allow_subscription {
                        errors.push(issue("subscription_not_authorized", format!("单元 {} 使用订阅能力 {}，但未授权订阅", u.id, cid)));
                    }
                    if cost.is_none() {
                        cost = c.cost_micros;
                    }
                    if c.billing == "metered" && cost.is_none() {
                        cost_known = false;
                        errors.push(issue("cost_unknown", format!("计费能力 {} 费用未知，不按 0 计（单元 {}）", cid, u.id)));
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
            if forbidden_effects.iter().any(|x| x == e) {
                errors.push(issue("effect_forbidden", format!("单元 {} 需要被禁止的效果 {}", u.id, e)));
            } else if !allowed_effects.iter().any(|x| x == e) {
                errors.push(issue("effect_not_authorized", format!("单元 {} 需要未授权效果 {}", u.id, e)));
            }
            if RESERVED_USER_EFFECTS.contains(&e.as_str()) && !user_approvals.iter().any(|x| x == e) {
                questions.push(issue("user_decision_required", format!("单元 {} 的效果 {} 属于留给用户决定的事项", u.id, e)));
            }
        }
        if let Some(c) = cost {
            total_cost = total_cost.saturating_add(c);
        }
        unit_cost.insert(u.id.clone(), cost);
    }

    // ---------- 之前的现场（重规划/续接） ----------
    let prior = input.get("prior").cloned().unwrap_or(J::Null);
    let mut prior_status: BTreeMap<String, Status> = BTreeMap::new();
    let mut prior_units: BTreeMap<String, J> = BTreeMap::new();
    let mut prior_spent_actual: u64 = 0;
    if matches!(prior, J::Obj(_)) {
        if let Some(pg) = prior.get("goalId").and_then(|v| v.as_str()) {
            if pg != goal_id {
                errors.push(issue("prior_goal_mismatch", format!("prior.goalId={} 与 goal.goalId={} 不一致", pg, goal_id)));
            }
        }
        if let Some(pg) = prior.get("intentGeneration").and_then(|v| v.as_u64()) {
            if generation < pg {
                errors.push(issue("stale_intent_generation", format!("intentGeneration {} 落后于现场 {}", generation, pg)));
            }
        }
        if let Some(J::Arr(a)) = prior.get("units") {
            for pu in a {
                let id = pu.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                let st = pu.get("status").and_then(|v| v.as_str()).and_then(Status::parse);
                match st {
                    Some(s) => {
                        prior_status.insert(id.clone(), s);
                    }
                    None => errors.push(issue("invalid_field", format!("prior 单元 {} 状态非法", id))),
                }
                prior_spent_actual = prior_spent_actual.saturating_add(pu.get("actualCostMicros").and_then(|v| v.as_u64()).unwrap_or(0));
                prior_units.insert(id, pu.clone());
            }
        }
    }

    // 已完成成果必须保留：done 单元若在新提案中缺失或被改写 → 拒绝。
    let mut retained: Vec<String> = Vec::new();
    let mut carried_running: Vec<String> = Vec::new();
    for (id, st) in &prior_status {
        match st {
            Status::Done => {
                match by_id.get(id) {
                    None => errors.push(issue("completed_work_dropped", format!("已完成单元 {} 在新结构中被丢弃", id))),
                    Some(u) => {
                        let p = &prior_units[id];
                        let same = ["purpose", "capability", "instruction"].iter().all(|k| {
                            p.get(k).and_then(|v| v.as_str()).unwrap_or("") == u.raw.get(k).and_then(|v| v.as_str()).unwrap_or("")
                        });
                        if same {
                            retained.push(id.clone());
                        } else {
                            errors.push(issue("completed_work_rewritten", format!("已完成单元 {} 被改写；应保留成果并新增单元", id)));
                        }
                    }
                }
            }
            Status::Running | Status::Unknown => {
                if !ids.contains(id) {
                    errors.push(issue("inflight_work_dropped", format!("执行中/结果未知单元 {} 不能从结构中移除", id)));
                } else {
                    carried_running.push(id.clone());
                }
            }
            _ => {}
        }
    }
    // 不重放：done 不再派发；unknown 不自动重试。
    let mut needs_reconcile: Vec<String> = Vec::new();

    // ---------- 预算 ----------
    let already = spent.saturating_add(committed).saturating_add(prior_spent_actual);
    let mut planned_new_cost = 0u64;
    for u in &units {
        if matches!(prior_status.get(&u.id), Some(Status::Done) | Some(Status::Running) | Some(Status::Unknown)) {
            continue;
        }
        planned_new_cost = planned_new_cost.saturating_add(unit_cost.get(&u.id).copied().flatten().unwrap_or(0));
    }
    if let Some(b) = budget {
        if already.saturating_add(planned_new_cost) > b {
            errors.push(issue(
                "budget_exceeded",
                format!("已花+承诺 {} + 新计划 {} 超过预算 {}", already, planned_new_cost, b),
            ));
        }
    } else if planned_new_cost > 0 {
        errors.push(issue("budget_missing", "计划包含费用但 authority 未给 budgetMicros"));
    }
    let new_unit_count = units.iter().filter(|u| !prior_status.contains_key(&u.id)).count()
        + units.iter().filter(|u| matches!(prior_status.get(&u.id), Some(Status::Failed) | Some(Status::Cancelled) | Some(Status::Pending))).count();
    if new_unit_count > max_units {
        errors.push(issue("unit_cap_exceeded", format!("需派发单元 {} 超过上限 {}", new_unit_count, max_units)));
    }

    // ---------- 验收覆盖与交付物 ----------
    let mut covered: BTreeSet<String> = BTreeSet::new();
    for u in &units {
        for a in &u.acceptance {
            if !criteria.iter().any(|(id, _)| id == a) {
                errors.push(issue("unknown_acceptance", format!("单元 {} 引用不存在的验收条目 {}", u.id, a)));
            }
            covered.insert(a.clone());
        }
    }
    for (id, _) in &criteria {
        if !covered.contains(id) {
            errors.push(issue("acceptance_uncovered", format!("验收条目 {} 没有任何单元负责", id)));
        }
    }
    let produced: BTreeSet<String> = units.iter().flat_map(|u| u.produces.iter().cloned()).collect();
    for d in &deliverables {
        if !produced.contains(d) {
            errors.push(issue("deliverable_unproduced", format!("交付物 {} 没有任何单元产出", d)));
        }
    }

    // ---------- 协作关系（开放关系名）与独立审查 ----------
    let mut relations: Vec<(String, String, String)> = Vec::new();
    if let Some(J::Arr(a)) = proposal.get("relations") {
        if a.len() > MAX_RELATIONS {
            errors.push(issue("too_large", "relations 过多"));
        }
        for r in a.iter().take(MAX_RELATIONS) {
            let f = req_str(r, "from", "relation", &mut errors);
            let t = req_str(r, "to", "relation", &mut errors);
            let k = req_str(r, "kind", "relation", &mut errors);
            for x in [&f, &t] {
                if !ids.contains(x) && !participants.contains_key(x) {
                    errors.push(issue("relation_endpoint_missing", format!("关系端点 {} 不是单元或参与者", x)));
                }
            }
            relations.push((f, t, k));
        }
    }
    let independent_review_required = goal.get("independentReview").and_then(|v| v.as_bool()).unwrap_or(false);
    let reviewers: Vec<&Unit> = units.iter().filter(|u| u.reviews.is_some()).collect();
    for r in &reviewers {
        let target = r.reviews.clone().unwrap();
        if !ids.contains(&target) {
            errors.push(issue("review_target_missing", format!("审查单元 {} 的对象 {} 不存在", r.id, target)));
            continue;
        }
        if !ancestors(&r.id).contains(&target) {
            errors.push(issue("review_not_after_target", format!("审查单元 {} 必须（传递）依赖被审查单元 {}", r.id, target)));
        }
        let t = by_id[&target];
        match (&r.participant, &t.participant) {
            (Some(a), Some(b)) if a == b => {
                errors.push(issue("review_not_independent", format!("审查单元 {} 与被审查单元 {} 是同一执行者 {}", r.id, target, a)));
            }
            (None, _) | (_, None) => {
                warnings.push(issue("review_independence_unproven", format!("审查单元 {} 或对象 {} 未标明执行者，独立性需宿主核对", r.id, target)));
            }
            _ => {}
        }
    }
    if independent_review_required {
        // 每个交付物的产出单元都须被某个独立审查单元覆盖
        for d in &deliverables {
            let producers: Vec<&Unit> = units.iter().filter(|u| u.produces.iter().any(|x| x == d)).collect();
            for p in producers {
                if !reviewers.iter().any(|r| r.reviews.as_deref() == Some(p.id.as_str())) {
                    errors.push(issue("independent_review_missing", format!("交付物 {} 的产出单元 {} 缺少独立审查", d, p.id)));
                }
            }
        }
        if deliverables.is_empty() && reviewers.is_empty() {
            errors.push(issue("independent_review_missing", "目标要求独立审查，但结构中没有审查单元"));
        }
    }

    // ---------- 内存（8GB 单机）：同一波次并行内存之和 ----------
    let unit_mem = |u: &Unit| -> u64 {
        u.memory_mb
            .or_else(|| u.capability.as_ref().and_then(|c| caps.get(c)).map(|c| c.memory_mb))
            .unwrap_or(0)
    };
    let mut wave_docs = Vec::new();
    for (i, w) in waves.iter().enumerate() {
        // 并行宽度受 maxParallel 限制，按宽度切批估算峰值
        let mut mems: Vec<u64> = w.iter().filter_map(|id| by_id.get(id).map(|u| unit_mem(u))).collect();
        mems.sort_unstable_by(|a, b| b.cmp(a));
        let peak: u64 = mems.iter().take(max_parallel).sum();
        if peak > memory_budget_mb {
            errors.push(issue("memory_budget_exceeded", format!("第 {} 波并行峰值内存 {}MB 超过 {}MB", i + 1, peak, memory_budget_mb)));
        }
        wave_docs.push(J::Obj(vec![
            ("wave".into(), n(i as u64 + 1)),
            ("units".into(), arr_str(w)),
            ("parallelPeakMemoryMb".into(), n(peak)),
        ]));
    }

    // ---------- 执行方案 ----------
    let mut plan_units = Vec::new();
    let mut ready_now: Vec<String> = Vec::new();
    let done_set: BTreeSet<String> = prior_status.iter().filter(|(_, s)| **s == Status::Done).map(|(k, _)| k.clone()).collect();
    for u in &units {
        let prior_s = prior_status.get(&u.id).cloned();
        let (state, action) = match &prior_s {
            Some(Status::Done) => ("done", "retain"),
            Some(Status::Running) => ("running", "await_result"),
            Some(Status::Unknown) => {
                needs_reconcile.push(u.id.clone());
                ("unknown", "reconcile_do_not_replay")
            }
            Some(Status::Cancelled) => ("cancelled", "do_not_dispatch"),
            _ => {
                let blocked_by: Vec<&String> = u.depends_on.iter().filter(|d| !done_set.contains(*d)).collect();
                let dep_failed = u.depends_on.iter().any(|d| {
                    matches!(prior_status.get(d), Some(Status::Failed) | Some(Status::Cancelled) | Some(Status::Unknown))
                });
                if dep_failed {
                    ("blocked", "blocked_by_failed_or_unknown_dependency")
                } else if blocked_by.is_empty() {
                    ready_now.push(u.id.clone());
                    ("ready", if matches!(prior_s, Some(Status::Failed)) { "retry_allowed_after_known_failure" } else { "dispatch" })
                } else {
                    ("waiting", "wait_dependencies")
                }
            }
        };
        let cap = u.capability.as_ref().and_then(|c| caps.get(c));
        plan_units.push(J::Obj(vec![
            ("id".into(), s(&u.id)),
            ("kind".into(), s(&u.kind)),
            ("purpose".into(), s(&u.purpose)),
            ("dependsOn".into(), arr_str(&u.depends_on)),
            ("capability".into(), u.capability.as_deref().map(s).unwrap_or(J::Null)),
            ("carrier".into(), cap.map(|c| s(&c.carrier)).unwrap_or(J::Null)),
            ("participant".into(), u.participant.as_deref().map(s).unwrap_or(J::Null)),
            ("state".into(), s(state)),
            ("action".into(), s(action)),
            ("estimatedCostMicros".into(), unit_cost.get(&u.id).copied().flatten().map(n).unwrap_or(J::Null)),
            ("memoryMb".into(), n(unit_mem(u))),
            ("produces".into(), arr_str(&u.produces)),
            ("acceptance".into(), arr_str(&u.acceptance)),
            ("reviews".into(), u.reviews.as_deref().map(s).unwrap_or(J::Null)),
        ]));
    }
    ready_now.truncate(max_parallel);

    let structure_digest = digest_of(&proposal);
    let ok = errors.is_empty() && questions.is_empty();
    let verdict = if !errors.is_empty() {
        "rejected"
    } else if !questions.is_empty() {
        "needs_user_decision"
    } else {
        "admitted"
    };
    let issues_j = |v: &Vec<Issue>| J::Arr(v.iter().map(|i| J::Obj(vec![("code".into(), s(i.code)), ("detail".into(), s(&i.detail))])).collect());

    // 变化说明（供前端/连续性路呈现）：相对 prior 新增、保留、移除
    let added: Vec<String> = units.iter().filter(|u| !prior_units.contains_key(&u.id)).map(|u| u.id.clone()).collect();
    let removed: Vec<String> = prior_units.keys().filter(|k| !ids.contains(*k)).cloned().collect();

    let doc = J::Obj(vec![
        ("schema".into(), s(SCHEMA)),
        ("kind".into(), s("genkernel.plan")),
        ("goalId".into(), s(&goal_id)),
        ("objective".into(), s(&objective)),
        ("intentGeneration".into(), n(generation)),
        ("authorizationRef".into(), s(&authorization_ref)),
        ("verdict".into(), s(verdict)),
        ("structureDigest".into(), s(&structure_digest)),
        ("errors".into(), issues_j(&errors)),
        ("userDecisions".into(), issues_j(&questions)),
        ("warnings".into(), issues_j(&warnings)),
        (
            "budget".into(),
            J::Obj(vec![
                ("budgetMicros".into(), budget.map(n).unwrap_or(J::Null)),
                ("alreadySpentOrCommittedMicros".into(), n(already)),
                ("plannedNewCostMicros".into(), n(planned_new_cost)),
                ("costFullyKnown".into(), b(cost_known)),
            ]),
        ),
        (
            "execution".into(),
            J::Obj(vec![
                ("waves".into(), J::Arr(wave_docs)),
                ("readyNow".into(), arr_str(if ok { &ready_now[..] } else { &[] })),
                ("maxParallel".into(), n(max_parallel as u64)),
                ("units".into(), J::Arr(plan_units)),
                ("needsReconcile".into(), arr_str(&needs_reconcile)),
            ]),
        ),
        (
            "structure".into(),
            J::Obj(vec![
                ("unitCount".into(), n(units.len() as u64)),
                ("participantCount".into(), n(participants.len() as u64)),
                (
                    "relations".into(),
                    J::Arr(relations.iter().map(|(f, t, k)| J::Obj(vec![("from".into(), s(f)), ("to".into(), s(t)), ("kind".into(), s(k))])).collect()),
                ),
                ("participants".into(), proposal.get("participants").cloned().unwrap_or(J::Arr(vec![]))),
            ]),
        ),
        (
            "evolution".into(),
            J::Obj(vec![
                ("retainedCompleted".into(), arr_str(&retained)),
                ("carriedInFlight".into(), arr_str(&carried_running)),
                ("added".into(), arr_str(&added)),
                ("removed".into(), arr_str(&removed)),
            ]),
        ),
        ("proposal".into(), proposal),
    ]);
    CompileOutput { ok, doc }
}

/// 状态更新：把真实执行回执应用到已准入方案，产出可持久化、可跨会话接手的现场。
/// 请求：{schema, plan: <compile 输出>, state?: <上一现场>, receipts: [{unitId, outcome, actualCostMicros?, artifactRefs?, note?}]}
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
