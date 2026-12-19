// prepare.rs: dispatch-prepare / refill-plan 纯判定 (console-core
// prepare-check / refill-check --stdin, 2026-12-19 工部路A 建、
// 补位续批B 全量矩阵零不一致后切单判定, 零依赖, 不碰文件/时钟/账本)。
//
// 生产判定唯一来源在此: Python 只提取事实+组装文案+落盘 (唯一写者
// 仍 Python mutate_ledger), _prepare_decide / _refill_decide /
// _family_quota_decide 仅供 PREPARE/REFILL_RUST_CHECK=0 回滚
// (降级非等价明标) 与矩阵对照。预检阻塞原因文案随判定一并返回
// (precheckMessages), refill 跳过 detail (依赖/写锁/审查负载) 同。Python 只做副作用与事实提取: 读账本/quota-live/
// seat-bindings 文件、席位/名册白名单与任务书存在性、kill switch
// 文件存在性、时间解析 (epoch/年龄秒)、绑定真相源指纹复算 (与生成端
// 共用 bindings_fingerprint 防漂移)、任务书路径/指纹/当日等同性、
// 写锁路径规范化 (normalize_lock 含仓相对转换)。判定逻辑全在此:
// 可派状态/暂停/独占领取活跃与过期/待批准/kill+单日上限/家族额度
// 预检 (不同席/不同家族/通道 Codex 禁/绑定真相源一致性/额度真读
// 年龄与剩余)/幂等合取/准备中 claim 新鲜度; refill 的 gap/want、
// 池过滤排序、逐项跳过顺序 (待批准→暂停→已领取→预检→依赖→写锁→
// 审查容量→名额) 与占用演化。真 claim token 永不传入: 只传账本内
// token_hash 与所给 token 的 sha256 (同 claim-check 口径)。
// 单独验证: 随 cargo test 跑本文件 #[cfg(test)]。

use crate::claim::is_paused_fields;
use crate::J;
use std::collections::BTreeMap;

pub const QUOTA_MAX_AGE_SEC: i64 = 26 * 3600;
pub const PREPARE_CLAIM_STALE_SEC: i64 = 600;

// ---------------------------------------------------------------- J 取值
fn get<'a>(doc: &'a J, key: &str) -> Option<&'a J> {
    doc.get(key)
}
fn req_str(doc: &J, key: &str) -> Result<String, String> {
    match get(doc, key) {
        Some(J::Str(v)) => Ok(v.clone()),
        _ => Err(format!("{key} 须为字符串")),
    }
}
fn opt_str(doc: &J, key: &str) -> Result<Option<String>, String> {
    match get(doc, key) {
        None | Some(J::Null) => Ok(None),
        Some(J::Str(v)) => Ok(Some(v.clone())),
        _ => Err(format!("{key} 须为字符串或 null")),
    }
}
fn req_bool(doc: &J, key: &str) -> Result<bool, String> {
    match get(doc, key) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("{key} 须为布尔")),
    }
}
fn req_i64(doc: &J, key: &str) -> Result<i64, String> {
    match get(doc, key) {
        Some(J::Num(n)) if n.is_finite() && n.fract() == 0.0 => Ok(*n as i64),
        _ => Err(format!("{key} 须为整数")),
    }
}
fn opt_i64(doc: &J, key: &str) -> Result<Option<i64>, String> {
    match get(doc, key) {
        None | Some(J::Null) => Ok(None),
        Some(J::Num(n)) if n.is_finite() && n.fract() == 0.0 => Ok(Some(*n as i64)),
        _ => Err(format!("{key} 须为整数或 null")),
    }
}
fn req_obj<'a>(doc: &'a J, key: &str) -> Result<&'a J, String> {
    match get(doc, key) {
        Some(v @ J::Obj(_)) => Ok(v),
        _ => Err(format!("{key} 须为对象")),
    }
}
fn fields_pairs(doc: &J, key: &str) -> Result<Vec<(String, String)>, String> {
    match get(doc, key) {
        Some(J::Arr(items)) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                match item {
                    J::Arr(pair) if pair.len() == 2 => match (&pair[0], &pair[1]) {
                        (J::Str(k), J::Str(v)) => out.push((k.clone(), v.clone())),
                        _ => return Err(format!("{key} 每项须为 [字符串, 字符串]")),
                    },
                    _ => return Err(format!("{key} 每项须为 [字符串, 字符串]")),
                }
            }
            Ok(out)
        }
        _ => Err(format!("{key} 须为 [[k,v],...] 数组")),
    }
}
fn str_list(doc: &J, key: &str) -> Result<Vec<String>, String> {
    match get(doc, key) {
        Some(J::Arr(items)) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                match item {
                    J::Str(v) => out.push(v.clone()),
                    _ => return Err(format!("{key} 每项须为字符串")),
                }
            }
            Ok(out)
        }
        _ => Err(format!("{key} 须为字符串数组")),
    }
}
/// 事实提取端已把标量统一成字符串或 null; 缺失按空串 (同 Python .get or "")。
fn raw_str(doc: &J, key: &str) -> String {
    match get(doc, key) {
        Some(J::Str(v)) => v.clone(),
        _ => String::new(),
    }
}
fn raw_opt_str(doc: &J, key: &str) -> Option<String> {
    match get(doc, key) {
        Some(J::Str(v)) if !v.is_empty() => Some(v.clone()),
        _ => None,
    }
}

/// 字符串原样 (含空串): slug/role 文案与 by_role 键同 Python 原判定,
/// 空串印空、缺失印 None, 不混同 (补位续批B矩阵)。
fn raw_present_str(doc: &J, key: &str) -> Option<String> {
    match get(doc, key) {
        Some(J::Str(v)) => Some(v.clone()),
        _ => None,
    }
}

// ---------------------------------------------------------------- 规范化
/// Python str.strip 口径: isspace 含 \x1c-\x1f 而 Rust is_whitespace
/// 不含 (补位续批B矩阵: 状态/席名带 \x1c 时 Python strip 放行、
/// Rust trim 拒绝)。状态解析/席名/家族规范化共用。
pub fn py_trim(v: &str) -> &str {
    v.trim_matches(|ch: char| {
        ch.is_whitespace() || matches!(ch, '\u{1c}'..='\u{1f}')
    })
}

/// 与 execution_loop._norm_family 同口径: 去空白与 -_/、小写、剥后缀。
pub fn norm_family(v: &str) -> String {
    let mut t: String = py_trim(v)
        .to_lowercase()
        .chars()
        .filter(|ch| {
            !ch.is_whitespace()
                && !matches!(ch, '-' | '_' | '/' | '\u{1c}'..='\u{1f}')
        })
        .collect();
    for suf in ["连接", "family", "家族"] {
        if let Some(stripped) = t.strip_suffix(suf) {
            t = stripped.to_string();
        }
    }
    t
}

const PROVIDER_ALIASES: &[(&str, &str)] = &[
    ("minimax", "minimax"), ("minimaxcode", "minimax"), ("minimaxm4", "minimax"),
    ("glm", "glm"), ("glm53", "glm"), ("zai", "glm"), ("zaiglm", "glm"),
    ("kimi", "kimi"), ("kimicode", "kimi"),
    ("opencodego", "opencode-go"), ("opencode", "opencode-go"),
    ("qoder", "qoder"), ("qodercn", "qoder-cn"),
    ("zcode", "zcode"), ("codex", "codex"), ("codexcli", "codex"),
    ("antigravity", "antigravity"), ("agy", "antigravity"),
    ("geminicli", "gemini-cli"), ("claudecode", "claude-code"),
];

pub fn norm_provider(v: &str) -> String {
    let t = norm_family(v);
    for (k, canon) in PROVIDER_ALIASES {
        if t == *k {
            return canon.to_string();
        }
    }
    t
}

const FAMILY_KEY_ALIASES: &[(&str, &str)] = &[
    ("glm", "glm"), ("minimax", "minimax"), ("kimi", "kimi"), ("codex", "codex"),
    ("antigravity", "antigravity"), ("反重力", "antigravity"),
    ("gemini", "antigravity"), ("googlegemini", "antigravity"),
    ("googlegemini（反重力）", "antigravity"), ("agy", "antigravity"),
    ("muse", "muse-host"), ("muse本体", "muse-host"), ("musehost", "muse-host"),
    ("claudecode", "claude-code"), ("geminicli", "gemini-cli"),
];

