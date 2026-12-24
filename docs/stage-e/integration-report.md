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


## 8. Round 3：接入用户授权的真实模型测试线路（如实记录：本轮真实模型输出未通过，已用尽调用上限）

线路：第三方中转站 `https://api.openai-next.com/v1`，模型 `deepseek-v4.1-flash-1214`，funding `user_authorized_test`。密钥只从环境变量 `STAGE_E_TEST_API_KEY` 读取，线路文件放在 /tmp，未入库。费用未知，全部记为 unknown/NULL，不按 0 计。

### 8.1 真实调用账单（硬上限 15 次，已全部用完）

| # | 用途 | 结果 | prompt | completion | 延迟 ms |
|---|---|---|---|---|---|
| 1 | 连通性探测（Python urllib） | HTTP 403，Cloudflare 1010 拒绝 Python-urllib 默认 UA | 无 usage | 无 usage | 124 |
| 2 | 连通性探测（curl） | HTTP 200，返回 OK | 33 | 2 | 2396 |
| 3–8 | 任务 1 比较：规划 3 次 + 界面声明 3 次 | 6 次全部 finish=length，completion 恰好 2048，输出被截断 | 1214 / 1268 / 1322 / 6340 / 6380 / 6420 | 2048 × 6 | 14755 / 14682 / 14942 / 15582 / 15775 / 15705 |
| 9–14 | 任务 2 工程：规划 3 次 + 界面声明 3 次 | 同上，6 次全部截断 | 1200 / 1254 / 1308 / 6350 / 6390 / 6430 | 2048 × 6 | 13076 / 12980 / 12287 / 15143 / 13927 / 12799 |
| 15 | 任务 3 写作：规划第 1 次 | 截断；之后的规划纠错与界面声明被调用上限拦截（model_call_cap_reached:15），没有发出请求 | 1203 | 2048 | 17762 |

合计：HTTP 请求 15 次；prompt 47112，completion 26626，total 73738（探测 1 无 usage，未计入）。工作台 13 次调用的延迟在 12.3–17.8 秒之间，平均约 14.6 秒。

### 8.2 核心发现
- **模型生成的 genkernel 提案与 stage-e.genui/1 声明：0 次通过。** 13 次工作台调用的 completion_tokens 每次都恰好等于 max_tokens=2048，规划侧记录为“输出因 max_tokens 被截断”，界面声明侧记录为“声明必须是 JSON 对象”。自纠错按设计执行了（每个环节最多 2 次），但截断在同样的上限下重复出现，纠错没有效果，只消耗了额度。
- 因此三个任务的规划来源与界面声明来源都如实标为 `local_deterministic`（回退原因分别是 kernel_rejected_after_repairs、declaration_rejected_after_repairs、model_call_cap_reached:15）。**本轮没有得到任何真实模型生成的工作结构或界面声明**，不能宣称真实模型驱动的生成已经成立。
- 三个任务最终都 completed，独立核验 PASS，但这是本地确定性规划器加 bwrap 沙箱的结果（墙钟 91948 / 80498 / 17971 ms，其中大部分是等待模型响应；单元峰值树 RSS 约 19 MB），交付物内容是本地模板生成的，不是模型写的。
- 三个任务的界面原语统计完全相同，因为用的都是本地回退声明。**本轮无法证明真实模型会让不同目标产生实质不同的界面。**
- 截断原因尚未查明：模型原文当时没有落盘。可能是推理内容占用了 completion 额度，也可能是模型输出本身超过 2048 tokens 或没有按 JSON 输出。已补上诊断开关 `STAGE_E_MODEL_TRACE_DIR`（保存模型原文、finish_reason、reasoning 字符数，不含密钥与请求头），并改为遇到 finish=length 时不再重试，避免重复消耗额度。这两处修改尚未经过真实调用验证。
- 模型桥已加 `User-Agent: curl/8.5.0`，因为中转站的 Cloudflare 规则拒绝 Python 默认 UA。

### 8.3 等预算对比
- Stage E（真模型驱动）：没有成功。模型被调用了，但输出全部截断，实际执行的是回退路径。
- 强单模型基线（同一线路、同一模型）：**没有执行**。轮到它时调用上限已经用完，3 个任务都记为 error=model_call_cap_reached:15，没有任何单模型数字。因此本轮**无法判定胜负**。
- 旧 D 工作台 goal_runner：三个任务都停在 phase=ready，dispatchCount=0，原因 no_authorized_route，没有交付物。

### 8.4 D/E 账本融合
- 新增 `backend/stage_e/ledger.py`：Stage E 的每次模型调用通过 D 阶段 `genai_spans.record_span` 写入 D 阶段 SQLite span 账本（默认 `backend/orca/genai-spans.sqlite3`，设置了 CONSOLE_DATA_DIR 时写到该目录下）。未知费用时 actual_cost_usd 与 estimated_cost_usd 都是 NULL，cost_source=unpriced。本轮 13 条 span 全部如此。
- 同一个 SQLite 文件里新增附加表 `stage_e_goals`，记录目标状态、来源、调用次数、token 与费用口径。本轮 3 个目标的 cost_micros 都是 NULL，cost_known=0。
- 边界（如实说明）：D 阶段的目标账本本身是 ChannelTasks 的 JSON 快照存储（goal_web 配置里的 `db`），不是 SQLite。本轮**没有**把 Stage E 目标写进这份 D 目标存储，因为私自加字段或伪造 D 目标可能影响 D 的派发语义。Stage E 的执行状态仍以各目标目录下的 meta.json 与连续性胶囊为准。所以“目标状态共用 D 权威账本”只做到了共用 SQLite 调用/费用账本，目标状态这一层还没有合一。

### 8.5 主应用浏览器实测
- `scripts/test-stage-e-main-app-browser.mjs` 回归通过（MAIN APP BROWSER E2E OK，含跨进程重启接手与独立核验 PASS），但这是在没有模型线路的情况下跑的，界面来源是本地回退。
- **真模型驱动的主应用浏览器实测没有进行**：没有成功的模型声明，调用额度也已用完。

### 8.6 剩余边界与下一步前提
1. 需要先弄清截断原因（打开 STAGE_E_MODEL_TRACE_DIR 后再做 1 次小规模真实调用），然后决定是提高 max_tokens、关闭推理，还是改用 JSON 输出模式。这需要用户同意追加调用额度，目前 15 次上限已经用完。
2. 强单模型对比、真模型 GenUI 差异、真模型浏览器实测都要等模型输出能通过校验之后再做。


## 9. Round 4：截断根因定位、协议载荷压缩、真模型三类任务对比与主应用浏览器 E2E

线路：用户完全授权测试线路 `https://api.openai-next.com/v1`，模型 `deepseek-v4.1-flash-1214`，`funding: "user_authorized_test"`。密钥仅通过环境变量 `STAGE_E_TEST_API_KEY` 读取，临时线路文件与诊断 trace 已在收尾全部删除，未入库。所有模型调用费用均如实记为 `unknown / NULL`，绝不按 `0` 计。

### 9.1 2048 截断根因的量化拆解（`STAGE_E_MODEL_TRACE_DIR` 原文证据）

| 诊断实验 | 请求参数 | prompt_tokens | completion_tokens | reasoning_tokens | content 字符数 | reasoning 字符数 | finish_reason | 延迟 ms | 结论 |
|---|---|---:|---:|---:|---:|---:|---|---:|---|
| 复现 Round 3 | `max_tokens=2048`（默认思考开启） | 1,198 | 2,048 | **2,048 (100%)** | **0** | 7,523 | `length` | 11,958 | 100% 输出配额被 `reasoning_content` 耗尽，正文为 0 |
| 拉大上限试探 | `max_tokens=8192`, `reasoning_effort="low"` | 1,232 | 8,192 | **8,192 (100%)** | **0** | 26,610 | `length` | 44,570 | **证实盲目拉大 `max_tokens` 无效**：模型仍在思考区写完整个脚本与报告草稿 |
| 关闭思考探测 | `thinking: {"type":"disabled"}`（最小提示） | — | — | **0 (0%)** | 19 | **0** | `stop` | 2,646 | 中转站支持关闭默认思考（`enable_thinking:false` / `reasoning_effort:"none"` 同效） |
| 叠加 `json_object` | `thinking: disabled` + `response_format: json_object` | 1,207 | 3,704 | 0 | 141 | 0 | `stop` | 19,086 | 中转端异常截断为内层数组（141 字符），故**不启用** `response_format` |

### 9.2 协议载荷与上下文压缩（前后实测对比）

