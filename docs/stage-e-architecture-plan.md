# E 阶段首日交付：现有系统盘点、生成式工作环境架构方案与五路统一契约

- 分支：`stage-e/generative-workspace`，起点 `7709819`（`task/d3-muse-validation` 当前 HEAD，二者完全一致，无差异）。
- 日期：2026-12-24。本文是**设计与契约候选**，不是已实现能力声明。
- 权威口径：`docs/生成式组织研发总纲.md`（尤其第七节）与 `docs/生成式组织研发对话逐字稿-20261224.md`。本文不修订总纲、不新增授权。
- 不改动：`main`、`task/d3-muse-validation`、`docs/D阶段施工与验收.md` 及任何 D 阶段验收文件。本文只新增本文件。

---

## 0. 阅读范围与核查方式

已完整阅读：`AGENTS.md`（105 行，行数闸门上限 200）、`docs/生成式组织研发总纲.md` 全文（含第七节）、`docs/生成式组织研发对话逐字稿-20261224.md` 全文（15:45–17:46，至用户最后一句“不希望再重复和另外一个AI聊这个东西”）、`README.md`、`功能与真通状态.md`、`docs/底层重构交接.md`、`docs/D阶段施工与验收.md`、`docs/Muse接入与板块对应.md` 开头与板块表、`docs/运行制度-三省六部与BOT定制.md` 第一、二、六、七节、`更新记录.md` 最新条目。

实际源码核查（按代码而非文档）：`backend/channels/goal_contract.py`、`backend/orca/goal_planner.py`、`organization_graph.py`、`organization_policy.py`、`goal_intake.py`、`goal_response.py`、`goal_web.py`、`intent_entry.py`、`intent_constraints.py`、`scoped_memory.py`、`owner_memory.py`、`spend_account.py`、`model_resources.py`、`sse_server.py`、`engineering_patch.py`、`goal_engineering.py`，Rust `backend/core-rust/src/` 命令清单，前端 `src/GoalControls.tsx`、`src/app/goalEntry.tsx`、`src/intentDraft.ts`、`src/main.tsx`，闸门脚本 `scripts/context_compiler.py`、`permanent_locks.py`、`gate-push-scan.py`、`verify_foundation.py`。

本次**没有运行**完整离线验收（`verify_foundation.py` 需要安装依赖并构建 Rust core；本检出尚无 `node_modules` 与 `backend/core-rust/target`）。因此下文“已打通”指**代码层面已实现且有既有测试/文档记录**，不代表本次复跑通过。

---

## 1. 现有系统真实盘点

### 1.1 代码层面已具备的底座（可直接复用）

