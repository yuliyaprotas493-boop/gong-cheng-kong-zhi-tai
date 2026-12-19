// goal_replan.rs —— goal_replan_policy.due 判定核自 Python 迁入
// Rust 单判定（加速Rust15-A，工部施工；GLM 周额度 0% 明标降级零
// 调用，MiniMax+DeepSeek 真派证据见前端证据文件）。
// 范围：due() 全部判定（limit/state/expires/dispatch、digest 比对、
// records fence、逐 child 字段比对与分类、cancelled/queued 非空与
// decision、DAG 传递阻塞）唯一来源本文件 console-core
// goal-replan-check --stdin 的分阶段 stage 判定。due 含回调
// （ancestry/digest/attention/accepted/decision_pending，可能抛、
// 短路顺序敏感），回调本身留 Python 薄壳在 stage 之间按 oracle
// 顺序惰性调用：早期 False 时后续回调不被调用、回调异常原样
// 传播；薄壳只提取事实（额外字段过滤不入 stdin、instructions
// 正文不入 stdin 只送 digest 结果），条件访问以 deferred exception
// 事实（excId+type+msg）送入，本核在对应短路点重抛（薄壳按
// excId 还原原异常对象）。原判定留 _due_python 作 oracle/回滚
// （GOAL_REPLAN_RUST_CHECK=0 纯 Python 降级非等价明标）；二进制
// 缺失/超时/畸形/假 ok 护栏拒绝时 due 返回 False 并记
// LAST_RUST_ERROR，fail-closed 不回落造绿（不触发 replan 提议
// 为安全方向）。spawn 口径：head/digest/fence/final 各 1 次 +
// 逐 child compare/classify 各 1 次，早期 False 更少；不双判定
// （薄壳护栏只查必假/必抛/必 proceed 廉价类别，语义级假 verdict
// 属二进制信任边界明标）。子进程 env 仅 PATH 由 Python 侧守。
// enc 编码与 Python 语义原语复用 org.rs（保类型
// __pnum/__tuple/__set/__dict、跨类型相等、不可哈希文案逐字）；
// >= 比较语义（数值/字符串/列表元组字典序/set 超集/nan 不序/
// 不可比 TypeError 文案）在本文件 py_ge 对齐 Python。
// 编码残余同 org 核：__other_type 值不保真（相等恒 False、真值
// 恒 True、比较恒 TypeError；生成器/bytes 等非 JSON 域）、子类
// 与基类不可区分（limit 的 type is int 对 int 子类）、孤立代理
// 不可往返（编码层 fail-closed）、nan 同一对象恒等捷径不保真；
// 生产输入为 JSON 域。children 为一次性迭代器时 final 遍历按
// oracle 语义为空（薄壳以 list(children) 二次迭代事实送入）；
// 自定义可重迭代对象每轮遍历差异不保真。

use crate::guard_evidence::{cmp_bigint, cmp_int_float};
use crate::org::{decode, hashable, py_eq, truthy, type_err, type_name, Exc, V};
use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
use std::process::ExitCode;

// 与 Python goal_replan_policy.REASON 逐字同源；改一处须两处同改
// 并重跑 scripts/matrix-goal-replan.py 全量。
const REASON: &str = "Verified unattempted cancelled dependency blocks the remaining goal steps; propose a replacement plan without reactivating cancelled work.";

// ---- deferred exception 事实 ----
// fact 形：{"v": enc(value)} | {"excId": n, "excType": t, "excMsg": m}
enum Fact {
    Value(V),
    Exc { id: Option<i64>, ty: String, msg: String },
}

// stage 语义异常：org Exc 转换或 deferred exception 原样重抛
// （exc_id 供 Python 薄壳还原原异常对象）。
struct SErr {
    ty: String,
    msg: String,
    exc_id: Option<i64>,
}
impl From<Exc> for SErr {
    fn from(e: Exc) -> Self {
        SErr { ty: e.ty.to_string(), msg: e.msg, exc_id: None }
    }
}

impl Fact {
    fn value(&self) -> Result<&V, SErr> {
        match self {
            Fact::Value(v) => Ok(v),
            Fact::Exc { id, ty, msg } => Err(SErr {
                ty: ty.clone(),
                msg: msg.clone(),
                exc_id: *id,
            }),
        }
    }
}

fn fact(case: &J, name: &str) -> Result<Fact, String> {
    let f = case
        .get(name)
        .ok_or_else(|| format!("case 缺字段 {name}"))?;
    if let Some(v) = f.get("v") {
        return Ok(Fact::Value(decode(v, 0)?));
    }
    match (f.get("excType"), f.get("excMsg")) {
        (Some(J::Str(t)), Some(J::Str(m))) => Ok(Fact::Exc {
            id: match f.get("excId") {
                Some(J::Num(n)) => Some(*n as i64),
                _ => None,
            },
            ty: t.clone(),
            msg: m.clone(),
        }),
        _ => Err(format!("fact {name} 须为 v 或 excType/excMsg")),
    }
}

