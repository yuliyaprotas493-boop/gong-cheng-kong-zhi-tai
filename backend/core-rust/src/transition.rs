// transition.rs: 状态迁移纯判定 (console-core transition-check --stdin,
// Rust 全链路下一批路A, 零依赖, 不碰文件/时钟/账本)。
//
// 生产单判定 (补位续批B全量矩阵零不一致后由双判定切换): Python 只
// 提取事实 (全部字符串键值对/回执结论串), _transition_reject_reason
// 仅供 TRANSITION_RUST_CHECK=0 回滚 (降级非等价) 与矩阵对照;
// 拒绝账本不变, 落盘唯一写者仍 Python mutate_ledger。
// 纯判定范围(只判这五件, 其余护栏留 Python):
//   - 合法迁移表 TRANSITIONS(update-status); adjudicate 目标集
//     {待派,待审,阻塞,完成}, 非完成只许从未知, 完成可历史关闭;
//   - 未知态只许 adjudicate 出口(update-status 不许迁出未知);
//   - 完成须回执结论无条件通过(未通过/有条件通过不算, 条件1) /
//     封驳返工须回执结论封驳(未封驳不算; 只判结论串,
//     回执文件形态/绑定 task_id/seat 校验留 Python, 本模块不读文件);
//   - 暂停项目全拦+关闭出口(字段键名与值规范化扫描, 复用
//     claim::is_paused_fields; update 全迁拦, adjudicate 只许限迁
//     阻塞/完成+理由+证据+通过回执, 刑部审继续开发条件2 方案ii);
//   - 终态(完成)不可迁(update 与 adjudicate 都拦)。
// 输入由 Python 锁内组装: mode/from/to/全部字符串键值对/回执结论串
// (verdict+result 拼接, 回执缺失或形态不合格时为 None)。
// 单独验证: 随 cargo test 跑本文件 #[cfg(test)]。

use crate::claim::{is_paused_fields, Status};

/// 迁移入口: update-status 常规迁移 / adjudicate 对账裁定。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    UpdateStatus,
    Adjudicate,
}

impl Mode {
    pub fn from_str(s: &str) -> Option<Mode> {
        match s {
            "update-status" => Some(Mode::UpdateStatus),
            "adjudicate" => Some(Mode::Adjudicate),
            _ => None,
        }
    }
}

/// 合法迁移表, 与 execution_loop.TRANSITIONS 逐格一致。
/// 未知/完成为空集: 未知只许 adjudicate, 完成为终态。
pub fn allowed_targets(from: Status) -> &'static [Status] {
    use Status::*;
    match from {
        PendingDispatch => &[Running, Blocked, Unknown],
        Running => &[InReview, Blocked, PendingDispatch, Unknown],
        InReview => &[Completed, RejectedRework, Blocked],
        RejectedRework => &[PendingDispatch, Blocked],
        Blocked => &[PendingDispatch],
        Completed => &[],
        Unknown => &[],
    }
}

/// 回执结论关键词口径 (刑部审继续开发条件1, 与 execution_loop
/// _VERDICT_* 同表同序): 否定/条件词优先于「通过」子串——
/// 「未通过/没通过/不予通过/尚未通过/有条件通过」不得洗白迁完成;
/// 对称面「未封驳」等否定封驳不得误迁封驳返工。英文同理:
/// not pass/conditional 不算通过, not reject 不算封驳。
/// 全角转半角+小写后匹配 (ＰＡＳＳ/pass/PASS 同口径), pass 须词界
/// (password/compass 不算通过)。
const VERDICT_PASS_BLOCKERS: &[&str] = &[
    "封驳", "封駁", "不通过", "不通過", "未通过", "未通過", "没通过",
    "沒通過", "不予通过", "不予通過", "尚未通过", "尚未通過", "未能通过",
    "未能通過", "无法通过", "無法通過", "暂未通过", "暫未通過", "不得通过",
    "不得通過", "拒绝通过", "拒絕通過", "有条件", "有條件", "附条件",
    "附條件", "带条件", "帶條件",
    // 暂缓类 (推进批小修): 暂缓/延期/待定既非无条件通过、也非封驳,
    // 只进通过阻断表、不进封驳表。与 Python _VERDICT_PASS_BLOCKERS 同表同序。
    "暂缓", "暫緩", "暂不", "暫不", "暂定", "暫定", "延期", "延後",
    "延后", "推迟", "推遲", "搁置", "擱置", "缓议", "緩議", "待定",
    "待审", "待審", "待复审", "待復審", "待复核", "待復核",
    "fail", "reject", "conditional", "not pass", "never pass",
    "deferred", "defer", "pending", "postponed", "on hold", "on-hold",
];
const VERDICT_REJECT_KEYWORDS: &[&str] = &[
    "封驳", "封駁", "不通过", "不通過", "未通过", "未通過", "没通过",
    "沒通過", "不予通过", "不予通過", "尚未通过", "尚未通過", "未能通过",
    "未能通過", "无法通过", "無法通過", "暂未通过", "暫未通過", "拒绝通过",
    "拒絕通過", "fail", "reject", "not pass", "never pass",
];
const VERDICT_NEGATED_REJECT: &[&str] = &[
    "尚未封驳", "尚未封駁", "未被封驳", "未被封駁", "不予封驳", "不予封駁",
    "未封驳", "未封駁", "没封驳", "沒封駁", "非封驳", "非封駁", "无封驳",
    "無封駁", "不封驳", "不封駁", "not reject", "no reject", "never reject",
    "not fail", "no fail", "never fail",
];

