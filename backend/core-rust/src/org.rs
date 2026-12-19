// org.rs —— organization 席位/绑定纯判定自 Python 迁入 Rust 单判定
// （加速Rust13-A，工部施工；GLM 周额度 0% 明标降级零调用）。
// 范围：validate_bindings / permits / select_binding / reconcile 四件
// 判定，唯一来源本文件 console-core org-check --stdin。落盘/锁/备份
// （load_or_initialize、backup_before_upgrade）与 public_roster 组装
// 留 Python（backend/collector/organization.py 薄壳只提取事实、保类型
// enc 编码、按 plan 组装结果）；原判定留 _*_python 作回滚与矩阵
// oracle。回滚 ORG_RUST_CHECK=0 纯 Python 降级非等价明标；二进制
// 缺失/超时/畸形 Python 侧 fail-closed（validate/reconcile 抛
// ValueError unavailable、permits False、select_binding None，不回落
// 造绿）。stdin 只收 opaque sourceId/platform/model/effort 与席位
// 档案字段，不收 secret/凭据（bindings 键集恰五项、额外键如 apiKey
// 按原判定拒绝）；子进程 env 仅 PATH 由 Python 侧守。
// 输入为保类型编码 enc（同 goal_contract/issue_event 口径，另加
// __set/__frozenset）：dict 带 __dict 键值对、int/float 带 __pnum
// 标签（bool 不算 int、float 1.0 不算 int、大整数保 repr）、tuple
// 带 __tuple、其余类型 __other_type。
// Python 语义逐项对齐：_string 的 str.strip 空白集（py_is_space，
// 含 \x1c-\x1f）、bool/int/float 跨类型相等（py_eq，nan 不等一切、
// True==1、1.0==1）、set/dict 成员先查可哈希（unhashable TypeError
// 文案逐字）、str 成员为子串、不可迭代 TypeError 文案逐字、
// select_binding 短路序与原实现逐条一致（status 不合格不评估
// blocked_pools 成员、capabilities 集合只在前项全过后构造）、
// reconcile 逐席序与错误文案逐字、version 用 == 判定（True/1.0
// 同原实现放行）。
// 已知编码残余（同既有判定核）：__other_type 值不保真（相等恒
// False、真值恒 True、迭代恒 TypeError；生成器/bytes 等非 JSON 域
// 输入不受影响，生产输入为 JSON 域）、子类实例与基类不可区分、
// 孤立代理字符经 JSON 往返不可保真（Python 侧编码层收敛
// fail-closed）。

use crate::guard_evidence::{cmp_bigint, cmp_int_float};
use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
use std::process::ExitCode;

// 席位表与 Python organization.GROUPS/SEATS 同源同序（14 席）；
// 改席位须两处同改并重跑 scripts/matrix-org.py 全量。
const SEATS: &[(&str, &str, &[&str])] = &[
    ("muse.1", "Muse", &["strategy", "delegate", "coordinate"]),
    ("prince.1", "太子", &["communicate", "triage"]),
    ("zhongshu.1", "中书", &["plan", "decompose"]),
    ("zhongshu.2", "中书", &["plan", "decompose"]),
    ("menxia.1", "门下", &["review", "reject"]),
    ("shangshu.1", "尚书", &["dispatch", "patrol", "coordinate"]),
    ("li_personnel.1", "吏部", &["roster", "skills"]),
    ("hu.1", "户部", &["budget", "quota"]),
    ("li_ritual.1", "礼部", &["document", "communicate"]),
    ("bing.1", "兵部", &["implement", "research"]),
    ("bing.2", "兵部", &["implement", "research"]),
    ("xing.1", "刑部", &["verify", "compliance", "risk_report"]),
    ("gong.1", "工部", &["implement", "build", "deploy", "operations_report"]),
    ("gong.2", "工部", &["implement", "build", "deploy", "operations_report"]),
];

const BINDING_KEYS: &[&str] = &["sourceId", "platform", "model", "minEffort", "maxEffort"];

