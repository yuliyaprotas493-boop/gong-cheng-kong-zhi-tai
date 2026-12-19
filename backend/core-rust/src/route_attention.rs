// route_attention.rs —— channel_tasks route/attention 判定核迁 Rust
// 单判定（加速Rust7，工部施工；GLM 周额度耗尽明标降级不调用）。
// 范围：_check_member_name / route（领先 @mention 路由）/
// _require_member / attention_queue 排序 / attention_counts 计数 /
// _open_attention_for 过滤 / add_attention 守卫 / dismiss/answer/
// decide/takeover 守卫（含 _require_open、不可忽略、部分批准禁止）/
// _raise_failed_attention 去重（skip/raise，加速Rust8）/
// _wake_task_after_attention 唤醒选路（noop/touch_blocked/queue/
// touch，加速Rust8）/ 分支操作 cancel/resume/reassign 内 attention
// 检查与选关判定（branch_cancel/branch_resume/branch_reassign 全量
// plan，加速Rust9：根终态守卫、branch BFS、resume approval/question
// 拒、reassign goal 守卫+成员判定、逐节点 transition 合法性与
// open 条目选关、cancel 父唤醒选路，Rust 按原短路顺序模拟状态
// 演化后一次返回 plan，Python 按原顺序 apply transition/close/
// touch/owner/save）/ complete/fail/finalize_text 路径
// _after_child_terminal 父唤醒选路（after_child_terminal 全量
// plan，加速Rust10：是否唤醒父/唤醒哪个父一次返回 wakeParent
// 下标或 null，active/siblings/failed/decision 短路逐字模拟，
// apply transition 留 Python），
// 判定唯一来源本文件 console-core route-attention-check --stdin。
// Python 薄壳（backend/channels/channel_tasks.py）只提取事实：字段
// （present/value 保类型 enc/text/repr 事实）、attention 条目字段、
// items 转换与 task/channel 查找结果（含首错按原类型/文案捕获），
// Rust 按原短路顺序决定何时抛出。IO/落盘/关闭条目/新建条目/迁移与
// touch 执行留 Python（唤醒与去重只迁选路判定；分支操作判定全量
// 预判 plan 后 apply，判定异常零变更——原边变更边检查的部分变更
// 语义明标改变，apply 期执行异常的部分变更与原顺序一致；分支环/
// 重复 id 使原 BFS 无限循环或爆炸时 plan 判定按上限拒绝
// StoreCorruptError，正常树不受影响）；
// 原判定留 _*_python 作回滚与矩阵 oracle。回滚
// ROUTE_ATTENTION_RUST_CHECK=0 纯 Python 降级非等价明标；二进制
// 缺失/超时/畸形 Python 侧 fail-closed（抛 ChannelTaskError
// unavailable 不落变更、不造绿计数/队列），子进程最小 env（仅
// PATH，密钥类键不继承），stdin/事实不传 secret。
// enc/语义对齐同 channel_task（复用其 pub(crate) 基础设施）：
// 跨类型相等、不可哈希、KeyError 键 enc 还原、领域文案逐字；
// Python str.strip/regex \s 空白集（含 \x1c-\x1f）逐字对齐。
// 已知编码残余（同前批）：__other_type 值不保真（set/frozenset 作
// members 容器成员判定拒绝方向 RuntimeError 明标、bytes 作
// KeyError 键不可还原、双 other 相等不成立）、子类与基类不可
// 区分、孤立代理不可往返、自定义 __eq__/__bool__/__str__/__repr__
// 副作用不复刻（text/repr 事实提取期求值）；生产输入为 JSON 域。
use crate::channel_task::{
    bool_of, decode, encode, eq_str, exc, field_of, key_err, key_err_str,
    parse_captured, parse_field, py_eq, py_truthy, str_of, subscript_err,
    unhashable_err, unhashable_type, Exc, Field, V, TRANSITIONS,
};
use crate::guard_evidence::{cmp_bigint, cmp_int_float};
use crate::{obj, parse, s, to_string, J};
use std::cmp::Ordering;
use std::process::ExitCode;

const ATTENTION_TYPES: &[&str] = &["failed", "question", "approval", "takeover", "reply"];
const ATTENTION_PRIORITY: &[(&str, i64)] = &[
    ("approval", 0), ("question", 1), ("failed", 2), ("takeover", 3), ("reply", 4),
];
const UNDISMISSABLE: &[&str] = &["approval", "question"];
const TERMINAL: &[&str] = &["completed", "cancelled"];
const ACTIVE: &[&str] = &["queued", "running", "waiting", "paused"];

// ---- Python 空白集（str.isspace / re \s，Python 3.12/Unicode 15）----
fn py_is_space(c: char) -> bool {
    matches!(c,
        '\u{9}'..='\u{d}' | '\u{1c}'..='\u{1f}' | ' ' | '\u{85}' | '\u{a0}'
        | '\u{1680}' | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}'
        | '\u{202f}' | '\u{205f}' | '\u{3000}')
}
fn py_strip(t: &str) -> &str {
    t.trim_matches(py_is_space)
}
fn py_lstrip(t: &str) -> &str {
    t.trim_start_matches(py_is_space)
}

// Python repr(str)：引号选择与转义（owner 为合法成员名时用）
fn py_repr_str(t: &str) -> String {
    let quote = if t.contains('\'') && !t.contains('"') { '"' } else { '\'' };
    let mut out = String::new();
    out.push(quote);
    for c in t.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => { out.push('\\'); out.push(c); }
            c if (c as u32) < 0x20 || (c as u32) == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c if !py_is_printable(c) => {
                let n = c as u32;
                if n < 0x100 { out.push_str(&format!("\\x{n:02x}")); }
                else if n < 0x10000 { out.push_str(&format!("\\u{n:04x}")); }
                else { out.push_str(&format!("\\U{n:08x}")); }
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}
fn py_is_printable(c: char) -> bool {
    // 近似 str.isprintable：空格可打印，其余分隔符/控制/格式不可打印
    if c == ' ' { return true; }
    if py_is_space(c) { return false; }
    !matches!(c,
        '\u{ad}' | '\u{600}'..='\u{605}' | '\u{61c}' | '\u{6dd}' | '\u{70f}'
        | '\u{890}'..='\u{891}' | '\u{8e2}' | '\u{180e}' | '\u{200b}'..='\u{200f}'
        | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{2064}' | '\u{2066}'..='\u{206f}'
        | '\u{feff}' | '\u{fff0}'..='\u{ffff}')
        && !c.is_control()
}

fn type_name(v: &V) -> String {
    match v {
        V::Null => "NoneType".into(),
        V::Bool(_) => "bool".into(),
        V::Int(_) => "int".into(),
        V::Float(_) => "float".into(),
        V::Str(_) => "str".into(),
        V::Arr(_) => "list".into(),
        V::Tuple(_) => "tuple".into(),
        V::Dict(_) => "dict".into(),
        V::Other(n) => n.clone(),
    }
}

// 字段 + repr 事实
struct FieldR {
    f: Field,
    repr: Option<String>,
    repr_error: Option<Exc>,
}
impl FieldR {
    fn repr(&self) -> Result<String, Exc> {
        if let Some(r) = &self.repr { return Ok(r.clone()); }
        if let Some(e) = &self.repr_error { return Err(e.clone()); }
        Err(exc("RuntimeError", "field repr fact missing".into()))
    }
}
fn parse_field_r(v: &J) -> Result<FieldR, String> {
    let f = parse_field(v)?;
    if !f.present {
        return Ok(FieldR { f, repr: None, repr_error: None });
    }
    let repr = match v.get("repr") {
        Some(J::Str(t)) => Some(t.clone()),
        Some(J::Null) | None => None,
        _ => return Err("field.repr 畸形".into()),
    };
    let repr_error = match v.get("reprError") {
        Some(J::Null) | None => None,
        Some(e) => Some(parse_captured(e)?),
    };
    if repr.is_none() && repr_error.is_none() {
        return Err("field present 时须有 repr 或 reprError".into());
    }
    Ok(FieldR { f, repr, repr_error })
}
fn field_r_of(case: &J, name: &str) -> Result<FieldR, String> {
    match case.get(name) {
        Some(v) => parse_field_r(v),
        None => Err(format!("case 缺字段 {name}")),
    }
}
fn opt_captured(case: &J, name: &str) -> Result<Option<Exc>, String> {
    match case.get(name) {
        Some(J::Null) | None => Ok(None),
        Some(v) => Ok(Some(parse_captured(v)?)),
    }
}

// 成员判定：needle in container（原 Python 语义）
fn contains(container: &V, needle: &V) -> Result<bool, Exc> {
    match container {
        V::Arr(items) | V::Tuple(items) => Ok(items.iter().any(|x| py_eq(x, needle))),
        V::Dict(pairs) => {
            if let Some(t) = unhashable_type(needle) {
                return Err(unhashable_err(t));
            }
            Ok(pairs.iter().any(|(k, _)| py_eq(k, needle)))
        }
        V::Str(hay) => match needle {
            V::Str(n) => Ok(hay.contains(n.as_str())),
            _ => Err(exc("TypeError", format!(
                "'in <string>' requires string as left operand, not {}",
                type_name(needle)))),
        },
        V::Other(n) if n == "bytes" || n == "bytearray" => Err(exc(
            "TypeError",
            format!("a bytes-like object is required, not '{}'", type_name(needle)))),
        V::Other(n) => Err(exc("RuntimeError", format!(
            "membership container type '{n}' not encodable (residual)"))),
        _ => Err(exc("TypeError", format!(
            "argument of type '{}' is not iterable", type_name(container)))),
    }
}

// value in frozenset({str...})：set 有特殊路径不抛不可哈希
fn in_frozenset_strs(value: &V, set: &[&str]) -> Result<bool, Exc> {
    if let Some(t) = unhashable_type(value) {
        if !matches!(value, V::Other(n) if n == "set") {
            return Err(unhashable_err(t));
        }
    }
    Ok(set.iter().any(|x| eq_str(value, x)))
}

// ---- attention 条目事实 ----
struct Item {
    is_dict: bool,
    type_name: String,
    identity: i64, // 分支 plan 同对象别名模拟用; 旧 kind 不发送为 -1
    state: Field,
    ty: Field,
    created: Field,
    id: Field,
    task_id: Field,
    items: Field,
}
fn parse_item(v: &J) -> Result<Item, String> {
    Ok(Item {
        is_dict: bool_of(v, "isDict")?,
        type_name: str_of(v, "typeName")?,
        identity: match v.get("identity") {
            Some(J::Num(n)) if n.fract() == 0.0 && *n >= 0.0 => *n as i64,
            Some(_) => return Err("item.identity 畸形".into()),
            None => -1,
        },
        state: field_of(v, "state")?,
        ty: field_of(v, "type")?,
        created: field_of(v, "created_at")?,
        id: field_of(v, "id")?,
        task_id: field_of(v, "task_id")?,
        items: field_of(v, "items")?,
    })
}
impl Item {
    fn field<'a>(&'a self, name: &str) -> Result<&'a Field, Exc> {
        if !self.is_dict {
            return Err(subscript_err(&self.type_name));
        }
        let f = match name {
            "state" => &self.state,
            "type" => &self.ty,
            "created_at" => &self.created,
            "id" => &self.id,
            "task_id" => &self.task_id,
            "items" => &self.items,
            // 外审修复5: 内部调用方只传已知字段; 未知字段按缺键 fail-closed, 不 panic
            _ => return Err(key_err_str(name)),
        };
        if !f.present {
            return Err(key_err_str(name));
        }
        Ok(f)
    }
}
// 容器事实：containerError 捕获优先（原 .values() 求值首错）
fn parse_items(case: &J) -> Result<Result<Vec<Item>, Exc>, String> {
    if let Some(e) = opt_captured(case, "containerError")? {
        // 仍须校验 items 结构畸形不造绿
        match case.get("items") {
            Some(J::Arr(_)) => {}
            _ => return Err("items 须为数组".into()),
        }
        return Ok(Err(e));
    }
    match case.get("items") {
        Some(J::Arr(arr)) => Ok(Ok(arr.iter().map(parse_item).collect::<Result<Vec<_>, _>>()?)),
        _ => Err("items 须为数组".into()),
    }
}
fn item_of(case: &J) -> Result<Item, String> {
    match case.get("item") {
        Some(v) => parse_item(v),
        None => Err("case 缺 item".into()),
    }
}

