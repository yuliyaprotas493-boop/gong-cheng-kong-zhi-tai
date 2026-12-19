// model_resources.rs —— model_resources 选择核自 Python 迁入 Rust
// 单判定（加速Rust17-A，工部施工；MiniMax/GLM 额度 0 零调用
// 明标降级，DeepSeek+免费池真派证据见前端证据文件）。范围：
// goal_funding_allowed/goal_bindings（席位/通道/额度选择）与
// option_values/find_option/confirm（ACP option 选择）判定唯一
// 来源本文件 console-core model-resources-check --stdin。
// Python 薄壳（backend/orca/model_resources.py）只提取事实并
// 保 oracle 访问/短路顺序：source/binding/option 的 .get 与
// 下标访问、KeyError/AttributeError/TypeError 原样传播在薄壳
// 提取阶段发生；funding 只送类别（free/subscription/other）、
// allow 只送 is-True 布尔、quotaProvider 只送真值布尔（短路
// 未访问时送 null）、option value/id/currentValue 正文不入
// stdin（value 只送 sha256+string 布尔，category/current
// 相等只送布尔，env 仅 PATH 由 Python 侧守）。原判定留
// *_python 作 oracle/回滚（MODEL_RESOURCES_RUST_CHECK=0 纯
// Python 降级非等价明标）；二进制缺失/超时/畸形/假 verdict
// 护栏拒绝时 fail-closed（funding/confirm 返回 False、
// bindings/option_values 返回 []、find_option 返回 None 并记
// LAST_RUST_ERROR），不造绿不选未授权路由。假 verdict 护栏
// （Python 侧）：verdict 须与全部单事实类别一致（guard 只拒
// 不放行，放行仍须 Rust verdict）；语义级假 verdict 属二进
// 制信任边界，不宣称全拦。未迁明标：source_index 注册表校
// 验、quota_delay、effort 档位选择（bind/transport 耦合
// session/IO）、string/identifier 等事实谓词、全部 IO/锁/
// 模型回调留 Python。编码残余同既有判定核：子类与基类不可
// 区分、dict 子类 .get 副作用只提取一次（oracle funding 读
// 两次）、confirm 非 str 或 str 子类自定义相等；孤立代理
// value 以 surrogatepass 哈希区分不入正文。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

fn bool_field(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case 缺布尔 {name}")),
    }
}

fn opt_bool_field(case: &J, name: &str) -> Result<Option<bool>, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(Some(*b)),
        Some(J::Null) => Ok(None),
        _ => Err(format!("case 缺布尔或 null {name}")),
    }
}

fn arr_field<'a>(case: &'a J, name: &str) -> Result<&'a Vec<J>, String> {
    match case.get(name) {
        Some(J::Arr(items)) => Ok(items),
        _ => Err(format!("case 缺数组 {name}")),
    }
}

/// funding 事实 -> 是否允许。quotaTruthy=null 表示薄壳按 oracle
/// 短路未访问 quotaProvider（funding=free 立即真；allow 非
/// True 或 funding 非 subscription 时不访问），此时判定不依
/// 赖该事实；subscription+allow=True 时必须有布尔事实。
fn funding_allowed(fact: &J) -> Result<bool, String> {
    let kind = match fact.get("fundingKind") {
        Some(J::Str(t)) => t.as_str(),
        _ => return Err("funding fact 缺 fundingKind".into()),
    };
    let allow = bool_field(fact, "allowIsTrue")?;
    let quota = opt_bool_field(fact, "quotaTruthy")?;
    Ok(match kind {
        "free" => true,
        "subscription" => {
            if !allow {
                false
            } else {
                match quota {
                    Some(q) => q,
                    None => {
                        return Err(
                            "subscription+allow 须有 quotaTruthy 事实".into()
                        )
                    }
                }
            }
        }
        "other" => false,
        _ => return Err(format!("fundingKind 未知: {kind}")),
    })
}

