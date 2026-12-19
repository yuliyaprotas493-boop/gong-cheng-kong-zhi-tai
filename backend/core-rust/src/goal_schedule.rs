// goal_schedule.rs —— goal_schedule 注册表校验核自 Python 迁入
// Rust 单判定（加速Rust16-A，工部施工；GLM 周额度 0% 明标降级
// 零调用、MiniMax 429 硬停明标降级，DeepSeek 真派证据见前端
// 证据文件）。范围：_validate_registry/_validate_row 全部判定
// （registry 键集/version/schedules 类型、逐 row 键集与字段
// 类型/范围/枚举/repository 正则/paused 矛盾、id 重复、条件
// 异常类别 prompt 编码/state 不可哈希的短路顺序）唯一来源本
// 文件 console-core goal-schedule-check --stdin。IO/锁/原子写
// 与 create/disable/pause/resume/process_due 的内联校验留
// Python（backend/orca/goal_schedule.py 薄壳只提取事实：
// prompt 正文不入 stdin 只送 strip 非空/NUL/utf8 字节长/编码
// 异常事实，id/policyDigest 只送 isStr/长度/全 hex 事实与
// id 的 sha256（重复判定用，原文不入），额外键名以 __extra__
// 占位保键集不等语义、非数值字段以类型占位送，repository
// 与数值/bool/state 类别为判定字段送入；子进程 env 仅 PATH
// 由 Python 侧守）。原判定留 _validate_registry_python 作
// oracle/回滚（GOAL_SCHEDULE_RUST_CHECK=0 纯 Python 降级非
// 等价明标）；二进制缺失/超时/畸形/假 ok 护栏拒绝时薄壳抛
// ScheduleError 并记 LAST_RUST_ERROR，fail-closed 不放行。
// 假 verdict 护栏（Python 侧）按单事实类别拒与已提取事实
// 矛盾的 ok（registry/row 形状、键集、id/digest/prompt 事实、
// 单字段类型/范围、state 枚举、repository 正则、编码异常/
// 不可哈希事实）；duplicate 须非 None 重复 hash 且此前行
// 单事实合格，prompt_encode_error/state_unhashable 须对应
// 事实且此前行/目标行此前字段单事实合格（顺序核到单事实
// 层，刑部加速Rust16 条件3 返工）；跨字段类别
// （nextSlot<=count、inFlight<count、paused 矛盾等）属语义级
// 信任边界，guard 不重演全判定、不宣称假 ok 全拦。
// repository/state 孤立代理由薄壳试编码送 encodeError 类别
// 事实（原串不入 stdin），本文件在 oracle 短路序该字段点判
// invalid_record（条件2 返工）；prompt 孤立代理经编码异常
// 事实在短路点还原。编码残余同既有判定核：子类与基类不可
// 区分（type is int 对 int 子类、isinstance dict/str 子类）、
// __other_type 占位值不保真；生产输入为 JSON 域。

use crate::guard_evidence::cmp_bigint;
use crate::org::{decode, Exc, V};
use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
use std::process::ExitCode;

const MAX_INTERVAL: &str = "2592000";
const STATES: &[&str] = &[
    "active",
    "processing",
    "resource_waiting",
    "paused",
    "disabled",
    "completed",
    "failed",
    "authorization_changed",
    "authorization_expired",
];
const ROW_KEYS_V1: &[&str] = &[
    "id", "policyDigest", "prompt", "startAt", "intervalSeconds", "count",
    "createdAt", "enabled", "nextSlot", "inFlight", "attempts", "retryAt",
    "state", "skippedSlots", "lastProposalAt",
];

fn keys_of(fact: &J) -> Result<Vec<String>, String> {
    match fact.get("keys") {
        Some(J::Arr(items)) => items
            .iter()
            .map(|x| match x {
                J::Str(t) => Ok(t.clone()),
                _ => Err("keys 须为字符串数组".to_string()),
            })
            .collect(),
        _ => Err("fact 缺 keys 数组".into()),
    }
}

