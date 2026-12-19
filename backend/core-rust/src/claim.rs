// claim.rs: 焊账本独占领取纯状态机 (console-core claim-check --stdin 生产单判定
// 核心, 2026-12-19 补位批B 全量矩阵 57604 例零不一致后由双判定切单判定;
// fields 为空拒绝 fail-closed, 零依赖, 自包含; 落盘唯一写者仍 Python)
//
// 与 scripts/execution_loop.py 同口径, 只做纯状态迁移, 不碰文件/时钟/随机:
//   - 独占领取: 仅「待派」、非暂停、非待批准、非「未知」可 claim;
//     租约 60..=3600 秒, token 由调用方生成(熵源在外层), 本模块只存 sha256。
//   - 重复触发不双派: 活跃租约期间任何 claim 一律拒绝(同 holder 亦然),
//     只能对账, 状态不变。
//   - 过期回收: 租约过期后可回收重领, reclaims+1 留痕, 旧 token 立即失效
//     (heartbeat/release 凭旧 token 一律拒绝)。
//   - 未知不重派: 状态「未知」禁止 claim, 唯一出口 adjudicate 对账裁定
//     (必填理由+证据; 裁定完成另须审查通过), 裁定同时清领取。
//   - 暂停全拦: is_paused 规范化(小写、全角转半角、去空白/零宽/-/_、
//     繁体「種」归一「种」)后匹配 种种/secondchance/zhongzhong,
//     字段值与键名都查(空格/繁体種種/键名变体全拦, 宁误拦不漏放)。
// 时间一律由调用方以 unix 秒(i64)传入, 便于确定性测试与账本回放。
// 单独验证: rustc --edition 2021 --test claim.rs -o /tmp/claim_test && /tmp/claim_test

// ---------------------------------------------------------------- 状态

/// 承诺状态, 与账本 STATUSES 同集。
#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Status {
    /// 待派: 唯一可 claim 的状态。
    PendingDispatch,
    /// 在跑
    Running,
    /// 待审
    InReview,
    /// 封驳返工
    RejectedRework,
    /// 完成(终态)
    Completed,
    /// 阻塞
    Blocked,
    /// 未知: 发送结果未知等, 禁止重派, 只能 adjudicate 裁定迁出。
    Unknown,
}

#[allow(dead_code)]
impl Status {
    pub fn as_str(self) -> &'static str {
        match self {
            Status::PendingDispatch => "待派",
            Status::Running => "在跑",
            Status::InReview => "待审",
            Status::RejectedRework => "封驳返工",
            Status::Completed => "完成",
            Status::Blocked => "阻塞",
            Status::Unknown => "未知",
        }
    }

    /// 账本中文状态串 -> Status; 不认识返回 None(调用方按未知/损坏处置, 不猜)。
    /// 带 trim: transition 口径(Python _transition_reject_reason 先 strip)。
    pub fn from_ledger_str(s: &str) -> Option<Status> {
        // Python str.strip 口径 (含 \x1c-\x1f, Rust trim 不含):
        // transition 起止状态带 \x1c 时与 Python 同判 (补位续批B矩阵)。
        Self::from_ledger_str_exact(s.trim_matches(|ch: char| {
            ch.is_whitespace() || matches!(ch, '\u{1c}'..='\u{1f}')
        }))
    }

    /// 精确匹配不 trim: claim 口径(Python _claim_reject_reason 不 strip,
    /// " 待派" 非待派拒绝; 矩阵抓到 trim 放行与 Python 不一致, 补位批B)。
    pub fn from_ledger_str_exact(s: &str) -> Option<Status> {
        match s {
            "待派" => Some(Status::PendingDispatch),
            "在跑" => Some(Status::Running),
            "待审" => Some(Status::InReview),
            "封驳返工" => Some(Status::RejectedRework),
            "完成" => Some(Status::Completed),
            "阻塞" => Some(Status::Blocked),
            "未知" => Some(Status::Unknown),
            _ => None,
        }
    }
}

// ---------------------------------------------------------------- 暂停判定

/// 暂停项目关键词(规范化后匹配): 裸词 + 结构化标识。
#[allow(dead_code)]
pub const PAUSED_KEYWORDS: [&str; 3] = ["种种", "secondchance", "zhongzhong"];

/// 文本规范化: 小写、全角 ASCII 转半角、繁体「種」->「种」,
/// 去一切空白(含全角空格 U+3000 等 Unicode 空白)、零宽字符与 `-`/`_`。
/// 与 execution_loop._norm_text 同口径, 另补全角字母归一(变体同拦)。
#[allow(dead_code)]
pub fn normalize_text(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        // 全角 ASCII(U+FF01..=U+FF5E)转半角, 全角空格 U+3000 是空白直接去。
        let ch = if ('\u{ff01}'..='\u{ff5e}').contains(&ch) {
            char::from_u32(ch as u32 - 0xfee0).unwrap_or(ch)
        } else {
            ch
        };
        // \u{1c}-\u{1f}: Python str.isspace 含之而 Rust is_whitespace 不含,
        // 全码点对照唯一关键词相关差异(补位批B矩阵), 显式并入与 _norm_text 同口径。
        if ch.is_whitespace() || matches!(ch, '-'|'_'|'.'|','|'/'|'\u{b7}'|'\u{3001}'|'\u{200b}'|'\u{200c}'|'\u{200d}'|'\u{2060}'|'\u{ad}'|'\u{fe0f}'|'\u{feff}'|'\u{1c}'|'\u{1d}'|'\u{1e}'|'\u{1f}') {
            continue;
        }
        let ch = if ch == '種' { '种' } else { ch };
        out.extend(ch.to_lowercase());
    }
    out
}