pub fn family_key(v: &str) -> String {
    let t = norm_family(v);
    for (k, canon) in FAMILY_KEY_ALIASES {
        if t == *k {
            return canon.to_string();
        }
    }
    norm_provider(v)
}

/// 与 scripts/seat_bindings.py PROVIDER_FAMILY 同表 (通道→家族)。
const PROVIDER_FAMILY: &[(&str, &str)] = &[
    ("glm", "GLM"), ("minimax", "MiniMax"),
    ("antigravity", "Google Gemini（反重力）"), ("muse-host", "Muse 本体"),
    ("kimi", "Kimi"), ("codex", "Codex"), ("claude-code", "Claude Code"),
    ("gemini-cli", "Gemini CLI"), ("qoder", "Qoder"), ("qoder-cn", "Qoder CN"),
    ("zcode", "ZCode"), ("opencode-go", "OpenCode Go"),
];

fn provider_family(provider_norm: &str) -> Option<&'static str> {
    PROVIDER_FAMILY
        .iter()
        .find(|(k, _)| *k == provider_norm)
        .map(|(_, v)| *v)
}

const BINDING_SEAT_ALIASES: &[(&str, &str)] = &[
    ("工部一席", "gongbu-1"), ("工部二席", "gongbu-2"),
    ("中书一席", "zhongshu-1"), ("中书二席", "zhongshu-2"),
    ("兵部一席", "bingbu-1"), ("兵部二席", "bingbu-2"),
    ("吏部", "libu-li"), ("礼部", "libu-li2"),
];

// ---------------------------------------------------------------- 家族/额度预检
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PrecheckResult {
    /// 阻塞机器码, 顺序与 Python _family_quota_decide 逐条一致; 空=放行。
    pub codes: Vec<&'static str>,
    /// 与 codes 平行的阻塞原因文案 (单判定后 Python 不再重判生成文案)。
    pub messages: Vec<String>,
    /// 绑定未核实席数 (只明标不单独拦, 同 Python detail.unverified)。
    pub unverified: usize,
    /// 状态字段与证据不一致席数 (detail.inconsistent)。
    pub inconsistent: usize,
}

impl PrecheckResult {
    fn push(&mut self, code: &'static str, message: String) {
        self.codes.push(code);
        self.messages.push(message);
    }
}

/// meta 事实 (source/errorType) 由 Python 提取随判定送入, 只供文案。
fn meta_str(meta: Option<&J>, key: &str) -> String {
    let v = meta.map(|m| raw_str(m, key)).unwrap_or_default();
    if key == "errorType" && v.is_empty() {
        "未知错误".into()
    } else {
        v
    }
}

fn quota_remain(entry: &J) -> Option<f64> {
    // 与 execution_loop._quota_remain 同口径: lanes remain_* / raw limits
    // remaining / 顶层 remaining 类字段的真读数取最小; 无可读数=None。
    let mut vals: Vec<f64> = Vec::new();
    if let Some(J::Arr(lanes)) = get(entry, "lanes") {
        for lane in lanes {
            if matches!(lane, J::Obj(_)) {
                for k in ["remain_week_pct", "remain_5h_pct", "remain_pct"] {
                    if let Some(J::Num(n)) = get(lane, k) {
                        vals.push(*n);
                    }
                }
            }
        }
    }
    let limits = get(entry, "raw")
        .and_then(|raw| get(raw, "data"))
        .and_then(|data| get(data, "limits"));
    if let Some(J::Arr(limits)) = limits {
        for lim in limits {
            if matches!(lim, J::Obj(_)) {
                if let Some(J::Num(n)) = get(lim, "remaining") {
                    vals.push(*n);
                }
            }
        }
    }
    for k in ["remaining", "remain_pct", "remaining_pct", "balance"] {
        if let Some(J::Num(n)) = get(entry, k) {
            vals.push(*n);
        }
    }
    vals.into_iter().reduce(f64::min)
}

struct SeatFacts {
    slug: Option<String>,
    role: Option<String>,
    family: String,
    channel: Option<String>,
    claimed_provider: Option<String>,
    verification_status: Option<String>,
    binding_verified: bool,
    verified_at_ok: bool,
}

fn parse_seats(bindings: &J) -> Vec<SeatFacts> {
    let mut out = Vec::new();
    if let Some(J::Arr(seats)) = get(bindings, "seats") {
        for seat in seats {
            if !matches!(seat, J::Obj(_)) {
                continue;
            }
            out.push(SeatFacts {
                slug: raw_present_str(seat, "slug"),
                role: raw_present_str(seat, "role"),
                family: raw_str(seat, "family"),
                channel: raw_opt_str(seat, "channel"),
                claimed_provider: raw_opt_str(seat, "claimedProvider"),
                verification_status: raw_opt_str(seat, "verificationStatus"),
                binding_verified: matches!(get(seat, "bindingVerified"), Some(J::Bool(true))),
                verified_at_ok: matches!(get(seat, "verifiedAtOk"), Some(J::Bool(true))),
            });
        }
    }
    out
}

