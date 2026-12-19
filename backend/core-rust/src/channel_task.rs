// channel_task.rs —— channel_tasks 状态迁移/可派发判定核迁 Rust 单判定
// （加速Rust6，工部施工；GLM 周额度耗尽明标降级不调用）。
// 范围四件：_transition 合法性（TRANSITIONS 表）/ _check_revision /
// _require_unblocked_ancestry（祖先阻塞）/ dispatch_blocker（可派发），
// 判定唯一来源本文件 console-core channel-task-check --stdin。
// Python 薄壳（backend/channels/channel_tasks.py）只提取事实：任务字段
// （present/value 保类型 enc/text=str(value) 事实）、祖先链节点（逐节点
// decision 扫描结果）、unsettled 扫描结果；扫描中首个异常按原类型/文案
// 捕获为事实（errorType/error/errorKey），由 Rust 按原短路顺序决定何时
// 抛出——提取阶段不提前抛、不因短路跳过而漏报。IO/落盘/分支操作留
// Python；原判定留 _*_python 作回滚与矩阵 oracle。回滚
// CHANNEL_TASK_RUST_CHECK=0 纯 Python 降级非等价明标；二进制缺失/超时/
// 畸形 Python 侧 fail-closed（transition/revision 抛 ChannelTaskError
// unavailable 不落变更、ancestry 抛 BlockedError unavailable、
// dispatch_blocker 返回 "check_unavailable" 阻塞串），子进程最小 env
// （仅 PATH，密钥类键不继承），stdin/事实不传 secret。
// 输入为保类型编码 enc（同 goal_contract/issue_event 口径）：dict 带
// __dict、int/float 带 __pnum（bool 不算 int、大整数保 repr）、tuple 带
// __tuple、其余 __other_type。Python 语义对齐：跨类型相等（True==1==1.0、
// nan 不等一切、list/tuple/dict 深相等）、不可哈希类型（list/dict/set/
// bytearray/含不可哈希元素的 tuple）、KeyError 键经 errorKey enc 还原
// （Python 侧解码后抛 KeyError(键)，str 口径逐字）、领域异常文案逐字。
// 已知编码残余（同前批）：__other_type 值不保真（相等恒 False、类型名
// 保真；bytes/frozenset 等作 KeyError 键时键值不可还原）、子类实例与
// 基类不可区分、孤立代理字符经 JSON 往返不可保真、自定义 __eq__/
// __bool__/__str__ 副作用不复刻（text 事实在提取期求值，异常捕获为
// textError 由 Rust 按需抛出）；生产输入为 JSON 域。
use crate::guard_evidence::{cmp_bigint, cmp_int_float};
use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
use std::process::ExitCode;

#[derive(Debug, Clone)]
pub(crate) enum V {
    Null,
    Bool(bool),
    Int(String),
    Float(f64),
    Str(String),
    Arr(Vec<V>),
    Tuple(Vec<V>),
    Dict(Vec<(V, V)>),
    Other(String),
}

#[derive(Debug, Clone)]
pub(crate) struct Exc {
    pub(crate) ty: String,
    pub(crate) msg: String,
    pub(crate) key: Option<V>, // KeyError 的键（enc 还原用）
}

pub(crate) fn exc(ty: &str, msg: String) -> Exc {
    Exc { ty: ty.to_string(), msg, key: None }
}

pub(crate) fn key_err(key: V) -> Exc {
    // msg 仅作 other_type 键不可还原时的残余口径；可还原键由 Python
    // 侧解码 errorKey 后抛 KeyError(键)，str(KeyError) 逐字。
    let msg = match &key {
        V::Str(t) => format!("'{t}'"),
        V::Int(r) => r.clone(),
        V::Bool(b) => if *b { "True".into() } else { "False".into() },
        V::Null => "None".into(),
        V::Other(n) => n.clone(),
        _ => String::new(),
    };
    Exc { ty: "KeyError".into(), msg, key: Some(key) }
}

pub(crate) fn key_err_str(k: &str) -> Exc {
    key_err(V::Str(k.to_string()))
}

pub(crate) fn unhashable_err(type_name: &str) -> Exc {
    exc("TypeError", format!("unhashable type: '{type_name}'"))
}

