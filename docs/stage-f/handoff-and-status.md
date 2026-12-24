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
