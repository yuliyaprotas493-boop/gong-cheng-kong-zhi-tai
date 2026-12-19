// goal_review.rs —— goal_review 校验核自 Python 迁入 Rust
// 单判定（加速Rust16-A，工部施工；GLM 周额度 0% 明标降级零
// 调用、MiniMax 429 硬停明标降级，DeepSeek 真派证据见前端
// 证据文件）。范围：decision() 的结构判定（文本/长度类别、
// 重复键类别、键集、decision 枚举、evidence/conditions
// string 事实、conditions 空非空与 conditional 对应）与
// due() 判定（status 类别、resource_waiting 时 now>=retryAfter
// 的 Python >= 语义）唯一来源本文件 console-core
// goal-review-check --stdin。JSON 解析（重复键侦测、坏 JSON
// 的 JSONDecodeError 原样传播）与 marker 访问链
// （task/textExecution/autoReview 的 .get 与真值短路、
// AttributeError 原样传播）留 Python 薄壳
// （backend/orca/goal_review.py 只提取事实：evidence/
// conditions 正文不入 stdin 只送 string 布尔/长度事实，
// decision 只送枚举值或占位，task 额外字段不入，status/
// retryAfter/now 为判定字段送入；子进程 env 仅 PATH 由
// Python 侧守）。原判定留 _decision_python/_due_python 作
// oracle/回滚（GOAL_REVIEW_RUST_CHECK=0 纯 Python 降级非
// 等价明标）；二进制缺失/超时/畸形/假 verdict 护栏拒绝时
// decision 抛 ValueError、due 返回 False 并记
// LAST_RUST_ERROR，fail-closed 不造绿。假 verdict 护栏
// （Python 侧）：decision 的 ok 须与全部单事实类别一致
// （事实已布尔化，guard 只拒不放行，放行仍须 Rust ok）；
// due 的 true/false 须与 status 类别及数值比较类别一致。
// 语义级假 verdict（retryAfter/now 非数值比较类别等）属
// 二进制信任边界，不宣称全拦。编码残余同既有判定核：
// 子类与基类不可区分、__other_type 值不保真（datetime 等
// 非 JSON 域 retryAfter 比较）、孤立代理不可往返（编码层
// fail-closed）；生产输入为 JSON 域。now=None 时薄壳提前
// 取 time.time()（oracle 仅 resource_waiting 时取，仅时刻差）。

use crate::goal_replan::py_ge;
use crate::org::{decode, py_eq, Exc, V};
use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

fn bool_field(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case 缺布尔 {name}")),
    }
}

fn decision(case: &J) -> Result<String, String> {
    if !bool_field(case, "outputIsStr")? {
        return Ok("invalid_size".into());
    }
    let len = match case.get("outputLen") {
        Some(J::Num(n)) if n.fract() == 0.0 && n.abs() < 9e15 => *n as i64,
        _ => return Err("case 缺整数 outputLen".into()),
    };
    if len > 65536 {
        return Ok("invalid_size".into());
    }
    let parse_fact = case
        .get("parse")
        .ok_or_else(|| "case 缺 parse".to_string())?;
    let shape = match parse_fact.get("shape") {
        Some(J::Str(t)) => t.as_str(),
        _ => return Err("parse fact 缺 shape".into()),
    };
    if shape == "duplicate" {
        return Ok("duplicate".into());
    }
    if shape != "parsed" {
        return Err(format!("parse shape 未知: {shape}"));
    }
    let clear = || Ok("invalid_clear".to_string());
    if !bool_field(parse_fact, "isDict")? {
        return clear();
    }
    let keys: Vec<String> = match parse_fact.get("keys") {
        Some(J::Arr(items)) => items
            .iter()
            .map(|x| match x {
                J::Str(t) => Ok(t.clone()),
                _ => Err("keys 须为字符串数组".to_string()),
            })
            .collect::<Result<_, _>>()?,
        _ => return Err("parse fact 缺 keys 数组".into()),
    };
    let expected = ["decision", "evidence", "conditions"];
    if keys.len() != expected.len()
        || !expected
            .iter()
            .all(|k| keys.iter().filter(|x| x.as_str() == *k).count() == 1)
    {
        return clear();
    }
    let decision_val = match parse_fact.get("decision") {
        Some(v) => decode(v, 0)?,
        None => return Err("parse fact 缺 decision".into()),
    };
    let decision_str = match &decision_val {
        V::Str(t) if ["approve", "conditional", "reject"].contains(&t.as_str()) => {
            t.clone()
        }
        _ => return clear(),
    };
    if !bool_field(parse_fact, "evidenceString")? {
        return clear();
    }
    if !bool_field(parse_fact, "conditionsIsList")?
        || !bool_field(parse_fact, "conditionsAllString")?
    {
        return clear();
    }
    let conditions_len = match parse_fact.get("conditionsLen") {
        Some(J::Num(n)) if n.fract() == 0.0 && n.abs() < 9e15 => *n as i64,
        _ => return Err("parse fact 缺整数 conditionsLen".into()),
    };
    if (conditions_len > 0) != (decision_str == "conditional") {
        return clear();
    }
    Ok("ok".into())
}

fn due(case: &J) -> Result<Result<String, Exc>, String> {
    let status = match case.get("status") {
        Some(v) => decode(v, 0)?,
        None => return Err("case 缺 status".into()),
    };
    if py_eq(&status, &V::Null) || py_eq(&status, &V::Str("claimed".into())) {
        return Ok(Ok("true".into()));
    }
    if !py_eq(&status, &V::Str("resource_waiting".into())) {
        return Ok(Ok("false".into()));
    }
    let now = match case.get("now") {
        Some(v) => decode(v, 0)?,
        None => return Err("case 缺 now".into()),
    };
    let retry_after = match case.get("retryAfter") {
        Some(v) => decode(v, 0)?,
        None => return Err("case 缺 retryAfter".into()),
    };
    Ok(match py_ge(&now, &retry_after) {
        Ok(ge) => Ok(if ge { "true".into() } else { "false".into() }),
        Err(e) => Err(e),
    })
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    let result: Result<J, Exc> = match kind {
        "decision" => Ok(s(&decision(case)?)),
        "due" => match due(case)? {
            Ok(v) => Ok(s(&v)),
            Err(e) => Err(e),
        },
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(match result {
        Ok(value) => obj(vec![("status", s("ok")), ("value", value)]),
        Err(e) => obj(vec![
            ("status", s("error")),
            ("errorType", s(e.ty)),
            ("error", s(&e.msg)),
        ]),
    })
}

pub fn goal_review_check_stdin_cli() -> ExitCode {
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
    let cases: Vec<J> = match doc.get("cases") {
        Some(J::Arr(items)) => items.clone(),
        _ => return malformed("cases 须为数组"),
    };
    let mut results: Vec<J> = Vec::new();
    for case in &cases {
        match check_case(case) {
            Ok(r) => results.push(r),
            Err(e) => return malformed(&e),
        }
    }
    println!(
        "{}",
        to_string(&obj(vec![
            ("ok", J::Bool(true)),
            ("results", J::Arr(results)),
        ]))
    );
    ExitCode::from(0)
}
