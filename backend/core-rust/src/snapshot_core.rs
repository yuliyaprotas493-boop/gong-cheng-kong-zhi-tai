// snapshot 并行读全与总快照组装 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::core_util::{atomic_write, fnv1a, iso_utc_from_secs, now_ms};
use crate::json::J;
use crate::json_parse::parse;
use crate::json_write::{esc, obj, s, to_string_with_cap};
use crate::live_proc::scan_live_processes;
use crate::snapshot_file::{scan_one_live_file, FileScanResult};
use crate::snapshot_summary::{first_screen_context, first_screen_cost, summary_file_index, summary_ledger};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

// ---------- snapshot: 并行读全 + /proc 并行采集, 单次序列化, 出紧凑总快照 ----------
pub(crate) fn snapshot_core(dir: &Path, out: &Path) -> (String, bool) {
    snapshot_core_t(dir, out, 4)
}

pub(crate) fn snapshot_core_t(dir: &Path, out: &Path, threads: usize) -> (String, bool) {
    let t0 = std::time::Instant::now();
    let gen_ms = now_ms();
    let gen_iso = iso_utc_from_secs((gen_ms / 1000) as u64);

    let mut files: Vec<PathBuf> = Vec::new();
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if let Some(name) = p.file_name().and_then(|n| n.to_str()) {
                if name.ends_with("-live.json") || name == "sansheng-live.json" {
                    files.push(p);
                }
            }
        }
    }
    files.sort();

    // 并行：/proc 进程扫描(后台线程) + 主线程流式扫描/解析 *-live.json
    let (live_procs, file_results) = std::thread::scope(|sc| {
        let proc_handle = sc.spawn(scan_live_processes);
        let results: Vec<FileScanResult> = if files.len() >= 6 && threads > 1 {
            // 多文件并行读+校验+解析, 分块拼接保持确定顺序(all 内线程预算防超订)
            let chunk = files.len().div_ceil(threads.min(files.len()));
            let handles: Vec<_> = files
                .chunks(chunk)
                .map(|c| sc.spawn(move || c.iter().map(|p| scan_one_live_file(p)).collect::<Vec<_>>()))
                .collect();
            handles.into_iter().flat_map(|h| h.join().unwrap_or_default()).collect()
        } else {
            files.iter().map(|p| scan_one_live_file(p)).collect()
        };
        let procs = proc_handle.join().unwrap_or_default();
        (procs, results)
    });

    let mut sections = Vec::with_capacity(file_results.len());
    let mut all_ok = true;
    let mut total_bytes: u64 = 0;

    let mut sessions_doc: Option<J> = None;
    let mut context_doc: Option<J> = None;
    let mut cost_doc: Option<J> = None;
    let mut ledger_doc: Option<J> = None;
    let mut file_index_doc: Option<J> = None;

    for r in file_results {
        total_bytes += r.bytes;
        if !r.ok {
            all_ok = false;
        }
        if let Some(doc) = r.kept_doc {
            if r.name == "sessions-live.json" {
                sessions_doc = Some(doc);
            } else if r.name == "context-live.json" {
                context_doc = Some(doc);
            } else if r.name == "cost-live.json" {
                cost_doc = Some(doc);
            } else if r.name == "ledger-live.json" {
                ledger_doc = Some(doc);
            } else if r.name == "file-index-live.json" {
                file_index_doc = Some(doc);
            }
        }
        let counts_j = J::Obj(
            r.counts
                .into_iter()
                .map(|(k, n)| (k, J::Num(n as f64)))
                .collect(),
        );
        sections.push(obj(vec![
            ("file", J::Str(r.name)),
            ("ok", J::Bool(r.ok)),
            ("bytes", J::Num(r.bytes as f64)),
            ("ageSec", J::Num(r.age_sec)),
            ("counts", counts_j),
            ("error", J::Str(r.err)),
        ]));
    }

    // 实时进程扫描 + sessions-live 聚合 => 真实正在干活计数
    let mut live_workers_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    let mut live_workers = 0usize;
    let mut live_daemons = 0usize;
    for lp in &live_procs {
        if lp.kind == "worker" {
            live_workers += 1;
            *live_workers_by_agent.entry(lp.agent.clone()).or_insert(0) += 1;
        } else {
            live_daemons += 1;
        }
    }

    let mut sessions_total = 0usize;
    let mut sessions_running = 0usize;
    let mut sessions_waiting = 0usize;
    let mut sessions_idle = 0usize;
    let mut sessions_unverified = 0usize;
    let mut sessions_error = 0usize;
    let mut sessions_running_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    let mut sessions_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    // 截断明标 (P3): 上限 120, 超出计入 truncated, counts 与列表同源
    let mut compact_sessions: Vec<J> = Vec::with_capacity(120);
    let mut waiting_for_you: Vec<J> = Vec::new();
    let mut sessions_gen_at = String::new();

    if let Some(J::Obj(sd_pairs)) = sessions_doc {
        let mut sessions_arr: Option<Vec<J>> = None;
        for (k, v) in sd_pairs {
            match k.as_str() {
                "generatedAt" => {
                    if let J::Str(sv) = v {
                        sessions_gen_at = sv;
                    }
                }
                "waitingForYou" => {
                    if let J::Arr(wfy) = v {
                        waiting_for_you = wfy;
                    }
                }
                "sessions" => {
                    if let J::Arr(arr) = v {
                        sessions_arr = Some(arr);
                    }
                }
                _ => {}
            }
        }
        if let Some(arr) = sessions_arr {
            sessions_total = arr.len();
            for item in arr {
                let mut agent = String::new();
                let mut state = String::new();
                let mut title = J::Null;
                let mut model = J::Null;
                let mut last_act = J::Null;
                let mut tokens = J::Null;
                let mut session_id = J::Null;
                let mut display_name = J::Null;
                let mut seat_name = J::Null;
                let mut fn_name = J::Null;
                let need_compact = compact_sessions.len() < 120;
                if let J::Obj(ipairs) = item {
                    for (k, v) in ipairs {
                        match k.as_str() {
                            "agent" => {
                                if let J::Str(sv) = v {
                                    agent = sv;
                                }
                            }
                            "state" => {
                                if let J::Str(sv) = v {
                                    state = sv;
                                }
                            }
                            "title" if need_compact => title = v,
                            "model" if need_compact => model = v,
                            "lastActivityAt" if need_compact => last_act = v,
                            "tokens" if need_compact => tokens = v,
                            "sessionId" if need_compact => session_id = v,
                            "displayName" if need_compact => display_name = v,
                            "seatName" if need_compact => seat_name = v,
                            "fn" if need_compact => fn_name = v,
                            _ => {}
                        }
                    }
                }
                if agent.is_empty() {
                    agent.push_str("unknown");
                }
                if state.is_empty() {
                    state.push_str("idle");
                }
                *sessions_by_agent.entry(agent.clone()).or_insert(0) += 1;
                match state.as_str() {
                    "running" => {
                        sessions_running += 1;
                        *sessions_running_by_agent.entry(agent.clone()).or_insert(0) += 1;
                    }
                    "waiting" => sessions_waiting += 1,
                    "error" => sessions_error += 1,
                    // unverified = 可能卡住, 不计入 idle (P3)
                    "unverified" => sessions_unverified += 1,
                    _ => sessions_idle += 1,
                }
                if need_compact {
                    compact_sessions.push(obj(vec![
                        ("agent", J::Str(agent)),
                        ("title", title),
                        ("model", model),
                        ("state", J::Str(state)),
                        ("lastActivityAt", last_act),
                        ("tokens", tokens),
                        ("sessionId", session_id),
                        ("displayName", display_name),
                        ("seatName", seat_name),
                        ("fn", fn_name),
                    ]));
                }
            }
        }
    }
    if sessions_waiting == 0 && !waiting_for_you.is_empty() {
        sessions_waiting = waiting_for_you.len();
    }

    // 合并口径：按 agent 取 max(会话running, /proc 活worker)，不重复计也不漏计
    let mut all_agents: BTreeMap<String, usize> = sessions_running_by_agent;
    for (a, n) in &live_workers_by_agent {
        let entry = all_agents.entry(a.clone()).or_insert(0);
        if *n > *entry {
            *entry = *n;
        }
    }
    let active_working: usize = all_agents.values().sum();

    // 把 /proc 里正在干活但 sessions-live 没覆盖到的 worker 补进首屏 sessions 列表顶部
    let mut live_session_rows: Vec<J> = Vec::with_capacity(live_workers + compact_sessions.len());
    for lp in &live_procs {
        if lp.kind == "worker" {
            live_session_rows.push(obj(vec![
                ("agent", s(&lp.agent)),
                ("title", s(&format!("实时进程 {} (pid {})", lp.comm, lp.pid))),
                ("model", s("")),
                ("state", s("running")),
                ("lastActivityAt", s(&gen_iso)),
                ("tokens", obj(vec![("total", J::Num(0.0))])),
            ]));
        }
    }
    let sessions_truncated = sessions_total.saturating_sub(compact_sessions.len());
    live_session_rows.extend(compact_sessions);

    let mut by_agent_arr: Vec<J> = Vec::with_capacity(sessions_by_agent.len() + live_workers_by_agent.len());
    for (a, n) in &sessions_by_agent {
        by_agent_arr.push(obj(vec![("agent", s(a)), ("count", J::Num(*n as f64))]));
    }
    for (a, n) in &live_workers_by_agent {
        if !sessions_by_agent.contains_key(a) {
            by_agent_arr.push(obj(vec![("agent", s(a)), ("count", J::Num(*n as f64))]));
        }
    }

    let procs_j: Vec<J> = live_procs
        .into_iter()
        .map(|lp| {
            obj(vec![
                ("pid", J::Num(lp.pid as f64)),
                ("agent", J::Str(lp.agent)),
                ("kind", J::Str(lp.kind)),
                ("comm", J::Str(lp.comm)),
            ])
        })
        .collect();

    let working_j = obj(vec![
        ("activeWorking", J::Num(active_working as f64)),
        ("sessionsRunning", J::Num(sessions_running as f64)),
        ("sessionsWaiting", J::Num(sessions_waiting as f64)),
        ("sessionsIdle", J::Num(sessions_idle as f64)),
        ("sessionsUnverified", J::Num(sessions_unverified as f64)),
        ("sessionsTruncated", J::Num(sessions_truncated as f64)),
        ("sessionsError", J::Num(sessions_error as f64)),
        ("sessionsTotal", J::Num(sessions_total as f64)),
        ("liveWorkers", J::Num(live_workers as f64)),
        ("liveDaemons", J::Num(live_daemons as f64)),
        ("liveProcesses", J::Arr(procs_j)),
        ("measuredAt", s(&gen_iso)),
    ]);

    let first_screen_sessions = obj(vec![
        ("generatedAt", s(if sessions_gen_at.is_empty() { &gen_iso } else { &sessions_gen_at })),
        ("counts", obj(vec![
            ("sessions", J::Num((sessions_total + live_workers) as f64)),
            ("running", J::Num(active_working as f64)),
            ("waiting", J::Num(sessions_waiting as f64)),
            ("unverified", J::Num(sessions_unverified as f64)),
            ("truncated", J::Num(sessions_truncated as f64)),
        ])),
        ("byAgent", J::Arr(by_agent_arr)),
        ("waitingForYou", J::Arr(waiting_for_you)),
        ("sessions", J::Arr(live_session_rows)),
    ]);

    let first_screen_context = first_screen_context(context_doc, &gen_iso);
    let first_screen_cost = first_screen_cost(cost_doc, &gen_iso);

    // ledger/file-index 摘要进首屏快照: 前端一次读 console-snapshot 即拿到,
    // 两份 Rust 产物从此有真实读取方(完整明细仍在各自 *-live.json)。
    let first_screen_ledger = ledger_doc.as_ref().map(summary_ledger).unwrap_or(J::Null);
    let first_screen_file_index = file_index_doc
        .as_ref()
        .map(summary_file_index)
        .unwrap_or(J::Null);

    let snap = obj(vec![
        ("schema", s("console-snapshot/v2")),
        ("generatedAt", s(&gen_iso)),
        ("generatedAtMs", J::Num(gen_ms as f64)),
        ("engine", s("console-core-rust")),
        ("ok", J::Bool(all_ok)),
        ("fileCount", J::Num(files.len() as f64)),
        ("totalBytes", J::Num(total_bytes as f64)),
        ("working", working_j),
        ("firstScreen", obj(vec![
            ("sessionsLive", first_screen_sessions),
            ("contextLive", first_screen_context),
            ("costLive", first_screen_cost),
            ("ledgerLive", first_screen_ledger),
            ("fileIndexLive", first_screen_file_index),
        ])),
        ("sections", J::Arr(sections)),
    ]);

    // 单次序列化 + 原地追加 hash/buildMs，避免二次序列化
    let mut final_text = to_string_with_cap(&snap, 32768);
    let hash = fnv1a(final_text.as_bytes());
    let build_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if final_text.ends_with('}') {
        final_text.pop();
        use std::fmt::Write;
        let _ = write!(final_text, ",\"hash\":\"{hash}\",\"buildMs\":{build_ms}}}");
    }
    if let Err(e) = atomic_write(out, &final_text) {
        all_ok = false;
        if final_text.ends_with('}') {
            final_text.pop();
            final_text.push_str(",\"writeError\":");
            esc(&e, &mut final_text);
            final_text.push('}');
        }
    }
    (final_text, all_ok)
}

pub(crate) fn snapshot(dir: &Path, out: &Path) -> (J, bool) {
    let (text, ok) = snapshot_core(dir, out);
    (parse(&text).unwrap_or(J::Null), ok)
}
