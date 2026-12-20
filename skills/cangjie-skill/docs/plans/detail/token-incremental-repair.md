# 仓颉优化方案细节：Token、增量更新与定向修复

> 主方案的细节文件。口径前提是路线 C（混合执行）：Agent 做语义蒸馏，脚本做确定性操作，宿主不暴露 per-call token。

## 1. Token 两类指标

**A 类：固定 tokenizer 文件计数 + 静态路由载荷模型。** 文件 token 数精确可复算；宿主实际发现与任务加载成本是模型值（宿主可能改写 frontmatter、追加系统指令、追读额外文件）。

| 指标 | 定义 | 用途 |
|---|---|---|
| 发现目录载荷 | 所有已安装 Skill 的 `name + description` 文件载荷 | 模拟宿主发现目录，不声称等于真实请求 token |
| 单任务路由载荷（下界） | 主 `SKILL.md` + 命中的最小能力卡 | 典型下界 |
| 单任务路由载荷（上界） | 主 `SKILL.md` + 能力卡 + 允许追读的章节证据 | 最坏预算，用于设体积门 |
| 产物文件总量 | 整个 pack/single 包全部可读内容 | 分发与审阅，不代表一次任务全加载 |

每条记录含 `tokenizer_id`、tokenizer 版本、文件清单或 glob、文件哈希、路由规则版本。只有文件计数可称精确值；其余写成「目录载荷模型」「路由载荷模型」。

**B 类：过程代理指标**（近似，定位瓶颈而非验收）。记录 `run_id`、`stage`、`task_id`、`prepared_input_chars`、`prepared_input_chunks`、`reused_from_cache`、`output_chars`、`duration_ms`、`retry_count`、`status`。聚合至少含每阶段准备交给 Agent 的字符/块占比、任务次数、被淘汰候选处理次数、重试与失败次数、确定性缓存命中率、路由 Trace（只出现在 Skill 使用侧评测 run，不属于蒸馏提取记录）、可观测墙钟时间。宿主未确认真正提交时只能叫 `prepared_input`，不得改称实际 Prompt 输入；禁止把 `prepared_input_chars / 1.5` 之类换算写成「Token 消耗」对外发布。路线 C 下报告不得出现可信的 `input/output/cached tokens`。

## 2. 优化顺序（六级）

1. **不调用模型**：格式识别、哈希、页码/时间戳映射、精确重复检测、标题层级恢复、章节切块、机械 schema 校验、缓存查找、路径/引用/JSON 合法性校验。
2. **一次处理多阶段复用**：统一标准化一次；每块生成一次关键词、实体、简短摘要和来源定位；阶段 0 内容地图供检索，不把 `BOOK_OVERVIEW.md` 和全文无差别塞进每个请求；视觉/OCR/ASR 结果内容寻址、解析器版本化缓存。
3. **按需检索**：仅 case/counter-example/glossary 先查内容地图（召回相关块→邻接块防断章→证据不足扩窗口→三重验证反查第二处独立证据→写 Skill 前只加载该候选、关键证据、相关反例、邻居摘要）；framework/principle 保持全量扫描。MVP 用 SQLite FTS5（当前中文 bigram 词法方案，召回弱于向量）；只有关键词召回在基准集漏掉同义表达时才加本地 embedding 混合检索。
4. **渐进式 Skill 内容**：pack 主文件只保留 description、方法骨架 I、触发 A2、执行 E、边界 B、短示例和 references 指针，长证据/案例进 `references/evidence.md`、`examples.md`；single 主文件只保留全局触发、核心原则、一级路由，执行时加载一张能力卡、必要时一份章节证据。证据不删除，只迁移出主上下文。
5. **API Prompt 缓存**（仅路线 A 自建 harness 可实施，路线 C 整体挂起）：固定 system/developer、工具、schema、extractor prompt 顺序，静态前缀在前、变量在后，稳定 cache key，监控读写不把「启用」当「命中」，短 TTL 缓存不当跨天增量存储。路线 C 唯一成立的免费做法是保持 extractor/methodology 文件内容稳定。
6. **模型分层与早停**：机械分类/关键词/格式修复优先脚本；简单摘要/标签/初筛可用便宜模型但须进同一基准；V1/V2/V3 任一明确失败后停止昂贵构造；chunk 转换缓存全命中直接跳过；候选重复合并证据不重生成完整 Skill。

验收硬门：A 类四数字随发布产出且第三方可复算；阶段 1 最终通过三重验证的候选相对全量扫描基线漏检数为 0；critical 能力与安全边界 100%；格式/引用/schema 100%。观察项（基线前不设阈值、不阻塞）：准备输入字符/块下降幅度、阶段调用次数、确定性缓存命中率、触发 precision/recall 与输出断言相对基线变化、单任务路由载荷方向（single 上升是预期内，能解释来源即可）。基线后从观察项挑 2—3 个转带阈值门，阈值与非劣效界值在查看 validation 前按产品风险预注册，基线只用于估计波动和样本量。代理量没下降先查全文重复发送、检索过宽、失败候选淘汰过晚；任何情况下不许降低输出质量完成指标。

