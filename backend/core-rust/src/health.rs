// health.rs: 目标唤醒健康判定纯函数 (零依赖, 自包含, 不依赖 crate::J)
// 与 backend/orca/health.py assess_goal_autorun 同口径 (简化三态版):
//   - 记录过期 >180 秒一律 unknown, 不得显示当前正常, 唤醒枚举信息并列不丢;
//   - 进程存在 (worker_running 等) 不算开工, 只有真实回执确认才 ok;
//   - disabled/configuration_unavailable/launch_error 且有获准任务 = blocked,
//     明确无获准任务不算故障, 是否有任务未知不得装通畅;
//   - 枚举缺失/未知、记录年龄缺失或为负一律 unknown, 不装新鲜。
// 本模块已在 main.rs 注册 , #![allow(dead_code)]

/// 记录过期阈值 (秒): 巡检 30s 一轮, 超 6 轮未更新按未知, 不装活。
pub const RECORD_STALE_SEC: i64 = 180;
/// 开工未确认升级阈值 (秒): 发起启动后 5 分钟仍无真实回执, 升级受阻。
pub const UNCONFIRMED_LIMIT_SEC: i64 = 300;

/// 三态结论: blocked 受阻 / unknown 未知 / ok 正常。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Level {
    Blocked,
    Unknown,
    Ok,
}

impl Level {
    pub fn as_str(self) -> &'static str {
        match self {
            Level::Blocked => "blocked",
            Level::Unknown => "unknown",
            Level::Ok => "ok",
        }
    }
}

/// 判定输入。has_approved_task 三态: Some(true)/Some(false)/None(未知),
/// 供给缺失不得默认无任务。started_confirmed 只认绑定同一任务同一尝试的
/// 真实开工/成果回执, 由调用方核验后传入; 进程存在本身永远传 false。
#[derive(Debug, Clone, Copy, Default)]
pub struct HealthInput<'a> {
    /// 唤醒枚举字符串, 如 "disabled" / "worker_running"; 缺失传 None。
    pub wakeup: Option<&'a str>,
    /// 记录年龄秒数; 缺失/不可读传 None, 为负按供给异常。
    pub record_age_sec: Option<i64>,
    pub has_approved_task: Option<bool>,
    pub started_confirmed: bool,
    /// 开工未确认时长秒数; 未知传 None。
    pub unconfirmed_sec: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HealthVerdict {
    pub level: Level,
    /// 细状态, 与 Python 版 state 同名 (unknown/no_approved_task/
    /// started_confirmed/running_unconfirmed/disabled 等)。
    pub state: &'static str,
    /// 中文结论, 可直接上卡面。
    pub label: String,
    /// 是否受阻 (有任务或任务未知时未知态也算受阻, 不装通畅)。
    pub blocked: bool,
    pub started_confirmed: bool,
}

fn error_label(wakeup: &str) -> Option<&'static str> {
    match wakeup {
        "disabled" => Some("目标自动执行未启用"),
        "configuration_unavailable" => Some("目标自动执行配置不可用"),
        "launch_error" => Some("目标自动执行启动异常"),
        _ => None,
    }
}

fn is_running_state(wakeup: &str) -> bool {
    matches!(
        wakeup,
        "worker_running" | "worker_spawned" | "worker_spawned_after_error"
    )
}

fn verdict(
    level: Level,
    state: &'static str,
    label: String,
    blocked: bool,
    started_confirmed: bool,
) -> HealthVerdict {
    HealthVerdict {
        level,
        state,
        label,
        blocked,
        started_confirmed,
    }
}

