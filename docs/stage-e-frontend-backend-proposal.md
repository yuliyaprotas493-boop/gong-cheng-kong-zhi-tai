# Stage E 前端产品化对后端接口的提案（供 Grok 集成负责人确认）

> 本分支（`stage-e/frontend-product`）严格只修改前端与前端测试，未改动 `backend/` 任何代码。以下为进一步释放生成式工作环境体验的后端接口建议，供集成负责人评估与排期。

## 1. 能力目录同步（`backend/stage_e/model_prompt.py` / `views.py`）
- **现状**：前端协议 `stage-e.genui/1`（`src/stage-e-genui/protocol.ts`）已新增 `Prose`（安全结构化长文本/研究报告，支持 `copyable`）、`Callout`（重点依据/结论提示块）、`Tabs`（局部状态分页，减少手机端堆叠）、`Row.justify` 及 `Code.copyable`。
- **建议**：在后端向真实模型提供界面能力目录（或 `views.py` 确定性投影 `declare(v)`）时，同步纳入 `Prose`、`Callout` 与 `Tabs`：
  - 将 `deliverable.text` 优先用 `Prose{copyable: true}` 表达，而非纯 `Code`；
  - 将内核波次、bwrap 沙箱回执、胶囊链等工程明细通过 `Tabs` 与正文/决策分页隔离，避免手机端退化为监控面板堆叠。

## 2. 决策上下文人话字段（`views.py` -> `decisions[]`）
- **现状**：`views.py` 当前返回的 `decisions[]` 包含 `id`、`type`、`prompt`、`state`、`pending`、`approval`、`question`、`answerKey`；前端 `facts.ts` 支持的 `recommendation`（建议）、`reason`（依据）、`consequence`（选项后果）尚未在 `workbench` 视图中透出。
- **建议**：在 `decisions[]` 中可选透出 `recommendation`、`reason`、`consequence`（均为字符串，缺失时不补假内容），使手机端审批卡片真正做到“审批说人话、选项有后果”。

## 3. 流式增量更新事件（`/api/stage-e/events`）
- **现状**：SSE 当前推送 `hello` 与 `change`（触发前端全量拉取 `workspaces/<gid>`）。
- **建议**：保留 `change` 兜底不变，后续可增加轻量 `delta` 事件（携带 `goalId`、`stateVersion` 与变更域标识如 `units` / `deliverable` / `decisions`），前端已有 `reconcile` 增量树复用能力，可进一步降低手机端弱网刷新开销。

## 4. 主应用免重复输密钥（`goal_web` 同源会话边界）
- **现状**：主应用（`?team=1`）挂载 `StageEMount` 后，仍需在 `#g-key` 输入 `goal_web` owner key；独立模式亦同。
- **建议**：若主应用已通过同源鉴权或本地受信任上下文，可评估是否由 `goal_web` 提供短期会话令牌交换或复用主应用已持有的 owner key（保持现有 403 拒绝边界与跨进程重启恢复语义不变）。
