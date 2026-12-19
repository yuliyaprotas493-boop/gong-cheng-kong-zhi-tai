# 工程控制台后端

多 Agent 工程控制台的后端脚本集：会话收集、额度读取、Orca 状态、费用归因、
上下文水位巡检与自动压缩、频道任务树与待我定队列、消息桥、巡检自愈、工具包。

只含代码和格式示例，不含真实记录、密钥、账号。路径、项目名、模型名均为格式示例，
接入时用环境变量改成自己的（清单见 `config.example.json`；脚本实际读环境变量，
不读该文件）。

## 依赖

- Python 3.10+，全部脚本纯标准库。
- 可选外部件（缺了如实报未接通，不假装）：
  - `hud/quota.py` 需要连接器代理模块 `dynamic_credentials`
    （`CONNECTOR_PROXY_BIN` 指向其目录）挂 surrogate 凭证；脚本不接触明文密钥。
    没有代理时各厂家返回 `ok=false` + `blocked/needs`。
  - `crewvela/` 与 `context_guard` 压缩执行会调用本机已装的各 Agent CLI，
    没装/没登录的成员调用即失败落盘。
  - `scripts/voice_local.py` 需要本地 Piper/Vosk；`feishu_bot.py` 需要飞书凭据
    走环境变量注入，无凭据明标未绑。

## 数据目录

`*-live.json`、队列、日志默认落 `backend/data/`，`CONSOLE_DATA_DIR` 可改。
后端原子写（`.tmp` + `os.replace`），前端读不到半截文件。

卫生守则（机械兜底在根 `.gitignore`）：`backend/data/` 下的运行产物
（sessions-live、quota-live、bot-quota-live、quota-hit-live、usage-limit-hits.jsonl、
handoff/、decisions/…）含真实会话标题、本机路径与账号额度，属个人数据，
**永不提交进公开仓**；样例形状看 `backend/examples/*.example.json`。
`backend/hud/quota.json`（真实额度读数）同样不入仓。

### 页面同源发布（额度台账/仪表盘怎么读到真数据）
前端 `src/api.ts` 同源 fetch `/bot-quota-live.json`、`/dashboard-live.json`、
`/sansheng-live.json`、`/realtime-search-live.json`。跑通后端后用
`backend/hud/publish_web.py` 把数据目录产物拷到同源根：

```bash
python3 backend/hud/publish_web.py            # -> public/（vite dev 直接生效）
npm run build && python3 backend/hud/publish_web.py --out public --out dist  # 同源双发 (--out 可重复)
python3 backend/hud/publish_web.py --check    # 巡检缺哪些（watchdog 可用）
```

public/ 下的拷贝被 .gitignore 挡住。注意 dist/ 里 build 带入的
health-live.json 只是构建时一次性快照、不会自己推进：服务 dist 时靠
snapshot_loop 每 30 秒一次调用 publish_web 同源双发 public+dist 持续供给
（唯一写者，心跳 healthOuts 逐目录明标 at/年龄），不要只在部署时拷一次。费用页圆环读的 snap.quota 字段目前由宿主
saveSnapshot 回写，仓内不做 quota-live.json→snap.quota 的形状转换——通道台账
一律以 bot-quota-live.json（`bot-quota/v2`）为准，读不到明标未接通。

## 目录与怎么跑

### collector/ 会话与审批收集
- `collector.py [--out PATH] [--watch 秒] [--max-age-hours 168]`：只读各 Agent
  日志/DB/注册表 + hook-inbox → `sessions-live.json`。
- `hook_receiver.py <agent>`：hook 调用入口；PermissionRequest 落 pending 卡等
  `decisions/<id>.json`，超时无输出退出（绝不擅自 allow）。`CONSOLE_HOOK_HOLD_SEC` 默认 300。
- `install_hooks.py`：追加 hook 到各 Agent 配置，默认 dry-run，`--apply` 才真改
  （改全局配置须用户点头，先备份、幂等）。