/// 绑定真相源一致性判定 (execution_loop._seat_binding_decide 同口径)。
/// 指纹状态/生成年龄由 Python 提取 (指纹复算与生成端共用实现、时间解析),
/// 其余解析席位/字段一致性/家族冲突全在此判。
fn binding_codes(
    bindings: &J,
    meta: Option<&J>,
    owner: &str,
    reviewer: &str,
    och: &str,
    rch: &str,
    ofam_raw: &str,
    rfam_raw: &str,
    result: &mut PrecheckResult,
) {
    let source = meta_str(meta, "source");
    match raw_str(bindings, "state").as_str() {
        "missing" => {
            result.push("bindings_missing", format!(
                "绑定缺失：席位绑定真相源不存在（{source}），先跑 seat_bindings.py generate 生成，不凭入账自报放行"));
            return;
        }
        "unreadable" => {
            result.push("bindings_unreadable", format!(
                "绑定缺失：席位绑定真相源不可读/不可解析（{}），不凭入账自报放行",
                meta_str(meta, "errorType")));
            return;
        }
        "bad_structure" => {
            result.push("bindings_bad_structure",
                "绑定缺失：席位绑定真相源结构不对（缺 seats 列表），不凭入账自报放行".into());
            return;
        }
        _ => {}
    }
    match raw_str(bindings, "fingerprintState").as_str() {
        "missing" => result.push("fingerprint_missing",
            "绑定真相源指纹缺失：fingerprint 缺失/为空，疑手改或删指纹绕检出；重跑 seat_bindings.py generate 后再派，不凭入账自报放行".into()),
        "mismatch" => result.push("fingerprint_mismatch",
            "绑定真相源指纹不符：复算指纹与文件内 fingerprint 不一致，疑手改真相源；重跑 seat_bindings.py generate 后再派，不凭入账自报放行".into()),
        _ => {}
    }
    match opt_i64(bindings, "generatedAgeSec").unwrap_or(None) {
        None => result.push("generated_at_missing",
            "绑定真相源缺 generatedAt，绑定年龄不可判定，不放行".into()),
        Some(age) if age < -300 => result.push("generated_in_future",
            "绑定真相源 generatedAt 在未来，绑定不可信，不放行".into()),
        Some(age) if age > QUOTA_MAX_AGE_SEC => result.push("generated_stale",
            format!("绑定真相源已 {:.1} 小时未重新生成（>{} 小时），旧绑定不装现状；重跑 seat_bindings.py generate 后再派",
                    age as f64 / 3600.0, QUOTA_MAX_AGE_SEC / 3600)),
        _ => {}
    }
    let seats = parse_seats(bindings);
    // by_slug 后写覆盖 (同 Python dict); by_role 保序。
    let mut by_slug: BTreeMap<&str, usize> = BTreeMap::new();
    for (i, seat) in seats.iter().enumerate() {
        if let Some(slug) = &seat.slug {
            if !slug.is_empty() {
                by_slug.insert(slug.as_str(), i);
            }
        }
    }
    // 解析不到时带文案 (双席不明确/不在真相源两种, 同 Python resolve)。
    let resolve = |label: &str, name: &str, chan: &str| -> Result<usize, String> {
        let name = py_trim(name);
        if let Some(&i) = by_slug.get(name) {
            return Ok(i);
        }
        for (alias, slug) in BINDING_SEAT_ALIASES {
            if name == *alias {
                if let Some(&i) = by_slug.get(slug) {
                    return Ok(i);
                }
            }
        }
        let cands: Vec<usize> = seats
            .iter()
            .enumerate()
            .filter(|(_, s)| s.role.as_deref() == Some(name))
            .map(|(i, _)| i)
            .collect();
        if cands.len() == 1 {
            return Ok(cands[0]);
        }
        if cands.len() > 1 {
            let hit: Vec<usize> = cands
                .iter()
                .copied()
                .filter(|&i| {
                    let claimed = seats[i]
                        .claimed_provider
                        .as_deref()
                        .or(seats[i].channel.as_deref())
                        .unwrap_or("");
                    norm_provider(claimed) == chan
                })
                .collect();
            if hit.len() == 1 {
                return Ok(hit[0]);
            }
            let listing: Vec<String> = cands
                .iter()
                .map(|&i| format!("'{}={}'",
                    seats[i].slug.as_deref().unwrap_or("None"),
                    seats[i].claimed_provider.as_deref().unwrap_or("None")))
                .collect();
            return Err(format!(
                "绑定缺失：{label} {name} 为双席部门，真相源内[{}] 无一与入账通道 {} 唯一对应，席位不明确不猜（入账写明一席/二席或 slug）",
                listing.join(", "),
                if chan.is_empty() { "（缺失）" } else { chan }));
        }
        Err(format!(
            "绑定缺失：{label} {} 不在席位绑定真相源 14 席内，无法核绑定，不放行",
            if name.is_empty() { "（空）" } else { name }))
    };
    let mut resolved: [Option<usize>; 2] = [None, None];
    for (slot, label, name, chan, fam_raw) in [
        (0usize, "负责席", owner, och, ofam_raw),
        (1usize, "审查席", reviewer, rch, rfam_raw),
    ] {
        let idx = match resolve(label, name, chan) {
            Ok(i) => i,
            Err(msg) => {
                result.push("seat_unresolved", msg);
                continue;
            }
        };
        resolved[slot] = Some(idx);
        let seat = &seats[idx];
        let slug = seat.slug.as_deref().unwrap_or("None");
        let claimed = seat
            .claimed_provider
            .clone()
            .or_else(|| seat.channel.clone());
        // 核实状态三字段自洽才认已核实; 不自洽/未核实只计数明标不拦。
        let verified = seat.verification_status.as_deref() == Some("已核实")
            && seat.binding_verified
            && seat.verified_at_ok;
        let inconsistent = (seat.verification_status.as_deref() == Some("已核实") && !verified)
            || (seat.binding_verified
                && seat.verification_status.as_deref() != Some("已核实"))
            || (seat.verified_at_ok && !seat.binding_verified);
        if inconsistent {
            result.inconsistent += 1;
            result.unverified += 1;
        } else if !verified {
            result.unverified += 1;
        }
        let Some(claimed) = claimed else {
            result.push("binding_channel_missing", format!(
                "绑定缺失：{label} {slug} 真相源内无绑定通道，不放行"));
            continue;
        };
        if let (Some(channel), Some(claimed_provider)) =
            (&seat.channel, &seat.claimed_provider)
        {
            if norm_provider(channel) != norm_provider(claimed_provider) {
                result.push("channel_field_inconsistent", format!(
                    "字段不一致：{label} {slug} 真相源 channel={channel} ≠ claimedProvider={claimed_provider}，字段自相矛盾不放行"));
            }
        }
        match provider_family(&norm_provider(&claimed)) {
            Some(derived) => {
                if family_key(&seat.family) != family_key(derived) {
                    result.push("family_field_inconsistent", format!(
                        "家族字段不一致：{label} {slug} 真相源 family={} 与通道 {claimed} 推导家族 {derived} 不一致，字段自相矛盾不放行",
                        if seat.family.is_empty() { "（空）" } else { &seat.family }));
                }
            }
            None => {
                if !seat.family.is_empty() {
                    result.push("family_field_inconsistent", format!(
                        "家族字段不一致：{label} {slug} 通道 {claimed} 不在家族映射表内，family={} 无从推导，不猜家族不放行",
                        seat.family));
                }
            }
        }
        if !chan.is_empty() && norm_provider(&claimed) != chan {
            result.push("binding_channel_mismatch", format!(
                "绑定不一致：{label} {slug} 真相源通道 {claimed} ≠ 入账通道 {chan}，自报对不上不放行"));
        }
        if !fam_raw.is_empty() && family_key(fam_raw) != family_key(&claimed) {
            result.push("binding_family_mismatch", format!(
                "家族不一致：{label} {slug} 真相源家族 {} ≠ 入账家族 {fam_raw}，自报对不上不放行",
                if seat.family.is_empty() { &claimed } else { &seat.family }));
        }
    }
    if let (Some(o), Some(r)) = (resolved[0], resolved[1]) {
        if seats[o].slug.as_deref().is_some_and(|v| !v.is_empty())
            && seats[o].slug == seats[r].slug
        {
            result.push("same_seat_slug", format!(
                "负责席与审查席同席（真相源解析同为 {}），施工与审查不重叠不满足",
                seats[o].slug.as_deref().unwrap_or("None")));
        }
        let o_claimed = seats[o]
            .claimed_provider
            .as_deref()
            .or(seats[o].channel.as_deref());
        let r_claimed = seats[r]
            .claimed_provider
            .as_deref()
            .or(seats[r].channel.as_deref());
        if let (Some(oc), Some(rc)) = (o_claimed, r_claimed) {
            if family_key(oc) == family_key(rc) {
                result.push("binding_family_conflict", format!(
                    "家族冲突：负责席 {} 与审查席 {} 真相源家族相同（{}），审查须不同家族",
                    seats[o].slug.as_deref().unwrap_or("None"),
                    seats[r].slug.as_deref().unwrap_or("None"),
                    if seats[o].family.is_empty() { oc } else { &seats[o].family }));
            }
        }
    }
}

