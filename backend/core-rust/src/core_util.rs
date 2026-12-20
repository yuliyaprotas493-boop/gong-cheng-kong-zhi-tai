// 哈希/时间/原子写等基础工具 (第三刀: 自 main.rs 原文拆出, 行为不变)
use std::fs;
use std::path::Path;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

pub(crate) struct Fnv1a(u64);
impl Fnv1a {
    #[inline]
    pub(crate) fn new() -> Self {
        Self(0xcbf29ce484222325)
    }
    #[inline]
    pub(crate) fn update(&mut self, bytes: &[u8]) {
        let mut h = self.0;
        for &b in bytes {
            h ^= b as u64;
            h = h.wrapping_mul(0x100000001b3);
        }
        self.0 = h;
    }
    #[inline]
    pub(crate) fn update_u64_decimal(&mut self, mut n: u64) {
        if n == 0 {
            self.update(b"0");
            return;
        }
        let mut buf = [0u8; 20];
        let mut i = 20;
        while n > 0 {
            i -= 1;
            buf[i] = b'0' + (n % 10) as u8;
            n /= 10;
        }
        self.update(&buf[i..]);
    }
    #[inline]
    pub(crate) fn finish_hex(self) -> String {
        format!("{:016x}", self.0)
    }
}

pub(crate) fn fnv1a(bytes: &[u8]) -> String {
    let mut h = Fnv1a::new();
    h.update(bytes);
    h.finish_hex()
}
pub(crate) fn now_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0)
}
pub(crate) fn iso_utc_from_secs(secs: u64) -> String {
    // Civil-from-days algorithm (Howard Hinnant), zero dependencies
    let z = (secs / 86400) as i64 + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = (z - era * 146097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    let rem = secs % 86400;
    let hh = rem / 3600;
    let mm = (rem % 3600) / 60;
    let ss = rem % 60;
    format!("{y:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}Z")
}
pub(crate) fn parse_iso_utc_secs(iso: &str) -> Option<i64> {
    // 解析 YYYY-MM-DDTHH:MM:SS[.ffffff](Z|+HH:MM|-HH:MM)
    let b = iso.trim().as_bytes();
    if b.len() < 19 {
        return None;
    }
    if b[4] != b'-' || b[7] != b'-' || (b[10] != b'T' && b[10] != b' ') || b[13] != b':' || b[16] != b':' {
        return None;
    }
    let dig = |s: &[u8]| std::str::from_utf8(s).ok()?.parse::<i64>().ok();
    let y = dig(&b[0..4])?;
    let m = dig(&b[5..7])?;
    let d = dig(&b[8..10])?;
    let hh = dig(&b[11..13])?;
    let mm = dig(&b[14..16])?;
    let ss = dig(&b[17..19])?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) || hh > 23 || mm > 59 || ss > 60 {
        return None;
    }
    let mut i = 19;
    if i < b.len() && b[i] == b'.' {
        i += 1;
        while i < b.len() && b[i].is_ascii_digit() {
            i += 1;
        }
    }
    let mut tz_offset: i64 = 0;
    if i < b.len() {
        match b[i] {
            b'Z' | b'z' => {}
            b'+' | b'-' => {
                let sign = if b[i] == b'+' { 1 } else { -1 };
                let rest = &b[i + 1..];
                if rest.len() >= 5 && rest[2] == b':' {
                    let oh = dig(&rest[0..2])?;
                    let om = dig(&rest[3..5])?;
                    tz_offset = sign * (oh * 3600 + om * 60);
                } else if rest.len() >= 4 {
                    let oh = dig(&rest[0..2])?;
                    let om = dig(&rest[2..4])?;
                    tz_offset = sign * (oh * 3600 + om * 60);
                } else {
                    return None;
                }
            }
            _ => return None,
        }
    }
    // Days-from-civil (Howard Hinnant)
    let y_adj = if m <= 2 { y - 1 } else { y };
    let era = if y_adj >= 0 { y_adj } else { y_adj - 399 } / 400;
    let yoe = y_adj - era * 400;
    let mp = if m > 2 { m - 3 } else { m + 9 };
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + doe - 719468;
    Some(days * 86400 + hh * 3600 + mm * 60 + ss - tz_offset)
}

pub(crate) fn atomic_write(path: &Path, text: &str) -> Result<(), String> {
    let tmp = PathBuf::from(format!("{}.tmp", path.display()));
    fs::write(&tmp, text).map_err(|e| format!("写临时文件失败: {e}"))?;
    fs::rename(&tmp, path).map_err(|e| format!("原子落盘失败: {e}"))
}