fn key_set_eq(keys: &[String], expected: &[&str]) -> bool {
    keys.len() == expected.len()
        && expected.iter().all(|k| keys.iter().filter(|x| x.as_str() == *k).count() == 1)
}

fn field<'a>(row: &'a J, name: &str) -> Result<&'a J, String> {
    row.get("fields")
        .and_then(|f| f.get(name))
        .ok_or_else(|| format!("row fact 缺 fields.{name}"))
}

fn enc_field(row: &J, name: &str) -> Result<V, String> {
    decode(field(row, name)?, 0)
}

fn bool_fact(fact: &J, name: &str) -> Result<bool, String> {
    match fact.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("fact 缺布尔 {name}")),
    }
}

fn int_fact(fact: &J, name: &str) -> Result<i64, String> {
    match fact.get(name) {
        Some(J::Num(n)) if n.fract() == 0.0 && n.abs() < 9e15 => Ok(*n as i64),
        _ => Err(format!("fact 缺整数 {name}")),
    }
}

// type(v) is int 且 lo<=v<=hi（hi 为十进制串，保大整数语义）
fn int_in(v: &V, lo: &str, hi: &str) -> bool {
    match v {
        V::Int(r) => {
            cmp_bigint(r, lo) != Ordering::Less && cmp_bigint(r, hi) != Ordering::Greater
        }
        _ => false,
    }
}

fn int_ge(v: &V, lo: &str) -> bool {
    matches!(v, V::Int(r) if cmp_bigint(r, lo) != Ordering::Less)
}

// _safe_number(v) and v >= 0：type in (int, float)、float 有限
fn safe_number_ge0(v: &V) -> bool {
    match v {
        V::Int(r) => cmp_bigint(r, "0") != Ordering::Less,
        V::Float(f) => f.is_finite() && *f >= 0.0,
        _ => false,
    }
}

