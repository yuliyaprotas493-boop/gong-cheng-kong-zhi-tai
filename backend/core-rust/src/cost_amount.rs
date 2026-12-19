// cost_amount.rs —— cost 金额口径判定核自 Python 迁入 Rust
// 单判定（加速Rust18-A，工部施工；MiniMax/GLM 额度 0 零调用
// 明标降级，DeepSeek 真派证据见前端证据文件）。范围：
// backend/orca/cost_amount.py 纯判定——_matches/channel_for
// 渠道匹配、_list_price_estimate 牌价估算、每渠道金额/
// status/missing/perTokenRate/isEstimate/unknown 判定，唯一
// 来源本文件 console-core cost-amount-check --stdin。
// Python 薄壳只提取事实并保 oracle 访问/短路顺序：agent/
// model/pattern/channel id/label/currency/status 原文不入
// stdin（匹配只送真值与成员/子串布尔，status 只送类别码、
// 原文由薄壳按码还原，model 只送排序名次）；金额/费率/
// token 数值以保类型编码入 stdin（int 十进制串/float repr/
// bool/other 类型名），正文/密钥不入，env 仅 PATH 由
// Python 侧守。原判定留 *_python 作 oracle/回滚
// （COST_AMOUNT_RUST_CHECK=0 纯 Python 降级非等价明标）；
// 二进制缺失/超时/畸形/假 verdict 护栏拒绝时 fail-closed
// （匹配 False/无渠道、牌价 usd=null、金额 null+unknown
// 明标并记 LAST_RUST_ERROR），不编金额不造绿。假 verdict
// 护栏（Python 侧）：verdict 须与全部事实的 expected 严格
// 相等（浮点按 bits 比、NaN 归一，guard 只拒不放行，放行
// 仍须 Rust verdict）；语义级假 verdict 属二进制信任边界，
// 不宣称全拦。round(x,6) 用 Rust 精确十进制格式化
// {:.6}（半偶）再解析回 f64，与 Python round 半偶同口径，
// 矩阵含精确二进制半值样本；浮点 verdict 以 bits 十六进制
// 串回传保 -0/末位。未迁明标：账本/配置/sessions/price_map
// IO 与聚合、totals 按币种合计与对账组装、now_iso 留
// Python。编码残余：int 超 i128 或运算溢出 i128 时薄壳
// 护栏严格比对拒绝收敛 fail-closed 不出错误金额（生产
// token/费率域远小于此）；dict 子类 .get 副作用、自定义
// __eq__/__bool__/__str__、generator 渠道表全量提取等非
// JSON 配置域残余同既有判定核明标。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

type Exc = (String, String); // (异常类型名, str(exc))

fn bool_field(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case 缺布尔 {name}")),
    }
}

fn opt_bool_field(case: &J, name: &str) -> Result<Option<bool>, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(Some(*b)),
        Some(J::Null) => Ok(None),
        _ => Err(format!("case 缺布尔或 null {name}")),
    }
}

fn arr_field<'a>(case: &'a J, name: &str) -> Result<&'a Vec<J>, String> {
    match case.get(name) {
        Some(J::Arr(items)) => Ok(items),
        _ => Err(format!("case 缺数组 {name}")),
    }
}

fn str_field<'a>(case: &'a J, name: &str) -> Result<&'a str, String> {
    match case.get(name) {
        Some(J::Str(t)) => Ok(t.as_str()),
        _ => Err(format!("case 缺字符串 {name}")),
    }
}

fn exc_field(case: &J, name: &str) -> Result<Option<Exc>, String> {
    match case.get(name) {
        Some(J::Null) => Ok(None),
        Some(J::Arr(items)) if items.len() == 2 => {
            let t = match &items[0] {
                J::Str(t) => t.clone(),
                _ => return Err(format!("{name} 异常类型须字符串")),
            };
            let m = match &items[1] {
                J::Str(m) => m.clone(),
                _ => return Err(format!("{name} 异常文案须字符串")),
            };
            Ok(Some((t, m)))
        }
        _ => Err(format!("case 缺异常对或 null {name}")),
    }
}

