// batch.rs —— 批量判定通道（加速Rust11 建、加速Rust12 扩
// goal-contract/issue-event 两类，工部施工；GLM 周额度 0% 明标
// 降级零调用）。背景：各 *-check 协议本就是 {"cases":[...]} 数组，
// 但 Python 薄壳恒发 1 条、每次判定 spawn 一次子进程（前批未闭环
// 明标「逐判定 spawn 未批量优化」）。
// 本通道一次 spawn 处理多条判定，可跨以下判定核混批：
//   console-core batch-check --stdin
//   stdin  {"cases":[{"check":"channel-task"|"route-attention"|
//                      "goal-contract"|"issue-event"|"org"|
//                      "model-resources"|"resource-config"|"bot-continuity"|"goal-review",
//                      "case":{...原单条 case...}}, ...]}（非空，≤512 条）
//   stdout {"ok":true,"results":[...]} 与 cases 等长、顺序对应。
// 逐条 result 三态：
//   {"status":"ok","value":v}                       判定通过（同单条）
//   {"status":"error","errorType":t,"error":m[,"errorKey":enc]}
//                                                    语义异常（同单条）
//   {"status":"malformed","error":m}                 该条结构畸形
// 拒绝口径（fail-closed 不造绿，明标与单条的异同）：
//   - 逐条结构畸形（条目非对象 / check 缺失非字符串或未知 / case
//     缺失 / case 结构畸形）只拒绝该条（status=malformed），不污染
//     其他条；Python 侧逐条收敛为 unavailable，与单条子命令结构
//     畸形 exit 2 的收敛方向等价（拒绝该判定），差异仅在同批他条
//     仍可采信——单条路径保留作回滚/oracle，语义不变。
//   - 信封畸形（stdin 非 UTF-8 / 非 JSON / cases 缺失非数组 / 空 /
//     超上限）整体 exit 2 不产出 results，Python 整批 fail-closed。
//   - 判定唯一来源仍是各判定核 check_case（channel_task /
//     route_attention / goal_contract / issue_event，与单条子命令
//     共用同一函数），批量不引入第二套判定逻辑；stdin 不收
//     secret（同单条口径：issue-event 的 verify/HMAC/secret 不入
//     本通道，事实由 Python 薄壳提取、policy 只取既有两字段，
//     子进程 env 仅 PATH 由 Python 侧守）。
use crate::{channel_task, goal_contract, issue_event, obj, parse, route_attention, s, to_string, J};
use std::process::ExitCode;

pub(crate) const MAX_BATCH_CASES: usize = 512;

fn malformed_result(msg: String) -> J {
    obj(vec![("status", s("malformed")), ("error", s(&msg))])
}

fn judge_entry(entry: &J) -> J {
    let check = match entry.get("check") {
        Some(J::Str(c)) => c.as_str(),
        _ => return malformed_result("条目 check 须为字符串".into()),
    };
    let case = match entry.get("case") {
        Some(c @ J::Obj(_)) => c,
        _ => return malformed_result("条目 case 须为对象".into()),
    };
    let judged = match check {
        "receipt-recovery" => crate::receipt_recovery::check_case(case),
        "ledger-layout" => crate::ledger_layout::check_case(case),
        "spend" => crate::spend::check_case(case),
        "bot-continuity" => crate::bot_continuity::check_case(case),
        "goal-review" => crate::goal_review::check_case(case),
        "org" => crate::org::check_case(case),
        "resource-config" => crate::resource_config::check_case(case),
        "model-resources" => crate::model_resources::check_case(case),
        "channel-task" => channel_task::check_case(case),
        "route-attention" => route_attention::check_case(case),
        "goal-contract" => goal_contract::check_case(case),
        "issue-event" => issue_event::check_case(case),
        other => return malformed_result(format!("未知 check: {other}")),
    };
    match judged {
        Ok(result) => result,
        Err(e) => malformed_result(e),
    }
}

