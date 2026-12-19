// resource_config.rs —— resource_config 路由/池纯判定自 Python 迁入
// Rust 单判定（加速Rust14-A，工部施工；GLM 周额度 0% 明标降级零
// 调用，MiniMax+DeepSeek 真派证据见前端证据文件）。
// 范围：binding_problem / validate_routes / pool_config 三件判定，
// 唯一来源本文件 console-core resource-config-check --stdin。
// validate_routes/pool_config 内的 validate_bindings 复用 org.rs
// 同一判定函数在同一 spawn 内完成（不另 spawn org-check、不双重
// 判定造假等价；org-check 仍是 organization 公共名的单判定入口）。
// revision（sha256 canonical JSON）不迁：Python json.dumps 的浮点
// repr/大整数/非 str 键/Inf-NaN 字面/孤代理与 Rust 侧逐字等价
// 风险高，revision 是并发围栏哈希非判定，留 Python 单源明标。
// status 组装（observed/cooldown/route_states）不整迁：route_states
// 的 binding_problem 已走本核，observed 依赖 revision 与多次 now()
// 调用时序、cooldown 依赖文件 IO 异常分类，剩余状态优先组装留
// Python 明标；change/read_locked/snapshot 的 IO/锁/atomic 留
// Python。Python 薄壳（backend/orca/resource_config.py）只提取
// 事实：index 只送 platform/models/effortOrder/adapter 判定字段，
// 额外字段（quotaPool/funding/capabilities 等）过滤不入 stdin，
// 原判定留 _*_python 作 oracle/回滚（RESOURCE_CONFIG_RUST_CHECK=0
// 纯 Python 降级非等价明标）；二进制缺失/超时/畸形/假 ok 护栏
// 拒绝时 binding_problem 返回 check_unavailable 问题串、
// validate_routes/pool_config 抛 ValueError unavailable，
// fail-closed 不回落造绿；子进程 env 仅 PATH 由 Python 侧守，
// stdin 无 secret（sourceId/platform/model/effort 为 opaque 判定
// 字段）。enc 编码与 Python 语义原语复用 org.rs（保类型
// __pnum/__tuple/__set/__dict、跨类型相等、不可哈希/不可迭代/
// 子串成员文案逐字）。求值序逐条对齐原实现：index.get 属性先于
// binding["sourceId"]、source["platform"] 先于 binding["platform"]、
// source["models"].get 属性先于 binding["model"]、effortOrder 先于
// min/maxEffort、adapter 只在 bounds 通过后读取、pool_config
// isinstance 短路后才查键集、键集不符不读 maxConcurrent。
// 编码残余同 org 核：__other_type 值不保真（bytes 下标文案按
// 类型名特判、其余生成器等非 JSON 域不受影响）、子类与基类不可
// 区分（pool maxConcurrent 的 type is int 对 int 子类、isinstance
// dict 子类）、孤立代理不可往返（编码层 fail-closed）、nan 同一
// 对象恒等捷径（x in [x]/dict nan 键）enc 后不保真。

use crate::guard_evidence::cmp_bigint;
use crate::org::{
    contains, decode, dict_get, hashable, py_eq, truthy, type_err, type_name, validate_bindings,
    value_err, Exc, V,
};
use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
use std::process::ExitCode;

/// Python `v[key]`（key 为 str 字面量）：dict 缺键 KeyError（msg 为
/// str(KeyError) 口径 `'key'`，Python 薄壳还原键名免双重引号）；
/// list/tuple/str/bytes 下标类型错文案逐字；其余不可下标。
fn subscript<'a>(v: &'a V, key: &str) -> Result<&'a V, Exc> {
    match v {
        V::Dict(_) => dict_get(v, key).ok_or_else(|| Exc {
            ty: "KeyError",
            msg: format!("'{key}'"),
        }),
        V::Arr(_) => Err(type_err(
            "list indices must be integers or slices, not str".into(),
        )),
        V::Tuple(_) => Err(type_err(
            "tuple indices must be integers or slices, not str".into(),
        )),
        V::Str(_) => Err(type_err(
            "string indices must be integers, not 'str'".into(),
        )),
        V::Other(name) if name == "bytes" || name == "bytearray" => Err(type_err(format!(
            "{} indices must be integers or slices, not str",
            if name == "bytes" { "byte" } else { "bytearray" }
        ))),
        other => Err(type_err(format!(
            "'{}' object is not subscriptable",
            type_name(other)
        ))),
    }
}

