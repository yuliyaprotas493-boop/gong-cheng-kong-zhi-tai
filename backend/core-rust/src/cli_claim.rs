// claim-check --stdin CLI (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::claim;
use crate::json::J;
use crate::json_parse::parse;
use crate::json_write::{obj, s, to_string};
use std::process::ExitCode;

pub(crate) fn claim_check_stdin_cli() -> ExitCode {
    // 生产单判定(补位批B矩阵零不一致后切换): stdin JSON
    //   {status,pendingApproval,fields:[[k,v]..],holder,nowUs:"<epoch微秒整数串>",
    //    leaseSeconds,existing:{holder,tokenHash,expiresAtUs:"<微秒串>"|null,
    //    reclaims}|null}; 真 token 不传入(只传 tokenHash), 落盘唯一写者 Python。
    // 兼容旧协议 now/expiresAt(epoch 秒数): 换算微秒, 整秒口径不变。
    // stdout JSON {ok:true,reclaimed} / {ok:false,error};
    // exit 0 可领取 / 1 拒绝(含状态串未知) / 2 输入畸形。
    let malformed = |msg: &str| -> ExitCode {
        let out = obj(vec![
            ("ok", J::Bool(false)),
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
    let status = match doc.get("status") {
        Some(J::Str(v)) => v.clone(),
        _ => return malformed("status 须为字符串"),
    };
    let pending_approval = match doc.get("pendingApproval") {
        Some(J::Bool(b)) => *b,
        _ => return malformed("pendingApproval 须为布尔"),
    };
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
    let holder = match doc.get("holder") {
        Some(J::Str(v)) => v.clone(),
        _ => return malformed("holder 须为字符串"),
    };
    // nowUs 整数串精确微秒(不经 f64); 旧 now 秒数兼容换算。
    let parse_us = |v: Option<&J>| -> Option<i64> {
        match v {
            Some(J::Str(sv)) => sv.trim().parse::<i64>().ok(),
            _ => None,
        }
    };
    let now_us = match parse_us(doc.get("nowUs")) {
        Some(v) => v,
        None => match doc.get("now") {
            Some(J::Num(n)) if n.is_finite() => (*n * 1_000_000.0) as i64,
            _ => return malformed("nowUs 须为 epoch 微秒整数串(或旧 now 秒数)"),
        },
    };
    let lease_seconds: u64 = match doc.get("leaseSeconds") {
        Some(J::Num(n)) if n.is_finite() && n.fract() == 0.0 => {
            if *n < 0.0 {
                let out = obj(vec![
                    ("ok", J::Bool(false)),
                    (
                        "error",
                        s(&format!("租约 {} 秒非法: 须 60-3600, 账本不变", *n as i64)),
                    ),
                ]);
                println!("{}", to_string(&out));
                return ExitCode::from(1);
            }
            *n as u64
        }
        _ => return malformed("leaseSeconds 须为整数秒"),
    };
    let opt_string = |v: Option<&J>| -> Result<Option<String>, ()> {
        match v {
            None | Some(J::Null) => Ok(None),
            Some(J::Str(sv)) => Ok(Some(sv.clone())),
            _ => Err(()),
        }
    };
    let existing = match doc.get("existing") {
        Some(J::Null) => None,
        Some(ex @ J::Obj(_)) => {
            let ex_holder = match opt_string(ex.get("holder")) {
                Ok(v) => v,
                Err(()) => return malformed("existing.holder 须为字符串或 null"),
            };
            let token_hash = match opt_string(ex.get("tokenHash")) {
                Ok(v) => v,
                Err(()) => return malformed("existing.tokenHash 须为字符串或 null"),
            };
            let expires_at = match ex.get("expiresAtUs") {
                Some(J::Null) => None,
                Some(v) => match parse_us(Some(v)) {
                    Some(us) => Some(us),
                    None => return malformed(
                        "existing.expiresAtUs 须为 epoch 微秒整数串或 null"),
                },
                None => match ex.get("expiresAt") {
                    None | Some(J::Null) => None,
                    Some(J::Num(n)) if n.is_finite() =>
                        Some((*n * 1_000_000.0) as i64),
                    _ => return malformed(
                        "existing.expiresAt 须为 epoch 秒数或 null"),
                },
            };
            let reclaims: u64 = match ex.get("reclaims") {
                None | Some(J::Null) => 0,
                Some(J::Num(n)) if n.is_finite() && n.fract() == 0.0 && *n >= 0.0 => *n as u64,
                _ => return malformed("existing.reclaims 须为非负整数"),
            };
            Some(claim::ExistingClaim {
                holder: ex_holder,
                token_hash,
                expires_at,
                reclaims,
            })
        }
        _ => return malformed("existing 须为对象或 null"),
    };
    match claim::claim_check_precise_us(
        &status,
        pending_approval,
        fields,
        &holder,
        now_us,
        lease_seconds,
        existing,
    ) {
        Ok(receipt) => {
            let out = obj(vec![
                ("ok", J::Bool(true)),
                ("reclaimed", J::Bool(receipt.reclaimed_expired)),
            ]);
            println!("{}", to_string(&out));
            ExitCode::from(0)
        }
        Err(e) => {
            // 活跃租约报错把微秒换回 epoch 秒显示, 不露微秒大数。
            let msg = match &e {
                claim::ClaimCheckError::Rejected(
                    claim::ClaimError::AlreadyClaimed { holder, expires_at },
                ) => format!(
                    "重复触发不双派: 已被 {holder} 独占领取(租约至 epoch {}.{:06}), 本路拒绝; 只能对账, 账本不变",
                    expires_at.div_euclid(1_000_000),
                    expires_at.rem_euclid(1_000_000),
                ),
                _ => e.to_string(),
            };
            let out = obj(vec![("ok", J::Bool(false)), ("error", s(&msg))]);
            println!("{}", to_string(&out));
            ExitCode::from(1)
        }
    }
}
