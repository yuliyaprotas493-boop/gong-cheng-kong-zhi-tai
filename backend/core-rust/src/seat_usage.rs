// seat_usage.rs —— 席位水位 usage 归一判定核自 Python 迁入 Rust
// 单判定（加速Rust21，工部施工待刑部独立审；MiniMax/GLM
// 额度 0 零调用明标降级，DeepSeek 真派证据见前端证据
// 文件）。范围：backend/orca/seat_usage.py extract_usage 纯
// 判定——usage 存在性、_int 谓词（isinstance int 含 bool
// 子类且 >=0）、prompt_tokens->input_tokens 回退、
// cache_read 直取->details.cached_tokens 回退、
// cache_creation or 0 折叠、completion->output 回退、
// anthropic 样式按「键存在性」判定与 contextTokens 两口径
// 计算，唯一来源本文件 console-core seat-usage-check
// --stdin。Python 薄壳只提取事实并保 oracle 访问/短路顺序
// （inp 无效不取 details/cache/output、prompt 有效不取
// input、cache_read 有效或 details 非 dict 不取 cached、
// completion 有效不取 output）：resp/usage/details 原文、
// model、prompt/回复正文、密钥不入 stdin，只送布尔与保
// 类型数值编码（int 十进制串/float repr/bool/other 类型
// 名），env 仅 PATH 由 Python 侧守。原判定留
// extract_usage_python 作 oracle/回滚
// （SEAT_USAGE_RUST_CHECK=0 纯 Python 降级非等价明标）；
// 二进制缺失/超时/畸形/假 verdict 护栏拒绝时 fail-closed
// （extract_usage 返回 None，record 不落账、CLI exit 2，
// 记 LAST_RUST_ERROR），不拿 0 冒充。假 verdict 护栏
// （Python 侧）：verdict 须与全部事实 expected 严格相等
// （guard 只拒不放行，放行仍须 Rust verdict）；语义级假
// verdict 属二进制信任边界，不宣称全拦。未迁明标：账本
// 文件 IO（record 落账/latest 读行选最新）、CLI 参数、
// 时间戳组装留 Python。编码残余：int 超 i128 饱和，
// context 求和与 oracle 不一致时护栏拒绝收敛 fail-closed；
// dict 子类副作用/自定义 __eq__ 等非 JSON 域残余同既有
// 判定核。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

fn bool_field(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case 缺布尔 {name}")),
    }
}

fn str_field<'a>(case: &'a J, name: &str) -> Result<&'a str, String> {
    match case.get(name) {
        Some(J::Str(t)) => Ok(t.as_str()),
        _ => Err(format!("case 缺字符串 {name}")),
    }
}

// ---- 保类型数值编码（与 Python _enc 同形）----
#[derive(Debug, Clone, PartialEq)]
enum Enc {
    Int(i128),
    Float(f64),
    Bool(bool),
    Other(String),
}

fn parse_enc(v: &J, name: &str) -> Result<Enc, String> {
    let enc = match v {
        e @ J::Obj(_) => e,
        _ => return Err(format!("{name} 数值编码畸形")),
    };
    match str_field(enc, "t")? {
        "bool" => match enc.get("v") {
            Some(J::Bool(b)) => Ok(Enc::Bool(*b)),
            _ => Err(format!("{name} bool 编码畸形")),
        },
        "int" => {
            let v = str_field(enc, "v")?;
            Ok(Enc::Int(
                parse_int_sat(v).ok_or_else(|| format!("{name} int 编码畸形"))?,
            ))
        }
        "float" => {
            let v = str_field(enc, "v")?;
            let f = match v {
                "inf" => f64::INFINITY,
                "-inf" => f64::NEG_INFINITY,
                "nan" => f64::NAN,
                _ => v
                    .parse::<f64>()
                    .map_err(|_| format!("{name} float 编码畸形"))?,
            };
            Ok(Enc::Float(f))
        }
        "other" => Ok(Enc::Other(str_field(enc, "v")?.to_string())),
        t => Err(format!("{name} 编码类型未知: {t}")),
    }
}

