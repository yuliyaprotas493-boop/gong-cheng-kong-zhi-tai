// issue_inbox_summary.rs —— issue 队列 inbox 摘要有效性判定核
// 自 Python 迁入 Rust 单判定（加速Rust25，工部施工待刑部
// 独立审；MiniMax/GLM 额度 0 零调用明标降级，DeepSeek
// 真派证据见前端证据文件）。范围：backend/orca/
// github_issue_queue.py _valid_inbox_summary——非 dict/
// 缺 required 键/有 extra 键即无效；否则 status/workflow/
// sourceIssueId/sourceLinearIssueId 四子判定（按 kind 分支）
// 与 kind/title/reference/url/receivedAt 终链 and 短路，
// 首个不成立即无效，唯一来源本文件 console-core
// issue-inbox-summary-check --stdin。Python 薄壳只提取
// 布尔/枚举事实并保 oracle 访问/短路顺序（短路后字段标
// null，Rust 校验 null 一致性，事实不一致畸形 exit 2）：
// value/title/reference/url/kind/source/id 原文、路径、
// 密钥不入 stdin，只送布尔/枚举事实，env 仅 PATH 由
// Python 侧守。原判定留 _valid_inbox_summary_python 作
// oracle/回滚（ISSUE_INBOX_SUMMARY_RUST_CHECK=0 纯 Python
// 降级非等价明标）；二进制缺失/超时/畸形/假 verdict
// 护栏拒绝时 fail-closed 返回 False（绝不放行无效摘要
// 展示），记 LAST_RUST_ERROR，不造绿。假 verdict 护栏
// （Python 侧）：verdict 须与全部事实 expected 严格相等
// （guard 只拒不放行，放行仍须 Rust verdict）；语义级假
// verdict 属二进制信任边界，不宣称全拦。未迁明标：
// _safe_source_url URL 解析/正则、linear UUID 正则、
// 队列 IO/锁/签名校验/摘要组装留 Python（只送其布尔
// 结果事实）。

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

/// and 链事实：want=链至此仍活；返回本项是否成立（未取=false 不用）。
fn chain_fact(case: &J, name: &str, alive: bool) -> Result<bool, String> {
    Ok(opt_bool_field(case, name, alive)?.unwrap_or(false))
}

const STAGE_B: &[&str] = &[
    "statusKindIsIssueStatus", "statusSourceGithub",
    "ticketStatusOpenClosed", "ticketStatusNotIn",
    "workflowKindIsLinearIssueStatus", "workflowSourceLinear",
    "workflowIsStr", "workflowStripNonEmpty", "workflowLenLe128",
    "workflowNoNul", "workflowNotIn", "sidSourceGithub",
    "sidNotIn", "sidTypeInt", "sidPositive", "linearKindInSet",
    "linearNotIn", "linearSourceLinear", "linearIdIsStr",
    "linearIdUuid",
];
const FINAL: &[&str] = &[
    "kindIsStr", "kindInKinds", "titleIsStr", "titleLenLe160",
    "referenceIsStr", "referenceLenLe128", "urlIsStr",
    "urlEmptyOrSafe", "receivedIsNone", "receivedTypeNumeric",
    "receivedNonNeg", "receivedFiniteOk",
];

fn verdict(valid: bool, failed: Option<&str>) -> String {
    to_string(&obj(vec![
        ("valid", J::Bool(valid)),
        ("failedCheck", match failed {
            Some(name) => s(name),
            None => J::Null,
        }),
    ]))
}

fn all_null(case: &J, names: &[&str]) -> Result<(), String> {
    for name in names {
        opt_bool_field(case, name, false)?;
    }
    Ok(())
}