## 3. 增量补充资料（update）

来源清单 `manifest.yaml`（schema 在 `schemas/source-manifest.schema.json`）：每来源含 `source_id`、`kind`、`title`、`author`、`uri`、`rights`、`trust`，及版本列表（`version_id` 哈希、`added_at`、`parser`、`status`）。`rights`/`license` 必须记录；默认不提交原始受版权保护材料，公开 Skill 只留必要短引用、来源定位和改写后方法。

新增资料先生成 change-set，不直接改 Skill：

| 变更 | 判断 | 默认动作 |
|---|---|---|
| exact_duplicate | 内容哈希相同 | 跳过，记录重复来源 |
| near_duplicate | 语义高度相似、事实无新增 | 合并来源引用，不生成新单元；只提合并建议不自动删 |
| additive | 新案例/证据/边界/方法 | 进入影响分析 |
| correction | 新资料明确修正旧事实/步骤 | 高风险冲突，要求人工确认 |
| contradiction | 两来源主张不兼容 | 都保留，记录来源、时间和适用条件 |
| deletion | 来源撤回或失效 | 计算受影响 Skill，不立刻物理删除历史证据 |

流程：登记新来源→标准化与质量检查→块级哈希与去重→提取增量候选→与既有候选/Skill 对齐→生成 change-set→有冲突/删除先用户确认→生成局部补丁→受影响 Skill + 邻居回归→质量门通过提交新版本与变更报告，否则回滚进 repair。

合并规则按信息类型，不做「大模型自由合并」：证据新增追加 `references/evidence.md` 不必改核心步骤；新案例追加 examples，除非暴露新边界；新 trigger 改 description/A2 并强制重跑触发训练集和验证集；步骤变化改 E 并重跑全部输出评测；边界变化改 B 并加至少 2 个 near-miss 负例；术语变化更新 GLOSSARY 和依赖 Skill；核心方法冲突不自动覆盖、生成决策记录。

验收：未变化来源不重新解析；未受影响 Skill 文件哈希不变；检测到手改生成文件时中止并给三选一；新内容可追溯到 `source_id + version_id + page/time`；exact duplicate 不产生重复候选；冲突不被静默综合成模糊结论；产出 diff、受影响节点清单和回归结果；旧版本一条命令恢复。依赖图必须把邻居 Skill 纳入回归，防局部一致全局冲突。

## 4. 定向修复（repair）

最小输入（schema 在 `schemas/failure-case.schema.json`）：`skill` + `failure_case{prompt, actual, expected, severity: critical|major|minor, attachments}`。用失败案例驱动，不接受「帮我润色一下」式无目标修改。

九类诊断（现象→主要修改点→必跑测试）：

| 类别 | 现象 | 修改点 | 测试 |
|---|---|---|---|
| activation_miss | 该触发没触发 | description、A2 | trigger 正例、验证集 |
| false_activation | 不该触发却触发 | description、B、兄弟区分 | near-miss 负例、兄弟混淆 |
| knowledge_gap | 缺事实/案例/术语 | references、I、A1 | 来源事实断言 |
| execution_gap | 会讲不会做 | E、脚本、输出契约 | output eval |
| boundary_gap | 不适用场景硬套 | B、判停条件 | edge/negative eval |
| structure_gap | 步骤顺序/前置条件错 | E、checklist | 流程断言 |
| tool_gap | 临时重复脚本/工具失败 | scripts、compatibility | 集成测试 |
| preprocessing_gap | 上游漏字/表格错/时间轴错 | parser/IR，不修 Skill 文案 | 预处理 golden set |
| eval_gap | 测试本身错误或过拟合 | eval 标签/断言 | 独立复核 |

解析错字不能靠改 Skill 修，触发误判不能靠重蒸馏一本书解决。

修复事务（可回滚）：只读快照→复现失败→读宿主实际可提供的失败输出、可选本地路由日志、相关来源和既有评测（无执行 Trace 明确记 unavailable，不推测补齐）→诊断类别和证据→最小补丁而非自由重写→跑目标失败案例→跑该 Skill 全部回归→跑相邻 Skill 混淆回归→对比 old/new 输出质量、静态路由载荷、可观测墙钟（不把静态载荷写成真实 token）→通过写 changelog，否则自动回滚。

防过拟合：只用 trigger train set 观察失败；validation 在选最终版本前隐藏；不把失败案例专有名词原样塞进 description；每修一个正例至少补一个语义近邻负例；触发查询每条至少跑 3 次；选验证集最好版本不默认最后一轮；新旧输出匿名 A/B 盲评。

验收：原失败达预期；只改诊断影响范围文件；diff 清楚；旧版关键回归全过；validation 不下降；邻居误触发率不升高；静态载荷/墙钟无无解释异常增长；快照可恢复。
