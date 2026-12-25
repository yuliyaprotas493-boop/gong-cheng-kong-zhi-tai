# Stage F 交接与状态（stage-f/real-project）

> **状态事实：E 阶段尚未正式验收通过（Stage E has NOT formally passed acceptance）。**
> 第九轮的诚实结论是不宣布 E 阶段收官。Stage F 不改变这一事实，也不以施工进度冒充完成。
> **Stage F 真实项目 dogfooding 未交付性能改进**：真实模型完成了调查并写出成果文件，但没有修改任何后端代码。
> 因此 Stage F 目前只是“可实测的候选”，不是完成。

## 1. 基线谱系
| 分支/提交 | 状态 |
|---|---|
| `main` `7262b00` | 未动 |
| `task/d3-muse-validation` `7709819` | 未动（永久锁基线） |
| `docs/genorg-product-spec` `bdb992f` | 未动（产品总纲 v1.1） |
| `ed69dff` | 第八轮冻结版，Stage F 保守基线 |
| `85e3e05` | 第九轮，仅保留其报告/基准/脚本作为对照：`docs/stage-e/round9-final-benchmark.json`、`docs/stage-e/integration-report.md` 第 14 节、`scripts/stage-e-round9-*.py`。**没有**引入第九轮 `env_progress.py` 的“两轮未改文件即停止”机制 |
| `5757405` | Stage F 里程碑 1（含被纠正的硬编码阶段设计） |
| `8319855` | 架构修正：动态检查点图 |

前端 `src/` 由 Antigravity 独立负责，本分支 `git diff ed69dff -- src/` 为空。未部署生产，未强推。

## 2. 产品总纲 v1.1 对齐
- **状态原生**：候选工作区带 stateVersion；阶段检查点图、证据摘录、恢复指针都持久化在目标目录。
- **控制与数据分离**：大文件与测量留在 bwrap 本地，模型按切片/日志引用读取；SSE `delta` 只携带变化域。
- **一次定义共同使用**：受控工具由宿主定义一次，`checkpoint_phase` 只在启用动态检查点的长目标上提供。
- **候选状态经验证后提交**：确定性提交门与三态验收（passed/failed/unknown）保持不变；unknown 不等于通过。

## 3. 架构修正（针对 5757405）
5757405 的 `phase_state.py` 内置了固定四阶段流水线 `investigate -> implement -> verify -> handoff`，把动态组织退回固定流程。8319855 起：
- 删除全部硬编码阶段名、固定顺序与线性转换；宿主初始检查点图为空。
- 阶段/分支、依赖（分支或并行）、激活、记录、重新打开（reopen）由模型通过 `checkpoint_phase` 自主声明。宿主只存储、校验结构完整性（依赖必须已声明、id 合法）、记录证据引用的真实存在性/sha256/字节数/时间，并原子落盘与恢复。
- **证据文件存在 ≠ 验收/验证通过**：节点与成果分别保存 `recordStatus`（declared/active/recorded/reopened）与 `verification.status`（unverified/verified/failed/unknown）。模型记录后只能是 recorded + unverified；verified/failed 只由宿主根据真实验收写入，且仅 `file_exists` 类检查通过不算验证。
- 测试覆盖：自定义阶段名、分支/并行依赖、重新打开、文件存在不等于验证、跨进程接手。

## 4. 已落地的能力
1. **长目标与多成果、跨会话接力**：`backend/stage_e/phase_state.py` 动态检查点图 + 恢复指针 + 会话记录；`GET /api/stage-e/workspaces/<id>/phases`。
2. **证据感知进展与动态工位**：`backend/stage_e/evidence_progress.py`。读取新文件/切片、新诊断命令、新失败、修改交付物都算进展；只有同一工具+参数+输出连续重复 ≥3 次才止损。默认单强模型，`spawn_helper` 仅由模型按需调用。长目标另保留有界调查摘录（`evidence-excerpts.json`，最多 6 条/约 7000 字符），缓解旧读取内容不在上下文中导致的重复调查。
3. **前端无关接口契约**：`docs/stage-f/api-contract.md`；决定的 `recommendation`/`reason`/`consequence` 只透传不编造；SSE `change` 事件附加 `delta{goalId,stateVersion,changedDomains}`，保持向后兼容。
4. **测量脚本**：`scripts/stage-f-backend-perf-measure.py`；dogfooding 驱动：`scripts/stage-f-real-project-run.py`。

## 5. 真实项目 dogfooding 结果
真实后端热点（基线实测，`snapshot_loop.py --once` 稳态每轮）：
- 重复进程启动：每轮直接派生 **13** 个子进程（其中 `publish_web.py` 7 次），后代派生共 **19** 次；`context_guard.opencode_models()` 在 opencode 不可用时每轮重复失败探测 **1** 次。
- 常驻扫描：每轮 open 审计事件 **521** 次、listdir **74** 次。
- 日志开销：`context-log.jsonl` 每轮新增 **1** 行 / **124** 字节重复失败事件，无上限、无轮转。
- 单轮耗时约 4.9–5.2 s，子进程峰值 RSS 约 186 MB。

