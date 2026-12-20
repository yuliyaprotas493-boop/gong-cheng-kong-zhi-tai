// seat_selection.rs —— 席位选源判定核自 Python 迁入 Rust
// 单判定（加速Rust20，工部施工待刑部独立审；MiniMax/GLM
// 额度 0 零调用明标降级，DeepSeek 真派证据见前端证据
// 文件）。范围：backend/orca/seat_selection.py 纯判定——
// assess 五段门（入参/路由绑定/正式回执/实际 attempt/
// 配置 revision）、probe 门（入参/revision/候选存在/资金
// 授权/独立审查 author 选择）、recent_response 新鲜谓词
// （900 秒窗）、recommend 入参门+qualifies+候选排序、
// apply 门，唯一来源本文件 console-core
// seat-selection-check --stdin。Python 薄壳只提取事实并保
// oracle 访问/短路顺序：seat/binding/source/receipt/
// invocation/output 原文不入 stdin（相等/归属/真值只送
// 布尔，action 为内部枚举常量送原文由 Rust 持审查集），
// 数值保类型编码（int 十进制串/float repr/bool/other
// 类型名），env 仅 PATH 由 Python 侧守。原判定留
// *_python 作 oracle/回滚（SEAT_SELECTION_RUST_CHECK=0
// 纯 Python 降级非等价明标）；二进制缺失/超时/畸形/假
// verdict 护栏拒绝时 fail-closed（assess/probe/
// recommend/apply 抛 ValueError rust-unavailable 拒绝
// 操作、recent 返回 None 不算新鲜，记 LAST_RUST_ERROR），
// 不造绿。假 verdict 护栏（Python 侧）：verdict 须与全部
// 事实 expected 严格相等（guard 只拒不放行，放行仍须
// Rust verdict）；语义级假 verdict 属二进制信任边界，
// 不宣称全拦。未迁明标：配置/回执/健康文件 IO、锁、
// public candidate 与 funding/binding_problem 判定（已
// 各自 Rust 单判定，薄壳只取其结果布尔）、run_bound
// 调用、evidenceRevision 哈希组装留 Python。编码残余：
// int 超 i128 饱和截断，范围判定仍正确、极端 age/排序
// 与 oracle 不一致时护栏拒绝收敛 fail-closed；dict 子类
// 副作用/自定义 __eq__ 等非 JSON 域残余同既有判定核。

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