fn summary_case(case: &J) -> Result<String, String> {
    // 门：非 dict / 缺 required / 有 extra，or 短路
    if !bool_field(case, "valueIsDict")? {
        opt_bool_field(case, "requiredSubset", false)?;
        opt_bool_field(case, "hasExtraKeys", false)?;
        all_null(case, STAGE_B)?;
        match case.get("sidKindCat") {
            Some(J::Null) => {}
            _ => return Err("sidKindCat 门短路应为 null（事实不一致）".into()),
        }
        all_null(case, FINAL)?;
        return Ok(verdict(false, Some("valueNotDict")));
    }
    if !opt_bool_field(case, "requiredSubset", true)?.unwrap() {
        opt_bool_field(case, "hasExtraKeys", false)?;
        all_null(case, STAGE_B)?;
        match case.get("sidKindCat") {
            Some(J::Null) => {}
            _ => return Err("sidKindCat 门短路应为 null（事实不一致）".into()),
        }
        all_null(case, FINAL)?;
        return Ok(verdict(false, Some("requiredMissing")));
    }
    if opt_bool_field(case, "hasExtraKeys", true)?.unwrap() {
        all_null(case, STAGE_B)?;
        match case.get("sidKindCat") {
            Some(J::Null) => {}
            _ => return Err("sidKindCat 门短路应为 null（事实不一致）".into()),
        }
        all_null(case, FINAL)?;
        return Ok(verdict(false, Some("extraKeys")));
    }
    // 子判定一 status（eager，分支 null 一致性）
    let status_valid = if bool_field(case, "statusKindIsIssueStatus")? {
        let src = opt_bool_field(case, "statusSourceGithub", true)?.unwrap();
        let open = chain_fact(case, "ticketStatusOpenClosed", src)?;
        opt_bool_field(case, "ticketStatusNotIn", false)?;
        src && open
    } else {
        opt_bool_field(case, "statusSourceGithub", false)?;
        opt_bool_field(case, "ticketStatusOpenClosed", false)?;
        opt_bool_field(case, "ticketStatusNotIn", true)?.unwrap()
    };
    // 子判定二 workflow（and 链逐项 null 一致性）
    let workflow_valid = if bool_field(case, "workflowKindIsLinearIssueStatus")? {
        opt_bool_field(case, "workflowNotIn", false)?;
        let mut alive = opt_bool_field(case, "workflowSourceLinear", true)?.unwrap();
        for name in ["workflowIsStr", "workflowStripNonEmpty",
                     "workflowLenLe128", "workflowNoNul"] {
            let ok = chain_fact(case, name, alive)?;
            alive = alive && ok;
        }
        alive
    } else {
        for name in ["workflowSourceLinear", "workflowIsStr",
                     "workflowStripNonEmpty", "workflowLenLe128",
                     "workflowNoNul"] {
            opt_bool_field(case, name, false)?;
        }
        opt_bool_field(case, "workflowNotIn", true)?.unwrap()
    };
    // 子判定三 sourceIssueId（kind 类别枚举分支）
    let sid_valid = match str_field(case, "sidKindCat")? {
        "update_status" => {
            opt_bool_field(case, "sidNotIn", false)?;
            let src = opt_bool_field(case, "sidSourceGithub", true)?.unwrap();
            let ty = chain_fact(case, "sidTypeInt", src)?;
            let pos = chain_fact(case, "sidPositive", src && ty)?;
            src && ty && pos
        }
        "issue_comment" => {
            let src = opt_bool_field(case, "sidSourceGithub", true)?.unwrap();
            let not_in = chain_fact(case, "sidNotIn", src)?;
            let need = src && !not_in;
            let ty = chain_fact(case, "sidTypeInt", need)?;
            let pos = chain_fact(case, "sidPositive", need && ty)?;
            src && (not_in || (ty && pos))
        }
        "other" => {
            for name in ["sidSourceGithub", "sidTypeInt", "sidPositive"] {
                opt_bool_field(case, name, false)?;
            }
            opt_bool_field(case, "sidNotIn", true)?.unwrap()
        }
        cat => return Err(format!("未知 sidKindCat: {cat}")),
    };
    // 子判定四 sourceLinearIssueId（or/and 混合短路）
    let linear_valid = if bool_field(case, "linearKindInSet")? {
        let not_in = opt_bool_field(case, "linearNotIn", true)?.unwrap();
        let src = chain_fact(case, "linearSourceLinear", !not_in)?;
        let is_str = chain_fact(case, "linearIdIsStr", !not_in && src)?;
        let uuid = chain_fact(case, "linearIdUuid", !not_in && src && is_str)?;
        not_in || (src && is_str && uuid)
    } else {
        for name in ["linearSourceLinear", "linearIdIsStr", "linearIdUuid"] {
            opt_bool_field(case, name, false)?;
        }
        opt_bool_field(case, "linearNotIn", true)?.unwrap()
    };
    // 终链 and 短路：计算子判定夹在事实之间，失败后全 null
    let mut failed: Option<&str> = None;
    fn step(failed: &mut Option<&str>, ok: bool, name: &'static str) {
        if failed.is_none() && !ok {
            *failed = Some(name);
        }
    }
    fn alive(failed: &Option<&str>) -> bool { failed.is_none() }
    let ok = chain_fact(case, "kindIsStr", alive(&failed))?;
    step(&mut failed, ok, "kindNotStr");
    let ok = chain_fact(case, "kindInKinds", alive(&failed))?;
    step(&mut failed, ok, "kindNotInKinds");
    step(&mut failed, status_valid, "statusInvalid");
    step(&mut failed, workflow_valid, "workflowStatusInvalid");
    step(&mut failed, sid_valid, "sourceIdInvalid");
    step(&mut failed, linear_valid, "linearSourceIdInvalid");
    for (name, fail) in [
        ("titleIsStr", "titleNotStr"), ("titleLenLe160", "titleTooLong"),
        ("referenceIsStr", "referenceNotStr"),
        ("referenceLenLe128", "referenceTooLong"),
        ("urlIsStr", "urlNotStr"), ("urlEmptyOrSafe", "urlUnsafe"),
    ] {
        let ok = chain_fact(case, name, alive(&failed))?;
        step(&mut failed, ok, fail);
    }
    // received：is None or (type 数值 and >=0 and finite 口径)
    if alive(&failed) {
        let is_none = opt_bool_field(case, "receivedIsNone", true)?.unwrap();
        if is_none {
            all_null(case, &["receivedTypeNumeric", "receivedNonNeg",
                             "receivedFiniteOk"])?;
        } else {
            let ty = opt_bool_field(case, "receivedTypeNumeric", true)?.unwrap();
            let non_neg = chain_fact(case, "receivedNonNeg", ty)?;
            let finite = chain_fact(case, "receivedFiniteOk", ty && non_neg)?;
            step(&mut failed, ty && non_neg && finite, "receivedInvalid");
        }
    } else {
        all_null(case, &["receivedIsNone", "receivedTypeNumeric",
                         "receivedNonNeg", "receivedFiniteOk"])?;
    }
    Ok(verdict(failed.is_none(), failed))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "inbox_summary" => summary_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn issue_inbox_summary_check_stdin_cli() -> ExitCode {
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

    // 全好 case（github issue，sourceIssueId 在场正整数）
    fn good() -> String {
        r#"{"kind":"inbox_summary","valueIsDict":true,
        "requiredSubset":true,"hasExtraKeys":false,
        "statusKindIsIssueStatus":false,"statusSourceGithub":null,
        "ticketStatusOpenClosed":null,"ticketStatusNotIn":true,
        "workflowKindIsLinearIssueStatus":false,
        "workflowSourceLinear":null,"workflowIsStr":null,
        "workflowStripNonEmpty":null,"workflowLenLe128":null,
        "workflowNoNul":null,"workflowNotIn":true,
        "sidKindCat":"issue_comment","sidSourceGithub":true,
        "sidNotIn":false,"sidTypeInt":true,"sidPositive":true,
        "linearKindInSet":false,"linearNotIn":true,
        "linearSourceLinear":null,"linearIdIsStr":null,
        "linearIdUuid":null,"kindIsStr":true,"kindInKinds":true,
        "titleIsStr":true,"titleLenLe160":true,
        "referenceIsStr":true,"referenceLenLe128":true,
        "urlIsStr":true,"urlEmptyOrSafe":true,
        "receivedIsNone":true,"receivedTypeNumeric":null,
        "receivedNonNeg":null,"receivedFiniteOk":null}"#
            .replace(char::is_whitespace, "")
    }

    #[test]
    fn good_valid_and_gate_failures() {
        assert_eq!(verdict_of(&good()),
                   r#"{"valid":true,"failedCheck":null}"#);
        // received 数值链全好
        let num = good().replace("\"receivedIsNone\":true",
            "\"receivedIsNone\":false,\"receivedTypeNumeric\":true,\
             \"receivedNonNeg\":true,\"receivedFiniteOk\":true")
            .replace(",\"receivedTypeNumeric\":null,\
                      \"receivedNonNeg\":null,\"receivedFiniteOk\":null", "");
        assert_eq!(verdict_of(&num),
                   r#"{"valid":true,"failedCheck":null}"#);
    }

    #[test]
    fn sub_and_final_failures() {
        // status 无效（ticketStatus 在场但 kind 非 issue_status）：
        // 终链 kind 两项已取、其后全 null
        let mut bad = good().replace("\"ticketStatusNotIn\":true",
                                     "\"ticketStatusNotIn\":false");
        for name in ["titleIsStr", "titleLenLe160", "referenceIsStr",
                     "referenceLenLe128", "urlIsStr", "urlEmptyOrSafe",
                     "receivedIsNone"] {
            bad = bad.replace(&format!("\"{name}\":true"),
                              &format!("\"{name}\":null"));
        }
        assert_eq!(verdict_of(&bad),
                   r#"{"valid":false,"failedCheck":"statusInvalid"}"#);
        // title 过长：其后 null
        let mut bad2 = good().replace("\"titleLenLe160\":true",
                                      "\"titleLenLe160\":false");
        for name in ["referenceIsStr", "referenceLenLe128", "urlIsStr",
                     "urlEmptyOrSafe", "receivedIsNone"] {
            bad2 = bad2.replace(&format!("\"{name}\":true"),
                                &format!("\"{name}\":null"));
        }
        assert_eq!(verdict_of(&bad2),
                   r#"{"valid":false,"failedCheck":"titleTooLong"}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // 终链失败后仍带后续事实
        let bad = good().replace("\"kindIsStr\":true", "\"kindIsStr\":false");
        assert!(check_case(&parse(&bad).unwrap()).is_err());
        // 分支外事实非 null
        let bad2 = good().replace("\"statusSourceGithub\":null",
                                  "\"statusSourceGithub\":true");
        assert!(check_case(&parse(&bad2).unwrap()).is_err());
        // 全好链中途 null
        let bad3 = good().replace("\"urlEmptyOrSafe\":true",
                                  "\"urlEmptyOrSafe\":null");
        assert!(check_case(&parse(&bad3).unwrap()).is_err());
        // 未知 sidKindCat / bogus kind / 缺字段
        let bad4 = good().replace("issue_comment", "bogus_cat");
        assert!(check_case(&parse(&bad4).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"inbox_summary"}"#).unwrap()).is_err());
    }
}
