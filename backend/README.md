# 工程控制台后端

多 Agent 工程控制台的后端脚本集：会话收集、额度读取、Orca 状态、费用归因、
上下文水位巡检与自动压缩、频道任务树与待我定队列、消息桥、巡检自愈、工具包。

只含代码和示例数据，不含真实记录、密钥、账号。路径、项目名、模型名均为示例，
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
  - `orca/acp_client.py` 需要本机装好各家 CLI（OpenCode/Gemini/Qoder CN/
    mcode 本体 ACP，Codex/Claude Code 经 Apache-2.0 适配器）；
    只切便宜/免费模型，切不成不发 prompt，权限请求一律拒绝。
  - `orca/feishu_bridge.py` 可选装飞书官方 SDK `lark-oapi`（MIT）；
    凭证只走环境变量，未装/未绑明标待绑。
  - `orca/cost_ccusage.py` 需要 Node 的 `npx` 拉 ccusage（MIT，
    遥测已关 `CCUSAGE_TELEMETRY_DISABLED=1`）；跑不通时估算层明标失败，
    token 真账不受影响。

## 数据目录

`*-live.json`、队列、日志默认落 `backend/data/`，`CONSOLE_DATA_DIR` 可改。
后端原子写（`.tmp` + `os.replace`），前端读不到半截文件。

## 目录与怎么跑

### collector/ 会话与审批收集
- `collector.py [--out PATH] [--watch 秒] [--max-age-hours 168]`：只读各 Agent
  日志/DB/注册表 + hook-inbox → `sessions-live.json`。
- `hook_receiver.py <agent>`：hook 调用入口；PermissionRequest 落 pending 卡等
  `decisions/<id>.json`，超时无输出退出（绝不擅自 allow）。`CONSOLE_HOOK_HOLD_SEC` 默认 300。
- `install_hooks.py`：追加 hook 到各 Agent 配置，默认 dry-run，`--apply` 才真改
  （改全局配置须用户点头，先备份、幂等）。
- `test_hook_closed_loop.py`：模拟 payload 审批全闭环实测，不装全局 hook。

### hud/ 额度与消息
- `quota.py`：经连接器代理只读各厂家额度 → `hud/quota.json`。
- `agent_mcp.py`：stdio JSON-RPC MCP，`send_message/list_messages/reply_message`，
  投递落同目录 `messages.jsonl`。

### orca/ 刷新、巡检、上下文水位、ACP、费用账
- `refresh.py [--status|--start-watch|--stop-watch]`：一键刷
  quota→collector→orca→cost→context→接线清单；清单盖快照 seq/心跳。
- `refresh_orca.py [--db PATH] [--out PATH]`：只读直读 Orca `orchestration.db`
  （`ORCA_DB`）→ `orca-live.json`；服务在跑与否靠进程表实测。工作线为示例值
  （文件头 `LINES`），改成自己的。
- `watchdog.py --once|--watch [秒]|--ensure|--stop|--status|--reset-line 线名`：
  线路巡检自愈状态机（借 Supervisor 机制）：每线
  RUNNING/BACKOFF/HEALING/FATAL，退避 30→600s 封顶，连续失败 5 次进
  FATAL 写 `pending-decisions.json` 待我定、停自动拉起，修好自动销项；
  collector 心跳判假活；状态落 `watchdog-state.json` 跨重启不丢。
- `snapshot_guard.py`：快照防过期装活。生产者 `stamp()` 盖单调 `seq` 加
  `generated_at` 加 `collector_heartbeat_at`；消费端 `SnapshotGate`/
  `validate_snapshot` 拒收旧 seq、重放、生成时刻倒退与心跳太旧。
- `health.py [--rotate|--show]`：日志 copytruncate 轮转（保留 3 代，
  messages/cost-ledger 永不轮转）加 `health-live.json` 聚合一句话结论。
- `backup.py [--once|--force|--verify|--drill|--status|--restore-to DIR]`：
  数据目录白名单小时快照，sha256 对账，密钥类文件永不收，
  恢复只许写到显式空目录。
- `acp_probe.py [--model 免费模型] [--timeout 秒]`：ACP 真打通探针（OpenCode 一家）。
- `acp_client.py [--only 家] [--no-prompt]`：通用 ACP 客户端六家真探
  （手写 JSON-RPC stdio，协议 Apache-2.0，未复制 SDK 代码）：
  initialize → session/new → 切便宜/免费模型校验 → session/prompt →
  流式收 `agent_message_chunk`；权限请求一律拒绝；结果写 `acp-live.json`
  （真实记录不进公开仓，形状见 `examples/acp-live.example.json`）。
  5/6 全通，Claude 卡登录，证据 `ACP-REPORT.md`；`test_acp_client.py` 离线真测。