- `test_hook_closed_loop.py`：模拟 payload 审批全闭环实测，不装全局 hook。
- `realtime_search.py [--dir PATH] [--out PATH] [--events N] [--stdout]`：
  只读 realtime_watch 的账本（`sources.json`/`state.json`/`events.jsonl`/
  `pending.json`/`realtime-watch.pid`）→ `realtime-search-live.json`
  （schema `console-realtime-search/v1`）：每源最后查时间、状态、条目数、失败原因、
  推送 hub，最近变化事件（含页面 diff），常驻进程真在跑与否按 `/proc/<pid>/cmdline` 判定。
  状态目录由 `REALTIME_SEARCH_DIR` 指定（默认 `~/workspace/realtime-search`）。
- `test_realtime_search.py`：读账本、状态分类、事件尾部、陈旧 pid 等 7 项单元测试。
- `console-approval-plugin.js`：OpenCode v2 审批插件，与逐家 hook
  （Gemini BeforeTool、MiniMax 无 hook 走 ACP）共用同一收件箱；
  批准/拒绝真回写，approver 授权名单服务端校验，名单外拒绝。

### hud/ 额度与消息
- `quota.py`：经连接器代理只读各厂家额度 → `hud/quota.json`（真实读数，不入仓）。
  7 家只读，未注册厂家明标 pending 不编数。频道任务树/实时搜查的上屏位置见根目录《功能与真通状态.md》。
- `bots_map.py` + `bot_quota.py`：通道类型台账（11 条通道，类型/真测状态/操作入口）
  与 BOT 席位额度对照 → `bot-quota-live.json`（`bot-quota/v2`）。额度 stale（>900s）
  不出本轮结论；无额度/未注册与低额度同走换绑建议分支。席位判定核为 Rust
  `console-core bot-quota-check` 单判定（Python 只提取事实，二进制缺失
  fail-closed 席位 unavailable 明标，回滚 `BOT_QUOTA_RUST_CHECK=0`
  纯 Python 降级非等价明标，矩阵 `scripts/matrix-bot-quota.py`）。
- `publish_web.py [--out DIR ...] [--check]`：把数据目录白名单产物发布到页面
  同源根（--out 可重复多目录同源双发同一份字节），见「页面同源发布」。
- `test_channel_ledger.py`：台账 12 项单测（沙箱 `CONSOLE_DATA_DIR`）。
- `agent_mcp.py`：stdio JSON-RPC MCP，`send_message/list_messages/reply_message`，
  投递落同目录 `messages.jsonl`。

### orca/ 刷新、巡检、上下文水位
- `refresh.py [--status|--start-watch|--stop-watch]`：一键刷
  quota→collector→orca→cost→context→接线清单。
- `snapshot_loop.py [--once|--watch 秒|--start|--stop|--status|--selftest]`：常驻快照
  重产+发布循环（30s 一轮，只发 console-snapshot.json 到 public/，flock 单实例，
  心跳 snapshot-loop-live.json）；`refresh.py --start-watch/--stop-watch` 与 collector 同起同停，
  `--status` 汇总心跳与 healthOuts。health-live 每轮同源双发 public 与已存在的
  dist（SNAPSHOT_HEALTH_EXTRA_OUTS 可改/关），dist 不再停在构建时快照。
- `refresh_orca.py [--db PATH] [--out PATH]`：只读直读 Orca `orchestration.db`
  （`ORCA_DB`）→ `orca-live.json`；服务在跑与否靠进程表实测。工作线为示例值
  （文件头 `LINES`），改成自己的。
- `watchdog.py --once|--watch [秒]|--ensure|--stop|--status`：线路巡检自愈，
  过期自动重刷，连续失败退避。
- `context_guard.py --once|--read-only|--probe agent:sessionId|--compact agent:sessionId [--force]`：
  **上下文水位真读 + 自动压缩巡检**。逐家读会话记录算真实 `contextTokens`
  （累计用量不算水位）；过线且 idle 自动压缩（worker 子进程不阻塞巡检），
  running 排队等 idle，超费用闸/不支持自动/压缩失败出审批卡，闲置太久只归档
  收起不删数据。策略在数据目录 `context-policy.json`（首次自动生成，示例见
  `examples/context-policy.example.json`）；批准决定写 `context-approvals.json`：
  `[{"id":"...","decision":"approve|skip","at":"..."}]`。
  Claude 压缩经包装脚本执行：`CLAUDE_WRAP_SH`（默认 `~/.claude-wrap.sh`，谁接谁配），
  单次硬顶与单日上限在 policy。
