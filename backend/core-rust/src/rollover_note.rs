// rollover_note.rs —— 交接说明非空闸判定核
// 自 Python 迁入 Rust 单判定（加速Rust28，工部施工待刑部
// 独立审；真派证据见前端证据文件）。范围：backend/orca/
// rollover.py validate_note 判定——空（not text or not
// text.strip()）回 (False, ["说明为空"]) 只一条；否则
// NOTE_SECTIONS 四节逐节子串检查，缺节按节序 append
// "缺节: <节名>"，再去 HTML 注释后 strip 长度 <80
// append "正文仅N字，不足80字线"（在缺节之后），ok 为
// errs 为空。唯一来源本文件 console-core
// rollover-note-check --stdin kind `note`。Python 薄壳
// 只提取布尔/数值事实并保 oracle 访问顺序（textEmpty
// 求值与 oracle 首行逐字同式，非 str 假值走空、真值无
// strip 抛 AttributeError、bytes 在节包含检查抛
// TypeError 均在薄壳原样发生不入 Rust；空短路时四节
// present 与 bodyLen 标 null，Rust 校验 null 一致性，
// 事实不一致畸形 exit 2）：说明原文、路径、密钥不入
// stdin，只送 textEmpty/四节 present/bodyLen，env 仅
// PATH 由 Python 侧守。注释剥离与 bodyLen 计算留
// Python（正则语义不重写）只送数值。原判定留
// validate_note_python 作 oracle/回滚
// （ROLLOVER_NOTE_RUST_CHECK=0 纯 Python 降级非等价
// 明标）；二进制缺失/超时/畸形/假 verdict 护栏拒绝时
// fail-closed 返回 (False, [明确错误串])（绝不放行空/
// 半成品说明），记 LAST_RUST_ERROR，不造绿。假
// verdict 护栏（Python 侧）：verdict 须与全部事实
// expected 严格相等（guard 只拒不放行，放行仍须 Rust
// verdict）；语义级假 verdict 属二进制信任边界，不宣称
// 全拦。未迁明标：提案/注入/cycle 等 IO 与人工流转留
// Python。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

const MIN_NOTE_CHARS: i64 = 80;
const SECTIONS: &[(&str, &str)] = &[
    ("sec1Present", "## 1. 现状"),
    ("sec2Present", "## 2. 下一步"),
    ("sec3Present", "## 3. 仍有效的决定与规则"),
    ("sec4Present", "## 4. 路径/分支/主机"),
];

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
                Err(format!("{name} 空短路未取应为 null（事实不一致）"))
            }
        }
        _ => Err(format!("case 缺布尔或 null {name}")),
    }
}

/// bodyLen：空短路须 null；否则须非负整数数值。
fn body_len_field(case: &J, want: bool) -> Result<Option<i64>, String> {
    match case.get("bodyLen") {
        Some(J::Null) => {
            if want {
                Err("bodyLen 应为数值却为 null（事实不一致）".to_string())
            } else {
                Ok(None)
            }
        }
        Some(J::Num(n)) => {
            if !want {
                return Err("bodyLen 空短路未取应为 null（事实不一致）".to_string());
            }
            if !n.is_finite() || *n < 0.0 || n.fract() != 0.0 {
                return Err("bodyLen 须为非负整数".to_string());
            }
            // 仅 <80 时进 errs 文案，截断转换在此安全；
            // 大值只参与 >=80 比较，饱和到 i64::MAX 语义不变。
            Ok(Some(if *n >= i64::MAX as f64 { i64::MAX } else { *n as i64 }))
        }
        _ => Err("case 缺数值或 null bodyLen".to_string()),
    }
}

fn verdict(errs: Vec<String>) -> String {
    to_string(&obj(vec![
        ("ok", J::Bool(errs.is_empty())),
        ("errs", J::Arr(errs.iter().map(|e| s(e)).collect())),
    ]))
}