| 运行 | 版本 | 结果 | 步数 | 模型调用 | tokens | 成果文件 | 后端代码修改 | 回执一致性 |
|---|---|---|---|---|---|---|---|---|
| run1 | 5757405 硬编码阶段 | 第 21 步人工中止（落实架构修正），期间反复重读相同文件 | 21 | 21 | 195,206 | 0 | 0 | ok 21/21 |
| run2 | 8319855 | blocked：驱动进程未持有 D 权威夹具，`authority_unreadable`（驱动缺陷） | 1 | 1 | 3,815 | 0 | 0 | ok |
| run3 | 8319855 | blocked：30 步耗尽，反复调查 | 30 | 30 | 218,237 | 0 | 0 | ok 30/30 |
| run4 | + 调查摘录保留 | blocked：30 步耗尽，最后一步写出 audit-report.md | 30 | 30 | 247,989 | 1 | 0 | ok 30/30 |
| run5 | + 48 步预算 | blocked：48 步耗尽，最后一步写出三份成果文件 | 48 | 48 | 416,069 | 3 | 0 | ok 48/48 |

- 跨进程恢复：run3/run4/run5 中进程 A 在模型记录 `baseline-measure` 检查点后干净暂停并退出；进程 B 是全新 OS 进程，只凭磁盘状态接手。run5 接手时恢复指针 step=5，`recordedNodesAtResume=[baseline-measure]`，接手后没有重放已记录节点。
- 人工介入：0（run1 的中止是架构修正决定，已单独标注）。费用：unknown。
- 交付质量：run5 的 `audit-report.md` 给出了与独立测量一致的基线数字，但部分根因归因不准确（例如把 opencode 探测归因到 `seat_usage_latest`）；`patch-summary.md` 如实写明“未对后端代码做出任何修改”；`verification-evidence.md` 如实写明未做修改后测量与测试。
- 前后性能：分支后端代码未改，复测稳态仍为直接派生 13、后代 19、opencode 探测 1、open 521、listdir 74、日志每轮 +124 字节。**没有任何性能改进。**
- 机器可读证据：`docs/stage-f/real-project-perf-evidence.json`，模型成果副本在 `docs/stage-f/dogfood/`。

## 6. 回归结果
- `permanent_locks.py fast --base-ref 7709819`：0 违规。
- `context_compiler.py check`：通过（105/200）。
- `gate-push-scan.py .`：0 命中。
- Rust release：stage-e-json 6、genkernel 8、runtime 14、core 207，全部通过。
- Python：stage_e 122/122（含 `test_stage_f_foundation` 10/10）、continuity 20/20、genorg 14/14、D `test_goal_web` 25/25。

## 7. 关键决策
- 以 `ed69dff` 为保守基线；第九轮只保留对照材料。
- 阶段图完全由模型声明，宿主只管状态与证据真实性。
- 记录与验证分离。
- dogfooding 失败时不由执行者代写性能补丁冒充内核交付。

## 8. 未完成风险与未验证项
1. **真实项目未交付**：模型把大部分步数耗在重复调查上，直到最后一步才写成果文件，没有进入修改与复测。瓶颈是模型在长任务中的推进节奏，以及步数预算与收尾提示。
2. 三类后端热点（重复派生、重复扫描、无上限日志）仍未修复。
3. 调查摘录保留降低了重复读取，但没有让模型转入修改；效果只在少量运行中观察。
4. `checkpoint_phase` 的 record 不要求证据文件真实存在（会如实记 `exists:false`），依赖后续真实验收。
5. 未做同等预算对照组（直接单模型 / 同工具基线）比较。
6. 前端未动、未跑浏览器测试（前端归 Antigravity）。
7. `verify_foundation.py` 本机既有 Unicode 版本差异（期望 15.0.0，本机 15.1.0）与基线一致，非本阶段引入；本轮未重跑该脚本。
8. 未验证 8GB 长稳的长时间常驻运行（只测了单轮循环指标）。

## 9. 薄宿主收敛与重复失败探测热点对照（基于 1fe8561）
方向：停止叠加编排框架，收敛为“原生 Coding Agent 执行环境 + 薄宿主控制面”。未新增固定流程，未扩张架构，未改 src/，未动 main 与受保护分支。

