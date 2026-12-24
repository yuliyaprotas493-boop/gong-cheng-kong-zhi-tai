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

## 6. Round 2：生产级贯通与验收

提交链（均已推送到 `origin/stage-e/generative-workspace`，未 force push，保留历史）：
- `909781f` M1：按真实职责拆分四个超长文件（kernel 按编译阶段、runtime 按注册/宿主/沙箱/进程/调用/载体/内建、genorg 按提案/调度/生命周期/接力 mixin、测试按支撑与真实运行用例），与 `185f45f` 二进制差分 102 + 21 例 0 不一致。
- `1c4f496` M2：`/api/stage-e/*` 挂入真实 D 阶段 `backend/orca/goal_web.py`（复用 owner key、同源 JSON 校验；工作区在 `dataDir/stage-e`），`/api/goal-control/*` 与静态入口不变；主应用在任务/沟通视图经 `React.lazy` 挂载 Stage E 入口，底栏五项不变。
- `4c0ac02` M3：`model_config.py` / `model_bridge.py` / `model_select.py` 接入模型线路配置；模型生成工作结构经真实 `genkernel compile` 准入、生成 `stage-e.genui/1` 声明经与前端同源的 `validateSurface` 校验，失败时回传精确错误，最多自纠错 2 次。
- M4（本次提交）：跨进程冷重启恢复、`needs_reconcile` 人工核对 HTTP 与界面回流、费用未知口径统一、协议通道下的界面结构差异契约测试、主应用 Headless Chrome 端到端。

### 6.1 真实模型状态（如实）
- 本机没有可用的已授权模型线路：未安装 ollama / llama-server 及任何 D 阶段 ACP 命令行（opencode、codex、gemini、claude、qoderclicn、mcode、agy、codex-acp、claude-agent-acp），没有模型 API 密钥环境变量，`backend/data/model-sources.json` 不存在，未设置 `CONSOLE_AG_UI_ROUTES_FILE`。
- 因此**没有进行任何真实模型调用**。默认规划与界面声明来自本地确定性规划器，界面与回执标为 `fallback` / `local_deterministic`，原因 `no_model_route_configured`。
- 已就绪：OpenAI-compatible 适配器、内核准入与声明校验的自纠错闭环、付费/订阅线路的 $0 拦截、超时与 HTTP 错误回退。协议测试桩 `protocol_harness.py` 只验证协议，结果标为 `protocol_test_harness`，不是模型。
- 启用真实模型需要用户提供：一条已授权且零额外费用的线路（例如本机 OpenAI-compatible 服务），写入 `<CONSOLE_DATA_DIR>/model-sources.json` 或 `STAGE_E_MODEL_ROUTE_FILE`，字段 `baseUrl`、`model`、`funding: free`，如需密钥则给出环境变量名 `apiKeyEnv`。

### 6.2 跨进程冷重启与 needs_reconcile
`PYTHONPATH=backend python3 -m unittest stage_e.test_cold_restart`：
`{"pidA": 171009, "sigtermExit": -15, "pidB": 171047, "doneBeforeKill": ["baseline", "intake"], "slowUnit": "check", "slowOutputsProduced": true, "reconciledAs": "done", "statusAfterReconcile": "completed", "attemptsBefore": {"intake": 1, "baseline": 1, "check": 1}, "attemptsAfter": {"intake": 1, "baseline": 1, "check": 1, "deliver": 1, "review": 1}, "verifyVerdict": "PASS"}`
- 新进程启动时把中断时处于 running 的单元标为 unknown，工作区进入 needs_reconcile；unknown 与已完成单元均不重放（attempts 不变）。
- `POST /api/stage-e/workspaces/<id>/reconcile` 需要 outcome（done|failed）与核对依据，缺少依据返回 409；核对写入 `reconcile-audit.jsonl`。界面在有 unknown 单元时显示核对区，可填写依据并确认已完成或失败。

### 6.3 费用口径
- 本机 `fn.*` / `cmd.*` / `svc.*` 能力费用确定为 0；其他能力调用，或使用了未声明 free 的模型线路时，费用为未知：胶囊 `budget.spent_micros` 与调用 `cost_micros` 为 `null`，界面显示 `unknown（费用未知，不按 0 计）`，核验报告 `workbench.cost` 给出 `known: false`。
- 接力差额 `budget_spent_delta_micros` 在任一侧费用未知时同样为 `null`，不再按 0 计算。

