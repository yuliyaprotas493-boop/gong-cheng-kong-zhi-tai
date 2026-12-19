// goal_contract.rs —— 纯判定核自 Python 迁入 Rust，零依赖（第 1 段：常量与基础工具）。
// 依赖 store 的函数（席位/事件读写等）不迁，仍留 Python 侧。
// Python 薄壳负责事实提取：
//   permits 回调改为输入允许的 [seat, action] 对数组（薄壳展开原回调结果）。
// digest 所需 canonical JSON 串由 Python json.dumps 生成：
//   ensure_ascii=False, sort_keys=True, separators=(",",":"),
//   allow_nan=False，以 canonical 字段传入，Rust 只算 sha256。
//   原因：J::Num(f64) 不保 int/float 区分，canonical 化不上移；
//   int 类型保真由薄壳发送前校验（isinstance(x, int) / float.is_integer）。
// Python 侧抛 AttributeError 的路径，Rust 一律 fail-closed 返回 Err。
// Python str.strip 与 Rust trim 在极少数控制字符上语义有差异，
//   相关字段须纳入对拍矩阵覆盖，差异项以矩阵裁决，不在此处吸收。
// 本段：TEXT_ACTIONS、key_match、py_truthy、dict_or_none；后续段续 judge/main。
use crate::{obj, parse, s, to_string, J};
use crate::claim::sha256_hex;
use std::process::ExitCode;

pub const TEXT_ACTIONS: [&str; 11] = [
    "strategy",
    "plan",
    "decompose",
    "research",
    "document",
    "communicate",
    "skills",
    "budget",
    "patrol",
    "risk_report",
    "operations_report",
];

pub fn key_match(v: &str) -> bool {
    !v.is_empty()
        && v.len() <= 64
        && v.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
}

fn py_truthy(v: &J) -> bool {
    match v {
        J::Null => false,
        J::Bool(b) => *b,
        J::Num(n) => *n != 0.0,
        J::Str(t) => !t.is_empty(),
        J::Arr(a) => !a.is_empty(),
        J::Obj(o) => !o.is_empty(),
    }
}

fn dict_or_none<'a>(v: Option<&'a J>) -> Result<Option<&'a J>, String> {
    match v {
        None => Ok(None),
        Some(j) if !py_truthy(j) => Ok(None),
        Some(J::Obj(_)) => Ok(v),
        Some(_) => Err("AttributeError: non-dict has no get".into()),
    }
}

fn eq_str(v: Option<&J>, t: &str) -> bool {
    matches!(v, Some(J::Str(s)) if s == t)
}

fn is_int(v: &J) -> Option<i64> {
    match v {
        J::Num(n) if n.is_finite() && n.fract() == 0.0 && n.abs() < 9e15 => Some(*n as i64),
        _ => None,
    }
}

fn nonblank(v: Option<&J>) -> bool {
    matches!(v, Some(J::Str(s)) if !s.trim().is_empty())
}

fn py_len(v: &J) -> Result<usize, String> {
    match v {
        J::Arr(a) => Ok(a.len()),
        J::Obj(o) => Ok(o.len()),
        J::Str(s) => Ok(s.chars().count()),
        _ => Err("TypeError: no len()".into()),
    }
}

fn exact_keys(v: &J, required: &[&str], optional: &[&str]) -> bool {
    let J::Obj(o) = v else { return false };
    let keys: Vec<&str> = o.iter().map(|(k, _)| k.as_str()).collect();
    let mut seen = std::collections::HashSet::new();
    if !keys.iter().all(|k| seen.insert(*k)) {
        return false;
    }
    if !required.iter().all(|r| keys.contains(r)) {
        return false;
    }
    keys.iter().all(|k| required.contains(k) || optional.contains(k))
}

pub fn allows_subscription(contract: &J) -> bool {
    match contract {
        J::Obj(_) => matches!(contract.get("allowSubscription"), Some(J::Bool(true))),
        _ => false,
    }
}

pub fn digest_canonical(canonical: &str) -> String {
    sha256_hex(canonical.as_bytes())
}