fn require_open(item: &Item) -> Result<(), Exc> {
    let state = item.field("state")?;
    if !eq_str(&state.value, "open") {
        let id = item.field("id")?;
        return Err(exc("InvalidTransitionError", format!(
            "attention {} is already {}", id.text()?, state.text()?)));
    }
    Ok(())
}

// ---- 各判定 ----
fn judge_member_name(name: &FieldR) -> Result<String, Exc> {
    if let V::Str(t) = &name.f.value {
        let stripped = py_strip(t);
        if !stripped.is_empty()
            && !stripped.chars().any(|c| py_is_space(c) || c == '@')
        {
            return Ok(stripped.to_string());
        }
    }
    Err(exc("ValidationError", format!(
        "invalid member name: {}", name.repr()?)))
}

fn judge_route(case: &J) -> Result<Result<J, Exc>, String> {
    let text = field_r_of(case, "text")?;
    let is_dict = bool_of(case, "channelIsDict")?;
    let type_name = str_of(case, "channelTypeName")?;
    let members = field_of(case, "members")?;
    let channel_id = field_r_of(case, "channelId")?;
    let lead = field_of(case, "lead")?;
    Ok((|| -> Result<J, Exc> {
        let text_s = match &text.f.value {
            V::Str(t) if !py_strip(t).is_empty() => t.clone(),
            _ => return Err(exc("ValidationError",
                "message text must be non-empty".into())),
        };
        let stripped = py_lstrip(&text_s);
        // _MENTION_RE ^@([^\s@]+)(?:\s+(.*))?$ DOTALL
        let mention: Option<(String, String)> = (|| {
            let rest = stripped.strip_prefix('@')?;
            let owner_len = rest.char_indices()
                .take_while(|(_, c)| !py_is_space(*c) && *c != '@')
                .map(|(i, c)| i + c.len_utf8()).last()?;
            let owner = &rest[..owner_len];
            let after = &rest[owner_len..];
            if after.is_empty() {
                return Some((owner.to_string(), String::new()));
            }
            if after.chars().next().map(py_is_space).unwrap_or(false) {
                return Some((owner.to_string(),
                             py_lstrip(after).to_string()));
            }
            None
        })();
        if let Some((owner, instruction_raw)) = mention {
            if !is_dict {
                return Err(subscript_err(&type_name));
            }
            if !members.present {
                return Err(key_err_str("members"));
            }
            if !contains(&members.value, &V::Str(owner.clone()))? {
                if !channel_id.f.present {
                    return Err(key_err_str("id"));
                }
                return Err(exc("ValidationError", format!(
                    "@{owner} is not a member of channel {}; \
                     refusing to reroute silently", channel_id.repr()?)));
            }
            let instruction = py_strip(&instruction_raw);
            if instruction.is_empty() {
                return Err(exc("ValidationError",
                    "message after @mention is empty".into()));
            }
            return Ok(obj(vec![
                ("owner", s(&owner)),
                ("instruction", s(instruction)),
            ]));
        }
        if !is_dict {
            return Err(subscript_err(&type_name));
        }
        if !lead.present {
            return Err(key_err_str("lead"));
        }
        Ok(obj(vec![
            ("owner", encode(&lead.value)),
            ("instruction", s(py_strip(&text_s))),
        ]))
    })())
}

fn judge_require_member(case: &J) -> Result<Result<J, Exc>, String> {
    let name = field_r_of(case, "name")?;
    let channel_id = field_r_of(case, "channelId")?;
    let channel_error = opt_captured(case, "channelError")?;
    let is_dict = bool_of(case, "channelIsDict")?;
    let type_name = str_of(case, "channelTypeName")?;
    let members = field_of(case, "members")?;
    Ok((|| -> Result<J, Exc> {
        let owner = judge_member_name(&name)?;
        if let Some(e) = channel_error {
            return Err(e);
        }
        if !is_dict {
            return Err(subscript_err(&type_name));
        }
        if !members.present {
            return Err(key_err_str("members"));
        }
        if !contains(&members.value, &V::Str(owner.clone()))? {
            return Err(exc("ValidationError", format!(
                "{} is not a member of channel {}",
                py_repr_str(&owner), channel_id.repr()?)));
        }
        Ok(s(&owner))
    })())
}

fn num_cmp(a: &V, b: &V) -> Option<Result<Ordering, Exc>> {
    let fa = if let V::Float(f) = a { Some(*f) } else { None };
    let fb = if let V::Float(f) = b { Some(*f) } else { None };
    let ra = match a { V::Bool(true) => Some("1"), V::Bool(false) => Some("0"),
                       V::Int(r) => Some(r.as_str()), _ => None };
    let rb = match b { V::Bool(true) => Some("1"), V::Bool(false) => Some("0"),
                       V::Int(r) => Some(r.as_str()), _ => None };
    if fa.is_none() && ra.is_none() || fb.is_none() && rb.is_none() {
        return None;
    }
    // nan 比较恒 False：排序口径按 Equal 收敛（明标）
    if fa.map(|f| f.is_nan()).unwrap_or(false)
        || fb.map(|f| f.is_nan()).unwrap_or(false) {
        return Some(Ok(Ordering::Equal));
    }
    Some(Ok(match (ra, rb, fa, fb) {
        (Some(x), Some(y), _, _) => cmp_bigint(x, y),
        (Some(x), _, _, Some(f)) => cmp_int_float(x, f).unwrap_or(Ordering::Equal),
        (_, Some(y), Some(f), _) => cmp_int_float(y, f)
            .map(|o| o.reverse()).unwrap_or(Ordering::Equal),
        (_, _, Some(x), Some(y)) => x.partial_cmp(&y).unwrap_or(Ordering::Equal),
        _ => Ordering::Equal,
    }))
}

fn py_cmp(a: &V, b: &V) -> Result<Ordering, Exc> {
    if let Some(r) = num_cmp(a, b) {
        return r;
    }
    match (a, b) {
        (V::Str(x), V::Str(y)) => Ok(x.cmp(y)),
        (V::Arr(x), V::Arr(y)) | (V::Tuple(x), V::Tuple(y)) => {
            for (p, q) in x.iter().zip(y.iter()) {
                if !py_eq(p, q) {
                    return py_cmp(p, q);
                }
            }
            Ok(x.len().cmp(&y.len()))
        }
        _ => Err(exc("TypeError", format!(
            "'<' not supported between instances of '{}' and '{}'",
            type_name(a), type_name(b)))),
    }
}

fn judge_queue(case: &J) -> Result<Result<J, Exc>, String> {
    let items = parse_items(case)?;
    Ok((|| -> Result<J, Exc> {
        let items = items?;
        let mut open_idx: Vec<usize> = Vec::new();
        for (i, item) in items.iter().enumerate() {
            if eq_str(&item.field("state")?.value, "open") {
                open_idx.push(i);
            }
        }
        // sort key 对全部 open 项先求值（原 Python 顺序）
        let mut keys: Vec<(i64, V, V)> = Vec::new();
        for &i in &open_idx {
            let item = &items[i];
            let ty = item.field("type")?;
            if let Some(t) = unhashable_type(&ty.value) {
                return Err(unhashable_err(t));
            }
            let prio = ATTENTION_PRIORITY.iter()
                .find(|(n, _)| eq_str(&ty.value, n)).map(|(_, p)| *p);
            let prio = match prio {
                Some(p) => p,
                None => return Err(key_err(ty.value.clone())),
            };
            let created = item.field("created_at")?.value.clone();
            let id = item.field("id")?.value.clone();
            keys.push((prio, created, id));
        }
        let mut order: Vec<usize> = (0..open_idx.len()).collect();
        let mut cmp_error: Option<Exc> = None;
        order.sort_by(|&x, &y| {
            if cmp_error.is_some() { return Ordering::Equal; }
            let (px, cx, ix) = &keys[x];
            let (py, cy, iy) = &keys[y];
            // tuple 比较先判相等再判 <: created 相等 (含 dict 相等)
            // 不触发不可比类型 TypeError, 直接比 id
            let r = px.cmp(py).then_with(|| {
                if py_eq(cx, cy) {
                    Ordering::Equal
                } else {
                    match py_cmp(cx, cy) {
                        Ok(o) => o,
                        Err(e) => { cmp_error = Some(e); Ordering::Equal }
                    }
                }
            });
            if r != Ordering::Equal || cmp_error.is_some() { return r; }
            if py_eq(ix, iy) { return Ordering::Equal; }
            match py_cmp(ix, iy) {
                Ok(o) => o,
                Err(e) => { cmp_error = Some(e); Ordering::Equal }
            }
        });
        if let Some(e) = cmp_error {
            return Err(e);
        }
        Ok(J::Arr(order.iter()
            .map(|&o| J::Num(open_idx[o] as f64)).collect()))
    })())
}

fn judge_counts(case: &J) -> Result<Result<J, Exc>, String> {
    let items = parse_items(case)?;
    Ok((|| -> Result<J, Exc> {
        let items = items?;
        let mut counts: Vec<(&str, i64)> =
            ATTENTION_TYPES.iter().map(|t| (*t, 0)).collect();
        for item in &items {
            if eq_str(&item.field("state")?.value, "open") {
                let ty = item.field("type")?;
                if let Some(t) = unhashable_type(&ty.value) {
                    return Err(unhashable_err(t));
                }
                match counts.iter_mut().find(|(n, _)| eq_str(&ty.value, n)) {
                    Some(slot) => slot.1 += 1,
                    None => return Err(key_err(ty.value.clone())),
                }
            }
        }
        // 外审修复5: counts 由 ATTENTION_TYPES(含 reply)构造; 缺失回退 0 不 panic
        let reply = counts.iter().find(|(n, _)| *n == "reply").map(|(_, c)| *c).unwrap_or(0);
        let needs: i64 = counts.iter()
            .filter(|(n, _)| *n != "reply").map(|(_, c)| c).sum();
        Ok(obj(vec![
            ("needs_count", J::Num(needs as f64)),
            ("reply_count", J::Num(reply as f64)),
            ("total_open", J::Num((needs + reply) as f64)),
            ("by_type", obj(counts.iter()
                .map(|(n, c)| (*n, J::Num(*c as f64))).collect())),
        ]))
    })())
}

// _open_attention_for_python 全扫口径：逐条 task_id 相等（短路）后
// 才查 state=="open"；任一条首错即抛（全扫完成才返回，不提前停）。
fn open_items<'a>(items: &'a [Item], task_id: &V) -> Result<Vec<&'a Item>, Exc> {
    let mut out: Vec<&Item> = Vec::new();
    for item in items {
        if py_eq(&item.field("task_id")?.value, task_id)
            && eq_str(&item.field("state")?.value, "open")
        {
            out.push(item);
        }
    }
    Ok(out)
}

