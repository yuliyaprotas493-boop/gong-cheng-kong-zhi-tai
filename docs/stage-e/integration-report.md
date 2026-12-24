# Stage E 集成报告：五路融合的生成式工作台候选

- 分支：`stage-e/generative-workspace`（基于 `task/d3-muse-validation@7709819`）
- 合入：track-1 `51e16e32`、track-2 `0e7d4f3a`、track-3 `c0e677d9`、track-4 `bfefbc46`、track-5 `0cf149cf`，五路文件零重叠，合并无冲突。
- `main` 与 `task/d3-muse-validation` 未改动；相对基线只新增 E 阶段文件，外加第 4 路带来的 `.gitignore` 一行忽略项。

## 1. 实际贯通链路

```
用户目标 (POST /api/stage-e/goals)
  └─ planner.py：本地零成本生成式规划器（或外部 adapter / 外部 proposal）按目标内容生成
       参与者、单元 DAG、用户决定节点、能力调用、工位与属主范围
  └─ 第 1 路 genkernel compile（Rust）：DAG/波次/能力白名单/授权/8GB 内存/$0 预算/独立审查/席位边界
  └─ 第 2 路 genorg：动态工位、互斥属主锁、Rust 正式席位判定、共享看板；每次写入前 check_write
  └─ 第 3 路 gen-runtime invoke（Rust）：真实 bwrap 沙箱执行，回执含 status/exitCode/peakTreeRssKb/durationMs
       回执 → genkernel apply 推进 genkernel.state；产物 sha256 → genorg 看板与工位完成记录
  └─ 人工决定：审批同意/拒绝、提问回答；暂停/恢复；局部重规划（prior=现场，已完成单元必须保留）
  └─ 第 5 路连续性胶囊 stage-e.continuity.capsule v1 + 哈希链账本；handoff 冷启动 → resume() 验真
  └─ 第 4 路 GenUI：服务端生成 stage-e.genui/1 声明 → 前端 buildSurface 严格校验 → 渲染；SSE 实时更新
```

新增文件（均 ≤ 320 行）：`backend/stage_e/{planner,orchestrator,execution,control,handoff,views,server,test_e2e_workbench}.py`，
`src/stage-e-genui/{WorkbenchApp.tsx,workbenchFacts.ts}`，`scripts/test-stage-e-workbench-browser.mjs`；
仅修改第 4 路自己的 `standalone.tsx`（优先进入工作台模式，Stage E 服务不存在时退回原 /api/goal-control 模式）。

## 2. 一键启动与复现

```bash
cargo build --release --manifest-path backend/core-rust/Cargo.toml
cargo build --release --manifest-path backend/genkernel-rust/Cargo.toml
cargo build --release --manifest-path backend/runtime-rust/Cargo.toml
npx vite build -c vite.stage-e-genui.config.ts
PYTHONPATH=backend python3 -m stage_e.server --port 8790 --workspace backend/data/stage-e-workbench
# 浏览器打开 http://127.0.0.1:8790/stage-e-genui.html ，密钥见 backend/data/stage-e-workbench/.stage-e-token
```

API：`GET /health`、`GET /api/stage-e/workspaces`、`POST /api/stage-e/goals`、`GET /api/stage-e/workspaces/<id>`、
`POST .../<id>/action`（pause/resume/approve/reject/answer/replan）、`POST .../<id>/handoff`、`GET|POST .../<id>/verify`、
`GET /api/stage-e/events`（SSE）。除 health 与静态页面外均需 Bearer token，错误 token 返回 403。

## 3. 实测结果（本机 Linux，bwrap 可用）