fn context_key_ok(k: &str) -> bool {
    // 全串匹配: [a-z_]+([.][1-9][0-9]*)?/[A-Za-z0-9_-]+[.](md|txt)

    fn lower_underscore(s: &str) -> bool {
        // [a-z_]+：非空且全为 a-z 或 _
        !s.is_empty() && s.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
    }

    // 左右两部均不含 '/'，取第一个 '/' 分割即可
    let Some((left, right)) = k.split_once('/') else {
        return false;
    };

    // 左部两种形态：[a-z_]+ 或 [a-z_]+ + '.' + [1-9][0-9]*
    let left_ok = match left.split_once('.') {
        None => lower_underscore(left),
        Some((head, num)) => {
            // 数字部分 [1-9][0-9]*：非空、首位 1-9（无前导零）、其余 0-9；
            // 多余的 '.' 会落在此段被数字检查拒绝
            let mut it = num.bytes();
            let num_ok = match it.next() {
                Some(b'1'..=b'9') => it.all(|c| c.is_ascii_digit()),
                _ => false,
            };
            lower_underscore(head) && num_ok
        }
    };
    if !left_ok {
        return false;
    }

    // 右部：按最后一个 '.' 分出 stem 与扩展名
    let Some((stem, ext)) = right.rsplit_once('.') else {
        return false;
    };

    // stem：非空且全为 [A-Za-z0-9_-]（stem 含点、含多余 '/' 均在此被拒）
    let stem_ok = !stem.is_empty()
        && stem
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-');

    // 扩展名：md 或 txt
    stem_ok && matches!(ext, "md" | "txt")
}

fn validate_context_files(contract: &J) -> Result<(), String> {
    let Some(files) = contract.get("contextFiles") else {
        return Ok(());
    };
    let J::Obj(entries) = files else {
        return Err("invalid scoped text context".into());
    };
    if entries.len() > 16 {
        return Err("invalid scoped text context".into());
    }
    let mut seen = std::collections::HashSet::new();
    let mut total = 0usize;
    for (key, value) in entries {
        if !seen.insert(key.as_str()) {
            return Err("invalid scoped text context".into());
        }
        if !context_key_ok(key) {
            return Err("invalid scoped text context".into());
        }
        let J::Str(s) = value else {
            return Err("invalid scoped text context".into());
        };
        total = total.saturating_add(s.len());
        if total > 65536 {
            return Err("invalid scoped text context".into());
        }
    }
    Ok(())
}

fn hex_ok(v: Option<&J>, n: usize) -> bool {
    match v {
        Some(J::Str(s)) => {
            s.len() == n && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        }
        _ => false,
    }
}

fn image_ok(i: &J) -> bool {
    if !exact_keys(
        i,
        &["id", "sha256", "mimeType", "bytes", "width", "height"],
        &[],
    ) {
        return false;
    }
    if !hex_ok(i.get("id"), 32) || !hex_ok(i.get("sha256"), 64) {
        return false;
    }
    match i.get("mimeType") {
        Some(J::Str(s)) if s == "image/png" || s == "image/jpeg" => {}
        _ => return false,
    }
    if !i
        .get("bytes")
        .and_then(is_int)
        .map_or(false, |b| (1..=4_194_304).contains(&b))
    {
        return false;
    }
    let w = i
        .get("width")
        .and_then(is_int)
        .filter(|&x| (1..=8_192).contains(&x));
    let h = i
        .get("height")
        .and_then(is_int)
        .filter(|&x| (1..=8_192).contains(&x));
    match (w, h) {
        (Some(w), Some(h)) => w * h <= 20_000_000,
        _ => false,
    }
}

// 【路A拼装注，非GLM原文】GLM额度429耗尽（reset 2026-12-20 11:08:50），
// accepted/validate主干/validate_images/repair_due/manual_repair_due/check/CLI/tests未产出，
// 本文件未接main.rs、不可挂生产。详见 frontend-20261218/加速Rust4-GLM路A.md。

// ===== 以下为工部补写段（加速Rust4集成，Muse施工，非GLM产出）=====
// 背景：GLM周/月额度429耗尽（reset 2026-12-20 11:08:50，硬停未再调），
// 上方GLM原文段（TEXT_ACTIONS/key_match/py_truthy/dict_or_none/eq_str/
// is_int/nonblank/py_len/exact_keys/allows_subscription/digest_canonical/
// context_key_ok/validate_context_files/hex_ok/image_ok）保留不重写；
// 路A拼装注所述未产出部分（accepted/validate主干/validate_images组装/
// repair_due/manual_repair_due/check分发/stdin CLI）由本段补完并接线，
// 拼装注为当时状态、已被本段取代。明标降级：主体非GLM，不冒充GLM。
//
// 输入为矩阵/薄壳共用的保类型编码 enc（scripts/matrix-goal-contract.py
// docstring）：dict 带 __dict 键值对、int/float 带 __pnum 标签（bool不算
// int、float 1.0 不算 int、大整数保 repr）、tuple 带 __tuple、其余类型
// __other_type。本段先解码为 V（Python 值域子集）再按
// backend/channels/goal_contract.py 纯函数原判定顺序与短路求值：
// validate 错误消息逐字、KeyError/AttributeError/TypeError 口径与
// str(exc) 一致。GLM 段函数在语义等价处复用（key_match/nonblank/
// validate_context_files/image_ok/exact_keys/hex_ok/allows_subscription/
// digest_canonical/py_truthy/dict_or_none/py_len/eq_str）。
// digest() 本身留 Python（canonical 化不上移，见文件头），本段只在
// accepted 内用 digest_canonical 算 output 的 sha256。
// strip 口径：Python str.strip 空白集比 Rust trim 多 \x1c-\x1f 等，
// 本段 py_nonblank 按 Python 空白集判定（GLM nonblank 为其子集、并用）。
// 已知编码残余（与 bot_quota 同口径）：__other_type 不保真（set/bytes
// 等的真值/len/相等不可知，按真值处理）、子类实例（dict/str/int 子类）
// 编码后与基类不可区分、孤立代理字符经 JSON 往返不可保真；生产输入为
// JSON 域，不受影响。