fn judge_open_for(case: &J) -> Result<Result<J, Exc>, String> {
    let items = parse_items(case)?;
    let task_id = field_of(case, "taskId")?;
    Ok((|| -> Result<J, Exc> {
        let items = items?;
        let mut out: Vec<J> = Vec::new();
        for (i, item) in items.iter().enumerate() {
            if py_eq(&item.field("task_id")?.value, &task_id.value)
                && eq_str(&item.field("state")?.value, "open")
            {
                out.push(J::Num(i as f64));
            }
        }
        Ok(J::Arr(out))
    })())
}

// _raise_failed_attention 去重判定（加速Rust8）：已有 open failed
// 条目 -> "skip"（不新建），否则 "raise"（新建/落盘留 Python）。
// 原顺序：task["id"] 先求值，再 attention 容器全扫 open 过滤，
// 最后逐条查 type=="failed" 短路（skip 后不再查后续条目 type）。
fn judge_raise_failed(case: &J) -> Result<Result<J, Exc>, String> {
    let is_dict = bool_of(case, "taskIsDict")?;
    let type_name = str_of(case, "taskTypeName")?;
    let task_id = field_of(case, "taskId")?;
    let items = parse_items(case)?;
    Ok((|| -> Result<J, Exc> {
        if !is_dict {
            return Err(subscript_err(&type_name));
        }
        if !task_id.present {
            return Err(key_err_str("id"));
        }
        let items = items?;
        for item in open_items(&items, &task_id.value)? {
            if eq_str(&item.field("type")?.value, "failed") {
                return Ok(s("skip"));
            }
        }
        Ok(s("raise"))
    })())
}

// _wake_task_after_attention 选路判定（加速Rust8）：task 不存在
// -> "noop"；仍有 open UNDISMISSABLE -> "touch_blocked"；
// waiting 且无 unsettled children -> "queue"；否则 "touch"。
// 迁移/touch/落盘留 Python。原短路顺序逐字：item["task_id"] 与
// truthiness -> tasks.get 查找 -> task["id"] -> attention 全扫
// open + any(type in UNDISMISSABLE) 短路 -> task["state"] ->
// 仅 waiting 时 unsettled children 全扫（list comp 口径，首错抛、
// 已找到 unsettled 也不提前停）。查找/truthiness 首错由薄壳捕获
// 为事实，Rust 在原位置抛出；noop/blocked/非 waiting 时不查
// children 容器事实（提取捕获不提前抛）。
struct ChildTask {
    is_dict: bool,
    type_name: String,
    parent: Field,
    state: Field,
}
impl ChildTask {
    fn field<'a>(&'a self, name: &str) -> Result<&'a Field, Exc> {
        if !self.is_dict {
            return Err(subscript_err(&self.type_name));
        }
        let f = match name {
            "parent" => &self.parent,
            "state" => &self.state,
            // 外审修复5: 未知字段按缺键 fail-closed, 不 panic
            _ => return Err(key_err_str(name)),
        };
        if !f.present {
            return Err(key_err_str(name));
        }
        Ok(f)
    }
}
fn parse_children(case: &J) -> Result<Result<Vec<ChildTask>, Exc>, String> {
    parse_child_tasks(case, "children", "childrenContainerError")
}
fn parse_child_tasks(case: &J, arr_key: &str, err_key: &str)
    -> Result<Result<Vec<ChildTask>, Exc>, String>
{
    let container_error = opt_captured(case, err_key)?;
    let arr = match case.get(arr_key) {
        Some(J::Arr(arr)) => arr,
        _ => return Err(format!("{arr_key} 须为数组")),
    };
    let mut out: Vec<ChildTask> = Vec::new();
    for v in arr {
        out.push(ChildTask {
            is_dict: bool_of(v, "isDict")?,
            type_name: str_of(v, "typeName")?,
            parent: field_of(v, "parent")?,
            state: field_of(v, "state")?,
        });
    }
    Ok(match container_error {
        Some(e) => Err(e),
        None => Ok(out),
    })
}

fn judge_wake(case: &J) -> Result<Result<J, Exc>, String> {
    let item_is_dict = bool_of(case, "itemIsDict")?;
    let item_type_name = str_of(case, "itemTypeName")?;
    let item_task_id = field_of(case, "itemTaskId")?;
    let truthy_error = opt_captured(case, "taskIdTruthyError")?;
    let lookup = match case.get("lookup") {
        Some(v) => v.clone(),
        None => return Err("case 缺 lookup".into()),
    };
    let lookup_status = str_of(&lookup, "status")?;
    if !["none", "ok", "error", "skipped"].contains(&lookup_status.as_str()) {
        return Err("lookup.status 畸形".into());
    }
    let lookup_error = opt_captured(&lookup, "error")?;
    let lookup_is_dict = bool_of(&lookup, "isDict")?;
    let lookup_type_name = str_of(&lookup, "typeName")?;
    let lookup_id = field_of(&lookup, "id")?;
    let lookup_state = field_of(&lookup, "state")?;
    let items = parse_items(case)?;
    let children = parse_children(case)?;
    Ok((|| -> Result<J, Exc> {
        if !item_is_dict {
            return Err(subscript_err(&item_type_name));
        }
        if !item_task_id.present {
            return Err(key_err_str("task_id"));
        }
        if let Some(e) = truthy_error {
            return Err(e);
        }
        match lookup_status.as_str() {
            "error" => {
                return Err(lookup_error.ok_or_else(|| {
                    exc("RuntimeError", "lookup error fact missing".into())
                })?);
            }
            "none" => return Ok(s("noop")),
            "ok" => {}
            // skipped 只在 item/truthiness 已抛错时由薄壳产生，
            // 走到这里说明事实自相矛盾，按畸形收敛不造绿
            _ => {
                return Err(exc("RuntimeError",
                    "lookup skipped fact inconsistent".into()));
            }
        }
        if !lookup_is_dict {
            return Err(subscript_err(&lookup_type_name));
        }
        if !lookup_id.present {
            return Err(key_err_str("id"));
        }
        let items = items?;
        for item in open_items(&items, &lookup_id.value)? {
            let ty = item.field("type")?;
            if in_frozenset_strs(&ty.value, UNDISMISSABLE)? {
                return Ok(s("touch_blocked"));
            }
        }
        if !lookup_state.present {
            return Err(key_err_str("state"));
        }
        if eq_str(&lookup_state.value, "waiting") {
            let children = children?;
            let mut unsettled = false;
            for child in &children {
                if py_eq(&child.field("parent")?.value, &lookup_id.value)
                    && !in_frozenset_strs(
                        &child.field("state")?.value, TERMINAL)?
                {
                    unsettled = true;
                }
            }
            if !unsettled {
                return Ok(s("queue"));
            }
        }
        Ok(s("touch"))
    })())
}

// items 转换事实：{present, truthy, truthyError, named, error}
struct ItemsFact {
    present: bool,
    truthy: Option<bool>,
    truthy_error: Option<Exc>,
    named: Option<Vec<String>>,
    error: Option<Exc>,
}
fn parse_items_fact(case: &J, name: &str) -> Result<ItemsFact, String> {
    let v = match case.get(name) {
        Some(v) => v,
        None => return Err(format!("case 缺 {name}")),
    };
    let named = match v.get("named") {
        Some(J::Null) | None => None,
        Some(J::Arr(arr)) => {
            let mut out = Vec::new();
            for x in arr {
                match x {
                    J::Str(t) => out.push(t.clone()),
                    _ => return Err("named 须为字符串数组".into()),
                }
            }
            Some(out)
        }
        _ => return Err("named 畸形".into()),
    };
    Ok(ItemsFact {
        present: bool_of(v, "present")?,
        truthy: match v.get("truthy") {
            Some(J::Bool(b)) => Some(*b),
            Some(J::Null) | None => None,
            _ => return Err("items.truthy 畸形".into()),
        },
        truthy_error: opt_captured(v, "truthyError")?,
        named,
        error: opt_captured(v, "error")?,
    })
}

fn judge_add(case: &J) -> Result<Result<J, Exc>, String> {
    let ty = field_r_of(case, "type")?;
    let title = field_of(case, "title")?;
    let items = parse_items_fact(case, "items")?;
    let task = match case.get("task") {
        Some(v) => v.clone(),
        None => return Err("case 缺 task".into()),
    };
    let task_truthy_error = opt_captured(&task, "truthyError")?;
    let task_lookup = str_of(&task, "lookup")?;
    if !["none", "ok", "error"].contains(&task_lookup.as_str()) {
        return Err("task.lookup 畸形".into());
    }
    let task_error = opt_captured(&task, "error")?;
    let task_state = field_of(&task, "state")?;
    Ok((|| -> Result<J, Exc> {
        if !ATTENTION_TYPES.iter().any(|t| eq_str(&ty.f.value, t)) {
            return Err(exc("ValidationError", format!(
                "unknown attention type: {}", ty.repr()?)));
        }
        if eq_str(&ty.f.value, "failed") {
            return Err(exc("ValidationError",
                "failed items are raised by fail(), not manually".into()));
        }
        let title_s = match &title.value {
            V::Str(t) if !py_strip(t).is_empty() => py_strip(t).to_string(),
            _ => return Err(exc("ValidationError",
                "attention title must be non-empty".into())),
        };
        if let Some(e) = &items.truthy_error {
            return Err(e.clone());
        }
        if items.truthy == Some(true) && !eq_str(&ty.f.value, "approval") {
            return Err(exc("ValidationError",
                "only approval items carry parts".into()));
        }
        let named: Option<Vec<String>> = if items.present {
            if let Some(e) = &items.error {
                return Err(e.clone());
            }
            let named = items.named.clone().ok_or_else(|| {
                exc("RuntimeError", "items named fact missing".into())
            })?;
            let mut uniq: Vec<&String> = Vec::new();
            for n in &named {
                if !uniq.contains(&n) { uniq.push(n); }
            }
            if uniq.len() != named.len() {
                return Err(exc("ValidationError",
                    "approval parts must be unique".into()));
            }
            Some(named)
        } else {
            None
        };
        if let Some(e) = task_truthy_error {
            return Err(e);
        }
        if task_lookup == "error" {
            return Err(task_error.ok_or_else(|| {
                exc("RuntimeError", "task error fact missing".into())
            })?);
        }
        if task_lookup == "ok" {
            if !task_state.present {
                return Err(key_err_str("state"));
            }
            if in_frozenset_strs(&task_state.value, TERMINAL)?
                && in_frozenset_strs(&ty.f.value, UNDISMISSABLE)?
            {
                return Err(exc("ValidationError", format!(
                    "cannot raise {} on a {} task",
                    ty.f.text()?, task_state.text()?)));
            }
        }
        Ok(obj(vec![
            ("title", s(&title_s)),
            ("items", match named {
                Some(list) => J::Arr(list.iter().map(|x| s(x)).collect()),
                None => J::Null,
            }),
        ]))
    })())
}

fn judge_dismiss(case: &J) -> Result<Result<J, Exc>, String> {
    let item = item_of(case)?;
    let attention_id = field_of(case, "attentionId")?;
    Ok((|| -> Result<J, Exc> {
        require_open(&item)?;
        let ty = item.field("type")?;
        if in_frozenset_strs(&ty.value, UNDISMISSABLE)? {
            let verb = if eq_str(&ty.value, "approval") {
                "decided"
            } else {
                "answered"
            };
            return Err(exc("BlockedError", format!(
                "{} {} cannot be ignored; it must be {verb}",
                ty.text()?, attention_id.text()?)));
        }
        Ok(s("ok"))
    })())
}

