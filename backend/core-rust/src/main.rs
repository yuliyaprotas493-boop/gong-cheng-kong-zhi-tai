// console-core: 控制台核心(Rust, 零依赖, 单二进制)
// 职责(不容易出错、要快的核心):
//   1. snapshot: 校验各 *-live.json 可解析/无密钥形状, 原子写一份紧凑总快照
//      console-snapshot.json(计数+新鲜度+哈希), 前端一次读取, 不再逐份等。
//   2. translate: 把执行者上报的审批原文转译成绽能看懂的卡:
//      一句话标题/这事干嘛/为什么要你定/选项(每个选项写清点了会怎样)。
//      原文只进 detail 折叠区, 不上卡面。无选项的卡不许产出。
// 用法:
//   console-core snapshot <data_dir> [out_path]
//   console-core translate <cards.json> [out_path]   // 输入: 数组或 {cards:[...]}
//   console-core selftest
//   console-core health <w:<wakeup>|none> <age|none> [yes|no|unknown] [started0|1]
//     [unconfirmed|none] [awaiting0|1] [configured|-1] [receipt_kind|none]
//     [unconfirmed_bad0|1] [receipt_note0..3]  (生产单判定, Python 只提取事实;
//     wakeup 带 w: 前缀与缺失哨兵 none 区分, 裸枚举兼容旧调用; age/unconfirmed 浮点)
//   console-core scan <file>  (读失败拒绝放行 exit1)
//   console-core scan --batch  (stdin 逐行路径, TSV 输出, 读失败 exit3 无 hits= 行)
//   console-core claim-check  (纯状态机探针)
//   console-core claim-check --stdin  (生产单判定: 读 JSON 真 claim 判定,
//                              nowUs/expiresAtUs 微秒整数串, 不收真 token 只收
//                              tokenHash, 畸形 exit2; Python 薄壳提取事实+唯一写者)
//   console-core transition-check --stdin  (生产单判定: 读 JSON 状态迁移判定: 迁移表/
//                              未知出口/回执结论/暂停全拦/终态, 畸形 exit2;
//                              Python 薄壳提取事实, 回滚开关降级纯 Python 非等价)
//   console-core prepare-check --stdin  (生产单判定: dispatch-prepare 判定: 可派状态/
//                              暂停/领取微秒/待批准/guard/家族额度预检含文案/幂等, 畸形 exit2)
//   console-core refill-check --stdin   (生产单判定: refill-plan 判定: gap/want/池排序/
//                              逐项跳过含 detail 与占用演化, 畸形 exit2)
//   console-core artifact-check --stdin  (生产单判定: 读 JSON {policy,names}
//                              附件策略校验+文件名判定, 畸形 exit2/策略不合法 exit1;
//                              Python 薄壳读策略文件, 回滚开关降级纯 Python 非等价)
//   console-core snapshot-check --stdin (生产单判定: snapshot_guard 校验判定,
//                              Python 薄壳解析时间提取事实, 畸形 exit2)
//   console-core quota-evidence-check --stdin (生产单判定: quota_evidence
//                              route/freshness 判定, Python 薄壳提取时间事实, 畸形 exit2)
//   console-core bot-quota-check --stdin (生产单判定: bot_quota.evaluate
//                              席位判定/status 合并/fallback/alerts, Python 薄壳
//                              提取事实, 畸形 exit2)
//   console-core goal-contract-check --stdin (生产单判定: goal_contract
//                              validate/allows/accepted/repair 纯判定,
//                              Python 薄壳提取 permits 对+保类型编码, 畸形 exit2)
//   console-core issue-event-check --stdin (生产单判定: issue_event 非密钥
//                              纯判定四件, Python 薄壳提取事实+保类型编码,
//                              verify/HMAC/secret 不入 Rust, 畸形 exit2)
//   console-core channel-task-check --stdin (生产单判定: channel_tasks
//                              状态迁移/revision/祖先阻塞/可派发四件,
//                              Python 薄壳提取事实+保类型编码, 畸形 exit2)
//   console-core route-attention-check --stdin (生产单判定: channel_tasks
//                              route/成员名/attention 队列计数/守卫/唤醒去重判定,
//                              Python 薄壳提取事实+保类型编码, 畸形 exit2)
//   console-core org-check --stdin      (生产单判定: organization
//                              validate_bindings/permits/select_binding/
//                              reconcile 席位绑定纯判定, Python 薄壳提取
//                              事实+保类型编码, 不收 secret, 畸形 exit2)
//   console-core resource-config-check --stdin (生产单判定: resource_config
//                              binding_problem/validate_routes/pool_config
//                              路由与池纯判定, validate_bindings 复用 org
//                              判定同 spawn, Python 薄壳提取事实+保类型
//                              编码, index 额外字段过滤, 畸形 exit2)
//   console-core goal-replan-check --stdin (生产单判定: goal_replan_policy
//                              due 分阶段判定, 回调留 Python 薄壳惰性调用,
//                              deferred exception 事实短路点重抛, 畸形 exit2)
//   console-core goal-schedule-check --stdin (生产单判定: goal_schedule
//                              注册表/row 校验判定, prompt 正文不入 stdin
//                              只送事实, 畸形 exit2)
//   console-core goal-review-check --stdin (生产单判定: goal_review
//                              decision 结构/due 判定, evidence/conditions
//                              正文不入 stdin 只送事实, 畸形 exit2)
//   console-core model-resources-check --stdin (生产单判定:
//                              model_resources 选择核 goal_funding_allowed/
//                              goal_bindings + option_values/find_option/
//                              confirm, value/id 正文不入 stdin 只送
//                              类别/布尔/sha256 事实, 畸形 exit2)
//   console-core cost-amount-check --stdin (生产单判定:
//                              cost_amount 渠道匹配/牌价估算/每渠道
//                              金额 status missing 判定, agent/model/
//                              status 原文不入 stdin 只送布尔/类别/
//                              数值编码, 畸形 exit2)
//   console-core context-guard-check --stdin (生产单判定:
//                              context_guard 水位判定核 window_for/
//                              seat_unknown_reason/est_after/
//                              claude_est_usd/collect 行水位/
//                              decide 处置 plan, agent/model/
//                              channel/title 原文不入 stdin 只送
//                              布尔/类别/数值编码, 畸形 exit2)
//   console-core seat-selection-check --stdin (生产单判定:
//                              seat_selection assess/probe/recent/
//                              recommend/apply 判定核, seat/binding/
//                              receipt 原文不入 stdin 只送布尔/数值
//                              编码, 畸形 exit2)
//   console-core seat-usage-check --stdin (生产单判定:
//                              seat_usage extract_usage usage 归一
//                              判定核, resp/model/正文原文不入
//                              stdin 只送布尔/数值编码, 畸形 exit2)
//   console-core bot-continuity-check --stdin (生产单判定:
//                              bot_continuity prefer_healthy
//                              failed 谓词+稳定排序/protect 末路
//                              保护判定核, seat/binding/health/
//                              department 原文不入 stdin 只送
//                              布尔/数值编码, 畸形 exit2)
//   console-core receipt-recovery-check --stdin (生产单判定:
//                              receipt_recovery 身份门短路链/
//                              回执裁决判定核, task/receipt/
//                              prompt/摘要原文不入 stdin 只送
//                              布尔事实, 畸形 exit2)
//   console-core goal-projection-check --stdin (生产单判定:
//                              goal_projection delivery_recorded
//                              交付记账判定核, task/goal/proof/
//                              evidence/digest 原文不入 stdin
//                              只送布尔事实, 畸形 exit2)
//   console-core issue-inbox-summary-check --stdin (生产单判定:
//                              github_issue_queue _valid_inbox_summary
//                              摘要有效性判定核, value/title/url/kind/
//                              source/id 原文不入 stdin 只送布尔/枚举
//                              事实, 畸形 exit2)
//   console-core public-model-candidate-check --stdin (生产单判定:
//                              public_model_data named_model/candidate
//                              候选判定核, source/response/data/model/
//                              价格原文不入 stdin 只送布尔事实, 畸形 exit2)
//   console-core engineering-record-check --stdin (生产单判定:
//                              goal_engineering _record_matches
//                              交付记录匹配判定核, policy/spec/task/
//                              proof/evidence/digest 原文不入 stdin
//                              只送布尔事实, 畸形 exit2)
//   console-core rollover-note-check --stdin (生产单判定:
//                              rollover validate_note 交接说明
//                              非空闸判定核, 说明原文/路径不入
//                              stdin 只送布尔/数值事实, 畸形 exit2)
//   console-core permission-selection-check --stdin (生产单判定:
//                              acp_console_client _permission_selection
//                              权限选择安全闸判定核, approver 原文/
//                              optionId 不入 stdin 只送布尔事实,
//                              畸形 exit2)
//   console-core safe-path-check --stdin (生产单判定:
//                              engineering_artifact safe_path
//                              相对路径安全闸判定核, 路径原文/
//                              分段不入 stdin 只送布尔/数值事实,
//                              畸形 exit2)
//   console-core image-dimensions-check --stdin (生产单判定:
//                              acp_images _dimensions 图片宽高
//                              范围判定核, 图片字节/路径不入
//                              stdin 只送布尔/钳制数值事实,
//                              畸形 exit2)
//   console-core context-text-check --stdin (生产单判定:
//                              terminal_context validate_text
//                              上下文文本校验判定核, 文本原文
//                              不入 stdin 只送布尔/钳制数值事实,
//                              畸形 exit2)
//   console-core session-id-check --stdin (生产单判定:
//                              acp_conversation_store
//                              _safe_session_id 会话标识校验
//                              判定核, 标识原文不入 stdin
//                              只送布尔/钳制数值事实, 畸形 exit2)
//   console-core batch-check --stdin (批量判定: 一次 spawn 处理多条
//                              channel-task/route-attention/goal-contract/
//                              issue-event 判定可混批, 逐条
//                              ok/error/malformed 三态等长同序, 逐条结构畸形
//                              只拒绝该条不污染他条, 信封畸形整体 exit2;
//                              判定源与单条子命令共用 check_case, 单条路径
//                              保留作回滚/oracle)
//   console-core gate-scan <root> [--config F] [--script-dir D] [--files-from F]
//                              (推仓闸门判定, gate.rs; --files-from 只扫确切上传集)
//   console-core health-json  (stdin status JSON -> goalAutorun 判定 JSON; 仅对照/候选,
//                              禁挂生产: 生产 health 为 Rust health 单判定, Python 薄壳)
//   console-core claim-decide (stdin {action,item,...} -> 领取判定 JSON; 仅对照/候选,
//                              禁挂生产: 需传真 token, 生产 claim-check 单判定 token 不出进程;
//                              落盘唯一写者仍 Python flock+原子写)
// 退出码: 0=Ok或Unknown未受阻(exit0不等于健康须看level); 1=Blocked/scan命中/scan读失败; 2=用法错误。
mod artifact;
mod batch;
mod channel_task;
mod bot_quota;
mod claim;
mod dashboard;
mod gate;
mod goal_contract;
mod goal_replan;
mod goal_review;
mod model_resources;
mod cost_amount;
mod context_guard;
mod goal_schedule;
mod guard_evidence;
mod health;
mod issue_event;
mod scan;
mod prepare;
mod transition;
mod index;
mod ledger;
mod org;
mod resource_config;
mod quota;
mod route_attention;
mod seat_selection;
mod bot_continuity;
mod receipt_recovery;
mod goal_projection;
mod issue_inbox_summary;
mod public_model_candidate;
mod engineering_record;
mod rollover_note;
mod permission_selection;
mod safe_path;
mod image_dimensions;
mod context_text;
mod session_id;
mod seat_usage;

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