fn verdict_exc(exc: &Exc) -> String {
    to_string(&obj(vec![(
        "exc",
        J::Arr(vec![s(&exc.0), s(&exc.1)]),
    )]))
}

// ---- 保类型数值（Python int/float/bool/other 运算语义子集）----
#[derive(Debug, Clone)]
enum Val {
    Int(i128),
    Float(f64),
    Bool(bool),
    Other(String), // 类型名，如 str/list/dict/NoneType
}

impl Val {
    fn type_name(&self) -> &str {
        match self {
            Val::Int(_) => "int",
            Val::Float(_) => "float",
            Val::Bool(_) => "bool",
            Val::Other(t) => t.as_str(),
        }
    }
    fn is_sequence(&self) -> bool {
        matches!(self, Val::Other(t) if matches!(
            t.as_str(),
            "str" | "list" | "tuple" | "bytes" | "bytearray"
        ))
    }
    fn as_f64(&self) -> f64 {
        match self {
            Val::Int(n) => *n as f64,
            Val::Float(f) => *f,
            Val::Bool(b) => {
                if *b {
                    1.0
                } else {
                    0.0
                }
            }
            Val::Other(_) => f64::NAN,
        }
    }
    fn int_value(&self) -> Option<i128> {
        match self {
            Val::Int(n) => Some(*n),
            Val::Bool(b) => Some(if *b { 1 } else { 0 }),
            _ => None,
        }
    }
    fn is_zero(&self) -> bool {
        match self {
            Val::Int(n) => *n == 0,
            Val::Float(f) => *f == 0.0,
            Val::Bool(b) => !*b,
            Val::Other(_) => false,
        }
    }
}

fn unsupported(op: &str, a: &Val, b: &Val) -> Exc {
    (
        "TypeError".into(),
        format!(
            "unsupported operand type(s) for {op}: '{}' and '{}'",
            a.type_name(),
            b.type_name()
        ),
    )
}

fn val_add(a: &Val, b: &Val) -> Result<Val, Exc> {
    if let (Some(x), Some(y)) = (a.int_value(), b.int_value()) {
        return Ok(match x.checked_add(y) {
            Some(n) => Val::Int(n),
            None => Val::Float(a.as_f64() + b.as_f64()),
        });
    }
    if a.is_sequence() && b.is_sequence() {
        let (x, y) = (a.type_name(), b.type_name());
        if x == y || (matches!(x, "bytes" | "bytearray")
            && matches!(y, "bytes" | "bytearray"))
        {
            return Ok(a.clone());
        }
    }
    if a.is_sequence() {
        // Python 序列拼接专用文案 (str/list/tuple 与 bytes 系不同)
        let msg = if matches!(a.type_name(), "bytes" | "bytearray") {
            format!("can't concat {} to {}", b.type_name(), a.type_name())
        } else {
            format!(
                "can only concatenate {} (not \"{}\") to {}",
                a.type_name(),
                b.type_name(),
                a.type_name()
            )
        };
        return Err(("TypeError".into(), msg));
    }
    if matches!(a, Val::Other(_)) || matches!(b, Val::Other(_)) {
        return Err(unsupported("+", a, b));
    }
    Ok(Val::Float(a.as_f64() + b.as_f64()))
}

fn val_mul(a: &Val, b: &Val) -> Result<Val, Exc> {
    if let (Some(x), Some(y)) = (a.int_value(), b.int_value()) {
        return Ok(match x.checked_mul(y) {
            Some(n) => Val::Int(n),
            None => Val::Float(a.as_f64() * b.as_f64()),
        });
    }
    // 序列重复：int/bool * 序列 或 序列 * int/bool
    if a.is_sequence() && b.int_value().is_some() {
        return Ok(a.clone());
    }
    if b.is_sequence() && a.int_value().is_some() {
        return Ok(b.clone());
    }
    if a.is_sequence() || b.is_sequence() {
        let other = if a.is_sequence() { b } else { a };
        return Err((
            "TypeError".into(),
            format!(
                "can't multiply sequence by non-int of type '{}'",
                other.type_name()
            ),
        ));
    }
    if matches!(a, Val::Other(_)) || matches!(b, Val::Other(_)) {
        return Err(unsupported("*", a, b));
    }
    Ok(Val::Float(a.as_f64() * b.as_f64()))
}

