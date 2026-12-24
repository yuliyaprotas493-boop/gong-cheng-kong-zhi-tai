//! Stage E 共享零依赖 JSON 基础库。genkernel（第 1 路）与 gen-runtime（第 3 路）通过本地 path 依赖复用。
pub mod kernel;
pub mod parse;
pub mod runtime;
