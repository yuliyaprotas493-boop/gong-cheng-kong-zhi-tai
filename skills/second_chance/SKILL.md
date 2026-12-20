# Second Chance 修仙前端游戏管理

最后核对：2026-12-04，v1.3.49：预设改单选（绽令，v1.3.0 的多选改回来；GenrePicker 点选切换、再点取消 + newGameState/migrateState 归一化多开只留第一个，提示词不动；全量 318 全过；浏览器 5 项全过；单文件已发；测试站已推，线上四个文件 200 且 sha256 全对上；main 未推）。v1.3.48：藏牌+注册收紧（绽令，改两处、创字引子不动；藏牌三条进合同 2.2.1（coreRules.ts:21）+ 陨落天骄开法改成只亮到刚好够用 + openingBook 补只有生死/去留/翻盘三类局才值得动用；物品注册四项进合同（coreRules.ts:124）+ tools.ts 描述与 TOOL_GUARDS 打回待定/无/待玩家确认 + 占位值不算细节 + protagonistName 排待定；补注册没设阶段门，测试 4a 要求创角阶段有真细节也注册；全量 317 全过 + tujianExtract 新查 10 项；单文件已发；测试站已推，线上四个文件 200 且 sha256 全对上；main 未推）。v1.3.47：[图集] 移植（绽令；068 任务文件，目标路径已过期、只改 build-blur-mask；本地版原样搬四处：parser [图集]、BlockRenderer computed/模板/样式，types 补 GalleryBlock；原生横滑不用 Embla；纯展示不写状态、回放幂等；测试 +2，全量 317 全过；浏览器 8 项全过，含真机左滑与空态；单文件已生成；绽 22:03 令自己验后推，我重跑 317 测试 + 17 项浏览器全过、截图自看，main 已推（15 文件，HEAD 0cff8b85，零差异），测试站已推（线上四个文件 200 且 sha256 全对上，部署约 9 分钟生效）。v1.3.46：细节美化合进源码（绽令合作方文件为准；我自己核对发现不只 polish 与两处 JS——规则差集 112 新 + 34 删，另有没列的场景取景功能；搬了 polish P1–P13、tooltip、saves、reader、application-and-themes 改、gate-touch、adaptive-appearance 24 条 + sceneFraming.ts 新文件；JS 两处页脚/关于改动态版；CSS 规则差集 1971=1971，差异全是压缩器产物；构建通过，全量 315 全过；浏览器 9 项全过；单文件已生成，与 v1.3.47 一起推了 main 和测试站）。v1.3.45：预设接口锁死（绽令；/models 全量列表切到同分组别的模型、花了约 20 美元非授权调用；锁在三处——载入纠回、发请求时 resolveRequestModel 强制、切换处拒绝；芯片下拉改成两个预置各一个模型、点一个连接口一起切；锁认地址与密钥不只认 id，测试 mock 与自加接口不动；回归测试 +4；构建通过，全量 315 全过；浏览器 7 项全过，含污染存档载入纠回与实际请求模型；单文件已发，没推站；main 已推（2026-12-03 19:10 绽令，54 文件 + 删 5 文件，HEAD bdcd20b0），测试站已推 v1.3.45（2026-12-03 19:27 绽令，线上四个文件 200 且 sha256 全对上））。v1.3.44：古籍刻本换仿宋（绽说“自己安排”，我定的；研究对照清单里唯一改的一处，宋体是明代脸、仿宋才是仿刻本的字，应用里本来就有朱雀仿宋、点一下按需加载；浏览器验过正文已挂仿宋栈、卡片写仿宋，沙箱没网拉不到字体文件、真机上有网能加载；其余 14 处对照项不动，都是她截图定的样子；全量 311 全过；单文件已发；测试站已推（17:16 绽令，四个文件线上 sha256 全对上），main 没推）。v1.3.43：风格层合进源码（绽令；zzExt.ts 按 zz-diff 改，新键 wanshi.style.v1，12 维 + 3 套餐古籍刻本/文人手札/现代简约，旧 5 套餐不动；styles.css 追加 73 行；v1.3.31 两条旧规则与 gate-art 没搬；截图为准改 3 处：手札章名左齐线通右缘、简约章名左齐加粗无横线、简约分隔短横；构建通过，全量 311 全过；浏览器 17 项全过，含点完松手不暗与设置点行能滑；单文件已发，没推站；研究对照清单在报告里，等绽定）。v1.3.42：里程碑核验 5 处返工（绽点现在修；每句循环所有突破、去小境界再比、否定窗口放宽到 8 字、“没能”进词表；单测 +1，全量 311 全过；浏览器 4 种子全对；单文件已发，没推站）。细查已回：7 个版里只有 v1.3.39 这一处要返工（已修），其余都对得上；题材卡按下去没反馈（轻，等她定）。字体四套餐：研究回来了（四种排法页），拆文件回来了（新加的是风格层，旧 5 套餐不动，无新字体，截图是外拼的、与文件有 3 处出入）；v1.3.43 已合完（见本行开头）。v1.3.41：设置滑动冻住 + 桌面修行点不动 + 按下高亮修好（绽令查每页；根子是 v1.3.31 去 hover 粘连规则的 transform:none!important 吃掉了设置滑动、scale(.97) 与底色，修成 :hover:not(:active) 只清背景；桌面左栏是 paper-ink.css 默认布局，顶栏 z-index 20 盖住，降到 5；模拟器验过设置点行 trackX -342、桌面点修行能切、按住 bg 保留 + scale(.97) + opacity .82；里程碑核验太严一处没动，等她定；没闪屏；全量 309 项全过；单文件已发，没推站）。v1.3.37：正文排版 + 背景存 IndexedDB（绽令合进源码；合作方 v1.3.34 外挂 zz-ext 原样移植：zzExt.ts vendored 只改外层为 initZzExt()，main.ts 挂载前调用，样式原样接进 styles.css；paperScene.ts 加 assetId 引用形态，没图时走 var(--zz-user-bg, none)；SettingsPage 上传走 __zzBg.ingest 上限 20MB，App.vue setBackground 调 toStored + gc/notify；backgroundSummary“山门图”改“宣纸底”；全量 309 项全过；单文件已发，没推站）。v1.3.36：山门图删了（绽令；paperScene.ts 默认改 plain 模式，旧存 gate 按纯色读；gate-master.jpg 移出打包、文件进回收站；App.vue 首页 gate-art 层删了，SettingsPage 恢复默认改 plain，styles.css 里 gate-art 样式全清；自己传的背景图照旧能用；单文件 2.13MB → 1.61MB，已发，没推站）。v1.3.35：叙事页里程碑（绽转来的两段精确替换，源码版；milestones.ts：readMilestones 加可选 pick 参数、每项多 turn 与 plainSummary，新 isBreakthroughEvent 只认 source auto + kind world + 摘要「境界突破：」开头，新 readStoryMilestones 按轮次分、同一轮同一境界只留一条、已修订不留，新 jumpToMilestone 跳到同幕里写突破的那段；App.vue 叙事页每幕末尾渲染书签，点前先停自动吸底 cancelJumpScroll + autoStick=false；styles.css 三条样式；tests/milestones.test.ts +3 项；全量 308 项全过；单文件 v1.3.35 已发，没推站）。v1.3.34：玻璃遮罩复用 + 正文分段缓存（绽转来的验证报告 + 精确替换，源码版；liquid-glass.ts 模块级 cachedRing 缓存 96 条先进先出、失败剔掉，遮罩是 data URL 字符串共用安全；prose.ts 新 createStreamSplitter，每个正文块各建一个实例，流式用它、非流式仍走 splitProse；tests/streamSplitter.test.ts 3 项全过；全量 307 项；单文件 v1.3.34 已发，没推站；第二批滚动监听合到 b2、监听器只收集变化节点先别碰）。v1.3.33：旧存档迁移保护 + 附图限 9 张内 + wanshiCheckAbort 旧浏览器兼容（绽转来的精确替换，源码版；单文件已发，没推站）。v1.3.32：玻璃监听器优化合进源码（纯文字节点变化不再触发玻璃重扫，样子没变；测试站已推线上验过）。测试基线已清零（2026-12-03 13:45）：3 个旧失败全修了——方向卡测试自己搭的假页面缺 CN_NUM（游戏本身没问题）、eventRecall.test.ts 与 benchMetrics.ts 引了已搬到 eventLog.ts 的 EVENT_INJECT_MAX_CHARS；只改了测试文件，没动游戏代码；现在全量 305 项全过、0 败、0 错。v1.3.31：多端优化（绽发的补丁方案，源码版）——新文件 enhancements.ts + styles.css 末尾补丁，main.ts 接入；横向标签滚轮转横向 + 拖拽滚动、快捷键 1~5 切 Tab、Ctrl/Cmd+Enter 发送、Esc 关弹窗、iOS 软键盘 VisualViewport 避让、去 300ms 延迟与 Hover 粘连、content-visibility 渲染加速；核对过全部选择器与 5 个 Tab 对得上；Esc 选择器按 ConfirmDialog 实际取消键修过（方案写的 button.cancel 不存在）；构建通过，全量 304 项，301 过、3 败、2 错回基线；测试站推送等绽点审批（等审批的命令被运行时重启停掉，批了也不自动跑，得重新推）；单文件 v1.3.31 已生成待发。main 未推（等绽令，测试站已超 main 九版）。Qoder：054 仍等绽手动清配额。v1.3.30：导演合同 v2.2——v2.0.1 删掉的约 1 万字总结后归回约 1,650 字（绽 2026-12-03 02:37 令），每轮合同 8,055→9,706 字，CORE_RULES_VERSION 2.2.0（生成脚本 G1–G13；没归三样：字数栏、重复说的、六项内核）；全量 304 项，301 过、3 败、2 错回基线；测试站已推（线上已验，JS index-5hI5p0Oc.js/stoneScene-um_nLeMU.js/CSS sha256 与本地一致，含 1.3.30）。main 未推（等绽令，测试站已超 main 八版）。Qoder：054 仍等绽手动清配额。v1.3.29：创角认全角括号与冒号（【单选】、姓名：张飞、年龄：17 不再漏成原文，年龄单值不再默认 50；parser.ts 行首标记统一转半角、表单/输入/滑块/[选] 拆全角冒号，creationRules.ts 写死半角与每项至少 6 个选项）；一轮总共超过 6 分钟没写完自动停下并提示（engine.ts 120 秒无响应计时外再加总时间上限，工具轮每轮重置前者所以单靠它拦不住）；每轮上限加一档 3.5 万字（四档 35k/50k/80k/100k，默认仍 50k；requestBudget/storage/SettingsPage/prompt.ts 注释）；tests/creationForms.test.ts +6 项（含截图 8 行原样回归），requestBudget.test.ts 四档；全量 304 项，301 过、3 败、2 错回基线；测试站已推（线上已验，JS index-DrvoQedc.js/stoneScene-zgcj_fdJ.js/CSS sha256 与本地一致，含 1.3.29）。main 未推（等绽令，测试站已超 main 七版）。Qoder：054 仍等绽手动清配额（052/053 已失败，线上仍是 v1.3.20，短缺约 56.2 MiB）。v1.3.28：每轮上限改成三档 5 万 / 8 万 / 10 万字，默认 5 万（绽 2026-12-03 01:09 定）——旧的 48,000 改成 5 万，自适应（窗口一半）撤掉；requestBudget.ts 三档固定值（BUDGET_LIMITS），requestTextLimit 只取档位；storage.ts getBudgetMode 旧档 standard/adaptive 都按 5 万读；engine.ts 不再传模型窗口；SettingsPage 三行单选 + 提示一句；prompt.ts 注释更新；tests/requestBudget.test.ts 按三档重写（4 项），loreCards/stateAnchor 两处 48,000 硬编码改成跟 REQUEST_TEXT_LIMIT 走；全量 298 项，295 过、3 败、2 错回基线；测试站已推（线上已验，JS/stoneScene/CSS sha256 与本地一致，含 1.3.28）。main 未推（等绽令）。Qoder：054 仍等绽手动清配额（052/053 已失败，线上仍是 v1.3.20，短缺约 56.2 MiB）。blur-070 分支绽说先不管、自己会过期，别删。v1.3.27：卡片外泄修了——复制改 innerText，解析器加带序号选项行兜底，合同加“只写名字、不贴卡片”。v1.3.26：创角页不再显示原文——新文件 text/creationRules.ts（CREATION_RULES，7 行），只在创角轮发给模型（字段原名、选项用 `[单选]/[下拉] 字段名 :: 选项A|选项B`、灵根至少 8 项、滑块写明范围与默认值少年默认 16、适配表一行 `[卷宗] 适配表 :: 字段：值；…`、轮末[定]），人生轮一字不花；prompt.ts 两处接线（requestContext required.creation + buildSystemPrompt 修仙路径）；parser.ts 兜底（* 列表接进表单、[卷宗]后表格行续进同一册、裸表渲染成表格块、分隔行吞掉，回放幂等）；[状] 块显示算出来的五维实际值；applyStats 认冒号格式（之前“身体:+5”悄悄丢增量）；forms.ts 新增 matchCreationField（精确→唯一子序列兜底），App.vue onFinalize 改用它；新增 tests/creationForms.test.ts 8 项 + tests/creationRules.test.ts 3 项全过，全量 300 项，297 过、3 败、2 错回基线；测试站已推（线上已验，JS/stoneScene/CSS sha256 与本地一致，含 1.3.26 与“创角格式”）。v1.3.25：钩子与承诺改成程序记的账（绽 2026-12-02 20:55 点“先做钩子和承诺的记录”）——新文件 core/openItems.ts：每轮末按 [摘要] 块解析，新立写「新钩子：…，N轮内」「新承诺：…，N轮内」，程序给号（钩子#3 / 承诺#2），期限换算成到期轮次（相对 N 轮内 / 绝对第 M 轮前，没写期限只记不催）；兑现写「#N已兑现」（也认 #N已还、N号已兑现）；没写「新」的复述不当新账；同一件事重复写只留一条；重复跑同一轮幂等；旧轮旧档不回填。prompt.ts 新增 openItems tier（historySummary 之后），逾期的在前，带到期情况；App.vue onDone 里 writeHistorySummary 之后调 updateOpenItems；types.ts 新增 OpenItem + GameState.openItems；storage.ts 校验（坏条目逐条丢弃）；合同生成脚本补 C1（摘要四项后一句程序记账写法），CORE_RULES 7,466→7,528，每轮合同 7,993→8,055 字；新增 tests/openItems.test.ts 10 项全过，全量 289 项，286 过、3 败、2 错回基线；测试站已推（线上已验，JS/stoneScene sha256 与本地一致）。v1.3.23 内容：通用导演合同 v2.1——每轮合同 17,661→7,993 字（绽发的 v2.1 五部分 + v2.0.1 作参考手册）；两句补回由绽令“你安排”定（人物活着、inspire 半句）；另补回附录创作一句与 v1.3.22 线上原文的细则指针；摘要改成四项（[摘要] 块，决定取本地玩家输入，v1 旧记录仍有效）；章节长度读适配表 [章节长度]（缺省 3000）；[境] 通用于所有题材（parser 去掉非修仙丢弃分支）；TOOL_RULES/INSPIRATION_RULES/GENRE_SPEC_RULES 三个常量删掉；CORE_RULES_VERSION 2.1.0；第 1 轮系统提示修仙 7,995 字、武侠 9,013 字。v1.3.24：手册细则指针与合同对齐（绽点“改成去翻”）。