pub(crate) fn subscript_err(type_name: &str) -> Exc {
    // task["state"] 等字符串键下标的 TypeError 文案逐字（Python 3.12）
    let msg = match type_name {
        "list" => "list indices must be integers or slices, not str".to_string(),
        "tuple" => "tuple indices must be integers or slices, not str".to_string(),
        "str" => "string indices must be integers, not 'str'".to_string(),
        "bytes" => "byte indices must be integers or slices, not str".to_string(),
        "bytearray" => "bytearray indices must be integers or slices, not str".to_string(),
        other => format!("'{other}' object is not subscriptable"),
    };
    exc("TypeError", msg)
}

// ---- enc 解码/编码（畸形编码返回 Err，CLI 层 exit 2） ----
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
            if let Some(items) = tag_arr(v, "__dict") {
                let mut pairs: Vec<(V, V)> = Vec::new();
                for item in items {
                    match item {
                        J::Arr(pair) if pair.len() == 2 => {
                            let k = decode(&pair[0], depth + 1)?;
                            let val = decode(&pair[1], depth + 1)?;
                            match pairs.iter_mut().find(|(ek, _)| py_eq(ek, &k)) {
                                Some(slot) => slot.1 = val,
                                None => pairs.push((k, val)),
                            }
                        }
                        _ => return Err("__dict 键值对畸形".into()),
                    }
                }
                return Ok(V::Dict(pairs));
            }
            if let Some(J::Str(n)) = tag_val(v, "__other_type") {
                return Ok(V::Other(n.clone()));
            }
            Err("裸对象非 enc 编码".into())
        }
    }
}

pub(crate) fn encode(v: &V) -> J {
    match v {
        V::Null => J::Null,
        V::Bool(b) => J::Bool(*b),
        V::Str(t) => s(t),
        V::Int(r) => obj(vec![
            ("__pnum", J::Bool(true)),
            ("kind", s("int")),
            ("repr", s(r)),
        ]),
        V::Float(f) => {
            let mut pairs = vec![
                ("__pnum", J::Bool(true)),
                ("kind", s("float")),
                ("repr", s(&format!("{f}"))),
            ];
            if f.is_nan() {
                pairs.push(("value", J::Num(0.0)));
                pairs.push(("special", s("nan")));
            } else if f.is_infinite() {
                pairs.push(("value", J::Num(0.0)));
                pairs.push(("special", s(if *f > 0.0 { "inf" } else { "-inf" })));
            } else {
                pairs.push(("value", J::Num(*f)));
            }
            obj(pairs)
        }
        V::Arr(items) => J::Arr(items.iter().map(encode).collect()),
        V::Tuple(items) => obj(vec![(
            "__tuple",
            J::Arr(items.iter().map(encode).collect()),
        )]),
        V::Dict(pairs) => obj(vec![(
            "__dict",
            J::Arr(
                pairs
                    .iter()
                    .map(|(k, val)| J::Arr(vec![encode(k), encode(val)]))
                    .collect(),
            ),
        )]),
        V::Other(n) => obj(vec![("__other_type", s(n))]),
    }
}

fn tag_arr<'a>(v: &'a J, tag: &str) -> Option<&'a Vec<J>> {
    match v {
        J::Obj(m) if m.len() == 1 && m[0].0 == tag => match &m[0].1 {
            J::Arr(items) => Some(items),
            _ => None,
        },
        _ => None,
    }
}

fn tag_val<'a>(v: &'a J, tag: &str) -> Option<&'a J> {
    match v {
        J::Obj(m) if m.len() == 1 && m[0].0 == tag => Some(&m[0].1),
        _ => None,
    }
}

fn valid_int_repr(r: &str) -> bool {
    let digits = r.strip_prefix('-').unwrap_or(r);
    !digits.is_empty()
        && digits.bytes().all(|b| b.is_ascii_digit())
        && (digits.len() == 1 || !digits.starts_with('0'))
}

// ---- Python 值语义 ----
fn num_repr(v: &V) -> Option<&str> {
    match v {
        V::Bool(true) => Some("1"),
        V::Bool(false) => Some("0"),
        V::Int(r) => Some(r),
        _ => None,
    }
}

