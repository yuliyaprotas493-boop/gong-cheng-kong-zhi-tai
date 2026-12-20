// context_text.rs —— 终端上下文文本校验判定核
// 自 Python 迁入 Rust 单判定（加速Rust32 工部施工待刑部
// 独立审，本地未推云端；真派证据见前端证据文件）。
// 范围：backend/orca/terminal_context.py validate_text
// 判定——非 str 或空 raise ValueError('context text
// required')；UTF-8 strict 编码失败 raise
// 'invalid UTF-8 context'；字节长>16384 raise
// 'context text too large'；含控制字符（ord<32 且非
// \n/\t，或 ord==127）raise 'control characters are
// not allowed'；否则返回字节长。唯一来源本文件
// console-core context-text-check --stdin kind
// `context_text`。Python 薄壳只提取布尔/数值事实并保
// oracle 短路顺序（isStr→nonEmpty→utf8Ok→byteSize→
// hasControl；短路未取事实标 null 且 Rust 校验一致性）：
// 非 str 时 nonEmpty 及其后须 null；str 但空时 utf8Ok
// 及其后须 null；编码失败时 byteSize/hasControl 须
// null；byteSize 为 min(字节长,16385) 钳制值（合法域
// <=16384 内即真实字节长作返回值，域外映射 16385 仍
// 超限故钳制等价，且超大文本原文不入 stdin），
// byteSize>16384 时 hasControl 须 null（oracle 未扫
// 控制字符即 raise）。文本原文/路径/密钥不入 stdin，
// env 仅 PATH 由 Python 侧守。事实不一致/畸形/bogus
// exit 2。原判定留 validate_text_python 作 oracle/回滚
// （CONTEXT_TEXT_RUST_CHECK=0 纯 Python 降级非等价
// 明标）；二进制缺失/超时/畸形/假 verdict 护栏拒绝时
// fail-closed：raise ValueError('context text
// required')，绝不放行，记 LAST_CONTEXT_TEXT_RUST_ERROR，
// 不造绿。假 verdict 护栏（Python 侧）：verdict 须与
// 全部事实 expected 严格相等（guard 只拒不放行，放行
// 仍须 Rust verdict）；语义级假 verdict 属二进制信任
// 边界，不宣称全拦。未迁明标：session 校验、私有目录/
// 文件读写与 packet 校验留 Python。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

const MAX_TEXT_BYTES: i64 = 16 * 1024;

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

/// 钳制字节长或 null；want 与实际不一致 = 事实不一致
/// 畸形，非 null 时须为 [1, MAX_TEXT_BYTES+1] 整数
/// （非空 str 编码成功字节长至少 1）。
fn opt_size_field(case: &J, name: &str, want: bool) -> Result<Option<i64>, String> {
    match case.get(name) {
        Some(J::Null) => {
            if want {
                Err(format!("{name} 应为数值却为 null（事实不一致）"))
            } else {
                Ok(None)
            }
        }
        Some(J::Num(n)) => {
            if !want {
                return Err(format!("{name} 短路未取应为 null（事实不一致）"));
            }
            if !n.is_finite() || n.fract() != 0.0
                || *n < 1.0 || *n > (MAX_TEXT_BYTES + 1) as f64 {
                return Err(format!(
                    "{name} 须为 [1,{}] 钳制整数", MAX_TEXT_BYTES + 1));
            }
            Ok(Some(*n as i64))
        }
        _ => Err(format!("case 缺数值或 null {name}")),
    }
}

