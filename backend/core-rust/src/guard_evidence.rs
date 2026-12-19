// guard_evidence.rs: snapshot_guard.validate_snapshot 与
// quota_evidence.route_evidence/freshness 判定核 (加速Rust续, 零依赖)。
//
// 生产单判定: Python 只提取事实 (ISO 时间解析为 epoch、env max_age、
// now 解析、reset/expires 时间事实、数值 int/float 标签与 repr),
// 判定唯一来源本模块; Python 原判定仅供回滚开关降级 (非等价明标)
// 与矩阵对照。二进制缺失/超时/畸形时 Python 侧 fail-closed
// (快照拒收 / 额度 unknown), 不回落造绿。
//
// CLI:
//   snapshot-check --stdin {cases:[...]} -> {ok,results:[{accept,reason}]}
//   quota-evidence-check --stdin {cases:[{mode:"route"|"freshness",...}]}
//     -> {ok,results:[...]}  (remainPct 带 int/float 标签保 Python 类型)

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

fn truthy(v: &J) -> bool {
    match v {
        J::Null => false,
        J::Bool(b) => *b,
        J::Num(n) => *n != 0.0,
        J::Str(t) => !t.is_empty(),
        J::Arr(a) => !a.is_empty(),
        J::Obj(m) => {
            if matches!(v.get("__pnum"), Some(J::Bool(true))) {
                // 数值标签真值同 Python: 0/-0.0 假, nan/inf 真
                return v.get("special").is_some()
                    || as_num(v.get("value")).is_some_and(|n| n != 0.0);
            }
            !m.is_empty()
        }
    }
}

fn eq(a: &J, b: &J) -> bool {
    // Python == 的 JSON 子集: bool 与 1/0 相等, 其余同型比较。
    let num = |v: &J| -> Option<f64> {
        match v {
            J::Num(n) => Some(*n),
            J::Bool(x) => Some(if *x { 1.0 } else { 0.0 }),
            J::Obj(_) if matches!(v.get("__pnum"), Some(J::Bool(true))) => {
                match as_str(v.get("special")) {
                    Some("inf") => Some(f64::INFINITY),
                    Some("-inf") => Some(f64::NEG_INFINITY),
                    Some("nan") => Some(f64::NAN),
                    _ => match v.get("value") { Some(J::Num(n)) => Some(*n), _ => None },
                }
            }
            _ => None,
        }
    };
    if let (Some(x), Some(y)) = (num(a), num(b)) {
        return x == y;
    }
    match (a, b) {
        (J::Null, J::Null) => true,
        (J::Str(x), J::Str(y)) => x == y,
        (J::Arr(x), J::Arr(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| eq(p, q))
        }
        (J::Obj(x), J::Obj(y)) => {
            x.len() == y.len()
                && x.iter().all(|(k, v)| {
                    y.iter().find(|(k2, _)| k2 == k).is_some_and(|(_, v2)| eq(v, v2))
                })
        }
        _ => false,
    }
}

fn get<'a>(v: &'a J, k: &str) -> Option<&'a J> {
    v.get(k)
}
fn as_num(v: Option<&J>) -> Option<f64> {
    match v {
        Some(J::Num(n)) => Some(*n),
        _ => None,
    }
}
fn as_str<'a>(v: Option<&'a J>) -> Option<&'a str> {
    match v {
        Some(J::Str(t)) => Some(t),
        _ => None,
    }
}

// ---------- snapshot validate ----------

struct Tagged {
    kind: String,
    value: f64,
    repr: String,
    type_name: String,
}
fn tagged(v: Option<&J>) -> Tagged {
    let kind = as_str(v.and_then(|x| get(x, "kind"))).unwrap_or("other").to_string();
    let mut value = as_num(v.and_then(|x| get(x, "value"))).unwrap_or(0.0);
    match as_str(v.and_then(|x| get(x, "special"))) {
        Some("inf") => value = f64::INFINITY,
        Some("-inf") => value = f64::NEG_INFINITY,
        Some("nan") => value = f64::NAN,
        _ => {}
    }
    let repr = as_str(v.and_then(|x| get(x, "repr"))).unwrap_or("").to_string();
    let type_name = as_str(v.and_then(|x| get(x, "type")))
        .unwrap_or("object")
        .to_string();
    Tagged { kind, value, repr, type_name }
}