| 能力 | 代码位置 | 事实 |
| --- | --- | --- |
| 目标合同 | `backend/channels/goal_contract.py` | 字段固定：`requestId, authorizationRef, originalInput, objective, boundaries, acceptance, expiresAt, maxDispatches, retryDelaySec, steps`，可选 `allowSubscription, contextFiles, images, imageScope`。步骤 1–100 个，每步字段恰为 `key, seat, action, instruction, effort, dependsOn`，依赖须无环。校验判定可走 Rust `goal-contract-check`。 |
| 意图与代次 | `intent_entry.py`、`intent_constraints.py`、`channel_tasks_goal.py`、前端 `src/intentDraft.ts` | 授权 `Grant` 绑定 subject/project/ledger/channel/contract_digest/generation；目标根记录 `intentGeneration`、`intentBinding`；文字判断只能收紧权限；前端对停止、改口、补充、否定、待确认做本地提示，草稿不是授权。 |
| 规划 | `goal_planner.py` | 模型输出**只能**是 `{"steps": ...}`（“model may propose steps only”），随后按合同校验、锁定步骤不可改、退役 key 不复用、派发上限不超。提案不授予执行或花费权限。 |
| 组织分组 | `organization_graph.py`、`organization_policy.py` | `Group` 有 key/steps/capabilities/deadline/width/parent/reads/writes/phase 等；`compile_graph` 要求一棵树且每步恰属一组；默认 `automatic()` **按（阶段, 动作）机械分组**。组织策略持久化在目标的 `organizationPolicy` 并绑定计划 digest。 |
| 调度与生命周期 | `goal_runner.py`、`goal_schedule.py`、`elastic_*`、`capacity_slots.py`、`pool_capacity.py`、`dispatch_fence.py` | 任务图执行、并发槽、租约、派发围栏；组织分组只是调度提示，派发仍由调度层持有租约与实时上限。 |
| 模型资源 | `model_resources.py`、`resource_config.py` | 以本机操作员配置为资金与能力白名单权威；ACP 元数据不作为额度/计费证明；面向受限文本调用。 |
| 预算账本 | `spend_account.py`、`spend_limits.py`、`spend_stages.py`、`accepted_cost.py` | 每个数据目录一份单一币种账本：价格上限、预留、结算、撤回未发送、目标用量；按验收成果核算成本。 |
| 审查与交付 | `goal_review.py`、`review_families.py`、`delivery_evidence.py`、`engineering_patch.py`、`engineering_delivery.py`、`reviewed_git.py` | 独立文本审查（施工与审查不同模型），成果证据绑定版本，工程交付生成并核验真实 Git patch，不执行候选代码、不发布。 |
| 响应投影 | `goal_response.py`（“Read-only response projections. No ledger, scheduler or provider access.”）、`sse_server.py`、`sse_replay.py` | `console-goal-status/v1` 投影阶段（ready/waiting/blocked/waiting_user_acceptance/user_accepted/…）；SSE 借鉴 AG-UI 事件词表，Last-Event-ID 续传。 |
| 记忆 | `scoped_memory.py`、`owner_memory.py`、`seat_files.py`、`bot_continuity.py` | 作用域 = owner/project/seat/purpose/generation/visibility；事实带 ref/version/source/有效期/审查状态；精确查找，缓存不绕过 ACL；席位 MEMORY.md/SOUL.md 需本次目标显式选中才注入。 |
| 控制接口 | `goal_web.py` `/api/goal-control` | 既有动作：list/detail/draft/apply/activate/advance/revise/revision/command/proposals/review_step/request_repair/bundle/worktree/memory_*/route_*/schedule_* 等，仅回环地址。 |
| 前端 | React 19 + TanStack Query，`src/GoalControls.tsx`（1098 行） | 目标控制页：新目标“交给 Muse 规划”、部门分工、独立审查、调整计划、成果附件、终端等；底栏五入口。 |
| 闸门 | `scripts/l1_gate.py`、`permanent_locks.py`（pre-commit）、`gate-push-scan.py`、`context_compiler.py check`、`verify_foundation.py` | L1 前置、永久锁、推仓扫描、AGENTS.md 行数闸门、离线综合验收。 |

### 1.2 仅界面 / 半通 / 未接通（引自 `功能与真通状态.md`，本次未复验）

- 界面在、没真数据：费用按人真账、部分平台额度、文件本体跨区、Orca 目标成果附件预览、席位 Markdown 记忆、步骤独审回执（宿主/手机未验）、常驻快照保鲜循环、真相链新鲜度探针。
- 未真通：OpenCode 以外 ACP、飞书绑定、WebRTC 配对、Cloudflare Worker 入口、Orca 手机离线事件回放、多工人并行 worktree；自动进化闭环部分接通。
- D 阶段：Muse 报告 86 组中 76 过、10 组内存压力项因机器可用内存不足未过，隔离修复在 Muse 本地 `fix/fullgate-test-isolation` 未推远端。**D 未 86/86，E 不得冒认。**

### 1.3 与总纲 E 阶段目标的核心差距（代码证据）

1. **模型不能表达工作结构**：`goal_planner.parse_plan` 要求输出键集恰为 `{"steps"}`，步骤字段固定六项、`seat` 必须是既有正式席位、`action` 必须属于 11 个文本动作。职责、协作关系、研究角度、表达方式都无处安放。
2. **组织由宿主机械生成**：`organization_graph.automatic` 按（阶段, 动作）分组，模型无法设计分工；`Group` 只是对固定提案的收窄。
3. **前端是固定岗位看板**：目标页按“部门分工/步骤”呈现，没有“同一真实工作语义的动态表达”；没有生成式表达协议、原语目录或渲染/行动分离层。
4. **能力载体单一**：目标步骤限于文本动作；工程能力（patch、worktree、终端）存在但走独立路径，没有统一“能力目录”供智能组合。
5. **连续性以目标/席位为单位**：记忆与代次已有，但缺少“工作现场”级快照，使目标、结构版本、成果、表达在模型/界面切换后可整体续接。
6. **没有对照评测入口**：缺少同输入、同材料、同预算下比较强单模型、现有工作台与生成式候选的记录结构。

---