/// 单段文本是否命中暂停项目: 规范化后包含 种种/secondchance/zhongzhong。
/// 覆盖空格变体(「种 种」「second chance」)、繁体(「種種」)、
/// 连字符/下划线/大小写/全角变体。宁误拦不漏放。
#[allow(dead_code)]
pub fn is_paused(text: &str) -> bool {
    let norm = normalize_text(text);
    if norm.is_empty() {
        return false;
    }
    PAUSED_KEYWORDS.iter().any(|k| norm.contains(k))
}

/// 一组字段(键, 值)是否命中暂停项目: 键名与值都查,
/// 键名变体(如 {"種種项目": "x"}、{"project": "zhong zhong"})全拦。
#[allow(dead_code)]
pub fn is_paused_fields<'a, I>(fields: I) -> bool
where
    I: IntoIterator<Item = (&'a str, &'a str)>,
{
    fields.into_iter().any(|(k, v)| is_paused(k) || is_paused(v))
}

// ---------------------------------------------------------------- 领取状态

/// 一条迁移留痕(纯内存, 落账本时由外层序列化)。
#[allow(dead_code)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TraceEntry {
    pub at: i64,
    pub action: String,
    pub detail: String,
}

/// claim 成功回执。token 不回显(调用方自己持有), 只报租约与是否回收。
#[allow(dead_code)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClaimReceipt {
    pub holder: String,
    pub claimed_at: i64,
    pub expires_at: i64,
    pub lease_seconds: u64,
    /// 本次是否回收了过期租约。
    pub reclaimed_expired: bool,
    /// 累计回收次数。
    pub reclaims: u64,
}

/// 领取状态机: 一条承诺的领取相关状态。字段全 pub 供外层与账本互转,
/// 但迁移只应走 claim/heartbeat/release/adjudicate, 不要手改绕闸。
#[allow(dead_code)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClaimState {
    pub status: Status,
    /// 待批准: 审批默认开, true 时禁止 claim。
    pub pending_approval: bool,
    /// 全部文本字段(键, 值), 供 is_paused 判定; 含标题/项目/键名等。
    pub fields: Vec<(String, String)>,
    pub holder: Option<String>,
    /// 只存 token 的 sha256 hex, 不存明文(与账本同口径)。
    pub token_hash: Option<String>,
    pub claimed_at: Option<i64>,
    pub heartbeat_at: Option<i64>,
    pub expires_at: Option<i64>,
    pub lease_seconds: u64,
    pub reclaims: u64,
    pub trace: Vec<TraceEntry>,
}

#[allow(dead_code)]
impl ClaimState {
    pub fn new(status: Status) -> Self {
        ClaimState {
            status,
            pending_approval: false,
            fields: vec![("目标".into(), "未命名".into())],
            holder: None,
            token_hash: None,
            claimed_at: None,
            heartbeat_at: None,
            expires_at: None,
            lease_seconds: 0,
            reclaims: 0,
            trace: Vec::new(),
        }
    }

    /// 是否属暂停项目(字段键名+值全查)。
    pub fn paused(&self) -> bool {
        is_paused_fields(self.fields.iter().map(|(k, v)| (k.as_str(), v.as_str())))
    }

    /// 活跃租约: 有 token 且未过期(expires_at > now)。
    pub fn claim_active(&self, now: i64) -> bool {
        self.token_hash.is_some() && self.expires_at.map(|e| e > now).unwrap_or(false)
    }

    /// 过期租约: 有 token 但已过期或过期时刻缺失(缺失按过期, 可回收)。
    pub fn claim_expired(&self, now: i64) -> bool {
        self.token_hash.is_some() && !self.claim_active(now)
    }

    fn push_trace(&mut self, now: i64, action: &str, detail: String) {
        self.trace.push(TraceEntry {
            at: now,
            action: action.to_string(),
            detail,
        });
    }

    fn check_token(&self, token: &str) -> Result<(), ClaimError> {
        match &self.token_hash {
            None => Err(ClaimError::NoClaim),
            Some(h) => {
                if token.is_empty() || sha256_hex(token.as_bytes()) != *h {
                    Err(ClaimError::TokenMismatch)
                } else {
                    Ok(())
                }
            }
        }
    }

    /// 独占领取。校验全过才改状态; 任一拒绝状态原样不变。
    /// token 由调用方生成(须不可猜), 本模块只存其 sha256。
    pub fn claim(
        &mut self,
        holder: &str,
        token: &str,
        now: i64,
        lease_seconds: u64,
    ) -> Result<ClaimReceipt, ClaimError> {
        self.claim_inner(holder, token, now, lease_seconds as i64, lease_seconds)
    }

    /// 微秒级 claim(生产单判定): now/expires_at 单位为 epoch 微秒,
    /// 租约仍以秒校验(60..=3600), 时长换算微秒。分数秒过期边界与
    /// Python datetime 精确比较同口径(整秒截断曾漏拦同秒内活跃租约)。
    pub fn claim_precise_us(
        &mut self,
        holder: &str,
        token: &str,
        now_us: i64,
        lease_seconds: u64,
    ) -> Result<ClaimReceipt, ClaimError> {
        // 先校验租约再乘微秒: 外部超大 leaseSeconds 不许在校验前溢出。
        check_lease(lease_seconds)?;
        self.claim_inner(
            holder,
            token,
            now_us,
            lease_seconds as i64 * 1_000_000,
            lease_seconds,
        )
    }

