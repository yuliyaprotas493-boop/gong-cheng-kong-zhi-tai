// bot_quota.rs: bot_quota.evaluate 席位判定核 (加速Rust3, 零依赖)。
//
// 生产单判定: Python 只提取事实 (registry/index/quota/truth 查找、
// route_evidence 结果、binding_problem、funding、stale_reason、
// status/problem 的 str() 事实), 每席 status 判定、routeStatus 合并、
// fallback_candidate 候选选择、alerts 生成、truth 透传 (boundProvider
// 恒 None 不升级) 唯一来源本模块; Python 原判定仅供回滚开关降级
// (非等价明标) 与矩阵对照。二进制缺失/超时/畸形时 Python 侧
// fail-closed (stale 明标 + 席位 status=unavailable), 不回落造绿。
//
// 事实值编码 (Python _encode): None/bool/str 原样, int/float 带
// __pnum 标签 (保类型与大整数 repr), list 原样递归, tuple 带
// __tuple, dict 带 __dict 键值对 (保键类型与插入序), 其余类型
// __other_type (非 JSON 类型透传不保真, 原版落盘亦失败)。
// 输出 seats/alerts 为结构 dict, 透传值保持编码由 Python 解码;
// routes 每条为 {"__route":[[键,值],...]} 保合并键序与键类型。
//
// CLI: bot-quota-check --stdin {cases:[...]} -> {ok,results:[...]}
//   result = {seats,alerts} | {keyError} | {typeError} (原 Python
//   异常口径保留); 结构畸形 exit 2 malformed。

use crate::guard_evidence::{cmp_bigint, cmp_int_float};
use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
use std::process::ExitCode;

fn get<'a>(v: &'a J, k: &str) -> Option<&'a J> {
    v.get(k)
}

fn is_tag(v: &J, tag: &str) -> bool {
    matches!(v, J::Obj(m) if m.len() == 1 && m[0].0 == tag)
}

fn dict_pairs(v: &J) -> Option<Vec<(J, J)>> {
    if !is_tag(v, "__dict") {
        return None;
    }
    match get(v, "__dict") {
        Some(J::Arr(items)) => {
            let mut out = Vec::new();
            for item in items {
                match item {
                    J::Arr(pair) if pair.len() == 2 => {
                        out.push((pair[0].clone(), pair[1].clone()))
                    }
                    _ => return None,
                }
            }
            Some(out)
        }
        _ => None,
    }
}

fn dict_get(v: &J, key: &str) -> Option<J> {
    dict_pairs(v)?
        .into_iter()
        .find(|(k, _)| matches!(k, J::Str(t) if t == key))
        .map(|(_, val)| val)
}

fn tuple_items(v: &J) -> Option<Vec<J>> {
    if !is_tag(v, "__tuple") {
        return None;
    }
    match get(v, "__tuple") {
        Some(J::Arr(items)) => Some(items.clone()),
        _ => None,
    }
}

enum Num {
    Int(String),
    Float(f64),
}

fn as_num(v: &J) -> Option<Num> {
    match v {
        J::Bool(b) => Some(Num::Int(if *b { "1".into() } else { "0".into() })),
        J::Num(n) => Some(Num::Float(*n)),
        J::Obj(_) if matches!(get(v, "__pnum"), Some(J::Bool(true))) => {
            match get(v, "kind") {
                Some(J::Str(k)) if k == "int" => match get(v, "repr") {
                    Some(J::Str(r)) if !r.is_empty() => Some(Num::Int(r.clone())),
                    _ => match get(v, "value") {
                        Some(J::Num(n)) => Some(Num::Float(*n)),
                        _ => None,
                    },
                },
                Some(J::Str(k)) if k == "float" => {
                    let f = match get(v, "special") {
                        Some(J::Str(t)) if t == "inf" => f64::INFINITY,
                        Some(J::Str(t)) if t == "-inf" => f64::NEG_INFINITY,
                        Some(J::Str(t)) if t == "nan" => f64::NAN,
                        _ => match get(v, "value") {
                            Some(J::Num(n)) => *n,
                            _ => return None,
                        },
                    };
                    Some(Num::Float(f))
                }
                _ => None,
            }
        }
        _ => None,
    }
}