### 9.1 三个根因修复（冻结内核提交 `84fdde2`，在任何真实模型对照之前已推送）
1. **调用身份与内容证据分离**：`evidence_progress.py` 在计算指纹前归一化易变元数据（`.stage_e_logs/env-N-M.*` 日志路径、调用编号、时间戳、PID、临时目录、步号、耗时等）。同一命令得到相同语义输出，即使日志路径或时间戳不同，也不再算新进展。新增 `candidateRevision`（`cr-` + 候选文件内容哈希，排除 `.stage_e_logs`、`.stage_e_host_checks`、缓存文件），只有真实候选内容变化才推进，并记录 `deliverableEdits`。
2. **调查证据、真实成果修改、目标达成分离 + 精简上下文**：没有引入“两轮未修改即停止”规则，调查保持自由。`env_context.py` 从第 2 步起不再重发完整文件清单，旧步骤逐行日志折叠为最近 4 条；改为注入 `working-state.json` 的结构化工作状态：当前假设、反证、关键调查证据 (a)、真实成果修改及 candidateRevision (b)、宿主验收及绑定版本/是否过期 (c)、下一项可验证动作。完整近期结果仍在上一轮展示，更早内容可按需 read_file。
3. **验收绑定成果版本与独立测量**：`env_gate.evaluate` 在结论中写入 `candidateRevision`；`env_continuous._record` 记录 `acceptanceCandidateRevision`。`phase_state.apply_verification` 若验收绑定版本与当前 candidateRevision 不同，则把交付物验证置为 unverified（`stale_candidate_revision_changed`），`lastAcceptance.stale=true`。标记为 `performanceGoal`/`independentMeasurement` 的要求，只有宿主 bwrap 独立检查通过才算 passed；报告存在或模型命令 exit 0 只能得到 unknown。
4. 零模型回归：新增 `backend/stage_e/test_stage_f_thin_host.py` 9 项，全部通过。`test_r7_efficiency` 中“滚动日志保留旧步骤一行记录”的断言按新设计改为“旧步骤折叠进结构化工作状态”。

### 9.2 回归
- permanent_locks fast（base 7709819）：0 违规；所有改动文件 ≤ 400 行（env_loop.py 394）。
- context_compiler check：通过。gate-push-scan：0 命中。
- Python：stage_e 131/131，genorg 14/14，orca test_goal_web 25/25。Rust：core 207、genkernel 8、runtime 14、stage-e-json 6，全部通过。

### 9.3 重复失败探测热点 1v1 对照（各一次，18 步预算）
同一模型 deepseek-v4.1-flash-1214、同一源码种子、同一工具、同一目标与要求、同一 18 步预算。原生组 = 1fe8561 内核（environment 模式，不启用阶段检查点）；薄宿主组 = 84fdde2。独立验收脚本在候选区之外运行。

| 项目 | 原生轻量 1fe8561 | 薄宿主 84fdde2 |
|---|---|---|
| 独立验收 | 失败 | 失败 |
| 最终 candidateRevision | cr-9f162a6f8173afb272ea（= 种子） | cr-9f162a6f8173afb272ea（= 种子） |
| 稳态失败探测 前 → 后 | 1/轮 → 1/轮 | 1/轮 → 1/轮 |
| 条件变化后恢复探测 | 是（基线行为） | 是（基线行为） |
| 失败如实报告 / 正常成功 | 是 / 是 | 是 / 是 |
| 既有后端测试（沙箱外） | 通过 | 通过 |
| 步数 / 模型调用 | 18 / 18 | 18 / 18 |
| 总 tokens（prompt） | 118,814（116,323） | 98,294（95,750） |
| 耗时 | 95.7 s | 91.8 s |
| 人工介入 | 0 | 0 |
| D 回执一致性 | ok 18/18 | ok 18/18 |
| 后端代码是否修改 | 否 | 否 |
| 费用 | unknown | unknown |

两组都把 18 步全部用于读取 context_guard.py、测量脚本和 grep，从未写文件或调用 finish。薄宿主 prompt tokens 少约 18%，但没有改变“只调查不修改”的结果。**Part 2 失败；按指令未运行 Part 3 未调优热点，也没有代写修复。**

诊断：
- 内核内宿主检查 `probe-steady-zero` 在 bwrap 中超时（unknown）；`snapshot-runtime-tests` 在 bwrap 内因 `test_signal_stops_stubborn_child_and_prevents_followup` 失败，而沙箱外通过。本次因没有代码修改，结论不受影响，但内核内宿主检查对该验收并不可靠。
- 内核验收记录为 failed，与独立验收一致。
- 证据：`docs/stage-f/thin-host-hotspot-comparison.json`。

## 10. 独立成熟执行器基线（基于 57e0da3，诊断指令）
本轮**没有修改** Stage F 内核：`git diff 57e0da3 -- backend/stage_e/` 为空。也没有复用 F 的循环、上下文重建、进度判定或验收反馈。

### 10.1 执行器
- 机器上原本没有安装任何 Coding Agent CLI。用 uv 在临时 venv 安装了开源的 **mini-swe-agent 3.1.0**，无额外支出。
- 调用：`mini -c mini.yaml -c mini-baseline.yaml -m openai/deepseek-v4.1-flash-1214 -t "<任务>" -y --exit-immediately -o trajectory.json`。配置：`step_limit=18`、`mode=yolo`、`max_tokens=8192`、`extra_body.thinking.type=disabled`。
- 请求经过本机透明日志代理，代理只把 User-Agent 设为 `curl/8.5.0` 并记录原始请求/响应，不改消息，也不记录鉴权头。
- 同模型、同源码（`57e0da3` 的隔离副本）、同一热点、18 次调用预算，只跑一次。

