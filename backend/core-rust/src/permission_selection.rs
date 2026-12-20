// permission_selection.rs —— ACP 权限选择安全闸判定核
// 自 Python 迁入 Rust 单判定（加速Rust29，工部施工待刑部
// 独立审；真派证据见前端证据文件）。范围：backend/orca/
// acp_console_client.py _permission_selection 判定——
// authorized = storage_ready 真值且 approver 为 str 且在
// AUTHORIZED 名单内；want = authorized 且 kind=="allow"
// 时 allow_once、authorized 且 kind=="always" 时
// allow_always、否则 reject_once；opt 先取过滤后首个
// kind==want 的选项，无则首个 reject_once 兜底，再无则
// cancelled。唯一来源本文件 console-core
// permission-selection-check --stdin kind `permission`。
// Python 薄壳只提取布尔事实并保 oracle 访问/短路顺序
// （decision 非 dict 作 None、approver 默认 ""、
// storage_ready 真值求值在 approver 名单检查之前、kind
// 提取在 authorized 之后、opts 过滤逐字保留、approver/
// kind 原样返回、option 为原 dict 对象、outcome 组装
// 留 Python）：approver 原文、optionId、路径、密钥不入
// stdin，只送 storageReady/approverAuthorized/kindAllow/
// kindAlways/hasAllowOnce/hasAllowAlways/hasRejectOnce，
// env 仅 PATH 由 Python 侧守。短路未取的事实标 null 且
// Rust 校验一致性（storageReady 假时 approverAuthorized
// 须 null、真时须 bool；未 authorized 时 kind 两事实须
// null；authorized 时 kindAllow 须 bool 且 kindAlways 在
// kindAllow 真时 null、否则 bool），事实不一致/畸形/
// bogus exit 2。原判定留 _permission_selection_python
// 作 oracle/回滚（ACP_PERMISSION_RUST_CHECK=0 纯 Python
// 降级非等价明标）；二进制缺失/超时/畸形/假 verdict
// 护栏拒绝时 fail-closed：authorized=False，只选
// reject_once（有则选）否则 cancelled，绝不 allow，记
// LAST_PERMISSION_RUST_ERROR，不造绿。假 verdict 护栏
// （Python 侧）：verdict 须与全部事实 expected 严格相等
// （guard 只拒不放行，放行仍须 Rust verdict）；语义级
// 假 verdict 属二进制信任边界，不宣称全拦。未迁明标：
// decision/opts 过滤、approver/kind 提取、按 selectedKind
// 取首个匹配 opt、outcome 组装与 hook-inbox IO 留 Python。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

fn str_field<'a>(case: &'a J, name: &str) -> Result<&'a str, String> {
    match case.get(name) {
        Some(J::Str(t)) => Ok(t.as_str()),
        _ => Err(format!("case 缺字符串 {name}")),
    }
}

