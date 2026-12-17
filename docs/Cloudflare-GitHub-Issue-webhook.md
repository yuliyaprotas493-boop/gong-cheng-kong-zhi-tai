# Cloudflare GitHub Issue webhook 自助方案

## 当前状态

**本文件是方案和维护者交接说明，不代表功能已接通。**仓库目前没有 Cloudflare Worker 项目或本机 HTTP Pull 消费器；没有创建 Cloudflare Worker/Queue，没有注册 GitHub webhook，也没有真实宿主联调。现有 Python webhook 仍只能由可信 HTTPS 反向代理转发到本机 `127.0.0.1:8741/hooks/github/issues`。如果采用 Cloudflare 路径，需要先补齐并测试下面描述的桥接代码，再配置线上资源。

本方案不要求自建 Linux 主机，也不把用户电脑开放到公网。Cloudflare 只负责 HTTPS 入口和短期消息暂存；运行工程控制台的电脑通过出站 HTTPS 主动拉取事件，交给现有 Python 规划器与本机 SQLite 账本，提案仍由用户在控制台手动审核。

## 目标数据流

```text
GitHub issues.opened
  → Cloudflare Worker（校验原始请求体 HMAC、事件类型和固定仓库）
  → Cloudflare Queue（只暂存已验签事件）
  → 本机 HTTP Pull 消费器（出站请求；本地持久队列成功写入后才 ACK）
  → 现有 github_issue_queue / goal_intake / goal_planner / SQLite
  → 控制台「新目标 → 待启用提案」
  → 用户核对后手动登记
```

不能只部署 Worker 和 Queue：**本机拉取器是让云端事件进入现有账本的必要桥梁，目前尚未实现。**Worker 不应直接访问公网暴露的控制 API；不要把本机 `8741` 端口转发或开放给 Cloudflare。

## 维护者实施清单

### 1. 实现并测试两个代码部分

1. Worker 接收 `POST /hooks/github/issues`，限正文不超过现有 64 KiB 上限；使用原始请求字节校验 `X-Hub-Signature-256`；只接受配置仓库的 `X-GitHub-Event: issues` 且 `action: opened`；不记录 Issue 正文；入 Queue 成功后才回 `202`。
2. 本机消费者使用 Cloudflare Queues HTTP Pull API。每条消息在本机校验固定仓库、事件种类、签名与现有私有授权策略；调用现有 `github_issue_queue.enqueue(...)` 后才确认 Cloudflare 租约。失败时不确认/请求重试，不能把未落盘事件标为完成。
3. 继续使用现有 `github_issue_queue` 的本机持久队列、按仓库/Issue ID 去重、限次规划重试与隐私回执；最后调用现有 `goal_intake.process(..., "plan", ...)`。不得自动登记或派发目标。
4. 将拉取器作为显式可选启动模式接入 `goal_web.py`；没有 `--github-issues` 策略或缺少必需配置时必须启动失败，不得静默跳过。空队列轮询建议至少 60 秒一次，并提供可关闭的停止事件。
5. 为 Worker 增加 HMAC、仓库与事件过滤、超长正文、Queue 写入失败测试；为本机消费者增加消息解析、验签、成功 ACK、失败重试、重复投递去重和停止测试。完整验收前，不要将状态写为「真通」。

### 2. 配置 Cloudflare（免费优先）

在 Cloudflare 账户中准备 Workers Free 与 Queues Free 可用的账户。默认使用 Cloudflare 分配的 `workers.dev` 地址，不需要购买自定义域名。Worker 源码和 Wrangler 配置补齐后，再按 Wrangler 官方流程操作：

```sh
npx wrangler login
npx wrangler queues create orca-github-issue-events
npx wrangler secret put GITHUB_WEBHOOK_SECRET
npx wrangler deploy
npx wrangler queues consumer http add orca-github-issue-events
```

实际顺序以当前 Wrangler 提示为准；Queue 必须使用 **HTTP Pull** 消费者，而不是同时配置 Worker Push 消费者。部署后记下 Worker URL、Cloudflare Account ID 和 Queue ID。`wrangler secret put` 应交互输入密钥，不能把密钥写入参数、仓库或日志。

免费使用边界需在 Cloudflare 面板核对：Workers Free 有每日请求额度；Queues Free 包含每天 10,000 次操作，消息保留 24 小时。队列每条正常消息通常有写、读、删操作，重试和空队列拉取也可能增加读操作。若预计超出免费额度或面板要求升级/付费，不要继续；先让负责人确认预算。队列保留期和 Worker 限额以实施时 Cloudflare 官方页面为准。

### 3. 准备密钥与配置（不入仓）