在不放松 Rust `genkernel compile` 与前端同源 `validateSurface` 任何安全/事实绑定校验的前提下：
- 新增线路级 `disableThinking` 与 `extraBody` 透传，`extract_json` 兼容剥离 `<think>...</think>`，默认 `maxTokens` 合理收口在 `4096`（而非盲目拉大）；
- 规划协议：精简系统契约与能力列表，将 `outputs` 置于 `input` 之前降低长正文后花括号错配；在进入 Rust 内核前由 `normalize_proposal` / `derive_stations` 仅做**无损确定性默认字段补全**（`participant.form`、空数组默认值、单一 `acceptance`、无重叠文件级工位属主与 `reviewOf`），并增补跨参与者 `outputs` 重叠与临时角色冒用正式席位名的预检；
- GenUI 协议：从单一事实源 `protocol.ts` 抽取极简原语签名、将 `factPaths` 结构化拆分为 `scalarFacts` / `arrayFacts`（消除 `artifacts[].path` 误绑标量）、明确 `Repeat` 的 `item` 与 `props` 同级、截断传入提示词的 `deliverable.text` 至 240 字（前端仍通过 `{"$fact":"deliverable.text"}` 绑定完整正文）；
- D/E 账本收口：`backend/stage_e/ledger.py` 在共用 SQLite `stage_e_goals` 表增补 `deliverable_path`、`deliverable_sha256`、`unit_count`、`artifact_count` 与 `list_goals()`（0 新增模型调用）。

**实测压缩前后对比（均基于真实 HTTP usage）**：
- 规划单次 `prompt_tokens`：**1,238 → 650–689**（实测降低 **44.3%–47.5%**）；
- 规划单次 `completion_tokens`：**2,823**（压缩前被拒）→ **1,600–2,469**（压缩后首次在 `g-f47029e2f3` 全链路 completed + `verify()` PASS）；
- GenUI 单次 `prompt_tokens`：**6,340–6,430**（Round 3）→ **1,838–2,061**（实测降低 **67.5%–71.0%**）。

### 9.3 三类真实任务与同模型强单模型等预算对比（`docs/stage-e/three-task-comparison.json`）

三类任务均使用同一线路（`deepseek-v4.1-flash-1214`，`max_tokens=4096`，`disableThinking=true`，费用均标 `unknown / NULL`）：

| 维度 / 任务 | `compare`（SQLite WAL / JSONL / RocksDB 选型 + 确认） | `engineering`（JSONL 哈希链校验脚本 + 沙箱测试 + 复核） | `writing`（D/E 单一账本迁移 ADR + 审批） | 汇总 |
|---|---|---|---|---|
| **Stage E 规划来源 / 准入** | `model`（3 次，admitted） | `model`（3 次，admitted） | `model`（2 次，admitted） | **3/3（100%）** |
| **Stage E 动态结构（工位 / 单元）** | 3 工位 / **7 单元**（含实跑基准 + 3 复核 + 1 审批） | 3 工位 / **3 单元**（实现 + `bwrap` 自测 + 复核） | 3 工位 / **9 单元**（约束 + ADR + 风险 + 复核 + 审批） | **3 种实质不同 DAG** |
| **Stage E GenUI 来源 / 原语** | `model`（**15 种原语**，含 Grid/Metric/Progress/Notice/Code/TextInput） | `local_deterministic`（3 次校验未过诚实回退） | `model`（**第 1 次即过**，**17 种原语**，含 Disclosure/Divider/Grid/Code×2） | **2/3（66.7%）**，3 种不同原语集 |
| **Stage E 终态 / 沙箱 / 核验** | **completed**（审批 1 次，9 产物，RSS 17.6 MB，`verify` **PASS**） | **blocked**（`bwrap` 真实捕获自测 `AssertionError` rc=1，RSS 35.4 MB，`verify` **PASS**） | **blocked**（`u3r-review` 触发多复核工位 `station not activatable`，4 产物，`verify` **PASS**） | 完成 1/3，核验 **3/3 PASS** |
| **Stage E 墙钟 / 调用 / Tokens** | 58,951 ms / 6 次 / 27,898 tok | 60,331 ms / 6 次 / 29,280 tok | 44,336 ms / 3 次 / 18,900 tok | 15 次 / **76,078 tok** |
| **强单模型（同模型）** | answered（`stop`，14,164 ms，1,938 tok，3,486 字） | answered（**`length` 截断**，15,675 ms，4,154 tok，13,346 字） | answered（`stop`，18,265 ms，3,099 tok，5,272 字） | 3/3 answered / 3 次 / **9,191 tok** |
| **旧 D `goal_runner`** | `phase=ready`，`dispatchCount=0`（`no_authorized_route`） | `phase=ready`，`dispatchCount=0`（`no_authorized_route`） | `phase=ready`，`dispatchCount=0`（`no_authorized_route`） | 0 交付物 |

**客观胜负与优劣分析（不美化、不回避）**：
- **强单模型明显胜出的维度**：首屏速度（14–18s vs 44–60s，快 3–4×）与 token 消耗（9,191 vs 76,078，省 **8.3×**），以及一次性长文直出稳定性（`writing` 与 `engineering` 直接给全稿，不因编排/工位边界中断）。
- **Stage E 真实体现不可替代价值的维度**：
  1. **真实沙箱执行与防伪回执**：`compare` 在 `bwrap` 中真实建库 `bench.db` / `bench.jsonl` 跑出实测数据；`engineering` 真实运行模型自写脚本并在 `bwrap` 中抓出 `AssertionError`（`exitCode=1`），而强单模型不仅未运行任何代码还在 4096 处被截断。
  2. **真实人工审批闸门**：`compare` 在 `u5-decision` 真实暂停落盘，等用户点击「同意」后才生成最终 `recommendation.md`；强单模型无法在运行时强制阻断。
  3. **动态状态绑定 GenUI 与诚实回退**：`compare` 与 `writing` 由真实模型生成实质不同的通用原语组合并绑定真实 `$fact` / `$action`；`engineering` 校验失败时诚实回退 `local_deterministic`，不编造事实。
  4. **独立核验与跨进程连续性**：3 个任务全部通过 `verify()` PASS，带产物 SHA-256 链与 SQLite `NULL` 费用账本。
- **Stage E 当前明显短板**：多轮纠错带来 8.3× token 开销；遇到沙箱单测失败（`engineering`）只做诚实阻断、尚无把 `stderr` 回传模型做有界修复的闭环；同一参与者跨作者复核（`writing`）会触发 `derive_stations` 的 `reviewOf` 激活边界问题。

### 9.4 真模型驱动的主应用 Headless Chrome 端到端 + SIGTERM 跨进程冷重启

执行 `STAGE_E_MODEL_ROUTE_FILE=/tmp/stage-e-live-route.json node scripts/test-stage-e-main-app-browser.mjs` 一次全通（`MAIN APP BROWSER E2E OK`）：
1. 主应用加载，底栏五项零改动（`总览 / 沟通 / 任务 / 动态 / 更多`）；未打开前不加载 Stage E 分包，点击入口后按需懒加载 `WorkbenchApp-*.js/.css`；
2. 错误 owner key 被 `goal_web` 拒绝，正确 key 连接并订阅 SSE；
3. 提交真实对比目标 → Rust `genkernel` `admitted` → 动态生成 3 工位（`方案调研员@gong.1`、`基准测试工程师@gong.1`、`独立复核员@xing.1`）+ `bwrap` 沙箱执行 → 浏览器 DOM 实测展示 `origin: model`（规划 `model` + 界面声明 `model`，`deepseek-v4.1-flash-1214`），费用显示 `unknown（费用未知，不按 0 计）`；
4. 点击「同意」审批按钮后跑完剩余波次，状态 `completed`；
5. **真实跨 OS 进程冷重启**：向 `goal_web` PID `243442` 发送 `SIGTERM` 退出后，启动全新进程 PID `244315`，纯凭磁盘胶囊与 D 阶段 SQLite 账本接手；浏览器刷新重连并「打开现场」后，单元状态、产物 SHA-256 哈希、`attempts`（零重放）与 `origin: model` 来源标识完全一致；
6. 独立核验 `verdict=PASS`（`maxUnitPeakTreeRssKb: 30152` ≈ 29.4 MB，单元总耗时 181 ms，`cost: {spentMicros: null, known: false}`），既有 `/api/goal-control list` 返回 200。
7. 验收截图保存在 `/workspace/stage-e-integration/screens/live-model-1-active.png` 与 `live-model-2-after-restart.png`（未提交进 git）。

### 9.5 全量门禁与回归结果（Round 4 终验）

