# AG-UI 外部智能体接入

控制台作为客户端向受信任的外部智能体发送一轮文本任务。每次调用独立生成 threadId 和 runId，经 HTTP POST 发送 RunAgentInput，按 SSE 读取助手文本。现有 ACP 线路和派工脚本可继续使用。Python 标准库实现，不需要容器、常驻网关或额外监听端口。

## 已有成员同时支持两种协议时

沿用原来源编号、岗位绑定、模型、档位和额度池。在下文介绍的私有文件中，以现有 sourceId 为键登记兼容端点。以下示例仅适用于已授权且确定免费的 OpenCode 来源 `dev-team`。端点必须实际固定使用登记的模型和档位。不要另外创建同一成员的第二条来源。

```json
{
  "dev-team": [
    {"adapter":"opencode","quotaPool":"dev-pool","model":"team-model","effort":"low","funding":"free","url":"http://127.0.0.1:8765/low"},
    {"adapter":"opencode","quotaPool":"dev-pool","model":"team-model","effort":"high","funding":"free","url":"http://127.0.0.1:8765/high","reportsModel":true}
  ]
}
```

程序先按原岗位和候补规则选人。对同一成员，匹配来源、适配器、额度池、模型、资金类型和本次实际档位的唯一端点优先走 AG-UI。端点不存在、匹配有歧义、发送前连接失败、图片或原生会话续接时沿用原通道。不同来源即使模型同名也不会自动合并。宿主须登记地址，程序不会扫描端口或猜测账号。独立的旧消息脚本仍按其原权限工作。

- 两种协议共用一次派发、同一个额度池和回执。HTTP 429 按 Retry-After 秒数冷却，无有效值时默认五分钟。发送后不跨协议重发。回执 attempts 中 protocol 表示实际协议，elapsedMs 是从发出请求到收到结果的耗时，不包含预检时间。
- 端点能在 RUN_STARTED 事件的 metadata.model 返回实际模型标识时，可在私有配置声明 reportsModel 为 true。这是宿主约定的可选元数据。返回值必须与登记名称完全一致，缺失或冲突时停止核对。通过核对的线路与原生线路按同一门下独审和公开评测规则处理，审查模型仍须与作者不同。端点自报无法独立证明模型家族或账单。
- 未提供模型信息的端点仍可承担普通文本工作。需要模型身份的审查自动使用符合条件的原生线路。Codex 原有网关检查保留。

## 1. 在宿主登记可信地址

让控制台后台进程的环境变量 `CONSOLE_AG_UI_ROUTES_FILE` 指向仓库外的绝对路径。文件必须属于运行账号，仅该账号可读写，建议权限 0600。下面是环回测试端点示例，需要换成实际的 AG-UI HTTP 端点。跨机器只支持 HTTPS，拒绝重定向、查询参数、URL 用户凭证和片段。需要认证时由宿主在对应对象的 token 字段注入 Bearer 凭据，禁止入仓。

```json
{"research-agent":{"url":"http://127.0.0.1:8765/run","model":"research-agent-v1","funding":"free"}}
```

## 2. 加入原有资源池

先运行 `python3 backend/orca/model_resources.py --data-dir "$CONSOLE_DATA_DIR" config-show`。以下对象追加到现有 sources 数组，使用 set-sources 提交完整来源配置和最新 --expected-revision。只在已确认免费时声明 free。订阅仍需匹配 quotaProvider、额度证据及目标授权，按量付费继续禁用。同一账号共用 quotaPool。

```json
{"id":"research-agent","adapter":"ag-ui","platform":"AG-UI","quotaPool":"research-host","funding":"free","models":[{"id":"research-agent-v1","effortOrder":["default"],"capabilities":["text"]}]}
```

把下面对象追加到有权把数据发给该端点的席位 bindings 数组，再用 set-bindings --seat bing.1 提交完整数组及新版本。不要替换其他绑定。每个端点固定一个名称，切换后端时请更换来源编号以隔离旧证据。全员首配会把合格执行线路提供给空席，部分岗位专用的端点请在首配完成后单独绑定。

```json
{"sourceId":"research-agent","platform":"AG-UI","model":"research-agent-v1","minEffort":"default","maxEffort":"default"}
```

## 3. 验通与派发

在手机「职能保底与资源」选择已绑定线路测试，或执行下列命令。position 是从零起算的实际绑定位置。会向远端发一条测试消息，只有准确回复 READY 才通过。

```sh
python3 backend/orca/seat_selection.py --data-dir "$CONSOLE_DATA_DIR" probe --seat bing.1 --position 0
```

discover 的 endpoint_configured 只说明本地能读取配置。正常派发沿用频道授权、额度、回执及门下审查。外部端点的 model 是宿主登记的标识，协议不证明底层模型、价格或独立性。只凭登记名称无法承担自动独审，也不据此匹配公开能力分数。远端可能仍然运行自己的工具，接入前须在服务端限制权限和数据访问。控制台不会向其传递本地工具、终端权限、浏览器或磁盘挂载。

## 兼容范围

- 对照 [AG-UI 事件文档](https://docs.ag-ui.com/concepts/events) 和 [@ag-ui/core 1.0.5](https://www.npmjs.com/package/@ag-ui/core/v/1.0.5) 校验。支持 RUN_STARTED、助手 TEXT_MESSAGE_START / CONTENT / END 或 CHUNK、RUN_FINISHED。支持省略 outcome 的旧版成功事件。
- 一次请求只发一条用户消息，tools 和 context 为空。忽略辅助状态快照及推理内容。本轮不支持图片、线程续接、工具执行或中断恢复。中断、工具请求、运行号错配、断流和 HTTP 异常进入待核对，已发送的任务不会自动转给第二条线路。取消仅代表客户端停止等待，无法证明服务端已停止。
- 单行上限 256 KiB，总响应上限 4 MiB，连接和读取空闲超时 15 秒，发送阶段上限 180 秒。长任务应定期发送 SSE 心跳。
- 从 backend/orca 运行 `python3 -m unittest test_ag_ui` 可用本地 HTTP 服务验证协议，无需外部账号。