/// 十进制串解析，超 i128 饱和（符号保留，范围判定不变）。
fn parse_int_sat(v: &str) -> Option<i128> {
    let (neg, digits) = match v.strip_prefix('-') {
        Some(d) => (true, d),
        None => (false, v.strip_prefix('+').unwrap_or(v)),
    };
    if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let trimmed = digits.trim_start_matches('0');
    if trimmed.len() > 38 {
        return Some(if neg { i128::MIN } else { i128::MAX });
    }
    let mut n: i128 = 0;
    for b in trimmed.bytes() {
        n = n.checked_mul(10)?.checked_add((b - b'0') as i128)?;
    }
    Some(if neg { -n } else { n })
}

/// oracle _int：isinstance(v, int)（bool 为 int 子类）且 v>=0
/// 时返回原值（bool 原样），否则 None。
fn py_int(enc: &Enc) -> Option<Enc> {
    match enc {
        Enc::Int(n) if *n >= 0 => Some(enc.clone()),
        Enc::Bool(_) => Some(enc.clone()),
        _ => None,
    }
}

fn enc_num(enc: &Enc) -> i128 {
    match enc {
        Enc::Int(n) => *n,
        Enc::Bool(b) => *b as i128,
        _ => 0,
    }
}

fn enc_json(enc: &Option<Enc>) -> J {
    match enc {
        None => J::Null,
        Some(Enc::Int(n)) => obj(vec![("t", s("int")), ("v", s(&n.to_string()))]),
        Some(Enc::Bool(b)) => obj(vec![("t", s("bool")), ("v", J::Bool(*b))]),
        // verdict 只回 _int 结果（int/bool/None），float/other 不出现
        Some(_) => J::Null,
    }
}

/// 字段须为 enc 或 null；want_enc 与实际不一致 = 事实不一致畸形。
fn enc_field(case: &J, name: &str, want_enc: bool) -> Result<Option<Enc>, String> {
    match case.get(name) {
        Some(J::Null) => {
            if want_enc {
                Err(format!("{name} 应为数值编码却为 null（事实不一致）"))
            } else {
                Ok(None)
            }
        }
        Some(v) => {
            if want_enc {
                Ok(Some(parse_enc(v, name)?))
            } else {
                Err(format!("{name} 短路未取应为 null（事实不一致）"))
            }
        }
        None => Err(format!("case 缺字段 {name}")),
    }
}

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

const ENC_FIELDS: [&str; 8] = [
    "prompt",
    "input",
    "cached",
    "cacheRead",
    "cacheWrite",
    "completion",
    "output",
    "detailsKind",
];

