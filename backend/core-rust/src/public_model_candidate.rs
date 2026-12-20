// public_model_candidate.rs —— 公开模型证据候选判定核
// 自 Python 迁入 Rust 单判定（加速Rust26，工部施工待刑部
// 独立审；MiniMax/GLM 额度 0 零调用明标降级，DeepSeek
// 真派证据见前端证据文件）。范围：backend/orca/
// public_model_data.py named_model + candidate 判定门——
// named（source 假即否；adapter/protocol 为 ag-ui 时须
// response 在场且 modelVerified is True；否则真）与
// candidate 续链（data 为 dict 且 version==1、fetchedAt
// 类型/新鲜度、发布新鲜度、benchmark 分值类型/有限/
// 区间，逐项短路首个不成立即无候选），唯一来源本文件
// console-core public-model-candidate-check --stdin 两
// kind `named`/`candidate`。Python 薄壳只提取布尔事实并
// 保 oracle 访问/短路顺序（短路后字段标 null，Rust 校验
// null 一致性，事实不一致畸形 exit 2）：source/response/
// data/binding/model/seat/价格原文、路径、密钥不入
// stdin，只送布尔事实，env 仅 PATH 由 Python 侧守。原
// 判定留 named_model_python/candidate_python 作 oracle/
// 回滚（PUBLIC_MODEL_CANDIDATE_RUST_CHECK=0 纯 Python
// 降级非等价明标）；二进制缺失/超时/畸形/假 verdict
// 护栏拒绝时 fail-closed（named 返回 False、candidate
// 返回 None，绝不放行未核模型/过期证据），记
// LAST_RUST_ERROR，不造绿。假 verdict 护栏（Python 侧）：
// verdict 须与全部事实 expected 严格相等（guard 只拒不
// 放行，放行仍须 Rust verdict）；语义级假 verdict 属二
// 进制信任边界，不宣称全拦。未迁明标：网络抓取 get/
// refresh、CSV/Decimal 价格解析 parse_benchmark/
// parse_prices、model/category/price 查表与候选 dict
// 组装留 Python（只送其布尔结果事实）。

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

fn all_null(case: &J, names: &[&str]) -> Result<(), String> {
    for name in names {
        opt_bool_field(case, name, false)?;
    }
    Ok(())
}

const NAMED_REST: &[&str] = &[
    "adapterAgUi", "responseTruthy", "protocolAgUi",
    "branchResponseTruthy", "modelVerifiedTrue",
];
const STAGES: &[(&str, &str)] = &[
    ("dataIsDict", "dataNotDict"),
    ("versionEq1", "versionNot1"),
    ("fetchedTypeOk", "fetchedTypeInvalid"),
    ("fetchedAgeOk", "fetchedAgeInvalid"),
    ("releaseAgeOk", "releaseAgeInvalid"),
    ("valueTypeOk", "valueTypeInvalid"),
    ("valueFinite", "valueNotFinite"),
    ("valueRangeOk", "valueOutOfRange"),
];

fn verdict(key: &str, ok: bool, failed: Option<&str>) -> String {
    to_string(&obj(vec![
        (key, J::Bool(ok)),
        ("failedCheck", match failed {
            Some(name) => s(name),
            None => J::Null,
        }),
    ]))
}

/// named 判定：Ok(None)=命名成立；Ok(Some(failed))=不成立。
/// 校验短路 null 一致性（adapter 真则 responseTruthy/
/// protocolAgUi 未取、response 假则 protocol 未取、分支
/// 未入则 branch/modelVerified 未取、branch 假则
/// modelVerified 未取）。
fn named_failed(case: &J) -> Result<Option<&'static str>, String> {
    if !bool_field(case, "sourceTruthy")? {
        all_null(case, NAMED_REST)?;
        return Ok(Some("sourceFalsy"));
    }
    if opt_bool_field(case, "adapterAgUi", true)?.unwrap() {
        opt_bool_field(case, "responseTruthy", false)?;
        opt_bool_field(case, "protocolAgUi", false)?;
    } else if !opt_bool_field(case, "responseTruthy", true)?.unwrap() {
        all_null(case, &["protocolAgUi", "branchResponseTruthy",
                         "modelVerifiedTrue"])?;
        return Ok(None);
    } else if !opt_bool_field(case, "protocolAgUi", true)?.unwrap() {
        all_null(case, &["branchResponseTruthy", "modelVerifiedTrue"])?;
        return Ok(None);
    }
    // ag-ui 分支：response 在场且 modelVerified is True
    let branch = opt_bool_field(case, "branchResponseTruthy", true)?.unwrap();
    let verified = chain_fact(case, "modelVerifiedTrue", branch)?;
    Ok(if branch && verified {
        None
    } else {
        Some("modelNotVerified")
    })
}

fn named_case(case: &J) -> Result<String, String> {
    let failed = named_failed(case)?;
    Ok(verdict("named", failed.is_none(), failed))
}