#[derive(Debug, Clone)]
pub(crate) enum V {
    Null,
    Bool(bool),
    Int(String),
    Float(f64),
    Str(String),
    Arr(Vec<V>),
    Tuple(Vec<V>),
    Set(Vec<V>),
    Frozenset(Vec<V>),
    Dict(Vec<(V, V)>),
    Other(String),
}

#[derive(Debug)]
pub(crate) struct Exc {
    pub(crate) ty: &'static str,
    pub(crate) msg: String,
}

pub(crate) fn value_err(msg: &str) -> Exc {
    Exc { ty: "ValueError", msg: msg.to_string() }
}
pub(crate) fn type_err(msg: String) -> Exc {
    Exc { ty: "TypeError", msg }
}

pub(crate) fn type_name(v: &V) -> &str {
    match v {
        V::Null => "NoneType",
        V::Bool(_) => "bool",
        V::Int(_) => "int",
        V::Float(_) => "float",
        V::Str(_) => "str",
        V::Arr(_) => "list",
        V::Tuple(_) => "tuple",
        V::Set(_) => "set",
        V::Frozenset(_) => "frozenset",
        V::Dict(_) => "dict",
        V::Other(n) => n,
    }
}

// ---- enc 解码（畸形编码返回 Err，CLI 层 exit 2） ----
fn valid_int_repr(r: &str) -> bool {
    let digits = r.strip_prefix('-').unwrap_or(r);
    !digits.is_empty()
        && digits.bytes().all(|b| b.is_ascii_digit())
        && (digits == "0" || !digits.starts_with('0'))
        && r != "-0"
}

fn tag_arr<'a>(v: &'a J, tag: &str) -> Option<&'a Vec<J>> {
    match v.get(tag) {
        Some(J::Arr(items)) => Some(items),
        _ => None,
    }
}

pub(crate) fn decode(v: &J, depth: usize) -> Result<V, String> {
    if depth > 512 {
        return Err("编码嵌套过深".into());
    }
    match v {
        J::Null => Ok(V::Null),
        J::Bool(b) => Ok(V::Bool(*b)),
        J::Str(t) => Ok(V::Str(t.clone())),
        J::Arr(items) => Ok(V::Arr(
            items.iter().map(|x| decode(x, depth + 1)).collect::<Result<_, _>>()?,
        )),
        J::Num(_) => Err("裸数字非 enc 编码".into()),
        J::Obj(_) => {
            if matches!(v.get("__pnum"), Some(J::Bool(true))) {
                return match v.get("kind") {
                    Some(J::Str(k)) if k == "int" => match v.get("repr") {
                        Some(J::Str(r)) if valid_int_repr(r) => Ok(V::Int(r.clone())),
                        _ => Err("__pnum int repr 畸形".into()),
                    },
                    Some(J::Str(k)) if k == "float" => {
                        let f = match v.get("special") {
                            Some(J::Str(t)) if t == "inf" => f64::INFINITY,
                            Some(J::Str(t)) if t == "-inf" => f64::NEG_INFINITY,
                            Some(J::Str(t)) if t == "nan" => f64::NAN,
                            Some(_) => return Err("__pnum float special 畸形".into()),
                            None => match v.get("value") {
                                Some(J::Num(n)) => *n,
                                _ => return Err("__pnum float value 畸形".into()),
                            },
                        };
                        Ok(V::Float(f))
                    }
                    _ => Err("__pnum kind 畸形".into()),
                };
            }
            if let Some(items) = tag_arr(v, "__tuple") {
                return Ok(V::Tuple(
                    items.iter().map(|x| decode(x, depth + 1)).collect::<Result<_, _>>()?,
                ));
            }
            if let Some(items) = tag_arr(v, "__set") {
                return Ok(V::Set(
                    items.iter().map(|x| decode(x, depth + 1)).collect::<Result<_, _>>()?,
                ));
            }
            if let Some(items) = tag_arr(v, "__frozenset") {
                return Ok(V::Frozenset(
                    items.iter().map(|x| decode(x, depth + 1)).collect::<Result<_, _>>()?,
                ));
            }
            if let Some(items) = tag_arr(v, "__dict") {
                let mut pairs = Vec::with_capacity(items.len());
                for item in items {
                    match item {
                        J::Arr(kv) if kv.len() == 2 => pairs.push((
                            decode(&kv[0], depth + 1)?,
                            decode(&kv[1], depth + 1)?,
                        )),
                        _ => return Err("__dict 条目须为 [key, value]".into()),
                    }
                }
                return Ok(V::Dict(pairs));
            }
            if let Some(J::Str(name)) = v.get("__other_type") {
                return Ok(V::Other(name.clone()));
            }
            Err("未知 enc 对象".into())
        }
    }
}

