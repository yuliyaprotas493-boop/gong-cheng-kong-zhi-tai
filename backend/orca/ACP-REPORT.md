# ACP 六家真探报告

真测时间: 2026-12-15 04:24–04:25 UTC (12:24–12:25 上海)。状态文件 `acp-live.json`,
客户端 `acp_client.py`, 离线测试 `test_acp_client.py` (11 例全过)。
每家真发: initialize → session/new → 切便宜/免费模型校验 → session/prompt
「只回复 ok」→ 收流式 agent_message_chunk。权限请求一律拒绝 (本轮六家均未发
权限请求, permissionRequests=0; 拒绝逻辑由离线假 agent 测试覆盖)。

## 结果: 5/6 全通, Claude 卡登录

| 家 | 真实入口 | 结果 | 耗时 | 模型 | 证据 |
|---|---|---|---|---|---|
| OpenCode | `opencode acp` (本体, help 明示) | ✅ 通 | 15.83s | opencode/subq-savant-1.4-free (强制免费, 切不成不发 prompt) | agent OpenCode 2.4.5, 流式回 `ok`, end_turn |
| Gemini CLI | `gemini --acp --skip-trust -m gemini-3.5-flash-lite` (本体, help 明示 --acp) | ✅ 通 | 5.40s | gemini-3.5-flash-lite (API Key 免费档) | agent gemini-cli 0.73.0, 流式回 `ok`。首探用 gemini-3.5-flash 撞 429 当日免费额度耗尽, 换 flash-lite 即通 |
| Qoder CN | `qoderclicn --acp` (本体, help 未列此参数, 真发 initialize 实测通) + `QODERCN_CONFIG_DIR=~/.qoder-cn-fresh` | ✅ 通 | 9.49s | auto (CN 订阅默认) | agent qoder-cli-cn 1.1.96, 流式回 `ok`, end_turn |
| MiniMax mcode | `mcode acp` (本体, help 明示) | ✅ 通 | 14.31s | minimax/MiniMax-M3.1-Flash (订阅快档默认) | agent minimax-code 0.8.8, 流式回 `ok`, end_turn |
| Codex | 本体无 ACP (help 无 acp) → `codex-acp` 适配器 | ✅ 通 | 9.18s | gpt-6.1-terra (ChatGPT 登录态默认, 无 mini 档可选) | agent @agentclientprotocol/codex-acp 2.15.0, 流式回 `ok`, end_turn |
| Claude Code | 本体无 ACP (help 无 acp) → `claude-agent-acp` 适配器 | ⚠️ 通道通, 卡登录 | 1.85s | 自动切到 haiku 档后 prompt 报 `-32000: Authentication required` | initialize + session/new 均通 (agent @agentclientprotocol/claude-agent-acp 0.117.1); 本机 `claude auth status` = 未登录, 未注入中转钥匙 (不烧中转)。给它 Anthropic 登录/API Key 即可通 |

## 借鉴与许可证 (只用 Apache/MIT/BSD, AGPL 不碰)

- 协议手写零依赖: ACP = newline-delimited JSON-RPC 2.0 stdio, 沿用
  acp_probe.py 已验证做法升级为通用客户端; 官方 SDK
  agent-client-protocol 为 Apache-2.0, 后可换, 协议面一致。
- Codex 适配器 `@agentclientprotocol/codex-acp` 2.15.0, Apache-2.0
  (npm 实查 license 字段), 已装 /usr/bin/codex-acp。旧包
  @zed-industries/codex-acp 已 deprecated 迁此包, 未用旧包。
- Claude 适配器 `@agentclientprotocol/claude-agent-acp` 0.117.1,
  Apache-2.0 (npm 实查), 已装 /usr/bin/claude-agent-acp。

## 省钱口径

- OpenCode 强制免费模型并校验 currentValue, 切不成绝不发 prompt。
- Gemini 走官方 API Key 免费档 flash-lite (Key 只进子进程环境, 不打印不落盘)。
- Qoder CN / mcode / Codex 走各自订阅, 每家只发一句探活。
- Claude 未登录直接如实报卡点, 没拿中转钥匙烧钱探。
- 模型选择策略: 有 flash/mini/lite/free/haiku 档自动切便宜档, 绝不往贵了切。

## 用法

```
python3 acp_client.py                 # 六家全探, 写 acp-live.json
python3 acp_client.py --only gemini   # 单家重探, 合并进 acp-live.json 不冲其他家
python3 acp_client.py --no-prompt     # 只探到建会话+切模型, 不发 prompt
python3 -m unittest test_acp_client   # 离线测试 (假 agent, 不联网)
```

退出码: 0 至少一家通; 1 一家都没通。acp-live.json 每家含
ok/stage/sec/agent/currentModel/streamedText/stopReason/err, 控制台直接读。

## 待主协调处理

- Claude 要通需负责人定: 登 Anthropic 账号, 或授权给适配器注入哪把钥匙
  (中转钥匙涉及烧钱口径, 本轮没碰)。
- 本轮只改 acp* 文件 (acp_client.py / test_acp_client.py / acp-live.json /
  ACP-REPORT.md), 未碰其他后端文件, 未同步仓库, 等主协调统一同步。
  两个适配器装在 /usr/bin (npm 全局), 不在仓库内。
