// bot_continuity.rs —— 席位健康排序/末路保护判定核自 Python
// 迁入 Rust 单判定（加速Rust22，工部施工待刑部独立审；
// MiniMax/GLM 额度 0 零调用明标降级，DeepSeek 真派证据见
// 前端证据文件）。范围：backend/orca/bot_continuity.py
// prefer_healthy failed 谓词+稳定排序（source 空、health
// 读取/解析/键访问异常、completed is False、type(at) 恰
// int/float（bool 不算）、0<=checked-at<300）与 protect
// 末路保护（逐行 configured/recent 旧非空新空首个违规、
// zip strict 长度不一致），唯一来源本文件 console-core
// bot-continuity-check --stdin。Python 薄壳只提取事实并保
// oracle 访问/短路顺序（source 空不读 health、completed
// 非 False 不取 at、at 类型不符不减、protect 违规后不取
// 后续字段/行、old 字段空不取 new）：seat/binding/source/
// health/department 原文、路径、密钥不入 stdin，只送布尔
// 与保类型数值编码（int 十进制串/float repr/bool/other
// 类型名），env 仅 PATH 由 Python 侧守。原判定留
// prefer_healthy_python/protect_python 作 oracle/回滚
// （BOT_CONTINUITY_RUST_CHECK=0 纯 Python 降级非等价明
// 标）；二进制缺失/超时/畸形/假 verdict 护栏拒绝时
// fail-closed（两函数抛 ValueError rust-unavailable 拒绝
// 排序/配置变更，记 LAST_RUST_ERROR），不造绿。假 verdict
// 护栏（Python 侧）：verdict 须与全部事实 expected 严格
// 相等（guard 只拒不放行，放行仍须 Rust verdict）；语义
// 级假 verdict 属二进制信任边界，不宣称全拦。未迁明标：
// workspace/evidence 路径与哈希、health 文件 IO、
// coverage/councils/deliberate/checkout/duty_status、
// observe/record_duty 落盘留 Python。编码残余：int 超
// i128 饱和、checked 为 Decimal 等非 bool/int/float 数值
// 类型、before/after 非 list 可迭代物，极端时护栏拒绝
// 收敛 fail-closed 或与 oracle 异常文案不同，明标不入
// 等价池。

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

fn enc_field(case: &J, name: &str) -> Result<Enc, String> {
    match case.get(name) {
        Some(v) => parse_enc(v, name),
        None => Err(format!("case 缺字段 {name}")),
    }
}

/// oracle 0<=checked-at<300：checked 非 bool/int/float 时
/// 减法 TypeError 被 except 吞为 False；双 int 类 i128 精确
/// （饱和残余护栏兜），涉 float 走 f64 与 Python 同 IEEE。
fn age_recent(checked: &Enc, at: &Enc) -> bool {
    let int_of = |e: &Enc| match e {
        Enc::Int(n) => Some(*n),
        Enc::Bool(b) => Some(*b as i128),
        _ => None,
    };
    let float_of = |e: &Enc| match e {
        Enc::Int(n) => Some(*n as f64),
        Enc::Bool(b) => Some(*b as i128 as f64),
        Enc::Float(f) => Some(*f),
        Enc::Other(_) => None,
    };
    if let (Some(c), Some(a)) = (int_of(checked), int_of(at)) {
        let age = c.saturating_sub(a);
        return (0..300).contains(&age);
    }
    match (float_of(checked), float_of(at)) {
        (Some(c), Some(a)) => {
            let age = c - a;
            (0.0..300.0).contains(&age)
        }
        _ => false,
    }
}