    fn claim_inner(
        &mut self,
        holder: &str,
        token: &str,
        now: i64,
        duration_units: i64,
        lease_seconds: u64,
    ) -> Result<ClaimReceipt, ClaimError> {
        if holder.trim().is_empty() {
            return Err(ClaimError::EmptyHolder);
        }
        if self.fields.is_empty() {
            return Err(ClaimError::EmptyHolder);
        }
        if token.is_empty() {
            return Err(ClaimError::EmptyToken);
        }
        check_lease(lease_seconds)?;
        if self.paused() {
            return Err(ClaimError::Paused);
        }
        if self.status == Status::Unknown {
            return Err(ClaimError::UnknownNoRedispatch);
        }
        if self.status != Status::PendingDispatch {
            return Err(ClaimError::NotPendingDispatch(self.status));
        }
        if self.pending_approval {
            return Err(ClaimError::PendingApproval);
        }
        if self.claim_active(now) {
            return Err(ClaimError::AlreadyClaimed {
                holder: self.holder.clone().unwrap_or_default(),
                expires_at: self.expires_at.unwrap_or(now),
            });
        }
        // 外部 now 可至 i64::MAX: 到期时刻溢出即拒绝 (fail-closed, 状态不变),
        // 不许 release 静默回绕成过去时刻造出已过期租约。
        let expires_at = now
            .checked_add(duration_units)
            .ok_or(ClaimError::TimeOverflow)?;
        let reclaimed = self.claim_expired(now);
        if reclaimed {
            let old_holder = self.holder.clone().unwrap_or_default();
            let old_exp = self.expires_at;
            self.reclaims = self.reclaims.saturating_add(1);
            self.push_trace(
                now,
                "领取过期回收",
                format!("原领取 {old_holder} 租约至 {old_exp:?} 已过期, 回收重领"),
            );
        }
        self.holder = Some(holder.to_string());
        self.token_hash = Some(sha256_hex(token.as_bytes()));
        self.claimed_at = Some(now);
        self.heartbeat_at = Some(now);
        self.expires_at = Some(expires_at);
        self.lease_seconds = lease_seconds;
        self.push_trace(
            now,
            "claim 独占领取",
            format!(
                "holder={holder} 租约{lease_seconds}秒{}",
                if reclaimed { "(过期回收)" } else { "" }
            ),
        );
        Ok(ClaimReceipt {
            holder: holder.to_string(),
            claimed_at: now,
            expires_at,
            lease_seconds,
            reclaimed_expired: reclaimed,
            reclaims: self.reclaims,
        })
    }

    /// 心跳续租: 凭 token, 活跃租约才可续; 过期拒绝(须 claim 回收重领)。
    /// lease_seconds=None 沿用原租约时长。返回新 expires_at。
    pub fn heartbeat(
        &mut self,
        token: &str,
        now: i64,
        lease_seconds: Option<u64>,
    ) -> Result<i64, ClaimError> {
        self.check_token(token)?;
        if self.claim_expired(now) {
            return Err(ClaimError::LeaseExpired);
        }
        let lease = lease_seconds.unwrap_or(self.lease_seconds);
        check_lease(lease)?;
        let expires_at = now
            .checked_add(lease as i64)
            .ok_or(ClaimError::TimeOverflow)?;
        self.heartbeat_at = Some(now);
        self.expires_at = Some(expires_at);
        self.lease_seconds = lease;
        self.push_trace(now, "heartbeat 续租", format!("租约至 {}", expires_at));
        Ok(expires_at)
    }

    /// 释放领取: 凭 token(过期亦可释放, 与 execution_loop 同口径)。
    /// 释放后 token 失效, 状态仍为待派时可被重新 claim。返回原 holder。
    pub fn release(&mut self, token: &str, now: i64, reason: &str) -> Result<String, ClaimError> {
        self.check_token(token)?;
        let holder = self.holder.clone().unwrap_or_default();
        self.clear_claim();
        self.push_trace(now, "release 释放领取", format!("holder={holder} {reason}"));
        Ok(holder)
    }

    /// 对账裁定: 「未知」迁出的唯一出口。
    /// 目标只许 待派/待审/阻塞/完成; 必填理由+证据(证据真伪/文件存在由外层核);
    /// 迁待派/待审/阻塞只许从未知; 迁完成另须 review_passed(独立审查结论通过),
    /// 可从未知或其它非终态关闭历史条目; 已完成终态拒绝裁定。
    /// 裁定清领取(旧 token 失效)。拒绝时状态不变。
    pub fn adjudicate(
        &mut self,
        to: Status,
        reason: &str,
        evidence: &str,
        review_passed: bool,
        now: i64,
    ) -> Result<Status, ClaimError> {
        if !matches!(
            to,
            Status::PendingDispatch | Status::InReview | Status::Blocked | Status::Completed
        ) {
            return Err(ClaimError::AdjudicateTargetInvalid(to));
        }
        if reason.trim().is_empty() {
            return Err(ClaimError::AdjudicateReasonMissing);
        }
        if evidence.trim().is_empty() {
            return Err(ClaimError::AdjudicateEvidenceMissing);
        }
        if to == Status::Completed && !review_passed {
            return Err(ClaimError::AdjudicateReviewNotPassed);
        }
        let cur = self.status;
        if cur == Status::Completed {
            return Err(ClaimError::AlreadyCompleted);
        }
        if to != Status::Completed && cur != Status::Unknown {
            return Err(ClaimError::AdjudicateOnlyFromUnknown { cur, to });
        }
        self.status = to;
        self.clear_claim();
        self.push_trace(
            now,
            &format!("adjudicate 裁定 {}→{}", cur.as_str(), to.as_str()),
            format!("依据: {reason}; 证据: {evidence}"),
        );
        Ok(to)
    }