fn val_div(a: &Val, b: &Val) -> Result<Val, Exc> {
    if matches!(a, Val::Other(_)) || matches!(b, Val::Other(_)) {
        return Err(unsupported("/", a, b));
    }
    if b.is_zero() {
        let floaty =
            matches!(a, Val::Float(_)) || matches!(b, Val::Float(_));
        return Err((
            "ZeroDivisionError".into(),
            if floaty {
                "float division by zero".into()
            } else {
                "division by zero".into()
            },
        ));
    }
    Ok(Val::Float(a.as_f64() / b.as_f64()))
}

/// Python round(x, 6)：精确十进制半偶。inf/nan 原样。
fn round6(x: f64) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.6}").parse::<f64>().unwrap_or(x)
}

fn bits(x: f64) -> J {
    if x.is_nan() {
        s("nan")
    } else {
        s(&format!("{:016x}", x.to_bits()))
    }
}

fn parse_val(enc: &J) -> Result<Val, String> {
    let t = str_field(enc, "t")?;
    match t {
        "int" => {
            let v = str_field(enc, "v")?;
            v.parse::<i128>()
                .map(Val::Int)
                .map_err(|_| format!("int 编码超 i128 或畸形: {v:.40}"))
        }
        "float" => {
            let v = str_field(enc, "v")?;
            match v {
                "inf" => Ok(Val::Float(f64::INFINITY)),
                "-inf" => Ok(Val::Float(f64::NEG_INFINITY)),
                "nan" => Ok(Val::Float(f64::NAN)),
                _ => v
                    .parse::<f64>()
                    .map(Val::Float)
                    .map_err(|_| format!("float 编码畸形: {v:.40}")),
            }
        }
        "bool" => Ok(Val::Bool(bool_field(enc, "v")?)),
        "other" => Ok(Val::Other(str_field(enc, "v")?.to_string())),
        _ => Err(format!("数值编码类型未知: {t}")),
    }
}

fn opt_val(case: &J, name: &str) -> Result<Option<Val>, String> {
    match case.get(name) {
        Some(J::Null) => Ok(None),
        Some(v @ J::Obj(_)) => Ok(Some(parse_val(v)?)),
        _ => Err(format!("case 缺数值编码或 null {name}")),
    }
}

fn is_none_val(v: &Val) -> bool {
    matches!(v, Val::Other(t) if t == "NoneType")
}

// ---- 渠道匹配 ----
fn matches_fact(fact: &J) -> Result<bool, String> {
    let agents_truthy = bool_field(fact, "agentsTruthy")?;
    let agent_in = opt_bool_field(fact, "agentInAgents")?;
    let pats_truthy = opt_bool_field(fact, "patsTruthy")?;
    let any_pat = opt_bool_field(fact, "anyPatMatch")?;
    if agents_truthy && agent_in.is_none() {
        return Err("agents 真值须有 agentInAgents 事实".into());
    }
    if !agents_truthy && agent_in.is_some() {
        return Err("agents 假值 agentInAgents 须 null".into());
    }
    if agents_truthy && agent_in == Some(false) {
        if pats_truthy.is_some() || any_pat.is_some() {
            return Err("agents 未命中短路 pats 事实须 null".into());
        }
        return Ok(false);
    }
    let pats = match pats_truthy {
        Some(p) => p,
        None => return Err("未短路须有 patsTruthy 事实".into()),
    };
    if pats && any_pat.is_none() {
        return Err("pats 真值须有 anyPatMatch 事实".into());
    }
    if !pats && any_pat.is_some() {
        return Err("pats 假值 anyPatMatch 须 null".into());
    }
    if pats && any_pat == Some(false) {
        return Ok(false);
    }
    Ok(agents_truthy || pats)
}