/// note 判定：空只一条；否则缺节按节序、正文不足在后。
fn note_case(case: &J) -> Result<String, String> {
    let text_empty = bool_field(case, "textEmpty")?;
    let mut errs: Vec<String> = Vec::new();
    for (name, sec) in SECTIONS {
        let present = opt_bool_field(case, name, !text_empty)?;
        if present == Some(false) {
            errs.push(format!("缺节: {sec}"));
        }
    }
    let body_len = body_len_field(case, !text_empty)?;
    if text_empty {
        return Ok(verdict(vec!["说明为空".to_string()]));
    }
    let body_len = body_len.unwrap_or(0);
    if body_len < MIN_NOTE_CHARS {
        errs.push(format!("正文仅{body_len}字，不足{MIN_NOTE_CHARS}字线"));
    }
    Ok(verdict(errs))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "note" => note_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn rollover_note_check_stdin_cli() -> ExitCode {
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

    fn case(empty: bool, present: [Option<bool>; 4], body: Option<i64>) -> String {
        let mut text = format!(r#"{{"kind":"note","textEmpty":{empty}"#);
        for ((name, _), p) in SECTIONS.iter().zip(present.iter()) {
            text += &format!(r#","{name}":{}"#,
                             p.map(|b| b.to_string()).unwrap_or("null".into()));
        }
        text += &format!(r#","bodyLen":{}}}"#,
                         body.map(|n| n.to_string()).unwrap_or("null".into()));
        text
    }

    #[test]
    fn note_paths() {
        // 空：只一条，其余全 null
        assert_eq!(verdict_of(&case(true, [None; 4], None)),
                   r#"{"ok":false,"errs":["说明为空"]}"#);
        // 四节齐 + 80 字边界：ok
        assert_eq!(verdict_of(&case(false, [Some(true); 4], Some(80))),
                   r#"{"ok":true,"errs":[]}"#);
        assert_eq!(verdict_of(&case(false, [Some(true); 4], Some(81))),
                   r#"{"ok":true,"errs":[]}"#);
        // 79 字：正文不足
        assert_eq!(verdict_of(&case(false, [Some(true); 4], Some(79))),
                   r#"{"ok":false,"errs":["正文仅79字，不足80字线"]}"#);
        // 全缺 + 正文 0：缺节按序、正文在后
        assert_eq!(verdict_of(&case(false, [Some(false); 4], Some(0))),
                   concat!(r#"{"ok":false,"errs":["缺节: ## 1. 现状","#,
                           r#""缺节: ## 2. 下一步","#,
                           r#""缺节: ## 3. 仍有效的决定与规则","#,
                           r#""缺节: ## 4. 路径/分支/主机","#,
                           r#""正文仅0字，不足80字线"]}"#));
        // 单缺中间节 + 足量：只该节
        assert_eq!(verdict_of(&case(false,
                                    [Some(true), Some(true), Some(false), Some(true)],
                                    Some(400))),
                   r#"{"ok":false,"errs":["缺节: ## 3. 仍有效的决定与规则"]}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // 空却带节事实 / bodyLen
        assert!(check_case(&parse(&case(true, [Some(true); 4], None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, [None; 4], Some(0))).unwrap()).is_err());
        // 非空却 null
        assert!(check_case(&parse(&case(false, [None; 4], Some(80))).unwrap()).is_err());
        assert!(check_case(&parse(&case(false, [Some(true); 4], None)).unwrap()).is_err());
        // bodyLen 负数/小数/字符串/布尔
        for bad in ["-1", "79.5", "\"80\"", "true"] {
            let text = case(false, [Some(true); 4], Some(80))
                .replace("\"bodyLen\":80", &format!("\"bodyLen\":{bad}"));
            assert!(check_case(&parse(&text).unwrap()).is_err(), "{bad}");
        }
        // bogus kind / 缺字段 / textEmpty 非布尔
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"note"}"#).unwrap()).is_err());
        let text = case(true, [None; 4], None)
            .replace("\"textEmpty\":true", "\"textEmpty\":\"yes\"");
        assert!(check_case(&parse(&text).unwrap()).is_err());
    }
}
