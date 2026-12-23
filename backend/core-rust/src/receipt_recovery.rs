// receipt_recovery.rs —— 回执恢复判定核自 Python 迁入 Rust
// 单判定（加速Rust23，工部施工待刑部独立审；MiniMax/GLM
// 额度 0 零调用明标降级，DeepSeek 真派证据见前端证据
// 文件）。范围：backend/orca/receipt_recovery.py
// recover_claim 两段判定——身份门短路链（state/owner/
// status/claimRevision/identity 六字段 seat/action/effort/
// allowSubscription/scope/inputDigest 逐项不等、
// resources.identifier(invocation) 为假，首个成立即拒）与
// 回执裁决（非 dict/invocation/seat/fingerprint 不等落
// fallback；state 为 completed/resource_waiting 才回原
// 回执，其余落 fallback），唯一来源本文件 console-core
// receipt-recovery-check --stdin。Python 薄壳只提取事实并
// 保 oracle 访问/短路顺序（短路后字段标 null，Rust 校验
// null 一致性，事实不一致畸形 exit 2）：task/run/receipt
// 原文、seat/action/scope/prompt/摘要/invocation/
// fingerprint、路径、密钥不入 stdin，只送布尔事实，env
// 仅 PATH 由 Python 侧守。原判定留 recover_claim_python
// 作 oracle/回滚（RECEIPT_RECOVERY_RUST_CHECK=0 纯 Python
// 降级非等价明标）；二进制缺失/超时/畸形/假 verdict
// 护栏拒绝时 fail-closed：身份门抛 ValueError
// rust-unavailable 拒绝恢复（不读回执），回执裁决落
// fallback needs_review（绝不回 completed/
// resource_waiting 原回执），记 LAST_RUST_ERROR，不造绿。
// 假 verdict 护栏（Python 侧）：verdict 须与全部事实
// expected 严格相等（guard 只拒不放行，放行仍须 Rust
// verdict）；语义级假 verdict 属二进制信任边界，不宣称
// 全拦。未迁明标：prompt/fingerprint 哈希、路径组装、
// resources.lock/identifier 回调、回执文件 IO 与 JSON
// 解析、FileNotFound/OSError/ValueError 异常分类、
// images fingerprint 留 Python。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

fn str_field<'a>(case: &'a J, name: &str) -> Result<&'a str, String> {
    match case.get(name) {
        Some(J::Str(t)) => Ok(t.as_str()),
        _ => Err(format!("case 缺字符串 {name}")),
    }
}

/// 布尔或 null；want 与实际不一致 = 事实不一致畸形。
fn opt_bool_field(case: &J, name: &str, want: bool) -> Result<Option<bool>, String> {
    match case.get(name) {
        Some(J::Null) => {
            if want {
                Err(format!("{name} 应为布尔却为 null（事实不一致）"))
            } else {
                Ok(None)
            }
        }
        Some(J::Bool(b)) => {
            if want {
                Ok(Some(*b))
            } else {
                Err(format!("{name} 短路未取应为 null（事实不一致）"))
            }
        }
        _ => Err(format!("case 缺布尔或 null {name}")),
    }
}

/// 短路链求值：checks 为 (名, 不等事实) 序列表，首个不等
/// 成立后其余必须全 null（短路未取）；全等时每项必须布尔。
/// 返回首个不等项名（全等为 None）。
fn short_circuit_chain(
    case: &J,
    names: &[&'static str],
) -> Result<Option<&'static str>, String> {
    let mut failed: Option<&'static str> = None;
    for &name in names {
        let want = failed.is_none();
        let mismatch = opt_bool_field(case, name, want)?;
        if want && mismatch == Some(true) {
            failed = Some(name);
        }
    }
    Ok(failed)
}

const CLAIM_CHECKS: &[&str] = &[
    "stateMismatch",
    "ownerMismatch",
    "statusMismatch",
    "claimRevisionMismatch",
    "seatMismatch",
    "actionMismatch",
    "effortMismatch",
    "allowSubscriptionMismatch",
    "scopeMismatch",
    "inputDigestMismatch",
    // identifierMismatch = not resources.identifier(...)
    "identifierMismatch",
];

