// transition/prepare-check --stdin CLI (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json::J;
use crate::json_parse::parse;
use crate::json_write::{obj, s, to_string};
use crate::{prepare, transition};
use std::process::ExitCode;

pub(crate) fn transition_check_stdin_cli() -> ExitCode {
    // stdin JSON {mode:"update-status"|"adjudicate",from,to,
    //   fields:[[k,v]..],receiptVerdict:string|null}
    // stdout JSON {ok:true} / {ok:false,code,error};
    // exit 0 可迁移 / 1 拒绝(含入口/状态串非法) / 2 输入畸形。
    // 纯判定不读文件: 回执只收结论串, 形态/绑定校验留 Python。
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
    let get_str = |key: &str| -> Result<String, ExitCode> {
        match doc.get(key) {
            Some(J::Str(v)) => Ok(v.clone()),
            _ => Err(malformed(&format!("{key} 须为字符串"))),
        }
    };
    let mode = match get_str("mode") { Ok(v) => v, Err(c) => return c };
    let from = match get_str("from") { Ok(v) => v, Err(c) => return c };
    let to = match get_str("to") { Ok(v) => v, Err(c) => return c };
    let fields: Vec<(String, String)> = match doc.get("fields") {
        Some(J::Arr(items)) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                match item {
                    J::Arr(pair) if pair.len() == 2 => match (&pair[0], &pair[1]) {
                        (J::Str(k), J::Str(v)) => out.push((k.clone(), v.clone())),
                        _ => return malformed("fields 每项须为 [字符串, 字符串]"),
                    },
                    _ => return malformed("fields 每项须为 [字符串, 字符串]"),
                }
            }
            out
        }
        _ => return malformed("fields 须为 [[k,v],...] 数组"),
    };
    let receipt_verdict: Option<String> = match doc.get("receiptVerdict") {
        None | Some(J::Null) => None,
        Some(J::Str(v)) => Some(v.clone()),
        _ => return malformed("receiptVerdict 须为字符串或 null"),
    };
    match transition::transition_check(
        &mode,
        &from,
        &to,
        &fields,
        receipt_verdict.as_deref(),
    ) {
        Ok(()) => {
            let out = obj(vec![("ok", J::Bool(true))]);
            println!("{}", to_string(&out));
            ExitCode::from(0)
        }
        Err(e) => {
            let out = obj(vec![
                ("ok", J::Bool(false)),
                ("code", s(e.code())),
                ("error", s(&e.to_string())),
            ]);
            println!("{}", to_string(&out));
            ExitCode::from(1)
        }
    }
}

pub(crate) fn prepare_check_stdin_cli() -> ExitCode {
    // stdin JSON {phase:"pre"|"claim",now,nowUs,item:{status,pendingApproval,
    //   fields,claim:{tokenHash,providedTokenHash,expiresAt,expiresAtUs},owner,...},
    //   guard:{killOn,dailySpawnLimit,spawnedToday,hardCap},quota,bindings,
    //   quotaMeta,bindingsMeta,idempotent:{force,dispatchable,taskPathSame,
    //   seatsSame,preparedToday,fingerprintSame},prepareClaim:{hasToken,ageSec}}
    // stdout JSON {ok:true,outcome:"proceed"|"idempotent"} /
    //   {ok:false,code,error,precheckCodes:[...],precheckMessages:[...]};
    // exit 0 放行/幂等 / 1 拒绝 / 2 输入畸形。纯判定不读文件:
    // 文件事实由 Python 提取, 真 token 不传入 (只传 sha256)。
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
    match prepare::prepare_check(&doc) {
        Ok(outcome @ (prepare::PrepareOutcome::Proceed
        | prepare::PrepareOutcome::Idempotent)) => {
            let out = obj(vec![
                ("ok", J::Bool(true)),
                ("outcome", s(outcome.code())),
            ]);
            println!("{}", to_string(&out));
            ExitCode::from(0)
        }
        Ok(prepare::PrepareOutcome::Reject {
            code,
            precheck_codes,
            precheck_messages,
        }) => {
            let out = obj(vec![
                ("ok", J::Bool(false)),
                ("code", s(code)),
                ("error", s(&format!("prepare 单判定拒绝 [{code}]"))),
                (
                    "precheckCodes",
                    J::Arr(precheck_codes.iter().map(|c| s(c)).collect()),
                ),
                (
                    "precheckMessages",
                    J::Arr(precheck_messages.iter().map(|m| s(m)).collect()),
                ),
            ]);
            println!("{}", to_string(&out));
            ExitCode::from(1)
        }
        Err(msg) => malformed(&msg),
    }
}
