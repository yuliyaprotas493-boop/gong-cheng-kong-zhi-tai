// all 并行编排与 snapshot 摘要回填 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::core_util::{atomic_write, fnv1a};
use crate::json::J;
use crate::json_parse::parse;
use crate::json_write::{obj, s, to_string, to_string_with_cap};
use crate::snapshot_core::snapshot_core_t;
use crate::{index, ledger, quota};
use std::path::Path;
use std::fs;

// all 内 snapshot 与 quota/ledger/file-index 并行时, snapshot 扫到的
// ledger-live/file-index-live/quota-live 可能是上一轮产物(原子落盘保证
// 不是半份, 但可能是旧份)。join 后用本轮内存结果回填 firstScreen 摘要
// 与 sections 对应条目, 再重算 hash 落盘——保并行、摘要不旧一轮
// (刑部审Rust4改法3的"摘要直接用本轮内存结果")。无差异不重写。
pub(crate) fn patch_snapshot_fresh(
    snap_text: &str,
    snap_out: &Path,
    data_dir: &Path,
    // (摘要键 Option, 摘要, 顶层计数, 段成功, 落盘路径, data 内文件名)
    segments: Vec<(Option<&str>, J, J, bool, Option<&Path>, &str)>,
    build_ms: f64,
) -> (String, bool) {
    let mut summaries: Vec<(String, J)> = Vec::new();
    let mut section_updates: Vec<(String, u64, J)> = Vec::new();
    for (key, summary, counts, ok, out, file_name) in segments {
        if !ok && key.is_some() {
            continue; // ledger/file-index 失败: 摘要保持旧值, all 总 ok 已为 false 明标
        }
        if let Some(k) = key {
            summaries.push((k.to_string(), summary));
        }
        if let Some(out_path) = out {
            if out_path.parent() == Some(data_dir) {
                if let Ok(meta) = fs::metadata(out_path) {
                    section_updates.push((file_name.to_string(), meta.len(), counts));
                }
            }
        }
    }
    if summaries.is_empty() && section_updates.is_empty() {
        return (snap_text.to_string(), true);
    }
    let Ok(mut snap) = parse(snap_text) else {
        return (snap_text.to_string(), false);
    };
    let J::Obj(ref mut pairs) = snap else {
        return (snap_text.to_string(), false);
    };
    let mut need_patch = false;
    for (k, v) in pairs.iter_mut() {
        if k == "firstScreen" {
            if let J::Obj(fs_pairs) = v {
                for (key, summary) in &summaries {
                    match fs_pairs.iter_mut().find(|(fk, _)| fk == key.as_str()) {
                        Some((_, fv)) => {
                            if *fv != *summary {
                                *fv = summary.clone();
                                need_patch = true;
                            }
                        }
                        None => {
                            fs_pairs.push((key.clone(), summary.clone()));
                            need_patch = true;
                        }
                    }
                }
            }
        }
        if k == "sections" {
            if let J::Arr(sections) = v {
                for (file_name, bytes, counts) in &section_updates {
                    let entry = obj(vec![
                        ("file", s(file_name)),
                        ("ok", J::Bool(true)),
                        ("bytes", J::Num(*bytes as f64)),
                        ("ageSec", J::Num(0.0)),
                        ("counts", counts.clone()),
                        ("error", s("")),
                    ]);
                    match sections
                        .iter_mut()
                        .find(|e| e.get("file").map(|f| f.as_str()) == Some(file_name.as_str()))
                    {
                        Some(existing) => {
                            let same = existing.get("ok") == Some(&J::Bool(true))
                                && existing.get("bytes") == Some(&J::Num(*bytes as f64))
                                && existing.get("counts") == Some(counts);
                            if !same {
                                *existing = entry;
                                need_patch = true;
                            }
                        }
                        None => {
                            sections.push(entry);
                            need_patch = true;
                        }
                    }
                }
                if need_patch {
                    sections.sort_by(|a, b| {
                        a.get("file").map(|f| f.as_str()).cmp(&b.get("file").map(|f| f.as_str()))
                    });
                }
            }
        }
    }
    if !need_patch {
        return (snap_text.to_string(), true);
    }
    // fileCount/totalBytes 与回填后的 sections 同源重算
    let (mut fc, mut tb) = (0usize, 0u64);
    for (k, v) in pairs.iter() {
        if k == "sections" {
            if let J::Arr(sections) = v {
                fc = sections.len();
                tb = sections
                    .iter()
                    .filter_map(|e| match e.get("bytes") {
                        Some(J::Num(n)) => Some(*n as u64),
                        _ => None,
                    })
                    .sum();
            }
        }
    }
    pairs.retain(|(k, _)| k != "hash" && k != "buildMs");
    for (k, v) in pairs.iter_mut() {
        if k == "fileCount" {
            *v = J::Num(fc as f64);
        }
        if k == "totalBytes" {
            *v = J::Num(tb as f64);
        }
    }
    let mut text = to_string_with_cap(&snap, snap_text.len() + 256);
    let hash = fnv1a(text.as_bytes());
    if text.ends_with('}') {
        text.pop();
        use std::fmt::Write;
        let _ = write!(text, ",\"hash\":\"{hash}\",\"buildMs\":{build_ms}}}");
    }
    match atomic_write(snap_out, &text) {
        Ok(()) => (text, true),
        Err(_) => (text, false),
    }
}