fn claim_case(case: &J) -> Result<String, String> {
    let failed = short_circuit_chain(case, CLAIM_CHECKS)?;
    Ok(to_string(&obj(vec![
        ("identityOk", J::Bool(failed.is_none())),
        (
            "failedCheck",
            match failed {
                Some(name) => s(name),
                None => J::Null,
            },
        ),
    ])))
}

fn receipt_case(case: &J) -> Result<String, String> {
    let is_dict = match case.get("isDict") {
        Some(J::Bool(b)) => *b,
        _ => return Err("case 缺布尔 isDict".into()),
    };
    if !is_dict {
        // 非 dict 短路：其余事实全须 null
        for name in [
            "invocationMismatch",
            "seatMismatch",
            "fingerprintMismatch",
            "stateCompleted",
            "stateResourceWaiting",
        ] {
            opt_bool_field(case, name, false)?;
        }
        return Ok(to_string(&obj(vec![
            ("outcome", s("fallback")),
            ("failedCheck", s("notDict")),
        ])));
    }
    let failed = short_circuit_chain(
        case,
        &["invocationMismatch", "seatMismatch", "fingerprintMismatch"],
    )?;
    if let Some(name) = failed {
        // 字段不等短路：state 未取
        opt_bool_field(case, "stateCompleted", false)?;
        opt_bool_field(case, "stateResourceWaiting", false)?;
        return Ok(to_string(&obj(vec![
            ("outcome", s("fallback")),
            ("failedCheck", s(name)),
        ])));
    }
    // oracle state in ("completed", "resource_waiting")：
    // completed 成立即短路，resourceWaiting 未取须 null。
    let completed = opt_bool_field(case, "stateCompleted", true)?.unwrap();
    let waiting = opt_bool_field(case, "stateResourceWaiting", !completed)?;
    let promote = completed || waiting == Some(true);
    Ok(to_string(&obj(vec![
        (
            "outcome",
            s(if promote { "return_receipt" } else { "fallback" }),
        ),
        (
            "failedCheck",
            if promote { J::Null } else { s("state") },
        ),
    ])))
}