**每次更新同步版本号与版本日志（2026-12-01 绽令，铁律）：** 每次更新都要同步更新版本号与版本日志，三处一起改——package.json 的 version、src/wanshi/text/versionNotes.ts 的 APP_VERSION（设置页“关于”显示的版本）+ versionNotes 顶部加一条新版本条目、CHANGELOG.md 顶部加新版本一节。

## 先读什么
- 每次动手先读项目 AGENTS.md：workspace/goals/second-chance/AGENTS.md，再读本 skill。
- 一个话题一个上下文；每次新任务先读这两份文件，不要把所有事塞进一个上下文。
- 文档与代码冲突时以代码为准。SRS、ARCHITECTURE 是 2026-11-19/21 的立项规划稿，实际代码已走得更远。

## 拉取最新版本
- 账号 yuliyaprotas493-boop，仓库 second-chance，分支 main，GitHub 已连接。
- 不要用 https 直接克隆私密仓库，会因无账号信息失败。改用 /opt/hatch/bin/github 的读工具逐个拉取，如 get_file_contents、list_commits、search_repositories、list_issues。
- 拉整树的方法（2026-11-29 实测）：get_file_contents 传目录路径可列目录，递归列出整树再逐个拉文件；文件正文在返回结果 content[1].resource.text 里，content[0].text 只是“successfully downloaded text file (SHA: …)”的状态行，别当成正文写盘（会写出 81 字节空文件）；大文件（worldLogicBook.ts 24 万字节）一次能拉完，写盘后按清单字节数核对；CRLF 文件换行后字节数会少，差值等于行数。
- 每次拉取先用 list_commits 核对 main 最新提交号和时间，再往下读；读完更新本 skill 和 AGENTS.md 的提交号与核对时间。
- 只记提炼，不照抄原文；不把任何密钥、密码、token 写进任何文件。