pub(crate) fn cmp_bigint(a: &str, b: &str) -> std::cmp::Ordering {
    use std::cmp::Ordering::*;
    let norm = |x: &str| -> (bool, String) {
        let (neg, digits) = match x.strip_prefix('-') {
            Some(d) => (true, d),
            None => (false, x.strip_prefix('+').unwrap_or(x)),
        };
        let d = digits.trim_start_matches('0');
        (neg && !d.is_empty(), if d.is_empty() { "0".into() } else { d.into() })
    };
    let (an, ad) = norm(a);
    let (bn, bd) = norm(b);
    if an != bn { return if an { Less } else { Greater }; }
    let ord = ad.len().cmp(&bd.len()).then_with(|| ad.cmp(&bd));
    if an { ord.reverse() } else { ord }
}

fn snap_result(accept: bool, reason: String) -> J {
    obj(vec![("accept", J::Bool(accept)), ("reason", s(&reason))])
}
fn snap_type_error(msg: String) -> J {
    obj(vec![
        ("accept", J::Bool(false)),
        ("reason", s(&format!("type-error: {msg}"))),
        ("errorType", s("TypeError")),
    ])
}

pub(crate) fn cmp_int_float(repr: &str, f: f64) -> Option<std::cmp::Ordering> {
    use std::cmp::Ordering::*;
    if f.is_nan() {
        return None;
    }
    if f == f64::INFINITY {
        return Some(Less);
    }
    if f == f64::NEG_INFINITY {
        return Some(Greater);
    }
    if f.fract() == 0.0 {
        return Some(cmp_bigint(repr, &format!("{f:.0}")));
    }
    // int <= f 非整数 <=> int <= floor(f)
    let fl = f.floor();
    Some(match cmp_bigint(repr, &format!("{fl:.0}")) {
        Greater => Greater,
        _ => Less,
    })
}

fn seq_le(new_seq: &Tagged, last_seq: &Tagged) -> bool {
    use std::cmp::Ordering::*;
    let new_int = new_seq.type_name == "int";
    let last_int = last_seq.type_name == "int" || last_seq.kind == "bool";
    match (new_int, last_int) {
        (true, true) => {
            let last_repr = if last_seq.kind == "bool" {
                if last_seq.value != 0.0 { "1" } else { "0" }
            } else {
                &last_seq.repr
            };
            cmp_bigint(&new_seq.repr, last_repr) != Greater
        }
        (true, false) => cmp_int_float(&new_seq.repr, last_seq.value)
            .is_some_and(|o| o != Greater),
        (false, true) => {
            let last_repr = if last_seq.kind == "bool" {
                if last_seq.value != 0.0 { "1" } else { "0" }
            } else {
                &last_seq.repr
            };
            // float <= int <=> int >= float
            cmp_int_float(last_repr, new_seq.value).is_some_and(|o| o != Less)
        }
        (false, false) => new_seq.value <= last_seq.value,
    }
}