fn value_list(case: &J, name: &str) -> Result<Vec<V>, String> {
    match case.get(name) {
        Some(J::Arr(items)) => items.iter().map(|x| decode(x, 0)).collect(),
        _ => Err(format!("case 字段 {name} 须为数组")),
    }
}

// ---- Python >= 语义 ----
fn num_cmp(a: &V, b: &V) -> Option<Option<Ordering>> {
    // 外层 None = 非数值对；内层 None = nan 不序
    let a_num = matches!(a, V::Bool(_) | V::Int(_) | V::Float(_));
    let b_num = matches!(b, V::Bool(_) | V::Int(_) | V::Float(_));
    if !(a_num && b_num) {
        return None;
    }
    let repr = |v: &V| match v {
        V::Bool(x) => Some(if *x { "1".to_string() } else { "0".to_string() }),
        V::Int(r) => Some(r.clone()),
        _ => None,
    };
    Some(match (repr(a), repr(b)) {
        (Some(x), Some(y)) => Some(cmp_bigint(&x, &y)),
        (Some(x), None) => match b {
            V::Float(f) => cmp_int_float(&x, *f),
            _ => None,
        },
        // cmp_int_float 为 int cmp float，此分支 a 为 float 须反序
        (None, Some(y)) => match a {
            V::Float(f) => cmp_int_float(&y, *f).map(|o| o.reverse()),
            _ => None,
        },
        (None, None) => match (a, b) {
            (V::Float(x), V::Float(y)) => x.partial_cmp(y),
            _ => None,
        },
    })
}

/// Python `a >= b`：数值跨类型、str 字典序、list/tuple 逐元素
/// 字典序（元素不可比抛内层 TypeError，op 文案随外层 >=）、
/// set/frozenset 超集；其余不可比抛 TypeError 逐字；nan 恒假。
pub(crate) fn py_ge(a: &V, b: &V) -> Result<bool, Exc> {
    if let Some(cmp) = num_cmp(a, b) {
        return Ok(matches!(cmp, Some(Ordering::Greater | Ordering::Equal)));
    }
    match (a, b) {
        (V::Str(x), V::Str(y)) => Ok(x >= y),
        (V::Arr(x), V::Arr(y)) | (V::Tuple(x), V::Tuple(y)) => {
            for (p, q) in x.iter().zip(y.iter()) {
                if !py_eq(p, q) {
                    return py_ge(p, q).map(|ge| ge && !py_eq(p, q));
                }
            }
            Ok(x.len() >= y.len())
        }
        (V::Set(x) | V::Frozenset(x), V::Set(y) | V::Frozenset(y)) => {
            Ok(y.iter().all(|q| x.iter().any(|p| py_eq(p, q))))
        }
        _ => Err(type_err(format!(
            "'>=' not supported between instances of '{}' and '{}'",
            type_name(a),
            type_name(b)
        ))),
    }
}

fn iterate(v: &V) -> Result<Vec<V>, Exc> {
    match v {
        V::Arr(items) | V::Tuple(items) | V::Set(items) | V::Frozenset(items) => {
            Ok(items.clone())
        }
        V::Str(t) => Ok(t.chars().map(|c| V::Str(c.to_string())).collect()),
        V::Dict(pairs) => Ok(pairs.iter().map(|(k, _)| k.clone()).collect()),
        other => Err(type_err(format!(
            "'{}' object is not iterable",
            type_name(other)
        ))),
    }
}

fn verdict(v: &str) -> J {
    s(v)
}

// ---- stage 判定 ----
fn stage_head(case: &J) -> Result<J, SErr> {
    // limit 先行：type is int（bool/Float 不算）且 1..3
    let limit = fact(case, "limit").map_err(malformed_exc)?;
    let limit_ok = match limit.value()? {
        V::Int(repr) => {
            cmp_bigint(repr, "1") != Ordering::Less
                && cmp_bigint(repr, "3") != Ordering::Greater
        }
        _ => false,
    };
    if !limit_ok {
        return Ok(verdict("false"));
    }
    let state = fact(case, "rootState").map_err(malformed_exc)?;
    let state = state.value()?;
    if !py_eq(state, &V::Str("queued".into())) && !py_eq(state, &V::Str("waiting".into())) {
        return Ok(verdict("false"));
    }
    let now = fact(case, "now").map_err(malformed_exc)?;
    let now = now.value()?;
    let expires = fact(case, "expiresAt").map_err(malformed_exc)?;
    if py_ge(now, expires.value()?)? {
        return Ok(verdict("false"));
    }
    let dispatch = fact(case, "dispatchCount").map_err(malformed_exc)?;
    let dispatch = dispatch.value()?;
    let max = fact(case, "maxDispatches").map_err(malformed_exc)?;
    if py_ge(dispatch, max.value()?)? {
        return Ok(verdict("false"));
    }
    Ok(verdict("proceed"))
}