fn channel(case: &J) -> Result<String, String> {
    let items = arr_field(case, "items")?;
    for (i, item) in items.iter().enumerate() {
        if let Some(exc) = exc_field(item, "exc")? {
            return Ok(verdict_exc(&exc));
        }
        let fact = match item.get("fact") {
            Some(f @ J::Obj(_)) => f,
            _ => return Err("channel item 缺 fact".into()),
        };
        if matches_fact(fact)? {
            return Ok(to_string(&obj(vec![(
                "index",
                J::Num(i as f64),
            )])));
        }
    }
    Ok(to_string(&obj(vec![("index", J::Null)])))
}

// ---- 牌价估算 ----
const PRICE_KEYS: [&str; 4] = [
    "inputPer1M",
    "outputPer1M",
    "cacheReadPer1M",
    "cacheWritePer1M",
];

fn list_price(case: &J) -> Result<String, String> {
    let items = arr_field(case, "items")?;
    let sort_exc = exc_field(case, "sortExc")?;
    let mut total = Val::Float(0.0);
    let mut priced: i64 = 0;
    let mut unpriced: Vec<(i64, usize)> = Vec::new(); // (sortRank, index)
    for (i, item) in items.iter().enumerate() {
        if !bool_field(item, "priced")? {
            let rank = match item.get("sortRank") {
                Some(J::Num(n)) if n.fract() == 0.0 && *n >= 0.0 => {
                    *n as i64
                }
                _ => return Err("unpriced item 缺 sortRank".into()),
            };
            unpriced.push((rank, i));
            continue;
        }
        priced += 1;
        let terms = arr_field(item, "terms")?;
        if terms.is_empty() || terms.len() > PRICE_KEYS.len() {
            return Err("priced item terms 须 1..=4".into());
        }
        let mut expr: Option<Val> = None;
        for term in terms {
            if let Some(exc) = exc_field(term, "exc")? {
                return Ok(verdict_exc(&exc));
            }
            let token = match term.get("token") {
                Some(v @ J::Obj(_)) => parse_val(v)?,
                _ => return Err("term 缺 token 编码".into()),
            };
            let rate = match term.get("rate") {
                Some(v @ J::Obj(_)) => parse_val(v)?,
                _ => return Err("term 缺 rate 编码".into()),
            };
            let prod = match val_mul(&token, &rate) {
                Ok(v) => v,
                Err(e) => return Ok(verdict_exc(&e)),
            };
            expr = Some(match expr {
                None => prod,
                Some(prev) => match val_add(&prev, &prod) {
                    Ok(v) => v,
                    Err(e) => return Ok(verdict_exc(&e)),
                },
            });
        }
        if terms.len() < PRICE_KEYS.len() {
            return Err("priced item terms 不足且无 exc 标记".into());
        }
        let expr = expr.unwrap();
        total = match val_add(&total, &expr) {
            Ok(v) => v,
            Err(e) => return Ok(verdict_exc(&e)),
        };
    }
    if let Some(exc) = sort_exc {
        return Ok(verdict_exc(&exc));
    }
    unpriced.sort_by_key(|(rank, _)| *rank);
    let usd = if priced > 0 {
        // oracle: total/1e6 后 round6；total 恒 float 起步，
        // expr 为 other 时 val_add 已抛，此处必 numeric。
        match val_div(&total, &Val::Float(1e6)) {
            Ok(Val::Float(f)) => bits(round6(f)),
            Ok(_) => return Err("list_price total 非 float".into()),
            Err(e) => return Ok(verdict_exc(&e)),
        }
    } else {
        J::Null
    };
    Ok(to_string(&obj(vec![
        ("usd", usd),
        ("priced", J::Num(priced as f64)),
        (
            "unpricedIndices",
            J::Arr(
                unpriced
                    .iter()
                    .map(|(_, i)| J::Num(*i as f64))
                    .collect(),
            ),
        ),
    ])))
}

