# E 阶段第 2 路：生成式组织（Generative Organization）设计

基线：`task/d3-muse-validation@7709819`。分支：`stage-e/track-2-org`。
本文是可交叉审查的设计与实现说明，不是新制度；与总纲冲突时以
[生成式组织研发总纲](../生成式组织研发总纲.md) 和现行 D 阶段约束为准。

## 1. 读到的现状与问题

- D 阶段组织底座：14 个正式席位是**授权身份**（`backend/collector/organization.py`，
  判定已迁入 Rust `backend/core-rust/src/org.rs`）；席位绑定有序模型路线，
  `select_binding` 对付费、配额池、能力、可用性未知一律 fail-closed。
- 小弟层 `scripts/swarm_board.py`：文件属主声明（owns/forbidden、目录前缀重叠即冲突）、
  共享留言板、静默 monitor、租约 TTL 过期释放、完工即销毁入归档。
- 预算：共享预算账户以百万分之一单位整数记账，付费线路仍需所有者授权；
  结果不明的调用不重发（`docs/共享预算与中断恢复.md`）。
- 结构性缺口：swarm 小弟没有“授权席位”归属，也没有依赖、接力、意图代次概念；
  属主在 claim 时固定，不能随工作调整；上下文没有按工位编译；
  进程死亡只能靠心跳超时发现。这些是本路补的，而不是再造一个调度器。

## 2. 立场

组织不是模板。工位的名字、职责、数量、协作关系由内核/模型按目标**提案**生成
（提案里可以只有一个工位，也可以没有分工）；本路只提供确定性的事实核验与生命周期
管理：谁有权、谁拥有哪些文件、谁依赖谁、谁接手、何时回收、用哪条资源。
提案不产生任何新权限。

## 3. 动态工位生命周期

| 阶段 | 操作 | 关键核验 |
|---|---|---|
| 目标授权 | `open_goal(goal, generation, envelope)` | 信封必须列出正式授权席位与允许动作；写入范围、禁写路径；`allowPaid` 只能为 false |
| 生成 | `apply_proposal` | 整份提案原子落地；工位不得冒用正式席位 id；授权席位须在信封内；动作须在信封内且该正式席位 `permits`；审查类动作必须指明作者且不得同席自审、审查者不得拥有作者文件；属主路径安全、在写入范围内、不与任何未终结工位（含 proposed）重叠；依赖不成环；单目标工位数受信封与上限约束；`proposalId` 幂等 |
| 激活/授权资源 | `activate` | 依赖工位完成、所需产物已上板，否则 `waiting`；按第 6 节选资源；无合规资源则等待，不越权降级 |
| 执行 | `bind_process`、`heartbeat`、`check_write` | 真实子进程绑定 PID + 启动时刻（防 PID 复用）；执行者每次写文件前核对属主 |
| 调整 | `adjust` | 改职责、属主、授权席位、动作、依赖；重新做同样的冲突与权限核验；`generation+1` 并保留前值 |
| 扩缩容 | `resize(add, remove)` | 扩容走提案核验；缩容撤销并回收 |
| 交接 | `offer_handoff` / `accept_handoff` | 见第 5 节 |
| 完成 | `complete` | 产物必须在属主范围内且真实存在于磁盘，记录 sha256，可登记为共享板产物；释放属主与容量；唤醒等待者 |
| 失败/不明 | `fail(result_known)`、`reconcile` | 已知失败即回收；结果不明进入 `needs_reconcile`，锁保留，不自动重放；核对须给证据，`retry` 只在证明无副作用后允许 |
| 撤销/过期/解散 | `retire`、租约过期、`dissolve` | 终止真实进程组（SIGTERM→SIGKILL），释放属主与容量，零常驻 |

状态：`proposed → active|waiting → done|failed|handed_off|revoked|expired`，
以及 `needs_reconcile`。终结态不再持有属主锁或进程。

## 4. 上下文编译与共享板

- 共享板是目标内的公开事实流，条目类型 `fact/artifact/decision/question/progress/warning`，
  可带 `audience`（只给指定工位）、`artifactId`、路径与磁盘 sha256。疑似密钥形状的文本拒收。
- `compile_context(station)` 为单个工位编译**最小充分上下文**：目标代次、本工位职责/交付物/
  属主/可读范围/授权席位与动作、写入边界；交接包；直接依赖工位的产物；指向自己或公开的板条目。
  默认预算 3072 字节（与 Context Compiler ≤3KB 注入一致），按优先级装入，超出部分计数为 `omitted`，
  输出带 `digest` 便于第 5 路判断现场是否变化。
- 板条目超过 `boardWindow` 时截尾，防止无限积累。

## 5. 任务接力协议（genorg.handoff.v1）

