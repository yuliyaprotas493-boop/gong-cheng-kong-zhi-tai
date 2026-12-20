# 仓颉优化方案细节：实施状态与历史证据

> 主方案的细节文件，记录方案（Draft v1.3.1，2026-08-25）落地过程的带日期证据。当前版本以根 `SKILL.md` 的 `cangjie.version` 为唯一权威；schema 各自带 `schema_version` 独立演进。

## 1. 方案来源

2026-08-23 从飞书多维表格「仓颉 Skill 优化与项目跟进」回读 5 条待评估任务：降低 Token 消耗（原 P0）、增量补充资料、既有 Skill 定向优化、通用数据预处理、视频多模态预处理。方案调整为：Token 降为 P1-工程，预处理与视频移出主线，另加读者反馈的 P0-产品问题「默认产物过度碎片化」。v1.1 的错误包括无基线写死百分比门槛、把 single 收益误定位为 token 收益、遗漏执行模型分叉与 Registry/官网联动；v1.3/v1.3.1 逐项修正后成为实施依据。

方案写作时仓库基线（2026-08-24 快照，现已过时）：流水线纯 Markdown prompt（`SKILL.md` 168 行 + methodology 8 篇 + extractors 5 篇 + templates 5 份），唯一 Python 是约 225 行 star history 生成器，无根级构建配置/CLI，CI 只覆盖 registry 与官网；registry 22 个 pack、`skill_count` 合计 300；Naval 样本 19 个 Skill（每个 119—125 行）处于 untracked，本地分支落后远端 main 且工作区脏。原定版本路线 v2.1 双输出→v2.2 增量→v2.3 可修复→v3.0 稳定，实际合并为 v2.5.0 一次发布；「每阶段能独立产生用户价值、不一口气标 v3.0」的原则保留。

## 2. Phase 0 证伪结果（2026-08-25）

基线冻结：基于 `origin/main a47a604` 建独立 worktree，只复制 Naval 包，冻结提交 `f59f64c`（74 文件），本地 tag `baseline-naval-19skill-20260825`（未推送），73 条 SHA-256 校验全过，静态校验 19 SKILL.md / 54 md 零错误。人工能力映射 `benchmarks/naval/capability-map.yaml`（19 能力：id/重要度+依据/意图/关键词/一句话规则/晋级判定）；single 原型 1 入口 + 19 能力卡；compact pack 原型 1 路由入口 + 6 晋级 Skill（`wealth-structure`、`productize-yourself`、`decision-heuristics`、`hourly-rate-time`、`reading-metaskill`、`screen-detox`），总入口 7（软预算 ≤8），其余 13 能力留路由域等 split-on-evidence。

A 类静态指标（cl100k_base，o200k 方向一致；正式编译产物见 `benchmarks/naval/metrics-v2/`）：

| 指标 | 原版 19 Skill | single | compact pack |
|---|---|---|---|
| 入口数 | 19 | 1 | 7 |
| 发现载荷 | 3,897 | 340（−91%） | 1,575（−60%） |
| 单任务载荷 median | 2,207 | 4,730（+114%，原型口径；正式编译 4,534） | 晋级命中 2,247；路由命中 4,957 |
| 语料总量 | 113,417（含审计，原型口径） | 52,599 | 68,799 |

解读：single 省入口数与常驻发现载荷（产品/认知成本），每任务载荷约翻倍（入口约 2.6k + 能力卡约 2.1k）；按「常驻每会话都付、任务载荷命中才付」模型，single 每会话命中任务 ≤1 次才有 token 净收益，token 角度 compact pack 是更好折中。对外文案禁止「single 更省 token」，统一为「更少入口、更低管理与认知成本」。

20 条任务静态路由评测（主流程自评 + 静态判定，含乐观偏差，不能用于非劣结论）：原版命中预期 14、acceptable/部分 3、无承接 1、正确判停 2；single 与 compact 均为 18 + 判停 2。原版结构性盲区是书级查询（作者/章节/术语）无已安装入口承接（INDEX/GLOSSARY/OVERVIEW 不随 Skill 安装），B/C 的 overview/glossary 路由补上。single 最大实证风险是真实触发率：19 条 description 约 3.9k token 触发面压缩到 340，不含书名关键词的裸意图在真实宿主是否激活，静态判定测不出来。近邻意图在显式路由表下判定精确度不低于 description 竞争。50 条任务集静态评测：原版 9 条 book_lookup 无可达入口，single/pack 0 条 miss，near_neighbor 8 条三版本均标待实测。

终止判定：路由、覆盖、编译可行性未触发终止；token 部分预警。方向修正建议：`auto` 默认倾向 compact pack，single 作重视认知成本/单书轻使用场景显式选项，待读者测试确认后写入 ADR-002 最终裁决——此裁决至今未做，当前代码仍 `single-first-v1`。读者交叉试用（步骤 6）待用户执行，协议见 `evaluation-and-reader-trial.md`。

