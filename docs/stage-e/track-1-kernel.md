# E 阶段第 1 路：生成式内核（Generative Kernel）设计与实现

- 基线：`task/d3-muse-validation@7709819`
- 分支：`stage-e/track-1-kernel`（不改 `main`、不改 `task/d3-muse-validation`，不触碰 Muse 的 D 阶段验收文件）
- 实现：`backend/genkernel-rust/`（独立 Rust crate，零依赖，不改 `console-core` 的任何文件）
- 状态：**隔离实现 + 自动化测试通过**。尚未接入调度宿主、模型调用或前端；不是端到端贯通验收。

## 1. 依据（原文要点）

- 总纲一、二：用户负责愿望、价值、边界、预算授权与最终决定；智能负责理解并创造实现结构。**固定的是责任和事实，不是工作方法。** 不强制任何有限枚举的组织模式，不按任务大小机械决定人数，不要求所有任务经过相同部门。组织提案不产生新的执行权限。
- 总纲七：第一版是完整贯通的生成式工作环境；共同的生成式工作语义不是万能 DSL，协议只描述运行时确实需要理解和核验的结构；不能把生成候选当真实执行。参考《种种》GenUI 的原则：通用原语供给模型、表达意图自主、解析与正式行动分开、错误不取得真实操作权限。
- 逐字稿 17:03–17:09：四种组织形态方案被用户否定；组织本身成为可被智能创造的东西；简单任务可以完全不用组织。
- 逐字稿 17:24：必须测反例——简单任务不需要组织；任务没有实质变化就不应强行改组。
- AGENTS.md：底层先行、计算优先 Rust、8GB 单机、D 阶段安全/权限/预算底线不放宽、真通才说真通。

## 2. 内核定位

内核**不替模型生成结构**，也不内置任何组织模板或本地“合成器”。分工如下：

| 谁 | 负责 |
|---|---|
| 模型（宿主调用，沿用既有授权路由） | 理解目标，生成工作结构提案：有哪些工作单元、单元种类、依赖、协作关系、参与者形态、各自使用什么能力、产出什么、对应哪条验收 |
| 生成式内核（本路，确定性 Rust） | 把提案编译成**可核验的执行方案**：依赖图校验与分层、能力/授权/预算/并发/内存边界、验收与交付物覆盖、独立审查、成果保留、状态推进与续接现场 |
| 宿主调度（D 阶段既有） | 真正派发、记账、保存现场；内核只输出判定，不写账本、不派发 |

这样“生成”的自由留给智能，“事实”的判定留给确定性代码；提案永远只是候选。

## 3. 流程

```
用户目标 + 宿主授权事实 + 能力目录(第3路) ──► 模型生成 proposal
                                                     │
                                   genkernel compile ◄┘  (+ 可选 prior 现场)
                                                     │
        admitted ──► 宿主按 readyNow 派发 ──► 真实回执 ──► genkernel apply ──► genkernel.state（可持久化、可跨会话接手）
        rejected / needs_user_decision ──► 不派发；把 errors / userDecisions 反馈给模型修订或交给用户
        新事实 / 用户改方向 ──► 模型给出修订 proposal + prior=state ──► compile（保留已完成成果）
```

## 4. 数据契约 `genkernel.workspace.v1`

### 4.1 compile 请求

```jsonc
{
  "schema": "genkernel.workspace.v1",
  "goal": {
    "goalId": "eng-1",
    "intentGeneration": 1,                 // 可选，目标代次；落后于 prior 则拒绝
    "objective": "修复 CLI 在空输入时崩溃",
    "acceptance": "文本" ,                  // 或 [{"id":"c1","statement":"..."}]；文本形式的条目 id 为 "acceptance"
    "deliverables": ["patch"],             // 可选
    "independentReview": false             // 可选；true 时每个交付物的产出单元须有独立审查单元
  },
  "authority": {                           // 只能由宿主从 D 阶段授权/账本事实填入
    "authorizationRef": "auth-e",
    "allowedEffects": ["compute", "write_worktree", "run_tests"],
    "forbiddenEffects": [],
    "allowedCapabilities": [],             // 空 = 不额外限制目录
    "allowPaid": false, "allowSubscription": false,
    "budgetMicros": 0, "spentMicros": 0, "committedMicros": 0,
    "maxUnits": 100, "maxParallel": 4, "memoryBudgetMb": 6144,
    "expiresAtEpochSec": 0, "nowEpochSec": 0,
    "paused": false, "revoked": false,
    "formalSeats": ["xingbu.1"],
    "userApprovals": []                    // 用户逐项批准的保留效果
  },
  "capabilities": [                        // 第 3 路执行环境提供的真实能力目录
    {"id": "local.cargo", "carrier": "function|module|service|container|vm|model",
     "effects": ["compute"], "billing": "free|subscription|metered",
     "costMicros": 0, "available": true, "memoryMb": 800}
  ],
  "proposal": {                            // 模型生成；不得包含 authority / authorizationRef
    "participants": [{"id": "solo", "form": "single_model|temporary|formal_seat|tool|...", "seatRef": null, "label": ""}],
    "units": [{
      "id": "repro", "kind": "开放字符串", "purpose": "复现崩溃", "instruction": "",
      "dependsOn": [], "capability": "local.cargo", "participant": "solo",
      "effects": [], "estimatedCostMicros": null, "memoryMb": null,
      "produces": [], "acceptance": [], "reviews": null
    }],
    "relations": [{"from": "critic", "to": "analyst", "kind": "开放字符串"}]
  },
  "prior": null                            // 或 genkernel.state（见 4.3），用于重规划/续接
}
```