## 项目是什么
- 修仙题材前端游戏，名 Second Chance，中文名万世修真。玩家在虚构修仙世界里做选择，AI 讲故事，规则引擎管状态。
- 原产品设想是双时间线人生选择（Timeline A 实际选择，Timeline B 另一种可能），SRS 里有完整定义；当前代码是单条 GameState 人生线，没有 A/B 两条时间线的字段，双时间线尚未落地，不要说已经实现了。
- 当前玩法是单人生修仙：创角 → 自由修仙 → 终局。核心循环是对话选择、状态结算、修行、图鉴、存档。

## 技术（以代码为准，不要照抄 README）
- 实际栈：Vue 3、TypeScript 5.9、Vite 8、Tailwind CSS 4、PNPM，包名 wanshi-vue。
- package.json 里没有 Pinia、没有 Vue Router。README、SRS、ARCHITECTURE 里写的 Pinia / Router 与代码不符，A01 已指出这一点。
- 第一阶段纯前端，无后端、无数据库；存档在浏览器本地；部署：README 规划用 Qoder Sites（Phase 7 待开发），实际公网在公开仓库 wanshi-playtest 的 GitHub Pages（https://yuliyaprotas493-boop.github.io/wanshi-playtest/），部署方式是把 second-chance 的构建产物推到 wanshi-playtest 根目录，index.html 自含 JS/CSS/山门图。Qoder Sites 也已上线（2026-11-24，绽令）：站点「Second Chance · 第二次机会」，公开链接 https://second-chance-kysosheeaiq.qoder.zone（中国版账号雷星宏，projectId 01a1ef1e-09f8-71e2-a2c5-57c54bad62fa）；更新走 Qoder agent 会话里的 Sites 技能，直接调发布接口会报 sites_upload_unavailable。
- 入口：src/main.ts 只挂载 src/wanshi/App.vue。根目录的 App.vue 是旧版残留，引用路径已不存在，不要按它改代码；真正的样式是 src/wanshi/styles.css。
- 构建：vue-tsc --noEmit && vite build；vite base 为 ./，outDir 为 dist；开发服务绑 127.0.0.1，有 /functions/v1/app 代理。