- `sse_server.py`：AG-UI 词表（MIT）SSE 推送替轮询。快照/JSON Patch 增量/
  heartbeat/Last-Event-ID 续传/gap resync。**已接线（2026-12-15）**：
  控制台服务端 `waitLiveEvents` 持宿主 EventSource 长等、前端收到事件
  立即刷 live/队列（推送通时轮询降为 60 秒安全网，SSE 断了明标
  「20 秒轮询兜底」不冒充推送）；watchdog 新增 sse 线（进程保活 +
  /healthz 探活 + seq/heartbeat/scan 假活判定，崩了自动拉起）。
- `outbox.py` + `send_outbox.py`：五态发件箱（借 pg-boss MIT 状态机 +
  NATS JetStream Apache-2.0 租约 ack，sqlite3）。退避/租约 fencing/
  死信重投/幂等键。**已接线（2026-12-15）**：控制台发送先落
  message_queue 五态（queued/sending/delivered/failed/dead，队列板
  五态计数 + 死信重投/确认/丢弃），宿主发送走 `send_outbox.py`
  enqueue→claim→投递→ack/nack，`outbox-live.json` 供巡检读计数。
  真测 `test_sse_outbox.py` + `test_send_outbox.py` + `test_sse_watchdog.py`。
- `task_state_machine.py [--db PATH] list|next|recover`：任务树状态机
  （借 BullMQ MIT + DBOS MIT 去重思想）。优先级/父等子/退避/暂停取消整枝/
  幂等键/检查点/租约 recover，桥接 `channels/channel_tasks.py`。
  **前端调度视图未接线。** 真测 `test_task_cost.py`。
- `feishu_bridge.py`：飞书官方 SDK（lark-oapi，MIT）长连接准备层。
  凭证只走环境变量，未绑明标待绑；**待扫码建应用后真收发。**
- `webrtc_lan.py` + `webrtc_peerjs.html`：局域网 WebRTC 信令（配对码+
  长轮询，PeerJS MIT 页面片段；coturn BSD 只预留 ICE 注入未部署）。
  信令回环真测通，**真设备直连未验。** 合测 `test_feishu_webrtc.py`。
- `context_guard.py --once|--read-only|--probe agent:sessionId|--compact agent:sessionId [--force]`：
  **上下文水位真读 + 自动压缩巡检**。逐家读会话记录算真实 `contextTokens`
  （累计用量不算水位）；过线且 idle 自动压缩（worker 子进程不阻塞巡检），
  running 排队等 idle，超费用闸/不支持自动/压缩失败出审批卡，闲置太久只归档
  收起不删数据。策略在数据目录 `context-policy.json`（首次自动生成，示例见
  `examples/context-policy.example.json`）；批准决定写 `context-approvals.json`：
  `[{"id":"...","decision":"approve|skip","at":"..."}]`。
  Claude 压缩命令 `CLAUDE_COMPACT_CMD`（默认 `claude`），单次硬顶与单日上限在 policy。
- `cost_refresh.py [--out PATH]`：跑 `scripts/cost_by_person.py` 并并入
  token 真账、金额层与 ccusage 估算层 → `cost-live.json`（盖快照 seq）。
- `cost_ledger.py [--collect] [--summary] [--aggregate [--by person|model|day|all] [--csv PATH]]`：
  token 真账层。会话累计做差落 `cost-ledger.jsonl`（增量/历史快照/重置明标，
  幂等），压缩观察行不计入合计；聚合按人/模型/日，估算/源记录/实付分开标，
  实付无账单接入恒 null。真实 `cost-aggregate.csv` 不进公开仓，
  形状见 `examples/cost-aggregate.example.csv`。
- `cost_amount.py [--config PATH]`：金额口径层。订阅月费摊销、按量实价、
  credits 折算、免费记 0；估算明标，待填渠道金额 null 不编。
  真实配置放数据目录 `cost_config.json`（不进公开仓），
  仓内只有 `cost_config.example.json` 示例骨架。
- `cost_ccusage.py [--force]`：ccusage（MIT）估算层。读本地 CLI 日志
  按日×模型灌估算账行（`cost_source=price_map_estimate`，
  不计入 token 合计防双计，6 小时节流，幂等）。
- `price_map.json`：本地价格表骨架，ccusage 跑不通时的兜底估算口径；
  无价模型明标无价，不编价。