fn judge_answer(case: &J) -> Result<Result<J, Exc>, String> {
    let item = item_of(case)?;
    let attention_id = field_of(case, "attentionId")?;
    let answer = field_of(case, "answer")?;
    Ok((|| -> Result<J, Exc> {
        require_open(&item)?;
        let ty = item.field("type")?;
        if !eq_str(&ty.value, "question") {
            return Err(exc("ValidationError", format!(
                "attention {} is {}, not a question",
                attention_id.text()?, ty.text()?)));
        }
        match &answer.value {
            V::Str(t) if !py_strip(t).is_empty() => Ok(s(py_strip(t))),
            _ => Err(exc("ValidationError", "answer must be non-empty".into())),
        }
    })())
}

fn judge_decide(case: &J) -> Result<Result<J, Exc>, String> {
    let item = item_of(case)?;
    let attention_id = field_of(case, "attentionId")?;
    let approved = field_of(case, "approved")?;
    let item_ids = parse_items_fact(case, "itemIds")?;
    let named_repr = match case.get("namedRepr") {
        Some(J::Str(t)) => Some(t.clone()),
        Some(J::Null) | None => None,
        _ => return Err("namedRepr 畸形".into()),
    };
    let parts_repr = match case.get("partsRepr") {
        Some(J::Str(t)) => Some(t.clone()),
        Some(J::Null) | None => None,
        _ => return Err("partsRepr 畸形".into()),
    };
    let parts_error = opt_captured(case, "partsError")?;
    let parts_elements: Option<Vec<V>> = match case.get("partsElements") {
        Some(J::Null) | None => None,
        Some(J::Arr(arr)) => Some(
            arr.iter().map(|x| decode(x, 0)).collect::<Result<Vec<_>, _>>()?),
        _ => return Err("partsElements 畸形".into()),
    };
    let parts_len_error = opt_captured(case, "partsLenError")?;
    let parts_len: Option<i64> = match case.get("partsLen") {
        Some(J::Num(n)) if n.fract() == 0.0 && *n >= 0.0 => Some(*n as i64),
        Some(J::Null) | None => None,
        _ => return Err("partsLen 畸形".into()),
    };
    Ok((|| -> Result<J, Exc> {
        require_open(&item)?;
        let ty = item.field("type")?;
        if !eq_str(&ty.value, "approval") {
            return Err(exc("ValidationError", format!(
                "attention {} is {}, not an approval",
                attention_id.text()?, ty.text()?)));
        }
        if !matches!(approved.value, V::Bool(_)) {
            return Err(exc("ValidationError",
                "approval must be an explicit boolean".into()));
        }
        let _parts = item.field("items")?;
        if item_ids.present {
            if let Some(e) = &item_ids.error {
                return Err(e.clone());
            }
            let named = item_ids.named.clone().ok_or_else(|| {
                exc("RuntimeError", "named fact missing".into())
            })?;
            if let Some(e) = parts_error {
                return Err(e);
            }
            let elements = parts_elements.ok_or_else(|| {
                exc("RuntimeError", "partsElements fact missing".into())
            })?;
            let plen = parts_len;
            // set(named) != set(parts) or len(named) != len(parts)
            let named_set: Vec<&String> = {
                let mut u: Vec<&String> = Vec::new();
                for n in &named { if !u.contains(&n) { u.push(n); } }
                u
            };
            let mut parts_set: Vec<&V> = Vec::new();
            for e in &elements {
                if !parts_set.iter().any(|p| py_eq(p, e)) {
                    parts_set.push(e);
                }
            }
            let sets_equal = named_set.len() == parts_set.len()
                && named_set.iter().all(|n| {
                    parts_set.iter().any(|p| eq_str(p, n))
                });
            // 原判定 or 短路：set 不同直接 Partial，不求 len(parts)
            if sets_equal {
                if let Some(e) = parts_len_error {
                    return Err(e);
                }
            }
            let len_diff = if sets_equal {
                let plen = plen.ok_or_else(|| {
                    exc("RuntimeError", "partsLen fact missing".into())
                })?;
                named.len() as i64 != plen
            } else {
                false
            };
            if !sets_equal || len_diff {
                return Err(exc("PartialApprovalError", format!(
                    "approval {} covers {}; partial approval of {} \
                     is not allowed -- approve all or reject all",
                    attention_id.text()?,
                    parts_repr.ok_or_else(|| exc("RuntimeError",
                        "partsRepr fact missing".into()))?,
                    named_repr.ok_or_else(|| exc("RuntimeError",
                        "namedRepr fact missing".into()))?)));
            }
        }
        Ok(s("ok"))
    })())
}

fn judge_takeover(case: &J) -> Result<Result<J, Exc>, String> {
    let item = item_of(case)?;
    let attention_id = field_of(case, "attentionId")?;
    Ok((|| -> Result<J, Exc> {
        require_open(&item)?;
        let ty = item.field("type")?;
        if !eq_str(&ty.value, "takeover") {
            return Err(exc("ValidationError", format!(
                "attention {} is {}, not a takeover",
                attention_id.text()?, ty.text()?)));
        }
        let task_id = item.field("task_id")?;
        if !py_truthy(&task_id.value) {
            return Err(exc("ValidationError",
                "takeover item has no task to hand over".into()));
        }
        Ok(s("ok"))
    })())
}

// ---- 分支操作判定（加速Rust9）----
// branch_cancel/branch_resume/branch_reassign 全量 plan：Rust 按原
// Python 短路顺序模拟（根终态 -> branch BFS -> 各 op 检查/选关，
// 状态演化按对象 identity 模拟 transition/close 后的 state），
// 一次返回 plan，Python 薄壳校验形状/必抛类别后按原顺序 apply
// （transition/close/touch/owner/save 留 Python）。判定异常在
// apply 前抛出，零变更不落盘（原边变更边检查的部分变更语义
// 明标改变）；apply 期执行异常（touch/close revision 等）部分
// 变更与原顺序一致。transition 合法性共用 channel_task
// TRANSITIONS 同一表防双源漂移；apply 时 Python 仍经
// channel-task-check _transition 执行迁移（二次守卫）。
// 分支环/重复 id 使原 BFS 无限循环或指数爆炸：branch 长度超
// 64*n+64 上限拒绝 StoreCorruptError（明标语义变化，正常树
// branch<=任务数不受影响，重复 id 的有限分支上限内仍逐字模拟）。
struct BranchTask {
    is_dict: bool,
    type_name: String,
    identity: i64,
    id: Field,
    parent: Field,
    state: Field,
    goal_contract_not_none: bool,
    goal_step_not_none: bool,
}
fn parse_branch_task(v: &J) -> Result<BranchTask, String> {
    Ok(BranchTask {
        is_dict: bool_of(v, "isDict")?,
        type_name: str_of(v, "typeName")?,
        identity: match v.get("identity") {
            Some(J::Num(n)) if n.fract() == 0.0 && *n >= 0.0 => *n as i64,
            _ => return Err("task.identity 畸形".into()),
        },
        id: field_of(v, "id")?,
        parent: field_of(v, "parent")?,
        state: field_of(v, "state")?,
        goal_contract_not_none: bool_of(v, "goalContractNotNone")?,
        goal_step_not_none: bool_of(v, "goalStepNotNone")?,
    })
}
struct BranchCase {
    task_id: Field,
    root: BranchTask,
    root_index: i64,
    tasks_error: Option<Exc>,
    tasks: Vec<BranchTask>,
    items: Result<Vec<Item>, Exc>,
}
fn parse_branch_case(case: &J) -> Result<BranchCase, String> {
    let task_id = field_of(case, "taskId")?;
    let root = match case.get("root") {
        Some(v) => parse_branch_task(v)?,
        None => return Err("case 缺 root".into()),
    };
    let root_index = match case.get("rootIndex") {
        Some(J::Num(n)) if n.fract() == 0.0 => *n as i64,
        _ => return Err("rootIndex 畸形".into()),
    };
    let tasks_error = opt_captured(case, "tasksError")?;
    let tasks = match case.get("tasks") {
        Some(J::Arr(arr)) => arr.iter().map(parse_branch_task)
            .collect::<Result<Vec<_>, _>>()?,
        _ => return Err("tasks 须为数组".into()),
    };
    if tasks_error.is_none() {
        if root_index < 0 || root_index as usize >= tasks.len()
            || tasks[root_index as usize].identity != root.identity
        {
            return Err("rootIndex 与 root identity 不一致".into());
        }
    }
    let items = parse_items(case)?;
    if let Ok(list) = &items {
        if list.iter().any(|i| i.identity < 0) {
            return Err("branch items 须带 identity".into());
        }
    }
    Ok(BranchCase { task_id, root, root_index, tasks_error, tasks, items })
}

// 状态演化模拟：identity -> (value, text, text_error)
type StateMap = Vec<(i64, V, Option<String>, Option<Exc>)>;
struct BranchSim {
    task_states: StateMap,
    item_states: Vec<(i64, V)>,
}
impl BranchSim {
    fn new(tasks: &[BranchTask], items: &[Item]) -> Self {
        let mut task_states: StateMap = Vec::new();
        for t in tasks {
            if t.is_dict && t.state.present
                && !task_states.iter().any(|(id, ..)| *id == t.identity)
            {
                task_states.push((t.identity, t.state.value.clone(),
                                  t.state.text.clone(),
                                  t.state.text_error.clone()));
            }
        }
        let mut item_states: Vec<(i64, V)> = Vec::new();
        for i in items {
            if i.is_dict && i.state.present
                && !item_states.iter().any(|(id, _)| *id == i.identity)
            {
                item_states.push((i.identity, i.state.value.clone()));
            }
        }
        BranchSim { task_states, item_states }
    }
    fn task_state(&self, task: &BranchTask)
        -> Result<(V, Option<String>, Option<Exc>), Exc>
    {
        if !task.is_dict {
            return Err(subscript_err(&task.type_name));
        }
        if !task.state.present {
            return Err(key_err_str("state"));
        }
        match self.task_states.iter().find(|(id, ..)| *id == task.identity) {
            Some((_, v, text, err)) => Ok((v.clone(), text.clone(), err.clone())),
            None => Ok((task.state.value.clone(), task.state.text.clone(),
                        task.state.text_error.clone())),
        }
    }
    fn set_task_state(&mut self, task: &BranchTask, state: &str) {
        if let Some(slot) = self.task_states.iter_mut()
            .find(|(id, ..)| *id == task.identity)
        {
            slot.1 = V::Str(state.to_string());
            slot.2 = Some(state.to_string());
            slot.3 = None;
        } else {
            self.task_states.push((task.identity,
                                   V::Str(state.to_string()),
                                   Some(state.to_string()), None));
        }
    }
    fn item_state(&self, item: &Item) -> Result<V, Exc> {
        if !item.is_dict {
            return Err(subscript_err(&item.type_name));
        }
        if !item.state.present {
            return Err(key_err_str("state"));
        }
        match self.item_states.iter().find(|(id, _)| *id == item.identity) {
            Some((_, v)) => Ok(v.clone()),
            None => Ok(item.state.value.clone()),
        }
    }
    fn set_item_state(&mut self, item: &Item, state: &str) {
        if let Some(slot) = self.item_states.iter_mut()
            .find(|(id, _)| *id == item.identity)
        {
            slot.1 = V::Str(state.to_string());
        } else {
            self.item_states.push((item.identity, V::Str(state.to_string())));
        }
    }
    // _open_attention_for 全扫：容器错先抛，逐条 task_id 相等短路
    // 后才查模拟 state=="open"，全扫完成才返回下标。
    fn open_scan(&self, items: &Result<Vec<Item>, Exc>, task_id: &V)
        -> Result<Vec<usize>, Exc>
    {
        let items = match items {
            Ok(list) => list,
            Err(e) => return Err(e.clone()),
        };
        let mut out: Vec<usize> = Vec::new();
        for (i, item) in items.iter().enumerate() {
            if py_eq(&item.field("task_id")?.value, task_id)
                && eq_str(&self.item_state(item)?, "open")
            {
                out.push(i);
            }
        }
        Ok(out)
    }
}