## 3. 工程实现与发布（2026-08-25 实现，2026-08-30 发布 v2.5.0）

原 Phase 1—4（双输出+Registry、统一底座、增量 update、定向 repair、新评测、CI/文档/发布）已全部实现并本地验证，详见 `docs/reports/2026-08-25-v2.1-implementation-report.md`：

- 全套 schema（capability/bundle/output-decision/source-manifest/change-set/dependency-graph/eval-suite/failure-case/contracts）与 Naval Bundle 回填（19 能力、6 晋级）；
- `compile_single.py`/`compile_pack.py`/`select_output_strategy.py`、统一 CLI 9 个子命令（后加 `migrate-legacy`）、per-run workdir、写锁、staging、手改三选一、原子发布、快照回滚；
- 根 `SKILL.md` 与 methodology 阶段 2—5 改产 Capability Bundle，新增阶段 1.6 晋级门，迁移指南 `docs/migrations/2026-08-25-v2.0-to-v2.1.md`，legacy pack 继续被 registry v1 与网站兼容；
- `build_chunks.py`（SourceDocument + 结构化 chunk + 内容寻址缓存）、`build_index.py`（SQLite FTS5 中文 bigram）、提取器分型与硬覆盖门、`diff_sources.py`/`impact_analysis.py`/`apply_skill_patch.py`/`update_flow.py`；
- `repair_flow.py` 九类诊断、`run_trigger_evals.py`（固定种子切分/盲测包/判分）、`run_output_evals.py`（匿名三变体/机械断言）、`benchmark.py`（A 类 + 过程代理，强制标注估算口径）；
- Registry v1/v2 分发器与网站双轨展示，`pipeline-check.yml` 校验 books 包、Bundle schema、编译确定性。

本地验证（2026-08-25，本机 macOS）：doctor PASS；validate 零错误；Bundle schema 零错误；重复编译字节一致；手改检测与 rollback 实测；update/repair 模拟流程走通；trigger 评测合成冒烟通过；website 测试 11/11、registry 校验通过且 v1 条目零改动。已知限制：无真实 per-call token；静态路由评测是自评探索性证据；影响分析章节级匹配偏保守；FTS5 bigram 召回弱于向量检索，按零重依赖保持，必要时加可选 embedding。

发布包含通用 ZIP 与 DeepSeek Harness Bundle 及 SHA256；2026-09-04 补包做过临时 `DSH_HOME` 安装与配置识别验证。

## 4. 2026-09-13 补充优化（版本号仍 2.5.0）

- 三重验证改为来源充分性、可执行性、任务增益：单处完整机制可保留，不强求双语境、作者独创或跨领域外推；缺依据或缺关键条件仍不能入选。此条取代原方案中偏「跨域验证」的 V1 表述，工具书流程/公式/单位/字段/排障/例题须补齐，合成演练明确标记不冒充作者经历。
- 内容去向可审计：verified / reference / needs_review / rejected 分开记录，原书关键任务清单独立于旧通过项做覆盖审计，重要内容不静默消失；重要缺口未处理时交付标部分完成，用户确认只确认范围不替代来源或执行验证。
- 输出评测：缺失输出计入分母，失败/未完成非零退出，JSON 精确值与数值容差断言，变体产物隔离；阶段 4 晋级能力测触发、router 能力测可达，两类都要实际完成代表任务核对输出，不能用「会调用」替代「做得对」；格式校验不替代任务完成验证，重要缺口或输出评测未完成只能生成标注草稿。
- 资源随包：single/pack 携带显式声明 UTF-8 脚本与 CSV/JSON/Markdown 模板，拒绝越界、符号链接、二进制。
- 回归：26 项自动化回归、10 个合成分流样本、3 个输出任务示例；合成样本不宣称为真实书籍效果或宿主效果证据。补包时本机无 `dsh` 命令，未重复真实 Harness 宿主安装，注册测试不等同宿主实测。

## 5. 任务清单状态（原 Epic A—H）

A Phase 0 证伪：除读者交叉试用与 auto 最终裁决外完成。B 双输出与 Registry：完成。C 统一 IR/缓存/低 token：完成（embedding 可选未做）。D 增量 update：完成。E 定向 repair：工具完成，真实失败案例与宿主盲测证据待积累。F 文档预处理、G 视频多模态：未启动，独立仓库设计见 `preprocessing-and-video.md`。H 版本与文档：版本口径已统一（`cangjie.version` 唯一权威），迁移/回滚指南与 ADR 已固化；宿主兼容矩阵与 `compatibility-report.md` 待补。