## 目录与文件用途
- src/main.ts：入口，只挂载 src/wanshi/App.vue。
- src/wanshi/App.vue：主界面，四 Tab（叙 / 修行 / 图鉴 / 更多），存档页不进 Tab，经顶栏、山门、设置、更多页进入；流式对话、存档、设置的编排层。
- src/wanshi/types.ts：块协议类型与 GameState。五维初始为身体 60、财产 30、心性 60、见识 30、关系 30。
- src/wanshi/core/engine.ts：流式对话引擎，SSE、工具调用轮、暂停 / 继续 / 停止、45 秒超时看门狗；工具不支持时退回完整提示词模式。
- src/wanshi/core/tools.ts：工具定义，read_story / read_components / read_plot 必读三书，tj_upsert_ladder / entry / status / task 写图鉴。
- src/wanshi/core/prompt.ts：组装系统提示词与用户上下文；规则书分 story / components / plot 三册。
- src/wanshi/core/storage.ts：本地存储与多槽存档，单例 saves；键 wanshi.saves.v1（全部槽位一个键），旧单档 wanshi.save.v1 只做迁移读取。
- src/wanshi/core/saveIo.ts：存档导入导出，格式 wanshi-xiuzhen-save v1，zod 校验，20MB 上限，非法导入零副作用；支持新版包裹与旧版裸 GameState。
- src/wanshi/core/saveCard.ts：存档卡片元数据，防御式派生，缺字段显示未记录，不造数据。
- src/wanshi/core/tujian.ts：图鉴注册数据层，品阶梯子 + 条目 + 状态 + 任务。
- src/wanshi/core/character.ts：读 character 固定键，不造默认值。
- src/wanshi/core/ledger.ts：账目合计只做计算派生，不持久化；余额按币种分组，不跨币种换算。
- src/wanshi/protocol/parser.ts：块协议解析器，把 AI 输出逐行转成界面块；[状] 结算五维，[账] v2 结构化账目用确定性 id 去重。
- src/wanshi/protocol/BlockRenderer.vue：块渲染，含终局雷达图。
- src/wanshi/protocol/forms.ts、tujianScan.ts：表单收集、正文自动感应扫描。
- src/wanshi/text/：规则书文本，corePrompt、fallbackPrompt（5 万字兜底）、storyBook、plotBook、componentsBook、steps、statsMeta、storageKeys。
- src/wanshi/ui/pages/：XiuxianPage 修行页、SavesPage 存档页、TujianPage 图鉴页、MorePage 更多页。
- src/wanshi/ui/：TujianBoard、Tooltip（品级配色）、SettingsDrawer、SavesDrawer、MountainGateScene（山门首页）、StatRadar、ConfirmDialog、UStack、prose。
- src/wanshi/assets/gate/：山门卷首图 gate-master.jpg / .png，最新提交就是这张图。
- public/fonts/：Inter、Space Grotesk 字体。
- tests/：saveAcceptance、saveCard、saveExport、saveIo、saveOps，共 5 个存档测试文件。
- vendor/：shadcn-tailwind 文件。
- docs/：共 12 个，SRS、ARCHITECTURE、A01 修行数据模型、A03 AI 输出协议、A09 修行验收、B01–B07 存档系列。
- 仓库公告.md：版本记录与协作要点，改动前先读；测试接口只限本仓库，勿外传、勿滥用，值不记录。

