// engineering_record.rs —— 工程交付记录匹配判定核
// 自 Python 迁入 Rust 单判定（加速Rust27，工部施工待刑部
// 独立审；MiniMax/GLM 额度 0 零调用明标降级，DeepSeek
// 真派证据见前端证据文件）。范围：backend/orca/
// goal_engineering.py _record_matches 判定链——proof 缺失
// 即否；否则 evidence 为 dict、schema 等值、deliveryId 为
// str 且等于 identity 摘要、patchSha256 为 str 且 64 位小
// 写 hex 全匹配、filesVerified 恰 int 且 1..=32、
// baseCommit 等值、patchApplyVerified is True、
// projectTestsVerified/published is False、outputDigest
// 等值、evidence goalId/taskId/taskRevision/invocation/
// planDigest 等值，and 链逐项短路首个不成立即不匹配。
// 特殊 outcome：patchSha hex 不匹配时 oracle 返回
// HEX.fullmatch 的 None（非 False），verdict outcome=none
// 与 false/true 三态区分，Python 薄壳据此回 None。唯一
// 来源本文件 console-core engineering-record-check
// --stdin kind `record`。Python 薄壳只提取布尔事实并保
// oracle 访问/短路顺序（短路后字段标 null，Rust 校验
// null 一致性，事实不一致畸形 exit 2）：policy/spec/
// task/proof/evidence 原文、id/digest/invocation、路径、
// 密钥不入 stdin，只送布尔事实，env 仅 PATH 由 Python
// 侧守。identity 摘要（json.dumps+sha256）留 Python 计
// 算只送等值布尔。原判定留 _record_matches_python 作
// oracle/回滚（ENGINEERING_RECORD_RUST_CHECK=0 纯
// Python 降级非等价明标）；二进制缺失/超时/畸形/假
// verdict 护栏拒绝时 fail-closed 返回 False（绝不放行
// 不匹配交付记录），记 LAST_RUST_ERROR，不造绿。假
// verdict 护栏（Python 侧）：verdict 须与全部事实
// expected 严格相等（guard 只拒不放行，放行仍须 Rust
// verdict）；语义级假 verdict 属二进制信任边界，不宣称
// 全拦。未迁明标：delivery_specs/validate（路径/allowlist
// 原文）、pending_tasks/pending/advance（IO/授权/交付
// 执行）留 Python。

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

fn bool_field(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case 缺布尔 {name}")),
    }
}

const STAGES: &[(&str, &str)] = &[
    ("evidenceIsDict", "evidenceNotDict"),
    ("schemaEq", "schemaMismatch"),
    ("deliveryIdIsStr", "deliveryIdNotStr"),
    ("deliveryIdEq", "deliveryIdMismatch"),
    ("patchShaIsStr", "patchShaNotStr"),
    ("patchShaHex", "patchShaHexInvalid"),
    ("filesVerifiedTypeInt", "filesVerifiedNotInt"),
    ("filesVerifiedRange", "filesVerifiedOutOfRange"),
    ("baseCommitEq", "baseCommitMismatch"),
    ("patchApplyVerifiedTrue", "patchApplyNotVerified"),
    ("projectTestsVerifiedFalse", "projectTestsNotFalse"),
    ("publishedFalse", "publishedNotFalse"),
    ("outputDigestEq", "outputDigestMismatch"),
    ("evidenceGoalIdEq", "evidenceGoalIdMismatch"),
    ("evidenceTaskIdEq", "evidenceTaskIdMismatch"),
    ("evidenceTaskRevisionEq", "evidenceTaskRevisionMismatch"),
    ("evidenceInvocationEq", "evidenceInvocationMismatch"),
    ("evidencePlanDigestEq", "evidencePlanDigestMismatch"),
];

fn verdict(matches: bool, outcome: &str, failed: Option<&str>) -> String {
    to_string(&obj(vec![
        ("matches", J::Bool(matches)),
        ("outcome", s(outcome)),
        ("failedCheck", match failed {
            Some(name) => s(name),
            None => J::Null,
        }),
    ]))
}

