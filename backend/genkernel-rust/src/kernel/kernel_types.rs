//! 生成式内核 · 契约类型与字段解析助手：问题条目、能力/单元/状态类型、编译输出与结构摘要。
//!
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
pub(crate) const MAX_UNITS: usize = 256;
pub(crate) const MAX_RELATIONS: usize = 1024;
pub(crate) const MAX_PARTICIPANTS: usize = 64;
pub(crate) const MAX_INPUT_BYTES: usize = 4 * 1024 * 1024;

/// 已知会改变外部世界或产生不可逆后果的效果；提案声明这些效果时必须在授权内，
/// 且若属于「留给用户决定」集合则必须有逐项用户批准。
pub(crate) const RESERVED_USER_EFFECTS: [&str; 5] = ["pay", "publish", "deploy", "delete_irreversible", "share_external"];

#[derive(Debug, Clone)]
pub struct Issue {
    pub code: &'static str,
    pub detail: String,
}

pub(crate) fn issue(code: &'static str, detail: impl Into<String>) -> Issue {
    Issue { code, detail: detail.into() }
}

pub(crate) fn valid_key(k: &str) -> bool {
    !k.is_empty()
        && k.len() <= 64
        && k.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-' || c == b'.' || c == b':')
}

pub(crate) fn str_list(v: Option<&J>, field: &str, errs: &mut Vec<Issue>) -> Vec<String> {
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

pub(crate) fn req_str(o: &J, k: &str, ctx: &str, errs: &mut Vec<Issue>) -> String {
    match o.get(k).and_then(|v| v.as_str()) {
        Some(s) if !s.trim().is_empty() => s.to_string(),
        _ => {
            errs.push(issue("missing_field", format!("{} 缺少非空字段 {}", ctx, k)));
            String::new()
        }
    }
}

pub(crate) fn opt_u64(o: &J, k: &str, ctx: &str, errs: &mut Vec<Issue>) -> Option<u64> {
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
pub(crate) struct Capability {
    pub(crate) id: String,
    pub(crate) carrier: String,
    pub(crate) effects: Vec<String>,
    pub(crate) cost_micros: Option<u64>,
    pub(crate) billing: String,
    pub(crate) available: bool,
    pub(crate) memory_mb: u64,
}

#[derive(Debug, Clone)]
pub(crate) struct Unit {
    pub(crate) id: String,
    pub(crate) kind: String,
    pub(crate) purpose: String,
    pub(crate) instruction: String,
    pub(crate) depends_on: Vec<String>,
    pub(crate) capability: Option<String>,
    pub(crate) participant: Option<String>,
    pub(crate) effects: Vec<String>,
    pub(crate) estimated_cost: Option<u64>,
    pub(crate) memory_mb: Option<u64>,
    pub(crate) produces: Vec<String>,
    pub(crate) acceptance: Vec<String>,
    pub(crate) reviews: Option<String>,
    pub(crate) raw: J,
}

#[derive(Debug, Clone, PartialEq)]
pub(crate) enum Status {
    Pending,
    Running,
    Done,
    Failed,
    Unknown,
    Cancelled,
}

impl Status {
    pub(crate) fn name(&self) -> &'static str {
        match self {
            Status::Pending => "pending",
            Status::Running => "running",
            Status::Done => "done",
            Status::Failed => "failed",
            Status::Unknown => "unknown",
            Status::Cancelled => "cancelled",
        }
    }
    pub(crate) fn parse(s: &str) -> Option<Status> {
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

pub(crate) fn digest_of(v: &J) -> String {
    let mut c = String::new();
    canonical(v, &mut c);
    sha256_hex(c.as_bytes())
}

