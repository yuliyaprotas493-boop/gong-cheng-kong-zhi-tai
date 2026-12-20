// context_guard.rs —— context_guard 水位判定核自 Python 迁入
// Rust 单判定（加速Rust19，工部施工；MiniMax/GLM 额度 0
// 零调用明标降级，DeepSeek 真派证据见前端证据文件）。
// 范围：backend/orca/context_guard.py 纯判定——window_for
// 窗口表、seat_unknown_reason 通道分类、est_after /
// claude_est_usd 估算、collect 行水位（usedPct/overLine/
// idleHours）、decide 处置判定（归档/过线/冷却/审批/费用
// 闸/自动压缩名额，逐行 plan 一次批量判定），唯一来源本
// 文件 console-core context-guard-check --stdin。Python
// 薄壳只提取事实并保 oracle 访问/短路顺序：agent/sessionId/
// title/cwd/model/channel/lastError/decision 原文不入 stdin
// （分类只送布尔、字符串比较只送结果布尔/异常、note 只送
// 类别码由薄壳还原文本），数值保类型编码（int 串/float
// repr/bool/other 类型名），浮点 verdict 按 bits 回传，
// 正文/密钥不入，env 仅 PATH 由 Python 侧守。原判定留
// *_python 作 oracle/回滚（CONTEXT_GUARD_RUST_CHECK=0 纯
// Python 降级非等价明标）；二进制缺失/超时/畸形/假
// verdict 护栏拒绝时 fail-closed（window=null、席位原因
// judge-unavailable 明标、est_after=null、claude_est=inf
// 拦费用闸、collect usedPct 不算/overLine=False/idle=null、
// decide 无 job 无 approval 逐行 action=none+判定不可用
// note，记 LAST_RUST_ERROR），不误压不造绿。假 verdict
// 护栏（Python 侧）：verdict 须与全部事实 expected 严格
// 相等（浮点按 bits、NaN 归一，guard 只拒不放行）；语义级
// 假 verdict 属二进制信任边界，不宣称全拦。round(x,2/4)
// 用 Rust 精确十进制格式化半偶再解析回 f64，与 Python
// round 同口径；round(x) 整数半偶。未迁明标：read_*
// transcript/DB 解析与内算、build_seat_water 归属选择与
// 回退 IO、collect 去重/排序与全部 IO、压缩执行器、
// today_spend/approval_id、状态落盘与 log 组装留 Python。
// 编码残余：int 超 i128 或运算溢出 i128 时护栏严格比对
// 拒绝收敛 fail-closed；dict 子类 .get 副作用、自定义
// __eq__/__bool__/__str__ 等非 JSON 域残余同既有判定核。

use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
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

fn exc_json(exc: &Option<Exc>) -> J {
    match exc {
        Some((t, m)) => J::Arr(vec![s(t), s(m)]),
        None => J::Null,
    }
}

fn verdict_exc(exc: &Exc) -> String {
    to_string(&obj(vec![("exc", exc_json(&Some(exc.clone())))]))
}