/// 家族/额度预检纯判定。item 为含 owner/reviewer/*FamilyRaw/*ChannelRaw
/// 的事实对象; quota/bindings 为 Python 提取的文件事实 (bindings=None
/// 表示未传真相源, 明标未验不拦, 同旧调用兼容)。
pub fn family_quota_precheck(
    item: &J,
    quota: &J,
    bindings: Option<&J>,
    quota_meta: Option<&J>,
    bindings_meta: Option<&J>,
) -> PrecheckResult {
    let mut result = PrecheckResult {
        codes: Vec::new(), messages: Vec::new(),
        unverified: 0, inconsistent: 0,
    };
    let owner = raw_str(item, "owner");
    let reviewer = raw_str(item, "reviewer");
    let (owner_t, reviewer_t) = (py_trim(&owner), py_trim(&reviewer));
    if owner_t.is_empty() || reviewer_t.is_empty() {
        result.push("owner_reviewer_missing",
            "负责席/审查席缺失，无法核施工与审查不同席".into());
    } else if owner_t == reviewer_t {
        result.push("owner_reviewer_same", format!(
            "负责席与审查席同席（{owner_t}），施工与审查不重叠不满足"));
    }
    let ofam_raw = raw_str(item, "ownerFamilyRaw");
    let rfam_raw = raw_str(item, "reviewerFamilyRaw");
    let (ofam, rfam) = (norm_family(&ofam_raw), norm_family(&rfam_raw));
    if ofam.is_empty() || rfam.is_empty() {
        result.push("family_missing",
            "家族信息缺失（须入账负责家族与审查家族），不猜家族".into());
    } else if ofam == rfam {
        result.push("family_same", format!(
            "负责家族与审查家族相同（{ofam_raw}），审查须不同家族"));
    }
    let och_raw = raw_str(item, "ownerChannelRaw");
    let rch_raw = raw_str(item, "reviewerChannelRaw");
    let (och, rch) = (norm_provider(&och_raw), norm_provider(&rch_raw));
    if och.is_empty() || rch.is_empty() {
        result.push("channel_missing",
            "通道信息缺失（须入账负责通道与审查通道），额度无从真读".into());
        return result;
    }
    let mut codex = false;
    for (label, ch) in [("负责通道", &och), ("审查通道", &rch)] {
        if ch == "codex" {
            result.push("codex_channel",
                format!("{label}为 Codex，禁走 Codex 通道"));
            codex = true;
        }
    }
    if codex {
        return result;
    }
    if let Some(bindings) = bindings {
        binding_codes(bindings, bindings_meta, &owner, &reviewer, &och, &rch,
                      &ofam_raw, &rfam_raw, &mut result);
    }
    let quota_source = meta_str(quota_meta, "source");
    match raw_str(quota, "state").as_str() {
        "missing" => {
            result.push("quota_missing", format!(
                "额度未知：quota-live 不存在（{quota_source}），查不到不编数"));
            return result;
        }
        "unreadable" => {
            result.push("quota_unreadable", format!(
                "额度未知：quota-live 不可读/不可解析（{}）",
                meta_str(quota_meta, "errorType")));
            return result;
        }
        "bad_structure" => {
            result.push("quota_bad_structure",
                "额度未知：quota-live 结构不对（缺 providers 列表）".into());
            return result;
        }
        _ => {}
    }
    if matches!(get(quota, "stale"), Some(J::Bool(true))) {
        result.push("quota_stale",
            "额度未知：quota-live 明标 stale，旧读数不装新鲜".into());
        return result;
    }
    match opt_i64(quota, "fetchedAgeSec").unwrap_or(None) {
        None => {
            result.push("quota_fetched_missing",
                "额度未知：quota-live 缺 fetched_at，读数年龄不可判定".into());
            return result;
        }
        Some(age) if age < -300 => {
            result.push("quota_fetched_future",
                "额度未知：quota-live fetched_at 在未来，读数不可信".into());
            return result;
        }
        Some(age) if age > QUOTA_MAX_AGE_SEC => {
            result.push("quota_fetched_stale", format!(
                "额度未知：quota-live 读数已 {:.1} 小时未刷新（>{} 小时），旧数不装现状",
                age as f64 / 3600.0, QUOTA_MAX_AGE_SEC / 3600));
            return result;
        }
        _ => {}
    }
    // provider 真读清单: 后写覆盖 (同 Python by_provider dict)。
    // provider 非字符串已由 Python 事实提取 str 化, 此处只认字符串。
    let mut by_provider: BTreeMap<String, &J> = BTreeMap::new();
    if let Some(J::Arr(providers)) = get(quota, "providers") {
        for entry in providers {
            if !matches!(entry, J::Obj(_)) {
                continue;
            }
            if let Some(J::Str(v)) = get(entry, "provider") {
                if !v.is_empty() {
                    by_provider.insert(norm_provider(v), entry);
                }
            }
        }
    }
    for (label, ch) in [("负责通道", &och), ("审查通道", &rch)] {
        let Some(entry) = by_provider.get(ch.as_str()) else {
            result.push("provider_missing", format!(
                "额度未知：{label} {ch} 不在 quota-live 真读清单内"));
            continue;
        };
        if !matches!(get(entry, "ok"), Some(J::Bool(true))) {
            result.push("provider_not_ok", format!(
                "额度未知：{label} {ch} quota-live ok≠true（待注册/未读到），不编数"));
            continue;
        }
        match quota_remain(entry) {
            None => result.push("remain_unknown", format!(
                "额度未知：{label} {ch} quota-live 无可读剩余额度数")),
            Some(remain) if remain <= 0.0 => result.push(
                "remain_exhausted", format!(
                    "额度耗尽：{label} {ch} 真读剩余最小值 {}≤0，不派发",
                    fmt_remain(remain))),
            _ => {}
        }
    }
    result
}

/// 剩余额度文案数字: 整数值按整数 (同 Python int str), -0.0 保号。
fn fmt_remain(remain: f64) -> String {
    if remain == 0.0 && remain.is_sign_negative() {
        return "-0.0".into();
    }
    if remain.fract() == 0.0 && remain.abs() < 9.0e15 {
        return format!("{}", remain as i64);
    }
    format!("{remain}")
}

// ---------------------------------------------------------------- prepare
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PrepareOutcome {
    Proceed,
    Idempotent,
    Reject {
        code: &'static str,
        precheck_codes: Vec<&'static str>,
        precheck_messages: Vec<String>,
    },
}

impl PrepareOutcome {
    pub fn code(&self) -> &'static str {
        match self {
            PrepareOutcome::Proceed => "proceed",
            PrepareOutcome::Idempotent => "idempotent",
            PrepareOutcome::Reject { code, .. } => code,
        }
    }
}

/// 微秒时刻事实: 字符串整数优先 (不经 f64), 兼容旧秒协议数字。
fn opt_us(doc: &J, us_key: &str, sec_key: &str) -> Option<i128> {
    match get(doc, us_key) {
        Some(J::Str(v)) => {
            if let Ok(n) = v.parse::<i128>() {
                return Some(n);
            }
        }
        Some(J::Num(n)) if n.is_finite() => return Some(*n as i128),
        _ => {}
    }
    opt_i64(doc, sec_key)
        .ok()
        .flatten()
        .map(|sec| sec as i128 * 1_000_000)
}

fn claim_state(item: &J, now_us: i128) -> (bool, bool) {
    // (active, expired): 有 token_hash 且到期微秒>now 微秒为活跃;
    // 有 hash 但到期缺失/已过为过期 (同 claim_active/claim_expired)。
    // 秒级截断曾把同秒内 +0.5s 活跃租约误判过期 (补位续批B矩阵),
    // 协议改 expiresAtUs/nowUs 微秒, 兼容旧 expiresAt/now 秒。
    let claim = get(item, "claim");
    let has_hash = claim
        .and_then(|c| opt_str(c, "tokenHash").ok().flatten())
        .map(|h| !h.is_empty())
        .unwrap_or(false);
    if !has_hash {
        return (false, false);
    }
    let expires = claim.and_then(|c| opt_us(c, "expiresAtUs", "expiresAt"));
    match expires {
        Some(exp) if exp > now_us => (true, false),
        _ => (false, true),
    }
}

fn guard_code(guard: &J) -> Result<Option<&'static str>, String> {
    // guard_block_reason 同序: 上限超硬顶 → kill switch → 单日已满。
    let limit = opt_i64(guard, "dailySpawnLimit")?;
    let hard_cap = req_i64(guard, "hardCap")?;
    if let Some(limit) = limit {
        if limit > hard_cap {
            return Ok(Some("daily_limit_over_hard_cap"));
        }
    }
    if req_bool(guard, "killOn")? {
        return Ok(Some("kill_switch_on"));
    }
    if let Some(limit) = limit {
        if req_i64(guard, "spawnedToday")? >= limit {
            return Ok(Some("daily_spawn_full"));
        }
    }
    Ok(None)
}

