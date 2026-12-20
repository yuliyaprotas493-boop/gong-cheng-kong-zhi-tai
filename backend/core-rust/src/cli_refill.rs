// refill-check --stdin CLI (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json::J;
use crate::json_parse::parse;
use crate::json_write::{obj, s, to_string};
use crate::prepare;
use std::process::ExitCode;

pub(crate) fn refill_check_stdin_cli() -> ExitCode {
    // stdin JSON {now,nowUs,target,runningCount,killOn,dailySpawnLimit,
    //   spawnedToday,reviewCapacity,quota,bindings,quotaMeta,
    //   bindingsMeta,items:[...]}
    // stdout JSON {ok:true,gap,want,dailyLeft,recommend:[id...],
    //   skipped:[{id,code,precheckCodes,precheckMessages,detail}...]};
    // exit 0 判定完成 (单判定推荐) / 2 输入畸形。
    let malformed = |msg: &str| -> ExitCode {
        let out = obj(vec![
            ("ok", J::Bool(false)),
            ("code", s("malformed")),
            ("error", s(&format!("输入畸形: {msg}"))),
        ]);
        println!("{}", to_string(&out));
        ExitCode::from(2)
    };
    use std::io::Read as _;
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return malformed("stdin 不是合法 UTF-8");
    }
    let doc = match parse(&text) {
        Ok(v) => v,
        Err(e) => return malformed(&format!("JSON 解析失败: {e}")),
    };
    if !matches!(doc, J::Obj(_)) {
        return malformed("顶层须为对象");
    }
    match prepare::refill_check(&doc) {
        Ok(outcome) => {
            let out = obj(vec![
                ("ok", J::Bool(true)),
                ("gap", J::Num(outcome.gap as f64)),
                ("want", J::Num(outcome.want as f64)),
                (
                    "dailyLeft",
                    outcome.daily_left.map(|d| J::Num(d as f64)).unwrap_or(J::Null),
                ),
                (
                    "recommend",
                    J::Arr(outcome.recommend.iter().map(|id| s(id)).collect()),
                ),
                (
                    "skipped",
                    J::Arr(
                        outcome
                            .skipped
                            .iter()
                            .map(|skip| {
                                obj(vec![
                                    ("id", s(&skip.id)),
                                    ("code", s(skip.code)),
                                    (
                                        "precheckCodes",
                                        J::Arr(
                                            skip.precheck_codes
                                                .iter()
                                                .map(|c| s(c))
                                                .collect(),
                                        ),
                                    ),
                                    (
                                        "precheckMessages",
                                        J::Arr(
                                            skip.precheck_messages
                                                .iter()
                                                .map(|m| s(m))
                                                .collect(),
                                        ),
                                    ),
                                    (
                                        "detail",
                                        obj(vec![
                                            (
                                                "unmet",
                                                J::Arr(
                                                    skip.unmet
                                                        .iter()
                                                        .map(|d| s(d))
                                                        .collect(),
                                                ),
                                            ),
                                            (
                                                "clash",
                                                J::Arr(
                                                    skip.clash
                                                        .iter()
                                                        .map(|c| {
                                                            J::Arr(
                                                                c.iter()
                                                                    .map(|x| s(x))
                                                                    .collect(),
                                                            )
                                                        })
                                                        .collect(),
                                                ),
                                            ),
                                            ("reviewer", s(&skip.reviewer)),
                                            (
                                                "capacity",
                                                skip.capacity
                                                    .map(|c| J::Num(c as f64))
                                                    .unwrap_or(J::Null),
                                            ),
                                            ("load", J::Num(skip.load as f64)),
                                        ]),
                                    ),
                                ])
                            })
                            .collect(),
                    ),
                ),
            ]);
            println!("{}", to_string(&out));
            ExitCode::from(0)
        }
        Err(msg) => malformed(&msg),
    }
}
