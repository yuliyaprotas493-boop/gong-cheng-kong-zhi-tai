// goal_projection.rs —— 目标投影交付记账判定核自 Python
// 迁入 Rust 单判定（加速Rust24，工部施工待刑部独立审；
// MiniMax/GLM 额度 0 零调用明标降级，DeepSeek 真派证据
// 见前端证据文件）。范围：backend/collector/
// goal_projection.py delivery_recorded 判定——proof/evidence
// 非 dict 即未记账；否则 schema/outputDigest 相等且
// outputDigest 为 str、evidence 五字段 taskId/goalId/
// taskRevision/planDigest/invocation 相等、
// patchApplyVerified is True、projectTestsVerified is
// False、published is False，and 短路首个不成立即未记账，
// 唯一来源本文件 console-core goal-projection-check
// --stdin。Python 薄壳只提取布尔事实并保 oracle 访问/短路
// 顺序（短路后字段标 null，Rust 校验 null 一致性，事实
// 不一致畸形 exit 2）：task/goal/proof/evidence 原文、
// id/digest/invocation、路径、密钥不入 stdin，只送布尔
// 事实，env 仅 PATH 由 Python 侧守。原判定留
// delivery_recorded_python 作 oracle/回滚
// （GOAL_PROJECTION_RUST_CHECK=0 纯 Python 降级非等价
// 明标）；二进制缺失/超时/畸形/假 verdict 护栏拒绝时
// fail-closed 返回 False（绝不误报已交付记账），记
// LAST_RUST_ERROR，不造绿。假 verdict 护栏（Python 侧）：
// verdict 须与全部事实 expected 严格相等（guard 只拒不
// 放行，放行仍须 Rust verdict）；语义级假 verdict 属
// 二进制信任边界，不宣称全拦。未迁明标：read_projection
// 配置/账本 IO、授权摘要、phase/state 集合成员、投影组装
// 与异常分类留 Python。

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

const CHECKS: &[&str] = &[
    "schemaMismatch",
    "outputDigestMismatch",
    "outputDigestNotStr",
    "taskIdMismatch",
    "goalIdMismatch",
    "taskRevisionMismatch",
    "planDigestMismatch",
    "invocationMismatch",
    "patchApplyNotTrue",
    "projectTestsNotFalse",
    "publishedNotFalse",
];

fn verdict(recorded: bool, failed: Option<&str>) -> String {
    to_string(&obj(vec![
        ("recorded", J::Bool(recorded)),
        (
            "failedCheck",
            match failed {
                Some(name) => s(name),
                None => J::Null,
            },
        ),
    ]))
}

fn delivery_case(case: &J) -> Result<String, String> {
    let proof_is_dict = match case.get("proofIsDict") {
        Some(J::Bool(b)) => *b,
        _ => return Err("case 缺布尔 proofIsDict".into()),
    };
    if !proof_is_dict {
        // oracle or 短路：evidence 未取、判定链未取，全须 null
        opt_bool_field(case, "evidenceIsDict", false)?;
        for name in CHECKS {
            opt_bool_field(case, name, false)?;
        }
        return Ok(verdict(false, Some("proofNotDict")));
    }
    let evidence_is_dict = opt_bool_field(case, "evidenceIsDict", true)?.unwrap();
    if !evidence_is_dict {
        for name in CHECKS {
            opt_bool_field(case, name, false)?;
        }
        return Ok(verdict(false, Some("evidenceNotDict")));
    }
    // and 短路链：首个不成立（mismatch=true）后其余必须 null
    let mut failed: Option<&str> = None;
    for &name in CHECKS {
        let want = failed.is_none();
        let mismatch = opt_bool_field(case, name, want)?;
        if want && mismatch == Some(true) {
            failed = Some(name);
        }
    }
    Ok(verdict(failed.is_none(), failed))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "delivery" => delivery_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn goal_projection_check_stdin_cli() -> ExitCode {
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

    fn verdict_of(text: &str) -> String {
        check_case(&parse(text).unwrap())
            .unwrap()
            .get("value")
            .unwrap()
            .as_str()
            .to_string()
    }

    fn case_json(proof: bool, evidence: Option<bool>, fail_at: Option<usize>) -> String {
        let ev = match evidence {
            Some(b) => b.to_string(),
            None => "null".to_string(),
        };
        let mut fields = format!(
            r#"{{"kind":"delivery","proofIsDict":{proof},"evidenceIsDict":{ev}"#
        );
        for (i, name) in CHECKS.iter().enumerate() {
            let v = if !proof || evidence != Some(true) {
                "null"
            } else {
                match fail_at {
                    Some(f) if i > f => "null",
                    Some(f) if i == f => "true",
                    _ => "false",
                }
            };
            fields.push_str(&format!(r#",{name:?}:{v}"#));
        }
        fields.push('}');
        fields
    }

    #[test]
    fn all_match_recorded_and_each_failure() {
        assert_eq!(
            verdict_of(&case_json(true, Some(true), None)),
            r#"{"recorded":true,"failedCheck":null}"#
        );
        for (i, name) in CHECKS.iter().enumerate() {
            assert_eq!(
                verdict_of(&case_json(true, Some(true), Some(i))),
                format!(r#"{{"recorded":false,"failedCheck":"{name}"}}"#)
            );
        }
    }

    #[test]
    fn not_dict_short_circuit() {
        assert_eq!(
            verdict_of(&case_json(false, None, None)),
            r#"{"recorded":false,"failedCheck":"proofNotDict"}"#
        );
        assert_eq!(
            verdict_of(&case_json(true, Some(false), None)),
            r#"{"recorded":false,"failedCheck":"evidenceNotDict"}"#
        );
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // proof 非 dict 却取了 evidence
        let bad = case_json(false, None, None)
            .replace("\"evidenceIsDict\":null", "\"evidenceIsDict\":true");
        assert!(check_case(&parse(&bad).unwrap()).is_err());
        // evidence 非 dict 却带判定事实
        let bad2 = case_json(true, Some(false), None)
            .replace("\"schemaMismatch\":null", "\"schemaMismatch\":false");
        assert!(check_case(&parse(&bad2).unwrap()).is_err());
        // 首项不成立后仍带后续事实
        let bad3 = case_json(true, Some(true), Some(0))
            .replace("\"outputDigestMismatch\":null", "\"outputDigestMismatch\":false");
        assert!(check_case(&parse(&bad3).unwrap()).is_err());
        // 全成立链中途 null
        let bad4 = case_json(true, Some(true), None)
            .replace("\"publishedNotFalse\":false", "\"publishedNotFalse\":null");
        assert!(check_case(&parse(&bad4).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"delivery"}"#).unwrap()).is_err());
    }
}