1. 来源工位（或宿主）`offer_handoff(from, to, packet)`：packet 含 `completed[{path, sha256}]`
   （磁盘缺失或摘要不符即拒绝）、`remaining`、`unknownCalls`、`notes`、`intentGeneration`。
   旧意图代次的交接被拒。
2. 只有指定接替者能 `accept_handoff`。接受时原子地：把来源属主转移给接替者（转移前再查冲突）、
   把指向来源的依赖改接到接替者、停止来源仍存活的进程、来源终结为 `handed_off` 并记录 `successor`。
3. `unknownCalls` 原样随包交给接替者，接替者不得重放。
4. 接替者激活时，其编译上下文第一优先包含交接包，因此新会话无需用户重新解释。
5. 依赖来源工位的下游，在接替者完成时视为依赖满足。

## 6. 面向 8GB 单机与配额约束的资源选择

`_select_resource` 顺序过滤，任一不满足即等待：

1. 容量槽：同时占用的活跃工位 < `maxConcurrentStations`（默认 8）。
2. 内存：已预留 + 本工位申报 ≤ min(`memoryBudgetMb`=6144，信封 `memoryBudgetMb`)；
   并读取宿主 `/proc/meminfo` 的 MemAvailable，低于需求 + 512MB 时不启动。
3. 资源条目：状态 ready；`paid` 必须明确为 false（付费一律拒绝，本模块不能放开）；
   模型来源须在信封 `allowedSources` 内（本地函数/进程除外）；配额池未被阻塞、剩余配额 > 0；
   能力覆盖工位所需；过重资源排除。
4. 排序：指定偏好 → 本地确定性能力优先于模型调用 → 免费 → 成本低 → 内存小。

不新建常驻调度线程：过期与失联检查在每次操作加锁时顺带执行，或由宿主显式 `reap()`。
进程退出但尚未报告时，给宿主 `reportGraceSec`（默认 30s）收取结果；超期或
`reap(force_dead=True)` 才判 `needs_reconcile`。

## 7. 对外数据契约

状态文件 `organization-state.json`（schema `genorg.organization.v1`）+ 追加事件
`organization-events.jsonl`（单调 `seq`）。所有写操作 `flock` + 原子替换，崩溃可恢复。

- **来自第 1 路（内核）**：`open_goal` 的信封；提案
  `{proposalId?, intentGeneration?, rationale?, stations:[{key, responsibility, authoritySeat, actions,
  owns?, reads?, capabilities?, memoryMb?, reviewOf?, needs?, deliverable?}], relations:[{from, to,
  kind: depends_on|reviews|shares_context|relays_to}]}`。`key` 可为中文等 Unicode。
- **来自第 3 路（执行环境）**：资源清单 `[{id, kind: local-function|local-process|model|..., sourceId,
  paid, quotaPool?, quotaRemaining?, capabilities, memoryMb, costMicros?, status}]`，通过
  `configure(resources=...)` 注入；执行者写文件前调用 `check_write(station, path)`。
- **给第 4 路（前端）**：`snapshot(goal)`，契约名 `genorg.org.contract.v1`，含 revision、目标信封、
  工位（状态、职责、属主、资源、PID、接替关系、产物）、关系、交接、共享板近 200 条、
  资源占用（活跃工位、活跃进程、预留内存、宿主内存）。界面只投影，不推断。
- **给第 5 路（连续性）**：事件日志与 snapshot 足以在新进程中恢复现场；`compile_context`
  的 `digest` 标识某工位所见上下文；`needs_reconcile` 是需要核对的未决事实。

## 8. 实现与验证

- `backend/genorg/organization.py`：编排器（仅标准库）。
- `backend/genorg/runner.py`：真实本地执行者进程与宿主驱动；`snapshot` 子命令供其他路读取。
- `backend/genorg/test_organization.py`：14 项真实运行测试（真实子进程、真实文件、真实 kill）。

```
cargo build --release --manifest-path backend/core-rust/Cargo.toml   # 让正式席位权限走 Rust 单判定
python3 -m unittest backend/genorg/test_organization.py -v
```

## 9. 限制（如实）

- 执行者是本地确定性脚本进程，用于证明组织机制真实运转；尚未接入真实模型调用，
  因此没有“生成式组织比单模型更省”的效果证据。
- 资源清单由调用方提供，本模块不探测供应商连通性，也不直接读写 D 阶段预算账户；
  集成时应由第 3 路/既有预算关口提供真实的 ready、配额与付费事实。
- 未接入现有后端 HTTP/SSE 或前端；尚未与其他四路集成。
- 正式席位权限在 Rust 判定核存在时走生产路径，否则退回同文件 Python 原判定。