`kind`、`form`、关系 `kind` 都是**开放字符串**：内核不枚举组织形态或角色。

### 4.2 compile 输出 `kind: "genkernel.plan"`

- `verdict`: `admitted` | `rejected` | `needs_user_decision`
- `errors[] / userDecisions[] / warnings[]`: `{code, detail}`
- `structureDigest`: 提案规范化 JSON 的 SHA-256
- `budget`: `budgetMicros, alreadySpentOrCommittedMicros, plannedNewCostMicros, costFullyKnown`
- `execution.waves`: 拓扑分层及该层按 `maxParallel` 估算的并行峰值内存
- `execution.readyNow`: 当前可派发单元（受 `maxParallel` 截断；**非 admitted 时恒为空**）
- `execution.units[]`: `id, kind, purpose, dependsOn, capability, carrier, participant, state, action, estimatedCostMicros, memoryMb, produces, acceptance, reviews`
  - `state`: ready | waiting | blocked | done | running | unknown | cancelled
  - `action`: dispatch | wait_dependencies | retain | await_result | reconcile_do_not_replay | do_not_dispatch | blocked_by_failed_or_unknown_dependency | retry_allowed_after_known_failure
- `structure`: `unitCount, participantCount, relations, participants`（供第 2 路组织、第 4 路前端投影）
- `evolution`: `retainedCompleted, carriedInFlight, added, removed`（相对 prior 的变化，供前端说明“哪些保留、哪些调整”）
- `proposal`: 原提案（供状态推进时比对已完成单元）

退出码：0 admitted/accepted；1 rejected 或 needs_user_decision；2 输入畸形。

### 4.3 apply 请求与 `genkernel.state`

请求：`{"schema": "...", "plan": <admitted plan>, "state": <上一现场，可选>, "receipts": [{"unitId","outcome":"started|done|failed|unknown|cancelled","actualCostMicros"?,"artifactRefs"?}]}`

输出 `genkernel.state`：`goalId, intentGeneration, structureDigest, accepted, errors, units[{id, purpose, capability, instruction, status, actualCostMicros, artifactRefs}], readyNow, spentMicros, allDone, history[{seq,unitId,from,to}], proposal, stateDigest`。
`stateDigest` 覆盖除自身外的全部字段；被改动的现场会被拒绝（`state_digest_mismatch`）。第 5 路可直接把该文件作为跨会话接手的现场快照，再以 `prior` 送回 compile。

### 4.4 TypeScript 类型（第 4 路前端可直接使用）

```ts
export type Verdict = "admitted" | "rejected" | "needs_user_decision";
export interface Issue { code: string; detail: string }
export interface PlanUnit {
  id: string; kind: string; purpose: string; dependsOn: string[];
  capability: string | null; carrier: string | null; participant: string | null;
  state: "ready" | "waiting" | "blocked" | "done" | "running" | "unknown" | "cancelled";
  action: string; estimatedCostMicros: number | null; memoryMb: number;
  produces: string[]; acceptance: string[]; reviews: string | null;
}
export interface KernelPlan {
  schema: "genkernel.workspace.v1"; kind: "genkernel.plan";
  goalId: string; objective: string; intentGeneration: number; authorizationRef: string;
  verdict: Verdict; structureDigest: string;
  errors: Issue[]; userDecisions: Issue[]; warnings: Issue[];
  budget: { budgetMicros: number | null; alreadySpentOrCommittedMicros: number; plannedNewCostMicros: number; costFullyKnown: boolean };
  execution: { waves: { wave: number; units: string[]; parallelPeakMemoryMb: number }[]; readyNow: string[]; maxParallel: number; units: PlanUnit[]; needsReconcile: string[] };
  structure: { unitCount: number; participantCount: number; relations: { from: string; to: string; kind: string }[]; participants: unknown[] };
  evolution: { retainedCompleted: string[]; carriedInFlight: string[]; added: string[]; removed: string[] };
  proposal: unknown;
}
export interface KernelState {
  schema: "genkernel.workspace.v1"; kind: "genkernel.state";
  goalId: string; intentGeneration: number; structureDigest: string; accepted: boolean; errors: Issue[];
  units: { id: string; purpose: string | null; capability: string | null; instruction: string | null;
           status: "pending" | "running" | "done" | "failed" | "unknown" | "cancelled"; actualCostMicros: number; artifactRefs: string[] }[];
  readyNow: string[]; spentMicros: number; allDone: boolean;
  history: { seq: number; unitId: string; from: string; to: string }[];
  proposal: unknown; stateDigest: string;
}
```