fn truthy(v: &J) -> bool {
    match v {
        J::Null => false,
        J::Bool(b) => *b,
        J::Num(n) => *n != 0.0,
        J::Str(t) => !t.is_empty(),
        J::Arr(a) => !a.is_empty(),
        J::Obj(_) => {
            if let Some(pairs) = dict_pairs(v) {
                return !pairs.is_empty();
            }
            if let Some(items) = tuple_items(v) {
                return !items.is_empty();
            }
            match as_num(v) {
                Some(Num::Int(r)) => cmp_bigint(&r, "0") != Ordering::Equal,
                Some(Num::Float(f)) => f != 0.0,
                None => true,
            }
        }
    }
}

fn num_eq(a: &Num, b: &Num) -> bool {
    match (a, b) {
        (Num::Int(x), Num::Int(y)) => cmp_bigint(x, y) == Ordering::Equal,
        (Num::Int(x), Num::Float(f)) => {
            cmp_int_float(x, *f) == Some(Ordering::Equal)
        }
        (Num::Float(f), Num::Int(y)) => {
            cmp_int_float(y, *f) == Some(Ordering::Equal)
        }
        (Num::Float(x), Num::Float(y)) => x == y,
    }
}

// Python == 的编码子集: bool 与 1/0.0 相等, tuple 与 list 不等,
// dict 按键值对无序相等, nan 与一切不等。
fn eq(a: &J, b: &J) -> bool {
    if let (Some(x), Some(y)) = (as_num(a), as_num(b)) {
        return num_eq(&x, &y);
    }
    match (a, b) {
        (J::Null, J::Null) => true,
        (J::Str(x), J::Str(y)) => x == y,
        (J::Arr(x), J::Arr(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| eq(p, q))
        }
        _ => {
            if let (Some(x), Some(y)) = (tuple_items(a), tuple_items(b)) {
                return x.len() == y.len()
                    && x.iter().zip(&y).all(|(p, q)| eq(p, q));
            }
            if let (Some(x), Some(y)) = (dict_pairs(a), dict_pairs(b)) {
                return x.len() == y.len()
                    && x.iter().all(|(k, v)| {
                        y.iter()
                            .find(|(k2, _)| eq(k, k2))
                            .is_some_and(|(_, v2)| eq(v, v2))
                    });
            }
            if is_tag(a, "__other_type") && is_tag(b, "__other_type") {
                return get(a, "__other_type") == get(b, "__other_type");
            }
            false
        }
    }
}

fn type_name(v: &J) -> String {
    match v {
        J::Null => "NoneType".into(),
        J::Bool(_) => "bool".into(),
        J::Num(_) => "float".into(),
        J::Str(_) => "str".into(),
        J::Arr(_) => "list".into(),
        J::Obj(_) => {
            if dict_pairs(v).is_some() {
                "dict".into()
            } else if tuple_items(v).is_some() {
                "tuple".into()
            } else if is_tag(v, "__other_type") {
                match get(v, "__other_type") {
                    Some(J::Str(t)) => t.clone(),
                    _ => "object".into(),
                }
            } else {
                match as_num(v) {
                    Some(Num::Int(_)) => "int".into(),
                    _ => "float".into(),
                }
            }
        }
    }
}

// status/problem 的 str() 事实由 Python 提取; 缺失时 (直调 CLI)
// 按编码值近似渲染, 生产路径不走这里。
fn render(v: &J, fact: Option<&J>) -> String {
    if let Some(J::Str(t)) = fact {
        return t.clone();
    }
    match v {
        J::Str(t) => t.clone(),
        J::Null => "None".into(),
        J::Bool(b) => if *b { "True" } else { "False" }.into(),
        _ => match as_num(v) {
            Some(Num::Int(r)) => r,
            Some(Num::Float(f)) => {
                if f.is_nan() {
                    "nan".into()
                } else if f.is_infinite() {
                    if f > 0.0 { "inf" } else { "-inf" }.into()
                } else {
                    format!("{f}")
                }
            }
            None => type_name(v),
        },
    }
}

struct Route {
    provider: J,
    route_status: J,
    status: Option<J>,
    status_str: String,
    week: Option<J>,
    merged: Vec<(J, J)>,
}

fn merge_into(pairs: &mut Vec<(J, J)>, key: J, value: J) {
    // Python dict 赋值: 已有键换值保位置, 新键追加。
    if let Some(slot) = pairs.iter_mut().find(|(k, _)| eq(k, &key)) {
        slot.1 = value;
    } else {
        pairs.push((key, value));
    }
}

fn key_error(key: &str) -> J {
    obj(vec![("keyError", s(key))])
}