    fn clear_claim(&mut self) {
        self.holder = None;
        self.token_hash = None;
        self.claimed_at = None;
        self.heartbeat_at = None;
        self.expires_at = None;
        self.lease_seconds = 0;
    }
}

// ---------------------------------------------------------------- 自由函数入口
// 与方法同义, 供外层按 claim(state, ...) 风格调用。

#[allow(dead_code)]
pub fn claim(
    state: &mut ClaimState,
    holder: &str,
    token: &str,
    now: i64,
    lease_seconds: u64,
) -> Result<ClaimReceipt, ClaimError> {
    state.claim(holder, token, now, lease_seconds)
}

#[allow(dead_code)]
pub fn heartbeat(
    state: &mut ClaimState,
    token: &str,
    now: i64,
    lease_seconds: Option<u64>,
) -> Result<i64, ClaimError> {
    state.heartbeat(token, now, lease_seconds)
}

#[allow(dead_code)]
pub fn release(
    state: &mut ClaimState,
    token: &str,
    now: i64,
    reason: &str,
) -> Result<String, ClaimError> {
    state.release(token, now, reason)
}

#[allow(dead_code)]
pub fn adjudicate(
    state: &mut ClaimState,
    to: Status,
    reason: &str,
    evidence: &str,
    review_passed: bool,
    now: i64,
) -> Result<Status, ClaimError> {
    state.adjudicate(to, reason, evidence, review_passed, now)
}

// ---------------------------------------------------------------- claim-check 入口
// console-core claim-check --stdin 的纯核心: 外层 (main.rs) 解析 JSON 后
// 调这里构造 ClaimState 真 claim。校验 token 用占位, 不收真 token:
// 已有领取只带 tokenHash, 新领取的 token 明文不进本进程。

/// 账本已有领取 (existing): 无领取传 None。
#[allow(dead_code)]
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ExistingClaim {
    pub holder: Option<String>,
    /// 已有 token 的 sha256 hex; 空串按无领取处理。
    pub token_hash: Option<String>,
    pub expires_at: Option<i64>,
    pub reclaims: u64,
}

/// claim-check 拒绝原因: 状态串未知与状态机拒绝分开, 外层同为 exit1。
#[allow(dead_code)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClaimCheckError {
    UnknownStatus(String),
    Rejected(ClaimError),
}

impl std::fmt::Display for ClaimCheckError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ClaimCheckError::UnknownStatus(s) => {
                write!(f, "拒绝 claim: 状态串未知({s}), 账本不变")
            }
            ClaimCheckError::Rejected(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for ClaimCheckError {}

/// 构造 ClaimState 并真 claim 一次 (占位 token, 结果不落盘)。
/// 状态串未知直接拒绝, 不猜状态; fields 为空由状态机拒绝 (fail-closed)。
/// 状态精确匹配不 trim(claim 口径, 与 Python _claim_reject_reason 同)。
#[allow(dead_code)]
pub fn claim_check(
    status: &str,
    pending_approval: bool,
    fields: Vec<(String, String)>,
    holder: &str,
    now: i64,
    lease_seconds: u64,
    existing: Option<ExistingClaim>,
) -> Result<ClaimReceipt, ClaimCheckError> {
    claim_check_inner(status, pending_approval, fields, holder, now,
                      lease_seconds, existing, false)
}

/// 生产单判定入口: now/existing.expires_at 为 epoch 微秒(整数串协议,
/// 不经 f64 不丢精度), 判定与 Python 原判定矩阵零不一致后切换。
#[allow(dead_code)]
pub fn claim_check_precise_us(
    status: &str,
    pending_approval: bool,
    fields: Vec<(String, String)>,
    holder: &str,
    now_us: i64,
    lease_seconds: u64,
    existing: Option<ExistingClaim>,
) -> Result<ClaimReceipt, ClaimCheckError> {
    claim_check_inner(status, pending_approval, fields, holder, now_us,
                      lease_seconds, existing, true)
}

fn claim_check_inner(
    status: &str,
    pending_approval: bool,
    fields: Vec<(String, String)>,
    holder: &str,
    now: i64,
    lease_seconds: u64,
    existing: Option<ExistingClaim>,
    precise_us: bool,
) -> Result<ClaimReceipt, ClaimCheckError> {
    let status = Status::from_ledger_str_exact(status)
        .ok_or_else(|| ClaimCheckError::UnknownStatus(status.to_string()))?;
    let mut state = ClaimState::new(status);
    state.pending_approval = pending_approval;
    state.fields = fields;
    if let Some(ex) = existing {
        state.holder = ex.holder;
        state.token_hash = ex.token_hash.filter(|h| !h.is_empty());
        state.expires_at = ex.expires_at;
        state.reclaims = ex.reclaims;
    }
    if precise_us {
        state.claim_precise_us(holder, "rust-claim-check-placeholder",
                               now, lease_seconds)
    } else {
        state.claim(holder, "rust-claim-check-placeholder", now, lease_seconds)
    }
    .map_err(ClaimCheckError::Rejected)
}

// ---------------------------------------------------------------- 错误

#[allow(dead_code)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClaimError {
    EmptyHolder,
    EmptyToken,
    LeaseOutOfRange(u64),
    TimeOverflow,
    Paused,
    UnknownNoRedispatch,
    NotPendingDispatch(Status),
    PendingApproval,
    AlreadyClaimed { holder: String, expires_at: i64 },
    NoClaim,
    TokenMismatch,
    LeaseExpired,
    AdjudicateTargetInvalid(Status),
    AdjudicateReasonMissing,
    AdjudicateEvidenceMissing,
    AdjudicateReviewNotPassed,
    AlreadyCompleted,
    AdjudicateOnlyFromUnknown { cur: Status, to: Status },
}

