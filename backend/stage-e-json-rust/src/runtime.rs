//! 第 3 路 gen-runtime 的兼容外观：保持原 json.rs 的公开 API（Json、parse、compact/pretty 输出），
//! 解析与数字语义来自共享核心。对象按键排序输出（与原 BTreeMap 行为一致）。
//! 数字以共享 Number 保存：整数字面量精确到 u64/i64，as_u64 不再经过 f64。
use crate::parse::{self, escape_into, Number, Value};
use std::fmt::Write as _;

#[derive(Debug, Clone, PartialEq)]
pub enum Json {
    Null,
    Bool(bool),
    Num(Number),
    Str(String),
    Arr(Vec<Json>),
    Obj(Vec<(String, Json)>),
}

fn from_value(v: Value) -> Json {
    match v {
        Value::Null => Json::Null,
        Value::Bool(b) => Json::Bool(b),
        Value::Num(n) => Json::Num(n),
        Value::Str(s) => Json::Str(s),
        Value::Arr(a) => Json::Arr(a.into_iter().map(from_value).collect()),
        Value::Obj(m) => Json::Obj(m.into_iter().map(|(k, v)| (k, from_value(v))).collect()),
    }
}

impl Json {
    pub fn obj() -> Json {
        Json::Obj(Vec::new())
    }
    pub fn s(v: impl Into<String>) -> Json {
        Json::Str(v.into())
    }
    pub fn n(v: impl Into<f64>) -> Json {
        Json::Num(Number::from_f64(v.into()))
    }
    pub fn set(&mut self, k: &str, v: Json) {
        if let Json::Obj(m) = self {
            match m.iter_mut().find(|(a, _)| a == k) {
                Some(slot) => slot.1 = v,
                None => m.push((k.to_string(), v)),
            }
        }
    }
    pub fn get(&self, k: &str) -> Option<&Json> {
        match self {
            Json::Obj(m) => m.iter().find(|(a, _)| a == k).map(|(_, v)| v),
            _ => None,
        }
    }
    pub fn as_str(&self) -> Option<&str> {
        match self {
            Json::Str(s) => Some(s),
            _ => None,
        }
    }
    pub fn as_f64(&self) -> Option<f64> {
        match self {
            Json::Num(n) => Some(n.as_f64()),
            _ => None,
        }
    }
    /// 精确非负整数字面量；超过 2^53 也不丢精度。小数字面量返回 None。
    pub fn as_u64(&self) -> Option<u64> {
        match self {
            Json::Num(n) => n.as_u64(),
            _ => None,
        }
    }
    pub fn as_bool(&self) -> Option<bool> {
        match self {
            Json::Bool(b) => Some(*b),
            _ => None,
        }
    }
    pub fn as_arr(&self) -> Option<&Vec<Json>> {
        match self {
            Json::Arr(a) => Some(a),
            _ => None,
        }
    }
    pub fn str_list(&self, k: &str) -> Option<Vec<String>> {
        self.get(k)?.as_arr().map(|a| a.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect())
    }
    pub fn to_string_compact(&self) -> String {
        let mut out = String::new();
        self.write(&mut out, None, 0);
        out
    }
    pub fn to_string_pretty(&self) -> String {
        let mut out = String::new();
        self.write(&mut out, Some(2), 0);
        out
    }
    fn write(&self, out: &mut String, indent: Option<usize>, depth: usize) {
        match self {
            Json::Null => out.push_str("null"),
            Json::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
            Json::Num(n) => {
                let _ = write!(out, "{}", n.lexeme());
            }
            Json::Str(s) => escape_into(s, out),
            Json::Arr(a) => {
                if a.is_empty() {
                    out.push_str("[]");
                    return;
                }
                out.push('[');
                for (i, v) in a.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    newline_indent(out, indent, depth + 1);
                    v.write(out, indent, depth + 1);
                }
                newline_indent(out, indent, depth);
                out.push(']');
            }
            Json::Obj(m) => {
                if m.is_empty() {
                    out.push_str("{}");
                    return;
                }
                let mut idx: Vec<usize> = (0..m.len()).collect();
                idx.sort_by(|&a, &b| m[a].0.cmp(&m[b].0));
                out.push('{');
                for (i, &k) in idx.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    newline_indent(out, indent, depth + 1);
                    escape_into(&m[k].0, out);
                    out.push(':');
                    if indent.is_some() {
                        out.push(' ');
                    }
                    m[k].1.write(out, indent, depth + 1);
                }
                newline_indent(out, indent, depth);
                out.push('}');
            }
        }
    }
}

fn newline_indent(out: &mut String, indent: Option<usize>, depth: usize) {
    if let Some(n) = indent {
        out.push('\n');
        for _ in 0..n * depth {
            out.push(' ');
        }
    }
}

pub fn parse(input: &str) -> Result<Json, String> {
    parse::parse(input).map(from_value)
}