/// record 判定：proof 缺失即否且链全未取；否则 and 链逐项
/// 短路，首个不成立为 failedCheck，其后全 null。hex 不
/// 匹配 outcome=none（oracle 回 fullmatch 的 None）。
fn record_case(case: &J) -> Result<String, String> {
    let mut alive = bool_field(case, "proofPresent")?;
    let mut failed: Option<&'static str> = if alive { None } else { Some("proofAbsent") };
    for (name, fail) in STAGES {
        let ok = opt_bool_field(case, name, alive)?.unwrap_or(false);
        if alive && !ok {
            failed = Some(fail);
            alive = false;
        }
    }
    Ok(match failed {
        None => verdict(true, "true", None),
        Some("patchShaHexInvalid") => verdict(false, "none", failed),
        Some(_) => verdict(false, "false", failed),
    })
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "record" => record_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn engineering_record_check_stdin_cli() -> ExitCode {
    use std::io::Read as _;
    let malformed = |msg: &str| -> ExitCode {
        println!("{}", to_string(&obj(vec![
            ("ok", J::Bool(false)),
            ("code", s("malformed")),
            ("error", s(&format!("输入畸形: {msg}"))),
        ])));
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
    println!("{}", to_string(&obj(vec![
        ("ok", J::Bool(true)),
        ("results", J::Arr(results)),
    ])));
    ExitCode::from(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn verdict_of(text: &str) -> String {
        check_case(&parse(text).unwrap()).unwrap()
            .get("value").unwrap().as_str().to_string()
    }

    fn good() -> String {
        let mut text = r#"{"kind":"record","proofPresent":true"#.to_string();
        for (name, _) in STAGES {
            text += &format!(r#","{name}":true"#);
        }
        text + "}"
    }

    #[test]
    fn record_paths() {
        assert_eq!(verdict_of(&good()),
                   r#"{"matches":true,"outcome":"true","failedCheck":null}"#);
        // proof 缺失：链全 null
        let mut absent = r#"{"kind":"record","proofPresent":false"#.to_string();
        for (name, _) in STAGES {
            absent += &format!(r#","{name}":null"#);
        }
        absent += "}";
        assert_eq!(verdict_of(&absent),
                   r#"{"matches":false,"outcome":"false","failedCheck":"proofAbsent"}"#);
        // hex 不匹配 outcome=none，其后全 null
        let mut hex = good().replace("\"patchShaHex\":true",
                                     "\"patchShaHex\":false");
        for (name, _) in &STAGES[6..] {
            hex = hex.replace(&format!("\"{name}\":true"),
                              &format!("\"{name}\":null"));
        }
        assert_eq!(verdict_of(&hex),
                   r#"{"matches":false,"outcome":"none","failedCheck":"patchShaHexInvalid"}"#);
        // 末项不匹配 outcome=false
        let tail = good().replace("\"evidencePlanDigestEq\":true",
                                  "\"evidencePlanDigestEq\":false");
        assert_eq!(verdict_of(&tail),
                   r#"{"matches":false,"outcome":"false","failedCheck":"evidencePlanDigestMismatch"}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // proof 缺失却带链事实
        let bad = good().replace("\"proofPresent\":true",
                                 "\"proofPresent\":false");
        assert!(check_case(&parse(&bad).unwrap()).is_err());
        // 链失败后仍带后续事实
        let bad2 = good().replace("\"schemaEq\":true",
                                  "\"schemaEq\":false");
        assert!(check_case(&parse(&bad2).unwrap()).is_err());
        // 全好链中途 null
        let bad3 = good().replace("\"publishedFalse\":true",
                                  "\"publishedFalse\":null");
        assert!(check_case(&parse(&bad3).unwrap()).is_err());
        // bogus kind / 缺字段
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"record"}"#).unwrap()).is_err());
    }
}
