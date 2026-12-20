// 子命令分发: gate-scan/health-json/claim-decide (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::gate;
use crate::{claim, health};
use std::env;
use std::fs;
use crate::json::J;
use crate::json_parse::parse;
use crate::json_write::to_string;
use std::path::PathBuf;
use std::process::ExitCode;

pub(crate) fn dispatch_ops(args: &[String]) -> Option<ExitCode> {
    Some(match args.get(1).map(|x| x.as_str()) {
        Some("gate-scan") => {
            // 推仓闸门判定 (批1): Python gate-push-scan.py 薄入口调用本子命令,
            // 判定/扫描全在 Rust; 本进程失败 Python 侧 fail-closed 退2 不放行。
            let root = match args.get(2) { Some(d) => PathBuf::from(d), None => { eprintln!("用法: console-core gate-scan <root> [--config F] [--script-dir D] [--files-from F]"); return Some(ExitCode::from(2)); } };
            if !root.is_dir() { eprintln!("目录不存在: {}", root.display()); return Some(ExitCode::from(2)); }
            let mut script_dir = root.join("scripts");
            let mut cli_configs: Vec<PathBuf> = Vec::new();
            let mut files_from: Option<PathBuf> = None;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--config" => { match args.get(i + 1) { Some(c) => cli_configs.push(PathBuf::from(c)), None => { eprintln!("--config 缺路径"); return Some(ExitCode::from(2)); } } i += 2; }
                    "--script-dir" => { if let Some(d) = args.get(i + 1) { script_dir = PathBuf::from(d); } i += 2; }
                    // 确切上传集 (刑部条件3): 逐行相对路径清单, 只扫清单
                    "--files-from" => { match args.get(i + 1) { Some(c) => files_from = Some(PathBuf::from(c)), None => { eprintln!("--files-from 缺路径"); return Some(ExitCode::from(2)); } } i += 2; }
                    other => { eprintln!("未知参数: {other}"); return Some(ExitCode::from(2)); }
                }
            }
            let mut layers: Vec<(PathBuf, bool)> = vec![(script_dir.join("gate-scan.conf.json"), false)];
            if let Ok(env_p) = env::var("GATE_SCAN_PRIVATE_CONF") {
                if !env_p.trim().is_empty() { layers.push((PathBuf::from(env_p.trim()), true)); }
            }
            for c in cli_configs { layers.push((c, true)); }
            let exact = match &files_from {
                None => None,
                Some(f) => match fs::read_to_string(f) {
                    Ok(text) => Some(text.lines().map(|l| l.trim().to_string())
                        .filter(|l| !l.is_empty()).collect::<Vec<_>>()),
                    Err(e) => { eprintln!("✗ 上传集清单读失败: {}（{e}），拒绝放行", f.display()); return Some(ExitCode::from(2)); }
                },
            };
            ExitCode::from(gate::run_gate_files(&root, &layers, exact) as u8)
        }
        Some("health-json") => {
            // 目标自动执行判定 (批2): stdin status JSON, stdout 判定 JSON。
            use std::io::Read as _;
            let mut text = String::new();
            if std::io::stdin().read_to_string(&mut text).is_err() { return Some(ExitCode::from(2)); }
            let Ok(doc) = parse(&text) else { eprintln!("health-json 输入不是合法 JSON"); return Some(ExitCode::from(2)); };
            let detail = doc.get("goalAutorunDetail").cloned().unwrap_or(J::Obj(vec![]));
            let now_epoch = match doc.get("nowEpoch") { Some(J::Num(n)) => *n, _ => 0.0 };
            let nonneg = |v: Option<&J>| -> Option<f64> {
                match v { Some(J::Num(n)) if n.is_finite() && *n >= 0.0 => Some(*n), _ => None }
            };
            let (unconfirmed_sec, unconfirmed_bad) =
                if detail.get("unconfirmedSec").is_some() {
                    match nonneg(detail.get("unconfirmedSec")) { Some(v) => (Some(v), false), None => (None, true) }
                } else if detail.get("unconfirmedSince").is_some() {
                    match nonneg(detail.get("unconfirmedSince")) {
                        Some(v) if now_epoch - v >= 0.0 => (Some(now_epoch - v), false),
                        _ => (None, true),
                    }
                } else { (None, false) };
            let receipt = detail.get("receipt").cloned().unwrap_or(J::Obj(vec![]));
            let receipt_kind = match receipt.get("kind") { Some(J::Str(s)) => Some(s.clone()), _ => None };
            let id_eq = |a: Option<&J>, b: Option<&J>| -> bool {
                matches!((a, b), (Some(J::Str(x)), Some(J::Str(y))) if !x.is_empty() && x == y)
                    || matches!((a, b), (Some(J::Num(x)), Some(J::Num(y))) if x == y)
            };
            let ids_match = id_eq(receipt.get("taskId"), detail.get("taskId"))
                && id_eq(receipt.get("attemptId"), detail.get("attemptId"));
            let receipt_started = ids_match
                && matches!(receipt_kind.as_deref(), Some("started") | Some("result"));
            let receipt_note: u8 = if receipt_started { 1 }
                else if ids_match { 2 }
                else if matches!(&receipt, J::Obj(m) if !m.is_empty()) { 3 } else { 0 };
            let configured_goals = match detail.get("configuredGoals") {
                Some(J::Num(n)) if *n >= 0.0 && n.fract() == 0.0
                    && doc.get("_configuredGoalsIsInt") != Some(&J::Bool(false)) => Some(*n as i64),
                _ => None,
            };
            let wakeup_s = match doc.get("goalWakeup") { Some(J::Str(s)) => Some(s.clone()), _ => None };
            let has_task = match detail.get("hasApprovedTask") { Some(J::Bool(b)) => Some(*b), _ => None };
            let v = health::assess_full(health::FullHealthInput {
                wakeup: wakeup_s.as_deref(),
                record_age_sec: nonneg(detail.get("recordAgeSec")),
                has_approved_task: has_task,
                started_confirmed: receipt_started,
                unconfirmed_sec,
                awaiting_approval: detail.get("awaitingApproval") == Some(&J::Bool(true)),
                configured_goals,
                receipt_kind: receipt_kind.as_deref(),
                unconfirmed_bad,
                receipt_note,
            });
            let inp_wakeup = wakeup_s;
            let inp_has = has_task;
            let out = J::Obj(vec![
                ("wakeup".into(), inp_wakeup.map(J::Str).unwrap_or(J::Null)),
                ("hasApprovedTask".into(), inp_has.map(J::Bool).unwrap_or(J::Null)),
                ("blocked".into(), J::Bool(v.blocked)),
                ("startedConfirmed".into(), J::Bool(v.started_confirmed)),
                ("recordAgeSec".into(), detail.get("recordAgeSec").cloned().unwrap_or(J::Null)),
                ("receiptKind".into(), receipt_kind.map(J::Str).unwrap_or(J::Null)),
                ("unconfirmedSec".into(), unconfirmed_sec.map(J::Num).unwrap_or(J::Null)),
                ("unconfirmedOverdue".into(), J::Bool(unconfirmed_sec.map(|x| x > 300.0).unwrap_or(false))),
                ("state".into(), J::Str(v.state.to_string())),
                ("label".into(), J::Str(v.label)),
            ]);
            println!("{}", to_string(&out));
            ExitCode::from(0)
        }
        Some("claim-decide") => {
            // 独占领取判定 (批3): Rust 状态机判定, Python 持 flock 落盘 (唯一写者)。
            // stdin {action,nowEpoch,holder,token,leaseSeconds,item,claimExpiresEpoch}
            // stdout {ok,errorCode,error,claim{...epoch},traces[],reclaimed}
            use std::io::Read as _;
            let mut text = String::new();
            if std::io::stdin().read_to_string(&mut text).is_err() { return Some(ExitCode::from(2)); }
            let Ok(doc) = parse(&text) else { eprintln!("claim-decide 输入不是合法 JSON"); return Some(ExitCode::from(2)); };
            let action = doc.get("action").map(|v| v.as_str().to_string()).unwrap_or_default();
            let now = match doc.get("nowEpoch") { Some(J::Num(n)) => *n as i64, _ => 0 };
            let item = doc.get("item").cloned().unwrap_or(J::Obj(vec![]));
            fn collect_fields(v: &J, out: &mut Vec<(String, String)>) {
                match v {
                    J::Obj(m) => for (k, val) in m {
                        out.push((k.clone(), if let J::Str(s) = val { s.clone() } else { String::new() }));
                        collect_fields(val, out);
                    },
                    J::Arr(a) => for val in a {
                        if let J::Str(s) = val { out.push((String::new(), s.clone())); }
                        collect_fields(val, out);
                    },
                    _ => {}
                }
            }
            let mut fields = Vec::new();
            collect_fields(&item, &mut fields);
            let status_raw = item.get("状态").map(|v| v.as_str().to_string()).unwrap_or_default();
            let status = claim::Status::from_ledger_str(&status_raw);
            if action == "claim" && status.is_none() {
                let out = J::Obj(vec![("ok".into(), J::Bool(false)),
                    ("errorCode".into(), J::Str("not_pending".into())),
                    ("error".into(), J::Str(format!("状态={status_raw} 非待派")))]);
                println!("{}", to_string(&out));
                return Some(ExitCode::from(0));
            }
            let mut st = claim::ClaimState::new(status.unwrap_or(claim::Status::Blocked));
            st.fields = fields;
            st.pending_approval = item.get("待批准") == Some(&J::Bool(true));
            let cur = item.get("领取").cloned().unwrap_or(J::Null);
            if let J::Obj(_) = cur {
                st.holder = match cur.get("holder") { Some(J::Str(s)) => Some(s.clone()), _ => None };
                st.token_hash = match cur.get("token_hash") { Some(J::Str(s)) if !s.is_empty() => Some(s.clone()), _ => None };
                st.expires_at = match doc.get("claimExpiresEpoch") { Some(J::Num(n)) => Some(*n as i64), _ => None };
                st.lease_seconds = match cur.get("lease_seconds") { Some(J::Num(n)) => *n as u64, _ => 0 };
                st.reclaims = match cur.get("reclaims") { Some(J::Num(n)) => *n as u64, _ => 0 };
            }
            let holder = doc.get("holder").map(|v| v.as_str().to_string()).unwrap_or_default();
            let token = doc.get("token").map(|v| v.as_str().to_string()).unwrap_or_default();
            let lease = match doc.get("leaseSeconds") { Some(J::Num(n)) => Some(*n as u64), _ => None };
            let old_holder = st.holder.clone().unwrap_or_default();
            let result: Result<bool, claim::ClaimError> = match action.as_str() {
                "claim" => st.claim(&holder, &token, now, lease.unwrap_or(900)).map(|r| r.reclaimed_expired),
                "heartbeat" => st.heartbeat(&token, now, lease).map(|_| false),
                "release" => st.release(&token, now, doc.get("reason").map(|v| v.as_str()).unwrap_or("")).map(|_| false),
                _ => {
                    eprintln!("claim-decide 未知 action: {action}");
                    return Some(ExitCode::from(2));
                }
            };
            match result {
                Ok(reclaimed) => {
                    let claim_json = if st.token_hash.is_some() {
                        J::Obj(vec![
                            ("holder".into(), J::Str(st.holder.clone().unwrap_or_default())),
                            ("token_hash".into(), J::Str(st.token_hash.clone().unwrap_or_default())),
                            ("claimedEpoch".into(), J::Num(st.claimed_at.unwrap_or(now) as f64)),
                            ("heartbeatEpoch".into(), J::Num(st.heartbeat_at.unwrap_or(now) as f64)),
                            ("expiresEpoch".into(), J::Num(st.expires_at.unwrap_or(now) as f64)),
                            ("lease_seconds".into(), J::Num(st.lease_seconds as f64)),
                            ("reclaims".into(), J::Num(st.reclaims as f64)),
                        ])
                    } else { J::Null };
                    // heartbeat 时 claimed_at 不在状态机内, Python 保留原 claimed_at
                    let traces: Vec<J> = st.trace.iter().map(|t| J::Obj(vec![
                        ("action".into(), J::Str(t.action.clone())),
                        ("detail".into(), J::Str(t.detail.clone())),
                    ])).collect();
                    let out = J::Obj(vec![
                        ("ok".into(), J::Bool(true)),
                        ("reclaimed".into(), J::Bool(reclaimed)),
                        ("releasedHolder".into(), J::Str(old_holder)),
                        ("claim".into(), claim_json),
                        ("traces".into(), J::Arr(traces)),
                    ]);
                    println!("{}", to_string(&out));
                    ExitCode::from(0)
                }
                Err(e) => {
                    use claim::ClaimError as CE;
                    let code = match &e {
                        CE::Paused => "paused",
                        CE::UnknownNoRedispatch => "unknown",
                        CE::NotPendingDispatch(_) => "not_pending",
                        CE::PendingApproval => "pending_approval",
                        CE::AlreadyClaimed { .. } => "already_claimed",
                        CE::NoClaim => "no_claim",
                        CE::TokenMismatch => "token_mismatch",
                        CE::LeaseExpired => "lease_expired",
                        CE::LeaseOutOfRange(_) => "lease_range",
                        CE::EmptyHolder => "empty_holder",
                        CE::EmptyToken => "empty_token",
                        _ => "other",
                    };
                    let out = J::Obj(vec![
                        ("ok".into(), J::Bool(false)),
                        ("errorCode".into(), J::Str(code.into())),
                        ("error".into(), J::Str(e.to_string())),
                    ]);
                    println!("{}", to_string(&out));
                    ExitCode::from(0)
                }
            }
        }
        _ => return None,
    })
}