fn verdict_norm(blob: &str) -> String {
    blob.chars()
        .map(|ch| {
            if ('\u{ff01}'..='\u{ff5e}').contains(&ch) {
                char::from_u32(ch as u32 - 0xFEE0).unwrap_or(ch)
            } else {
                ch
            }
        })
        .collect::<String>()
        .to_lowercase()
}

/// 英文 pass 词界匹配: pass/passed/passes/passing 算, password/
/// compass 不算 (与 Python _verdict_has_pass_word 同逻辑)。
fn verdict_has_pass_word(norm: &str) -> bool {
    let bytes = norm.as_bytes();
    let mut start = 0usize;
    while let Some(rel) = norm[start..].find("pass") {
        let i = start + rel;
        let prev_ok = i == 0 || !bytes[i - 1].is_ascii_lowercase();
        let rest = &norm[i + 4..];
        if prev_ok {
            if rest.is_empty() || !rest.as_bytes()[0].is_ascii_lowercase() {
                return true;
            }
            for suf in ["ed", "es", "ing"] {
                if let Some(tail) = rest.strip_prefix(suf) {
                    if tail.is_empty() || !tail.as_bytes()[0].is_ascii_lowercase() {
                        return true;
                    }
                }
            }
        }
        start = i + 1;
    }
    false
}

/// 结论明示无条件通过: 无否定/条件/封驳词, 且含通过/pass。
pub fn verdict_passes(blob: &str) -> bool {
    let norm = verdict_norm(blob);
    if VERDICT_PASS_BLOCKERS.iter().any(|k| norm.contains(k)) {
        return false;
    }
    norm.contains("通过") || norm.contains("通過") || verdict_has_pass_word(&norm)
}

/// 结论明示封驳/不通过: 先剔否定封驳短语 (未封驳等), 再查封驳词;
/// 「有条件通过」不算封驳。
pub fn verdict_rejects(blob: &str) -> bool {
    let mut norm = verdict_norm(blob);
    for k in VERDICT_NEGATED_REJECT {
        norm = norm.replace(k, "");
    }
    VERDICT_REJECT_KEYWORDS.iter().any(|k| norm.contains(k))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TransitionError {
    InvalidMode(String),
    InvalidStatus { from: String, to: String },
    Paused,
    Terminal,
    UnknownOnlyAdjudicate,
    IllegalTransition { from: Status, to: Status },
    AdjudicateTargetInvalid(Status),
    AdjudicateOnlyFromUnknown { from: Status, to: Status },
    ReceiptNotPassed,
    ReceiptNotRejected,
}

impl TransitionError {
    /// 稳定机器码, 与 Python _transition_reject_reason 返回码逐一对应,
    /// 供同输入同输出对照测试比对(不只比 ok/拒绝)。
    pub fn code(&self) -> &'static str {
        match self {
            TransitionError::InvalidMode(_) => "invalid_mode",
            TransitionError::InvalidStatus { .. } => "invalid_status",
            TransitionError::Paused => "paused",
            TransitionError::Terminal => "terminal",
            TransitionError::UnknownOnlyAdjudicate => "unknown_only_adjudicate",
            TransitionError::IllegalTransition { .. } => "illegal_transition",
            TransitionError::AdjudicateTargetInvalid(_) => "adjudicate_target_invalid",
            TransitionError::AdjudicateOnlyFromUnknown { .. } => {
                "adjudicate_only_from_unknown"
            }
            TransitionError::ReceiptNotPassed => "receipt_not_passed",
            TransitionError::ReceiptNotRejected => "receipt_not_rejected",
        }
    }
}

