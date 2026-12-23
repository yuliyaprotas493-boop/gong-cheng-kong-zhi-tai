// 子命令分发: selftest/health/scan 与 *-check 判定 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::cli_claim::claim_check_stdin_cli;
use crate::cli_health_scan::{health_cli, scan_cli};
use crate::cli_refill::refill_check_stdin_cli;
use crate::cli_transition_prepare::{prepare_check_stdin_cli, transition_check_stdin_cli};
use crate::selftest::selftest;
use crate::{artifact, batch, bot_continuity, bot_quota, channel_task, claim, context_guard,
            context_text, cost_amount, engineering_record, goal_contract, goal_projection,
            goal_replan, goal_review, goal_schedule, guard_evidence, image_dimensions,
            issue_event, issue_inbox_summary, model_resources, org, permission_selection,
            public_model_candidate, receipt_recovery, resource_config, rollover_note,
            route_attention, safe_path, seat_selection, seat_usage, session_id};
use std::process::ExitCode;

pub(crate) fn dispatch_check(args: &[String]) -> Option<ExitCode> {
    Some(match args.get(1).map(|x| x.as_str()) {
        Some("selftest") => {
            if selftest() {
                ExitCode::from(0)
            } else {
                ExitCode::from(1)
            }
        }
        Some("elastic-plan") if args.len() == 3 && args[2] == "--stdin" => crate::elastic::cli(),
        Some("project-order") if args.len() == 3 && args[2] == "--stdin" => crate::project_order::cli(),
        Some("health") => health_cli(&args),
        Some("scan") => scan_cli(&args),
        Some("claim-check") => match args.get(2).map(|x| x.as_str()) {
            None => {
                // 纯状态机演示/探针 (裸 claim-check 行为不变)
                let mut st = claim::ClaimState::new(claim::Status::PendingDispatch); st.fields = vec![("目标".into(), "Rust全链路".into())];
                let a = st.claim("rust-gongbu-1", "tok-a", 1000, 600);
                let b = st.claim("rust-other", "tok-b", 1001, 600);
                println!("first={} dup_rejected={} paused_variant={}", a.is_ok(), b.is_err(), claim::is_paused("种.种"));
                ExitCode::from(if a.is_ok() && b.is_err() { 0 } else { 1 })
            }
            Some("--stdin") if args.len() == 3 => claim_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core claim-check [--stdin]");
                ExitCode::from(2)
            }
        },
        Some("transition-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => transition_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core transition-check --stdin");
                ExitCode::from(2)
            }
        },
        Some("prepare-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => prepare_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core prepare-check --stdin");
                ExitCode::from(2)
            }
        },
        Some("refill-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => refill_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core refill-check --stdin");
                ExitCode::from(2)
            }
        },

        Some("artifact-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => artifact::artifact_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core artifact-check --stdin");
                ExitCode::from(2)
            }
        },
        Some("snapshot-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => guard_evidence::snapshot_check_stdin_cli(),
            _ => { eprintln!("用法: console-core snapshot-check --stdin"); ExitCode::from(2) }
        },
        Some("quota-evidence-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => guard_evidence::quota_evidence_check_stdin_cli(),
            _ => { eprintln!("用法: console-core quota-evidence-check --stdin"); ExitCode::from(2) }
        },
        Some("bot-quota-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => bot_quota::bot_quota_check_stdin_cli(),
            _ => { eprintln!("用法: console-core bot-quota-check --stdin"); ExitCode::from(2) }
        },
        Some("goal-contract-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_contract::goal_contract_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-contract-check --stdin"); ExitCode::from(2) }
        },
        Some("issue-event-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => issue_event::issue_event_check_stdin_cli(),
            _ => { eprintln!("用法: console-core issue-event-check --stdin"); ExitCode::from(2) }
        },
        Some("channel-task-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => channel_task::channel_task_check_stdin_cli(),
            _ => { eprintln!("用法: console-core channel-task-check --stdin"); ExitCode::from(2) }
        },
        Some("route-attention-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => route_attention::route_attention_check_stdin_cli(),
            _ => { eprintln!("用法: console-core route-attention-check --stdin"); ExitCode::from(2) }
        },
        Some("org-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => org::org_check_stdin_cli(),
            _ => { eprintln!("用法: console-core org-check --stdin"); ExitCode::from(2) }
        },
        Some("resource-config-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => resource_config::resource_config_check_stdin_cli(),
            _ => { eprintln!("用法: console-core resource-config-check --stdin"); ExitCode::from(2) }
        },
        Some("goal-replan-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_replan::goal_replan_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-replan-check --stdin"); ExitCode::from(2) }
        }
        Some("goal-schedule-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_schedule::goal_schedule_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-schedule-check --stdin"); ExitCode::from(2) }
        }
        Some("goal-review-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_review::goal_review_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-review-check --stdin"); ExitCode::from(2) }
        }
        Some("model-resources-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => model_resources::model_resources_check_stdin_cli(),
            _ => { eprintln!("用法: console-core model-resources-check --stdin"); ExitCode::from(2) }
        },
        Some("cost-amount-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => cost_amount::cost_amount_check_stdin_cli(),
            _ => { eprintln!("用法: console-core cost-amount-check --stdin"); ExitCode::from(2) }
        },
        Some("context-guard-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => context_guard::context_guard_check_stdin_cli(),
            _ => { eprintln!("用法: console-core context-guard-check --stdin"); ExitCode::from(2) }
        },
        Some("seat-selection-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => seat_selection::seat_selection_check_stdin_cli(),
            _ => { eprintln!("用法: console-core seat-selection-check --stdin"); ExitCode::from(2) }
        },
        Some("seat-usage-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => seat_usage::seat_usage_check_stdin_cli(),
            _ => { eprintln!("用法: console-core seat-usage-check --stdin"); ExitCode::from(2) }
        },
        Some("bot-continuity-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => bot_continuity::bot_continuity_check_stdin_cli(),
            _ => { eprintln!("用法: console-core bot-continuity-check --stdin"); ExitCode::from(2) }
        },
        Some("receipt-recovery-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => receipt_recovery::receipt_recovery_check_stdin_cli(),
            _ => { eprintln!("用法: console-core receipt-recovery-check --stdin"); ExitCode::from(2) }
        },
        Some("goal-projection-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_projection::goal_projection_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-projection-check --stdin"); ExitCode::from(2) }
        },
        Some("issue-inbox-summary-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => issue_inbox_summary::issue_inbox_summary_check_stdin_cli(),
            _ => { eprintln!("用法: console-core issue-inbox-summary-check --stdin"); ExitCode::from(2) }
        },
        Some("public-model-candidate-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => public_model_candidate::public_model_candidate_check_stdin_cli(),
            _ => { eprintln!("用法: console-core public-model-candidate-check --stdin"); ExitCode::from(2) }
        },
        Some("engineering-record-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => engineering_record::engineering_record_check_stdin_cli(),
            _ => { eprintln!("用法: console-core engineering-record-check --stdin"); ExitCode::from(2) }
        },
        Some("rollover-note-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => rollover_note::rollover_note_check_stdin_cli(),
            _ => { eprintln!("用法: console-core rollover-note-check --stdin"); ExitCode::from(2) }
        },
        Some("permission-selection-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => permission_selection::permission_selection_check_stdin_cli(),
            _ => { eprintln!("用法: console-core permission-selection-check --stdin"); ExitCode::from(2) }
        },
        Some("safe-path-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => safe_path::safe_path_check_stdin_cli(),
            _ => { eprintln!("用法: console-core safe-path-check --stdin"); ExitCode::from(2) }
        },
        Some("image-dimensions-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => image_dimensions::image_dimensions_check_stdin_cli(),
            _ => { eprintln!("用法: console-core image-dimensions-check --stdin"); ExitCode::from(2) }
        },
        Some("context-text-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => context_text::context_text_check_stdin_cli(),
            _ => { eprintln!("用法: console-core context-text-check --stdin"); ExitCode::from(2) }
        },
        Some("session-id-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => session_id::session_id_check_stdin_cli(),
            _ => { eprintln!("用法: console-core session-id-check --stdin"); ExitCode::from(2) }
        },
        Some("batch-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => batch::batch_check_stdin_cli(),
            _ => { eprintln!("用法: console-core batch-check --stdin"); ExitCode::from(2) }
        },
        _ => return None,
    })
}