/// 主判定。纯函数: 同输入同输出, 不读时钟/文件/环境。
pub fn assess(input: HealthInput) -> HealthVerdict {
    let has_task = input.has_approved_task;
    let task_word = match has_task {
        Some(true) => "有获准任务",
        Some(false) => "无获准任务",
        None => "是否有获准任务未知",
    };
    // 受阻口径: 有任务或任务未知都不得装通畅; 明确无任务才不报故障。
    let blocked_unless_no_task = has_task != Some(false);

    // 缺记录: 枚举缺失/空串
    let wakeup = match input.wakeup {
        Some(w) if !w.trim().is_empty() => w.trim(),
        _ => {
            return verdict(
                Level::Unknown,
                "unknown",
                format!("目标唤醒缺记录, {task_word}, 目标自动执行状态未知"),
                blocked_unless_no_task,
                false,
            );
        }
    };

    // 记录年龄不可读/异常/过期: 未知, 不装新鲜; 唤醒枚举信息并列不丢。
    // 过期 >180 秒不得显示当前正常, 即便枚举是 worker_running 也不行。
    let wakeup_word: String = if let Some(e) = error_label(wakeup) {
        e.to_string()
    } else if is_running_state(wakeup) {
        "目标唤醒进程存在".to_string()
    } else {
        format!("目标唤醒状态未知({wakeup})")
    };
    match input.record_age_sec {
        None => {
            return verdict(
                Level::Unknown,
                "unknown",
                format!("{wakeup_word}, 但记录年龄未知/异常, {task_word}, 目标自动执行状态未知"),
                blocked_unless_no_task,
                false,
            );
        }
        Some(age) if age < 0 => {
            return verdict(
                Level::Unknown,
                "unknown",
                format!("{wakeup_word}, 但记录年龄未知/异常, {task_word}, 目标自动执行状态未知"),
                blocked_unless_no_task,
                false,
            );
        }
        Some(age) if age > RECORD_STALE_SEC => {
            return verdict(
                Level::Unknown,
                "unknown",
                format!("{wakeup_word}, 但记录过期({age}s), {task_word}, 状态未知"),
                blocked_unless_no_task,
                false,
            );
        }
        Some(_) => {}
    }

    // 未启用/配置不可用/启动异常: 回执不掩盖异常
    if let Some(base) = error_label(wakeup) {
        let state: &'static str = match wakeup {
            "disabled" => "disabled",
            "configuration_unavailable" => "configuration_unavailable",
            _ => "launch_error",
        };
        return match has_task {
            None => verdict(
                Level::Unknown,
                "unknown",
                format!("{base}, 是否有获准任务未知, 目标自动执行状态未知"),
                true,
                false,
            ),
            Some(false) => verdict(
                Level::Ok,
                "no_approved_task",
                format!("{base}, 且无获准任务"),
                false,
                false,
            ),
            Some(true) => verdict(
                Level::Blocked,
                state,
                format!("{base}, 有获准任务无法推进"),
                true,
                false,
            ),
        };
    }

    // 进程存在/已发起启动类: 进程存在不算开工
    if is_running_state(wakeup) {
        if input.started_confirmed {
            if has_task == Some(false) {
                return verdict(
                    Level::Unknown,
                    "started_confirmed",
                    "已确认开工 (同一任务同一尝试真实回执), 但供给矛盾待核: 称无获准任务却有回执"
                        .to_string(),
                    true,
                    true,
                );
            }
            return verdict(
                Level::Ok,
                "started_confirmed",
                "已确认开工 (同一任务同一尝试真实回执)".to_string(),
                false,
                true,
            );
        }
        return match has_task {
            Some(false) => verdict(
                Level::Ok,
                "no_approved_task",
                "目标唤醒进程存在, 无获准任务".to_string(),
                false,
                false,
            ),
            None => verdict(
                Level::Unknown,
                "unknown",
                "是否有获准任务未知, 目标自动执行状态未知".to_string(),
                true,
                false,
            ),
            Some(true) => {
                let spawned = wakeup != "worker_running";
                let head = if wakeup == "worker_spawned_after_error" {
                    "出错后再次发起启动"
                } else if spawned {
                    "已发起启动"
                } else {
                    "目标唤醒进程存在"
                };
                let state = if spawned {
                    "spawned_unconfirmed"
                } else {
                    "running_unconfirmed"
                };
                match input.unconfirmed_sec {
                    Some(sec) if sec < 0 => verdict(
                        Level::Unknown,
                        "unknown",
                        format!("{head}, 开工未确认且未确认时长供给异常, 状态未知"),
                        true,
                        false,
                    ),
                    Some(sec) if sec > UNCONFIRMED_LIMIT_SEC => verdict(
                        Level::Blocked,
                        state,
                        format!(
                            "{head}, 开工未确认已超阈值({sec}s>{UNCONFIRMED_LIMIT_SEC}s), 疑似停工"
                        ),
                        true,
                        false,
                    ),
                    Some(sec) => verdict(
                        Level::Unknown,
                        state,
                        format!("{head}, 开工未确认 ({sec}s)"),
                        false,
                        false,
                    ),
                    None => verdict(
                        Level::Unknown,
                        state,
                        format!("{head}, 开工未确认 (未确认时长未知)"),
                        false,
                        false,
                    ),
                }
            }
        };
    }

    // 未知枚举: 未知, 不装通畅
    verdict(
        Level::Unknown,
        "unknown",
        format!("目标唤醒状态未知({wakeup}), {task_word}"),
        blocked_unless_no_task,
        false,
    )
}

