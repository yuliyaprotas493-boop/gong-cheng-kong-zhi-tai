# Orca 功能与自研边界

**建议先打通手机发出目标、宿主按授权运行、独立复核、手机验收这条路径。** Orca 将终端、编辑器、浏览器和工作区集中在桌面。控制台面对的是一人公司和 8 GB 宿主，关键是断开手机后仍能安全推进，重连时能说明谁做了什么、花了多少、哪一步需要决定。桌面功能数量不宜作为底层重构的验收指标。

## 旧表与本次核对

- 上游取 [stablyai/orca 固定版功能表](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/README.md#features)，下文每项链接到该版本的一处或多处实现。源码能说明特定机制，不能单凭一个函数认定组合功能全部可用。
- 本仓 `git show 1083d87:docs/Orca移植覆盖与验收.md` 可恢复旧表，`9b60d6f` 删除该文件。旧表对照 `32351cf` 的结论是完整 0 项、部分 13 项、未证实 10 项。它也记录了后续集成进展。56.5% 只代表旧表有部分基础的组数比例。
- 2026-12-23 按 `853619c` 复核。**入口**表示能从界面、命令或服务路由追到相近逻辑，**模块**表示只有局部机制可核，**缺证**表示没有找到目标能力，列出的相邻代码不能代替它。括号内为旧表判定。三档均未做本轮现场验收，不能换算移植率。以下顺序保留旧编号。
- [上游 MIT 许可](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/LICENSE) 署名 Copyright (c) 2026 Lovecast Inc.。如复用具体代码，分发副本或实质部分须带版权和许可声明，第三方依赖、模型、图标、品牌另核。文件夹名、提交标题和功能相似均不能证明复制或排除复制。本次仅静态读源码，未把上游实现写入项目。
- 旧表首轮核心为 1–8、10、11、14–16、18、21–23。其中 16、18 只取传递附件与读取成果，23 限显式授权的隔离执行。以下取舍是对 [当前技术路线](docs/智能组织技术路线.md) 的建议，不改变已批准范围。

## 组织与执行

### 1. Orca Bots · 入口（旧表部分）

上游 [BotDispatchPlacement](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/bots/bot-chat-dispatches.ts#L16) 按会话与窗格追溯派工链，广度优先查八层以内的后代，并保留索引供增量更新。

本仓 [organization.py](backend/collector/organization.py)、[bot_continuity.py](backend/orca/bot_continuity.py)、[goal_runner.py](backend/orca/goal_runner.py) 登记正式身份、席位工作区与部门执行者。登记成功不能证明已经在线，也未核实外部聊天指令直达测试完毕的 PR。
**取舍**　保留目标到子任务的归属链。权责、交接与独审资格由本地账本裁决，临时执行者只能领取授权内的工作。

### 2. 聊天与终端 · 入口（旧表部分）

上游 [prepareCodexAdoption](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/native-chat/conversation-adoption/codex-adoption-preparation.ts#L13) 检查目标账户和原始、准备后两份会话记录的路径，确认可读取再交接。

本仓 [acp_reuse.py](backend/orca/acp_reuse.py)、[terminal_session.py](backend/orca/terminal_session.py)、[terminal_context.py](backend/orca/terminal_context.py) 只可选复用 ACP 传输，业务调用仍开新会话。另有宿主启动的菜单程序和带版本的上下文接力，见 `202b125`。
**取舍**　优先交接目标摘要、证据和待决事项。测试陈旧指令被拒绝，避免将终端接力宣传为原生聊天无损切换。

### 3. 多 Agent 编排 · 入口（旧表部分）

上游 [claimTaskForStart](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/runtime/orchestration/db/tasks/task-start-claim.ts#L19) 检查保留中的远端位置、最近一次失败与熔断标记，拒绝重复领取及失效重试。

本仓 [goal_runner.py](backend/orca/goal_runner.py)、[elastic_schedule.py](backend/orca/elastic_schedule.py)、[elastic.rs](backend/core-rust/src/elastic.rs) 由 elastic_batch 组织批次。Rust 计算候选分配，宿主复核资源。`853619c` 已考虑其他目标占用后的席位余量。
**取舍**　自研按剩余内存、配额和能力匹配的领取规则。把独立任务数与并发上限分开，不从旧表的工程任务数推导常驻进程数。

### 4. 远程运行 · 入口（旧表未证实）

上游 [resolveHostServerOnConnect](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/ssh/host-server/ssh-host-server-on-connect.ts#L106) 验证连接来源，对已管理环境建立隧道并检查服务是否可用。

本仓 [mobile_goal.py](backend/orca/mobile_goal.py)、[goal_wakeup.py](backend/orca/goal_wakeup.py)、[手机远程控制.md](docs/手机远程控制.md) 已有单目标 SSH 强制命令和宿主周期唤醒。文档记录本机隔离验证，不能据此证明跨服务器迁移或云端续跑。
**取舍**　只暴露受限动作。断开手机后让宿主推进已授权工作，测试断电、授权到期与重连，禁止自动重发结果不明的调用。

### 5. 手机应用 · 入口（旧表未证实）

上游 [readPairingKeychainItem](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/mobile/src/host-credentials/pairing-keychain.ts#L178) 按代际管理安全存储中的配对材料，并区分缺失与不可靠记录。

本仓 [GoalControls.tsx](src/GoalControls.tsx)、[mobile_pair.py](backend/orca/mobile_pair.py)、[mobile_notify.py](backend/orca/mobile_notify.py)、[mobile_goal.py](backend/orca/mobile_goal.py) 可生成待手工安装的受限公钥配置。用户密钥支持游标同步、回答、审批和验收。通知由客户端监听，`2956237` 涉及离线回放。
**取舍**　验收时逐项记录真机配对、撤钥并关闭旧连接、通知、状态、暂停、恢复、回复、独审与最终验收。取消通知已写出也不能证明模型已停止。

## 审查、交付与工作区

### 6. 审查 AI 输出 · 入口（旧表部分）

上游 [createMobileDiffComment](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/mobile/src/source-control/review/review-notes/mobile-diff-comments.ts#L74) 把新旧路径、工作树、变更身份、行号范围和正文绑定到同一条批注。

本仓 [goal_review.py](backend/orca/goal_review.py)、[goal_web.py](backend/orca/goal_web.py)、[审查交付与返工.md](docs/审查交付与返工.md) 本地审查绑定输出摘要，支持受限返工。外部 PR 行评论可以进入提案流程，尚未证明本地任意行批注可闭环。
**取舍**　优先保证输出变更使旧回执失效。不同模型 ID 不足以证明跨家族独审，必须另核家族、身份和利益冲突。

### 7. Git 集成 · 入口（旧表部分）

上游 [commitChanges](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/git/source-control/mutations/commit-changes.ts#L10) 提交前检查 git am 状态，合并收尾另核冲突操作类型。

本仓 [reviewed_git.py](backend/orca/reviewed_git.py)、[engineering_delivery.py](backend/orca/engineering_delivery.py) 对精确已审交付导出候选提交或包，显式开启才走草稿 PR 路径。未验证线上发布。
**取舍**　继续分离导出、发布和合并授权。对基线变化或补丁摘要不符的交付拒绝发布。

### 8. 并行工作树 · 入口（旧表部分）

上游 [worktree add 参数构造](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/git/worktrees/creation/worktree-add.ts#L235) 构造 Git 参数并按提交对象固定基线，避免同名标签干扰。

本仓 [engineering_worktree.py](backend/orca/engineering_worktree.py)、[isolated_workspace.py](backend/orca/isolated_workspace.py) 持久工作树只装载审核过的精确补丁，临时工作区另有独立索引。建树本身不会运行测试或验收。
**取舍**　保留文件归属、空间预算和异常回收。按独立写入范围分树，读任务无需一席一份工作目录。

### 9. 设计模式 · 缺证（旧表未证实）

上游 [HTML 提取](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/browser/element-grab/grab-guest-content-script.ts#L59)、[样式与选择器](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/browser/element-grab/grab-guest-element-context-script.ts#L1) 克隆元素、去脚本并限制 HTML 长度，另取计算样式与唯一选择器。

本仓 [browser_events.py](backend/scripts/browser_events.py) 记录浏览器步骤或聊天提及，无法证明可点选页面并向会话传送元素上下文。
**取舍**　不进入默认宿主。将来如有明确设计任务，仅按需取脱敏片段，避免把整页内容带入模型。

### 10. GitHub 与 Linear · 入口（旧表未证实）

上游 [Linear 搜索](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/linear/issues/context/issue-context-resolution.ts#L31)、[GitHub listIssues](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/github/issues/issues.ts#L76) 前者处理指定或多个工作区，后者在远端仓库身份不清时拒绝回落到默认仓库。

本仓 [issue_event.py](backend/orca/issue_event.py)、[github_issue_queue.py](backend/orca/github_issue_queue.py)、[goal_web.py](backend/orca/goal_web.py) 已能按策略验签、去重并登记工单提案与状态通知。收件箱只反映收到的事件，未验证实时双向同步。
**取舍**　保持外部内容不可信。过期或重复事件不得扩大授权，先用真实签名投递验证一条工单到审批的路径。

### 11. Orca CLI · 入口（旧表部分）

上游 [runCliMain](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/cli/cli-main.ts#L50) 先处理命令选择和参数，延迟装入运行时客户端。

本仓 [goal_runner.py](backend/orca/goal_runner.py)、[goal_wakeup.py](backend/orca/goal_wakeup.py)、[mobile_goal.py](backend/orca/mobile_goal.py) 提供目标推进、宿主唤醒和受限远端命令，缺少跨桌面、浏览器、编辑器的统一命令面。
**取舍**　只为已授权的目标动作保留稳定命令协议。命令行和手机共用校验及回执，避免重复实现写入口。

### 12. 插件 · 缺证（旧表未证实）

上游 [publishPluginInstall](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/plugins/installation/plugin-install-publication.ts#L23) 读取已安装内容指针、锁文件与来源，发布前复核策略。

本仓 [skill_lifecycle.py](scripts/skill_lifecycle.py) 本地管理技能状态和内容摘要，不能等同桌面插件安装、隔离运行与卸载。
**取舍**　可借来源记录和版本回滚。插件运行时暂缓，外部技能先过来源许可和独立评测。

### 13. 分屏 · 缺证（旧表未证实）

上游 [useTerminalPaneSplitActions](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/renderer/src/components/terminal-pane/layout/split/use-terminal-pane-split-actions.ts#L31) 分割前退出最大化，继承当前工作目录并指定方向。

本仓 [GoalControls.tsx](src/GoalControls.tsx) 进度、待办、成果和终端等页签提供切换，未证明能同时操纵多个独立窗格。
**取舍**　手机优先保留目标和当前位置，按需加载当前视图。先量后台页面占用再决定是否增加并排预览。

## 触发、记忆与人机交互

### 14. BOT 定时与事件触发 · 入口（旧表部分）

上游 [runScheduledOccurrence](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/automations/automation-trigger-runs.ts#L54) 按错峰时间决定是否执行，记录错过的周期并合并重复拒绝。同文件按事件键检查已有运行。

本仓 [goal_schedule.py](backend/orca/goal_schedule.py)、[issue_event.py](backend/orca/issue_event.py)、[github_issue_queue.py](backend/orca/github_issue_queue.py) process_due 生成待审提案，外部事件经验证进入持久队列。定时创建提案没有启动模型的权限。
**取舍**　将触发、授权和派工拆开验收。测试重复投递、关机错过一个周期与授权过期，避免积压事件触发并发峰值。

### 15. Markdown 记忆 · 入口（旧表部分）

上游 [botMemoryEditorSave](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/bots/bot-memory-editor-save.ts#L52) 解析文件对应的 BOT，读取覆盖前内容并按保存顺序记录差异。

本仓 [seat_files.py](backend/orca/seat_files.py)、[GoalControls.tsx](src/GoalControls.tsx) 按频道与席位管理 MEMORY.md、SOUL.md，计划阶段可选内容摘要绑定的版本。
**取舍**　保持显式选择和授权隔离。只注入完成当前步骤必需的片段，防止临时执行者把未经复核的结论写入长期记忆。

### 16. 拖入文件 · 入口（旧表部分）

上游 [materializeDragTempPaths](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/window/file-drop/dragged-temp-file-copy.ts#L74) 对临时来源去重，按平台预算复制，异常时释放本批资源。

本仓 [GoalControls.tsx](src/GoalControls.tsx)、[mobile_images.py](backend/orca/mobile_images.py)、[acp_images.py](backend/orca/acp_images.py) 新目标资料槽可拖放或选择单个不超过 64 KiB 的 UTF-8 文件。图片另经授权范围、上传与到期清理。
**取舍**　本轮只验附件传递。核对输入摘要、实际收到的内容与撤权后访问，缺少模型端回执时只报告已上传。

### 17. 快速跳转 · 缺证（旧表未证实）

上游 [getWorktreePaletteSearchScope](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/renderer/src/lib/workspace/search/worktrees/worktree-palette-search.ts#L87) 空查询取默认集合，主动搜索时扩大到可搜索的工作树。

本仓 [chunk25-realtime-search-card.tsx](src/app/chunk25-realtime-search-card.tsx)、[realtime_search.py](backend/collector/realtime_search.py) 有实时记录搜索，未确认可跨仓、跨宿主定位目标工作区和具体标签。
**取舍**　先做好从告警跳到目标、证据、责任席位的路径。跨宿主索引按授权过滤，避免创建第二份任务事实。

### 18. 丰富预览 · 入口（旧表部分）

上游 [useMobileFilePreviewLoad](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/mobile/src/files/preview/use-mobile-file-preview-load.ts#L9) 按路由和预览是否存在决定重新取数，离开时递增修订号使旧请求失效。

本仓 [artifactPreview.mjs](src/artifactPreview.mjs)、[orca-artifact-policy.json](shared/orca-artifact-policy.json)、[mobile_download.py](backend/orca/mobile_download.py) 文本扩展名使用共享清单，默认只解码前 65536 字节并报告截断。已授权成果可按固定标识续传。
**取舍**　本轮验成果读取、字节一致与过期拒绝。不能把文本预览扩大解释为任意 PDF、富文档和脚本都可安全渲染。

### 19. 移动模拟器 · 缺证（旧表未证实）

上游 [sendEmulatorGestureSequence](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/emulator/emulator-gesture-sender.ts#L9) 将触点序列编码后通过一个 WebSocket 分帧发送。

本仓 [browser_events.py](backend/scripts/browser_events.py) 浏览器事件日志没有设备控制、原生手势或执行后画面核验能力。
**取舍**　不在 8 GB 默认宿主保留模拟器。真机验证与模拟器验证分别记账，必要时使用经授权的独立设备。

### 20. 听写 · 模块（旧表未证实）

上游 [postOpenAiTranscription](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/speech/openai-transcription-client.ts#L70) 提交音频表单，支持取消，省略桌面会话 Cookie。

本仓 [voice_local.py](backend/scripts/voice_local.py)、[app-composer.tsx](src/app/app-composer.tsx) 脚本含 Vosk 文件转写和 Piper 合成，输入按钮仍提示暂不可用。不能据此确认录音、听写与回填链路。
**取舍**　仅按需加载，确认录音授权和外发范围。转写先进入可编辑草稿，不能直接形成操作许可。

### 21. 用量与账户 · 入口（旧表部分）

上游 [AccountUsagePublication.queue](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/rate-limits/service/account-usage-publication.ts#L38) 按账户更新键合并事件，快照覆盖的旧修订可丢弃。

本仓 [quota.py](backend/hud/quota.py)、[quota_evidence.py](backend/collector/quota_evidence.py)、[model_resources.py](backend/orca/model_resources.py) 额度读取与路由采用受信的额度池关联，并检查刷新失败和时间有效性。尚不能证明可无缝切换登录账户。
**取舍**　自研共享池扣减与席位授权规则。旧读数不能支持新派活，调用量、估价、实付分别展示。

### 22. 仓库自动化 · 入口（旧表部分）

上游 [findAutomationRepo](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/shared/automations/ownership/automation-repo-target.ts#L11) 根据仓库、执行宿主和路径解析目标，仅接受唯一匹配，写入时重新解析。

本仓 [repository_workspace.py](backend/orca/repository_workspace.py)、[goal_schedule.py](backend/orca/goal_schedule.py)、[test_goal_schedule.py](backend/orca/test_goal_schedule.py) 从管理员配置的本地仓库创建工作区，校验来源并允许显式恢复。建工作区不自动抓取远端、运行项目、测试或发布。
**取舍**　保留明确基线、空间预检和中断恢复。每次周期只生成待审事项，自动写入须另有授权与回滚证据。

### 23. 计算机操作 · 缺证（旧表未证实）

上游 [sidecar dispatch](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/src/main/computer/computer-sidecar.ts#L46) 向平台提供者分派列窗、读状态、点击、输入等操作，进程断连时清理提供者。

本仓 [browser_events.py](backend/scripts/browser_events.py)、[isolated_workspace.py](backend/orca/isolated_workspace.py) 前者记录事件，后者隔离 Git 工作区。两者均不能证明存在可控桌面或具备系统级沙箱。
**取舍**　只考虑显式授权的短时隔离任务。先验证目标窗口绑定、紧急停止、撤权和操作后证据，无法证明隔离时不启用。

## 建议先交付的一条可验证路径

1. **单任务。** 手机提交一个带附件的目标。宿主记录授权范围、目标版本和输入摘要，领取前核验资源。一个短任务只启动必要执行者，审批和最终验收身份分开。
2. **并行与重连。** 让两个目标竞争同一席位和额度池，在外部调用发出后断开手机，再中断执行进程。重连按游标补记录，原始结果未确认时停止重发。观察活跃进程、峰值内存、首个有效动作和恢复耗时。
3. **审查与退出。** 故意提交一次过期审批、一次摘要已变化的交付，验证拒绝。让独立审查者核验修订后成果，由用户验收。回收临时工作区和进程，撤销设备授权后重新连接应失败。
4. **记录结论。** 对照同输入串行基线，按通过验收的目标计算有效交付成本。将测试替身、隔离宿主、真实供应商和真机结果分栏。上面是建议的复核顺序，未执行这些操作。