pub(crate) fn py_eq(a: &V, b: &V) -> bool {
    let fa = match a {
        V::Float(f) => Some(*f),
        _ => None,
    };
    let fb = match b {
        V::Float(f) => Some(*f),
        _ => None,
    };
    if fa.is_some() || fb.is_some() {
        return match (num_repr(a), num_repr(b), fa, fb) {
            (Some(r), _, _, Some(f)) => cmp_int_float(r, f) == Some(Ordering::Equal),
            (_, Some(r), Some(f), _) => cmp_int_float(r, f) == Some(Ordering::Equal),
            (_, _, Some(x), Some(y)) => x == y,
            _ => false,
        };
    }
    if let (Some(x), Some(y)) = (num_repr(a), num_repr(b)) {
        return cmp_bigint(x, y) == Ordering::Equal;
    }
    match (a, b) {
        (V::Null, V::Null) => true,
        (V::Str(x), V::Str(y)) => x == y,
        (V::Arr(x), V::Arr(y)) | (V::Tuple(x), V::Tuple(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| py_eq(p, q))
        }
        (V::Dict(x), V::Dict(y)) => {
            x.len() == y.len()
                && x.iter().all(|(k, val)| {
                    y.iter().any(|(k2, val2)| py_eq(k, k2) && py_eq(val, val2))
                })
        }
        _ => false,
    }
}

pub(crate) fn eq_str(v: &V, t: &str) -> bool {
    matches!(v, V::Str(x) if x == t)
}

pub(crate) fn py_truthy(v: &V) -> bool {
    match v {
        V::Null => false,
        V::Bool(b) => *b,
        V::Int(r) => cmp_bigint(r, "0") != Ordering::Equal,
        V::Float(f) => *f != 0.0,
        V::Str(t) => !t.is_empty(),
        V::Arr(items) | V::Tuple(items) => !items.is_empty(),
        V::Dict(pairs) => !pairs.is_empty(),
        // __other_type 真值不可保真；生产 claimed 为 bool，残余明标
        V::Other(_) => true,
    }
}

pub(crate) fn unhashable_type(v: &V) -> Option<&str> {
    match v {
        V::Arr(_) => Some("list"),
        V::Dict(_) => Some("dict"),
        V::Tuple(items) => items.iter().find_map(unhashable_type),
        V::Other(n) if n == "set" || n == "bytearray" => Some(n.as_str()),
        _ => None,
    }
}

// ---- 事实解析（薄壳提取的结构；畸形 Err -> exit 2） ----
const ERROR_TYPES: &[&str] = &[
    "InvalidTransitionError", "BlockedError", "StoreCorruptError",
    "NotFoundError", "RevisionConflictError", "ValidationError",
    "PartialApprovalError", "ChannelTaskError", "KeyError", "TypeError",
    "ValueError", "AttributeError", "IndexError", "RuntimeError",
    "RecursionError", "ZeroDivisionError", "OverflowError", "LookupError",
    "ArithmeticError", "NameError", "StopIteration", "Exception",
];

pub(crate) fn parse_captured(v: &J) -> Result<Exc, String> {
    let ty = match v.get("errorType") {
        Some(J::Str(t)) if ERROR_TYPES.contains(&t.as_str()) => t.clone(),
        _ => return Err("捕获异常 errorType 畸形".into()),
    };
    let msg = match v.get("error") {
        Some(J::Str(t)) => t.clone(),
        _ => return Err("捕获异常 error 畸形".into()),
    };
    // hasErrorKey 区分键为 None 与无键（errorKey 本身可为 null）
    let key = match v.get("hasErrorKey") {
        Some(J::Bool(true)) => match v.get("errorKey") {
            Some(k) => Some(decode(k, 0)?),
            None => return Err("捕获异常缺 errorKey".into()),
        },
        _ => None,
    };
    Ok(Exc { ty, msg, key })
}

#[derive(Debug, Clone)]
pub(crate) struct Field {
    pub(crate) present: bool,
    pub(crate) value: V,
    pub(crate) text: Option<String>,
    pub(crate) text_error: Option<Exc>,
}

