# 修改说明（patch-summary）

## 实际做出的后端代码修改

**本次会话未对后端代码做出任何修改。** 候选区 `git status --porcelain` 为空，无新增/修改/删除文件
（见第 47 步输出：`=== diff vs baseline ===` 后无内容）。

## 原因说明（如实记录）

本目标跨会话接手，接手时步=5，已记录节点 `baseline-measure`。在剩余步数内完成了：

1. 基线测量（`scripts/stage-f-backend-perf-measure.py --cycles 4 --label baseline`）并记录稳态均值；
2. 对 `backend/orca/snapshot_loop.py`、`backend/orca/context_guard.py`、
   `backend/orca/snapshot_runtime.py`、`backend/hud/publish_web.py` 的热点定位与根因分析
   （详见 `audit-report.md`）。

但在预算耗尽前未能完成「修改 → 复测 → 回归测试」的闭环，因此**没有提交未经复测的代码改动**，
以避免引入未验证的行为变化（硬约束要求不得改变对外可观察行为与数据语义）。

## 建议的最小安全修改（待实施，未落地）

以下为基于审计结论的最小改动方案，均满足「缓存/退避有上限、条件变化可恢复、失败如实标记」约束：

### 1. `backend/orca/context_guard.py` — `log_event()` 日志上限（热点 3，低风险）

在 `log_event()` 追加前检查 `LOG_F` 大小，超过阈值（如 1 MB）时轮转为 `context-log.jsonl.1`
（保留 1 个旧文件，总占用有上限）。不改变事件内容与语义，失败仍如实记录。

### 2. `backend/orca/context_guard.py` — `read_opencode()` / `load_state()` 跨轮缓存（热点 2，低风险）

以文件 `mtime` + `size` 作为缓存键，命中则复用上次解析结果；`mtime`/`size` 变化即失效重读。
缓存仅存于进程内（`snapshot_loop.py --once` 每轮为新进程时无效，需在常驻循环进程内持有），
因此对 `--once` 测量无影响，但对常驻 30s 循环有效。

### 3. `backend/orca/context_guard.py` — `opencode_models()` 失败退避（热点 1 的探测部分，中风险）

失败后记录失败时间戳，在退避窗口（如 5 分钟，有上限）内跳过探测进程派生；窗口到期或
`opencode` 可执行文件 mtime 变化时恢复探测。失败状态仍如实写入日志与返回值，不伪装成功。

### 4. `backend/orca/snapshot_loop.py` — `publish_web.py` 多次调用合并（热点 1，高风险，**不建议本轮改**）

每轮 7 次 `publish_web.py` 调用是最大派生来源，但合并需要改动发布协议与各投影生产者的调用契约，
涉及 `tasks_live.py` / `advisory_live.py` / `supervisor_liveness_live.py` / `heartbeat_projection.py`
的产物格式与失败语义，风险高，需配套测试后再实施。

## 未修改的文件

- `backend/orca/snapshot_loop.py`（未改）
- `backend/orca/context_guard.py`（未改）
- `backend/orca/snapshot_runtime.py`（未改）
- `backend/hud/publish_web.py`（未改）
- `src/` 前端（未改，符合约束）
