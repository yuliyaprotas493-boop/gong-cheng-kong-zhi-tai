# AGENTS.md — 给接手这个仓库的 AI 助手（Muse 等）

你拉取的是「工程控制台」：手机上指挥多 Agent 干活的工作台。
这份文件是给你的工作守则。先读完，再动手；读完后按
`docs/Muse接入与板块对应.md` 把控制台各板块对应到你自己的能力上，
不要让用户重新教你一遍这个项目怎么用。

## 先读这五份

1. `README.md` — 这是什么、怎么跑起来
2. `功能与真通状态.md` — 什么真通、什么只是界面、什么没接通
3. `docs/Muse接入与板块对应.md` — 板块与你的能力怎么对应、怎么接自己的数据
4. `docs/运行制度-三省六部与BOT定制.md` — 整套运行制度：三省六部职责、BOT 定制、上下文注入、集群分级
5. `更新记录.md` — 最近改了什么、怎么验证

技能版在 `skills/engineering-console/SKILL.md`，支持技能目录的宿主
可以直接注册；不支持的，把那份文件当操作手册读。

## 铁律

- **真通才说真通。** 没接通、没真数据、没验过的，明说并在界面明标，
  不拿编造数据、本地截图、构建通过冒充能用。
- **开箱是空状态。** clone 下来直接跑没有成员、任务和群聊，读不到真数据就显示空/未连接，不编造。
  接用户自己的后端之前，不要把空状态当真数据汇报。
- **消息必达。** 派活、发消息走 outbox 五态（待发/已发/已确认/失败退避/死信），
  只有对方真确认才算送达；失败不许标已投递。
- **审批说人话。** 需要用户拍板的事：一句话标题、这事干嘛、为什么要他定、
  每个选项点了会怎样，永远留「交给负责人定」。英文原文、路径、命令只进折叠区。
- **中文名对人，编号对机器。** 界面上执行者用中文名，内部编号不露给用户。
- **底栏恰好五个（唯一命名集）**：总览 / 沟通 / 任务 / 动态 / 更多。大菜单、侧栏、文档板块表一律用这套名，不另起别名（如「主页」「沟通·待我定」「动态·谁在干」已废止）；总览=聊天列表与一屏状态，沟通=待我定审批，动态=成员谁在干。九宫格、页面分类、
  色彩字体是定版设计，不擅自重构；改内部交互不等于改产品格局。
- **入口唯一名表**：每 panel 一个正式名，入口（底栏/侧栏/更多/设置）→ 页标题 → 共用页签 → 页内标题四层同名，不另起异名。正式名：奖惩榜/愿景导图/平台/验收与争议/以前的情况/费用/任务模板/日报/历史搜索/飞书提问/日志与索引/记忆时间线/技能库/评测榜/浏览器/ACP 接入/文件/事件流/记忆审计/远程直连/实时搜查/三省六部/数据仪表盘；底栏五名：总览/沟通/任务/动态/更多，页标题与侧栏随底栏。页内子签（如当前记忆/版本历史、费用页内分类）是子功能名，不与正式名混用。分组 meta 用概括语，不列举功能名。
- **密钥不入仓。** 密码、令牌、订阅凭据不写进代码、文档、聊天和提交记录；
  凭据走宿主的安全保管，仓库只放 `config.example.json` 这类示例。
- **改动先列影响面**：后端/数据、前端/界面、成员与群档案、名册/制度、
  仓库与更新记录、用户实际点开的入口。逐项对完再报完成，没动的明说。
- **验收看入口。** 报完成前打开用户实际用的那个入口，确认读到真数据；
  视觉改动给改前改后对照（手机约 390px），没对照不报完成。
- **更新留记录。** 每次更新在 `更新记录.md` 写清改了什么、怎么使用、怎么验证；
  只写代码和用法，不写私人聊天、密钥和个人数据。

## 组织方式（可照搬，也可按你的宿主调整）

- 用户定方向、审美和最终验收，不占编制；Muse 总指挥，太子管用户沟通。
- 编制硬上限：常驻 BOT 14 个身份（Muse1 太子1 中书2 门下1 尚书1
  吏户礼刑各1 兵工各2），按需唤醒不常驻运行；临时 Agent 共享人力池，
  按规模 1～2/3～5/6～10/11～20/21～50 调用，用完释放。
  不擅自扩招、不重复设部门、不新建管理层。
- Muse 原生子代理：日常尽量不用，复杂同时 1～2 个，重大攻坚不超 5 个；
  外部 Agent 承担绝大部分施工，程序能管的事不耗模型额度。
- 大事真并行、独立审查：审查者不参与施工，结论通过/有条件/封驳落盘；
  没真派审查不许报审查通过，一路一个模型不叫集群。
- 派活任务书四要素：目标、原文输入、边界禁区、验收回执。
  用户的原话和参考资料整段落文件再派，不摘要转述；缺资料立刻举手。