fn stage_digest(case: &J) -> Result<J, SErr> {
    let digest = fact(case, "digest").map_err(malformed_exc)?;
    let digest = digest.value()?;
    let brief = fact(case, "briefDigest").map_err(malformed_exc)?;
    if !py_eq(digest, brief.value()?) {
        return Ok(verdict("false"));
    }
    Ok(verdict("proceed"))
}

fn stage_fence(case: &J) -> Result<J, SErr> {
    let pending = fact(case, "pending").map_err(malformed_exc)?;
    let pending = truthy(pending.value()?);
    let limit = fact(case, "limit").map_err(malformed_exc)?;
    let limit = match limit.value()? {
        V::Int(repr) => repr.clone(),
        // head 已保证 limit 合法；直连畸形 case 按 used 比较收敛
        _ => "0".to_string(),
    };
    let root_id = fact(case, "rootId").map_err(malformed_exc)?;
    let root_id = root_id.value()?.clone();
    let goal_ids = value_list(case, "goalIds").map_err(malformed_exc)?;
    let used = goal_ids.iter().filter(|g| py_eq(g, &root_id)).count();
    let used_repr = used.to_string();
    let key = fact(case, "key").map_err(malformed_exc)?;
    let key = key.value()?.clone();
    let record_keys = value_list(case, "recordKeys").map_err(malformed_exc)?;
    let key_in = record_keys.iter().any(|k| py_eq(k, &key));
    if pending {
        if !key_in || cmp_bigint(&used_repr, &limit) == Ordering::Greater {
            return Ok(verdict("false"));
        }
        let reason = fact(case, "reason").map_err(malformed_exc)?;
        if !py_eq(reason.value()?, &V::Str(REASON.into())) {
            return Ok(verdict("false"));
        }
    } else if key_in || cmp_bigint(&used_repr, &limit) != Ordering::Less {
        return Ok(verdict("false"));
    }
    Ok(verdict("proceed"))
}

fn stage_child_compare(case: &J) -> Result<J, SErr> {
    // oracle OR 链逐项短路：左事实 exc 先于右事实 exc 先于不等
    let pairs: [(&str, &str); 9] = [
        ("idsStepKey", "tid"),
        ("taskRoot", "rootId"),
        ("taskParent", "rootId"),
        ("taskOwner", "planSeat"),
        ("taskInstruction", "planInstruction"),
        ("stepGoalVersion", "goalVersion"),
        ("stepAction", "planAction"),
        ("stepEffort", "planEffort"),
        ("stepDependencyIds", "planDependencyIds"),
    ];
    for (left, right) in pairs {
        let l = fact(case, left).map_err(malformed_exc)?;
        let l = l.value()?.clone();
        let r = fact(case, right).map_err(malformed_exc)?;
        if !py_eq(&l, r.value()?) {
            return Ok(verdict("false"));
        }
    }
    Ok(verdict("need_attention"))
}

fn stage_child_classify(case: &J) -> Result<J, SErr> {
    let attention = fact(case, "attention").map_err(malformed_exc)?;
    if truthy(attention.value()?) {
        return Ok(verdict("false"));
    }
    let accepted = fact(case, "accepted").map_err(malformed_exc)?;
    if truthy(accepted.value()?) {
        return Ok(verdict("accepted"));
    }
    let state = fact(case, "state").map_err(malformed_exc)?;
    let state = state.value()?.clone();
    let queued = py_eq(&state, &V::Str("queued".into()));
    let cancelled = py_eq(&state, &V::Str("cancelled".into()));
    if !queued && !cancelled {
        return Ok(verdict("false"));
    }
    let text_exec = fact(case, "textExecution").map_err(malformed_exc)?;
    if truthy(text_exec.value()?) {
        return Ok(verdict("false"));
    }
    let history = fact(case, "textAttemptHistory").map_err(malformed_exc)?;
    if truthy(history.value()?) {
        return Ok(verdict("false"));
    }
    Ok(verdict(if cancelled { "cancelled" } else { "queued" }))
}

