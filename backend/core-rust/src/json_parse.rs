// JSON 解析器后半与入口 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json::{J, P};
use std::collections::BTreeMap;

impl<'a> P<'a> {
    #[inline]
    pub(crate) fn string(&mut self) -> Result<String, String> {
        self.i += 1; // 开引号
        let start = self.i;
        let b = self.b;
        let len = b.len();
        // 快路径：无转义字符时直接整段切片拷贝（输入已是合法 UTF-8，无需逐字节重校验）
        while self.i < len {
            let c = b[self.i];
            if c == b'"' {
                let slice = &self.s[start..self.i];
                self.i += 1;
                return Ok(slice.to_string());
            }
            if c == b'\\' {
                break;
            }
            self.i += 1;
        }
        if self.i >= len {
            return Err("字符串未闭合".into());
        }
        // 慢路径：含转义字符，批量拷贝无转义区间
        let mut out = String::with_capacity((self.i - start) + 16);
        out.push_str(&self.s[start..self.i]);
        loop {
            let c = *b.get(self.i).ok_or("字符串未闭合")?;
            if c == b'"' {
                self.i += 1;
                return Ok(out);
            }
            if c == b'\\' {
                self.i += 1;
                let e = *b.get(self.i).ok_or("转义未闭合")?;
                self.i += 1;
                match e {
                    b'"' => out.push('"'),
                    b'\\' => out.push('\\'),
                    b'/' => out.push('/'),
                    b'b' => out.push('\u{8}'),
                    b'f' => out.push('\u{c}'),
                    b'n' => out.push('\n'),
                    b'r' => out.push('\r'),
                    b't' => out.push('\t'),
                    b'u' => {
                        let h = |p: &mut P| -> Result<u32, String> {
                            let s = p.b.get(p.i..p.i + 4).ok_or("unicode 转义太短")?;
                            p.i += 4;
                            let mut v = 0u32;
                            for &x in s {
                                let d = match x {
                                    b'0'..=b'9' => (x - b'0') as u32,
                                    b'a'..=b'f' => (x - b'a' + 10) as u32,
                                    b'A'..=b'F' => (x - b'A' + 10) as u32,
                                    _ => return Err("unicode 十六进制".to_string()),
                                };
                                v = (v << 4) | d;
                            }
                            Ok(v)
                        };
                        let mut cp = h(self)?;
                        if (0xD800..0xDC00).contains(&cp)
                            && b.get(self.i) == Some(&b'\\')
                            && b.get(self.i + 1) == Some(&b'u')
                        {
                            self.i += 2;
                            let lo = h(self)?;
                            // lo 非低代理时不得做 lo-0xDC00 (u32 下溢, overflow-checks 下 abort);
                            // 置 U+FFFD 且已消费的第二个转义不回退, 与旧 release 回绕后
                            // char::from_u32=None 走 U+FFFD 的结果一致 (lo<0xDC00 时)。
                            cp = if (0xDC00..=0xDFFF).contains(&lo) {
                                0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00)
                            } else {
                                0xFFFD
                            };
                        }
                        out.push(char::from_u32(cp).unwrap_or('\u{fffd}'));
                    }
                    _ => return Err("未知转义".into()),
                }
            } else {
                let chunk_start = self.i;
                self.i += 1;
                while self.i < len && b[self.i] != b'"' && b[self.i] != b'\\' {
                    self.i += 1;
                }
                out.push_str(&self.s[chunk_start..self.i]);
            }
        }
    }
    #[inline]
    pub(crate) fn skip_str(&mut self) -> Result<(), String> {
        self.i += 1; // '"'
        let b = self.b;
        let len = b.len();
        while self.i < len {
            let c = b[self.i];
            if c == b'"' {
                self.i += 1;
                return Ok(());
            }
            if c == b'\\' {
                self.i += 1;
                let e = *b.get(self.i).ok_or("转义未闭合")?;
                self.i += 1;
                if e == b'u' {
                    if self.i + 4 > len {
                        return Err("unicode 转义太短".into());
                    }
                    self.i += 4;
                }
            } else {
                self.i += 1;
            }
        }
        Err("字符串未闭合".into())
    }
    pub(crate) fn skip_val(&mut self) -> Result<usize, String> {
        self.depth += 1;
        if self.depth > 512 {
            self.depth -= 1;
            return Err(format!("JSON 嵌套过深 @{}", self.i));
        }
        let r = self.skip_val_inner();
        self.depth -= 1;
        r
    }
    pub(crate) fn skip_val_inner(&mut self) -> Result<usize, String> {
        self.ws();
        match self.b.get(self.i) {
            Some(b'{') => {
                self.i += 1;
                self.ws();
                if self.b.get(self.i) == Some(&b'}') {
                    self.i += 1;
                    return Ok(0);
                }
                let mut count = 0usize;
                loop {
                    self.ws();
                    if self.b.get(self.i) != Some(&b'"') {
                        return Err(format!("对象键不是字符串 @{}", self.i));
                    }
                    self.skip_str()?;
                    self.ws();
                    if self.b.get(self.i) != Some(&b':') {
                        return Err(format!("缺冒号 @{}", self.i));
                    }
                    self.i += 1;
                    self.skip_val()?;
                    count += 1;
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b'}') => {
                            self.i += 1;
                            return Ok(count);
                        }
                        _ => return Err(format!("对象未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'[') => {
                self.i += 1;
                self.ws();
                if self.b.get(self.i) == Some(&b']') {
                    self.i += 1;
                    return Ok(0);
                }
                let mut count = 0usize;
                loop {
                    self.skip_val()?;
                    count += 1;
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b']') => {
                            self.i += 1;
                            return Ok(count);
                        }
                        _ => return Err(format!("数组未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'"') => {
                self.skip_str()?;
                Ok(0)
            }
            Some(b't') => {
                self.lit("true", J::Bool(true))?;
                Ok(0)
            }
            Some(b'f') => {
                self.lit("false", J::Bool(false))?;
                Ok(0)
            }
            Some(b'n') => {
                self.lit("null", J::Null)?;
                Ok(0)
            }
            Some(c) if *c == b'-' || c.is_ascii_digit() => {
                self.num()?;
                Ok(0)
            }
            _ => Err(format!("意外字符 @{}", self.i)),
        }
    }
}
pub(crate) fn validate_and_count_top_level(s: &str) -> Result<BTreeMap<String, usize>, String> {
    let mut p = P { s, b: s.as_bytes(), i: 0, depth: 0 };
    p.ws();
    let mut counts = BTreeMap::new();
    if p.b.get(p.i) == Some(&b'{') {
        p.i += 1;
        p.ws();
        if p.b.get(p.i) == Some(&b'}') {
            p.i += 1;
        } else {
            loop {
                p.ws();
                if p.b.get(p.i) != Some(&b'"') {
                    return Err(format!("对象键不是字符串 @{}", p.i));
                }
                let k = p.string()?;
                p.ws();
                if p.b.get(p.i) != Some(&b':') {
                    return Err(format!("缺冒号 @{}", p.i));
                }
                p.i += 1;
                let n = p.skip_val()?;
                if n > 0 {
                    counts.insert(k, n);
                }
                p.ws();
                match p.b.get(p.i) {
                    Some(b',') => p.i += 1,
                    Some(b'}') => {
                        p.i += 1;
                        break;
                    }
                    _ => return Err(format!("对象未闭合 @{}", p.i)),
                }
            }
        }
    } else {
        p.skip_val()?;
    }
    p.ws();
    if p.i != p.b.len() {
        return Err(format!("尾部多余内容 @{}", p.i));
    }
    Ok(counts)
}
pub(crate) fn parse(s: &str) -> Result<J, String> {
    let mut p = P { s, b: s.as_bytes(), i: 0, depth: 0 };
    let v = p.val()?;
    p.ws();
    if p.i != p.b.len() {
        return Err(format!("尾部多余内容 @{}", p.i));
    }
    Ok(v)
}
