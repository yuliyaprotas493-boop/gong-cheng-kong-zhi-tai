//! 生成式内核入口：把「模型按目标生成的工作结构提案」编译成经过确定性校验的执行方案。
//!
//! 分工原则（与总纲第二节一致）：
//! - 结构由智能生成：单元数量、种类、依赖、协作关系、执行者形态全部由提案决定，
//!   内核不预设组织、流程、角色或模式枚举；种类/关系名是开放字符串。
//! - 事实由内核判定：依赖图合法性、能力存在与可用、授权效果、预算、并发/内存上限、
//!   验收覆盖、独立审查、成果保留。提案本身不产生任何执行权限。
//! - 不明确即拒绝（fail-closed）：付费能力费用未知、结果未知的单元一律不放行/不重放。
//!
//! 按职责拆分：kernel_types（契约类型/解析助手）、compile_state（流水线状态与助手）、
//! compile_intake（输入解析）、compile_graph（依赖图与波次）、compile_checks（授权/费用/预算/验收/审查核验）、
//! compile_plan（执行方案与裁决）、kernel_apply（回执应用与现场）。

mod kernel_types;
mod compile_state;
mod compile_intake;
mod compile_graph;
mod compile_checks;
mod compile_plan;
mod kernel_apply;

pub use kernel_types::{CompileOutput, Issue, SCHEMA};
pub use kernel_apply::{apply, parse_request};
use compile_state::CompileState;
use crate::json::*;

/// 编译入口。input 为 genkernel 请求 JSON（见 docs/stage-e/track-1-kernel.md）。
pub fn compile(input: &J) -> CompileOutput {
    let mut st = CompileState::new();
    st.parse_intake(input);
    st.build_graph(input);
    st.run_checks(input);
    st.build_plan(input)
}