- `python3 scripts/permanent_locks.py fast --base-ref 7709819`：**0 违规**；
- `python3 scripts/context_compiler.py check`：**通过**；
- `python3 scripts/gate-push-scan.py .`：**命中 0 条**（临时线路与 trace 已删除）；
- Rust 4 个 crate（`--release`）：`stage-e-json` 6/6、`genkernel` 8/8、`runtime` 14/14、`core` 207/207 全部通过；
- Python 测试：`stage_e` 46/46、`genorg` 14/14、D 阶段 `test_goal_web` 25/25 全部通过；
- 前端：`tsc --noEmit`、`npm run check:arch`、`npm run build`、`vite build -c vite.stage-e-genui.config.ts`、`node --test scripts/test-stage-e-genui.mjs`（14/14）全部通过；
- 分支保护：`main`（`7262b00`）与 `origin/task/d3-muse-validation`（`7709819`）零改动，全程未强推。


## 架构反思与更优路径建议

本轮在真实模型（`deepseek-v4.1-flash-1214`）上跑完端到端与三类任务硬碰硬对比后，暴露出的不是“提示词再调两句”的浅层问题，而是几个值得直面、甚至下一阶段推翻重来的架构级判断：

### 1. 压缩表达的不可逾越红线（借鉴《种种》GenUI 容错边界）

**核心原则：压缩协议表达绝不能压缩智能的创造空间。** 确定性编译器只允许做**无损的语法样板、默认值与引用展开**，绝不替模型做组织结构、布局编排或内容决定，也绝不做毁坏语义的有损摘要压缩；纯文字输出、单工位、新原语组合、以及在确实需要复杂表达时输出完整声明，都必须是合法的一等公民。

| 类别 | 允许确定性编译器无损展开（语法 / 默认值 / 引用） | 绝不可压缩或替模型代劳（语义 / 组织 / 布局 / 内容） |
|---|---|---|
| **规划与组织** | `participant.form` 默认值、空数组 `dependsOn/produces/acceptance/relations`、单一 `acceptance` 关联、从 `run.outputs` 自动派生无重叠文件级 `owns`、`capability <- run.capabilityId` | 任务拆解粒度（单工位或多工位）、角色分工与协作关系、是否需要实验/审批/独立复核、交付物与脚本的实质内容 |
| **界面声明（GenUI）** | `protocol` / `basedOn` 默认头、`$fact` / `$action` 路径引用绑定、由服务器实时推送的已有事实快照（无需在提示词里重复完整正文） | 选用哪些原语及新原语组合、纯文字 vs 多列对比 vs 审批面板的布局编排、面向不同目标的交互重心与信息层次 |
| **容错与回退** | 明确区分 JSON 语法错误位置与 schema 违规细节、校验不通过时诚实回退 `local_deterministic` 并明标原因 | 禁止把复杂声明强塞进固定几百 token、禁止静默改写模型语义或伪造事实绑定以“凑过校验” |

### 2. 8.3× Token 税的真实解剖与更优路径（区分实测事实与待验证假设）

本轮实测中，Stage E 在 3 个任务上消耗 **76,078 tokens（15 次调用）**，是同模型强单模型（9,191 tokens，3 次调用）的 **8.3 倍**。拆解调用日志后，真正吃掉额度的并不是“智能思考本身”，而是四处架构摩擦：

1. **把长正文/长代码硬塞进规划 JSON 字符串（实测痛点）**：规划阶段让模型在一个 JSON 里同时输出 DAG 拓扑与数千字 Markdown/Python 代码，不仅导致长字符串末尾频繁出现花括号错配（`compare` 与 `engineering` 的 attempt 1 均死于此），一旦某条规则被拒，整份长 JSON 还要在纠错轮里全文重传 2 遍。
   - **更优路径（待验证假设）**：将「结构规划（纯 DAG + 角色 + 能力契约，仅数百 token）」与「单元内容产出（按波次在执行阶段写文件/写代码）」解耦，规划层不再内嵌大段正文，彻底消除重传税与字符串转义错配。
2. **`genkernel` 对中间文件的过度复核要求（实测痛点）**：本轮 3 个任务中，`compare`、`engineering`、`writing` 的 attempt 1/2 全部撞上 `independent_review_missing`，原因都是模型把中间研究/约束文件也写进了 `produces`，而内核要求每个 `produces` 单元都配独立审查。
   - **更优路径**：区分「最终交付物（强制独立复核）」与「中间工作产物（普通 `outputs`，不强制单独配审查单元）」，既保住独立核验底线，又避免为中间文件凭空膨胀 3–4 个冗余单元与 1–2 轮纠错。
3. **缺「沙箱失败回执 → 有界自修复」闭环（实测痛点）**：`engineering` 任务中，`bwrap` 沙箱真实抓出了模型自写代码的 `AssertionError`（`exitCode=1`），证明了 Stage E 比强单模型多出的核心工程价值；但当前编排器遇到失败直接 `blocked`，没有把真实 `stderr` 回传模型做 1 次有界修复。
   - **更优路径**：对 `exitCode != 0` 的可执行单元增加「最多 1–2 次带精确 `stderr` 回执的原地修复」，把“能发现 bug”升级为“能修通 bug 并交付已验代码”，同时保持有界防死循环。
4. **「同一份模型表达同时驱动工作与界面」的评估（待验证假设）**：当前规划与 GenUI 是两次独立调用，界面生成需要把现场状态再送一遍。若在初始提交时允许模型用同一份紧凑表达同时给出工作结构与初始界面意图，并**仅在执行产生新状态/新交互价值（如审批、冲突、复杂产物对比）时才追加界面调用**，有望减少一次完整上下文重传与首屏延迟；但风险在于单次输出变长可能拉低一次通过率，且规划期尚无执行回执。该方向列为下一阶段 **A/B 实测候选**（在未实测前不做任何百分比节省宣称）。
5. **D/E 单一权威账本彻底合一**：目前调用 span、token、`NULL` 费用与 `stage_e_goals` 已共用 D 阶段 SQLite，但 D 阶段自身目标派发仍依赖 `ChannelTasks` JSON 快照，目标事实源仍存在双轨。更优路径是将 `goal_web` 与 `goal_runner` 的目标表直接迁入同一 SQLite 事务库（统一 `goals` / `spans` / `receipts`），把原 JSON 快照降级为只读导出视图，彻底消除两套账本。
6. **多复核工位边界修复（实测 bug）**：`writing` 任务暴露出同一参与者既写普通单元又承担跨作者复核（或多个 `reviews` 指向不同作者）时，`derive_stations` 仅取 `rev_units[0]` 导致 `genorg` 拒绝激活（`station not activatable`）。应在组织派发层按 `(participant, reviewOf)` 拆分独立复核工位，或在预检期明确禁止单工位身兼作者与跨作者复核。

## 10. Round 5：整体架构收敛（以《生成式组织研发总纲》为方向）

方向依据：远端 `origin/docs/genorg-product-spec` 上的 `docs/生成式组织研发总纲.md`（当前 tip `bdb992f`）。本轮不再在旧框架上堆功能，而是按总纲做整体收敛：纯文字、单模型、单函数都可构成完整工作；组织规模不是绩效指标；暂停、改口影响后续真实动作；未知费用不当零；以实际成果验收。

### 10.1 里程碑提交
- `e7b447c` 里程碑 1：移除业务定额；单一工作语义同时驱动执行与 GenUI；思考策略可配置；长内容以产物引用保存。
- `f519c8f` 里程碑 2：D 权威闸门约束 E 派发（暂停/恢复/改口）；bwrap 失败后的有界 stderr 自修复；多复核工位按 (participant, reviewOf) 拆分；`task_passed` 与 `integrity_passed` 拆分。
- 里程碑 3（本节所在提交）：独立验收测试集、单任务对照脚本与结果、对照中暴露问题的修正、Round 5 报告。

