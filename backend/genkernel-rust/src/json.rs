//! 最小零依赖 JSON 解析与序列化。深度上限防栈溢出，超限 fail-closed。
//! 数字保留原文：预算/费用一律按整数微单位处理，不经 f64 丢失精度。

#[derive(Debug, Clone, PartialEq)]
pub enum J {
    Null,
    Bool(bool),
    Num(String),
    Str(String),
    Arr(Vec<J>),
    Obj(Vec<(String, J)>),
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
    /// 非负整数字面量（不接受小数、指数、前导零、负号）。
    pub fn as_u64(&self) -> Option<u64> {
        match self {
            J::Num(n) => {
                if n.is_empty() || !n.bytes().all(|b| b.is_ascii_digit()) {
                    return None;
                }
                if n.len() > 1 && n.starts_with('0') {
                    return None;
                }
                n.parse::<u64>().ok()
            }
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

const MAX_DEPTH: usize = 128;

struct P<'a> {
    b: &'a [u8],
    i: usize,
    depth: usize,
}

impl<'a> P<'a> {
    fn ws(&mut self) {
        while self.i < self.b.len() && matches!(self.b[self.i], b' ' | b'\t' | b'\n' | b'\r') {
            self.i += 1;
        }
    }
    fn peek(&self) -> Option<u8> {
        self.b.get(self.i).copied()
    }
    fn val(&mut self) -> Result<J, String> {
        self.depth += 1;
        if self.depth > MAX_DEPTH {
            return Err(format!("JSON 嵌套过深 @{}", self.i));
        }
        self.ws();
        let r = match self.peek() {
            Some(b'{') => self.object(),
            Some(b'[') => self.array(),
            Some(b'"') => self.string().map(J::Str),
            Some(b't') => self.lit("true", J::Bool(true)),
            Some(b'f') => self.lit("false", J::Bool(false)),
            Some(b'n') => self.lit("null", J::Null),
            Some(c) if c == b'-' || c.is_ascii_digit() => self.number(),
            _ => Err(format!("非法 JSON @{}", self.i)),
        };
        self.depth -= 1;
        r
    }
    fn lit(&mut self, w: &str, v: J) -> Result<J, String> {
        if self.b[self.i..].starts_with(w.as_bytes()) {
            self.i += w.len();
            Ok(v)
        } else {
            Err(format!("非法字面量 @{}", self.i))
        }
    }
    fn number(&mut self) -> Result<J, String> {
        let start = self.i;
        if self.peek() == Some(b'-') {
            self.i += 1;
        }
        let ds = self.i;
        while matches!(self.peek(), Some(c) if c.is_ascii_digit()) {
            self.i += 1;
        }
        if self.i == ds {
            return Err(format!("非法数字 @{}", start));
        }
        if self.b[ds] == b'0' && self.i - ds > 1 {
            return Err(format!("数字前导零 @{}", start));
        }
        if self.peek() == Some(b'.') {
            self.i += 1;
            let fs = self.i;
            while matches!(self.peek(), Some(c) if c.is_ascii_digit()) {
                self.i += 1;
            }
            if self.i == fs {
                return Err(format!("非法小数 @{}", start));
            }
        }
        if matches!(self.peek(), Some(b'e') | Some(b'E')) {
            self.i += 1;
            if matches!(self.peek(), Some(b'+') | Some(b'-')) {
                self.i += 1;
            }
            let es = self.i;
            while matches!(self.peek(), Some(c) if c.is_ascii_digit()) {
                self.i += 1;
            }
            if self.i == es {
                return Err(format!("非法指数 @{}", start));
            }
        }
        Ok(J::Num(std::str::from_utf8(&self.b[start..self.i]).unwrap().to_string()))
    }
    fn hex4(&mut self) -> Result<u32, String> {
        if self.i + 4 > self.b.len() {
            return Err("unicode 转义不完整".into());
        }
        let mut v = 0u32;
        for _ in 0..4 {
            let c = self.b[self.i];
            let d = match c {
                b'0'..=b'9' => c - b'0',
                b'a'..=b'f' => c - b'a' + 10,
                b'A'..=b'F' => c - b'A' + 10,
                _ => return Err(format!("非法 unicode 转义 @{}", self.i)),
            };
            v = v * 16 + d as u32;
            self.i += 1;
        }
        Ok(v)
    }
    fn string(&mut self) -> Result<String, String> {
        self.i += 1;
        let mut out: Vec<u8> = Vec::new();
        loop {
            let c = match self.peek() {
                Some(c) => c,
                None => return Err("字符串未闭合".into()),
            };
            self.i += 1;
            match c {
                b'"' => break,
                b'\\' => {
                    let e = self.peek().ok_or("转义未完成")?;
                    self.i += 1;
                    match e {
                        b'"' => out.push(b'"'),
                        b'\\' => out.push(b'\\'),
                        b'/' => out.push(b'/'),
                        b'b' => out.push(8),
                        b'f' => out.push(12),
                        b'n' => out.push(b'\n'),
                        b'r' => out.push(b'\r'),
                        b't' => out.push(b'\t'),
                        b'u' => {
                            let mut cp = self.hex4()?;
                            if (0xD800..0xDC00).contains(&cp) {
                                if self.b[self.i..].starts_with(b"\\u") {
                                    self.i += 2;
                                    let lo = self.hex4()?;
                                    if (0xDC00..0xE000).contains(&lo) {
                                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                                    } else {
                                        return Err("非法低代理".into());
                                    }
                                } else {
                                    return Err("孤立高代理".into());
                                }
                            } else if (0xDC00..0xE000).contains(&cp) {
                                return Err("孤立低代理".into());
                            }
                            let ch = char::from_u32(cp).ok_or("非法码点")?;
                            let mut buf = [0u8; 4];
                            out.extend_from_slice(ch.encode_utf8(&mut buf).as_bytes());
                        }
                        _ => return Err(format!("非法转义 @{}", self.i)),
                    }
                }
                c if c < 0x20 => return Err(format!("字符串含控制字符 @{}", self.i)),
                c => out.push(c),
            }
        }
        String::from_utf8(out).map_err(|_| "字符串非 UTF-8".to_string())
    }
    fn array(&mut self) -> Result<J, String> {
        self.i += 1;
        let mut v = Vec::new();
        self.ws();
        if self.peek() == Some(b']') {
            self.i += 1;
            return Ok(J::Arr(v));
        }
        loop {
            v.push(self.val()?);
            self.ws();
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b']') => {
                    self.i += 1;
                    return Ok(J::Arr(v));
                }
                _ => return Err(format!("数组缺少 , 或 ] @{}", self.i)),
            }
        }
    }
    fn object(&mut self) -> Result<J, String> {
        self.i += 1;
        let mut m: Vec<(String, J)> = Vec::new();
        self.ws();
        if self.peek() == Some(b'}') {
            self.i += 1;
            return Ok(J::Obj(m));
        }
        loop {
            self.ws();
            if self.peek() != Some(b'"') {
                return Err(format!("对象键必须是字符串 @{}", self.i));
            }
            let k = self.string()?;
            if m.iter().any(|(a, _)| *a == k) {
                return Err(format!("对象重复键: {}", k));
            }
            self.ws();
            if self.peek() != Some(b':') {
                return Err(format!("对象缺少 : @{}", self.i));
            }
            self.i += 1;
            let v = self.val()?;
            m.push((k, v));
            self.ws();
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b'}') => {
                    self.i += 1;
                    return Ok(J::Obj(m));
                }
                _ => return Err(format!("对象缺少 , 或 }} @{}", self.i)),
            }
        }
    }
}

pub fn parse(src: &str) -> Result<J, String> {
    let src = src.strip_prefix('\u{feff}').unwrap_or(src);
    let mut p = P { b: src.as_bytes(), i: 0, depth: 0 };
    let v = p.val()?;
    p.ws();
    if p.i != p.b.len() {
        return Err(format!("JSON 末尾有多余内容 @{}", p.i));
    }
    Ok(v)
}

fn esc(v: &str, out: &mut String) {
    out.push('"');
    for c in v.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

pub fn dump(v: &J, out: &mut String) {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(true) => out.push_str("true"),
        J::Bool(false) => out.push_str("false"),
        J::Num(n) => out.push_str(n),
        J::Str(x) => esc(x, out),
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
                esc(&m[k].0, out);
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