// ---- Python 语义原语 ----
fn num_repr(v: &V) -> Option<String> {
    match v {
        V::Bool(b) => Some(if *b { "1".into() } else { "0".into() }),
        V::Int(r) => Some(r.clone()),
        _ => None,
    }
}

pub(crate) fn py_eq(a: &V, b: &V) -> bool {
    // 数值跨类型相等（bool/int/float，nan 不等一切）
    let a_num = matches!(a, V::Bool(_) | V::Int(_) | V::Float(_));
    let b_num = matches!(b, V::Bool(_) | V::Int(_) | V::Float(_));
    if a_num || b_num {
        if !(a_num && b_num) {
            return false;
        }
        return match (num_repr(a), num_repr(b)) {
            (Some(x), Some(y)) => cmp_bigint(&x, &y) == Ordering::Equal,
            (Some(x), None) => match b {
                V::Float(f) => cmp_int_float(&x, *f) == Some(Ordering::Equal),
                _ => false,
            },
            (None, Some(y)) => match a {
                V::Float(f) => cmp_int_float(&y, *f) == Some(Ordering::Equal),
                _ => false,
            },
            (None, None) => match (a, b) {
                (V::Float(x), V::Float(y)) => x == y,
                _ => false,
            },
        };
    }
    match (a, b) {
        (V::Null, V::Null) => true,
        (V::Str(x), V::Str(y)) => x == y,
        (V::Arr(x), V::Arr(y)) | (V::Tuple(x), V::Tuple(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| py_eq(p, q))
        }
        (V::Dict(x), V::Dict(y)) => {
            x.len() == y.len()
                && x.iter().all(|(k, v)| {
                    y.iter()
                        .find(|(k2, _)| py_eq(k, k2))
                        .is_some_and(|(_, v2)| py_eq(v, v2))
                })
        }
        (V::Set(x), V::Set(y))
        | (V::Set(x), V::Frozenset(y))
        | (V::Frozenset(x), V::Set(y))
        | (V::Frozenset(x), V::Frozenset(y)) => {
            dedup_len(x) == dedup_len(y)
                && x.iter().all(|p| y.iter().any(|q| py_eq(p, q)))
        }
        _ => false,
    }
}

fn dedup_len(items: &[V]) -> usize {
    let mut seen: Vec<&V> = Vec::new();
    for item in items {
        if !seen.iter().any(|s| py_eq(s, item)) {
            seen.push(item);
        }
    }
    seen.len()
}

pub(crate) fn truthy(v: &V) -> bool {
    match v {
        V::Null => false,
        V::Bool(b) => *b,
        V::Int(r) => r != "0",
        V::Float(f) => *f != 0.0,
        V::Str(t) => !t.is_empty(),
        V::Arr(x) | V::Tuple(x) | V::Set(x) | V::Frozenset(x) => !x.is_empty(),
        V::Dict(p) => !p.is_empty(),
        V::Other(_) => true,
    }
}

fn py_is_space(c: char) -> bool {
    // Python str.strip 空白集（str.isspace，含 \x1c-\x1f 与 \x85）
    matches!(c,
        '\t' | '\n' | '\u{b}' | '\u{c}' | '\r' | ' ' | '\u{1c}' | '\u{1d}'
        | '\u{1e}' | '\u{1f}' | '\u{85}' | '\u{a0}' | '\u{1680}'
        | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{202f}'
        | '\u{205f}' | '\u{3000}')
}

fn is_string(v: &V) -> bool {
    // organization._string: isinstance str 且 strip 非空
    matches!(v, V::Str(t) if t.chars().any(|c| !py_is_space(c)))
}

