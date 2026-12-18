// quota.rs: 额度刷新与校验 (console-core quota-sync)
// 与 backend/orca/refresh.py 同口径:
//   - 校验 JSON 可解析、providers 为数组、fetched_at 为合法 UTC ISO 时间
//   - 校验无密钥形状 (has_secret_shape)
//   - 校验新鲜度 (0 <= now - fetched_at <= max_age_sec, 默认 900s)
//   - 可选校验 fetched_at != prev_fetched
//   - 成功则注入 generatedAt + stale=false 并原子落盘 quota-live.json
//   - 失败则原子写入失效态 (stale=true, refreshFailed=true) 防止下游读旧值

use std::fs;
use std::path::Path;
use std::time::Instant;

use crate::{
    atomic_write, has_secret_shape, now_ms, obj, parse, parse_iso_utc_secs, s, to_string_with_cap, J,
};

const INVALIDATION_PAYLOAD: &str =
    r#"{"fetched_at":null,"generatedAt":null,"stale":true,"providers":[],"pending":{},"refreshFailed":true}"#;

pub fn quota_sync(
    src: &Path,
    out: &Path,
    prev_fetched: Option<&str>,
    max_age_sec: Option<i64>,
) -> (J, bool) {
    let (res, ok, _counts) = quota_sync_counts(src, out, prev_fetched, max_age_sec);
    (res, ok)
}

// all 回填 snapshot sections 用: 附带 quota-live 顶层计数(失败时为失效态计数)
pub fn quota_sync_counts(
    src: &Path,
    out: &Path,
    prev_fetched: Option<&str>,
    max_age_sec: Option<i64>,
) -> (J, bool, J) {
    let t0 = Instant::now();
    let max_age = max_age_sec.unwrap_or(900);

    let fail = |reason: &str, secret_hits: bool| -> (J, bool, J) {
        let _ = atomic_write(out, INVALIDATION_PAYLOAD);
        let res = obj(vec![
            ("ok", J::Bool(false)),
            ("engine", s("console-core-rust")),
            ("error", s(reason)),
            ("secretHits", J::Bool(secret_hits)),
            ("syncIdentical", J::Bool(false)),
            ("invalidated", J::Bool(true)),
            ("buildMs", J::Num(t0.elapsed().as_secs_f64() * 1000.0)),
        ]);
        let counts = crate::top_counts(
            &crate::parse(INVALIDATION_PAYLOAD).unwrap_or(J::Null),
        );
        (res, false, counts)
    };

    let text = match fs::read_to_string(src) {
        Ok(t) => t,
        Err(e) => return fail(&format!("读不到额度源: {e}"), false),
    };

    if has_secret_shape(&text) {
        return fail("额度源命中密钥形状, 拒绝同步", true);
    }

    let mut doc = match parse(&text) {
        Ok(v) => v,
        Err(e) => return fail(&format!("额度源 JSON 解析失败: {e}"), false),
    };

    let (fetched, providers_map) = match &doc {
        J::Obj(_) => {
            let providers = match doc.get("providers") {
                Some(J::Arr(arr)) => arr,
                _ => return fail("额度源缺 providers 数组", false),
            };
            let fetched = match doc.get("fetched_at") {
                Some(J::Str(f)) if !f.is_empty() => f.clone(),
                _ => return fail("额度源缺 fetched_at", false),
            };
            let mut pmap = Vec::new();
            for p in providers {
                let pname = p.get("provider").map(|v| v.as_str()).unwrap_or("");
                let pok = matches!(p.get("ok"), Some(J::Bool(true)));
                if !pname.is_empty() {
                    pmap.push((pname.to_string(), J::Bool(pok)));
                }
            }
            (fetched, J::Obj(pmap))
        }
        _ => return fail("额度源顶层不是对象", false),
    };

    let fetched_updated = match prev_fetched {
        Some(prev) if !prev.is_empty() => fetched != prev,
        _ => true,
    };
    if !fetched_updated {
        return fail("额度时间戳未更新", false);
    }

    let fetched_secs = match parse_iso_utc_secs(&fetched) {
        Some(ts) => ts,
        None => return fail("fetched_at 不是合法 ISO 时间", false),
    };
    if max_age > 0 {
        let now_secs = (now_ms() / 1000) as i64;
        let age = now_secs - fetched_secs;
        if age < 0 || age > max_age {
            return fail(
                &format!("额度时间戳越界(age={}s, 允许 0..={}s)", age, max_age),
                false,
            );
        }
    }

    // 注入 generatedAt 与 stale=false（若原文已含且值一致且目标已同步则免落盘快路径）
    let mut has_gen = false;
    let mut gen_matches = false;
    let mut has_stale = false;
    let mut stale_is_false = false;
    if let J::Obj(ref mut pairs) = doc {
        for (k, v) in pairs.iter_mut() {
            if k == "generatedAt" {
                gen_matches = v.as_str() == fetched.as_str();
                if !gen_matches {
                    *v = s(&fetched);
                }
                has_gen = true;
            } else if k == "stale" {
                stale_is_false = matches!(v, J::Bool(false));
                if !stale_is_false {
                    *v = J::Bool(false);
                }
                has_stale = true;
            }
        }
        if !has_gen {
            pairs.push(("generatedAt".into(), s(&fetched)));
        }
        if !has_stale {
            pairs.push(("stale".into(), J::Bool(false)));
        }
    }

    // 先算出应落盘的完整文本, 再决定是否跳写。跳写判据是目标文件与
    // 应落盘文本逐字节相同(刑部审Rust4反例: 只比大小+mtime 时等长改动
    // 会 stale 还报 syncIdentical)。生产形源(无 generatedAt/stale)注入后
    // 与上一轮 quota-live 逐字节相同同样可跳写, 快路径真能触发。
    let trimmed = text.trim_end();
    let out_text = if !has_gen && !has_stale && trimmed.ends_with('}') {
        let mut buf = String::with_capacity(trimmed.len() + fetched.len() + 36);
        buf.push_str(&trimmed[..trimmed.len() - 1]);
        buf.push_str(",\"generatedAt\":");
        crate::esc(&fetched, &mut buf);
        buf.push_str(",\"stale\":false}");
        buf
    } else if has_gen && has_stale && gen_matches && stale_is_false {
        text
    } else {
        to_string_with_cap(&doc, text.len() + 64)
    };
    let out_bytes = out_text.len();
    let can_skip_write = fs::read(out)
        .map(|existing| existing == out_text.as_bytes())
        .unwrap_or(false);
    if !can_skip_write {
        if let Err(e) = atomic_write(out, &out_text) {
            return fail(&e, false);
        }
    }

    let res = obj(vec![
        ("ok", J::Bool(true)),
        ("engine", s("console-core-rust")),
        ("fetched_at", s(&fetched)),
        ("fetchedUpdated", J::Bool(fetched_updated)),
        ("secretHits", J::Bool(false)),
        ("syncIdentical", J::Bool(true)),
        ("providers", providers_map),
        ("bytes", J::Num(out_bytes as f64)),
        ("buildMs", J::Num(t0.elapsed().as_secs_f64() * 1000.0)),
    ]);
    let counts = crate::top_counts(&doc);
    (res, true, counts)
}