use crate::guard_evidence::{cmp_bigint, cmp_int_float};
use std::cmp::Ordering;
use std::collections::HashSet;

#[derive(Debug, Clone)]
enum V {
    Null,
    Bool(bool),
    Int(String), // canonical repr，保大整数与 type int 保真
    Float(f64),
    Str(String),
    Arr(Vec<V>),
    Tuple(Vec<V>),
    Dict(Vec<(V, V)>),
    Other(String), // __other_type 类型名，值不保真
}

struct Exc {
    ty: &'static str,
    msg: String,
}

fn value_err(msg: &str) -> Exc {
    Exc { ty: "ValueError", msg: msg.to_string() }
}

fn attr_err(type_name: &str) -> Exc {
    Exc {
        ty: "AttributeError",
        msg: format!("'{type_name}' object has no attribute 'get'"),
    }
}

fn key_err(key: &str) -> Exc {
    Exc { ty: "KeyError", msg: format!("'{key}'") }
}

fn type_name(v: &V) -> &str {
    match v {
        V::Null => "NoneType",
        V::Bool(_) => "bool",
        V::Int(_) => "int",
        V::Float(_) => "float",
        V::Str(_) => "str",
        V::Arr(_) => "list",
        V::Tuple(_) => "tuple",
        V::Dict(_) => "dict",
        V::Other(n) => n,
    }
}

// ---- enc 解码（畸形编码返回 Err，CLI 层 exit 2） ----
fn decode(v: &J, depth: usize) -> Result<V, String> {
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
                            // Python dict 语义：同键后值覆盖、保留首现位置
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
fn int_is_zero(repr: &str) -> bool {
    cmp_bigint(repr, "0") == Ordering::Equal
}

fn truthy(v: &V) -> bool {
    match v {
        V::Null => false,
        V::Bool(b) => *b,
        V::Int(r) => !int_is_zero(r),
        V::Float(f) => *f != 0.0, // nan 真值 True，与 Python 一致
        V::Str(t) => !t.is_empty(),
        V::Arr(a) => !a.is_empty(),
        V::Tuple(a) => !a.is_empty(),
        V::Dict(p) => !p.is_empty(),
        V::Other(_) => true, // 编码残余：真值不可知，按真值（fail-closed 侧）
    }
}

// 真值等价的浅层 J，供复用 GLM py_truthy/dict_or_none/py_len。
fn plain_truthy_j(v: &V) -> J {
    match v {
        V::Null => J::Null,
        V::Bool(b) => J::Bool(*b),
        V::Int(r) => J::Num(if int_is_zero(r) { 0.0 } else { 1.0 }),
        V::Float(f) => J::Num(*f),
        V::Str(t) => s(if t.is_empty() { "" } else { "x" }),
        V::Arr(a) | V::Tuple(a) => {
            J::Arr(if a.is_empty() { vec![] } else { vec![J::Null] })
        }
        V::Dict(p) => J::Obj(if p.is_empty() {
            vec![]
        } else {
            vec![("x".to_string(), J::Null)]
        }),
        V::Other(_) => J::Obj(vec![("x".to_string(), J::Null)]),
    }
}

fn num_repr(v: &V) -> Option<(&str, bool)> {
    // (int repr, 是否 bool)；Float 返回 None 另行处理
    match v {
        V::Bool(true) => Some(("1", true)),
        V::Bool(false) => Some(("0", true)),
        V::Int(r) => Some((r, false)),
        _ => None,
    }
}

fn py_eq(a: &V, b: &V) -> bool {
    // 数值跨类型相等：bool==1、int==float（大整数精确比较）、nan 不等一切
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
            (Some((r, _)), _, _, Some(f)) => {
                cmp_int_float(r, f) == Some(Ordering::Equal)
            }
            (_, Some((r, _)), Some(f), _) => {
                cmp_int_float(r, f) == Some(Ordering::Equal)
            }
            (_, _, Some(x), Some(y)) => x == y,
            _ => false,
        };
    }
    if let (Some((x, _)), Some((y, _))) = (num_repr(a), num_repr(b)) {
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

fn dict_get<'a>(pairs: &'a [(V, V)], key: &str) -> Option<&'a V> {
    pairs
        .iter()
        .find(|(k, _)| matches!(k, V::Str(t) if t == key))
        .map(|(_, val)| val)
}