fn parse_enc(case: &J, name: &str) -> Result<Enc, String> {
    let enc = match case.get(name) {
        Some(e @ J::Obj(_)) => e,
        _ => return Err(format!("case 缺数值编码 {name}")),
    };
    let t = str_field(enc, "t")?;
    match t {
        "bool" => match enc.get("v") {
            Some(J::Bool(b)) => Ok(Enc::Bool(*b)),
            _ => Err(format!("{name} bool 编码畸形")),
        },
        "int" => {
            let v = str_field(enc, "v")?;
            Ok(Enc::Int(parse_int_sat(v).ok_or_else(|| format!("{name} int 编码畸形"))?))
        }
        "float" => {
            let v = str_field(enc, "v")?;
            let f = match v {
                "inf" => f64::INFINITY,
                "-inf" => f64::NEG_INFINITY,
                "nan" => f64::NAN,
                _ => v.parse::<f64>().map_err(|_| format!("{name} float 编码畸形"))?,
            };
            Ok(Enc::Float(f))
        }
        "other" => Ok(Enc::Other(str_field(enc, "v")?.to_string())),
        _ => Err(format!("{name} 编码类型未知: {t}")),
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

impl Enc {
    fn as_f64(&self) -> Option<f64> {
        match self {
            Enc::Int(n) => Some(*n as f64),
            Enc::Float(f) => Some(*f),
            _ => None,
        }
    }
    fn type_name(&self) -> &str {
        match self {
            Enc::Int(_) => "int",
            Enc::Float(_) => "float",
            Enc::Bool(_) => "bool",
            Enc::Other(t) => t.as_str(),
        }
    }
}

fn err_verdict(error: Option<&str>) -> String {
    to_string(&obj(vec![(
        "error",
        match error {
            Some(e) => s(e),
            None => J::Null,
        },
    )]))
}

fn field_eq(case: &J, count: i128) -> Result<Option<[bool; 3]>, String> {
    match case.get("fieldEq") {
        Some(J::Null) => {
            if count == 1 {
                Err("count=1 时 fieldEq 不许 null（事实不一致）".into())
            } else {
                Ok(None)
            }
        }
        Some(J::Arr(items)) if items.len() == 3 => {
            if count != 1 {
                return Err("count!=1 时 fieldEq 须 null（事实不一致）".into());
            }
            let mut out = [false; 3];
            for (i, it) in items.iter().enumerate() {
                out[i] = match it {
                    J::Bool(b) => *b,
                    _ => return Err("fieldEq 须布尔数组".into()),
                };
            }
            Ok(Some(out))
        }
        _ => Err("case 缺 fieldEq 数组或 null".into()),
    }
}

fn count_field(case: &J) -> Result<i128, String> {
    match parse_enc(case, "count")? {
        Enc::Int(n) if n >= 0 => Ok(n),
        _ => Err("count 须非负 int 编码".into()),
    }
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = str_field(case, "kind")?;
    let value = match kind {
        // assess 第一段：seat/identifier/quality/cost 入参门
        "assess_input" => {
            let seat_in = bool_field(case, "seatIn")?;
            let ident_ok = bool_field(case, "identOk")?;
            let quality = parse_enc(case, "quality")?;
            let cost = parse_enc(case, "cost")?;
            let quality_ok = matches!(quality, Enc::Int(q) if (0..=100).contains(&q));
            let cost_ok = match &cost {
                Enc::Int(c) => (0..=100000).contains(c),
                Enc::Float(c) => c.is_finite() && (0.0..=100000.0).contains(c),
                _ => false,
            };
            err_verdict(if seat_in && ident_ok && quality_ok && cost_ok {
                None
            } else {
                Some("invalid evaluation")
            })
        }
        "assess_route" => {
            let binding_in = bool_field(case, "bindingIn")?;
            let problem = bool_field(case, "problemTruthy")?;
            err_verdict(if binding_in && !problem {
                None
            } else {
                Some("route not bound")
            })
        }
        "assess_receipt" => {
            let ok = bool_field(case, "seatEq")?
                && bool_field(case, "invEq")?
                && bool_field(case, "stateCompleted")?
                && !bool_field(case, "temporaryTruthy")?
                && !bool_field(case, "deptTruthy")?;
            err_verdict(if ok { None } else { Some("formal seat receipt required") })
        }
        "assess_attempt" => {
            let count = count_field(case)?;
            let eq = field_eq(case, count)?;
            let ok = count == 1 && eq.map(|e| e.iter().all(|x| *x)).unwrap_or(false);
            err_verdict(if ok { None } else { Some("actual route mismatch") })
        }
        // revision 相等（assess 锁内复核 / probe authorized 回调）
        "revision" => {
            let eq = bool_field(case, "eq")?;
            to_string(&obj(vec![
                ("ok", J::Bool(eq)),
                ("error", if eq { J::Null } else { s("configuration changed") }),
            ]))
        }
        "probe_input" => {
            let seat_in = bool_field(case, "seatIn")?;
            let position = parse_enc(case, "position")?;
            let allow = parse_enc(case, "allowSub")?;
            let ok = seat_in
                && matches!(position, Enc::Int(p) if p >= 0)
                && matches!(allow, Enc::Bool(_));
            err_verdict(if ok { None } else { Some("invalid test request") })
        }
        "probe_revision" => {
            let expected_none = bool_field(case, "expectedNone")?;
            let eq = match case.get("eq") {
                Some(J::Bool(b)) => Some(*b),
                Some(J::Null) => None,
                _ => return Err("case 缺布尔或 null eq".into()),
            };
            if expected_none != eq.is_none() {
                return Err("expectedNone 与 eq 不一致（事实不一致）".into());
            }
            err_verdict(if expected_none || eq == Some(true) {
                None
            } else {
                Some("configuration changed")
            })
        }
        "probe_position" => {
            let position = match parse_enc(case, "position")? {
                Enc::Int(p) => p,
                _ => return Err("position 须 int 编码".into()),
            };
            let count = count_field(case)?;
            err_verdict(if position < count {
                None
            } else {
                Some("candidate not found")
            })
        }
        "probe_funding" => err_verdict(if bool_field(case, "allowed")? {
            None
        } else {
            Some("candidate lacks funding authorization")
        }),
        "probe_author" => {
            let action = str_field(case, "action")?;
            let author = if matches!(action, "review" | "reject" | "verify" | "compliance") {
                s("muse.1")
            } else {
                J::Null
            };
            to_string(&obj(vec![("author", author)]))
        }
        "recent" => {
            let completed = bool_field(case, "completedIsTrue")?;
            let at = parse_enc(case, "at")?;
            let at_numeric = matches!(at, Enc::Int(_) | Enc::Float(_));
            // oracle 短路：completed 非 True 或 at 非数值时不调 now()
            let now = match case.get("now") {
                Some(J::Null) => None,
                Some(_) => Some(parse_enc(case, "now")?),
                None => return Err("case 缺 now".into()),
            };
            if completed && at_numeric && now.is_none() {
                return Err("completed 且 at 数值时 now 不许 null（事实不一致）".into());
            }
            if !(completed && at_numeric) && now.is_some() {
                return Err("短路未调 now() 时 now 须 null（事实不一致）".into());
            }
            let age_ok = match (&now, at.as_f64()) {
                (Some(n), Some(a)) => match n.as_f64() {
                    Some(nv) => (0.0..=900.0).contains(&(nv - a)),
                    None => return Err("now 须数值编码".into()),
                },
                _ => false,
            };
            let count = count_field(case)?;
            let eq = field_eq(case, count)?;
            let recent = completed
                && at_numeric
                && age_ok
                && bool_field(case, "seatEq")?
                && bool_field(case, "invEq")?
                && (!bool_field(case, "invIsProbe")? || bool_field(case, "outputReady")?)
                && bool_field(case, "stateCompleted")?
                && !bool_field(case, "temporaryTruthy")?
                && !bool_field(case, "deptTruthy")?
                && count == 1
                && eq.map(|e| e.iter().all(|x| *x)).unwrap_or(false);
            to_string(&obj(vec![("recent", J::Bool(recent))]))
        }
        "recommend_input" => {
            let seat_in = bool_field(case, "seatIn")?;
            let minimum = parse_enc(case, "minimum")?;
            let ok = seat_in && matches!(minimum, Enc::Int(m) if (0..=100).contains(&m));
            err_verdict(if ok { None } else { Some("invalid role or threshold") })
        }
        "recommend_candidates" => {
            let minimum = match parse_enc(case, "minimum")? {
                Enc::Int(m) => m,
                _ => return Err("minimum 须 int 编码".into()),
            };
            let items = match case.get("items") {
                Some(J::Arr(items)) => items,
                _ => return Err("case 缺数组 items".into()),
            };
            let mut qualifies: Vec<bool> = Vec::new();
            let mut keys: Vec<(bool, f64, i128)> = Vec::new();
            for item in items {
                let external = bool_field(item, "external")?;
                let recent = bool_field(item, "recent")?;
                let quality = match item.get("quality") {
                    Some(J::Null) => None,
                    Some(_) => Some(parse_enc(item, "quality")?),
                    None => return Err("item 缺 quality".into()),
                };
                if external != quality.is_some() {
                    return Err("external 与 quality 不一致（事实不一致）".into());
                }
                let position = match parse_enc(item, "position")? {
                    Enc::Int(p) if p >= 0 => p,
                    _ => return Err("position 须非负 int 编码".into()),
                };
                // oracle: bool(external and recent and quality>=minimum)
                let mut q = false;
                if external && recent {
                    let quality = quality.as_ref().unwrap();
                    match quality.as_f64() {
                        Some(qv) => q = qv >= minimum as f64,
                        None => {
                            return Ok(obj(vec![
                                ("status", s("ok")),
                                (
                                    "value",
                                    s(&to_string(&obj(vec![(
                                        "exc",
                                        J::Arr(vec![
                                            s("TypeError"),
                                            s(&format!(
                                                "'>=' not supported between instances of '{}' and 'int'",
                                                quality.type_name()
                                            )),
                                        ]),
                                    )]))),
                                ),
                            ]));
                        }
                    }
                }
                let neg_q = if q {
                    -quality.as_ref().unwrap().as_f64().unwrap_or(0.0)
                } else {
                    0.0
                };
                qualifies.push(q);
                keys.push((!q, neg_q, position));
            }
            let mut order: Vec<usize> = (0..items.len()).collect();
            order.sort_by(|&a, &b| {
                keys[a]
                    .0
                    .cmp(&keys[b].0)
                    .then_with(|| keys[a].1.partial_cmp(&keys[b].1).unwrap_or(std::cmp::Ordering::Equal))
                    .then_with(|| keys[a].2.cmp(&keys[b].2))
            });
            to_string(&obj(vec![
                (
                    "qualifies",
                    J::Arr(qualifies.iter().map(|q| J::Bool(*q)).collect()),
                ),
                (
                    "order",
                    J::Arr(order.iter().map(|i| J::Num(*i as f64)).collect()),
                ),
            ]))
        }
        "apply_gate" => {
            let revision_eq = bool_field(case, "revisionEq")?;
            let evidence_eq = bool_field(case, "evidenceEq")?;
            let any_eligible = bool_field(case, "anyEligible")?;
            err_verdict(if !revision_eq || !evidence_eq {
                Some("configuration changed")
            } else if !any_eligible {
                Some("no measured candidate meets minimum")
            } else {
                None
            })
        }
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn seat_selection_check_stdin_cli() -> ExitCode {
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

    #[test]
    fn assess_input_ranges_and_types() {
        let ok = r#"{"kind":"assess_input","seatIn":true,"identOk":true,"quality":{"t":"int","v":"100"},"cost":{"t":"float","v":"100000.0"}}"#;
        assert_eq!(verdict(ok), r#"{"error":null}"#);
        // bool quality 不是 int（type() is not int）
        let bad = r#"{"kind":"assess_input","seatIn":true,"identOk":true,"quality":{"t":"bool","v":true},"cost":{"t":"int","v":"1"}}"#;
        assert_eq!(verdict(bad), r#"{"error":"invalid evaluation"}"#);
        // nan cost 不 finite
        let nan = r#"{"kind":"assess_input","seatIn":true,"identOk":true,"quality":{"t":"int","v":"1"},"cost":{"t":"float","v":"nan"}}"#;
        assert_eq!(verdict(nan), r#"{"error":"invalid evaluation"}"#);
        // 超 i128 quality 饱和仍判出界
        let huge = r#"{"kind":"assess_input","seatIn":true,"identOk":true,"quality":{"t":"int","v":"999999999999999999999999999999999999999999"},"cost":{"t":"int","v":"1"}}"#;
        assert_eq!(verdict(huge), r#"{"error":"invalid evaluation"}"#);
    }

    #[test]
    fn recent_window_and_short_circuit_facts() {
        let base = r#""seatEq":true,"invEq":true,"invIsProbe":false,"outputReady":false,"stateCompleted":true,"temporaryTruthy":false,"deptTruthy":false,"count":{"t":"int","v":"1"},"fieldEq":[true,true,true]"#;
        let ok = format!(
            r#"{{"kind":"recent","completedIsTrue":true,"at":{{"t":"float","v":"1000.0"}},"now":{{"t":"float","v":"1900.0"}},{base}}}"#
        );
        assert_eq!(verdict(&ok), r#"{"recent":true}"#);
        let stale = format!(
            r#"{{"kind":"recent","completedIsTrue":true,"at":{{"t":"float","v":"1000.0"}},"now":{{"t":"float","v":"1900.5"}},{base}}}"#
        );
        assert_eq!(verdict(&stale), r#"{"recent":false}"#);
        // completed 非 True 时 now 必须 null（短路未调 now()）
        let bad = format!(
            r#"{{"kind":"recent","completedIsTrue":false,"at":{{"t":"float","v":"1000.0"}},"now":{{"t":"float","v":"1900.0"}},{base}}}"#
        );
        assert!(check_case(&parse(&bad).unwrap()).is_err());
    }

    #[test]
    fn recommend_qualifies_and_order() {
        let case = r#"{"kind":"recommend_candidates","minimum":{"t":"int","v":"70"},"items":[
            {"external":true,"recent":true,"quality":{"t":"int","v":"80"},"position":{"t":"int","v":"0"}},
            {"external":true,"recent":true,"quality":{"t":"float","v":"90.5"},"position":{"t":"int","v":"1"}},
            {"external":true,"recent":false,"quality":{"t":"int","v":"99"},"position":{"t":"int","v":"2"}},
            {"external":false,"recent":true,"quality":null,"position":{"t":"int","v":"3"}}]}"#;
        assert_eq!(
            verdict(case),
            r#"{"qualifies":[true,true,false,false],"order":[1,0,2,3]}"#
        );
        // quality 非数值且 external+recent：oracle TypeError
        let exc = r#"{"kind":"recommend_candidates","minimum":{"t":"int","v":"0"},"items":[
            {"external":true,"recent":true,"quality":{"t":"other","v":"str"},"position":{"t":"int","v":"0"}}]}"#;
        assert!(verdict(exc).contains("TypeError"));
    }

    #[test]
    fn probe_author_review_set() {
        for (action, want) in [
            ("review", r#"{"author":"muse.1"}"#),
            ("compliance", r#"{"author":"muse.1"}"#),
            ("communicate", r#"{"author":null}"#),
        ] {
            let case = format!(r#"{{"kind":"probe_author","action":"{action}"}}"#);
            assert_eq!(verdict(&case), want);
        }
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
    }
}