fn bool_field(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case 缺布尔 {name}")),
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

fn verdict(authorized: bool, want: &str, selected: &str) -> String {
    to_string(&obj(vec![
        ("authorized", J::Bool(authorized)),
        ("want", s(want)),
        ("selectedKind", s(selected)),
    ]))
}

/// permission 判定：authorized/want/selectedKind 三决定。
fn permission_case(case: &J) -> Result<String, String> {
    let storage_ready = bool_field(case, "storageReady")?;
    let approver_authorized = opt_bool_field(case, "approverAuthorized", storage_ready)?;
    let authorized = storage_ready && approver_authorized == Some(true);
    let kind_allow = opt_bool_field(case, "kindAllow", authorized)?;
    // kindAlways 仅 authorized 且 kindAllow 为假时才取
    // （oracle want 三元短路：kind=="allow" 真时不查 always）。
    let kind_always = opt_bool_field(
        case,
        "kindAlways",
        authorized && kind_allow == Some(false),
    )?;
    let has_allow_once = bool_field(case, "hasAllowOnce")?;
    let has_allow_always = bool_field(case, "hasAllowAlways")?;
    let has_reject_once = bool_field(case, "hasRejectOnce")?;
    let want = if authorized && kind_allow == Some(true) {
        "allow_once"
    } else if authorized && kind_always == Some(true) {
        "allow_always"
    } else {
        "reject_once"
    };
    let want_present = match want {
        "allow_once" => has_allow_once,
        "allow_always" => has_allow_always,
        _ => has_reject_once,
    };
    let selected = if want_present {
        want
    } else if has_reject_once {
        "reject_once"
    } else {
        "cancelled"
    };
    Ok(verdict(authorized, want, selected))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "permission" => permission_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn permission_selection_check_stdin_cli() -> ExitCode {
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

    #[allow(clippy::too_many_arguments)]
    fn case(storage: bool, approver: Option<bool>, allow: Option<bool>,
            always: Option<bool>, has: [bool; 3]) -> String {
        let opt = |v: Option<bool>| v.map(|b| b.to_string()).unwrap_or("null".into());
        format!(concat!(
            r#"{{"kind":"permission","storageReady":{},"approverAuthorized":{},"#,
            r#""kindAllow":{},"kindAlways":{},"hasAllowOnce":{},"#,
            r#""hasAllowAlways":{},"hasRejectOnce":{}}}"#),
            storage, opt(approver), opt(allow), opt(always),
            has[0], has[1], has[2])
    }

    #[test]
    fn permission_paths() {
        // 授权 allow / always：选对应 allow
        assert_eq!(verdict_of(&case(true, Some(true), Some(true), None,
                                    [true, true, true])),
                   r#"{"authorized":true,"want":"allow_once","selectedKind":"allow_once"}"#);
        assert_eq!(verdict_of(&case(true, Some(true), Some(false), Some(true),
                                    [true, true, true])),
                   r#"{"authorized":true,"want":"allow_always","selectedKind":"allow_always"}"#);
        // 授权但 kind 其他：want reject
        assert_eq!(verdict_of(&case(true, Some(true), Some(false), Some(false),
                                    [true, true, true])),
                   r#"{"authorized":true,"want":"reject_once","selectedKind":"reject_once"}"#);
        // 名单外 / storage 未就绪：未授权 reject，kind 事实 null
        assert_eq!(verdict_of(&case(true, Some(false), None, None,
                                    [true, true, true])),
                   r#"{"authorized":false,"want":"reject_once","selectedKind":"reject_once"}"#);
        assert_eq!(verdict_of(&case(false, None, None, None,
                                    [true, true, true])),
                   r#"{"authorized":false,"want":"reject_once","selectedKind":"reject_once"}"#);
        // want 选项缺失：reject 兜底；reject 也缺：cancelled
        assert_eq!(verdict_of(&case(true, Some(true), Some(true), None,
                                    [false, true, true])),
                   r#"{"authorized":true,"want":"allow_once","selectedKind":"reject_once"}"#);
        assert_eq!(verdict_of(&case(true, Some(true), Some(false), Some(true),
                                    [true, false, false])),
                   r#"{"authorized":true,"want":"allow_always","selectedKind":"cancelled"}"#);
        assert_eq!(verdict_of(&case(false, None, None, None,
                                    [true, true, false])),
                   r#"{"authorized":false,"want":"reject_once","selectedKind":"cancelled"}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // storage 假却带 approverAuthorized / 真却 null
        assert!(check_case(&parse(&case(false, Some(true), None, None,
                                        [true; 3])).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, None, None, None,
                                        [true; 3])).unwrap()).is_err());
        // 未授权却带 kind 事实
        assert!(check_case(&parse(&case(true, Some(false), Some(true), None,
                                        [true; 3])).unwrap()).is_err());
        assert!(check_case(&parse(&case(false, None, None, Some(false),
                                        [true; 3])).unwrap()).is_err());
        // authorized 时 kindAllow null / kindAllow 真却带 kindAlways /
        // kindAllow 假却 kindAlways null
        assert!(check_case(&parse(&case(true, Some(true), None, None,
                                        [true; 3])).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), Some(true),
                                        Some(false), [true; 3])).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), Some(false), None,
                                        [true; 3])).unwrap()).is_err());
        // has 非布尔 / bogus kind / 缺字段 / storageReady 非布尔
        let text = case(true, Some(true), Some(true), None, [true; 3])
            .replace("\"hasRejectOnce\":true", "\"hasRejectOnce\":\"yes\"");
        assert!(check_case(&parse(&text).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"permission"}"#).unwrap()).is_err());
        let text = case(true, Some(true), Some(true), None, [true; 3])
            .replace("\"storageReady\":true", "\"storageReady\":1");
        assert!(check_case(&parse(&text).unwrap()).is_err());
    }
}