impl Field {
    pub(crate) fn text(&self) -> Result<String, Exc> {
        if let Some(t) = &self.text {
            return Ok(t.clone());
        }
        if let Some(e) = &self.text_error {
            return Err(e.clone());
        }
        // 解析层已保证 present 时 text/textError 恰一；不可达按畸形收敛
        Err(exc("RuntimeError", "field text fact missing".into()))
    }
}

pub(crate) fn parse_field(v: &J) -> Result<Field, String> {
    let present = match v.get("present") {
        Some(J::Bool(b)) => *b,
        _ => return Err("field.present 须为 bool".into()),
    };
    if !present {
        return Ok(Field {
            present: false,
            value: V::Null,
            text: None,
            text_error: None,
        });
    }
    let value = match v.get("value") {
        Some(x) => decode(x, 0)?,
        None => return Err("field 缺 value".into()),
    };
    let text = match v.get("text") {
        Some(J::Str(t)) => Some(t.clone()),
        Some(J::Null) | None => None,
        _ => return Err("field.text 畸形".into()),
    };
    let text_error = match v.get("textError") {
        Some(J::Null) | None => None,
        Some(e) => Some(parse_captured(e)?),
    };
    if text.is_none() && text_error.is_none() {
        return Err("field present 时须有 text 或 textError".into());
    }
    Ok(Field { present: true, value, text, text_error })
}

pub(crate) fn field_of<'a>(case: &'a J, name: &str) -> Result<Field, String> {
    match case.get(name) {
        Some(v) => parse_field(v),
        None => Err(format!("case 缺字段 {name}")),
    }
}

pub(crate) fn bool_of(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case.{name} 须为 bool")),
    }
}

pub(crate) fn str_of(case: &J, name: &str) -> Result<String, String> {
    match case.get(name) {
        Some(J::Str(t)) => Ok(t.clone()),
        _ => Err(format!("case.{name} 须为字符串")),
    }
}

// 扫描结果事实：{"status":"ok","value":bool} | {"status":"error",...捕获}
fn parse_scan(v: &J) -> Result<Result<bool, Exc>, String> {
    match v.get("status") {
        Some(J::Str(t)) if t == "ok" => match v.get("value") {
            Some(J::Bool(b)) => Ok(Ok(*b)),
            _ => Err("scan ok value 须为 bool".into()),
        },
        Some(J::Str(t)) if t == "error" => Ok(Err(parse_captured(v)?)),
        _ => Err("scan status 畸形".into()),
    }
}

#[derive(Debug, Clone)]
struct Node {
    subscript_type: Option<String>, // 非 dict 节点类型名
    id: Field,
    id_unhashable: Option<String>,
    state: Field,
    decision: Result<bool, Exc>,
}

fn parse_node(v: &J) -> Result<Node, String> {
    let subscript_type = match v.get("subscriptType") {
        Some(J::Str(t)) => Some(t.clone()),
        Some(J::Null) | None => None,
        _ => return Err("node.subscriptType 畸形".into()),
    };
    let id_unhashable = match v.get("idUnhashable") {
        Some(J::Str(t)) => Some(t.clone()),
        Some(J::Null) | None => None,
        _ => return Err("node.idUnhashable 畸形".into()),
    };
    let decision = match v.get("decision") {
        Some(d) => parse_scan(d)?,
        None => return Err("node 缺 decision".into()),
    };
    Ok(Node {
        subscript_type,
        id: field_of(v, "id")?,
        id_unhashable,
        state: field_of(v, "state")?,
        decision,
    })
}

#[derive(Debug, Clone)]
enum Terminal {
    End,
    Cycle,
    Missing(Field),
    KeyErrorParent,
    UnhashableParent(String),
    Captured(Exc),
}

fn parse_terminal(v: &J) -> Result<Terminal, String> {
    match v.get("kind") {
        Some(J::Str(t)) if t == "end" || t == "stop" => Ok(Terminal::End),
        Some(J::Str(t)) if t == "cycle" => Ok(Terminal::Cycle),
        Some(J::Str(t)) if t == "missing" => Ok(Terminal::Missing(field_of(v, "parent")?)),
        Some(J::Str(t)) if t == "key_error_parent" => Ok(Terminal::KeyErrorParent),
        Some(J::Str(t)) if t == "unhashable_parent" => {
            Ok(Terminal::UnhashableParent(str_of(v, "type")?))
        }
        Some(J::Str(t)) if t == "error" => Ok(Terminal::Captured(parse_captured(v)?)),
        _ => Err("terminal.kind 畸形".into()),
    }
}