pub fn validate_snapshot_case(case: &J) -> J {
    if !matches!(get(case, "newIsDict"), Some(J::Bool(true))) {
        return snap_result(false, "not-a-dict".into());
    }
    if let Some(type_name) = as_str(get(case, "lastTypeError")) {
        return obj(vec![
            ("accept", J::Bool(false)),
            (
                "reason",
                s(&format!(
                    "attribute-error: '{type_name}' object has no attribute 'get'"
                )),
            ),
            ("errorType", s("AttributeError")),
        ]);
    }
    let new_seq = tagged(get(case, "newSeq"));
    let last_seq = tagged(get(case, "lastSeq"));
    if last_seq.kind != "none" {
        if new_seq.kind == "none" {
            return snap_result(false, "missing-seq-after-seq-accepted".into());
        }
        if new_seq.kind != "number" {
            return snap_result(false, "seq-not-a-number".into());
        }
        // last 为 bool 时 Python 按 int 比较 (bool 是 int 子类)。
        if last_seq.kind != "number" && last_seq.kind != "bool" {
            return snap_type_error(format!(
                "'<=' not supported between instances of '{}' and '{}'",
                new_seq.type_name, last_seq.type_name
            ));
        }
        if seq_le(&new_seq, &last_seq) {
            return snap_result(
                false,
                format!("stale-seq {} <= accepted {}", new_seq.repr, last_seq.repr),
            );
        }
    }
    let new_gen = as_num(get(case, "newGen"));
    let last_gen = as_num(get(case, "lastGen"));
    if let (Some(n), Some(l)) = (new_gen, last_gen) {
        if n < l {
            return snap_result(false, "generated_at-went-backwards".into());
        }
    }
    let max_age = tagged(get(case, "maxHeartbeatAgeSec"));
    if max_age.kind != "none" {
        // Python `parse(...) or new_gen`: epoch 0 假值回落 generated_at
        let hb = as_num(get(case, "heartbeat"))
            .filter(|v| *v != 0.0)
            .or(new_gen);
        let Some(hb) = hb else {
            return snap_result(false, "missing-heartbeat".into());
        };
        let now = tagged(get(case, "now"));
        if now.kind == "type-error" {
            return snap_type_error(format!(
                "unsupported operand type(s) for -: '{}' and 'float'",
                now.type_name
            ));
        }
        let age = now.value - hb;
        if max_age.kind != "number" && max_age.kind != "bool" {
            return snap_type_error(format!(
                "'>' not supported between instances of 'float' and '{}'",
                max_age.type_name
            ));
        }
        if age > max_age.value {
            // Python round() 银行家舍入。
            let rounded = format!("{:.0}", age.round_ties_even());
            return snap_result(
                false,
                format!("heartbeat-stale {rounded}s > {}s", max_age.repr),
            );
        }
    }
    snap_result(true, "ok".into())
}

// ---------- quota evidence ----------

#[derive(Clone)]
struct PNum {
    v: f64,
    is_int: bool,
    repr: Option<String>,
}
fn pnum(v: &J) -> Option<PNum> {
    // Python 薄壳把数值编码为 {kind:"int"|"float", value:num};
    // 非数值原样传 JSON, 此处判 None (与 type() not in (int,float) 同口径,
    // bool 由薄壳编码为非数值标签, 不会误入)。
    if !matches!(get(v, "__pnum"), Some(J::Bool(true))) {
        return None;
    }
    let kind = as_str(get(v, "kind"))?;
    if kind != "int" && kind != "float" {
        return None;
    }
    let value = match as_str(get(v, "special")) {
        Some("inf") => f64::INFINITY,
        Some("-inf") => f64::NEG_INFINITY,
        Some("nan") => f64::NAN,
        _ => as_num(get(v, "value"))?,
    };
    Some(PNum {
        v: value,
        is_int: kind == "int",
        repr: as_str(get(v, "repr")).map(|t| t.to_string()),
    })
}
fn cmp_pnum_f64(n: &PNum, bound: f64) -> Option<std::cmp::Ordering> {
    if n.is_int {
        if let Some(repr) = &n.repr {
            return cmp_int_float(repr, bound);
        }
    }
    n.v.partial_cmp(&bound)
}
fn cmp_pnum(a: &PNum, b: &PNum) -> Option<std::cmp::Ordering> {
    use std::cmp::Ordering::*;
    match (&a.repr, &b.repr) {
        (Some(x), Some(y)) if a.is_int && b.is_int => Some(cmp_bigint(x, y)),
        (Some(x), _) if a.is_int => cmp_int_float(x, b.v),
        (_, Some(y)) if b.is_int => cmp_int_float(y, a.v).map(|o| o.reverse()),
        _ => a.v.partial_cmp(&b.v),
    }
    .map(|o| o)
    .filter(|_| true)
    .or(Some(Equal))
    .filter(|_| a.v.is_finite() && b.v.is_finite())
}
fn number(v: Option<&J>, low: f64, high: f64) -> Option<PNum> {
    let n = pnum(v?)?;
    if !n.v.is_finite()
        || cmp_pnum_f64(&n, low) == Some(std::cmp::Ordering::Less)
        || cmp_pnum_f64(&n, high) == Some(std::cmp::Ordering::Greater)
    {
        return None;
    }
    Some(n)
}
fn number_bounded(v: Option<&J>, bound: &PNum) -> Option<PNum> {
    let n = pnum(v?)?;
    if !n.v.is_finite()
        || cmp_pnum_f64(&n, 0.0) == Some(std::cmp::Ordering::Less)
        || cmp_pnum(&n, bound) == Some(std::cmp::Ordering::Greater)
    {
        return None;
    }
    Some(n)
}
fn tagged_num(n: Option<PNum>) -> J {
    match n {
        None => J::Null,
        Some(n) => obj(vec![
            ("kind", s(if n.is_int { "int" } else { "float" })),
            ("value", J::Num(n.v)),
        ]),
    }
}