/// 全口径判定输入, 镜像 backend/orca/health.py assess_goal_autorun。
/// 与简化版 assess 的差别: 等审批/未登记/目标数未知/供给矛盾/
/// 回执 kind(started vs result)/未确认时长供给异常全部逐项同口径,
/// age/unconfirmed 支持浮点秒。
#[derive(Debug, Clone, Copy, Default)]
pub struct FullHealthInput<'a> {
    pub wakeup: Option<&'a str>,
    pub record_age_sec: Option<f64>,
    pub has_approved_task: Option<bool>,
    /// 绑定同一任务同一尝试的真实回执是否已确认 (receipt_started);
    /// receipt_note=1 同样表示真实回执, 两者任一为真即按回执计。
    pub started_confirmed: bool,
    pub unconfirmed_sec: Option<f64>,
    pub awaiting_approval: bool,
    /// 配置内目标数; None=缺失/未知/异常 (CLI 传 -1), Some(0)=未登记。
    pub configured_goals: Option<i64>,
    /// 回执 kind, 如 "started"/"result"; 无回执传 None。
    pub receipt_kind: Option<&'a str>,
    /// 未确认时长供给异常 (带了但不可读/为负/在未来)。
    pub unconfirmed_bad: bool,
    /// 回执附注码: 0无 1真实回执 2已选中查过 3不匹配。
    pub receipt_note: u8,
}

