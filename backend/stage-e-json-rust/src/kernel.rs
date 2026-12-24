//! 第 1 路 genkernel 的兼容外观：保持原 json.rs 的公开 API（J、s、n、b、arr_str、canonical、to_string），
//! 解析与数字语义全部来自共享核心。J::Num 仍携带原始字面量字符串，因此规范化摘要与收敛前逐字节一致。
use crate::parse::{self, Number, Value};

#[derive(Debug, Clone, PartialEq)]
pub enum J {
    Null,
    Bool(bool),
    Num(String),
    Str(String),
    Arr(Vec<J>),
    Obj(Vec<(String, J)>),
}

fn from_value(v: Value) -> J {
    match v {
        Value::Null => J::Null,
        Value::Bool(b) => J::Bool(b),
        Value::Num(n) => J::Num(n.lexeme().to_string()),
        Value::Str(s) => J::Str(s),
        Value::Arr(a) => J::Arr(a.into_iter().map(from_value).collect()),
        Value::Obj(m) => J::Obj(m.into_iter().map(|(k, v)| (k, from_value(v))).collect()),
    }
}

impl J {
    pub fn get(&self, k: &str) -> Option<&J> {
        match self {
            J::Obj(m) => m.iter().find(|(a, _)| a == k).map(|(_, v)| v),
            _ => None,
        }
    }
    pub fn as_str(&self) -> Option<&str> {
        match self {
            J::Str(s) => Some(s),
            _ => None,
        }
    }
    pub fn as_arr(&self) -> Option<&[J]> {
        match self {
            J::Arr(a) => Some(a),
            _ => None,
        }
    }
    pub fn as_bool(&self) -> Option<bool> {
        match self {
            J::Bool(b) => Some(*b),
            _ => None,
        }
    }
    /// 非负整数字面量（不接受小数、指数、负号）；精确到 u64，不经 f64。
    pub fn as_u64(&self) -> Option<u64> {
        match self {
            J::Num(n) => Number::from_lexeme(n).ok().and_then(|x| x.as_u64()),
            _ => None,
        }
    }
    pub fn keys(&self) -> Vec<&str> {
        match self {
            J::Obj(m) => m.iter().map(|(k, _)| k.as_str()).collect(),
            _ => vec![],
        }
    }
}

pub fn s(v: &str) -> J {
    J::Str(v.to_string())
}
pub fn n(v: u64) -> J {
    J::Num(v.to_string())
}
pub fn b(v: bool) -> J {
    J::Bool(v)
}
pub fn arr_str(v: &[String]) -> J {
    J::Arr(v.iter().map(|x| J::Str(x.clone())).collect())
}

pub fn parse(src: &str) -> Result<J, String> {
    parse::parse(src).map(from_value)
}

pub fn dump(v: &J, out: &mut String) {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(true) => out.push_str("true"),
        J::Bool(false) => out.push_str("false"),
        J::Num(n) => out.push_str(n),
        J::Str(x) => parse::escape_into(x, out),
        J::Arr(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                dump(x, out);
            }
            out.push(']');
        }
        J::Obj(m) => {
            out.push('{');
            for (i, (k, x)) in m.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                parse::escape_into(k, out);
                out.push(':');
                dump(x, out);
            }
            out.push('}');
        }
    }
}

/// 规范化序列化：对象键排序，用于摘要。
pub fn canonical(v: &J, out: &mut String) {
    match v {
        J::Obj(m) => {
            let mut idx: Vec<usize> = (0..m.len()).collect();
            idx.sort_by(|&a, &c| m[a].0.cmp(&m[c].0));
            out.push('{');
            for (i, &k) in idx.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                parse::escape_into(&m[k].0, out);
                out.push(':');
                canonical(&m[k].1, out);
            }
            out.push('}');
        }
        J::Arr(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                canonical(x, out);
            }
            out.push(']');
        }
        other => dump(other, out),
    }
}

pub fn to_string(v: &J) -> String {
    let mut o = String::new();
    dump(v, &mut o);
    o
}