/// Python `d.get(key)`：调用方已确认 d 为 dict（属性求值序由调用
/// 方先行检查）；key 不可哈希抛 TypeError 逐字，跨类型相等查键
/// （True==1==1.0 同原实现），缺失返回 None（Python None）。
fn dict_get_value<'a>(d: &'a V, key: &V) -> Result<Option<&'a V>, Exc> {
    hashable(key)?;
    match d {
        V::Dict(pairs) => Ok(pairs
            .iter()
            .find(|(k, _)| py_eq(k, key))
            .map(|(_, val)| val)),
        // 外审修复5: 调用方已确认 dict; 万一到达按 Python .get 属性错 fail-closed
        other => Err(Exc {
            ty: "AttributeError",
            msg: format!("'{}' object has no attribute 'get'", type_name(other)),
        }),
    }
}

/// Python `order.index(item)`：list/tuple 首个 py_eq 位置；str 子串
/// 码点位置（contains 已保证 item 为 str 且命中）；dict/set/
/// frozenset 无 index 属性 AttributeError 逐字。其余类型 contains
/// 已先抛不可迭代，此处不可达，仍按 AttributeError 收敛。
fn index_of(order: &V, item: &V) -> Result<usize, Exc> {
    match order {
        V::Arr(items) | V::Tuple(items) => Ok(items
            .iter()
            .position(|x| py_eq(x, item))
            .unwrap_or(usize::MAX)),
        V::Str(hay) => match item {
            V::Str(needle) => Ok(hay
                .find(needle.as_str())
                .map(|byte| hay[..byte].chars().count())
                .unwrap_or(usize::MAX)),
            other => Err(type_err(format!(
                "'in <string>' requires string as left operand, not {}",
                type_name(other)
            ))),
        },
        other => Err(Exc {
            ty: "AttributeError",
            msg: format!("'{}' object has no attribute 'index'", type_name(other)),
        }),
    }
}

fn binding_problem(binding: &V, index: &V) -> Result<Option<&'static str>, Exc> {
    // index.get 属性求值先于 binding["sourceId"]（原实现求值序）
    if !matches!(index, V::Dict(_)) {
        return Err(Exc {
            ty: "AttributeError",
            msg: format!("'{}' object has no attribute 'get'", type_name(index)),
        });
    }
    let source_id = subscript(binding, "sourceId")?;
    let source = dict_get_value(index, source_id)?;
    let Some(source) = source.filter(|v| truthy(v)) else {
        return Ok(Some("source_missing_or_changed"));
    };
    // source["platform"] 先于 binding["platform"]
    let source_platform = subscript(source, "platform")?;
    let binding_platform = subscript(binding, "platform")?;
    if !py_eq(source_platform, binding_platform) {
        return Ok(Some("source_missing_or_changed"));
    }
    // source["models"] 与 .get 属性先于 binding["model"]
    let models = subscript(source, "models")?;
    if !matches!(models, V::Dict(_)) {
        return Err(Exc {
            ty: "AttributeError",
            msg: format!("'{}' object has no attribute 'get'", type_name(models)),
        });
    }
    let model_id = subscript(binding, "model")?;
    let model = dict_get_value(models, model_id)?;
    let Some(model) = model.filter(|v| !matches!(v, V::Null)) else {
        return Ok(Some("model_not_authorized"));
    };
    let order = subscript(model, "effortOrder")?;
    let lo = subscript(binding, "minEffort")?;
    let hi = subscript(binding, "maxEffort")?;
    if !contains(order, lo)? || !contains(order, hi)? || index_of(order, lo)? > index_of(order, hi)? {
        return Ok(Some("invalid_effort_bounds"));
    }
    // Standing ruling: Antigravity thinking tier must not exceed high.
    // effortOrder still lists every native level (bind verifies set
    // equality with the ACP options); the cap lives on the binding.
    let adapter = subscript(source, "adapter")?;
    if py_eq(adapter, &V::Str("agy".into()))
        && (!contains(order, &V::Str("high".into()))?
            || index_of(order, hi)? > index_of(order, &V::Str("high".into()))?)
    {
        return Ok(Some("agy_effort_above_high"));
    }
    Ok(None)
}

