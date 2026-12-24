# Stage E/F 后端接口契约（前端无关）· stage-f.backend-contract/1

> 状态事实：**E 阶段尚未正式验收通过**（第九轮诚实结论：不宣布 E 阶段收官）。本契约描述 Stage F 候选分支
> `stage-f/real-project`（基线为第八轮冻结版 `ed69dff`）当前后端实际提供的接口，供 Antigravity 独立构建新前端时对接。
> 前端（`src/`）不在本分支修改范围内。

## 1. 宿主与鉴权边界
- 两种宿主，同一套路由实现 `backend/stage_e/routes.py`：
  - 独立服务：`python3 -m stage_e.server`（默认 `127.0.0.1`），token 来自 `--token` / `STAGE_E_TOKEN` / 工作区 `.stage-e-token`。
  - D 阶段主应用挂载：`backend/orca/goal_web.py` 经 `backend/orca/stage_e_mount.py` 挂载，复用 goal_web owner key。
- GET：`Authorization: Bearer <token>`；仅 SSE（EventSource 无法带头）允许 `?token=`。
- POST：必须带 token，且 `Origin`（若有）必须与 `Host` 同源；Host 必须为本机回环。
- 鉴权失败返回 `403 {"error":"forbidden"}`。后端只监听回环地址，不面向公网。