- `test_lowrisk_upgrade.py`：状态机/快照 seq/ccusage 账/ACP 守卫单元测试，
  `python3 -m unittest test_lowrisk_upgrade -v`（在 `backend/orca/` 下跑）。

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
- `feishu_bot.py check|send|parse-event`：凭据只从环境变量读。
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
- `acp_client.py`：5/6 家真通；Claude 卡登录（未登录 Anthropic），
  控制台前端接入 ACP 未接线。
- SSE/outbox 三件接线已做（2026-12-15）：前端 SSE 推送替 20 秒轮询
  （断线明标轮询兜底）、发送走 outbox 五态、SSE 纳入 watchdog 巡检
  （9 线全通，含 sse 线 healthz/heartbeat 真探）。任务页读任务树
  状态机仍未接线。
- `feishu_bridge.py`：待扫码建应用填凭证，真收发未验。
- `webrtc_lan.py`：信令回环通，真设备数据通道未验，TURN 未部署。

## 借鉴来源与许可证

只借机制与协议、不整套换后端；已落地与规划借鉴分开标，
红线：AGPL/ELv2/无许可证/非商业不部署不抄，各项目 enterprise/ee 目录不碰。

| 借鉴对象 | 许可证 | 借什么 | 落地状态 |
| --- | --- | --- | --- |
| ACP（Agent Client Protocol）官方协议与 Python SDK | Apache-2.0 | JSON-RPC stdio 协议面：initialize / session/new / session/prompt / session/update 流式通知 / 权限回调 | 已落地六家真探：`backend/orca/acp_client.py` 手写客户端（未复制 SDK 代码）5/6 全通（OpenCode/Gemini/Qoder CN/mcode/Codex），Claude 卡登录；证据 `ACP-REPORT.md`；前端接入未接线 |
| ACP 适配器 codex-acp / claude-agent-acp（@agentclientprotocol） | Apache-2.0 | 本体无 ACP 的 Codex/Claude Code 经适配器接 ACP | 已落地：Codex 经适配器真通，Claude 经适配器通道通卡登录；适配器为外部安装件，不在仓内 |
| ccusage | MIT | 读本地 CLI 日志按日×模型出 token 分型与价格表估算 | 已落地：`cost_ccusage.py` 经 `npx` 调用（不复制其代码）灌估算账行，`cost_source=price_map_estimate` 明标估算、不是实付 |
| Supervisor | BSD | 进程状态机与重启预算机制（BACKOFF/FATAL） | 已落地机制：`watchdog.py` 每线 RUNNING/BACKOFF/HEALING/FATAL，连续失败 5 次进 FATAL 写待我定；只借状态机，不复制代码 |
| pg-boss | MIT | 任务状态机：五态 + 租约 + 死信 | 已落地机制：`outbox.py` 五态发件箱真测全过（只借机制不引依赖）；发送已走 outbox 五态接线 |
| NATS JetStream | Apache-2.0 | ack-wait 租约、超时重投、max-deliver 死信 | 已落地机制：`outbox.py` 租约 fencing + 过期回收真测全过；发送接线同上 |
| AG-UI | MIT | 事件词表 + SSE 推送、断线续传 | 已落地机制：`sse_server.py` 快照/增量/heartbeat/Last-Event-ID 续传真测全过；前端推送与 watchdog sse 线已接线 |
| BullMQ | MIT | 队列状态机（优先级/插队/暂停/取消/父等子） | 已落地机制：`task_state_machine.py` 真测全过，与 channel_tasks 桥接不换其存储；前端调度视图未接线 |
| DBOS | MIT | 崩溃续跑去重：幂等键 + 步骤检查点 | 已落地思想：`task_state_machine.py` 幂等提交/检查点/租约 recover，未引入其库 |
| LiteLLM 价格表机制 | MIT（enterprise 目录除外） | 价格表组织方式 | 只借机制：本地 `price_map.json` 骨架，无价明标不编；不装网关 |
| summarization（pydantic-ai 生态） | MIT | 压缩预警/工具对保护/摘要失败降级机制 | 规划借鉴：上下文守卫补强时借机制 |
| PeerJS | MIT | WebRTC 数据通道封装 | 已落地页面片段 `webrtc_peerjs.html` + 自写局域网信令 `webrtc_lan.py`，信令回环真测通；真设备直连未验 |
| coturn | BSD | 跨 NAT TURN 中继 | 规划借鉴：只预留 ICE 配置注入，未部署，不假装有中继 |
| 飞书官方 SDK lark-oapi | MIT | 长连接收事件（免公网回调） | 已落地准备层 `feishu_bridge.py`（可选依赖，凭证走环境变量）；待扫码建应用后真收发，未绑不假装通 |