fn parse_ancestry(v: &J) -> Result<(Vec<Node>, Terminal), String> {
    let nodes = match v.get("nodes") {
        // 空 nodes 仅 ancestry 根为 None（原判定 while node is not
        // None 直接放行）；dispatch 祖先链恒非空
        Some(J::Arr(items)) => items
            .iter()
            .map(parse_node)
            .collect::<Result<Vec<_>, _>>()?,
        _ => return Err("ancestry.nodes 须为数组".into()),
    };
    let terminal = match v.get("terminal") {
        Some(t) => parse_terminal(t)?,
        None => return Err("ancestry 缺 terminal".into()),
    };
    Ok((nodes, terminal))
}

// ---- 四件判定（原 Python 语义逐项、短路顺序一致） ----
// pub(crate): route_attention 分支 plan 模拟 transition 合法性共用同一表, 防双源漂移
pub(crate) const TRANSITIONS: &[(&str, &[&str])] = &[
    ("queued", &["running", "paused", "cancelled"]),
    ("running", &["waiting", "paused", "failed", "completed", "cancelled", "queued"]),
    ("waiting", &["queued", "running", "paused", "failed", "cancelled"]),
    ("paused", &["queued", "cancelled", "failed"]),
    ("failed", &["queued", "cancelled"]),
    ("completed", &[]),
    ("cancelled", &[]),
];

fn judge_transition(case: &J) -> Result<Result<J, Exc>, String> {
    let is_dict = bool_of(case, "isDict")?;
    let type_name = str_of(case, "typeName")?;
    let id = field_of(case, "id")?;
    let state = field_of(case, "state")?;
    let new_state = field_of(case, "newState")?;
    Ok((|| -> Result<J, Exc> {
        if !is_dict {
            return Err(subscript_err(&type_name));
        }
        if !state.present {
            return Err(key_err_str("state"));
        }
        if py_eq(&new_state.value, &state.value) {
            return Ok(s("noop"));
        }
        // TRANSITIONS[task["state"]]：先查表（不可哈希/KeyError），
        // 再判 new_state 成员（不可哈希 TypeError）
        if let Some(t) = unhashable_type(&state.value) {
            return Err(unhashable_err(t));
        }
        let allowed = TRANSITIONS
            .iter()
            .find(|(k, _)| eq_str(&state.value, k))
            .map(|(_, v)| *v);
        let allowed = match allowed {
            Some(a) => a,
            None => return Err(key_err(state.value.clone())),
        };
        // frozenset 成员判定对 set 有特殊路径（按 frozenset 等价查，
        // 不抛不可哈希）；list/dict/bytearray/含不可哈希元素的 tuple 抛
        if let Some(t) = unhashable_type(&new_state.value) {
            if !matches!(&new_state.value, V::Other(n) if n == "set") {
                return Err(unhashable_err(t));
            }
        }
        if allowed.iter().any(|a| eq_str(&new_state.value, a)) {
            return Ok(s("apply"));
        }
        if !id.present {
            return Err(key_err_str("id"));
        }
        Err(exc(
            "InvalidTransitionError",
            format!(
                "task {}: {} -> {} is not allowed",
                id.text()?,
                state.text()?,
                new_state.text()?
            ),
        ))
    })())
}

fn judge_revision(case: &J) -> Result<Result<J, Exc>, String> {
    let is_dict = bool_of(case, "isDict")?;
    let type_name = str_of(case, "typeName")?;
    let id = field_of(case, "id")?;
    let revision = field_of(case, "revision")?;
    let expected = field_of(case, "expected")?;
    Ok((|| -> Result<J, Exc> {
        // expected_revision is None 短路：不触 task 任何字段
        if matches!(expected.value, V::Null) {
            return Ok(s("ok"));
        }
        if !is_dict {
            return Err(subscript_err(&type_name));
        }
        if !revision.present {
            return Err(key_err_str("revision"));
        }
        if py_eq(&expected.value, &revision.value) {
            return Ok(s("ok"));
        }
        if !id.present {
            return Err(key_err_str("id"));
        }
        Err(exc(
            "RevisionConflictError",
            format!(
                "task {} is at revision {}, not {}",
                id.text()?,
                revision.text()?,
                expected.text()?
            ),
        ))
    })())
}