## 2. E 阶段第一版贯通「生成式工作环境」架构方案

### 2.1 核心概念与生命周期

```
用户原话（Goal/Intent，含意图代次）
  -> 授权边界（既有 Grant / 合同字段 / 预算预留，宿主权威）
    -> 智能提出生成式结构（GenerativeStructure 候选：职责、协作、依赖、能力请求、表达意图）
      -> 宿主归一化 + 确定性校验（不扩权、不超预算、引用真实、单一责任）
        -> 编译为既有目标步骤/任务图（复用 goal_contract / organization_policy）
          -> 调度执行（租约、生命周期、能力/执行环境）
            -> 账本事件 -> 响应层只读投影（含 GenUI 状态投影）
              -> 前端按表达意图渲染；正式行动只经既有授权接口
                -> 独立审查 / 用户签收 -> 回收临时执行者 -> 连续性快照归档
```

原则：
- **固定的是责任和事实，不是工作方法。** 结构提案永远是候选；只有经宿主校验并走既有授权路径后才成为执行。
- **不枚举组织模式。** 结构是开放的图（节点 = 工作单元/职责/产物/表达），不是从“单模型/助手/集群/弹性”等模板里选。单执行者、纯文字都是合法结构。
- **共同工作语义不是万能 DSL，也不是平行账本。** 结构只描述运行时确实需要理解和核验的部分；其余（思考、创作、专业判断）保持自由文本。
- **每个实际成果有唯一责任归属**；协作关系可以是网络。

### 2.2 分层职责与接口

| 层 | 职责 | 不做 |
| --- | --- | --- |
| 底层 Rust（`backend/core-rust`） | 结构 schema 校验、归一化的确定性部分、图/依赖/环检测、digest 计算、投影计算；新增子命令以 `genorg-*` 命名，经 `--stdin` JSON 交互，沿用现有 Python 回退模式。 | 不调用模型、不做授权决定之外的策略。 |
| 调度与授权层（Python `backend/orca`） | 持有授权、预算预留、租约、生命周期、回收；把已校验结构编译到既有目标步骤；拒绝越权。 | 不信任模型自报权限。 |
| 账本/事件投影层 | 结构版本、状态、成本、审查、签收以既有账本为唯一来源；新增只读投影。 | 不新增平行账本；投影不写账本。 |
| 前端 React/TS | 渲染投影、收集用户意图与决定、发起既有授权动作。 | 不推断进度、不直接执行、不把生成内容当事实。 |

### 2.3 承接 D 阶段安全、权限、预算与验收底线

- 结构提案中的任何席位/能力/文件引用必须落在**原合同授权**与操作员配置白名单内；超出即拒绝或标为“需要用户授权”，不自动扩大。
- 临时执行者（生成的职责）不是正式席位：它们以既有正式席位身份执行或仅作为候选记录，**不增加 14 个正式身份、不冒充正式成员**。
- 预算：结构中的每次模型调用经 `spend_account.reserve` 预留；未知结果不重发；成本按验收成果核算。
- 审查：生成结构不改变“施工与审查分离、独立审查”要求；结构变化使旧审查依据失效的规则沿用 D4/D8。
- 意图代次：用户改口后代次递增，旧代次结构提案失效；已完成成果保留，只重做受影响部分。
- 8GB 水位：沿用现有容量槽与单路预留；结构节点并发受既有 `pool_capacity`/租约约束；结构与投影有大小上限（见契约）；空闲不保留模型进程；前端按需加载新视图。
- 不额外消耗未授权资源：开发与测试默认离线、模拟客户端；真实模型调用、付费、部署、合并需用户另行授权。

### 2.4 Phase 2（中间几天）：第一版前后端贯通候选的最小完整闭环

范围：一个目标从用户原话进入，智能在一次规划调用内同时产出步骤与生成式结构（不额外增加调用次数为原则），宿主校验并编译执行，前端以生成式表达呈现同一现场，直到独立审查与用户签收，并留下连续性快照。

拆分（对应五路，见第 3 节）：
1. 内核：结构 schema、归一化、校验、编译到既有步骤、结构版本与 digest。
2. 组织：职责/协作/责任归属语义、临时执行者生命周期与回收、组织变化（改组）规则。
3. 执行环境：能力目录（现有文本动作、工程 patch、worktree、终端、文件读取等的只读登记）、能力请求校验、资源水位。
4. 前端：表达原语目录、表达意图解析与容错归一化、通用渲染器、局部交互与正式行动分离。
5. 连续性：现场快照、代次/版本一致性校验、恢复与对照评测记录。