- `cost_refresh.py [--out PATH]`：跑 `scripts/cost_by_person.py` → `cost-live.json`。
- `cost_amount.py` + `cost_config.example.json`：金额口径层（订阅月费摊销/
  按量实价/credits 折算/免费记 0），估算明标、待填渠道金额 null 不编；
  复制示例为数据目录 `cost_config.json` 填自己的实价/月费，`cost_amount.py` 结果并进
  `cost-live.json.amountAccount`。`cost_ledger.py`/`cost_ccusage.py`/
  `snapshot_guard.py`：token 真账采集、ccusage 估算层（节流、失败明标）、
  快照序号守卫。
- `acp_console_client.py`/`acp_client.py`/`acp_probe.py`：ACP 真会话
  （OpenCode 免费模型），权限卡落同一 hook 收件箱。
- `context_guard.py` 水位未知逐条 `unknownReason` 真因（api-error/空会话/
  窗口未知只有占比等），占比反推与可见下限明标估算。
- 测试：`test_amount_water.py`、`test_acp_client.py`。

### channels/ 频道任务树与待我定（新件）
- `channel_tasks.py`：频道有负责人（lead）与常驻指令；`@成员` 开头路由给该成员，
  否则归 lead，未知 @ 报错不静默改道。任务派生子任务成树，父等子收尾自动醒；
  分支级 resume/reassign/cancel；待我定队列收失败/提问/审批/接管/回复，
  审批与提问不可 dismiss 绕过。JSON 存储（`CHANNEL_TASKS_DB`），
  `export` 写 `console-attention.json`。`python3 channels/channel_tasks.py --help`
- `test_channel_tasks.py`：39 个单元测试。

### crewvela/ 真会话适配与队列桥
- `crewvela_adapter.py members|ask|group|handoff|template|daily|search`：
  成员名+消息 → 真 CLI 一问一答 → 落盘 JSONL。免费/订阅优先，付费中转不用，
  Claude Code 无订阅登录硬拒绝。模型名走环境变量（见 config.example.json）。
- `queue_bridge.py [--queue PATH] [--limit N] [--dry-run] [--allow-paid]`：
  读 `messages.jsonl` 未投递消息，@ 路由，回复 append 回队列并标 delivered；
  默认只放行免费成员。

### dispatch/ 免费模型派活
- `dispatch.py run tasks.json` / `status`：动态拉免费模型清单不写死，
  并发信号量、429 停车切桶。`DISPATCH_OWN_BUCKET`/`DISPATCH_EXCLUDE` 逗号分隔。

### evolution/ 纠错进化账本
- `evolve.py idea|verify|mistake|correct|recur|score|promote`：
  `ledger.jsonl` 只追加，积分汇总，纠错导出守则候选（人工确认才进守则）。

### toolkit/ 本地基础设施
- `agentctl.py`：时序事实（supersede 不覆盖）、模型路由+预算账本、任务扫描、
  反思、checkpoint/resume，单 SQLite（`AGENT_DB`）。模型池为示例值。
- `console_wire.py`：agentctl + evolution 账本 + quota → `console-infra.json`。
- `test_agentctl.py`、`test_console_wire.py`：单元测试。

### scripts/ 杂项
- `cost_by_person.py`：费用按人归因，只认真实账，分不清进 unknown，活动量不换算成钱。
- `browser_events.py emit|tail|scan-comms`：浏览器任务事件 JSONL。
- `feishu_bot.py check|send|parse-event`、`feishu_notify.py`/`feishu_bridge.py`：
  飞书单向通知，凭据只从环境变量读；未绑明标不假发，新卡只发一次
  去重在控制台侧。
- `proactive_todo.py`：扫描记忆/快照/守则未完成事项 → 待办 JSON。
- `skill_writer.py --slug ... --description ... --body-file ...`：技能落盘通道。
- `voice_local.py probe|tts|stt`：本机 Piper TTS + Vosk STT。

