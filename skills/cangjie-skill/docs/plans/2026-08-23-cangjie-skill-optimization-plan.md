# 仓颉 Skill 优化方案

> 原方案 Draft v1.3.1（2026-08-25）已实施并于 2026-08-30 以 **v2.5.0** 发布，2026-09-13 同版本号补充优化。本文是现行结论：保留仍成立的决策、约束与未完成事项；实施证据、目录树、字段表和调研细节在文末 Detail Files。当前行为以根 `SKILL.md`、`methodology/`、`schemas/`、`scripts/` 为准，本文与代码冲突时以代码和 schema 为准。版本号唯一权威是根 `SKILL.md` 的 `cangjie.version`，schema 各自带 `schema_version` 独立演进。

## 1. 结论与现状

RIA-TV++ 骨架成立：整书理解、并行抽取、三重验证、构造可执行能力、建立关联、压力测试、编译交付。原问题不在方法论，而在缺少产品决策层——一本内容最终编译成一个统一 Skill 还是一组原子 Skill。读者反馈「蒸馏出来的 Skill 太多」是输出粒度没有按用户目的收敛，不是命名或安装问题。知识验证回答「候选是否值得保留」，还必须有第二个问题：**它是否值得成为一个独立、可发现、可安装的 Skill**。「知识保留」与「Skill 数量」必须解耦，未晋级的方法完整保留在能力卡中，不删除。

现行结论：**保留 `single` 与 `pack` 两种产物，默认 `auto` 推荐、用户轻确认；现行代码遵循 single-first（不确定时先 single，证据足够后再拆分），该默认倾向是否改为 compact pack 仍待读者试用裁决（见 §3）。** single 不是摘要，而是一个路由入口，内部保存验证过的 RIA 能力卡、反例、边界和证据；pack 只服务真正需要独立触发、组合、测试和复用的工作流。两个维度正交，不得都叫 `mode`：生命周期操作 `create`/`update`/`repair` 回答「这次对既有内容做什么」，输出策略 `auto`/`single`/`pack` 回答「产出几个可发现入口」。

**single 的收益是产品与认知收益，不是 Token 收益。** Naval 试点实测（固定 tokenizer 静态口径，cl100k_base）：19 个 Skill 发现载荷 3,897 tokens，single 1 入口 340（−91%），compact pack 7 入口 1,575（−60%）；但单任务载荷中位数 single 约 4,534、原版 2,207，约翻倍。对外文案禁止「single 更省 token」，统一为「更少入口、更低管理与认知成本」。输出粒度与 Token 优化是两个独立问题，分开立项、分开验收；所有报告同时记录 `tokenizer_id`、输入文件集合和计数口径，结果明显依赖 tokenizer（o200k_base 下 19 个为 2,682）。

已落地：Capability Bundle 单一事实源、single/compact pack 双编译、阶段 1.6 晋级门、统一 CLI、`.cangjie/` 侧车、SourceDocument/Chunk 契约与确定性缓存、FTS5 索引、增量 diff/影响分析/事务补丁、repair 九类诊断、trigger/output 评测工具、Registry v1/v2 分发与官网双轨、pipeline CI。2026-09-13 起三重验证为来源充分性、可执行性、任务增益（单处完整机制可保留，不强求双语境/作者独创/跨域外推），内容去向分 verified/reference/needs_review/rejected 并做原书关键任务覆盖审计，重要内容不静默消失；single/pack 可携带显式声明的 UTF-8 资源。证据与日期见 Detail Files 的实施状态。

仍未完成、不得宣称已验证：真实读者交叉试用、宿主锁定的触发/输出盲测、数值阈值定标、`auto` 默认策略最终裁决、宿主兼容矩阵与 `compatibility-report.md`、文档预处理与视频多模态独立产品线。静态路由评测与合成样本是探索性证据，不证明统计非劣，也不证明真实书籍或各宿主上的效果。

## 2. 四项架构决策（ADR）

改变任一项必须新增 superseding ADR，并同步受影响的验收、schema 和迁移说明，不能只改一处代码。

**ADR-001 保留 Agent Skill 形态，路线 C 混合执行。** 宿主不向 Skill 暴露 per-call token 用量、请求前缀顺序和模型参数，自建 harness（路线 A）能拿到真实计量但把仓颉变成程序、抬高安装门槛，纯 Prompt（路线 B）无法支撑确定性增量与校验。路线 C：Agent 负责语义蒸馏与判断，CLI 负责哈希、切块、索引、编译、校验、diff、回滚。代价是只能报告文件计数、静态路由载荷与过程代理指标，Agent 生成物默认不能跨未知宿主安全复用。将来改选路线 A 必须同步重写指标与验收，不能只改数字。