impl std::fmt::Display for ClaimError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ClaimError::EmptyHolder => write!(f, "claim 须写明领取席/路, 账本不变"),
            ClaimError::EmptyToken => write!(f, "claim 须给 token 凭据, 账本不变"),
            ClaimError::LeaseOutOfRange(n) => {
                write!(f, "租约 {n} 秒非法: 须 60-3600, 账本不变")
            }
            ClaimError::TimeOverflow => {
                write!(f, "时刻溢出: now+租约超出可表示范围, 拒绝, 账本不变")
            }
            ClaimError::Paused => write!(f, "暂停项目不领取: 属暂停项目, 拒绝 claim, 账本不变"),
            ClaimError::UnknownNoRedispatch => {
                write!(f, "未知不重派: 状态=未知, 禁止 claim, 只能 adjudicate 对账裁定, 账本不变")
            }
            ClaimError::NotPendingDispatch(s) => {
                write!(f, "拒绝 claim: 状态={} 非待派, 账本不变", s.as_str())
            }
            ClaimError::PendingApproval => {
                write!(f, "拒绝 claim: 待批准, 审批默认开, 账本不变")
            }
            ClaimError::AlreadyClaimed { holder, expires_at } => write!(
                f,
                "重复触发不双派: 已被 {holder} 独占领取(租约至 {expires_at}), 本路拒绝; 只能对账, 账本不变"
            ),
            ClaimError::NoClaim => write!(f, "无领取记录, 凭据校验拒绝, 账本不变"),
            ClaimError::TokenMismatch => {
                write!(f, "领取凭据不符(token 错误/缺失/已失效), 拒绝, 账本不变")
            }
            ClaimError::LeaseExpired => {
                write!(f, "租约已过期, 心跳续租拒绝; 须 claim 回收重领, 账本不变")
            }
            ClaimError::AdjudicateTargetInvalid(s) => {
                write!(f, "裁定目标非法: {}, 只许 待派/待审/阻塞/完成, 账本不变", s.as_str())
            }
            ClaimError::AdjudicateReasonMissing => {
                write!(f, "adjudicate 须写明对账裁定依据, 账本不变")
            }
            ClaimError::AdjudicateEvidenceMissing => {
                write!(f, "adjudicate 须给证据, 账本不变")
            }
            ClaimError::AdjudicateReviewNotPassed => {
                write!(f, "拒绝裁定完成: 无独立审查通过结论, 账本不变")
            }
            ClaimError::AlreadyCompleted => write!(f, "已完成(终态), 裁定拒绝, 账本不变"),
            ClaimError::AdjudicateOnlyFromUnknown { cur, to } => write!(
                f,
                "裁定迁{}只许从未知: 状态={}, 常规迁移走 update-status, 账本不变",
                to.as_str(),
                cur.as_str()
            ),
        }
    }
}

impl std::error::Error for ClaimError {}

fn check_lease(lease_seconds: u64) -> Result<(), ClaimError> {
    if (60..=3600).contains(&lease_seconds) {
        Ok(())
    } else {
        Err(ClaimError::LeaseOutOfRange(lease_seconds))
    }
}

// ---------------------------------------------------------------- sha256(零依赖)
// 账本只存 token 的 sha256, 与 execution_loop._token_hash 同口径。