pub(crate) fn hashable(v: &V) -> Result<(), Exc> {
    match v {
        V::Arr(_) | V::Dict(_) | V::Set(_) => {
            Err(type_err(format!("unhashable type: '{}'", type_name(v))))
        }
        V::Tuple(items) | V::Frozenset(items) => {
            for item in items {
                hashable(item)?;
            }
            Ok(())
        }
        _ => Ok(()),
    }
}

/// Python `item in container`；不可迭代/子串类型错抛 TypeError 逐字。
pub(crate) fn contains(container: &V, item: &V) -> Result<bool, Exc> {
    match container {
        V::Arr(items) | V::Tuple(items) => Ok(items.iter().any(|x| py_eq(x, item))),
        V::Set(items) | V::Frozenset(items) => {
            hashable(item)?;
            Ok(items.iter().any(|x| py_eq(x, item)))
        }
        V::Dict(pairs) => {
            hashable(item)?;
            Ok(pairs.iter().any(|(k, _)| py_eq(k, item)))
        }
        V::Str(hay) => match item {
            V::Str(needle) => Ok(hay.contains(needle.as_str())),
            other => Err(type_err(format!(
                "'in <string>' requires string as left operand, not {}",
                type_name(other)
            ))),
        },
        other => Err(type_err(format!(
            "argument of type '{}' is not iterable",
            type_name(other)
        ))),
    }
}

/// Python 迭代展开：list/tuple/set/frozenset 元素、str 字符、dict 键。
fn iterate(v: &V) -> Result<Vec<V>, Exc> {
    match v {
        V::Arr(items) | V::Tuple(items) | V::Set(items) | V::Frozenset(items) => {
            Ok(items.clone())
        }
        V::Str(t) => Ok(t.chars().map(|c| V::Str(c.to_string())).collect()),
        V::Dict(pairs) => Ok(pairs.iter().map(|(k, _)| k.clone()).collect()),
        other => Err(type_err(format!(
            "'{}' object is not iterable",
            type_name(other)
        ))),
    }
}

/// Python set(v)：先迭代、逐元素查可哈希，返回去重元素表。
fn to_set(v: &V) -> Result<Vec<V>, Exc> {
    let items = iterate(v)?;
    let mut out: Vec<V> = Vec::new();
    for item in items {
        hashable(&item)?;
        if !out.iter().any(|x| py_eq(x, &item)) {
            out.push(item);
        }
    }
    Ok(out)
}

pub(crate) fn dict_get<'a>(v: &'a V, key: &str) -> Option<&'a V> {
    match v {
        V::Dict(pairs) => pairs
            .iter()
            .find(|(k, _)| matches!(k, V::Str(t) if t == key))
            .map(|(_, val)| val),
        _ => None,
    }
}

/// m.get(k)：非 dict 抛 AttributeError 逐字（同 Python）。
fn get_attr<'a>(v: &'a V, key: &str) -> Result<Option<&'a V>, Exc> {
    match v {
        V::Dict(_) => Ok(dict_get(v, key)),
        other => Err(Exc {
            ty: "AttributeError",
            msg: format!("'{}' object has no attribute 'get'", type_name(other)),
        }),
    }
}

// ---- 四件判定 ----
pub(crate) fn validate_bindings(bindings: &V) -> Result<(), Exc> {
    let V::Arr(items) = bindings else {
        return Err(value_err("bindings must be a list"));
    };
    let mut seen: Vec<(String, String, String)> = Vec::new();
    for b in items {
        let valid_shape = match b {
            V::Dict(pairs) => {
                pairs.len() == BINDING_KEYS.len()
                    && BINDING_KEYS
                        .iter()
                        .all(|k| dict_get(b, k).is_some_and(is_string))
            }
            _ => false,
        };
        if !valid_shape {
            return Err(value_err(
                "invalid binding: source/platform/model/effort bounds required",
            ));
        }
        let field = |k: &str| match dict_get(b, k) {
            Some(V::Str(t)) => t.clone(),
            _ => String::new(),
        };
        let identity = (field("sourceId"), field("platform"), field("model"));
        if seen.contains(&identity) {
            return Err(value_err("duplicate model route"));
        }
        seen.push(identity);
    }
    Ok(())
}