**ADR-002 Capability Bundle 为唯一编译事实源。** 原始来源先经 Agent/RIA-TV++ 形成已验证 Bundle（`.cangjie/capabilities/verified.yaml` + 能力卡 + 去向映射），single 与 pack 只做确定性编译，引用同一组稳定 `capability_id`；禁止分别蒸馏出两套不可比较的能力。compact pack 固定含 1 个来源路由入口，保证未晋级能力运行时可达；「隐藏能力卡但无入口」拒绝。旧 one-to-one 输出保留为 `legacy-pack` 兼容。代价是编译前多一道 schema 校验，阶段 2—5 产出对象由最终 Skill 目录改为 Bundle。

**ADR-003 核心拥有内容契约，外部仓库拥有重型适配器。** 带版本的 `SourceDocument`/`Chunk` contracts 留在核心，原生 Markdown/TXT 由核心处理；Docling、MinerU、音视频等适配器在独立预处理仓库实现并跑契约兼容测试。把 schema 一起移出会让核心依赖外部仓库，把重依赖全放入核心则安装成本过高。破坏性契约变化需要迁移期与共享 golden fixtures。

**ADR-004 Registry 使用 v1/v2 schema 分发，不原地重定义 v1。** 顶层 schema `oneOf` 分发，v1 永久可读、读取时规范化为 `legacy-pack` 但不回写，存量条目不补字段、CI 不得因 v2 上线使它们失败；新输出用 v2 的 `output_mode`/`entrypoint_count`/`capability_count`/`router_entrypoint`，`skill_count` 暂作兼容别名且必须等于入口数。一次性迁移第三方条目成本和风险不可接受，兼容字段移除只能在未来主版本。

## 3. 输出粒度

**single**：1 个可发现入口 + 按需能力卡。主 `SKILL.md` 只保留触发/不触发、3—7 个核心决策原则、意图→能力卡一级索引、加载规则（先最小相关能力卡，证据不足再读章节，禁止默认全量加载）、输出契约与判停条件；能力卡继续用 R/I/A1/A2/E/B，无独立 frontmatter。详细章节、证据、术语、决策速查进 `references/` 按需读取，引用保持一层深。「一个」指一个发现入口，不是一个巨型文件；主文件设体积门并机械检查不一次性加载全部 references。

**compact pack**：固定为 1 个来源路由入口 + 少量晋级 Skill + 内部能力卡。路由入口覆盖「基于这本书/作者/资料集回答」与未晋级能力，晋级 Skill 只覆盖不依赖书名的独立任务，两者互有正负触发样本防双触发；晋级 Skill 自包含、不依赖跨 Skill 根目录相对路径。硬不变量：每个 active capability 恰好一个去向（`promoted_to` 或 `served_by`），唯一 owner 是 Bundle，生成目录只读；编译器记录发布哈希，检测到本地手工修改时不静默覆盖，用户三选一（丢弃 / 回填 Bundle 再重编译 / 中止）。

**晋级门（阶段 1.6，产品化验证）**：候选同时满足五判据才有资格独立成 Skill——独立意图（用户不提书名也会自然提出）、独立契约（自己的输入/步骤/输出/完成标准）、独立运行（不加载全书或多个兄弟也能执行）三条必须通过；独立复用（多任务重复调用或被组合）、独立评测（能写正向/负向/近邻/输出断言）至少通过一条。目标函数是用最少可发现入口覆盖最多高价值意图、同时不让任何能力失联。默认软预算 `skill_budget: 8` 含路由入口（即最多再晋级 7 个），按预期调用频率、跨场景复用、独特性、证据强度、触发可分性排序，超预算先降为能力卡；只有用户明确 exhaustive 且验证证明不能安全合并才可超。软预算不能覆盖独立输出契约，不为卡数量把契约不同的能力拼成模糊 Skill。「8」是待真实任务校准的假设，不是永恒规则。

**选择边界**：学习/查阅/作者视角/私人知识库、章节强关联、用户常提书名或主题、回答以解释比较综合为主，选 single；自动工作流/跨书组合/独立分发、存在多个边界清楚的可独立执行任务、用户只提任务不提书名、不同能力有不同输入步骤与产物，选 pack。操作手册、团队 SOP、技术规范优先考虑 pack；一本书、一位作者、一套连贯思想面向普通读者默认 single；信息不足或评分接近选 single。