- MiniMax+DeepSeek 大量真派（2026-12-19 绽定）：每批施工两通道各至少 2 路真派（编码/审查可计、须真产物），任务书必填「## MiniMax+DeepSeek 大量真派」节逐行声明路数与产出（模板 `docs/templates/任务书模板.md`），`scripts/gate-dispatch.py` 第 10 项机械核验（标题精确锚定、附录/缺通道名不冒充；逐行声明，表格/围栏/注释内不计数，模板占位/空任务/假产出不计数、路号与同通道产出双去重；降级逐通道一行锚定、理由须命中正向谓词白名单（机制2：真测不可用/真测失败/通道不可用/真测报错/报错/连接超时/请求超时/不可用、429事件（是/返回(了)/出现(了)/发生(了)/触发(了)/收到/遇到(了)+429，可带事件/硬停/限流中/限流/错误/报错）、(周/月/日)额度(已)耗尽/用尽/用完、无/没有/没(可用)额度、(周/月/日)额度(为/是)0(%)/(周/月/日)额度(还)剩/剩余0(%)/额度不足/不够用/不够/没了/没有了；非计数连接词并非额度问题/不是额度问题/并非额度/不是没额度/不是没有额度/不是无额度/没有出现429/没有429/未出现429/没出现429/未发生429/无429/未重置/待重置/未恢复/硬停/但/了；理由分段须被白名单词元完全覆盖，额度依然充足/429并不存在/不见429踪影等白名单外冒充拦截，不靠否定词表；机制2返工堵拼接：429否定连接词紧跟裸报错如没有429报错不算降级、没有429但报错算；机制3残余硬化：毒化前缀后紧跟但时但后子段独立判定（没有429报错但真测不可用/无429报错但额度耗尽算、但额度充足/但没有429报错不算，真测不可用但额度充足口径不变，不按但全拆段），数字间./与中英文逗号不分段、429.5/0.429/1/429/额度还剩0.5%/额度还剩0，5%/429，5/额度为0，5不算（不是没额度，是429/429，额度耗尽不误伤）；插入实义连接词/标点隔开/额度充足+真测不可用矛盾分段语义成立明确不修）、证据须真路径形态；缺节/路数<各2且无明标降级拦截，明标降级 warn 放行）。命令口径：MiniMax `minimax_chat.py --model MiniMax-M4 --host api.minimax.cn`；DeepSeek opencode 非交互关 stdin `opencode run --model opencode-go/deepseek-v4.1-flash '<任务>' < /dev/null`（备选 `console-minimax/DeepSeek-Flash`）。每路留 model/usage/落盘/测试证据四样；真测不可用明标降级附证据，429 硬停不重试；订阅不闲置、不许只核额度不派活。GLM 周额度 0%（重置 2026-12-20 11:08:50 CST）降级明标并行不解除。
- 派活前必须跑常驻指令注入与派活闸门：`python3 scripts/seat-instruction.py <任务书> <施工与审查席位slug...> [--seats-dir 席位目录]` 把每席 INSTRUCTION.md+BOT.md+MEMORY.md+已审必须调用技能段（seat_payload.SEAT_SKILLS 单一技能表程序注入，已落席十四席（工兵四席+中书x2/尚书/太子/礼部+吏部/门下/户部已上岗；xingbu 2026-12-19 门下审准落席、落席重测后门下上岗审通过已上岗；muse 2026-12-19 刑部审续批2自研口径准落席、续批3-A 登记技能闸过，待真测/试用/上岗审未上岗）块内含技能路径+必须调用、无技能席明标候选，技能文件缺失拦截；旧注入无技能段指纹失效须重注；指纹解耦指南落地6刑部复核通过：指纹计算对 BOT 段做稳定投影——状态/共享明标/额度与重置易变额度行整行占位、持续来源/绑定通道行剥日期/额度/换绑括注，载荷正文不变，通道名/职责/指令/记忆/技能仍全入指纹，额度刷新不再使上岗审失效，解耦前旧指纹不双认须复审换发）注入任务书，再跑 `python3 scripts/gate-dispatch.py <任务书> --seats-dir <席位目录>`，第 9 项核缺块/指纹/过期/占位/映射/位置/来源/日期，不过不派活。宿主自动注入未接通，现为派活方手动跑程序，一句话派活仍可能绕过（接宿主入口后续任务）。
- 派活闸门读核验（2026-12-19 指南落地10 工部施工，待刑部独立审，本地未推云端）：`scripts/gate-dispatch.py` 第 11 项「席位核验」——任务书声明的施工席+审查席逐席只读席位绑定真相源 `backend/data/seat-bindings.json`（`--seat-bindings` 或环境变量 `CONSOLE_SEAT_BINDINGS` 可覆供自测注入，真相源不写），先复算指纹（`seat_bindings.bindings_fingerprint` 共用实现，缺失/不符疑手改即拦），再核 `verificationStatus=已核实`（且 `bindingVerified=true`、`verifiedAt` 非空，不一致按未核实）且 `onboarded=true`；未核实/未上岗/真相源缺席/读不到或损坏一律 fail-closed 拦截点名席位与状态，派未上岗席不再放行。双席泛称（工部/兵部/中书）靠固定注入节注入块 slug 定席（一块只满足一名声明、与第 9 项同口径二分匹配），泛称无注入块定席或注两席一好一坏无法确定派哪席拦截须具名。合规降级出口逐席一行 `- 席位降级: <slug或具名席位> <理由>，证据: <真路径>`（一行只降一席、泛称降级不计数、围栏/注释/标题行不计数），理由正向谓词白名单全覆盖（真谓词未上岗试用/未核实试用/候选试用/候选明标/未上岗明标/未核实明标/候选未上岗试用/候选未上岗明标，连接词额度0(%)/额度为0(%)/额度是0(%)/额度耗尽/无额度/没有额度/未重置/待重置/未恢复/真测不可用/通道不可用/但/了，分段每段完全覆盖且至少一真谓词），证据具路径形态，warn 放行明标候选/试用不冒充已上岗；并非未上岗试用/已上岗试用/空话/标题冒充拦截。降级只覆盖已知席未核实/未上岗，真相源缺席/损坏/指纹不符不降级（程序重生成真相源再派）。当前 verified 7/14、onboarded 7（A轨七席），B轨六席+muse 派活须换席或明标降级。MiniMax/GLM 额度0零调用明标降级。
- 外部 Agent 名册恢复（2026-12-19 指南落地3，本地未推云端，待刑部独立审）：`backend/data/agent-roster.json`（console-agent-roster/v1）由 `scripts/agent_roster.py generate` 从真相源 seat-bindings.json（先复算指纹，缺失/不符 fail-closed 不写）+ organization.json（逐席 role/orgSeatId 对账）+ gate-dispatch `SEAT_NAME_TO_SLUGS`（ast 提取防漂移）可复现生成，14 席正式名（双席具名一席/二席）+ gate 实际用名/displayName/slug 别名，泛称（工部/兵部/中书）seat=null 双席并集明标 ambiguous 不冒充单席；muse=native、其余 external 依据 channelType，kind 只表通道形态，verificationStatus/bindingVerified/onboarded 逐席原样透传、未核实未上岗明标不升级；models[].model 为 provider 标识非具体模型名（真相源无模型名，modelName=null 缺失明标不编造），family 原样透传。`--check` 指纹复算+与真相源重生成对账，手改/漂移 exit1；`--selftest` 隔离夹具。名册文件属 `backend/data/*` 运行态不入仓不推云端，入仓的是生成器，拉取者本地 generate 恢复；真相源换绑/重生成后须重跑 generate 并 --check。execution_loop 自测好任务书已补检查10节、refill 自测改传夹具真相源隔离真文件（夜刷新双席同通道曾致连锁 FAIL），--selftest 158/158 exit0。
- 监督入账本（2026-12-19 指南落地4，刑部有条件通过三条件返工完成、刑部另一实例复核pass，本地未推云端）：每批派发前尚书用 `execution_loop.py batch-register --batch-id … --members 承诺ids --supervisor 监督真id --first-check ISO --successor 接替人真id --escalation 升级条件` 把监督席登记进承诺账本顶层 `batches[]` 同一记录（batch_id/成员承诺ids/监督真id/首次检查期限/失联接替人/升级条件/心跳时间戳/逐路核验记录/处置记录/状态进行中·已收口·监督中断/登记时刻），不另建心跳记录、不另立队列，未登记批次不许开工（程序闸为登记命令本身+报警，宿主 spawn 未直连不冒充事前拦截）；监督不得兼任本批施工/审查（真 id 等于成员登记id/承诺id/负责席/审查席登记拒绝，暂停/未知/完成成员拒绝入批），心跳走 `supervisor-heartbeat`（真 id 须与批次现任一致、冒名/空心跳/已收口拒绝，逐路核验/处置追加同记录），失联走 `supervisor-handover`（接替人须等于登记失联接替人、任意新人绕登记拒绝，例外须 `--override-successor --override-reason` 显式+理由入处置记录，下一接替人不得等于旧监督/现任监督；先对账声明必填、旧监督处置留痕、状态置监督中断明标，接替人首心跳恢复进行中），`batch-close` 逐路核验与处置均非空、状态进行中、接替后有接手新逐路核验才收口（监督中断拒绝收口防凭旧核验洗白，只恢复心跳无新核验亦拒绝）；全部 mutate_ledger+CAS 可选、拒绝账本不变。指纹纳入 batches 防手改（tasks_live 同公式同步），旧账本无 batches 键兼容载入、首次机制写入迁移补齐重焊，删 batches 指纹不符载入拒绝不能洗白。`reconcile` 与接班探针（cron 第6步 succession_probe）共用 `batch_supervisor_alerts` 覆盖监督心跳：进行中/监督中断批次心跳过期>10分钟、首次检查期限已过且无逐路核验（与心跳新鲜度解耦，只处置新鲜心跳压不住逾期、有心跳文案点名有心跳无核验）、监督真id无 workers 登记/登记过期/已 finished、成员承诺不存在逐批点名报警（探针 category=监督报警 wake=true），已收口不报；心跳新鲜只证监督在岗核验不证成员进展。抽查指不出监督/账本心跳/处置记录的批次不合格。条件4另批已由指南落地8施工（2026-12-19 工部施工，待刑部审，本地未推云端）：`batch-register` 增 `--shangshu/--taizi` 尚书/太子真id字段入同一批次记录（旧 CLI 不传兼容、空字段明标未登记且 reconcile/探针报「批次三方未登记」，传则须同给且尚书/监督/太子/接替人两两互异、尚书/太子不得兼任成员施工/审查，拒绝账本不变；旧批次无字段照常心跳/接替/收口/报警不判损坏，接替人/下一接替人不得等于尚书/太子防接替后三方塌陷，override 不豁免；旧批次三方空缺可借 supervisor-handover --shangshu/--taizi 补登记处置报警、已登记不许借接替改人）；`supervisor-heartbeat` 逐路核验须覆盖全部成员（成员 id 边界精确匹配子串不算、`--checked-members` 结构化声明可补）或明标未覆盖（`--check` 写「未覆盖：ids」或 `--uncovered-members` 与实际一致），未明标/声明不符/非成员拒绝账本不变，核验记录落覆盖成员/未覆盖成员；`batch-close` 要求最近一条核验覆盖全成员（旧记录无覆盖字段按 detail 同口径复算，部分明标不许收口）；`batch_supervisor_alerts` 增核验新鲜度报警（已有核验且最近核验>10分钟报「监督核验过期」，只处置新鲜心跳压不住，无核验归首次逾期不重复，时刻不可解析报异常，恰10分钟不报，已收口不报）与三方未登记/同人/兼任报警，reconcile 与探针共用。隔离账本全路径演练 add→登记→逾期报警→heartbeat→核验过期→handover→接替全覆盖→close→探针/reconcile 核 18/18（证据 workspace/frontend-20261218/guide8-ext/演练记录.txt，演练时刻明标非真实批次）；execution_loop --selftest 184 PASS。真实批次登记→报警→接替全路径仍未验（演练不冒充），心跳身份无宿主认证、未登记批次事前硬拦未程序化照旧。GLM 周额度 0%（重置 2026-12-20 11:08:50 CST）零调用明标降级，MiniMax 额度0零调用明标降级。
- 承诺账本与执行闭环（焊账本已落地，刑部有条件通过 3 条件返工待复核，本地未推云端）：说出的「继续/已派/下一步」先入承诺账本再派活。账本 `backend/data/commitments.json` 为唯一真相（本地运行态不入仓，骨架空示例在 `backend/examples/commitments.example.json`）：每次机制写入持 flock 读-改-原子替换，`meta.version` +1、`meta.fingerprint` 指纹校验，`--expect-version/--expect-fingerprint` CAS 冲突拒绝覆盖；指纹不符、或非空账本 fingerprint 缺失/为空（删指纹绕手改检出）一律备份留证拒绝运行、不静默重焊，真旧账本采纳走 `execution_loop.py adopt-legacy --reason …` 显式命令+审计留痕（已焊/不符拒绝洗白）；relay-status/relay-state 等投影与账本不一致由 `reconcile` 点名报警、不回写账本。派发唯一入口是独占领取：`claim` 原子领取（仅待派、非暂停、非待批准、非未知，租约 60–3600 秒+token 凭据、账本只存 sha256，活跃租约重复触发拒绝不双派，`heartbeat` 凭 token 续租，过期回收留痕旧 token 失效）→ `dispatch-prepare`（注入→派活闸门双过才输出可 spawn 清单，不过标阻塞不放行；有活跃领取须凭 token）→ 登记 → 迁在跑（须可派+任务书指纹未变+准备当日有效+登记真在跑心跳≤10 分钟）。未知不重派：状态「未知」禁止 claim/prepare/refill/relay 派发，`update-status` 不许迁出，唯一出口 `adjudicate` 对账裁定（必填理由+真证据文件，迁完成另须审查回执结论通过）。审过才完成：迁完成审查回执（`--review-receipt`，非空、JSON 可解析、schema=console-receipt/v1、result 非空）结论须明示无条件通过，未通过/没通过/不予通过/尚未通过/有条件通过/暂缓通过（暂缓/延期/待定类只阻通过、不算封驳）/封驳回执一律拒绝迁完成（否定/条件词优先于「通过」子串，原回执校验/Python 纯判定/Rust transition 三处同表同序）；迁封驳返工回执结论须明示封驳/不通过，通过/有条件通过/未封驳回执拒绝迁封驳；回执含 task_id/seat 时校验与承诺 id/审查席对应，缺失在迁移留痕明标未绑定。尚书巡检跑 `reconcile` 对账（说了没派/心跳过期/登记无账/登记过期未收工（无 finishedAt 心跳过期逐路点名、在跑引用不重复，稳定收口10 盲区一）/finished登记无账（finished 且账本无对应承诺 24 小时窗内逐条报不自消、窗外只计数明标、已补账不报、补登已交付 id 前缀+标记双条件豁免计数，稳定收口17 盲区修复）/状态错位/超巡检/投影不一致点名）与 `refill-plan` 补满计划（只产计划，暂停/未知/已领取明标跳过）。席位/名册只认白名单；家族/额度预检已程序化（负责/审查不同席、家族齐全且不同、通道 quota-live 真读 ok 且剩余额度>0 未过期，缺失/未知/Codex 明标阻塞不派不编数，dispatch-prepare/refill-plan/relay 巡检同闸；家族/通道入账自报须与席位绑定真相源对账——真相源 backend/data/seat-bindings.json（scripts/seat_bindings.py generate 生成，运行态不入仓）已接线三入口预检本体：先复算指纹（与生成端共用 bindings_fingerprint，缺失/不符疑手改即拦下点名），再核字段一致性（verificationStatus=已核实须 bindingVerified=true 且 verifiedAt 非空可解析，否则按未核实明标不升级；family 字段须与通道家族映射推导一致，不一致拦），绑定缺失/入账通道家族与真相源不一致/负责审查家族冲突/真相源缺失损坏过期（>26 小时）一律拦；加速前端10 起 bot_quota 投影重算前自动核真相源年龄（>1 小时）/对账 truthFingerprint 一致性，过期或不一致自动重生成真相源+对账投影（flock 单写者、原子替换、席位档案不存在跳过不覆盖、BOT_QUOTA_TRUTH_REFRESH=0 关自动明标，状态透传投影 truthRefresh 与 snapshot_loop botQuotaTruthRefresh），snapshot_loop/refresh 链在跑即自动保鲜，链停仍会过期被拦不冒充；逐席未核实只在预检 detail 逐条明标、不单独拦派。当前 verified 7/14、onboarded 0（2026-12-19 指南落地5核重生成对齐，以真相源 seat-bindings.json 程序重生成为准，不再沿用旧记 13/13：历史 verified 13/14、onboarded 13 系加速前端9十三席按 fe8 后新指纹复审登记时成立；2026-12-19 21:17 夜刷新 GLM 周额度 0% 把 taizi/zhongshu-2/menxia/shangshu/hubu/gongbu-2 六席档案通道 glm→minimax 自动换绑，证据清单 provider 仍 glm、换通道须重测，故六席真测失效 verified 13→7，余已核实七席 zhongshu-1/libu-li/libu-li2/bingbu-1/bingbu-2/xingbu/gongbu-1；同轮夜刷新重写全部14席 BOT.md 额度/共享池文本，而注入载荷指纹含 BOT.md 全文（seat_payload.build_payload），13席 xingbuReview 登记指纹全不符、旧审失效，故 onboarded 13→0，证据文件 sha 完好非生成器丢登记、系证据与现档案 legitimately 失配；muse 无证据清单真测/试用/上岗审三闸缺。恢复须：六席待 MiniMax/GLM 额度恢复后按现通道真测+试用重登记，十三席待刑部（xingbu 席门下）按现指纹复审登记，施工不得自填指纹/自审恢复；长期防复发待裁 BOT.md 易变额度文本与审查指纹解耦，裁前每次额度刷新改 BOT.md 都会再失效上岗审）、organization bindings 仍全空、boundSeatCount=0（org route 口径；已与真相源对账接通 scripts/org_bindings_reconcile.py→org-bindings-reconcile.json，sansheng/bot-quota 分开计数 truthVerified 随真相源现为 7，agy/mcode adapter 已入表且 discover 档位证据待登记，真回复授权/minimax 同池证实/操作者确认拟登记名未齐不编造登记）、专业记忆 14/14 已回填真实履历（memoryPlaceholder=0，回填改注入指纹后九席已按新指纹复审登记恢复 onboarded=9、补位批三席落席重测后刑部上岗审登记 onboarded=12，见刑部审补位批/刑部上岗审补位批）；四闸证据入口 seat-onboard-evidence/v1 与严格上岗 precheck（只读不回写 organization）同在 scripts/seat_bindings.py）；暂停项目 `is_paused` 唯一实现在 execution_loop（结构化标识+全部文本字段/键名 `_norm_text` 单一规范化：全角转半角、去空白、繁体归一、变体同拦），claim/prepare/refill/迁在跑全拦，update-status 全迁拦；暂停条目唯一关闭出口是 adjudicate 限迁阻塞/完成+理由+证据+通过回执（刑部审继续开发条件2 方案ii 定版），解除暂停本身只许绽令改条目。状态迁移为 Rust `transition-check` 单判定（补位续批B 全量矩阵零不一致后切换：迁移表/未知出口/回执结论/暂停/终态判定唯一来源 Rust，Python 只提取事实，任一拒绝账本不变；回执形态/绑定、迁在跑登记/指纹、待审证据仍 Python 护栏），回滚 `TRANSITION_RUST_CHECK=0` 降级纯 Python 非等价明标 engine=python/degraded。prepare/refill 为 Rust `prepare-check`/`refill-check` 单判定（可派状态/暂停/领取活跃与过期微秒/待批准/kill+单日上限/家族额度预检含绑定一致性与阻塞文案/幂等、refill gap/want/池排序/逐项跳过与占用演化含跳过 detail，判定唯一来源 Rust，唯一写者仍 Python；文件读取/绑定指纹复算/时间解析/任务书指纹等同性/写锁路径规范化等事实提取留 Python，真 token 不传子进程只传 sha256；prepare 收尾复检与 relay 预检入口仍 Python 明标残余），回滚 `PREPARE_RUST_CHECK=0`/`REFILL_RUST_CHECK=0` 降级纯 Python 非等价明标，二进制缺失/畸形/事实提取异常 fail-closed（prepare/transition 拒绝账本不变、refill 不推荐）不回落造绿。宿主 spawn 未直连（claim 后仍须派活方走 prepare+登记+迁在跑，程序不真 spawn），连续失败熔断（execution 层）未补，不冒充已自主运行；刑部复核前不报完成、不推云端。原地更新走 `execution_loop.py update-fields --id … --reason …`（下一动作/巡检/阻塞原因/负责审查席及家族通道，必填理由+至少一字段、完成/未知/暂停拒绝且更新后变暂停亦拒绝、改负责席仅待派/阻塞非曾在跑无活跃 claim 且同批给家族+通道、改审查席仅待派/阻塞/在跑/封驳返工且同批给家族+通道、家族/通道单独变更视同改席、更新后不同席不同家族且通道禁 codex、改席清可派须重跑 dispatch-prepare、CAS 可选、拒绝账本不变），阻塞条目更新字段不迁待派洗字段、不手改账本。
- 接力只读巡检（原接力环已降格，tick 永不发包）：`python3 scripts/relay_loop.py tick` 只读巡检——读账本（指纹校验与 execution_loop 同口径：非空缺指纹/指纹不符按损坏报警不列待派发）+ 复用 `execution_loop.reconcile` 对账 + 暂停/未知/已领取/待批准/家族额度预检判定；只写 `relay-status.json` 投影（`mode=read-only-patrol`、`packets_new=[]`）与 `relay-alarms.jsonl` 报警留痕，永不写账本、永不写 relay-state、永不追加 relay-outbox、永不发唤醒包，重复 tick 不会重复派发。exit 口径：`0`=无报警（账本不存在=未启用明标亦 0）；`1`=有报警/待处置（待派发未领取、阻塞/封驳待迁待派、对账异常、未知待裁定、账本/state 损坏、kill switch、预检阻塞、投影不一致），处置入口是尚书/Muse 走 `execution_loop claim` 独占领取派发（阻塞/封驳须先 `update-status` 迁待派再 claim，直接 claim 会被拒），不是领取唤醒包；`2`=用法错误。已接入宿主 15 分钟 watchdog cron 第 5 步（无论第 4 步结果必跑，静默只指不发消息），exit 1 即报警待尚书按上处置。`ack` 只退役历史旧唤醒包投影（裁定关闭时 adjudicate 机制退役），ack≠派发、≠开工，开工只认登记心跳+账本在跑；relay-state 损坏报警 exit 1 不覆盖原 state，status 账本口径照实（账本完好报 ledger_enabled=true 并明标 state 损坏，不误报未启用）。宿主 spawn 仍未直连。health-live 供给：publish_web 为唯一写者（源经 backend/data/publish-sources.json 本地配置指向 watchdog 产出，落 backend/data 后一次调用同源双发 public 与已存在的 dist——dist 里 build 带入的只是构建时快照，不双发 at 会停住过期），snapshot_loop 每 30 秒双发（心跳 healthOuts 逐目录明标 at/年龄），横幅校验 at 年龄（缺失/不可解析/>5 分钟转 unknown 明标最后更新）。skill-registry-live 供给：snapshot_loop 2d 步每轮经 publish_web --files skill-registry-live.json 同源双发 public 与已存在的 dist（生产仍归 live_producers_loop skills 步，本步不重算、不直写、publish_web 仍唯一写者），源缺失/过期（generatedAt 年龄>300 秒）/state=error/同源不一致进心跳 skillRegistryError 明标不假绿、失败不连坐快照；心跳透传源 degraded/degradedReasons/residualCounts 为 skillRegistryDegraded/DegradedReasons/ResidualCounts（2026-12-19 加速学习25 刑部 conditional 2条件已返工、待刑部复核，本地未推云端：判定面与前端 getSkillRegistry+normalizeSkillRegistryDegraded 对齐——schema 须 console-skill-registry/v1、state 须四白名单 unregistered/empty/ok/error 不符恒 degraded=null+[]+null 且 skillRegistryError 明标 schema/state 形状问题，源合法 JSON 非对象守卫不崩心跳照落盘 error 明标非对象，counts 任一键>2^53-1 畸形 degraded=null/counts=null 合格 reasons 照透传，畸形/缺失/跨字段矛盾 degraded=null 不假绿，degraded=true 时 skillRegistryError 追加明标降级不背书、与既有过期/发布错误并存不覆盖，不连坐快照 ok；selftest 46/46）。tasks-live 供给（2026-12-19 加速前端12 任务真源接通）：承诺账本 commitments.json 为任务唯一真源，backend/collector/tasks_live.py 只读投影 backend/data/tasks-live.json（console-tasks/v1，四态 unregistered/empty/ok/error，指纹复算不符 error 不洗白，不输出领取/授权来源/绝对路径），snapshot_loop 2e 步每轮生产+publish_web 同源双发 public 与已存在 dist（生产失败/源过期>300 秒/state=error 进心跳 tasksError 明标不连坐，SNAPSHOT_TASKS_REFRESH=0 关整步，live_producers 只镜像+读数防双写者）；前端 api.ts 首屏并行读 tasks-live，合格未过期填 snap.tasks 并去掉 tasksNote 明标、history 产 kind=tasks 真件数，读不到/过期/形状不对保留明标不编数，人数与任务件数仍分开。alarm-summary-live 供给：`scripts/learning_alarms.py deliver` 把 outbox 未投递汇总卡组装 backend/data/alarm-summary-live.json 后经 publish_web 唯一写者同源双发 public 与已存在的 dist，逐处回读 sha256 一致才回写 outbox delivered=true/时刻/证据 hash，失败或不一致保持 not_delivered exit 1 不假报送达，已投递不重复发布（2026-12-19 加速学习12-A，单测 17/17）；发布载荷不带本机绝对路径（delivery.outs 只写根名 public/dist、markdown 内 outbox 路径相对化，旧未投递条目机制迁移重算指纹留痕、已投递旧条目不改不重发）；不在 publish_web DEFAULT_FILES（无告警时源缺失不连坐 refresh 全量发布），探针定时 emit/每日 summary+deliver 已接线宿主 15 分钟 watchdog cron 第 9 步、首轮留痕（加速学习17，次日 09:05 每日卡待验、不报已长期定时运行，见下条），空间未部署用户入口未验。前端已接读此文件（本地总览告警横幅），delivered只证供给面同源双发回读一致，≠用户已看到/已送达用户；空间部署+入口真验后才可报用户可见。
- 告警定时接线（2026-12-19 加速学习15 准备、加速学习16 改第 9 步、加速学习17 已接线首轮留痕，本地未推云端）：`scripts/alarm_schedule.py tick` 为宿主 cron 唯一调用面（零模型，复用 learning_alarms 去重/锁/outbox/deliver 不另起账本）——每轮读 quota/health/freshness/relay/seat-bindings/tasks/routine-log 七类确定性源越阈值 emit（停更读数稳定桶防刷屏、GLM 沿用 glm-week-quota 既有条去重、待注册跳过且厂家 ok=false/无可读百分比不关旧条（仅 ok=true 读到百分比才有权自动关）、源恢复自动关本程序旧条、源读不到发 source 告警不关旧条、人工告警永不自动关），每日 Asia/Shanghai 09:05 起第一轮 summary+deliver 同日幂等、新 critical 当次升级不冒充每日完成、deliver 失败 exit 1 保持 not_delivered、state 留 immediate_pending 次轮 tick 只重试 deliver 既有卡不重复追加；须排在巡检第 7 步 learning routine、第 8 步 ensure_watch 之后为第 9 步（续批19/20 顺序裁决：ensure 先落占 8、告警后落 9，段首唯一标记 `alarm-schedule-step9`、回滚按标记删段不误删第 8 步，顺序相反须改号 diff 送刑部复核不得直接粘贴；同轮探 eval/回填失败，写文件不重叠无共享锁，无论第 7/8 步 exit/静默结果本步必跑、静默只指不发消息）。宿主 cron 第 9 步条文（完整可粘贴段落+接线后验证+回滚，2026-12-19 加速学习16 改号）在 `docs/告警定时接线-宿主草案.md`；**已接线**（加速学习17：ensure 第 8 步 20:08 CST 先落地后，20:09 CST 只在正文末尾追加第 9 步整段，正文 11814 字符 sha256 `d0ab9f310f16ee5b3135c5ce8666b851e499616b32b6a64c33cfc4e7ef5624a2`，标记恰 1 处、第 8 步为严格前缀；20:16:52 CST 首个真轮 alarm tick caller=watchdog-cron ok=true、GLM 既有条 count 2→3 未建第二条、outbox 恰+一张 delivered 三处 sha 一致，同轮 routine/ensure_watch 链对齐，证据 `workspace/frontend-20261218/加速学习17-施工.md`）。首轮留痕不报已长期定时运行，次日 09:05 每日卡待次日验；delivered≠用户已看到，空间未部署。单测 test_alarm_schedule 12/12、test_learning_alarms 17/17。次日每日卡验收用只读校验器 `scripts/alarm_daily_verify.py`（加速学习18：窗口前 snapshot 基线、窗口后 verify --date 当日 --baseline 基线，exit 0 才成立，未到窗口 exit 3、手动 caller 冒充/未投递/三处 sha 不一致 exit 1；永不写生产永不跑 tick），单测 test_alarm_daily_verify 15/15。审查修复1（2026-12-19，刑部独立审通过pass，回执receipts/reviewfix1-xingbu.json）：校验器全证据面 strict UTF-8 解码（非法字节不洗替换符判好）、按 \n 切行（U+2028/U+2029 不拆行）、parse_jsonl/collect state·live/baseline 加载四处深嵌套 RecursionError 收口 error 点名不抛栈；baseline_damage 形状收紧（error 键必备、lines int 非 bool 非负、非 dict 守卫）；单测 test_alarm_daily_verify 18/18。审查修复3（2026-12-19 工部施工，刑部有条件通过两条件返工后刑部另一实例复核pass、回执receipts/reviewfix3-xingbu-recheck.json，本地未推云端）：校验器 jsonl 坏行按位置归属修旧坏行永久毒化——按字节 \n 切行逐行 strict 解码，坏 JSON/非对象/深嵌套/非法 UTF-8 计坏行记物理行号+hash 不再整文件 error；坏行以最近可解析时刻锚点区间归属（跳过 at=None 行、区间只变宽，返工条件2；log 相关区间=目标日、outbox 相关区间=[窗口,∞)，基线已存坏行行号+hash 双匹配且以 captured_at 为上界，基线已证 captured_at<相关起点直接 outside 不被邻居乱序覆盖），区间不重叠的历史坏行 detail 明标不降级，重叠/文件尾未闭合/文件头未闭合/无锚点/锚点乱序/锚点时刻不可解析 fail-closed 点名行号（非基线乱序坏行仍 suspect、可能永久毒化，恢复=清理坏行后窗口前重跑 snapshot，不宣称永久毒化清零）；基线坏行消失/变更/移位 fail-closed，log 另核基线前缀 bytes+sha256（append-only 改写/截断即 fail，outbox 因 deliver 整文件回写不核前缀）；log 坏 at 的 daily_ran 行同按区间归属（历史行明标不降级、无法排除属目标日仍 fail）；snapshot 基线新增 log/outbox bad_lines+bytes，旧基线 error 非空仍损坏须窗口前重跑 snapshot。writer 侧同型盘点：learning_alarms load_records/load_outbox 与 alarm_schedule routine 探针改按 \n 切行（U+2028 不拆行）+非 UTF-8/深嵌套收口 Reject/SourceError 点名不抛栈；writer 坏行跳过明标超限另批（save_records/deliver 整文件重写跳过即丢条、load_outbox 跳过破幂等，须隔离迁移设计，不夹带）；routine 探针只读末行历史坏行本不毒化（返工条件1：read_bytes 按字节切行只 strict 解码最后非空行，历史非 UTF-8 行同口径不毒化，末行非 UTF-8 仍 SourceError）。单测 test_alarm_daily_verify 25/25、test_alarm_schedule 14/14、test_learning_alarms 18/18、test_patrol_attribution 24/24 不回归。续批29-A（2026-12-19 工部施工，刑部首审封驳后返工待复核，本地未推云端）：只读校验器 `scripts/patrol_summary_verify.py` 补摘要缺行检测——ensure 按 cron 第8步十码契约（exit0/1 形 anchors 恰两元素七码之一、可选行尾 note=查不到前轮摘要按第1轮，exit0 无 alarm/exit1 至少一 alarm/两锚点不重复含本轮；exit2 形 anchors=unavailable verdict=exit2三码之一、可选 note=查不到前轮摘要按首轮，明标降级不查含入、patrol HHMMSS anchor 仍对齐），patrol note 按第10步八码枚举逗号组合（降级码须 exit2 三表 none、anchor=unavailable/anchor-mismatch 明标豁免对齐不放松其余自洽），步号限 {1,4,5,6,7,8,9}/biz 限 {5,6,9}、时刻 HH<24 MM<60 SS<60、矛盾摘要全拒；空摘要/缺行/重复/矛盾 exit1 只证摘要证据不成立不等于机制失败，永不写文件不补行，selftest 59/59；分类器 detail/note 加观察项明标（succession 窗口仅1行无 g 收尾重跑留痕、caller 自报不可区分手动冒充、ensure 无 caller），不改判定/exit，test_patrol_attribution 24/24。摘要为空/收尾重跑缺行根因在 cron 正文执行侧未改，改法草案见证据待裁决；exit0/1/2/降级轮/连续计数仍无自然轮定式行证据未验证。MiniMax/GLM 额度0零调用明标降级。
- 巡检失败归因分离（2026-12-19 续批24-A，本地未推云端）：整轮 cron status=failed 不许混报——先跑只读确定性分类器 `python3 scripts/patrol_attribution.py [--anchor ISO] [--watchdog-status 路径]`（按锚点窗口读 ensure/succession/routine/alarm jsonl+relay-status，watchdog-status 显式给按锚点窗口语义判（时间戳在 [锚点-180s,窗口hi] 内 ok、新于窗口 hi 系后轮覆写 unknown 明标、旧于锚点-180s 线断 mechanism_fail；不按判定时刻新鲜度判、判定晚不推翻窗口内证据、后轮时间戳不冒充本轮），默认文件不存在时以本轮 ensure 子步 alive 佐证并明标），逐歩（1/4/5/6/7/8/9）分 mechanism_ok/mechanism_fail/business_alarm/unknown_missing，整轮归因与 exit 码：0=ok、3=business_blocked（机制步全好、仅队列断档 reserve_needed/GLM critical/待派受阻等业务阻塞，不得报机制失败）、1=mechanism_failed（ensure ok 非 true、routine eval 新失败、alarm tick ok=false/source_errors>0、账本/state 损坏、watchdog 线断未恢复、窗口闭合断行/重复，混合时机制优先）、2=unknown（用法错误或证据缺失/窗口未闭合，不得判 ok）。分类器永不写生产文件、不改 cron；单测 `scripts/test_patrol_attribution.py`。2026-12-19 20:46:52 CST 真轮亲验 business_blocked/exit3（机制步 1/4/7/8 好、业务步 5/6/9 报警），与该轮 cron.runs failed 系 worker 自报业务阻塞一致。续批26已落地宿主巡检第10步（2026-12-19 21:21 CST 只追加续批25刑部终复核可落地整段、1-9步逐字不动，正文17064字符 sha256 `d19024b6f96ed65d966f4e13879d521cf1dfa0d4ee6c7f4f519cd0b80677ced8`、段标记 `patrol-attribution-step10-续批25` 恰1、删段还原基线11814/`d0ab9f31…`；每轮第9步后必跑分类器一次、摘要留 `patrol_attribution exit=… verdict=… anchor=…` 行，锚点以本轮证据定位、拿不到降级unknown不冒充，exit3不得报机制失败；首轮自然锚点 2026-12-19 21:31:52 CST 摘要 `patrol_attribution exit=3 verdict=business_blocked anchor=213152 fail_steps=none biz_steps=5,6,9 unknown_steps=none` anchor 对齐接线成立，手动跑不算接线证据；证据 `workspace/frontend-20261218/续批26-A证据.md`，刑部独立审有条件通过、段文歧义改号diff待复核落地、不回滚）。续批27改号已落地（2026-12-19 22:02 CST 刑部复审通过后统筹/尚书落地，本地未推云端）：第10步段标记 `patrol-attribution-step10-续批25`→`patrol-attribution-step10-续批27`（步号仍第10步），1-9步逐字不动、schedule未改，正文18209字符 sha256 `5cd5046568de17399fdb5ad7930374b8a37459d6bc2ef83a05cad1b1f8707a92`、新标记恰1旧标记0、步号1/4/5/6/7/8/9/10；修订口径：同轮本步至多发一条（首轮/节奏/额外补发互斥）、节奏轮全部已报也发汇总加note、note=already-reported只许全部已报时加（部分已报分列已报/未报）、pending抑制失效首发不顺延、pending-only例外须unknown每步同因已报（{1}单独不适用）、连续计数按轮计同轮多行取末行、无ensure时relay下界收紧anchors[1]、分类器schema损坏枚举闭合（exit/步表矛盾全归classifier-unavailable定式exit2 unknown三表none）；旧正文备份 `workspace/frontend-20261218/续批27-cron旧正文备份.md`（17064/`d19024b6…`，回滚换回整份），证据 `workspace/frontend-20261218/续批27-落地证据.md`。审查修复1（2026-12-19，刑部独立审通过pass，回执receipts/reviewfix1-xingbu.json）：jsonl strict 解码收口（非 UTF-8 整文件 unknown 点名）、按 \n 切行、深嵌套 RecursionError 计坏行，watchdog/relay 单文件同捕；坏行按相邻好行区间位置归属——窗内/相邻区间降 unknown 点名行号（有效行不遮蔽）、窗外旧坏行 detail 明标不降级（历史坏行不永久毒化）；单测 test_patrol_attribution 21/21。同批 trial_records_check 审查修复1：账本行非对象/深嵌套转 ValueError、register 不清 version、version 缺失 fail-closed、模拟词英文词界补表（test/fake/demo/sample/placeholder，latest 不误拦、证据列不查）、竖线变体补表+藏行收紧（散文四竖线放行）、NUL 入 errs、声明条数限长、技能名负向断言（foo+/foo- 过），selftest 44/44，生产试用8项0条 exit0 不回归。审查修复2（2026-12-19 工部施工，刑部独立审有条件通过、唯一条件返工后刑部复核通过（证据 workspace/frontend-20261218/刑部复核审查修复2.md），本地未推云端）：trial 藏行增「分段恰5列且第二段像时刻」堵首段非时刻拼行绕过（竖线变体含‖/∣/┆同口径、尾竖线不计列、零宽及U+034F/U+061C夹时刻首同拦、散文五段第二段非时刻放行；返工闭唯一条件：时刻头匹配前分段NFKC归一，全角冒号/连字符时刻１２：００/２０２６－１２－１９首/二段同拦，只归一分段不整行归一防＼折反斜杠脱离翻译表，selftest 50/50，生产试用8项0条 exit0 不回归；6段以上首段非时刻、表头前藏行不判不计条数、表外不可见字符/竖线变体、异体破折号日期（U+2013/U+2212等）明标残余不判，恰5段第二段时分开头散文（含NFKC折出①:00类、班次表式）误伤为启发式已知代价须改写散文）；patrol 坏行 detail 分型明标——文件尾坏行区间未闭合保守 suspect 与窗内/相邻区间、文件头左侧未闭合、无好行锚点、相邻乱序、相邻 at 不可解析分开点名，判定不变 fail-closed（mtime/prev 远早于窗不作不降级依据，下一好行落盘闭合区间后归窗外自解），单测 test_patrol_attribution 24/24；alarm 任一坏行整文件 error 旧坏行永久毒化属同型残余，大改另批明标本批未改（单测 18/18 不回归）。该残余校验器侧已由审查修复3 修（见上条，刑部复核pass），writer 侧坏行跳过仍明标另批。
- 接班回路探针（P1，本地未推云端）：15 分钟 watchdog cron 第 6 步必跑 `python3 scripts/succession_probe.py --caller watchdog-cron`（零模型 token、不写账本/投影/登记、不发包；exit 0 无事跳过/1 有动作按 actions 走 claim→dispatch-prepare→登记→独审→回写→refill/2 坏账本报警停派）。每轮追加留痕 `backend/data/succession-probe.jsonl`（运行态不入仓，带时间戳/caller/判定/账本版本指纹并引用前轮 prev 形成跨轮链；手动跑默认 caller=manual 不冒充无人触发，`--no-trace` 纯只读）。无人值守真两轮已证（2026-12-19 15:03/15:17 CST 两轮 caller=watchdog-cron 与 cron 定时触发对齐、prev 链连续、exit0 正确不派发，刑部审推进确认）；处置路径（exit1 claim→prepare→派发→独审→回写→refill）无真待派未实证，不造假任务，等真待派由无人轮处置留痕才算过；goalWakeup=disabled、宿主 spawn 未直连照实保留，不报自主运行。队列断档程序化（2026-12-19 15:26 交批后断档至用户追问教训）：探针输出 queue 储备口径（下限至少一批待派或在跑），目标未完成（非暂停）且无可派储备（reserve 以真正可派数为准：暂停/待批准/claim/依赖/写锁挡待派不算储备、在跑无心跳不算储备；探针 queue 已同步 refill 同一预检真口径（稳定收口7：family/quota precheck+依赖/锁/审查容量/claim/暂停/待批准/kill/单日上限，quota-live/seat-bindings 与 refill 同源、--quota-live/--seat-bindings 可覆，读不到/stale fail-closed dispatchable=0 明标），queue.dispatchable_pool_count/nominal_pool_count/reserve_blocked/warning/skipped 逐条挡因（含 reason，与 refill-plan 同一文案函数）、reserve_basis=dispatchable_refill_precheck，全被额度挡 reserve_needed/warning 不静默；actions 与 queue 同口径（2026-12-19 指南落地1 假进展修复：待派只有在同一 refill 预检 dispatchable 集合内才标「待派可领」wake=true，家族/额度预检不过、quota 读不到/stale fail-closed、依赖/写锁/审查容量/kill/单日上限挡一律标「待派受阻」wake=false 并在 reason/next 点名挡因，不再 claim 口径标可领与 queue 自相矛盾；储备缺口由 reserve_needed/队列断档唤醒生成补位；kill/单日已满的 refill_quota_full 且非 dispatchable 条目 queue.skipped 与 refill-plan skipped reason 同步点名真因「kill switch 生效/单日 spawn 上限已满，只告警不派」不写名额已满，单一文案源 _refill_skip_reason，actions 与 skipped 逐字一致；单日余量部分封顶时待派可领 reason 明标余量不宣称单日上限全过）、无有账在跑（登记新鲜且账本在跑对应；无账在跑单独明标 unledgered_running_ids/warning 不计入储备/gap、不得压 reserve_needed=false，稳定收口10 盲区二）时 queue.reserve_needed=true（只表达储备事实不随其他唤醒置 false；唯一未完成是未知时先 adjudicate 不生成储备）；queue.reserve_blocked 明标名义待派池非空但真可派为零，无其他唤醒动作时另发 category=队列断档 唤醒生成储备（先核未登记真在跑补登记，确认无人从未完成条目拆可做子项入账至少一批待派同轮派发，全卡外部拆可做部分或更新阻塞报用户一次），不许判无事跳过；refill-plan 以预检后真正可派数（recommend+仅名额已满类 skipped；额度/依赖/锁/审查容量/claim/暂停/待批准挡不算）判 queue_starved/reserve_needed，输出 dispatchable_pool_count/nominal_pool_count/reserve_blocked/warning（gap=0 且下一批全被挡 ok 可 true 但 warning 明标不得静默，gap>0 且可派为零 alerts 点名全被挡，reserve_action 区分池空生成与全被挡拆子项/等重置）；update-status 交卷/迁完成结果带 queue（同 refill 预检真口径，锁外预读 quota/bindings 事实、锁内已读 doc 纯计算）与 queue_reserve_warning，汇报前先补储备。不依赖 GLM 储备候选程序化（2026-12-19 指南落地2，指南 v3 硬差距2）：refill-plan 与探针 queue（经 reserve_assessment 同一函数 `execution_loop.non_glm_reserve_candidates`，交卷 queue 同透传）恒带 `non_glm_reserve_candidates` 字段——reserve_needed=true 且待派被额度挡时，基于 seat-bindings 真相源+quota-live 真读（与预检同源同读）列可用非 GLM 通道席位（额度真读>0、逐席带剩余与核实状态，未核实只明标不升级；不可用席逐席点名原因），逐条被挡待派给可拆子项建议（保守白名单+共现默认不可拆+规范模板唯一路径，指南落地2返工10收口明示、返工11刑部终复核8后取消否定禁区自由文本 generated 路径终结枚举循环：generated 只认规范模板一条路——下一动作字段经 _reserve_normalize 规范化（NFKC+剔 Unicode 类别 C* 全部（Cc/Cf/Co/Cn/Cs）与 M* 全部（Mn/Mc/Me）、首尾空白剔除，外部模式/共现否定覆盖/规范模板其它字段三处扫描与模板判定共用同一函数，扫描另加 compact 第二文本（规范化后只留 [a-z0-9\u4e00-\u9fff] 再跑限定/否定语义/外部域提及含 compact 内否定禁区覆盖/依赖标记，只加挡不加豁免，空白字形/分隔符/标点拆已知脏词同判、跨字段拼形保守误挡明标，指南落地2返工12刑部终复核9））后严格全等「现在可独立做：只读核查/清单重冻/390核验/文档脱敏」之一（冒号全半角/全角数字经 NFKC 折半角均可，内部多字/限定/重复/尾随标点/非枚举同义一律近似模板不可拆），且目标/阻塞原因/验收无未覆盖外部域提及/限定/否定语义/依赖标记，建议子项只给模板类型（一条一类型）；自由文本声明（与部署无关/不依赖上线/部署前可独立做/现在可独立做只读核查等）与否定禁区自由文本（未推云端只读核查/禁止推云端清单重冻/不部署只读核查现状等）一律不算明示，默认不可拆明标「非规范模板/缺明示独立声明」，机器不再从自由文本猜独立性、不再逐说法补表。否定禁区提及仅作模板正例其它字段豁免：全部外部域提及（强词根裸用部署/上线/发布/批准/授权/登录/推送/同步/续费/开通/回复等+状态决策词+外部域名词+英文域词）均在否定禁区内时未推云端写进目标/阻塞不误挡模板正例，任一未覆盖即共现不可拆点名共现词；限定扩全文任一分句（疑问/推测/传闻假设/程度/非现在意愿/英文闭类词含十有八九/据悉/他说/要是/应当/暂时/改天/吧/呢/tentatively 等，隔填充句/重复洗白照挡），尾扫补莫/甭/非/毋+汉字与分句末语素及状态子类（悬着/黄了/泡汤/瘫痪/停工/崩了/是假的/纯属虚构/failed/broken 等），保守误挡明标接受、不称全覆盖。派活方填写规范：下一动作只填模板原文、目标/阻塞/验收清掉未覆盖外部域提及/限定/否定语义/依赖标记（禁区信息可写目标），多类型拆多条；生成率下降属预期保守代价（否定自由文本亦不再生成）。无安全子项/共现/带依赖标记/缺明示默认不可拆明标原因，generated 假储备宁缺毋滥，储备生成率下降属预期保守代价；施工/审查均可用非 GLM 席、不同席且不同厂商家族组配对——antigravity/gemini-cli 同组 google-gemini、claude-code/muse-host 同组 anthropic-claude、qoder/qoder-cn 同组 qoder，同厂商不同通道不得配对，唯一可用席全同组判 no_splittable_candidate；available 席带 vendor_family_group、pairings 带双方组键与核实状态，原审查席可用且组不同优先保留；muse-host 席 quota 查表键与 by_provider 同规范化且候选查表局部别名 muse→musehost，quota 注册 muse-host/muse/Muse ok 时真读列可用）或不可拆原因（暂停/待批准/已领取/依赖/写锁/审查容量/kill/单日/目标或下一动作或阻塞原因或验收含外部条件——强词根窗口模式匹配（execution_loop._EXTERNAL_PATTERNS 为准，不再逐词补表、不宣称同义变体全覆盖）：强词根（部署/上线/发布/发版/上架/切流/灰度/合并/并入/批准/审批/审核/授权/点头/登录/上传/推送/同步/付款/支付/充值/续费/开通/回复）后 0–4 字窗口（不跨分句）内出现后/以后/之后/完成/完毕/结束/成功/通过/生效/就绪即命中（部署成功后/审批通过后/合并PR后等任意短插入），等/待/须/收到/拿到+强词根同判，弱词根同意/确认只认人称或等/待/须语境；目的地动作+到/至+云端/远程/线上/生产/正式环境/服务器/GitHub/仓库/分支/PR/main、正式版/线上/空间/云端更新后、她/用户/绽+看过/试过/验收/回复/同意/确认、真机/手机看完试完看过试过验收、英文 deploy/push/merge 窗口+后与 deployed/merged/pushed/released+后、额度重置/通道恢复算外部条件，匹配前规范化（_reserve_normalize：NFKC+剔 C*/M* 全部类别、去空格小写，三处共用同一函数；compact 第二文本只留 [a-z0-9\u4e00-\u9fff] 再跑限定/否定语义/域提及/依赖标记只加挡）；否定只认同分句紧邻命中词前（未/不/勿/禁止/不得/不能），分隔符；。，、：:/换行| 全认不跨分句，不得不/不能不双重否定不吞，命中/提及/声明后否定语义形态泛化+状态闭类词（任意汉字+不+任意汉字 X不Z+分句起头不+任意汉字+没/无/未/难/别/勿/禁+任意汉字+搁置/暂停/停滞/受阻/遇阻/卡住/暂缓/推迟/障碍/阻碍/僵局/瓶颈/欠缺/尚缺/困难等+英文 impossible/cannot/stuck 等，不再逐说法补表；外部模式/共现否定覆盖/规范模板其它字段三处共用同一尾扫），全文任一分句有限定闭类词时禁区亦不算全覆盖（可能未推云端/隔句也许类照挡，与规范模板其它字段同口径）；尾扫跨分句分隔符续看至扫描文本尾、扫描前剔除有效明示声明与否定禁区提及片段（不依赖上线内不/与部署无关内无/双禁区未推云端，未上线后一禁区的未不自伤，伪明示不剔除）、不以安全子项为停点时否定不吞/不覆盖/声明不算明示（未推云端只读核查，难搞/未上线只读核查，未能进行/不部署只读核查，不通/未推云端只读核查，暂停/现在可独立做只读核查，别做/禁止进行/有困难/先搁置/impossible 仍外部条件/共现/缺明示挡，真禁区提及（未推云端/禁止推云端/不部署/未上线/不登录及双禁区）尾部无此形态仍豁免外部条件/共现判定（仅作模板正例其它字段豁免，下一动作非规范模板时仍非规范模板不可拆、不生成），尾部带未定/难得/别名/查不改/无误类字样保守误挡明标接受，不宣称限定/状态同义全覆盖）；壳通道 zcode/opencode-go 背后模型线未核实不列可用不参与配对明标原因，quota provider muse/Muse 候选查表局部别名并入 muse-host 真读）；status 分 not_applicable（reserve_needed=false 或无待派被额度挡）/fail_closed（quota 读不到/stale/过期、bindings 缺失/指纹不符/过期、预检判定不可用，明标不可生成不编造席位额度）/no_available_non_glm_seat/no_splittable_candidate/generated。候选只是建议（suggestion_only=true）：不自动入账、不自动派发、不绕 claim/dispatch-prepare 预检、不改原条目负责席冒充改派，派活方核对后按任务书四要素落文件 add 入账再走原闸门；GLM 编码路数仍明标降级未达标、候选不计 GLM 路数。宿主 cron 第 6 步 h 同步。
- 大事/L2 开工前必做失败预演：在任务书里倒推翻车原因按概率×杀伤排序，
  写清早期预警、止损动作与备用方案；命中预警先止损再处理，不盲试。
