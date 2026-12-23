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
mod ledger_layout;
mod spend;
mod transport;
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
mod json;
mod json_parse;
mod json_write;
mod secret_shape;
mod core_util;
mod live_proc;
mod snapshot_file;
mod snapshot_summary;
mod snapshot_core;
mod translate;
mod selftest;
mod selftest2;
mod all_parallel;
mod cli_health_scan;
mod cli_claim;
mod cli_transition_prepare;
mod cli_refill;
mod elastic;
mod project_order;
mod dispatch_check;
mod dispatch_ops;
mod dispatch_data;

// 第三刀拆分后 crate 根重导出: 既有模块 use crate::{J, parse, obj, ...} 口径不变。
pub(crate) use core_util::{atomic_write, iso_utc_from_secs, now_ms, parse_iso_utc_secs, Fnv1a};
pub(crate) use json::J;
pub(crate) use json_parse::parse;
pub(crate) use json_write::{esc, obj, push_u64, s, to_string, to_string_with_cap};
pub(crate) use secret_shape::has_secret_shape;
pub(crate) use snapshot_summary::{summary_file_index, summary_ledger, top_counts};

use std::env;
use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    if args.len() == 3 && args[1] == "batch-stream" && args[2] == "--stdin" {
        return transport::run();
    }
    if let Some(code) = dispatch_check::dispatch_check(&args) {
        return code;
    }
    if let Some(code) = dispatch_ops::dispatch_ops(&args) {
        return code;
    }
    dispatch_data::dispatch_data(&args)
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