fn judge_ancestry(nodes: &[Node], terminal: &Terminal) -> Result<(), Exc> {
    let mut seen: Vec<&V> = Vec::new();
    for (i, node) in nodes.iter().enumerate() {
        if let Some(t) = &node.subscript_type {
            return Err(subscript_err(t));
        }
        if !node.id.present {
            return Err(key_err_str("id"));
        }
        if let Some(t) = &node.id_unhashable {
            return Err(unhashable_err(t));
        }
        // tid in seen（提取期已停在重复前，此处自洽复核同口径）
        if seen.iter().any(|prev| py_eq(prev, &node.id.value)) {
            return Err(exc("StoreCorruptError", "task ancestry cycle".into()));
        }
        seen.push(&node.id.value);
        match &node.decision {
            Err(e) => return Err(e.clone()),
            Ok(true) => {
                return Err(exc(
                    "BlockedError",
                    format!(
                        "task {} has an unsettled approval/question",
                        node.id.text()?
                    ),
                ))
            }
            Ok(false) => {}
        }
        if i > 0 {
            if !node.state.present {
                return Err(key_err_str("state"));
            }
            if ["paused", "failed", "cancelled", "completed"]
                .iter()
                .any(|st| eq_str(&node.state.value, st))
            {
                return Err(exc(
                    "BlockedError",
                    format!("ancestor {} is {}", node.id.text()?, node.state.text()?),
                ));
            }
        }
    }
    match terminal {
        Terminal::End => Ok(()),
        Terminal::Cycle => Err(exc("StoreCorruptError", "task ancestry cycle".into())),
        Terminal::Missing(parent) => Err(exc(
            "NotFoundError",
            format!("no such task: {}", parent.text()?),
        )),
        Terminal::KeyErrorParent => Err(key_err_str("parent")),
        Terminal::UnhashableParent(t) => Err(unhashable_err(t)),
        Terminal::Captured(e) => Err(e.clone()),
    }
}

fn judge_dispatch(case: &J) -> Result<Result<J, Exc>, String> {
    let is_dict = bool_of(case, "isDict")?;
    let type_name = str_of(case, "typeName")?;
    let managed_goal = bool_of(case, "managedGoal")?;
    let managed_text = bool_of(case, "managedText")?;
    let state = field_of(case, "state")?;
    let claimed = match case.get("claimed") {
        Some(v) => decode(v, 0)?,
        None => return Err("case 缺 claimed".into()),
    };
    let (nodes, terminal) = match case.get("ancestry") {
        Some(a) => parse_ancestry(a)?,
        None => return Err("case 缺 ancestry".into()),
    };
    let unsettled = match case.get("unsettled") {
        Some(u) => parse_scan(u)?,
        None => return Err("case 缺 unsettled".into()),
    };
    Ok((|| -> Result<J, Exc> {
        if !is_dict {
            return Err(exc(
                "AttributeError",
                format!("'{type_name}' object has no attribute 'get'"),
            ));
        }
        if managed_goal {
            return Ok(s("managed_goal"));
        }
        if managed_text {
            return Ok(s("managed_text"));
        }
        if !state.present {
            return Err(key_err_str("state"));
        }
        let required = if py_truthy(&claimed) { "running" } else { "queued" };
        if !eq_str(&state.value, required) {
            return Ok(s("not_dispatchable"));
        }
        match judge_ancestry(&nodes, &terminal) {
            Ok(()) => {}
            Err(e) if e.ty == "BlockedError" => return Ok(s("approval_or_ancestor")),
            Err(e) => return Err(e),
        }
        match unsettled {
            Err(e) => Err(e),
            Ok(true) => Ok(s("unsettled_children")),
            Ok(false) => Ok(J::Null),
        }
    })())
}