fn dict_has(pairs: &[(V, V)], key: &str) -> bool {
    dict_get(pairs, key).is_some()
}

// x.get(key)：x 非 dict 抛 AttributeError（Python 口径）
fn get_of<'a>(v: &'a V, key: &str) -> Result<Option<&'a V>, Exc> {
    match v {
        V::Dict(pairs) => Ok(dict_get(pairs, key)),
        _ => Err(attr_err(type_name(v))),
    }
}

// (x or {})：假值归空 dict，真值非 dict 保留原值（后续 .get 再抛）
enum OrDict<'a> {
    Empty,
    Pairs(&'a [(V, V)]),
    NonDict(&'a V),
}

fn or_dict<'a>(v: Option<&'a V>) -> OrDict<'a> {
    let Some(v) = v else { return OrDict::Empty };
    // 复用 GLM dict_or_none/py_truthy 判真值与 dict 性，错误消息另按 Python 口径
    let plain = plain_truthy_j(v);
    match dict_or_none(Some(&plain)) {
        Ok(None) => OrDict::Empty,
        Ok(Some(_)) => match v {
            V::Dict(pairs) => OrDict::Pairs(pairs),
            _ => OrDict::NonDict(v), // Other 真值：.get 抛 AttributeError
        },
        Err(_) => OrDict::NonDict(v),
    }
}

impl<'a> OrDict<'a> {
    fn get(&self, key: &str) -> Result<Option<&'a V>, Exc> {
        match self {
            OrDict::Empty => Ok(None),
            OrDict::Pairs(pairs) => Ok(dict_get(pairs, key)),
            OrDict::NonDict(v) => Err(attr_err(type_name(v))),
        }
    }
}

fn eq_str_v(v: Option<&V>, t: &str) -> bool {
    match v {
        Some(V::Str(x)) => eq_str(Some(&J::Str(x.clone())), t),
        _ => false,
    }
}

fn is_true(v: Option<&V>) -> bool {
    matches!(v, Some(V::Bool(true)))
}

fn is_false(v: Option<&V>) -> bool {
    matches!(v, Some(V::Bool(false)))
}

// Python str.strip 空白集（str.isspace）：比 Rust trim 多 \x1c-\x1f
fn py_is_space(c: char) -> bool {
    matches!(c,
        '\u{9}'..='\u{d}' | '\u{1c}'..='\u{1f}' | ' ' | '\u{85}' | '\u{a0}'
        | '\u{1680}' | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}'
        | '\u{202f}' | '\u{205f}' | '\u{3000}')
}

fn py_nonblank(v: Option<&V>) -> bool {
    match v {
        // GLM nonblank（Rust trim，Python 空白集子集）与 Python 口径并用
        Some(V::Str(t)) => {
            nonblank(Some(&J::Str(t.clone()))) && t.chars().any(|c| !py_is_space(c))
        }
        _ => false,
    }
}

fn int_in_range(repr: &str, lo: &str, hi: &str) -> bool {
    cmp_bigint(repr, lo) != Ordering::Less && cmp_bigint(repr, hi) != Ordering::Greater
}

// len(x)：list/tuple/dict/str 可量，其余 TypeError（Python 口径）
fn py_len_v(v: &V) -> Result<usize, Exc> {
    match v {
        V::Arr(a) | V::Tuple(a) => py_len(&J::Arr(vec![J::Null; a.len()]))
            .map_err(|_| Exc { ty: "TypeError", msg: "no len()".into() }),
        V::Dict(p) => Ok(p.len()),
        V::Str(t) => py_len(&J::Str(t.clone()))
            .map_err(|_| Exc { ty: "TypeError", msg: "no len()".into() }),
        _ => Err(Exc {
            ty: "TypeError",
            msg: format!("object of type '{}' has no len()", type_name(v)),
        }),
    }
}

// ---- allows_subscription ----
fn allows_subscription_v(contract: &V) -> Result<bool, Exc> {
    match contract {
        V::Dict(pairs) => {
            // 复用 GLM allows_subscription：浅层构造只保留 allowSubscription 真值形态
            let plain = J::Obj(vec![(
                "allowSubscription".to_string(),
                match dict_get(pairs, "allowSubscription") {
                    Some(V::Bool(b)) => J::Bool(*b),
                    _ => J::Null,
                },
            )]);
            Ok(allows_subscription(&plain))
        }
        _ => Err(attr_err(type_name(contract))),
    }
}