### 10.2 结果：独立执行器修好了热点（分支 A）
| 项目 | 结果 |
|---|---|
| 独立验收（与 57e0da3 相同的验收脚本） | **通过**，7 项检查全部通过 |
| 稳态失败探测 前 → 后 | 1/轮 → **0/轮** |
| 条件变化后恢复探测 | 是（恢复后第 1 轮探测 1 次，随后缓存） |
| 失败如实记录 / 正常成功不变 | 是 / 是 |
| 既有后端测试 | 通过 |
| candidateRevision 前 → 后 | cr-699c543307868dc78bb0 → cr-e0dc171ae42cc863151c |
| 修改文件 | 仅 `backend/orca/context_guard.py`（2620 → 2661 行） |
| 模型调用 / 结束原因 | 18 / 步数上限（LimitsExceeded） |
| tokens（prompt + completion） | 578,951（570,283 + 8,668） |
| 耗时 | 约 145 s |
| 人工介入 | 0 |
| 费用 | unknown（mini 内部显示 0.0 是因为价格未知而忽略计费，不代表真实费用为 0） |

做法：新增探测条件指纹（可执行文件路径/mtime/大小/inode、PATH、相关环境变量，不派生子进程），失败后写入有上限的失败记录（TTL 300 s）。指纹不变时不再重复探测；指纹变化时立即重新探测。

**保留意见：**
1. **违反大小上限**：`context_guard.py` 从 2620 行增加到 2661 行，超过已记录的上限。模型在第 18 步已发现这一点，正准备压缩，但预算用完了。功能验收通过，但按仓库大小锁，这个补丁原样不能入库。该补丁没有合入本分支。
2. **隔离不彻底**：mini 用本机 local 环境运行，没有放进 bwrap。它读取了候选区之外的独立验收脚本源码，以及仓库副本中之前的 Stage F 文档和证据，并据此调整了修复。
3. 之前 F 内核的两组在 18 步内都没有修改任何代码；独立执行器在同样预算下完成了修改并通过功能验收。这说明瓶颈更可能在 F 的交互与上下文组织，而不是模型或线路本身。但这只是一次运行，且有上述隔离差异。

### 10.3 复用与集成方案（不再自研重复的 Agent 循环）
1. **执行器**：直接调用 mini-swe-agent（或其 Python API），不改它的 agent 逻辑。步数上限用 `step_limit` 设置。
2. **沙箱隔离**：通过 mini 的环境接口实现一个 bwrap 环境（无网络，只绑定候选区），或者把整个 mini 进程放进 bwrap。验收脚本和历史证据不放进候选区，也不挂载到沙箱外可见路径。
3. **D 权威门**：启动前由宿主检查 D 目标授权；未授权则不启动执行器。执行期间如授权被撤销，由宿主终止进程。
4. **D 回执记录**：保留本机日志代理，把每次请求/响应的 usage、finish_reason、tool_calls 写入统一回执（genai_spans）。费用未知时记 unknown/NULL。
5. **独立宿主验收**：执行器退出后，由宿主对最终 `candidateRevision` 运行独立验收，包括性能测量、条件变化恢复、语义检查、既有测试，以及**大小上限检查**。执行器自己的“完成”声明不算验收。
6. **跨会话接手**：保存 mini 的 trajectory 与候选区。接手时在新进程中基于 trajectory 消息继续（需要验证 mini 是否支持直接载入 trajectory；否则把 trajectory 摘要作为新任务的上下文），并记录接手前后的 candidateRevision。
7. **F 内核**：冻结现状作为对照，不再叠加新的循环逻辑。

### 10.4 未完成风险
- 独立执行器只在一个热点上跑了一次，没有做未调优热点验证。
- 补丁违反大小上限，尚未压缩。
- 尚未实现 bwrap 隔离、D 权威门、回执接入和跨会话接手。
- 原始回执、trajectory 与补丁 diff 保存在仓库外：`/workspace/stage-f-evidence/indep/`。机器可读证据：`docs/stage-f/independent-executor-baseline.json`。

## 11. mini-swe-agent 3.1.0 薄适配层与未知任务验证（基于 dcd3c6e）
**产品依据更新为总纲 v1.2（`6a0bf1f`）**。只吸收两条原则：
- **轻量状态**：当前工作状态保持最小，可从真实状态重新读取的事实按需回查；不新增记忆框架。
- **独立质量**：验收绑定候选实际版本，执行现有安全与大小门禁；模型自述不算验收。

旧 Stage F 执行循环（`backend/stage_e/*`）保持不动，只作对照，不再继续研发第二套循环。旧的 `context_guard.py` 补丁仍未合入（仍超过大小上限）。

### 11.1 适配层（冻结提交 `646147c`，在真实运行之前已推送）
- `backend/miniswe_adapter/miniswe_requirements.lock` 固定 `mini-swe-agent==3.1.0` 及全部依赖版本。上游执行循环未修改。
- `sandbox_env.py`：实现 mini 的 Environment 接口。每条命令在 `bwrap --unshare-all --clearenv` 中运行，只绑定候选区到 `/work`，无网络；返回给模型的输出截为头尾各 2500 字符。
- `host_control.py`：每次模型调用和每条沙箱命令之前检查 D 权威（暂停/撤销/修订都停止），以及步数预算和总 token 预算；每次调用和动作写入统一 D 回执与 genai_spans，费用记 NULL/unknown。
- `runner.py`：组装上游 DefaultAgent；每步之后原子保存 trajectory；`--resume` 从磁盘继续，不重放已完成步骤。GateStopped 属于可恢复暂停。
- `host_acceptance.py`：在沙箱外验收，绑定 `candidateRevision`，同时要求功能检查通过和大小/安全门禁通过（旧文件大小上限、新文件 ≤400 行、不改 src/、密钥形态扫描）。
- 零模型测试 `test_miniswe_adapter.py`：9/9 通过。回归：permanent_locks 0 违规，context_compiler 通过，gate-push-scan 0 命中；stage_e 131/131，genorg 14/14，test_goal_web 25/25；Rust 全部通过。