// ---- check 分发 + stdin CLI ----
// 协议（同 goal-contract-check）：stdin {"cases":[...]} ->
// stdout {"ok":true,"results":[...]} 等长；result
// {"status":"ok","value":"noop"|"apply"|"ok"|null|阻塞串} |
// {"status":"error","errorType":t,"error":m[,"errorKey":enc]}；kind:
// transition/revision/ancestry/dispatch_blocker。结构畸形 exit 2。
// pub(crate): batch-check 批量通道共用同一判定源（加速Rust11）
pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    let result: Result<J, Exc> = match kind {
        "transition" => judge_transition(case)?,
        "revision" => judge_revision(case)?,
        "ancestry" => {
            let (nodes, terminal) = parse_ancestry(case)?;
            judge_ancestry(&nodes, &terminal).map(|()| s("ok"))
        }
        "dispatch_blocker" => judge_dispatch(case)?,
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(match result {
        Ok(value) => obj(vec![("status", s("ok")), ("value", value)]),
        Err(e) => {
            let mut pairs = vec![
                ("status", s("error")),
                ("errorType", s(&e.ty)),
                ("error", s(&e.msg)),
            ];
            if let Some(k) = &e.key {
                pairs.push(("errorKey", encode(k)));
            }
            obj(pairs)
        }
    })
}