/// dispatch-prepare 纯判定。phase=pre 为锁外预检 (含家族额度预检),
/// phase=claim 为锁内 claim 复检 (含准备中 claim 新鲜度, 不重跑预检;
/// claim_expired 两阶段同拦——锁内补齐过期复检, 防预检后租约过期
/// 仍放行)。判定顺序与 Python _prepare_decide 逐项一致。
pub fn prepare_check(doc: &J) -> Result<PrepareOutcome, String> {
    let phase = req_str(doc, "phase")?;
    if phase != "pre" && phase != "claim" {
        return Err("phase 须为 pre 或 claim".into());
    }
    let now_us = opt_us(doc, "nowUs", "now")
        .ok_or_else(|| "now/nowUs 须为整数".to_string())?;
    let item = req_obj(doc, "item")?;
    let reject = |code: &'static str| {
        Ok(PrepareOutcome::Reject {
            code,
            precheck_codes: Vec::new(),
            precheck_messages: Vec::new(),
        })
    };
    let status = req_str(item, "status")?;
    if !matches!(status.as_str(), "待派" | "阻塞" | "封驳返工") {
        return reject("status_not_preparable");
    }
    let fields = fields_pairs(item, "fields")?;
    if is_paused_fields(fields.iter().map(|(k, v)| (k.as_str(), v.as_str()))) {
        return reject("paused");
    }
    let (active, expired) = claim_state(item, now_us);
    if active {
        let claim = req_obj(item, "claim")?;
        let token_hash = opt_str(claim, "tokenHash")?;
        let provided = opt_str(claim, "providedTokenHash")?;
        if provided != token_hash {
            return reject("claim_active_token_mismatch");
        }
    }
    if expired {
        return reject("claim_expired");
    }
    if req_bool(item, "pendingApproval")? {
        return reject("pending_approval");
    }
    let guard = req_obj(doc, "guard")?;
    if let Some(code) = guard_code(guard)? {
        return reject(code);
    }
    if phase == "pre" {
        let quota = req_obj(doc, "quota")?;
        let bindings = match get(doc, "bindings") {
            None | Some(J::Null) => None,
            Some(v @ J::Obj(_)) => Some(v),
            _ => return Err("bindings 须为对象或 null".into()),
        };
        let precheck = family_quota_precheck(
            item, quota, bindings,
            get(doc, "quotaMeta"), get(doc, "bindingsMeta"));
        if !precheck.codes.is_empty() {
            return Ok(PrepareOutcome::Reject {
                code: "family_quota_blocked",
                precheck_codes: precheck.codes,
                precheck_messages: precheck.messages,
            });
        }
    }
    let idem = req_obj(doc, "idempotent")?;
    let idempotent_hit = !req_bool(idem, "force")?
        && req_bool(idem, "dispatchable")?
        && status == "待派"
        && req_bool(idem, "taskPathSame")?
        && req_bool(idem, "seatsSame")?
        && req_bool(idem, "preparedToday")?
        && req_bool(idem, "fingerprintSame")?;
    if idempotent_hit {
        return Ok(PrepareOutcome::Idempotent);
    }
    if phase == "claim" {
        let pc = req_obj(doc, "prepareClaim")?;
        if req_bool(pc, "hasToken")? {
            if let Some(age) = opt_i64(pc, "ageSec")? {
                if age <= PREPARE_CLAIM_STALE_SEC {
                    return reject("prepare_in_progress");
                }
            }
        }
    }
    Ok(PrepareOutcome::Proceed)
}

// ---------------------------------------------------------------- refill
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RefillSkip {
    pub id: String,
    pub code: &'static str,
    pub precheck_codes: Vec<&'static str>,
    pub precheck_messages: Vec<String>,
    /// dependency_unmet 的未满足依赖 (文案 detail)。
    pub unmet: Vec<String>,
    /// lock_conflict 的 [锁, 被占锁, 占用承诺, 占用状态] 逐对。
    pub clash: Vec<[String; 4]>,
    /// review_capacity_full 的审查席/容量/现负载。
    pub reviewer: String,
    pub capacity: Option<i64>,
    pub load: i64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RefillOutcome {
    pub gap: i64,
    pub want: i64,
    pub daily_left: Option<i64>,
    pub recommend: Vec<String>,
    pub skipped: Vec<RefillSkip>,
}

fn lock_key(normalized: &str) -> String {
    // Python str.casefold 口径: 小写 + 展开 (ß→ss、连字、ς→σ)。
    // 补位续批B矩阵: ﬀoo 与 ffoo 须同锁冲突。
    let mut out = String::with_capacity(normalized.len());
    for ch in normalized.to_lowercase().chars() {
        match ch {
            'ß' => out.push_str("ss"),
            'ﬀ' => out.push_str("ff"),
            'ﬁ' => out.push_str("fi"),
            'ﬂ' => out.push_str("fl"),
            'ﬃ' => out.push_str("ffi"),
            'ﬄ' => out.push_str("ffl"),
            'ﬅ' | 'ﬆ' => out.push_str("st"),
            'ς' => out.push('σ'),
            _ => out.push(ch),
        }
    }
    out
}

pub fn locks_conflict(a_normalized: &str, b_normalized: &str) -> bool {
    let (ka, kb) = (lock_key(a_normalized), lock_key(b_normalized));
    if ka.is_empty() || kb.is_empty() {
        return false;
    }
    ka == kb
        || ka.starts_with(&format!("{kb}/"))
        || kb.starts_with(&format!("{ka}/"))
}

struct RefillItem<'a> {
    id: String,
    status: String,
    priority: f64,
    created_at: String,
    reviewer: String,
    raw: &'a J,
}