fn state_text(state: &(V, Option<String>, Option<Exc>)) -> Result<String, Exc> {
    if let Some(t) = &state.1 {
        return Ok(t.clone());
    }
    if let Some(e) = &state.2 {
        return Err(e.clone());
    }
    Err(exc("RuntimeError", "state text fact missing".into()))
}
fn task_id_field(task: &BranchTask) -> Result<&Field, Exc> {
    if !task.is_dict {
        return Err(subscript_err(&task.type_name));
    }
    if !task.id.present {
        return Err(key_err_str("id"));
    }
    Ok(&task.id)
}
fn task_parent_field(task: &BranchTask) -> Result<&Field, Exc> {
    if !task.is_dict {
        return Err(subscript_err(&task.type_name));
    }
    if !task.parent.present {
        return Err(key_err_str("parent"));
    }
    Ok(&task.parent)
}
// 根终态守卫：state 访问/终态成员先，文案 task_id text 后 state text
fn root_terminal_guard(sim: &BranchSim, bc: &BranchCase) -> Result<(), Exc> {
    let state = sim.task_state(&bc.root)?;
    if in_frozenset_strs(&state.0, TERMINAL)? {
        return Err(exc("InvalidTransitionError", format!(
            "task {} is already {}",
            bc.task_id.text()?, state_text(&state)?)));
    }
    Ok(())
}
// branch_of BFS：queue 逐节点全扫 values，t["parent"] 先于
// node["id"] 逐条求值；上限防环/重复 id 爆炸（明标语义变化）。
fn branch_bfs(bc: &BranchCase) -> Result<Vec<usize>, Exc> {
    if let Some(e) = &bc.tasks_error {
        return Err(e.clone());
    }
    let cap = bc.tasks.len().saturating_mul(64).saturating_add(64);
    let mut branch: Vec<usize> = Vec::new();
    let mut queue: Vec<usize> = vec![bc.root_index as usize];
    while !queue.is_empty() {
        let node_idx = queue.remove(0);
        branch.push(node_idx);
        let node = &bc.tasks[node_idx];
        for (i, t) in bc.tasks.iter().enumerate() {
            let parent = task_parent_field(t)?;
            let node_id = task_id_field(node)?;
            if py_eq(&parent.value, &node_id.value) {
                queue.push(i);
                if branch.len() + queue.len() > cap {
                    return Err(exc("StoreCorruptError",
                        "task branch cycle or duplicate task ids \
                         (branch exceeds sanity bound)".into()));
                }
            }
        }
    }
    Ok(branch)
}
// _transition 合法性（同 channel_task judge_transition 顺序）：
// 相等 noop -> TRANSITIONS 查表（不可哈希/KeyError 键）-> 允许集
// -> 文案 id/state/new text。返回 true=apply。
fn transition_check(task: &BranchTask,
                    state: &(V, Option<String>, Option<Exc>),
                    new_state: &str) -> Result<bool, Exc> {
    if eq_str(&state.0, new_state) {
        return Ok(false);
    }
    if let Some(t) = unhashable_type(&state.0) {
        return Err(unhashable_err(t));
    }
    let allowed = TRANSITIONS.iter()
        .find(|(k, _)| eq_str(&state.0, k)).map(|(_, v)| *v);
    let allowed = match allowed {
        Some(a) => a,
        None => return Err(key_err(state.0.clone())),
    };
    if allowed.contains(&new_state) {
        return Ok(true);
    }
    let id = task_id_field(task)?;
    Err(exc("InvalidTransitionError", format!(
        "task {}: {} -> {} is not allowed",
        id.text()?, state_text(state)?, new_state)))
}
fn idx_j(i: usize) -> J {
    J::Num(i as f64)
}
fn close_j(list: &[usize]) -> J {
    J::Arr(list.iter().map(|&i| idx_j(i)).collect())
}

fn judge_branch_cancel(case: &J) -> Result<Result<J, Exc>, String> {
    let bc = parse_branch_case(case)?;
    let lookup = match case.get("parentLookup") {
        Some(v) => v.clone(),
        None => return Err("case 缺 parentLookup".into()),
    };
    let lookup_status = str_of(&lookup, "status")?;
    if !["skipped", "error", "none", "ok"].contains(&lookup_status.as_str()) {
        return Err("parentLookup.status 畸形".into());
    }
    let lookup_error = opt_captured(&lookup, "error")?;
    let lookup_index = match lookup.get("index") {
        Some(J::Num(n)) if n.fract() == 0.0 => Some(*n as i64),
        Some(J::Null) | None => None,
        _ => return Err("parentLookup.index 畸形".into()),
    };
    let truthy_error = opt_captured(&lookup, "truthyError")?;
    let parent_truthy = match lookup.get("parentTruthy") {
        Some(J::Bool(b)) => Some(*b),
        Some(J::Null) | None => None,
        _ => return Err("parentLookup.parentTruthy 畸形".into()),
    };
    Ok((|| -> Result<J, Exc> {
        let empty: Vec<Item> = Vec::new();
        let items_ref: &[Item] = match &bc.items {
            Ok(list) => list,
            Err(_) => &empty,
        };
        let mut sim = BranchSim::new(&bc.tasks, items_ref);
        root_terminal_guard(&sim, &bc)?;
        let branch = branch_bfs(&bc)?;
        let mut steps: Vec<J> = Vec::new();
        let mut returned: Vec<J> = Vec::new();
        for &idx in &branch {
            let node = &bc.tasks[idx];
            let state = sim.task_state(node)?;
            if in_frozenset_strs(&state.0, TERMINAL)? {
                continue;
            }
            if transition_check(node, &state, "cancelled")? {
                sim.set_task_state(node, "cancelled");
            }
            returned.push(idx_j(idx));
            let node_id = task_id_field(node)?.value.clone();
            let open = sim.open_scan(&bc.items, &node_id)?;
            if let Ok(list) = &bc.items {
                for &i in &open {
                    sim.set_item_state(&list[i], "cancelled");
                }
            }
            steps.push(obj(vec![
                ("op", s("cancel_node")),
                ("task", idx_j(idx)),
                ("close", close_j(&open)),
            ]));
        }
        // _after_child_terminal(root)：parent 访问/truthiness/查找
        // 首错由薄壳捕获，Rust 在原位置抛出；active/siblings 全扫
        // list comp 口径，decision any 短路，模拟状态演化后判定。
        let parent_field = task_parent_field(&bc.root)?.clone();
        if let Some(e) = truthy_error {
            return Err(e);
        }
        let truthy = match parent_truthy {
            Some(b) => b,
            None => py_truthy(&parent_field.value),
        };
        if truthy {
            match lookup_status.as_str() {
                "error" => {
                    return Err(lookup_error.ok_or_else(|| exc(
                        "RuntimeError", "parent lookup error fact missing".into()))?);
                }
                "none" => {}
                "ok" => {
                    let pidx = lookup_index.filter(|i| {
                        *i >= 0 && (*i as usize) < bc.tasks.len()
                    }).ok_or_else(|| exc("RuntimeError",
                        "parent lookup index fact inconsistent".into()))?
                        as usize;
                    let parent = &bc.tasks[pidx];
                    let pstate = sim.task_state(parent)?;
                    if eq_str(&pstate.0, "waiting") {
                        let mut active = false;
                        for t in &bc.tasks {
                            let pf = task_parent_field(t)?;
                            if py_eq(&pf.value, &parent_field.value) {
                                let st = sim.task_state(t)?;
                                if in_frozenset_strs(&st.0, ACTIVE)? {
                                    active = true;
                                }
                            }
                        }
                        if !active {
                            let mut siblings: Vec<usize> = Vec::new();
                            for (i, t) in bc.tasks.iter().enumerate() {
                                let pf = task_parent_field(t)?;
                                if py_eq(&pf.value, &parent_field.value) {
                                    siblings.push(i);
                                }
                            }
                            let mut failed_sibling = false;
                            for &i in &siblings {
                                let st = sim.task_state(&bc.tasks[i])?;
                                if eq_str(&st.0, "failed") {
                                    failed_sibling = true;
                                    break;
                                }
                            }
                            if !failed_sibling {
                                let open = sim.open_scan(
                                    &bc.items, &parent_field.value)?;
                                let mut blocked = false;
                                if let Ok(list) = &bc.items {
                                    for &i in &open {
                                        let ty = list[i].field("type")?;
                                        if in_frozenset_strs(
                                            &ty.value, UNDISMISSABLE)?
                                        {
                                            blocked = true;
                                            break;
                                        }
                                    }
                                }
                                if !blocked
                                    && transition_check(
                                        parent, &pstate, "queued")?
                                {
                                    sim.set_task_state(parent, "queued");
                                    steps.push(obj(vec![
                                        ("op", s("wake_parent")),
                                        ("task", idx_j(pidx)),
                                    ]));
                                }
                            }
                        }
                    }
                }
                _ => {
                    return Err(exc("RuntimeError",
                        "parent lookup skipped fact inconsistent".into()));
                }
            }
        }
        Ok(obj(vec![
            ("steps", J::Arr(steps)),
            ("returned", J::Arr(returned)),
        ]))
    })())
}