| 命令 | 结果 |
|---|---|
| `cargo test --release` core-rust / genkernel-rust / runtime-rust | 207 / 8 / 15 通过 |
| `python3 -m unittest backend/genorg/test_organization.py` | 14 通过 |
| `PYTHONPATH=backend python3 -m unittest stage_e.continuity.test_continuity` | 20 通过 |
| `PYTHONPATH=backend python3 -m unittest stage_e.test_e2e_workbench -v` | 6 通过（含真实 HTTP 服务、403、SSE 推送） |
| `node --test scripts/test-stage-e-genui.mjs` | 14 通过 |
| `node scripts/test-stage-e-genui-browser.mjs` | BROWSER OK（第 4 路原浏览器验证） |
| `node scripts/test-stage-e-workbench-browser.mjs` | BROWSER E2E OK |
| `context_compiler.py check` / `permanent_locks.py fast` / `gate-push-scan.py .` | AGENTS.md 105/200 行 / 0 违规 / 0 命中 |
| `npx tsc --noEmit` / `npm run check:arch` / `npm run build` / 第 4 路 vite 构建 | 全部通过 |

独立核验（第 5 路 verify）：verdict PASS；单元执行树峰值 RSS 约 14–19 MB；核验命令进程树峰值约 5 MB、1 个进程；
单元执行总耗时约 0.2 s；额外付费支出 $0。

## 4. 已知限制（如实说明）

- **GenUI 尚未最终完成**：尚未接入真实线上大模型实时生成 stage-e.genui/1 界面声明与工作区规划。当前保持额外花费 $0，用本地确定性规划器验证“声明 → 严格校验 → 渲染 → 操作回流”的协议通道；接入真实模型（经既有授权路由、用户确认线路与预算）是明确的未完成边界与下一步。
- 默认规划器是**确定性的本地生成式规划器**，按目标内容选择不同工作形态并生成不同结构；它不是大模型。
  外部模型适配器接口已留出，但本轮未接入任何模型（避免未经授权的调用与费用）。
- 真实执行的是本机确定性能力：目标登记、文本统计、比较测量、检查、交付物汇总、独立复核。
  交付物是对目标的结构化整理与可复核数据，不是模型撰写的开放式内容（例如“写诗”目标不会真正写诗）。
- `fn.*` 进程内函数的回执沙箱标记为 `in_process_confined`（路径限定在工作区内）；`cmd.python3` 单元在 `bwrap` 中执行。
- 冷启动接手是在服务进程内丢弃并重建 Workbench 实例、仅凭磁盘胶囊与现场文件恢复；不是重启整个服务进程。
- 工位之间的先后由内核 DAG 决定；genorg 的工位级 depends_on 关系未用于排序。
- 结果不明单元会进入 needs_reconcile 并停止推进；人工核对入口尚未暴露为 HTTP 动作。
- 容器/VM 载体仍只有第 3 路的 Provider 接口；未接入既有底栏入口，工作台以独立页面提供。

## 5. 共享 JSON 基础库收敛

- 新增零依赖 crate backend/stage-e-json-rust（stage-e-json），删除 backend/genkernel-rust/src/json.rs 与 backend/runtime-rust/src/json.rs；
  两个 crate 通过本地 path 依赖复用，各自保留原公开 API 的薄外观（kernel / runtime 模块）。
- 统一数字语义：保留原始字面量；整数字面量精确保存为 i64，i64::MAX < v <= u64::MAX 保存为 u64，超出即拒绝；
  小数/指数字面量保存为有限 f64，溢出拒绝；1.0、1e2 不算整数。严格 RFC 8259 语法，拒绝重复键、前导零、孤立代理项。
- 行为变化（如实说明）：gen-runtime 旧解析器把数字存为 f64，超过 2^53 的整数会丢精度，且宽松接受部分非法数字、重复键后者覆盖；
  收敛后与内核一致：整数精确、非法数字与重复键拒绝。gen-runtime 的 as_u64 不再经 f64。
  内核的规范化摘要逐字节不变（仍输出原始字面量）。
- 单元测试 6 项：整数精度（2^53+1、u64::MAX）、负数与 i64::MIN、科学计数法、溢出/非法数字拒绝、结构严格性、两个外观的往返。