fn null_usage() -> String {
    to_string(&obj(vec![("usage", J::Null)]))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = str_field(case, "kind")?;
    if kind != "extract" {
        return Err(format!("未知 kind: {kind}"));
    }
    let resp_is_dict = bool_field(case, "respIsDict")?;
    let usage_is_dict = bool_field(case, "usageIsDict")?;
    let value = if !resp_is_dict || !usage_is_dict {
        // oracle 短路：其余事实一律未取，须全 null
        for name in ENC_FIELDS {
            enc_field(case, name, false)?;
        }
        opt_bool_field(case, "promptPresent", false)?;
        opt_bool_field(case, "inputPresent", false)?;
        null_usage()
    } else {
        let prompt = enc_field(case, "prompt", true)?.unwrap();
        let inp = match py_int(&prompt) {
            Some(v) => {
                enc_field(case, "input", false)?;
                v
            }
            None => {
                let input = enc_field(case, "input", true)?.unwrap();
                match py_int(&input) {
                    Some(v) => v,
                    None => {
                        // inp 无效 oracle 直接返回 None，其余未取
                        for name in ENC_FIELDS.iter().skip(2) {
                            enc_field(case, name, false)?;
                        }
                        opt_bool_field(case, "promptPresent", false)?;
                        opt_bool_field(case, "inputPresent", false)?;
                        return Ok(obj(vec![
                            ("status", s("ok")),
                            ("value", s(&null_usage())),
                        ]));
                    }
                }
            }
        };
        let details_is_dict = match case.get("detailsKind") {
            Some(J::Str(t)) if t == "dict" => true,
            Some(J::Str(t)) if t == "other" => false,
            _ => return Err("detailsKind 须为 dict/other（事实不一致）".into()),
        };
        let cache_read_raw = enc_field(case, "cacheRead", true)?.unwrap();
        let cache_read = match py_int(&cache_read_raw) {
            Some(v) => {
                enc_field(case, "cached", false)?;
                Some(v)
            }
            None => {
                if details_is_dict {
                    let cached = enc_field(case, "cached", true)?.unwrap();
                    py_int(&cached)
                } else {
                    enc_field(case, "cached", false)?;
                    None
                }
            }
        };
        // cache_write = _int(...) or 0：None/False/0 折 0，True 原样
        let cache_write_raw = enc_field(case, "cacheWrite", true)?.unwrap();
        let cache_write = match py_int(&cache_write_raw) {
            Some(v @ Enc::Bool(true)) => v,
            Some(Enc::Int(n)) if n != 0 => Enc::Int(n),
            _ => Enc::Int(0),
        };
        let completion = enc_field(case, "completion", true)?.unwrap();
        let out = match py_int(&completion) {
            Some(v) => {
                enc_field(case, "output", false)?;
                Some(v)
            }
            None => {
                let output = enc_field(case, "output", true)?.unwrap();
                py_int(&output)
            }
        };
        let prompt_present = opt_bool_field(case, "promptPresent", true)?.unwrap();
        let input_present = opt_bool_field(case, "inputPresent", true)?.unwrap();
        // anthropic 样式按「键存在性」判，非值合法性
        let anthropic_style = input_present && !prompt_present;
        let context = if anthropic_style {
            Enc::Int(
                enc_num(&inp)
                    .saturating_add(cache_read.as_ref().map(enc_num).unwrap_or(0))
                    .saturating_add(enc_num(&cache_write)),
            )
        } else {
            inp.clone()
        };
        to_string(&obj(vec![(
            "usage",
            obj(vec![
                ("inputTokens", enc_json(&Some(inp))),
                ("cacheReadTokens", enc_json(&cache_read)),
                ("cacheWriteTokens", enc_json(&Some(cache_write))),
                ("outputTokens", enc_json(&out)),
                ("contextTokens", enc_json(&Some(context))),
            ]),
        )]))
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn seat_usage_check_stdin_cli() -> ExitCode {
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

    fn enc(t: &str, v: &str) -> String {
        format!(r#"{{"t":"{t}","v":{v}}}"#)
    }

    #[test]
    fn openai_prompt_includes_cached() {
        // prompt_tokens 含 cached，context=inp 不重复加
        let case = format!(
            r#"{{"kind":"extract","respIsDict":true,"usageIsDict":true,"prompt":{},"input":null,"detailsKind":"dict","cached":{},"cacheRead":{},"cacheWrite":{},"completion":{},"output":null,"promptPresent":true,"inputPresent":false}}"#,
            enc("int", "\"12345\""),
            enc("int", "\"1000\""),
            enc("other", "\"NoneType\""),
            enc("other", "\"NoneType\""),
            enc("int", "\"67\"")
        );
        assert_eq!(
            verdict(&case),
            r#"{"usage":{"inputTokens":{"t":"int","v":"12345"},"cacheReadTokens":{"t":"int","v":"1000"},"cacheWriteTokens":{"t":"int","v":"0"},"outputTokens":{"t":"int","v":"67"},"contextTokens":{"t":"int","v":"12345"}}}"#
        );
    }

    #[test]
    fn anthropic_by_key_presence_and_bool_int() {
        // input_tokens 在、prompt_tokens 不在 -> 三者相加
        let case = format!(
            r#"{{"kind":"extract","respIsDict":true,"usageIsDict":true,"prompt":{},"input":{},"detailsKind":"other","cached":null,"cacheRead":{},"cacheWrite":{},"completion":{},"output":{},"promptPresent":false,"inputPresent":true}}"#,
            enc("other", "\"NoneType\""),
            enc("int", "\"100\""),
            enc("int", "\"900\""),
            enc("int", "\"7\""),
            enc("other", "\"NoneType\""),
            enc("int", "\"5\"")
        );
        assert!(verdict(&case).contains(r#""contextTokens":{"t":"int","v":"1007"}"#));
        // prompt 键在但值非法回退 input：仍 OpenAI 样式不加 cache
        let fallback = format!(
            r#"{{"kind":"extract","respIsDict":true,"usageIsDict":true,"prompt":{},"input":{},"detailsKind":"other","cached":null,"cacheRead":{},"cacheWrite":{},"completion":{},"output":null,"promptPresent":true,"inputPresent":true}}"#,
            enc("int", "\"-1\""),
            enc("int", "\"100\""),
            enc("int", "\"900\""),
            enc("int", "\"7\""),
            enc("int", "\"5\"")
        );
        assert!(verdict(&fallback).contains(r#""contextTokens":{"t":"int","v":"100"}"#));
        // bool 是 int 子类：prompt=true 原样回，context=true
        let bool_case = format!(
            r#"{{"kind":"extract","respIsDict":true,"usageIsDict":true,"prompt":{},"input":null,"detailsKind":"other","cached":null,"cacheRead":{},"cacheWrite":{},"completion":{},"output":null,"promptPresent":true,"inputPresent":false}}"#,
            enc("bool", "true"),
            enc("other", "\"NoneType\""),
            enc("bool", "false"),
            enc("bool", "true")
        );
        let v = verdict(&bool_case);
        assert!(v.contains(r#""inputTokens":{"t":"bool","v":true}"#), "{v}");
        assert!(v.contains(r#""cacheWriteTokens":{"t":"int","v":"0"}"#), "{v}");
    }

    #[test]
    fn no_usage_and_short_circuit_consistency() {
        let none = r#"{"kind":"extract","respIsDict":false,"usageIsDict":false,"prompt":null,"input":null,"cached":null,"cacheRead":null,"cacheWrite":null,"completion":null,"output":null,"detailsKind":null,"promptPresent":null,"inputPresent":null}"#;
        assert_eq!(verdict(none), r#"{"usage":null}"#);
        // inp 无效后其余事实非 null = 不一致畸形
        let bad = format!(
            r#"{{"kind":"extract","respIsDict":true,"usageIsDict":true,"prompt":{},"input":{},"detailsKind":"dict","cached":null,"cacheRead":null,"cacheWrite":null,"completion":null,"output":null,"promptPresent":null,"inputPresent":null}}"#,
            enc("float", "\"1.0\""),
            enc("other", "\"str\"")
        );
        assert!(check_case(&parse(&bad).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
    }

    #[test]
    fn cache_read_zero_vs_missing() {
        // cache_read=0 有效不回退 cached；缺失才回退
        let zero = format!(
            r#"{{"kind":"extract","respIsDict":true,"usageIsDict":true,"prompt":{},"input":null,"detailsKind":"dict","cached":null,"cacheRead":{},"cacheWrite":{},"completion":{},"output":null,"promptPresent":true,"inputPresent":false}}"#,
            enc("int", "\"10\""),
            enc("int", "\"0\""),
            enc("int", "\"0\""),
            enc("int", "\"0\"")
        );
        assert!(verdict(&zero).contains(r#""cacheReadTokens":{"t":"int","v":"0"}"#));
    }
}