/// refill-plan 纯判定: gap/want、池过滤 (待派/封驳返工) 与排序
/// (优先级/创建时间/id)、逐项跳过顺序与占用演化 (写锁/审查负载/
/// 名额) 全在此; workers 真在跑计数、kill 文件、时间与文件事实
/// 由 Python 提取。顺序与 Python _refill_decide 逐项一致。
pub fn refill_check(doc: &J) -> Result<RefillOutcome, String> {
    let now_us = opt_us(doc, "nowUs", "now")
        .ok_or_else(|| "now/nowUs 须为整数".to_string())?;
    let target = req_i64(doc, "target")?;
    let running = req_i64(doc, "runningCount")?;
    let kill_on = req_bool(doc, "killOn")?;
    let limit = opt_i64(doc, "dailySpawnLimit")?;
    let spawned = req_i64(doc, "spawnedToday")?;
    let review_capacity = opt_i64(doc, "reviewCapacity")?;
    let quota = req_obj(doc, "quota")?;
    let bindings = match get(doc, "bindings") {
        None | Some(J::Null) => None,
        Some(v @ J::Obj(_)) => Some(v),
        _ => return Err("bindings 须为对象或 null".into()),
    };
    let items_raw = match get(doc, "items") {
        Some(J::Arr(items)) => items,
        _ => return Err("items 须为数组".into()),
    };
    let mut items: Vec<RefillItem> = Vec::with_capacity(items_raw.len());
    for raw in items_raw {
        if !matches!(raw, J::Obj(_)) {
            return Err("items 每项须为对象".into());
        }
        let priority = match get(raw, "priority") {
            Some(J::Num(n)) if n.is_finite() => *n,
            _ => return Err("items.priority 须为数字".into()),
        };
        items.push(RefillItem {
            id: req_str(raw, "id")?,
            status: req_str(raw, "status")?,
            priority,
            created_at: req_str(raw, "createdAt")?,
            reviewer: raw_str(raw, "reviewer"),
            raw,
        });
    }
    // target/running/limit/spawned 为外部 i64 (f64 as i64 饱和至 MIN/MAX),
    // 直接相减可溢出 (overflow-checks 下 abort); 饱和减保判定: 差为负 gap=0/
    // daily_left<=0 want=0, 差超上限钳 MAX 不影响 min 封顶。
    let gap = target.saturating_sub(running).max(0);
    let daily_left = limit.map(|l| l.saturating_sub(spawned));
    let want = if kill_on || daily_left.map(|d| d <= 0).unwrap_or(false) {
        0
    } else if let Some(left) = daily_left {
        gap.min(left)
    } else {
        gap
    };
    // 依赖状态图 (后写覆盖, 同 Python by_id) 与初始占用:
    // 在跑/待审写锁、待审审查负载。
    let mut status_by_id: BTreeMap<&str, &str> = BTreeMap::new();
    for item in &items {
        status_by_id.insert(item.id.as_str(), item.status.as_str());
    }
    // (规范化锁, 占用承诺id, 状态) 供 lock_conflict detail 文案。
    let mut held_locks: Vec<(String, String, String)> = Vec::new();
    let mut review_load: BTreeMap<String, i64> = BTreeMap::new();
    for item in &items {
        if matches!(item.status.as_str(), "在跑" | "待审") {
            for lock in str_list(item.raw, "locksNormalized")? {
                if !lock.is_empty() {
                    held_locks.push((lock, item.id.clone(),
                                     item.status.clone()));
                }
            }
        }
        if item.status == "待审" && !item.reviewer.is_empty() {
            *review_load.entry(item.reviewer.clone()).or_insert(0) += 1;
        }
    }
    let mut pool: Vec<&RefillItem> = items
        .iter()
        .filter(|i| matches!(i.status.as_str(), "待派" | "封驳返工"))
        .collect();
    pool.sort_by(|a, b| {
        a.priority
            .partial_cmp(&b.priority)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.created_at.cmp(&b.created_at))
            .then_with(|| a.id.cmp(&b.id))
    });
    let mut recommend: Vec<String> = Vec::new();
    let mut skipped: Vec<RefillSkip> = Vec::new();
    for item in pool {
        let mut skip = RefillSkip {
            id: item.id.clone(),
            code: "",
            precheck_codes: Vec::new(),
            precheck_messages: Vec::new(),
            unmet: Vec::new(),
            clash: Vec::new(),
            reviewer: String::new(),
            capacity: None,
            load: 0,
        };
        if req_bool(item.raw, "pendingApproval")? {
            skip.code = "pending_approval";
            skipped.push(skip);
            continue;
        }
        let fields = fields_pairs(item.raw, "fields")?;
        if is_paused_fields(fields.iter().map(|(k, v)| (k.as_str(), v.as_str()))) {
            skip.code = "paused";
            skipped.push(skip);
            continue;
        }
        let (active, _) = claim_state(item.raw, now_us);
        if active {
            skip.code = "claim_active";
            skipped.push(skip);
            continue;
        }
        let precheck = family_quota_precheck(
            item.raw, quota, bindings,
            get(doc, "quotaMeta"), get(doc, "bindingsMeta"));
        if !precheck.codes.is_empty() {
            skip.code = "family_quota_blocked";
            skip.precheck_codes = precheck.codes;
            skip.precheck_messages = precheck.messages;
            skipped.push(skip);
            continue;
        }
        let depends = str_list(item.raw, "depends")?;
        let unmet: Vec<String> = depends
            .iter()
            .filter(|d| status_by_id.get(d.as_str()).copied() != Some("完成"))
            .cloned()
            .collect();
        if !unmet.is_empty() {
            skip.code = "dependency_unmet";
            skip.unmet = unmet;
            skipped.push(skip);
            continue;
        }
        let locks = str_list(item.raw, "locksNormalized")?;
        let mut clash: Vec<[String; 4]> = Vec::new();
        for lk in &locks {
            for (held, owner, ostatus) in &held_locks {
                if locks_conflict(lk, held) {
                    clash.push([lk.clone(), held.clone(),
                                owner.clone(), ostatus.clone()]);
                }
            }
        }
        if !clash.is_empty() {
            skip.code = "lock_conflict";
            skip.clash = clash;
            skipped.push(skip);
            continue;
        }
        if !item.reviewer.is_empty() {
            if let Some(cap) = review_capacity {
                let load = review_load.get(&item.reviewer).copied().unwrap_or(0);
                if load >= cap {
                    skip.code = "review_capacity_full";
                    skip.reviewer = item.reviewer.clone();
                    skip.capacity = Some(cap);
                    skip.load = load;
                    skipped.push(skip);
                    continue;
                }
            }
        }
        if recommend.len() as i64 >= want {
            skip.code = "refill_quota_full";
            skipped.push(skip);
            continue;
        }
        recommend.push(item.id.clone());
        for lock in locks {
            if !lock.is_empty() {
                held_locks.push((lock, item.id.clone(), "已推荐".into()));
            }
        }
        if !item.reviewer.is_empty() {
            *review_load.entry(item.reviewer.clone()).or_insert(0) += 1;
        }
    }
    Ok(RefillOutcome { gap, want, daily_left, recommend, skipped })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parse;

    fn doc(json: &str) -> J {
        parse(json).unwrap()
    }

    const GOOD_QUOTA: &str = r#"{"state":"ok","stale":false,"fetchedAgeSec":60,
        "providers":[{"provider":"glm","ok":true,"lanes":[{"remain_week_pct":56}]},
                     {"provider":"minimax","ok":true,"lanes":[{"remain_week_pct":99}]}]}"#;
    const GOOD_BINDINGS: &str = r#"{"state":"ok","fingerprintState":"ok","generatedAgeSec":60,
        "seats":[{"slug":"gongbu-2","role":"工部","family":"GLM","channel":"glm",
                  "claimedProvider":"glm","verificationStatus":"未核实",
                  "bindingVerified":false,"verifiedAtOk":false},
                 {"slug":"xingbu","role":"刑部","family":"MiniMax","channel":"minimax",
                  "claimedProvider":"minimax","verificationStatus":"未核实",
                  "bindingVerified":false,"verifiedAtOk":false}]}"#;
    const GOOD_ITEM: &str = r#"{"status":"待派","pendingApproval":false,
        "fields":[["目标","普通目标"]],
        "claim":{"tokenHash":null,"providedTokenHash":null,"expiresAt":null},
        "owner":"工部","reviewer":"刑部","ownerFamilyRaw":"GLM",
        "reviewerFamilyRaw":"MiniMax","ownerChannelRaw":"glm",
        "reviewerChannelRaw":"minimax"}"#;

    fn prepare_json(phase: &str, item: &str, guard: &str, idem: &str) -> J {
        doc(&format!(
            r#"{{"phase":"{phase}","now":1000,"item":{item},"guard":{guard},
                "quota":{GOOD_QUOTA},"bindings":{GOOD_BINDINGS},
                "idempotent":{idem},
                "prepareClaim":{{"hasToken":false,"ageSec":null}}}}"#
        ))
    }
    const GOOD_GUARD: &str =
        r#"{"killOn":false,"dailySpawnLimit":50,"spawnedToday":0,"hardCap":50}"#;
    const NO_IDEM: &str = r#"{"force":false,"dispatchable":false,"taskPathSame":false,
        "seatsSame":false,"preparedToday":false,"fingerprintSame":false}"#;

    #[test]
    fn prepare_happy_and_idempotent() {
        let out = prepare_check(&prepare_json("pre", GOOD_ITEM, GOOD_GUARD, NO_IDEM)).unwrap();
        assert_eq!(out, PrepareOutcome::Proceed);
        let idem = r#"{"force":false,"dispatchable":true,"taskPathSame":true,
            "seatsSame":true,"preparedToday":true,"fingerprintSame":true}"#;
        let out = prepare_check(&prepare_json("pre", GOOD_ITEM, GOOD_GUARD, idem)).unwrap();
        assert_eq!(out, PrepareOutcome::Idempotent);
        // force 重备不幂等; 阻塞态不可幂等 (须待派)。
        let forced = idem.replace("\"force\":false", "\"force\":true");
        assert_eq!(
            prepare_check(&prepare_json("pre", GOOD_ITEM, GOOD_GUARD, &forced)).unwrap(),
            PrepareOutcome::Proceed
        );
        let blocked = GOOD_ITEM.replace("\"待派\"", "\"阻塞\"");
        assert_eq!(
            prepare_check(&prepare_json("pre", &blocked, GOOD_GUARD, idem)).unwrap(),
            PrepareOutcome::Proceed
        );
    }

    #[test]
    fn prepare_reject_order_and_codes() {
        let cases: Vec<(String, &str)> = vec![
            (GOOD_ITEM.replace("\"待派\"", "\"未知\""), "status_not_preparable"),
            (GOOD_ITEM.replace("\"待派\"", "\"乱态\""), "status_not_preparable"),
            (GOOD_ITEM.replace("普通目标", "種 種 续作"), "paused"),
            (GOOD_ITEM.replace("\"pendingApproval\":false", "\"pendingApproval\":true"),
             "pending_approval"),
            (GOOD_ITEM.replace(
                r#""claim":{"tokenHash":null,"providedTokenHash":null,"expiresAt":null}"#,
                r#""claim":{"tokenHash":"h1","providedTokenHash":"h2","expiresAt":2000}"#),
             "claim_active_token_mismatch"),
            (GOOD_ITEM.replace(
                r#""claim":{"tokenHash":null,"providedTokenHash":null,"expiresAt":null}"#,
                r#""claim":{"tokenHash":"h1","providedTokenHash":"h1","expiresAt":999}"#),
             "claim_expired"),
            (GOOD_ITEM.replace(
                r#""claim":{"tokenHash":null,"providedTokenHash":null,"expiresAt":null}"#,
                r#""claim":{"tokenHash":"h1","providedTokenHash":"h1","expiresAt":null}"#),
             "claim_expired"),
        ];
        for (item, want) in cases {
            for phase in ["pre", "claim"] {
                let out = prepare_check(&prepare_json(phase, &item, GOOD_GUARD, NO_IDEM))
                    .unwrap();
                assert_eq!(out.code(), want, "{phase} {item}");
            }
        }
        // 活跃领取凭对 token 放行。
        let ok_item = GOOD_ITEM.replace(
            r#""claim":{"tokenHash":null,"providedTokenHash":null,"expiresAt":null}"#,
            r#""claim":{"tokenHash":"h1","providedTokenHash":"h1","expiresAt":2000}"#);
        assert_eq!(
            prepare_check(&prepare_json("pre", &ok_item, GOOD_GUARD, NO_IDEM)).unwrap(),
            PrepareOutcome::Proceed
        );
        // guard 三码同序: 超硬顶 > kill > 已满。
        for (guard, want) in [
            (r#"{"killOn":true,"dailySpawnLimit":99,"spawnedToday":99,"hardCap":50}"#,
             "daily_limit_over_hard_cap"),
            (r#"{"killOn":true,"dailySpawnLimit":50,"spawnedToday":99,"hardCap":50}"#,
             "kill_switch_on"),
            (r#"{"killOn":false,"dailySpawnLimit":50,"spawnedToday":50,"hardCap":50}"#,
             "daily_spawn_full"),
            (r#"{"killOn":false,"dailySpawnLimit":null,"spawnedToday":999,"hardCap":50}"#,
             "proceed"),
        ] {
            assert_eq!(
                prepare_check(&prepare_json("pre", GOOD_ITEM, guard, NO_IDEM))
                    .unwrap().code(),
                want, "{guard}"
            );
        }
    }

    #[test]
    fn prepare_claim_phase_fresh_claim_and_no_precheck() {
        // 锁内阶段: 准备中 claim 新鲜拒绝、过期 (>600) 可接管;
        // 预检不在锁内重跑 (通道改 codex 仍 proceed, 锁外已拦)。
        let mut base = prepare_json("claim", GOOD_ITEM, GOOD_GUARD, NO_IDEM);
        if let J::Obj(ref mut m) = base {
            for (k, v) in m.iter_mut() {
                if k == "prepareClaim" {
                    *v = doc(r#"{"hasToken":true,"ageSec":600}"#);
                }
            }
        }
        assert_eq!(prepare_check(&base).unwrap().code(), "prepare_in_progress");
        let mut stale = prepare_json("claim", GOOD_ITEM, GOOD_GUARD, NO_IDEM);
        if let J::Obj(ref mut m) = stale {
            for (k, v) in m.iter_mut() {
                if k == "prepareClaim" {
                    *v = doc(r#"{"hasToken":true,"ageSec":601}"#);
                }
            }
        }
        assert_eq!(prepare_check(&stale).unwrap(), PrepareOutcome::Proceed);
        let codex = GOOD_ITEM.replace("\"ownerChannelRaw\":\"glm\"",
                                      "\"ownerChannelRaw\":\"codex\"");
        assert_eq!(
            prepare_check(&prepare_json("claim", &codex, GOOD_GUARD, NO_IDEM)).unwrap(),
            PrepareOutcome::Proceed
        );
        let out = prepare_check(&prepare_json("pre", &codex, GOOD_GUARD, NO_IDEM)).unwrap();
        assert_eq!(out.code(), "family_quota_blocked");
        match out {
            PrepareOutcome::Reject { precheck_codes, .. } =>
                assert_eq!(precheck_codes, vec!["codex_channel"]),
            _ => unreachable!(),
        }
    }

    #[test]
    fn precheck_variants() {
        let item = doc(GOOD_ITEM);
        let quota = doc(GOOD_QUOTA);
        let bindings = doc(GOOD_BINDINGS);
        let ok = family_quota_precheck(&item, &quota, Some(&bindings), None, None);
        assert!(ok.codes.is_empty(), "{:?}", ok.codes);
        assert_eq!(ok.unverified, 2);
        // 同席/同家族/缺失/通道缺失早退/Codex 早退。
        for (mutate, want) in [
            (r#""reviewer":"工部""#, "owner_reviewer_same"),
            (r#""reviewerFamilyRaw":"glm家族""#, "family_same"),
            (r#""ownerFamilyRaw":"""#, "family_missing"),
            (r#""ownerChannelRaw":"""#, "channel_missing"),
            (r#""reviewerChannelRaw":"Codex CLI""#, "codex_channel"),
        ] {
            let (key, _) = mutate.split_once(':').unwrap();
            let orig = match key {
                "\"reviewer\"" => "\"reviewer\":\"刑部\"",
                "\"reviewerFamilyRaw\"" => "\"reviewerFamilyRaw\":\"MiniMax\"",
                "\"ownerFamilyRaw\"" => "\"ownerFamilyRaw\":\"GLM\"",
                "\"ownerChannelRaw\"" => "\"ownerChannelRaw\":\"glm\"",
                _ => "\"reviewerChannelRaw\":\"minimax\"",
            };
            let variant = doc(&GOOD_ITEM.replace(orig, mutate));
            let got = family_quota_precheck(&variant, &quota, Some(&bindings), None, None);
            assert!(got.codes.contains(&want), "{mutate} -> {:?}", got.codes);
        }
        // 额度: 缺失/stale/过期/耗尽/未知/不在清单。
        for (quota_json, want) in [
            (r#"{"state":"missing","stale":false,"fetchedAgeSec":null,"providers":[]}"#,
             "quota_missing"),
            (r#"{"state":"ok","stale":true,"fetchedAgeSec":60,"providers":[]}"#,
             "quota_stale"),
            (r#"{"state":"ok","stale":false,"fetchedAgeSec":999999,"providers":[]}"#,
             "quota_fetched_stale"),
            (r#"{"state":"ok","stale":false,"fetchedAgeSec":null,"providers":[]}"#,
             "quota_fetched_missing"),
            (r#"{"state":"ok","stale":false,"fetchedAgeSec":60,"providers":[
                {"provider":"glm","ok":true,"lanes":[{"remain_week_pct":0}]},
                {"provider":"minimax","ok":true,"remaining":5}]}"#,
             "remain_exhausted"),
            (r#"{"state":"ok","stale":false,"fetchedAgeSec":60,"providers":[
                {"provider":"glm","ok":true},
                {"provider":"minimax","ok":false}]}"#,
             "remain_unknown"),
            (r#"{"state":"ok","stale":false,"fetchedAgeSec":60,"providers":[
                {"provider":"glm","ok":true,"remaining":5}]}"#,
             "provider_missing"),
        ] {
            let got = family_quota_precheck(&item, &doc(quota_json), Some(&bindings), None, None);
            assert!(got.codes.contains(&want), "{quota_json} -> {:?}", got.codes);
        }
        // 绑定: 指纹/过期/席位解析不到/家族冲突/字段不一致。
        for (bindings_json, want) in [
            (GOOD_BINDINGS.replace("\"fingerprintState\":\"ok\"",
                                   "\"fingerprintState\":\"mismatch\""),
             "fingerprint_mismatch"),
            (GOOD_BINDINGS.replace("\"generatedAgeSec\":60",
                                   "\"generatedAgeSec\":999999"),
             "generated_stale"),
            (GOOD_BINDINGS.replace("\"slug\":\"xingbu\",\"role\":\"刑部\"",
                                   "\"slug\":\"menxia\",\"role\":\"门下\""),
             "seat_unresolved"),
            (GOOD_BINDINGS.replace("\"family\":\"MiniMax\",\"channel\":\"minimax\"",
                                   "\"family\":\"GLM\",\"channel\":\"minimax\""),
             "family_field_inconsistent"),
        ] {
            let got = family_quota_precheck(&item, &quota, Some(&doc(&bindings_json)), None, None);
            assert!(got.codes.contains(&want), "{want} -> {:?}", got.codes);
        }
        // 未传真相源不拦 (旧调用兼容)。
        assert!(family_quota_precheck(&item, &quota, None, None, None).codes.is_empty());
    }

    fn refill_item(id: &str, status: &str, priority: i64, extra: &str) -> String {
        format!(
            r#"{{"id":"{id}","status":"{status}","priority":{priority},
                "createdAt":"2026-12-19T00:00:00+08:00","pendingApproval":false,
                "fields":[["目标","普通目标"]],
                "claim":{{"tokenHash":null,"expiresAt":null}},
                "owner":"工部","reviewer":"刑部","ownerFamilyRaw":"GLM",
                "reviewerFamilyRaw":"MiniMax","ownerChannelRaw":"glm",
                "reviewerChannelRaw":"minimax","depends":[],"locksNormalized":[],
                "dispatchable":false{extra}}}"#
        )
    }

    #[test]
    fn refill_order_skip_and_evolution() {
        // 池排序按优先级; 写锁父子冲突/依赖/待批准/暂停/已领取逐项跳过;
        // 推荐后占用演化挡下同锁下一项; 名额封顶。
        let items = [
            refill_item("RUN", "在跑", 1, r#","locksNormalized":["scripts/a.py"]"#)
                .replace("\"locksNormalized\":[]", "\"locksNormalized\":[]"),
            refill_item("P2", "待派", 2, ""),
            refill_item("P1", "待派", 1, ""),
            refill_item("LOCK", "待派", 3, "")
                .replace("\"locksNormalized\":[]",
                         "\"locksNormalized\":[\"scripts\"]"),
            refill_item("DEP", "待派", 4, "")
                .replace("\"depends\":[]", "\"depends\":[\"P1\"]"),
            refill_item("PEND", "待派", 5, "")
                .replace("\"pendingApproval\":false", "\"pendingApproval\":true"),
            refill_item("PAUSED", "封驳返工", 6, "")
                .replace("普通目标", "种种续作"),
            refill_item("DONE", "完成", 1, ""),
        ];
        // RUN 的写锁: refill_item 模板 locksNormalized 为空, 手工补。
        let items: Vec<String> = items
            .into_iter()
            .map(|s| {
                if s.contains("\"id\":\"RUN\"") {
                    s.replace("\"locksNormalized\":[]",
                              "\"locksNormalized\":[\"scripts/a.py\"]")
                        .replace(r#","locksNormalized":["scripts/a.py"]}"#, "}")
                } else {
                    s
                }
            })
            .collect();
        let payload = format!(
            r#"{{"now":1000,"target":3,"runningCount":1,"killOn":false,
                "dailySpawnLimit":50,"spawnedToday":0,"reviewCapacity":3,
                "quota":{GOOD_QUOTA},"bindings":{GOOD_BINDINGS},
                "items":[{}]}}"#,
            items.join(",")
        );
        let out = refill_check(&doc(&payload)).unwrap();
        assert_eq!(out.gap, 2);
        assert_eq!(out.want, 2);
        assert_eq!(out.recommend, vec!["P1".to_string(), "P2".to_string()]);
        let codes: Vec<(&str, &str)> = out
            .skipped
            .iter()
            .map(|s| (s.id.as_str(), s.code))
            .collect();
        assert_eq!(
            codes,
            vec![
                ("LOCK", "lock_conflict"),
                ("DEP", "dependency_unmet"),
                ("PEND", "pending_approval"),
                ("PAUSED", "paused"),
            ]
        );
        // kill switch: want=0, 护栏全过项记名额已满。
        let killed = payload.replace("\"killOn\":false", "\"killOn\":true");
        let out = refill_check(&doc(&killed)).unwrap();
        assert_eq!(out.want, 0);
        assert!(out.recommend.is_empty());
        assert!(out.skipped.iter().any(|s| s.code == "refill_quota_full"));
    }

    #[test]
    fn refill_review_capacity_and_daily_cap() {
        // 待审已占审查容量 1, 容量 1 时同审查席全跳过; 单日余量封顶 want。
        let items = [
            refill_item("REV", "待审", 1, ""),
            refill_item("P1", "待派", 1, ""),
        ];
        let payload = format!(
            r#"{{"now":1000,"target":9,"runningCount":0,"killOn":false,
                "dailySpawnLimit":1,"spawnedToday":0,"reviewCapacity":1,
                "quota":{GOOD_QUOTA},"bindings":{GOOD_BINDINGS},
                "items":[{}]}}"#,
            items.join(",")
        );
        let out = refill_check(&doc(&payload)).unwrap();
        assert_eq!(out.gap, 9);
        assert_eq!(out.daily_left, Some(1));
        assert_eq!(out.want, 1);
        assert!(out.recommend.is_empty());
        assert_eq!(out.skipped[0].code, "review_capacity_full");
    }

    #[test]
    fn locks_conflict_cases() {
        assert!(locks_conflict("scripts/a.py", "scripts/a.py"));
        assert!(locks_conflict("Scripts", "scripts/a.py"));
        assert!(locks_conflict("scripts/a.py", "SCRIPTS"));
        assert!(!locks_conflict("scripts/ab.py", "scripts/a.py"));
        assert!(!locks_conflict("", "scripts"));
        assert!(!locks_conflict("scripts", ""));
    }

    #[test]
    fn single_judge_messages_detail_and_microseconds() {
        // 补位续批B: 预检文案随判定返回; 领取微秒判定; refill detail。
        let codex = GOOD_ITEM.replace("\"ownerChannelRaw\":\"glm\"",
                                      "\"ownerChannelRaw\":\"codex\"");
        match prepare_check(&prepare_json("pre", &codex, GOOD_GUARD, NO_IDEM))
            .unwrap()
        {
            PrepareOutcome::Reject { precheck_codes, precheck_messages, .. } => {
                assert_eq!(precheck_codes, vec!["codex_channel"]);
                assert_eq!(precheck_messages,
                           vec!["负责通道为 Codex，禁走 Codex 通道".to_string()]);
            }
            _ => unreachable!(),
        }
        // 同秒内 +0.5s 活跃租约: 微秒协议不误判过期。
        let active_us = GOOD_ITEM.replace(
            r#""claim":{"tokenHash":null,"providedTokenHash":null,"expiresAt":null}"#,
            r#""claim":{"tokenHash":"h1","providedTokenHash":"h1","expiresAt":1000,"expiresAtUs":"1000500000"}"#);
        let mut payload = prepare_json("pre", &active_us, GOOD_GUARD, NO_IDEM);
        if let J::Obj(ref mut m) = payload {
            m.push(("nowUs".into(), J::Str("1000000000".into())));
        }
        assert_eq!(prepare_check(&payload).unwrap(), PrepareOutcome::Proceed);
        // 家族/通道 \x1c 分隔符与 Python isspace 同口径。
        assert_eq!(norm_family("g\u{1c}lm"), "glm");
        assert_eq!(py_trim("\u{1c}工部\u{1f}"), "工部");
        assert!(locks_conflict("ﬀoo", "ffoo"));
        assert!(locks_conflict("straße", "STRASSE"));
    }

    #[test]
    fn refill_extreme_counts_saturate_not_overflow() {
        // target=i64::MIN 形 / running=i64::MAX 形直接相减溢出; 饱和后 gap=0。
        let payload = format!(
            r#"{{"now":1000,"target":-1e30,"runningCount":1e30,"killOn":false,
                "dailySpawnLimit":-1e30,"spawnedToday":1e30,"reviewCapacity":3,
                "quota":{GOOD_QUOTA},"bindings":{GOOD_BINDINGS},"items":[]}}"#
        );
        let out = refill_check(&doc(&payload)).unwrap();
        assert_eq!(out.gap, 0);
        assert_eq!(out.want, 0);
        assert!(out.daily_left.map(|d| d <= 0).unwrap_or(false));
    }

    #[test]
    fn malformed_inputs_rejected() {
        assert!(prepare_check(&doc("{}")).is_err());
        assert!(prepare_check(&doc(r#"{"phase":"x"}"#)).is_err());
        assert!(refill_check(&doc("{}")).is_err());
    }
}