pub fn channel_task_check_stdin_cli() -> ExitCode {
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

    fn field(v: V, text: &str) -> Field {
        Field { present: true, value: v, text: Some(text.into()), text_error: None }
    }
    fn t(x: &str) -> V {
        V::Str(x.into())
    }
    fn node(id: &str, state: &str, decision: bool) -> Node {
        Node {
            subscript_type: None,
            id: field(t(id), id),
            id_unhashable: None,
            state: field(t(state), state),
            decision: Ok(decision),
        }
    }

    #[test]
    fn transition_table_and_errors() {
        // 合法/同态 noop/终态非法文案逐字
        let case = |state: &str, new: &str| {
            obj(vec![
                ("kind", s("transition")),
                ("isDict", J::Bool(true)),
                ("typeName", s("dict")),
                ("id", obj(vec![("present", J::Bool(true)), ("value", s("t-1")), ("text", s("t-1"))])),
                ("state", obj(vec![("present", J::Bool(true)), ("value", s(state)), ("text", s(state))])),
                ("newState", obj(vec![("present", J::Bool(true)), ("value", s(new)), ("text", s(new))])),
            ])
        };
        let r = check_case(&case("queued", "running")).unwrap();
        assert_eq!(r.get("value"), Some(&s("apply")));
        let r = check_case(&case("running", "running")).unwrap();
        assert_eq!(r.get("value"), Some(&s("noop")));
        let r = check_case(&case("completed", "queued")).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("InvalidTransitionError")));
        assert_eq!(
            r.get("error"),
            Some(&s("task t-1: completed -> queued is not allowed"))
        );
        // 未知状态 KeyError 键还原
        let r = check_case(&case("bogus", "queued")).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("KeyError")));
        assert_eq!(r.get("errorKey"), Some(&s("bogus")));
    }

    #[test]
    fn revision_cross_type_eq_and_none_short_circuit() {
        // expected True == revision 1 跨类型相等放行
        let case = obj(vec![
            ("kind", s("revision")),
            ("isDict", J::Bool(true)),
            ("typeName", s("dict")),
            ("id", obj(vec![("present", J::Bool(true)), ("value", s("t-1")), ("text", s("t-1"))])),
            ("revision", obj(vec![
                ("present", J::Bool(true)),
                ("value", obj(vec![("__pnum", J::Bool(true)), ("kind", s("int")), ("repr", s("1"))])),
                ("text", s("1")),
            ])),
            ("expected", obj(vec![("present", J::Bool(true)), ("value", J::Bool(true)), ("text", s("True"))])),
        ]);
        let r = check_case(&case).unwrap();
        assert_eq!(r.get("value"), Some(&s("ok")));
        // expected None + 非 dict task：短路 ok 不触字段
        let case2 = obj(vec![
            ("kind", s("revision")),
            ("isDict", J::Bool(false)),
            ("typeName", s("list")),
            ("id", obj(vec![("present", J::Bool(false))])),
            ("revision", obj(vec![("present", J::Bool(false))])),
            ("expected", obj(vec![("present", J::Bool(true)), ("value", J::Null), ("text", s("None"))])),
        ]);
        let r = check_case(&case2).unwrap();
        assert_eq!(r.get("value"), Some(&s("ok")));
    }

    #[test]
    fn ancestry_blocked_cycle_missing_order() {
        // 祖先 paused 阻塞；自节点 paused 不阻塞（i>0 才判）
        let nodes = vec![node("t-2", "queued", false), node("t-1", "paused", false)];
        let e = judge_ancestry(&nodes, &Terminal::End).unwrap_err();
        assert_eq!(e.ty, "BlockedError");
        assert_eq!(e.msg, "ancestor t-1 is paused");
        let nodes = vec![node("t-1", "paused", false)];
        assert!(judge_ancestry(&nodes, &Terminal::End).is_ok());
        // decision 阻塞先于祖先状态；cycle 终局在节点全过后
        let nodes = vec![node("t-2", "queued", true), node("t-1", "paused", false)];
        let e = judge_ancestry(&nodes, &Terminal::Cycle).unwrap_err();
        assert_eq!(e.msg, "task t-2 has an unsettled approval/question");
        let nodes = vec![node("t-1", "queued", false)];
        let e = judge_ancestry(&nodes, &Terminal::Cycle).unwrap_err();
        assert_eq!(e.ty, "StoreCorruptError");
        let e = judge_ancestry(
            &nodes,
            &Terminal::Missing(field(t("t-9"), "t-9")),
        )
        .unwrap_err();
        assert_eq!(e.ty, "NotFoundError");
        assert_eq!(e.msg, "no such task: t-9");
    }

    #[test]
    fn dispatch_short_circuit_order() {
        // managed 先于 state 缺失；not_dispatchable 先于 ancestry 阻塞；
        // ancestry Blocked 收敛 approval_or_ancestor，cycle 透传
        let base = |managed: bool, state_present: bool, state: &str| {
            obj(vec![
                ("kind", s("dispatch_blocker")),
                ("isDict", J::Bool(true)),
                ("typeName", s("dict")),
                ("managedGoal", J::Bool(managed)),
                ("managedText", J::Bool(false)),
                ("state", if state_present {
                    obj(vec![("present", J::Bool(true)), ("value", s(state)), ("text", s(state))])
                } else {
                    obj(vec![("present", J::Bool(false))])
                }),
                ("claimed", J::Bool(false)),
                ("nodes", J::Arr(vec![obj(vec![
                    ("subscriptType", J::Null),
                    ("id", obj(vec![("present", J::Bool(true)), ("value", s("t-1")), ("text", s("t-1"))])),
                    ("idUnhashable", J::Null),
                    ("state", obj(vec![("present", J::Bool(true)), ("value", s("queued")), ("text", s("queued"))])),
                    ("decision", obj(vec![("status", s("ok")), ("value", J::Bool(true))])),
                ])])),
                ("terminal", obj(vec![("kind", s("end"))])),
                ("unsettled", obj(vec![("status", s("ok")), ("value", J::Bool(true))])),
            ])
        };
        // ancestry 事实在 case 顶层 nodes/terminal 需包 ancestry 对象：
        // judge_dispatch 读 case.ancestry；此处组装后改写
        let wrap = |mut c: J| {
            if let J::Obj(ref mut m) = c {
                let nodes = m.iter().find(|(k, _)| k == "nodes").unwrap().1.clone();
                let terminal = m.iter().find(|(k, _)| k == "terminal").unwrap().1.clone();
                m.retain(|(k, _)| k != "nodes" && k != "terminal");
                m.push(("ancestry".into(), obj(vec![("nodes", nodes), ("terminal", terminal)])));
            }
            c
        };
        let r = check_case(&wrap(base(true, false, ""))).unwrap();
        assert_eq!(r.get("value"), Some(&s("managed_goal")));
        let r = check_case(&wrap(base(false, true, "paused"))).unwrap();
        assert_eq!(r.get("value"), Some(&s("not_dispatchable")));
        let r = check_case(&wrap(base(false, true, "queued"))).unwrap();
        assert_eq!(r.get("value"), Some(&s("approval_or_ancestor")));
    }
}