## 玩法分工
- AI 只管叙事表达：按规则书讲故事、给选择、写正文；每轮先调 read_story / read_components / read_plot。
- 规则引擎只管确定性：parser 解析块、结算五维、记账、写修行状态、注册图鉴；AI 不得直接改已定状态。
- 块协议是两者接口：[章] [思] [状] [选] [问] [账] [背包] [关系] [卷宗] [卡片] [终] 等；A03 新增 [角色] [境]，[账] 升到 v2，[背包] 补品级与来源。
- 修行系统：character 固定键（姓名、道号、灵根等）+ cultivation（境界、阶段、寿元、年岁、状态、突破进度），AI 用 [角色] [境] 报告，未报告显示未记录，不造默认境界。
- 五维：身体、财产、心性、见识、关系，0–100，[状] 单次增减钳制 ±15。
- 图鉴：先立品阶梯子，再注册条目，品级只能引用已立档位；分人物、物品、货币、其他四类；状态与任务可关联条目。
- 存档：多槽，全部槽位存在一个 localStorage 键里；导入先校验再写入；旧档迁移走 migrateState，缺字段补空，不造境界。
- 双时间线、因果追踪、结局对照是 SRS 里的规划，当前代码未落地；Issue #6 在讨论把状态账升级为因果账，先加“因”字段，最小改动。