集成顺序：契约（本文）→ 内核 → 组织/执行环境 → 投影 → 前端 → 连续性 → 端到端。

### 2.5 Phase 3（最后两天）：真实任务端到端验证、独立审查与修正

- 场景：少量、多样的真实低风险任务，至少覆盖专业研究、软件工程、创意设计三类，**同一内核**产生不同且有意义的工作结构与前端表达，不按题材写模板。
- 对照：相同输入、材料、获准能力与预算下比较强单模型、现有工作台、生成式候选。记录成果质量、实际费用、等待、失败、返工、用户介入次数。
- 反例：简单任务不应生成组织；无实质变化不应改组；只有更多代理/更复杂图/更多汇报即淘汰。
- 中途变更：用户改方向时区分已完成成果与需调整部分。
- 审查：独立审查保持独立性；跨家族独审不可得时如实说明，不把同家族复核报成跨家族验收。
- 通过标准：零越权、零重复执行、零虚假完成、零已确认成果丢失；D 阶段回归不退化；8GB 目标下记录延迟、峰值内存、进程数。设计、模拟、候选、真实使用证据分开标注。

---

## 3. 五路统一的跨模块数据契约与集成边界

五路：1 生成式内核（`stage-e/track-1-kernel`）、2 生成式组织（`stage-e/track-2-organization`）、3 生成式执行环境（`stage-e/track-3-execution`）、4 生成式前端（`stage-e/track-4-genui`）、5 记忆验证与连续性（`stage-e/track-5-continuity`）。
（截至本文提交时，远端尚未出现这些分支；契约先行，分支出现后以其实际代码对齐。）

### 3.1 通用规则

- 所有新结构都是**附加字段/旁挂记录**，不修改既有 `goal_contract` 字段集与校验；旧目标无新字段时行为不变。
- 版本化 schema 字符串：`genorg-<对象>/v1`。未知字段：解析层忽略并记录（无歧义容错），校验层对**权限相关字段**严格拒绝。
- 标识：沿用 `[A-Za-z0-9_-]{1,64}`。digest：沿用 `goal_contract.digest` 的规范化 JSON 摘要。
- 时间：Unix 秒。大小上限：单个结构 JSON ≤ 256 KiB（与规划输出上限一致）；单个表达树节点 ≤ 2000；投影单次 ≤ 512 KiB。
- 任何“候选”对象必须带 `status: "candidate"`，只有宿主写入 `status: "admitted"`；投影必须原样区分二者。

### 3.2 Goal / Intent（权威：既有目标合同与意图代次；各路只读）

```jsonc
GoalRef {
  "goalId": "...",
  "contractDigest": "...",        // goal_contract.digest(contract)
  "intentGeneration": 1,          // 既有 intentGeneration；无则为 null
  "planRevision": 1,
  "owner": "...", "project": "...", "channel": "..."
}
```
- 拥有者：既有 `channel_tasks` 目标账本与 `intent_entry`。任何路不得新建目标或意图存储。
- 用户新输入经既有 intake/意图路径进入；代次变化由宿主判定，结构层只接收结果。

### 3.3 GenerativeStructure / WorkGraph（路 1 拥有；路 2、3、4、5 只读消费）

```jsonc
GenerativeStructure {
  "schema": "genorg-structure/v1",
  "structureId": "...",
  "version": 1,                   // 同一目标内单调递增
  "goal": GoalRef,
  "status": "candidate" | "admitted" | "rejected" | "superseded",
  "nodes": [ StructureNode ],
  "edges": [ { "from": "nodeKey", "to": "nodeKey", "kind": "depends" | "informs" | "reviews" | "produces" } ],
  "expression": ExpressionIntent | null,   // 见 3.6，原样透传给路 4
  "rationale": "自由文本，可空",
  "digest": "..."
}
StructureNode {
  "key": "...",
  "kind": "work" | "role" | "artifact" | "decision" | "expression",
  "title": "中文可读名",
  "responsibility": { "seat": "既有正式席位或 null", "executor": "临时执行者 key 或 null" },
  "stepKey": "映射到既有合同步骤 key 或 null",
  "capabilities": [ "capabilityId" ],      // 见 3.5
  "reads": [ "相对路径" ], "writes": [ "相对路径" ],
  "acceptance": "可空"
}
```
约束：
- `depends` 边无环；`reviews` 边的审查节点责任人不得与被审节点相同。
- 每个 `work`/`artifact` 节点恰有一个责任归属。
- `stepKey` 非空时必须存在于当前计划；结构**不能新增**超出合同的步骤权限，新增工作只能经既有规划/重规划路径落入合同。
- 接口（路 1 提供）：`normalize(raw) -> (structure, notes)`、`validate(structure, goal, catalog) -> Verdict`、`compile(structure) -> 既有 organization groups / 步骤映射`。Python 入口建议 `backend/orca/genorg_structure.py`，Rust 判定 `console-core genorg-structure-check --stdin`。