- 进度只认落盘和最后活动时间，界面显示「在跑」不算证据。
- 回执脱敏机制（2026-12-19 加速前端15-A，本地未推云端）：新回执落盘后必跑 `python3 scripts/receipt_sanitize.py check`（默认扫 receipts 下全部 JSON，也可指定文件/目录），命中 exit 1 点名文件行号不回显私人路径；`fix` 把家目录下 workspace 绝对前缀改 workspace 相对路径、裸家目录改文字占位，原子写、判定字段（task_id/seat/result/at/schema/kind）逐字不变、相对路径须可定位，无法安全相对化（非 workspace 子路径、穿越、URL 内嵌、判定字段内命中等）fail-closed 整批不改。判定口径与 gate-push-scan 本机路径同表（同正则形、占位白名单读 gate-scan.conf.json），不替代 gate 全量扫描；推云前必跑 check + 带扫 wrapper `scripts/gate-band-scan.py --upload-set` 扫确切上传集（裸跑 gate 不算带扫）。CI 工作流 gate-push-scan 另有一步跑本脚本 --selftest 与 check；**宿主自动触发未接通**（无 cron/hook 在回执落盘时自动跑），靠落盘者与推云流程执行，不报已自动防复发。
- 回执口径校验（2026-12-19 MiniMax编码5+刑部conditional两条件返工，本地未推云端，待刑部复核）：`scripts/receipt_standard.py check [文件或目录...]` 只读批量核口径、永不改回执/账本（默认扫 receipts/，`--json/--strict/--all/--ledger <账本>`，exit 0 无 error、warn 不拦、`--strict` warn 亦退 1、1 有 error、2 用法/路径不存在，坏 JSON 计 error 不崩整批）。口径：必填 schema/task_id/seat/result/at/evidence（notes 缺 warn、未知字段 warn、重复键 error）；result 规范值恰 pass/conditional/reject，别名恰 通过/有条件通过/封驳 warn 给规范化建议，partial/conditional_pass/passed 等白名单外 error（passed 不认别名：存量0张、口径只认中文三别名，与無條件通過等从严一致，auto_backlog PASS_WHITELIST 系 ready 分类另一层不反推）；task_id 承诺 id 形、非 AUTO- 只记 info，给 --ledger 另核账本有此 id 且 seat 对应审查席、不对应负责席（本地 slug↔中文席名全表14席含一席/二席，seat 与账本席名各映射 slug 集合交集判定，无后缀工部/兵部/中书按该部两席集合，自审同口径，不动 auto_backlog）；seat 规范 slug 14 席表、旧别名 warn、表外 error；at 可解析不未来（容差 300 秒）、无时区 warn；evidence 非空数组相对路径实存拒穿越（复用 auto_backlog 同一判定三基准，字符串形本工具 error 收紧、issue-check 仍容忍明标差异）；conditions 须非空字符串数组、pass 非空 error、conditional/reject 缺失 warn。真跑存量 184 张（2026-12-19 22:05 CST，并发批次持续新增回执、数字以时点为准）：合格 141/仅 warn 38/error 5（result 白名单外 partial4+conditional_pass1），warn conditions_missing28/result_alias10/notes_missing10，带 --ledger error 23（task_id 账本无此 id 22，批次名错配存量）；存量不回改、不设祖父豁免，新回执按口径签、错配重签绑定回执。不替代 issue-check 全绑定与 receipt_sanitize 脱敏；宿主自动触发未接通（无 cron/hook/CI 步），靠签发者与巡检执行。返工真跑193张（22:11 CST）：合格149/仅 warn39/error5，带 --ledger 合格141/error23（错席/自审0），较刑部审186张漂移+7张并发新增、无回归。GLM 周额度 0%（重置 2026-12-20 11:08:50 CST）零调用明标降级；返工 MiniMax 真派1路429 Token Plan上限硬停、≥2路未达标明标降级，DeepSeek 2路真派。存量处置（2026-12-19 MiniMax编码6+刑部conditional两条件返工+另一实例复核pass限定口径，本地未推云端）：`scripts/receipt_standard.py disposition [--json] [--ledger <账本>]` 对每张 error/warn 回执恰给一个主分类（覆盖断言分类数=error+仅warn、无遗漏无重复，不过 exit2），永不回改旧回执/手改账本/代签/祖父豁免；优先级 superseded（同 task_id+seat 更晚无 error 件，或同批次 batch_key 相同已有更晚同席绑定账本无 error 件，warn 明标、监督/审查席自有任务不作 superseder、同 task_id 依据优先，旧件保留历史不再作迁完成依据）>result_remap_needs_resign（partial/conditional_pass→conditional 限定口径入 notes，须原审查席真审重签才生效）>needs_resign（其余 error，账本错配按批次键/登记 id/审查席对应给候选承诺 id+依据+置信度，候选排除监督与审查席自有任务、审查席不符扣分明标、置信按相邻候选最小分差判定同分/分差≤10 一律 ambiguous 且不得 high、high 仅唯一最高且领先>10，找不到明标 no_ledger_match，只列队列不代签）>warn_accept_historical（仅 warn 历史接受不回改）；duplicate_task_seat 逐组判现行依据（最新无 error 件为准，结论变化/无合格件/最新件不合格/同刻并列异结论明标（按解析后时刻判，+08/Z 异时区写法同刻同组、解析失败件不并组），后者 ambiguous）；跑前后回执+账本 sha256 核对不一致 exit2；exit 0 无重签队列且无 ambiguous 组/1 有重签队列或 ambiguous 组/2 用法路径账本/断言/hash 失败。返工真跑 247 张（2026-12-19 22:30:21 CST 时点，并发漂移以时点为准）：合格191/仅warn32/error24，分类 superseded28/needs_resign16/warn_accept_historical11/result_remap_needs_resign1，重签队列17，重复组9 ambiguous 0；较刑部审 232 张/error23/重签16 漂移系并发新增回执（新增 error 为 xingbu-guide5-1219 task_id_not_in_ledger 且 no_ledger_match，重签队列 16+1），非返工回归；fe12 两件三候选同分100 全 medium+ambiguous 无 high 误标、fe13 两候选同分40 均 ambiguous，check --ledger 对账一致、hash 跑前后不变、exit1，selftest 57/57；处置清单 workspace/frontend-20261218/minimax6/处置清单.json（返工后真跑版带时点）。MiniMax 周额度0%零调用、GLM 周额度0%（重置 2026-12-20 11:08:50 CST）零调用均明标降级、每批≥2路未达标，施工与返工 DeepSeek 各 2路真派。MiniMax编码7重签队列核账修复（2026-12-19，本地未推云端，刑部独立审pass限定口径）：superseded 增跨席唯一例外——同 task_id 在账本、旧 seat 与账本现审查席不符、更晚无 error 件 seat=现审查席时旧件 superseded（basis=same_task_id_ledger_reviewer，同批次不放宽跨席；guide4 旧刑部件曾虚增重签队列、重签亦无法绑定）；必填字段缺失且无 task/seat/result 的疑非回执件（误放 receipts/ 的真派原始输出）next_action 明标先核归属移出/补全、不得按重签代签。selftest 60/60；真跑 263 张（2026-12-19 22:41:37 CST 时点）合格203/仅warn33/error27，分类 superseded30/needs_resign18/warn_accept_historical11/result_remap_needs_resign1，重签队列19（high唯一席符3/fe12同分ambiguous2/候选席不符low7/no_ledger_match5/疑非回执2），check --ledger 对账一致、hash 不变 exit1（并发写入打断两跑 exit2 fail-closed 后重跑成立）。核账 workspace/frontend-20261218/minimax7/重签核账.json，未代签未回改。MiniMax/GLM 额度0零调用明标降级、每批≥2路未达标，DeepSeek 2路真派。
- DeepSeek/MiniMax 硬化四函数（2026-12-19 DeepSeek编码2，本地未推云端）：`scripts/deepseek_hardened_checks.py` 含 reserve_status/check_receipt/freshness/dedup_alarms（批1刑部条件2硬化，route-a/b DeepSeek 真派、route-c/d MiniMax-M4 真派，逐字机械合并）+ CLI `--selftest` 与 `check-receipt <回执.json> --task-id <id> --seat <seat>` 签前自验（结构合格 exit0 含 result=reject/封驳、不合格 exit1 点名、用法错/缺文件/坏 JSON/重复键 exit2，exit0 不等于批准）。**未接关键判定链**：不与 Rust 单判定双判，reserve/freshness/dedup 仅可导入库+自测，签名流程未调用前不宣称判定链硬化。单测 `scripts/test_deepseek_hardened_checks.py`。GLM 周额度 0%（重置 2026-12-20 11:08:50 CST）本批 0 路明标降级。刑部有条件通过条件1（CLI 组装段三洞）已返工、刑部复核通过（pass，限定口径）：深嵌套 JSON RecursionError 归 exit2 点名「无法判定: JSON 嵌套过深」无 traceback、重复选项空格/等号/混合形均 exit2（逐 token 扫描，`--` 后不误数）、主/子 parser `allow_abbrev=False`（`--task` 等缩写 exit2）；四函数段零改动；check-receipt 接签名见下条（DeepSeek编码3 advisory 接线，待刑部独立审）。
- 签名流程词法 advisory 接线（2026-12-19 DeepSeek编码3，刑部有条件通过3条件已返工、刑部另一实例复核 pass 限定本地三条件闭环，本地未推云端）：`scripts/auto_backlog.py issue-check` 全绑定校验仍唯一权威（exit/triage 只认它、triage 不跑 advisory 分类零改动），附加 `deepseek_hardened_checks.check_receipt` 词法核对字段 `lexical_advisory`（`issue-check --json` 输出 {ok,errors,lexical_advisory} 单对象，文本模式 stderr 一行 `[advisory词法核对·非批准]`）。适配只改最小副本：schema 原样、task_id/seat 按账本身份模拟（notes 明标）、result 精确变体（conditional_pass/conditional-pass/无条件通过/passed/rejected/封驳返工等）映射词法枚举、evidence 数组原样、字符串 evidence 包数组继续探测但必 warning 不报 ok、未知/长式 result 只警告不映射；advisory 警告永不改 exit（result=done 权威合格仍 exit0、evidence 不实存权威 exit1 不被 advisory ok 放行，防生产回执误拦/双判）；模块缺失/导入失败/异常（含 check_fn/loader/恶意模块抛 SystemExit，三处 advisory 边界捕 SystemExit 转 degraded、不捕 KeyboardInterrupt、os._exit 不可捕明标，权威 exit 不被翻转；原采纳表声称已采纳捕获 SystemExit 实未落地，返工批更正闭环）/返回非 list 一律 status=degraded 明标不崩不造假绿；probe 全字段深拷贝（dict evidence/list result/dict schema 恶意改嵌套不污染原件）；权威 `_evidence_errors` exists() 兜 OSError/ValueError 按不实存（超长 evidence 分量不再崩、exit1）。单测 `scripts/test_auto_backlog_advisory.py` 22/22（原12+SystemExit四形/三形深拷贝/超长CLI+triage等10，生产抽样 583 张 degraded=0 不改原件，sampled=0 时不构成抽样证据明标），auto_backlog --selftest 46/46。返工证据 workspace/frontend-20261218/DeepSeek编码3-返工.md，真派 DeepSeek 2 路、MiniMax 真测1次 429 Token Plan 上限硬停明标降级。MiniMax-M4 真派 2 路审查（usage total 7661/6007）、DeepSeek opencode-go/deepseek-v4.1-flash 真派 2 路（编码自测 12/12、审查，usage 读不到明标），原始落盘 workspace/frontend-20261218/deepseek-code3/，证据 DeepSeek编码3-A证据.md。GLM 周额度 0%（重置 2026-12-20 11:08:50 CST）零调用明标降级，每批≥2 路 GLM 未达标。未推云端/未部署/未动《种种》/未用 Codex/无新收费/不手改账本。
- DeepSeek判定链接线（2026-12-19 DeepSeek编码4，本地未推云端，刑部独立审pass限定advisory接线）：硬化四函数残余三函数接真实判定面作附加 advisory，不双判——`reserve_status` 接 `scripts/succession_probe.py` 输出 `queue.deepseek_reserve`（同 counts、target=1 与储备下限同口径、函数默认 target=4 不直比，套 unfinished/only_unknown 门控比 needed/blocked/gap，账本未启用明标不适用）；`freshness` 接 `scripts/alarm_schedule.py` tick/probe-tick 输出 `probe.deepseek_freshness`（quota/health age，ttl 映射既有 critical 阈值 7200/300s，basis 明标 ttl 不等于 critical 语义、stale/expired 仅分档、age=None unknown 对应既有 stale、未来时间戳 unknown 语义差 warning）；`dedup_alarms` 接 `probe.deepseek_dedup`（emit/resolve 后当前告警列表深拷贝去重计数对比，重复 fingerprint/count 不守恒 warning 点名，不改 store）。三者永不改 exit/wake/reserve_needed/emit/resolve，既有 assess/refill 预检与探针阈值唯一权威；import/调用/形状校验失败含恶意模块抛 SystemExit 转 degraded（consistent=None 不造假绿），不捕 KeyboardInterrupt，输入深拷贝防污染，os._exit 不可捕明标；同型补 isolated 两 advisory（queue_plan/health_summary）SystemExit 捕获。单测 `scripts/test_deepseek_wiring.py` 12/12。DeepSeek opencode-go/deepseek-v4.1-flash 真派 2 路（usage 读不到明标，原始落盘 workspace/frontend-20261218/deepseek-code4/，意见逐条亲核采/驳见证据）；MiniMax/GLM 额度 0 零调用明标降级、每批≥2 路未达标。未推云端/未部署/未动《种种》/未用 Codex/无新收费/不手改账本。
- advisory 前端读取方（2026-12-19 DeepSeek编码5，工部施工完成待刑部独立审，本地未推云端）：批4 advisory 残余「无前端读取方」补供给+接读+显示，advisory 永不改既有判定/exit/wake/emit/resolve，显示明标「附加核对·非批准」。供给 `scripts/advisory_live.py` 只读组装 `backend/data/advisory-live.json`（advisory-live/v1：deepseek_reserve/isolated_queue_plan 取 succession_probe --no-trace 纯只读输出 exit0/1 照解析、exit2 转 degraded；deepseek_freshness/isolated_health_summary 调 alarm_schedule 只读字段函数；deepseek_dedup 直读 store 原始记录 load_records 不取锁不写 store，绝不跑 alarm tick；源读不到/形状坏 fail-closed degraded+reasons 点名不编数，consistent=false 是不一致 warning 非 degraded，剥 ranked_top id/指纹列表/本机路径）；snapshot_loop 2f 步节流 90s 生产（探针约 8-10s）+ publish_web 唯一写者同源双发 public 与已存在 dist（亦入 DEFAULT_FILES），生产失败/源缺失/state=degraded/过期>300s/同源不一致进心跳 advisoryError 明标不连坐，SNAPSHOT_ADVISORY_REFRESH=0 关整步。前端 `api.getAdvisorySummary` 形状校验失败抛错走三态、第二波延后 fetch，`src/advisorySummary.tsx` 总览横幅挂告警横幅后（原 UI/风格/底栏只增不改）：加载/读不到·形状坏·过期·degraded 明标不报核过/有数据显五段，一致与未直比（consistent=null）分开，不一致 warning 明标以既有判定为准；本地接读≠空间已部署≠用户已看到。单测 test_advisory_live 8/8、test:advisory-summary-ui 4/4、snapshot_loop 自测 28/28、publish_web 自测 5/5、typecheck/build 过、CDP 390 模拟 overflowX=0 四态（≠真机）。DeepSeek opencode-go/deepseek-v4.1-flash 真派 2 路+免费池 opencode/deepseek-v4.1-flash-free 1 路（usage 读不到明标，原始落盘 workspace/frontend-20261218/deepseek-code5/，意见逐条采/驳见证据）；MiniMax/GLM 额度 0 零调用明标降级、每批≥2 路未达标。未推云端/未部署/未动《种种》/未用 Codex/无新收费/不手改账本。
- isolated_checks 生产接线（2026-12-19 MiniMax编码4，刑部 conditional 2条返工后另一实例复审 pass，本地未推云端）：`scripts/isolated_checks.py` 三 glue 中两项已接真实生产调用方，均为附加核对字段、不双判——`queue_plan` 接 `succession_probe.py`（cron 第6步）`queue.isolated_queue_plan`：同 counts、target=1（与储备下限同口径，默认4直比假不一致）、套 unfinished/only_unknown 门控后与既有 assess 对比（blocked 语义差：既有不要求 running=0、isolated 以 gap>0 为前提，consistent 只比 needed、blocked 仅 gap>0 时比，gap=0 时 expected_reserve_blocked=None+blocked_compared=false 明标不比，basis 明标语义差不报不一致），不一致 warning 明标、import/计算失败 degraded+consistent=None 明标，不改 wake/reserve_needed（assess/refill 预检仍唯一判定）；backlog 只映射待审/封驳返工/阻塞，余状态 skipped_by_status 计数不崩，ranked_top 截10。`health_summary` 接 `alarm_schedule.py tick/probe-tick` 输出 `probe.health_summary`：阈值900/3600 与既有 health>300s/quota>7200s critical 不同，advisory_only+basis 明标，不改 emit/resolve/exit，overall=ok 不等于无告警，源缺失 unknown/warn、模块缺失 degraded 明标。`receipt_verdict` 未接 issue-check：抽样126张生产回执全误拦（evidence 数组 vs 只认字符串、result conditional_pass/通过等被拒），误拦风险大改走 health_summary 并明标。单测 `scripts/test_isolated_wiring.py`（正常/不一致/畸形/模块缺失降级）+探针/告警既有例加字段断言。GLM 周额度0%（重置2026-12-20 11:08:50 CST）零调用明标降级。
- 推云前私人名单带扫（2026-12-19 加速前端16-A 准备、前端17-A 形状洞
  双改与判据升级、前端18-A wrapper 程序强制、前端19-A evidence
  守卫与绑定+小硬化、前端19刑部封驳返工守卫入口先行、前端20-A
  wrapper 自测接 CI，本地未推云端）：
  真实私人项目名只存仓外私有配置（建议家目录下
  `.config/console-gate/gate-scan-private.json`，目录 0700、文件 0600，
  不在任何 git 仓库/上传集内），由统筹或用户本人填写、户部/礼部追加
  只改该文件；严禁把真实名单写进仓内任何文件（含随仓发布的
  `scripts/gate-scan.conf.json`，其 `private_names` 保持空数组）。
  推云前在仓库根必跑带扫 wrapper（唯一入口，裸跑 gate-push-scan.py
  不算带扫、其 exit 0 不许作推云依据）：
  `python3 scripts/gate-band-scan.py --upload-set <确切上传集清单> --expect-external <金丝雀1+真实名单条数> --config <仓外私有配置路径> --evidence <证据JSON路径>`
  （配置也可由 `GATE_SCAN_PRIVATE_CONF=<仓外私有配置路径>` 给出，
  两者须其一非空、都给须同一文件）。wrapper 程序强制（前端18）：
  未给显式配置退 2（堵未设 env 只扫内置演示名照样 exit 0 的盲区）、
  配置 resolve 后在仓内/权限非 owner-only（mode & 0o077 非 0）/
  在上传集清单内一律退 2；显式配置缺失/损坏退 2 拒绝放行、
  不静默回落。形状闸（前端17 双改，Rust 生产与 Python
  回滚同口径）：显式层 `private_names` 缺键/非数组（单个字符串）/空
  数组/含非字符串/空字符串/首尾空白条目/模板占位条目一律退 2 配置
  错误，不再静默忽略；仓内可选层缺键/空数组仍合法、形状错同样退 2；
  校验不回显条目内容。带扫成立判据为条数对账程序强制（前端16刑部
  条件1、前端18 落 wrapper）：`--expect-external N` 必填（N>=2，
  金丝雀 1 条 + 真实名单条数，填表人填写时记数），wrapper 先核
  私有配置 `private_names` 去重条数 == N，再解析每次 gate 输出
  「配置来源」行行尾真计数外接/总数按并集口径对账（前端19 锚定
  解析：root 名/文件名/snippet 伪造计数不解析、不误拦，真计数
  不符仍退 2；外接 == 仓内 conf 名单
  ∪ 私有名单、总数 == 内置演示名 ∪ 仓内 conf ∪ 私有名单；真实名
  与内置演示名重叠时总数小于 2+N 属正常、重叠条数明标），对不上
  退 2 不放行；模板占位条目未删闸门直接退 2；仅「外接大于 0 且
  总数大于 2」仍是必要不充分——仅 canary、真实名单未填时也满足，
  不算带扫成立。金丝雀自检程序化：私有配置新增 `canary_name`
  字段且其值须在 `private_names` 内（gate 双路忽略未知键），
  wrapper 在仓外临时目录造含金丝雀/干净文件跑 gate 须 exit 1/0，
  不过退 2；金丝雀与真实名不打印、不落仓、临时文件用后删，gate
  输出透传前脱敏名单条目与私有配置路径（短配置名 basename<4
  亦全长整词脱敏防误伤正文，前端19）。正式扫透传 gate exit
  0/1，配置/对账/自检失败退 2 覆盖不放行。CI 绿仍不等于带扫
  （CI 无私有配置、不跑正式带扫，只跑 gate 本体自测与带扫 wrapper
  自测防改哑，前端20-A 已接 CI）；推云前带扫证据用
  wrapper `--evidence` 写 JSON（只含条数、各步 exit 码、时间、
  清单文件数/sha256、engine（rust/python-rollback 明标降级，
  依 GATE_RUST_SCAN 实际判定路）与仓库绑定 git HEAD sha
  （取不到明标 null 不编造），不含名单/金丝雀/绝对私有路径）
  入回执/报告；`--evidence` resolve 后等于私有配置、落在上传集
  条目内、或等于清单文件本身（含别名/symlink/穿越/hardlink
  同文件判定）时退 2 且原文件未动，证据不许覆盖被扫内容/
  配置/清单（证据是目录等写失败仍退 2 不静默，前端19 刑部
  前端18条件2）；守卫入口先行（前端19刑部封驳返工）：入口先
  对全部已知候选（清单路径、--config 与 env 两处配置候选）一并
  守卫再做任何校验，条目守卫清单读成功后补齐；清单缺失/读
  失败时条目未知、证据不写，其余失败（未设配置等）证据照写
  wrapper_exit=2。
  模板与填法见仓外工作区报告（加速前端16-A 证据件，模板已同步
  前端19 evidence 守卫入口先行/绑定与程序强制对账口径）；真实名单
  未填、未带扫真实名单前，不报已带扫/可推云端。