// ---------- 最小 JSON(解析+紧凑序列化), 零依赖 ----------
#[derive(Debug, Clone, PartialEq)]
pub(crate) enum J {
    Null,
    Bool(bool),
    Num(f64),
    Str(String),
    Arr(Vec<J>),
    Obj(Vec<(String, J)>),
}
impl J {
    pub(crate) fn get(&self, k: &str) -> Option<&J> {
        match self {
            J::Obj(m) => m.iter().find(|(a, _)| a == k).map(|(_, v)| v),
            _ => None,
        }
    }
    pub(crate) fn as_str(&self) -> &str {
        match self {
            J::Str(s) => s,
            _ => "",
        }
    }
    pub(crate) fn count(&self) -> usize {
        match self {
            J::Arr(a) => a.len(),
            J::Obj(m) => m.len(),
            _ => 0,
        }
    }
}
struct P<'a> {
    s: &'a str,
    b: &'a [u8],
    i: usize,
    depth: usize,
}
impl<'a> P<'a> {
    #[inline(always)]
    fn ws(&mut self) {
        let len = self.b.len();
        while self.i < len && matches!(self.b[self.i], b' ' | b'\t' | b'\n' | b'\r') {
            self.i += 1;
        }
    }
    fn val(&mut self) -> Result<J, String> {
        // 深度上限与 decode 512 同口径: 外部深嵌套 JSON 不许递归栈溢出 abort,
        // 超限按解析失败 fail-closed (调用方 malformed/拒绝, 不造绿)。
        self.depth += 1;
        if self.depth > 512 {
            self.depth -= 1;
            return Err(format!("JSON 嵌套过深 @{}", self.i));
        }
        let r = self.val_inner();
        self.depth -= 1;
        r
    }
    fn val_inner(&mut self) -> Result<J, String> {
        self.ws();
        match self.b.get(self.i) {
            Some(b'{') => {
                self.i += 1;
                let mut m = Vec::new();
                self.ws();
                if self.b.get(self.i) == Some(&b'}') {
                    self.i += 1;
                    return Ok(J::Obj(m));
                }
                loop {
                    self.ws();
                    if self.b.get(self.i) != Some(&b'"') {
                        return Err(format!("对象键不是字符串 @{}", self.i));
                    }
                    let k = self.string()?;
                    self.ws();
                    if self.b.get(self.i) != Some(&b':') {
                        return Err(format!("缺冒号 @{}", self.i));
                    }
                    self.i += 1;
                    let v = self.val()?;
                    m.push((k, v));
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b'}') => {
                            self.i += 1;
                            return Ok(J::Obj(m));
                        }
                        _ => return Err(format!("对象未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'[') => {
                self.i += 1;
                let mut a = Vec::new();
                self.ws();
                if self.b.get(self.i) == Some(&b']') {
                    self.i += 1;
                    return Ok(J::Arr(a));
                }
                loop {
                    a.push(self.val()?);
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b']') => {
                            self.i += 1;
                            return Ok(J::Arr(a));
                        }
                        _ => return Err(format!("数组未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'"') => Ok(J::Str(self.string()?)),
            Some(b't') => self.lit("true", J::Bool(true)),
            Some(b'f') => self.lit("false", J::Bool(false)),
            Some(b'n') => self.lit("null", J::Null),
            Some(c) if *c == b'-' || c.is_ascii_digit() => self.num(),
            _ => Err(format!("意外字符 @{}", self.i)),
        }
    }
    #[inline]
    fn lit(&mut self, s: &str, v: J) -> Result<J, String> {
        if self.b[self.i..].starts_with(s.as_bytes()) {
            self.i += s.len();
            Ok(v)
        } else {
            Err(format!("字面量错误 @{}", self.i))
        }
    }
    #[inline]
    fn num(&mut self) -> Result<J, String> {
        let st = self.i;
        let len = self.b.len();
        let neg = self.b[self.i] == b'-';
        if neg {
            self.i += 1;
        }
        let digit_st = self.i;
        let mut int_val: i64 = 0;
        let mut is_simple_int = true;
        while self.i < len {
            let c = self.b[self.i];
            if c.is_ascii_digit() {
                if is_simple_int {
                    if self.i - digit_st < 15 {
                        int_val = int_val * 10 + (c - b'0') as i64;
                    } else {
                        is_simple_int = false;
                    }
                }
                self.i += 1;
            } else if matches!(c, b'.' | b'e' | b'E' | b'+' | b'-') {
                is_simple_int = false;
                self.i += 1;
            } else {
                break;
            }
        }
        if is_simple_int && self.i > digit_st {
            let v = if neg { -int_val } else { int_val };
            return Ok(J::Num(v as f64));
        }
        self.s[st..self.i]
            .parse::<f64>()
            .map(J::Num)
            .map_err(|_| format!("数字错误 @{st}"))
    }
    #[inline]
    fn string(&mut self) -> Result<String, String> {
        self.i += 1; // 开引号
        let start = self.i;
        let b = self.b;
        let len = b.len();
        // 快路径：无转义字符时直接整段切片拷贝（输入已是合法 UTF-8，无需逐字节重校验）
        while self.i < len {
            let c = b[self.i];
            if c == b'"' {
                let slice = &self.s[start..self.i];
                self.i += 1;
                return Ok(slice.to_string());
            }
            if c == b'\\' {
                break;
            }
            self.i += 1;
        }
        if self.i >= len {
            return Err("字符串未闭合".into());
        }
        // 慢路径：含转义字符，批量拷贝无转义区间
        let mut out = String::with_capacity((self.i - start) + 16);
        out.push_str(&self.s[start..self.i]);
        loop {
            let c = *b.get(self.i).ok_or("字符串未闭合")?;
            if c == b'"' {
                self.i += 1;
                return Ok(out);
            }
            if c == b'\\' {
                self.i += 1;
                let e = *b.get(self.i).ok_or("转义未闭合")?;
                self.i += 1;
                match e {
                    b'"' => out.push('"'),
                    b'\\' => out.push('\\'),
                    b'/' => out.push('/'),
                    b'b' => out.push('\u{8}'),
                    b'f' => out.push('\u{c}'),
                    b'n' => out.push('\n'),
                    b'r' => out.push('\r'),
                    b't' => out.push('\t'),
                    b'u' => {
                        let h = |p: &mut P| -> Result<u32, String> {
                            let s = p.b.get(p.i..p.i + 4).ok_or("unicode 转义太短")?;
                            p.i += 4;
                            let mut v = 0u32;
                            for &x in s {
                                let d = match x {
                                    b'0'..=b'9' => (x - b'0') as u32,
                                    b'a'..=b'f' => (x - b'a' + 10) as u32,
                                    b'A'..=b'F' => (x - b'A' + 10) as u32,
                                    _ => return Err("unicode 十六进制".to_string()),
                                };
                                v = (v << 4) | d;
                            }
                            Ok(v)
                        };
                        let mut cp = h(self)?;
                        if (0xD800..0xDC00).contains(&cp)
                            && b.get(self.i) == Some(&b'\\')
                            && b.get(self.i + 1) == Some(&b'u')
                        {
                            self.i += 2;
                            let lo = h(self)?;
                            // lo 非低代理时不得做 lo-0xDC00 (u32 下溢, overflow-checks 下 abort);
                            // 置 U+FFFD 且已消费的第二个转义不回退, 与旧 release 回绕后
                            // char::from_u32=None 走 U+FFFD 的结果一致 (lo<0xDC00 时)。
                            cp = if (0xDC00..=0xDFFF).contains(&lo) {
                                0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00)
                            } else {
                                0xFFFD
                            };
                        }
                        out.push(char::from_u32(cp).unwrap_or('\u{fffd}'));
                    }
                    _ => return Err("未知转义".into()),
                }
            } else {
                let chunk_start = self.i;
                self.i += 1;
                while self.i < len && b[self.i] != b'"' && b[self.i] != b'\\' {
                    self.i += 1;
                }
                out.push_str(&self.s[chunk_start..self.i]);
            }
        }
    }
    #[inline]
    fn skip_str(&mut self) -> Result<(), String> {
        self.i += 1; // '"'
        let b = self.b;
        let len = b.len();
        while self.i < len {
            let c = b[self.i];
            if c == b'"' {
                self.i += 1;
                return Ok(());
            }
            if c == b'\\' {
                self.i += 1;
                let e = *b.get(self.i).ok_or("转义未闭合")?;
                self.i += 1;
                if e == b'u' {
                    if self.i + 4 > len {
                        return Err("unicode 转义太短".into());
                    }
                    self.i += 4;
                }
            } else {
                self.i += 1;
            }
        }
        Err("字符串未闭合".into())
    }
    fn skip_val(&mut self) -> Result<usize, String> {
        self.depth += 1;
        if self.depth > 512 {
            self.depth -= 1;
            return Err(format!("JSON 嵌套过深 @{}", self.i));
        }
        let r = self.skip_val_inner();
        self.depth -= 1;
        r
    }
    fn skip_val_inner(&mut self) -> Result<usize, String> {
        self.ws();
        match self.b.get(self.i) {
            Some(b'{') => {
                self.i += 1;
                self.ws();
                if self.b.get(self.i) == Some(&b'}') {
                    self.i += 1;
                    return Ok(0);
                }
                let mut count = 0usize;
                loop {
                    self.ws();
                    if self.b.get(self.i) != Some(&b'"') {
                        return Err(format!("对象键不是字符串 @{}", self.i));
                    }
                    self.skip_str()?;
                    self.ws();
                    if self.b.get(self.i) != Some(&b':') {
                        return Err(format!("缺冒号 @{}", self.i));
                    }
                    self.i += 1;
                    self.skip_val()?;
                    count += 1;
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b'}') => {
                            self.i += 1;
                            return Ok(count);
                        }
                        _ => return Err(format!("对象未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'[') => {
                self.i += 1;
                self.ws();
                if self.b.get(self.i) == Some(&b']') {
                    self.i += 1;
                    return Ok(0);
                }
                let mut count = 0usize;
                loop {
                    self.skip_val()?;
                    count += 1;
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b']') => {
                            self.i += 1;
                            return Ok(count);
                        }
                        _ => return Err(format!("数组未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'"') => {
                self.skip_str()?;
                Ok(0)
            }
            Some(b't') => {
                self.lit("true", J::Bool(true))?;
                Ok(0)
            }
            Some(b'f') => {
                self.lit("false", J::Bool(false))?;
                Ok(0)
            }
            Some(b'n') => {
                self.lit("null", J::Null)?;
                Ok(0)
            }
            Some(c) if *c == b'-' || c.is_ascii_digit() => {
                self.num()?;
                Ok(0)
            }
            _ => Err(format!("意外字符 @{}", self.i)),
        }
    }
}
pub(crate) fn validate_and_count_top_level(s: &str) -> Result<BTreeMap<String, usize>, String> {
    let mut p = P { s, b: s.as_bytes(), i: 0, depth: 0 };
    p.ws();
    let mut counts = BTreeMap::new();
    if p.b.get(p.i) == Some(&b'{') {
        p.i += 1;
        p.ws();
        if p.b.get(p.i) == Some(&b'}') {
            p.i += 1;
        } else {
            loop {
                p.ws();
                if p.b.get(p.i) != Some(&b'"') {
                    return Err(format!("对象键不是字符串 @{}", p.i));
                }
                let k = p.string()?;
                p.ws();
                if p.b.get(p.i) != Some(&b':') {
                    return Err(format!("缺冒号 @{}", p.i));
                }
                p.i += 1;
                let n = p.skip_val()?;
                if n > 0 {
                    counts.insert(k, n);
                }
                p.ws();
                match p.b.get(p.i) {
                    Some(b',') => p.i += 1,
                    Some(b'}') => {
                        p.i += 1;
                        break;
                    }
                    _ => return Err(format!("对象未闭合 @{}", p.i)),
                }
            }
        }
    } else {
        p.skip_val()?;
    }
    p.ws();
    if p.i != p.b.len() {
        return Err(format!("尾部多余内容 @{}", p.i));
    }
    Ok(counts)
}
pub(crate) fn parse(s: &str) -> Result<J, String> {
    let mut p = P { s, b: s.as_bytes(), i: 0, depth: 0 };
    let v = p.val()?;
    p.ws();
    if p.i != p.b.len() {
        return Err(format!("尾部多余内容 @{}", p.i));
    }
    Ok(v)
}
#[inline]
pub(crate) fn push_u64(mut n: u64, out: &mut String) {
    let mut buf = [0u8; 20];
    let mut i = 20;
    if n == 0 {
        out.push('0');
        return;
    }
    while n > 0 {
        i -= 1;
        buf[i] = b'0' + (n % 10) as u8;
        n /= 10;
    }
    // SAFETY: buf[i..] is pure ASCII digits
    out.push_str(unsafe { std::str::from_utf8_unchecked(&buf[i..]) });
}
#[inline]
fn push_i64(n: i64, out: &mut String) {
    if n < 0 {
        out.push('-');
        push_u64(n.wrapping_neg() as u64, out);
    } else {
        push_u64(n as u64, out);
    }
}
#[inline]
pub(crate) fn esc(s: &str, out: &mut String) {
    out.push('"');
    let b = s.as_bytes();
    let mut start = 0;
    for (i, &c) in b.iter().enumerate() {
        if c < 0x20 || c == b'"' || c == b'\\' {
            if start < i {
                out.push_str(&s[start..i]);
            }
            match c {
                b'"' => out.push_str("\\\""),
                b'\\' => out.push_str("\\\\"),
                b'\n' => out.push_str("\\n"),
                b'\r' => out.push_str("\\r"),
                b'\t' => out.push_str("\\t"),
                _ => {
                    use std::fmt::Write;
                    let _ = write!(out, "\\u{:04x}", c);
                }
            }
            start = i + 1;
        }
    }
    if start < b.len() {
        out.push_str(&s[start..]);
    }
    out.push('"');
}
fn dump(v: &J, out: &mut String) {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        J::Num(n) => {
            if n.fract() == 0.0 && n.abs() < 9e15 {
                push_i64(*n as i64, out);
            } else {
                use std::fmt::Write;
                let _ = write!(out, "{n}");
            }
        }
        J::Str(s) => esc(s, out),
        J::Arr(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                dump(x, out);
            }
            out.push(']');
        }
        J::Obj(m) => {
            out.push('{');
            for (i, (k, x)) in m.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                esc(k, out);
                out.push(':');
                dump(x, out);
            }
            out.push('}');
        }
    }
}
pub(crate) fn to_string_with_cap(v: &J, cap: usize) -> String {
    let mut s = String::with_capacity(cap);
    dump(v, &mut s);
    s
}
pub(crate) fn to_string(v: &J) -> String {
    to_string_with_cap(v, 512)
}
pub(crate) fn obj(pairs: Vec<(&str, J)>) -> J {
    J::Obj(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}
pub(crate) fn s(v: &str) -> J {
    J::Str(v.to_string())
}

// ---------- 密钥形状扫描(与 refresh.py 同口径, 零分配单遍扫描, 只报有无不回显) ----------
#[inline(always)]
fn eq_ignore_ascii(hay: &[u8], pos: usize, pat: &[u8]) -> bool {
    if pos + pat.len() > hay.len() {
        return false;
    }
    let slice = &hay[pos..pos + pat.len()];
    for i in 0..pat.len() {
        if slice[i].to_ascii_lowercase() != pat[i] {
            return false;
        }
    }
    true
}

#[inline]
fn check_kv_secret(b: &[u8], after_key: usize) -> bool {
    let mut i = after_key;
    let len = b.len();
    while i < len && matches!(b[i], b' ' | b'\t' | b'"' | b'\'') {
        i += 1;
    }
    if i >= len || (b[i] != b':' && b[i] != b'=') {
        return false;
    }
    i += 1;
    while i < len && matches!(b[i], b' ' | b'\t' | b'\n' | b'\r') {
        i += 1;
    }
    if i >= len || (b[i] != b'"' && b[i] != b'\'') {
        return false;
    }
    i += 1;
    let mut count = 0usize;
    while i < len && b[i] != b'"' && b[i] != b'\'' {
        // Count UTF-8 chars (leading bytes only) to match .chars().count() >= 8
        if (b[i] & 0xC0) != 0x80 {
            count += 1;
            if count >= 8 {
                return true;
            }
        }
        i += 1;
    }
    false
}

#[inline]
fn check_token_run(b: &[u8], pos: usize, pat_len: usize) -> bool {
    let boundary_ok = pos == 0 || !b[pos - 1].is_ascii_alphanumeric();
    if !boundary_ok {
        return false;
    }
    let mut i = pos + pat_len;
    let len = b.len();
    let mut run = 0usize;
    while i < len {
        let c = b[i];
        if c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_' | b'.') {
            run += 1;
            if run >= 16 {
                return true;
            }
            i += 1;
        } else {
            break;
        }
    }
    false
}

pub(crate) fn has_secret_shape(text: &str) -> bool {
    let b = text.as_bytes();
    let len = b.len();
    let mut i = 0;
    while i < len {
        match b[i] {
            b'e' | b'E' => {
                if eq_ignore_ascii(b, i, b"enc:v2:") {
                    return true;
                }
            }
            b's' | b'S' => {
                if eq_ignore_ascii(b, i, b"sk-") && check_token_run(b, i, 3) {
                    return true;
                }
                if eq_ignore_ascii(b, i, b"secret") && check_kv_secret(b, i + 6) {
                    return true;
                }
            }
            b'b' | b'B' => {
                if eq_ignore_ascii(b, i, b"bearer ") && check_token_run(b, i, 7) {
                    return true;
                }
            }
            b'a' | b'A' => {
                if (eq_ignore_ascii(b, i, b"api_key") || eq_ignore_ascii(b, i, b"api-key"))
                    && check_kv_secret(b, i + 7)
                {
                    return true;
                }
                if eq_ignore_ascii(b, i, b"apikey") && check_kv_secret(b, i + 6) {
                    return true;
                }
                if eq_ignore_ascii(b, i, b"access_token") && check_kv_secret(b, i + 12) {
                    return true;
                }
            }
            b'p' | b'P' => {
                if eq_ignore_ascii(b, i, b"password") && check_kv_secret(b, i + 8) {
                    return true;
                }
            }
            _ => {}
        }
        i += 1;
    }
    false
}

pub(crate) struct Fnv1a(u64);
impl Fnv1a {
    #[inline]
    pub(crate) fn new() -> Self {
        Self(0xcbf29ce484222325)
    }
    #[inline]
    pub(crate) fn update(&mut self, bytes: &[u8]) {
        let mut h = self.0;
        for &b in bytes {
            h ^= b as u64;
            h = h.wrapping_mul(0x100000001b3);
        }
        self.0 = h;
    }
    #[inline]
    pub(crate) fn update_u64_decimal(&mut self, mut n: u64) {
        if n == 0 {
            self.update(b"0");
            return;
        }
        let mut buf = [0u8; 20];
        let mut i = 20;
        while n > 0 {
            i -= 1;
            buf[i] = b'0' + (n % 10) as u8;
            n /= 10;
        }
        self.update(&buf[i..]);
    }
    #[inline]
    pub(crate) fn finish_hex(self) -> String {
        format!("{:016x}", self.0)
    }
}

pub(crate) fn fnv1a(bytes: &[u8]) -> String {
    let mut h = Fnv1a::new();
    h.update(bytes);
    h.finish_hex()
}
pub(crate) fn now_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0)
}
pub(crate) fn iso_utc_from_secs(secs: u64) -> String {
    // Civil-from-days algorithm (Howard Hinnant), zero dependencies
    let z = (secs / 86400) as i64 + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = (z - era * 146097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    let rem = secs % 86400;
    let hh = rem / 3600;
    let mm = (rem % 3600) / 60;
    let ss = rem % 60;
    format!("{y:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}Z")
}
pub(crate) fn parse_iso_utc_secs(iso: &str) -> Option<i64> {
    // 解析 YYYY-MM-DDTHH:MM:SS[.ffffff](Z|+HH:MM|-HH:MM)
    let b = iso.trim().as_bytes();
    if b.len() < 19 {
        return None;
    }
    if b[4] != b'-' || b[7] != b'-' || (b[10] != b'T' && b[10] != b' ') || b[13] != b':' || b[16] != b':' {
        return None;
    }
    let dig = |s: &[u8]| std::str::from_utf8(s).ok()?.parse::<i64>().ok();
    let y = dig(&b[0..4])?;
    let m = dig(&b[5..7])?;
    let d = dig(&b[8..10])?;
    let hh = dig(&b[11..13])?;
    let mm = dig(&b[14..16])?;
    let ss = dig(&b[17..19])?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) || hh > 23 || mm > 59 || ss > 60 {
        return None;
    }
    let mut i = 19;
    if i < b.len() && b[i] == b'.' {
        i += 1;
        while i < b.len() && b[i].is_ascii_digit() {
            i += 1;
        }
    }
    let mut tz_offset: i64 = 0;
    if i < b.len() {
        match b[i] {
            b'Z' | b'z' => {}
            b'+' | b'-' => {
                let sign = if b[i] == b'+' { 1 } else { -1 };
                let rest = &b[i + 1..];
                if rest.len() >= 5 && rest[2] == b':' {
                    let oh = dig(&rest[0..2])?;
                    let om = dig(&rest[3..5])?;
                    tz_offset = sign * (oh * 3600 + om * 60);
                } else if rest.len() >= 4 {
                    let oh = dig(&rest[0..2])?;
                    let om = dig(&rest[2..4])?;
                    tz_offset = sign * (oh * 3600 + om * 60);
                } else {
                    return None;
                }
            }
            _ => return None,
        }
    }
    // Days-from-civil (Howard Hinnant)
    let y_adj = if m <= 2 { y - 1 } else { y };
    let era = if y_adj >= 0 { y_adj } else { y_adj - 399 } / 400;
    let yoe = y_adj - era * 400;
    let mp = if m > 2 { m - 3 } else { m + 9 };
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + doe - 719468;
    Some(days * 86400 + hh * 3600 + mm * 60 + ss - tz_offset)
}

pub(crate) fn atomic_write(path: &Path, text: &str) -> Result<(), String> {
    let tmp = PathBuf::from(format!("{}.tmp", path.display()));
    fs::write(&tmp, text).map_err(|e| format!("写临时文件失败: {e}"))?;
    fs::rename(&tmp, path).map_err(|e| format!("原子落盘失败: {e}"))
}

// ---------- 实时进程扫描 (/proc, 零依赖, 毫秒级) ----------
#[derive(Debug, Clone)]
struct LiveProc {
    pid: u32,
    agent: String,
    kind: String, // "worker" | "daemon"
    comm: String,
}

fn classify_agent_proc(comm: &str, cmdline_parts: &[String]) -> Option<(&'static str, &'static str)> {
    let c = comm.trim().to_ascii_lowercase();
    // 排除自身及常见外壳/过滤工具
    if matches!(
        c.as_str(),
        "console-core" | "grep" | "rg" | "ps" | "timeout" | "bash" | "sh" | "zsh" | "fish"
    ) {
        return None;
    }
    let bin = cmdline_parts
        .first()
        .map(|s| {
            Path::new(s)
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("")
                .to_ascii_lowercase()
        })
        .unwrap_or_default();
    let joined = cmdline_parts.join(" ").to_ascii_lowercase();
    let is_daemon = joined.contains(" serve") || joined.contains("--service") || joined.contains("daemon");

    if c == "agy" || bin == "agy" || c == "antigravity" || bin == "antigravity" {
        return Some(("agy", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "claude" || bin == "claude" || joined.contains("@anthropic-ai/claude-code") {
        return Some(("claude-code", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "codex" || bin == "codex" || joined.contains("@openai/codex") {
        return Some(("codex", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "opencode" || bin == "opencode" {
        return Some(("opencode", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "qoder" || bin == "qoder" {
        return Some(("qoder", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "zcode" || bin == "zcode" {
        return Some(("zcode", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "gemini" || bin == "gemini" {
        return Some(("gemini", if is_daemon { "daemon" } else { "worker" }));
    }
    None
}

#[inline]
fn maybe_agent_comm(comm: &str) -> bool {
    let c = comm.trim();
    c.eq_ignore_ascii_case("agy")
        || c.eq_ignore_ascii_case("antigravity")
        || c.eq_ignore_ascii_case("claude")
        || c.eq_ignore_ascii_case("codex")
        || c.eq_ignore_ascii_case("opencode")
        || c.eq_ignore_ascii_case("qoder")
        || c.eq_ignore_ascii_case("zcode")
        || c.eq_ignore_ascii_case("gemini")
        || c.eq_ignore_ascii_case("node")
        || c.eq_ignore_ascii_case("nodejs")
        || c.eq_ignore_ascii_case("bun")
        || c.eq_ignore_ascii_case("deno")
        || c.eq_ignore_ascii_case("npx")
        || c.eq_ignore_ascii_case("npm")
        || c.eq_ignore_ascii_case("python")
        || c.eq_ignore_ascii_case("python3")
        || c.eq_ignore_ascii_case("env")
}

fn scan_live_processes() -> Vec<LiveProc> {
    let mut out = Vec::new();
    let rd = match fs::read_dir("/proc") {
        Ok(r) => r,
        Err(_) => return out,
    };
    let my_pid = std::process::id();
    let mut path_buf = String::with_capacity(48);
    for entry in rd.flatten() {
        let name = entry.file_name();
        let Some(ns) = name.to_str() else { continue };
        if !ns.as_bytes().first().map(|b| b.is_ascii_digit()).unwrap_or(false) {
            continue;
        }
        let pid: u32 = match ns.parse() {
            Ok(p) if p != my_pid => p,
            _ => continue,
        };
        path_buf.clear();
        path_buf.push_str("/proc/");
        path_buf.push_str(ns);
        path_buf.push_str("/comm");
        let comm = match fs::read_to_string(&path_buf) {
            Ok(s) => s.trim().to_string(),
            Err(_) => continue,
        };
        if !maybe_agent_comm(&comm) {
            continue;
        }
        path_buf.truncate(path_buf.len() - 4);
        path_buf.push_str("cmdline");
        let cmd_bytes = fs::read(&path_buf).unwrap_or_default();
        if cmd_bytes.is_empty() {
            continue;
        }
        let parts: Vec<String> = cmd_bytes
            .split(|b| *b == 0)
            .filter(|s| !s.is_empty())
            .take(8)
            .map(|s| String::from_utf8_lossy(s).to_string())
            .collect();
        if let Some((agent, kind)) = classify_agent_proc(&comm, &parts) {
            out.push(LiveProc {
                pid,
                agent: agent.to_string(),
                kind: kind.to_string(),
                comm,
            });
        }
    }
    out.sort_by_key(|p| p.pid);
    out
}

struct FileScanResult {
    name: String,
    ok: bool,
    bytes: u64,
    age_sec: f64,
    counts: BTreeMap<String, usize>,
    err: String,
    kept_doc: Option<J>,
}

fn scan_one_live_file(p: &Path) -> FileScanResult {
    let name = p.file_name().unwrap_or_default().to_string_lossy().to_string();
    let meta = fs::metadata(p).ok();
    let bytes = meta.as_ref().map(|m| m.len()).unwrap_or(0);
    let age_sec = meta
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.elapsed().ok())
        .map(|d| d.as_secs() as f64)
        .unwrap_or(-1.0);
    let keep = matches!(name.as_str(), "sessions-live.json" | "context-live.json" | "cost-live.json" | "ledger-live.json" | "file-index-live.json");
    match fs::read_to_string(p) {
        Ok(text) => {
            if has_secret_shape(&text) {
                FileScanResult {
                    name,
                    ok: false,
                    bytes,
                    age_sec,
                    counts: BTreeMap::new(),
                    err: "疑似密钥形状, 拒绝进快照".to_string(),
                    kept_doc: None,
                }
            } else if !keep {
                match validate_and_count_top_level(&text) {
                    Ok(c) => FileScanResult {
                        name,
                        ok: true,
                        bytes,
                        age_sec,
                        counts: c,
                        err: String::new(),
                        kept_doc: None,
                    },
                    Err(e) => FileScanResult {
                        name,
                        ok: false,
                        bytes,
                        age_sec,
                        counts: BTreeMap::new(),
                        err: format!("JSON 解析失败: {e}"),
                        kept_doc: None,
                    },
                }
            } else {
                match parse(&text) {
                    Ok(v) => {
                        let mut c = BTreeMap::new();
                        if let J::Obj(m) = &v {
                            for (k, x) in m {
                                let n = x.count();
                                if n > 0 {
                                    c.insert(k.clone(), n);
                                }
                            }
                        }
                        FileScanResult {
                            name,
                            ok: true,
                            bytes,
                            age_sec,
                            counts: c,
                            err: String::new(),
                            kept_doc: if keep { Some(v) } else { None },
                        }
                    }
                    Err(e) => FileScanResult {
                        name,
                        ok: false,
                        bytes,
                        age_sec,
                        counts: BTreeMap::new(),
                        err: format!("JSON 解析失败: {e}"),
                        kept_doc: None,
                    },
                }
            }
        }
        Err(e) => FileScanResult {
            name,
            ok: false,
            bytes,
            age_sec,
            counts: BTreeMap::new(),
            err: format!("读不到: {e}"),
            kept_doc: None,
        },
    }
}


// ledger/file-index 首屏摘要(与 snapshot_core 同口径; all 回填本轮结果时共用, 改一处改这里)
pub(crate) fn summary_ledger(doc: &J) -> J {
    match doc {
        J::Obj(pairs) => {
            let mut out: Vec<(String, J)> = Vec::new();
            for (k, v) in pairs {
                match k.as_str() {
                    "generatedAt" | "taskLedgerAvailable" | "ledgerError"
                    | "tasksSummary" | "entriesCount" => out.push((k.clone(), v.clone())),
                    "reconcile" => {
                        if let J::Obj(rp) = v {
                            let counts: Vec<(String, J)> = rp
                                .iter()
                                .filter(|(rk, _)| rk != "unreconciledTasks")
                                .map(|(rk, rv)| (rk.clone(), rv.clone()))
                                .collect();
                            out.push((k.clone(), J::Obj(counts)));
                        }
                    }
                    _ => {}
                }
            }
            J::Obj(out)
        }
        _ => J::Null,
    }
}
pub(crate) fn summary_file_index(doc: &J) -> J {
    match doc {
        J::Obj(pairs) => {
            let mut out: Vec<(String, J)> = Vec::new();
            for (k, v) in pairs {
                match k.as_str() {
                    "generatedAt" | "totalFiles" | "totalBytes" | "matchedFiles"
                    | "hash" | "byExt" => out.push((k.clone(), v.clone())),
                    "recent" | "largest" => {
                        if let J::Arr(a) = v {
                            out.push((k.clone(), J::Arr(a.iter().take(5).cloned().collect())));
                        }
                    }
                    _ => {}
                }
            }
            J::Obj(out)
        }
        _ => J::Null,
    }
}

// 上下文水位紧凑行 (2026-12-18 水位急修): 首屏快照此前只带
// generatedAt/counts/policy/approvals/log, 把 sessions 整段裁掉,
// 前端 ctx.generatedAt 有值却一条水位都读不到 (恒显 0 个会话)。
// 这里按前端 ContextWaterLine/档案页实际用到的字段白名单保留,
// null 归一: contextTokens/usedPct 无读数 = -1 (前端 >=0 判读数,
// null>=0 在 JS 为 true 会显 "null token" 假数), 其余数值 0、
// 字符串 ""。标题/备注截断防快照膨胀, 上限与 sessions 同为 120,
// 超出由调用方计 sessionsTruncated 明标, 不静默丢。
fn ctx_str(item: &J, k: &str, max_chars: usize) -> J {
    let v = item.get(k).map(|x| x.as_str()).unwrap_or("");
    s(&v.chars().take(max_chars).collect::<String>())
}
fn ctx_num(item: &J, k: &str, fallback: f64) -> J {
    match item.get(k) {
        Some(J::Num(n)) if n.is_finite() => J::Num(*n),
        _ => J::Num(fallback),
    }
}
fn compact_context_session(item: &J) -> J {
    let fallback_lower = match item.get("fallbackLowerBound") {
        Some(J::Num(n)) if n.is_finite() => *n,
        _ => match item
            .get("fallbackEstimate")
            .and_then(|f| f.get("tokensLowerBound"))
        {
            Some(J::Num(n)) if n.is_finite() => *n,
            _ => 0.0,
        },
    };
    let last_compact = match item.get("lastCompact") {
        Some(lc @ J::Obj(_)) => obj(vec![
            ("at", ctx_str(lc, "at", 40)),
            ("beforeTokens", ctx_num(lc, "beforeTokens", 0.0)),
            ("afterTokens", ctx_num(lc, "afterTokens", 0.0)),
            ("trigger", ctx_str(lc, "trigger", 40)),
        ]),
        _ => J::Null,
    };
    obj(vec![
        ("agent", ctx_str(item, "agent", 40)),
        ("sessionId", ctx_str(item, "sessionId", 160)),
        ("title", ctx_str(item, "title", 120)),
        ("model", ctx_str(item, "model", 80)),
        ("state", ctx_str(item, "state", 40)),
        ("lastActivityAt", ctx_str(item, "lastActivityAt", 40)),
        ("contextTokens", ctx_num(item, "contextTokens", -1.0)),
        ("cumulativeTokens", ctx_num(item, "cumulativeTokens", 0.0)),
        ("windowTokens", ctx_num(item, "windowTokens", 0.0)),
        ("usedPct", ctx_num(item, "usedPct", -1.0)),
        (
            "overLine",
            J::Bool(matches!(item.get("overLine"), Some(J::Bool(true)))),
        ),
        ("action", ctx_str(item, "action", 40)),
        ("actionNote", ctx_str(item, "actionNote", 200)),
        ("unknownReason", ctx_str(item, "unknownReason", 200)),
        (
            "contextEstimated",
            J::Bool(matches!(item.get("contextEstimated"), Some(J::Bool(true)))),
        ),
        ("fallbackLowerBound", J::Num(fallback_lower)),
        ("lastCompact", last_compact),
        ("seatId", ctx_str(item, "seatId", 40)),
        ("seatName", ctx_str(item, "seatName", 40)),
    ])
}

// 逐席水位行 (2026-12-18 水位B): context-live seats 必须进首屏, 否则
// 页面逐席只能同平台猜。白名单同会话行口径, 无读数 null 归一 -1,
// reasonText 人话原因原样透传 (截断防膨胀), 不编 0 不空白。
fn compact_context_seat(item: &J) -> J {
    obj(vec![
        ("seatId", ctx_str(item, "seatId", 40)),
        ("name", ctx_str(item, "name", 40)),
        ("fn", ctx_str(item, "fn", 40)),
        ("channel", ctx_str(item, "channel", 80)),
        ("contextTokens", ctx_num(item, "contextTokens", -1.0)),
        ("windowTokens", ctx_num(item, "windowTokens", 0.0)),
        ("usedPct", ctx_num(item, "usedPct", -1.0)),
        ("agent", ctx_str(item, "agent", 40)),
        ("model", ctx_str(item, "model", 80)),
        ("title", ctx_str(item, "title", 120)),
        ("lastActivityAt", ctx_str(item, "lastActivityAt", 40)),
        (
            "contextEstimated",
            J::Bool(matches!(item.get("contextEstimated"), Some(J::Bool(true)))),
        ),
        ("source", ctx_str(item, "source", 120)),
        ("unknownReason", ctx_str(item, "unknownReason", 80)),
        ("reasonText", ctx_str(item, "reasonText", 240)),
    ])
}

pub(crate) fn top_counts(doc: &J) -> J {
    let mut counts: Vec<(String, J)> = Vec::new();
    if let J::Obj(cp) = doc {
        for (k, v) in cp {
            let n = v.count();
            if n > 0 {
                counts.push((k.clone(), J::Num(n as f64)));
            }
        }
    }
    J::Obj(counts)
}

// ---------- snapshot: 并行读全 + /proc 并行采集, 单次序列化, 出紧凑总快照 ----------
fn snapshot_core(dir: &Path, out: &Path) -> (String, bool) {
    snapshot_core_t(dir, out, 4)
}

fn snapshot_core_t(dir: &Path, out: &Path, threads: usize) -> (String, bool) {
    let t0 = std::time::Instant::now();
    let gen_ms = now_ms();
    let gen_iso = iso_utc_from_secs((gen_ms / 1000) as u64);

    let mut files: Vec<PathBuf> = Vec::new();
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if let Some(name) = p.file_name().and_then(|n| n.to_str()) {
                if name.ends_with("-live.json") || name == "sansheng-live.json" {
                    files.push(p);
                }
            }
        }
    }
    files.sort();

    // 并行：/proc 进程扫描(后台线程) + 主线程流式扫描/解析 *-live.json
    let (live_procs, file_results) = std::thread::scope(|sc| {
        let proc_handle = sc.spawn(scan_live_processes);
        let results: Vec<FileScanResult> = if files.len() >= 6 && threads > 1 {
            // 多文件并行读+校验+解析, 分块拼接保持确定顺序(all 内线程预算防超订)
            let chunk = files.len().div_ceil(threads.min(files.len()));
            let handles: Vec<_> = files
                .chunks(chunk)
                .map(|c| sc.spawn(move || c.iter().map(|p| scan_one_live_file(p)).collect::<Vec<_>>()))
                .collect();
            handles.into_iter().flat_map(|h| h.join().unwrap_or_default()).collect()
        } else {
            files.iter().map(|p| scan_one_live_file(p)).collect()
        };
        let procs = proc_handle.join().unwrap_or_default();
        (procs, results)
    });

    let mut sections = Vec::with_capacity(file_results.len());
    let mut all_ok = true;
    let mut total_bytes: u64 = 0;

    let mut sessions_doc: Option<J> = None;
    let mut context_doc: Option<J> = None;
    let mut cost_doc: Option<J> = None;
    let mut ledger_doc: Option<J> = None;
    let mut file_index_doc: Option<J> = None;

    for r in file_results {
        total_bytes += r.bytes;
        if !r.ok {
            all_ok = false;
        }
        if let Some(doc) = r.kept_doc {
            if r.name == "sessions-live.json" {
                sessions_doc = Some(doc);
            } else if r.name == "context-live.json" {
                context_doc = Some(doc);
            } else if r.name == "cost-live.json" {
                cost_doc = Some(doc);
            } else if r.name == "ledger-live.json" {
                ledger_doc = Some(doc);
            } else if r.name == "file-index-live.json" {
                file_index_doc = Some(doc);
            }
        }
        let counts_j = J::Obj(
            r.counts
                .into_iter()
                .map(|(k, n)| (k, J::Num(n as f64)))
                .collect(),
        );
        sections.push(obj(vec![
            ("file", J::Str(r.name)),
            ("ok", J::Bool(r.ok)),
            ("bytes", J::Num(r.bytes as f64)),
            ("ageSec", J::Num(r.age_sec)),
            ("counts", counts_j),
            ("error", J::Str(r.err)),
        ]));
    }

    // 实时进程扫描 + sessions-live 聚合 => 真实正在干活计数
    let mut live_workers_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    let mut live_workers = 0usize;
    let mut live_daemons = 0usize;
    for lp in &live_procs {
        if lp.kind == "worker" {
            live_workers += 1;
            *live_workers_by_agent.entry(lp.agent.clone()).or_insert(0) += 1;
        } else {
            live_daemons += 1;
        }
    }

    let mut sessions_total = 0usize;
    let mut sessions_running = 0usize;
    let mut sessions_waiting = 0usize;
    let mut sessions_idle = 0usize;
    let mut sessions_unverified = 0usize;
    let mut sessions_error = 0usize;
    let mut sessions_running_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    let mut sessions_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    // 截断明标 (P3): 上限 120, 超出计入 truncated, counts 与列表同源
    let mut compact_sessions: Vec<J> = Vec::with_capacity(120);
    let mut waiting_for_you: Vec<J> = Vec::new();
    let mut sessions_gen_at = String::new();

    if let Some(J::Obj(sd_pairs)) = sessions_doc {
        let mut sessions_arr: Option<Vec<J>> = None;
        for (k, v) in sd_pairs {
            match k.as_str() {
                "generatedAt" => {
                    if let J::Str(sv) = v {
                        sessions_gen_at = sv;
                    }
                }
                "waitingForYou" => {
                    if let J::Arr(wfy) = v {
                        waiting_for_you = wfy;
                    }
                }
                "sessions" => {
                    if let J::Arr(arr) = v {
                        sessions_arr = Some(arr);
                    }
                }
                _ => {}
            }
        }
        if let Some(arr) = sessions_arr {
            sessions_total = arr.len();
            for item in arr {
                let mut agent = String::new();
                let mut state = String::new();
                let mut title = J::Null;
                let mut model = J::Null;
                let mut last_act = J::Null;
                let mut tokens = J::Null;
                let mut session_id = J::Null;
                let mut display_name = J::Null;
                let mut seat_name = J::Null;
                let mut fn_name = J::Null;
                let need_compact = compact_sessions.len() < 120;
                if let J::Obj(ipairs) = item {
                    for (k, v) in ipairs {
                        match k.as_str() {
                            "agent" => {
                                if let J::Str(sv) = v {
                                    agent = sv;
                                }
                            }
                            "state" => {
                                if let J::Str(sv) = v {
                                    state = sv;
                                }
                            }
                            "title" if need_compact => title = v,
                            "model" if need_compact => model = v,
                            "lastActivityAt" if need_compact => last_act = v,
                            "tokens" if need_compact => tokens = v,
                            "sessionId" if need_compact => session_id = v,
                            "displayName" if need_compact => display_name = v,
                            "seatName" if need_compact => seat_name = v,
                            "fn" if need_compact => fn_name = v,
                            _ => {}
                        }
                    }
                }
                if agent.is_empty() {
                    agent.push_str("unknown");
                }
                if state.is_empty() {
                    state.push_str("idle");
                }
                *sessions_by_agent.entry(agent.clone()).or_insert(0) += 1;
                match state.as_str() {
                    "running" => {
                        sessions_running += 1;
                        *sessions_running_by_agent.entry(agent.clone()).or_insert(0) += 1;
                    }
                    "waiting" => sessions_waiting += 1,
                    "error" => sessions_error += 1,
                    // unverified = 可能卡住, 不计入 idle (P3)
                    "unverified" => sessions_unverified += 1,
                    _ => sessions_idle += 1,
                }
                if need_compact {
                    compact_sessions.push(obj(vec![
                        ("agent", J::Str(agent)),
                        ("title", title),
                        ("model", model),
                        ("state", J::Str(state)),
                        ("lastActivityAt", last_act),
                        ("tokens", tokens),
                        ("sessionId", session_id),
                        ("displayName", display_name),
                        ("seatName", seat_name),
                        ("fn", fn_name),
                    ]));
                }
            }
        }
    }
    if sessions_waiting == 0 && !waiting_for_you.is_empty() {
        sessions_waiting = waiting_for_you.len();
    }

    // 合并口径：按 agent 取 max(会话running, /proc 活worker)，不重复计也不漏计
    let mut all_agents: BTreeMap<String, usize> = sessions_running_by_agent;
    for (a, n) in &live_workers_by_agent {
        let entry = all_agents.entry(a.clone()).or_insert(0);
        if *n > *entry {
            *entry = *n;
        }
    }
    let active_working: usize = all_agents.values().sum();

    // 把 /proc 里正在干活但 sessions-live 没覆盖到的 worker 补进首屏 sessions 列表顶部
    let mut live_session_rows: Vec<J> = Vec::with_capacity(live_workers + compact_sessions.len());
    for lp in &live_procs {
        if lp.kind == "worker" {
            live_session_rows.push(obj(vec![
                ("agent", s(&lp.agent)),
                ("title", s(&format!("实时进程 {} (pid {})", lp.comm, lp.pid))),
                ("model", s("")),
                ("state", s("running")),
                ("lastActivityAt", s(&gen_iso)),
                ("tokens", obj(vec![("total", J::Num(0.0))])),
            ]));
        }
    }
    let sessions_truncated = sessions_total.saturating_sub(compact_sessions.len());
    live_session_rows.extend(compact_sessions);

    let mut by_agent_arr: Vec<J> = Vec::with_capacity(sessions_by_agent.len() + live_workers_by_agent.len());
    for (a, n) in &sessions_by_agent {
        by_agent_arr.push(obj(vec![("agent", s(a)), ("count", J::Num(*n as f64))]));
    }
    for (a, n) in &live_workers_by_agent {
        if !sessions_by_agent.contains_key(a) {
            by_agent_arr.push(obj(vec![("agent", s(a)), ("count", J::Num(*n as f64))]));
        }
    }

    let procs_j: Vec<J> = live_procs
        .into_iter()
        .map(|lp| {
            obj(vec![
                ("pid", J::Num(lp.pid as f64)),
                ("agent", J::Str(lp.agent)),
                ("kind", J::Str(lp.kind)),
                ("comm", J::Str(lp.comm)),
            ])
        })
        .collect();

    let working_j = obj(vec![
        ("activeWorking", J::Num(active_working as f64)),
        ("sessionsRunning", J::Num(sessions_running as f64)),
        ("sessionsWaiting", J::Num(sessions_waiting as f64)),
        ("sessionsIdle", J::Num(sessions_idle as f64)),
        ("sessionsUnverified", J::Num(sessions_unverified as f64)),
        ("sessionsTruncated", J::Num(sessions_truncated as f64)),
        ("sessionsError", J::Num(sessions_error as f64)),
        ("sessionsTotal", J::Num(sessions_total as f64)),
        ("liveWorkers", J::Num(live_workers as f64)),
        ("liveDaemons", J::Num(live_daemons as f64)),
        ("liveProcesses", J::Arr(procs_j)),
        ("measuredAt", s(&gen_iso)),
    ]);

    let first_screen_sessions = obj(vec![
        ("generatedAt", s(if sessions_gen_at.is_empty() { &gen_iso } else { &sessions_gen_at })),
        ("counts", obj(vec![
            ("sessions", J::Num((sessions_total + live_workers) as f64)),
            ("running", J::Num(active_working as f64)),
            ("waiting", J::Num(sessions_waiting as f64)),
            ("unverified", J::Num(sessions_unverified as f64)),
            ("truncated", J::Num(sessions_truncated as f64)),
        ])),
        ("byAgent", J::Arr(by_agent_arr)),
        ("waitingForYou", J::Arr(waiting_for_you)),
        ("sessions", J::Arr(live_session_rows)),
    ]);

    let first_screen_context = match context_doc {
        Some(J::Obj(pairs)) => {
            let mut gen = s(&gen_iso);
            let mut counts = J::Null;
            let mut policy = J::Null;
            let mut approvals = J::Arr(vec![]);
            let mut log = J::Arr(vec![]);
            // 水位行必须进首屏 (见 compact_context_session 头注):
            // 只带 counts 不带 sessions = 前端每个 BOT 水位恒读不到。
            let mut ctx_sessions: Vec<J> = Vec::new();
            let mut ctx_sessions_total = 0usize;
            let mut ctx_seats: Vec<J> = Vec::new();
            for (k, v) in pairs {
                match k.as_str() {
                    "generatedAt" => gen = v,
                    "counts" => counts = v,
                    "policy" => policy = v,
                    "approvals" => approvals = v,
                    "log" => log = v,
                    "sessions" => {
                        if let J::Arr(arr) = v {
                            ctx_sessions_total = arr.len();
                            ctx_sessions = arr
                                .iter()
                                .take(120)
                                .map(compact_context_session)
                                .collect();
                        }
                    }
                    "seats" => {
                        if let J::Arr(arr) = v {
                            ctx_seats = arr.iter().take(64).map(compact_context_seat).collect();
                        }
                    }
                    _ => {}
                }
            }
            let ctx_truncated = ctx_sessions_total.saturating_sub(ctx_sessions.len());
            obj(vec![
                ("generatedAt", gen),
                ("counts", counts),
                ("policy", policy),
                ("sessions", J::Arr(ctx_sessions)),
                ("seats", J::Arr(ctx_seats)),
                ("sessionsTotal", J::Num(ctx_sessions_total as f64)),
                ("sessionsTruncated", J::Num(ctx_truncated as f64)),
                ("approvals", approvals),
                ("log", log),
            ])
        }
        _ => J::Null,
    };

    let first_screen_cost = match cost_doc {
        Some(J::Obj(pairs)) => {
            let mut gen = s(&gen_iso);
            let mut verdict = s("");
            let mut ledger_rows = J::Num(0.0);
            let mut unknown_cost = J::Num(0.0);
            let mut by_person = J::Null;
            for (k, v) in pairs {
                match k.as_str() {
                    "generatedAt" => gen = v,
                    "verdict" => verdict = v,
                    "ledgerRows" => ledger_rows = v,
                    "unknownCostUsd" => unknown_cost = v,
                    "byPersonCostUsd" => by_person = v,
                    _ => {}
                }
            }
            obj(vec![
                ("generatedAt", gen),
                ("verdict", verdict),
                ("ledgerRows", ledger_rows),
                ("unknownCostUsd", unknown_cost),
                ("byPersonCostUsd", by_person),
            ])
        }
        _ => J::Null,
    };

    // ledger/file-index 摘要进首屏快照: 前端一次读 console-snapshot 即拿到,
    // 两份 Rust 产物从此有真实读取方(完整明细仍在各自 *-live.json)。
    let first_screen_ledger = ledger_doc.as_ref().map(summary_ledger).unwrap_or(J::Null);
    let first_screen_file_index = file_index_doc
        .as_ref()
        .map(summary_file_index)
        .unwrap_or(J::Null);

    let snap = obj(vec![
        ("schema", s("console-snapshot/v2")),
        ("generatedAt", s(&gen_iso)),
        ("generatedAtMs", J::Num(gen_ms as f64)),
        ("engine", s("console-core-rust")),
        ("ok", J::Bool(all_ok)),
        ("fileCount", J::Num(files.len() as f64)),
        ("totalBytes", J::Num(total_bytes as f64)),
        ("working", working_j),
        ("firstScreen", obj(vec![
            ("sessionsLive", first_screen_sessions),
            ("contextLive", first_screen_context),
            ("costLive", first_screen_cost),
            ("ledgerLive", first_screen_ledger),
            ("fileIndexLive", first_screen_file_index),
        ])),
        ("sections", J::Arr(sections)),
    ]);

    // 单次序列化 + 原地追加 hash/buildMs，避免二次序列化
    let mut final_text = to_string_with_cap(&snap, 32768);
    let hash = fnv1a(final_text.as_bytes());
    let build_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if final_text.ends_with('}') {
        final_text.pop();
        use std::fmt::Write;
        let _ = write!(final_text, ",\"hash\":\"{hash}\",\"buildMs\":{build_ms}}}");
    }
    if let Err(e) = atomic_write(out, &final_text) {
        all_ok = false;
        if final_text.ends_with('}') {
            final_text.pop();
            final_text.push_str(",\"writeError\":");
            esc(&e, &mut final_text);
            final_text.push('}');
        }
    }
    (final_text, all_ok)
}

fn snapshot(dir: &Path, out: &Path) -> (J, bool) {
    let (text, ok) = snapshot_core(dir, out);
    (parse(&text).unwrap_or(J::Null), ok)
}

// ---------- translate: 审批原文 -> 直观卡(制度: 无选项不许上屏) ----------
struct Plain {
    title: String,
    what: String,
    why: String,
    options: Vec<(String, String, String)>, // (label, effect, action)
}
fn plain_card(agent: &str, kind: &str, tool: &str, text: &str) -> Plain {
    let who = if agent.is_empty() { "一个执行者" } else { agent };
    let hay = format!("{} {} {}", tool, text, kind).to_ascii_lowercase();
    let has = |pats: &[&str]| pats.iter().any(|p| hay.contains(p));
    if has(&["web search", "websearch", "search the web", "联网搜索", "上网查"]) {
        return Plain {
            title: format!("{who}想上网查资料"),
            what: "他要联网搜索最新信息, 才能接着干手里的活。".into(),
            why: "联网是对外动作, 按制度要你或负责人点头; 不批他就只能凭已有知识干。".into(),
            options: vec![
                ("准他上网查".into(), "他立刻能搜, 活继续往下走".into(), "allow".into()),
                ("不准, 凭现有知识干".into(), "不联网, 结果可能不是最新".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总按制度处置".into(), "delegate".into()),
            ],
        };
    }
    if has(&["shell", "bash", "command", "terminal", "跑命令", "执行命令"]) {
        return Plain {
            title: format!("{who}想在电脑上跑一条命令"),
            what: "他要执行一条系统命令来推进手里的活(原文在下面折叠区)。".into(),
            why: "跑命令可能改动文件或环境, 按制度要你或负责人点头。".into(),
            options: vec![
                ("准他跑".into(), "命令立刻执行, 活继续".into(), "allow".into()),
                ("不准跑".into(), "他换别的办法, 可能慢一点".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总核对后再处置".into(), "delegate".into()),
            ],
        };
    }
    if has(&["edit", "write", "改文件", "写文件", "修改"]) {
        return Plain {
            title: format!("{who}想改一个文件"),
            what: "他要修改工作区里的文件(改哪、改什么在下面折叠区)。".into(),
            why: "改文件是落盘动作, 按制度要你或负责人点头。".into(),
            options: vec![
                ("准他改".into(), "文件立刻改, 活继续".into(), "allow".into()),
                ("不准改".into(), "文件不动, 他另想办法".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总核对后再处置".into(), "delegate".into()),
            ],
        };
    }
    if kind == "question" || has(&["question", "提问", "请问"]) {
        return Plain {
            title: format!("{who}有件事拿不准, 问你一句"),
            what: "问题和他的备选在下面, 点一个就行, 不用打字。".into(),
            why: "这一步他不敢替你做主, 定了才能往下走。".into(),
            options: vec![
                ("按他的备选来".into(), "用他给的第一个方案继续".into(), "answer".into()),
                ("交给小总定".into(), "你不用管, 小总替你答".into(), "delegate".into()),
                ("先放着".into(), "这件事暂停, 其他活不受影响".into(), "hold".into()),
            ],
        };
    }
    if kind == "plan" || has(&["plan", "计划"]) {
        return Plain {
            title: format!("{who}交了个计划, 等你点头"),
            what: "计划全文在下面折叠区, 卡面只说结论。".into(),
            why: "大活先定方向再动手, 免得做完才发现不是你要的。".into(),
            options: vec![
                ("就按这个计划干".into(), "他立刻开工".into(), "approve_plan".into()),
                ("退回再想想".into(), "他改计划, 不开工".into(), "keep_planning".into()),
                ("交给小总定".into(), "你不用管, 小总审完处置".into(), "delegate".into()),
            ],
        };
    }
    Plain {
        title: format!("{who}有件事等你拿主意"),
        what: "事情原文在下面折叠区; 卡面先说清: 这是他干活中途必须有人点头的一步。".into(),
        why: "没人点头他就停在这一步; 你点一个选项, 或交给小总, 都能往下走。".into(),
        options: vec![
            ("准了, 继续干".into(), "他立刻接着干".into(), "allow".into()),
            ("不准".into(), "他停下这一步, 换办法或等指示".into(), "deny".into()),
            ("交给小总定".into(), "你不用管, 小总按制度处置".into(), "delegate".into()),
        ],
    }
}
fn translate(input: &J) -> J {
    let cards: Vec<J> = match input {
        J::Arr(a) => a.clone(),
        J::Obj(_) => match input.get("cards") {
            Some(J::Arr(a)) => a.clone(),
            _ => vec![input.clone()],
        },
        _ => vec![],
    };
    let out: Vec<J> = cards
        .iter()
        .map(|c| {
            let agent = c.get("agent").map(|v| v.as_str()).unwrap_or("");
            let kind = c.get("kind").map(|v| v.as_str()).unwrap_or("");
            let tool = c.get("toolName").map(|v| v.as_str()).unwrap_or("");
            let text = [
                c.get("summary").map(|v| v.as_str()).unwrap_or(""),
                c.get("title").map(|v| v.as_str()).unwrap_or(""),
                c.get("text").map(|v| v.as_str()).unwrap_or(""),
            ]
            .join(" ");
            let p = plain_card(agent, kind, tool, &text);
            // 执行者自带备选时并入选项(转译后仍是可点的)
            let mut opts: Vec<J> = Vec::new();
            if let Some(J::Arr(qs)) = c.get("questions") {
                for q in qs {
                    if let Some(J::Arr(os)) = q.get("options") {
                        for o in os {
                            let label = o.as_str();
                            if !label.is_empty() {
                                opts.push(obj(vec![
                                    ("label", s(label)),
                                    ("effect", s("选这个, 他就按这个走")),
                                    ("action", s("answer")),
                                ]));
                            }
                        }
                    }
                }
            }
            for (label, effect, action) in &p.options {
                opts.push(obj(vec![
                    ("label", s(label)),
                    ("effect", s(effect)),
                    ("action", s(action)),
                ]));
            }
            assert!(!opts.is_empty(), "无选项的卡不许产出");
            obj(vec![
                ("id", c.get("id").cloned().unwrap_or(J::Null)),
                ("title", s(&p.title)),
                ("what", s(&p.what)),
                ("why", s(&p.why)),
                ("options", J::Arr(opts)),
                ("detail", s(text.trim())),
            ])
        })
        .collect();
    obj(vec![("cards", J::Arr(out))])
}

fn selftest() -> bool {
    let mut ok = true;
    let mut check = |name: &str, cond: bool| {
        println!("{} {}", if cond { "PASS" } else { "FAIL" }, name);
        if !cond {
            ok = false;
        }
    };
    let v = parse(r#"{"a":[1,2.5,"x\n中文",true,null],"b":{"c":"\ud83d\ude00"}}"#).unwrap();
    check("json-parse", v.get("a").map(|a| a.count()) == Some(5));
    check("json-roundtrip", parse(&to_string(&v)).unwrap() == v);
    check("json-reject", parse("{bad").is_err());
    check("json-surrogate-invalid-lo", parse(r#""\ud800\u0000""#).map(|v| v == J::Str("\u{fffd}".into())).unwrap_or(false)
        && parse(r#""\ud800\ud800""#).map(|v| v == J::Str("\u{fffd}".into())).unwrap_or(false));
    check("secret-sk", has_secret_shape(&format!("key {}-abcdefghijklmnop1234", "sk")));
    check("secret-task-no-fp", !has_secret_shape(r#"{"title":"TASK-gemini-creation-beauty-20261218"}"#));
    check("secret-clean", !has_secret_shape(r#"{"task":"改按钮","n":3}"#));
    check("health-stale-unknown", health::assess_simple(Some("worker_running"), Some(999)).blocked);
    check("health-process-not-started", { let v=health::assess_simple(Some("worker_running"), Some(10)); v.blocked && format!("{:?}",v.level)=="Unknown" });
    check("claim-unknown-rejected", { let mut st=claim::ClaimState::new(claim::Status::Unknown); st.claim("a","t",1000,600).is_err() });
    check("scan-read-fail-rejected", scan::scan_file(std::path::Path::new("/nonexistent-rust-full-xyz")).is_err());
    check("scan-hit", !scan::scan_text(&format!("{} = \"hunter2-hunter2\"", "password")).is_empty());
    check("claim-dup-rejected", { let mut st = claim::ClaimState::new(claim::Status::PendingDispatch); st.claim("a","t1",1000,600).is_ok() && st.claim("b","t2",1001,600).is_err() });
    let cards = parse(
        r#"[{"id":"1","agent":"OpenCode","kind":"permission","toolName":"shell","summary":"shell"},
            {"id":"2","agent":"OpenCode","kind":"question","summary":"Web Search Allow OpenCode to search the web?"},
            {"id":"3","agent":"OpenCode","kind":"permission","toolName":"edit","summary":"edit"}]"#,
    )
    .unwrap();
    let out = translate(&cards);
    let arr = match out.get("cards") {
        Some(J::Arr(a)) => a.clone(),
        _ => vec![],
    };
    check("translate-count", arr.len() == 3);
    check(
        "translate-options",
        arr.iter().all(|c| matches!(c.get("options"), Some(J::Arr(o)) if o.len() >= 3)),
    );
    check(
        "translate-plain",
        arr[1].get("title").map(|t| t.as_str().contains("上网查")) == Some(true),
    );
    // snapshot: 临时目录真跑
    let dir = env::temp_dir().join(format!("console-core-test-{}", now_ms()));
    let _ = fs::create_dir_all(&dir);
    fs::write(
        dir.join("sessions-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","sessions":[{"agent":"claude-code","state":"running","title":"t1"},{"agent":"codex","state":"idle","title":"t2"}],"waitingForYou":[]}"#,
    )
    .unwrap();
    fs::write(dir.join("cost-live.json"), r#"{"rows":[],"verdict":"ok"}"#).unwrap();
    // 水位夹具: 一条真读数 + 一条 null 无读数 (带 unknownReason 与下限估算)
    fs::write(
        dir.join("context-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","policy":{"autoCompact":true},"counts":{"sessions":2,"unknownContext":1},"sessions":[{"agent":"opencode","sessionId":"s1","title":"t","model":"m","state":"idle","lastActivityAt":"1970-01-01T00:00:00Z","contextTokens":123456,"cumulativeTokens":999999,"windowTokens":200000,"usedPct":61.7,"overLine":false,"action":"none"},{"agent":"muse-activity","sessionId":"s2","title":null,"model":null,"state":"active","contextTokens":null,"windowTokens":null,"usedPct":null,"action":"none","unknownReason":"unsupported-agent","fallbackEstimate":{"tokensLowerBound":6378}}],"seats":[{"seatId":"gongbu-2","name":"Sonnet","fn":"工部二席","channel":"GLM-5.3连接","contextTokens":null,"windowTokens":null,"usedPct":null,"unknownReason":"api-shell-no-session","reasonText":"没有持久会话记录"},{"seatId":"muse","name":"Muse","fn":"总指挥","channel":"Muse本体","contextTokens":50000,"windowTokens":200000,"usedPct":25.0,"lastActivityAt":"1970-01-01T00:00:00Z","source":"归属会话真读"}],"approvals":[],"log":[]}"#,
    )
    .unwrap();
    fs::write(
        dir.join("ledger-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","taskLedgerAvailable":true,"entriesCount":3,"reconcile":{"matched":2,"stateMismatch":1,"unreconciledTasks":[{"task_id":"T9"}]}}"#,
    )
    .unwrap();
    fs::write(
        dir.join("file-index-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","totalFiles":42,"totalBytes":1000,"hash":"abc","byExt":{"rs":2},"recent":[],"largest":[],"files":[{"path":"x.rs"}]}"#,
    )
    .unwrap();
    let outp = dir.join("console-snapshot.json");
    let (snap, sok) = snapshot(&dir, &outp);
    check("iso-utc", iso_utc_from_secs(0) == "1970-01-01T00:00:00Z");
    // 外审修复8: 深嵌套 JSON 解析拒绝不栈溢出; 合法浅嵌套照常
    check(
        "json-depth-limit",
        parse(&format!("{}1{}", "[".repeat(600), "]".repeat(600))).is_err()
            && parse("[[[[1]]]]").is_ok()
            && validate_and_count_top_level(&format!(
                "{{\"a\":{}1{}}}",
                "[".repeat(600),
                "]".repeat(600)
            ))
            .is_err(),
    );
    check(
        "proc-classify-worker",
        classify_agent_proc("agy", &["/usr/local/bin/agy".into(), "-p".into()])
            == Some(("agy", "worker")),
    );
    check(
        "proc-classify-daemon",
        classify_agent_proc("opencode", &["opencode".into(), "serve".into(), "--service".into()])
            == Some(("opencode", "daemon")),
    );
    check(
        "proc-classify-ignore",
        classify_agent_proc("grep", &["grep".into(), "agy".into()]).is_none(),
    );
    check("snapshot-ok", sok && outp.exists());
    check("snapshot-count", snap.get("fileCount") == Some(&J::Num(5.0)));
    // 水位行进首屏: 真读数保留, null 归一 -1 不假 0, 原因/下限透传
    let fs_ctx = snap.get("firstScreen").and_then(|f| f.get("contextLive"));
    let ctx_sess = fs_ctx.and_then(|c| c.get("sessions"));
    check(
        "snapshot-context-sessions",
        matches!(ctx_sess, Some(J::Arr(a)) if a.len() == 2
            && a[0].get("contextTokens") == Some(&J::Num(123456.0))
            && a[0].get("usedPct") == Some(&J::Num(61.7))
            && a[1].get("contextTokens") == Some(&J::Num(-1.0))
            && a[1].get("usedPct") == Some(&J::Num(-1.0))
            && a[1].get("title") == Some(&J::Str(String::new()))
            && a[1].get("unknownReason").map(|v| v.as_str()) == Some("unsupported-agent")
            && a[1].get("fallbackLowerBound") == Some(&J::Num(6378.0)))
            && fs_ctx.and_then(|c| c.get("sessionsTotal")) == Some(&J::Num(2.0))
            && fs_ctx.and_then(|c| c.get("sessionsTruncated")) == Some(&J::Num(0.0)),
    );
    // 逐席水位进首屏: 无读数 -1+原因透传, 有读数真值保留
    let ctx_seats = fs_ctx.and_then(|c| c.get("seats"));
    check(
        "snapshot-context-seats",
        matches!(ctx_seats, Some(J::Arr(a)) if a.len() == 2
            && a[0].get("contextTokens") == Some(&J::Num(-1.0))
            && a[0].get("unknownReason").map(|v| v.as_str()) == Some("api-shell-no-session")
            && a[0].get("reasonText").map(|v| v.as_str()) == Some("没有持久会话记录")
            && a[1].get("contextTokens") == Some(&J::Num(50000.0))
            && a[1].get("usedPct") == Some(&J::Num(25.0))),
    );
    check(
        "snapshot-schema",
        snap.get("schema").map(|v| v.as_str()) == Some("console-snapshot/v2"),
    );
    let sess_running = snap
        .get("working")
        .and_then(|w| w.get("sessionsRunning"))
        .and_then(|n| match n {
            J::Num(x) => Some(*x as usize),
            _ => None,
        });
    check("snapshot-working-sessions", sess_running == Some(1));
    let fs_ledger = snap.get("firstScreen").and_then(|f| f.get("ledgerLive"));
    check(
        "snapshot-ledger-summary",
        fs_ledger.and_then(|l| l.get("entriesCount")) == Some(&J::Num(3.0))
            && fs_ledger
                .and_then(|l| l.get("reconcile"))
                .map(|r| r.get("unreconciledTasks").is_none())
                == Some(true),
    );
    let fs_index = snap.get("firstScreen").and_then(|f| f.get("fileIndexLive"));
    check(
        "snapshot-file-index-summary",
        fs_index.and_then(|l| l.get("totalFiles")) == Some(&J::Num(42.0))
            && fs_index.map(|l| l.get("files").is_none()) == Some(true),
    );

    // 二期自测: ISO 解析 / quota-sync / ledger / file-index
    check(
        "iso-parse-utc",
        parse_iso_utc_secs("1970-01-01T00:00:00Z") == Some(0)
            && parse_iso_utc_secs("2026-12-18T09:42:46.142298+00:00").is_some()
            && parse_iso_utc_secs("2026-12-18T17:42:46+08:00")
                == parse_iso_utc_secs("2026-12-18T09:42:46Z"),
    );

    // quota-sync: 正常同步 + 密钥拦截
    let now_iso = iso_utc_from_secs((now_ms() / 1000) as u64);
    let q_src = dir.join("quota.json");
    let q_out = dir.join("quota-live.json");
    fs::write(
        &q_src,
        format!(r#"{{"fetched_at":"{now_iso}","providers":[{{"provider":"openai","ok":true}}]}}"#),
    )
    .unwrap();
    let (q_res, q_ok) = quota::quota_sync(&q_src, &q_out, None, Some(900));
    check(
        "quota-sync-ok",
        q_ok && q_out.exists() && q_res.get("syncIdentical") == Some(&J::Bool(true)),
    );
    let q_bad = dir.join("quota-secret.json");
    fs::write(
        &q_bad,
        format!(r#"{{"fetched_at":"{now_iso}","providers":[],"leak":"{}-abcdefghijklmnop1234"}}"#, "sk"),
    )
    .unwrap();
    let (qb_res, qb_ok) = quota::quota_sync(&q_bad, &q_out, None, Some(900));
    check(
        "quota-sync-reject-secret",
        !qb_ok && qb_res.get("secretHits") == Some(&J::Bool(true)),
    );

    // ledger: 双账本对账
    let t_db = dir.join("tasks.json");
    let s_db = dir.join("score.json");
    fs::write(
        &t_db,
        r#"{"tasks":{"T1":{"owner":"bingbu","state":"completed"},"T2":{"owner":"gongbu","state":"running"},"T3":{"owner":"hubu","state":"failed"}}}"#,
    )
    .unwrap();
    fs::write(
        &s_db,
        r#"{"entries":[{"task_id":"T1","seat":"bingbu","kind":"receipt","result":"done","flags":[]},{"task_id":"T2","seat":"gongbu","kind":"receipt","result":"done","flags":[]},{"task_id":"T99","seat":"libu","kind":"receipt","result":"done","flags":[]}]}"#,
    )
    .unwrap();
    let (l_doc, l_ok) = ledger::reconcile_ledger(Some(&t_db), Some(&s_db), None);
    let l_rec = l_doc.get("reconcile");
    check(
        "ledger-reconcile",
        l_ok
            && l_rec.and_then(|r| r.get("matched")) == Some(&J::Num(2.0))
            && l_rec.and_then(|r| r.get("stateMismatch")) == Some(&J::Num(1.0))
            && l_rec.and_then(|r| r.get("taskNotInLedger")) == Some(&J::Num(1.0))
            && l_rec.and_then(|r| r.get("unreconciledCount")) == Some(&J::Num(1.0)),
    );

    // file-index: 目录遍历 + 忽略 .git + 关键词过滤 + 增量缓存 hash 一致性
    let idx_dir = dir.join("idx_root");
    let _ = fs::create_dir_all(idx_dir.join(".git"));
    let _ = fs::create_dir_all(idx_dir.join("src"));
    fs::write(idx_dir.join(".git/HEAD"), "ref: refs/heads/main\n").unwrap();
    fs::write(idx_dir.join("src/app.rs"), "fn main() {}\n").unwrap();
    fs::write(idx_dir.join("README.md"), "# test\n").unwrap();
    let (ix_doc, ix_ok) = index::build_file_index(&idx_dir, None, Some("app"), None);
    check(
        "file-index-walk-filter",
        ix_ok
            && ix_doc.get("totalFiles") == Some(&J::Num(2.0))
            && ix_doc.get("matchedFiles") == Some(&J::Num(1.0)),
    );
    let idx_cache = dir.join("idx.cache");
    let (ix_c1, ix_c1_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_c2, ix_c2_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let h1 = parse(&ix_c1).ok().and_then(|v| v.get("hash").map(|x| x.as_str().to_string()));
    let h2 = parse(&ix_c2).ok().and_then(|v| v.get("hash").map(|x| x.as_str().to_string()));
    check(
        "file-index-incremental-cache",
        ix_c1_ok && ix_c2_ok && idx_cache.exists() && h1.is_some() && h1 == h2,
    );
    // 反例(刑部审Rust4): 原地 append 不改目录 mtime, 增量结果必须与冷扫一致
    {
        use std::io::Write;
        let mut f = fs::OpenOptions::new()
            .append(true)
            .open(idx_dir.join("src/app.rs"))
            .unwrap();
        writeln!(f, "// appended in place, dir mtime unchanged").unwrap();
    }
    let (ix_c3, ix_c3_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_cold, ix_cold_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, None);
    let doc_c3 = parse(&ix_c3).unwrap_or(J::Null);
    let doc_cold = parse(&ix_cold).unwrap_or(J::Null);
    check(
        "file-index-incremental-append-not-stale",
        ix_c3_ok
            && ix_cold_ok
            && doc_c3.get("hash") == doc_cold.get("hash")
            && doc_c3.get("totalBytes") == doc_cold.get("totalBytes")
            && doc_c3.get("hash").map(|x| x.as_str().to_string()) != h1,
    );
    // 附带项: 文件名含 tab 不破坏缓存行, 增量命中与冷扫一致
    fs::write(idx_dir.join("a\tb.txt"), "tab name\n").unwrap();
    let _ = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_c4, ix_c4_ok) = index::build_file_index_json_cached(&idx_dir, None, None, None, Some(&idx_cache));
    let (ix_cold2, _) = index::build_file_index_json_cached(&idx_dir, None, None, None, None);
    check(
        "file-index-cache-tab-filename",
        ix_c4_ok
            && parse(&ix_c4).ok().and_then(|v| v.get("hash").cloned())
                == parse(&ix_cold2).ok().and_then(|v| v.get("hash").cloned()),
    );

    // quota-sync: 免落盘快路径 + 过期时间拦截
    let q_pre = dir.join("quota-pre.json");
    let q_pre_out = dir.join("quota-pre-live.json");
    fs::write(
        &q_pre,
        format!(r#"{{"fetched_at":"{now_iso}","generatedAt":"{now_iso}","stale":false,"providers":[{{"provider":"openai","ok":true}}]}}"#),
    )
    .unwrap();
    let (_, qp1_ok) = quota::quota_sync(&q_pre, &q_pre_out, None, Some(900));
    let (_, qp2_ok) = quota::quota_sync(&q_pre, &q_pre_out, None, Some(900));
    check("quota-sync-fastpath", qp1_ok && qp2_ok && q_pre_out.exists());
    // 反例(刑部审Rust4): 等长改动(provider 名首字母)不得被快路径跳过
    fs::write(
        &q_pre,
        format!(r#"{{"fetched_at":"{now_iso}","generatedAt":"{now_iso}","stale":false,"providers":[{{"provider":"xpenai","ok":true}}]}}"#),
    )
    .unwrap();
    let (_, qp3_ok) = quota::quota_sync(&q_pre, &q_pre_out, None, Some(900));
    let qp_out_text = fs::read_to_string(&q_pre_out).unwrap_or_default();
    check(
        "quota-sync-equal-length-not-stale",
        qp3_ok && qp_out_text.contains("xpenai") && !qp_out_text.contains("\"openai\""),
    );
    // 生产形源(无 generatedAt/stale)重复同步幂等且内容逐字节稳定
    let (_, q2_ok) = quota::quota_sync(&q_src, &q_out, None, Some(900));
    let q_out_before = fs::read(&q_out).unwrap_or_default();
    let (_, q3_ok) = quota::quota_sync(&q_src, &q_out, None, Some(900));
    check(
        "quota-sync-prodform-idempotent",
        q2_ok && q3_ok && fs::read(&q_out).unwrap_or_default() == q_out_before,
    );
    let q_old = dir.join("quota-old.json");
    fs::write(
        &q_old,
        r#"{"fetched_at":"2020-01-01T00:00:00Z","providers":[{"provider":"openai","ok":true}]}"#,
    )
    .unwrap();
    let (qo_res, qo_ok) = quota::quota_sync(&q_old, &q_pre_out, None, Some(900));
    check(
        "quota-sync-reject-stale",
        !qo_ok && qo_res.get("invalidated") == Some(&J::Bool(true)),
    );

    // all: 四路并行合并
    // all 前先在 data 目录埋旧一轮 ledger/file-index, 验摘要回填本轮结果
    fs::write(
        dir.join("ledger-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","taskLedgerAvailable":true,"entriesCount":999,"reconcile":{"matched":0}}"#,
    )
    .unwrap();
    fs::write(
        dir.join("file-index-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","totalFiles":42,"totalBytes":1000,"hash":"stalehash","byExt":{},"recent":[],"largest":[]}"#,
    )
    .unwrap();
    let ledger_out_p = dir.join("ledger-live.json");
    let index_out_p = dir.join("file-index-live.json");
    let (all_text, all_ok) = run_all_parallel(
        &dir,
        &outp,
        Some((&q_pre, &q_pre_out, None, Some(900))),
        Some((Some(&t_db), Some(&s_db), Some(&ledger_out_p))),
        Some((&idx_dir, Some(&index_out_p), None, None, Some(&idx_cache))),
        None,
        None,
        false,
    );
    let all_parsed = parse(&all_text).ok();
    check(
        "all-parallel-merge",
        all_ok
            && all_parsed
                .as_ref()
                .and_then(|v| v.get("schema"))
                .map(|x| x.as_str())
                == Some("console-all/v1")
            && all_parsed.as_ref().and_then(|v| v.get("snapshot")).is_some()
            && all_parsed.as_ref().and_then(|v| v.get("quota")).is_some()
            && all_parsed.as_ref().and_then(|v| v.get("ledger")).is_some()
            && all_parsed.as_ref().and_then(|v| v.get("fileIndex")).is_some(),
    );
    // 摘要新鲜度: snapshot.firstScreen 必须等于本轮 ledger/fileIndex, 不是埋的旧值
    let snap_fs = all_parsed
        .as_ref()
        .and_then(|v| v.get("snapshot"))
        .and_then(|v| v.get("firstScreen"));
    check(
        "all-snapshot-summary-fresh",
        snap_fs
            .and_then(|f| f.get("fileIndexLive"))
            .and_then(|x| x.get("hash"))
            == all_parsed
                .as_ref()
                .and_then(|v| v.get("fileIndex"))
                .and_then(|x| x.get("hash"))
            && snap_fs
                .and_then(|f| f.get("ledgerLive"))
                .and_then(|x| x.get("generatedAt"))
                == all_parsed
                    .as_ref()
                    .and_then(|v| v.get("ledger"))
                    .and_then(|x| x.get("generatedAt"))
            && snap_fs
                .and_then(|f| f.get("ledgerLive"))
                .and_then(|x| x.get("entriesCount"))
                != Some(&J::Num(999.0)),
    );
    // --only 子集: 只跑指定段, 输出不含未选段
    let (only_text, only_ok) = run_all_parallel(
        &dir,
        &outp,
        None,
        Some((Some(&t_db), Some(&s_db), None)),
        Some((&idx_dir, None, None, None, Some(&idx_cache))),
        None,
        Some(&["ledger", "file-index"]),
        false,
    );
    let only_parsed = parse(&only_text).unwrap_or(J::Null);
    check(
        "all-only-subset",
        only_ok
            && only_parsed.get("ledger").is_some()
            && only_parsed.get("fileIndex").is_some()
            && only_parsed.get("snapshot").is_none()
            && only_parsed.get("quota").is_none(),
    );

    // workspace-scan: 一级目录汇总 + 权重分类(隐私/可清理/重要)
    let ws_dir = dir.join("ws_root");
    let _ = fs::create_dir_all(ws_dir.join("memory"));
    let _ = fs::create_dir_all(ws_dir.join("proj/node_modules/pkg"));
    let _ = fs::create_dir_all(ws_dir.join("proj/__pycache__"));
    fs::write(ws_dir.join("memory/note.md"), "12345").unwrap();
    fs::write(ws_dir.join("proj/node_modules/pkg/index.js"), "1234567").unwrap();
    fs::write(ws_dir.join("proj/__pycache__/x.pyc"), "123").unwrap();
    fs::write(ws_dir.join("proj/secret-token.txt"), "12").unwrap();
    let (ws_text, ws_ok) = dashboard::workspace_scan_json(&ws_dir, None, 10);
    let ws_doc = parse(&ws_text).unwrap_or(J::Null);
    let ws_weights = ws_doc.get("weights");
    check(
        "workspace-scan-weights",
        ws_ok
            && ws_doc.get("scanComplete") == Some(&J::Bool(true))
            && ws_doc.get("workspaceTotalBytes") == Some(&J::Num(17.0))
            && ws_weights
                .and_then(|w| w.get("privacy"))
                .and_then(|w| w.get("bytes"))
                == Some(&J::Num(2.0))
            && ws_weights
                .and_then(|w| w.get("cleanable"))
                .and_then(|w| w.get("bytes"))
                == Some(&J::Num(3.0))
            && ws_weights
                .and_then(|w| w.get("important"))
                .and_then(|w| w.get("bytes"))
                == Some(&J::Num(5.0)),
    );

    // 回归(刑部审续3): 缺失根目录必须报错, 不许假成功空表覆盖好数据
    let (miss_text, miss_ok) =
        dashboard::workspace_scan_json(&dir.join("no-such-workspace-root"), None, 10);
    let miss_doc = parse(&miss_text).unwrap_or(J::Null);
    check(
        "workspace-scan-missing-root-errors",
        !miss_ok
            && miss_doc.get("ok") == Some(&J::Bool(false))
            && miss_doc.get("scanComplete") == Some(&J::Bool(false))
            && miss_doc.get("error").is_some(),
    );

    // 回归(刑部审续3): 顶层符号链接(linkfile/linkdir)与 dashboard.py 同口径跳过不计数
    #[cfg(unix)]
    {
        let _ = std::os::unix::fs::symlink(ws_dir.join("memory/note.md"), ws_dir.join("linkfile"));
        let _ = std::os::unix::fs::symlink(ws_dir.join("memory"), ws_dir.join("linkdir"));
        let (link_text, link_ok) = dashboard::workspace_scan_json(&ws_dir, None, 10);
        let link_doc = parse(&link_text).unwrap_or(J::Null);
        check(
            "workspace-scan-top-symlinks-skipped",
            link_ok
                && link_doc.get("workspaceTotalBytes") == Some(&J::Num(17.0))
                && link_doc.get("skippedTopSymlinks") == Some(&J::Num(2.0)),
        );
    }

    let _ = fs::remove_dir_all(&dir);
    ok
}

// all 内 snapshot 与 quota/ledger/file-index 并行时, snapshot 扫到的
// ledger-live/file-index-live/quota-live 可能是上一轮产物(原子落盘保证
// 不是半份, 但可能是旧份)。join 后用本轮内存结果回填 firstScreen 摘要
// 与 sections 对应条目, 再重算 hash 落盘——保并行、摘要不旧一轮
// (刑部审Rust4改法3的"摘要直接用本轮内存结果")。无差异不重写。
fn patch_snapshot_fresh(
    snap_text: &str,
    snap_out: &Path,
    data_dir: &Path,
    // (摘要键 Option, 摘要, 顶层计数, 段成功, 落盘路径, data 内文件名)
    segments: Vec<(Option<&str>, J, J, bool, Option<&Path>, &str)>,
    build_ms: f64,
) -> (String, bool) {
    let mut summaries: Vec<(String, J)> = Vec::new();
    let mut section_updates: Vec<(String, u64, J)> = Vec::new();
    for (key, summary, counts, ok, out, file_name) in segments {
        if !ok && key.is_some() {
            continue; // ledger/file-index 失败: 摘要保持旧值, all 总 ok 已为 false 明标
        }
        if let Some(k) = key {
            summaries.push((k.to_string(), summary));
        }
        if let Some(out_path) = out {
            if out_path.parent() == Some(data_dir) {
                if let Ok(meta) = fs::metadata(out_path) {
                    section_updates.push((file_name.to_string(), meta.len(), counts));
                }
            }
        }
    }
    if summaries.is_empty() && section_updates.is_empty() {
        return (snap_text.to_string(), true);
    }
    let Ok(mut snap) = parse(snap_text) else {
        return (snap_text.to_string(), false);
    };
    let J::Obj(ref mut pairs) = snap else {
        return (snap_text.to_string(), false);
    };
    let mut need_patch = false;
    for (k, v) in pairs.iter_mut() {
        if k == "firstScreen" {
            if let J::Obj(fs_pairs) = v {
                for (key, summary) in &summaries {
                    match fs_pairs.iter_mut().find(|(fk, _)| fk == key.as_str()) {
                        Some((_, fv)) => {
                            if *fv != *summary {
                                *fv = summary.clone();
                                need_patch = true;
                            }
                        }
                        None => {
                            fs_pairs.push((key.clone(), summary.clone()));
                            need_patch = true;
                        }
                    }
                }
            }
        }
        if k == "sections" {
            if let J::Arr(sections) = v {
                for (file_name, bytes, counts) in &section_updates {
                    let entry = obj(vec![
                        ("file", s(file_name)),
                        ("ok", J::Bool(true)),
                        ("bytes", J::Num(*bytes as f64)),
                        ("ageSec", J::Num(0.0)),
                        ("counts", counts.clone()),
                        ("error", s("")),
                    ]);
                    match sections
                        .iter_mut()
                        .find(|e| e.get("file").map(|f| f.as_str()) == Some(file_name.as_str()))
                    {
                        Some(existing) => {
                            let same = existing.get("ok") == Some(&J::Bool(true))
                                && existing.get("bytes") == Some(&J::Num(*bytes as f64))
                                && existing.get("counts") == Some(counts);
                            if !same {
                                *existing = entry;
                                need_patch = true;
                            }
                        }
                        None => {
                            sections.push(entry);
                            need_patch = true;
                        }
                    }
                }
                if need_patch {
                    sections.sort_by(|a, b| {
                        a.get("file").map(|f| f.as_str()).cmp(&b.get("file").map(|f| f.as_str()))
                    });
                }
            }
        }
    }
    if !need_patch {
        return (snap_text.to_string(), true);
    }
    // fileCount/totalBytes 与回填后的 sections 同源重算
    let (mut fc, mut tb) = (0usize, 0u64);
    for (k, v) in pairs.iter() {
        if k == "sections" {
            if let J::Arr(sections) = v {
                fc = sections.len();
                tb = sections
                    .iter()
                    .filter_map(|e| match e.get("bytes") {
                        Some(J::Num(n)) => Some(*n as u64),
                        _ => None,
                    })
                    .sum();
            }
        }
    }
    pairs.retain(|(k, _)| k != "hash" && k != "buildMs");
    for (k, v) in pairs.iter_mut() {
        if k == "fileCount" {
            *v = J::Num(fc as f64);
        }
        if k == "totalBytes" {
            *v = J::Num(tb as f64);
        }
    }
    let mut text = to_string_with_cap(&snap, snap_text.len() + 256);
    let hash = fnv1a(text.as_bytes());
    if text.ends_with('}') {
        text.pop();
        use std::fmt::Write;
        let _ = write!(text, ",\"hash\":\"{hash}\",\"buildMs\":{build_ms}}}");
    }
    match atomic_write(snap_out, &text) {
        Ok(()) => (text, true),
        Err(_) => (text, false),
    }
}

fn run_all_parallel(
    data_dir: &Path,
    snap_out: &Path,
    quota_cfg: Option<(&Path, &Path, Option<&str>, Option<i64>)>,
    ledger_cfg: Option<(Option<&Path>, Option<&Path>, Option<&Path>)>,
    index_cfg: Option<(&Path, Option<&Path>, Option<&str>, Option<usize>, Option<&Path>)>,
    out_path: Option<&Path>,
    only: Option<&[&str]>,
    full: bool,
) -> (String, bool) {
    let want = |seg: &str| only.map(|o| o.contains(&seg)).unwrap_or(true);
    let t0 = std::time::Instant::now();
    let quota_out_path = quota_cfg.map(|c| c.1);
    let ledger_out_path = ledger_cfg.and_then(|c| c.2);
    let index_out_path = index_cfg.and_then(|c| c.1);
    let (snap_res, quota_res, ledger_res, index_res) = std::thread::scope(|sc| {
        let h_quota = if want("quota") {
            quota_cfg.map(|(src, out, prev, max_age)| {
                sc.spawn(move || {
                    let (j, ok, counts) = quota::quota_sync_counts(src, out, prev, max_age);
                    (to_string(&j), ok, J::Null, counts)
                })
            })
        } else {
            None
        };
        let h_ledger = if want("ledger") {
            ledger_cfg.map(|(tasks, score, lout)| {
                sc.spawn(move || ledger::reconcile_ledger_json_summary(tasks, score, lout))
            })
        } else {
            None
        };
        let h_index = if want("file-index") {
            index_cfg.map(|(root, iout, query, limit, cache)| {
                // all 内线程预算: index 2 线程 + snapshot 2 线程, 防 4 核超订
                sc.spawn(move || {
                    index::build_file_index_json_cached_summary(root, iout, query, limit, cache, 2)
                })
            })
        } else {
            None
        };
        let snap = if want("snapshot") {
            Some(snapshot_core_t(data_dir, snap_out, 2))
        } else {
            None
        };
        let q = h_quota.map(|h| h.join().unwrap_or_else(|_| ("null".into(), false, J::Null, J::Null)));
        let l = h_ledger.map(|h| h.join().unwrap_or_else(|_| ("null".into(), false, J::Null, J::Null)));
        let ix = h_index.map(|h| h.join().unwrap_or_else(|_| ("null".into(), false, J::Null, J::Null)));
        (snap, q, l, ix)
    });

    // snapshot 摘要回填本轮 ledger/file-index/quota 结果(见 patch_snapshot_fresh)
    let (snap_res, patch_ok) = match snap_res {
        Some((snap_text, snap_ok)) => {
            let build_ms = t0.elapsed().as_secs_f64() * 1000.0;
            let mut segments: Vec<(Option<&str>, J, J, bool, Option<&Path>, &str)> = Vec::new();
            if let Some((_, ok, summary, counts)) = &quota_res {
                segments.push((None, summary.clone(), counts.clone(), *ok,
                               quota_out_path, "quota-live.json"));
            }
            if let Some((_, ok, summary, counts)) = &ledger_res {
                segments.push((Some("ledgerLive"), summary.clone(), counts.clone(), *ok,
                               ledger_out_path, "ledger-live.json"));
            }
            if let Some((_, ok, summary, counts)) = &index_res {
                segments.push((Some("fileIndexLive"), summary.clone(), counts.clone(), *ok,
                               index_out_path, "file-index-live.json"));
            }
            let (patched, pok) =
                patch_snapshot_fresh(&snap_text, snap_out, data_dir, segments, build_ms);
            (Some((patched, snap_ok)), pok)
        }
        None => (None, true),
    };

    let all_ok = patch_ok
        && snap_res.as_ref().map(|r| r.1).unwrap_or(true)
        && quota_res.as_ref().map(|r| r.1).unwrap_or(true)
        && ledger_res.as_ref().map(|r| r.1).unwrap_or(true)
        && index_res.as_ref().map(|r| r.1).unwrap_or(true);

    let cap = 256
        + snap_res.as_ref().map(|r| r.0.len()).unwrap_or(0)
        + quota_res.as_ref().map(|r| r.0.len()).unwrap_or(0)
        + ledger_res.as_ref().map(|r| r.0.len()).unwrap_or(0)
        + index_res.as_ref().map(|r| r.0.len()).unwrap_or(0);
    let mut out = String::with_capacity(cap);
    let build_ms = t0.elapsed().as_secs_f64() * 1000.0;
    {
        use std::fmt::Write;
        let _ = write!(
            out,
            r#"{{"schema":"console-all/v1","engine":"console-core-rust","ok":{all_ok},"buildMs":{build_ms}"#
        );
    }
    if let Some((st, _)) = &snap_res {
        out.push_str(r#","snapshot":"#);
        out.push_str(st);
    }
    if let Some((qt, _, _, _)) = &quota_res {
        out.push_str(r#","quota":"#);
        out.push_str(qt);
    }
    // 默认瘦身: ledger/fileIndex 全文已落盘, stdout 只回摘要(schema/
    // generatedAt/hash/buildMs 等对账字段), 省管道与调用方解析; --full 回全文。
    if let Some((lt, _, summary, _)) = &ledger_res {
        out.push_str(r#","ledger":"#);
        if full {
            out.push_str(lt);
        } else {
            out.push_str(&to_string(summary));
        }
    }
    if let Some((it, _, summary, _)) = &index_res {
        out.push_str(r#","fileIndex":"#);
        if full {
            out.push_str(it);
        } else {
            out.push_str(&to_string(summary));
        }
    }
    out.push('}');

    let mut ok = all_ok;
    if let Some(op) = out_path {
        if atomic_write(op, &out).is_err() {
            ok = false;
        }
    }
    (out, ok)
}

// ---------- health / scan --batch / claim-check --stdin CLI (Rust接线第二批路A) ----------

fn health_cli(args: &[String]) -> ExitCode {
    // health <w:<wakeup>|none> <age|none> [yes|no|unknown] [started0|1]
    //   [unconfirmed|none] [awaiting0|1] [configured|-1] [receipt_kind|none]
    //   [unconfirmed_bad0|1] [receipt_note0..3]
    // 旧位置参兼容: 前五参位置不变; 扩展参缺省 awaiting=0 configured=-1
    // (目标数未知) receipt_kind=none unconfirmed_bad=0 receipt_note=0。
    let usage = |msg: &str| -> ExitCode {
        eprintln!("用法错误: health {msg}");
        ExitCode::from(2)
    };
    if args.len() > 12 {
        return usage("参数过多");
    }
    // w: 前缀 = 字面枚举 (含 "none"); 裸 "none" = 缺失; 裸枚举兼容旧调用。
    let wakeup = match args.get(2).map(|x| x.as_str()) {
        None | Some("none") => None,
        Some(w) => Some(w.strip_prefix("w:").unwrap_or(w)),
    };
    let parse_secs = |idx: usize, name: &str| -> Result<Option<f64>, ExitCode> {
        match args.get(idx).map(|x| x.as_str()) {
            None | Some("none") => Ok(None),
            Some(v) => v
                .parse::<f64>()
                .map(Some)
                .map_err(|_| usage(&format!("{name} 须为秒数或 none"))),
        }
    };
    let parse_flag = |idx: usize, name: &str| -> Result<bool, ExitCode> {
        match args.get(idx).map(|x| x.as_str()) {
            None | Some("0") => Ok(false),
            Some("1") => Ok(true),
            _ => Err(usage(&format!("{name} 须为 0 或 1"))),
        }
    };
    let age = match parse_secs(3, "age") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let has_task = match args.get(4).map(|x| x.as_str()) {
        None | Some("unknown") => None,
        Some("yes") => Some(true),
        Some("no") => Some(false),
        _ => return usage("hasApprovedTask 须为 yes/no/unknown"),
    };
    let started = match parse_flag(5, "started") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let unconfirmed = match parse_secs(6, "unconfirmed") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let awaiting = match parse_flag(7, "awaiting") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let configured = match args.get(8).map(|x| x.as_str()) {
        None => None,
        Some(v) => match v.parse::<i64>() {
            Ok(n) if n >= 0 => Some(n),
            Ok(_) => None, // -1 (及其余负数) = 目标数未知/异常
            Err(_) => return usage("configured 须为目标数或 -1"),
        },
    };
    let receipt_kind = args.get(9).map(|x| x.as_str()).filter(|x| *x != "none");
    let unconfirmed_bad = match parse_flag(10, "unconfirmed_bad") {
        Ok(v) => v,
        Err(c) => return c,
    };
    let receipt_note: u8 = match args.get(11).map(|x| x.as_str()) {
        None => 0,
        Some(v) => match v.parse::<u8>() {
            Ok(n) if n <= 3 => n,
            _ => return usage("receipt_note 须为 0..3"),
        },
    };
    let v = health::assess_full(health::FullHealthInput {
        wakeup,
        record_age_sec: age,
        has_approved_task: has_task,
        started_confirmed: started,
        unconfirmed_sec: unconfirmed,
        awaiting_approval: awaiting,
        configured_goals: configured,
        receipt_kind,
        unconfirmed_bad,
        receipt_note,
    });
    let mut lab = String::new();
    esc(&v.label, &mut lab);
    println!(
        "{{\"state\":\"{}\",\"level\":\"{:?}\",\"blocked\":{},\"startedConfirmed\":{},\"label\":{}}}",
        v.state, v.level, v.blocked, v.started_confirmed, lab
    );
    ExitCode::from(if v.blocked { 1 } else { 0 })
}

fn scan_cli(args: &[String]) -> ExitCode {
    match args.get(2).map(|x| x.as_str()) {
        Some("--batch") => {
            if args.len() != 3 {
                eprintln!("用法: console-core scan --batch");
                return ExitCode::from(2);
            }
            use std::io::Read as _;
            let mut text = String::new();
            if std::io::stdin().read_to_string(&mut text).is_err() {
                eprintln!("scan --batch stdin 读失败拒绝放行");
                return ExitCode::from(3);
            }
            let paths: Vec<&str> = text.lines().filter(|l| !l.is_empty()).collect();
            if paths.iter().any(|p| p.contains('\t')) {
                eprintln!("用法错误: scan --batch 路径含 tab, TSV 无法表达");
                return ExitCode::from(2);
            }
            match scan::scan_batch(paths.iter().copied()) {
                Ok((hits, files)) => {
                    for h in &hits {
                        println!("{}\t{}\t{}\t{}", h.path, h.hit.line, h.hit.category, h.hit.rule);
                    }
                    println!("hits={} files={}", hits.len(), files);
                    ExitCode::from(if hits.is_empty() { 0 } else { 1 })
                }
                Err(errors) => {
                    // 任一读失败: stderr 明标, exit3, stdout 无 hits= 行
                    for e in &errors {
                        eprintln!("{e}");
                    }
                    ExitCode::from(3)
                }
            }
        }
        Some(_) if args.len() == 3 => {
            let inp = PathBuf::from(&args[2]);
            let mut hits = match scan::scan_file(&inp) {
                Ok(h) => h,
                Err(e) => {
                    eprintln!("scan {e}");
                    return ExitCode::from(1);
                }
            };
            hits.extend(scan::scan_paths([inp.to_string_lossy().as_ref()]));
            for h in &hits {
                println!("{}:{}:{}", h.line, h.category, h.rule);
            }
            println!("hits={}", hits.len());
            ExitCode::from(if hits.is_empty() { 0 } else { 1 })
        }
        _ => {
            eprintln!("用法: console-core scan <file> | console-core scan --batch");
            ExitCode::from(2)
        }
    }
}

fn claim_check_stdin_cli() -> ExitCode {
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

fn transition_check_stdin_cli() -> ExitCode {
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

fn prepare_check_stdin_cli() -> ExitCode {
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

fn refill_check_stdin_cli() -> ExitCode {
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

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    match args.get(1).map(|x| x.as_str()) {
        Some("selftest") => {
            if selftest() {
                ExitCode::from(0)
            } else {
                ExitCode::from(1)
            }
        }
        Some("health") => health_cli(&args),
        Some("scan") => scan_cli(&args),
        Some("claim-check") => match args.get(2).map(|x| x.as_str()) {
            None => {
                // 纯状态机演示/探针 (裸 claim-check 行为不变)
                let mut st = claim::ClaimState::new(claim::Status::PendingDispatch); st.fields = vec![("目标".into(), "Rust全链路".into())];
                let a = st.claim("rust-gongbu-1", "tok-a", 1000, 600);
                let b = st.claim("rust-other", "tok-b", 1001, 600);
                println!("first={} dup_rejected={} paused_variant={}", a.is_ok(), b.is_err(), claim::is_paused("种.种"));
                ExitCode::from(if a.is_ok() && b.is_err() { 0 } else { 1 })
            }
            Some("--stdin") if args.len() == 3 => claim_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core claim-check [--stdin]");
                ExitCode::from(2)
            }
        },
        Some("transition-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => transition_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core transition-check --stdin");
                ExitCode::from(2)
            }
        },
        Some("prepare-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => prepare_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core prepare-check --stdin");
                ExitCode::from(2)
            }
        },
        Some("refill-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => refill_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core refill-check --stdin");
                ExitCode::from(2)
            }
        },

        Some("artifact-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => artifact::artifact_check_stdin_cli(),
            _ => {
                eprintln!("用法: console-core artifact-check --stdin");
                ExitCode::from(2)
            }
        },
        Some("snapshot-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => guard_evidence::snapshot_check_stdin_cli(),
            _ => { eprintln!("用法: console-core snapshot-check --stdin"); ExitCode::from(2) }
        },
        Some("quota-evidence-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => guard_evidence::quota_evidence_check_stdin_cli(),
            _ => { eprintln!("用法: console-core quota-evidence-check --stdin"); ExitCode::from(2) }
        },
        Some("bot-quota-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => bot_quota::bot_quota_check_stdin_cli(),
            _ => { eprintln!("用法: console-core bot-quota-check --stdin"); ExitCode::from(2) }
        },
        Some("goal-contract-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_contract::goal_contract_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-contract-check --stdin"); ExitCode::from(2) }
        },
        Some("issue-event-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => issue_event::issue_event_check_stdin_cli(),
            _ => { eprintln!("用法: console-core issue-event-check --stdin"); ExitCode::from(2) }
        },
        Some("channel-task-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => channel_task::channel_task_check_stdin_cli(),
            _ => { eprintln!("用法: console-core channel-task-check --stdin"); ExitCode::from(2) }
        },
        Some("route-attention-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => route_attention::route_attention_check_stdin_cli(),
            _ => { eprintln!("用法: console-core route-attention-check --stdin"); ExitCode::from(2) }
        },
        Some("org-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => org::org_check_stdin_cli(),
            _ => { eprintln!("用法: console-core org-check --stdin"); ExitCode::from(2) }
        },
        Some("resource-config-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => resource_config::resource_config_check_stdin_cli(),
            _ => { eprintln!("用法: console-core resource-config-check --stdin"); ExitCode::from(2) }
        },
        Some("goal-replan-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_replan::goal_replan_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-replan-check --stdin"); ExitCode::from(2) }
        }
        Some("goal-schedule-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_schedule::goal_schedule_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-schedule-check --stdin"); ExitCode::from(2) }
        }
        Some("goal-review-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_review::goal_review_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-review-check --stdin"); ExitCode::from(2) }
        }
        Some("model-resources-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => model_resources::model_resources_check_stdin_cli(),
            _ => { eprintln!("用法: console-core model-resources-check --stdin"); ExitCode::from(2) }
        },
        Some("cost-amount-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => cost_amount::cost_amount_check_stdin_cli(),
            _ => { eprintln!("用法: console-core cost-amount-check --stdin"); ExitCode::from(2) }
        },
        Some("context-guard-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => context_guard::context_guard_check_stdin_cli(),
            _ => { eprintln!("用法: console-core context-guard-check --stdin"); ExitCode::from(2) }
        },
        Some("seat-selection-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => seat_selection::seat_selection_check_stdin_cli(),
            _ => { eprintln!("用法: console-core seat-selection-check --stdin"); ExitCode::from(2) }
        },
        Some("seat-usage-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => seat_usage::seat_usage_check_stdin_cli(),
            _ => { eprintln!("用法: console-core seat-usage-check --stdin"); ExitCode::from(2) }
        },
        Some("bot-continuity-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => bot_continuity::bot_continuity_check_stdin_cli(),
            _ => { eprintln!("用法: console-core bot-continuity-check --stdin"); ExitCode::from(2) }
        },
        Some("receipt-recovery-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => receipt_recovery::receipt_recovery_check_stdin_cli(),
            _ => { eprintln!("用法: console-core receipt-recovery-check --stdin"); ExitCode::from(2) }
        },
        Some("goal-projection-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => goal_projection::goal_projection_check_stdin_cli(),
            _ => { eprintln!("用法: console-core goal-projection-check --stdin"); ExitCode::from(2) }
        },
        Some("issue-inbox-summary-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => issue_inbox_summary::issue_inbox_summary_check_stdin_cli(),
            _ => { eprintln!("用法: console-core issue-inbox-summary-check --stdin"); ExitCode::from(2) }
        },
        Some("public-model-candidate-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => public_model_candidate::public_model_candidate_check_stdin_cli(),
            _ => { eprintln!("用法: console-core public-model-candidate-check --stdin"); ExitCode::from(2) }
        },
        Some("engineering-record-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => engineering_record::engineering_record_check_stdin_cli(),
            _ => { eprintln!("用法: console-core engineering-record-check --stdin"); ExitCode::from(2) }
        },
        Some("rollover-note-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => rollover_note::rollover_note_check_stdin_cli(),
            _ => { eprintln!("用法: console-core rollover-note-check --stdin"); ExitCode::from(2) }
        },
        Some("permission-selection-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => permission_selection::permission_selection_check_stdin_cli(),
            _ => { eprintln!("用法: console-core permission-selection-check --stdin"); ExitCode::from(2) }
        },
        Some("safe-path-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => safe_path::safe_path_check_stdin_cli(),
            _ => { eprintln!("用法: console-core safe-path-check --stdin"); ExitCode::from(2) }
        },
        Some("image-dimensions-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => image_dimensions::image_dimensions_check_stdin_cli(),
            _ => { eprintln!("用法: console-core image-dimensions-check --stdin"); ExitCode::from(2) }
        },
        Some("context-text-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => context_text::context_text_check_stdin_cli(),
            _ => { eprintln!("用法: console-core context-text-check --stdin"); ExitCode::from(2) }
        },
        Some("session-id-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => session_id::session_id_check_stdin_cli(),
            _ => { eprintln!("用法: console-core session-id-check --stdin"); ExitCode::from(2) }
        },
        Some("batch-check") => match args.get(2).map(|x| x.as_str()) {
            Some("--stdin") if args.len() == 3 => batch::batch_check_stdin_cli(),
            _ => { eprintln!("用法: console-core batch-check --stdin"); ExitCode::from(2) }
        },
        Some("gate-scan") => {
            // 推仓闸门判定 (批1): Python gate-push-scan.py 薄入口调用本子命令,
            // 判定/扫描全在 Rust; 本进程失败 Python 侧 fail-closed 退2 不放行。
            let root = match args.get(2) { Some(d) => PathBuf::from(d), None => { eprintln!("用法: console-core gate-scan <root> [--config F] [--script-dir D] [--files-from F]"); return ExitCode::from(2); } };
            if !root.is_dir() { eprintln!("目录不存在: {}", root.display()); return ExitCode::from(2); }
            let mut script_dir = root.join("scripts");
            let mut cli_configs: Vec<PathBuf> = Vec::new();
            let mut files_from: Option<PathBuf> = None;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--config" => { match args.get(i + 1) { Some(c) => cli_configs.push(PathBuf::from(c)), None => { eprintln!("--config 缺路径"); return ExitCode::from(2); } } i += 2; }
                    "--script-dir" => { if let Some(d) = args.get(i + 1) { script_dir = PathBuf::from(d); } i += 2; }
                    // 确切上传集 (刑部条件3): 逐行相对路径清单, 只扫清单
                    "--files-from" => { match args.get(i + 1) { Some(c) => files_from = Some(PathBuf::from(c)), None => { eprintln!("--files-from 缺路径"); return ExitCode::from(2); } } i += 2; }
                    other => { eprintln!("未知参数: {other}"); return ExitCode::from(2); }
                }
            }
            let mut layers: Vec<(PathBuf, bool)> = vec![(script_dir.join("gate-scan.conf.json"), false)];
            if let Ok(env_p) = env::var("GATE_SCAN_PRIVATE_CONF") {
                if !env_p.trim().is_empty() { layers.push((PathBuf::from(env_p.trim()), true)); }
            }
            for c in cli_configs { layers.push((c, true)); }
            let exact = match &files_from {
                None => None,
                Some(f) => match fs::read_to_string(f) {
                    Ok(text) => Some(text.lines().map(|l| l.trim().to_string())
                        .filter(|l| !l.is_empty()).collect::<Vec<_>>()),
                    Err(e) => { eprintln!("✗ 上传集清单读失败: {}（{e}），拒绝放行", f.display()); return ExitCode::from(2); }
                },
            };
            ExitCode::from(gate::run_gate_files(&root, &layers, exact) as u8)
        }
        Some("health-json") => {
            // 目标自动执行判定 (批2): stdin status JSON, stdout 判定 JSON。
            use std::io::Read as _;
            let mut text = String::new();
            if std::io::stdin().read_to_string(&mut text).is_err() { return ExitCode::from(2); }
            let Ok(doc) = parse(&text) else { eprintln!("health-json 输入不是合法 JSON"); return ExitCode::from(2); };
            let detail = doc.get("goalAutorunDetail").cloned().unwrap_or(J::Obj(vec![]));
            let now_epoch = match doc.get("nowEpoch") { Some(J::Num(n)) => *n, _ => 0.0 };
            let nonneg = |v: Option<&J>| -> Option<f64> {
                match v { Some(J::Num(n)) if n.is_finite() && *n >= 0.0 => Some(*n), _ => None }
            };
            let (unconfirmed_sec, unconfirmed_bad) =
                if detail.get("unconfirmedSec").is_some() {
                    match nonneg(detail.get("unconfirmedSec")) { Some(v) => (Some(v), false), None => (None, true) }
                } else if detail.get("unconfirmedSince").is_some() {
                    match nonneg(detail.get("unconfirmedSince")) {
                        Some(v) if now_epoch - v >= 0.0 => (Some(now_epoch - v), false),
                        _ => (None, true),
                    }
                } else { (None, false) };
            let receipt = detail.get("receipt").cloned().unwrap_or(J::Obj(vec![]));
            let receipt_kind = match receipt.get("kind") { Some(J::Str(s)) => Some(s.clone()), _ => None };
            let id_eq = |a: Option<&J>, b: Option<&J>| -> bool {
                matches!((a, b), (Some(J::Str(x)), Some(J::Str(y))) if !x.is_empty() && x == y)
                    || matches!((a, b), (Some(J::Num(x)), Some(J::Num(y))) if x == y)
            };
            let ids_match = id_eq(receipt.get("taskId"), detail.get("taskId"))
                && id_eq(receipt.get("attemptId"), detail.get("attemptId"));
            let receipt_started = ids_match
                && matches!(receipt_kind.as_deref(), Some("started") | Some("result"));
            let receipt_note: u8 = if receipt_started { 1 }
                else if ids_match { 2 }
                else if matches!(&receipt, J::Obj(m) if !m.is_empty()) { 3 } else { 0 };
            let configured_goals = match detail.get("configuredGoals") {
                Some(J::Num(n)) if *n >= 0.0 && n.fract() == 0.0
                    && doc.get("_configuredGoalsIsInt") != Some(&J::Bool(false)) => Some(*n as i64),
                _ => None,
            };
            let wakeup_s = match doc.get("goalWakeup") { Some(J::Str(s)) => Some(s.clone()), _ => None };
            let has_task = match detail.get("hasApprovedTask") { Some(J::Bool(b)) => Some(*b), _ => None };
            let v = health::assess_full(health::FullHealthInput {
                wakeup: wakeup_s.as_deref(),
                record_age_sec: nonneg(detail.get("recordAgeSec")),
                has_approved_task: has_task,
                started_confirmed: receipt_started,
                unconfirmed_sec,
                awaiting_approval: detail.get("awaitingApproval") == Some(&J::Bool(true)),
                configured_goals,
                receipt_kind: receipt_kind.as_deref(),
                unconfirmed_bad,
                receipt_note,
            });
            let inp_wakeup = wakeup_s;
            let inp_has = has_task;
            let out = J::Obj(vec![
                ("wakeup".into(), inp_wakeup.map(J::Str).unwrap_or(J::Null)),
                ("hasApprovedTask".into(), inp_has.map(J::Bool).unwrap_or(J::Null)),
                ("blocked".into(), J::Bool(v.blocked)),
                ("startedConfirmed".into(), J::Bool(v.started_confirmed)),
                ("recordAgeSec".into(), detail.get("recordAgeSec").cloned().unwrap_or(J::Null)),
                ("receiptKind".into(), receipt_kind.map(J::Str).unwrap_or(J::Null)),
                ("unconfirmedSec".into(), unconfirmed_sec.map(J::Num).unwrap_or(J::Null)),
                ("unconfirmedOverdue".into(), J::Bool(unconfirmed_sec.map(|x| x > 300.0).unwrap_or(false))),
                ("state".into(), J::Str(v.state.to_string())),
                ("label".into(), J::Str(v.label)),
            ]);
            println!("{}", to_string(&out));
            ExitCode::from(0)
        }
        Some("claim-decide") => {
            // 独占领取判定 (批3): Rust 状态机判定, Python 持 flock 落盘 (唯一写者)。
            // stdin {action,nowEpoch,holder,token,leaseSeconds,item,claimExpiresEpoch}
            // stdout {ok,errorCode,error,claim{...epoch},traces[],reclaimed}
            use std::io::Read as _;
            let mut text = String::new();
            if std::io::stdin().read_to_string(&mut text).is_err() { return ExitCode::from(2); }
            let Ok(doc) = parse(&text) else { eprintln!("claim-decide 输入不是合法 JSON"); return ExitCode::from(2); };
            let action = doc.get("action").map(|v| v.as_str().to_string()).unwrap_or_default();
            let now = match doc.get("nowEpoch") { Some(J::Num(n)) => *n as i64, _ => 0 };
            let item = doc.get("item").cloned().unwrap_or(J::Obj(vec![]));
            fn collect_fields(v: &J, out: &mut Vec<(String, String)>) {
                match v {
                    J::Obj(m) => for (k, val) in m {
                        out.push((k.clone(), if let J::Str(s) = val { s.clone() } else { String::new() }));
                        collect_fields(val, out);
                    },
                    J::Arr(a) => for val in a {
                        if let J::Str(s) = val { out.push((String::new(), s.clone())); }
                        collect_fields(val, out);
                    },
                    _ => {}
                }
            }
            let mut fields = Vec::new();
            collect_fields(&item, &mut fields);
            let status_raw = item.get("状态").map(|v| v.as_str().to_string()).unwrap_or_default();
            let status = claim::Status::from_ledger_str(&status_raw);
            if action == "claim" && status.is_none() {
                let out = J::Obj(vec![("ok".into(), J::Bool(false)),
                    ("errorCode".into(), J::Str("not_pending".into())),
                    ("error".into(), J::Str(format!("状态={status_raw} 非待派")))]);
                println!("{}", to_string(&out));
                return ExitCode::from(0);
            }
            let mut st = claim::ClaimState::new(status.unwrap_or(claim::Status::Blocked));
            st.fields = fields;
            st.pending_approval = item.get("待批准") == Some(&J::Bool(true));
            let cur = item.get("领取").cloned().unwrap_or(J::Null);
            if let J::Obj(_) = cur {
                st.holder = match cur.get("holder") { Some(J::Str(s)) => Some(s.clone()), _ => None };
                st.token_hash = match cur.get("token_hash") { Some(J::Str(s)) if !s.is_empty() => Some(s.clone()), _ => None };
                st.expires_at = match doc.get("claimExpiresEpoch") { Some(J::Num(n)) => Some(*n as i64), _ => None };
                st.lease_seconds = match cur.get("lease_seconds") { Some(J::Num(n)) => *n as u64, _ => 0 };
                st.reclaims = match cur.get("reclaims") { Some(J::Num(n)) => *n as u64, _ => 0 };
            }
            let holder = doc.get("holder").map(|v| v.as_str().to_string()).unwrap_or_default();
            let token = doc.get("token").map(|v| v.as_str().to_string()).unwrap_or_default();
            let lease = match doc.get("leaseSeconds") { Some(J::Num(n)) => Some(*n as u64), _ => None };
            let old_holder = st.holder.clone().unwrap_or_default();
            let result: Result<bool, claim::ClaimError> = match action.as_str() {
                "claim" => st.claim(&holder, &token, now, lease.unwrap_or(900)).map(|r| r.reclaimed_expired),
                "heartbeat" => st.heartbeat(&token, now, lease).map(|_| false),
                "release" => st.release(&token, now, doc.get("reason").map(|v| v.as_str()).unwrap_or("")).map(|_| false),
                _ => {
                    eprintln!("claim-decide 未知 action: {action}");
                    return ExitCode::from(2);
                }
            };
            match result {
                Ok(reclaimed) => {
                    let claim_json = if st.token_hash.is_some() {
                        J::Obj(vec![
                            ("holder".into(), J::Str(st.holder.clone().unwrap_or_default())),
                            ("token_hash".into(), J::Str(st.token_hash.clone().unwrap_or_default())),
                            ("claimedEpoch".into(), J::Num(st.claimed_at.unwrap_or(now) as f64)),
                            ("heartbeatEpoch".into(), J::Num(st.heartbeat_at.unwrap_or(now) as f64)),
                            ("expiresEpoch".into(), J::Num(st.expires_at.unwrap_or(now) as f64)),
                            ("lease_seconds".into(), J::Num(st.lease_seconds as f64)),
                            ("reclaims".into(), J::Num(st.reclaims as f64)),
                        ])
                    } else { J::Null };
                    // heartbeat 时 claimed_at 不在状态机内, Python 保留原 claimed_at
                    let traces: Vec<J> = st.trace.iter().map(|t| J::Obj(vec![
                        ("action".into(), J::Str(t.action.clone())),
                        ("detail".into(), J::Str(t.detail.clone())),
                    ])).collect();
                    let out = J::Obj(vec![
                        ("ok".into(), J::Bool(true)),
                        ("reclaimed".into(), J::Bool(reclaimed)),
                        ("releasedHolder".into(), J::Str(old_holder)),
                        ("claim".into(), claim_json),
                        ("traces".into(), J::Arr(traces)),
                    ]);
                    println!("{}", to_string(&out));
                    ExitCode::from(0)
                }
                Err(e) => {
                    use claim::ClaimError as CE;
                    let code = match &e {
                        CE::Paused => "paused",
                        CE::UnknownNoRedispatch => "unknown",
                        CE::NotPendingDispatch(_) => "not_pending",
                        CE::PendingApproval => "pending_approval",
                        CE::AlreadyClaimed { .. } => "already_claimed",
                        CE::NoClaim => "no_claim",
                        CE::TokenMismatch => "token_mismatch",
                        CE::LeaseExpired => "lease_expired",
                        CE::LeaseOutOfRange(_) => "lease_range",
                        CE::EmptyHolder => "empty_holder",
                        CE::EmptyToken => "empty_token",
                        _ => "other",
                    };
                    let out = J::Obj(vec![
                        ("ok".into(), J::Bool(false)),
                        ("errorCode".into(), J::Str(code.into())),
                        ("error".into(), J::Str(e.to_string())),
                    ]);
                    println!("{}", to_string(&out));
                    ExitCode::from(0)
                }
            }
        }
        Some("snapshot") => {
            let dir = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core snapshot <data_dir> [out_path]");
                    return ExitCode::from(2);
                }
            };
            let out = args
                .get(3)
                .map(PathBuf::from)
                .unwrap_or_else(|| dir.join("console-snapshot.json"));
            let (snap_text, ok) = snapshot_core(&dir, &out);
            println!("{snap_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("translate") => {
            let inp = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core translate <cards.json> [out_path]");
                    return ExitCode::from(2);
                }
            };
            let text = match fs::read_to_string(&inp) {
                Ok(t) => t,
                Err(e) => {
                    eprintln!("读不到输入: {e}");
                    return ExitCode::from(1);
                }
            };
            let v = match parse(&text) {
                Ok(v) => v,
                Err(e) => {
                    eprintln!("输入 JSON 解析失败: {e}");
                    return ExitCode::from(1);
                }
            };
            let out_text = to_string(&translate(&v));
            match args.get(3) {
                Some(o) => {
                    if let Err(e) = atomic_write(Path::new(o), &out_text) {
                        eprintln!("{e}");
                        return ExitCode::from(1);
                    }
                }
                None => println!("{out_text}"),
            }
            ExitCode::from(0)
        }
        Some("quota-sync") => {
            let src = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core quota-sync <src_json> <out_json> [--prev-fetched <iso>] [--max-age <sec>]");
                    return ExitCode::from(2);
                }
            };
            let out = match args.get(3) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core quota-sync <src_json> <out_json> [--prev-fetched <iso>] [--max-age <sec>]");
                    return ExitCode::from(2);
                }
            };
            let mut prev_fetched: Option<String> = None;
            let mut max_age: Option<i64> = None;
            let mut i = 4;
            while i < args.len() {
                match args[i].as_str() {
                    "--prev-fetched" => {
                        prev_fetched = args.get(i + 1).cloned();
                        i += 2;
                    }
                    "--max-age" => {
                        max_age = args.get(i + 1).and_then(|v| v.parse::<i64>().ok());
                        i += 2;
                    }
                    _ => i += 1,
                }
            }
            let (res, ok) = quota::quota_sync(&src, &out, prev_fetched.as_deref(), max_age);
            println!("{}", to_string(&res));
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("ledger") => {
            let tasks = args.get(2).map(PathBuf::from);
            let score = args.get(3).filter(|s| !s.is_empty() && *s != "-").map(PathBuf::from);
            let out = args.get(4).map(PathBuf::from);
            let (doc_text, ok) = ledger::reconcile_ledger_json(
                tasks.as_deref(),
                score.as_deref(),
                out.as_deref(),
            );
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("file-index") => {
            let root = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core file-index <root_dir> [out_json] [--query <q>] [--limit <n>] [--cache <path>]");
                    return ExitCode::from(2);
                }
            };
            let mut out: Option<PathBuf> = None;
            let mut query: Option<String> = None;
            let mut limit: Option<usize> = None;
            let mut cache: Option<PathBuf> = None;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--query" => {
                        query = args.get(i + 1).cloned();
                        i += 2;
                    }
                    "--limit" => {
                        limit = args.get(i + 1).and_then(|v| v.parse::<usize>().ok());
                        i += 2;
                    }
                    "--cache" => {
                        cache = args.get(i + 1).map(PathBuf::from);
                        i += 2;
                    }
                    v if !v.starts_with("--") && out.is_none() => {
                        out = Some(PathBuf::from(v));
                        i += 1;
                    }
                    _ => i += 1,
                }
            }
            let (doc_text, ok) = index::build_file_index_json_cached(
                &root,
                out.as_deref(),
                query.as_deref(),
                limit,
                cache.as_deref(),
            );
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("workspace-scan") => {
            let root = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core workspace-scan <root_dir> [out_json] [--budget <sec>]");
                    return ExitCode::from(2);
                }
            };
            let mut out: Option<PathBuf> = None;
            let mut budget: u64 = 120;
            let mut units_file: Option<PathBuf> = None;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--budget" => {
                        budget = args.get(i + 1).and_then(|v| v.parse::<u64>().ok()).unwrap_or(120);
                        i += 2;
                    }
                    "--units-file" => {
                        // 分片扫描(高标准验收8): 每行一个单元相对路径
                        units_file = args.get(i + 1).map(PathBuf::from);
                        i += 2;
                    }
                    v if !v.starts_with("--") && out.is_none() => {
                        out = Some(PathBuf::from(v));
                        i += 1;
                    }
                    _ => i += 1,
                }
            }
            let (doc_text, ok) = match &units_file {
                Some(uf) => {
                    let units: Vec<String> = std::fs::read_to_string(uf)
                        .map(|t| t.lines().map(|l| l.to_string()).collect())
                        .unwrap_or_default();
                    dashboard::workspace_scan_units_json(&root, &units, out.as_deref(), budget)
                }
                None => dashboard::workspace_scan_json(&root, out.as_deref(), budget),
            };
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("all") => {
            let data_dir = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core all <data_dir> [--only snapshot,quota,ledger,file-index] [--snapshot-out <p>] [--quota-src <p>] [--quota-out <p>] [--prev-fetched <iso>] [--max-age <sec>] [--tasks <p>] [--score <p>] [--ledger-out <p>] [--index-root <p>] [--index-out <p>] [--index-cache <p>] [--query <q>] [--limit <n>] [--out <p>]; 缺任一段默认失败, 子集须显式 --only");
                    return ExitCode::from(2);
                }
            };
            let mut snap_out: Option<PathBuf> = None;
            let mut quota_src: Option<PathBuf> = None;
            let mut quota_out: Option<PathBuf> = None;
            let mut prev_fetched: Option<String> = None;
            let mut max_age: Option<i64> = None;
            let mut tasks: Option<PathBuf> = None;
            let mut score: Option<PathBuf> = None;
            let mut ledger_out: Option<PathBuf> = None;
            let mut index_root: Option<PathBuf> = None;
            let mut index_out: Option<PathBuf> = None;
            let mut index_cache: Option<PathBuf> = None;
            let mut query: Option<String> = None;
            let mut limit: Option<usize> = None;
            let mut out_path: Option<PathBuf> = None;
            let mut only: Option<Vec<String>> = None;
            let mut full = false;
            let mut i = 3;
            while i < args.len() {
                match args[i].as_str() {
                    "--snapshot-out" => { snap_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--quota-src" => { quota_src = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--quota-out" => { quota_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--prev-fetched" => { prev_fetched = args.get(i + 1).cloned(); i += 2; }
                    "--max-age" => { max_age = args.get(i + 1).and_then(|v| v.parse::<i64>().ok()); i += 2; }
                    "--tasks" => { tasks = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--score" => { score = args.get(i + 1).filter(|s| !s.is_empty() && *s != "-").map(PathBuf::from); i += 2; }
                    "--ledger-out" => { ledger_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--index-root" => { index_root = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--index-out" => { index_out = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--index-cache" => { index_cache = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--query" => { query = args.get(i + 1).cloned(); i += 2; }
                    "--limit" => { limit = args.get(i + 1).and_then(|v| v.parse::<usize>().ok()); i += 2; }
                    "--out" => { out_path = args.get(i + 1).map(PathBuf::from); i += 2; }
                    "--full" => { full = true; i += 1; }
                    "--only" => {
                        only = args.get(i + 1).map(|v| {
                            v.split(',').map(|x| x.trim().to_string()).filter(|x| !x.is_empty()).collect()
                        });
                        i += 2;
                    }
                    _ => i += 1,
                }
            }
            let snap_out_p = snap_out.unwrap_or_else(|| data_dir.join("console-snapshot.json"));
            let quota_out_p = quota_out.unwrap_or_else(|| data_dir.join("quota-live.json"));
            let quota_cfg = quota_src
                .as_deref()
                .map(|src| (src, quota_out_p.as_path(), prev_fetched.as_deref(), max_age));
            let ledger_cfg = if tasks.is_some() || score.is_some() {
                Some((tasks.as_deref(), score.as_deref(), ledger_out.as_deref()))
            } else {
                None
            };
            let index_cfg = index_root.as_deref().map(|root| {
                (root, index_out.as_deref(), query.as_deref(), limit, index_cache.as_deref())
            });
            // 缺段不静默 ok(刑部审Rust4): 无 --only 时四段齐全才跑;
            // 有 --only 时所选段参数齐全才跑。缺段 fail-fast 不产生副作用。
            let required: Vec<&str> = match &only {
                Some(list) => list.iter().map(|x| x.as_str()).collect(),
                None => vec!["snapshot", "quota", "ledger", "file-index"],
            };
            let known = ["snapshot", "quota", "ledger", "file-index"];
            if required.is_empty() || required.iter().any(|r| !known.contains(r)) {
                eprintln!("--only 只能取 snapshot,quota,ledger,file-index 的非空子集");
                return ExitCode::from(2);
            }
            let mut missing: Vec<&str> = Vec::new();
            if required.contains(&"quota") && quota_src.is_none() {
                missing.push("quota(--quota-src)");
            }
            if required.contains(&"ledger") && tasks.is_none() {
                missing.push("ledger(--tasks)");
            }
            if required.contains(&"file-index") && index_root.is_none() {
                missing.push("file-index(--index-root)");
            }
            if !missing.is_empty() {
                println!(
                    "{{\"schema\":\"console-all/v1\",\"engine\":\"console-core-rust\",\"ok\":false,\"error\":\"all 缺段: {}; 子集须显式 --only\",\"missingSegments\":[{}]}}",
                    missing.join(","),
                    missing.iter().map(|m| format!("\"{m}\"")).collect::<Vec<_>>().join(",")
                );
                return ExitCode::from(1);
            }
            let only_refs: Option<Vec<&str>> =
                only.as_ref().map(|l| l.iter().map(|x| x.as_str()).collect());
            let (doc_text, ok) = run_all_parallel(
                &data_dir,
                &snap_out_p,
                quota_cfg,
                ledger_cfg,
                index_cfg,
                out_path.as_deref(),
                only_refs.as_deref(),
                full,
            );
            println!("{doc_text}");
            ExitCode::from(if ok { 0 } else { 1 })
        }
        _ => {
            eprintln!("用法: console-core <all|snapshot|translate|quota-sync|ledger|file-index|workspace-scan|selftest|health|scan|claim-check|transition-check|prepare-check|refill-check|artifact-check|snapshot-check|quota-evidence-check|bot-quota-check|goal-contract-check|issue-event-check|channel-task-check|route-attention-check|org-check|resource-config-check|goal-replan-check|goal-schedule-check|goal-review-check|model-resources-check|cost-amount-check|context-guard-check|batch-check|gate-scan|health-json|claim-decide> ...");
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod surrogate_tests {
    use super::*;

    #[test]
    fn surrogate_pair_invalid_lo_is_replacement_not_overflow() {
        // 高代理后跟非低代理: 原 lo-0xDC00 u32 下溢 (debug panic / release abort)。
        assert_eq!(parse(r#""\ud800\u0000""#).unwrap(), J::Str("\u{fffd}".into()));
        assert_eq!(parse(r#""\ud800\ud800""#).unwrap(), J::Str("\u{fffd}".into()));
        // 合法上界与合法代理对不变。
        assert_eq!(
            parse(r#""\ud800\udfff""#).unwrap(),
            J::Str(char::from_u32(0x103FF).unwrap().to_string())
        );
        assert_eq!(parse(r#""\ud83d\ude00""#).unwrap(), J::Str("\u{1F600}".into()));
    }
}