### 6.4 生成式界面
- 模型或协议通道输出的声明可以自由组合 21 个原语；声明若遗漏当前待决定或待核对的人工操作，会被判为 `missing_required_action` 并回传纠错。
- `stage_e.test_genui_diversity`（协议测试桩，非模型）：三类目标得到的原语组合分别为 Grid/Metric/Progress 并列对照、Code/Disclosure 交付阅读、Section(attention)/Notice 决定置顶，两两存在实质结构差异；来源均标为 `protocol_test_harness`。
- 前端页脚按 `provenance.declaration.origin` 显示 `model` / `protocol_test_harness` / `fallback`。

### 6.5 验收结果
| 命令 | 结果 |
|---|---|
| `permanent_locks.py fast --base-ref 7709819` | ok，扫描 95 个文件，0 违规 |
| `context_compiler.py check` | AGENTS.md 105/200 |
| `gate-push-scan.py .` | 命中 0 |
| Rust 四 crate debug + release | stage-e-json 6、genkernel 8、runtime 14、core 207，全部通过 |
| `stage_e` 全部 Python 测试 | 40 通过 |
| genorg | 14 通过 |
| D 阶段 `test_goal_web` | 25 通过 |
| `tsc --noEmit` / `check:arch` / `npm run build` / genui vite 构建 | 全部通过 |
| `scripts/test-stage-e-genui.mjs` | 14 通过 |
| `scripts/test-stage-e-workbench-browser.mjs` | 通过 |
| `scripts/test-stage-e-main-app-browser.mjs` | MAIN APP BROWSER E2E OK（底栏五项不变、懒加载、错误密钥拒绝、审批、SIGTERM 后新进程接手一致、独立核验 PASS、goal-control 200） |
| `scripts/verify_foundation.py` | 退出码 1：在 `goal-chain` 的 `test_unicode_version_drift_guard` 失败，期望 Unicode 15.0.0，本机 Python 为 15.1.0。在基线 `7709819` 的独立 worktree 中运行同一 `verify-goal-chain.sh`，失败相同（channels 84、orca 1540 通过，collector 85 项中仅此项失败），属于本机环境差异，不是 E 阶段引入的回归。未修改该 D 阶段期望。 |

## 7. 三类真实任务等预算对比

复验脚本：`python3 scripts/stage-e-compare-three-tasks.py --out docs/stage-e/three-task-comparison.json`（可选 `--model-route <route.json>`）。
预算口径：额外付费 $0，只用本机零费用能力。原始结果见 `docs/stage-e/three-task-comparison.json`。

| 任务 | Stage E 状态 | Stage E 墙钟 ms | Stage E 单元峰值 RSS KB | 独立核验 | 规划来源 | 旧 D goal_runner |
|---|---|---|---|---|---|---|
| compare | completed | 526 | 19108 | PASS | local_deterministic | create rc=0，dispatchCount=0，原因 no_authorized_route，phase=ready |
| engineering | completed | 336 | 19172 | PASS | local_deterministic | create rc=0，dispatchCount=0，原因 no_authorized_route，phase=ready |
| writing | completed | 246 | 18708 | PASS | local_deterministic | create rc=0，dispatchCount=0，原因 no_authorized_route，phase=ready |

如实说明：
- Stage E 三个任务都在本机零费用能力下完成并通过独立核验，费用为 0（仅本机零费用能力，known）。但规划来源是 `local_deterministic` 回退（关键词形态规划器），不是模型生成的结构；交付物是结构化整理与可复核数据，不是模型撰写的内容。
- 旧 D 阶段 goal_runner 能创建目标，但 tick 没有派发（`no_authorized_route`），因为本机没有 D 阶段可用的模型线路。它没有产出交付物，所以这里不能比较交付质量，只能记录它在本机的实际状态。
- 强单模型维度：**本机无法实测**，原因 `no_model_route_configured`。没有调用任何模型，也没有编造任何对比数字。配置一条已授权且零额外费用的线路后，可用上面的复验命令重跑；强单模型基线的同预算调用口径仍需单独定义。
- 因此本轮不能得出 Stage E 优于或劣于强单模型、旧 D 工作台的质量结论。