fn freshness_case(case: &J) -> Option<&'static str> {
    let quota = get(case, "quota").cloned().unwrap_or(J::Null);
    if !matches!(quota, J::Obj(_))
        || matches!(quota.get("__pnum"), Some(J::Bool(true)))
        || quota.get("__other_type").is_some()
    {
        return Some("quota_missing_or_invalid");
    }
    if quota.get("refreshFailed").is_some_and(truthy) {
        return Some("quota_refresh_failed");
    }
    let age = as_num(get(case, "fetchedAge"));
    let max_age = as_num(get(case, "maxAge")).unwrap_or(900.0);
    match age {
        None => Some("quota_stale_or_invalid_time"),
        Some(a) if a < 0.0 || a > max_age => Some("quota_stale_or_invalid_time"),
        _ => None,
    }
}

fn route_result(status: &str) -> J {
    obj(vec![
        ("status", s(status)),
        ("weekRemainPct", J::Null),
        ("limitingRemainPct", J::Null),
        ("windows", J::Arr(vec![])),
    ])
}

pub fn route_evidence_case(case: &J) -> J {
    let provider = get(case, "provider").cloned().unwrap_or(J::Null);
    let model = get(case, "model").cloned().unwrap_or(J::Null);
    if !truthy(&provider) {
        return route_result("quota_unmapped");
    }
    if freshness_case(case).is_some() {
        return route_result("stale");
    }
    let quota = get(case, "quota").cloned().unwrap_or(J::Null);
    let rows: Vec<J> = match quota.get("providers") {
        Some(J::Arr(items)) => items.clone(),
        _ => vec![],
    };
    let matches: Vec<&J> = rows
        .iter()
        .filter(|p| {
            matches!(p, J::Obj(_))
                && p.get("provider").is_some_and(|v| eq(v, &provider))
        })
        .collect();
    if matches.len() != 1 {
        return route_result("provider_missing");
    }
    let row = matches[0].clone();
    if !matches!(row.get("ok"), Some(J::Bool(true))) {
        let status = as_str(row.get("status")).unwrap_or("");
        return route_result(if status == "pending_registration" || status == "read_failed" {
            status
        } else {
            "read_failed"
        });
    }
    // 车道与时间事实按原序对齐, 筛选保留原下标。
    let all_lanes: Vec<J> = match row.get("lanes") {
        Some(J::Arr(items)) => items.clone(),
        _ => vec![],
    };
    let lane_facts: Vec<J> = match get(case, "laneFacts") {
        Some(J::Arr(items)) => items.clone(),
        _ => vec![],
    };
    let fact = |i: usize| -> J {
        lane_facts.get(i).cloned().unwrap_or(J::Null)
    };
    let mut idx: Vec<usize> = (0..all_lanes.len()).collect();
    let provider_s = as_str(Some(&provider)).unwrap_or("");
    if provider_s == "minimax" {
        let exact: Vec<usize> = idx
            .iter()
            .copied()
            .filter(|&i| {
                matches!(all_lanes[i], J::Obj(_))
                    && all_lanes[i].get("model").is_some_and(|v| eq(v, &model))
            })
            .collect();
        if exact.len() == 1 {
            idx = exact;
        } else if as_str(Some(&model)).is_some_and(|m| m.starts_with("minimax/"))
            && idx
                .iter()
                .filter(|&&i| {
                    matches!(all_lanes[i], J::Obj(_))
                        && all_lanes[i]
                            .get("model")
                            .is_some_and(|v| eq(v, &s("general")))
                })
                .count()
                == 1
        {
            idx.retain(|&i| {
                matches!(all_lanes[i], J::Obj(_))
                    && all_lanes[i]
                        .get("model")
                        .is_some_and(|v| eq(v, &s("general")))
            });
        } else {
            return route_result("quota_unknown");
        }
    }
    if provider_s == "antigravity" {
        if !as_str(Some(&model)).is_some_and(|m| m.starts_with("gemini-")) {
            return route_result("quota_unknown");
        }
        idx.retain(|&i| {
            matches!(all_lanes[i], J::Obj(_))
                && as_str(get(&fact(i), "modelStr"))
                    .unwrap_or("")
                    .contains("Gemini")
        });
        if idx.is_empty() {
            return route_result("quota_unknown");
        }
    }
    let now_epoch = as_num(get(case, "nowEpoch")).unwrap_or(0.0);
    let mut known: Vec<(String, PNum, Option<String>)> = Vec::new();
    let mut invalid = false;
    for &i in &idx {
        let lane = &all_lanes[i];
        if !matches!(lane, J::Obj(_)) {
            invalid = true;
            continue;
        }
        let f = fact(i);
        let mut reset_iso: Option<String> = None;
        // reset 事实: Python 已按 provider 的 reset_field 解析;
        // present=false 表示字段缺失/None, epoch=None 表示解析失败。
        if matches!(get(&f, "resetPresent"), Some(J::Bool(true))) {
            match as_num(get(&f, "resetEpoch")) {
                Some(epoch) => {
                    // 原判定: 解析成功即带 resetAt, 过期另标 invalid
                    reset_iso = as_str(get(&f, "resetIso")).map(|t| t.to_string());
                    if epoch <= now_epoch {
                        invalid = true;
                    }
                }
                _ => invalid = true,
            }
        }
        let w = lane.get("window").cloned().unwrap_or(J::Null);
        let w_s = as_str(Some(&w)).unwrap_or("");
        let mut values: Vec<(String, Option<PNum>)> = Vec::new();
        if provider_s == "minimax" {
            values = vec![
                ("5h".into(), number(lane.get("remain_5h_pct"), 0.0, 100.0)),
                ("weekly".into(), number(lane.get("remain_week_pct"), 0.0, 100.0)),
            ];
        } else if provider_s == "glm"
            && lane.get("unit").is_some_and(|u| {
                matches!(get(u, "__pnum"), Some(J::Bool(true)))
                && as_str(get(u, "kind")) == Some("int")
            })
        {
            let unit = as_num(lane.get("unit").and_then(|u| get(u, "value"))).unwrap_or(0.0);
            let unit_repr = as_str(lane.get("unit").and_then(|u| get(u, "repr")))
                .unwrap_or("0")
                .to_string();
            let used = number(lane.get("percentage"), 0.0, 100.0);
            values = vec![(
                if unit == 6.0 {
                    "weekly".into()
                } else {
                    format!("unit-{unit_repr}")
                },
                used.map(|u| PNum { v: 100.0 - u.v, is_int: u.is_int, repr: None }),
            )];
        } else if provider_s == "opencode-go"
            && matches!(w_s, "rolling" | "weekly" | "monthly")
        {
            let used = number(lane.get("used_pct"), 0.0, 100.0);
            values = vec![(
                w_s.into(),
                used.map(|u| PNum { v: 100.0 - u.v, is_int: u.is_int, repr: None }),
            )];
        } else if provider_s == "kimi"
            && matches!(w_s, "limit_5h" | "limit_7d" | "limit_month_total")
        {
            let used = number(lane.get("used_ratio"), 0.0, 1.0);
            values = vec![(
                if w_s == "limit_7d" { "weekly".into() } else { w_s.into() },
                used.map(|u| PNum { v: 100.0 * (1.0 - u.v), is_int: u.is_int, repr: None }),
            )];
        } else if provider_s == "antigravity"
            && matches!(w, J::Str(_))
            && (w_s.contains("Weekly") || w_s.contains("Five Hour"))
        {
            values = vec![(
                if w_s.contains("Weekly") { "weekly".into() } else { "5h".into() },
                number(lane.get("remain_pct"), 0.0, 100.0),
            )];
        } else if matches!(provider_s, "qoder" | "qoder-cn") && w_s == "credits" {
            let total = number(lane.get("total"), 0.0, f64::INFINITY);
            let mut rem = None;
            if let Some(t) = &total {
                if t.v != 0.0 {
                    rem = number_bounded(lane.get("remaining"), &t);
                    let used = number_bounded(lane.get("used"), &t);
                    if rem.is_none()
                        && matches!(lane.get("remaining"), None | Some(J::Null))
                        && used.is_some()
                    {
                        rem = used.clone().map(|u| PNum { v: t.v - u.v, is_int: t.is_int && u.is_int, repr: None });
                    }
                    if let (Some(r), Some(u)) = (&rem, &used) {
                        // math.isclose 默认 rel_tol=1e-09, abs_tol=0
                        let diff = (r.v + u.v - t.v).abs();
                        let tol = 1e-9 * (r.v + u.v).abs().max(t.v.abs());
                        if diff > tol {
                            rem = None;
                        }
                    }
                }
            }
            if matches!(get(&f, "expiresPresent"), Some(J::Bool(true))) {
                match as_num(get(&f, "expiresDelta")) {
                    Some(d) if d < 0.0 => {}
                    _ => rem = None,
                }
            }
            values = vec![(
                "credits".into(),
                match (&rem, &total) {
                    (Some(r), Some(t)) => {
                        Some(PNum { v: 100.0 * (r.v / t.v), is_int: false, repr: None })
                    }
                    _ => None,
                },
            )];
        } else {
            invalid = true;
        }
        for (window, remain) in values {
            match remain {
                None => invalid = true,
                Some(r) => known.push((window, r, reset_iso.clone())),
            }
        }
    }
    let windows: Vec<J> = known
        .iter()
        .map(|(window, remain, reset_iso)| {
            let mut pairs = vec![
                ("window", s(window)),
                ("remainPct", tagged_num(Some(remain.clone()))),
            ];
            if let Some(iso) = reset_iso {
                pairs.push(("resetAt", s(iso)));
            }
            obj(pairs)
        })
        .collect();
    let min_of = |items: &[PNum]| -> Option<PNum> {
        items.iter().cloned().reduce(|a, b| if b.v < a.v { b } else { a })
    };
    let all: Vec<PNum> = known.iter().map(|(_, r, _)| r.clone()).collect();
    let weeks: Vec<PNum> = known
        .iter()
        .filter(|(w, _, _)| w == "weekly")
        .map(|(_, r, _)| r.clone())
        .collect();
    let status = if all.iter().any(|v| v.v < 10.0) {
        "low_quota"
    } else if known.is_empty()
        || invalid
        || (!matches!(provider_s, "qoder" | "qoder-cn") && weeks.is_empty())
    {
        "quota_unknown"
    } else {
        "quota_ok"
    };
    obj(vec![
        ("status", s(status)),
        ("weekRemainPct", tagged_num(min_of(&weeks))),
        ("limitingRemainPct", tagged_num(min_of(&all))),
        ("windows", J::Arr(windows)),
    ])
}