// ---- accepted ----
fn accepted_v(task: &V) -> Result<bool, Exc> {
    let run = or_dict(get_of(task, "textExecution")?);
    let review = or_dict(run.get("review")?);
    let output = get_of(task, "result")?;
    // task["state"]：缺失 KeyError（在 run/review 取值之后，与 Python 同序）
    let state = match task {
        V::Dict(pairs) => match dict_get(pairs, "state") {
            Some(v) => Some(v),
            None => return Err(key_err("state")),
        },
        // 外审修复5: get_of 已拦非 dict; 万一到达按同口径 AttributeError fail-closed
        _ => return Err(attr_err(type_name(task))),
    };
    if !eq_str_v(state, "completed") {
        return Ok(false);
    }
    if !eq_str_v(run.get("status")?, "accepted") {
        return Ok(false);
    }
    let Some(V::Str(out)) = output else { return Ok(false) };
    if !py_nonblank(output) {
        return Ok(false);
    }
    let digest = digest_canonical(out);
    if !eq_str_v(run.get("outputDigest")?, &digest) {
        return Ok(false);
    }
    if !is_true(review.get("approved")?) {
        return Ok(false);
    }
    Ok(match (review.get("outputDigest")?, run.get("outputDigest")?) {
        (Some(a), Some(b)) => py_eq(a, b),
        _ => false,
    })
}

// ---- repair_due / manual_repair_due ----
fn limit_ok(limit: &V) -> Option<i64> {
    match limit {
        V::Int(r) if int_in_range(r, "1", "3") => r.parse().ok(),
        _ => None,
    }
}

// 两函数公共前段，严格按 Python and 短路序：goalStep→state→status→
// repairRevision==revision→approved is False→outputDigest 相等
fn repair_common(task: &V, run: &OrDict, review: &OrDict) -> Result<bool, Exc> {
    match get_of(task, "goalStep")? {
        None | Some(V::Null) => return Ok(false),
        _ => {}
    }
    let pairs = match task {
        V::Dict(p) => p,
        // 外审修复5: get_of 已拦非 dict; 万一到达按同口径 AttributeError fail-closed
        _ => return Err(attr_err(type_name(task))),
    };
    let state = match dict_get(pairs, "state") {
        Some(v) => Some(v),
        None => return Err(key_err("state")),
    };
    if !eq_str_v(state, "paused") {
        return Ok(false);
    }
    if !eq_str_v(run.get("status")?, "review_rejected") {
        return Ok(false);
    }
    let revision = match dict_get(pairs, "revision") {
        Some(v) => v,
        None => return Err(key_err("revision")),
    };
    match run.get("repairRevision")? {
        Some(rr) if py_eq(rr, revision) => {}
        _ => return Ok(false),
    }
    if !is_false(review.get("approved")?) {
        return Ok(false);
    }
    Ok(match (review.get("outputDigest")?, run.get("outputDigest")?) {
        (Some(a), Some(b)) => py_eq(a, b),
        (None, None) => true, // None == None
        _ => false,
    })
}

fn history_lt(task: &V, limit: i64) -> Result<bool, Exc> {
    match get_of(task, "textAttemptHistory")? {
        None => Ok(0 < limit),
        Some(v) => Ok((py_len_v(v)? as i64) < limit),
    }
}

fn repair_due_v(task: &V, limit: &V) -> Result<bool, Exc> {
    let Some(limit) = limit_ok(limit) else { return Ok(false) };
    let run = or_dict(get_of(task, "textExecution")?);
    let review = or_dict(run.get("review")?);
    let evidence = or_dict(review.get("modelEvidence")?);
    let marker = or_dict(run.get("autoReview")?);
    if !repair_common(task, &run, &review)? {
        return Ok(false);
    }
    let decision = evidence.get("decision")?;
    if !eq_str_v(decision, "conditional") && !eq_str_v(decision, "reject") {
        return Ok(false);
    }
    if !eq_str_v(marker.get("status")?, "recorded") {
        return Ok(false);
    }
    let invocation_eq = match (marker.get("invocation")?, evidence.get("invocation")?) {
        (Some(a), Some(b)) => py_eq(a, b),
        (None, None) => true,
        _ => false,
    };
    if !invocation_eq {
        return Ok(false);
    }
    history_lt(task, limit)
}

