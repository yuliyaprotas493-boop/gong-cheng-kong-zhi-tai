# Orca 移植覆盖与验收

将 [Orca](https://github.com/stablyai/orca/blob/09d0f79e9cca97347c748b78251d0052904e445c/README.md#features) 作为主要移植对象。依据终端宿主 orca-terminal-host、工作树、任务编排与决策门定位上游。对照 [控制台 main](https://github.com/yuliyaprotas493-boop/gong-cheng-kong-zhi-tai/tree/32351cf6c7d37ae7b093bcb05b98a65473e83cd8)。草稿 PR 不计入基线。

上游 README 明列 13 组主功能与 10 组附加功能，不含泛称的更多功能。每组等权，组合功能必须整体可用才计 1 项。以下是功能对照，无法据此判断代码来源、工作量或上游全部细节。完整要求有对应实现、真实入口和端到端验收证据。部分要求有可执行的相近子能力，纯示例、界面占位和未找到证据均列为未证实。
**完整可确认 0/23，部分 13/23，未证实 10/23。** 56.5% 仅表示有部分基础的功能组占比，不代表完整移植。不能把布局注释中的 ≥60%、六条工作线或后端测试数用作移植比例。
## 当前执行目标
50% 是历史里程碑，核心能力以尽量全部移植为目标。上述数字只作历史参照。沿用控制台自己的界面与交互，不引入 Orca 前端。手机远程控制为必做项，配对、撤权、通知、状态查询、暂停、恢复、回复、独审和验收必须分别留证。
一个部门一个责任 BOT，掌握本部门上下文、派工、汇总和交付。中书、兵部、工部原双席位在兼容期按部门归组，保留历史身份和回执，不能把两个席位算作两个部门。临时 Agent 仅领取有界并行子任务，沿用部门授权与预算，完成或超时后释放，禁止代替部门审批、自审或最终验收。Muse 统筹，门下独审，用户最终决定。
上述比例按各功能组等权计算；此前 #22 的部分覆盖补入中断后的 owner 显式安全续建；#3 状态机已补齐 worker 写操作的当前 lease fencing；#21 已严格拒绝无时区 quota freshness；本轮为 #22 增加展开 checkout 字节数、文件/目录数及目标文件系统空间/inode 预检，矩阵分类数仍为完整 0/23、部分 13/23、未证实 10/23。
GitHub Issue `issues.opened` 现在按签名 `created_at`、`proposalTtlSeconds` 和最多 300 秒未来偏差在验签/入队前拒绝过期或无效时间；失败事件迟到重投仍保留 failed 回执、不重新排队。规划阶段再次以 `min(created_at, 首次接收时间) + proposalTtlSeconds` 计算授权截止，队列延迟不能从规划时刻重新起算。Issue `issues.edited` 按签名 `updated_at` 与 `proposalTtlSeconds` 在验签/入队前拒绝过期事件（包括失败事件的迟到重投）；普通 Issue `issue_comment.created` 在保留带时区和未来偏差检查后，仅对白名单作者按 `min(created_at, 首次接收时间) + proposalTtlSeconds` 拒绝过期事件，避免其进入持久队列；未授权作者仍静默忽略。显式启用且绑定已审交付的失败 `check_run.completed_at` 也在验签/入队前按 `proposalTtlSeconds` 拒绝过期事件，失败事件的迟到重投保留 failed 回执且不重新排队；提案阶段仍复核授权 TTL。覆盖分类数仍为完整 0/23、部分 13/23、未证实 10/23。
核心清单包含原序号 1–8、10、11、14、15、16、18、21、22、23。16、18 只移植附件传递、成果读取能力。4 与 5 一起验收远程运行及手机接管。23 仅限明确授权的隔离执行。其余设计模式、界面插件、分屏、快速跳转、模拟器和听写保留在历史对照，不纳入首轮核心目标。每项分开记录源码、隔离验证、宿主联调及用户验收。

## 集成版本进展

下表保留 32351cf 的历史判定。集成版本新增以下能力，尚无真实宿主端到端验收记录。

|对应序号|可复核入口|仍缺的证据或能力|
|---|---|---|
|1、3、6、7、8|同部门并行与独审；目标进度页可查看当前摘要绑定的审查回执，并可按步骤修订号和输出摘要查看待审输出、由独立席位人工通过/拒绝；用户可基于当前人工拒绝回执明确请求一次有界返工（只重新排队，必须另行推进才派发）；工程授权现可配置 2–4 个不同任务，各自绑定隔离目的目录和不重叠文件 allowlist，逐项登记、查看差异、创建 worktree 和本地 bundle/draft；最终验收要求每项交付均有有效回执；授权、步骤状态和摘要均在读写时复核；[已审交付隔离 Git worktree 创建、检查与安全回收](目标指挥台.md#隔离-git-工作树)；[候选提交及草稿 PR、行评论和检查失败返工提案](审查交付与返工.md)|逐行批注、返修复核、真实多工人并行开发与独立提交；宿主/真机验收；本机集成测试不代表真实 GitHub 草稿 PR 投递|
|4、5|[受限 SSH 手机入口](手机远程控制.md)；账本提交级脱敏事件、每目标游标与分页；用户密钥可 `sync`/`events`/`watch-sync` 回放；本机测试覆盖断线续接、目标隔离、过期游标和提醒客户端状态|代码与隔离测试已有离线事件回放及仅用户专用密钥可用、带 revision 校验的整枝 cancel；活动执行会轮询持久账本，对绑定 ACP session 发一次 `session/cancel`，取消后迟到输出不作为成功回执且不保留输出，prompt 发送前的取消会阻断派发。`protocolCancelSent` 只证明本机传输写入通知，provider 是否实际停止仍未证实；真实手机、通知权限/后台运行及生产宿主端到端仍未验收|
|10、11、14、22|goal_intake 处理既有签名事件和有界周期；本机接收 GitHub `issues.opened`、显式 opt-in 的普通 Issue `issues.edited` 标题/正文更新、显式启用且限定数字作者 allowlist 的普通 `issue_comment.created`、固定已审交付失败 `check_run`、绑定仓库/交付/PR/reviewer allowlist/允许路径的 `pull_request_review` 与行评论，以及固定 Linear organization 的 `Issue/create`、显式 opt-in 的标题/描述 `Issue/update`、独立 opt-in 的 `stateId` 状态变更回执和作者 UUID allowlist 控制的 `Comment/create`。入口均有 HMAC 校验、私有持久队列、重启恢复和限次重试；只生成带来源标签的待审规划提案，在[目标指挥台](目标指挥台.md)「新目标」人工检查，不自动登记或派工；来源文本可按需查看（最多 16 KiB，附件与席位上下文不返回），未采用提案可持久忽略并恢复，已忽略状态由启用路径强制检查；目标控制页汇总 GitHub/Linear 四类队列最近 100 条只读安全摘要（类型、编号、限长标题、状态和时间；来源地址仅在匹配固定 HTTPS 主机与路径时提供跳转；不返回正文/签名），并显示各队列四态计数。`goal_web --intake` 另提供本机周期任务创建/列表/暂停/恢复/停止和 worker：私有 0600 注册表、固定间隔 60 秒至 30 天、每计划 1–100 次、最多 20 个启用计划及 100 个剩余时槽；每时槽用稳定请求 ID 幂等规划，只生成待审提案。周期计划可选填写格式校验过的 `OWNER/REPO`，该范围并入提案输入且参与去重；不克隆、读取或写入仓库，仍需人工审阅。暂停只停止未来未认领时槽，有已认领或重试时槽时不能暂停；恢复要求原授权仍有效且摘要匹配，并重新检查计划容量，沿用原时间表、跳过暂停期间错过的时槽不补跑；若恢复时剩余时槽全已过则完成。服务离线期间错过的时槽不补跑；处理中时槽可同 ID 恢复；授权变更/过期停止未来时槽，停止计划不撤回已认领规划或已有提案|接收器各自只绑定固定范围；评论 PR 排除、allowlist 与事件时效受策略约束；`pull_request_review` 只接 `changes_requested`，行评论只接当前提交、allowlisted path 与 RIGHT side 正整数行号。统一列表已覆盖本机收件事件摘要，并可跳转到对应待审/已忽略提案；GitHub Issue closed/reopened 状态事件与显式 opt-in 的 Linear 状态事件只写入不触发规划的安全摘要，并分别按 Issue 数字 ID/校验 UUID 只读关联最近窗口内同工单最近已处理的创建或内容更新提案；仍缺工单详情、外部状态轮询/双向同步、将外部状态自动映射或回写本机目标阶段及工单与工作区自动关联；周期计划的本机工作区需显式配置来源并手动创建；真实 HTTPS 反代、GitHub/Linear 投递、生产宿主与手机联调未验收|
|15、16、18|[验收文本按席位记忆；新目标页可按频道/席位分别读取、编辑和保存 `MEMORY.md` 与普通文本 `SOUL.md`，经摘要冲突校验形成类型隔离的不可变快照，必须由用户在本次目标显式选择才注入；SOUL 不改变系统身份或授权；手机随任务传 UTF-8 文本/代码文件（拖放或选择、单个限 64 KiB）并绑定到目标步骤输入；手机新目标现提供显式 opt-in 的 PNG/JPEG 图像附件；成果附件按已审步骤和摘要匹配；前端文本预览与后端/手机分块下载共用同一扩展白名单；控制页逐块主机摘要及浏览器 SHA-256 校验后预览 PNG/JPEG、Markdown、限前 64 KiB 的文本与 allowlist 源码/日志/结构化文本，并在新页打开 PDF](手机远程控制.md)|#16 新增 owner-authenticated `POST /api/goal-image` 原始 PNG/JPEG 上传，仅策略显式 `mobileImages: true` 开启；复用既有结构校验（单张 4 MiB、最多 4 张、合计 8 MiB、8192 边长/20MP），随机 opaque ID 按完整授权指纹隔离，私有 0700 目录/0600 文件；全局文件锁串行化配额检查与写入，sidecar 原子替换，失败回滚；按 intake 授权截止时间在控制服务启动时及每小时清理过期作用域。新 packet 带显式版本标记，普通 JSON 任务原文不按 `images` 字段猜测解析；旧 `mobileFiles` 格式兼容。成果附件配置路径现限制在 `$dataDir/goal-artifacts/`，目录和文件必须私有且无符号链接；分块下载以 dirfd 逐级 `O_NOFOLLOW` 打开，防止父目录替换竞态，本机回归覆盖根外路径、父/末端 symlink、权限及目录替换。plan/activate 重验附件摘要，合同和步骤输入绑定摘要；fake ACP 端到端本机测试覆盖上传 helper→plan→activate→目标步骤收到 image block，并验证授权资源能力路由。真实手机、生产宿主、真实多模态 provider 理解及浏览器图片/PDF/Markdown 文件预览仍未现场验收|
|21|额度预检、免费候选与回执、授权订阅策略；后端校验 GLM/OpenCode/Kimi 已知额度重置时刻，已过期或格式不可解析的窗口不能认证订阅路由|当前本机额度读数没有可信、稳定的账户主体 ID；真实账户切换及供应方额度重置联调仍待外部条件|
|2、23|#2：ACP 文本调用与[宿主启动共享交互程序](手机远程控制.md)；新增显式、有界的终端上下文收发 helper，授权用户可手工输入/粘贴数据给菜单程序并取回回复，不自动读取聊天记录。另新增 `run-text --conversation-id <别名> --source-id <来源>` 的 opt-in 原生 `session/resume`，同一授权范围/席位/来源/模型绑定持久恢复；本机假 provider 已跨进程验证。#23：仅有受限 PTY 菜单入口|#2 的真实 ACP provider 是否声明并可靠支持 resume 尚未联调；本机上下文协议不等于生产/手机端到端接续，需真实菜单宿主和手机验收。#23 仍缺受控桌面及外部浏览器执行与可信回执|

## 历史基线逐项核对

代码路径中 B 代表 backend/orca，F 代表 src。最后一列给出缺口或验收动作。

|序号|上游功能|判定|现有证据与待验收动作|
|---|---|---|---|
|1|Orca Bots|部分|backend/collector/organization.py 管理身份；本机 owner 控制台现可转交仍未执行的单个步骤给同部门、在频道内且具备该动作权限的其他席位，绑定计划快照/计划修订/步骤修订，保存审计依据；只改负责人、不自动派发。仍需从外部工单触发，返回测试和 PR，并验收真实跨聊天/终端接续|
|2|聊天与终端|部分|`backend/orca/model_resources.py` 默认仍每次建立新 ACP session，`acp_reuse.py` 仅复用 transport；现在 `run-text` 可显式指定 `--conversation-id` 与单一 `--source-id`，按席位/动作/作者隔离映射并锁定 provider 与模型 binding，以 `session/resume` 延续原会话。映射只存 opaque session ID、摘要指纹和私有稳定工作目录，不保存 prompt/transcript，不调用会重放历史的 `session/load`；能力未声明、绑定改变、状态损坏或 provider 不认识 session 时 fail closed。ACP 会话存储保留未解析的根路径，在创建子目录前拒绝根或祖先符号链接；本机测试验证不会写入链接目标。`terminal_session.py` 另启受限 PTY；新增授权 owner 的 `terminal-context` 一次性 token 数据通道、16 KiB UTF-8 界限和 `terminal_context.py` 菜单程序 helper，支持用户手工粘贴上下文给宿主程序、再取回其回复，不写入 shell/PTY。本机 fake ACP provider 已跨进程验证恢复，fake 菜单程序已验证收发往返。真实 provider、生产/手机端到端验收仍缺，因此不计完整|
|3|多 Agent 编排|部分|B/goal_planner.py、goal_runner.py 支持拆解和并发；工程策略现在支持 2–4 个并行步骤分别独立登记已审交付，可在部分登记失败后只重试缺项；真实临时 Git 仓库与账本回归验证目标授权、独立目的目录、逐项回执及用户验收门槛。另有本机隔离账本回归（测试 provider）：两个不同席位的步骤并行产出，分别由与对应作者席位和模型不同的独审身份批准，之后才启动依赖两者的汇总步骤；汇总输入包含两个已接受前置结果，并停在用户验收。仍缺真实多工人并行开发、生产/手机端到端验收|
|4|远程运行|未证实|缺 SSH、服务器或云工作区配对与离线续跑验收|
|5|手机应用|未证实|手机布局已有，需配对、推送、回复和跨设备续作|
|6|审查 AI 输出|部分|B/goal_review.py 有人工/模型独审与受限返工；本机目标进度页现可按待审步骤修订号与输出 SHA-256 加载完整输出，供独立席位填写依据并人工通过/拒绝；人工拒绝后可在剩余上限内另行确认返工，服务端复核登记授权、当前账本修订、拒绝输出摘要、依赖与预算，归档旧稿及依据并只重新排队，模型仍须用户单独推进才会调用；人工回执本身不派发下一步。详情展示与当前输出摘要匹配的审查人、决定、理由和有限长度条件。新增固定交付 PR review/行评论到待审返工提案入口，并在入队前检查带时区时间戳、300 秒未来偏差与授权 TTL，过期重投不排队也不续期；仍缺逐行批注、修订后复核及真实宿主/真机验收|
|7|Git 集成|部分|`backend/orca/reviewed_git.py` 从已审交付生成本地候选提交/包，并可按授权发布草稿 PR；本机签名接收器可将绑定交付的失败 `check_run`、指定 PR 的 `changes_requested` review 和当前 RIGHT-side 行评论转为待审返工提案。仍缺真实 GitHub/宿主联调和端到端返工复核|
|8|并行工作树|部分|`backend/orca/engineering_worktree.py` 与本机「成果」页可按每个已独审交付的 `deliveryId` 分别创建、幂等检查并回收私有 Git worktree；真实多交付集成测试验证两个不重叠任务取得独立 worktree 与本地 bundle。既有真实 Git/账本隔离测试覆盖 durable 创建/清理阶段、两处清理中断恢复、非强制移除边界的新文件保留，以及额外文件、对象/引用布局、索引/HEAD/config 篡改与授权撤回。仍缺真实宿主验收、真实多工人并行及独立提交/返工流程|
|9|设计模式|未证实|缺浏览器点选元素并送出样式、HTML 和选择器|
|10|GitHub 与 Linear|未证实|新增本机 GitHub `issues.opened`、显式 opt-in 的普通 Issue `issues.edited` 标题/正文更新、可按数字作者 allowlist 显式开启的普通 `issue_comment.created`，以及 Linear `Issue/create`、显式 opt-in 的标题/描述 `Issue/update`、作者 UUID allowlist 控制的 `Comment/create` 到待审提案的签名接收与队列；提案可按需查看有大小上限的来源文本，并可在不删除记录的前提下忽略/恢复；新增最近 100 条跨队列只读安全摘要，可按需展开同一 GitHub/Linear 工单最近 100 条本机安全回执时间线，仍只显示摘要、处理状态、时间、校验过的来源链接及可用的提案关联；状态回执可只读关联同一 Issue 最近已处理的创建或内容更新提案。时间线不返回正文、签名、内部队列/工单 ID，不轮询或同步外部状态；仍缺完整工单详情、外部状态同步、按工单创建工作区及真实宿主/GitHub/Linear 联调|
|11|Orca CLI|部分|B/goal_runner.py、goal_wakeup.py 有命令入口。缺工作树、浏览器、桌面等统一控制|
|12|插件|未证实|缺安装和管理扩展生命周期|
|13|分屏|未证实|F/App.tsx 页签不能证明可同时操作多个窗格|
|14|BOT 定时与触发|部分|本机 GitHub `issues.opened`、显式 opt-in 的普通 Issue `issues.edited` 标题/正文更新、显式 opt-in/数字作者 allowlist 的普通 `issue_comment.created`、固定交付失败 `check_run`、限定 PR 的 changes-requested review 和行评论，以及指定 Linear organization 的 `Issue/create`、显式 opt-in 的标题/描述 `Issue/update` 和作者 UUID allowlist 控制的 `Comment/create` 签名事件可持久排队、重启恢复、按对象去重并只生成提案；`goal_web --intake` 提供本机周期计划创建/列表/暂停/恢复/停止与 worker：私有 0600 注册表，间隔 60 秒至 30 天、1–100 次，限制 20 个启用计划/100 个剩余时槽；每时槽稳定 ID 幂等，仅产待审提案。服务离线错过的时槽不补跑，处理中时槽可恢复；暂停只能阻止未认领的未来时槽，有已认领或重试槽位时拒绝；恢复须原授权有效且摘要匹配、重新检查容量，错过槽位跳过不补跑；策略变更/过期停止未来执行，停用不撤回已认领工作或既有提案。仍缺生产 Webhook/反代、宿主/手机联调|
|15|Markdown 记忆|部分|目标控制 API 与「新目标」按当前 mobile intake 的频道/席位隔离读写私有 UTF-8 `MEMORY.md` 和 `SOUL.md`（各 64 KiB）；类型参与作用域与快照身份，摘要比对拒绝过期编辑，原子替换并保留不可变快照。两类快照均须在本次新目标显式手动选择后注入；未选择 SOUL 时即使 intake 策略有记录也不注入。SOUL 是普通用户管理文本，不更改系统身份或授权。仍缺真实宿主/手机验收|
|16|拖入文件|部分|新目标资料槽支持常见文本/代码文件（单个 64 KiB）并绑定到目标步骤；PNG/JPEG 图片现可经策略 opt-in、手机原始字节上传、私有授权作用域暂存和显式版本 packet 进入新目标。端到端 mock 回归覆盖上传、plan、activate 到 fake ACP 目标步骤实际收到图像块；并发额度、失败写入回滚、授权隔离/摘要重验及到期清理有本机测试。既有 `run-text --image PATH` CLI 路径保留。真实手机、生产宿主及真实多模态 provider 图像解析仍未验收|
|17|快速跳转|未证实|缺跨仓、跨宿主工作区与标签定位|
|18|丰富预览|部分|控制页按已接受步骤与输出摘要读取成果；前端在线文本预览 allowlist 现与 `seat_files`、手机分块下载器共享同一策略，`.json` 等结构化/源码文本可从 owner `files` 列出、`file` 分块读取，并由移动下载器复核 SHA-256。本机集成测试覆盖未接受时隐藏、接受后读取及客户端保存，前端合同测试覆盖纯文本预览、64 KiB 截断及摘要校验。仍缺真实手机/浏览器与生产宿主链路、真实图片/PDF/Markdown 文件及任务联动预览验收|
|19|移动模拟器|未证实|缺 Agent 操作模拟器和核验结果|
|20|听写|未证实|F/App.tsx 两个语音按钮提示尚未接通|
|21|用量与账户|部分|backend/hud/quota.py 读取额度；backend/collector/quota_evidence.py 对 GLM/OpenCode/Kimi 的明确重置时间与 quota `fetched_at` 做严格时区解析，已过重置点、无时区或格式不支持即 fail closed，阻止该额度证明订阅路由。额度提供方/本地映射不等于账户身份，仍无可信账户 ID，需真实账户切换、免登切换和供应方重置联调；不能把推荐当换绑|
|22|仓库自动化|部分|`goal_web --intake` 的有限周期计划可选绑定格式校验过的 `OWNER/REPO`；仓库参与幂等身份并作为规划输入，后台仅创建待审提案，已有暂停/恢复/停止控制。新增本机 `--repository-workspace-source`：需与 `--repository` 及计划仓库匹配，UI 显式点击后从本地 checkout 复制已提交 `HEAD` 到私有独立分支；新 clone 禁止标签跟随；creating 工作区可由 owner 显式点“尝试安全续建”，仅恢复经校验的缺失 tracked 路径并完成目标分支。创建/续建前按固定提交遍历 blob size，估算目标文件系统 block 分配，限制 checkout 估算占用 1 GiB、tracked 文件/目录 100,000 个，并预检剩余字节与 inode；超过预算或可用资源不足时在 clone/恢复工作文件前停止并保留现场。源基线、分支/refs、本地 Git 配置/元数据或工作区状态不匹配时 fail closed 并保留现场；不联网、不运行代码/测试、不提交/发布、不自动覆盖，也不自动登记或派工。仍缺真实 GitHub 拉取、外部工单到工作区关联、实际开发执行闭环及真实宿主/手机验收|
|23|计算机操作|未证实|缺受控桌面和外部浏览器执行与回执|

## 直接连接与验证

B/refresh_orca.py 以只读模式访问 orchestration.db，输出运行、任务、消息摘要、决策门、终端数和派生工作线。connected 取自进程探测，不能确认 API 握手。F/api.ts 的 orca 初始值为示例。未证实从手机派活到 Orca 回执的写入链路。功能与真通状态.md 的历史描述不能替代当前复验。

本轮用临时 SQLite 五表各一条记录运行 refresh_orca.py，核对四类列表及终端计数，读取前后数据库字节一致。模拟表不证明上游当前数据库兼容。隔离运行 unittest 的 test_real_goal_chain、test_goal_parallel、test_engineering_patch、test_goal_wakeup、test_model_resources 共 50 项通过。未调用真实供应商或私有宿主。

## 首批 12 项里程碑（非最终范围）

1. 先打通 3、8、6、7。两名工人各自创建工作树，独立提交候选，审查者逐行反馈，返工后可核对测试与 PR。保留用户合并决定权。
2. 再接 1、2、5、15。验证一个工单从外部进入，手机收到通知并接手，聊天和终端上下文一致，重启后按身份恢复。
3. 最后接 11、14、21、22。验证命令入口、事件与定时触发、授权账户切换和停用恢复。区分一次事件触发与周期任务，分别验收。

沿用现有五栏和权威账本。每项记录基线、入口、成功与失败用例、可复核回执和验收日期。新增权限、付费、未批准界面和上线仍按既有决定办理。上游清单变动另建版本，避免静默改变分母。

## 本轮工单联动增量

外部工单成功生成待审提案后，私有队列回执保存经格式校验的 64 位 SHA-256 提案 request ID；新目标页仅在此 ID 对应当前待启用或已忽略提案时显示跳转，并展开对应提案。历史回执可无该字段继续读取；没有可验证关联时不显示链接。此联动不查询或同步外部工单状态，也不自动启用或派工。

GitHub `issues.closed` 与 `issues.reopened` 现在也可经同一签名接收器进入私有队列：验签后要求 action 与 Issue `state` 一致、`updated_at` 带时区且不超过当前时间 5 分钟，并排除 Pull Request；状态事件按原始事件摘要独立去重。worker 只写入经过验证的 `issue_status` 回执，不调用规划器或为状态事件创建提案；若最近记录窗口内有同一 Issue 最近已处理的创建或内容更新提案，收件箱会提供只读关联。收件箱显示“开放/已关闭”，并明确这是收到并验签的事件记录，不会主动轮询或保证反映 GitHub 当前状态。现有 10/23 部分覆盖计数不变；真实 GitHub 投递、HTTPS 反代和生产宿主仍待现场验收。

收件箱 API 可用稳定的 GitHub Issue 数字 ID，将状态通知只读关联到最近记录窗口内同一 Issue 最近已处理的创建或内容更新提案；若该提案已由用户启用，目标阶段只在当前频道、登记和授权摘要仍匹配时显示。状态事件回执本身不携带提案 ID，也不修改目标、授权或工单；没有可验证的原始 Issue 提案时不会显示关联。

这是收件箱内的关联提示，不等于工单详情页、状态轮询/双向同步或基于工单创建工作区；受限于最近记录窗口，原始 Issue 提案不在窗口时也不显示状态关联。生产 GitHub 投递与宿主验收仍待现场条件。

GitHub 普通 Issue 的 `issues.edited` 现在可由策略 `acceptIssueUpdates: true` 显式开启；仅接受实际改变标题/正文的事件，严格校验 `changes` 中旧文本、当前 Issue 和带时区的 `updated_at`，并排除 Pull Request。每次编辑按 Issue 数字 ID 与签名原文摘要独立去重，按更新时刻、本机首次收件时刻、策略 TTL 共同限制授权；worker 只生成含有界前后文本、标记为不可信的待审提案，成功回执不保留正文。收件箱只显示 Issue 标题、编号、事件类型、时间与状态，前端新增“GitHub Issue 内容更新”类型；默认关闭的历史策略保持兼容。矩阵仍维持 10/23 部分覆盖；真实 GitHub webhook、生产 HTTPS 反代和宿主验收仍待现场条件。


## 本轮 Linear Issue 状态变更增量

Linear 策略新增默认关闭的 `acceptIssueStatusUpdates: true`。仅当签名 `Issue/update` 的 `updatedFrom.stateId` 与当前 `data.state.id` 不同且当前状态名称有效时接收；策略关闭、同状态变更和其他字段编辑仍忽略。队列以组织、Issue ID 与签名原文摘要去重，状态事件只形成限长当前状态名的安全收件摘要，不调用规划器、不生成提案、不自动修改本机目标阶段；若同一 UUID 的最近已处理 Issue/create 或标题/描述 Issue/update 提案仍在最近记录窗口内，则提供指向最新提案的只读关联链接，匹配用 UUID 不返回客户端。内容更新与状态更新分别受各自 opt-in 控制；若同一事件同时有已授权内容变化，则内容变化仍按原有流程生成待审提案。详见 [Linear 官方 Webhooks 文档](https://linear.app/developers/webhooks)。覆盖项仍为 10/23 部分；真实 Linear 投递、可信 HTTPS 反代、生产宿主及手机验收仍待现场条件；工单详情、状态轮询/双向同步、将外部状态自动映射或回写本机目标阶段和按工单创建工作区仍未实现。Cloudflare Worker/Queue 继续未实现、未接通。

## 本轮多步骤工程交付增量

工程授权保留旧版单任务字段格式，同时新增 2–4 项 `deliveries`：每项绑定唯一任务、绝对且互不嵌套的目的目录及不重叠路径 allowlist，共享计划摘要、Git 基线和仓库。已审交付按项登记并生成独立 `deliveryId`；成果 API 逐项给出状态，差异、worktree 和本地 bundle/草稿 PR 路由到对应 ID。部分失败后再次推进仅处理缺失交付；最终验收要求全部配置项都有与任务、授权、输出摘要和补丁摘要相符的有效账本回执。UI 按步骤显示状态、哈希和基线，并在登记不全时禁用最终验收。覆盖矩阵仍为完整 0/23、部分 12/23、未证实 11/23：本机临时 Git 仓库与账本测试不是实际多工人生产并行；未进行真实 GitHub 草稿 PR、生产宿主或手机验收。Cloudflare Worker/Queue 继续未实现、未接通。

验证：`test_goal_multi_delivery` 与 `test_goal_engineering` 定向回归 10 项通过；整链 `bash scripts/verify-goal-chain.sh` 通过，channels 52、Orca 448、collector 42，共 542 项，并包含 typecheck、架构检查及生产构建；多交付 UI 契约 3 项、机构检查 4 项通过，`git diff --check` 通过。生产构建仍有既有主 JS chunk 1,041.93 kB 警告。

## 本轮 ACP 原生会话恢复增量

`model_resources.py run-text` 默认行为不变；只有显式提供 `--conversation-id` 与该席位唯一的 `--source-id` 时才恢复同一 ACP provider session。会话别名按席位、动作及作者作用域隔离，并固定来源和模型 binding；首次调用要求 provider 在 `initialize.agentCapabilities.sessionCapabilities.resume` 声明能力，随后调用 `session/resume` 并使用持久私有工作目录。映射保存 opaque session ID 与 scope/binding 摘要，不保存 prompt 或 transcript，也不重放历史；没有 resume 能力、来源/模型绑定改变、状态文件损坏或 provider 不认识会话时停止在 prompt 之前。ACP `session/resume` 是可选方法，声明方式与“不重放历史”语义见[官方初始化与会话能力说明](https://agentclientprotocol.com/protocol/v1/initialization.md)及[官方 Session Setup](https://agentclientprotocol.com/protocol/v1/session-setup.md)；实现没有使用会重放历史的 `session/load`。

验收使用本机 fake provider，并通过独立 Python 进程分别执行两次调用，确认第二次恢复同一 session ID 和工作目录，只发送当次 prompt；覆盖未声明能力、未知 session、绑定变化、损坏映射、席位/动作隔离、并发锁和默认新建 session 路径。此结果不证明任何真实 provider 支持/保留 session，也不替代生产主机、手机或真实模型联调；矩阵总数仍为完整 0/23、部分 12/23、未证实 11/23。Cloudflare Worker/Queue 仍未实现、未接通。

## 本轮周期仓库工作区安全续建增量

周期任务的本机工作区若停留在 `creating`，owner 状态接口会明确标出 `recoveryAvailable`；新目标页只在该标记为真时显示“尝试安全续建”，必须由用户显式点击。续建绑定记录中的仓库、源 checkout 与 Git 元数据身份、基线提交和源分支；仅对确认缺失的已跟踪路径执行恢复。新增 clone 使用本机源且不联网、不跟随标签。若源基线改变、额外 refs/配置、Git 元数据链接、未跟踪文件或本地修改等情况无法证明安全，操作停止并保留工作区；ready 工作区上的重复 recover 不覆盖用户改动。

本机临时 Git 回归覆盖 checkout 中断后恢复与幂等、owner API 认证、源版本变化、文件和 Git 配置/refs 篡改拒绝，以及异常权限保持。`test_repository_workspace` 14 项、`test_goal_schedule` 17 项及 `node scripts/test-orca-schedule-ui.mjs` 8 项通过。最终整链 `bash scripts/verify-goal-chain.sh` 通过：channels 52、Orca 513、collector 42，共 607 项；TypeScript、架构检查及生产构建均通过，构建保留既有主 JS chunk 1,041.93 kB 警告。此验证不代表真实 GitHub 拉取、生产主机、浏览器或手机验收；Cloudflare Worker/Queue 仍未实现、未接通。

## 本轮任务状态机租约 fencing 增量

`TaskStateMachine` 的 `complete`、`fail`、`wait_external` 与 `record_step` 现在都要求非空且匹配当前任务的 `lease_token`。任务租约过期并重新领取后，旧 worker 的旧令牌、缺失令牌或空令牌均被拒绝；当前持有者的令牌可继续完成对应操作。此改动修补 #3 多 Agent 编排中的本机状态一致性缺口，不替代真实多 worker 生产并发验收，也不改变覆盖分类。

本机注入时钟测试覆盖过期回收、再次领取、旧/缺失/空令牌拒绝与新持有者成功；另验证 channel bridge checkpoint 必须由持有者写入。

整链 `bash scripts/verify-goal-chain.sh` 通过：channels 52、Orca 514、collector 42，共 608 项；TypeScript、前端合约测试、架构检查与生产构建通过。生产构建仍提示既有主 JS chunk 1,041.93 kB；本机回归不代表真实多 worker 生产宿主验收。

## 本轮配额 freshness 时区校验增量

`quota_evidence.age_seconds()` 现在只接受明确带时区的 ISO 时间戳，校验时钟也必须带时区；缺失时区的 `fetched_at` 或过期时间不再按主机本地时区猜测，而按无效证据处理。这修补了无时区额度快照被误当作新鲜、继而让额度门控尝试备用订阅路由的风险；稳定 provider/account 身份仍缺失，覆盖分类不变。

回归覆盖无时区时间戳被标记 stale，以及真实 fallback 路径在发送 prompt 前停止。`test_bot_quota_gate` 15 项、`test_quota_hits` 10 项通过；整链 `bash scripts/verify-goal-chain.sh` 通过：channels 52、Orca 516、collector 42，共 610 项；TypeScript、两组现有前端合约、架构检查与生产构建通过。构建仍提示既有主 JS chunk 1,041.93 kB；本机模拟不替代真实供应方/账户验收。

## 本轮 ACP 会话存储根路径安全增量

`Conversation` 现在只做词法绝对路径规范化，不先跟随符号链接；进入存储前用解析结果对照原路径，根本身或任一已存在祖先含符号链接即拒绝，并在创建私有目录后保留原有 owner/权限检查。测试覆盖根 symlink 与中间祖先 symlink，均在创建会话目录或目标目录前失败。修补的是会话映射和 provider 工作目录落到未预期路径的本机存储边界，不证明存在跨用户利用。

`test_acp_session_resume` 12 项及整链 `bash scripts/verify-goal-chain.sh` 通过：channels 52、Orca 518、collector 42，共 612 项；TypeScript、两组现有前端合约、架构检查与生产构建通过。Fake ACP provider 仅验证本机行为；真实 provider、生产主机和手机验收仍待现场条件。构建保留既有主 JS chunk 1,041.93 kB 警告。

## 本轮仓库工作区展开资源预检

本机仓库工作区原有 1 GiB 限制只检查 Git 对象库的 loose/packed 字节，无法界定 clone 后 checkout 的实际展开资源。现在创建与 `creating` 续建都会读取记录的 commit tree，而不是运行仓库内容；按 blob 展开大小、目标文件系统 block 分配、tracked 文件/目录数和可用 inode 预检。checkout 估算分配最多 1 GiB、最多 100,000 个 tracked 文件/目录，并要求保留至少 64 MiB 可用空间及 1,024 个 inode；新建时还计入最多 1 GiB Git 对象库拷贝的估算。超预算、空间或 inode 不足时，clone/工作文件恢复前失败；续建保留 `creating` 记录和部分目录，供 owner 后续处理。

`test_repository_workspace` 新增回归覆盖高压缩率大 blob、过多文件/目录、创建与续建时预算重验、可用磁盘空间不足和 inode 不足；本机 fake Git 仓库验证拒绝路径不会展开目标文件或标记为 `ready`。这不是实际 GitHub 拉取、生产主机或手机端验收。

`test_repository_workspace` 19 项、`test_goal_schedule` 17 项通过；整链 `bash scripts/verify-goal-chain.sh` 实际通过：channels 52、Orca 523、collector 42，共 617 项；TypeScript、两组前端合约、架构检查和生产构建通过。构建保留既有主 JS chunk 1,041.93 kB 警告。

## 本轮移动端每目标记忆显式选择修复

核对确认：移动端新目标页会把 intake policy 中的 `memories` 默认预选并随 plan/activate 发送；若请求省略 `memories`，后端也会继承该默认值。这与 #15“每个新目标必须由用户显式选择快照”的合同不一致。现已修正为：移动端省略或传空选择均不注入 policy 默认记忆；UI 新建/换作用域时默认不选，用户明确选择的快照在相同作用域刷新时仅于仍可选情况下保留；plan 与 activate 使用同一选择。policy 中配置的记忆仍可作为候选快照显示，不代表本次目标已选择。覆盖分类保持完整 0/23、部分 13/23、未证实 10/23。

`python3 -m unittest test_goal_intake test_goal_web` 34 项通过；`npm run test:orca-goal-snapshot-selection-ui` 5 项通过。整链 `bash scripts/verify-goal-chain.sh` 通过：channels 52、Orca 528、collector 42，共 622 项；TypeScript、架构检查和生产构建通过。构建保留既有主 JS chunk 1,041.93 kB 警告。本机回归不替代真实手机及生产宿主验收。

## 本轮 Linear 失败事件重投时效修复

发现 Linear 签名事件首次处理失败后，完全相同的过期重投会在 failed 记录分支提前返回，绕过接收入口 60 秒 `webhookTimestamp` freshness 检查并重新进入 pending。现改为：匹配已有 failed 记录的 Linear 重投在重新写入 pending 前再次按当前时间验签与校验时效；过期重投返回 `EventRejected` 并保留 failed 回执，时效内重投仍可恢复。GitHub 与已处理/处理中记录的重复投递语义不变。覆盖分类仍为完整 0/23、部分 13/23、未证实 10/23。

本机回归构造带有效 HMAC 的 Linear Issue 事件，先使其进入 failed，再以 61 秒过期时间重投；修复前用例稳定失败，修复后验证过期拒绝且队列现场不变，并确认 30 秒内重投仍排队。`python3 -m unittest test_github_issue_queue -v` 23 项通过；整链 `bash scripts/verify-goal-chain.sh` 通过（channels 52、Orca 529、collector 42，共 623 项），TypeScript、三组现有前端合约、架构检查和生产构建通过。构建保留既有 1,041.93 kB 主 JS chunk 警告。本机模拟不代替真实 Linear webhook、HTTPS 反代和生产宿主验收。

## 本轮移动目标记忆选择 API fail-closed 增量

移动目标控制 API 的 `plan`/`activate` 现在把缺失的 `memories` 选择明确视为空映射，并拒绝 `null` 或其他非映射值，避免客户端漏传时静默继承策略中的私有 `MEMORY.md` 快照。显式选择仍按原有摘要固定到 plan 与 activate；非移动 UI 的 `goal_intake.process` 调用仍保留策略默认兼容。该边界修复不改变覆盖项分类。

整链 `bash scripts/verify-goal-chain.sh` 通过：channels 52、Orca 536、collector 42，共 630 项；TypeScript、现有前端合同测试、架构检查和生产构建通过。全仓 `python3 -m compileall -q backend` 与 `git diff --check` 通过；`npm run test:institution-check` 4 项通过。独立 `npm run check:institution` 因本机工作区的 `infra-upgrade` 目录缺少四个所需源文件而停止，未运行外部子程序。生产构建保留既有 1,041.93 kB 主 JS chunk 警告。

## 本轮 ACP 控制台权限回执文件安全

`acp_console_client.py` 写入权限卡与完成回执时，现逐级拒绝符号链接、将收件箱及状态目录设为当前用户私有权限；记录以 0600 临时文件原子替换。决定文件使用不跟随链接、非阻塞的文件描述符读取，校验所有者、普通文件类型、硬链接数和 64 KiB 大小上限；畸形 provider 选项、路径/内容不安全或存储失败时只拒绝/取消授权。9 项本机测试覆盖宽松 umask、目录及决定文件 symlink/FIFO/硬链接、超限和损坏决定、畸形选项、清理失败后的拒绝回执，以及正常批准往返。本地 `approver` 名称仍依赖控制台决定文件的写入者，不构成同一操作系统用户进程间的独立身份认证；本机回归未启动真实 ACP provider，也未进行宿主/手机验收，覆盖分类数不变。
