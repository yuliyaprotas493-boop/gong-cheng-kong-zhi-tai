//! Stage E 共享零依赖 JSON 基础库：严格解析（RFC 8259 语法）+ 统一数字语义。
//!
//! 数字统一表示为 Number：保留原文，同时区分
//! - 整数字面量（无小数点、无指数）：精确保存为 i64；大于 i64::MAX 且不超过 u64::MAX 的保存为 u64；
//!   超出 u64::MAX 或小于 i64::MIN 的整数字面量直接拒绝（不悄悄转成浮点丢精度）；
//! - 小数 / 指数字面量：保存为有限 f64，溢出为无穷大时拒绝。
//! 语法非法（前导零、1.、.5、+1、1e、--1 等）一律拒绝。

pub const MAX_DEPTH: usize = 128;

#[derive(Debug, Clone, PartialEq)]
pub struct Number {
    raw: String,
    kind: NumKind,
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum NumKind {
    I64(i64),
    /// 仅用于 i64::MAX < v <= u64::MAX 的正整数
    U64(u64),
    F64(f64),
}

impl Number {
    pub fn from_lexeme(raw: &str) -> Result<Number, String> {
        let is_float = raw.bytes().any(|b| matches!(b, b'.' | b'e' | b'E'));
        let kind = if is_float {
            let f: f64 = raw.parse().map_err(|_| format!("非法数字 {}", raw))?;
            if !f.is_finite() {
                return Err(format!("数字溢出 {}", raw));
            }
            NumKind::F64(f)
        } else if let Ok(i) = raw.parse::<i64>() {
            NumKind::I64(i)
        } else if !raw.starts_with('-') {
            NumKind::U64(raw.parse::<u64>().map_err(|_| format!("整数超出 u64 范围 {}", raw))?)
        } else {
            return Err(format!("整数超出 i64 范围 {}", raw));
        };
        Ok(Number { raw: raw.to_string(), kind })
    }
    pub fn from_u64(v: u64) -> Number {
        let kind = if v <= i64::MAX as u64 { NumKind::I64(v as i64) } else { NumKind::U64(v) };
        Number { raw: v.to_string(), kind }
    }
    pub fn from_i64(v: i64) -> Number {
        Number { raw: v.to_string(), kind: NumKind::I64(v) }
    }
    pub fn from_f64(v: f64) -> Number {
        if v.is_finite() && v.fract() == 0.0 && v.abs() < 9.0e15 {
            return Number::from_i64(v as i64);
        }
        if !v.is_finite() {
            return Number { raw: "null".to_string(), kind: NumKind::F64(0.0) };
        }
        Number { raw: format!("{}", v), kind: NumKind::F64(v) }
    }
    /// 原始字面量（序列化时原样输出，保证摘要稳定）。
    pub fn lexeme(&self) -> &str {
        &self.raw
    }
    pub fn is_integer(&self) -> bool {
        !matches!(self.kind, NumKind::F64(_))
    }
    /// 精确非负整数；小数字面量（含 1.0、1e2）不视为整数。
    pub fn as_u64(&self) -> Option<u64> {
        match self.kind {
            NumKind::I64(i) if i >= 0 => Some(i as u64),
            NumKind::U64(u) => Some(u),
            _ => None,
        }
    }
    pub fn as_i64(&self) -> Option<i64> {
        match self.kind {
            NumKind::I64(i) => Some(i),
            NumKind::U64(u) => i64::try_from(u).ok(),
            _ => None,
        }
    }
    /// 数值的 f64 近似（超过 2^53 的整数会丢精度，仅用于非精确场景）。
    pub fn as_f64(&self) -> f64 {
        match self.kind {
            NumKind::I64(i) => i as f64,
            NumKind::U64(u) => u as f64,
            NumKind::F64(f) => f,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    Num(Number),
    Str(String),
    Arr(Vec<Value>),
    /// 保留键的原始顺序；重复键在解析时被拒绝。
    Obj(Vec<(String, Value)>),
}

impl Value {
    pub fn get(&self, k: &str) -> Option<&Value> {
        match self {
            Value::Obj(m) => m.iter().find(|(a, _)| a == k).map(|(_, v)| v),
            _ => None,
        }
    }
}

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
    fn val(&mut self) -> Result<Value, String> {
        self.depth += 1;
        if self.depth > MAX_DEPTH {
            return Err(format!("JSON 嵌套过深 @{}", self.i));
        }
        self.ws();
        let r = match self.peek() {
            Some(b'{') => self.object(),
            Some(b'[') => self.array(),
            Some(b'"') => self.string().map(Value::Str),
            Some(b't') => self.lit("true", Value::Bool(true)),
            Some(b'f') => self.lit("false", Value::Bool(false)),
            Some(b'n') => self.lit("null", Value::Null),
            Some(c) if c == b'-' || c.is_ascii_digit() => self.number(),
            _ => Err(format!("非法 JSON @{}", self.i)),
        };
        self.depth -= 1;
        r
    }
    fn lit(&mut self, w: &str, v: Value) -> Result<Value, String> {
        if self.b[self.i..].starts_with(w.as_bytes()) {
            self.i += w.len();
            Ok(v)
        } else {
            Err(format!("非法字面量 @{}", self.i))
        }
    }
    fn digits(&mut self) -> usize {
        let s = self.i;
        while matches!(self.peek(), Some(c) if c.is_ascii_digit()) {
            self.i += 1;
        }
        self.i - s
    }
    fn number(&mut self) -> Result<Value, String> {
        let start = self.i;
        if self.peek() == Some(b'-') {
            self.i += 1;
        }
        let ds = self.i;
        let n = self.digits();
        if n == 0 {
            return Err(format!("非法数字 @{}", start));
        }
        if self.b[ds] == b'0' && n > 1 {
            return Err(format!("数字前导零 @{}", start));
        }
        if self.peek() == Some(b'.') {
            self.i += 1;
            if self.digits() == 0 {
                return Err(format!("非法小数 @{}", start));
            }
        }
        if matches!(self.peek(), Some(b'e') | Some(b'E')) {
            self.i += 1;
            if matches!(self.peek(), Some(b'+') | Some(b'-')) {
                self.i += 1;
            }
            if self.digits() == 0 {
                return Err(format!("非法指数 @{}", start));
            }
        }
        let raw = std::str::from_utf8(&self.b[start..self.i]).map_err(|e| e.to_string())?;
        Number::from_lexeme(raw).map(Value::Num).map_err(|e| format!("{} @{}", e, start))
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
            let c = self.peek().ok_or("字符串未闭合")?;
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
    fn array(&mut self) -> Result<Value, String> {
        self.i += 1;
        let mut v = Vec::new();
        self.ws();
        if self.peek() == Some(b']') {
            self.i += 1;
            return Ok(Value::Arr(v));
        }
        loop {
            v.push(self.val()?);
            self.ws();
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b']') => {
                    self.i += 1;
                    return Ok(Value::Arr(v));
                }
                _ => return Err(format!("数组缺少 , 或 ] @{}", self.i)),
            }
        }
    }
    fn object(&mut self) -> Result<Value, String> {
        self.i += 1;
        let mut m: Vec<(String, Value)> = Vec::new();
        self.ws();
        if self.peek() == Some(b'}') {
            self.i += 1;
            return Ok(Value::Obj(m));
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
                    return Ok(Value::Obj(m));
                }
                _ => return Err(format!("对象缺少 , 或 }} @{}", self.i)),
            }
        }
    }
}

pub fn parse(src: &str) -> Result<Value, String> {
    let src = src.strip_prefix('\u{feff}').unwrap_or(src);
    let mut p = P { b: src.as_bytes(), i: 0, depth: 0 };
    let v = p.val()?;
    p.ws();
    if p.i != p.b.len() {
        return Err(format!("JSON 末尾有多余内容 @{}", p.i));
    }
    Ok(v)
}

pub fn escape_into(v: &str, out: &mut String) {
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
