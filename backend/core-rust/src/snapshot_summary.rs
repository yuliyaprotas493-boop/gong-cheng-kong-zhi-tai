// snapshot 首屏摘要组装 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json::J;
use crate::json_write::{obj, s};

// ledger/file-index 首屏摘要(与 snapshot_core 同口径; all 回填本轮结果时共用, 改一处改这里)
pub(crate) fn summary_ledger(doc: &J) -> J {
    match doc {
        J::Obj(pairs) => {
            let mut out: Vec<(String, J)> = Vec::new();
            for (k, v) in pairs {
                match k.as_str() {
                    "generatedAt" | "taskLedgerAvailable" | "ledgerError"
                    | "tasksSummary" | "entriesCount" => out.push((k.clone(), v.clone())),
                    "reconcile" => {
                        if let J::Obj(rp) = v {
                            let counts: Vec<(String, J)> = rp
                                .iter()
                                .filter(|(rk, _)| rk != "unreconciledTasks")
                                .map(|(rk, rv)| (rk.clone(), rv.clone()))
                                .collect();
                            out.push((k.clone(), J::Obj(counts)));
                        }
                    }
                    _ => {}
                }
            }
            J::Obj(out)
        }
        _ => J::Null,
    }
}
pub(crate) fn summary_file_index(doc: &J) -> J {
    match doc {
        J::Obj(pairs) => {
            let mut out: Vec<(String, J)> = Vec::new();
            for (k, v) in pairs {
                match k.as_str() {
                    "generatedAt" | "totalFiles" | "totalBytes" | "matchedFiles"
                    | "hash" | "byExt" => out.push((k.clone(), v.clone())),
                    "recent" | "largest" => {
                        if let J::Arr(a) = v {
                            out.push((k.clone(), J::Arr(a.iter().take(5).cloned().collect())));
                        }
                    }
                    _ => {}
                }
            }
            J::Obj(out)
        }
        _ => J::Null,
    }
}

// 上下文水位紧凑行 (2026-12-18 水位急修): 首屏快照此前只带
// generatedAt/counts/policy/approvals/log, 把 sessions 整段裁掉,
// 前端 ctx.generatedAt 有值却一条水位都读不到 (恒显 0 个会话)。
// 这里按前端 ContextWaterLine/档案页实际用到的字段白名单保留,
// null 归一: contextTokens/usedPct 无读数 = -1 (前端 >=0 判读数,
// null>=0 在 JS 为 true 会显 "null token" 假数), 其余数值 0、
// 字符串 ""。标题/备注截断防快照膨胀, 上限与 sessions 同为 120,
// 超出由调用方计 sessionsTruncated 明标, 不静默丢。
pub(crate) fn ctx_str(item: &J, k: &str, max_chars: usize) -> J {
    let v = item.get(k).map(|x| x.as_str()).unwrap_or("");
    s(&v.chars().take(max_chars).collect::<String>())
}
pub(crate) fn ctx_num(item: &J, k: &str, fallback: f64) -> J {
    match item.get(k) {
        Some(J::Num(n)) if n.is_finite() => J::Num(*n),
        _ => J::Num(fallback),
    }
}
pub(crate) fn compact_context_session(item: &J) -> J {
    let fallback_lower = match item.get("fallbackLowerBound") {
        Some(J::Num(n)) if n.is_finite() => *n,
        _ => match item
            .get("fallbackEstimate")
            .and_then(|f| f.get("tokensLowerBound"))
        {
            Some(J::Num(n)) if n.is_finite() => *n,
            _ => 0.0,
        },
    };
    let last_compact = match item.get("lastCompact") {
        Some(lc @ J::Obj(_)) => obj(vec![
            ("at", ctx_str(lc, "at", 40)),
            ("beforeTokens", ctx_num(lc, "beforeTokens", 0.0)),
            ("afterTokens", ctx_num(lc, "afterTokens", 0.0)),
            ("trigger", ctx_str(lc, "trigger", 40)),
        ]),
        _ => J::Null,
    };
    obj(vec![
        ("agent", ctx_str(item, "agent", 40)),
        ("sessionId", ctx_str(item, "sessionId", 160)),
        ("title", ctx_str(item, "title", 120)),
        ("model", ctx_str(item, "model", 80)),
        ("state", ctx_str(item, "state", 40)),
        ("lastActivityAt", ctx_str(item, "lastActivityAt", 40)),
        ("contextTokens", ctx_num(item, "contextTokens", -1.0)),
        ("cumulativeTokens", ctx_num(item, "cumulativeTokens", 0.0)),
        ("windowTokens", ctx_num(item, "windowTokens", 0.0)),
        ("usedPct", ctx_num(item, "usedPct", -1.0)),
        (
            "overLine",
            J::Bool(matches!(item.get("overLine"), Some(J::Bool(true)))),
        ),
        ("action", ctx_str(item, "action", 40)),
        ("actionNote", ctx_str(item, "actionNote", 200)),
        ("unknownReason", ctx_str(item, "unknownReason", 200)),
        (
            "contextEstimated",
            J::Bool(matches!(item.get("contextEstimated"), Some(J::Bool(true)))),
        ),
        ("fallbackLowerBound", J::Num(fallback_lower)),
        ("lastCompact", last_compact),
        ("seatId", ctx_str(item, "seatId", 40)),
        ("seatName", ctx_str(item, "seatName", 40)),
    ])
}