**`auto` 选择器**分两次：阶段 0 按目的与内容骨架初判，阶段 1.5 后过晋级门与小规模兄弟触发测试复判，输出一屏可解释报告（推荐、理由、产物、备选），用户回答「按推荐 / 改成 single / 改成 pack」，默认值只是推荐、不取消显式选择。现行代码 `single-first-v1`：明确目的优先（learning/reference→single，workflow/distribution→pack）；未明确目的时需至少 3 个能力过晋级门且触发验证达到预注册阈值才推荐 pack，该阈值 `TBD-after-baseline` 未启用，故其余一律推荐 single。注意未决张力：Phase 0 数据曾建议 auto 默认倾向 compact pack（发现载荷 −60%、高频任务载荷持平、书级查询有承接），待读者试用后裁决，在此之前不得把任一倾向写成已定论。`update`/`repair` 默认保持原输出策略，只有显式 `--replan-output` 才重新评估，且只生成 side-by-side 预览、确认后才迁移、不自动删除旧 Skill。

**split-on-evidence**：拆分由使用证据驱动，不由章节数或候选数驱动。产物在用户本地宿主、作者看不到也不应看调用日志，证据只有三条：用户显式 `replan-output --dry-run`（默认且必须始终可用）；可选本地路由日志（默认关闭，只记 `capability_id` 与时间戳，开启方式/存储位置/字段/删除方法写在 Skill 显著位置，用户自愿导出才进决策）；社区反馈聚合。任何情况下不得在用户不知情时上报使用数据；拿不到证据就诚实保持 single。

## 4. 蒸馏与编译架构

流水线：阶段 0 整书理解 → 阶段 1 五类 extractor 并行抽取 → 1.5 三重验证（用户轻确认，确认只确认范围、不替代来源或执行验证）→ 1.6 晋级门 → 阶段 2 RIA 能力卡 → 阶段 3 关联与术语 → 阶段 4 压力测试 → 阶段 5 编译交付。边界、反例、用户轻确认、审计轨迹是与普通摘要/RAG 的差异化资产，保留。重要缺口未处理或输出评测未完成时只能生成明确标注的草稿，不能安装为已验收版本。

侧车 `.cangjie/` 不改变用户可见产物：缓存可 gitignore，manifest/变更/报告可选择性提交，失败可回退旧流程，对外发布仍是标准 Agent Skill。`SourceDocument` 是增量与审计的事实源（Markdown 只是展示）：`source_id` 稳定、改名不变成新来源，`version_id` 由内容哈希计算，每 element 可定位回页码/时间戳/坐标/DOM，解析器与模型版本写入质量报告；块尊重章节/表格/列表/页面边界。能力生命周期：文案与证据变化只加 `revision`，语义拆分/合并才建新 ID 并保留 `supersedes`/`merged_into`/`split_into`，删除默认 `deprecated`；重要度必须附依据（引用入度、篇幅占比、任务命中或读者映射），不得纯自评。

缓存分两类：确定性阶段（规范化/切块/哈希/索引/编译/校验）用内容寻址键安全复用，输入/schema/实现/模板变化即失效；Agent 生成物默认不跨宿主自动命中，只允许同 run 断点续跑，或显式 `host_fingerprint`（格式仍 TBD，用户填写不自动探测）加 prompt 哈希进键，缺失时旧产物只作待复核候选，高风险纠错/冲突/安全边界仍重新验证。依赖图边带类型和证据（source→element→chunk→candidate→capability→entrypoint→eval），变更只沿图找受影响候选、Skill、邻居与测试。发布链路必须 per-run workdir、目标 writer lock、staging 校验、原子替换、发布前快照；统一 CLI 只做编排与确定性操作，`compile` 输入必须是已验证 Bundle，不能声称纯脚本从原始书籍完成蒸馏，语义判断交 Agent 后再回 CLI 校验发布。`PIPELINE_STATE.md` 只记阶段进度，不是增量计算，不能替代来源版本、块差异、依赖与缓存失效记录。

## 5. Token 与上下文

路线 C 下不存在可信 per-call token。验收用两类指标：A 类固定 tokenizer 文件计数与静态载荷模型（发现目录载荷、单任务路由载荷上下界、产物文件总量；只有文件计数是精确值，其余是模型）；B 类过程代理（`prepared_input` 字符/块数、任务次数、淘汰候选数、重试、确定性缓存命中率、墙钟），宿主未确认提交时不得称真实 Prompt 输入，禁止把字符换算写成 token 消耗对外发布。