### 10.2 对照总纲的收敛核对
| 收敛项 | 落地 | 证据 |
|---|---|---|
| 1. 移除强制工位/节点数/字数定额 | 已做 | `model_prompt.py` 去掉「3–6 单元」「300–800 字」「25–60 节点」「必须保留控件」；`structural_errors` 不再要求交付物；`independentReview` 只在模型显式要求时开启。`mode:"answer"` 纯文字回答展开为 1 个写入单元，单工位、无复核结构正常准入。`test_work_semantics.py` 覆盖。 |
| 2. 单一工作语义驱动执行与 GenUI | 部分达成 | 规划输出同时带 units/answer 与 ui 意图；界面意图通过同源校验时 `source: same_work_semantics`、额外调用 0。真模型主应用浏览器 E2E 实测：规划 2 次（第 1 次 JSON 语法错误）、GenUI 0 次额外调用。但模型 JSON 语法错误仍导致规划重试；修复后界面复用是在 run6 之后才修正的，未再做真模型复跑。 |
| 2b. 长内容不反复嵌入 | 部分达成 | 超过 1200 字符的内容落盘到 `.semantics/`，以产物引用保存；新增原文文件块语法，避免代码在 JSON 字符串中转义。但模型很少主动使用文件块，JSON 语法错误仍是主要重试来源。 |
| 2c. 不永久关闭思考 | 已做 | `thinkingPolicy: auto/enabled/disabled`，默认 auto。本轮线路显式配置 `thinkingStarvesOutput: true`（第四轮实测该中转线路思考 token 占满输出），因此实际仍关闭思考，并在 trace 与结果 JSON 中如实记录。 |
| 3. D 权威入口约束 E | 行为实证通过 | `authority.py` 在 advance 入口及每个单元派发前读取 D 侧 ChannelTasks 状态与 planRevision；读不到时失败关闭。`test_d_authority_constrains_e.py` 2/2：经真实 goal_web `/api/goal-control` 暂停后，E 进入 `paused_by_authority`，后续产物未生成；恢复后继续完成。改口用例直接写入 D 账本的 `revise_goal_plan`（HTTP revise 需要 Muse 规划器，未走 HTTP），E 记录 planRevision 2 并据此重生成待执行单元。 |
| 4a. 有界自修复 | 已实现，效果有限 | `repair.py`：最多 2 次，回传 exitCode/stdout/stderr，可修改本目标已产出的文件并备份旧版本，重新在 bwrap 验证。真模型对照中触发 5 次，仅 1 次修复成功（run6）。 |
| 4b. 多复核工位 | 已修 | `station_plan.py` 按 (participant, reviewOf) 拆分复核工位；`test_round5_repair_review.py` 覆盖。 |
| 4c. 拆分真实任务通过与现场完整性 | 已做 | verify()、API 视图与前端同时给出 `task_passed` 与 `integrity_passed`；视图的完整性改用与独立核验相同的 verify（按胶囊序号缓存），不再只看胶囊哈希是否存在。blocked 任务显示「真实任务未通过 · 现场完整性通过」。局限：`task_passed` 只检查内部完成与产物非空，不检查交付是否符合目标（run1B 回退产物不是 chain_tool.py，当时 `task_passed` 仍为 true）。 |
| 5. 同等预算单任务对照 | 已做，结论为未胜出 | 见 10.3。 |

### 10.3 单任务同等预算正面价值对照
任务：编写 JSONL 哈希链校验与修复工具 chain_tool.py（verify/repair，含边界与异常输入；目标原文要求「出错行及其后受影响的行都应报告」）。同一模型 deepseek-v4.1-flash-1214，同一中转线路，maxTokens=8192，同一思考设置。独立测试集 `scripts/stage-e-chain-acceptance.py`（12 用例）对两组一视同仁；「后续受影响行」要求单列为 goalDownstreamReporting。费用均为 unknown。完整数据见 `docs/stage-e/single-task-value-benchmark.json`。

| 运行 | 组 | 状态 | 调用 | 总 tokens | 墙钟 | 独立 12 用例 | 后续行要求 | 目标完全满足 | 内部 task_passed | integrity_passed |
|---|---|---|---|---|---|---|---|---|---|---|
| run1 | A 直接强单模型 | answered | 1 | 1,793 | 7.3 s | 12/12 | 通过 | 是 | true | — |
| run7 | A 直接强单模型 | answered | 1 | 2,002 | 8.3 s | 12/12 | 未通过（只报告第 2 行） | 否 | true | — |
| run1 | B Stage E | completed（回退 local_deterministic） | 5 | 42,090 | 79.4 s | 0/12（无 chain_tool.py） | 未通过 | 否 | true（口径缺陷） | true |
| run2 | B | blocked | 6 | 37,634 | 88.4 s | 12/12 | 未通过 | 否 | false | true |
| run3 | B | blocked | 6 | 26,388 | 73.7 s | 12/12 | 未通过 | 否 | false | true |
| run4 | B | completed | 4 | 18,320 | 35.9 s | 12/12 | 未通过 | 否 | false（未声明 produces，后已修正） | true |
| run5 | B | blocked | 6 | 37,018 | 81.8 s | 12/12 | 未通过 | 否 | false | true |
| run6 | B（加入文件块语法后） | completed | 3 | 10,350 | 35.7 s | 12/12 | 通过 | 是 | true | true |
| run7 | B（最终代码） | blocked | 4 | 10,043 | 44.5 s | 12/12 | 未通过 | 否 | false | true |

**客观结论：本轮没有证明收敛后的 Stage E 比直接使用强单模型更有价值。**
- 直接强单模型：2 次均 1 次调用、约 1.8k–2.0k tokens、约 8 秒；目标完全满足 1/2。
- Stage E：7 次中目标完全满足 1 次（run6，3 次调用、10,350 tokens、35.7 s，约为单模型 tokens 的 5 倍、耗时的 4–5 倍）。最终代码的 run7 被自身 bwrap 测试发现未报告后续受影响行，两次修复未解决，诚实 blocked。
- Stage E 的真实价值：bwrap 真实执行了模型自己写的测试，抓出了独立 12 用例看不出的目标缺口（后续受影响行），并在未解决时标为 blocked，而不是报完成。代价是 token 与耗时明显更高，自修复成功率低（5 次触发只成功 1 次）。
- 样本量小（A 2 次、B 7 次，且 B 中途有修正），只能说明当前状态，不能外推。

### 10.4 主应用真模型浏览器 E2E
第一次：规划来自 model，但界面意图在 Repeat 内写了 `artifacts[].path`、`decisions[].prompt`，被判 unknown_fact；随后 3 次 GenUI 调用均 JSON 语法错误，回退 local_deterministic，断言失败。修正为对同一 source 的 `source[].字段` 做无歧义归一化后，第二次通过（MAIN APP BROWSER E2E OK）：规划 model、界面 model（same_work_semantics，额外 GenUI 调用 0），审批后 completed，SIGTERM 杀掉 goal_web（PID 340251）后新进程（PID 341050）仅凭磁盘接手，现场一致；task_passed true、integrity_passed true；费用 unknown；/api/goal-control 200。该目标全部单元为进程内受限执行，没有 bwrap 单元。规划仍有 1 次 JSON 语法错误重试。

### 10.5 全量门禁
- `permanent_locks.py fast --base-ref 7709819`：106 文件，0 违规。`context_compiler.py check` 通过（105/200）。`gate-push-scan.py .` 0 命中。
- Rust release：stage-e-json 6、genkernel 8、runtime 14、core 207，全部通过。
- Python：stage_e 65/65（含 `test_d_authority_constrains_e` 2/2）、genorg 14/14、D `test_goal_web` 25/25。
- 前端：tsc --noEmit 通过，check:arch 通过，npm run build 与 genui vite build 通过，test-stage-e-genui.mjs 14/14，主应用浏览器 E2E（回退路径）OK。
- `verify_foundation.py` 退出码 1，唯一失败仍是 `test_unicode_version_drift_guard`（期望 Unicode 15.0.0，本机 15.1.0），与前几轮相同的本机环境差异。

## 架构反思与更优路径建议（Round 5）
1. **本轮未证明 Stage E 优于直接单模型。** 对这类单文件工程任务，直接单模型更快、更省。Stage E 应优先用于确实需要真实执行、审批、恢复的任务，简单任务应允许直接回答（已合法化）。
2. **JSON 语法错误是主要 token 浪费来源。** 模型把长代码和界面嵌进 JSON 字符串时经常转义出错，导致整轮重试。文件块语法已提供，但模型使用率低。更优做法可能是让结构与正文彻底分通道（例如结构与文件内容分开提交），而不是继续加长提示词。
3. **自修复缺少定位信息。** 失败多发生在模型自写测试的断言上，stdout 给出了失败断言，但修复常只改注释或原样返回。可在修复提示中只给失败断言与相关代码片段，并在修复无效时把「测试本身过严或理解偏差」作为候选原因反馈。
4. **task_passed 仍不等于目标符合。** 它检查内部完成和产物存在，不检查交付是否满足目标原文。下一步应由目标中的可检验验收条件参与 task_passed 判定。
5. **D/E 目标事实源仍是双轨。** 本轮以行为证明 D 侧暂停能拦住 E，但 D 目标仍存于 ChannelTasks 快照，E 另有投影；改口实证也未经过 HTTP revise。

## 11. Round 6：给智能以环境（状态原生闭环 · 冻结基准）