/// 纯函数判定（单测直调）：Ok(results 文档) / Err(信封畸形原因)。
pub(crate) fn judge_batch(doc: &J) -> Result<J, String> {
    let cases = match doc.get("cases") {
        Some(J::Arr(items)) if !items.is_empty() && items.len() <= MAX_BATCH_CASES => items,
        Some(J::Arr(items)) if items.is_empty() => {
            return Err("cases 须为非空数组".into());
        }
        Some(J::Arr(items)) => {
            return Err(format!(
                "cases 超上限 {} 条（收到 {} 条）",
                MAX_BATCH_CASES,
                items.len()
            ));
        }
        _ => return Err("cases 须为非空数组".into()),
    };
    let results: Vec<J> = cases.iter().map(judge_entry).collect();
    Ok(obj(vec![("ok", J::Bool(true)), ("results", J::Arr(results))]))
}

pub fn batch_check_stdin_cli() -> ExitCode {
    use std::io::Read as _;
    let malformed = |msg: &str| -> ExitCode {
        println!(
            "{}",
            to_string(&obj(vec![
                ("ok", J::Bool(false)),
                ("code", s("malformed")),
                ("error", s(&format!("输入畸形: {msg}"))),
            ]))
        );
        ExitCode::from(2)
    };
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return malformed("stdin 不是合法 UTF-8");
    }
    let doc = match parse(&text) {
        Ok(v) => v,
        Err(e) => return malformed(&format!("JSON 解析失败: {e}")),
    };
    match judge_batch(&doc) {
        Ok(out) => {
            println!("{}", to_string(&out));
            ExitCode::from(0)
        }
        Err(e) => malformed(&e),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(check: &str, case: J) -> J {
        obj(vec![("check", s(check)), ("case", case)])
    }

    fn counts_case() -> J {
        // attention_counts 空条目：合法 ok 计数
        obj(vec![
            ("kind", s("attention_counts")),
            ("containerError", J::Null),
            ("items", J::Arr(vec![])),
        ])
    }

    fn results_of(doc: &J) -> Vec<J> {
        match judge_batch(doc).unwrap().get("results") {
            Some(J::Arr(r)) => r.clone(),
            _ => panic!("results 须为数组"),
        }
    }

    #[test]
    fn recovery_facts_share_the_exact_standalone_kernel() {
        let facts = parse(r#"{"kind":"receipt","isDict":true,"invocationMismatch":false,"seatMismatch":false,"fingerprintMismatch":false,"stateCompleted":true,"stateResourceWaiting":null}"#).unwrap();
        let valid = crate::receipt_recovery::check_case(&facts).unwrap();
        let doc = obj(vec![(
            "cases",
            J::Arr(vec![
                entry("receipt-recovery", facts.clone()),
                entry("receipt-recovery", obj(vec![("kind", s("receipt"))])),
                entry("receipt-recovery", facts),
            ]),
        )]);
        let results = results_of(&doc);
        assert_eq!(to_string(&results[0]), to_string(&valid));
        assert_eq!(to_string(&results[2]), to_string(&valid));
        assert!(matches!(results[1].get("status"), Some(J::Str(v)) if v == "malformed"));
    }

    #[test]
    fn batch_mixed_order_and_isolation() {
        // 混批：route-attention ok + 结构畸形条 + channel-task 语义错
        // + route-attention ok，顺序对应、畸形不污染他条。
        let doc = obj(vec![(
            "cases",
            J::Arr(vec![
                entry("route-attention", counts_case()),
                entry("route-attention", obj(vec![("kind", s("nope"))])),
                entry(
                    "channel-task",
                    obj(vec![
                        ("kind", s("transition")),
                        ("isDict", J::Bool(true)),
                        ("typeName", s("dict")),
                        (
                            "id",
                            obj(vec![
                                ("present", J::Bool(true)),
                                ("value", s("t-1")),
                                ("text", s("t-1")),
                            ]),
                        ),
                        (
                            "state",
                            obj(vec![
                                ("present", J::Bool(true)),
                                ("value", s("completed")),
                                ("text", s("completed")),
                            ]),
                        ),
                        (
                            "newState",
                            obj(vec![
                                ("present", J::Bool(true)),
                                ("value", s("queued")),
                                ("text", s("queued")),
                            ]),
                        ),
                    ]),
                ),
                entry("route-attention", counts_case()),
            ]),
        )]);
        let r = results_of(&doc);
        assert_eq!(r.len(), 4);
        assert_eq!(r[0].get("status"), Some(&s("ok")));
        assert_eq!(r[1].get("status"), Some(&s("malformed")));
        assert_eq!(r[2].get("status"), Some(&s("error")));
        assert_eq!(r[3].get("status"), Some(&s("ok")));
        assert_eq!(r[0], r[3]);
    }

    #[test]
    fn batch_envelope_malformed() {
        // 信封畸形整体拒绝：缺 cases / 空 / 非数组 / 超上限。
        assert!(judge_batch(&obj(vec![])).is_err());
        assert!(judge_batch(&obj(vec![("cases", J::Arr(vec![]))])).is_err());
        assert!(judge_batch(&obj(vec![("cases", s("x"))])).is_err());
        let over: Vec<J> = (0..=MAX_BATCH_CASES)
            .map(|_| entry("route-attention", counts_case()))
            .collect();
        assert!(judge_batch(&obj(vec![("cases", J::Arr(over))])).is_err());
        let at_max: Vec<J> = (0..MAX_BATCH_CASES)
            .map(|_| entry("route-attention", counts_case()))
            .collect();
        assert!(judge_batch(&obj(vec![("cases", J::Arr(at_max))])).is_ok());
    }

    #[test]
    fn batch_entry_malformed_isolated() {
        // 条目级畸形逐条 malformed：非对象 / check 缺失 / 未知 check /
        // case 缺失或非对象；同批合法条不受影响。
        let doc = obj(vec![(
            "cases",
            J::Arr(vec![
                s("junk"),
                obj(vec![("case", counts_case())]),
                entry("bogus-check", counts_case()),
                obj(vec![("check", s("route-attention"))]),
                obj(vec![("check", s("route-attention")), ("case", s("x"))]),
                entry("route-attention", counts_case()),
            ]),
        )]);
        let r = results_of(&doc);
        assert_eq!(r.len(), 6);
        for i in 0..5 {
            assert_eq!(r[i].get("status"), Some(&s("malformed")), "条 {i}");
        }
        assert_eq!(r[5].get("status"), Some(&s("ok")));
    }

    #[test]
    fn batch_goal_issue_mixed() {
        // 加速Rust12：goal-contract / issue-event 与既有两核混批，
        // 判定源共用各自 check_case；语义错/畸形逐条隔离同序。
        let allows = obj(vec![
            ("kind", s("allows_subscription")),
            ("contract", obj(vec![("__dict", J::Arr(vec![]))])),
        ]);
        let content = obj(vec![
            ("kind", s("linear_update_changes_content")),
            ("event", obj(vec![("__dict", J::Arr(vec![]))])),
        ]);
        let doc = obj(vec![(
            "cases",
            J::Arr(vec![
                entry("goal-contract", allows),
                entry("issue-event", content),
                entry("goal-contract", obj(vec![("kind", s("nope"))])),
                entry(
                    "issue-event",
                    obj(vec![
                        ("kind", s("github_issue_update_changes")),
                        (
                            "event",
                            obj(vec![(
                                "__dict",
                                J::Arr(vec![J::Arr(vec![s("action"), s("edited")])]),
                            )]),
                        ),
                    ]),
                ),
                entry("route-attention", counts_case()),
            ]),
        )]);
        let r = results_of(&doc);
        assert_eq!(r.len(), 5);
        assert_eq!(r[0].get("status"), Some(&s("ok")));
        assert_eq!(r[0].get("value"), Some(&J::Bool(false)));
        assert_eq!(r[1].get("status"), Some(&s("ok")));
        assert_eq!(r[1].get("value"), Some(&J::Bool(false)));
        assert_eq!(r[2].get("status"), Some(&s("malformed")));
        assert_eq!(r[3].get("status"), Some(&s("error")));
        assert_eq!(r[4].get("status"), Some(&s("ok")));
    }
}