fn stage_final(case: &J) -> Result<J, SErr> {
    let cancelled = value_list(case, "cancelled").map_err(malformed_exc)?;
    let queued = value_list(case, "queued").map_err(malformed_exc)?;
    if cancelled.is_empty() || queued.is_empty() {
        return Ok(verdict("false"));
    }
    let decision = fact(case, "decisionPending").map_err(malformed_exc)?;
    if truthy(decision.value()?) {
        return Ok(verdict("false"));
    }
    // DAG 传递阻塞：blocked 初值 cancelled，逐轮吸收依赖已阻塞者
    let children = match case.get("children") {
        Some(J::Arr(items)) => items.clone(),
        _ => return Err(malformed_exc("case 字段 children 须为数组".into())),
    };
    let mut blocked: Vec<V> = Vec::new();
    for id in &cancelled {
        if !blocked.iter().any(|b| py_eq(b, id)) {
            blocked.push(id.clone());
        }
    }
    loop {
        let mut new: Vec<V> = Vec::new();
        for child in &children {
            let id = fact(child, "id").map_err(malformed_exc)?;
            let id = id.value()?.clone();
            // t["id"] in queued：set 成员先查可哈希
            hashable(&id)?;
            if !queued.iter().any(|q| py_eq(q, &id)) {
                continue;
            }
            let deps = fact(child, "dependencyIds").map_err(malformed_exc)?;
            let deps = iterate(deps.value()?)?;
            // blocked.intersection(deps)：逐元素查可哈希
            let mut hit = false;
            for dep in &deps {
                hashable(dep)?;
                if blocked.iter().any(|b| py_eq(b, dep)) {
                    hit = true;
                }
            }
            if hit && !new.iter().any(|n| py_eq(n, &id)) {
                new.push(id);
            }
        }
        if new.iter().all(|n| blocked.iter().any(|b| py_eq(b, n))) {
            break;
        }
        for id in new {
            if !blocked.iter().any(|b| py_eq(b, &id)) {
                blocked.push(id);
            }
        }
    }
    let all_blocked = queued.iter().all(|q| blocked.iter().any(|b| py_eq(b, q)));
    Ok(verdict(if all_blocked { "true" } else { "false" }))
}

// 结构畸形（缺字段/编码坏）不走语义 Exc 通道：以特殊 ty 标记，
// check_case 转 Err 使 CLI exit 2。
fn malformed_exc(msg: String) -> SErr {
    SErr { ty: "__malformed__".into(), msg, exc_id: None }
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    if kind != "due_stage" {
        return Err(format!("未知 kind: {kind}"));
    }
    let stage = match case.get("stage") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.stage 须为字符串".into()),
    };
    let result = match stage {
        "head" => stage_head(case),
        "digest" => stage_digest(case),
        "fence" => stage_fence(case),
        "child_compare" => stage_child_compare(case),
        "child_classify" => stage_child_classify(case),
        "final" => stage_final(case),
        _ => return Err(format!("未知 stage: {stage}")),
    };
    Ok(match result {
        Ok(value) => obj(vec![("status", s("ok")), ("value", value)]),
        Err(e) if e.ty == "__malformed__" => return Err(e.msg),
        Err(e) => {
            let mut pairs = vec![
                ("status", s("error")),
                ("errorType", s(&e.ty)),
                ("error", s(&e.msg)),
            ];
            if let Some(id) = e.exc_id {
                pairs.push(("excId", J::Num(id as f64)));
            }
            obj(pairs)
        }
    })
}

pub fn goal_replan_check_stdin_cli() -> ExitCode {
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

#[cfg(test)]
mod tests {
    use super::*;

    fn t(x: &str) -> V {
        V::Str(x.into())
    }
    fn i(n: i64) -> V {
        V::Int(n.to_string())
    }

    #[test]
    fn py_ge_categories() {
        assert!(py_ge(&i(2), &V::Float(1.5)).unwrap());
        assert!(!py_ge(&V::Float(f64::NAN), &i(0)).unwrap());
        assert!(py_ge(&t("b"), &t("a")).unwrap());
        assert!(py_ge(&V::Arr(vec![i(1), i(2)]), &V::Arr(vec![i(1)])).unwrap());
        assert!(py_ge(&V::Set(vec![i(1), i(2)]), &V::Frozenset(vec![i(1)])).unwrap());
        assert_eq!(
            py_ge(&i(1), &t("a")).unwrap_err().msg,
            "'>=' not supported between instances of 'int' and 'str'"
        );
        assert_eq!(
            py_ge(&V::Tuple(vec![i(1)]), &V::Arr(vec![i(1)])).unwrap_err().msg,
            "'>=' not supported between instances of 'tuple' and 'list'"
        );
        assert_eq!(
            py_ge(&V::Arr(vec![i(1)]), &V::Arr(vec![t("a")])).unwrap_err().msg,
            "'>=' not supported between instances of 'int' and 'str'"
        );
        assert!(py_ge(&V::Bool(true), &i(1)).unwrap());
    }

    #[test]
    fn stage_head_limit_bool_rejected() {
        let case = obj(vec![
            ("kind", s("due_stage")),
            ("stage", s("head")),
            ("limit", obj(vec![("v", J::Bool(true))])),
        ]);
        // limit 非 int 先行 False，不读其余事实
        let r = check_case(&case).unwrap();
        assert_eq!(r.get("value"), Some(&s("false")));
    }
}