fn judge_branch_resume(case: &J) -> Result<Result<J, Exc>, String> {
    let bc = parse_branch_case(case)?;
    Ok((|| -> Result<J, Exc> {
        let empty: Vec<Item> = Vec::new();
        let items_ref: &[Item] = match &bc.items {
            Ok(list) => list,
            Err(_) => &empty,
        };
        let mut sim = BranchSim::new(&bc.tasks, items_ref);
        root_terminal_guard(&sim, &bc)?;
        let branch = branch_bfs(&bc)?;
        // phase1：逐节点 open 全扫，approval/question 首个命中拒
        for &idx in &branch {
            let node = &bc.tasks[idx];
            let node_id = task_id_field(node)?.value.clone();
            let open = sim.open_scan(&bc.items, &node_id)?;
            if let Ok(list) = &bc.items {
                for &i in &open {
                    let item = &list[i];
                    let ty = item.field("type")?;
                    if in_frozenset_strs(&ty.value, UNDISMISSABLE)? {
                        let item_id = item.field("id")?;
                        let node_id_f = task_id_field(node)?;
                        return Err(exc("BlockedError", format!(
                            "{} {} on task {} must be settled before resume",
                            ty.text()?, item_id.text()?,
                            node_id_f.text()?)));
                    }
                }
            }
        }
        // phase2：逆序 paused/failed -> queued 关 failed 条目；
        // waiting 无 unsettled children（全扫）-> queued
        let mut steps: Vec<J> = Vec::new();
        let mut returned: Vec<J> = Vec::new();
        for &idx in branch.iter().rev() {
            let node = &bc.tasks[idx];
            let state = sim.task_state(node)?;
            if eq_str(&state.0, "paused") || eq_str(&state.0, "failed") {
                if transition_check(node, &state, "queued")? {
                    sim.set_task_state(node, "queued");
                }
                returned.push(idx_j(idx));
                let node_id = task_id_field(node)?.value.clone();
                let open = sim.open_scan(&bc.items, &node_id)?;
                let mut close: Vec<usize> = Vec::new();
                if let Ok(list) = &bc.items {
                    for &i in &open {
                        let ty = list[i].field("type")?;
                        if eq_str(&ty.value, "failed") {
                            close.push(i);
                        }
                    }
                    for &i in &close {
                        sim.set_item_state(&list[i], "resolved");
                    }
                }
                steps.push(obj(vec![
                    ("op", s("resume_node")),
                    ("task", idx_j(idx)),
                    ("close", close_j(&close)),
                    ("clearError", J::Bool(true)),
                ]));
            } else if eq_str(&state.0, "waiting") {
                let node_id = task_id_field(node)?.value.clone();
                let mut unsettled = false;
                for t in &bc.tasks {
                    let pf = task_parent_field(t)?;
                    if py_eq(&pf.value, &node_id) {
                        let st = sim.task_state(t)?;
                        if !in_frozenset_strs(&st.0, TERMINAL)? {
                            unsettled = true;
                        }
                    }
                }
                if !unsettled {
                    if transition_check(node, &state, "queued")? {
                        sim.set_task_state(node, "queued");
                    }
                    returned.push(idx_j(idx));
                    steps.push(obj(vec![
                        ("op", s("resume_node")),
                        ("task", idx_j(idx)),
                        ("close", J::Arr(vec![])),
                        ("clearError", J::Bool(false)),
                    ]));
                }
            }
        }
        Ok(obj(vec![
            ("steps", J::Arr(steps)),
            ("returned", J::Arr(returned)),
        ]))
    })())
}

fn judge_branch_reassign(case: &J) -> Result<Result<J, Exc>, String> {
    let bc = parse_branch_case(case)?;
    let new_owner = field_r_of(case, "newOwner")?;
    let root_channel_id = field_r_of(case, "rootChannelId")?;
    let channel_error = opt_captured(case, "channelError")?;
    let channel_is_dict = bool_of(case, "channelIsDict")?;
    let channel_type_name = str_of(case, "channelTypeName")?;
    let members = field_of(case, "members")?;
    Ok((|| -> Result<J, Exc> {
        let empty: Vec<Item> = Vec::new();
        let items_ref: &[Item] = match &bc.items {
            Ok(list) => list,
            Err(_) => &empty,
        };
        let mut sim = BranchSim::new(&bc.tasks, items_ref);
        root_terminal_guard(&sim, &bc)?;
        let branch = branch_bfs(&bc)?;
        // goal 守卫：any(n.get(goalContract) is not None or
        // n.get(goalStep) is not None) 短路首个命中拒
        for &idx in &branch {
            let node = &bc.tasks[idx];
            if !node.is_dict {
                return Err(exc("AttributeError", format!(
                    "'{}' object has no attribute 'get'", node.type_name)));
            }
            if node.goal_contract_not_none || node.goal_step_not_none {
                return Err(exc("BlockedError",
                    "immutable goal plan cannot be reassigned in place"
                        .into()));
            }
        }
        // task["channel_id"] 访问先于 _require_member 本体
        if !bc.root.is_dict {
            return Err(subscript_err(&bc.root.type_name));
        }
        if !root_channel_id.f.present {
            return Err(key_err_str("channel_id"));
        }
        let owner = judge_member_name(&new_owner)?;
        if let Some(e) = channel_error {
            return Err(e);
        }
        if !channel_is_dict {
            return Err(subscript_err(&channel_type_name));
        }
        if !members.present {
            return Err(key_err_str("members"));
        }
        if !contains(&members.value, &V::Str(owner.clone()))? {
            return Err(exc("ValidationError", format!(
                "{} is not a member of channel {}",
                py_repr_str(&owner), root_channel_id.repr()?)));
        }
        // 原第二次 branch_of 无变更间隔，结果/首错与第一次一致
        let mut steps: Vec<J> = Vec::new();
        let mut returned: Vec<J> = Vec::new();
        for &idx in &branch {
            let node = &bc.tasks[idx];
            let state = sim.task_state(node)?;
            if in_frozenset_strs(&state.0, TERMINAL)? {
                continue;
            }
            let to_queued = eq_str(&state.0, "running");
            if to_queued {
                sim.set_task_state(node, "queued");
            }
            returned.push(idx_j(idx));
            steps.push(obj(vec![
                ("op", s("reassign_node")),
                ("task", idx_j(idx)),
                ("toQueued", J::Bool(to_queued)),
            ]));
        }
        // 根节点 open takeover 选关（task_id 参数口径，非 root id）
        let open = sim.open_scan(&bc.items, &bc.task_id.value)?;
        let mut close: Vec<usize> = Vec::new();
        if let Ok(list) = &bc.items {
            for &i in &open {
                let ty = list[i].field("type")?;
                if eq_str(&ty.value, "takeover") {
                    close.push(i);
                }
            }
        }
        Ok(obj(vec![
            ("steps", J::Arr(steps)),
            ("returned", J::Arr(returned)),
            ("closeTakeover", close_j(&close)),
            ("newOwner", s(&owner)),
        ]))
    })())
}

// _after_child_terminal 父唤醒选路（加速Rust10）：complete/fail/
// finalize_text 路径全量 plan 单判定，返回 {"wakeParent": 下标}
// 或 {"wakeParent": null}，apply transition 留 Python。原短路顺序
// 逐字：child["parent"] 访问 -> truthiness -> tasks.get 查找 ->
// parent 为 None 或 parent["state"]!="waiting" 不唤醒 -> active
// children 全扫（list comp 口径，逐条 parent 相等短路后才查
// state in ACTIVE，全扫完成才判，首错抛不提前停）-> siblings
// 全扫（只查 parent）-> any(state=="failed") 短路 -> decision
// （open 全扫 + any(type in UNDISMISSABLE) 短路；failed 命中时
// decision 不求值）-> transition queued 合法性（共用
// TRANSITIONS 同一表）。查找/truthiness 首错由薄壳捕获为事实，
// Rust 在原位置抛出；判定期间无状态演化（本函数 transition 前
// 不变更），故不需 identity 模拟。自指/环不递归，只查一层父。
fn judge_after_child_terminal(case: &J) -> Result<Result<J, Exc>, String> {
    let child_is_dict = bool_of(case, "childIsDict")?;
    let child_type_name = str_of(case, "childTypeName")?;
    let child_parent = field_of(case, "childParent")?;
    let truthy_error = opt_captured(case, "parentTruthyError")?;
    let parent_truthy = match case.get("parentTruthy") {
        Some(J::Bool(b)) => Some(*b),
        Some(J::Null) | None => None,
        _ => return Err("parentTruthy 畸形".into()),
    };
    let lookup = match case.get("lookup") {
        Some(v) => v.clone(),
        None => return Err("case 缺 lookup".into()),
    };
    let lookup_status = str_of(&lookup, "status")?;
    if !["skipped", "error", "none", "ok"].contains(&lookup_status.as_str()) {
        return Err("lookup.status 畸形".into());
    }
    let lookup_error = opt_captured(&lookup, "error")?;
    let lookup_index = match lookup.get("index") {
        Some(J::Num(n)) if n.fract() == 0.0 => Some(*n as i64),
        Some(J::Null) | None => None,
        _ => return Err("lookup.index 畸形".into()),
    };
    let lookup_is_dict = bool_of(&lookup, "isDict")?;
    let lookup_type_name = str_of(&lookup, "typeName")?;
    let lookup_id = field_of(&lookup, "id")?;
    let lookup_state = field_of(&lookup, "state")?;
    let tasks = parse_child_tasks(case, "tasks", "tasksError")?;
    let items = parse_items(case)?;
    let noop = || obj(vec![("wakeParent", J::Null)]);
    Ok((|| -> Result<J, Exc> {
        if !child_is_dict {
            return Err(subscript_err(&child_type_name));
        }
        if !child_parent.present {
            return Err(key_err_str("parent"));
        }
        if let Some(e) = truthy_error {
            return Err(e);
        }
        let truthy = match parent_truthy {
            Some(b) => b,
            None => py_truthy(&child_parent.value),
        };
        if !truthy {
            return Ok(noop());
        }
        match lookup_status.as_str() {
            "error" => {
                return Err(lookup_error.ok_or_else(|| exc(
                    "RuntimeError", "lookup error fact missing".into()))?);
            }
            "none" => return Ok(noop()),
            "ok" => {}
            // skipped 只在 child/truthiness 已抛错或 parent_id
            // 为假时由薄壳产生，走到这里事实自相矛盾，不造绿
            _ => {
                return Err(exc("RuntimeError",
                    "lookup skipped fact inconsistent".into()));
            }
        }
        if !lookup_is_dict {
            return Err(subscript_err(&lookup_type_name));
        }
        if !lookup_state.present {
            return Err(key_err_str("state"));
        }
        if !eq_str(&lookup_state.value, "waiting") {
            return Ok(noop());
        }
        let parent_id = &child_parent.value;
        let tasks = tasks?;
        // _active_children 全扫：parent 相等短路后 state in ACTIVE
        let mut active = false;
        for t in &tasks {
            if py_eq(&t.field("parent")?.value, parent_id)
                && in_frozenset_strs(&t.field("state")?.value, ACTIVE)?
            {
                active = true;
            }
        }
        if active {
            return Ok(noop());
        }
        // siblings 全扫（只查 parent），再 any failed 短路
        let mut siblings: Vec<usize> = Vec::new();
        for (i, t) in tasks.iter().enumerate() {
            if py_eq(&t.field("parent")?.value, parent_id) {
                siblings.push(i);
            }
        }
        for &i in &siblings {
            if eq_str(&tasks[i].field("state")?.value, "failed") {
                return Ok(noop());
            }
        }
        // _decision_pending：open 全扫后 any type 短路
        let items = items?;
        for item in open_items(&items, parent_id)? {
            let ty = item.field("type")?;
            if in_frozenset_strs(&ty.value, UNDISMISSABLE)? {
                return Ok(noop());
            }
        }
        // _transition(parent, "queued") 合法性判定（apply 留
        // Python，仍经 channel-task-check 二次守卫）
        let parent_task = BranchTask {
            is_dict: lookup_is_dict,
            type_name: lookup_type_name.clone(),
            identity: -1,
            id: lookup_id.clone(),
            parent: Field {
                present: false,
                value: V::Null,
                text: None,
                text_error: None,
            },
            state: lookup_state.clone(),
            goal_contract_not_none: false,
            goal_step_not_none: false,
        };
        let state = (lookup_state.value.clone(),
                     lookup_state.text.clone(),
                     lookup_state.text_error.clone());
        if !transition_check(&parent_task, &state, "queued")? {
            return Ok(noop());
        }
        let idx = lookup_index.filter(|i| {
            *i >= 0 && (*i as usize) < tasks.len()
        }).ok_or_else(|| exc("RuntimeError",
            "parent lookup index fact inconsistent".into()))?;
        Ok(obj(vec![("wakeParent", idx_j(idx as usize))]))
    })())
}