fn prefer_healthy_case(case: &J) -> Result<String, String> {
    let checked = enc_field(case, "checked")?;
    let rows = match case.get("bindings") {
        Some(J::Arr(items)) => items,
        _ => return Err("bindings 须为数组".into()),
    };
    let mut failed: Vec<bool> = Vec::new();
    for row in rows {
        if !matches!(row, J::Obj(_)) {
            return Err("bindings 行须为对象".into());
        }
        let source_truthy = bool_field(row, "sourceTruthy")?;
        let f = if !source_truthy {
            // oracle source 空直接 False，health 未读
            opt_bool_field(row, "healthOk", false)?;
            opt_bool_field(row, "completedIsFalse", false)?;
            opt_bool_field(row, "atKindIsInt", false)?;
            match row.get("at") {
                Some(J::Null) => {}
                _ => return Err("at 短路未取应为 null（事实不一致）".into()),
            }
            false
        } else {
            let health_ok = opt_bool_field(row, "healthOk", true)?.unwrap();
            if !health_ok {
                // 读取/解析/completed 键访问异常，at 未取
                opt_bool_field(row, "completedIsFalse", false)?;
                opt_bool_field(row, "atKindIsInt", false)?;
                match row.get("at") {
                    Some(J::Null) => {}
                    _ => return Err("at 短路未取应为 null（事实不一致）".into()),
                }
                false
            } else {
                let completed_false =
                    opt_bool_field(row, "completedIsFalse", true)?.unwrap();
                if !completed_false {
                    // completed 非 False 短路，at 未取
                    opt_bool_field(row, "atKindIsInt", false)?;
                    match row.get("at") {
                        Some(J::Null) => {}
                        _ => return Err("at 短路未取应为 null（事实不一致）".into()),
                    }
                    false
                } else {
                    // atKindIsInt: true=type int，false=type float，
                    // null=at 缺键或 type 非 int/float（bool 不算）
                    match row.get("atKindIsInt") {
                        Some(J::Null) => {
                            match row.get("at") {
                                Some(J::Null) => {}
                                _ => {
                                    return Err(
                                        "at 类型不符应为 null（事实不一致）".into()
                                    )
                                }
                            }
                            false
                        }
                        Some(J::Bool(is_int)) => {
                            let at = enc_field(row, "at")?;
                            let kind_ok = matches!(
                                (&at, is_int),
                                (Enc::Int(_), true) | (Enc::Float(_), false)
                            );
                            if !kind_ok {
                                return Err("at 编码类型与 atKindIsInt 不符".into());
                            }
                            age_recent(&checked, &at)
                        }
                        _ => return Err("atKindIsInt 须为布尔或 null".into()),
                    }
                }
            }
        };
        failed.push(f);
    }
    // sorted(bindings, key=failed) 稳定：False 组在前保原序
    let mut order: Vec<usize> = (0..failed.len()).collect();
    order.sort_by_key(|&i| (failed[i], i));
    Ok(to_string(&obj(vec![
        (
            "failed",
            J::Arr(failed.iter().map(|f| J::Bool(*f)).collect()),
        ),
        (
            "order",
            J::Arr(order.iter().map(|i| J::Num(*i as f64)).collect()),
        ),
    ])))
}