fn bindings(case: &J) -> Result<String, String> {
    let items = arr_field(case, "items")?;
    let mut picked: Vec<String> = Vec::new();
    for (i, fact) in items.iter().enumerate() {
        if funding_allowed(fact)? {
            picked.push(i.to_string());
        }
    }
    Ok(format!("indices:{}", picked.join(",")))
}

/// option_values 事实 -> values/empty。shape 非 ok 或任一 item
/// 非 string 或 hash 重复即 empty（oracle 逐项短路：首个非法
/// item 后薄壳停止提取，事实中必含该非法 item）。
fn option_values_verdict(fact: &J) -> Result<bool, String> {
    let shape = match fact.get("shape") {
        Some(J::Str(t)) => t.as_str(),
        _ => return Err("option fact 缺 shape".into()),
    };
    match shape {
        "not_dict" | "type_not_select" | "options_not_list" => {
            return Ok(false)
        }
        "ok" => {}
        _ => return Err(format!("option shape 未知: {shape}")),
    }
    let items = arr_field(fact, "items")?;
    let mut hashes: Vec<&str> = Vec::new();
    for item in items {
        if !bool_field(item, "string")? {
            return Ok(false);
        }
        let hash = match item.get("hash") {
            Some(J::Str(t)) => t.as_str(),
            _ => return Err("option item 缺 hash".into()),
        };
        if hashes.contains(&hash) {
            return Ok(false);
        }
        hashes.push(hash);
    }
    Ok(true)
}

fn find_option(case: &J) -> Result<String, String> {
    if !bool_field(case, "isList")? {
        return Ok("none".into());
    }
    let items = arr_field(case, "items")?;
    let mut found: Option<usize> = None;
    for (i, item) in items.iter().enumerate() {
        // categoryMatch/idInIds=null 表示薄壳按 oracle 短路未
        // 访问（id 非 string 时不查 category；category 匹配
        // 时不查 ids 成员），候选判定不依赖未访问事实。
        let candidate = bool_field(item, "isDict")?
            && bool_field(item, "idString")?
            && (opt_bool_field(item, "categoryMatch")? == Some(true)
                || opt_bool_field(item, "idInIds")? == Some(true));
        if candidate {
            if found.is_some() {
                return Ok("none".into());
            }
            found = Some(i);
        }
    }
    Ok(match found {
        Some(i) => format!("index:{i}"),
        None => "none".into(),
    })
}

fn confirm(case: &J) -> Result<bool, String> {
    if !bool_field(case, "optionTruthy")? {
        return Ok(false);
    }
    // currentEquals=null 只许 option 非真值时（上已返回）；
    // 真值时薄壳必已访问 currentValue。
    match opt_bool_field(case, "currentEquals")? {
        Some(true) => {}
        Some(false) => return Ok(false),
        None => return Err("confirm 真值 option 缺 currentEquals".into()),
    }
    let values = match case.get("values") {
        Some(v @ J::Obj(_)) => v,
        _ => return Err("confirm 缺 values 事实".into()),
    };
    if !option_values_verdict(values)? {
        return Ok(false);
    }
    let value_hash = match case.get("valueHash") {
        Some(J::Str(t)) => Some(t.as_str()),
        Some(J::Null) => None,
        _ => return Err("confirm 缺 valueHash".into()),
    };
    let Some(value_hash) = value_hash else {
        return Ok(false);
    };
    let items = arr_field(values, "items")?;
    for item in items {
        if let Some(J::Str(t)) = item.get("hash") {
            if t == value_hash {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    let value = match kind {
        "funding" => {
            if funding_allowed(case)? {
                "true".into()
            } else {
                "false".into()
            }
        }
        "bindings" => bindings(case)?,
        "option_values" => {
            if option_values_verdict(case)? {
                "values".into()
            } else {
                "empty".into()
            }
        }
        "find_option" => find_option(case)?,
        "confirm" => {
            if confirm(case)? {
                "true".into()
            } else {
                "false".into()
            }
        }
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn model_resources_check_stdin_cli() -> ExitCode {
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