## 5. 确定性闸门（错误码）

| 类别 | 错误码 |
|---|---|
| 结构 | `missing_field` `invalid_field` `duplicate_entry` `self_dependency` `missing_dependency` `dependency_cycle` `too_large` `unknown_participant` `relation_endpoint_missing` |
| 能力 | `unknown_capability` `capability_unavailable` `capability_not_authorized` |
| 授权 | `effect_forbidden` `effect_not_authorized` `paid_not_authorized` `subscription_not_authorized` `authorization_expired` `authorization_revoked` `paused` `proposal_claims_authority` `unknown_seat` `temporary_claims_seat` |
| 用户决定 | `user_decision_required`（pay / publish / deploy / delete_irreversible / share_external，需逐项 `userApprovals`）→ verdict `needs_user_decision` |
| 预算 | `budget_exceeded` `budget_missing` `cost_unknown`（计费能力费用未知不按 0 计） `unit_cap_exceeded` |
| 资源 | `memory_budget_exceeded`（同层按 maxParallel 取最大若干单元内存之和） |
| 验收 | `acceptance_uncovered` `unknown_acceptance` `deliverable_unproduced` `independent_review_missing` `review_not_independent` `review_not_after_target` `review_target_missing` |
| 演化/续接 | `completed_work_dropped` `completed_work_rewritten` `inflight_work_dropped` `prior_goal_mismatch` `stale_intent_generation` `illegal_transition` `state_digest_mismatch` `plan_not_admitted` `unknown_unit` `invalid_outcome` |

规则要点：
- 未明确授权的保留效果（pay/publish/deploy/delete_irreversible/share_external）默认禁止。
- 结果未知（unknown）的单元不可重新 started，只能经对账落定为 done/failed；已完成单元不可改写。
- 重规划时 prior 中 done 的单元必须原样保留（purpose/capability/instruction 不变），running/unknown 不可移除。
- 参与者 `formal_seat` 必须引用 `authority.formalSeats` 内席位；临时执行者带 `seatRef` 视为冒用正式席位而拒绝。

## 6. 与其他四路的集成要点

- **第 2 路 生成式组织**：`participants` 与 `relations` 是组织关系的载体，形态开放；第 2 路可在 participant 上扩展字段（内核忽略未知字段），但 `formal_seat`/`seatRef` 语义以上表为准。工位建立/撤销对应重规划：新 proposal + prior。
- **第 3 路 执行环境**：提供 `capabilities[]`（id、carrier、effects、billing、costMicros、available、memoryMb）。内核按 capability id 绑定，carrier 原样透传到计划单元，便于按函数/模块/服务/容器/虚拟机执行。
- **第 4 路 生成式前端**：消费 `KernelPlan` 与 `KernelState`；界面只投影 verdict、waves、units.state、relations、evolution，不自行推断进度。
- **第 5 路 记忆/验证/连续性**：`genkernel.state` 即续接现场；`structureDigest`/`stateDigest` 用于核对同一现场；`needsReconcile` 列出结果未知、需对账而不重放的单元。
- **D 阶段对接**：`authority` 由宿主从现有 goal contract（`authorizationRef`、`expiresAt`、`maxDispatches`→`maxUnits`、`allowSubscription`）与费用账本（spent/committed）提取；内核输出只是准入判定，派发仍走既有 D 闸门。与 `goal_contract` 的文本步骤契约并存，不修改它。

## 7. 构建、测试与实测

```bash
cd backend/genkernel-rust
cargo build --release
cargo test
./target/release/genkernel compile examples/research.request.json
./target/release/genkernel compile examples/engineering.request.json
./target/release/genkernel compile examples/creative_single.request.json
```

结果（本分支实测）：
- `cargo test`：单元测试 1 通过；集成测试 7 通过，0 失败。
- 三个示例（研究 / 软件工程 / 创意单模型）均 `admitted`，结构分别为 5、3、1 个单元。
- release 二进制约 666 KB；单次 compile 中位约 0.6–0.7 ms；200 单元链式图约 2.6 ms；子进程峰值 RSS 约 11.8 MB（含测量进程的子进程统计）。零依赖、零模型调用、零付费。
- `console-core` 既有测试 207 通过；`context_compiler.py check` 通过（AGENTS.md 105 行）。

## 8. 限制（如实说明）

- 内核只校验与编译，**不调用模型**；“模型按目标生成结构”的提示词与调用链需在集成阶段由宿主接入既有授权路由。
- 审查独立性目前依据 participant 是否不同；同一 participant 背后是否同一模型家族，需要宿主/第 5 路补充事实。
- `prior` 的实际花费会计入预算；宿主若已把这些花费计入 `spentMicros`，不要重复传入 `actualCostMicros`。
- 未做真实任务端到端运行，未与其他四路集成。