pub(crate) fn run_all_parallel(
    data_dir: &Path,
    snap_out: &Path,
    quota_cfg: Option<(&Path, &Path, Option<&str>, Option<i64>)>,
    ledger_cfg: Option<(Option<&Path>, Option<&Path>, Option<&Path>)>,
    index_cfg: Option<(&Path, Option<&Path>, Option<&str>, Option<usize>, Option<&Path>)>,
    out_path: Option<&Path>,
    only: Option<&[&str]>,
    full: bool,
) -> (String, bool) {
    let want = |seg: &str| only.map(|o| o.contains(&seg)).unwrap_or(true);
    let t0 = std::time::Instant::now();
    let quota_out_path = quota_cfg.map(|c| c.1);
    let ledger_out_path = ledger_cfg.and_then(|c| c.2);
    let index_out_path = index_cfg.and_then(|c| c.1);
    let (snap_res, quota_res, ledger_res, index_res) = std::thread::scope(|sc| {
        let h_quota = if want("quota") {
            quota_cfg.map(|(src, out, prev, max_age)| {
                sc.spawn(move || {
                    let (j, ok, counts) = quota::quota_sync_counts(src, out, prev, max_age);
                    (to_string(&j), ok, J::Null, counts)
                })
            })
        } else {
            None
        };
        let h_ledger = if want("ledger") {
            ledger_cfg.map(|(tasks, score, lout)| {
                sc.spawn(move || ledger::reconcile_ledger_json_summary(tasks, score, lout))
            })
        } else {
            None
        };
        let h_index = if want("file-index") {
            index_cfg.map(|(root, iout, query, limit, cache)| {
                // all 内线程预算: index 2 线程 + snapshot 2 线程, 防 4 核超订
                sc.spawn(move || {
                    index::build_file_index_json_cached_summary(root, iout, query, limit, cache, 2)
                })
            })
        } else {
            None
        };
        let snap = if want("snapshot") {
            Some(snapshot_core_t(data_dir, snap_out, 2))
        } else {
            None
        };
        let q = h_quota.map(|h| h.join().unwrap_or_else(|_| ("null".into(), false, J::Null, J::Null)));
        let l = h_ledger.map(|h| h.join().unwrap_or_else(|_| ("null".into(), false, J::Null, J::Null)));
        let ix = h_index.map(|h| h.join().unwrap_or_else(|_| ("null".into(), false, J::Null, J::Null)));
        (snap, q, l, ix)
    });

    // snapshot 摘要回填本轮 ledger/file-index/quota 结果(见 patch_snapshot_fresh)
    let (snap_res, patch_ok) = match snap_res {
        Some((snap_text, snap_ok)) => {
            let build_ms = t0.elapsed().as_secs_f64() * 1000.0;
            let mut segments: Vec<(Option<&str>, J, J, bool, Option<&Path>, &str)> = Vec::new();
            if let Some((_, ok, summary, counts)) = &quota_res {
                segments.push((None, summary.clone(), counts.clone(), *ok,
                               quota_out_path, "quota-live.json"));
            }
            if let Some((_, ok, summary, counts)) = &ledger_res {
                segments.push((Some("ledgerLive"), summary.clone(), counts.clone(), *ok,
                               ledger_out_path, "ledger-live.json"));
            }
            if let Some((_, ok, summary, counts)) = &index_res {
                segments.push((Some("fileIndexLive"), summary.clone(), counts.clone(), *ok,
                               index_out_path, "file-index-live.json"));
            }
            let (patched, pok) =
                patch_snapshot_fresh(&snap_text, snap_out, data_dir, segments, build_ms);
            (Some((patched, snap_ok)), pok)
        }
        None => (None, true),
    };

    let all_ok = patch_ok
        && snap_res.as_ref().map(|r| r.1).unwrap_or(true)
        && quota_res.as_ref().map(|r| r.1).unwrap_or(true)
        && ledger_res.as_ref().map(|r| r.1).unwrap_or(true)
        && index_res.as_ref().map(|r| r.1).unwrap_or(true);

    let cap = 256
        + snap_res.as_ref().map(|r| r.0.len()).unwrap_or(0)
        + quota_res.as_ref().map(|r| r.0.len()).unwrap_or(0)
        + ledger_res.as_ref().map(|r| r.0.len()).unwrap_or(0)
        + index_res.as_ref().map(|r| r.0.len()).unwrap_or(0);
    let mut out = String::with_capacity(cap);
    let build_ms = t0.elapsed().as_secs_f64() * 1000.0;
    {
        use std::fmt::Write;
        let _ = write!(
            out,
            r#"{{"schema":"console-all/v1","engine":"console-core-rust","ok":{all_ok},"buildMs":{build_ms}"#
        );
    }
    if let Some((st, _)) = &snap_res {
        out.push_str(r#","snapshot":"#);
        out.push_str(st);
    }
    if let Some((qt, _, _, _)) = &quota_res {
        out.push_str(r#","quota":"#);
        out.push_str(qt);
    }
    // 默认瘦身: ledger/fileIndex 全文已落盘, stdout 只回摘要(schema/
    // generatedAt/hash/buildMs 等对账字段), 省管道与调用方解析; --full 回全文。
    if let Some((lt, _, summary, _)) = &ledger_res {
        out.push_str(r#","ledger":"#);
        if full {
            out.push_str(lt);
        } else {
            out.push_str(&to_string(summary));
        }
    }
    if let Some((it, _, summary, _)) = &index_res {
        out.push_str(r#","fileIndex":"#);
        if full {
            out.push_str(it);
        } else {
            out.push_str(&to_string(summary));
        }
    }
    out.push('}');

    let mut ok = all_ok;
    if let Some(op) = out_path {
        if atomic_write(op, &out).is_err() {
            ok = false;
        }
    }
    (out, ok)
}