### 11.2 未知真实任务（一次运行）
任务：只运行 `snapshot_loop.py` 时，让 `context-log.jsonl` 保持有上限（现有轮转只由 watchdog 调用）。候选区已去掉 .git、Stage F/E 文档和 Stage F 脚本，验收脚本放在候选区之外。预算：18 步，总 token ≤ 300,000。

| 项目 | 结果 |
|---|---|
| 结束原因 | GateStopped：总 token 321,994 超过 300,000 |
| 模型调用 / 沙箱命令 | 17 / 36 |
| prompt / completion / total tokens | 319,335 / 2,659 / **321,994** |
| 上次独立基线 total tokens | 578,951（本次少约 44%） |
| 耗时 | 57.5 s |
| 人工介入 | 0 |
| D 权威 | 已绑定，全部 allowed/active |
| 回执 | 53 条，genai_spans 全部匹配，费用均为 NULL |
| candidateRevision 前 → 后 | cr-29e7af50182d88e37b12 → cr-29e7af50182d88e37b12（**没有修改任何文件**） |
| 功能验收 | **失败**：日志仍超过 512 KiB（3 轮后 528,866 / 528,990 / 529,114 字节），没有轮转文件 |
| 大小/安全门禁 | 通过（无改动） |
| 费用 | unknown |

运行后的隔离探针：沙箱内看不到 `STAGE_E_TEST_API_KEY`，看不到 `/workspace/stage-f-evidence`、验收脚本和 Stage F 文档；无网络；无法写到 /work 之外。

### 11.3 结论与风险
- 适配层的隔离、授权、预算、回执、验收和恢复机制在零模型测试中成立。
- **未知任务交付失败**：17 次调用全部用于调查，没有进入修改。token 上限在下一次调用前检查，因此实际用量会超出上限一次调用的量（321,994 > 300,000）。
- 上游 mini 默认上下文会累积历史，单次 prompt 从 1,341 增长到 32,135。输出截断只省下 8,126 字符，token 开销主要来自累积的历史。
- 上次独立基线之所以成功，是在未隔离环境中进行的，并且能读到验收脚本；这次在隔离条件下、换了任务，不能直接比较成功率。
- 未验证真实的跨进程 kill 后续跑；恢复只在零模型测试中验证。
- **凭据记录问题**：上游 mini 会把 model_kwargs 序列化进 trajectory，因此本次真实运行的 trajectory.json（在仓库之外的宿主目录）包含了 API key。事后已脱敏；仓库提交历史中没有任何 key。后续提交让适配层在保存检查点前脱敏 api_key 字段。

## 12. 适配层加固与候选版冻结（基于 b45aff1）
本轮**没有发起任何真实模型调用**（没有访问 api.openai-next.com 或任何外部 LLM API）。所有验证都使用本地 mock 的 OpenAI 兼容服务和脚本化替身。

### 12.1 四项加固（零模型）
1. **密钥不落盘**：新增 `budget_proxy.py`，即宿主侧内存中的透明代理。mini-swe-agent / litellm 只拿到非秘密占位符 `proxy-managed-placeholder`，并且只连接本地代理；真实 key 只在代理进程内存中，由代理在出站请求上注入 `Authorization`。代理不记录任何请求头。金丝雀测试跑完整适配流程，递归扫描 run/candidate/trajectory/checkpoint/receipt 下的全部文件，金丝雀密钥出现 **0** 次；同时确认上游 mock 收到了注入的真实鉴权头。
2. **调用前预算预留**：代理在转发前估算 `estimated_prompt_tokens + max_tokens`，若 `used + reserved + 本次预留 > max_total_tokens`，就在发送前失败关闭（返回 403，不触发 litellm 重试）。响应返回、HTTP 错误或超时后释放预留；实际用量由宿主记账。测试证明：超预算请求没有到达 mock 上游，实际 total tokens 始终 ≤ 上限。
3. **未知成本失败关闭**：设置了 `MINISWE_REQUIRE_KNOWN_COST=1` 或 `MINISWE_COST_CAP_USD` 时，一旦出现成本未知的响应，后续模型调用以 `unknown_cost_fail_closed` 停止。宿主 gate 在代理之前就会拦截，因此请求不会发出。成本明确且在上限内时正常完成。D 回执中的成本仍如实记为 NULL/unknown，不记 0。
4. **真实跨进程恢复**：测试启动 OS 进程 A，通过适配层在 bwrap 沙箱中对接本地 mock；进程 A 在 2 次调用后由宿主暂停并完全退出。然后启动全新的 OS 进程 B，只凭磁盘 trajectory 恢复。结果：
   - mock 总共只收到 4 次请求，进程 B 从第 3 步继续，没有重放；
   - A+B 的统一回执 invocationId 无重复，模型调用回执共 4 条，spans 全部匹配且成本为 NULL；
   - 两个进程的金丝雀密钥在磁盘上出现 0 次；
   - 最终候选修改通过了绑定 `candidateRevision` 的独立验收和大小门禁。