pub fn bot_quota_case(case: &J) -> Result<J, String> {
    let stale_reason = get(case, "staleReason")
        .ok_or("staleReason 缺失")?
        .clone();
    let stale = truthy(&stale_reason);
    let seat_facts = match get(case, "seats") {
        Some(J::Arr(items)) => items.clone(),
        _ => return Err("seats 须为数组".into()),
    };
    let mut seats: Vec<J> = Vec::new();
    let mut alerts: Vec<J> = Vec::new();
    for seat_fact in &seat_facts {
        if !matches!(seat_fact, J::Obj(_)) {
            return Err("seat 须为对象".into());
        }
        let route_facts = match get(seat_fact, "routes") {
            Some(J::Arr(items)) => items.clone(),
            _ => return Err("routes 须为数组".into()),
        };
        let mut routes: Vec<Route> = Vec::new();
        for rf in &route_facts {
            if !matches!(rf, J::Obj(_)) {
                return Err("route 须为对象".into());
            }
            let provider = get(rf, "provider").cloned().unwrap_or(J::Null);
            let evidence_raw = get(rf, "evidence").cloned().unwrap_or(J::Null);
            // stale 时证据整体替换为 stale 形状 (原判定同口径)。
            let evidence = if stale {
                obj(vec![(
                    "__dict",
                    J::Arr(vec![
                        J::Arr(vec![s("status"), s("stale")]),
                        J::Arr(vec![s("weekRemainPct"), J::Null]),
                        J::Arr(vec![s("limitingRemainPct"), J::Null]),
                        J::Arr(vec![s("windows"), J::Arr(vec![])]),
                    ]),
                )])
            } else {
                evidence_raw
            };
            let Some(evidence_pairs) = dict_pairs(&evidence) else {
                return Ok(obj(vec![(
                    "typeError",
                    s(&format!(
                        "'{}' object is not a mapping",
                        type_name(&evidence)
                    )),
                )]));
            };
            let problem = get(rf, "problem").cloned().unwrap_or(J::Null);
            let funding = get(rf, "funding").cloned().unwrap_or(J::Null);
            let route_status = if truthy(&problem) {
                problem.clone()
            } else if eq(&funding, &s("metered")) {
                s("metered_disabled")
            } else {
                s("configured")
            };
            let mut merged: Vec<(J, J)> = Vec::new();
            merge_into(&mut merged, s("provider"), provider.clone());
            merge_into(
                &mut merged,
                s("platform"),
                get(rf, "platform").cloned().unwrap_or(J::Null),
            );
            merge_into(
                &mut merged,
                s("model"),
                get(rf, "model").cloned().unwrap_or(J::Null),
            );
            for (k, v) in evidence_pairs {
                merge_into(&mut merged, k, v);
            }
            merge_into(&mut merged, s("routeStatus"), route_status.clone());
            let merged_get = |key: &str| -> Option<J> {
                merged
                    .iter()
                    .find(|(k, _)| matches!(k, J::Str(t) if t == key))
                    .map(|(_, v)| v.clone())
            };
            let status = merged_get("status");
            let status_str = match &status {
                Some(v) => render(v, get(rf, "statusStr")),
                None => String::new(),
            };
            routes.push(Route {
                provider: merged_get("provider").unwrap_or(J::Null),
                route_status,
                status,
                status_str,
                week: merged_get("weekRemainPct"),
                merged,
            });
        }
        let primary = routes.first();
        let (mut status, mut status_str) = if stale {
            (s("stale"), "stale".to_string())
        } else if let Some(p) = primary {
            match &p.status {
                Some(v) => (v.clone(), p.status_str.clone()),
                None => return Ok(key_error("status")),
            }
        } else {
            (s("unbound"), "unbound".to_string())
        };
        if let Some(p) = primary {
            if !stale && !eq(&p.route_status, &s("configured")) {
                status_str = if matches!(p.route_status, J::Str(_)) {
                    render(&p.route_status, None)
                } else {
                    render(
                        &p.route_status,
                        route_facts.first().and_then(|rf| get(rf, "problemStr")),
                    )
                };
                status = p.route_status.clone();
            }
        }
        let week = match primary {
            Some(p) => match &p.week {
                Some(v) => v.clone(),
                None => return Ok(key_error("weekRemainPct")),
            },
            None => J::Null,
        };
        let mut row: Vec<(String, J)> = vec![
            (
                "seatId".into(),
                get(seat_fact, "seatId").cloned().unwrap_or(J::Null),
            ),
            (
                "seat".into(),
                get(seat_fact, "seat").cloned().unwrap_or(J::Null),
            ),
            (
                "configuredProvider".into(),
                primary.map(|p| p.provider.clone()).unwrap_or(J::Null),
            ),
            ("boundProvider".into(), J::Null),
            (
                "candidates".into(),
                J::Arr(
                    routes
                        .iter()
                        .filter(|r| truthy(&r.provider))
                        .map(|r| r.provider.clone())
                        .collect(),
                ),
            ),
            ("weekRemainPct".into(), week),
            ("status".into(), status.clone()),
            (
                "routes".into(),
                J::Arr(
                    routes
                        .iter()
                        .map(|r| {
                            obj(vec![(
                                "__route",
                                J::Arr(
                                    r.merged
                                        .iter()
                                        .map(|(k, v)| {
                                            J::Arr(vec![k.clone(), v.clone()])
                                        })
                                        .collect(),
                                ),
                            )])
                        })
                        .collect(),
                ),
            ),
        ];
        // truth 透传不升级: 只抄三字段, boundProvider 恒 None。
        match get(seat_fact, "truth") {
            Some(J::Null) | None => {}
            Some(truth) => {
                if dict_pairs(truth).is_none() {
                    return Err("truth 须为对象或 null".into());
                }
                for (src, dst) in [
                    ("truthChannel", "truthChannel"),
                    ("verificationStatus", "truthVerificationStatus"),
                    ("routeState", "truthRouteState"),
                ] {
                    match dict_get(truth, src) {
                        Some(v) => row.push((dst.into(), v)),
                        None => return Ok(key_error(src)),
                    }
                }
            }
        }
        if !stale
            && primary.is_some()
            && !eq(&status, &s("quota_ok"))
            && !eq(&status, &s("quota_unmapped"))
        {
            // 外审修复5: is_some 守卫已保证 Some; map+unwrap_or 去 panic 路径
            let primary_provider = primary.map(|p| p.provider.clone()).unwrap_or(J::Null);
            let mut nxt: Option<&Route> = None;
            for r in routes.iter().skip(1) {
                let Some(r_status) = &r.status else {
                    return Ok(key_error("status"));
                };
                if eq(r_status, &s("quota_ok"))
                    && eq(&r.route_status, &s("configured"))
                    && !eq(&r.provider, &primary_provider)
                {
                    nxt = Some(r);
                    break;
                }
            }
            let mut row_status = status.clone();
            if let Some(n) = nxt {
                row.push(("recommendedProvider".into(), n.provider.clone()));
                row_status = s("fallback_candidate");
                if let Some(slot) =
                    row.iter_mut().find(|(k, _)| k == "status")
                {
                    slot.1 = row_status.clone();
                }
            }
            alerts.push(obj(vec![
                (
                    "seat",
                    get(seat_fact, "seat").cloned().unwrap_or(J::Null),
                ),
                ("from", primary_provider),
                (
                    "to",
                    nxt.map(|n| n.provider.clone()).unwrap_or(J::Null),
                ),
                (
                    "reason",
                    s(&format!(
                        "主通道额度状态：{}；{}",
                        status_str,
                        if nxt.is_some() {
                            "已发现额度候选，待核验确认，尚未换绑"
                        } else {
                            "无已核实额度候选，需核对"
                        }
                    )),
                ),
                ("status", row_status),
            ]));
        }
        seats.push(J::Obj(row));
    }
    Ok(obj(vec![
        ("seats", J::Arr(seats)),
        ("alerts", J::Arr(alerts)),
    ]))
}