/// 全口径判定: state/blocked/started_confirmed/label 与 Python 版
/// assess_goal_autorun 逐项同 (label 含回执/等审批并列附注)。
/// level 为 Rust 三态映射: unknown 态恒 Unknown; 受阻的回执矛盾态
/// Unknown; 其余受阻 Blocked; 无获准任务/等审批/回执确认 Ok;
/// 开工未确认未超阈值 Unknown。
pub fn assess_full(input: FullHealthInput) -> HealthVerdict {
    let has_task = input.has_approved_task;
    let task_word = match has_task {
        Some(true) => "有获准任务",
        Some(false) => "无获准任务",
        None => "是否有获准任务未知",
    };
    let blocked_unless_no_task = has_task != Some(false);
    let awaiting = input.awaiting_approval;
    let receipt_started = input.started_confirmed || input.receipt_note == 1;
    let note_text: Option<&str> = if receipt_started {
        Some("曾收到同一任务同一尝试的真实回执")
    } else {
        match input.receipt_note {
            2 => Some("任务已被选中/查过状态, 开工未确认"),
            3 => Some("回执与当前任务/尝试不匹配, 开工未确认"),
            _ => None,
        }
    };
    // 未确认时长归一: 供给异常时秒数作废 (与 Python _unconfirmed_sec 同);
    // 秒数本身为负/非有限也算供给异常, 不装时长。
    let (unconfirmed_sec, unconfirmed_bad) = match input.unconfirmed_sec {
        Some(v) if v.is_finite() && v >= 0.0 && !input.unconfirmed_bad => (Some(v), false),
        Some(_) => (None, true),
        None => (None, input.unconfirmed_bad),
    };
    let finish = |state: &'static str, label: String, blocked: bool, started: bool| {
        let mut notes: Vec<&str> = Vec::new();
        if let Some(note) = note_text {
            if !label.contains("真实回执") {
                notes.push(note);
            }
        }
        if awaiting && !label.contains("等审批") {
            notes.push("另有事项等审批");
        }
        let label = if notes.is_empty() {
            label
        } else {
            format!("{label} ({})", notes.join("; "))
        };
        let level = if state == "unknown" {
            Level::Unknown
        } else if blocked && matches!(state, "started_confirmed" | "result_received") {
            Level::Unknown
        } else if blocked {
            Level::Blocked
        } else if matches!(
            state,
            "no_approved_task" | "awaiting_approval" | "started_confirmed" | "result_received"
        ) {
            Level::Ok
        } else {
            Level::Unknown
        };
        verdict(level, state, label, blocked, started)
    };

    // 缺记录: 枚举缺失/空串 (Python 口径, 不 trim, 带空格的枚举按未知枚举)
    let wakeup = match input.wakeup {
        Some(w) if !w.is_empty() => w,
        _ => {
            return finish(
                "unknown",
                format!("目标唤醒缺记录, {task_word}, 目标自动执行状态未知"),
                blocked_unless_no_task,
                false,
            );
        }
    };

    // 记录年龄不可读/异常/过期: 未知, 不装新鲜; 唤醒枚举信息并列不丢
    let wakeup_word: String = if let Some(e) = error_label(wakeup) {
        e.to_string()
    } else if is_running_state(wakeup) {
        "目标唤醒进程存在".to_string()
    } else {
        format!("目标唤醒状态未知({wakeup})")
    };
    match input.record_age_sec {
        Some(age) if age.is_finite() && age >= 0.0 => {
            if age > RECORD_STALE_SEC as f64 {
                return finish(
                    "unknown",
                    format!(
                        "{wakeup_word}, 但记录过期({}s), {task_word}, 状态未知",
                        format!("{:.0}", age.trunc())
                    ),
                    blocked_unless_no_task,
                    false,
                );
            }
        }
        _ => {
            return finish(
                "unknown",
                format!("{wakeup_word}, 但记录年龄未知/异常, {task_word}, 目标自动执行状态未知"),
                blocked_unless_no_task,
                false,
            );
        }
    }

    let configured_valid = matches!(input.configured_goals, Some(n) if n >= 0);
    let unregistered = has_task == Some(true) && configured_valid && input.configured_goals == Some(0);
    // 配置内目标数缺失/异常不得静默按已登记处理
    let configured_bad = has_task == Some(true) && !configured_valid;

    // 未启用/配置不可用/启动异常: 回执与等审批只并列, 不掩盖
    if let Some(base) = error_label(wakeup) {
        let state: &'static str = match wakeup {
            "disabled" => "disabled",
            "configuration_unavailable" => "configuration_unavailable",
            _ => "launch_error",
        };
        return match has_task {
            None => finish(
                "unknown",
                format!("{base}, 是否有获准任务未知, 目标自动执行状态未知"),
                true,
                false,
            ),
            Some(false) if awaiting => finish(
                "unknown",
                format!("{base}, 供给矛盾: 称无获准任务却在等审批, 状态未知"),
                true,
                false,
            ),
            Some(false) => finish(
                "no_approved_task",
                format!("{base}, 且无获准任务"),
                false,
                false,
            ),
            Some(true) => {
                let extra = if unregistered {
                    ", 且有获准任务但未登记/配置内无目标"
                } else if configured_bad {
                    ", 且配置内目标数未知/异常"
                } else {
                    ""
                };
                finish(
                    state,
                    format!("{base}{extra}, 有获准任务无法推进"),
                    true,
                    false,
                )
            }
        };
    }

    // 进程存在/已发起启动类: 进程存在/被选中/查过状态都不算开工
    if is_running_state(wakeup) {
        if receipt_started {
            let mut contra: Vec<&str> = Vec::new();
            if has_task == Some(false) {
                contra.push("称无获准任务却有回执");
            }
            if unregistered {
                contra.push("配置内无目标");
            }
            if configured_bad {
                contra.push("配置内目标数未知/异常");
            }
            // kind=result 是成果回执; kind=started (或旧调用未带 kind)
            // 是开工回执。Python 口径 receipt_started 时 kind 必在
            // {started,result} 内, 其余 kind 不会走到这里。
            let (state, head) = if input.receipt_kind == Some("result") {
                ("result_received", "已收到同一任务同一尝试的真实回执")
            } else {
                ("started_confirmed", "已确认开工 (同一任务同一尝试真实回执)")
            };
            if !contra.is_empty() {
                return finish(
                    state,
                    format!("{head}, 但供给矛盾待核: {}", contra.join("; ")),
                    true,
                    true,
                );
            }
            return finish(state, head.to_string(), false, true);
        }
        if has_task == Some(false) && awaiting {
            return finish(
                "unknown",
                "供给矛盾: 称无获准任务却在等审批, 状态未知".to_string(),
                true,
                false,
            );
        }
        if has_task == Some(false) {
            return finish(
                "no_approved_task",
                "目标唤醒进程存在, 无获准任务".to_string(),
                false,
                false,
            );
        }
        if unregistered {
            return finish(
                "goal_not_configured",
                "有获准任务但未登记/配置内无目标, 无法推进".to_string(),
                true,
                false,
            );
        }
        if configured_bad {
            let head = if awaiting { "等审批, 但" } else { "" };
            return finish(
                "unknown",
                format!("{head}有获准任务但配置内目标数未知/异常, 状态未知"),
                true,
                false,
            );
        }
        if awaiting {
            if unconfirmed_bad {
                return finish(
                    "unknown",
                    "等审批, 但开工未确认时长供给异常, 状态未知".to_string(),
                    true,
                    false,
                );
            }
            if let Some(sec) = unconfirmed_sec {
                if sec > UNCONFIRMED_LIMIT_SEC as f64 {
                    return finish(
                        "awaiting_approval",
                        format!(
                            "等审批, 但开工未确认已超阈值({}s>{UNCONFIRMED_LIMIT_SEC}s), 疑似停工",
                            format!("{:.0}", sec.trunc())
                        ),
                        true,
                        false,
                    );
                }
            }
            let mut label = "等审批, 正常等待".to_string();
            if has_task.is_none() {
                label += " (是否有获准任务未知)";
            }
            return finish("awaiting_approval", label, false, false);
        }
        if has_task.is_none() {
            return finish(
                "unknown",
                "是否有获准任务未知, 目标自动执行状态未知".to_string(),
                true,
                false,
            );
        }
        // 有获准任务, 进程在但开工未确认: 带时长, 超阈值升级
        let spawned = wakeup != "worker_running";
        let head = if wakeup == "worker_spawned_after_error" {
            "出错后再次发起启动"
        } else if spawned {
            "已发起启动"
        } else {
            "目标唤醒进程存在"
        };
        let state = if spawned {
            "spawned_unconfirmed"
        } else {
            "running_unconfirmed"
        };
        if unconfirmed_bad {
            return finish(
                "unknown",
                format!("{head}, 开工未确认且未确认时长供给异常, 状态未知"),
                true,
                false,
            );
        }
        return match unconfirmed_sec {
            None => finish(
                state,
                format!("{head}, 开工未确认 (未确认时长未知)"),
                false,
                false,
            ),
            Some(sec) if sec > UNCONFIRMED_LIMIT_SEC as f64 => finish(
                state,
                format!(
                    "{head}, 开工未确认已超阈值({}s>{UNCONFIRMED_LIMIT_SEC}s), 疑似停工",
                    format!("{:.0}", sec.trunc())
                ),
                true,
                false,
            ),
            Some(sec) => finish(
                state,
                format!("{head}, 开工未确认 ({}s)", format!("{:.0}", sec.trunc())),
                false,
                false,
            ),
        };
    }

    // 未知枚举: 未知, 不装通畅
    finish(
        "unknown",
        format!("目标唤醒状态未知({wakeup}), {task_word}"),
        blocked_unless_no_task,
        false,
    )
}