- 虚报程序机制：宣称必须有证据，交付前在仓库根跑
  `python3 scripts/gate-false-report.py <回执>`，虚报自动入册
  `docs/虚报册.md` 并拦截；每晚由宿主定时任务跑 `--nightly`（仓库无定时器） 对照册子自主整改，
  未闭环不清零不报无虚报。审查与改法分工见运行制度「智囊团与刑部边界」。
- Rust 接线生产口径（刑部复审有条件通过 1 条二次返工后，待再复审，本地未推云端）：gate 推仓闸门为 `console-core gate-scan` 全 Rust 单判定，`scripts/gate-push-scan.py` 只做薄壳转发（参数/输出/退出码），旧 `scan --batch` 双判定退役；判定含四类+运行态/备份路径硬拦（backend/data/**、public/** 等运行态路径一律命中不看内容，干净快照照拦，Rust 与 Python 回滚同表）+密钥形状；gate 防复发三道（2026-12-19 尚书施工，待刑部审，本地未推云端）：同步清单走 `gate-push-scan.py --manifest`（git ls-files --cached --others --exclude-standard 口径+清单断言命中运行态直接中止不写清单）、上传前必跑 `--upload-set <逐行清单>` 扫确切上传集（先断言后只扫清单，缺失/空集拒绝放行）、main 分支保护需云端管理员权限只评估未擅改，夹具对高置信格式（含 Bearer 长令牌）仍拦截、仅命中令牌本身含占位标记或密码赋值通用形状降告警（占位标记只查令牌文本不查整行，同行注释/变量名含 fake/sample/example 不降告警；密码赋值夹具降告警为明标取舍、复审裁定可留），自豁免文件仍扫密钥与本机路径（规则字面量精确白名单），大文件全文扫不静默跳过（超 64MB 拦截明标），二进制缺失退 2 拒绝放行不回落假绿（CI 先 cargo build）。health 为 Rust `health` 单判定（2026-12-19 下一批D：Python 退薄壳只提取事实，矩阵 83720 例零不一致后切换；二进制缺失/超时/畸形 fail-closed 按受阻明标不回落造绿），`health-json` 不挂生产；claim 为锁内 `claim-check` Rust 单判定（2026-12-19 补位批B：全量矩阵 57604 例零不一致后切换，Python 薄壳只提取事实+参数校验、真 token 不传子进程只传 sha256、唯一写者仍 Python mutate_ledger；二进制缺失/超时/畸形 fail-closed 拒绝不回落造绿），`claim-decide` 禁挂生产。七处回滚开关（GATE_RUST_SCAN/HEALTH_RUST/CLAIM_RUST_CHECK/TRANSITION_RUST_CHECK/PREPARE_RUST_CHECK/REFILL_RUST_CHECK/ARTIFACT_RUST_CHECK=0）均为降级运行非等价：gate 回滚运行态/备份路径硬规则已与 Rust 同表、仍少 Bearer/密码赋值密钥形状，health/claim/transition/prepare/refill/artifact 回滚均为纯 Python 原判定；只许限时应急并明标，恢复后立即切回，不得报等价。transition/prepare/refill 单判定（2026-12-19 补位续批B：全量矩阵 15154 例零不一致后切换，Python 薄壳只提取事实、预检文案与 refill 跳过 detail 随 Rust 判定返回、领取微秒协议 nowUs/expiresAtUs 兼容旧秒协议；二进制缺失/超时/畸形 fail-closed 不回落造绿），待刑部独立审。artifact 附件策略为 Rust `artifact-check` 单判定（2026-12-19 加速并行路2-A：策略校验+文件名判定唯一来源 Rust，Python 薄壳只读策略文件/组装文件名，仓内矩阵 `scripts/matrix-artifact-policy.py` 全量 1289875 例含全 Unicode 码点零不一致、例外表锚 Python 3.12/Unicode 15.0 升级 Python 或 Rust 必重跑全量、CI 跑 --quick 抽样守卫+构建后 `import seat_files, mobile_download` 冒烟；NaN/Infinity 字面量 Rust rc2 malformed 与 Python invalid values 明标差异、生产导入期 fail-closed；二进制缺失导入期抛错、判定恒 False fail-closed），刑部有条件通过2条返工待复审。
snapshot_guard validate 与 quota_evidence route/freshness 为 Rust `snapshot-check`/`quota-evidence-check` 单判定（2026-12-19 加速Rust续：仓内矩阵 scripts/matrix-guard-evidence.py 全量 88100 例零不一致、CI --quick，Python 薄壳只提取时间/env/数值标签事实，stamp/next_seq/age_seconds/max_age/reset_instant 留 Python；二进制缺失/超时/畸形 fail-closed 快照拒收/额度 unknown），回滚 SNAPSHOT_RUST_CHECK=0/QUOTA_EVIDENCE_RUST_CHECK=0 纯 Python 降级非等价明标，待刑部审。
bot_quota.evaluate 席位判定核为 Rust `bot-quota-check` 单判定（2026-12-19 加速Rust3：每席 status/routeStatus 合并/fallback_candidate/alerts/truth 透传不升级 boundProvider 唯一来源 Rust，仓内矩阵 scripts/matrix-bot-quota.py 全量 48355 例零不一致、CI --quick，Python 薄壳只提取 registry/index/quota/truth/route_evidence/binding_problem/stale 事实并组装顶层；二进制缺失/超时/畸形 fail-closed stale 明标+席位 unavailable+engine=rust-unavailable 不出候选），回滚 BOT_QUOTA_RUST_CHECK=0 纯 Python 降级非等价明标 engine=python-degraded，待刑部审。
goal_contract 纯判定（validate/allows_subscription/accepted/repair_due/manual_repair_due）为 Rust `goal-contract-check` 单判定（2026-12-19 加速Rust4集成：GLM 两路真派后额度 429 耗尽至 2026-12-20 11:08:50，GLM 原文段保留、主体由工部补写明标降级非 GLM；仓内矩阵 scripts/matrix-goal-contract.py 全量 6307 例零不一致、--quick 303 例，oracle 走 Python 原判定 _*_python 不自比；Python 薄壳只提取 permits 允许对与保类型编码，digest 与 store 依赖函数留 Python；二进制缺失/超时/畸形 fail-closed validate 抛 ValueError、其余返回 False；validate 的 ok 值恒为 true、false 按 malformed 收敛不放行，超 digit 上限大整数分块保真编码（expiresAt 超限 OverflowError、坏 limit 短路 False 与原判定一致），编码层异常收敛 unavailable/False 并记 LAST_RUST_ERROR；CI 在 cargo build 后跑 matrix-goal-contract --quick，矩阵二进制缺失/未接通 SKIP 明标且非零退出硬失败不绿过），回滚 GOAL_CONTRACT_RUST_CHECK=0 纯 Python 降级非等价明标，刑部有条件通过 2 条已返工待复审。issue_event 非密钥纯判定四件（linear_update_changes_content/linear_issue_status_change/linear_comment_author_allowed/github_issue_update_changes）为 Rust `issue-event-check` 单判定（2026-12-19 加速Rust5：GLM 额度耗尽明标降级不调用、工部施工；仓内矩阵 scripts/matrix-issue-event.py 全量 4863 例零不一致含全码点 casefold 分块扫（casefold 表锚 Python 3.12/Unicode 15.0、不用 Rust to_lowercase，升级必重跑全量）、--quick 1099 例，oracle 走 _*_python 不自比，另抽样核薄壳事实提取+回滚/fail-closed；Python 薄壳只提取相关字段保类型编码、policy 只取 acceptIssueComments/issueCommenterIds 两字段，verify/HMAC/secret 不迁 Rust、stdin/事实不传 secret、子进程只传最小 env（仅 PATH，CONSOLE_EVENT_SECRET/LINEAR_EVENT_SECRET 等密钥类键剥离不继承，矩阵 capture 假二进制守）；strip 空白集/len 码点/正则 fullmatch/bool-int 区分/ValueError 与 AttributeError 文案逐字；二进制缺失/超时/畸形（含缺 value 键、stdout 非法 UTF-8，矩阵假二进制两档×四件守）fail-closed bool 两件 False、status/github 抛 ValueError unavailable、LAST_RUST_ERROR 记因不回落造绿；孤立代理残余明标（webhook JSON 的 \ud800 转义可达，拒绝方向收敛，非生产 JSON 域不受影响）；CI cargo build 后跑 matrix-issue-event --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 ISSUE_EVENT_RUST_CHECK=0 纯 Python 降级非等价明标，刑部有条件通过 2 条已返工待复审。channel_tasks 状态迁移/可派发判定核四件（_transition 合法性/_check_revision/_require_unblocked_ancestry/dispatch_blocker）为 Rust `channel-task-check` 单判定（2026-12-19 加速Rust6：GLM 周额度耗尽至 2026-12-20 11:08:50 明标降级不调用、工部施工；仓内矩阵 scripts/matrix-channel-task.py 全量 2586 例零不一致、--quick 1156 例，oracle 走 _*_python 不自比，另 720 例薄壳公共名抽样核事实提取与落变更、回滚/fail-closed/capture 核；Python 薄壳只提取任务字段/祖先链节点/decision 与 unsettled 扫描结果（含首错捕获，Rust 按原短路顺序抛），IO/落盘/分支操作/route/attention 排序留 Python，子进程最小 env 仅 PATH、stdin/事实不传 secret；跨类型相等/不可哈希（含 set 在 frozenset 成员判定特殊路径）/KeyError 键 enc 还原/领域文案逐字；二进制缺失/超时/畸形 fail-closed（transition/revision 抛 ChannelTaskError unavailable 不落变更、ancestry 抛 BlockedError unavailable、dispatch_blocker 返回 check_unavailable 阻塞串、LAST_RUST_ERROR 记因）；CI cargo build 后跑 matrix-channel-task --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 CHANNEL_TASK_RUST_CHECK=0 纯 Python 降级非等价明标，待刑部独立审。channel_tasks route/attention 判定核（_check_member_name/route/_require_member/attention_queue 排序/attention_counts/_open_attention_for/add 与 dismiss/answer/decide/takeover 守卫）为 Rust `route-attention-check` 单判定（2026-12-19 加速Rust7：GLM 周额度耗尽至 2026-12-20 11:08:50 明标降级不调用、工部施工；仓内矩阵 scripts/matrix-route-attention.py 全量 3900 例零不一致、--quick 527 例，oracle 走 _*_python 不自比，另 16 例薄壳公共名对照含落变更、回滚/fail-closed/capture 核；Python 薄壳只提取字段 enc/text/repr、条目字段、items 转换与 task/channel 查找首错捕获，IO/落盘/关闭/唤醒/reassign 留 Python，子进程最小 env 仅 PATH、stdin/事实不传 secret；结构护栏逐 kind 校验返回形状（计数顶层 needs/reply/total 与 by_type 值均 type is int 严查 bool/float 不放行+求和一致/by_type 全集/下标唯一不越界/空集合与非法枚举拒绝），二进制缺失/超时/畸形 fail-closed 抛 ChannelTaskError unavailable 不落变更不造绿队列计数、LAST_RUST_ERROR 记因；CI cargo build 后跑 matrix-route-attention --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 `ROUTE_ATTENTION_RUST_CHECK=0` 纯 Python 降级非等价明标，刑部有条件通过 1 条（计数顶层类型造绿洞）已返工待复核。channel_tasks 唤醒去重判定核（_raise_failed_attention 去重 skip/raise、_wake_task_after_attention 选路 noop/touch_blocked/queue/touch）为 Rust `route-attention-check` 新 kind raise_failed/wake_after_attention 单判定（2026-12-19 加速Rust8：GLM 周额度 0% 明标降级零调用、每批≥2路 GLM 未达标不冒充，工部施工；仓内矩阵 scripts/matrix-wake-dedup.py 全量 1702 例零不一致、--quick 368 例，oracle 走 _*_python 不自比（_new_attention/_touch/_transition_python 打桩记录选路，touch_blocked 精确枚举另 targeted 期望值+Rust 单测守），另 9 例薄壳公共名对照含落变更、回滚/fail-closed/capture 核；Python 薄壳只提取 task/item 字段、attention 条目、task 查找与 truthiness 首错捕获、children parent/state 事实，Rust 按原短路顺序抛（noop/blocked/非 waiting 不查 children、waiting unsettled 全扫首错抛），新建条目/迁移/touch/落盘留 Python，子进程最小 env 仅 PATH、stdin/事实不传 secret；结构护栏逐 kind 校验枚举 type is str 且与必抛形状类别一致（noop 仅 task 不存在、task 存在不得 noop；刑部条件1返工收紧类别至必抛形状：wake task 非 dict/缺 id/attention 容器错、两 kind attention 条目非 dict/缺 task_id → category=error 任何 ok 值造绿拒绝，validator 只在 ok 时调用不误伤合法 ok，类别只覆盖必抛形状非全部语义错误、缺 type/state 等短路相关形状属二进制信任边界，矩阵类别档十三档+合法 noop 不误伤核），二进制缺失/超时/畸形 fail-closed 抛 ChannelTaskError unavailable 不新建不迁移不 touch、LAST_RUST_ERROR 记因；CI cargo build 后跑 matrix-wake-dedup --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 `ROUTE_ATTENTION_RUST_CHECK=0` 纯 Python 降级非等价明标，刑部有条件通过 1 条（护栏类别必抛造绿洞）已返工待复核。channel_tasks 分支操作判定核（cancel/resume/reassign 内 attention 检查与选关：根终态/BFS、resume open approval/question 首个命中拒、reassign goalContract/goalStep 守卫+成员判定、逐节点 transition 合法性与 open 条目选关、cancel 父唤醒选路）为 Rust `route-attention-check` 新 kind branch_cancel/branch_resume/branch_reassign 全量 plan 单判定（2026-12-19 加速Rust9：GLM 周额度 0% 明标降级零调用、每批≥2路 GLM 未达标不冒充，工部施工；仓内矩阵 scripts/matrix-branch-attention.py 全量 2971 例零不一致、--quick 743 例，oracle 走 cancel_python/resume_python/reassign_python 不自比，另 23 例薄壳公共名对照含落变更、环 targeted、回滚/fail-closed/capture 核；Python 薄壳只提取任务 id/parent/state、goal 是否非空（不传合同正文）、条目字段、identity、容器/channel/父查找首错捕获，Rust 按原短路顺序模拟状态演化一次返回 plan，Python 校验形状/必抛类别后按原顺序 apply transition/close/touch/owner/save，子进程最小 env 仅 PATH、stdin/事实不传 secret 与正文；判定异常零变更不落盘——原边变更边检查的部分变更语义明标改变（矩阵统计 oracle 判定异常部分变更 57 例、Rust 侧零变更，apply 期执行异常部分变更与原一致），分支环/重复 id 使原 BFS 无限循环或爆炸时判定上限拒绝 StoreCorruptError；结构护栏校验 plan 形状/枚举/下标 type is int/close 全局唯一/returned 与 steps 一致/根首步与必抛形状类别（刑部条件1返工补廉价必抛：终态根三 op、reassign 非成员入 category=error 证不误伤，plan newOwner 须回声等于请求 owner 的 strip 值防假 plan 换人，矩阵假 plan 三档 fail-closed；类别只覆盖必抛形状、非全部语义错误，goal/blocked 等需分支重演的语义错误仍属二进制信任边界明标保留），branch 条目 items 选项文本与 created_at 置 absent 不传 stdin（刑部条件2返工，capture marker 守），二进制缺失/超时/畸形 fail-closed 抛 ChannelTaskError unavailable 零变更不落盘、LAST_RUST_ERROR 记因；CI cargo build 后跑 matrix-branch-attention --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 `ROUTE_ATTENTION_RUST_CHECK=0` 纯 Python 降级非等价明标，刑部有条件通过 2 条已返工待复核。channel_tasks 父唤醒判定核（complete/fail/finalize_text 路径 `_after_child_terminal` 是否唤醒父/唤醒哪个父）为 Rust `route-attention-check` 新 kind after_child_terminal 全量 plan 单判定（2026-12-19 加速Rust10：GLM 周额度 0% 明标降级零调用、每批≥2路 GLM 未达标不冒充，工部施工；仓内矩阵 scripts/matrix-after-child-terminal.py 全量 1816 例零不一致、--quick 454 例，oracle 走 _after_child_terminal_python 不自比，另 18 例薄壳生产名对照含 complete/fail/finalize_text 公共路径落变更、回滚/fail-closed/capture 核；Python 薄壳只提取 child parent、父查找/truthiness 首错捕获、任务 parent/state、attention 条目 task_id/state/type（title/body/items/created_at/id 不传 stdin），Rust 按原短路顺序模拟 active 全扫/siblings 全扫/failed any 短路/decision open 全扫+type any 短路/transition queued 合法性一次返回 plan {wakeParent: 下标|null}，Python 校验形状/类别/回声后 apply transition（仍经 channel-task-check 二次守卫），子进程最小 env 仅 PATH、stdin/事实不传 secret 与正文；结构护栏校验 plan 精确键集/wake 下标 type is int 严查 bool/float/必抛形状 category=error 任何 ok plan 拒绝（child 非 dict/缺 parent、truthiness/查找错、父非 dict/缺 state、父 waiting 时任务容器错/条目非 dict/缺 parent/同父条目缺 state 或 state 不可哈希）/必不唤醒形状 category=noop 只许 wakeParent=null（parent_id 为假、父不存在、父非 waiting）/wake 下标须回声等于父查找下标防假 plan 唤醒错父，类别只覆盖必抛/必不唤醒形状、非全部语义错误，active/failed/decision 等需全扫重演的语义错误（假唤醒/假不唤醒）仍属二进制信任边界明标保留；二进制缺失/超时/畸形 fail-closed 抛 ChannelTaskError unavailable 不唤醒不落盘、LAST_RUST_ERROR 记因；CI cargo build 后跑 matrix-after-child-terminal --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 `ROUTE_ATTENTION_RUST_CHECK=0` 纯 Python 降级非等价明标，待刑部独立审。批量判定通道为 Rust `batch-check`（2026-12-19 加速Rust11：GLM 周额度 0% 明标降级零调用、每批≥2路 GLM 未达标不冒充，工部施工；一次 spawn 处理多条 channel-task/route-attention 判定可混批、等长同序逐条 ok/error/malformed 三态，判定源与单条子命令共用 check_case 不引入第二套逻辑，单条路径保留作回滚/oracle；逐条结构畸形只拒绝该条不污染他条（Python 收敛 unavailable 与单条 exit 2 等价方向），信封畸形/超 512 条整体 exit 2，信封/等长/逐条形状篡改整批 fail-closed 不部分采信，假 ok 造绿经逐 kind validator 拦；Python 入口 _judge_batch 结果按序处理首错抛出与逐条单判定等价（全部 case 先建后 spawn 序差、export queue 判定提前双畸形异常序差明标保留，拒绝方向同为抛错不落盘），真实面 export_console 与 CLI attention-list 的 counts+queue 合批一次 spawn（原两次）；仓内矩阵 scripts/matrix-batch-check.py 全量 pool 184 例批量 vs 单条逐字相等+oracle 抽样三方零不一致、--quick 62 例，CI cargo build 后跑 --quick 二进制缺失 SKIP 明标非零退出硬失败；子进程 env 仅 PATH、stdin 不传 secret 与正文 capture 守），回滚 `BATCH_RUST_CHECK=0` 逐条单 spawn 性能降级（判定等价矩阵守，与 *_RUST_CHECK=0 纯 Python 非等价回滚区分明标；刑部有条件通过 1 条已返工待复审：回滚逐条交错 spawn 后立即经与批量共用的 _process_batch_result 处理、首错后条不 spawn 不被后条故障掩盖，单条畸形 exit 2 经 opt-in 还原同形 malformed 收敛文案逐字一致——宣称收窄为 check_case 层畸形（dict case 内未知 kind/缺字段等），case 非 dict 经共用 _validate_batch_entries 两路同在 spawn 前以原批量文案 malformed_case: 条目 case 须为对象 拒绝零 spawn 同 LAST（刑部复核残余条件返工2，矩阵补非对象五型+混 ok/语义错档），NaN/孤代理等信封/编码层畸形位置偏移仅异常类型一致、文案/LAST 可不同明标（set/bytes 值两路同抛 TypeError），空 specs/超 512/未知 check 两路同在 spawn 前拒绝空批不返 []，矩阵补语义错在前+畸形在后等处理序三方一致档；刑部再复核通过）。批量判定扩 goal/issue 两类（2026-12-19 加速Rust12：GLM 周额度 0% 明标降级零调用、每批≥2路 GLM 未达标不冒充，工部施工；batch-check 新增 goal-contract/issue-event 两类 check 可与 channel-task/route-attention 四核混批，判定源与单条子命令共用各核 check_case 不引入第二套逻辑，单条路径保留作回滚/oracle，逐条 ok/error/malformed 三态、信封畸形整体 exit 2、≤512 等长同序沿 Rust11 口径；Python 信封逻辑抽共用 backend/batch_check.py（channel_tasks 原逻辑迁入文案逐字保留、goal_contract/issue_event 各加 judge_batch 批量入口共用同一份不复制三份），结果按序处理首错抛出与逐条单判定等价（goal validate 抛 ValueError/bool 四件故障 False、issue bool 两件故障 False/status 与 github 两件故障抛 unavailable、语义异常原类型抛），信封/等长/形状篡改整批 fail-closed 不部分采信，假 ok 经逐 kind validator/shape 护栏拦；真实面三处合批一次 spawn：issue_event.verify 的 linear status+content 两件、goal_web linear content/status/comment 三件、goal_contract.step_context 多依赖 accepted（全部 case 先建后 spawn/依赖先查后判序差明标，拒绝方向同为抛错）；盘点其余生产调用点多为单件或短路依赖（github_issue_queue status→content 短路、goal validate 两次间隔 deliberate 变更、accepted 循环交错 ancestry/BlockedError 检查等）不硬批明标（刑部条件2返工补盘点漏项：goal_runner 并行批原对同一 contract 快照逐 task 重算 allows_subscription、无交错检查，已收口算一次传入各 future、异常在提交任何 worker 前抛出更 fail-closed，test_goal_parallel 计数/等价/异常前置守；goal_planner 多处 allows 交错 eligible/councils/invocation 授权复检语义明标不收口）；仓内矩阵 scripts/matrix-batch-goal-issue.py 全量 pool 49 例批量 vs 单条逐字相等+oracle 三方抽样+畸形隔离+信封/上限+处理序+假二进制 fail-closed+capture 无 secret+真实面 spawn 计数零不一致、--quick 26 例，CI cargo build 后跑 --quick 二进制缺失 SKIP 明标非零退出硬失败；子进程 env 仅 PATH（goal 单条一并收紧）、stdin 无 secret（issue verify/HMAC/secret 绝不入批量 stdin、policy 只取 acceptIssueComments/issueCommenterIds 既有两字段 capture 守）；回滚 BATCH_RUST_CHECK=0 三面逐条单 spawn 性能降级（判定等价矩阵守、首错后条不 spawn；刑部条件1返工：helper 缺失/损坏时三面 _batch_disabled 同型直读 env、回滚仍逐条单 spawn 等价，channel 面编程错误本地同口径校验，未设回滚整批 fail-closed 不变，矩阵 helper 缺失档守），GOAL_CONTRACT_RUST_CHECK=0/ISSUE_EVENT_RUST_CHECK=0 纯 Python 非等价回滚口径不变；刑部有条件通过 2 条已返工、另一实例复核无条件通过，未推云端、部署须先 cargo build --release）。
organization 席位绑定判定核（validate_bindings/permits/select_binding/reconcile）为 Rust `org-check` 单判定（2026-12-19 加速Rust13-A：GLM 周额度 0% 明标降级零调用、每批≥2路 GLM 未达标不冒充，工部施工；仓内矩阵 scripts/matrix-org.py 全量 1662 例零不一致、--quick 341 例，oracle 走 _*_python 不自比；Python 薄壳只提取事实——保类型 enc 编码（set/frozenset 带标记）+额外字段与畸形形状事实过滤（bindings 额外键如 apiKey 键名与值、inventory/reconcile 额外字段值以占位/剔除不入 stdin；刑部条件2返工：reconcile raw 字符串/version dict/seats list/已知席非 dict、inventory dict 键名五种畸形形状以保语义同型占位不入 stdin 并保原异常类型文案，未知席键名/额外键名/非 dict 条目同占位，矩阵 capture 五形状+自查形状 marker 守）、按 plan 组装保留既有字段与原 bindings 对象，落盘/锁/备份/public_roster 留 Python，子进程 env 仅 PATH；跨类型相等/不可哈希/不可迭代/子串成员/短路序/异常文案逐字，结构护栏校验 plan 形状与必抛/必假/回声类别（validate 非 list 假 true、permits 未知席位/审类自审或无作者假 true、reconcile 逐席 displayName/profileRef 回声核对、select quotaPool/allowedEfforts 须同出 inventory 一条目 effortLevels 子集且非 blocked/未授权付费，刑部条件1返工矩阵假二进制档守；语义级假 ok——validate 重复/异形 binding 假 true、select 用 inventory 真 pool 名假选等需重演全判定者——属二进制信任边界，guard 只覆盖必抛/必假/回声类别不宣称假 ok 全拦，与 Rust9/Rust10 同口径），二进制缺失/超时/畸形 fail-closed validate/reconcile 抛 ValueError unavailable、permits False、select None、LAST_RUST_ERROR 记因不回落造绿；CI cargo build 后跑 matrix-org --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 `ORG_RUST_CHECK=0` 纯 Python 降级非等价明标，刑部有条件通过 2 条已返工待复核。
resource_config 路由/池判定核（binding_problem/validate_routes/pool_config）为 Rust `resource-config-check` 单判定（2026-12-19 加速Rust14-A：GLM 周额度 0% 明标降级零调用、每批≥2路 GLM 未达标不冒充，MiniMax+DeepSeek 各2路真派核后集成，工部施工；仓内矩阵 scripts/matrix-resource-config.py 全量 635 例零不一致、--quick 255 例，oracle 走 _*_python 不自比；validate_routes/pool_config 内的 validate_bindings 复用 org.rs 同一判定函数同 spawn 完成、不另 spawn org-check 不双重判定造假等价；Python 薄壳只提取事实——index 只送 platform/models/effortOrder/adapter 判定字段、quotaPool/funding/capabilities 等额外字段与 bindings/pool 额外键名值过滤不入 stdin、畸形形状保语义占位，validate_routes/pool_config 返回原对象恒等，子进程 env 仅 PATH；revision 不迁（json.dumps 浮点 repr/大整数/非 str 键/Inf-NaN/孤代理等价风险高、属并发围栏哈希非判定留 Python 单源）、status 组装不整迁（route_states 的 binding_problem 已走本核，observed 依赖 revision 与多次 now() 时序、cooldown 依赖 IO 异常分类，剩余组装留 Python）、change/read_locked/snapshot 的 IO/锁/atomic 留 Python；求值序/跨类型相等/不可哈希/不可迭代/子串成员/异常文案逐字，结构护栏校验问题串枚举与必抛/必假/回声类别（source 缺失/平台不符必为 source_missing_or_changed、model 缺失必为 model_not_authorized、pool 形状必抛、validate 非 list/route 问题假 true 拒绝；effort bounds/agy cap/重复 binding 等语义级假 ok 属二进制信任边界，guard 只覆盖必抛/必假/回声类别不宣称假 ok 全拦，与 Rust9/Rust10/Rust13 同口径），二进制缺失/超时/畸形 fail-closed binding_problem 返回 check_unavailable 问题串、validate_routes/pool_config 抛 ValueError unavailable、LAST_RUST_ERROR 记因不回落造绿；CI cargo build 后跑 matrix-resource-config --quick，矩阵二进制缺失 SKIP 明标非零退出硬失败），回滚 `RESOURCE_CONFIG_RUST_CHECK=0` 纯 Python 降级非等价明标（回滚内 validate_bindings 仍走 org 公共名单判定），待刑部独立审。
goal_replan_policy.due 判定核为 Rust `goal-replan-check` 分阶段单判定（2026-12-19 加速Rust15-A：head/digest/fence/child_compare/child_classify/final 六 stage，判定唯一来源 Rust；回调 ancestry/digest/attention/accepted/decision_pending 可能抛且短路顺序敏感，留 Python 薄壳在 stage 之间按 oracle 顺序惰性调用、早期 False 后续回调不调用、回调异常原样传播，条件访问以 deferred exception 事实在对应短路点重抛并还原原异常；spawn 口径 head/digest/fence/final 各 1 次+逐 child compare/classify 各 1 次、早期 False 更少，不双判定；仓内矩阵 scripts/matrix-goal-replan.py 全量 pool=267 含回调日志序列比对、智能假二进制逐 stage 造绿必拒与合法短路不误杀零不一致、CI --quick pool=118，Python 薄壳只提取事实（额外字段过滤、instructions 正文不入 stdin 只送 digest 结果、env 仅 PATH）；假 verdict 护栏按可达性逐 stage 拒与已提取 deferred 异常/单事实矛盾的 verdict（head limit/state/expires/dispatch 必假必抛类别、digest brief 异常、fence pending reason 异常/不符与 used 达限超限、compare need_attention 带任一 deferred 异常、classify state/text 异常与真值、final traversal/child id 异常；合法短路不误杀：compare 早期不符 later 缺键、accepted 缺 state、pending used 超限 reason 异常、decision/空集 traversal 异常），语义级假 verdict 属二进制信任边界不宣称全拦；二进制缺失/超时/畸形/护栏拒绝 fail-closed due 返回 False 记 LAST_RUST_ERROR 不回落造绿），回滚 `GOAL_REPLAN_RUST_CHECK=0` 纯 Python 降级非等价明标，刑部有条件通过1条（假 verdict 护栏廉价类别覆盖不全）已返工、另一实例复核通过。
goal_schedule 注册表校验与 goal_review decision/due 判定核为 Rust `goal-schedule-check`/`goal-review-check` 单判定（2026-12-19 加速Rust16-A：GLM 周额度 0%（重置 2026-12-20 11:08:50 CST）零调用、MiniMax 首路 429 Token Plan 上限硬停零重试，两通道每批≥2路均未达标明标降级，DeepSeek 4路真派用例/代码/护栏设计核后集成；判定唯一来源 Rust：registry/row 键集 version 逐字段类型范围枚举 repository 正则 paused 矛盾 id 重复与条件异常短路顺序、decision 结构与 due status/retryAfter 比较；Python 薄壳只提取事实，prompt/evidence/conditions 正文不入 stdin 只送布尔/长度事实，id 只送 sha256+hex 事实，额外键名占位，env 仅 PATH；JSON 解析与 marker 访问链、IO/锁与 create/disable/pause/resume/process_due 内联校验、goal_planner 全部（parse_plan 尾部校验与 eligible 依赖已迁 goal-contract/resource-config 核、其余锁/IO/回调）留 Python 明标未迁；仓内矩阵 scripts/matrix-goal-schedule-review.py 全量 pool=337/--quick 178 零不一致含假 verdict 单事实护栏与 capture，CI 跑 --quick；假 ok 护栏拒单事实矛盾类别、duplicate（须非 None 重复 hash 且此前行单事实合格）/encode/unhashable（此前行与目标行此前字段单事实合格，顺序核到单事实层）假类别 verdict 必拒，error-result 假 TypeError 先过类别核（仅 due resource_waiting 且试比较确抛才原样抛，decision/claimed/数值可比收敛 fail-closed），repository/state 孤立代理送 encodeError 事实 Rust 短路序判 invalid_record 与 oracle 逐字（刑部加速Rust16 有条件三条已返工，DeepSeek 1路返工输入、MiniMax 429硬停禁止重试零调用、GLM周额度0%零调用均明标降级），跨字段类别（nextSlot<=count、paused 矛盾等）属语义级信任边界不宣称全拦；二进制缺失/超时/畸形/护栏拒绝 fail-closed 抛 ScheduleError/ValueError 或 due 返回 False 记 LAST_RUST_ERROR 不回落造绿），回滚 `GOAL_SCHEDULE_RUST_CHECK=0`/`GOAL_REVIEW_RUST_CHECK=0` 纯 Python 降级非等价明标，待刑部复核（复核前不报完成/上传）。
- 自动进化（BOT/Muse 本体/职能自动迭代、定期维护、拉取者启用）
  唯一定义在运行制度第九节，本文件不复述；文件层自检跑
  `npm run check:evolution`，未接通项以第九节 9.9 明标为准。
- 技能转正式门槛落账本（2026-12-19 加速学习21，本地未推云端）：
  技能账本 `backend/data/learning/skills.jsonl`（运行态不入仓）只走
  `scripts/skill_lifecycle.py register/transition/note/check/list`
  程序命令追加（存量迁移另有 `migrate-evidence-paths`/
  `migrate-evidence-hashes`），不手改账本。转正式门槛定版（刑部加速学习20审定：
  每项≥3条真实且3个不同事件证据互不相同、≥2个日期
  Asia/Shanghai自然日、≥2种语义不同场景、near-miss全声明未处置
  上限0/已处置上限2且处置后再积≥1条无复发/隐瞒清零重积、评测
  全量不退步、逐条人工核证据、校验器条数只作格式前置不作转正式
  证据）以 `note --kind promotion-threshold` 落账本：reason 须写全
  数值点并引用证据文件名、evidence 须已存在文件、reviewer 归一后
  ≠归属席、同 kind+evidence+reason 重复拒，note 不改状态/版本/
  哈希，replay 同验手改假 note 点名行号拒。`transition` 新转正式
  无 promotion-threshold note 点名拒绝；祖父条款：replay 不因历史
  已正式无 note 追溯拒绝。定版≠达标：8 项 muse 试用技能门槛 note
  已各落 1 条（审查 xingbu），真实试用记录现仍合计 0 条，不报可转
  正式；`check/list` 逐项明标门槛note有/无，`list --json` 带
  notes/promotion_threshold_note 字段。证据路径相对化（2026-12-19
  加速学习22+刑部4条件返工+复核唯一条件返工2，本地未推云端，
  待刑部另一实例终复核）：
  `evidence/review_evidence/eval_no_regression` 新写入一律存相对
  仓库 ROOT 规范路径（仓内直写、仓外 `../` 相对段），不存本机
  绝对路径；manifest 自由文本 source/eval_pointer/rollback_point
  与 note/transition reason 新写入含家目录绝对路径拒绝。已存
  相对路径 replay/check 只按 ROOT 解析（cwd 同名伪造不得劫持），
  cwd 退路只许 CLI 新输入且 note/transition 成功输出回显规范
  证据路径。生产/隔离口径由 store 解析后位置决定不可参数绕过：
  store 在 ROOT 内为生产口径，证据落系统临时目录拒绝；store 在
  ROOT 外为隔离演练口径可许临时证据，账本拷回 ROOT 内按生产
  口径重验；敏感隐藏目录（.ssh/.gnupg/.aws/.azure/.config/
  .kube/.docker/.password-store）证据任何口径拒绝。穿越系统
  目录、符号链接逃逸、证据不存在拒绝。replay 兼容读 legacy
  绝对/非规范相对（./、//、a/../ 段）/自由文本家目录绝对并归一
  （重复 note 按归一后同一证据），`check` 明标相对/legacy/非规范
  相对/全字段家目录残余计数且任一残余>0 拒绝通过，存量走
  `migrate-evidence-paths` 程序迁移（锁内全册 replay、逐行只改
  路径表示且判定字段不变、0600 备份、原子替换后复验残余清零、
  不过还原，`--dry-run` 只报计数），不手改账本；备份含旧本机
  路径，清理期限刑部复核通过后 7 日内删除或移仓外私有。账本
  本身运行态不入仓（gitignore、gate 硬拦 backend/data 上传集）。
  生产账本 46 条 legacy 证据+12 条 eval_pointer 家目录绝对已
  程序迁移清零（相对72/legacy0/非规范0/全字段家目录残余0，
  84 行不变），两份备份 0600 在账本同目录运行态。写入口残余闸
  （返工2+返工3）：register/transition/note 三命令是唯一写入口，
  无业务校验公开 append_event 已删除（全仓无调用方），共用落账
  助手私有化 _write_event_locked 且落账前查 [*存量events,
  新event] 全账本残余（legacy/非规范/全字段家目录绝对）任一>0
  拒绝落账并点名 migrate-evidence-paths，手塞 legacy 账本不得
  绕 check 转正式/追加、自带残余新事件同样拒，迁移清零后同
  操作可过；供给面 replay/list/
  skill_registry 兼容读保留（只读供给不断、不造绿）；推云面不挂
  check（账本运行态不在上传集、gate 硬拦 backend/data，挂载无
  对象），残余由写入口+check 双闸守。证据内容哈希绑定
  （2026-12-19 加速学习23，本地未推云端，刑部独立审 pass）：
  evidence/review_evidence/eval_no_regression 新写入同时存
  对应 `<field>_sha256=sha256:<64位小写hex>`（写入时文件字节
  sha256），replay/check 重算校验——证据被篡改/同名替换、
  账本哈希字段被改、哈希格式不合法（大写/无前缀/空/非
  字符串）、孤儿哈希（有哈希无证据）fail-closed 点名行号
  字段拒绝，供给 replay/list 同拒不造绿。存量无哈希旧条目
  replay 兼容读不背书，`check` 明标已绑定/无哈希旧条目/
  格式不合法/孤儿哈希四计数且后三任一>0 拒绝，写入口
  register/transition/note 落账前同查全账本（含新事件）
  哈希残余拒绝并点名迁移，`list` 兼容读 stderr 明标 degraded
  全部残余计数（加速学习24，见下）。存量走
  `migrate-evidence-hashes [--dry-run]` 程序
  回填（锁内全册 replay、只补缺失哈希且判定字段逐键不变、
  未改行逐字保留、0600 备份、原子替换后复验不过还原、
  幂等；已有错哈希/格式坏/孤儿整批拒绝绝不覆盖洗白），
  备份清理期限刑部复核通过后 7 日内删除或移仓外私有。
  生产账本 72 条证据已程序回填全绑定（84 行不变、判定
  不变、check 已绑定72/无哈希0），新备份 0600 在账本同
  目录运行态。哈希只检出事后篡改不阻止外部改文件，校验
  与落账间证据被换靠下一次 replay/check 检出（迁移复验
  当场检出还原）；定版≠达标口径不变。读侧 degraded 标志
  （2026-12-19 加速学习24，本地未推云端，刑部 conditional
  两条返工后另一实例复核 pass）：
  `skill_lifecycle.read_degraded(events)`
  只读复用 evidence_path_counts/home_residual_count/
  evidence_hash_counts 三计数口径汇总六类残余（legacy/
  noncanonical/homeResidual/unbound/invalid/orphan，非
  互斥不得相加；invalid/orphan replay 已 fail-closed
  拒绝、读侧恒0保留键），任一>0 即 degraded=true 且
  reasons 中文点名含计数。`list` 兼容读 stderr 明标
  degraded 全部残余+迁移命令提示，stdout/JSON 形状不变。
  `skill_registry.collect()` 产物恒带 degraded/
  degradedReasons/residualCounts：重放成功（ok/empty）
  真布尔（true 时 reason 亦明标降级不背书、不改 state/
  total 计数），error/unregistered 为 null（未知/不适用，
  不得 false 假绿）+reasons=[]+counts=null。前端
  `api.getSkillRegistry` 读不到回 degraded=null、旧供给
  缺字段/畸形值归一 null；返工条件1跨字段校验（归一处
  `normalizeSkillRegistryDegraded`，口径选矛盾归一 null
  不升 true）：ok/empty 时 false 仅当 reasons 空且
  residualCounts 六键齐全非负整数全0、true 仅当 reasons
  非空全字符串且 counts 至少一键>0，矛盾/缺失/畸形
  （counts 缺键/多键/负数/非整数、reasons 含非字符串等）
  一律 null 未知警告，error/unregistered 恒 null。
  返工条件2键残余：全字段家目录残余计数递归扫字符串值
  与字典键（顶层/manifest/任意嵌套键），check/写入口闸/
  degraded 同口径点名（含字典键N处）；键残余迁移不改
  键名，`migrate-evidence-paths` 整批点名拒绝不落盘
  不备份账本不变（不假清零、不死循环），须另行裁定
  处置，不手改账本。技能登记区 degraded===true
  计数上方显示降级警告行（reasons 拼接、计数不背书），
  ok/empty 但缺失/null 显示「降级状态未知」不假绿，
  ===false 不显示警告，原 UI 格局/触控不变只增一行。
  生产账本当前残余全0、degraded=false 如实（check
  exit0、84事件22项已绑定72）；定版≠达标口径不变，
  8 项真实试用记录仍合计0条。心跳侧（加速学习25，
  刑部 conditional 2条件已返工待复核）：snapshot_loop
  2d 步 result 与心跳 skillRegistryDegraded/
  DegradedReasons/ResidualCounts 透传源三字段，判定面
  与前端对齐（schema console-skill-registry/v1+state
  四白名单不符、源非对象、counts>2^53-1、畸形/缺失/
  矛盾均 null 不假绿并明标形状/未知，error/
  unregistered 恒 null+[]+null、源缺失 null），true 或
  ok/empty 未知时 skillRegistryError 明标降级不背书/
  状态未知，与既有错误并存追加，不连坐。

## 你接手后的第一件事

按 `docs/Muse接入与板块对应.md` 的清单逐项核对：哪些板块你能用
自己的连接器/子代理/定时任务直接接上，哪些要跑本仓库的后端，
哪些暂时接不上就明标未真通。核对完用大白话告诉用户：
现在能用什么、还差什么、需要他提供什么。不要一上来重构。

- 额度通用读取：`backend/hud/quota.py` + `backend/orca/refresh.py`，注册了的厂家跟随读取，没注册明标待注册不编数；`backend/hud/publish_web.py` 把台账发布到页面同源。**quota-live 唯一写者（2026-12-19 条件1b）**：`backend/data/quota-live.json` 只许新链 quota 段写（`hud/quota.py` 真读含 antigravity → `console-core quota-sync` 落盘，仓库 refresh 镜像写入先过 `quota_overwrite_guard`：provider 回退/时间更旧拒绝覆盖）；旧链 orca-trial refresh 的旧 quota.py 与反向镜像已退役，其 quota 步改走新链 quota 段、本目录 quota-live 只下游复制唯一写者产物。任何新链路不得再直写/镜像覆盖该文件，副本一律下游复制。额度耗尽时自动判定并换绑备用通道、更新台账与控制台来源、提醒用户；**活会话迁移永不自动执行**——`backend/orca/rollover.py` 只自动出提案，起新通道实例、关旧会话由人批准并执行（红线见 rollover.py 头注）。

- Muse 空间接入后，按《Muse接入与板块对应》的模型周检流程设置宿主定时任务。用原频道正式席位分工，核对首轮回执再报告运行状态。

- 全员空间优先按《Muse接入与板块对应》的一次建制与全员巡检接入 muse_space.py。不要在同一频道重复运行模型周检。

- 已安装旧制度的主机，先按《Muse接入与板块对应》末节核对原定时入口。沿用原授权范围接入自动更新，切勿重复建单、清空空间或用首配命令填回停用席位。

- 同一职位成员具备多种协议时，在宿主私有路由中登记兼容的 AG-UI 端点，沿用原来源编号。统一派发器按《AG-UI外部智能体接入》选择协议，禁止另建重复账号或额度池。

## 干活显示单链（谁在干活只有一个来源）

手机上看到的人来自空间 feed 名册（`u05-space-feed.json`）与 sessions，
唯一写入者是常驻 `backend/collector/collector.py --watch 30`（每 30 秒一轮，
由 `backend/orca/refresh.py --start-watch/--stop-watch` 启停，单实例），
同轮镜像到 `backend/data/sessions-live.json`，空间每 2 分钟读入；
仓库版经 refresh 收尾 publish-web 同源发布。不要再起第二套采集/写入。

人数口径：running 只认派活登记心跳（`backend/data/workers-live.json`，
未结束且心跳 10 分钟内）与外部真会话 busy；工作区报告落盘只是活动证据，
进名册明标「活动·…（活动证据，非人数核实）」，不算人数、不进 running 计数。

派活方必须登记，且优先用自动档不靠记性（2026-12-19 干活零人教训：登记靠
记性，22:55 后派的活无人登记，工程台显示零人在干）。外部 CLI 执行者一条
命令包全程：`python3 backend/collector/workers.py run --id 真路id --name
中文名 --fn 部门 --task 任务 -- <命令...>`（登记→子进程存活自动心跳→
退出自动 finish 记 exitCode；`--max-hours` 默认 12 与守护对齐，到顶停
心跳留过期明标、不 kill 子进程冒充干完；信号第一次转发、第二次升级
SIGKILL）；已有执行进程 pid 用 `register ... --watch-pid <pid>`（守护盯
进程存活心跳、进程死自动 finish、上限 12 小时到顶停心跳留过期明标）；
无进程句柄（如 Muse 原生子代理）开工第一条命令 `register`、干活中至少
每 10 分钟 `heartbeat --id 真路id`、收工 `finish --id 真路id`。同 id 重
登记是新一代接管（代次令牌必换），旧 run/旧守护的心跳与 finish 一律
无效、不误杀新登记；杀守护先验启动时刻防 pid 复用误杀。心跳必须绑真实
存活信号，进程死心跳停，不许无条件续命冒充在干。任务书必须在编成/登记
节内为每条施工路**与每名审查人**写明真 id 登记命令（占位 `<路1id>` 与
模板字面 `真路id`/`placeholder` 等不计数拦截、正文提及不计数、多行续行与
引号 id 不误拦），
`scripts/gate-dispatch.py` 第 8 项机械核验；`list` 查看。不登记/不心跳，
这一路在工程台上就不显示为在干——这是口径，不是故障；零人在干且有落盘
活动、或已有路登记但有活动条目对不上任何登记（部分漏登记）时
freshness_probe 都会 warn 点名催登记（宁可误报：已交付路的活动尾巴也
会报，核对后等活动过期自解；活动标题与登记名写法不同也会误报，残余
风险归派活方巡检核对，机制不假装根除漏登记）。

开路即入账（2026-12-19 稳定收口19，根治「开路只登记无账、事后补账、
finished 报警自消」时序病）：`workers.py register/run`（含
`--watch-pid`）登记成功后自动经 `scripts/execution_loop.py
ensure-worker` 正规机制确保承诺账本有绑定该登记id的承诺——已有绑定
不重复建（同 id 重登记亦然，重复登记只读不涨账本版，并发首登记
锁内复检命中走 `mutate_ledger` no-op 哨兵不写不涨版、8 路只建
1 条 version 只涨 1，锁/CAS/指纹不放松，稳定收口20 条件2）；
同 id 换 name/fn/task 重登记时自动入账条目比对「自动入账登记」
快照、不一致带 warning 明标旧快照 vs 本次（返回值 `ledger.warning`
+stderr，须核同活续跑还是新活误用旧 id、新活换登记id或
adjudicate），不静默绑旧承诺，同信息重登记无 warning 不误伤，
非自动条目无快照不强比（维持完成/未知 warning，稳定收口20
条件1）；新建一律
「阻塞」+明标「开路自动入账，待 prepare 双过/独审，勿重复派发」
（id=`AUTO-<登记id>`、登记id绑定、巡检+24h、负责席按 fn 映射、
审查席默认刑部/施工刑部换门下防自审、家族通道留空待补预检照挡），
不造在跑/完成、不冒充 prepare 双过/独审、授权来源明标「开路自动
入账（派活方登记触发，非新增授权）」不编造授权；阻塞不可 claim、
不进 refill 储备，prepare 可从阻塞双过迁待派。reconcile 对这类
条目不误报登记无账，但状态错位不洗掉：登记真在跑逐条报「开路自动
入账待prepare」、已 finished 报「开路自动入账待处置」，结果字段
`auto_ledger_pending_prepare_count/ids` 单独计数明标，prepare 双过
迁在跑/裁定处置前持续点名（防假清零）。入账失败大声警告
（stderr+register 返回值 `ledger` 字段，run 走 stderr 明标）但登记
本身不失败——人真在干先看得见，欠账靠警告+reconcile 登记无账追。
开关 `WORKERS_AUTO_LEDGER=0` 关（selftest/隔离，默认开）；账本路径
`WORKERS_LEDGER`/`CONSOLE_COMMITMENTS` 可覆，登记表为隔离路径且未
显式指定账本时明标跳过不写真账本；补登已交付双条件（`backfill-`
前缀+标记）跳过入账、单条件照入防洗白。机制上线前已登记的路重登记
一次即自动补入（幂等），不靠事后逐条补账。

AUTO 积压止血（2026-12-19 稳定收口26）：开路入账后每路必增一条
AUTO，批次级回执 task_id 为批次名与绑定校验错配、监督/刑部席无自身
回执，处置慢于增速即单调积压（收口25 时点 AUTO 待处置 47→53）。
止血三件，程序 `scripts/auto_backlog.py`（只读分诊+签发校验，永不
写账本/回执、不审不签）：①签发约束——新回执先
`issue-template --commitment-id AUTO-<登记id> --seat <审查席slug>`
出骨架，task_id 程序强制=承诺 id 不可改批次名，账本无此 id/审查席
不符/自审/已完成 exit 1 不出骨架；填完落盘前 `issue-check` 复核
全绑定（task_id 恰等承诺 id、seat 对账本审查席且≠负责席、schema、
result 非空、at 可解析且不为未来时刻（容差 300 秒、无时区按
Asia/Shanghai）、evidence 非空数组每条相对路径实存——基准明示
workspace 根（frontend-20261218/…）/仓库根（scripts/…）/workspace/
前缀形，拒 ~/、绝对路径、盘符、URL、反斜杠、.. 穿越、符号链接
逃出 workspace 根、自由文本条目（亲核说明写 notes/checks）），
错配给改法（真审后重签绑定回执，不改旧回执冒充、不转录冒充新审；
存量回执不合此口径不设祖父豁免，降回审查道明标绑定不符待重签；issue-check 另附词法 advisory 字段、警告不改判定，见 DeepSeek编码3 条）。
②同轮送审——批次交卷同轮：施工条目刑部审、监督条目刑部附带审
监督报告、刑部条目门下审，各签 task_id=各自 AUTO id 的绑定回执，
统筹凭无条件 pass 回执 adjudicate 迁完成（有条件/封驳不迁）；
审签路自身必增 1 条 AUTO，故审签必须批量（每道每批上限 8、下限 4，
`triage` 排批明标批内<4 净增警告），单条审签常态化必净增、禁止；
门下/刑部交替批量审对方积压摊薄自身入账，每批关闭数≥新开路数
净增才趋零。③存量排批——尚书巡检跑 `auto_backlog.py triage`
（时点 Asia/Shanghai +08:00 显示与 reconcile 对齐；--batch-max/
--min-batch 须 >=1 否则 exit 2）：
ready_adjudicate（绑定回执过 issue-check 同一全绑定校验且 result
为无条件通过白名单精确值 pass/passed/通过/无条件通过，限定口径
写 notes/verdict 不进 result；拒绝/不予通过/no pass/有条件、错席/
缺 seat pass 一律不入 ready，绑定不符降回审查道 entry 明标原因，
统筹零新审凭 ready 先迁）→门下审刑部稿/
刑部审监督/刑部审施工三道批量真审→conditional_unclosed 条件闭环
后单独复核；巡检到期未处置逐条点名不自消。宿主自动触发未接通
（无 cron/hook 自动跑 triage/issue-check），靠签发者与尚书巡检
执行，明标未程序化部分：同轮送审的派发仍靠统筹、批量下限靠排批
警告非硬拦。假清零、补造回执、无条件外迁完成一律禁止。稳定收口37
已审（2026-12-19 刑部另一实例终审 pass 限定口径）：A门下8/B刑部监督2+
ready2/C门下8 关20，A/C pass 限审稿不改判原 conditional/封驳/有条件
通过，C路7条 update-fields 改审查席刑部→门下留痕程序合规（自审转门下
签），新回执18张 issue-check 全过、sanitize 命中0，triage 时点账本
642/v1526 待处置46 坏回执3 积压未清零；终审回执
receipts/stable37-xingbu-final.json 绑 AUTO-menxia-stable37-a-1219
不 adjudicate 留下一批 ready，本地未推云端。稳定收口38
已审（2026-12-19 刑部另一实例终审 pass 限定口径）：A门下6/B刑部监督3+
ready4/C门下8 关21保留0，A/C pass 限审稿不改判原 conditional/封驳/有条件
通过，B监督 pass 仅限监督、ready4 零新审，C路8条 update-fields 改审查席
刑部→门下留痕程序合规（自审转门下签未转回自审），新回执17张 issue-check
全过、sanitize 命中0，triage 时点账本668/v1581 待处置49 坏回执5 积压未清零；
终审回执 receipts/stable38-xingbu-final.json 绑 AUTO-menxia-stable38-a-1219
不 adjudicate 留下一批 ready，本地未推云端。

单写者有锁：collector 启动先拿 flock（数据目录锁 + `--out` 旁锁），
第二个 collector（常驻或单次）直接退出 3 不抢写。旧链入口已退役：
12-14 旧 collector 只剩报错桩（原文件改名保留、可逆），旧 watchdog/
refresh 再拉它只会大声失败，不会写出旧版式冒充现况。真相链断没断
跑 `python3 backend/orca/freshness_probe.py --human`：sessions/feed/
镜像/快照年龄超 120 秒、旧链版式、双写者、人数对不上都报警
（退出码 2），quota/context 停更与登记心跳过期 warn 点名（退出码 1）；
尚书巡检/宿主定时应调用它，退出码非 0 即报警。

指南落地9 A轨七席复审换发（2026-12-19，guide9-a-1219，待刑部独立审）：zhongshu-1/libu-li/libu-li2/bingbu-1/bingbu-2/xingbu/gongbu-1 按 stable 投影新指纹复登记 xingbuReview（xingbu 席 reviewerSeat=menxia、余 xingbu，证据 backend/data/seat-evidence/*-review-guide9.md，运行态不入仓），易变行逐字亲核无实质藏匿、共享池不证独立模型/orgBound=0 明标；真相源重生成 onboarded 0→7、verified 7/14、orgBound 0，agent_roster 重生成+--check 过。B轨六席与 muse 未动。MiniMax/GLM 周额度真读 0% 零调用明标。未推云端、未部署、未动《种种》、未用 Codex、未手改账本。证据 workspace/frontend-20261218/指南落地9-施工.md。刑部独立审通过（xingbu-guide9-1219，限定 A轨七席换发口径；orgBound=0、B轨与 muse 未上岗、MiniMax/GLM 零调用明标不变），审据 workspace/frontend-20261218/指南落地9-刑部审.md。

MiniMax编码8重签A组整批终审 conditional（2026-12-19，xingbu-minimax8-final-1219）：fe17/fe18 conditional未改判、learn15 pass限定，3新件check error0/sanitize命中0、旧件superseded出队；队列未清零（终审时点19）、真实名单未闭、adjudicate未迁、监督报告待交，整批回执 receipts/minimax8-xingbu.json 绑 AUTO-minimax8-a-1219。MiniMax/GLM额度0零调用明标。未推云端、未部署、未动《种种》、未用Codex、未手改账本。证据 workspace/frontend-20261218/刑部终审MiniMax编码8.md。