pub fn bot_quota_check_stdin_cli() -> ExitCode {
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
        match bot_quota_case(case) {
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

    fn case(text: &str) -> J {
        parse(text).unwrap()
    }

    fn ev(status: &str, week: &str) -> String {
        format!(
            r#"{{"__dict":[["status","{status}"],["weekRemainPct",{week}],
               ["limitingRemainPct",{week}],["windows",[]]]}}"#
        )
    }

    #[test]
    fn fallback_skips_same_provider_and_alert_text() {
        let text = format!(
            r#"{{"staleReason":null,"seats":[{{"seatId":"a","seat":"甲","truth":null,
              "routes":[
                {{"provider":"glm","platform":"p","model":"m","problem":null,
                  "funding":"subscription","evidence":{}}},
                {{"provider":"glm","platform":"p","model":"m2","problem":null,
                  "funding":"subscription","evidence":{}}},
                {{"provider":"minimax","platform":"p","model":"m3","problem":null,
                  "funding":"subscription","evidence":{}}}]}}]}}"#,
            ev("low_quota", "5"),
            ev("quota_ok", "90"),
            ev("quota_ok", "80")
        );
        let r = bot_quota_case(&case(&text)).unwrap();
        let seats = match r.get("seats") {
            Some(J::Arr(items)) => items.clone(),
            _ => panic!("seats"),
        };
        assert_eq!(seats[0].get("status"), Some(&s("fallback_candidate")));
        assert_eq!(seats[0].get("recommendedProvider"), Some(&s("minimax")));
        assert_eq!(seats[0].get("boundProvider"), Some(&J::Null));
        let alerts = match r.get("alerts") {
            Some(J::Arr(items)) => items.clone(),
            _ => panic!("alerts"),
        };
        assert_eq!(alerts.len(), 1);
        assert_eq!(
            alerts[0].get("reason"),
            Some(&s("主通道额度状态：low_quota；已发现额度候选，待核验确认，尚未换绑"))
        );
    }

    #[test]
    fn stale_unbound_metered_and_unmapped() {
        // stale: 证据整体替换, 无 alert
        let text = format!(
            r#"{{"staleReason":"quota_stale_or_invalid_time","seats":[
              {{"seatId":"a","seat":"甲","truth":null,"routes":[
                {{"provider":"glm","platform":"p","model":"m","problem":null,
                  "funding":"metered","evidence":{}}}]}},
              {{"seatId":"b","seat":"乙","truth":null,"routes":[]}}]}}"#,
            ev("quota_ok", "90")
        );
        let r = bot_quota_case(&case(&text)).unwrap();
        let seats = match r.get("seats") {
            Some(J::Arr(items)) => items.clone(),
            _ => panic!("seats"),
        };
        assert_eq!(seats[0].get("status"), Some(&s("stale")));
        assert_eq!(seats[0].get("weekRemainPct"), Some(&J::Null));
        assert_eq!(seats[1].get("status"), Some(&s("stale")));
        assert_eq!(r.get("alerts"), Some(&J::Arr(vec![])));
        // metered_disabled 覆盖 quota_ok 并出 alert; quota_unmapped 不出
        let text = format!(
            r#"{{"staleReason":null,"seats":[
              {{"seatId":"a","seat":"甲","truth":null,"routes":[
                {{"provider":"glm","platform":"p","model":"m","problem":null,
                  "funding":"metered","evidence":{}}}]}},
              {{"seatId":"b","seat":"乙","truth":null,"routes":[
                {{"provider":null,"platform":"p","model":"m","problem":null,
                  "funding":null,"evidence":{}}}]}},
              {{"seatId":"c","seat":"丙","truth":null,"routes":[]}}]}}"#,
            ev("quota_ok", "90"),
            ev("quota_unmapped", "null")
        );
        let r = bot_quota_case(&case(&text)).unwrap();
        let seats = match r.get("seats") {
            Some(J::Arr(items)) => items.clone(),
            _ => panic!("seats"),
        };
        assert_eq!(seats[0].get("status"), Some(&s("metered_disabled")));
        assert_eq!(seats[1].get("status"), Some(&s("quota_unmapped")));
        assert_eq!(seats[2].get("status"), Some(&s("unbound")));
        let alerts = match r.get("alerts") {
            Some(J::Arr(items)) => items.clone(),
            _ => panic!("alerts"),
        };
        assert_eq!(alerts.len(), 1);
        assert_eq!(
            alerts[0].get("reason"),
            Some(&s("主通道额度状态：metered_disabled；无已核实额度候选，需核对"))
        );
    }

    #[test]
    fn truth_passthrough_never_upgrades_bound() {
        let text = r#"{"staleReason":null,"seats":[{"seatId":"a","seat":"甲",
          "truth":{"__dict":[["orgSeatId","a"],["truthChannel","glm"],
            ["verificationStatus","verified"],["routeState","bound"]]},
          "routes":[]}]}"#;
        let r = bot_quota_case(&case(text)).unwrap();
        let seats = match r.get("seats") {
            Some(J::Arr(items)) => items.clone(),
            _ => panic!("seats"),
        };
        assert_eq!(seats[0].get("status"), Some(&s("unbound")));
        assert_eq!(seats[0].get("boundProvider"), Some(&J::Null));
        assert_eq!(seats[0].get("truthChannel"), Some(&s("glm")));
        // truth 缺字段保留 KeyError 口径
        let text = r#"{"staleReason":null,"seats":[{"seatId":"a","seat":"甲",
          "truth":{"__dict":[["truthChannel","glm"]]},"routes":[]}]}"#;
        let r = bot_quota_case(&case(text)).unwrap();
        assert_eq!(r.get("keyError"), Some(&s("verificationStatus")));
    }
}