#[allow(dead_code)]
pub fn sha256_hex(data: &[u8]) -> String {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let bit_len = (data.len() as u64).wrapping_mul(8);
    let mut msg = Vec::with_capacity(data.len() + 72);
    msg.extend_from_slice(data);
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in msg.chunks_exact(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([
                chunk[i * 4],
                chunk[i * 4 + 1],
                chunk[i * 4 + 2],
                chunk[i * 4 + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let (mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh) =
            (h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7]);
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }
    let mut out = String::with_capacity(64);
    for v in h {
        out.push_str(&format!("{v:08x}"));
    }
    out
}

// ---------------------------------------------------------------- 测试

#[cfg(test)]
mod tests {
    use super::*;

    fn pending() -> ClaimState {
        let mut s = ClaimState::new(Status::PendingDispatch);
        s.fields = vec![("标题".into(), "工程控制台前端".into())];
        s
    }

    #[test]
    fn claim_success_stores_hash_only() {
        let mut s = pending();
        let r = s.claim("工部路B", "tok-1", 1_000, 900).unwrap();
        assert_eq!(r.expires_at, 1_900);
        assert!(!r.reclaimed_expired);
        assert_eq!(s.holder.as_deref(), Some("工部路B"));
        // 只存 sha256, 不存明文
        assert_eq!(s.token_hash.as_deref(), Some(sha256_hex(b"tok-1").as_str()));
        assert_ne!(s.token_hash.as_deref(), Some("tok-1"));
        assert!(s.claim_active(1_899));
        assert!(!s.claim_active(1_900));
    }

    #[test]
    fn duplicate_claim_rejected_no_double_dispatch() {
        let mut s = pending();
        s.claim("工部路A", "tok-a", 1_000, 900).unwrap();
        // 另一路重复触发拒绝
        let e = s.claim("工部路B", "tok-b", 1_100, 900).unwrap_err();
        assert!(matches!(e, ClaimError::AlreadyClaimed { .. }));
        // 同 holder 同 token 重复触发同样拒绝(不双派)
        assert!(s.claim("工部路A", "tok-a", 1_100, 900).is_err());
        // 状态不变: 仍是原领取
        assert_eq!(s.holder.as_deref(), Some("工部路A"));
        assert_eq!(s.expires_at, Some(1_900));
    }

    #[test]
    fn expired_lease_reclaimed_and_old_token_invalid() {
        let mut s = pending();
        s.claim("工部路A", "tok-old", 1_000, 60).unwrap();
        // 过期后回收重领
        let r = s.claim("工部路B", "tok-new", 1_061, 900).unwrap();
        assert!(r.reclaimed_expired);
        assert_eq!(r.reclaims, 1);
        assert_eq!(s.holder.as_deref(), Some("工部路B"));
        // 旧 token 失效: 心跳/释放都拒绝
        assert_eq!(
            s.heartbeat("tok-old", 1_100, None),
            Err(ClaimError::TokenMismatch)
        );
        assert_eq!(
            s.release("tok-old", 1_100, ""),
            Err(ClaimError::TokenMismatch)
        );
        // 新 token 可用
        assert!(s.heartbeat("tok-new", 1_100, None).is_ok());
        // 留痕含回收
        assert!(s.trace.iter().any(|t| t.action == "领取过期回收"));
    }

    #[test]
    fn unknown_claim_rejected_no_redispatch() {
        let mut s = ClaimState::new(Status::Unknown);
        assert_eq!(
            s.claim("工部路A", "tok", 1_000, 900),
            Err(ClaimError::UnknownNoRedispatch)
        );
        assert_eq!(s.status, Status::Unknown);
        assert!(s.holder.is_none());
    }

    #[test]
    fn adjudicate_is_only_exit_from_unknown() {
        let mut s = ClaimState::new(Status::Unknown);
        // 缺理由/缺证据拒绝, 状态不变
        assert_eq!(
            s.adjudicate(Status::PendingDispatch, "", "证据.md", false, 1_000),
            Err(ClaimError::AdjudicateReasonMissing)
        );
        assert_eq!(
            s.adjudicate(Status::PendingDispatch, "对账未派", "", false, 1_000),
            Err(ClaimError::AdjudicateEvidenceMissing)
        );
        assert_eq!(s.status, Status::Unknown);
        // 裁定回待派后才可 claim
        s.adjudicate(Status::PendingDispatch, "对账确认未派", "证据.md", false, 1_010)
            .unwrap();
        assert_eq!(s.status, Status::PendingDispatch);
        assert!(s.claim("工部路A", "tok", 1_020, 900).is_ok());
    }

    #[test]
    fn adjudicate_completed_requires_review_and_clears_claim() {
        let mut s = ClaimState::new(Status::Unknown);
        // 无审查通过不许裁定完成
        assert_eq!(
            s.adjudicate(Status::Completed, "已做完", "证据.md", false, 1_000),
            Err(ClaimError::AdjudicateReviewNotPassed)
        );
        s.adjudicate(Status::Completed, "已做完", "证据.md", true, 1_000)
            .unwrap();
        assert_eq!(s.status, Status::Completed);
        // 终态再裁定拒绝; 完成态 claim 拒绝
        assert_eq!(
            s.adjudicate(Status::PendingDispatch, "x", "y", true, 1_100),
            Err(ClaimError::AlreadyCompleted)
        );
        assert!(matches!(
            s.claim("工部", "tok", 1_100, 900),
            Err(ClaimError::NotPendingDispatch(Status::Completed))
        ));
    }

    #[test]
    fn adjudicate_non_completed_only_from_unknown() {
        let mut s = ClaimState::new(Status::Running);
        assert!(matches!(
            s.adjudicate(Status::Blocked, "理由", "证据.md", false, 1_000),
            Err(ClaimError::AdjudicateOnlyFromUnknown { .. })
        ));
        assert_eq!(s.status, Status::Running);
        // 非法目标拒绝
        let mut u = ClaimState::new(Status::Unknown);
        assert!(matches!(
            u.adjudicate(Status::Running, "理由", "证据.md", false, 1_000),
            Err(ClaimError::AdjudicateTargetInvalid(Status::Running))
        ));
    }

    #[test]
    fn paused_variants_all_blocked() {
        // 空格/繁体/书名号/标识/大小写/连字符/全角/零宽变体全拦
        for text in [
            "种种",
            "种 种",
            "種種",
            "種 種",
            "《種種》暂停开发",
            "种\u{3000}种",
            "种\u{200b}种",
            "zhongzhong",
            "zhong zhong",
            "Zhong-Zhong",
            "secondchance",
            "Second Chance",
            "second_chance",
            "ｓｅｃｏｎｄｃｈａｎｃｅ",
            "项目: 種種 M18",
        ] {
            assert!(is_paused(text), "应拦: {text:?}");
        }
        // 不误拦无关文本
        for text in ["工程控制台", "种", "second", "控制台前端施工", ""] {
            assert!(!is_paused(text), "不应拦: {text:?}");
        }
    }

    #[test]
    fn paused_key_name_variant_blocked() {
        // 键名命中也拦
        assert!(is_paused_fields([("種種项目", "前端")]));
        assert!(is_paused_fields([("种 种", "x")]));
        assert!(is_paused_fields([("project", "zhong zhong")]));
        assert!(is_paused_fields([("标题", "控制台"), ("仓库", "Second-Chance")]));
        assert!(!is_paused_fields([("标题", "工程控制台"), ("项目", "console")]));
    }

    #[test]
    fn paused_claim_rejected() {
        for (k, v) in [
            ("标题", "種 種 部署"),
            ("種種", "x"),
            ("project_id", "zhong-zhong"),
        ] {
            let mut s = ClaimState::new(Status::PendingDispatch);
            s.fields = vec![(k.into(), v.into())];
            assert_eq!(
                s.claim("工部", "tok", 1_000, 900),
                Err(ClaimError::Paused),
                "字段 {k}={v} 应拦"
            );
            assert!(s.holder.is_none());
        }
    }

    #[test]
    fn heartbeat_renews_lease() {
        let mut s = pending();
        s.claim("工部路A", "tok", 1_000, 60).unwrap();
        // 续租沿用原时长: 1050+60
        assert_eq!(s.heartbeat("tok", 1_050, None).unwrap(), 1_110);
        assert!(s.claim_active(1_109));
        // 指定新时长
        assert_eq!(s.heartbeat("tok", 1_100, Some(3600)).unwrap(), 4_700);
        assert_eq!(s.heartbeat_at, Some(1_100));
        // 错误 token 拒绝且不续
        assert_eq!(
            s.heartbeat("tok-wrong", 1_200, None),
            Err(ClaimError::TokenMismatch)
        );
        assert_eq!(s.expires_at, Some(4_700));
    }

    #[test]
    fn heartbeat_after_expiry_rejected() {
        let mut s = pending();
        s.claim("工部路A", "tok", 1_000, 60).unwrap();
        assert_eq!(s.heartbeat("tok", 1_060, None), Err(ClaimError::LeaseExpired));
        assert_eq!(s.heartbeat("tok", 2_000, None), Err(ClaimError::LeaseExpired));
        // 过期后只能 claim 回收
        assert!(s.claim("工部路B", "tok2", 2_000, 900).is_ok());
    }

    #[test]
    fn release_frees_and_token_invalid_after() {
        let mut s = pending();
        s.claim("工部路A", "tok", 1_000, 900).unwrap();
        assert_eq!(
            s.release("tok-wrong", 1_100, ""),
            Err(ClaimError::TokenMismatch)
        );
        assert_eq!(s.release("tok", 1_100, "交回").unwrap(), "工部路A");
        assert!(s.holder.is_none() && s.token_hash.is_none());
        // 释放后旧 token 失效, 可重新领取
        assert_eq!(s.heartbeat("tok", 1_110, None), Err(ClaimError::NoClaim));
        assert!(s.claim("工部路B", "tok2", 1_120, 900).is_ok());
    }

    #[test]
    fn claim_guards_status_approval_lease_holder() {
        // 非待派拒绝
        for st in [
            Status::Running,
            Status::InReview,
            Status::RejectedRework,
            Status::Blocked,
        ] {
            let mut s = ClaimState::new(st);
            assert!(matches!(
                s.claim("工部", "tok", 1_000, 900),
                Err(ClaimError::NotPendingDispatch(_))
            ));
        }
        // 待批准拒绝
        let mut s = pending();
        s.pending_approval = true;
        assert_eq!(
            s.claim("工部", "tok", 1_000, 900),
            Err(ClaimError::PendingApproval)
        );
        // 租约越界拒绝(59/3601), 边界 60/3600 放行
        let mut s = pending();
        assert_eq!(
            s.claim("工部", "tok", 1_000, 59),
            Err(ClaimError::LeaseOutOfRange(59))
        );
        assert_eq!(
            s.claim("工部", "tok", 1_000, 3601),
            Err(ClaimError::LeaseOutOfRange(3601))
        );
        assert!(s.claim("工部", "tok", 1_000, 60).is_ok());
        // 空 holder/token 拒绝
        let mut s = pending();
        assert_eq!(
            s.claim("  ", "tok", 1_000, 900),
            Err(ClaimError::EmptyHolder)
        );
        assert_eq!(s.claim("工部", "", 1_000, 900), Err(ClaimError::EmptyToken));
    }

    #[test]
    fn free_functions_and_status_roundtrip() {
        let mut s = pending();
        claim(&mut s, "工部", "tok", 1_000, 900).unwrap();
        assert_eq!(heartbeat(&mut s, "tok", 1_100, None).unwrap(), 2_000);
        assert_eq!(release(&mut s, "tok", 1_200, "").unwrap(), "工部");
        let mut u = ClaimState::new(Status::Unknown);
        adjudicate(&mut u, Status::Blocked, "对账阻塞", "证据.md", false, 1_300).unwrap();
        assert_eq!(u.status, Status::Blocked);
        for st in [
            Status::PendingDispatch,
            Status::Running,
            Status::InReview,
            Status::RejectedRework,
            Status::Completed,
            Status::Blocked,
            Status::Unknown,
        ] {
            assert_eq!(Status::from_ledger_str(st.as_str()), Some(st));
        }
        assert_eq!(Status::from_ledger_str("不存在"), None);
    }

    #[test]
    fn claim_check_normal_and_unknown_status() {
        let fields = vec![("标题".into(), "工程控制台".into())];
        let r = claim_check("待派", false, fields.clone(), "工部路A", 1_000, 600, None)
            .unwrap();
        assert!(!r.reclaimed_expired && r.expires_at == 1_600);
        // 状态串未知拒绝, 不猜
        let e = claim_check("不存在的状态", false, fields.clone(), "工部路A", 1_000, 600, None)
            .unwrap_err();
        assert!(matches!(e, ClaimCheckError::UnknownStatus(_)));
        assert!(e.to_string().contains("状态串未知"));
        // 未知状态/待批准/空 fields 同样拒绝
        assert!(claim_check("未知", false, fields.clone(), "工部", 1_000, 600, None).is_err());
        assert!(claim_check("待派", true, fields, "工部", 1_000, 600, None).is_err());
        assert!(claim_check("待派", false, vec![], "工部", 1_000, 600, None).is_err());
    }

    #[test]
    fn claim_check_existing_active_rejected_expired_reclaimed() {
        let fields = vec![("标题".into(), "工程控制台".into())];
        let active = ExistingClaim {
            holder: Some("工部路A".into()),
            token_hash: Some(sha256_hex(b"tok-a")),
            expires_at: Some(1_900),
            reclaims: 0,
        };
        let e = claim_check(
            "待派",
            false,
            fields.clone(),
            "工部路B",
            1_100,
            600,
            Some(active),
        )
        .unwrap_err();
        assert!(matches!(
            e,
            ClaimCheckError::Rejected(ClaimError::AlreadyClaimed { .. })
        ));
        // 过期已有领取可回收, reclaimed 明标且累计次数延续
        let expired = ExistingClaim {
            holder: Some("工部路A".into()),
            token_hash: Some(sha256_hex(b"tok-a")),
            expires_at: Some(1_060),
            reclaims: 2,
        };
        let r = claim_check("待派", false, fields.clone(), "工部路B", 1_100, 600, Some(expired))
            .unwrap();
        assert!(r.reclaimed_expired && r.reclaims == 3);
        // 过期时刻缺失按过期回收; tokenHash 空串按无领取不算回收
        let no_expiry = ExistingClaim {
            holder: Some("工部路A".into()),
            token_hash: Some(sha256_hex(b"tok-a")),
            expires_at: None,
            reclaims: 0,
        };
        assert!(
            claim_check("待派", false, fields.clone(), "工部路B", 1_100, 600, Some(no_expiry))
                .unwrap()
                .reclaimed_expired
        );
        let empty_hash = ExistingClaim {
            holder: Some("工部路A".into()),
            token_hash: Some(String::new()),
            expires_at: Some(9_999),
            reclaims: 0,
        };
        assert!(
            !claim_check("待派", false, fields, "工部路B", 1_100, 600, Some(empty_hash))
                .unwrap()
                .reclaimed_expired
        );
    }

    #[test]
    fn claim_check_exact_status_and_separator_variants() {
        // 补位批B矩阵: 状态带空白 Python 拒绝, Rust 不许 trim 放行
        let fields = vec![("标题".into(), "工程控制台".into())];
        for st in [" 待派", "待派 ", "\t待派\n"] {
            assert!(matches!(
                claim_check(st, false, fields.clone(), "工部", 1_000, 600, None),
                Err(ClaimCheckError::UnknownStatus(_))
            ), "状态 {st:?} 应拒绝");
        }
        // transition 口径仍 trim(与 Python transition strip 同), 不受影响
        assert_eq!(Status::from_ledger_str(" 待派 "), Some(Status::PendingDispatch));
        // \u{1c}-\u{1f} 分隔暂停变体同拦(Python isspace 口径)
        for text in ["second\u{1c}chance", "种\u{1d}种", "zhong\u{1e}zhong",
                     "second\u{1f}chance"] {
            assert!(is_paused(text), "应拦: {text:?}");
        }
    }

    #[test]
    fn claim_check_precise_us_fractional_expiry() {
        // 同秒内分数过期: exp=now+0.5s 活跃拒绝; exp=now-1us 过期回收
        let fields = vec![("标题".into(), "工程控制台".into())];
        let now_us = 1_700_000_000_000_000i64;
        let active = ExistingClaim {
            holder: Some("路A".into()),
            token_hash: Some(sha256_hex(b"tok-a")),
            expires_at: Some(now_us + 500_000),
            reclaims: 0,
        };
        assert!(claim_check_precise_us(
            "待派", false, fields.clone(), "路B", now_us, 600, Some(active)
        ).is_err());
        let expired = ExistingClaim {
            holder: Some("路A".into()),
            token_hash: Some(sha256_hex(b"tok-a")),
            expires_at: Some(now_us - 1),
            reclaims: 0,
        };
        let r = claim_check_precise_us(
            "待派", false, fields, "路B", now_us, 600, Some(expired)
        ).unwrap();
        assert!(r.reclaimed_expired);
        assert_eq!(r.expires_at, now_us + 600_000_000);
    }

    #[test]
    fn claim_time_overflow_rejected_not_wrapped() {
        // 外审修复8: 外部 now=i64::MAX / 超大 lease 不许溢出 panic 或回绕
        let fields = vec![("标题".into(), "工程控制台".into())];
        assert!(matches!(
            claim_check_precise_us("待派", false, fields.clone(), "路B", i64::MAX, 60, None),
            Err(ClaimCheckError::Rejected(ClaimError::TimeOverflow))
        ));
        assert!(matches!(
            claim_check_precise_us("待派", false, fields, "路B", 1_000, u64::MAX, None),
            Err(ClaimCheckError::Rejected(ClaimError::LeaseOutOfRange(_)))
        ));
    }

    #[test]
    fn sha256_known_vectors() {
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(
            sha256_hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
    }
}