impl std::fmt::Display for TransitionError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            TransitionError::InvalidMode(m) => {
                write!(f, "迁移入口非法: {m:?}, 只许 update-status/adjudicate, 账本不变")
            }
            TransitionError::InvalidStatus { from, to } => write!(
                f,
                "状态非法: {from:?} → {to:?}, 须为 待派/在跑/待审/封驳返工/完成/阻塞/未知, 账本不变"
            ),
            TransitionError::Paused => write!(
                f,
                "暂停项目全拦: 属暂停项目, update-status 全迁拦、adjudicate 只许限迁阻塞/完成关闭出口(理由+证据+通过回执), 账本不变"
            ),
            TransitionError::Terminal => {
                write!(f, "已完成(终态)不可迁: 终态拒绝迁移, 账本不变")
            }
            TransitionError::UnknownOnlyAdjudicate => write!(
                f,
                "未知不重派: 状态=未知, update-status 不许迁出, 只能 adjudicate 对账裁定, 账本不变"
            ),
            TransitionError::IllegalTransition { from, to } => {
                let allowed: Vec<&str> =
                    allowed_targets(*from).iter().map(|s| s.as_str()).collect();
                write!(
                    f,
                    "非法状态迁移拒绝: {} → {} 不允许({} 只许 → {}), 账本不变",
                    from.as_str(),
                    to.as_str(),
                    from.as_str(),
                    if allowed.is_empty() {
                        "无(终态)".to_string()
                    } else {
                        allowed.join("/")
                    }
                )
            }
            TransitionError::AdjudicateTargetInvalid(to) => write!(
                f,
                "裁定目标非法: {}, 只许 待派/待审/阻塞/完成, 账本不变",
                to.as_str()
            ),
            TransitionError::AdjudicateOnlyFromUnknown { from, to } => write!(
                f,
                "裁定迁{}只许从未知: 状态={}, 常规迁移走 update-status, 账本不变",
                to.as_str(),
                from.as_str()
            ),
            TransitionError::ReceiptNotPassed => write!(
                f,
                "拒绝迁完成/暂停关闭: 审查回执结论未明示无条件通过(未通过/有条件通过/封驳/无合格回执均不算), 审过才算完成, 账本不变"
            ),
            TransitionError::ReceiptNotRejected => write!(
                f,
                "拒绝迁封驳返工: 审查回执结论未明示封驳/不通过(或无合格回执), 通过回执不许迁封驳, 账本不变"
            ),
        }
    }
}

impl std::error::Error for TransitionError {}

