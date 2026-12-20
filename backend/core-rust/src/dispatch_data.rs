// 子命令分发: snapshot/translate/quota-sync/ledger/file-index/workspace-scan/all 与默认用法 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::all_parallel::run_all_parallel;
use crate::core_util::atomic_write;
use crate::json_parse::parse;
use crate::json_write::to_string;
use crate::snapshot_core::snapshot_core;
use crate::translate::translate;
use crate::{dashboard, index, ledger, quota};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

pub(crate) fn dispatch_data(args: &[String]) -> ExitCode {
    match args.get(1).map(|x| x.as_str()) {
        Some("snapshot") => {
            let dir = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core snapshot <data_dir> [out_path]");
                    return ExitCode::from(2);
                }
            };
            let out = args
                .get(3)
                .map(PathBuf::from)
                .unwrap_or_else(|| dir.join("console-snapshot.json"));
            let (snap_text, ok) = snapshot_core(&dir, &out);
            println!("{snap_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("translate") => {
            let inp = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core translate <cards.json> [out_path]");
                    return ExitCode::from(2);
                }
            };
            let text = match fs::read_to_string(&inp) {
                Ok(t) => t,
                Err(e) => {
                    eprintln!("读不到输入: {e}");
                    return ExitCode::from(1);
                }
            };
            let v = match parse(&text) {
                Ok(v) => v,
                Err(e) => {
                    eprintln!("输入 JSON 解析失败: {e}");
                    return ExitCode::from(1);
                }
            };
            let out_text = to_string(&translate(&v));
            match args.get(3) {
                Some(o) => {
                    if let Err(e) = atomic_write(Path::new(o), &out_text) {
                        eprintln!("{e}");
                        return ExitCode::from(1);
                    }
                }
                None => println!("{out_text}"),
            }
            ExitCode::from(0)
        }
        Some("quota-sync") => {
            let src = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core quota-sync <src_json> <out_json> [--prev-fetched <iso>] [--max-age <sec>]");
                    return ExitCode::from(2);
                }
            };
            let out = match args.get(3) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core quota-sync <src_json> <out_json> [--prev-fetched <iso>] [--max-age <sec>]");
                    return ExitCode::from(2);
                }
            };
            let mut prev_fetched: Option<String> = None;
            let mut max_age: Option<i64> = None;
            let mut i = 4;
            while i < args.len() {
                match args[i].as_str() {
                    "--prev-fetched" => {
                        prev_fetched = args.get(i + 1).cloned();
                        i += 2;
                    }
                    "--max-age" => {
                        max_age = args.get(i + 1).and_then(|v| v.parse::<i64>().ok());
                        i += 2;
                    }
                    _ => i += 1,
                }
            }
            let (res, ok) = quota::quota_sync(&src, &out, prev_fetched.as_deref(), max_age);
            println!("{}", to_string(&res));
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("ledger") => {
            let tasks = args.get(2).map(PathBuf::from);
            let score = args.get(3).filter(|s| !s.is_empty() && *s != "-").map(PathBuf::from);
            let out = args.get(4).map(PathBuf::from);
            let (doc_text, ok) = ledger::reconcile_ledger_json(
                tasks.as_deref(),
                score.as_deref(),
                out.as_deref(),
            );
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("file-index") => {
            let root = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core file-index <root_dir> [out_json] [--query <q>] [--limit <n>] [--cache <path>]");
                    return ExitCode::from(2);
                }
            };
            let mut out: Option<PathBuf> = None;
            let mut query: Option<String> = None;
            let mut limit: Option<usize> = None;
            let mut cache: Option<PathBuf> = None;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--query" => {
                        query = args.get(i + 1).cloned();
                        i += 2;
                    }
                    "--limit" => {
                        limit = args.get(i + 1).and_then(|v| v.parse::<usize>().ok());
                        i += 2;
                    }
                    "--cache" => {
                        cache = args.get(i + 1).map(PathBuf::from);
                        i += 2;
                    }
                    v if !v.starts_with("--") && out.is_none() => {
                        out = Some(PathBuf::from(v));
                        i += 1;
                    }
                    _ => i += 1,
                }
            }
            let (doc_text, ok) = index::build_file_index_json_cached(
                &root,
                out.as_deref(),
                query.as_deref(),
                limit,
                cache.as_deref(),
            );
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("workspace-scan") => {
            let root = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core workspace-scan <root_dir> [out_json] [--budget <sec>]");
                    return ExitCode::from(2);
                }
            };
            let mut out: Option<PathBuf> = None;
            let mut budget: u64 = 120;
            let mut units_file: Option<PathBuf> = None;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--budget" => {
                        budget = args.get(i + 1).and_then(|v| v.parse::<u64>().ok()).unwrap_or(120);
                        i += 2;
                    }
                    "--units-file" => {
                        // 分片扫描(高标准验收8): 每行一个单元相对路径
                        units_file = args.get(i + 1).map(PathBuf::from);
                        i += 2;
                    }
                    v if !v.starts_with("--") && out.is_none() => {
                        out = Some(PathBuf::from(v));
                        i += 1;
                    }
                    _ => i += 1,
                }
            }
            let (doc_text, ok) = match &units_file {
                Some(uf) => {
                    let units: Vec<String> = std::fs::read_to_string(uf)
                        .map(|t| t.lines().map(|l| l.to_string()).collect())
                        .unwrap_or_default();
                    dashboard::workspace_scan_units_json(&root, &units, out.as_deref(), budget)
                }
                None => dashboard::workspace_scan_json(&root, out.as_deref(), budget),
            };
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("all") => {
            let data_dir = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core all <data_dir> [--only snapshot,quota,ledger,file-index] [--snapshot-out <p>] [--quota-src <p>] [--quota-out <p>] [--prev-fetched <iso>] [--max-age <sec>] [--tasks <p>] [--score <p>] [--ledger-out <p>] [--index-root <p>] [--index-out <p>] [--index-cache <p>] [--query <q>] [--limit <n>] [--out <p>]; 缺任一段默认失败, 子集须显式 --only");
                    return ExitCode::from(2);
                }
            };
            let mut snap_out: Option<PathBuf> = None;
            let mut quota_src: Option<PathBuf> = None;
            let mut quota_out: Option<PathBuf> = None;
            let mut prev_fetched: Option<String> = None;
            let mut max_age: Option<i64> = None;
            let mut tasks: Option<PathBuf> = None;
            let mut score: Option<PathBuf> = None;
            let mut ledger_out: Option<PathBuf> = None;
            let mut index_root: Option<PathBuf> = None;
            let mut index_out: Option<PathBuf> = None;
            let mut index_cache: Option<PathBuf> = None;
            let mut query: Option<String> = None;
            let mut limit: Option<usize> = None;
            let mut out_path: Option<PathBuf> = None;
            let mut only: Option<Vec<String>> = None;
            let mut full = false;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--snapshot-out" => { snap_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--quota-src" => { quota_src = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--quota-out" => { quota_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--prev-fetched" => { prev_fetched = args.get(i + 1).cloned(); i += 2; }
                    "--max-age" => { max_age = args.get(i + 1).and_then(|v| v.parse::<i64>().ok()); i += 2; }
                    "--tasks" => { tasks = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--score" => { score = args.get(i + 1).filter(|s| !s.is_empty() && *s != "-").map(PathBuf::from); i += 2; }
                    "--ledger-out" => { ledger_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--index-root" => { index_root = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--index-out" => { index_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--index-cache" => { index_cache = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--query" => { query = args.get(i + 1).cloned(); i += 2; }
                    "--limit" => { limit = args.get(i + 1).and_then(|v| v.parse::<usize>().ok()); i += 2; }
                    "--out" => { out_path = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--full" => { full = true; i += 1; }
                    "--only" => {
                        only = args.get(i + 1).map(|v| {
                            v.split(',').map(|x| x.trim().to_string()).filter(|x| !x.is_empty()).collect()
                        });
                        i += 2;
                    }
                    _ => i += 1,
                }
            }
            let snap_out_p = snap_out.unwrap_or_else(|| data_dir.join("console-snapshot.json"));
            let quota_out_p = quota_out.unwrap_or_else(|| data_dir.join("quota-live.json"));
            let quota_cfg = quota_src
                .as_deref()
                .map(|src| (src, quota_out_p.as_path(), prev_fetched.as_deref(), max_age));
            let ledger_cfg = if tasks.is_some() || score.is_some() {
                Some((tasks.as_deref(), score.as_deref(), ledger_out.as_deref()))
            } else {
                None
            };
            let index_cfg = index_root.as_deref().map(|root| {
                (root, index_out.as_deref(), query.as_deref(), limit, index_cache.as_deref())
            });
            // 缺段不静默 ok(刑部审Rust4): 无 --only 时四段齐全才跑;
            // 有 --only 时所选段参数齐全才跑。缺段 fail-fast 不产生副作用。
            let required: Vec<&str> = match &only {
                Some(list) => list.iter().map(|x| x.as_str()).collect(),
                None => vec!["snapshot", "quota", "ledger", "file-index"],
            };
            let known = ["snapshot", "quota", "ledger", "file-index"];
            if required.is_empty() || required.iter().any(|r| !known.contains(r)) {
                eprintln!("--only 只能取 snapshot,quota,ledger,file-index 的非空子集");
                return ExitCode::from(2);
            }
            let mut missing: Vec<&str> = Vec::new();
            if required.contains(&"quota") && quota_src.is_none() {
                missing.push("quota(--quota-src)");
            }
            if required.contains(&"ledger") && tasks.is_none() {
                missing.push("ledger(--tasks)");
            }
            if required.contains(&"file-index") && index_root.is_none() {
                missing.push("file-index(--index-root)");
            }
            if !missing.is_empty() {
                println!(
                    "{{\"schema\":\"console-all/v1\",\"engine\":\"console-core-rust\",\"ok\":false,\"error\":\"all 缺段: {}; 子集须显式 --only\",\"missingSegments\":[{}]}}",
                    missing.join(","),
                    missing.iter().map(|m| format!("\"{m}\"")).collect::<Vec<_>>().join(",")
                );
                return ExitCode::from(1);
            }
            let only_refs: Option<Vec<&str>> =
                only.as_ref().map(|l| l.iter().map(|x| x.as_str()).collect());
            let (doc_text, ok) = run_all_parallel(
                &data_dir,
                &snap_out_p,
                quota_cfg,
                ledger_cfg,
                index_cfg,
                out_path.as_deref(),
                only_refs.as_deref(),
                full,
            );
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        _ => {
            eprintln!("用法: console-core <all|snapshot|translate|quota-sync|ledger|file-index|workspace-scan|selftest|health|scan|claim-check|transition-check|prepare-check|refill-check|artifact-check|snapshot-check|quota-evidence-check|bot-quota-check|goal-contract-check|issue-event-check|channel-task-check|route-attention-check|org-check|resource-config-check|goal-replan-check|goal-schedule-check|goal-review-check|model-resources-check|cost-amount-check|context-guard-check|batch-check|gate-scan|health-json|claim-decide> ...");
            ExitCode::from(2)
        }
    }
}
