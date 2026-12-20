// health / scan CLI (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json_write::esc;
use crate::{health, scan};
use std::path::PathBuf;
use std::process::ExitCode;

// ---------- health / scan --batch / claim-check --stdin CLI (Rust接线第二批路A) ----------

pub(crate) fn health_cli(args: &[String]) -> ExitCode {
    // health <w:<wakeup>|none> <age|none> [yes|no|unknown] [started0|1]
    //   [unconfirmed|none] [awaiting0|1] [configured|-1] [receipt_kind|none]
    //   [unconfirmed_bad0|1] [receipt_note0..3]
    // 旧位置参兼容: 前五参位置不变; 扩展参缺省 awaiting=0 configured=-1
    // (目标数未知) receipt_kind=none unconfirmed_bad=0 receipt_note=0。
    let usage = |msg: &str| -> ExitCode {
        eprintln!("用法错误: health {msg}");
        ExitCode::from(2)
    };
    if args.len() > 12 {
        return usage("参数过多");
    }
    // w: 前缀 = 字面枚举 (含 "none"); 裸 "none" = 缺失; 裸枚举兼容旧调用。
    let wakeup = match args.get(2).map(|x| x.as_str()) {
        None | Some("none") => None,
        Some(w) => Some(w.strip_prefix("w:").unwrap_or(w)),
    };
    let parse_secs = |idx: usize, name: &str| -> Result<Option<f64>, ExitCode> {
        match args.get(idx).map(|x| x.as_str()) {
            None | Some("none") => Ok(None),
            Some(v) => v
                .parse::<f64>()
                .map(Some)
                .map_err(|_| usage(&format!("{name} 须为秒数或 none"))),
        }
    };
    let parse_flag = |idx: usize, name: &str| -> Result<bool, ExitCode> {
        match args.get(idx).map(|x| x.as_str()) {
            None | Some("0") => Ok(false),
            Some("1") => Ok(true),
            _ => Err(usage(&format!("{name} 须为 0 或 1"))),
        }
    };
    let age = match parse_secs(3, "age") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let has_task = match args.get(4).map(|x| x.as_str()) {
        None | Some("unknown") => None,
        Some("yes") => Some(true),
        Some("no") => Some(false),
        _ => return usage("hasApprovedTask 须为 yes/no/unknown"),
    };
    let started = match parse_flag(5, "started") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let unconfirmed = match parse_secs(6, "unconfirmed") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let awaiting = match parse_flag(7, "awaiting") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let configured = match args.get(8).map(|x| x.as_str()) {
        None => None,
        Some(v) => match v.parse::<i64>() {
            Ok(n) if n >= 0 => Some(n),
            Ok(_) => None, // -1 (及其余负数) = 目标数未知/异常
            Err(_) => return usage("configured 须为目标数或 -1"),
        },
    };
    let receipt_kind = args.get(9).map(|x| x.as_str()).filter(|x| *x != "none");
    let unconfirmed_bad = match parse_flag(10, "unconfirmed_bad") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let receipt_note: u8 = match args.get(11).map(|x| x.as_str()) {
        None => 0,
        Some(v) => match v.parse::<u8>() {
            Ok(n) if n <= 3 => n,
            _ => return usage("receipt_note 须为 0..3"),
        },
    };
    let v = health::assess_full(health::FullHealthInput {
        wakeup,
        record_age_sec: age,
        has_approved_task: has_task,
        started_confirmed: started,
        unconfirmed_sec: unconfirmed,
        awaiting_approval: awaiting,
        configured_goals: configured,
        receipt_kind,
        unconfirmed_bad,
        receipt_note,
    });
    let mut lab = String::new();
    esc(&v.label, &mut lab);
    println!(
        "{{\"state\":\"{}\",\"level\":\"{:?}\",\"blocked\":{},\"startedConfirmed\":{},\"label\":{}}}",
        v.state, v.level, v.blocked, v.started_confirmed, lab
    );
    ExitCode::from(if v.blocked { 1 } else { 0 })
}

pub(crate) fn scan_cli(args: &[String]) -> ExitCode {
    match args.get(2).map(|x| x.as_str()) {
        Some("--batch") => {
            if args.len() != 3 {
                eprintln!("用法: console-core scan --batch");
                return ExitCode::from(2);
            }
            use std::io::Read as _;
            let mut text = String::new();
            if std::io::stdin().read_to_string(&mut text).is_err() {
                eprintln!("scan --batch stdin 读失败拒绝放行");
                return ExitCode::from(3);
            }
            let paths: Vec<&str> = text.lines().filter(|l| !l.is_empty()).collect();
            if paths.iter().any(|p| p.contains('\t')) {
                eprintln!("用法错误: scan --batch 路径含 tab, TSV 无法表达");
                return ExitCode::from(2);
            }
            match scan::scan_batch(paths.iter().copied()) {
                Ok((hits, files)) => {
                    for h in &hits {
                        println!("{}\t{}\t{}\t{}", h.path, h.hit.line, h.hit.category, h.hit.rule);
                    }
                    println!("hits={} files={}", hits.len(), files);
                    ExitCode::from(if hits.is_empty() { 0 } else { 1 })
                }
                Err(errors) => {
                    // 任一读失败: stderr 明标, exit3, stdout 无 hits= 行
                    for e in &errors {
                        eprintln!("{e}");
                    }
                    ExitCode::from(3)
                }
            }
        }
        Some(_) if args.len() == 3 => {
            let inp = PathBuf::from(&args[2]);
            let mut hits = match scan::scan_file(&inp) {
                Ok(h) => h,
                Err(e) => {
                    eprintln!("scan {e}");
                    return ExitCode::from(1);
                }
            };
            hits.extend(scan::scan_paths([inp.to_string_lossy().as_ref()]));
            for h in &hits {
                println!("{}:{}:{}", h.line, h.category, h.rule);
            }
            println!("hits={}", hits.len());
            ExitCode::from(if hits.is_empty() { 0 } else { 1 })
        }
        _ => {
            eprintln!("用法: console-core scan <file> | console-core scan --batch");
            ExitCode::from(2)
        }
    }
}