### 11.1 架构转向与 v1.1 四原则对齐
- **原生工具调用取代转义 JSON 任务图**：探针实测 `deepseek-v4.1-flash-1214` 原生支持 OpenAI `tools`/`tool_calls`，新增 `env_state.py` / `env_llm.py` / `env_tools.py` / `env_loop.py`，彻底消灭「长代码塞进 JSON 转义」的编排税；`executionMode="environment"` 为真模型默认入口（保留旧任务图测试兼容）。
- **状态原生 + 一次定义 + 候选提交门**：每个目标拥有隔离候选区 `candidate/`、版本号 `stateVersion` 与真实文件 `candidateDiff`；路径牢笼 + 无网 `bwrap` 沙箱（`run_sandbox` 全量日志落盘 `env-logs/`，实现控制与数据分离）；确定性提交门检验交付物与末次沙箱退出码，仅通过时从 `candidate/` 提升至 `files/work/<gid>/`，失败候选绝不污染已提交工作区。
- **不可绕过底线**：每次模型调用与写/沙箱动作前均过 D 权威闸门（`test_round6_environment.py` 3/3 实证：真实 `goal_web` `/api/goal-control` 暂停立即停在 `paused_by_authority`、`planRevision 1->2` 即时注入对话、跨进程冷接手零漂移零重放、费用记 `NULL/unknown`、额外 GenUI 调用恒为 0）。

### 11.2 冻结代码同等预算真模型对照（`c0d6d10`，费用均 `unknown`）
完整数据见 `docs/stage-e/round6-environment-benchmark.json`（`deepseek-v4.1-flash-1214`，`maxTokens=8192`，`thinking=disabled`，无中途改码）。

**Task 1（`chain_tool.py`，3A vs 3B）**
| 组/轮次 | 状态 | 调用 | 总 tokens | 耗时 | 独立 12 用例 | 后续行要求 | 完全满足 | `task_passed` | `integrity` | 额外 GenUI |
|---|---|---|---|---|---|---|---|---|---|---|
| A-1 / A-2 / A-3 | answered | 1 / 1 / 1 | 1,951 / 1,870 / 1,918 | 7.0–8.2 s | 12/12 ×3 | 0/3 | 0/3 | true ×3 | — | — |
| B-1 | completed | 6 | 50,210 | 48.0 s | 12/12 | 未通过 | 否 | true | true | 0 |
| B-2 | completed | 8 | 81,835 | 59.9 s | 12/12 | 通过 | **是** | true | true | 0 |
| B-3 | blocked（达 10 步上限） | 10 | 109,413 | 72.7 s | 12/12 | 通过（候选） | 否（未提交） | false | true | 0 |

**Task 2（本地 600 行跨文件账本精确对账 · 控制与数据分离，2A vs 2B）**
| 组/轮次 | 状态 | 调用 | 总 tokens | 耗时 | 命中字段 | 精确匹配真值 | `task_passed` | `integrity` | 额外 GenUI |
|---|---|---|---|---|---|---|---|---|---|
| A-1 / A-2（直读全量 600 行） | answered | 1 / 1 | 29,232 / 29,233 | 4.1–4.2 s | 4/7、3/7 | **0/2** | false ×2 | — | — |
| B-1（`candidate/` 本地脚本） | completed | 10 | 75,138 | 45.8 s | 6/7 | 否 | true | true | 0 |
| B-2（`candidate/` 本地脚本） | completed | 10 | 71,952 | 44.4 s | **7/7** | **是** | true | true | 0 |

### 11.3 客观结论、门禁与真实短板
- **客观结论**：在**本地批量数据与精确计算（Task 2）**上，环境优先首次证明了相对纯单模型的决定性价值（A 组 0/2，B 组在无网 `bwrap` 写本地脚本达到 **7/7 整数分精确匹配**）；在 **Task 1** 上消灭了 JSON 语法重试，3/3 产出 12/12 代码且 2/3 候选满足后续行要求（A 组 0/3），但仅 1/3 正式提交完全满足。
- **最大短板（多轮上下文累积税）**：模型在沙箱中反复零碎试探导致跑满 6–10 轮，累积 `promptTokens` 膨胀至 **50k–109k**（Task 1 为单模型的 26x–57x，Task 2 为 2.5x）；必须引入工具输出折叠/历史压缩与更早收敛机制。其次 `task_passed` 仍不等于外部语义真值（Task 1 B-1 与 Task 2 B-1 内部自测通过但外部校验有 1 项偏差）。
- **全量门禁与主应用 E2E**：`permanent_locks` 0 违规、`context_compiler` 105/200、`gate-push-scan` 0 命中；Rust release 全过（6/8/14/207）；Python 全过（`stage_e` 68/68、`genorg` 14/14、`test_goal_web` 25/25）；前端 `tsc`/`check:arch`/双构建/`test-stage-e-genui` 14/14 全过；主应用 Chrome E2E（回退与真模型 `environment` 模式 + SIGTERM 冷重启）均通过，额外 GenUI 调用为 0。

## 12. Stage E 收官验收与独立审查（Round 7）

### 12.1 版本与提交
- 基线：`f6aef53`（Round 6）。三路并行分支已合并：`stage-e/r7-efficiency`（`b6ee4e3`）、`stage-e/r7-acceptance`（`6a2db9c`）、`stage-e/r7-unified-base`（`93b06cc`）；三个临时 worktree 已移除并 prune。
- **冻结提交：`3e7889845669a03e1fa3ce5d459f027029dc4725`**（`stage-e(r7-freeze): integrate efficiency, tri-state acceptance, and unified D/E authority/receipts`），已推送 `origin/stage-e/generative-workspace`。
- 冻结后的基准期间产品代码零改动；基准脚本 `scripts/stage-e-round7-closure-benchmark.py` 在冻结后新增，只是测量工具，不属于被测产品代码。
- 受保护分支未动：`main` `7262b00`、`task/d3-muse-validation` `7709819`、`docs/genorg-product-spec` `bdb992f`；无强推。API key 未进入任何文件或提交。

### 12.2 三路集成
- 新增 `env_gate.py`（统一授权/回执 + 宿主验收执行 + 三态评估）与 `env_commit.py`（提交门 + finish 时验收 + 终止门），`env_loop.py` 保持 327 行。
- 统一底座：每次模型调用、文件写入、沙箱运行、候选提交之前生成确定性 `invocationId` 并 `authorize_invocation`；`paused_by_authority` 立即停、`revoked_by_authority` 终态停并禁止提交、`revised` 采纳新版本并把 `revisedInstruction` 注入下一步状态增量上下文；每次模型调用后以同一 `invocationId` 写 D `genai_spans`，费用未知为 SQL NULL。绑定 D 目标时以绑定时刻的 planRevision 为已知版本，因此绑定后的改口才会判为 revised。
- 真实验收：`POST /api/stage-e/goals` 接受 `acceptanceRequirements` 与 `acceptanceFiles`；要求 = 显式宿主要求 + `extract_goal_requirements`。宿主检查命令由宿主在真实 bwrap 中执行；模型沙箱回执上的 `covers` 自贴标签一律剥除；宿主检查的结论只取宿主自己那次运行。finish 时 failed 且仍有步数/修复额度且未触发止损 → 把逐项失败证据回喂模型做有界修复；否则止损并保留候选与证据，`blocked`。unknown → `needs_reconcile`，绝不 completed。
- 视图/前端：`views.py` 与 `WorkbenchApp.tsx` 展示 `acceptanceStatus`、逐项 `acceptanceRequirements`、`authorityStatus`、`invocationReceiptCount`、回执一致性与 `historyMode`。
- 集成测试 `backend/stage_e/test_r7_closure_integration.py`：直接作答 + 状态增量 + 回执一致；失败验收 → 有界修复 → 通过并提交；模型自写脚本不能绕过失败的宿主检查，重复失败签名触发止损；unknown 不完成；真实 goal_web 上 D 撤销终态且不再调用模型、D 暂停阻止写入、恢复后完成且回执一致。

### 12.3 冻结版本同等预算 / 同模型 / 同等工具对照
模型 `deepseek-v4.1-flash-1214`，`https://api.openai-next.com`，`maxTokens=8192`，thinking=disabled，费用 unknown。A2 与 B 每次运行最多 10 次模型调用。完整数据（含失败证据）见 `docs/stage-e/round7-closure-benchmark.json`。

