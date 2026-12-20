// safe_path.rs —— 相对路径安全闸判定核
// 自 Python 迁入 Rust 单判定（加速Rust30，工部施工待刑部
// 独立审；真派证据见前端证据文件）。范围：backend/orca/
// engineering_artifact.py safe_path 判定——非 str、
// len>512、空（not value）、或任一 '/' 分段不匹配
// [A-Za-z0-9_.-]+ 或分段 lower 在 ('.','..','.git') 内
// 则 raise ValueError('unsafe relative path')，否则原样
// 返回。唯一来源本文件 console-core safe-path-check
// --stdin kind `safe_path`。Python 薄壳只提取布尔/数值
// 事实并保 oracle 访问/短路顺序（isinstance→len→
// not value→split 逐段 fullmatch/lower、首个坏段短路）：
// 路径原文/分段、密钥不入 stdin，只送 isStr/length/
// isEmpty/partCount/badPartCount，env 仅 PATH 由 Python
// 侧守。短路未取的事实标 null 且 Rust 校验一致性
// （非 str 时四事实须 null；str 时 length 须非负整数；
// length>512 时 isEmpty/part/bad 须 null；否则 isEmpty
// 须 bool，isEmpty 真时 part/bad 须 null，假时 part/bad
// 须非负整数且 bad∈{0,1}、bad<=part——part 为实际
// 消费段数、bad 首坏封顶 1，病态 str 子类 split/len/
// bool 覆盖的 oracle 行为逐字保真，故不加 part<=
// length+1 之类真实 split 才成立的约束），事实不一致/
// 畸形/bogus exit 2。分段正则与 lower 检查、split 迭代
// 留 Python（正则语义不重写）只送计数。原判定留
// safe_path_python 作 oracle/回滚（SAFE_PATH_RUST_CHECK
// =0 纯 Python 降级非等价明标）；二进制缺失/超时/畸形/
// 假 verdict 护栏拒绝时 fail-closed：raise 同一
// ValueError('unsafe relative path')，绝不放行，记
// LAST_SAFE_PATH_RUST_ERROR，不造绿。假 verdict 护栏
// （Python 侧）：verdict 须与全部事实 expected 严格相等
// （guard 只拒不放行，放行仍须 Rust verdict）；语义级
// 假 verdict 属二进制信任边界，不宣称全拦。未迁明标：
// parse/materialize 等其余 artifact 逻辑与 IO 留 Python。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

const MAX_PATH_LEN: i64 = 512;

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

/// 非负整数或 null；want 与实际不一致 = 事实不一致畸形。
/// 大值饱和到 i64::MAX（只参与 >512/>= 比较，语义不变）。
fn opt_int_field(case: &J, name: &str, want: bool) -> Result<Option<i64>, String> {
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
            if !n.is_finite() || *n < 0.0 || n.fract() != 0.0 {
                return Err(format!("{name} 须为非负整数"));
            }
            Ok(Some(if *n >= i64::MAX as f64 { i64::MAX } else { *n as i64 }))
        }
        _ => Err(format!("case 缺数值或 null {name}")),
    }
}

/// safe_path 判定：safe 一决定。
fn safe_path_case(case: &J) -> Result<String, String> {
    let is_str = bool_field(case, "isStr")?;
    let length = opt_int_field(case, "length", is_str)?;
    let in_range = is_str && length.map_or(false, |n| n <= MAX_PATH_LEN);
    let is_empty = opt_bool_field(case, "isEmpty", in_range)?;
    let scan = in_range && is_empty == Some(false);
    let part_count = opt_int_field(case, "partCount", scan)?;
    let bad_count = opt_int_field(case, "badPartCount", scan)?;
    if scan {
        let (parts, bad) = (part_count.unwrap(), bad_count.unwrap());
        if bad > 1 || bad > parts {
            return Err("badPartCount 须∈{0,1} 且 <=partCount（事实不一致）".to_string());
        }
    }
    let safe = scan && bad_count == Some(0);
    Ok(to_string(&obj(vec![("safe", J::Bool(safe))])))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "safe_path" => safe_path_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn safe_path_check_stdin_cli() -> ExitCode {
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

    fn case(is_str: bool, length: Option<i64>, empty: Option<bool>,
            parts: Option<i64>, bad: Option<i64>) -> String {
        let oi = |v: Option<i64>| v.map(|n| n.to_string()).unwrap_or("null".into());
        let ob = |v: Option<bool>| v.map(|b| b.to_string()).unwrap_or("null".into());
        format!(concat!(
            r#"{{"kind":"safe_path","isStr":{},"length":{},"isEmpty":{},"#,
            r#""partCount":{},"badPartCount":{}}}"#),
            is_str, oi(length), ob(empty), oi(parts), oi(bad))
    }

    #[test]
    fn safe_path_paths() {
        // 正常安全 / 首坏段 / 空段坏
        assert_eq!(verdict_of(&case(true, Some(6), Some(false), Some(2), Some(0))),
                   r#"{"safe":true}"#);
        assert_eq!(verdict_of(&case(true, Some(4), Some(false), Some(1), Some(1))),
                   r#"{"safe":false}"#);
        // 边界 512 安全、513 短路不安全、恰 1 安全
        assert_eq!(verdict_of(&case(true, Some(512), Some(false), Some(1), Some(0))),
                   r#"{"safe":true}"#);
        assert_eq!(verdict_of(&case(true, Some(513), None, None, None)),
                   r#"{"safe":false}"#);
        assert_eq!(verdict_of(&case(true, Some(1), Some(false), Some(1), Some(0))),
                   r#"{"safe":true}"#);
        // 非 str / 空串：不安全，短路事实 null
        assert_eq!(verdict_of(&case(false, None, None, None, None)),
                   r#"{"safe":false}"#);
        assert_eq!(verdict_of(&case(true, Some(0), Some(true), None, None)),
                   r#"{"safe":false}"#);
        // 病态子类保真：len0 但 bool 真、split 空迭代 → oracle 放行
        assert_eq!(verdict_of(&case(true, Some(0), Some(false), Some(0), Some(0))),
                   r#"{"safe":true}"#);
        // 病态子类保真：len 在界内但 bool 假 → oracle 拒绝
        assert_eq!(verdict_of(&case(true, Some(3), Some(true), None, None)),
                   r#"{"safe":false}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // 非 str 却带数值 / str 却 length null / length 负数
        assert!(check_case(&parse(&case(false, Some(3), None, None, None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, None, None, None, None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(-1), None, None, None)).unwrap()).is_err());
        // length>512 却带 isEmpty / 界内 isEmpty null
        assert!(check_case(&parse(&case(true, Some(513), Some(false), None, None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(3), None, None, None)).unwrap()).is_err());
        // isEmpty 真却带 part / 假却 part null / bad>1 / bad>part
        assert!(check_case(&parse(&case(true, Some(0), Some(true), Some(1), Some(1))).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(3), Some(false), None, Some(0))).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(9), Some(false), Some(3), Some(2))).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(3), Some(false), Some(0), Some(1))).unwrap()).is_err());
        // 类型错 / bogus kind / 缺字段 / length 小数
        let text = case(true, Some(3), Some(false), Some(1), Some(0))
            .replace("\"isStr\":true", "\"isStr\":1");
        assert!(check_case(&parse(&text).unwrap()).is_err());
        let text = case(true, Some(3), Some(false), Some(1), Some(0))
            .replace("\"length\":3", "\"length\":3.5");
        assert!(check_case(&parse(&text).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"safe_path"}"#).unwrap()).is_err());
    }
}