fn candidate_case(case: &J) -> Result<String, String> {
    let mut failed = named_failed(case)?;
    // named 不成立则续链全未取；成立则逐项 and 短路
    let mut alive = failed.is_none();
    for (name, fail) in STAGES {
        let ok = chain_fact(case, name, alive)?;
        if alive && !ok {
            failed = Some(fail);
            alive = false;
        }
    }
    Ok(verdict("eligible", failed.is_none(), failed))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "named" => named_case(case)?,
        "candidate" => candidate_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn public_model_candidate_check_stdin_cli() -> ExitCode {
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

    fn named_good() -> String {
        r#"{"kind":"named","sourceTruthy":true,"adapterAgUi":false,
        "responseTruthy":false,"protocolAgUi":null,
        "branchResponseTruthy":null,"modelVerifiedTrue":null}"#
            .replace(char::is_whitespace, "")
    }

    fn candidate_good() -> String {
        r#"{"kind":"candidate","sourceTruthy":true,"adapterAgUi":true,
        "responseTruthy":null,"protocolAgUi":null,
        "branchResponseTruthy":true,"modelVerifiedTrue":true,
        "dataIsDict":true,"versionEq1":true,"fetchedTypeOk":true,
        "fetchedAgeOk":true,"releaseAgeOk":true,"valueTypeOk":true,
        "valueFinite":true,"valueRangeOk":true}"#
            .replace(char::is_whitespace, "")
    }

    #[test]
    fn named_paths() {
        assert_eq!(verdict_of(&named_good()),
                   r#"{"named":true,"failedCheck":null}"#);
        // source 假
        let falsy = r#"{"kind":"named","sourceTruthy":false,
            "adapterAgUi":null,"responseTruthy":null,
            "protocolAgUi":null,"branchResponseTruthy":null,
            "modelVerifiedTrue":null}"#.replace(char::is_whitespace, "");
        assert_eq!(verdict_of(&falsy),
                   r#"{"named":false,"failedCheck":"sourceFalsy"}"#);
        // protocol ag-ui 但未核实
        let unverified = r#"{"kind":"named","sourceTruthy":true,
            "adapterAgUi":false,"responseTruthy":true,
            "protocolAgUi":true,"branchResponseTruthy":true,
            "modelVerifiedTrue":false}"#.replace(char::is_whitespace, "");
        assert_eq!(verdict_of(&unverified),
                   r#"{"named":false,"failedCheck":"modelNotVerified"}"#);
        // adapter ag-ui 且 response 不在场
        let absent = r#"{"kind":"named","sourceTruthy":true,
            "adapterAgUi":true,"responseTruthy":null,
            "protocolAgUi":null,"branchResponseTruthy":false,
            "modelVerifiedTrue":null}"#.replace(char::is_whitespace, "");
        assert_eq!(verdict_of(&absent),
                   r#"{"named":false,"failedCheck":"modelNotVerified"}"#);
    }

    #[test]
    fn candidate_chain() {
        assert_eq!(verdict_of(&candidate_good()),
                   r#"{"eligible":true,"failedCheck":null}"#);
        // fetched 过期：其后全 null
        let mut stale = candidate_good()
            .replace("\"fetchedAgeOk\":true", "\"fetchedAgeOk\":false");
        for name in ["releaseAgeOk", "valueTypeOk", "valueFinite",
                     "valueRangeOk"] {
            stale = stale.replace(&format!("\"{name}\":true"),
                                  &format!("\"{name}\":null"));
        }
        assert_eq!(verdict_of(&stale),
                   r#"{"eligible":false,"failedCheck":"fetchedAgeInvalid"}"#);
        // named 不成立：续链全 null
        let unnamed = r#"{"kind":"candidate","sourceTruthy":false,
            "adapterAgUi":null,"responseTruthy":null,
            "protocolAgUi":null,"branchResponseTruthy":null,
            "modelVerifiedTrue":null,"dataIsDict":null,
            "versionEq1":null,"fetchedTypeOk":null,
            "fetchedAgeOk":null,"releaseAgeOk":null,
            "valueTypeOk":null,"valueFinite":null,
            "valueRangeOk":null}"#.replace(char::is_whitespace, "");
        assert_eq!(verdict_of(&unnamed),
                   r#"{"eligible":false,"failedCheck":"sourceFalsy"}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // 源假却 adapter 真（DeepSeek 真派意见一）
        let bad = named_good().replace("\"sourceTruthy\":true",
                                       "\"sourceTruthy\":false");
        assert!(check_case(&parse(&bad).unwrap()).is_err());
        // 响应假却 protocol 真（意见二）
        let bad2 = named_good().replace("\"protocolAgUi\":null",
                                        "\"protocolAgUi\":true");
        assert!(check_case(&parse(&bad2).unwrap()).is_err());
        // branch 假却 modelVerified 真（意见三）
        let bad3 = candidate_good()
            .replace("\"branchResponseTruthy\":true",
                     "\"branchResponseTruthy\":false");
        assert!(check_case(&parse(&bad3).unwrap()).is_err());
        // 链失败后仍带后续事实 / 全好链中途 null / bogus kind
        let bad4 = candidate_good().replace("\"versionEq1\":true",
                                            "\"versionEq1\":false");
        assert!(check_case(&parse(&bad4).unwrap()).is_err());
        let bad5 = candidate_good().replace("\"valueFinite\":true",
                                            "\"valueFinite\":null");
        assert!(check_case(&parse(&bad5).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"named"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"candidate"}"#).unwrap()).is_err());
    }
}