## 已知问题（不要藏着）
- R1 回放重复结算（高）：重建界面时会把历史 [状] [账] 再算一遍，五维会重复叠加，decisions 会膨胀；A01 起已报告，A09 验收未通过，至今未获修复授权。新增 parser 写入路径时必须先声明回放幂等策略。
- 功法账展示缺口：A01 有规划，A04–A08 未指派。
- B07 存档验收有未通过的安全项，已记录待决，未修复。
- 顶栏五维条被 CSS 藏起来了，修行页是五维主展示位，去留待所有者拍板。
- Open issues 共 2 个：#6 因果账方案讨论；#5 路线保持现状，运行时 AI 放开用。
- 液态玻璃（2026-11-22，绽选 C 深邃流体）：只给按钮/选项，不整页；六轮全否后改按 GitHub nordify/css-liquid-glass（MIT，零依赖）原样移植：SVG feDisplacementMap 放进 backdrop-filter，折按钮身后真实活页面；旧 WebGL 假壁纸三文件（renderer.ts、shaders.ts、wallpaper.ts）已撤挂载并于 2026-11-23 00:06 从 main 删除；已合进 main（提交 cf11dbbd，11 个文件，含新增 liquid-glass.ts/maps.ts/liquid-glass.css/LICENSE）；两处修补（搜索框 .more-search 进玻璃；切页隐藏时保留滤镜、不闪回文字）同批进 main；PR #9（旧 CSS 版，分支 liquid-glass-c）还开着，已过期，别合；测试站已同步 main，提交 f551f051（当前线上）。不验证，绽自己验。
- PR #10（2026-11-23 00:03，FelixWEN-dev，Event Log 剧情记忆系统）已合并，合并提交 cfceb24e；无冲突，构建通过，12 套测试 329 例全过；不碰界面/App.vue/package.json；parser 回放守卫（replayTurn 不写事件）不加重 R1。
- 深墨夜色重做（2026-11-22，绽拍板"不管白黑，做一个好看的"，本地做完、Muse 已审过）：纸底 #0d1410、面 #131f19、文字暖纸白 #f2ead8、强调暖金 #c9a86a；App.vue:655 挂 .night-scene 全屏山门背景，MountainGateScene 压暗，游戏内山门图 11px 模糊；wallpaper.ts 与可见场景共用同一套参数（墨底、压暗山门图、三处金绿柔光井、卡片实色）；index.ts/renderer.ts/shaders.ts 加指针跟随高光（uInteraction）与按压增亮（不缩放）；正文卡片深色实面，玻璃只给控制层；改了 11 个文件，全是界面/主题/玻璃，没动逻辑/存档/R1；构建通过；截图验收山门、存档、叙事三页玻璃都看得见，存档卡片小按钮折射最弱；无 WebGL2 兜底仍可读。已推 wanshi-playtest，提交 fbd3fce0，公网已验证。
- 骨架重构（2026-11-22，绽说深墨版“丑到爆”，先改骨架，参考 VIVO 蓝心小V、灵光AI、Muse 自家页面）：顶栏品牌全去，只剩右上角 44×44 悬浮“···”按钮（菜单图鉴/存档管理/导出存档/设置原样保留）；底部导航四个按钮只留字形，去掉下面小字；输入框下说明小字去掉；修行/图鉴/更多/存档四页大标题去掉，存档页只留返回和说明；山门首页大标题不动；改了 6 个文件（App.vue、styles.css、4 个页面），只动骨架，没动配色/玻璃/逻辑/存档/R1；构建通过；截图验收山门、叙事、修行、图鉴、存档五页都干净；已推 wanshi-playtest，提交 004651f6，公网已验证。注意：src/wanshi/body.html 是没被引用、不进构建的旧静态壳，里面还有老顶栏，别当成线上残留。
- 浅色回滚+真图标底栏（2026-11-22，绽明确只两种颜色米黄+白、深色看不清、底部不能用单字代替）：纸底 #F4F1E9、面纯白、墨字 #292620、点缀只留印章红 #95372D，金绿已去；山门图恢复明亮全屏铺底；底部换成浮动玻璃胶囊（离边留空隙、选中高亮胶囊），四个 tab 是 Lucide 真图标（MessageSquareMore、MountainSnow、BookOpen、Grid3x3，24px 描边 1.7，未选中描边、选中填充），不新增依赖；改了 7 个文件（App.vue、styles.css、MountainGateScene、liquidGlass 三文件、index.html），没动逻辑/存档/R1；构建通过；截图验收山门、叙事、存档、修行四页都可读；已知弱处：山门图颜色被浅色罩洗得有点淡，浅底上玻璃本身偏含蓄。已推 wanshi-playtest，提交 1f807952，公网已验证。
- 功能收纳进设置中心（2026-11-22，绽说功能分工不够集中、没有收纳，照发的《移动端工作台与设置中心》文档改，参考文档在 workspace/user/files/workspace_settings_frontend__1__8_vr8y.md）：更多页改成设置中心（小字居中标题+搜索框实时过滤+手风琴分组+图标行），四组七行：存档（存档管理/导出/导入）、设置（设置）、页面（修行/图鉴切 tab）、数据（清空当前存档，危险红字）；右上角悬浮“···”菜单撤掉，顶部完全干净；核对属实删了两个已死抽屉的挂载（SavesDrawer 从未被打开过，TujianDrawer 唯一触发就是···菜单），存档只留 SavesPage 整页版、图鉴只留 tab，组件文件本身（ui/SavesDrawer.vue、ui/TujianDrawer.vue）还留在磁盘上未删；山门两个文字链接、设置抽屉、长按复制菜单不动；改了 4 个文件（MorePage、App.vue、styles.css、liquidGlass/index.ts），没动逻辑/存档/R1；构建通过；截图验收更多页、叙事页、存档页、设置抽屉都干净；已知弱处：清空当前存档走原生 window.confirm，不如应用内确认框精致。已推 wanshi-playtest，提交 221acb08，公网已验证。
- 设置分级导航（2026-11-22，绽说设置页面不规整，要像手机系统设置：每个具体选项有自己单独的页面；已查 iOS HIG 分级列表 + Android 设置规范：主列表一行一个选项、点行右侧滑入详情页、返回写上一级名字、行上显示当前值）：设置抽屉改成导航栈（根列表→子页→详情页），根列表三行带当前值小字（接口设置：当前接口名·模型；世界设定：已启用 N 个共 M 个；存档：当前存档名）；接口子页是接口列表+添加新接口，点行进详情页（四字段+语境自适应保存+测试连接+删除）；世界设定子页是开关直拨的列表+添加页，点行进详情页（全文+开关+删除）；存档子页四行（存档管理/导出/导入/清空）；只改 2 个文件（SettingsDrawer、styles.css），App.vue 没动，没动逻辑/存档/R1；构建通过；截图验收根列表、接口详情、世界设定、存档四页都像系统设置；已知弱处：抽屉底还是磨砂半透明，系统设置是实面。已推 wanshi-playtest，提交 bef20de2，公网已验证。
- 构建：Codex 已完全放行（2026-11-22，绽决定，以后都这样）：sandbox danger-full-access，approval never，wrapper 加 --dangerously-bypass-approvals-and-sandbox -s danger-full-access；之前沙箱挡 npm ci（EPERM）的问题已解决，构建可直接交给 Codex。拉取源码树时二进制（山门图、woff2）拉不下来，山门图可从线上旧站 index.html 的 base64 解出，字体缺失不影响构建。

## 2026-11-30—12-01 工作总汇（不要遗忘）

最后核对：2026-12-01 01:00，测试站现行版主 JS index-BDZnhDDl.js（.pblur 五层渐进模糊，高 84、上提 8）；仓库 main 仍为 e369679a（2026-11-30 22:18 推）；Qoder 站仍是旧版 index-DzEv5Jqm.js（030 同步失败，等绽定）。