fn validate_routes(bindings: &V, index: &V) -> Result<(), Exc> {
    validate_bindings(bindings)?;
    // 外审修复5: validate_bindings 已保证 list; 万一到达按其同一 ValueError fail-closed
    let V::Arr(items) = bindings else {
        return Err(value_err("bindings must be a list"));
    };
    for binding in items {
        if let Some(problem) = binding_problem(binding, index)? {
            return Err(value_err(problem));
        }
    }
    Ok(())
}

fn pool_config(raw: &V) -> Result<(), Exc> {
    let invalid = || value_err("invalid agent pool configuration");
    // isinstance 短路：非 dict 不查键集；键集不符不读 maxConcurrent
    let V::Dict(pairs) = raw else {
        return Err(invalid());
    };
    let keys_ok = pairs.len() == 2
        && dict_get(raw, "maxConcurrent").is_some()
        && dict_get(raw, "bindings").is_some();
    if !keys_ok {
        return Err(invalid());
    }
    let max = dict_get(raw, "maxConcurrent").unwrap_or(&V::Null);
    // type(max) is int：bool/float 不算（enc 已区分），大整数保 repr
    let V::Int(repr) = max else {
        return Err(invalid());
    };
    if cmp_bigint(repr, "0") == Ordering::Less || cmp_bigint(repr, "50") == Ordering::Greater {
        return Err(invalid());
    }
    validate_bindings(dict_get(raw, "bindings").unwrap_or(&V::Null))
}