| 任务 | 组 | 次数 | 独立基准通过 | 三态验收 | task_passed | integrity_passed | 调用 | 总 tokens | 耗时 | 人工介入 | 回执一致 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 简单直答 | A1 | 1 | 通过 | — | true | — | 1 | 145 | 4.4 s | 0 | — |
| 简单直答 | A1 | 2 | 通过 | — | true | — | 1 | 145 | 3.4 s | 0 | — |
| 简单直答 | A2 | 1 | 通过 | — | true | — | 1 | 1,434 | 4.3 s | 0 | — |
| 简单直答 | A2 | 2 | 通过 | — | true | — | 1 | 1,436 | 4.1 s | 0 | — |
| 简单直答 | B | 1 | 通过 | passed | true | true | 1 | 1,652 | 3.2 s | 0 | 是（1/1） |
| 简单直答 | B | 2 | 通过 | passed | true | true | 1 | 1,663 | 4.1 s | 0 | 是（1/1） |
| chain_tool | A1 | 1 | 未通过（12/12，后续行要求未过） | — | false | — | 1 | 1,780 | 7.6 s | 0 | — |
| chain_tool | A1 | 2 | 通过（12/12 + 后续行） | — | true | — | 1 | 2,003 | 8.3 s | 0 | — |
| chain_tool | A2 | 1 | 通过（候选区，未调用 finish，用满 10 次） | — | true | — | 10 | 71,343 | 49.3 s | 0 | — |
| chain_tool | A2 | 2 | 通过（候选区，未调用 finish，用满 10 次） | — | true | — | 10 | 75,988 | 54.3 s | 0 | — |
| chain_tool | B | 1 | 未通过（12/12，后续行要求未过） | failed | false | true | 10 | 34,585 | 38.2 s | 0 | 是（10/10） |
| chain_tool | B | 2 | 未通过（12/12，后续行要求未过） | failed | false | true | 10 | 35,441 | 47.3 s | 0 | 是（10/10） |
| 600 行账本 | A1 | 1 | 未通过（3/7 字段） | — | false | — | 1 | 29,232 | 4.6 s | 0 | — |
| 600 行账本 | A1 | 2 | 未通过（3/7 字段） | — | false | — | 1 | 29,233 | 4.8 s | 0 | — |
| 600 行账本 | A2 | 1 | 未通过（未产出 reconciliation_report.json） | — | false | — | 10 | 60,533 | 39.4 s | 0 | — |
| 600 行账本 | A2 | 2 | 未通过（未产出 reconciliation_report.json） | — | false | — | 10 | 85,394 | 79.3 s | 0 | — |
| 600 行账本 | B | 1 | 未通过（6/7，account_balances_cents 错） | failed | false | true | 10 | 38,926 | 39.1 s | 0 | 是（10/10） |
| 600 行账本 | B | 2 | 未通过（6/7，account_balances_cents 错，与第 1 次相同） | failed | false | true | 10 | 37,694 | 41.1 s | 0 | 是（10/10） |

汇总（独立基准通过次数）：简单直答 A1 2/2、A2 2/2、B 2/2；chain_tool A1 1/2、A2 2/2、B 0/2；账本 A1 0/2、A2 0/2、B 0/2。额外 GenUI 调用全部为 0。

**token 对比 Round 6**：Round 6 环境模式 B 组 chain_tool 为 50,210 / 81,835 / 109,413，账本为 75,138 / 71,952。Round 7 B 组 chain_tool 34,585 / 35,441（约降 30%–68%），账本 38,926 / 37,694（约降 46%–50%）。状态增量相对「朴素全量历史重放」估算节省提示字符约 76%–79%（chain 244,629/308,860、214,643/273,773；账本 221,244/288,932、205,612/268,033）。相对同等工具的 A2，B 的 token 约少一半（chain 约 35k 对 71k–76k）。但 B 仍约为直接单模型 A1 的 17–19 倍（chain）。简单任务 B 为 1 次调用，但 1,652 tokens，高于 A1 的 145（工具定义本身占用）。

### 12.4 保留的真实失败证据与原因
1. **B 组 chain_tool 与账本 4 次全部用满 10 次调用、从未调用 finish**，终止门记录 `max_steps_reached:10, model_did_not_call_finish`。因为模型没有 finish，**有界修复回喂从未触发**（`acceptanceAttempts` 只有终止时的一次 failed，`stopLoss` 为空）：验收失败证据没有机会回到模型。这是集成层的真实缺口：步数耗尽前应在接近上限时执行宿主验收并把证据回喂。
2. chain_tool：B 两次 12/12 通过，但「出错行及其后受影响的行都应报告」未满足；宿主下游检查如实判 failed，因此 `blocked`、`task_passed=false`。A2 两次候选满足该要求，A1 一次满足。
3. 账本：B 两次 6/7，`account_balances_cents` 错误（如 ACC-01 期望 -4356，得到 -21411）；A1 3/7；A2 未产出报告。Round 6 B 组曾 1/2 精确命中，本轮 0/2，样本小，不能说明退步或进步，但说明没有稳定优势。
4. 宿主检查把失败的下游检查通过 `covers` 传播到所有抽取的行为要求，逐项证据因此不够精确（多项显示同一 run 失败）；结论方向正确，但诊断粒度有待改进。
5. 宿主检查的失败输出 stderr 为空，回喂给模型的证据只有 exit code（本轮因未 finish 实际也未回喂）。

### 12.5 回执一致性
B 组 6 次运行 `verify_receipt_consistency` 全部 ok：简单任务各 1/1，chain 与账本各 10/10；B 绑定真实 D 权威目标，`authorityStatus=active`。费用均为 unknown / SQL NULL。

### 12.6 全量门禁
| 门禁 | 结果 |
|---|---|
| `permanent_locks.py fast --base-ref 7709819` | 125 文件，0 违规 |
| `context_compiler.py check` | 通过（105/200） |
| `gate-push-scan.py .` | 0 命中 |
| Rust release | stage-e-json 6、genkernel 8、runtime 14、core 207，全过 |
| Python `stage_e` | 101/101（含 R7 三路测试与收官集成测试） |
| Python `genorg` | 14/14 |
| D `test_goal_web` | 25/25 |
| 前端 | `tsc --noEmit`、`check:arch`、`npm run build`、genui vite build、`test-stage-e-genui.mjs` 14/14 全过 |
| 真模型主应用 Chrome E2E + SIGTERM 冷重启 | 通过；重启后页面显示「真实验收通过 · 统一调用回执 1 条（与 D 账本一致）· 上下文模式 state_delta」及逐项要求 `answer:non_empty passed`；额外 GenUI 调用 0；独立核验 PASS |
| `verify_foundation.py` | 退出码 1，唯一失败仍是本机既有 `test_unicode_version_drift_guard`（期望 Unicode 15.0.0，本机 15.1.0），与基线一致 |

### 12.7 收官结论：**Stage E 不宣告收官**
- 统一 D/E 授权与回执：通过（暂停、撤销、改口约束在集成测试中实证；基准 B 组回执全部一致）。
- 真实验收：部分通过。未满足目标的候选从未被标为完成，unknown 不完成，失败证据保留；但真实运行中模型未 finish 时验收反馈与有界修复没有生效，止损只在反复 finish 失败时才起作用。
- 效率：token 比 Round 6 明显下降，比同等工具 A2 少约一半，但 chain_tool 仍约为直接单模型的 17–19 倍。
- 实际成果：冻结版本 B 在 chain_tool 0/2、账本 0/2，没有超过 A1（chain 1/2、账本 0/2）或同等工具 A2（chain 2/2、账本 0/2）。
- 回归：全部通过（仅本机既有 Unicode 差异）。

因此收官标准未达标。后续若继续，应先解决「未 finish 即耗尽步数时的验收回喂与有界修复」，再在冻结版本上重做同等对照；不应以本轮结果宣告收官。


## 13. 第八轮收官攻坚与最终验收结论（Round 8）

### 13.1 版本与提交
- 基线：`b074aa4`（Round 7 收官报告）。
- **冻结提交：`ed69dff94c00c2e61ad5194e81f2e249d6d001be`**（`stage-e(r8-freeze): readiness-triggered continuous acceptance with surgical per-item failure feedback`），已推送 `origin/stage-e/generative-workspace`。
- 冻结后产品代码（`backend/`）零改动；仅新增测量脚本 `scripts/stage-e-round8-closure-benchmark.py`（由 Round 7 脚本改输出路径并补充验收轨迹字段）与本报告、基准数据。基准 JSON 中 `frozenCommit` 记录为 `ed69dff`，`worktreeDirtyAtStart` 仅因当时尚未提交的基准脚本本身。
- 前端 `src/` 未改；受保护分支未动：`main` `7262b00`、`task/d3-muse-validation` `7709819`、`docs/genorg-product-spec` `bdb992f`；无强推；API key 未进入任何文件或提交；费用均为 `unknown`。

### 13.2 本轮改动
- 新增 `backend/stage_e/env_continuous.py`（171 行）：
  - `candidate_ready_for_acceptance`：领域无关就绪判定——目标原文点名的每个交付文件在 `candidate/` 中存在且非空，且候选区内容哈希（排除内部日志与宿主检查目录）相对上次验收已变化；相同状态绝不重复检查。不含任何固定步号。
  - `check_after_turn`：某轮未调用 finish 且候选就绪时，立即在真实 bwrap 中运行目标绑定三态验收（每个宿主检查先过 D 权威授权）。通过 → 把通过状态钉入下一步紧凑上下文；失败 → 记入有界修复历史，触发止损（同一失败签名连续重复或修复次数达上限）或已无剩余调用时立即 `blocked` 并保留候选与全部证据，否则把逐项精确失败证据（通过项列表、未通过项 id/状态、宿主检查 stdout/stderr 摘录与日志引用）及剩余调用/修复额度回喂下一步。unknown 只提示“未知不等于通过”，不放宽标准。
  - `reverify_before_commit`：提交前若候选内容与最后一次验收时不同，强制重新验收最终版本，过期的通过结论不能提交。