/// validate_text 判定：code + size（ok 时为字节长）。
fn context_text_case(case: &J) -> Result<String, String> {
    let is_str = bool_field(case, "isStr")?;
    let non_empty = opt_bool_field(case, "nonEmpty", is_str)?;
    let present = is_str && non_empty == Some(true);
    let utf8_ok = opt_bool_field(case, "utf8Ok", present)?;
    let encoded = present && utf8_ok == Some(true);
    let byte_size = opt_size_field(case, "byteSize", encoded)?;
    let within = encoded && byte_size.unwrap() <= MAX_TEXT_BYTES;
    let has_control = opt_bool_field(case, "hasControl", within)?;
    let (code, size) = if !present {
        ("required", J::Null)
    } else if !encoded {
        ("invalid_utf8", J::Null)
    } else if !within {
        ("too_large", J::Null)
    } else if has_control == Some(true) {
        ("control", J::Null)
    } else {
        ("ok", J::Num(byte_size.unwrap() as f64))
    };
    Ok(to_string(&obj(vec![("code", s(code)), ("size", size)])))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "context_text" => context_text_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn context_text_check_stdin_cli() -> ExitCode {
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

    fn case(is_str: bool, non_empty: Option<bool>,
            utf8_ok: Option<bool>, size: Option<i64>,
            control: Option<bool>) -> String {
        let ob = |v: Option<bool>| v.map(|b| b.to_string()).unwrap_or("null".into());
        let oi = |v: Option<i64>| v.map(|n| n.to_string()).unwrap_or("null".into());
        format!(concat!(
            r#"{{"kind":"context_text","isStr":{},"nonEmpty":{}, "#,
            r#""utf8Ok":{},"byteSize":{},"hasControl":{}}}"#),
            is_str, ob(non_empty), ob(utf8_ok), oi(size), ob(control))
    }

    #[test]
    fn context_text_paths() {
        // 非 str / 空 str 短路 required
        assert_eq!(verdict_of(&case(false, None, None, None, None)),
                   r#"{"code":"required","size":null}"#);
        assert_eq!(verdict_of(&case(true, Some(false), None, None, None)),
                   r#"{"code":"required","size":null}"#);
        // 编码失败 invalid_utf8
        assert_eq!(verdict_of(&case(true, Some(true), Some(false), None, None)),
                   r#"{"code":"invalid_utf8","size":null}"#);
        // 钳制哨兵 16385 too_large（hasControl 未取）
        assert_eq!(verdict_of(&case(true, Some(true), Some(true), Some(16385), None)),
                   r#"{"code":"too_large","size":null}"#);
        // 控制字符 control
        assert_eq!(verdict_of(&case(true, Some(true), Some(true), Some(5), Some(true))),
                   r#"{"code":"control","size":null}"#);
        // 正常 / 最小 / 恰上限 ok 返回字节长
        assert_eq!(verdict_of(&case(true, Some(true), Some(true), Some(1), Some(false))),
                   r#"{"code":"ok","size":1}"#);
        assert_eq!(verdict_of(&case(true, Some(true), Some(true), Some(16384), Some(false))),
                   r#"{"code":"ok","size":16384}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // 非 str 却带后续事实
        assert!(check_case(&parse(&case(false, Some(true), None, None, None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(false, None, Some(true), None, None)).unwrap()).is_err());
        // 空 str 却带 utf8Ok / 非空却 utf8Ok null
        assert!(check_case(&parse(&case(true, Some(false), Some(true), None, None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), None, None, None)).unwrap()).is_err());
        // 编码失败却带 byteSize / 编码成功却 byteSize null
        assert!(check_case(&parse(&case(true, Some(true), Some(false), Some(5), None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), Some(true), None, None)).unwrap()).is_err());
        // 超限却带 hasControl / 入域却 hasControl null
        assert!(check_case(&parse(&case(true, Some(true), Some(true), Some(16385), Some(false))).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), Some(true), Some(5), None)).unwrap()).is_err());
        // byteSize 超钳制域 / 0 / 小数
        assert!(check_case(&parse(&case(true, Some(true), Some(true), Some(16386), None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), Some(true), Some(0), Some(false))).unwrap()).is_err());
        let text = case(true, Some(true), Some(true), Some(5), Some(false))
            .replace("\"byteSize\":5", "\"byteSize\":5.5");
        assert!(check_case(&parse(&text).unwrap()).is_err());
        // 类型错 / bogus kind / 缺字段
        let text = case(true, Some(true), Some(true), Some(5), Some(false))
            .replace("\"isStr\":true", "\"isStr\":1");
        assert!(check_case(&parse(&text).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"context_text"}"#).unwrap()).is_err());
    }
}
