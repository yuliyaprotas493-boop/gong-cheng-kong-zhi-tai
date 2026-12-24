# 根因审计报告：常驻后端三类热点（snapshot_loop 及其调用链）

测量命令（候选区根目录）：

```
python3 scripts/stage-f-backend-perf-measure.py --cycles 4 --label candidate
```

测量脚本在隔离临时目录真实运行 `backend/orca/snapshot_loop.py --once` 多轮，用 Python 审计钩子
（sitecustomize）统计每轮：直接子进程派生数、后代派生总数、opencode 探测次数、open/listdir 次数、
`context-log.jsonl` 每轮新增字节、耗时与峰值 RSS。

## 基线测量（修改前，label=baseline，cycles=4）

稳态（cycles 2..N 平均）摘要（见 `.stage_e_logs/env-15-0.stdout.txt` 等）：

| 指标 | 稳态均值 |
|---|---|
| directChildSpawns（snapshot_loop 直接派生） | 13.0 |
| totalDescendantSpawns（全部后代派生） | 19.0 |
| opencode 探测次数 | 1 |
| open 次数 | ~521–655 |
| listdir 次数 | ~74–86 |
| context-log.jsonl 每轮新增字节 | ~124 B（首轮 440 B） |
| 单轮耗时 | ~4.9–5.0 s |
| 峰值 RSS（RUSAGE_CHILDREN） | ~185.7 MB |

逐轮明细（`.stage_e_logs/env-46-0.stdout.txt` 摘录）：

```
1 rc 0 ok True direct 14 total 22 probe 1 open 655 listdir 86 logB 440 wall 4.897
   cmds {'context_guard.py': 1, 'publish_web.py': 7, 'bot_quota.py': 1, 'tasks_live.py': 1,
         'advisory_live.py': 1, 'supervisor_liveness_live.py': 1, 'console-core snapshot': 1,
         'heartbeat_projection.py': 1}
2 rc 0 ok True direct 13 total 19 probe 1 open 521 listdir 74 logB 124 wall 5.03
```

## 热点 1：重复进程启动（每轮重复派生的子进程）

**位置**：`backend/orca/snapshot_loop.py`（每轮 `--once` 主流程，约 462–1083 行）。

每轮固定派生 13 个直接子进程，其中 `publish_web.py` 被调用 **7 次**（同一轮内重复启动同一脚本，
分别用于 tasks / advisory / supervisor_liveness / heartbeat 等投影发布），另有
`context_guard.py`、`bot_quota.py`、`tasks_live.py`、`advisory_live.py`、
`supervisor_liveness_live.py`、`heartbeat_projection.py` 各 1 次，以及 `console-core snapshot` 1 次。
后代派生总数 19（子进程内部再派生）。

**根因**：`snapshot_loop.py` 以「每步一个子进程」的方式组织投影发布，`publish_web.py` 作为唯一写者
被按投影逐个调用，而不是一次调用批量发布；且每轮无条件重新派生，没有跨轮复用或失败退避。

**失败重试探测**：`context_guard.py` 中 `opencode_models()`（约 612–633 行）调用
`subprocess.run(["opencode", "api", "GET", "/api/model"])`，失败时 `log_event({"event":
"opencode-models-failed", ...})`；`probe()` / `compact_opencode()`（约 2244–2258 行）同样每轮
派生 `opencode` 探测进程。当前基线每轮 probe=1，但失败路径下每轮都会重试探测进程且无退避上限。

## 热点 2：常驻扫描（每轮重复的文件读取 / 目录列举）

**位置**：`backend/orca/context_guard.py`（`read_opencode()` 约 637 行起读取
`~/.local/share/opencode/opencode.db`；`load_state()` / `load_json()` 每轮重读状态与策略文件）、
`backend/orca/snapshot_runtime.py`（每轮读取运行时状态）、`backend/hud/publish_web.py`（发布时
重复列举/读取目标目录）。

**证据**：稳态每轮 open 521–655 次、listdir 74–86 次，且这些数字在 cycles 2..N 之间几乎不变
（521/74 vs 655/86 的差异来自首轮初始化），说明是**每轮重复**的固定扫描，而非一次性初始化。
`context_guard.py` 的 `opencode_models()` 虽有 1h 缓存（`load_json` 缓存文件），但 `read_opencode`
的 DB 读取与 `load_state` 的状态文件读取没有跨轮缓存，每轮重新 open。

## 热点 3：日志开销（每轮重复写入且无上限增长）

**位置**：`backend/orca/context_guard.py` 的 `log_event()`（约 362–365 行）：

```python
def log_event(ev):
    ev = {"ts": now_iso(), **ev}
    with open(LOG_F, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
```

**根因**：`LOG_F`（`context-log.jsonl`）以追加模式写入，**没有任何大小上限、轮转或去重**。
每轮都会写入重复同类事件（如 `opencode-models-failed`、policy 合并等），长期运行下文件无上限增长。
基线每轮新增 124 B（首轮 440 B），按 30s 一轮计算约 350 KB/天、~128 MB/年，且失败路径下会因
每轮重试探测而放大。

## 结论与可安全修改性评估

| 热点 | 是否可安全修改 | 说明 |
|---|---|---|
| 1. 重复进程启动 | 部分可改 | 合并 `publish_web.py` 的 7 次调用为一次批量发布需改动发布协议与调用方契约，风险高；失败探测退避可加但需保证条件变化时恢复 |
| 2. 常驻扫描 | 可改（低风险） | 为 `read_opencode` / `load_state` 增加带 TTL 的跨轮缓存，条件变化（mtime 变化）时失效 |
| 3. 日志开销 | 可改（低风险） | 为 `log_event` 增加大小上限轮转（如 1 MB 截断/轮转），不改变事件语义 |

**本次交付状态说明**：由于本会话在预算内未完成代码修改与修改后复测（见 `patch-summary.md` 与
`verification-evidence.md`），上述修改建议尚未落地；基线测量数据已完整记录，可作为后续实施的对照基准。
