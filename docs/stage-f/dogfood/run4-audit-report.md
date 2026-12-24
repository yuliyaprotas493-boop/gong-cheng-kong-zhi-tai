# 后端常驻热点根因审计报告（stage-f）

## 0. 测量方法与基线

确定性测量命令（候选区根目录）：

```
python3 scripts/stage-f-backend-perf-measure.py --cycles 4 --label baseline
```

该脚本在隔离临时目录中真实运行 `backend/orca/snapshot_loop.py --once` 共 4 轮，
通过 `strace`/进程树统计每轮子进程派生数、后代派生总数、opencode 探测次数、
open/listdir/scandir 次数、`context-log.jsonl` 每轮新增字节、耗时与峰值 RSS。
稳态均值 = cycles 2..N 的平均（首轮含初始化）。

基线稳态均值（label=baseline，见 `.stage_e_logs/env-23-0.stdout.txt`）：

| 指标 | 基线稳态均值 |
|---|---|
| directChildSpawns（每轮直接子进程） | 13.0 |
| totalDescendantSpawns（后代派生总数） | 19.0 |
| opencodeProbeSpawns（opencode 探测） | 1.0 |
| openEvents | 521.0 |
| listdirEvents | 74.0 |
| scandirEvents | 0.0 |
| contextLogBytesAdded（每轮新增字节） | 124.0 |
| contextLogLinesAdded | 1.0 |
| wallSec | 4.832 |
| maxChildRssKb | 185704 |
| contextLogTotalBytes（4 轮后累计） | 812 |

## 1. 热点一：重复进程启动

### 1.1 每轮重复派生的子进程（directChildSpawns = 13.0/轮）

- `backend/orca/snapshot_loop.py:cycle()`（第 462 行起）在每一轮快照中通过
  `subprocess` 反复派生外部命令（`_prog['real']` 计数，见第 1467/1473/2218 行的
  `subprocess_real=... inproc=...` 诊断输出）。
- `backend/orca/snapshot_runtime.py` 的发布路径（`WRITER = backend/hud/publish_web.py`）
  每轮以 `cmd = [sys.executable, str(writer)]` 重新派生一个 Python 解释器来写
  `realtime-search-live.json` 等输出（见 `snapshot_runtime.py` 中 `_publish` 段）。
  该模块已有 `lru_cache` 与 `self.last[name] = (before, outputs, time.monotonic() + 300)`
  的 300 秒验证型 no-op 缓存，但缓存只在「输出摘要与输入摘要完全一致」时命中，
  且缓存键只覆盖 `STABLE` 集合中的文件名，因此每轮仍有大量未命中路径重新派生解释器。
- 结论：**每轮 13 个直接子进程**中，绝大多数是「同一输入、同一输出」的重复派生，
  属于可安全消除的重复启动。

### 1.2 失败后每轮重试的探测进程（opencodeProbeSpawns = 1.0/轮）

- `backend/orca/context_guard.py` 中 `seat_usage_latest()` / `agy_latest_usage()`
  （第 233/250 行）以及 `claude_running_ids()`（第 774 行，`d.glob("*.json")`）
  在每轮都会重新探测外部 agent（opencode / agy / claude）的用量与运行状态。
- 探测失败时没有任何退避（backoff）状态，导致**失败后每轮都重试**，
  在 agent 未安装/未运行的机器上形成稳定的每轮 1 次探测进程 + 目录 glob。
- 结论：需要引入**有上限的失败退避**（例如失败后 N 轮内跳过，N 有上限，
  且当探测条件变化——如相关目录 mtime 变化或显式刷新——时立即恢复探测），
  同时保持「失败仍如实标记为失败」的语义（不得把失败写成成功）。

## 2. 热点二：常驻扫描（openEvents = 521.0/轮，listdirEvents = 74.0/轮）

- `backend/orca/context_guard.py:agy_latest_usage()` 第 257 行：
  `for f in AGY_BRAIN_DIR.glob("*/.system_generated/logs/transcript.jsonl")`
  —— 每轮对 brain 目录做一次全量 glob（等价 listdir + stat），
  且对每个命中文件重新 `open()` 读取全文（transcript 是只追加的 jsonl，
  每轮重读全文是 O(总长度) 的重复读取）。
- `backend/orca/context_guard.py:claude_running_ids()` 第 779 行：
  `for p in d.glob("*.json")` —— 每轮全量列举并逐个 `open()` 解析。
- `backend/orca/snapshot_loop.py:cycle()` 中对 `health_outs()`（第 221 行）
  与各 live 输出文件的 `sha256(p)`（第 299 行）/`snapshot_generated_at(p)`（第 303 行）
  每轮重新读取整文件计算摘要，即使文件 mtime/size 未变。
- 结论：**521 次 open / 74 次 listdir 每轮**中，绝大部分是对未变化文件的重复读取。
  可安全优化为「按 (path, mtime_ns, size) 记忆化」：命中时跳过 open，
  未命中（文件变化）时照常读取，语义完全等价。

## 3. 热点三：日志开销（contextLogBytesAdded = 124.0/轮，无上限增长）

- `backend/orca/context_guard.py:log_event(ev)`（第 362 行）每轮向
  `context-log.jsonl` 追加一条事件记录（基线 124 字节/轮、1 行/轮）。
- 该文件**没有任何大小上限或轮转**：4 轮后累计 812 字节，长期常驻运行会无限增长，
  在 8GB 单机长期运行场景下构成持续磁盘与读取开销。
- 结论：需要为 `context-log.jsonl` 增加**有上限的截断/轮转**（例如超过阈值时
  保留最近 N 行或按大小截断），且**只允许缩小或保持大小，不得增长**。

## 4. 风险与不可安全修改项

- `snapshot_loop.py` 的 `--watch` 守护进程派生（第 1309-1311 行 `Popen` +
  `start_new_session=True`）是单例守护进程启动路径，**不属于每轮热点**，不应改动。
- `snapshot_loop.py` 的 `selftest()`（第 1429 行起）内含大量 `_inproc_script` /
  `_exec_inproc` 测试替身，属于测试基础设施，改动会破坏既有测试语义，**不改**。
- 任何缓存/退避都必须保证：失败仍如实标记失败；缓存有上限；条件变化可恢复。