### 12.2 回归
- 适配层零模型测试：原有 9 项 + 新增加固 4 项 = **13/13 通过**。
- stage_e 131/131，genorg 14/14，test_goal_web 25/25；Rust：core 207、genkernel 8、runtime 14、stage-e-json 6，全部通过。
- permanent_locks 0 违规（所有适配层文件 ≤ 400 行）；context_compiler 通过；gate-push-scan 0 命中。

### 12.3 候选版结论
- 产品依据：总纲 v1.2（`6a0bf1f`）。Stage E 仍未正式验收。旧 `context_guard.py` 补丁仍未合入；旧 F 执行循环只作对照。
- 按指令，在完成四项加固后**停在 Stage F 候选版**：除 `STAGE_E_TEST_API_KEY`（仅授权 `deepseek-v4.1-flash-1214`）外，没有可用且已授权的强模型路线。因此没有做强模型对照，也没有增加轮次、框架或费用。
- 仍未解决：上一轮未知任务（context-log 有上限）交付失败；token 开销主要来自上游累积的历史；跨进程恢复只在 mock 服务上验证。

## 13. 后端基础打磨：回退文案、声明来源、结构化数据、同源会话（基于 89cf069）
本轮只改后端与文档，`src/` 没有任何改动；没有发起任何真实模型调用，新增费用为 0。

- **回退声明文案**：`backend/stage_e/views.py` 的服务端回退声明改为普通说法，去掉了 `bwrap`、`in_process_confined`、`拓扑波次`、`胶囊`、`工位`、`看板`、`回执`、`席位` 等开发者术语。
- **声明来源**：`provenance.declaration.origin` 现在只有 `"model"` 或 `"fallback"`。只有真实模型生成的声明才是 `model`；协议测试桩、本地回退等都是 `fallback`。原来的细分来源移到 `originDetail`。原来断言 `local_deterministic` / `protocol_test_harness` 的 3 处测试已改为新约定。
- **结构化只读数据**：目标视图新增 `structuredViews`（Table / Diff / Chart，只含数据），并提供后端校验，拒绝未知类型、未知字段和不安全内容。声明组件目录仍由 `src/` 中的校验器决定，本轮没有改动。
- **同源会话复用**：新增 `backend/stage_e/session_reuse.py`，并接入独立服务 `server.py` 与 goal_web 挂载 `stage_e_mount.py`。用 Bearer 完成首次鉴权后，可通过 `POST /api/stage-e/session` 获得 HttpOnly、SameSite=Strict 的会话 cookie，之后同源请求无需再次输入密钥。跨源、未鉴权、缺少 Origin 的写请求、错误的显式密钥，仍然返回 403。契约见 `api-contract.md` §8–§9。
- 新增零模型测试 `backend/stage_e/test_stage_f_backend_foundation.py`（15 项），覆盖以上各项，并在独立服务和真实 goal_web 两种宿主上验证会话。
- 产品依据仍为总纲 v1.2（`6a0bf1f`）；**Stage E 仍未正式验收通过**。旧 `context_guard.py` 补丁仍未合入。

## 14. 目标 token 汇总修正与 GET 视图只读（基于 e3ae267）
本轮没有发起任何真实模型调用，新增费用为 0；`src/` 没有改动。

- **token 汇总**：`stage_e_goals` 的 `model_calls` / `prompt_tokens` / `completion_tokens` 改为从已有的逐次调用回执重建（新增 `backend/stage_e/token_summary.py`）。来源包括 `meta.json` 的 `modelCalls`（兼容嵌套 `usage: {prompt_tokens, completion_tokens}` 与扁平 `promptTokens` / `completionTokens` / `usageKnown` 两种写法）、目标目录下的 `unified-receipts.jsonl`，以及 `genai_spans` 中该目标的 span。同一次调用按 invocationId / spanId 去重；环境模式下每次调用在 spans 里会写两份（模型桥一份、统一回执一份），已按回执 id 去掉重复。任何一次调用缺少已知用量时，token 总数记为 NULL，不猜成 0。历史目标无需迁移。
- **费用**：只要逐次调用回执显示发生过模型调用，且线路未声明 free，费用仍为未知（`cost_known = 0`、`cost_micros = NULL`），绝不记 0。
- **GET 只读**：`GET` 视图、列表和 verify 不再写盘、不再同步 SQLite 账本、不再调用模型。具体做法：`routes.get` 以 `persist=False` 调用视图；GET 不再写 `presentation.json`、`model-declaration.json`、`integrity-view-cache.json`、`verification-report.json`，不再调用 `sync_goal`，不再记录 ui 意图被拒的日志，组织快照改为直接读取状态文件（不再创建组织锁文件）。GET 只复用已保存的模型声明或同一份工作语义里的界面意图；没有可用的已保存声明时，在内存中生成确定性回退视图（`provenance.declaration.origin == "fallback"`）。声明生成、写盘、账本同步和模型调用只发生在 POST 等授权的状态变更动作中，这些动作的行为不变。
- 新增零模型测试 `backend/stage_e/test_stage_f_pure_get_ledger.py`（10 项）：在独立服务与 goal_web 两种宿主上，对本地目标和环境目标各连续 GET 6 轮，文件集合、mtime、内容与 SQLite 账本均无变化，模型桩调用数为 0；另有 spy 测试确认删掉已保存声明后 GET 也不会调用模型。
- 产品依据仍为总纲 v1.2（`6a0bf1f`）；**Stage E 仍未正式验收通过**；符号地图（context_compiler）仍暂缓；Stage F 仍停在候选版；旧 `context_guard.py` 补丁仍未合入。