fn manual_repair_due_v(task: &V, limit: &V) -> Result<bool, Exc> {
    let Some(limit) = limit_ok(limit) else { return Ok(false) };
    let run = or_dict(get_of(task, "textExecution")?);
    let review = or_dict(run.get("review")?);
    // method = review.get("method", "model" if review.get("modelEvidence") else "operator")
    let model_evidence = review.get("modelEvidence")?;
    let method = match review.get("method")? {
        Some(m) => Some(m.clone()),
        None => Some(V::Str(
            if model_evidence.map_or(false, truthy) { "model" } else { "operator" }
                .to_string(),
        )),
    };
    if !repair_common(task, &run, &review)? {
        return Ok(false);
    }
    if !eq_str_v(method.as_ref(), "operator") {
        return Ok(false);
    }
    if model_evidence.map_or(false, truthy) {
        return Ok(false);
    }
    if !matches!(review.get("reviewer")?, Some(V::Str(_))) {
        return Ok(false);
    }
    if !py_nonblank(review.get("evidence")?) {
        return Ok(false);
    }
    history_lt(task, limit)
}

// ---- validate ----
enum Permits {
    All,
    None_,
    Pairs(Vec<(String, String)>),
}

impl Permits {
    fn allows(&self, seat: &str, action: &str) -> bool {
        match self {
            Permits::All => true,
            Permits::None_ => false,
            Permits::Pairs(pairs) => {
                pairs.iter().any(|(s, a)| s == seat && a == action)
            }
        }
    }
}

fn shallow_j(v: &V) -> J {
    // 供 GLM image_ok/exact_keys/validate_context_files 的浅层形态：
    // str/bool 原样、int 转 Num（大整数转 inf 使 is_int 判假）、其余 Null
    match v {
        V::Str(t) => J::Str(t.clone()),
        V::Bool(b) => J::Bool(*b),
        V::Int(r) => match r.parse::<i64>() {
            Ok(n) => J::Num(n as f64),
            Err(_) => J::Num(f64::INFINITY),
        },
        _ => J::Null,
    }
}

fn image_ok_v(i: &V) -> bool {
    let V::Dict(pairs) = i else { return false };
    if pairs.iter().any(|(k, _)| !matches!(k, V::Str(_))) {
        return false; // set(i) 含非 str 键，必 != 必填集
    }
    let plain = J::Obj(
        pairs
            .iter()
            .map(|(k, val)| match k {
                V::Str(t) => (t.clone(), shallow_j(val)),
                // 外审修复5: 上方已验全 str 键; 哨兵键使 image_ok 必假(fail-closed), 不 panic
                _ => ("\u{0}non-str-key".to_string(), shallow_j(val)),
            })
            .collect(),
    );
    image_ok(&plain)
}