// Python 正则 [A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*
// fullmatch 的手工等价（无正则依赖；尾换行不许、恰一个斜杠）
pub(crate) fn repo_ok(text: &str) -> bool {
    let b = text.as_bytes();
    let Some(slash) = b.iter().position(|&c| c == b'/') else {
        return false;
    };
    let (owner, repo) = (&b[..slash], &b[slash + 1..]);
    if owner.is_empty() || repo.is_empty() || repo.contains(&b'/') {
        return false;
    }
    if !owner[0].is_ascii_alphanumeric() {
        return false;
    }
    if !owner[1..]
        .iter()
        .all(|&c| c.is_ascii_alphanumeric() || c == b'-')
    {
        return false;
    }
    if !(repo[0].is_ascii_alphanumeric() || repo[0] == b'_') {
        return false;
    }
    repo[1..]
        .iter()
        .all(|&c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-'))
}

fn hex64_fact(fact: &J) -> Result<bool, String> {
    Ok(bool_fact(fact, "isStr")?
        && int_fact(fact, "len")? == 64
        && bool_fact(fact, "allHex")?)
}

// 返回 verdict 串；与 Python oracle 的 or 链短路顺序逐项一致
fn validate_row(row: &J, version: i64) -> Result<String, String> {
    if !matches!(row.get("shape"), Some(J::Str(t)) if t == "dict") {
        return Ok("invalid_record".into());
    }
    let keys = keys_of(row)?;
    let mut expected: Vec<&str> = ROW_KEYS_V1.to_vec();
    if version == 2 {
        expected.push("repository");
    }
    if !key_set_eq(&keys, &expected) {
        return Ok("invalid_record".into());
    }
    let invalid = || Ok("invalid_record".to_string());
    if !hex64_fact(field(row, "id")?)? {
        return invalid();
    }
    if !hex64_fact(field(row, "policyDigest")?)? {
        return invalid();
    }
    let prompt = field(row, "prompt")?;
    if !bool_fact(prompt, "isStr")?
        || !bool_fact(prompt, "stripNonempty")?
        || bool_fact(prompt, "hasNul")?
    {
        return invalid();
    }
    if bool_fact(prompt, "encodeError")? {
        // oracle 在此点 prompt.encode 抛 UnicodeEncodeError
        return Ok("prompt_encode_error".into());
    }
    if int_fact(prompt, "utf8Len")? > 65536 {
        return invalid();
    }
    if !int_ge(&enc_field(row, "startAt")?, "0") {
        return invalid();
    }
    if !int_in(&enc_field(row, "intervalSeconds")?, "60", MAX_INTERVAL) {
        return invalid();
    }
    let count = enc_field(row, "count")?;
    if !int_in(&count, "1", "100") {
        return invalid();
    }
    let count_repr = match &count {
        V::Int(r) => r.clone(),
        // 外审修复5: int_in(1..100)已保证 Int; 万一到达按 invalid_record fail-closed
        // (本文件并发改动在 state/repository 段, 未触此段, 已核 git diff 保之)
        _ => return invalid(),
    };
    if !safe_number_ge0(&enc_field(row, "createdAt")?) {
        return invalid();
    }
    let enabled = enc_field(row, "enabled")?;
    if !matches!(enabled, V::Bool(_)) {
        return invalid();
    }
    if !int_in(&enc_field(row, "nextSlot")?, "0", &count_repr) {
        return invalid();
    }
    let in_flight = enc_field(row, "inFlight")?;
    if !matches!(in_flight, V::Null) {
        // 0 <= inFlight < count（count 已证 1..100）
        let ok = match &in_flight {
            V::Int(r) => {
                cmp_bigint(r, "0") != Ordering::Less
                    && cmp_bigint(r, &count_repr) == Ordering::Less
            }
            _ => false,
        };
        if !ok {
            return invalid();
        }
    }
    if !int_in(&enc_field(row, "attempts")?, "0", "5") {
        return invalid();
    }
    if !safe_number_ge0(&enc_field(row, "retryAt")?) {
        return invalid();
    }
    let state = field(row, "state")?;
    let state_kind = match state.get("kind") {
        Some(J::Str(t)) => t.clone(),
        _ => return Err("state fact 缺 kind".into()),
    };
    let state_str: Option<String> = match state_kind.as_str() {
        "str" => {
            if bool_fact(state, "encodeError")? {
                // oracle: 孤立代理 state 不在 STATES 枚举内
                return invalid();
            }
            match state.get("value") {
                Some(J::Str(t)) => Some(t.clone()),
                _ => return Err("state str fact 缺 value".into()),
            }
        }
        "unhashable" => {
            // oracle: row["state"] not in STATES 先查可哈希抛 TypeError
            let ty = match state.get("type") {
                Some(J::Str(t)) => t.clone(),
                _ => return Err("state unhashable fact 缺 type".into()),
            };
            return Ok(format!("state_unhashable:{ty}"));
        }
        "other" => None,
        _ => return Err("state kind 未知".into()),
    };
    if !state_str
        .as_deref()
        .is_some_and(|t| STATES.contains(&t))
    {
        return invalid();
    }
    if state_str.as_deref() == Some("paused")
        && (matches!(enabled, V::Bool(true)) || !matches!(in_flight, V::Null))
    {
        return invalid();
    }
    if !int_ge(&enc_field(row, "skippedSlots")?, "0") {
        return invalid();
    }
    if version == 2 {
        let repo_fact = field(row, "repository")?;
        if bool_fact(repo_fact, "encodeError")? {
            // oracle: 孤立代理 repository 正则必不匹配
            return invalid();
        }
        let repository = match repo_fact.get("value") {
            Some(v) => decode(v, 0)?,
            None => return Err("repository fact 缺 value".into()),
        };
        let ok = match &repository {
            V::Null => true,
            V::Str(t) => repo_ok(t),
            _ => false,
        };
        if !ok {
            return invalid();
        }
    }
    let last = enc_field(row, "lastProposalAt")?;
    if !matches!(last, V::Null) && !safe_number_ge0(&last) {
        return invalid();
    }
    Ok("ok".into())
}

fn validate_registry(reg: &J) -> Result<String, String> {
    if !matches!(reg.get("shape"), Some(J::Str(t)) if t == "dict") {
        return Ok("invalid_registry".into());
    }
    if !key_set_eq(&keys_of(reg)?, &["version", "schedules"]) {
        return Ok("invalid_registry".into());
    }
    let version = match reg.get("version") {
        Some(v) => decode(v, 0)?,
        None => return Err("registry fact 缺 version".into()),
    };
    let version_num = match &version {
        V::Int(r) if r == "1" => 1,
        V::Int(r) if r == "2" => 2,
        _ => return Ok("invalid_registry".into()),
    };
    let schedules = reg
        .get("schedules")
        .ok_or_else(|| "registry fact 缺 schedules".to_string())?;
    if !matches!(schedules.get("shape"), Some(J::Str(t)) if t == "list") {
        return Ok("invalid_registry".into());
    }
    let rows = match schedules.get("rows") {
        Some(J::Arr(items)) => items,
        _ => return Err("schedules fact 缺 rows 数组".into()),
    };
    let mut seen: Vec<String> = Vec::new();
    for row in rows {
        let verdict = validate_row(row, version_num)?;
        if verdict != "ok" {
            return Ok(verdict);
        }
        // row 已合法：id 事实必带 sha256（薄壳对合法 hex64 id 计算）
        let hash = field(row, "id")?
            .get("hash")
            .and_then(|h| match h {
                J::Str(t) => Some(t.clone()),
                _ => None,
            })
            .ok_or_else(|| "合法 row id fact 缺 hash".to_string())?;
        if seen.contains(&hash) {
            return Ok("duplicate".into());
        }
        seen.push(hash);
    }
    Ok("ok".into())
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    let result: Result<J, Exc> = match kind {
        "validate_registry" => {
            let reg = case
                .get("registry")
                .ok_or_else(|| "case 缺 registry".to_string())?;
            Ok(s(&validate_registry(reg)?))
        }
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(match result {
        Ok(value) => obj(vec![("status", s("ok")), ("value", value)]),
        Err(e) => obj(vec![
            ("status", s("error")),
            ("errorType", s(e.ty)),
            ("error", s(&e.msg)),
        ]),
    })
}

pub fn goal_schedule_check_stdin_cli() -> ExitCode {
    use std::io::Read as _;
    let malformed = |msg: &str| -> ExitCode {
        println!(
            "{}",
            to_string(&obj(vec![
                ("ok", J::Bool(false)),
                ("code", s("malformed")),
                ("error", s(&format!("输入畸形: {msg}"))),
            ]))
        );
        ExitCode::from(2)
    };
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return malformed("stdin 不是合法 UTF-8");
    }
    let doc = match parse(&text) {
        Ok(v) => v,
        Err(e) => return malformed(&format!("JSON 解析失败: {e}")),
    };
    let cases: Vec<J> = match doc.get("cases") {
        Some(J::Arr(items)) => items.clone(),
        _ => return malformed("cases 须为数组"),
    };
    let mut results: Vec<J> = Vec::new();
    for case in &cases {
        match check_case(case) {
            Ok(r) => results.push(r),
            Err(e) => return malformed(&e),
        }
    }
    println!(
        "{}",
        to_string(&obj(vec![
            ("ok", J::Bool(true)),
            ("results", J::Arr(results)),
        ]))
    );
    ExitCode::from(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn repo_pattern_boundaries() {
        for good in ["a/b", "a-b/c_d.e-f", "0/_", "a/b.", "a/b-", "Z9/x.y_z-1"] {
            assert!(repo_ok(good), "{good}");
        }
        for bad in [
            "-a/b", "a/.b", "a/-b", "a//b", "a/b/c", "a.b/c", "a/b\n", "/b",
            "a/", "", "a_b/c", "a/b c", "é/b", "a/é",
        ] {
            assert!(!repo_ok(bad), "{bad:?}");
        }
    }
}