// ---- check 分发 + stdin CLI ----
// 协议（同 org-check）：stdin {"cases":[...]} ->
// stdout {"ok":true,"results":[...]} 等长；result
// {"status":"ok","value":null|problem|true} |
// {"status":"error","errorType":t,"error":m}；kind:
// binding_problem(binding,index)/validate_routes(bindings,index)/
// pool_config(raw)。结构畸形 exit 2。
pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    let field = |name: &str| -> Result<V, String> {
        match case.get(name) {
            Some(v) => decode(v, 0),
            None => Err(format!("case 缺字段 {name}")),
        }
    };
    let result: Result<J, Exc> = match kind {
        "binding_problem" => binding_problem(&field("binding")?, &field("index")?)
            .map(|p| p.map_or(J::Null, s)),
        "validate_routes" => {
            validate_routes(&field("bindings")?, &field("index")?).map(|()| J::Bool(true))
        }
        "pool_config" => pool_config(&field("raw")?).map(|()| J::Bool(true)),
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

pub fn resource_config_check_stdin_cli() -> ExitCode {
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
    fn binding() -> V {
        V::Dict(vec![
            (t("sourceId"), t("one")),
            (t("platform"), t("OpenCode")),
            (t("model"), t("example")),
            (t("minEffort"), t("low")),
            (t("maxEffort"), t("high")),
        ])
    }
    fn index(adapter: &str, order: Vec<V>) -> V {
        V::Dict(vec![(
            t("one"),
            V::Dict(vec![
                (t("platform"), t("OpenCode")),
                (t("adapter"), t(adapter)),
                (
                    t("models"),
                    V::Dict(vec![(
                        t("example"),
                        V::Dict(vec![(t("effortOrder"), V::Arr(order))]),
                    )]),
                ),
            ]),
        )])
    }
    fn order() -> Vec<V> {
        vec![t("low"), t("medium"), t("high"), t("max")]
    }

    #[test]
    fn binding_problem_categories() {
        assert_eq!(binding_problem(&binding(), &index("opencode", order())).unwrap(), None);
        // agy hi=max 超 high；hi=high 放行；order 无 high 亦拦
        let mut pairs = match binding() {
            V::Dict(p) => p,
            _ => unreachable!(),
        };
        for (k, v) in pairs.iter_mut() {
            if matches!(k, V::Str(x) if x == "maxEffort") {
                *v = t("max");
            }
        }
        let hi_max = V::Dict(pairs);
        assert_eq!(
            binding_problem(&hi_max, &index("agy", order())).unwrap(),
            Some("agy_effort_above_high")
        );
        assert_eq!(binding_problem(&hi_max, &index("opencode", order())).unwrap(), None);
        assert_eq!(
            binding_problem(&binding(), &index("agy", vec![t("low"), t("high")])).unwrap(),
            None
        );
        assert_eq!(
            binding_problem(&binding(), &index("agy", vec![t("low"), t("max")])).unwrap(),
            Some("invalid_effort_bounds") // hi=high 不在 order 先于 agy cap
        );
        assert_eq!(
            binding_problem(&binding(), &V::Dict(vec![])).unwrap(),
            Some("source_missing_or_changed")
        );
        // index 非 dict 属性先于 binding 缺键
        let e = binding_problem(&V::Dict(vec![]), &V::Arr(vec![])).unwrap_err();
        assert_eq!(e.ty, "AttributeError");
        assert_eq!(e.msg, "'list' object has no attribute 'get'");
        // order 为 set：contains 过后 index 属性错逐字
        let set_order = index("opencode", vec![]);
        let V::Dict(mut outer) = set_order else { unreachable!() };
        let V::Dict(source) = &mut outer[0].1 else { unreachable!() };
        for (k, v) in source.iter_mut() {
            if matches!(k, V::Str(x) if x == "models") {
                *v = V::Dict(vec![(
                    t("example"),
                    V::Dict(vec![(t("effortOrder"), V::Set(vec![t("low"), t("high")]))]),
                )]);
            }
        }
        let e = binding_problem(&binding(), &V::Dict(outer)).unwrap_err();
        assert_eq!(e.msg, "'set' object has no attribute 'index'");
    }

    #[test]
    fn validate_routes_and_pool() {
        let bindings = V::Arr(vec![binding()]);
        assert!(validate_routes(&bindings, &index("opencode", order())).is_ok());
        // validate 先于 route problem：重复 binding 先抛 duplicate
        let dup = V::Arr(vec![binding(), binding()]);
        assert_eq!(
            validate_routes(&dup, &V::Dict(vec![])).unwrap_err().msg,
            "duplicate model route"
        );
        assert_eq!(
            validate_routes(&bindings, &V::Dict(vec![])).unwrap_err().msg,
            "source_missing_or_changed"
        );
        let pool = |max: V| {
            V::Dict(vec![(t("maxConcurrent"), max), (t("bindings"), V::Arr(vec![]))])
        };
        assert!(pool_config(&pool(V::Int("50".into()))).is_ok());
        assert!(pool_config(&pool(V::Int("0".into()))).is_ok());
        for bad in [V::Int("51".into()), V::Int("-1".into()), V::Bool(true), V::Float(50.0)] {
            assert_eq!(
                pool_config(&pool(bad)).unwrap_err().msg,
                "invalid agent pool configuration"
            );
        }
        assert!(pool_config(&V::Arr(vec![])).is_err());
    }
}