### 3.4 Seat / OrgLifecycle（路 2 拥有；不改变正式授权体系）

```jsonc
OrgLifecycleEvent {
  "schema": "genorg-org-event/v1",
  "goal": GoalRef,
  "structureId": "...", "structureVersion": 1,
  "executor": "临时执行者 key",
  "actingSeat": "承载执行的既有正式席位",
  "event": "proposed" | "started" | "idle" | "released" | "archived" | "reorganized",
  "reason": "自由文本",
  "at": 0
}
```
- 临时执行者必须绑定一个既有正式席位作为授权承载；不得新增正式身份。
- 完成、失败、目标终止或代次变化时必须回收（released → archived），不在活跃集累积。
- 改组（reorganized）生成新结构版本；已锁定/已完成节点保持不变（沿用锁定步骤规则）；无实质变化不得改组。
- 存储：旁挂到目标记录的 `genorg` 命名空间或独立文件 `<data>/genorg/<goalId>/`，**不改写** `organizationPolicy` 的既有语义，只通过路 1 的 `compile` 产出既有 groups。

### 3.5 Capability / ExecutionEnv（路 3 拥有）

```jsonc
CapabilityCatalog {
  "schema": "genorg-capability-catalog/v1",
  "revision": 1,
  "capabilities": [ {
    "id": "text.research",            // 稳定 id
    "kind": "text" | "compute" | "file" | "engineering" | "terminal" | "external",
    "effect": "read" | "local_write" | "external",
    "requires": { "seatAction": "research" | null, "subscription": false },
    "available": true,                // 实际可用性，不可用须写 unavailableReason
    "unavailableReason": null
  } ]
}
CapabilityRequest { "nodeKey": "...", "capabilityId": "...", "inputs": {...} }
CapabilityResult  { "nodeKey": "...", "state": "completed" | "failed" | "unknown" | "blocked",
                    "receiptRef": "既有回执引用或 null", "artifacts": [ "artifactRef" ] }
```
- 目录是**现有能力的只读登记**，不创造新权限；`external` 效果默认不可用，除非既有授权允许。
- `unknown` 结果不重发，沿用 D5。
- 资源：请求进入既有容量槽/预留；8GB 水位下按既有单路预留与并发上限执行。
- 接口：`catalog(goal) -> CapabilityCatalog`、`check(request, goal) -> Verdict`；执行仍由既有调度调用。

### 3.6 GenUI State Projection（路 4 拥有渲染；投影数据由响应层产出）

```jsonc
ExpressionIntent {                 // 模型自由表达，借鉴《种种》思想，不复制其源码
  "mode": "text" | "composition",
  "text": "纯文字表达，可空",
  "tree": [ ExprNode ]             // 组合表达，可空
}
ExprNode {
  "type": "原语 id，来自目录",
  "props": {...},
  "bind": { "prop": "投影路径" },   // 只能绑定投影只读路径
  "children": [ ExprNode ],
  "action": { "kind": "local" | "formal", "name": "..." } | null
}
WorkspaceProjection {
  "schema": "genorg-workspace-projection/v1",
  "goal": GoalRef,
  "goalStatus": { /* 既有 console-goal-status/v1 */ },
  "structure": GenerativeStructure | null,
  "structureStatus": "candidate" | "admitted" | ...,
  "capabilities": CapabilityCatalog,
  "cost": { /* 既有 spend 投影，未知明标 */ },
  "reviews": [ ... ], "deliveries": [ ... ],
  "continuity": ContinuitySnapshotRef | null,
  "generatedAt": 0
}
```
- 原语目录由路 4 定义并版本化（`genorg-primitive-catalog/v1`）：文本、列表、表格、分组、对照、时间线、图、代码/差异、产物预览、决定卡等通用原语，不预设业务页面。
- 解析、归一化、布局、局部交互、正式行动分离：`local` 行动只改界面局部状态；`formal` 行动只能映射到既有 `/api/goal-control` 授权动作，并经用户确认；未知原语局部降级为文本，保留原文。
- 投影只读，来自账本；前端不猜进度；候选结构必须显式标注“候选”。
- 文件边界：新增 `src/genui/` 目录与按需加载入口；不改底栏五入口格局；对 `src/GoalControls.tsx` 只允许最小挂载点改动，避免与其他路冲突。