/// A waiting marker alone cannot prove that a previous request was unsent.
/// No invocation, prompt, session identifier or provider text enters this check.
fn retry_case(case: &J) -> Result<String, String> {
    let mut safe = true;
    for name in ["identityMatches", "noDelivery", "attemptsKnown", "preflightOnly"] {
        match case.get(name) {
            Some(J::Bool(value)) => safe &= *value,
            _ => return Err(format!("expected boolean {name}")),
        }
    }
    Ok(to_string(&obj(vec![("retrySafe", J::Bool(safe))])))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "claim" => claim_case(case)?,
        "receipt" => receipt_case(case)?,
        "retry" => retry_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn receipt_recovery_check_stdin_cli() -> ExitCode {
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

    fn verdict(text: &str) -> String {
        check_case(&parse(text).unwrap())
            .unwrap()
            .get("value")
            .unwrap()
            .as_str()
            .to_string()
    }

    fn claim_case_json(fail_at: Option<usize>) -> String {
        let mut fields = String::from(r#"{"kind":"claim""#);
        for (i, name) in CLAIM_CHECKS.iter().enumerate() {
            let v = match fail_at {
                Some(f) if i > f => "null",
                Some(f) if i == f => "true",
                _ => "false",
            };
            fields.push_str(&format!(r#",{name:?}:{v}"#));
        }
        fields.push('}');
        fields
    }

    #[test]
    fn claim_all_match_and_each_failure() {
        assert_eq!(
            verdict(&claim_case_json(None)),
            r#"{"identityOk":true,"failedCheck":null}"#
        );
        for (i, name) in CLAIM_CHECKS.iter().enumerate() {
            assert_eq!(
                verdict(&claim_case_json(Some(i))),
                format!(r#"{{"identityOk":false,"failedCheck":"{name}"}}"#)
            );
        }
    }

    #[test]
    fn claim_fact_inconsistency_malformed() {
        // 首项不等后仍带后续事实
        let bad = claim_case_json(Some(0)).replace("\"ownerMismatch\":null", "\"ownerMismatch\":false");
        assert!(check_case(&parse(&bad).unwrap()).is_err());
        // 全等链中途 null
        let bad2 = claim_case_json(None).replace("\"scopeMismatch\":false", "\"scopeMismatch\":null");
        assert!(check_case(&parse(&bad2).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        // 缺字段
        assert!(check_case(&parse(r#"{"kind":"claim"}"#).unwrap()).is_err());
    }

    #[test]
    fn receipt_outcomes() {
        let base = |inv: &str, seat: &str, fp: &str, comp: &str, wait: &str| {
            format!(
                r#"{{"kind":"receipt","isDict":true,"invocationMismatch":{inv},"seatMismatch":{seat},"fingerprintMismatch":{fp},"stateCompleted":{comp},"stateResourceWaiting":{wait}}}"#
            )
        };
        // completed 短路：waiting null
        assert_eq!(
            verdict(&base("false", "false", "false", "true", "null")),
            r#"{"outcome":"return_receipt","failedCheck":null}"#
        );
        assert_eq!(
            verdict(&base("false", "false", "false", "false", "true")),
            r#"{"outcome":"return_receipt","failedCheck":null}"#
        );
        assert_eq!(
            verdict(&base("false", "false", "false", "false", "false")),
            r#"{"outcome":"fallback","failedCheck":"state"}"#
        );
        assert_eq!(
            verdict(&base("true", "null", "null", "null", "null")),
            r#"{"outcome":"fallback","failedCheck":"invocationMismatch"}"#
        );
        assert_eq!(
            verdict(&base("false", "false", "true", "null", "null")),
            r#"{"outcome":"fallback","failedCheck":"fingerprintMismatch"}"#
        );
        let not_dict = r#"{"kind":"receipt","isDict":false,"invocationMismatch":null,"seatMismatch":null,"fingerprintMismatch":null,"stateCompleted":null,"stateResourceWaiting":null}"#;
        assert_eq!(
            verdict(not_dict),
            r#"{"outcome":"fallback","failedCheck":"notDict"}"#
        );
    }

    #[test]
    fn receipt_fact_inconsistency_malformed() {
        // 非 dict 却带字段事实
        let bad = r#"{"kind":"receipt","isDict":false,"invocationMismatch":false,"seatMismatch":null,"fingerprintMismatch":null,"stateCompleted":null,"stateResourceWaiting":null}"#;
        assert!(check_case(&parse(bad).unwrap()).is_err());
        // completed 成立却取了 waiting
        let bad2 = r#"{"kind":"receipt","isDict":true,"invocationMismatch":false,"seatMismatch":false,"fingerprintMismatch":false,"stateCompleted":true,"stateResourceWaiting":false}"#;
        assert!(check_case(&parse(bad2).unwrap()).is_err());
        // 字段不等却取了 state
        let bad3 = r#"{"kind":"receipt","isDict":true,"invocationMismatch":false,"seatMismatch":true,"fingerprintMismatch":null,"stateCompleted":false,"stateResourceWaiting":null}"#;
        assert!(check_case(&parse(bad3).unwrap()).is_err());
    }
}


#[cfg(test)]
mod retry_tests {
    use super::*;

    #[test]
    fn retry_requires_all_four_facts_and_rejects_incomplete_input() {
        for bits in 0..16 {
            let case = obj(vec![
                ("identityMatches", J::Bool(bits & 1 != 0)),
                ("noDelivery", J::Bool(bits & 2 != 0)),
                ("attemptsKnown", J::Bool(bits & 4 != 0)),
                ("preflightOnly", J::Bool(bits & 8 != 0)),
            ]);
            let result = parse(&retry_case(&case).unwrap()).unwrap();
            assert!(matches!(result.get("retrySafe"), Some(J::Bool(v)) if *v == (bits == 15)));
        }
        assert!(retry_case(&obj(vec![("identityMatches", J::Null)])).is_err());
    }
}