- `env_loop.py`：每轮工具执行后调用就绪检查；止损时以 `acceptance_stop_loss` 结束并进入终止门。
- `env_context.py`：最近一次自动验收结论钉在工作状态摘要中，失败证据在修复前不会被旧步骤日志折叠掉。
- `env_commit.py`：终止门在提交前执行最终版本复验；模型用满步数且未 finish 时仍运行最终验收；只有最终候选状态本身通过验收且提交获授权才 `completed`。
- `acceptance.py` 逐项 `covers` 归属修正：宿主检查只把结论归属到自己的要求 id；通过的宿主检查可以满足其显式 `covers` 的抽取要求；失败的宿主检查不再把“未通过”扩散给其它要求（其它要求保留各自独立核验的状态）。失败的宿主检查仍使总体 `failed`，标准未降低。失败证据现在包含 stdout 摘录（Round 7 宿主检查 stderr 为空，只剩 exit code）与日志引用。
- 新增 `backend/stage_e/test_r8_continuous_acceptance.py`（11 项）：就绪判定、交付物出现的那一轮即触发中途验收（第 2 轮，非固定步号）并回喂精确失败输出、内容不变不重复验收、失败证据钉住、修复后最终版本复验并提交、通过后改坏再 finish 不能提交、提交前复验函数、covers 归属、相同失败签名止损并保留证据、步数耗尽仍最终验收、D 暂停后恢复完成、D 撤销终态。

### 13.3 冻结版本同等预算 / 同模型 / 同等获准工具对照
模型 `deepseek-v4.1-flash-1214`，`https://api.openai-next.com`，`maxTokens=8192`，thinking=disabled，费用 unknown；A2 与 B 每次运行最多 10 次模型调用；3 任务 × 3 组 × 2 次 = 18 次。完整数据（含失败证据与验收轨迹）见 `docs/stage-e/round8-closure-benchmark.json`。

| 任务 | 组 | 次数 | 独立基准通过 | 三态验收 | task_passed | integrity_passed | 调用 | 总 tokens | 耗时 | 人工介入 | 回执一致 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 简单直答 | A1 | 1 | 通过 | — | true | — | 1 | 138 | 3.2 s | 0 | — |
| 简单直答 | A1 | 2 | 通过 | — | true | — | 1 | 145 | 3.0 s | 0 | — |
| 简单直答 | A2 | 1 | 通过 | — | true | — | 1 | 1,435 | 4.1 s | 0 | — |
| 简单直答 | A2 | 2 | 通过 | — | true | — | 1 | 1,374 | 3.4 s | 0 | — |
| 简单直答 | B | 1 | 通过 | passed | true | true | 1 | 1,654 | 3.6 s | 0 | 是 |
| 简单直答 | B | 2 | 通过 | passed | true | true | 1 | 1,606 | 4.4 s | 0 | 是 |
| chain_tool | A1 | 1 | 未通过（12/12，后续行要求未过） | — | false | — | 1 | 1,886 | 7.3 s | 0 | — |
| chain_tool | A1 | 2 | 未通过（12/12，后续行要求未过） | — | false | — | 1 | 2,049 | 8.5 s | 0 | — |
| chain_tool | A2 | 1 | 通过（候选区，未 finish，用满 10 次） | — | true | — | 10 | 99,293 | 73.5 s | 0 | — |
| chain_tool | A2 | 2 | 未通过（6/12） | — | false | — | 10 | 78,516 | 49.2 s | 0 | — |
| chain_tool | B | 1 | 通过（12/12 + 后续行） | passed | true | true | 9 | 31,207 | 33.5 s | 0 | 是 |
| chain_tool | B | 2 | 通过（12/12 + 后续行） | passed | true | true | 10 | 34,658 | 37.5 s | 0 | 是 |
| 600 行账本 | A1 | 1 | 未通过（3/7 字段） | — | false | — | 1 | 29,233 | 4.1 s | 0 | — |
| 600 行账本 | A1 | 2 | 未通过（3/7 字段） | — | false | — | 1 | 29,231 | 4.2 s | 0 | — |
| 600 行账本 | A2 | 1 | 未通过（未产出报告） | — | false | — | 10 | 52,630 | 38.5 s | 0 | — |
| 600 行账本 | A2 | 2 | 未通过（未产出报告） | — | false | — | 10 | 51,211 | 51.9 s | 0 | — |
| 600 行账本 | B | 1 | 未通过（6/7，account_balances_cents 错） | failed | false | true | 10 | 37,164 | 38.2 s | 0 | 是 |
| 600 行账本 | B | 2 | 通过（7/7） | passed | true | true | 8 | 28,220 | 33.6 s | 0 | 是 |

汇总（独立基准通过）：简单直答 A1 2/2、A2 2/2、B 2/2；chain_tool A1 0/2、A2 1/2、**B 2/2**；账本 A1 0/2、A2 0/2、**B 1/2**。B 组 6 次运行的系统判定与独立基准 6/6 一致；额外 GenUI 调用 0；人工介入 0。

**与前两轮对比（B 组）**：
| 任务 | Round 6 B 通过 | Round 7 B 通过 | Round 8 B 通过 | Round 7 B tokens | Round 8 B tokens |
|---|---|---|---|---|---|
| chain_tool | 2/3（含 1 次被安全阀拦截） | 0/2 | 2/2 | 34,585 / 35,441 | 31,207 / 34,658 |
| 账本 | 1/2 | 0/2 | 1/2 | 38,926 / 37,694 | 37,164 / 28,220 |

Round 6 数字口径不同（chain 为“完全满足目标”），仅作参考。

### 13.4 贯穿式验收与修复回路的真实证据
1. chain_tool 两次：第 1 轮写出 `chain_tool.py` 后立即触发就绪验收，且一次通过（含后续行要求）。通过状态被钉入后续上下文，模型仍继续读文件自查，分别在第 9、10 轮调用 finish；finish 时再次验收通过后提交。
2. 账本第 2 次：第 4 轮报告文件出现后触发就绪验收并通过，第 8 轮 finish，复验通过并提交，7/7。
3. 账本第 1 次（失败，证据保留）：第 4 轮报告出现后触发就绪验收，`failed`，证据精确到 `host-ledger-ground-truth` 失败、stdout `LEDGER FAIL mismatched= ['account_balances_cents'] extra= []` 及日志引用；其它要求（交付文件存在、顶层键）保持各自的 passed，未被误标。反馈已回喂（`acceptanceRepairs=1`）。但此后模型第 5–10 轮只读文件、运行自己的脚本，**没有再修改报告**，因此内容哈希未变、没有再次触发验收；模型也始终没有调用 finish。第 10 轮用满后终止门最终验收仍为 failed（同一失败签名），`blocked`，`task_passed=false`、`integrity_passed=true`。即：验收与精确反馈已经贯穿过程，但模型拿到“哪个字段错了”之后没有据此修正，纠错预算未被有效使用。
4. 系统没有把任何未满足目标的候选标为完成。

### 13.5 恢复与授权控制
- 真实跨进程 SIGTERM 冷重启（协议桩，环境模式 + 宿主验收）：goal_web PID A 在第 1 轮写出 `answer.txt` 并完成就绪验收（passed）之后、第 2 次模型调用进行中被 SIGTERM 终止（退出码 -15）；新进程 PID B 仅凭磁盘接手，现场保留 `running`、已记录 1 次调用与通过的就绪验收结论；调用 `resume` 后继续，finish 复验通过并提交 `completed`，提交文件存在，回执一致性 ok，模型调用共 2 次，无重复执行第 1 轮。
- 既有 `test_cold_restart` 与 `test_d_authority_constrains_e` 通过；R8 测试与 R7 集成测试覆盖 D 暂停（写入被拦、恢复后完成）、撤销（终态、不再调用模型、禁止提交）、改口（planRevision=2 注入下一步上下文）。
- 说明：恢复测试使用协议桩而非真模型；未改前端，未重跑浏览器 E2E（用户指示前端不管）。