fn permits(seat: &V, action: &V, author: &V) -> Result<bool, Exc> {
    // seat_id not in SEATS：dict 成员先查可哈希
    hashable(seat)?;
    let seat_entry = match seat {
        V::Str(t) => SEATS.iter().find(|(id, _, _)| id == t),
        _ => None,
    };
    let Some((seat_id, _, actions)) = seat_entry else {
        return Ok(false);
    };
    if !actions.iter().any(|a| py_eq(&V::Str(a.to_string()), action)) {
        return Ok(false);
    }
    if matches!(action, V::Str(t) if ["review", "reject", "verify", "compliance"].contains(&t.as_str()))
    {
        return Ok(truthy(author) && !py_eq(author, &V::Str(seat_id.to_string())));
    }
    Ok(true)
}

fn select_binding(
    bindings: &V,
    inventory: &V,
    blocked_pools: &V,
    required: &V,
    allow_paid: &V,
) -> Result<J, Exc> {
    validate_bindings(bindings)?;
    // 外审修复5: validate_bindings 已保证 list; 万一到达按其同一 ValueError fail-closed
    let V::Arr(binding_items) = bindings else {
        return Err(value_err("bindings must be a list"));
    };
    for (index, binding) in binding_items.iter().enumerate() {
        // matches = [m for m in inventory if all(m.get(k) == binding[k])]
        let mut matches: Vec<V> = Vec::new();
        for m in iterate(inventory)? {
            let mut all_eq = true;
            for k in ["sourceId", "platform", "model"] {
                let got = get_attr(&m, k)?;
                let want = dict_get(binding, k);
                let eq = match (got, want) {
                    (Some(g), Some(w)) => py_eq(g, w),
                    (None, Some(w)) => py_eq(&V::Null, w),
                    _ => false,
                };
                if !eq {
                    all_eq = false;
                    break;
                }
            }
            if all_eq {
                matches.push(m);
            }
        }
        if matches.len() != 1 {
            continue;
        }
        let m = &matches[0];
        // 短路序与原实现逐条一致
        let status_ok = matches!(dict_get(m, "status"), Some(V::Str(t)) if t == "ready");
        if !status_ok {
            continue;
        }
        let pool = dict_get(m, "quotaPool").cloned().unwrap_or(V::Null);
        if !is_string(&pool) {
            continue;
        }
        if contains(blocked_pools, &pool)? {
            continue;
        }
        let paid = dict_get(m, "paid").cloned().unwrap_or(V::Null);
        if !py_eq(&paid, &V::Bool(true)) && !py_eq(&paid, &V::Bool(false)) {
            continue;
        }
        if truthy(&paid) && !truthy(allow_paid) {
            continue;
        }
        let required_set = to_set(required)?;
        let capabilities = dict_get(m, "capabilities").cloned().unwrap_or(V::Null);
        let capabilities = if truthy(&capabilities) {
            capabilities
        } else {
            V::Arr(vec![])
        };
        let capabilities_set = to_set(&capabilities)?;
        if !required_set
            .iter()
            .all(|r| capabilities_set.iter().any(|c| py_eq(c, r)))
        {
            continue;
        }
        let levels = dict_get(m, "effortLevels").cloned().unwrap_or(V::Null);
        let V::Arr(level_items) = &levels else {
            continue;
        };
        if !level_items.iter().all(is_string) || dedup_len(level_items) != level_items.len() {
            continue;
        }
        let min = dict_get(binding, "minEffort").cloned().unwrap_or(V::Null);
        let max = dict_get(binding, "maxEffort").cloned().unwrap_or(V::Null);
        let lo = level_items.iter().position(|x| py_eq(x, &min));
        let hi = level_items.iter().position(|x| py_eq(x, &max));
        let (Some(lo), Some(hi)) = (lo, hi) else {
            continue;
        };
        if lo <= hi {
            let pool_text = match &pool {
                V::Str(t) => t.clone(),
                _ => String::new(),
            };
            let allowed: Vec<J> = level_items[lo..=hi]
                .iter()
                .map(|x| match x {
                    V::Str(t) => s(t),
                    _ => J::Null,
                })
                .collect();
            return Ok(obj(vec![
                ("index", J::Num(index as f64)),
                ("quotaPool", s(&pool_text)),
                ("allowedEfforts", J::Arr(allowed)),
            ]));
        }
    }
    Ok(J::Null)
}

