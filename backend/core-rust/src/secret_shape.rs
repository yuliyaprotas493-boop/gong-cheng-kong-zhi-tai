// 密钥形状扫描 (第三刀: 自 main.rs 原文拆出, 行为不变)
// ---------- 密钥形状扫描(与 refresh.py 同口径, 零分配单遍扫描, 只报有无不回显) ----------
#[inline(always)]
pub(crate) fn eq_ignore_ascii(hay: &[u8], pos: usize, pat: &[u8]) -> bool {
    if pos + pat.len() > hay.len() {
        return false;
    }
    let slice = &hay[pos..pos + pat.len()];
    for i in 0..pat.len() {
        if slice[i].to_ascii_lowercase() != pat[i] {
            return false;
        }
    }
    true
}

#[inline]
pub(crate) fn check_kv_secret(b: &[u8], after_key: usize) -> bool {
    let mut i = after_key;
    let len = b.len();
    while i < len && matches!(b[i], b' ' | b'\t' | b'"' | b'\'') {
        i += 1;
    }
    if i >= len || (b[i] != b':' && b[i] != b'=') {
        return false;
    }
    i += 1;
    while i < len && matches!(b[i], b' ' | b'\t' | b'\n' | b'\r') {
        i += 1;
    }
    if i >= len || (b[i] != b'"' && b[i] != b'\'') {
        return false;
    }
    i += 1;
    let mut count = 0usize;
    while i < len && b[i] != b'"' && b[i] != b'\'' {
        // Count UTF-8 chars (leading bytes only) to match .chars().count() >= 8
        if (b[i] & 0xC0) != 0x80 {
            count += 1;
            if count >= 8 {
                return true;
            }
        }
        i += 1;
    }
    false
}

#[inline]
pub(crate) fn check_token_run(b: &[u8], pos: usize, pat_len: usize) -> bool {
    let boundary_ok = pos == 0 || !b[pos - 1].is_ascii_alphanumeric();
    if !boundary_ok {
        return false;
    }
    let mut i = pos + pat_len;
    let len = b.len();
    let mut run = 0usize;
    while i < len {
        let c = b[i];
        if c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_' | b'.') {
            run += 1;
            if run >= 16 {
                return true;
            }
            i += 1;
        } else {
            break;
        }
    }
    false
}

pub(crate) fn has_secret_shape(text: &str) -> bool {
    let b = text.as_bytes();
    let len = b.len();
    let mut i = 0;
    while i < len {
        match b[i] {
            b'e' | b'E' => {
                if eq_ignore_ascii(b, i, b"enc:v2:") {
                    return true;
                }
            }
            b's' | b'S' => {
                if eq_ignore_ascii(b, i, b"sk-") && check_token_run(b, i, 3) {
                    return true;
                }
                if eq_ignore_ascii(b, i, b"secret") && check_kv_secret(b, i + 6) {
                    return true;
                }
            }
            b'b' | b'B' => {
                if eq_ignore_ascii(b, i, b"bearer ") && check_token_run(b, i, 7) {
                    return true;
                }
            }
            b'a' | b'A' => {
                if (eq_ignore_ascii(b, i, b"api_key") || eq_ignore_ascii(b, i, b"api-key"))
                    && check_kv_secret(b, i + 7)
                {
                    return true;
                }
                if eq_ignore_ascii(b, i, b"apikey") && check_kv_secret(b, i + 6) {
                    return true;
                }
                if eq_ignore_ascii(b, i, b"access_token") && check_kv_secret(b, i + 12) {
                    return true;
                }
            }
            b'p' | b'P' => {
                if eq_ignore_ascii(b, i, b"password") && check_kv_secret(b, i + 8) {
                    return true;
                }
            }
            _ => {}
        }
        i += 1;
    }
    false
}