fn protect_case(case: &J) -> Result<String, String> {
    let before_len = match case.get("beforeLen") {
        Some(J::Num(n)) if *n >= 0.0 && n.fract() == 0.0 => *n as usize,
        _ => return Err("beforeLen 须为非负整数".into()),
    };
    let after_len = match case.get("afterLen") {
        Some(J::Num(n)) if *n >= 0.0 && n.fract() == 0.0 => *n as usize,
        _ => return Err("afterLen 须为非负整数".into()),
    };
    let rows = match case.get("rows") {
        Some(J::Arr(items)) => items,
        _ => return Err("rows 须为数组".into()),
    };
    let min_len = before_len.min(after_len);
    if rows.len() > min_len {
        return Err("rows 超过 zip 可达行数（事实不一致）".into());
    }
    let mut violation: Option<(usize, &'static str)> = None;
    for (i, row) in rows.iter().enumerate() {
        if violation.is_some() {
            return Err("违规后不应再提取行（事实不一致）".into());
        }
        if !matches!(row, J::Obj(_)) {
            return Err("rows 行须为对象".into());
        }
        let conf_old = bool_field(row, "configuredOld")?;
        let conf_new = opt_bool_field(row, "configuredNew", conf_old)?;
        if conf_old && conf_new == Some(false) {
            // 违规即 raise，recent 未取
            opt_bool_field(row, "recentOld", false)?;
            opt_bool_field(row, "recentNew", false)?;
            violation = Some((i, "configured"));
            continue;
        }
        let rec_old = opt_bool_field(row, "recentOld", true)?.unwrap();
        let rec_new = opt_bool_field(row, "recentNew", rec_old)?;
        if rec_old && rec_new == Some(false) {
            violation = Some((i, "recent"));
        }
    }
    if violation.is_none() && rows.len() != min_len {
        return Err("无违规时 rows 须提取全部可达行（事实不一致）".into());
    }
    let verdict = obj(vec![
        (
            "violation",
            match violation {
                Some((i, field)) => obj(vec![
                    ("row", J::Num(i as f64)),
                    ("field", s(field)),
                ]),
                None => J::Null,
            },
        ),
        // zip strict 长度不一致只在无违规时可达
        (
            "lengthMismatch",
            J::Bool(violation.is_none() && before_len != after_len),
        ),
    ]);
    Ok(to_string(&verdict))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "prefer_healthy" => prefer_healthy_case(case)?,
        "protect" => protect_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn bot_continuity_check_stdin_cli() -> ExitCode {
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
    fn prefer_healthy_recent_failure_sinks_stably() {
        // checked=1000.0：行0 at=900 失败沉底，行1 source 空，
        // 行2 completed 非 False，行3 at=700 age=300 不算失败
        let case = r#"{"kind":"prefer_healthy","checked":{"t":"float","v":"1000.0"},"bindings":[
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":true,"atKindIsInt":true,"at":{"t":"int","v":"900"}},
            {"sourceTruthy":false,"healthOk":null,"completedIsFalse":null,"atKindIsInt":null,"at":null},
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":false,"atKindIsInt":null,"at":null},
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":true,"atKindIsInt":false,"at":{"t":"float","v":"700.0"}}]}"#;
        assert_eq!(
            verdict(case),
            r#"{"failed":[true,false,false,false],"order":[1,2,3,0]}"#
        );
        // age 恰 0 算失败；at 在未来不算；bool at 类型不符
        let edge = r#"{"kind":"prefer_healthy","checked":{"t":"int","v":"1000"},"bindings":[
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":true,"atKindIsInt":true,"at":{"t":"int","v":"1000"}},
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":true,"atKindIsInt":true,"at":{"t":"int","v":"1001"}},
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":true,"atKindIsInt":null,"at":null},
            {"sourceTruthy":true,"healthOk":false,"completedIsFalse":null,"atKindIsInt":null,"at":null}]}"#;
        assert_eq!(
            verdict(edge),
            r#"{"failed":[true,false,false,false],"order":[1,2,3,0]}"#
        );
        // checked 非数值：减法 TypeError 吞为 False
        let bad_checked = r#"{"kind":"prefer_healthy","checked":{"t":"other","v":"str"},"bindings":[
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":true,"atKindIsInt":true,"at":{"t":"int","v":"900"}}]}"#;
        assert_eq!(verdict(bad_checked), r#"{"failed":[false],"order":[0]}"#);
    }

    #[test]
    fn prefer_healthy_fact_inconsistency_malformed() {
        // source 空却带 health 事实
        let bad = r#"{"kind":"prefer_healthy","checked":{"t":"int","v":"1"},"bindings":[
            {"sourceTruthy":false,"healthOk":true,"completedIsFalse":null,"atKindIsInt":null,"at":null}]}"#;
        assert!(check_case(&parse(bad).unwrap()).is_err());
        // completed 非 False 却带 at
        let bad2 = r#"{"kind":"prefer_healthy","checked":{"t":"int","v":"1"},"bindings":[
            {"sourceTruthy":true,"healthOk":true,"completedIsFalse":false,"atKindIsInt":true,"at":{"t":"int","v":"1"}}]}"#;
        assert!(check_case(&parse(bad2).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
    }

    #[test]
    fn protect_first_violation_and_length() {
        let ok = r#"{"kind":"protect","beforeLen":2,"afterLen":2,"rows":[
            {"configuredOld":true,"configuredNew":true,"recentOld":false,"recentNew":null},
            {"configuredOld":false,"configuredNew":null,"recentOld":true,"recentNew":true}]}"#;
        assert_eq!(verdict(ok), r#"{"violation":null,"lengthMismatch":false}"#);
        // recent 违规在行1；configured 违规行 recent 须 null
        let viol = r#"{"kind":"protect","beforeLen":3,"afterLen":2,"rows":[
            {"configuredOld":true,"configuredNew":true,"recentOld":true,"recentNew":true},
            {"configuredOld":false,"configuredNew":null,"recentOld":true,"recentNew":false}]}"#;
        assert_eq!(
            verdict(viol),
            r#"{"violation":{"row":1,"field":"recent"},"lengthMismatch":false}"#
        );
        // 无违规长度不一致
        let len = r#"{"kind":"protect","beforeLen":2,"afterLen":1,"rows":[
            {"configuredOld":false,"configuredNew":null,"recentOld":false,"recentNew":null}]}"#;
        assert_eq!(verdict(len), r#"{"violation":null,"lengthMismatch":true}"#);
    }

    #[test]
    fn protect_fact_inconsistency_malformed() {
        // old 空却取了 new
        let bad = r#"{"kind":"protect","beforeLen":1,"afterLen":1,"rows":[
            {"configuredOld":false,"configuredNew":true,"recentOld":false,"recentNew":null}]}"#;
        assert!(check_case(&parse(bad).unwrap()).is_err());
        // 违规后还有行
        let bad2 = r#"{"kind":"protect","beforeLen":2,"afterLen":2,"rows":[
            {"configuredOld":true,"configuredNew":false,"recentOld":null,"recentNew":null},
            {"configuredOld":false,"configuredNew":null,"recentOld":false,"recentNew":null}]}"#;
        assert!(check_case(&parse(bad2).unwrap()).is_err());
        // 无违规却少提取行
        let bad3 = r#"{"kind":"protect","beforeLen":2,"afterLen":2,"rows":[
            {"configuredOld":false,"configuredNew":null,"recentOld":false,"recentNew":null}]}"#;
        assert!(check_case(&parse(bad3).unwrap()).is_err());
    }
}