## 2. 端点
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/stage-e/health` | `{ok, service, session, staticBuilt, host}` |
| GET | `/api/stage-e/workspaces` | 目标列表 `{workspaces:[{id,title,status,statusLabel,shape}], session}` |
| GET | `/api/stage-e/workspaces/<goalId>` | 目标视图（见 §3） |
| GET | `/api/stage-e/workspaces/<goalId>/verify` | 独立核验，含 `task_passed` 与 `integrity_passed` 双口径 |
| GET | `/api/stage-e/workspaces/<goalId>/brief` | 接手简报（text/plain） |
| GET | `/api/stage-e/workspaces/<goalId>/reconcile-audit` | 人工核对审计日志（text/plain） |
| GET | `/api/stage-e/workspaces/<goalId>/phases` | **Stage F 新增**：阶段检查点清单；未启用阶段检查点时 `404` |
| GET | `/api/stage-e/events` | SSE 事件流（见 §4） |
| POST | `/api/stage-e/goals` | 提交目标。body：`text`（必填）、`proposal?`、`dGoalId?`、`executionMode?`（`environment`）、`seedFiles?`、`maxSteps?`、`acceptanceRequirements?`、`acceptanceFiles?` |
| POST | `/api/stage-e/workspaces/<goalId>/action` | `{action: pause \| resume \| replan \| approve \| reject \| answer \| authority_sync, decisionId?, text?, proposal?}` |
| POST | `/api/stage-e/workspaces/<goalId>/handoff` | 冷接手（校验胶囊、零漂移核对） |
| POST | `/api/stage-e/workspaces/<goalId>/verify` | 同 GET verify |
| POST | `/api/stage-e/workspaces/<goalId>/authority` | `{dGoalId}` 绑定 D 权威目标（需 goal_web 宿主，否则 409） |
| POST | `/api/stage-e/workspaces/<goalId>/reconcile` | `{unitId, outcome, evidence}` 对 unknown 单元人工核对 |

错误：`404` 目标不存在；`409` 状态冲突/参数非法（`{"error": "..."}`）；`400` 未知 action。

## 3. 目标视图关键字段（GET workspaces/<goalId>）
- `status`：`running` / `awaiting_decision` / `paused` / `paused_by_authority` / `revoked_by_authority` / `needs_reconcile` / `completed` / `blocked` / `rejected`。
- `stateVersion`：**Stage F 新增**，候选状态版本号（与 SSE delta 对齐）。
- `decisions[]`：`id, type, prompt, state, pending, approval, question, answer, answerKey, stateLabel`。
  **Stage F 新增（可选透传）**：若决定记录本身带有 `recommendation` / `reason` / `consequence`（人话：建议 / 依据 / 后果），则原样透传；
  **后端绝不编造**，没有就不出现这些键，前端需按可选字段处理。
- `acceptanceStatus` 与验收结论：严格三态 `passed` / `failed` / `unknown`；`unknown` 绝不等于通过。
- `task_passed` 与 `integrity_passed`（verify）：任务是否真实达标 vs 现场完整性是否成立，两者分开呈现。
- `phaseCheckpoint`：**Stage F 新增（可选）**，启用长目标阶段检查点时出现，见 §5。
- `evidenceProgress` / `stationMode`：**Stage F 新增（可选）**，证据感知进展摘要与工位模式（`single_strong_model` 默认；模型主动调用 `spawn_helper` 后为 `multi_station_on_demand`）。
- 其余既有字段（kernel、organization、runtime、artifacts、continuity、authority 等）保持兼容。

## 4. SSE `/api/stage-e/events`
- 连接后先发 `event: hello\ndata: {}`，之后每条状态变化发 `event: change`，空闲时发注释行 keepalive。
- `change` 的 data 仍为原事件记录：`{at, goalId, kind, session, ...fields}`，**向后兼容**。
- **Stage F 新增**：同一 data 内附加轻量 `delta`：
  `{"goalId": "...", "stateVersion": 0, "changedDomains": ["candidate" | "acceptance" | "decisions" | "authority" | "phases" | "deliverables" | "continuity" | "progress" | "receipts" | "status", ...], "kind": "..."}`
  客户端可据 `changedDomains` 只重新拉取受影响部分；`delta` 不携带正文，弱网下可用于判断是否需要刷新。
- 事件不重放历史；断线重连后应重新 GET 视图。

## 5. 动态检查点图（Stage F 长目标）
- **架构修正**：宿主不预设阶段名称、顺序、分支或线性流水线（5757405 中曾内置 `investigate -> implement -> verify -> handoff`，已移除）。
  阶段/分支、顺序、依赖（分支或并行路径）、重新打开均由模型按目标通过 `checkpoint_phase` 工具自主声明与更新；
  宿主只存储、校验结构完整性（引用的节点与依赖必须已声明、id 合法）并恢复模型创建的图。
- 清单 `phase-checkpoint.json`（目标目录内），`contract: "stage-f.dynamic-checkpoint-graph/2"`，字段：
  - `declaredBy: "model"`，`nodes{id: {id, recordStatus, dependsOn[], branch, evidence[], verification, declaredAt, reopenCount}}`，`nodeOrder[]`；
  - `history[]`：每次 declare/activate/record/reopen/deliverable/note 的时间、会话与备注；
  - `deliverables{name: {recordStatus, evidence[], verification}}`；
  - `resumePointer{activeNodes[], recordedNodes[], step, stateVersion, candidateHash, session}`；
  - `sessions[]`（含接手时的 `resumedFrom` 与 `recordedNodesAtResume`）；`lastAcceptance`。
- 节点记录状态 `recordStatus`：`declared` / `active` / `recorded` / `reopened`。
- **证据文件存在 ≠ 验收/验证通过**：每个节点与成果另有独立的 `verification.status`：`unverified` / `verified` / `failed` / `unknown`。
  模型记录证据后只会是 `recorded` + `unverified`；`verified`/`failed` 只能由宿主根据真实验收检查写入，
  且仅有 `file_exists` 类检查通过不算验证（保持 `unverified`）。重新记录证据或 reopen 会把验证状态重置为 `unverified`。
- 证据引用记录真实状态：`{ref, exists, sha256, bytes, recordedAt}`。
- 跨进程恢复：新进程只读磁盘状态，从 `resumePointer` 与检查点图继续；上下文告知已记录且未重新打开的工作不要重做。
- `GET /api/stage-e/workspaces/<goalId>/phases` 返回上述清单；未启用时 `404`。视图中可选字段 `phaseCheckpoint` 同结构。

## 6. D 权威状态
- E 目标可绑定 D 权威目标（`dGoalId`）。每次模型调用、写文件、沙箱运行、提交前都经过 D 权威闸门。
- D 侧暂停 → E 状态 `paused_by_authority`；D 侧撤销 → `revoked_by_authority`；D 侧改口（planRevision 增加）→ 修订内容注入后续步骤并重新验证。
- `authority_sync` 动作可手动同步 D 权威状态。

## 7. 统一回执与费用
- 模型调用、沙箱与提交授权写入统一 `genai_spans` 回执账本；`verify` 与目标结束时给出回执一致性结论 `receiptConsistency`。
- **费用未知时一律记为 `unknown` / SQL NULL，绝不记 0。**