## 数据文件形状（示例，非真实记录；完整版在 examples/）

`sessions-live.json`
```json
{"schema":"console-sessions-live/v1","generatedAt":"2026-01-01T00:00:00Z",
 "counts":{"sessions":1,"waiting":0,"running":1,"byAgent":{"claude-code":1}},
 "sessions":[{"agent":"claude-code","sessionId":"example-session","title":"示例会话",
   "state":"running","lastActivityMs":0,
   "tokens":{"input":0,"output":0,"total":0,"costUsd":null}}],
 "waitingForYou":[],"sources":{},"capabilities":{},"quota":{}}
```

`quota-live.json`
```json
{"fetched_at":"2026-01-01T00:00:00+00:00",
 "providers":[{"provider":"example","ok":true,"lanes":[{"window":"weekly","used_pct":10}]}],
 "pending":{"other":"在安全通道注册连接器后重跑"}}
```

`context-live.json`
```json
{"schema":"context-live/v1","generatedAt":"2026-01-01T00:00:00Z","policy":{},
 "claudeSpendTodayUsd":0,
 "counts":{"sessions":1,"overLine":0,"archived":0,"approvalsPending":0,"unknownContext":0},
 "sessions":[{"agent":"claude-code","sessionId":"example-session","title":"示例会话",
   "model":"example-model","state":"idle","contextTokens":50000,"cumulativeTokens":90000,
   "windowTokens":200000,"usedPct":25,"overLine":false,"action":"none","actionNote":""}],
 "approvals":[],"log":[]}
```

`realtime-search-live.json`（realtime_watch 账本的只读摘要）
```json
{"schema":"console-realtime-search/v1","generatedAt":"2026-01-01T00:00:00Z",
 "daemon":{"running":true,"pid":1234,"startedAt":"2026-01-01T00:00:00Z"},
 "seq":2,"pending":0,
 "counts":{"sources":1,"ok":1,"noChange":0,"errors":0,"newEntries":1,"pageChanges":0,"hubPushes":0},
 "eventsTotal":2,"eventsShown":1,
 "lastCheckedAt":"2026-01-01T00:00:00Z",
 "sources":[{"name":"示例源","url":"https://example.com/feed","type":"feed","interval":600,
   "status":"ok","lastCheckedAt":"2026-01-01T00:00:00Z","items":10,"fails":0,
   "lastError":"","hub":"","stale":false}],
 "events":[{"seq":2,"at":"2026-01-01T00:00:00Z","source":"示例源","kind":"new_entry",
   "title":"示例新条目","link":"https://example.com/1","diff":""}],
 "errors":[]}
```

`cost-live.json` 与账本 `cost-ledger.jsonl`（一行一笔）
```json
{"generatedAt":"2026-01-01T00:00:00Z","byPerson":{"小明":{"costUsd":1.23}},"unknownCostUsd":0,"ledgerRows":1}
{"ts":"2026-01-01T00:00:00Z","who":"小明","model":"example-model","channel":"subscription","costUsd":1.23,"taskId":"t1","note":"示例"}
```

`messages.jsonl`（一行一条）
```json
{"id":"m1","from":"用户","to":"小明","text":"@gemini 你好","ts":"2026-01-01T00:00:00Z","delivered":false}
```

`console-attention.json`：`schema=console-attention/v1`，含
`needs_count/reply_count/counts_by_type/attention/channels/tasks`。

## 未真通 / 接入时自己补（明标）

- `hud/quota.py`：无连接器代理时全部 `ok=false`；未注册连接器的厂家接口
  未经真实凭证验证。
- `crewvela/`：成员 CLI 没装/没登录即失败落盘；模型名示例值须换自己的。
- `refresh_orca.py`：无 `orchestration.db` 时报错退出，不编数据。
- `collector` 能力表安装状态为占位，以本机实际为准；OpenCode 回写、ZCode
  跳回命令等未实测项代码内明标。
- `feishu_bot.py`：无飞书应用凭据只报未绑。
- `context_guard`：gemini/zcode 读不到真实上下文明标 `unsupported`；
  Qoder usage 为 0 时只有比例，note 如实标。