### 070 顶部模糊遮罩（本轮主线，2026-11-30 23:20 → 2026-12-01 01:00）
- 起因：绽要顶部像参考图那样的渐进模糊。第一版 119px/5 层/32px（sticky 在滚动内容里）被她连骂范围太大、有白带子；第二版改 absolute 贴 tab-pane 顶边、84px 单层 blur(10px)，她说“已经对了，但是感觉不对味”，发来参考图（白气泡，顶行淡而糊、但字还认得出来）问“不应该是这种样子吗”。
- 关键纠正（2026-12-01 00:20 绽骂）：单层 backdrop-filter 是错的——只能整片模糊、边缘生硬。她贴出 .pblur 源码并讲清原理：叠 N 层，每层模糊值翻倍、线性渐变 mask 让越强的层覆盖越靠上的区域，最后加一层与背景同色的渐变（.fade）让内容淡出融入背景。她定：叠加 5 层、最大模糊 38。
- 落地（按源码原样移植）：新建 src/wanshi/ui/Pblur.vue（源码原样，只加 iOS 用的 -webkit- 前缀和 --bg: var(--paper) 让淡出色跟主题走）；App.vue 里用 `<Pblur :height="84" :max-blur="38" :layers="5" :top="-8" />`；删掉旧的单层 .blur-mask-top（App.vue 的 div 与 styles.css 的规则全清）；底部遮罩早已整个删掉。
- 高度三改（都是她亲口调的）：先按源码默认 140，顶行糊到根本看不清，她说她发的图上顶行至少还看得清楚 → 改回 84，顶行淡而软、字认得出来 → 她说效果区域再往上提一点点 → 改 76 → 她说再往上提一点、范围再扩大一点点、两边差不多 → 改成高 84、上提 8（top:-8）。现行就是这版。
- 每次改完都重构建、重新 grep JS/CSS hash、分两次推测试站、curl 每个资源 200，并用 headless Chrome 注存档截折叠态自验过（截图在 work/blur-mask-ref/：verify-pblur-84px.png、verify-pblur-76px.png、verify-pblur-84px-top-8.png）。验收标准：顶行淡而软、字还认得出来，往下平滑变清，没有硬边、没有白带子，底部干净。
- 源码去向：070 的改动目前只在工作副本 work/build-blur-mask/，还没合回 repo-main-c9bf44b、没推 second-chance main。2026-12-01 01:05 绽令“把测试版整个前端文件发我，我自己改另一个”，先给了 zip（3.8MB，245 文件）她说不要压缩包、要发网页，于是把 215 个文本源码文件推到 second-chance 新分支 blur-070（提交 158b3af6），网页链接 https://github.com/yuliyaprotas493-boop/second-chance/tree/blur-070，她直接在网页上看、改。教训：她给源码就按源码原样移植，不许只抄参数、不许自己改写；视觉活做完必须自己先截图验过再报。

### 2026-11-30 白天已完成并上站（与 070 同批，别漏）
- 产品评审（skill product-review）：总分 3.2/5，档位 Fix；逐屏图鉴 2.7、导演日志 2.7、开场 2.7、正文 3.0、选项 3.2、修行 3.3、存档 3.3、更多 3.3、设置 3.3、选题材 3.7、主壳 4.2；报告在副本 docs/product-review/2026-11-30/（7 份）。
- 评审后四件她拍板并已上线：开场动画+古琴《流水》音效删除（打开直接是首页）；世界设定不接通也不删，更多页卡片加「暂未开放」；按钮 44px（她看过 30/44/48 对比选的）；EVENT_INJECT_RELATED 统一取 12（四处注入上限只在 eventLog.ts 定义一份）。
- Emil Kowalski skills 体验升级（她发 emilkowalski/skills，令“直接改”）：13 个 skill 存 custom-skills/emil-skills/；统一时间/曲线 token、按钮按压 0.97（修了两处 :active transform:none 盖掉按压反馈的 bug）、选项改纯淡入 150ms、删 4 个导航摆动、输入框 16px 防 iOS 缩放、补 reduced-motion；没加新装饰动画，没改颜色/布局/文案/逻辑。
- 开篇避坑三处规则修复：corePrompt 第 12 条（处境四样不许挤进一句话）、第 13 条（家底四样挪出第 1 轮）、openingBook（第 1 轮结尾不许落在「等」字上）；已推上线。
- 仓库与测试站同步（2026-11-30 22:18 她连发“推上去”“推仓库”“两个测试站同步更新”）：215 个文本文件推到 second-chance main，HEAD e369679a；测试站推开局五坑版（后又被 070 的几轮覆盖，现行见上）。

### 2026-11-30 判过没用 / 搁置的方向（别再推）
- SillyTavern 世界书：她判没用（世界是边玩边编出来的，问题是 AI 别忘了自己编过什么；只有以后真做“导入一部小说的世界来玩”才用得上）。已搁置。
- 取名包 random_chinese_fantasy_names 与 Azgaar 地图生成器：她判也没用（不解决“东西得有意为之——具体效果、能干什么、代价是什么”）。已搁置。

