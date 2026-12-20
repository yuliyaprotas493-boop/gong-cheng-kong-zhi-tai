// 最小 JSON 类型与解析器前半 (第三刀: 自 main.rs 原文拆出, 行为不变)
// ---------- 最小 JSON(解析+紧凑序列化), 零依赖 ----------
#[derive(Debug, Clone, PartialEq)]
pub(crate) enum J {
    Null,
    Bool(bool),
    Num(f64),
    Str(String),
    Arr(Vec<J>),
    Obj(Vec<(String, J)>),
}
impl J {
    pub(crate) fn get(&self, k: &str) -> Option<&J> {
        match self {
            J::Obj(m) => m.iter().find(|(a, _)| a == k).map(|(_, v)| v),
            _ => None,
        }
    }
    pub(crate) fn as_str(&self) -> &str {
        match self {
            J::Str(s) => s,
            _ => "",
        }
    }
    pub(crate) fn count(&self) -> usize {
        match self {
            J::Arr(a) => a.len(),
            J::Obj(m) => m.len(),
            _ => 0,
        }
    }
}
pub(crate) struct P<'a> {
    pub(crate) s: &'a str,
    pub(crate) b: &'a [u8],
    pub(crate) i: usize,
    pub(crate) depth: usize,
}
impl<'a> P<'a> {
    #[inline(always)]
    pub(crate) fn ws(&mut self) {
        let len = self.b.len();
        while self.i < len && matches!(self.b[self.i], b' ' | b'\t' | b'\n' | b'\r') {
            self.i += 1;
        }
    }
    pub(crate) fn val(&mut self) -> Result<J, String> {
        // 深度上限与 decode 512 同口径: 外部深嵌套 JSON 不许递归栈溢出 abort,
        // 超限按解析失败 fail-closed (调用方 malformed/拒绝, 不造绿)。
        self.depth += 1;
        if self.depth > 512 {
            self.depth -= 1;
            return Err(format!("JSON 嵌套过深 @{}", self.i));
        }
        let r = self.val_inner();
        self.depth -= 1;
        r
    }
    pub(crate) fn val_inner(&mut self) -> Result<J, String> {
        self.ws();
        match self.b.get(self.i) {
            Some(b'{') => {
                self.i += 1;
                let mut m = Vec::new();
                self.ws();
                if self.b.get(self.i) == Some(&b'}') {
                    self.i += 1;
                    return Ok(J::Obj(m));
                }
                loop {
                    self.ws();
                    if self.b.get(self.i) != Some(&b'"') {
                        return Err(format!("对象键不是字符串 @{}", self.i));
                    }
                    let k = self.string()?;
                    self.ws();
                    if self.b.get(self.i) != Some(&b':') {
                        return Err(format!("缺冒号 @{}", self.i));
                    }
                    self.i += 1;
                    let v = self.val()?;
                    m.push((k, v));
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b'}') => {
                            self.i += 1;
                            return Ok(J::Obj(m));
                        }
                        _ => return Err(format!("对象未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'[') => {
                self.i += 1;
                let mut a = Vec::new();
                self.ws();
                if self.b.get(self.i) == Some(&b']') {
                    self.i += 1;
                    return Ok(J::Arr(a));
                }
                loop {
                    a.push(self.val()?);
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b']') => {
                            self.i += 1;
                            return Ok(J::Arr(a));
                        }
                        _ => return Err(format!("数组未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'"') => Ok(J::Str(self.string()?)),
            Some(b't') => self.lit("true", J::Bool(true)),
            Some(b'f') => self.lit("false", J::Bool(false)),
            Some(b'n') => self.lit("null", J::Null),
            Some(c) if *c == b'-' || c.is_ascii_digit() => self.num(),
            _ => Err(format!("意外字符 @{}", self.i)),
        }
    }
    #[inline]
    pub(crate) fn lit(&mut self, s: &str, v: J) -> Result<J, String> {
        if self.b[self.i..].starts_with(s.as_bytes()) {
            self.i += s.len();
            Ok(v)
        } else {
            Err(format!("字面量错误 @{}", self.i))
        }
    }
    #[inline]
    pub(crate) fn num(&mut self) -> Result<J, String> {
        let st = self.i;
        let len = self.b.len();
        let neg = self.b[self.i] == b'-';
        if neg {
            self.i += 1;
        }
        let digit_st = self.i;
        let mut int_val: i64 = 0;
        let mut is_simple_int = true;
        while self.i < len {
            let c = self.b[self.i];
            if c.is_ascii_digit() {
                if is_simple_int {
                    if self.i - digit_st < 15 {
                        int_val = int_val * 10 + (c - b'0') as i64;
                    } else {
                        is_simple_int = false;
                    }
                }
                self.i += 1;
            } else if matches!(c, b'.' | b'e' | b'E' | b'+' | b'-') {
                is_simple_int = false;
                self.i += 1;
            } else {
                break;
            }
        }
        if is_simple_int && self.i > digit_st {
            let v = if neg { -int_val } else { int_val };
            return Ok(J::Num(v as f64));
        }
        self.s[st..self.i]
            .parse::<f64>()
            .map(J::Num)
            .map_err(|_| format!("数字错误 @{st}"))
    }
}