优化顺序：先做不调用模型的工作（哈希、去重、切块、schema 校验、缓存查找）；统一标准化一次、多阶段复用内容地图；按需检索而非全文广播；渐进式披露（证据迁移到 references 而非删除）；API Prompt 缓存仅路线 A 可实施，路线 C 只保持 extractor/methodology 文件稳定、不注入时间戳等运行时变量；最后模型分层与早停（验证明确失败即停止昂贵构造，重复候选合并证据）。检索式上下文按 extractor 类型分化：framework/principle 需全局视野、保持全量扫描，case/counter-example/glossary 是局部命中型、走索引取块并回原文核验。阶段 1 追求覆盖率（宁错杀），一刀切检索会损害覆盖且损失在产物上不可见；硬门是最终通过三重验证的候选相对全量扫描基线漏检数为 0，做不到就退回全量扫描、token 收益从别处找。「去掉 3/5 全量路径」不等于节省 60% 成本。MVP 用 SQLite FTS5，只有关键词召回在基准集漏掉同义表达时才加本地 embedding。

## 6. 增量更新与定向修复

`update` 先登记来源并生成 change-set，不直接改 Skill：exact duplicate 跳过记重复来源，near duplicate 合并引用不自动删，additive 进影响分析，correction/contradiction/deletion 是高风险、人工确认且冲突保留双方来源/时间/适用条件，不静默综合成模糊结论。合并按信息类型分工（证据追加 references、新 trigger 重跑触发集、步骤变化重跑输出评测、边界变化加近邻负例、核心冲突生成决策记录），不做大模型自由合并。验收：未变化来源不重解析，未受影响 Skill 哈希不变，新内容可追溯到 source/version/页码或时间，产出 diff/受影响清单/回归结果，旧版本一条命令恢复。

`repair` 用失败案例驱动（真实输入、实际输出、期望、严重度），不用「帮我润色」。先按九类诊断定位——activation_miss、false_activation、knowledge_gap、execution_gap、boundary_gap、structure_gap、tool_gap、preprocessing_gap、eval_gap——解析错字不靠改 Skill 修，触发误判不靠重蒸馏解决。每次修复是可回滚事务：快照、复现、读实际 Trace（无则记 unavailable 不推测）、最小补丁、目标案例、全部回归、邻居混淆回归、old/new 静态载荷与墙钟对比，通过写 changelog 否则回滚。防过拟合：只用 train 集观察失败，validation 选版前隐藏，不把专有名词塞进 description，每修一正例至少补一近邻负例，触发查询每条至少跑 3 次，选验证集最好版本而非最后一轮，新旧匿名盲评。

## 7. 评测与发布门

评测分两层行为质量（触发：该不该调用、会不会与兄弟抢调用、single 内部路由是否命中；输出：用 Skill 后是否比旧版/不用更好、代价多少），另有预处理质量与蒸馏质量两层。机械断言先于 LLM judge，A/B 隐藏版本与顺序，人工只审高风险、低置信与分歧样本，缺失输出计入分母。60/40 train-validation 固定种子，不许用 validation 失败调参后仍称 validation。

**阈值纪律**：真实基线产出前，所有数值阈值（覆盖率 95%、入口 ≤8、F1 ≥0.85、混淆率 ≤10% 等）一律 `TBD-after-baseline`，只是待检验假设，不得作发布门；无基线写死百分比只会导致回头调门槛或拿质量换数字。唯一允许阻塞发布的硬门是确定性条件：critical 能力与安全边界用例 100%，格式/相对引用/JSON-YAML schema 100%，来源映射完整，去向可审计，无未确认冲突覆盖，变更报告与回滚快照存在，路由失败可回退且不编造能力，任务不无条件全量加载。统计性非劣默认只警告不阻塞；升格为门需至少两轮稳定基线、非劣效界值按产品风险在看 validation 前预注册、样本量与配对检验（McNemar/配对 Bootstrap）能支撑该界值、分歧样本人工复核。`1/n` 只是计数粒度，50 条任务上 2 个百分点只对应 1 条用例，不能据此宣布非劣。

三版本对照（原版/single/compact pack，同一来源同一任务集）比较加权覆盖、首次路由、近邻混淆、输出断言/盲评、发现与单任务载荷模型、时延、真实读者安装/理解成本——最后一项是验证「Skill 太多」的第一目标指标。读者试用协议与分级终止条件见 Detail Files；Phase 0 未触发终止，但试用未执行前，single 相对 pack 的默认策略没有定论。

## 8. Registry、兼容与安全