fn validate_v(contract: &V, permits: &Permits) -> Result<bool, Exc> {
    const FIELDS: [&str; 10] = [
        "requestId", "authorizationRef", "originalInput", "objective",
        "boundaries", "acceptance", "expiresAt", "maxDispatches",
        "retryDelaySec", "steps",
    ];
    const OPTIONAL: [&str; 4] =
        ["allowSubscription", "contextFiles", "images", "imageScope"];
    let pairs = match contract {
        V::Dict(p) => p,
        _ => return Err(value_err("invalid goal contract fields")),
    };
    let fields_ok = FIELDS.iter().all(|f| dict_has(pairs, f))
        && pairs.iter().all(|(k, _)| match k {
            V::Str(t) => FIELDS.contains(&t.as_str()) || OPTIONAL.contains(&t.as_str()),
            _ => false,
        });
    if !fields_ok {
        return Err(value_err("invalid goal contract fields"));
    }
    // contextFiles（缺省 {}）
    if let Some(files) = dict_get(pairs, "contextFiles") {
        let plain_files = match files {
            V::Dict(fp) if fp.iter().all(|(k, _)| matches!(k, V::Str(_))) => J::Obj(
                fp.iter()
                    .map(|(k, val)| match k {
                        V::Str(t) => (t.clone(), shallow_j(val)),
                        // 外审修复5: 守卫已验全 str 键; 哨兵键走校验必拒(fail-closed)
                        _ => ("\u{0}non-str-key".to_string(), shallow_j(val)),
                    })
                    .collect(),
            ),
            V::Dict(_) => return Err(value_err("invalid scoped text context")),
            _ => shallow_j(files),
        };
        let plain_contract =
            J::Obj(vec![("contextFiles".to_string(), plain_files)]);
        validate_context_files(&plain_contract)
            .map_err(|m| Exc { ty: "ValueError", msg: m })?;
    }
    // images（缺省 []）+ imageScope
    let empty: Vec<V> = Vec::new();
    let images: &Vec<V> = match dict_get(pairs, "images") {
        None => &empty,
        Some(V::Arr(a)) => a,
        Some(_) => return Err(value_err("invalid image references")),
    };
    if images.len() > 4 || images.iter().any(|i| !image_ok_v(i)) {
        return Err(value_err("invalid image references"));
    }
    let total_bytes: i64 = images
        .iter()
        .map(|i| match i {
            V::Dict(p) => match dict_get(p, "bytes") {
                Some(V::Int(r)) => r.parse::<i64>().unwrap_or(i64::MAX),
                _ => 0,
            },
            _ => 0,
        })
        .sum();
    if total_bytes > 8 * 1024 * 1024 {
        return Err(value_err("invalid image references"));
    }
    let mut ids = HashSet::new();
    for i in images {
        if let V::Dict(p) = i {
            if let Some(V::Str(id)) = dict_get(p, "id") {
                ids.insert(id.as_str());
            }
        }
    }
    if ids.len() != images.len() {
        return Err(value_err("duplicate image references"));
    }
    if !images.is_empty() {
        if !hex_ok(
            dict_get(pairs, "imageScope").map(shallow_j).as_ref(),
            64,
        ) {
            return Err(value_err("missing image authorization scope"));
        }
    } else if dict_has(pairs, "imageScope") {
        return Err(value_err("missing image authorization scope"));
    }
    if let Some(v) = dict_get(pairs, "allowSubscription") {
        if !matches!(v, V::Bool(_)) {
            return Err(value_err(
                "explicit boolean subscription authorization required",
            ));
        }
    }
    match dict_get(pairs, "requestId") {
        Some(V::Str(t)) if key_match(t) => {}
        _ => return Err(value_err("invalid request ID")),
    }
    for k in ["authorizationRef", "originalInput", "objective", "boundaries", "acceptance"] {
        if !py_nonblank(dict_get(pairs, k)) {
            return Err(Exc {
                ty: "ValueError",
                msg: format!("missing goal field: {k}"),
            });
        }
    }
    // math.isfinite(int) 先转 float：abs >= 2^1024-2^970 抛 OverflowError
    // （探针实测边界），在 maxDispatches/retryDelaySec 判定之前求值
    if let Some(V::Int(r)) = dict_get(pairs, "expiresAt") {
        const OVERFLOW_AT: &str = "179769313486231580793728971405303415079934132710037826936173778980444968292764750946649017977587207096330286416692887910946555547851940402630657488671505820681908902000708383676273854845817711531764475730270069855571366959622842914819860834936475292719074168444365510704342711559699508093042880177904174497792";
        if cmp_bigint(r.trim_start_matches('-'), OVERFLOW_AT) != Ordering::Less {
            return Err(Exc {
                ty: "OverflowError",
                msg: "int too large to convert to float".into(),
            });
        }
    }
    let expires_ok = match dict_get(pairs, "expiresAt") {
        Some(V::Int(_)) => true,
        Some(V::Float(f)) => f.is_finite(),
        _ => false,
    };
    let max_dispatches = match dict_get(pairs, "maxDispatches") {
        Some(V::Int(r)) if int_in_range(r, "1", "10000") => {
            r.parse::<i64>().unwrap_or(0)
        }
        _ => 0,
    };
    let retry_ok = matches!(
        dict_get(pairs, "retryDelaySec"),
        Some(V::Int(r)) if int_in_range(r, "30", "86400")
    );
    if !expires_ok || max_dispatches == 0 || !retry_ok {
        return Err(value_err("invalid bounded execution policy"));
    }
    let steps: &Vec<V> = match dict_get(pairs, "steps") {
        Some(V::Arr(a)) if (1..=100).contains(&a.len()) => a,
        _ => return Err(value_err("expected 1–100 explicit text steps")),
    };
    let mut by_key: Vec<(String, Vec<String>)> = Vec::new();
    for step in steps {
        let sp = match step {
            V::Dict(p) => p,
            _ => return Err(value_err("invalid step fields")),
        };
        if sp.iter().any(|(k, _)| !matches!(k, V::Str(_))) {
            return Err(value_err("invalid step fields"));
        }
        let plain_step = J::Obj(
            sp.iter()
                .map(|(k, _)| match k {
                    V::Str(t) => (t.clone(), J::Null),
                    // 外审修复5: 上方已验全 str 键; 哨兵键使 exact_keys 必假(fail-closed)
                    _ => ("\u{0}non-str-key".to_string(), J::Null),
                })
                .collect(),
        );
        if !exact_keys(
            &plain_step,
            &["key", "seat", "action", "instruction", "effort", "dependsOn"],
            &[],
        ) {
            return Err(value_err("invalid step fields"));
        }
        for k in ["key", "seat", "action", "instruction", "effort"] {
            if !py_nonblank(dict_get(sp, k)) {
                return Err(value_err("invalid step text"));
            }
        }
        let key = match dict_get(sp, "key") {
            Some(V::Str(t)) => t.clone(),
            // 外审修复5: py_nonblank 已验 str; 万一到达按同口径 invalid step text 拒
            _ => return Err(value_err("invalid step text")),
        };
        if !key_match(&key) || by_key.iter().any(|(k, _)| *k == key) {
            return Err(value_err("duplicate or invalid step key"));
        }
        let seat = match dict_get(sp, "seat") {
            Some(V::Str(t)) => t.as_str(),
            _ => return Err(value_err("invalid step text")), // 外审修复5: 同上 fail-closed
        };
        let action = match dict_get(sp, "action") {
            Some(V::Str(t)) => t.as_str(),
            _ => return Err(value_err("invalid step text")), // 外审修复5: 同上 fail-closed
        };
        if !TEXT_ACTIONS.contains(&action) || !permits.allows(seat, action) {
            return Err(value_err("step is outside bounded text role"));
        }
        let deps: Vec<String> = match dict_get(sp, "dependsOn") {
            Some(V::Arr(a))
                if a.iter().all(|d| matches!(d, V::Str(_))) =>
            {
                let deps: Vec<String> = a
                    .iter()
                    .map(|d| match d {
                        V::Str(t) => t.clone(),
                        // 外审修复5: 守卫已验全 str; 哨兵依赖后段未知依赖必拒(fail-closed)
                        _ => "\u{0}non-str-dep".to_string(),
                    })
                    .collect();
                let mut seen = HashSet::new();
                if !deps.iter().all(|d| seen.insert(d.as_str())) {
                    return Err(value_err("invalid dependencies"));
                }
                deps
            }
            _ => return Err(value_err("invalid dependencies")),
        };
        by_key.push((key, deps));
    }
    if by_key
        .iter()
        .any(|(_, deps)| deps.iter().any(|d| !by_key.iter().any(|(k, _)| k == d)))
    {
        return Err(value_err("dependency outside this goal"));
    }
    let mut remaining: HashSet<&str> =
        by_key.iter().map(|(k, _)| k.as_str()).collect();
    while !remaining.is_empty() {
        let ready: Vec<&str> = by_key
            .iter()
            .filter(|(k, deps)| {
                remaining.contains(k.as_str())
                    && !deps.iter().any(|d| remaining.contains(d.as_str()))
            })
            .map(|(k, _)| k.as_str())
            .collect();
        if ready.is_empty() {
            return Err(value_err("dependency cycle"));
        }
        for k in ready {
            remaining.remove(k);
        }
    }
    if max_dispatches < steps.len() as i64 {
        return Err(value_err("dispatch cap below minimum step count"));
    }
    Ok(true)
}