fn batch_cli(kind: &str) -> ExitCode {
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
    let results: Vec<J> = cases
        .iter()
        .map(|case| {
            if kind == "snapshot" {
                validate_snapshot_case(case)
            } else if as_str(get(case, "mode")) == Some("freshness") {
                obj(vec![(
                    "freshness",
                    match freshness_case(case) {
                        Some(v) => s(v),
                        None => J::Null,
                    },
                )])
            } else {
                route_evidence_case(case)
            }
        })
        .collect();
    println!(
        "{}",
        to_string(&obj(vec![
            ("ok", J::Bool(true)),
            ("results", J::Arr(results)),
        ]))
    );
    ExitCode::from(0)
}

pub fn snapshot_check_stdin_cli() -> ExitCode {
    batch_cli("snapshot")
}
pub fn quota_evidence_check_stdin_cli() -> ExitCode {
    batch_cli("quota")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn case(text: &str) -> J {
        parse(text).unwrap()
    }

    #[test]
    fn snapshot_rules() {
        let ok = validate_snapshot_case(&case(
            r#"{"newIsDict":true,"newSeq":{"kind":"number","value":6,"repr":"6","type":"int"},
                "lastSeq":{"kind":"number","value":5,"repr":"5","type":"int"},
                "newGen":200,"lastGen":100,
                "maxHeartbeatAgeSec":{"kind":"none"},"heartbeat":null,
                "now":{"kind":"number","value":300,"repr":"300","type":"int"}}"#,
        ));
        assert_eq!(ok.get("accept"), Some(&J::Bool(true)));
        let stale = validate_snapshot_case(&case(
            r#"{"newIsDict":true,"newSeq":{"kind":"number","value":5.0,"repr":"5.0","type":"float"},
                "lastSeq":{"kind":"number","value":5,"repr":"5","type":"int"},
                "newGen":null,"lastGen":null,
                "maxHeartbeatAgeSec":{"kind":"none"},"heartbeat":null,
                "now":{"kind":"number","value":0,"repr":"0","type":"int"}}"#,
        ));
        assert_eq!(
            stale.get("reason"),
            Some(&s("stale-seq 5.0 <= accepted 5"))
        );
        let hb = validate_snapshot_case(&case(
            r#"{"newIsDict":true,"newSeq":{"kind":"none"},"lastSeq":{"kind":"none"},
                "newGen":100,"lastGen":null,
                "maxHeartbeatAgeSec":{"kind":"number","value":10,"repr":"10","type":"int"},
                "heartbeat":100,
                "now":{"kind":"number","value":112.5,"repr":"112.5","type":"float"}}"#,
        ));
        // age 12.5 银行家舍入 -> 12
        assert_eq!(hb.get("reason"), Some(&s("heartbeat-stale 12s > 10s")));
    }

    #[test]
    fn quota_route_rules() {
        let r = route_evidence_case(&case(
            r#"{"mode":"route","provider":"glm","model":"m","fetchedAge":10,"maxAge":900,
                "nowEpoch":1000,
                "quota":{"providers":[{"provider":"glm","ok":true,"lanes":[
                  {"unit":{"__pnum":true,"kind":"int","value":6},"percentage":{"__pnum":true,"kind":"int","value":44},
                   "next_reset_time":"x"}]}]},
                "laneFacts":[{"resetPresent":true,"resetEpoch":2000,
                              "resetIso":"2030-01-01T00:00:00+00:00"}]}"#,
        ));
        assert_eq!(r.get("status"), Some(&s("quota_ok")));
        let low = route_evidence_case(&case(
            r#"{"mode":"route","provider":"minimax","model":"minimax/M4",
                "fetchedAge":10,"maxAge":900,"nowEpoch":1000,
                "quota":{"providers":[{"provider":"minimax","ok":true,"lanes":[
                  {"model":"general","remain_5h_pct":{"__pnum":true,"kind":"int","value":5},
                   "remain_week_pct":{"__pnum":true,"kind":"int","value":90}}]}]},
                "laneFacts":[{}]}"#,
        ));
        assert_eq!(low.get("status"), Some(&s("low_quota")));
    }
}