## 15. 账单边界收口与真实交付 1v1 对照（基于 c861e9b）
- **账单边界收口（6178f88，零模型，先于任何真实调用推送）**：`token_summary.py` 不再把被拒绝、被拦截、没有真正发出的调用（rejected / blocked / refused / denied / budget_exceeded_pre_call、授权拒绝的 `-denied` span、`modelCallMade=false`、本地代理 403）计入 `model_calls`，这些记录也不会把已完成调用的有效 token 合计变成 NULL。去重改为只在确认是镜像时进行：桥接 span 只有在与统一回执 span 同类、token 相同、时间相差 2 秒以内且一对一时才视为重复；没有 id 的 `modelCalls` 记录不再被删除。新增 `test_stage_f_ledger_edges.py`（6 项）全部通过。GET 只读测试 10/10 通过。费用未知时仍记 NULL / unknown。
- **优先任务 1：context-log.jsonl 无限增长，公平 1v1**。两边使用同一任务说明、同一模型 `deepseek-v4.1-flash-1214`、同样的 bwrap 隔离候选副本、同样的工具，预算为总 token 250,000、最多 18 次调用，每边只跑一次。
  - A 组（独立上游 mini-swe-agent）：15 次调用，238,119 token，103 秒，没有修改任何文件，未通过。
  - B 组（Stage F 薄适配层）：17 次实际转发（记录 18 次，其中 1 次是被拦截的请求），273,255 token，67 秒，没有修改任何文件，未通过。实际用量超过了 250,000 上限，原因是调用前预留低估了 prompt 大小。
  - 独立验收：修改前日志在两种运行方式下都会涨到约 529 KB，超过 512 KiB；两边跑完后候选副本与修改前完全相同。两边都没有交付成果，因此“每份合格成果的 token”无法计算。
  - 按指令停止：没有重试，没有进入优先任务 2、3，也没有手写修复。证据见 `docs/stage-f/real-delivery-comparison.json`。
- 产品依据仍为总纲 v1.2（`6a0bf1f`）。**Stage E 与 Stage F 候选版均未正式验收通过。** 符号地图仍暂缓；Stage F 仍停在候选版。


## 16. 三个性能热点与中断重启后的预算记账（基于 b601680）
本轮按用户要求直接修工程问题，没有让工作台调用 DeepSeek 自修。真实模型调用 0 次，新增费用 0。`src/` 没有改动。

- **日志上限**：`context-log.jsonl`、`watchdog-log.jsonl`、`rollover-log.jsonl` 改为跨进程加锁后按大小轮转，保留 3 代备份。启动时如果旧日志已经超限，即使本轮没有新写入也会轮转。守护进程标准输出日志（`snapshot-loop.log`、`context-worker.log`）在每轮边界做截断轮转。默认数据目录是 `backend/data`，当前只有 `.gitkeep`，没有删除任何用户数据。独立运行 `snapshot_loop.py --once` 和 `context_guard.py --read-only` 时，预先放入的 535,440 字节日志被轮转到 `.1`，当前文件为 440 字节，低于 512 KiB。8 个进程共写 2,400 条并跨轮转：丢失 0、重复 0、损坏 0。
- **重复探测**：opencode 模型探测失败后进入冷却，条件不变时不再每轮重试。冷却到期、可执行文件变化或显式清除失败记录后会重新探测。稳态每轮探测从 1.0 次降到 0 次；连续 5 轮独立运行只探测 1 次。
- **进程与扫描**：`publish_web.py` 改为进程内执行，发布缓存跨 `--once` 进程保留。稳态每轮直接子进程从 13 降到 6，后代进程从 19 降到 11，目录列举从 74 降到 40，打开文件从 521 降到 343，耗时从 4.826 秒降到 4.329 秒。发布结果与命令行 `publish_web.py` 逐字节一致。
- **预算**：转发前把预留写入 SQLite WAL。响应后结算实际用量并清除预留。SIGKILL 后重启会把未结算预留按预留量计入，不会把已花费清零，也不会重复计算已完成调用。调用前预留改为按请求字节数上界估算。代理在转发前拒绝的 403 记为 rejected，不计入 `modelCalls`；费用未知仍为 NULL。
- 证据：`docs/stage-f/hotspots-and-budget-evidence.json`。
- **Stage E 与 Stage F 候选版均未正式验收通过。** 自主强模型自修仍是单独事项，不与本次正常工程修复混在一起。