// ---- check 分发 + stdin CLI ----
// 协议（与 scripts/matrix-goal-contract.py docstring 对齐）：
// stdin {"cases":[...]} -> stdout {"ok":true,"results":[...]} 等长；
// result {"status":"ok","value":bool} |
//        {"status":"error","errorType":t,"error":m}；
// kind: validate(contract,permits)/allows_subscription(contract)/
//       accepted(task)/repair_due(task,limit)/
//       manual_repair_due(task,limit)/key_match(value)。
// permits: "all"/"none"/[[seat,action],...]。结构畸形 exit 2。
fn parse_permits(v: &J) -> Result<Permits, String> {
    match v {
        J::Str(t) if t == "all" => Ok(Permits::All),
        J::Str(t) if t == "none" => Ok(Permits::None_),
        J::Arr(items) => {
            let mut pairs = Vec::new();
            for item in items {
                match item {
                    J::Arr(pair) if pair.len() == 2 => match (&pair[0], &pair[1]) {
                        (J::Str(seat), J::Str(action)) => {
                            pairs.push((seat.clone(), action.clone()))
                        }
                        _ => return Err("permits 对须为 [str,str]".into()),
                    },
                    _ => return Err("permits 对须为 [seat,action]".into()),
                }
            }
            Ok(Permits::Pairs(pairs))
        }
        _ => Err("permits 须为 all/none/对数组".into()),
    }
}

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
    let result: Result<bool, Exc> = match kind {
        "validate" => {
            let contract = field("contract")?;
            let permits = match case.get("permits") {
                Some(p) => parse_permits(p)?,
                None => return Err("case 缺字段 permits".into()),
            };
            validate_v(&contract, &permits)
        }
        "allows_subscription" => allows_subscription_v(&field("contract")?),
        "accepted" => accepted_v(&field("task")?),
        "repair_due" => repair_due_v(&field("task")?, &field("limit")?),
        "manual_repair_due" => {
            manual_repair_due_v(&field("task")?, &field("limit")?)
        }
        "key_match" => Ok(match field("value")? {
            V::Str(t) => key_match(&t),
            _ => false,
        }),
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(match result {
        Ok(value) => obj(vec![("status", s("ok")), ("value", J::Bool(value))]),
        Err(e) => obj(vec![
            ("status", s("error")),
            ("errorType", s(e.ty)),
            ("error", s(&e.msg)),
        ]),
    })
}

pub fn goal_contract_check_stdin_cli() -> ExitCode {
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