### 待绽拍板 / 待跟进（都还开着）
- Qoder 同步 030 确认失败（2026-12-01 00:02）：两轮约 20 次尝试全撞 cn-qoder-sites OSS 客户端 30 秒硬超时（sites_upload_unavailable），dist 约 5.7MB、上传约 10KB/s；Qoder 站仍是旧版。等她定：晚点重试，还是她从国内网传。2026-12-01 13:25 绽令先同步 Qoder 到 v1.1.0，031 已成功（13:32，主 JS index-DWcU-csN.js，prepare 第 1 次即成功、0 次超时重试），030 的超时这次没复现。
- 069 Perplexity 底部栏变形复刻：已做完（副本 build-bottombar-perplexity/，主 JS index-pwj69JPo.js），绽令不合并、等她检测；没推站、没推仓库。
- [图集] gallery：查实仓库版没有、本地版有；任务文件 work/agents/codex/068-gallery-port.md 已写（按源码移植）；轮播库已定 Embla（她说“找最好用的”）；搬不搬、什么时候搬，等她拍板，别主动推。
- 070 合回与推仓库：等模糊最终定稿后，把 build-blur-mask 的改动合回 repo-main-c9bf44b，再按她指令推 second-chance 仓库（此前“推仓库”令针对的是开局五坑那批，模糊这批她还没单独令推仓库，别自作主张）。
- 小尾巴：src/wanshi/ui/theme/paper-ink.css:4 旧名 CSS 注释残留，等她发话再清；提示词合同“入宗”条与总则第 11 条口径不一，等她拍板；爽点与功法设计稿 work/planning-layer-design.md 等她审；多轮研究待她拍板的事（给不给真实案例、允不允许用真模型做小批对照、灵石开账与欠账规则、境界/好感是记录还是规则、重试做到哪、大事记给谁看）她还没回，先不测不改。

## 做具体任务
- 按绽的工作规矩：只为绽工作，接活干完，先干后报，不敷衍；简体中文直接简洁，只给结论和证据。
- 按绽的判断步骤：先看效果预期，再看速度和成本，再检验美感；未达标反思为什么，搜 GitHub 开源项目改到标，再核对风险；拿不准先搜索，需求不清不乱做；汇报先结论后过程，需求不明或技术没碰过就详说；好看要克制、优美、高效，参考高级感网页和手机最新系统；差的是直接贴 AI 生图/视频、粗糙大色块、不精致动画、硬切。
- 干完交成品，先出结果再汇报，不要写过程流水账，东西做出来再说话。
- 每轮小步执行，不贪大；浏览器不堆太多标签页。
- 技术栈以绽当前拍板为准，现在是 Vue3，换栈就整体跟着换，不私自夹带别的东西。
- 迁移类先复述清楚对象和范围再动手。
- 万世修真前端界面改动随叫随到，效果优先；本地旧版已清空，只认 Vue 版。
- 活太多时用 Codex CLI 分出去，不全部亲力亲为；交给 Codex 一律用 gpt-6.2-sol（2026-11-22 绽决定），配置和调用见 MEMORY.md 的 Codex CLI 一节。
- 派活给 Codex 必须带参考文件（2026-11-22，绽纠正；以后所有工作叫他代做都必须有，不可省）：参考演示/文档直接写进任务里，让它先读文件、跑起来、截图对照再改；视觉效果以参考文件为准，不许只靠口头描述、不许自己编参数。
- 派活有源码时必须写明“按源码移植”（2026-11-22，绽纠正）：把源码的实现原样搬过来（包括壁纸构造、FS_WALL 彩色 blob 这些关键部分），不许只抄参数、不许自己改写/适配；验收标准是与演示并排一致。
- Agent 工作区协作模式（2026-11-24，绽令）：项目工作目录下建 agents/，里面 codex/、qoder/ 各是对应 Agent 的工作区；派活写成编号文件放进工作区（001、002……按顺序），派活消息只给编号和文件地址，Agent 自己按地址取用；共享基本信息在 agents/BASIC-INFO.md（环境、Codex、QODER、部署、密钥定案），每次任务 Agent 先读它；模式已写入各 Agent 自己的记忆（Codex：~/.codex/AGENTS.md 第 17 条；Qoder：agents/qoder/AGENTS.md），以后不用再强调。
- 不验证（2026-11-22，绽明确，以后都这样）：不做验收验证，绽自己验证；改完直接上传到公网测试站，不用等批。
- 一功能一容器一实现（2026-11-22 防复发规矩，存档两套容器教训）：新功能先定唯一容器（tab 页 / 抽屉子页 / 弹层三选一），入口可以多（山门、更多页、抽屉都是指向同一页的快捷方式），内容只写一份；禁止为同一功能另起第二套 UI；确认类操作一律用应用内 ConfirmDialog，禁止原生 confirm；撤挂载的死文件要在 AGENTS.md 登记，定期清理。
- 本地先行（2026-11-22，绽的决定；20:01 改口）：以后都在本地做、本地验好；每次本地改完自动推到测试站 wanshi-playtest，不用每次问；只推构建产物到测试站，绝不上传/推送 second-chance 仓库。每次改完同时同步 Qoder 站点（2026-11-24 绽定，不用每次单独说）。
- 做完先审（2026-11-22，绽的决定）：东西做出来先由 Muse 审，审过关再停；验收由绽自己做。
- Codex 完全放行（绽的决定，以后都这样）：sandbox danger-full-access，approval never。
- GitHub 账号事务接到指令就办，包括建仓、管分支、发议题；绽自己的仓库和 two-lives 协作分开，单独推进。
- 长任务拆成可分段验收的小成果，先内容、再样式、再合成；中间跑偏马上纠正。
- 改动一律基于 main 走分支，合并由所有者决定；单文件应急版只读不改。
- 文档用 Markdown，不用 Word；需要 PDF / Word 时用 Pandoc 转。
- 每次学到新东西马上更新本 skill 和 AGENTS.md，不要攒；旧记录与新版本冲突时以新版本为准。

## Available connectors
- [GitHub](/opt/hatch/connectors/github/CONNECTOR.md) for reading repositories, files, commits, issues and pull requests.
- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.
- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.