// ---- check 分发 + stdin CLI ----
// 协议（同 channel-task-check）：stdin {"cases":[...]}（非空）->
// stdout {"ok":true,"results":[...]} 等长；result
// {"status":"ok","value":v} | {"status":"error","errorType":t,
// "error":m[,"errorKey":enc]}；kind: member_name/route/
// require_member/attention_queue/attention_counts/open_attention/
// add_attention/dismiss/answer/decide/takeover/raise_failed/
// wake_after_attention/branch_cancel/branch_resume/branch_reassign/
// after_child_terminal（分支 plan: {steps,returned[,closeTakeover,
// newOwner]}；父唤醒 plan: {wakeParent: 下标|null}）。
// 结构畸形 exit 2。
// pub(crate): batch-check 批量通道共用同一判定源（加速Rust11）
pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let kind = match case.get("kind") {
        Some(J::Str(k)) => k.as_str(),
        _ => return Err("case.kind 须为字符串".into()),
    };
    let result: Result<J, Exc> = match kind {
        "member_name" => {
            let name = field_r_of(case, "name")?;
            judge_member_name(&name).map(|v| s(&v))
        }
        "route" => judge_route(case)?,
        "require_member" => judge_require_member(case)?,
        "attention_queue" => judge_queue(case)?,
        "attention_counts" => judge_counts(case)?,
        "open_attention" => judge_open_for(case)?,
        "add_attention" => judge_add(case)?,
        "dismiss" => judge_dismiss(case)?,
        "answer" => judge_answer(case)?,
        "decide" => judge_decide(case)?,
        "takeover" => judge_takeover(case)?,
        "raise_failed" => judge_raise_failed(case)?,
        "wake_after_attention" => judge_wake(case)?,
        "branch_cancel" => judge_branch_cancel(case)?,
        "branch_resume" => judge_branch_resume(case)?,
        "branch_reassign" => judge_branch_reassign(case)?,
        "after_child_terminal" => judge_after_child_terminal(case)?,
        _ => return Err(format!("未知 kind: {kind}")),
    };
    Ok(match result {
        Ok(value) => obj(vec![("status", s("ok")), ("value", value)]),
        Err(e) => {
            let mut pairs = vec![
                ("status", s("error")),
                ("errorType", s(&e.ty)),
                ("error", s(&e.msg)),
            ];
            if let Some(k) = &e.key {
                pairs.push(("errorKey", encode(k)));
            }
            obj(pairs)
        }
    })
}