// ---- 每渠道金额 ----
const TOKEN_KEYS5: [&str; 5] =
    ["input", "output", "cacheRead", "cacheWrite", "reasoning"];

#[allow(clippy::too_many_arguments)]
fn channel_verdict(
    amount: Option<f64>,
    status_kind: &str,
    missing: &[&str],
    per_token: Option<f64>,
    is_estimate: bool,
    rows_truthy: bool,
    credits_sessions_truthy: bool,
) -> String {
    let unknown =
        amount.is_none() && (rows_truthy || credits_sessions_truthy);
    to_string(&obj(vec![
        (
            "amount",
            amount.map(bits).unwrap_or(J::Null),
        ),
        ("statusKind", s(status_kind)),
        (
            "missing",
            J::Arr(missing.iter().map(|m| s(m)).collect()),
        ),
        (
            "perTokenRate",
            per_token.map(bits).unwrap_or(J::Null),
        ),
        ("isEstimate", J::Bool(is_estimate)),
        ("unknown", J::Bool(unknown)),
    ]))
}

fn channel_amount(case: &J) -> Result<String, String> {
    let bt = str_field(case, "btKind")?;
    let rows_truthy = bool_field(case, "rowsTruthy")?;
    let cs_truthy = bool_field(case, "creditsSessionsTruthy")?;
    let is_estimate = bt != "free";
    match bt {
        "free" => Ok(channel_verdict(
            Some(0.0),
            "free",
            &[],
            None,
            is_estimate,
            rows_truthy,
            cs_truthy,
        )),
        "metered" => {
            let items = arr_field(case, "items")?;
            if items.len() != TOKEN_KEYS5.len() {
                return Err("metered items 须 5".into());
            }
            let mut missing: Vec<&str> = Vec::new();
            let mut parsed: Vec<(bool, bool, Val, Val, Option<Exc>)> =
                Vec::new();
            for (k, item) in TOKEN_KEYS5.iter().zip(items.iter()) {
                let positive = bool_field(item, "positive")?;
                let present = bool_field(item, "ratePresent")?;
                let rate = match item.get("rate") {
                    Some(v @ J::Obj(_)) => parse_val(v)?,
                    _ => return Err("metered item 缺 rate 编码".into()),
                };
                let token = match item.get("token") {
                    Some(v @ J::Obj(_)) => parse_val(v)?,
                    _ => return Err("metered item 缺 token 编码".into()),
                };
                if positive && is_none_val(&rate) {
                    missing.push(k);
                }
                let exc = exc_field(item, "exc")?;
                parsed.push((positive, present, rate, token, exc));
            }
            if missing.is_empty() && rows_truthy {
                let mut sum = Val::Int(0);
                for (k, (_, present, rate, token, exc)) in
                    TOKEN_KEYS5.iter().zip(parsed.iter())
                {
                    if let Some(exc) = exc {
                        return Ok(verdict_exc(exc));
                    }
                    if !present {
                        return Ok(verdict_exc(&(
                            "KeyError".into(),
                            format!("'{k}'"),
                        )));
                    }
                    let prod = match val_mul(token, rate) {
                        Ok(v) => v,
                        Err(e) => return Ok(verdict_exc(&e)),
                    };
                    sum = match val_add(&sum, &prod) {
                        Ok(v) => v,
                        Err(e) => return Ok(verdict_exc(&e)),
                    };
                }
                let amount = match val_div(&sum, &Val::Float(1e6)) {
                    Ok(Val::Float(f)) => round6(f),
                    Ok(_) => return Err("metered sum 非 float".into()),
                    Err(e) => return Ok(verdict_exc(&e)),
                };
                Ok(channel_verdict(
                    Some(amount),
                    "metered_ok",
                    &[],
                    None,
                    is_estimate,
                    rows_truthy,
                    cs_truthy,
                ))
            } else if rows_truthy {
                Ok(channel_verdict(
                    None,
                    "metered_missing",
                    &missing,
                    None,
                    is_estimate,
                    rows_truthy,
                    cs_truthy,
                ))
            } else {
                Ok(channel_verdict(
                    None,
                    "orig",
                    &missing,
                    None,
                    is_estimate,
                    rows_truthy,
                    cs_truthy,
                ))
            }
        }
        "subscription" => {
            let fee = match opt_val(case, "fee")? {
                Some(v) => v,
                None => return Err("subscription 缺 fee 编码".into()),
            };
            if is_none_val(&fee) {
                if opt_val(case, "total")?.is_some()
                    || opt_val(case, "alloc")?.is_some()
                {
                    return Err("fee None 短路 total/alloc 须 null".into());
                }
                return Ok(if rows_truthy {
                    channel_verdict(
                        None,
                        "sub_missing_fee",
                        &["monthlyFee"],
                        None,
                        is_estimate,
                        rows_truthy,
                        cs_truthy,
                    )
                } else {
                    channel_verdict(
                        None,
                        "orig",
                        &[],
                        None,
                        is_estimate,
                        rows_truthy,
                        cs_truthy,
                    )
                });
            }
            let total_positive =
                opt_bool_field(case, "totalPositive")?;
            let total = opt_val(case, "total")?;
            let (total_positive, total) = match (total_positive, total) {
                (Some(p), Some(t)) => (p, t),
                _ => {
                    return Err(
                        "subscription fee 非 None 须 total 事实".into()
                    )
                }
            };
            if !total_positive {
                if opt_val(case, "alloc")?.is_some() {
                    return Err("total 非正短路 alloc 须 null".into());
                }
                return Ok(channel_verdict(
                    None,
                    "sub_no_usage",
                    &[],
                    None,
                    is_estimate,
                    rows_truthy,
                    cs_truthy,
                ));
            }
            let alloc = match opt_val(case, "alloc")? {
                Some(v) => v,
                None => return Err("total 正须 alloc 编码".into()),
            };
            let alloc_truthy = bool_field(case, "allocTruthy")?;
            let denom = if alloc_truthy { &alloc } else { &total };
            let per_token = match val_div(&fee, denom) {
                Ok(Val::Float(f)) => f,
                Ok(_) => return Err("perTokenRate 非 float".into()),
                Err(e) => return Ok(verdict_exc(&e)),
            };
            let numer = match val_mul(&fee, &total) {
                Ok(v) => v,
                Err(e) => return Ok(verdict_exc(&e)),
            };
            let amount = match val_div(&numer, denom) {
                Ok(Val::Float(f)) => round6(f),
                Ok(_) => return Err("subscription amount 非 float".into()),
                Err(e) => return Ok(verdict_exc(&e)),
            };
            Ok(channel_verdict(
                Some(amount),
                if alloc_truthy {
                    "sub_amort_config"
                } else {
                    "sub_amort_period"
                },
                &[],
                Some(per_token),
                is_estimate,
                rows_truthy,
                cs_truthy,
            ))
        }
        "credits" => {
            let fee = match opt_val(case, "fee")? {
                Some(v) => v,
                None => return Err("credits 缺 fee 编码".into()),
            };
            let allow = match opt_val(case, "allow")? {
                Some(v) => v,
                None => return Err("credits 缺 allow 编码".into()),
            };
            if is_none_val(&fee) || is_none_val(&allow) {
                let mut missing: Vec<&str> = Vec::new();
                if is_none_val(&fee) {
                    missing.push("monthlyFee");
                }
                if is_none_val(&allow) {
                    missing.push("monthlyCreditsAllowance");
                }
                return Ok(if cs_truthy || rows_truthy {
                    channel_verdict(
                        None,
                        "credits_missing",
                        &missing,
                        None,
                        is_estimate,
                        rows_truthy,
                        cs_truthy,
                    )
                } else {
                    channel_verdict(
                        None,
                        "orig",
                        &[],
                        None,
                        is_estimate,
                        rows_truthy,
                        cs_truthy,
                    )
                });
            }
            let credits = match opt_val(case, "credits")? {
                Some(v) => v,
                None => return Err("credits 缺 credits 编码".into()),
            };
            let numer = match val_mul(&credits, &fee) {
                Ok(v) => v,
                Err(e) => return Ok(verdict_exc(&e)),
            };
            let amount = match val_div(&numer, &allow) {
                Ok(Val::Float(f)) => round6(f),
                Ok(_) => return Err("credits amount 非 float".into()),
                Err(e) => return Ok(verdict_exc(&e)),
            };
            Ok(channel_verdict(
                Some(amount),
                "credits_ok",
                &[],
                None,
                is_estimate,
                rows_truthy,
                cs_truthy,
            ))
        }
        "other" => Ok(channel_verdict(
            None,
            "orig",
            &[],
            None,
            is_estimate,
            rows_truthy,
            cs_truthy,
        )),
        _ => Err(format!("btKind 未知: {bt}")),
    }
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = str_field(case, "kind")?;
    let value = match kind {
        "matches" => {
            let fact = match case.get("fact") {
                Some(f @ J::Obj(_)) => f,
                _ => return Err("matches 缺 fact".into()),
            };
            to_string(&obj(vec![(
                "matched",
                J::Bool(matches_fact(fact)?),
            )]))
        }
        "channel" => channel(case)?,
        "list_price" => list_price(case)?,
        "channel_amount" => channel_amount(case)?,
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn cost_amount_check_stdin_cli() -> ExitCode {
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

    #[test]
    fn round6_half_even_exact_binary() {
        assert_eq!(round6(0.0078125), 0.007812);
        assert_eq!(round6(0.0234375), 0.023438);
        assert_eq!(round6(-0.0).to_bits(), (-0.0f64).to_bits());
        assert_eq!(round6(f64::INFINITY), f64::INFINITY);
        assert!(round6(f64::NAN).is_nan());
    }

    #[test]
    fn val_arithmetic_python_semantics() {
        // int*str 重复后 sum 起步 int+str 抛 TypeError
        let prod = val_mul(&Val::Int(2), &Val::Other("str".into()))
            .unwrap();
        assert_eq!(prod.type_name(), "str");
        let err = val_add(&Val::Int(0), &prod).unwrap_err();
        assert_eq!(
            err.1,
            "unsupported operand type(s) for +: 'int' and 'str'"
        );
        // float*str 与零除文案
        let err = val_mul(&Val::Float(1.0), &Val::Other("str".into()))
            .unwrap_err();
        assert_eq!(
            err.1,
            "can't multiply sequence by non-int of type 'float'"
        );
        assert_eq!(
            val_div(&Val::Int(1), &Val::Int(0)).unwrap_err().1,
            "division by zero"
        );
        assert_eq!(
            val_div(&Val::Float(1.0), &Val::Int(0)).unwrap_err().1,
            "float division by zero"
        );
    }

    #[test]
    fn matches_short_circuit_facts() {
        let case = parse(
            r#"{"kind":"matches","fact":{"agentsTruthy":true,"agentInAgents":false,"patsTruthy":null,"anyPatMatch":null}}"#,
        )
        .unwrap();
        let out = check_case(&case).unwrap();
        assert_eq!(out.get("value").unwrap().as_str(), r#"{"matched":false}"#);
        // 事实不一致畸形
        let bad = parse(
            r#"{"kind":"matches","fact":{"agentsTruthy":false,"agentInAgents":true,"patsTruthy":false,"anyPatMatch":null}}"#,
        )
        .unwrap();
        assert!(check_case(&bad).is_err());
    }
}