### 13.6 全量门禁
| 门禁 | 结果 |
|---|---|
| `permanent_locks.py fast --base-ref 7709819` | 128 文件，0 违规 |
| `context_compiler.py check` | 通过（105/200） |
| `gate-push-scan.py .` | 0 命中 |
| Rust release | stage-e-json 6、genkernel 8、runtime 14、core 207，全过 |
| Python `stage_e` | 112/112（含 R8 新增 11 项） |
| Python `genorg` | 14/14 |
| D `test_goal_web` | 25/25 |
| `test_cold_restart` + `test_d_authority_constrains_e` | 3/3 |
| 前端 | 未运行（前端不管，本轮未改 `src/`） |
| `verify_foundation.py` | 退出码 1，仍是本机既有 `test_unicode_version_drift_guard`（Unicode 15.0.0 vs 15.1.0），与基线一致 |

### 13.7 最终结论：**Stage E 不宣告收官**
- 实际交付质量：明显进步。冻结版本 B 在 chain_tool 2/2，超过 A1 0/2 与同等工具 A2 1/2；账本 1/2，高于 A1 0/2、A2 0/2；简单直答 2/2。但账本仍不稳定（1/2）。
- 验收准确性：通过。6/6 与独立基准一致，逐项归属已修正，未满足目标的候选未被标完成，失败证据保留。
- 贯穿式验收：机制已落地并在真实运行中触发（交付物出现当轮即检查、失败证据精确回喂、提交前复验）。但唯一一次中途失败后，模型没有修改交付物，修复回路没有产生修正，说明“反馈到修正”这一环仍不可靠。
- 效率：B 比同等工具 A2 省一半以上 token，但 chain_tool 仍约为直接单模型 A1 的 15–18 倍（且通过后仍多轮只读自查）；账本成功那次 28,220，与 A1 约 29,232 相当。
- 恢复与授权/回执：通过（协议桩跨进程 SIGTERM 恢复、D 暂停/撤销/改口、回执一致）。
- 样本仍很小（每组 2 次）。

因此交付质量与效率尚未稳定达到收官标准，**不宣告 E 阶段完成**。剩余关键缺口：模型收到精确失败证据后不修改交付物、且不调用 finish 直至耗尽预算；以及通过后多余的自查轮次带来的 token 消耗。

## 14. 第九轮最终收官验收（Round 9）

基线 `f1555b8`；冻结代码 `9f50167`（`stage-e(r9-freeze): effective post-pass convergence and no-progress failure repair stop-loss`）。前端 `src/` 未改；`main` `7262b00`、`task/d3-muse-validation` `7709819`、`docs/genorg-product-spec` `bdb992f` 未动；无强推。

### 14.1 两项通用修复
- **有效收敛**：新增 `backend/stage_e/env_progress.py`。最近一次验收 `passed` 且候选哈希等于已验收哈希时，通过横幅明确告知“除非确要改进交付物，请立即 finish”；允许至多一次只读复核轮；同一已验证哈希上第二次不改动轮次触发收敛：对最终版本强制复验（trigger `convergence_final_recheck`）→ `final_gate` 的 D/统一提交授权门 → 确定性提交门，记录 `converged_after_verified_pass`。通过后修改文件则计数清零并照常重新验收。
- **有效纠错**：验收 `failed` 后，一轮未改动任何成果或重复相同工具调用时，第一次注入领域无关的策略调整提示（列出未通过项）；连续 2 次无改动轮，或同一工具+参数在失败后累计出现 3 次，则提前诚实止损：`blocked`，`stop_loss_reason=no_progress_after_failure_feedback`，保留候选文件与 `acceptance-evidence.json`。
- 无固定步号、未降低验收标准、无任务特判。新增 `test_r9_convergence_repair.py`：通过后一次复核后收敛且仍走提交授权；模型自行 finish 不标收敛；通过后修改重置并复验；失败后提示一次且真实修改可恢复通过；持续只读提前止损并保留证据；相同调用重复 3 次止损；收敛前 D 撤销/暂停阻止提交，恢复后可完成。

### 14.2 冻结后 4 题同等能力对照（`docs/stage-e/round9-final-benchmark.json`，24 次）
同模型 `deepseek-v4.1-flash-1214`、同线路、`maxTokens=8192`、thinking=disabled、A2/B 每次最多 10 次模型调用、费用 unknown。第 4 题为全新未调优的“服务发布与依赖上线审计”（`services.json` 45 个服务 + `release_plan.jsonl` 200 条事件，交付 `release_audit.json` 10 个顶层键，宿主独立参考实现逐项精确比对）。A2 在 6 次复杂任务中均未调用 finish 而耗尽 10 次调用，按其候选文件的独立基准评分。

| 任务 | 组 | 合格交付 | 总 tokens | 每份合格成果 tokens | 平均耗时 | 人工介入 |
|---|---|---|---|---|---|---|
| 简单直答 | A1 | 2/2 | 296 | 148 | 3.6 s | 0 |
| 简单直答 | A2 | 2/2 | 2,783 | 1,392 | 4.1 s | 0 |
| 简单直答 | B | 2/2 | 3,124 | 1,562 | 3.5 s | 0 |
| chain_tool | A1 | 2/2 | 3,830 | 1,915 | 7.3 s | 0 |
| chain_tool | A2 | 2/2 | 212,368 | 106,184 | 69.9 s | 0 |
| chain_tool | B | 1/2 | 15,744 | 15,744 | 14.9 s | 0 |
| 600 行账本 | A1 | 0/2（3/7） | 58,516 | ∞ | 4.0 s | 0 |
| 600 行账本 | A2 | 0/2（未交报告） | 110,958 | ∞ | 37.5 s | 0 |
| 600 行账本 | B | 0/2（均 6/7，余额字段错） | 33,105 | ∞ | 19.6 s | 0 |
| 新题·发布审计 | A1 | 0/2（2/10） | 34,890 | ∞ | 25.4 s | 0 |
| 新题·发布审计 | A2 | 2/2 | 206,860 | 103,430 | 43.0 s | 0 |
| 新题·发布审计 | B | 2/2 | 46,401 | 23,200 | 26.6 s | 0 |
| 三道复杂题合计 | A1 | 2/6 | 97,236 | 48,618 | 12.2 s | 0 |
| 三道复杂题合计 | A2 | 4/6 | 530,186 | 132,546 | 50.1 s | 0 |
| 三道复杂题合计 | B | 3/6 | 95,250 | 31,750 | 20.4 s | 0 |

- B 的 `task_passed` 与独立基准 8/8 一致；`integrity_passed` 8/8；D `genai_spans` 回执一致 8/8；额外 GenUI 调用 0。
- 通过后收敛在真实运行中未被触发（`convergedAfterVerifiedPass` 0/8）：chain 第 2 次与发布审计两次均在通过后由模型自行 finish（发布审计第 1 次通过后有 1 次复核轮，随后 finish）。
- 失败后无进展止损触发 3 次：chain 第 1 次（12/12 通过但漏掉“后续受影响行”，失败后两轮只读）、账本两次（均 6/7，`account_balances_cents` 错；失败后模型继续读文件/跑脚本但未改报告）。三次都在提示一次后止损，没有一次在提示后真正修改交付物。止损节省了预算（3–6 次调用即结束），但没有带来修复。

### 14.3 后端回归
- `permanent_locks.py fast --base-ref 7709819`：ok，131 个文件，0 违规；`context_compiler.py check`：105/200 通过；`gate-push-scan.py .`：0 命中。
- Rust release：stage-e-json 6、genkernel 8、runtime 14、core 207，全部通过。
- Python：stage_e 136/136（含第九轮新测试、`test_cold_restart`、`test_d_authority_constrains_e`）、genorg 14/14、D `test_goal_web` 25/25。
- 未通过/未验证：`verify_foundation.py` 仍因本机既有 `test_unicode_version_drift_guard`（Unicode 版本差异）失败，与基线一致；前端 `src/` 按用户要求未改、未做浏览器 E2E；每组仅 2 次样本。

### 14.4 结论
**不宣告 E 阶段完成，不冻结 E 后端候选，不写最终交接报告。** 理由：三道复杂题合格交付 B 为 3/6，低于同工具基线 A2 的 4/6（chain_tool 上 A1 直接单模型 2/2、A2 2/2，B 仅 1/2）；账本题三组均 0/2。B 在每份合格成果 tokens（复杂题 31,750 对 A2 132,546）和耗时上明显更省，且诚实度、回执、授权完整性全部通过，但交付质量未稳定超过基线。按用户要求不再无限迭代，到此停止。

观察到的机制问题（供后续决策参考，本轮未修改）：失败后“无改动”判定把诊断性的只读/脚本运行也算作无进展，两次无改动即止损，可能在模型仍在定位原因时提前截断；而第八轮的问题是模型收到失败证据后不修改。两者说明瓶颈在模型依据失败证据采取修复行动的能力，而非编排层的提示或止损时机。