// 逐席水位行 (2026-12-18 水位B): context-live seats 必须进首屏, 否则
// 页面逐席只能同平台猜。白名单同会话行口径, 无读数 null 归一 -1,
// reasonText 人话原因原样透传 (截断防膨胀), 不编 0 不空白。
pub(crate) fn compact_context_seat(item: &J) -> J {
    obj(vec![
        ("seatId", ctx_str(item, "seatId", 40)),
        ("name", ctx_str(item, "name", 40)),
        ("fn", ctx_str(item, "fn", 40)),
        ("channel", ctx_str(item, "channel", 80)),
        ("contextTokens", ctx_num(item, "contextTokens", -1.0)),
        ("windowTokens", ctx_num(item, "windowTokens", 0.0)),
        ("usedPct", ctx_num(item, "usedPct", -1.0)),
        ("agent", ctx_str(item, "agent", 40)),
        ("model", ctx_str(item, "model", 80)),
        ("title", ctx_str(item, "title", 120)),
        ("lastActivityAt", ctx_str(item, "lastActivityAt", 40)),
        (
            "contextEstimated",
            J::Bool(matches!(item.get("contextEstimated"), Some(J::Bool(true)))),
        ),
        ("source", ctx_str(item, "source", 120)),
        ("unknownReason", ctx_str(item, "unknownReason", 80)),
        ("reasonText", ctx_str(item, "reasonText", 240)),
    ])
}

pub(crate) fn top_counts(doc: &J) -> J {
    let mut counts: Vec<(String, J)> = Vec::new();
    if let J::Obj(cp) = doc {
        for (k, v) in cp {
            let n = v.count();
            if n > 0 {
                counts.push((k.clone(), J::Num(n as f64)));
            }
        }
    }
    J::Obj(counts)
}


pub(crate) fn first_screen_context(context_doc: Option<J>, gen_iso: &str) -> J {
    let first_screen_context = match context_doc {
    Some(J::Obj(pairs)) => {
        let mut gen = s(gen_iso);
        let mut counts = J::Null;
        let mut policy = J::Null;
        let mut approvals = J::Arr(vec![]);
        let mut log = J::Arr(vec![]);
        // 水位行必须进首屏 (见 compact_context_session 头注):
        // 只带 counts 不带 sessions = 前端每个 BOT 水位恒读不到。
        let mut ctx_sessions: Vec<J> = Vec::new();
        let mut ctx_sessions_total = 0usize;
        let mut ctx_seats: Vec<J> = Vec::new();
        for (k, v) in pairs {
            match k.as_str() {
                "generatedAt" => gen = v,
                "counts" => counts = v,
                "policy" => policy = v,
                "approvals" => approvals = v,
                "log" => log = v,
                "sessions" => {
                    if let J::Arr(arr) = v {
                        ctx_sessions_total = arr.len();
                        ctx_sessions = arr
                            .iter()
                            .take(120)
                            .map(compact_context_session)
                            .collect();
                    }
                }
                "seats" => {
                    if let J::Arr(arr) = v {
                        ctx_seats = arr.iter().take(64).map(compact_context_seat).collect();
                    }
                }
                _ => {}
            }
        }
        let ctx_truncated = ctx_sessions_total.saturating_sub(ctx_sessions.len());
        obj(vec![
            ("generatedAt", gen),
            ("counts", counts),
            ("policy", policy),
            ("sessions", J::Arr(ctx_sessions)),
            ("seats", J::Arr(ctx_seats)),
            ("sessionsTotal", J::Num(ctx_sessions_total as f64)),
            ("sessionsTruncated", J::Num(ctx_truncated as f64)),
            ("approvals", approvals),
            ("log", log),
        ])
    }
    _ => J::Null,
};
    first_screen_context
}

pub(crate) fn first_screen_cost(cost_doc: Option<J>, gen_iso: &str) -> J {
    let first_screen_cost = match cost_doc {
    Some(J::Obj(pairs)) => {
        let mut gen = s(gen_iso);
        let mut verdict = s("");
        let mut ledger_rows = J::Num(0.0);
        let mut unknown_cost = J::Num(0.0);
        let mut by_person = J::Null;
        for (k, v) in pairs {
            match k.as_str() {
                "generatedAt" => gen = v,
                "verdict" => verdict = v,
                "ledgerRows" => ledger_rows = v,
                "unknownCostUsd" => unknown_cost = v,
                "byPersonCostUsd" => by_person = v,
                _ => {}
            }
        }
        obj(vec![
            ("generatedAt", gen),
            ("verdict", verdict),
            ("ledgerRows", ledger_rows),
            ("unknownCostUsd", unknown_cost),
            ("byPersonCostUsd", by_person),
        ])
    }
    _ => J::Null,
};
    first_screen_cost
}