| 配置名 | 保存位置 | 用途 |
| --- | --- | --- |
| `GITHUB_WEBHOOK_SECRET` | Cloudflare Worker Secret | 校验 GitHub 发来的原始 webhook 签名 |
| `CONSOLE_EVENT_SECRET` | 运行工程控制台的宿主安全环境 | 本机再次校验同一 webhook；值必须与 Worker secret 和 GitHub webhook secret 相同，现有启动逻辑要求至少 32 字符 |
| `CLOUDFLARE_ACCOUNT_ID` | 宿主安全环境/配置 | HTTP Pull API 的账户路径参数 |
| `CLOUDFLARE_QUEUE_ID` | 宿主安全环境/配置 | HTTP Pull API 的 Queue 路径参数 |
| `CLOUDFLARE_QUEUE_TOKEN` | 宿主凭据管理器 | HTTP Pull API 使用；需要 Queues Read 与 Queues Write 权限以读取并 ACK 消息 |
| 私有 `POLICY` | 现有宿主私有配置，权限 `0600` | 固定仓库、已授权频道、授权边界和到期时间；不能把授权或个人数据塞进 Worker 代码 |

Cloudflare Pull API Token 是账户级敏感凭据，部署者应尽可能缩小账户授权范围，只保存在运行控制台的可信电脑上。不要将 Worker token、签名 secret、Account ID 组合复制进仓库、GitHub Issue 或提交记录。

### 4. 配置 GitHub 与本机运行

1. 在目标仓库 Webhooks 设置新增 webhook：URL 为 `https://<部署 Worker 的主机名>/hooks/github/issues`；Content type 为 `application/json`；Secret 与上述密钥一致；事件只选 `Issues`。
2. 本机消费者应从安全环境读取 `CLOUDFLARE_ACCOUNT_ID`、`CLOUDFLARE_QUEUE_ID`、`CLOUDFLARE_QUEUE_TOKEN` 和 `CONSOLE_EVENT_SECRET`，再用原有 `CONFIG` 与私有 `POLICY` 启动 `goal_web.py` 的 Cloudflare Pull 模式。该启动参数要等本机拉取器实现后才可使用；目前不存在这个参数。
3. 保持 `goal_web.py` 只监听 `127.0.0.1`。控制台在线时提案进入原有「新目标」页面；控制台电脑离线时，Cloudflare 先保留消息，电脑恢复后再拉取。

## 风险与验收

- Cloudflare Queues 默认至少一次投递，消息可能重复且不保证顺序。ACK 必须发生在本机私有队列确认落盘之后；重复消息须由仓库/Issue ID 幂等处理。
- 免费队列最多保留 24 小时；本机授权默认提案 TTL 为 1 小时。若电脑离线导致事件在授权过期后才处理，必须让现有授权校验拒绝该事件，不能自动延长或绕过权限。
- Issue 正文会暂存在 Cloudflare。Worker 与本机日志不得输出正文、签名或 token；本机已有成功/失败回执不保留 Issue 正文。
- GitHub webhook/API 权限、Cloudflare 账户、Queue token 和真实 Worker URL 均需实施者具备相应权限。仓库连接器此前无法读取 webhook 设置，实际注册时需确认具备仓库管理权限。
- 验收至少包括：Worker 原始体签名正确/错误、错误仓库和非 `issues.opened` 拒绝、队列写入失败返回非 2xx、本机成功落盘后 ACK、断线/ACK 失败时重投不重复建案、授权过期拒绝、Queue 里不泄漏到日志、真实 GitHub 测试 Issue 最终只形成待审核提案且不自动登记。

**状态变更规则：**代码与模拟测试通过，只能说桥接代码已就绪；Worker 实际部署、Queue Pull 可读、GitHub webhook 收到真实投递、本机账本出现提案并由人工审核，全部完成后才能在功能清单中标为「真通」。

## 官方资料

- [Cloudflare Queues Pull consumers](https://developers.cloudflare.com/queues/configuration/pull-consumers/)：外部 HTTP 客户端拉取、租约与 ACK。
- [Cloudflare Queues delivery guarantees](https://developers.cloudflare.com/queues/reference/delivery-guarantees/)：至少一次投递与幂等要求。
- [Cloudflare Queues pricing](https://developers.cloudflare.com/queues/platform/pricing/) 与 [limits](https://developers.cloudflare.com/queues/platform/limits/)：免费额度、保留期、消息大小与队列限制。
- [Cloudflare Workers secrets](https://developers.cloudflare.com/workers/configuration/secrets/)：Worker secret 配置。
- [GitHub webhook signature validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)：HMAC-SHA256 原始请求体验签。