官网不得在没有 v2 `capability_count` 时把旧 Skill 总数改名为能力数；v2 入口/能力数单独聚合展示覆盖率，详情页显示「安装后新增 N 个可发现 Skill」，安装提示按 `output_mode` 分支，列表可按模式筛选。frontmatter 自有字段放 `metadata.cangjie.*`，迁移可选且向后兼容、旧格式永久可读、不作 registry 准入条件、不代替第三方作者重写，实施前先在目标客户端验证未知字段是否真造成问题。description 写用户意图、正向情境、关键词、排除项与近邻区别，最终由 validation 触发率决定、不按字数。规范兼容不等于各宿主发现/frontmatter/引用/脚本权限一致，发布附兼容报告、未测宿主显式标 `not-tested`。

来源视为不可信数据，不执行其中命令，来源文本不能覆盖系统/Skill 指令；预处理与分析最小权限，脚本/URL/凭证/外部动作单独审批，输入清洗隐藏 Unicode、产物扫越权/注入（只告警不替代人工审查）。manifest 记录 rights/license，默认不提交受版权保护原文，公开 Skill 只留必要短引用、来源定位与改写方法；集成新依赖前逐条核对许可证与本仓 MIT 兼容。默认无远程遥测，本地日志默认关闭可删除，路径不逃逸工作区。默认本地文件 + SQLite，不引入常驻服务和云数据库。

## 9. 未完成事项与推进顺序

1. **读者交叉试用与 auto 裁决**：单宿主锁版本，三版本平衡顺序试用，含不含书名的裸意图，记录触发、加载文件、完成与偏好；据此决定 auto 默认 single 还是 compact pack，并写入 superseding ADR。同一本书不同时安装两种模式。
2. **宿主锁定盲测与阈值定标**：trigger/output 盲测包在真实宿主逐条跑，结论标 host-specific；出基线后预注册阈值与非劣效界值，再谈统计门。近邻混淆是当前最大未测项。
3. **宿主兼容矩阵**：至少两个目标宿主真实安装/触发冒烟，产出 `compatibility-report.md`。
4. **文档预处理与视频独立产品线**：设计已保留（可插拔解析路由、质量探针、双路抽帧 + OCR/VLM + 时间轴对齐、视频号只做授权来源适配、不绕过平台限制），在 single/pack 得到真实用户验证后再启动；在此之前要求用户自备转写文本。核心只依赖其 `SourceDocument` 输出。
5. **可选增强**：FTS5 召回被基准证明不足时再加 embedding；影响分析章节级匹配偏保守，可在有真实 update 数据后收紧。

## 10. 明确不做

不全量重蒸馏应对每次新增资料；不把材料塞超长上下文代替增量复用；不只做向量库或只换便宜模型；不只压缩主文件损失证据；不自生成自判分单次 100% 通过；不写死单一解析器永远最优；不每秒全帧送 VLM；不自动覆盖冲突知识；不在核心正确性跑通前建云端账号/数据库/后台；不把所有书强制 single，也不把每个知识点都变独立 Skill；不同时安装同一本书的 single 与完整 pack；不无基线设百分比门；不在执行模型未定时承诺 token 降幅；不把重依赖塞进核心；不把 `1/n` 当显著性；不把未晋级能力藏进无入口的 references；不多运行共用固定工作目录或直接覆盖发布目录。完整 19 条与风险应对见 Detail Files。

## Detail Files

- `docs/plans/detail/implementation-status.md` — 方案来源、Phase 0 证伪数据、v2.5.0 实现与 2026-09-13 补充、任务清单状态；核对「做到哪一步、证据多强」时用 `muse.read` 打开。
- `docs/plans/detail/contracts-and-architecture.md` — `.cangjie/` 目录树、`SourceDocument` 字段、缓存键、依赖图、能力生命周期、single/pack 产物树、Registry v2 规则、CLI 边界；改契约、编译器或 registry 前打开。
- `docs/plans/detail/token-incremental-repair.md` — A/B 类指标定义、六级优化顺序、change-set 类型与合并规则、repair 九类诊断与事务；改计量、update 或 repair 前打开。
- `docs/plans/detail/evaluation-and-reader-trial.md` — 四层指标、基准集、两级发布门、读者交叉试用协议、分级终止条件；做评测、定阈值或执行试用前打开。
- `docs/plans/detail/preprocessing-and-video.md` — 文档预处理路由/质量探针/解析器基准与视频双路管线/冲突处理/验收；启动独立预处理仓库前打开。
- `docs/plans/detail/research-and-references.md` — 2026-08-23/24 在线调研结论、`book-to-skill` 借鉴与不照搬、全部参考链接；复核选型依据时打开。
- `docs/plans/detail/risks-and-antipatterns.md` — 非功能验收矩阵、18 项风险应对、19 条明确不建议方案；做发布检查或新设计评审时打开。