pub fn route_attention_check_stdin_cli() -> ExitCode {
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
        Some(J::Arr(items)) if !items.is_empty() => items.clone(),
        _ => return malformed("cases 须为非空数组"),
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

    fn fr(v: J, text: &str, repr: &str) -> J {
        obj(vec![
            ("present", J::Bool(true)), ("value", v),
            ("text", s(text)), ("repr", s(repr)),
        ])
    }
    fn fld(v: J, text: &str) -> J {
        obj(vec![("present", J::Bool(true)), ("value", v), ("text", s(text))])
    }
    fn item(id: &str, ty: &str, state: &str, created: &str) -> J {
        obj(vec![
            ("isDict", J::Bool(true)), ("typeName", s("dict")),
            ("state", fld(s(state), state)), ("type", fld(s(ty), ty)),
            ("created_at", fld(s(created), created)),
            ("id", fld(s(id), id)), ("task_id", fld(s("t-1"), "t-1")),
            ("items", fld(J::Arr(vec![]), "[]")),
        ])
    }

    #[test]
    fn member_name_and_route() {
        let case = obj(vec![("kind", s("member_name")),
            ("name", fr(s("  muse.1 "), "  muse.1 ", "'  muse.1 '"))]);
        assert_eq!(check_case(&case).unwrap().get("value"), Some(&s("muse.1")));
        let case = obj(vec![("kind", s("member_name")),
            ("name", fr(s("a b"), "a b", "'a b'"))]);
        let r = check_case(&case).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("ValidationError")));
        assert_eq!(r.get("error"), Some(&s("invalid member name: 'a b'")));
        // route: 领先 @ 路由 / 非成员拒绝不静默改道 / 无 @ 走 lead
        let route = |text: &str| obj(vec![
            ("kind", s("route")),
            ("text", fr(s(text), text, &format!("'{text}'"))),
            ("channelIsDict", J::Bool(true)), ("channelTypeName", s("dict")),
            ("members", fld(J::Arr(vec![s("lead"), s("muse.1")]), "['lead', 'muse.1']")),
            ("channelId", fr(s("ch-1"), "ch-1", "'ch-1'")),
            ("lead", fld(s("lead"), "lead")),
        ]);
        let r = check_case(&route("@muse.1  do it ")).unwrap();
        let v = r.get("value").unwrap();
        assert_eq!(v.get("owner"), Some(&s("muse.1")));
        assert_eq!(v.get("instruction"), Some(&s("do it")));
        let r = check_case(&route("@ghost hi")).unwrap();
        assert_eq!(r.get("error"), Some(&s(
            "@ghost is not a member of channel 'ch-1'; refusing to reroute silently")));
        let r = check_case(&route("hi @muse.1")).unwrap();
        assert_eq!(r.get("value").unwrap().get("owner"), Some(&s("lead")));
        let r = check_case(&route("@muse.1")).unwrap();
        assert_eq!(r.get("error"), Some(&s("message after @mention is empty")));
    }

    #[test]
    fn queue_priority_and_counts() {
        let items = J::Arr(vec![
            item("a-2", "reply", "open", "2026-01-01"),
            item("a-1", "approval", "open", "2026-01-02"),
            item("a-3", "question", "resolved", "2026-01-01"),
            item("a-4", "failed", "open", "2026-01-01"),
        ]);
        let case = obj(vec![("kind", s("attention_queue")),
            ("containerError", J::Null), ("items", items.clone())]);
        let r = check_case(&case).unwrap();
        assert_eq!(r.get("value"),
            Some(&J::Arr(vec![J::Num(1.0), J::Num(3.0), J::Num(0.0)])));
        let case = obj(vec![("kind", s("attention_counts")),
            ("containerError", J::Null), ("items", items)]);
        let v = check_case(&case).unwrap();
        let v = v.get("value").unwrap();
        assert_eq!(v.get("needs_count"), Some(&J::Num(2.0)));
        assert_eq!(v.get("reply_count"), Some(&J::Num(1.0)));
        assert_eq!(v.get("total_open"), Some(&J::Num(3.0)));
    }

    #[test]
    fn dismiss_and_decide_guards() {
        let case = obj(vec![("kind", s("dismiss")),
            ("item", item("a-1", "approval", "open", "2026-01-01")),
            ("attentionId", fld(s("a-1"), "a-1"))]);
        let r = check_case(&case).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("BlockedError")));
        assert_eq!(r.get("error"), Some(&s(
            "approval a-1 cannot be ignored; it must be decided")));
        // 部分批准禁止
        let mut it = item("a-1", "approval", "open", "2026-01-01");
        if let J::Obj(ref mut m) = it {
            m.retain(|(k, _)| k != "items");
            m.push(("items".into(),
                fld(J::Arr(vec![s("p1"), s("p2")]), "['p1', 'p2']")));
        }
        let case = obj(vec![("kind", s("decide")), ("item", it),
            ("attentionId", fld(s("a-1"), "a-1")),
            ("approved", fld(J::Bool(true), "True")),
            ("itemIds", obj(vec![
                ("present", J::Bool(true)), ("truthy", J::Bool(true)),
                ("named", J::Arr(vec![s("p1")]))])),
            ("namedRepr", s("['p1']")), ("partsRepr", s("['p1', 'p2']")),
            ("partsError", J::Null),
            ("partsElements", J::Arr(vec![s("p1"), s("p2")])),
            ("partsLen", J::Num(2.0))]);
        let r = check_case(&case).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("PartialApprovalError")));
    }

    #[test]
    fn add_attention_guard_order() {
        // 未知类型先于 title；failed 手工禁止
        let case = |ty: &str, title: &str| obj(vec![
            ("kind", s("add_attention")),
            ("type", fr(s(ty), ty, &format!("'{ty}'"))),
            ("title", fld(s(title), title)),
            ("items", obj(vec![("present", J::Bool(false)),
                ("truthy", J::Bool(false)), ("named", J::Null)])),
            ("task", obj(vec![("lookup", s("none")),
                ("state", obj(vec![("present", J::Bool(false))]))])),
        ]);
        let r = check_case(&case("bogus", "")).unwrap();
        assert_eq!(r.get("error"), Some(&s("unknown attention type: 'bogus'")));
        let r = check_case(&case("failed", "x")).unwrap();
        assert_eq!(r.get("error"), Some(&s(
            "failed items are raised by fail(), not manually")));
        let r = check_case(&case("question", "  hi ")).unwrap();
        assert_eq!(r.get("value").unwrap().get("title"), Some(&s("hi")));
    }

    #[test]
    fn raise_failed_dedup() {
        let case = |items: J| obj(vec![
            ("kind", s("raise_failed")),
            ("taskIsDict", J::Bool(true)), ("taskTypeName", s("dict")),
            ("taskId", fld(s("t-1"), "t-1")),
            ("containerError", J::Null), ("items", items),
        ]);
        // 无 open failed -> raise；已有 -> skip；closed/other-task 不算
        let r = check_case(&case(J::Arr(vec![]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("raise")));
        let r = check_case(&case(J::Arr(vec![
            item("a-1", "failed", "open", "2026-01-01")]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("skip")));
        let r = check_case(&case(J::Arr(vec![
            item("a-1", "failed", "resolved", "2026-01-01"),
            item("a-2", "question", "open", "2026-01-01")]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("raise")));
        // task 缺 id 先于容器错误抛 KeyError
        let case = obj(vec![
            ("kind", s("raise_failed")),
            ("taskIsDict", J::Bool(true)), ("taskTypeName", s("dict")),
            ("taskId", obj(vec![("present", J::Bool(false))])),
            ("containerError", obj(vec![
                ("errorType", s("AttributeError")),
                ("error", s("boom")), ("hasErrorKey", J::Bool(false))])),
            ("items", J::Arr(vec![])),
        ]);
        let r = check_case(&case).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("KeyError")));
        assert_eq!(r.get("error"), Some(&s("'id'")));
    }

    #[test]
    fn wake_after_attention_routes() {
        let absent = obj(vec![("present", J::Bool(false))]);
        let lookup = |status: &str, state: Option<&str>| obj(vec![
            ("status", s(status)), ("error", J::Null),
            ("isDict", J::Bool(status == "ok")),
            ("typeName", s(if status == "ok" { "dict" } else { "NoneType" })),
            ("id", if status == "ok" { fld(s("t-1"), "t-1") } else { absent.clone() }),
            ("state", match state {
                Some(v) => fld(s(v), v),
                None => absent.clone(),
            }),
        ]);
        let child = |parent: &str, state: &str| obj(vec![
            ("isDict", J::Bool(true)), ("typeName", s("dict")),
            ("parent", fld(s(parent), parent)),
            ("state", fld(s(state), state)),
        ]);
        let case = |status: &str, state: Option<&str>, items: J,
                    children: J| obj(vec![
            ("kind", s("wake_after_attention")),
            ("itemIsDict", J::Bool(true)), ("itemTypeName", s("dict")),
            ("itemTaskId", fld(s("t-1"), "t-1")),
            ("taskIdTruthyError", J::Null),
            ("lookup", lookup(status, state)),
            ("containerError", J::Null), ("items", items),
            ("childrenContainerError", J::Null), ("children", children),
        ]);
        // task 不存在 -> noop（不查条目）
        let r = check_case(&case("none", None,
            J::Arr(vec![item("a-1", "approval", "open", "2026-01-01")]),
            J::Arr(vec![]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("noop")));
        // 仍有 open approval -> touch_blocked（children 畸形不查）
        let bad_child = obj(vec![
            ("isDict", J::Bool(false)), ("typeName", s("list")),
            ("parent", absent.clone()), ("state", absent.clone())]);
        let r = check_case(&case("ok", Some("waiting"),
            J::Arr(vec![item("a-1", "approval", "open", "2026-01-01")]),
            J::Arr(vec![bad_child]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("touch_blocked")));
        // waiting 无 unsettled -> queue；有 unsettled -> touch
        let r = check_case(&case("ok", Some("waiting"), J::Arr(vec![]),
            J::Arr(vec![child("t-1", "completed")]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("queue")));
        let r = check_case(&case("ok", Some("waiting"), J::Arr(vec![]),
            J::Arr(vec![child("t-1", "running")]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("touch")));
        // 非 waiting -> touch（不查 children）
        let r = check_case(&case("ok", Some("paused"), J::Arr(vec![]),
            J::Arr(vec![child("t-1", "running")]))).unwrap();
        assert_eq!(r.get("value"), Some(&s("touch")));
    }
    #[test]
    fn branch_ops_plan() {
        let btask = |identity: f64, id: &str, parent: J, state: &str| obj(vec![
            ("isDict", J::Bool(true)), ("typeName", s("dict")),
            ("identity", J::Num(identity)),
            ("id", fld(s(id), id)),
            ("parent", fld(parent.clone(),
                           if let J::Str(t) = &parent { t } else { "None" })),
            ("state", fld(s(state), state)),
            ("goalContractNotNone", J::Bool(false)),
            ("goalStepNotNone", J::Bool(false)),
        ]);
        let bitem = |identity: f64, id: &str, ty: &str, tid: &str,
                     state: &str| obj(vec![
            ("isDict", J::Bool(true)), ("typeName", s("dict")),
            ("identity", J::Num(identity)),
            ("state", fld(s(state), state)), ("type", fld(s(ty), ty)),
            ("created_at", fld(s("2026-01-01"), "2026-01-01")),
            ("id", fld(s(id), id)), ("task_id", fld(s(tid), tid)),
            ("items", fld(J::Arr(vec![]), "[]")),
        ]);
        // p(waiting) <- root(waiting) <- child(failed) <- grand(completed);
        // sibling(completed) 同父 p: cancel 后 p 无 active/failed 子、
        // 无 decision -> wake_parent
        let tasks = J::Arr(vec![
            btask(0.0, "p", J::Null, "waiting"),
            btask(1.0, "t-1", s("p"), "waiting"),
            btask(2.0, "t-2", s("t-1"), "failed"),
            btask(3.0, "t-3", s("t-2"), "completed"),
            btask(4.0, "t-4", s("p"), "completed"),
        ]);
        let items = J::Arr(vec![
            bitem(0.0, "a-1", "approval", "t-2", "open"),
            bitem(1.0, "a-2", "failed", "t-2", "open"),
            bitem(2.0, "a-3", "reply", "t-1", "resolved"),
        ]);
        let base = |kind: &str, tasks: J, items: J| obj(vec![
            ("kind", s(kind)),
            ("taskId", fld(s("t-1"), "t-1")),
            ("root", tasks.clone().get("x").cloned().unwrap_or_else(|| {
                if let J::Arr(a) = &tasks { a[1].clone() } else { J::Null }
            })),
            ("rootIndex", J::Num(1.0)),
            ("tasksError", J::Null), ("tasks", tasks),
            ("containerError", J::Null), ("items", items),
        ]);
        let mut cancel = base("branch_cancel", tasks.clone(), items.clone());
        if let J::Obj(ref mut m) = cancel {
            m.push(("parentLookup".into(), obj(vec![
                ("status", s("ok")), ("error", J::Null),
                ("index", J::Num(0.0)), ("truthyError", J::Null),
                ("parentTruthy", J::Bool(true)),
            ])));
        }
        let r = check_case(&cancel).unwrap();
        let v = r.get("value").unwrap();
        assert_eq!(v.get("returned"),
                   Some(&J::Arr(vec![J::Num(1.0), J::Num(2.0)])));
        let steps = match v.get("steps") {
            Some(J::Arr(a)) => a.clone(),
            _ => panic!("steps"),
        };
        assert_eq!(steps.len(), 3);
        assert_eq!(steps[1].get("close"),
                   Some(&J::Arr(vec![J::Num(0.0), J::Num(1.0)])));
        assert_eq!(steps[2].get("op"), Some(&s("wake_parent")));
        // resume 被 open approval 拒（首个命中文案逐字）
        let r = check_case(&base("branch_resume", tasks.clone(),
                                 items.clone())).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("BlockedError")));
        assert_eq!(r.get("error"), Some(&s(
            "approval a-1 on task t-2 must be settled before resume")));
        // resume 无 approval: 逆序 child(failed)->queued 关 failed,
        // root(waiting) 子 queued 未 settled 不动
        let items2 = J::Arr(vec![
            bitem(1.0, "a-2", "failed", "t-2", "open")]);
        let r = check_case(&base("branch_resume", tasks.clone(), items2))
            .unwrap();
        let v = r.get("value").unwrap();
        assert_eq!(v.get("returned"), Some(&J::Arr(vec![J::Num(2.0)])));
        // reassign: goal 守卫拒 / 正常 running->queued + takeover 选关
        let reassign = |tasks: J, items: J| {
            let mut c = base("branch_reassign", tasks, items);
            if let J::Obj(ref mut m) = c {
                m.push(("newOwner".into(), fr(s(" 小红 "), " 小红 ", "' 小红 '")));
                m.push(("rootChannelId".into(), fr(s("ch-1"), "ch-1", "'ch-1'")));
                m.push(("channelError".into(), J::Null));
                m.push(("channelIsDict".into(), J::Bool(true)));
                m.push(("channelTypeName".into(), s("dict")));
                m.push(("members".into(),
                        fld(J::Arr(vec![s("lead"), s("小红")]),
                            "['lead', '小红']")));
            }
            c
        };
        let mut goal_tasks = tasks.clone();
        if let J::Arr(ref mut a) = goal_tasks {
            if let J::Obj(ref mut m) = a[2] {
                m.retain(|(k, _)| k != "goalStepNotNone");
                m.push(("goalStepNotNone".into(), J::Bool(true)));
            }
        }
        let r = check_case(&reassign(goal_tasks, J::Arr(vec![]))).unwrap();
        assert_eq!(r.get("error"), Some(&s(
            "immutable goal plan cannot be reassigned in place")));
        let run_tasks = J::Arr(vec![
            btask(0.0, "p", J::Null, "waiting"),
            btask(1.0, "t-1", s("p"), "running"),
            btask(2.0, "t-2", s("t-1"), "completed"),
        ]);
        let takeover = J::Arr(vec![
            bitem(0.0, "a-9", "takeover", "t-1", "open"),
            bitem(1.0, "a-8", "approval", "t-1", "open"),
        ]);
        let r = check_case(&reassign(run_tasks, takeover)).unwrap();
        let v = r.get("value").unwrap();
        assert_eq!(v.get("newOwner"), Some(&s("小红")));
        assert_eq!(v.get("closeTakeover"),
                   Some(&J::Arr(vec![J::Num(0.0)])));
        // 自父环: 原 BFS 无限循环, plan 上限拒绝
        let cycle = J::Arr(vec![
            btask(0.0, "p", J::Null, "waiting"),
            btask(1.0, "t-1", s("t-1"), "running"),
        ]);
        let r = check_case(&base("branch_resume", cycle, J::Arr(vec![])))
            .unwrap();
        assert_eq!(r.get("errorType"), Some(&s("StoreCorruptError")));
        // 根终态守卫先于 BFS
        let term = J::Arr(vec![
            btask(0.0, "p", J::Null, "waiting"),
            btask(1.0, "t-1", s("p"), "completed"),
        ]);
        let r = check_case(&base("branch_resume", term, J::Arr(vec![])))
            .unwrap();
        assert_eq!(r.get("error"), Some(&s(
            "task t-1 is already completed")));
    }

    #[test]
    fn after_child_terminal_plan() {
        let absent = obj(vec![("present", J::Bool(false))]);
        let ctask = |parent: J, state: &str| obj(vec![
            ("isDict", J::Bool(true)), ("typeName", s("dict")),
            ("parent", fld(parent.clone(),
                           if let J::Str(t) = &parent { t } else { "None" })),
            ("state", fld(s(state), state)),
        ]);
        // p(waiting) <- t-1(completed) + t-2(sibling): 无 active/
        // failed/decision -> wakeParent=0
        let case = |sibling_state: &str, items: J| obj(vec![
            ("kind", s("after_child_terminal")),
            ("childIsDict", J::Bool(true)), ("childTypeName", s("dict")),
            ("childParent", fld(s("p"), "p")),
            ("parentTruthyError", J::Null),
            ("parentTruthy", J::Bool(true)),
            ("lookup", obj(vec![
                ("status", s("ok")), ("error", J::Null),
                ("index", J::Num(0.0)), ("isDict", J::Bool(true)),
                ("typeName", s("dict")),
                ("id", fld(s("p"), "p")),
                ("state", fld(s("waiting"), "waiting")),
            ])),
            ("tasksError", J::Null),
            ("tasks", J::Arr(vec![
                ctask(J::Null, "waiting"),
                ctask(s("p"), "completed"),
                ctask(s("p"), sibling_state),
            ])),
            ("containerError", J::Null), ("items", items),
        ]);
        let wake = |r: &J| r.get("value")
            .and_then(|v| v.get("wakeParent")).cloned();
        let r = check_case(&case("completed", J::Arr(vec![]))).unwrap();
        assert_eq!(wake(&r), Some(J::Num(0.0)));
        // active 兄弟 / failed 兄弟 / open approval 均不唤醒;
        // failed 命中时 decision 畸形条目不求值
        let r = check_case(&case("running", J::Arr(vec![]))).unwrap();
        assert_eq!(wake(&r), Some(J::Null));
        let bad_item = obj(vec![
            ("isDict", J::Bool(true)), ("typeName", s("dict")),
            ("state", fld(s("open"), "open")), ("type", absent.clone()),
            ("created_at", absent.clone()), ("id", absent.clone()),
            ("task_id", fld(s("p"), "p")), ("items", absent.clone()),
        ]);
        let r = check_case(&case("failed",
                                 J::Arr(vec![bad_item.clone()]))).unwrap();
        assert_eq!(wake(&r), Some(J::Null));
        let r = check_case(&case("completed",
                                 J::Arr(vec![bad_item]))).unwrap();
        assert_eq!(r.get("errorType"), Some(&s("KeyError")));
        assert_eq!(r.get("error"), Some(&s("'type'")));
        // parent_id 为假 -> noop 不查 lookup; child 缺 parent 必抛
        let mut c = case("completed", J::Arr(vec![]));
        if let J::Obj(ref mut m) = c {
            m.retain(|(k, _)| k != "childParent" && k != "parentTruthy");
            m.push(("childParent".into(), fld(J::Null, "None")));
            m.push(("parentTruthy".into(), J::Bool(false)));
        }
        let r = check_case(&c).unwrap();
        assert_eq!(wake(&r), Some(J::Null));
        let mut c = case("completed", J::Arr(vec![]));
        if let J::Obj(ref mut m) = c {
            m.retain(|(k, _)| k != "childParent");
            m.push(("childParent".into(), absent.clone()));
        }
        let r = check_case(&c).unwrap();
        assert_eq!(r.get("error"), Some(&s("'parent'")));
    }

}