fn reconcile(raw: &V) -> Result<J, Exc> {
    let version_ok = matches!(raw, V::Dict(_))
        && dict_get(raw, "version").is_some_and(|v| py_eq(v, &V::Int("1".into())));
    if !version_ok {
        return Err(value_err(
            "unsupported organization schema; explicit migration required",
        ));
    }
    let old = dict_get(raw, "seats").cloned().unwrap_or(V::Null);
    let V::Dict(old_pairs) = &old else {
        return Err(value_err(
            "unknown seat or invalid roster; resolve before proceeding",
        ));
    };
    if old_pairs.iter().any(|(k, _)| {
        !matches!(k, V::Str(t) if SEATS.iter().any(|(id, _, _)| id == t))
    }) {
        return Err(value_err(
            "unknown seat or invalid roster; resolve before proceeding",
        ));
    }
    let mut seats = Vec::with_capacity(SEATS.len());
    for (sid, label, _) in SEATS {
        let existing = dict_get(&old, sid).cloned().unwrap_or(V::Dict(vec![]));
        if !matches!(existing, V::Dict(_)) {
            return Err(value_err("invalid seat record"));
        }
        let profile = dict_get(&existing, "profileRef")
            .cloned()
            .unwrap_or_else(|| V::Str(sid.to_string()));
        let default_name = format!("{}·{}", label, sid.rsplit('.').next().unwrap_or(""));
        let name = dict_get(&existing, "displayName")
            .cloned()
            .unwrap_or_else(|| V::Str(default_name));
        if !is_string(&name) || !is_string(&profile) {
            return Err(value_err("invalid seat profile"));
        }
        let bindings = dict_get(&existing, "bindings")
            .cloned()
            .unwrap_or(V::Arr(vec![]));
        validate_bindings(&bindings)?;
        let text = |v: &V| match v {
            V::Str(t) => t.clone(),
            _ => String::new(),
        };
        seats.push(obj(vec![
            ("id", s(sid)),
            ("displayName", s(&text(&name))),
            ("profileRef", s(&text(&profile))),
        ]));
    }
    Ok(obj(vec![("seats", J::Arr(seats))]))
}

// ---- check 分发 + stdin CLI ----
// 协议（同 issue-event-check）：stdin {"cases":[...]} ->
// stdout {"ok":true,"results":[...]} 等长；result
// {"status":"ok","value":true|bool|null|object} |
// {"status":"error","errorType":t,"error":m}；kind:
// validate_bindings(bindings)/permits(seat,action,author)/
// select_binding(bindings,inventory,blocked,required,allowPaid)/
// reconcile(raw)。结构畸形 exit 2。
pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    let field = |name: &str| -> Result<V, String> {
        match case.get(name) {
            Some(v) => decode(v, 0),
            None => Err(format!("case 缺字段 {name}")),
        }
    };
    let result: Result<J, Exc> = match kind {
        "validate_bindings" => validate_bindings(&field("bindings")?).map(|()| J::Bool(true)),
        "permits" => permits(&field("seat")?, &field("action")?, &field("author")?)
            .map(J::Bool),
        "select_binding" => select_binding(
            &field("bindings")?,
            &field("inventory")?,
            &field("blocked")?,
            &field("required")?,
            &field("allowPaid")?,
        ),
        "reconcile" => reconcile(&field("raw")?),
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(match result {
        Ok(value) => obj(vec![("status", s("ok")), ("value", value)]),
        Err(e) => obj(vec![
            ("status", s("error")),
            ("errorType", s(e.ty)),
            ("error", s(&e.msg)),
        ]),
    })
}

