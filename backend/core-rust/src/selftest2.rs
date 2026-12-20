// selftest 二期 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::all_parallel::run_all_parallel;
use crate::core_util::{iso_utc_from_secs, now_ms, parse_iso_utc_secs};
use crate::json::J;
use crate::json_parse::parse;
use crate::{dashboard, index, ledger, quota};
use std::fs;
use std::path::Path;

pub(crate) fn selftest_part2(dir: &Path) -> bool {
    let mut ok = true;
    let mut check = |name: &str, cond: bool| {
        println!("{} {}", if cond { "PASS" } else { "FAIL" }, name);
        if !cond { ok = false; }
    };
    let outp = dir.join("console-snapshot.json");
    check(
        "iso-parse-utc",
        parse_iso_utc_secs("1970-01-01T00:00:00Z") == Some(0)
            && parse_iso_utc_secs("2026-12-18T09:42:46.142298+00:00").is_some()
            && parse_iso_utc_secs("2026-12-18T17:42:46+08:00")
                == parse_iso_utc_secs("2026-12-18T09:42:46Z"),
    );

    // quota-sync: 正常同步 + 密钥拦截
    let now_iso = iso_utc_from_secs((now_ms() / 1000) as u64);
    let q_src = dir.join("quota.json");
    let q_out = dir.join("quota-live.json");
    fs::write(
        &q_src,
        format!(r#"{{"fetched_at":"{now_iso}","providers":[{{"provider":"openai","ok":true}}]}}"#),
    )
    .unwrap();
    let (q_res, q_ok) = quota::quota_sync(&q_src, &q_out, None, Some(900));
    check(
        "quota-sync-ok",
        q_ok && q_out.exists() && q_res.get("syncIdentical") == Some(&J::Bool(true)),
    );
    let q_bad = dir.join("quota-secret.json");
    fs::write(
        &q_bad,
        format!(r#"{{"fetched_at":"{now_iso}","providers":[],"leak":"{}-abcdefghijklmnop1234"}}"#, "sk"),
    )
    .unwrap();
    let (qb_res, qb_ok) = quota::quota_sync(&q_bad, &q_out, None, Some(900));
    check(
        "quota-sync-reject-secret",
        !qb_ok && qb_res.get("secretHits") == Some(&J::Bool(true)),
    );

    // ledger: 双账本对账
    let t_db = dir.join("tasks.json");
    let s_db = dir.join("score.json");
    fs::write(
        &t_db,
        r#"{"tasks":{"T1":{"owner":"bingbu","state":"completed"},"T2":{"owner":"gongbu","state":"running"},"T3":{"owner":"hubu","state":"failed"}}}"#,
    )
    .unwrap();
    fs::write(
        &s_db,
        r#"{"entries":[{"task_id":"T1","seat":"bingbu","kind":"receipt","result":"done","flags":[]},{"task_id":"T2","seat":"gongbu","kind":"receipt","result":"done","flags":[]},{"task_id":"T99","seat":"libu","kind":"receipt","result":"done","flags":[]}]}"#,
    )
    .unwrap();
    let (l_doc, l_ok) = ledger::reconcile_ledger(Some(&t_db), Some(&s_db), None);
    let l_rec = l_doc.get("reconcile");
    check(
        "ledger-reconcile",
        l_ok
            && l_rec.and_then(|r| r.get("matched")) == Some(&J::Num(2.0))
            && l_rec.and_then(|r| r.get("stateMismatch")) == Some(&J::Num(1.0))
            && l_rec.and_then(|r| r.get("taskNotInLedger")) == Some(&J::Num(1.0))
            && l_rec.and_then(|r| r.get("unreconciledCount")) == Some(&J::Num(1.0)),
    );

    // file-index: 目录遍历 + 忽略 .git + 关键词过滤 + 增量缓存 hash 一致性
    let idx_dir = dir.join("idx_root");
    let _ = fs::create_dir_all(idx_dir.join(".git"));
    let _ = fs::create_dir_all(idx_dir.join("src"));
    fs::write(idx_dir.join(".git/HEAD"), "ref: refs/heads/main\n").unwrap();
    fs::write(idx_dir.join("src/app.rs"), "fn main() {}\n").unwrap();
    fs::write(idx_dir.join("README.md"), "# test\n").unwrap();
    let (ix_doc, ix_ok) = index::build_file_index(&idx_dir, None, Some("app"), None);
    check(
        "file-index-walk-filter",
        ix_ok
            && ix_doc.get("totalFiles") == Some(&J::Num(2.0))
            && ix_doc.get("matchedFiles") == Some(&J::Num(1.0)),
    );
    let idx_cache = dir.join("idx.cache");
    let (ix_c1, ix_c1_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_c2, ix_c2_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let h1 = parse(&ix_c1).ok().and_then(|v| v.get("hash").map(|x| x.as_str().to_string()));
    let h2 = parse(&ix_c2).ok().and_then(|v| v.get("hash").map(|x| x.as_str().to_string()));
    check(
        "file-index-incremental-cache",
        ix_c1_ok && ix_c2_ok && idx_cache.exists() && h1.is_some() && h1 == h2,
    );
    // 反例(刑部审Rust4): 原地 append 不改目录 mtime, 增量结果必须与冷扫一致
    {
        use std::io::Write;
        let mut f = fs::OpenOptions::new()
            .append(true)
            .open(idx_dir.join("src/app.rs"))
            .unwrap();
        writeln!(f, "// appended in place, dir mtime unchanged").unwrap();
    }
    let (ix_c3, ix_c3_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_cold, ix_cold_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, None);
    let doc_c3 = parse(&ix_c3).unwrap_or(J::Null);
    let doc_cold = parse(&ix_cold).unwrap_or(J::Null);
    check(
        "file-index-incremental-append-not-stale",
        ix_c3_ok
            && ix_cold_ok
            && doc_c3.get("hash") == doc_cold.get("hash")
            && doc_c3.get("totalBytes") == doc_cold.get("totalBytes")
            && doc_c3.get("hash").map(|x| x.as_str().to_string()) != h1,
    );
    // 附带项: 文件名含 tab 不破坏缓存行, 增量命中与冷扫一致
    fs::write(idx_dir.join("a\tb.txt"), "tab name\n").unwrap();
    let _ = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_c4, ix_c4_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_cold2, _) = index::build_file_index_json_cached(&idx_dir, None, None, None, None);
    check(
        "file-index-cache-tab-filename",
        ix_c4_ok
            && parse(&ix_c4).ok().and_then(|v| v.get("hash").cloned())
                == parse(&ix_cold2).ok().and_then(|v| v.get("hash").cloned()),
    );

    // quota-sync: 免落盘快路径 + 过期时间拦截
    let q_pre = dir.join("quota-pre.json");
    let q_pre_out = dir.join("quota-pre-live.json");
    fs::write(
        &q_pre,
        format!(r#"{{"fetched_at":"{now_iso}","generatedAt":"{now_iso}","stale":false,"providers":[{{"provider":"openai","ok":true}}]}}"#),
    )
    .unwrap();
    let (_, qp1_ok) = quota::quota_sync(&q_pre, &q_pre_out, None, Some(900));
    let (_, qp2_ok) = quota::quota_sync(&q_pre, &q_pre_out, None, Some(900));
    check("quota-sync-fastpath", qp1_ok && qp2_ok && q_pre_out.exists());
    // 反例(刑部审Rust4): 等长改动(provider 名首字母)不得被快路径跳过
    fs::write(
        &q_pre,
        format!(r#"{{"fetched_at":"{now_iso}","generatedAt":"{now_iso}","stale":false,"providers":[{{"provider":"xpenai","ok":true}}]}}"#),
    )
    .unwrap();
    let (_, qp3_ok) = quota::quota_sync(&q_pre, &q_pre_out, None, Some(900));
    let qp_out_text = fs::read_to_string(&q_pre_out).unwrap_or_default();
    check(
        "quota-sync-equal-length-not-stale",
        qp3_ok && qp_out_text.contains("xpenai") && !qp_out_text.contains("\"openai\""),
    );
    // 生产形源(无 generatedAt/stale)重复同步幂等且内容逐字节稳定
    let (_, q2_ok) = quota::quota_sync(&q_src, &q_out, None, Some(900));
    let q_out_before = fs::read(&q_out).unwrap_or_default();
    let (_, q3_ok) = quota::quota_sync(&q_src, &q_out, None, Some(900));
    check(
        "quota-sync-prodform-idempotent",
        q2_ok && q3_ok && fs::read(&q_out).unwrap_or_default() == q_out_before,
    );
    let q_old = dir.join("quota-old.json");
    fs::write(
        &q_old,
        r#"{"fetched_at":"2020-01-01T00:00:00Z","providers":[{"provider":"openai","ok":true}]}"#,
    )
    .unwrap();
    let (qo_res, qo_ok) = quota::quota_sync(&q_old, &q_pre_out, None, Some(900));
    check(
        "quota-sync-reject-stale",
        !qo_ok && qo_res.get("invalidated") == Some(&J::Bool(true)),
    );

    // all: 四路并行合并
    // all 前先在 data 目录埋旧一轮 ledger/file-index, 验摘要回填本轮结果
    fs::write(
        dir.join("ledger-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","taskLedgerAvailable":true,"entriesCount":999,"reconcile":{"matched":0}}"#,
    )
    .unwrap();
    fs::write(
        dir.join("file-index-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","totalFiles":42,"totalBytes":1000,"hash":"stalehash","byExt":{},"recent":[],"largest":[]}"#,
    )
    .unwrap();
    let ledger_out_p = dir.join("ledger-live.json");
    let index_out_p = dir.join("file-index-live.json");
    let (all_text, all_ok) = run_all_parallel(
        dir,
        &outp,
        Some((&q_pre, &q_pre_out, None, Some(900))),
        Some((Some(&t_db), Some(&s_db), Some(&ledger_out_p))),
        Some((&idx_dir, Some(&index_out_p), None, None, Some(&idx_cache))),
        None,
        None,
        false,
    );
    let all_parsed = parse(&all_text).ok();
    check(
        "all-parallel-merge",
        all_ok
            && all_parsed
                .as_ref()
                .and_then(|v| v.get("schema"))
                .map(|x| x.as_str())
                == Some("console-all/v1")
            && all_parsed.as_ref().and_then(|v| v.get("snapshot")).is_some()
            && all_parsed.as_ref().and_then(|v| v.get("quota")).is_some()
            && all_parsed.as_ref().and_then(|v| v.get("ledger")).is_some()
            && all_parsed.as_ref().and_then(|v| v.get("fileIndex")).is_some(),
    );
    // 摘要新鲜度: snapshot.firstScreen 必须等于本轮 ledger/fileIndex, 不是埋的旧值
    let snap_fs = all_parsed
        .as_ref()
        .and_then(|v| v.get("snapshot"))
        .and_then(|v| v.get("firstScreen"));
    check(
        "all-snapshot-summary-fresh",
        snap_fs
            .and_then(|f| f.get("fileIndexLive"))
            .and_then(|x| x.get("hash"))
            == all_parsed
                .as_ref()
                .and_then(|v| v.get("fileIndex"))
                .and_then(|x| x.get("hash"))
            && snap_fs
                .and_then(|f| f.get("ledgerLive"))
                .and_then(|x| x.get("generatedAt"))
                == all_parsed
                    .as_ref()
                    .and_then(|v| v.get("ledger"))
                    .and_then(|x| x.get("generatedAt"))
            && snap_fs
                .and_then(|f| f.get("ledgerLive"))
                .and_then(|x| x.get("entriesCount"))
                != Some(&J::Num(999.0)),
    );
    // --only 子集: 只跑指定段, 输出不含未选段
    let (only_text, only_ok) = run_all_parallel(
        dir,
        &outp,
        None,
        Some((Some(&t_db), Some(&s_db), None)),
        Some((&idx_dir, None, None, None, Some(&idx_cache))),
        None,
        Some(&["ledger", "file-index"]),
        false,
    );
    let only_parsed = parse(&only_text).unwrap_or(J::Null);
    check(
        "all-only-subset",
        only_ok
            && only_parsed.get("ledger").is_some()
            && only_parsed.get("fileIndex").is_some()
            && only_parsed.get("snapshot").is_none()
            && only_parsed.get("quota").is_none(),
    );

    // workspace-scan: 一级目录汇总 + 权重分类(隐私/可清理/重要)
    let ws_dir = dir.join("ws_root");
    let _ = fs::create_dir_all(ws_dir.join("memory"));
    let _ = fs::create_dir_all(ws_dir.join("proj/node_modules/pkg"));
    let _ = fs::create_dir_all(ws_dir.join("proj/__pycache__"));
    fs::write(ws_dir.join("memory/note.md"), "12345").unwrap();
    fs::write(ws_dir.join("proj/node_modules/pkg/index.js"), "1234567").unwrap();
    fs::write(ws_dir.join("proj/__pycache__/x.pyc"), "123").unwrap();
    fs::write(ws_dir.join("proj/secret-token.txt"), "12").unwrap();
    let (ws_text, ws_ok) = dashboard::workspace_scan_json(&ws_dir, None, 10);
    let ws_doc = parse(&ws_text).unwrap_or(J::Null);
    let ws_weights = ws_doc.get("weights");
    check(
        "workspace-scan-weights",
        ws_ok
            && ws_doc.get("scanComplete") == Some(&J::Bool(true))
            && ws_doc.get("workspaceTotalBytes") == Some(&J::Num(17.0))
            && ws_weights
                .and_then(|w| w.get("privacy"))
                .and_then(|w| w.get("bytes"))
                == Some(&J::Num(2.0))
            && ws_weights
                .and_then(|w| w.get("cleanable"))
                .and_then(|w| w.get("bytes"))
                == Some(&J::Num(3.0))
            && ws_weights
                .and_then(|w| w.get("important"))
                .and_then(|w| w.get("bytes"))
                == Some(&J::Num(5.0)),
    );

    // 回归(刑部审续3): 缺失根目录必须报错, 不许假成功空表覆盖好数据
    let (miss_text, miss_ok) =
        dashboard::workspace_scan_json(&dir.join("no-such-workspace-root"), None, 10);
    let miss_doc = parse(&miss_text).unwrap_or(J::Null);
    check(
        "workspace-scan-missing-root-errors",
        !miss_ok
            && miss_doc.get("ok") == Some(&J::Bool(false))
            && miss_doc.get("scanComplete") == Some(&J::Bool(false))
            && miss_doc.get("error").is_some(),
    );

    // 回归(刑部审续3): 顶层符号链接(linkfile/linkdir)与 dashboard.py 同口径跳过不计数
    #[cfg(unix)]
    {
        let _ = std::os::unix::fs::symlink(ws_dir.join("memory/note.md"), ws_dir.join("linkfile"));
        let _ = std::os::unix::fs::symlink(ws_dir.join("memory"), ws_dir.join("linkdir"));
        let (link_text, link_ok) = dashboard::workspace_scan_json(&ws_dir, None, 10);
        let link_doc = parse(&link_text).unwrap_or(J::Null);
        check(
            "workspace-scan-top-symlinks-skipped",
            link_ok
                && link_doc.get("workspaceTotalBytes") == Some(&J::Num(17.0))
                && link_doc.get("skippedTopSymlinks") == Some(&J::Num(2.0)),
        );
    }

    let _ = fs::remove_dir_all(dir);
    ok
}