## 17. 后端冻结与进入实际使用（基于 febc304）
- 代码冻结提交：`d7dad7e`。本节所在的文档提交是冻结记录。此后后端只按实际使用中发现的问题修复，不再凭设想增加模块。
- **超时与未知响应的预算**：请求已经转发后，如果发生网络超时、连接中途断开、HTTP 200 但用量缺失/为空/不是合法 JSON，或上游返回 5xx，预留的 token 不再退回 0，而是按保守预留量只结算一次，并写入 SQLite WAL。后续调用和重启后仍按这个已花费数执行上限，不会清零，也不会重复计算。代理事件记录真实状态，费用未知时为 NULL。本地在转发前拒绝的 403 仍不计入 `modelCalls`。
- 零模型测试 `backend/miniswe_adapter/test_budget_unknown_outcomes.py`：7/7 通过，覆盖上述失败情况。证据见 `docs/stage-f/budget-unknown-outcomes-evidence.json`。本轮真实模型调用 0 次，费用 0。
- 回归：stage_e 162、continuity 20、genorg 14、test_goal_web 25、snapshot/hotspots 18、miniswe_adapter 23、snapshot_loop 自测 58/58；Rust core 207、genkernel 8、runtime 14、stage-e-json 6。permanent_locks 0 违规，context_compiler 通过，gate-push-scan 0 命中。`src/` 未改。
- **独立使用环境**（仓库外）：`/workspace/stage-f-live-env/`
  - 数据目录：`CONSOLE_DATA_DIR=/workspace/stage-f-live-env/data`
  - 启动：`/workspace/stage-f-live-env/start-goal-web.sh`
  - 停止：`/workspace/stage-f-live-env/stop-goal-web.sh`
  - 服务：`http://127.0.0.1:18765`，只监听本机。启动脚本不传入模型密钥。
  - 快照：`CONSOLE_DATA_DIR=/workspace/stage-f-live-env/data SNAPSHOT_PUBLISH_OUT=/workspace/stage-f-live-env/public python3 backend/orca/snapshot_loop.py --once`
- 已验证：独立环境中 `snapshot_loop.py --once` 成功；超限的 context-log 被轮转到 `.1`；稳态每轮直接子进程 6、探测 0。健康检查 200；GET 不改数据库内容；会话 cookie 可复用，缺少同源标记时返回 403；结构化视图返回真实步骤表。巡检目标 `g-4a711d1823` 已完成，规划来源为外部提案，模型调用为空，原因是未配置模型路线。
- **Stage E 与 Stage F 候选版仍未正式验收通过。** 自主强模型自修继续暂缓，直到有已授权的强模型；这不阻止现在开始实际使用。

## 18. 实际使用中的两项最小修复
- **只读项目挂载**：仅当 goal-web 配置 `project_ro_dir` 或环境变量 `STAGE_E_PROJECT_RO_DIR` 指向已存在目录时，命令沙箱才把该目录以 `--ro-bind` 挂到目标工作区的 `project/`。未配置则不挂载。沙箱内可以读取 `project/`，写入、新建或删除会因只读文件系统失败，宿主目录不变。工作区外的绝对路径仍然拒绝。
- **只读产物查看**：`GET /api/stage-e/goals/<goalId>/artifact?path=<相对路径>` 返回产物文本。鉴权边界不变，重复 GET 不写盘。
- 零模型测试 `backend/stage_e/test_stage_f_ro_mount_artifact.py` 覆盖上述行为。
- **Stage E 与 Stage F 候选版仍未正式验收通过。** 自主强模型自修仍暂缓。

## Backend Delivery Candidate Freeze

- 实现提交：`b75c3d38ec548af0a8920d3e48ffc850cd0c12b6`。本节所在的后续提交把该候选冻结为交付记录。
- 安装包：`/workspace/stage-f-delivery/gong-cheng-kong-zhi-tai-backend-candidate.tar.gz`
- 运维说明：`docs/stage-f/deployment-and-ops.md`
- 证据：`docs/stage-f/delivery-candidate-evidence.json`
- 正式入口：`POST /api/stage-e/executor/runs`、`POST /api/stage-e/executor/runs/<runId>/resume`、`GET /api/stage-e/executor/runs/<runId>`、`GET /api/stage-e/executor/runs/<runId>/artifact`。本地模型桩闭环、SIGKILL 后续跑、步数上限和密钥不落盘检查通过。
- 独立安装验证：解压、启动、健康检查 200、提交巡检目标、备份、停止、清空数据、恢复、再启动后，目标状态、回执和成果文件保持一致。解压包没有 git 元数据，因此现场完整性显示未核验。
- 浸泡：约 324 秒、39 个采样周期。goal_web RSS 约 40.95–41.03 MiB，结束 41.03 MiB。数据目录 111595–335246 字节，结束 335246 字节。goal_web 子进程数始终为 0。HTTP 错误 0。主机上另有与本服务无关的 bash 僵尸进程，不计入本服务泄漏。
- 这是后端交付候选：没有合并到 `main`，不是上线或生产环境。Stage E / Stage F 自主智能尚未正式验收。