/// 简化入口: 只给枚举与过期秒数 (其余按未知/未确认处理)。
/// 注意 worker_running 在此入口下永远不是 ok: 进程存在不算开工,
/// 是否有任务未知也不装通畅。
pub fn assess_simple(wakeup: Option<&str>, record_age_sec: Option<i64>) -> HealthVerdict {
    assess(HealthInput {
        wakeup,
        record_age_sec,
        ..Default::default()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn inp<'a>(wakeup: Option<&'a str>, age: Option<i64>, task: Option<bool>) -> HealthInput<'a> {
        HealthInput {
            wakeup,
            record_age_sec: age,
            has_approved_task: task,
            ..Default::default()
        }
    }

    #[test]
    fn disabled_with_task_is_blocked() {
        let v = assess(inp(Some("disabled"), Some(10), Some(true)));
        assert_eq!(v.level, Level::Blocked);
        assert_eq!(v.level.as_str(), "blocked");
        assert!(v.blocked && !v.started_confirmed);
        assert!(v.label.contains("未启用") && v.label.contains("无法推进"));
    }

    #[test]
    fn configuration_unavailable_with_task_is_blocked() {
        let v = assess(inp(Some("configuration_unavailable"), Some(0), Some(true)));
        assert_eq!(v.level, Level::Blocked);
        assert_eq!(v.state, "configuration_unavailable");
        assert!(v.label.contains("配置不可用"));
    }

    #[test]
    fn launch_error_no_task_is_not_fault() {
        let v = assess(inp(Some("launch_error"), Some(30), Some(false)));
        assert_eq!(v.level, Level::Ok);
        assert_eq!(v.state, "no_approved_task");
        assert!(!v.blocked);
    }

    #[test]
    fn error_state_task_unknown_is_unknown_and_blocked() {
        let v = assess(inp(Some("disabled"), Some(30), None));
        assert_eq!(v.level, Level::Unknown);
        assert!(v.blocked, "任务未知不得装通畅");
    }

    #[test]
    fn missing_wakeup_is_unknown() {
        for w in [None, Some(""), Some("  ")] {
            let v = assess(inp(w, Some(10), Some(true)));
            assert_eq!(v.level, Level::Unknown);
            assert!(v.label.contains("缺记录"));
        }
    }

    #[test]
    fn stale_over_180_never_ok_even_when_running() {
        let mut i = inp(Some("worker_running"), Some(181), Some(true));
        i.started_confirmed = true;
        let v = assess(i);
        assert_eq!(v.level, Level::Unknown, "过期>180不得显示当前正常");
        assert!(v.label.contains("记录过期(181s)"));
        assert!(!v.started_confirmed, "过期记录不计开工确认");
    }

    #[test]
    fn age_exactly_180_is_still_fresh() {
        let mut i = inp(Some("worker_running"), Some(180), Some(true));
        i.started_confirmed = true;
        assert_eq!(assess(i).level, Level::Ok);
    }

    #[test]
    fn age_missing_or_negative_is_unknown() {
        for age in [None, Some(-1)] {
            let v = assess(inp(Some("worker_running"), age, Some(true)));
            assert_eq!(v.level, Level::Unknown);
            assert!(v.label.contains("记录年龄未知"));
        }
    }

    #[test]
    fn process_exists_is_not_started() {
        let v = assess(inp(Some("worker_running"), Some(10), Some(true)));
        assert_eq!(v.level, Level::Unknown);
        assert_eq!(v.state, "running_unconfirmed");
        assert!(!v.started_confirmed);
        assert!(v.label.contains("开工未确认"));
    }

    #[test]
    fn receipt_confirmed_is_ok() {
        let mut i = inp(Some("worker_running"), Some(10), Some(true));
        i.started_confirmed = true;
        let v = assess(i);
        assert_eq!(v.level, Level::Ok);
        assert!(v.started_confirmed && !v.blocked);
    }

    #[test]
    fn unconfirmed_over_limit_escalates_blocked() {
        let mut i = inp(Some("worker_spawned"), Some(10), Some(true));
        i.unconfirmed_sec = Some(301);
        let v = assess(i);
        assert_eq!(v.level, Level::Blocked);
        assert_eq!(v.state, "spawned_unconfirmed");
        assert!(v.label.contains("疑似停工"));
    }

    #[test]
    fn unknown_enum_is_unknown() {
        let v = assess(inp(Some("something_new"), Some(10), Some(false)));
        assert_eq!(v.level, Level::Unknown);
        assert!(!v.blocked, "明确无任务时未知枚举不报受阻");
        assert!(v.label.contains("something_new"));
    }

    #[test]
    fn simple_entry_running_never_ok_without_receipt() {
        let v = assess_simple(Some("worker_running"), Some(5));
        assert_eq!(v.level, Level::Unknown);
        assert_eq!(assess_simple(None, None).level, Level::Unknown);
        assert_eq!(
            assess_simple(Some("disabled"), Some(9999)).level,
            Level::Unknown,
            "过期时连 disabled 也先报未知, 不装当前状态"
        );
    }

    fn full<'a>(wakeup: Option<&'a str>, task: Option<bool>) -> FullHealthInput<'a> {
        FullHealthInput {
            wakeup,
            record_age_sec: Some(10.0),
            has_approved_task: task,
            configured_goals: Some(1),
            ..Default::default()
        }
    }

    #[test]
    fn full_awaiting_approval_normal_wait() {
        let mut i = full(Some("worker_running"), Some(true));
        i.awaiting_approval = true;
        i.unconfirmed_sec = Some(60.0);
        let v = assess_full(i);
        assert_eq!(v.state, "awaiting_approval");
        assert_eq!(v.label, "等审批, 正常等待");
        assert!(!v.blocked && v.level == Level::Ok);
        // 任务未知时等审批仍正常等待, 但 label 明标未知
        let mut i = full(Some("worker_running"), None);
        i.awaiting_approval = true;
        let v = assess_full(i);
        assert_eq!(v.state, "awaiting_approval");
        assert_eq!(v.label, "等审批, 正常等待 (是否有获准任务未知)");
        assert!(!v.blocked);
    }

    #[test]
    fn full_awaiting_overdue_and_bad_unconfirmed() {
        let mut i = full(Some("worker_spawned"), Some(true));
        i.awaiting_approval = true;
        i.unconfirmed_sec = Some(301.9);
        let v = assess_full(i);
        assert_eq!(v.state, "awaiting_approval");
        assert!(v.blocked && v.level == Level::Blocked);
        assert_eq!(
            v.label,
            "等审批, 但开工未确认已超阈值(301s>300s), 疑似停工"
        );
        let mut i = full(Some("worker_running"), Some(true));
        i.awaiting_approval = true;
        i.unconfirmed_bad = true;
        let v = assess_full(i);
        assert_eq!(v.state, "unknown");
        assert!(v.blocked);
        assert_eq!(v.label, "等审批, 但开工未确认时长供给异常, 状态未知");
    }

    #[test]
    fn full_unregistered_configured_zero() {
        let mut i = full(Some("worker_running"), Some(true));
        i.configured_goals = Some(0);
        let v = assess_full(i);
        assert_eq!(v.state, "goal_not_configured");
        assert!(v.blocked && v.level == Level::Blocked);
        assert_eq!(v.label, "有获准任务但未登记/配置内无目标, 无法推进");
        // 错误态并列未登记
        let mut i = full(Some("disabled"), Some(true));
        i.configured_goals = Some(0);
        let v = assess_full(i);
        assert_eq!(v.state, "disabled");
        assert_eq!(
            v.label,
            "目标自动执行未启用, 且有获准任务但未登记/配置内无目标, 有获准任务无法推进"
        );
    }

    #[test]
    fn full_configured_unknown_is_not_registered() {
        let mut i = full(Some("worker_running"), Some(true));
        i.configured_goals = None;
        let v = assess_full(i);
        assert_eq!(v.state, "unknown");
        assert!(v.blocked);
        assert_eq!(v.label, "有获准任务但配置内目标数未知/异常, 状态未知");
        // 等审批并列目标数未知
        i.awaiting_approval = true;
        let v = assess_full(i);
        assert_eq!(v.label, "等审批, 但有获准任务但配置内目标数未知/异常, 状态未知");
        // 无任务时目标数未知不报故障
        let mut i = full(Some("worker_running"), Some(false));
        i.configured_goals = None;
        let v = assess_full(i);
        assert_eq!(v.state, "no_approved_task");
        assert!(!v.blocked);
    }

    #[test]
    fn full_receipt_kind_started_vs_result() {
        let mut i = full(Some("worker_running"), Some(true));
        i.started_confirmed = true;
        i.receipt_kind = Some("started");
        i.receipt_note = 1;
        let v = assess_full(i);
        assert_eq!(v.state, "started_confirmed");
        assert!(v.started_confirmed && !v.blocked && v.level == Level::Ok);
        assert_eq!(v.label, "已确认开工 (同一任务同一尝试真实回执)");
        i.receipt_kind = Some("result");
        let v = assess_full(i);
        assert_eq!(v.state, "result_received");
        assert!(v.started_confirmed && !v.blocked);
        assert_eq!(v.label, "已收到同一任务同一尝试的真实回执");
    }

    #[test]
    fn full_receipt_contra_supply() {
        // 称无任务却有回执 + 配置内无目标: 矛盾并列, 受阻但 started 计真
        let mut i = full(Some("worker_running"), Some(false));
        i.started_confirmed = true;
        i.receipt_kind = Some("result");
        i.receipt_note = 1;
        let v = assess_full(i);
        assert_eq!(v.state, "result_received");
        assert!(v.blocked && v.started_confirmed && v.level == Level::Unknown);
        assert_eq!(
            v.label,
            "已收到同一任务同一尝试的真实回执, 但供给矛盾待核: 称无获准任务却有回执"
        );
        let mut i = full(Some("worker_running"), Some(true));
        i.started_confirmed = true;
        i.receipt_kind = Some("started");
        i.configured_goals = Some(0);
        let v = assess_full(i);
        assert!(v.blocked && v.started_confirmed);
        assert!(v.label.contains("供给矛盾待核: 配置内无目标"));
    }

    #[test]
    fn full_no_task_but_awaiting_is_contra() {
        let mut i = full(Some("worker_running"), Some(false));
        i.awaiting_approval = true;
        let v = assess_full(i);
        assert_eq!(v.state, "unknown");
        assert!(v.blocked);
        assert_eq!(v.label, "供给矛盾: 称无获准任务却在等审批, 状态未知");
        let mut i = full(Some("disabled"), Some(false));
        i.awaiting_approval = true;
        let v = assess_full(i);
        assert_eq!(v.state, "unknown");
        assert!(v.label.contains("供给矛盾: 称无获准任务却在等审批"));
    }

    #[test]
    fn full_receipt_notes_appended() {
        // 已选中查过不算开工, 附注并列
        let mut i = full(Some("worker_running"), Some(true));
        i.unconfirmed_sec = Some(30.0);
        i.receipt_kind = Some("selected");
        i.receipt_note = 2;
        let v = assess_full(i);
        assert_eq!(v.state, "running_unconfirmed");
        assert!(!v.started_confirmed);
        assert_eq!(
            v.label,
            "目标唤醒进程存在, 开工未确认 (30s) (任务已被选中/查过状态, 开工未确认)"
        );
        // 回执不匹配附注
        i.receipt_note = 3;
        let v = assess_full(i);
        assert!(v.label.ends_with("(回执与当前任务/尝试不匹配, 开工未确认)"));
        // 真实回执附注在错误态并列, 不掩盖异常, started 不计
        let mut i = full(Some("launch_error"), Some(true));
        i.started_confirmed = true;
        i.receipt_kind = Some("started");
        i.receipt_note = 1;
        let v = assess_full(i);
        assert_eq!(v.state, "launch_error");
        assert!(v.blocked && !v.started_confirmed);
        assert_eq!(
            v.label,
            "目标自动执行启动异常, 有获准任务无法推进 (曾收到同一任务同一尝试的真实回执)"
        );
        // 等审批附注并列
        let mut i = full(Some("disabled"), Some(true));
        i.awaiting_approval = true;
        let v = assess_full(i);
        assert!(v.label.ends_with("(另有事项等审批)"));
    }

    #[test]
    fn full_unconfirmed_bad_and_float_age() {
        let mut i = full(Some("worker_spawned"), Some(true));
        i.unconfirmed_bad = true;
        let v = assess_full(i);
        assert_eq!(v.state, "unknown");
        assert!(v.blocked);
        assert_eq!(
            v.label,
            "已发起启动, 开工未确认且未确认时长供给异常, 状态未知"
        );
        // 未确认秒数为负同样按供给异常
        let mut i = full(Some("worker_running"), Some(true));
        i.unconfirmed_sec = Some(-5.0);
        assert_eq!(assess_full(i).state, "unknown");
        // 浮点年龄: 180.0 新鲜, 180.5 过期且 label 截断整数秒
        let mut i = full(Some("worker_running"), Some(true));
        i.started_confirmed = true;
        i.record_age_sec = Some(180.0);
        assert_eq!(assess_full(i).level, Level::Ok);
        i.record_age_sec = Some(180.5);
        let v = assess_full(i);
        assert_eq!(v.state, "unknown");
        assert!(v.label.contains("记录过期(180s)"));
        assert!(!v.started_confirmed, "过期记录不计开工确认");
        // 年龄缺失/为负/非有限一律未知
        for age in [None, Some(-0.1), Some(f64::NAN), Some(f64::INFINITY)] {
            let mut i = full(Some("worker_running"), Some(true));
            i.record_age_sec = age;
            let v = assess_full(i);
            assert_eq!(v.state, "unknown");
            assert!(v.label.contains("记录年龄未知/异常"));
        }
    }

    #[test]
    fn full_missing_and_unknown_enum() {
        let v = assess_full(full(None, Some(true)));
        assert_eq!(v.state, "unknown");
        assert!(v.blocked && v.label.contains("缺记录"));
        let v = assess_full(full(Some("something_new"), Some(false)));
        assert_eq!(v.state, "unknown");
        assert!(!v.blocked);
        assert_eq!(v.label, "目标唤醒状态未知(something_new), 无获准任务");
    }
}

