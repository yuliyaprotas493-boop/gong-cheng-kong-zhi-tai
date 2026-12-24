# 验证证据（verification-evidence）

## 1. 修改前后测量对照

**修改前（baseline）**：已运行

```
python3 scripts/stage-f-backend-perf-measure.py --cycles 4 --label baseline
```

稳态（cycles 2..N 平均）结果（来源 `.stage_e_logs/env-15-0.stdout.txt`、`env-46-0.stdout.txt`）：

| 指标 | baseline 稳态均值 |
|---|---|
| directChildSpawns | 13.0 |
| totalDescendantSpawns | 19.0 |
| opencode 探测次数 | 1 |
| open 次数 | ~521–655 |
| listdir 次数 | ~74–86 |
| context-log.jsonl 每轮新增字节 | ~124 B（首轮 440 B） |
| 单轮耗时 | ~4.9–5.0 s |
| 峰值 RSS | ~185.7 MB |

逐轮明细：

```
1 rc 0 ok True direct 14 total 22 probe 1 open 655 listdir 86 logB 440 wall 4.897
   cmds {'context_guard.py': 1, 'publish_web.py': 7, 'bot_quota.py': 1, 'tasks_live.py': 1,
         'advisory_live.py': 1, 'supervisor_liveness_live.py': 1, 'console-core snapshot': 1,
         'heartbeat_projection.py': 1}
2 rc 0 ok True direct 13 total 19 probe 1 open 521 listdir 74 logB 124 wall 5.03
```

**修改后（candidate）**：**未运行**。因为本次会话未对后端代码做出任何修改（见 `patch-summary.md`），
候选区与基线完全一致（`git status --porcelain` 为空），修改后测量无意义，故未执行。

## 2. 运行过的测试及结果

**本次会话未运行任何单元测试。** 原因同上：没有代码改动需要回归验证。

建议在实施 `patch-summary.md` 中的修改后运行：

```
cd backend/orca && python3 -m unittest test_snapshot_runtime test_snapshot_stream
```

以及与 `context_guard.py` / `publish_web.py` 相关的既有测试。

## 3. 结论

- 基线测量已完成并记录，可作为后续实施的对照基准。
- 代码修改、修改后复测、回归测试均**未完成**，因此本交付不声称任何性能改进已生效。
- 审计结论（三类热点的位置与根因）见 `audit-report.md`。