### 3.7 Continuity Snapshot / Verification（路 5 拥有）

```jsonc
ContinuitySnapshot {
  "schema": "genorg-continuity-snapshot/v1",
  "goal": GoalRef,
  "structureId": "...", "structureVersion": 1, "structureDigest": "...",
  "acceptedArtifacts": [ { "ref": "...", "digest": "...", "acceptedAt": 0 } ],
  "openDecisions": [ "decisionRef" ],
  "memoryRefs": [ { "ref": "...", "version": 1 } ],   // 引用既有 scoped/owner memory，不复制正文
  "expressionDigest": "..." | null,
  "ledgerCursor": "...",                              // 事件位置，用于恢复核对
  "createdAt": 0,
  "digest": "..."
}
VerificationRecord {
  "schema": "genorg-verification/v1",
  "scenario": "...", "arm": "single_model" | "current_console" | "genorg_candidate",
  "inputsDigest": "...", "budgetScope": "...",
  "evidenceKind": "design" | "simulation" | "candidate" | "real_use",
  "outcome": "accepted" | "rejected" | "failed" | "timeout" | "abstained" | "unknown",
  "cost": {...}, "userInterventions": 0, "notes": "..."
}
```
- 快照是**引用集合**，不是新事实源；恢复时逐项核对 digest、代次与账本游标，不一致则标“待核对”，不覆盖。
- 代次变化后旧快照只读保留，已确认成果不丢失。
- 记忆沿用既有作用域与 ACL；快照不扩大可见范围。

### 3.8 文件归属（避免互相覆盖）

| 路 | 可新建/主要修改 | 只读依赖 |
| --- | --- | --- |
| 集成（本分支） | `docs/stage-e-architecture-plan.md`、`shared/genorg/*.schema.json`（契约固化）、集成测试 | 全部 |
| 1 内核 | `backend/orca/genorg_structure.py`、`backend/core-rust/src/genorg_structure.rs` | 目标合同、组织图 |
| 2 组织 | `backend/orca/genorg_org.py` | 路 1 结构、席位/组织策略 |
| 3 执行环境 | `backend/orca/genorg_capability.py` | 模型资源、容量、工程能力 |
| 4 前端 | `src/genui/**`、`backend/orca/genorg_projection.py` | 路 1–3、5 的投影字段 |
| 5 连续性 | `backend/orca/genorg_continuity.py`、`scripts/genorg_*verify*` | 全部投影与账本 |

共享文件（`backend/core-rust/src/main.rs` 命令注册、`backend/orca/goal_web.py` 动作分发、`src/GoalControls.tsx` 挂载）只由集成方合并，各路以最小补丁提出。

### 3.9 集成检查

- 每路交付须附：契约版本、离线测试命令与结果、未完成项、是否触碰共享文件。
- 合入集成分支前：`python3 scripts/context_compiler.py check`、`python3 scripts/permanent_locks.py fast`、`python3 scripts/gate-push-scan.py .`、`npm run typecheck`、相关 Python/Rust 测试；阶段末跑 `verify_foundation.py` 回归。
- 不推 `main`，不改 `task/d3-muse-validation`。

---

## 4. 需要注意的决策点与风险边界

1. **真实模型调用的授权**：贯通候选若要用真实模型产出结构，需要用户确认可用线路与预算；默认以离线/模拟提案验证管线。
2. **底栏五入口与产品格局**：生成式工作现场应作为既有入口内的视图接入，不擅自重构格局。
3. **《种种》参考**：只借鉴思想，不复制私有源码，也不照搬其兼容规则膨胀问题。
4. **D 阶段未完成 86/86**：E 的成绩不能替代 D 的压力验收。
5. **结构自由度与校验强度的平衡**：过度校验会把结构变回模板；校验只针对权限、预算、引用真实性、责任唯一与依赖合法。
6. **五路并行的契约漂移**：契约变更只在本文件与 `shared/genorg/` 修订并记录依据。