pub fn org_check_stdin_cli() -> ExitCode {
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

    fn t(x: &str) -> V {
        V::Str(x.into())
    }
    fn binding(source: &str) -> V {
        V::Dict(vec![
            (t("sourceId"), t(source)),
            (t("platform"), t("OpenCode")),
            (t("model"), t("example")),
            (t("minEffort"), t("low")),
            (t("maxEffort"), t("high")),
        ])
    }
    fn live(source: &str, pool: &str) -> V {
        let mut pairs = match binding(source) {
            V::Dict(p) => p,
            _ => unreachable!(),
        };
        pairs.push((t("quotaPool"), t(pool)));
        pairs.push((t("status"), t("ready")));
        pairs.push((t("paid"), V::Bool(false)));
        pairs.push((
            t("effortLevels"),
            V::Arr(vec![t("low"), t("medium"), t("high")]),
        ));
        pairs.push((t("capabilities"), V::Arr(vec![t("tools")])));
        V::Dict(pairs)
    }

    #[test]
    fn validate_and_permits() {
        assert!(validate_bindings(&V::Arr(vec![binding("one")])).is_ok());
        let dup = V::Arr(vec![binding("one"), binding("one")]);
        assert_eq!(validate_bindings(&dup).unwrap_err().msg, "duplicate model route");
        // 额外键（如 apiKey）拒绝，不收 secret 字段
        let mut pairs = match binding("one") {
            V::Dict(p) => p,
            _ => unreachable!(),
        };
        pairs.push((t("apiKey"), t("x")));
        assert!(validate_bindings(&V::Arr(vec![V::Dict(pairs)])).is_err());
        assert!(!permits(&t("menxia.1"), &t("review"), &t("menxia.1")).unwrap());
        assert!(permits(&t("menxia.1"), &t("review"), &t("gong.1")).unwrap());
        assert!(!permits(&t("menxia.1"), &t("review"), &V::Null).unwrap());
        assert!(permits(&t("shangshu.1"), &t("dispatch"), &V::Null).unwrap());
        // 不可哈希 seat -> TypeError 逐字
        let e = permits(&V::Arr(vec![]), &t("dispatch"), &V::Null).unwrap_err();
        assert_eq!(e.ty, "TypeError");
        assert_eq!(e.msg, "unhashable type: 'list'");
    }

    #[test]
    fn select_fail_closed_and_fallback() {
        let bindings = V::Arr(vec![binding("one"), binding("two")]);
        let inventory = V::Arr(vec![live("one", "pool-a"), live("two", "pool-b")]);
        let picked = select_binding(
            &bindings,
            &inventory,
            &V::Set(vec![t("pool-a")]),
            &V::Set(vec![t("tools")]),
            &V::Bool(false),
        )
        .unwrap();
        assert_eq!(picked.get("index"), Some(&J::Num(1.0)));
        assert_eq!(picked.get("quotaPool"), Some(&s("pool-b")));
        // paid=1 与 True 相等（原判定 not in (True, False) 放行形状，
        // 但 paid 真值且未 allow_paid -> 不选）
        let mut pairs = match live("one", "pool-a") {
            V::Dict(p) => p,
            _ => unreachable!(),
        };
        for (k, v) in pairs.iter_mut() {
            if matches!(k, V::Str(x) if x == "paid") {
                *v = V::Int("1".into());
            }
        }
        let none = select_binding(
            &V::Arr(vec![binding("one")]),
            &V::Arr(vec![V::Dict(pairs)]),
            &V::Tuple(vec![]),
            &V::Tuple(vec![]),
            &V::Bool(false),
        )
        .unwrap();
        assert_eq!(none, J::Null);
    }

    #[test]
    fn reconcile_plan_and_errors() {
        let raw = V::Dict(vec![
            (t("version"), V::Bool(true)), // True == 1 同原实现放行
            (t("seats"), V::Dict(vec![])),
        ]);
        let plan = reconcile(&raw).unwrap();
        match plan.get("seats") {
            Some(J::Arr(seats)) => assert_eq!(seats.len(), 14),
            other => panic!("seats 形状错: {other:?}"),
        }
        let bad = V::Dict(vec![
            (t("version"), V::Int("2".into())),
            (t("seats"), V::Dict(vec![])),
        ]);
        assert_eq!(
            reconcile(&bad).unwrap_err().msg,
            "unsupported organization schema; explicit migration required"
        );
    }
}