/// 状态迁移纯判定。判定顺序与 Python _transition_reject_reason 逐项一致:
/// 入口/状态合法 → 暂停全拦 → 终态 → 未知出口/迁移表/裁定规则 → 回执结论。
/// fields 为承诺全部字符串键值对(键名与值都扫暂停变体);
/// receipt_verdict 为回执 verdict+result 拼接串, 无合格回执时 None。
pub fn transition_check(
    mode: &str,
    from: &str,
    to: &str,
    fields: &[(String, String)],
    receipt_verdict: Option<&str>,
) -> Result<(), TransitionError> {
    let mode = Mode::from_str(mode)
        .ok_or_else(|| TransitionError::InvalidMode(mode.to_string()))?;
    let (from_st, to_st) = match (Status::from_ledger_str(from), Status::from_ledger_str(to)) {
        (Some(f), Some(t)) => (f, t),
        _ => {
            return Err(TransitionError::InvalidStatus {
                from: from.to_string(),
                to: to.to_string(),
            })
        }
    };
    let paused = is_paused_fields(fields.iter().map(|(k, v)| (k.as_str(), v.as_str())));
    // 暂停关闭出口定版 (刑部审继续开发条件2 方案ii): 暂停条目唯一出口
    // 是 adjudicate 限迁阻塞/完成, 且须理由+证据 (adjudicate 入口必填)
    // +通过回执 (下方 receipt 判定); update-status 全拦, adjudicate
    // 迁待派/待审等一律 paused。解除暂停本身仍只许绽令改条目。
    let paused_exit = paused
        && mode == Mode::Adjudicate
        && matches!(to_st, Status::Blocked | Status::Completed);
    if paused && !paused_exit {
        return Err(TransitionError::Paused);
    }
    if from_st == Status::Completed {
        return Err(TransitionError::Terminal);
    }
    match mode {
        Mode::UpdateStatus => {
            if from_st == Status::Unknown {
                return Err(TransitionError::UnknownOnlyAdjudicate);
            }
            if !allowed_targets(from_st).contains(&to_st) {
                return Err(TransitionError::IllegalTransition {
                    from: from_st,
                    to: to_st,
                });
            }
        }
        Mode::Adjudicate => {
            if !matches!(
                to_st,
                Status::PendingDispatch
                    | Status::InReview
                    | Status::Blocked
                    | Status::Completed
            ) {
                return Err(TransitionError::AdjudicateTargetInvalid(to_st));
            }
            if to_st != Status::Completed && from_st != Status::Unknown && !paused_exit {
                return Err(TransitionError::AdjudicateOnlyFromUnknown {
                    from: from_st,
                    to: to_st,
                });
            }
        }
    }
    if to_st == Status::Completed || paused_exit {
        match receipt_verdict {
            Some(blob) if verdict_passes(blob) => {}
            _ => return Err(TransitionError::ReceiptNotPassed),
        }
    }
    if to_st == Status::RejectedRework {
        match receipt_verdict {
            Some(blob) if verdict_rejects(blob) => {}
            _ => return Err(TransitionError::ReceiptNotRejected),
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fields(pairs: &[(&str, &str)]) -> Vec<(String, String)> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }
    fn ok(mode: &str, from: &str, to: &str) -> bool {
        transition_check(mode, from, to, &fields(&[("目标", "普通目标")]), None).is_ok()
    }
    fn code(mode: &str, from: &str, to: &str) -> &'static str {
        transition_check(mode, from, to, &fields(&[("目标", "普通目标")]), None)
            .unwrap_err()
            .code()
    }

    #[test]
    fn update_transition_table_full_matrix() {
        // 7x7 全矩阵与 execution_loop.TRANSITIONS 逐格对照(回执给通过+封驳
        // 双满足串, 使完成/封驳格只受迁移表判定)。
        let statuses = ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞", "未知"];
        let allowed: &[(&str, &[&str])] = &[
            ("待派", &["在跑", "阻塞", "未知"]),
            ("在跑", &["待审", "阻塞", "待派", "未知"]),
            ("待审", &["完成", "封驳返工", "阻塞"]),
            ("封驳返工", &["待派", "阻塞"]),
            ("阻塞", &["待派"]),
            ("完成", &[]),
            ("未知", &[]),
        ];
        for (from, targets) in allowed {
            for to in statuses {
                // 完成须通过、封驳须封驳, 两串不可同满足, 分开喂。
                let verdict = if to == "完成" {
                    Some("通过")
                } else if to == "封驳返工" {
                    Some("封驳")
                } else {
                    None
                };
                let got = transition_check(
                    "update-status",
                    from,
                    to,
                    &fields(&[("目标", "普通目标")]),
                    verdict,
                )
                .is_ok();
                assert_eq!(got, targets.contains(&to), "update {from}→{to}");
            }
        }
    }

    #[test]
    fn unknown_only_adjudicate_exit() {
        for to in ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞", "未知"] {
            assert_eq!(
                code("update-status", "未知", to),
                "unknown_only_adjudicate",
                "未知 update→{to}"
            );
        }
        for to in ["待派", "待审", "阻塞"] {
            assert!(ok("adjudicate", "未知", to), "未知 adjudicate→{to}");
        }
        assert!(transition_check(
            "adjudicate",
            "未知",
            "完成",
            &fields(&[("目标", "普通目标")]),
            Some("pass: 通过")
        )
        .is_ok());
        for to in ["在跑", "封驳返工", "未知"] {
            assert_eq!(
                code("adjudicate", "未知", to),
                "adjudicate_target_invalid",
                "未知 adjudicate→{to}"
            );
        }
    }

    #[test]
    fn adjudicate_rules() {
        // 非完成只许从未知; 完成可历史关闭(任一非终态+回执通过)。
        assert_eq!(
            code("adjudicate", "待派", "阻塞"),
            "adjudicate_only_from_unknown"
        );
        assert_eq!(
            code("adjudicate", "在跑", "待审"),
            "adjudicate_only_from_unknown"
        );
        for from in ["待派", "在跑", "待审", "封驳返工", "阻塞", "未知"] {
            assert!(
                transition_check(
                    "adjudicate",
                    from,
                    "完成",
                    &fields(&[("目标", "普通目标")]),
                    Some("通过")
                )
                .is_ok(),
                "adjudicate {from}→完成"
            );
        }
    }

    #[test]
    fn terminal_never_moves() {
        for mode in ["update-status", "adjudicate"] {
            for to in ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞", "未知"] {
                assert_eq!(code(mode, "完成", to), "terminal", "{mode} 完成→{to}");
            }
        }
    }

    #[test]
    fn receipt_verdict_mismatch() {
        let f = fields(&[("目标", "普通目标")]);
        // 完成: 封驳回执/无回执/结论不明示一律拒; 通过放行。
        for v in [None, Some("封驳: 不通过返工"), Some("有条件"), Some("fail")] {
            assert_eq!(
                transition_check("update-status", "待审", "完成", &f, v)
                    .unwrap_err()
                    .code(),
                "receipt_not_passed",
                "完成 verdict={v:?}"
            );
        }
        // 通过串里混封驳字样仍拒(与 Python 同口径, 宁严)。
        assert_eq!(
            transition_check("update-status", "待审", "完成", &f, Some("通过但封驳"))
                .unwrap_err()
                .code(),
            "receipt_not_passed"
        );
        assert!(transition_check("update-status", "待审", "完成", &f, Some("PASS 通过")).is_ok());
        // 封驳: 通过回执/无回执拒; 封驳放行。
        for v in [None, Some("通过"), Some("pass")] {
            assert_eq!(
                transition_check("update-status", "待审", "封驳返工", &f, v)
                    .unwrap_err()
                    .code(),
                "receipt_not_rejected",
                "封驳 verdict={v:?}"
            );
        }
        assert!(
            transition_check("update-status", "待审", "封驳返工", &f, Some("reject 封驳")).is_ok()
        );
        // adjudicate 完成同验回执。
        assert_eq!(
            transition_check("adjudicate", "未知", "完成", &f, Some("封驳"))
                .unwrap_err()
                .code(),
            "receipt_not_passed"
        );
    }

    #[test]
    fn receipt_negation_and_conditional_variants() {
        // 条件1: 否定/条件词不得洗白迁完成 (含「通过」子串也拒)。
        let f = fields(&[("目标", "普通目标")]);
        for v in [
            "未通过", "没通过", "不予通过", "尚未通过", "有条件通过",
            "有条件", "附条件通过", "未能通过", "无法通过", "暂未通过",
            "不得通过", "拒绝通过", "未通過", "有條件通過", "封驳",
            "不通过", "conditional pass", "not passed", "never pass",
            "fail", "reject", "password", "compass",
            "暂缓通过", "暫緩通過", "暂缓", "延期通过", "待定", "待复审",
            "暂不通过", "搁置", "deferred", "pending pass", "on hold",
        ] {
            assert_eq!(
                transition_check("update-status", "待审", "完成", &f, Some(v))
                    .unwrap_err()
                    .code(),
                "receipt_not_passed",
                "完成 verdict={v:?} 不得放行"
            );
            assert!(!verdict_passes(v), "verdict_passes({v:?})");
        }
        for v in ["通过", "无条件通过", "审查通过", "pass", "PASS", "Pass",
                  "passed", "ＰＡＳＳ", "通過"] {
            assert!(
                transition_check("update-status", "待审", "完成", &f, Some(v)).is_ok(),
                "完成 verdict={v:?} 应放行"
            );
        }
        // 对称面: 未封驳/有条件通过/通过不得误迁封驳返工;
        // 未通过/不通过/封驳可迁封驳返工。
        for v in ["未封驳", "没封驳", "尚未封驳", "不予封驳", "未被封驳",
                  "有条件通过", "通过", "pass", "not rejected", "no rejection",
                  "暂缓通过", "暂缓", "延期", "待定", "deferred", "pending"] {
            assert_eq!(
                transition_check("update-status", "待审", "封驳返工", &f, Some(v))
                    .unwrap_err()
                    .code(),
                "receipt_not_rejected",
                "封驳 verdict={v:?} 不得放行"
            );
            assert!(!verdict_rejects(v), "verdict_rejects({v:?})");
        }
        for v in ["封驳", "不通过", "未通过", "没通过", "不予通过",
                  "尚未通过", "fail", "reject", "not passed"] {
            assert!(
                transition_check("update-status", "待审", "封驳返工", &f, Some(v)).is_ok(),
                "封驳 verdict={v:?} 应放行"
            );
        }
    }

    #[test]
    fn paused_variants_all_blocked() {
        // 暂停全拦+关闭出口 (条件2 方案ii): update 全迁拦、adjudicate
        // 迁待派拦; adjudicate 限迁阻塞/完成须通过回执才放行。
        let variants: &[&[(&str, &str)]] = &[
            &[("目标", "种种开发")],
            &[("目标", "種 種 暂停探针")],
            &[("目标", "second chance 续作")],
            &[("project", "Zhong-Zhong")],
            &[("種種项目", "x")],
            &[("目标", "ｓｅｃｏｎｄｃｈａｎｃｅ")],
        ];
        for v in variants {
            let f = fields(v);
            for (mode, from, to, verdict) in [
                ("update-status", "待派", "在跑", None),
                ("update-status", "待派", "阻塞", None),
                ("update-status", "在跑", "未知", None),
                ("update-status", "待审", "完成", Some("通过")),
                ("adjudicate", "未知", "待派", None),
                ("adjudicate", "未知", "待审", None),
            ] {
                assert_eq!(
                    transition_check(mode, from, to, &f, verdict)
                        .unwrap_err()
                        .code(),
                    "paused",
                    "{v:?} {mode} {from}→{to}"
                );
            }
            // 关闭出口: adjudicate 迁阻塞/完成, 无回执/有条件通过拒
            // (receipt_not_passed), 通过回执放行 (任一起态非终态)。
            for (from, to, verdict, want) in [
                ("未知", "阻塞", None, "receipt_not_passed"),
                ("待派", "阻塞", Some("有条件通过"), "receipt_not_passed"),
                ("待派", "完成", Some("未通过"), "receipt_not_passed"),
                ("未知", "完成", None, "receipt_not_passed"),
            ] {
                assert_eq!(
                    transition_check("adjudicate", from, to, &f, verdict)
                        .unwrap_err()
                        .code(),
                    want,
                    "{v:?} adjudicate {from}→{to} verdict={verdict:?}"
                );
            }
            for (from, to) in [("未知", "阻塞"), ("待派", "阻塞"),
                               ("在跑", "完成"), ("未知", "完成")] {
                assert!(
                    transition_check("adjudicate", from, to, &f, Some("通过")).is_ok(),
                    "{v:?} adjudicate {from}→{to} 通过回执应放行关闭出口"
                );
            }
        }
        // 非暂停不误拦。
        assert!(ok("update-status", "待派", "阻塞"));
    }

    #[test]
    fn status_control_separator_trim_matches_python() {
        // \x1c-\x1f: Python strip 含之, Rust trim 不含 (补位续批B矩阵)。
        assert!(ok("update-status", "\u{1c}待派\u{1f}", "阻塞"));
        assert!(ok("adjudicate", "未知", "\u{1c}阻塞"));
    }

    #[test]
    fn invalid_mode_and_status() {
        assert_eq!(code("claim", "待派", "阻塞"), "invalid_mode");
        assert_eq!(code("update-status", "乱态", "阻塞"), "invalid_status");
        assert_eq!(code("update-status", "待派", "乱态"), "invalid_status");
        assert_eq!(code("adjudicate", "乱态", "完成"), "invalid_status");
    }

    #[test]
    fn illegal_transition_examples() {
        assert_eq!(
            code("update-status", "阻塞", "待审"),
            "illegal_transition"
        );
        assert_eq!(
            code("update-status", "封驳返工", "在跑"),
            "illegal_transition"
        );
        assert_eq!(
            code("update-status", "待派", "完成"),
            "illegal_transition"
        );
        assert_eq!(
            code("update-status", "待派", "待派"),
            "illegal_transition"
        );
    }
}