// ---- 保类型数值（Python int/float/bool/other 运算语义子集）----
#[derive(Debug, Clone)]
enum Val {
    Int(i128),
    Float(f64),
    Bool(bool),
    Other(String),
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
    fn is_numeric(&self) -> bool {
        !matches!(self, Val::Other(_))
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
        if x == y
            || (matches!(x, "bytes" | "bytearray")
                && matches!(y, "bytes" | "bytearray"))
        {
            return Ok(a.clone());
        }
    }
    if a.is_sequence() {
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

fn val_sub(a: &Val, b: &Val) -> Result<Val, Exc> {
    if let (Some(x), Some(y)) = (a.int_value(), b.int_value()) {
        return Ok(match x.checked_sub(y) {
            Some(n) => Val::Int(n),
            None => Val::Float(a.as_f64() - b.as_f64()),
        });
    }
    if matches!(a, Val::Other(_)) || matches!(b, Val::Other(_)) {
        return Err(unsupported("-", a, b));
    }
    Ok(Val::Float(a.as_f64() - b.as_f64()))
}

fn val_mul(a: &Val, b: &Val) -> Result<Val, Exc> {
    if let (Some(x), Some(y)) = (a.int_value(), b.int_value()) {
        return Ok(match x.checked_mul(y) {
            Some(n) => Val::Int(n),
            None => Val::Float(a.as_f64() * b.as_f64()),
        });
    }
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
        let floaty = matches!(a, Val::Float(_)) || matches!(b, Val::Float(_));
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

/// int 与 float 精确比较（Python 大 int/float 比较不先转 float）。
fn cmp_int_float(n: i128, f: f64) -> Option<Ordering> {
    if f.is_nan() {
        return None;
    }
    if f == f64::INFINITY {
        return Some(Ordering::Less);
    }
    if f == f64::NEG_INFINITY {
        return Some(Ordering::Greater);
    }
    // 2^127 是 f64 精确值；i128 范围 [-2^127, 2^127)
    let limit = 170141183460469231731687303715884105728.0f64; // 2^127
    if f >= limit {
        return Some(Ordering::Less);
    }
    if f < -limit {
        return Some(Ordering::Greater);
    }
    let trunc = f.trunc();
    let ti = trunc as i128;
    match n.cmp(&ti) {
        Ordering::Equal => {
            let frac = f - trunc;
            if frac > 0.0 {
                Some(Ordering::Less)
            } else if frac < 0.0 {
                Some(Ordering::Greater)
            } else {
                Some(Ordering::Equal)
            }
        }
        ord => Some(ord),
    }
}

/// 数值比较；任一 other 时 Err（cmpFact 由薄壳另送，见 cmp_op）。
fn val_cmp(a: &Val, b: &Val) -> Option<Ordering> {
    match (a.int_value(), b.int_value()) {
        (Some(x), Some(y)) => return Some(x.cmp(&y)),
        (Some(x), None) => {
            if let Val::Float(f) = b {
                return cmp_int_float(x, *f);
            }
        }
        (None, Some(y)) => {
            if let Val::Float(f) = a {
                return cmp_int_float(y, *f).map(|o| o.reverse());
            }
        }
        _ => {}
    }
    let (x, y) = (a.as_f64(), b.as_f64());
    if x.is_nan() || y.is_nan() {
        None
    } else {
        x.partial_cmp(&y)
    }
}

/// 比较判定：两边非数值时用薄壳 cmpFact（字符串内容不入
/// stdin，只送比较结果/异常）；fact 与数值域矛盾为畸形。
fn cmp_op(
    op: &str,
    a: &Val,
    b: &Val,
    fact: &Option<Result<bool, Exc>>,
) -> Result<bool, CmpErr> {
    if !a.is_numeric() && !b.is_numeric() {
        return match fact {
            Some(Ok(v)) => Ok(*v),
            Some(Err(e)) => Err(CmpErr::Exc(e.clone())),
            None => Err(CmpErr::Malformed(
                "非数值比较缺 cmpFact".into(),
            )),
        };
    }
    if fact.is_some() {
        return Err(CmpErr::Malformed(
            "数值比较不应带 cmpFact".into(),
        ));
    }
    if !a.is_numeric() || !b.is_numeric() {
        return Err(CmpErr::Exc((
            "TypeError".into(),
            format!(
                "'{op}' not supported between instances of '{}' and '{}'",
                a.type_name(),
                b.type_name()
            ),
        )));
    }
    let ord = val_cmp(a, b);
    Ok(match op {
        "<" => ord == Some(Ordering::Less),
        "<=" => matches!(ord, Some(Ordering::Less | Ordering::Equal)),
        ">" => ord == Some(Ordering::Greater),
        ">=" => matches!(ord, Some(Ordering::Greater | Ordering::Equal)),
        _ => unreachable!(),
    })
}

enum CmpErr {
    Exc(Exc),
    Malformed(String),
}

/// cmpFact 字段：null | {"ok":bool} | {"exc":[type,msg]}
fn cmp_fact_field(
    case: &J,
    name: &str,
) -> Result<Option<Result<bool, Exc>>, String> {
    match case.get(name) {
        Some(J::Null) => Ok(None),
        Some(v @ J::Obj(_)) => {
            if v.get("exc").is_some() {
                return match exc_field(v, "exc")? {
                    Some(exc) => Ok(Some(Err(exc))),
                    None => Err("cmpFact exc 须异常对".into()),
                };
            }
            Ok(Some(Ok(bool_field(v, "ok")?)))
        }
        _ => Err(format!("case 缺 cmpFact 或 null {name}")),
    }
}

/// Python round(x, n)：精确十进制半偶。inf/nan 原样。
fn round_nd(x: f64, n: usize) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{x:.n$}").parse::<f64>().unwrap_or(x)
}

/// Python round(x) -> int（半偶）十进制串；inf/nan 抛同文案。
fn round_int_str(x: f64) -> Result<String, Exc> {
    if x.is_nan() {
        return Err((
            "ValueError".into(),
            "cannot convert float NaN to integer".into(),
        ));
    }
    if x.is_infinite() {
        return Err((
            "OverflowError".into(),
            "cannot convert float infinity to integer".into(),
        ));
    }
    let r = x.round_ties_even();
    if r.abs() < 1e38 {
        Ok(format!("{}", r as i128))
    } else {
        // |x|>=2^52 时本为整数，{:.0} 精确展开
        Ok(format!("{r:.0}"))
    }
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

fn val_field(case: &J, name: &str) -> Result<Val, String> {
    match case.get(name) {
        Some(v @ J::Obj(_)) => parse_val(v),
        _ => Err(format!("case 缺数值编码 {name}")),
    }
}

/// pol 字段事实：{"exc":null|pair,"enc":编码|null,"truthy":bool|null}
struct PolFact {
    exc: Option<Exc>,
    val: Option<Val>,
    truthy: Option<bool>,
}

fn pol_field(case: &J, name: &str) -> Result<PolFact, String> {
    let f = match case.get(name) {
        Some(v @ J::Obj(_)) => v,
        _ => return Err(format!("case 缺 pol 事实 {name}")),
    };
    let exc = exc_field(f, "exc")?;
    let val = match f.get("enc") {
        Some(J::Null) => None,
        Some(v @ J::Obj(_)) => Some(parse_val(v)?),
        _ => return Err(format!("pol 事实 {name} enc 畸形")),
    };
    let truthy = opt_bool_field(f, "truthy")?;
    if exc.is_some() && (val.is_some() || truthy.is_some()) {
        return Err(format!("pol 事实 {name} exc 时 enc/truthy 须 null"));
    }
    if exc.is_none() && (val.is_none() || truthy.is_none()) {
        return Err(format!("pol 事实 {name} 无 exc 须 enc/truthy"));
    }
    Ok(PolFact { exc, val, truthy })
}

// ---- window_for ----
const WINDOWS: [i64; 3] = [1000000, 200000, 1000000];

fn window_case(case: &J) -> Result<String, String> {
    let truthy = bool_field(case, "modelTruthy")?;
    let hits = arr_field(case, "hits")?;
    if hits.len() != WINDOWS.len() {
        return Err("window hits 须 3".into());
    }
    let mut parsed: Vec<Option<bool>> = Vec::new();
    for h in hits {
        parsed.push(match h {
            J::Bool(b) => Some(*b),
            J::Null => None,
            _ => return Err("window hits 须布尔或 null".into()),
        });
    }
    if !truthy {
        if parsed.iter().any(|h| h.is_some()) {
            return Err("model 假值 hits 须全 null".into());
        }
        return Ok(to_string(&obj(vec![("window", J::Null)])));
    }
    for (i, h) in parsed.iter().enumerate() {
        match h {
            Some(true) => {
                if parsed[i + 1..].iter().any(|x| x.is_some()) {
                    return Err("首命中后 hits 须 null".into());
                }
                return Ok(to_string(&obj(vec![(
                    "window",
                    J::Num(WINDOWS[i] as f64),
                )])));
            }
            Some(false) => {}
            None => return Err("window hits 形态畸形".into()),
        }
    }
    Ok(to_string(&obj(vec![("window", J::Null)])))
}

// ---- seat_unknown_reason 分类 ----
fn seat_reason_case(case: &J) -> Result<String, String> {
    let host = bool_field(case, "host")?;
    let agy = opt_bool_field(case, "agy")?;
    let shell = opt_bool_field(case, "shell")?;
    let code = if host {
        if agy.is_some() || shell.is_some() {
            return Err("host 命中短路 agy/shell 须 null".into());
        }
        "host-not-exposed"
    } else {
        match agy {
            Some(true) => {
                if shell.is_some() {
                    return Err("agy 命中短路 shell 须 null".into());
                }
                "unsupported-agent"
            }
            Some(false) => match shell {
                Some(true) => "api-shell-no-session",
                Some(false) => "no-seat-session",
                None => return Err("未短路须 shell 事实".into()),
            },
            None => return Err("未短路须 agy 事实".into()),
        }
    };
    Ok(to_string(&obj(vec![("code", s(code))])))
}

// ---- est_after / claude_est_usd ----
fn est_after_val(ctx: &Val, ctx_truthy: bool) -> Result<Option<String>, Exc> {
    if !ctx_truthy {
        return Ok(None);
    }
    let prod = val_mul(ctx, &Val::Float(0.15))?;
    let x = match prod {
        Val::Float(f) => f,
        // 序列重复等非 float：oracle round(str) 抛 TypeError
        other => {
            return Err((
                "TypeError".into(),
                format!(
                    "type {} doesn't define __round__ method",
                    other.type_name()
                ),
            ))
        }
    };
    let r = round_int_str(x)?;
    // max(8000, r)：r 为十进制串，按符号/位数/字典序比
    let neg = r.starts_with('-');
    let digits = r.trim_start_matches('-');
    let gt8000 = !neg
        && (digits.len() > 4
            || (digits.len() == 4 && digits > "8000"));
    Ok(Some(if gt8000 { r } else { "8000".into() }))
}

fn est_after_case(case: &J) -> Result<String, String> {
    let ctx = val_field(case, "ctx")?;
    let truthy = bool_field(case, "ctxTruthy")?;
    match est_after_val(&ctx, truthy) {
        Ok(v) => Ok(to_string(&obj(vec![(
            "value",
            v.map(|t| s(&t)).unwrap_or(J::Null),
        )]))),
        Err(e) => Ok(verdict_exc(&e)),
    }
}

fn claude_est_val(
    ctx: &Val,
    ctx_truthy: bool,
    rate: &PolFact,
) -> Result<f64, Exc> {
    let base = if ctx_truthy {
        ctx.clone()
    } else {
        Val::Int(0)
    };
    let div = val_div(&base, &Val::Float(1e6))?;
    if let Some(exc) = &rate.exc {
        return Err(exc.clone());
    }
    let rate_val = rate.val.clone().unwrap();
    let prod = val_mul(&div, &rate_val)?;
    match prod {
        Val::Float(f) => Ok(round_nd(f, 4)),
        other => Err((
            "TypeError".into(),
            format!(
                "type {} doesn't define __round__ method",
                other.type_name()
            ),
        )),
    }
}

fn claude_est_case(case: &J) -> Result<String, String> {
    let ctx = val_field(case, "ctx")?;
    let truthy = bool_field(case, "ctxTruthy")?;
    let rate = pol_field(case, "rate")?;
    match claude_est_val(&ctx, truthy, &rate) {
        Ok(v) => Ok(to_string(&obj(vec![("value", bits(v))]))),
        Err(e) => Ok(verdict_exc(&e)),
    }
}

// ---- collect 行水位 ----
fn row_water_case(case: &J) -> Result<String, String> {
    let ctx = val_field(case, "ctx")?;
    let ctx_is_none = bool_field(case, "ctxIsNone")?;
    let win = val_field(case, "win")?;
    let win_truthy = bool_field(case, "winTruthy")?;
    let used_in = val_field(case, "usedIn")?;
    let used_in_is_none = bool_field(case, "usedInIsNone")?;
    let thr_t = pol_field(case, "thresholdTokens")?;
    let thr_p = pol_field(case, "thresholdPct")?;
    let cmp_t = cmp_fact_field(case, "cmpTokens")?;
    let cmp_p = cmp_fact_field(case, "cmpPct")?;
    let last_ms = val_field(case, "lastMs")?;
    let last_ms_truthy = bool_field(case, "lastMsTruthy")?;
    let now_ms = match case.get("nowMs") {
        Some(J::Str(t)) => t
            .parse::<f64>()
            .map_err(|_| "nowMs 畸形".to_string())?,
        _ => return Err("case 缺 nowMs".into()),
    };
    // usedPct（oracle 序：used -> idle -> over）
    let (used, used_passthrough): (Option<Val>, bool) = if !used_in_is_none {
        (Some(used_in.clone()), true)
    } else if !ctx_is_none && win_truthy {
        let div = match val_div(&ctx, &win) {
            Ok(v) => v,
            Err(e) => return Ok(verdict_exc(&e)),
        };
        let prod = match val_mul(&div, &Val::Int(100)) {
            Ok(v) => v,
            Err(e) => return Ok(verdict_exc(&e)),
        };
        match prod {
            Val::Float(f) => (Some(Val::Float(round_nd(f, 2))), false),
            other => {
                return Ok(verdict_exc(&(
                    "TypeError".into(),
                    format!(
                        "type {} doesn't define __round__ method",
                        other.type_name()
                    ),
                )))
            }
        }
    } else {
        (None, false)
    };
    // idleHours
    let idle: Option<f64> = if last_ms_truthy {
        let diff = match val_sub(&Val::Float(now_ms), &last_ms) {
            Ok(v) => v,
            Err(e) => return Ok(verdict_exc(&e)),
        };
        let div = match val_div(&diff, &Val::Int(3600000)) {
            Ok(v) => v,
            Err(e) => return Ok(verdict_exc(&e)),
        };
        match div {
            Val::Float(f) => Some(round_nd(f, 2)),
            other => {
                return Ok(verdict_exc(&(
                    "TypeError".into(),
                    format!(
                        "type {} doesn't define __round__ method",
                        other.type_name()
                    ),
                )))
            }
        }
    } else {
        None
    };
    // overLine
    let mut over = false;
    if !ctx_is_none {
        if let Some(exc) = &thr_t.exc {
            return Ok(verdict_exc(exc));
        }
        match cmp_op(">=", &ctx, thr_t.val.as_ref().unwrap(), &cmp_t) {
            Ok(v) => over = v,
            Err(CmpErr::Exc(e)) => return Ok(verdict_exc(&e)),
            Err(CmpErr::Malformed(m)) => return Err(m),
        }
    }
    if !over {
        if let Some(used_val) = &used {
            if let Some(exc) = &thr_p.exc {
                return Ok(verdict_exc(exc));
            }
            match cmp_op(">=", used_val, thr_p.val.as_ref().unwrap(), &cmp_p)
            {
                Ok(v) => over = v,
                Err(CmpErr::Exc(e)) => return Ok(verdict_exc(&e)),
                Err(CmpErr::Malformed(m)) => return Err(m),
            }
        }
    }
    let used_json = if used_passthrough {
        s("passthrough")
    } else {
        match &used {
            Some(Val::Float(f)) => bits(*f),
            Some(_) => return Err("used 非 float".into()),
            None => J::Null,
        }
    };
    Ok(to_string(&obj(vec![
        ("used", used_json),
        ("over", J::Bool(over)),
        (
            "idle",
            idle.map(bits).unwrap_or(J::Null),
        ),
    ])))
}

// ---- decide 处置判定 ----
#[derive(Default)]
struct Plan {
    action: Option<String>,
    note_kind: Option<String>,
    approval: Option<String>,
    approval_note_kind: Option<String>,
    job_reason: Option<String>,
    archive_set: bool,
    unarchive: bool,
    est_after: Option<String>,
    // 非 claude estCostUsd 为 int 0（oracle），claude 为 bits
    est_cost: Option<Result<f64, ()>>,
    est: Option<f64>,
    exc: Option<Exc>,
}

impl Plan {
    fn to_json(&self) -> J {
        let opt_s = |v: &Option<String>| match v {
            Some(t) => s(t),
            None => J::Null,
        };
        obj(vec![
            ("action", opt_s(&self.action)),
            ("noteKind", opt_s(&self.note_kind)),
            ("approval", opt_s(&self.approval)),
            ("approvalNoteKind", opt_s(&self.approval_note_kind)),
            ("jobReason", opt_s(&self.job_reason)),
            ("archiveSet", J::Bool(self.archive_set)),
            ("unarchive", J::Bool(self.unarchive)),
            ("estAfter", opt_s(&self.est_after)),
            (
                "estCost",
                match self.est_cost {
                    Some(Ok(f)) => bits(f),
                    Some(Err(())) => J::Num(0.0),
                    None => J::Null,
                },
            ),
            ("est", self.est.map(bits).unwrap_or(J::Null)),
            ("exc", exc_json(&self.exc)),
        ])
    }
}

struct DecideCtx {
    now_ms: f64,
    spend: Val,
    archive_hours: PolFact,
    auto_compact: PolFact,
    auto_max: PolFact,
    daily_cap: PolFact,
    max_auto: PolFact,
    rate: PolFact,
    jobs_len: i128,
}

/// mk_approval 内 est 计算（访问异常在前，est_after 后
/// claude_est；非 claude estCost=0）。成功填 plan。
fn fill_approval_est(
    plan: &mut Plan,
    row: &J,
    ctx: &Val,
    ctx_truthy: bool,
    agent_claude: bool,
    dctx: &DecideCtx,
) -> Result<(), String> {
    if let Some(exc) = exc_field(row, "approvalAccessExc")? {
        plan.exc = Some(exc);
        return Ok(());
    }
    match est_after_val(ctx, ctx_truthy) {
        Ok(v) => plan.est_after = v,
        Err(e) => {
            plan.exc = Some(e);
            return Ok(());
        }
    }
    if agent_claude {
        match claude_est_val(ctx, ctx_truthy, &dctx.rate) {
            Ok(v) => plan.est_cost = Some(Ok(v)),
            Err(e) => plan.exc = Some(e),
        }
    } else {
        plan.est_cost = Some(Err(()));
    }
    Ok(())
}

fn decide_row(
    row: &J,
    dctx: &mut DecideCtx,
) -> Result<Plan, String> {
    let mut plan = Plan::default();
    if let Some(exc) = exc_field(row, "preExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    let agent_claude = bool_field(row, "agentClaude")?;
    let agent_supported = bool_field(row, "agentSupported")?;
    let state_running = bool_field(row, "stateRunning")?;
    let idle = val_field(row, "idle")?;
    let ctx = val_field(row, "ctx")?;
    let ctx_truthy = bool_field(row, "ctxTruthy")?;
    // recent_compact
    if let Some(exc) = exc_field(row, "lastCompactGetExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    let last_compact_truthy = bool_field(row, "lastCompactTruthy")?;
    let mut recent = false;
    if last_compact_truthy {
        let last_compact = val_field(row, "lastCompactAtMs")?;
        let diff = match val_sub(&Val::Float(dctx.now_ms), &last_compact) {
            Ok(v) => v,
            Err(e) => {
                plan.exc = Some(e);
                return Ok(plan);
            }
        };
        match cmp_op("<", &diff, &Val::Int(86400000), &None) {
            Ok(true) => {
                if let Some(exc) = exc_field(row, "ctxAccessExc")? {
                    plan.exc = Some(exc);
                    return Ok(plan);
                }
                if let Some(exc) = exc_field(row, "ctxAtCompactGetExc")? {
                    plan.exc = Some(exc);
                    return Ok(plan);
                }
                let cac_truthy = bool_field(row, "ctxAtCompactTruthy")?;
                let cac = val_field(row, "ctxAtCompact")?;
                let base0 = if cac_truthy { cac } else { Val::Int(0) };
                let base = match val_mul(&base0, &Val::Float(1.05))
                    .and_then(|v| val_add(&v, &Val::Int(2000)))
                {
                    Ok(v) => v,
                    Err(e) => {
                        plan.exc = Some(e);
                        return Ok(plan);
                    }
                };
                let ctx0 = if ctx_truthy {
                    ctx.clone()
                } else {
                    Val::Int(0)
                };
                match cmp_op("<=", &ctx0, &base, &None) {
                    Ok(v) => recent = v,
                    Err(CmpErr::Exc(e)) => {
                        plan.exc = Some(e);
                        return Ok(plan);
                    }
                    Err(CmpErr::Malformed(m)) => return Err(m),
                }
            }
            Ok(false) => {}
            Err(CmpErr::Exc(e)) => {
                plan.exc = Some(e);
                return Ok(plan);
            }
            Err(CmpErr::Malformed(m)) => return Err(m),
        }
    }
    // 归档（row.state 访问在 recent 之后，oracle 序）
    if let Some(exc) = exc_field(row, "stateAccessExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    let archived_truthy = bool_field(row, "archivedTruthy")?;
    if !state_running {
        if let Some(exc) = &dctx.archive_hours.exc {
            plan.exc = Some(exc.clone());
            return Ok(plan);
        }
        let cmp_idle_archive = cmp_fact_field(row, "cmpIdleArchive")?;
        match cmp_op(
            ">",
            &idle,
            dctx.archive_hours.val.as_ref().unwrap(),
            &cmp_idle_archive,
        ) {
            Ok(true) => {
                if let Some(exc) = exc_field(row, "archivedGetExc")? {
                    plan.exc = Some(exc);
                    return Ok(plan);
                }
                if !archived_truthy {
                    plan.archive_set = true;
                } else {
                    match cmp_fact_field(row, "cmpActivity")? {
                        Some(Ok(true)) => plan.archive_set = true,
                        Some(Ok(false)) => {}
                        Some(Err(e)) => {
                            plan.exc = Some(e);
                            return Ok(plan);
                        }
                        None => {
                            return Err(
                                "archived 真值须 cmpActivity 事实".into()
                            )
                        }
                    }
                }
                plan.action = Some("archived".into());
                return Ok(plan);
            }
            Ok(false) => {}
            Err(CmpErr::Exc(e)) => {
                plan.exc = Some(e);
                return Ok(plan);
            }
            Err(CmpErr::Malformed(m)) => return Err(m),
        }
    }
    // 取消归档
    if let Some(exc) = exc_field(row, "archivedGetExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    if archived_truthy {
        match cmp_fact_field(row, "cmpActivity")? {
            Some(Ok(true)) => plan.unarchive = true,
            Some(Ok(false)) => {}
            Some(Err(e)) => {
                plan.exc = Some(e);
                return Ok(plan);
            }
            None => return Err("archived 真值须 cmpActivity 事实".into()),
        }
    }
    // 过线
    if let Some(exc) = exc_field(row, "overLineAccessExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    if !bool_field(row, "overLineTruthy")? {
        plan.action = Some(
            if recent { "compacted" } else { "none" }.into(),
        );
        return Ok(plan);
    }
    if recent {
        plan.action = Some("compacted".into());
        plan.note_kind = Some("compacted_recent".into());
        return Ok(plan);
    }
    // decision skip / approve
    let dec_truthy = bool_field(row, "decTruthy")?;
    let dec_kind = str_field(row, "decKind")?.to_string();
    if dec_truthy {
        if let Some(exc) = exc_field(row, "decGetExc")? {
            plan.exc = Some(exc);
            return Ok(plan);
        }
    }
    if dec_truthy && dec_kind == "skip" {
        if let Some(exc) = exc_field(row, "decAtMsExc")? {
            plan.exc = Some(exc);
            return Ok(plan);
        }
        let at_ms = val_field(row, "decAtMs")?;
        match cmp_op(
            ">",
            &at_ms,
            &Val::Float(dctx.now_ms - 604800000.0),
            &None,
        ) {
            Ok(true) => {
                plan.action = Some("skipped".into());
                fill_approval_est(
                    &mut plan, row, &ctx, ctx_truthy, agent_claude, dctx,
                )?;
                if plan.exc.is_none() {
                    plan.approval = Some("skipped".into());
                    plan.approval_note_kind = Some("row_note".into());
                }
                return Ok(plan);
            }
            Ok(false) => {}
            Err(CmpErr::Exc(e)) => {
                plan.exc = Some(e);
                return Ok(plan);
            }
            Err(CmpErr::Malformed(m)) => return Err(m),
        }
    }
    let mut approved = false;
    if dec_truthy && dec_kind == "approve" {
        if let Some(exc) = exc_field(row, "approvalDoneExc")? {
            plan.exc = Some(exc);
            return Ok(plan);
        }
        approved = bool_field(row, "approvalNotDone")?;
    }
    // running/刚活动
    if state_running {
        plan.action = Some("queued".into());
        plan.note_kind = Some("queued_running".into());
        return Ok(plan);
    }
    match cmp_op("<", &idle, &Val::Float(0.17), &None) {
        Ok(true) => {
            plan.action = Some("queued".into());
            plan.note_kind = Some("queued_running".into());
            return Ok(plan);
        }
        Ok(false) => {}
        Err(CmpErr::Exc(e)) => {
            plan.exc = Some(e);
            return Ok(plan);
        }
        Err(CmpErr::Malformed(m)) => return Err(m),
    }
    // 不支持自动压缩
    if let Some(exc) = exc_field(row, "agentSupportedExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    if !agent_supported {
        plan.action = Some("unsupported".into());
        fill_approval_est(
            &mut plan, row, &ctx, ctx_truthy, agent_claude, dctx,
        )?;
        if plan.exc.is_none() {
            plan.approval = Some("pending".into());
            plan.approval_note_kind = Some("unsupported".into());
        }
        return Ok(plan);
    }
    // 冷却
    if let Some(exc) = exc_field(row, "cooldownGetExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    let cooldown_truthy = bool_field(row, "cooldownTruthy")?;
    let cooldown = val_field(row, "cooldownUntil")?;
    let cooldown_val = if cooldown_truthy {
        cooldown
    } else {
        Val::Int(0)
    };
    if !approved {
        match cmp_op(">", &cooldown_val, &Val::Float(dctx.now_ms), &None) {
            Ok(true) => {
                plan.action = Some("compact-failed".into());
                plan.note_kind = Some("cooldown".into());
                fill_approval_est(
                    &mut plan, row, &ctx, ctx_truthy, agent_claude, dctx,
                )?;
                if plan.exc.is_none() {
                    plan.approval = Some("pending".into());
                    plan.approval_note_kind = Some("cooldown_note".into());
                }
                return Ok(plan);
            }
            Ok(false) => {}
            Err(CmpErr::Exc(e)) => {
                plan.exc = Some(e);
                return Ok(plan);
            }
            Err(CmpErr::Malformed(m)) => return Err(m),
        }
    }
    // Claude 费用闸
    if agent_claude && !approved {
        if let Some(exc) = exc_field(row, "ctxAccessExc")? {
            plan.exc = Some(exc);
            return Ok(plan);
        }
        let est = match claude_est_val(&ctx, ctx_truthy, &dctx.rate) {
            Ok(v) => v,
            Err(e) => {
                plan.exc = Some(e);
                return Ok(plan);
            }
        };
        plan.est = Some(est);
        if let Some(exc) = &dctx.auto_max.exc {
            plan.exc = Some(exc.clone());
            return Ok(plan);
        }
        let mut over_budget =
            match cmp_op(">", &Val::Float(est), dctx.auto_max.val.as_ref().unwrap(), &None) {
                Ok(v) => v,
                Err(CmpErr::Exc(e)) => {
                    plan.exc = Some(e);
                    return Ok(plan);
                }
                Err(CmpErr::Malformed(m)) => return Err(m),
            };
        if !over_budget {
            let spend_est = match val_add(&dctx.spend, &Val::Float(est)) {
                Ok(v) => v,
                Err(e) => {
                    plan.exc = Some(e);
                    return Ok(plan);
                }
            };
            if let Some(exc) = &dctx.daily_cap.exc {
                plan.exc = Some(exc.clone());
                return Ok(plan);
            }
            over_budget = match cmp_op(
                ">",
                &spend_est,
                dctx.daily_cap.val.as_ref().unwrap(),
                &None,
            ) {
                Ok(v) => v,
                Err(CmpErr::Exc(e)) => {
                    plan.exc = Some(e);
                    return Ok(plan);
                }
                Err(CmpErr::Malformed(m)) => return Err(m),
            };
        }
        if over_budget {
            plan.action = Some("approval".into());
            plan.note_kind = Some("claude_budget".into());
            fill_approval_est(
                &mut plan, row, &ctx, ctx_truthy, agent_claude, dctx,
            )?;
            if plan.exc.is_none() {
                plan.approval = Some("pending".into());
                plan.approval_note_kind = Some("claude_note".into());
            }
            return Ok(plan);
        }
    }
    // autoCompact 关（pol 访问先于 approved 短路，oracle 序）
    if let Some(exc) = &dctx.auto_compact.exc {
        plan.exc = Some(exc.clone());
        return Ok(plan);
    }
    if !dctx.auto_compact.truthy.unwrap() && !approved {
        plan.action = Some("approval".into());
        fill_approval_est(
            &mut plan, row, &ctx, ctx_truthy, agent_claude, dctx,
        )?;
        if plan.exc.is_none() {
            plan.approval = Some("pending".into());
            plan.approval_note_kind = Some("auto_off".into());
        }
        return Ok(plan);
    }
    // 本轮名额（pol 访问/比较先于 approved 短路，oracle 序）
    if let Some(exc) = &dctx.max_auto.exc {
        plan.exc = Some(exc.clone());
        return Ok(plan);
    }
    match cmp_op(
        ">=",
        &Val::Int(dctx.jobs_len),
        dctx.max_auto.val.as_ref().unwrap(),
        &None,
    ) {
        Ok(true) if !approved => {
            plan.action = Some("queued".into());
            plan.note_kind = Some("queued_full".into());
            return Ok(plan);
        }
        Ok(_) => {}
        Err(CmpErr::Exc(e)) => {
            plan.exc = Some(e);
            return Ok(plan);
        }
        Err(CmpErr::Malformed(m)) => return Err(m),
    }
    // 入队
    plan.action = Some("compact-queued".into());
    if let Some(exc) = exc_field(row, "jobAccessExc")? {
        plan.exc = Some(exc);
        return Ok(plan);
    }
    plan.job_reason = Some(
        if approved { "approved" } else { "auto-over-line" }.into(),
    );
    dctx.jobs_len += 1;
    if approved {
        fill_approval_est(
            &mut plan, row, &ctx, ctx_truthy, agent_claude, dctx,
        )?;
        if plan.exc.is_none() {
            plan.approval = Some("approved".into());
            plan.approval_note_kind = Some("row_note".into());
        }
    }
    Ok(plan)
}

fn decide_case(case: &J) -> Result<String, String> {
    let now_ms = match case.get("nowMs") {
        Some(J::Str(t)) => t
            .parse::<f64>()
            .map_err(|_| "nowMs 畸形".to_string())?,
        _ => return Err("case 缺 nowMs".into()),
    };
    let mut dctx = DecideCtx {
        now_ms,
        spend: val_field(case, "spend")?,
        archive_hours: pol_field(case, "archiveIdleHours")?,
        auto_compact: pol_field(case, "autoCompact")?,
        auto_max: pol_field(case, "claudeAutoMaxUsd")?,
        daily_cap: pol_field(case, "claudeDailyCapUsd")?,
        max_auto: pol_field(case, "maxAutoPerCycle")?,
        rate: pol_field(case, "claudeEstUsdPerMTok")?,
        jobs_len: 0,
    };
    let rows = arr_field(case, "rows")?;
    let mut plans: Vec<J> = Vec::new();
    for row in rows {
        let plan = decide_row(row, &mut dctx)?;
        let stop = plan.exc.is_some();
        plans.push(plan.to_json());
        if stop {
            break;
        }
    }
    Ok(to_string(&obj(vec![("plans", J::Arr(plans))])))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = str_field(case, "kind")?;
    let value = match kind {
        "window" => window_case(case)?,
        "seat_reason" => seat_reason_case(case)?,
        "est_after" => est_after_case(case)?,
        "claude_est" => claude_est_case(case)?,
        "row_water" => row_water_case(case)?,
        "decide" => decide_case(case)?,
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn context_guard_check_stdin_cli() -> ExitCode {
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
    fn round_half_even_and_int() {
        assert_eq!(round_nd(0.125, 2), 0.12);
        assert_eq!(round_nd(0.375, 2), 0.38);
        assert_eq!(round_int_str(2.5).unwrap(), "2");
        assert_eq!(round_int_str(3.5).unwrap(), "4");
        assert_eq!(round_int_str(-2.5).unwrap(), "-2");
        assert!(round_int_str(f64::INFINITY).is_err());
        assert!(round_int_str(f64::NAN).is_err());
    }

    #[test]
    fn cmp_int_float_exact_and_nan() {
        // 2^53+1 > float(2^53)
        assert_eq!(
            cmp_int_float(9007199254740993, 9007199254740992.0),
            Some(Ordering::Greater)
        );
        assert_eq!(cmp_int_float(1, f64::NAN), None);
        assert_eq!(
            cmp_int_float(-5, -4.5),
            Some(Ordering::Less)
        );
        assert_eq!(cmp_int_float(5, f64::INFINITY), Some(Ordering::Less));
    }

    #[test]
    fn window_and_seat_reason_short_circuit() {
        let case = parse(
            r#"{"kind":"window","modelTruthy":true,"hits":[false,true,null]}"#,
        )
        .unwrap();
        let out = check_case(&case).unwrap();
        assert_eq!(out.get("value").unwrap().as_str(), r#"{"window":200000}"#);
        let bad = parse(
            r#"{"kind":"seat_reason","host":true,"agy":false,"shell":null}"#,
        )
        .unwrap();
        assert!(check_case(&bad).is_err());
    }

    #[test]
    fn est_after_floor_and_sequence_exc() {
        assert_eq!(
            est_after_val(&Val::Int(1000), true).unwrap(),
            Some("8000".into())
        );
        assert_eq!(
            est_after_val(&Val::Int(100000), true).unwrap(),
            Some("15000".into())
        );
        assert_eq!(est_after_val(&Val::Int(0), false).unwrap(), None);
        // str * 0.15 TypeError 文案
        let err =
            est_after_val(&Val::Other("str".into()), true).unwrap_err();
        assert_eq!(
            err.1,
            "can't multiply sequence by non-int of type 'float'"
        );
    }
}
