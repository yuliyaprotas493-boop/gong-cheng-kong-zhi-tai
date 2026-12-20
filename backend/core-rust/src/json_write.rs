// JSON 紧凑序列化 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json::J;

#[inline]
pub(crate) fn push_u64(mut n: u64, out: &mut String) {
    let mut buf = [0u8; 20];
    let mut i = 20;
    if n == 0 {
        out.push('0');
        return;
    }
    while n > 0 {
        i -= 1;
        buf[i] = b'0' + (n % 10) as u8;
        n /= 10;
    }
    // SAFETY: buf[i..] is pure ASCII digits
    out.push_str(unsafe { std::str::from_utf8_unchecked(&buf[i..]) });
}
#[inline]
pub(crate) fn push_i64(n: i64, out: &mut String) {
    if n < 0 {
        out.push('-');
        push_u64(n.wrapping_neg() as u64, out);
    } else {
        push_u64(n as u64, out);
    }
}
#[inline]
pub(crate) fn esc(s: &str, out: &mut String) {
    out.push('"');
    let b = s.as_bytes();
    let mut start = 0;
    for (i, &c) in b.iter().enumerate() {
        if c < 0x20 || c == b'"' || c == b'\\' {
            if start < i {
                out.push_str(&s[start..i]);
            }
            match c {
                b'"' => out.push_str("\\\""),
                b'\\' => out.push_str("\\\\"),
                b'\n' => out.push_str("\\n"),
                b'\r' => out.push_str("\\r"),
                b'\t' => out.push_str("\\t"),
                _ => {
                    use std::fmt::Write;
                    let _ = write!(out, "\\u{:04x}", c);
                }
            }
            start = i + 1;
        }
    }
    if start < b.len() {
        out.push_str(&s[start..]);
    }
    out.push('"');
}
pub(crate) fn dump(v: &J, out: &mut String) {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        J::Num(n) => {
            if n.fract() == 0.0 && n.abs() < 9e15 {
                push_i64(*n as i64, out);
            } else {
                use std::fmt::Write;
                let _ = write!(out, "{n}");
            }
        }
        J::Str(s) => esc(s, out),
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
                esc(k, out);
                out.push(':');
                dump(x, out);
            }
            out.push('}');
        }
    }
}
pub(crate) fn to_string_with_cap(v: &J, cap: usize) -> String {
    let mut s = String::with_capacity(cap);
    dump(v, &mut s);
    s
}
pub(crate) fn to_string(v: &J) -> String {
    to_string_with_cap(v, 512)
}
pub(crate) fn obj(pairs: Vec<(&str, J)>) -> J {
    J::Obj(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}
pub(crate) fn s(v: &str) -> J {
    J::Str(v.to_string())
}
