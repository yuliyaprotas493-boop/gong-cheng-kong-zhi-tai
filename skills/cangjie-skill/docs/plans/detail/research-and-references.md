# 仓颉优化方案细节：在线调研结论与参考资料

> 主方案的细节文件。资料于 2026-08-23 至 2026-08-24 在线核对；工具能力和 API 价格会变化，实施时锁定具体版本并重新跑基准。

## 1. Agent Skill 结构与评测

| 一手方案 | 可借鉴机制 | 对仓颉的结论 |
|---|---|---|
| Agent Skills Specification | `name`/`description` 负责发现；`SKILL.md` 触发后加载；`references/`、`scripts/` 按需读取；主文件建议少于 500 行 | 渐进式披露重构模板，详细证据移 references，核心执行/边界留 SKILL.md |
| Optimizing skill descriptions | 约 20 条真实触发 query；正负近邻样本；每条多跑 3 次；60/40 train-validation；按验证集选最佳版本 | 原每 Skill 仅 6 条单次自测不足，故升级为触发精度/召回与验证集机制 |
| Evaluating skill output quality | with-skill / without-skill / old-skill 对比；记录可获得成本与时长；机械断言优先；盲评与人工复核 | 定向优化以旧版本为基线；路线 C 只记录静态路由载荷与可观测时长，不伪造宿主未暴露 token |
| Agent Skills best practices | validate loop、plan-validate-execute、重复逻辑沉淀 scripts | 解析/去重/变更分析/校验固化脚本，不让模型每次临时写代码 |

## 2. 增量、缓存与语义分块

| 一手方案 | 可借鉴机制 | 结论 |
|---|---|---|
| LlamaIndex Ingestion Pipeline | `node + transformation` 缓存；`doc_id -> document_hash`；未变化跳过、变化 upsert；并行 | 建内容寻址阶段缓存与来源哈希，不把仓颉绑死 LlamaIndex |
| Unstructured Chunking | 基于文档元素切块；`by_title` 保留章节边界；原始元素元数据可回溯 | 块尊重章节/表格/列表/页面，保留页码/坐标/标题路径/元素映射 |
| DoclingDocument | 统一表示文本/表格/图片/层级/布局/provenance | 作跨格式中间表示参考，仓颉定义自己的最小稳定 schema 防上游绑架 |

Prompt 缓存（OpenAI/Anthropic）：相同前缀才命中，稳定指令/工具/schema 在前、变量在后；仅自建 harness（路线 A）能控制请求与验收缓存，路线 C 只保持文件内容稳定、不承诺命中。**Prompt 缓存不是持久化增量系统**，会过期、受模型/前缀/路由影响，只能作最后一层优化；核心收益来自本地去重、阶段缓存、按需检索和影响范围计算。

## 3. `book-to-skill` 复核（借鉴与不照搬）

评审快照 `3a97a71`（2026-08-19），本机运行 `494 passed, 4 skipped`；截至 2026-08-24 其 `master` 已到 `7bcfcd5`，正式版 `v1.4.0`。生成规范与性能结论链接固定快照防证据漂移，master 只补充观察工程改进。其核心产物始终一个统一 Skill：约 4,000 tokens 主 `SKILL.md` 存核心框架、章节索引和主题索引，章节/glossary/patterns/cheatsheet 按需加载。

借鉴：一个入口 + 章节/主题索引 + 按需文件作 single 导航骨架（但不只做逐章摘要，保留 RIA 步骤/边界/反例/验证证据）；`reference`/`study` 两种深度调能力卡和案例密度（深度不替代 single/pack 粒度决策，两维度独立）；大于约 50K tokens 用 grep/offset 定向读取（仅轻量路径，复杂 PDF/表格/图像仍需结构化 IR）；转换前展示页数/章节数/输入输出 token 估算（不硬编码模型价格，实际用量回读 run 账本）；cheatsheet 是决策层（决策规则/权衡矩阵/阈值/快速识别信号，不把作者判断改写成无来源常识）；内容类型和使用目的决定章节密度（不用固定字数硬凑）；输入清洗 + 生成产物二次安全扫描（清隐藏 Unicode、扫越权/注入，扫描只告警不替代人工审查和最小权限）；按宿主格式校验/失败回退/多语言章节识别（借 host lens、依赖预检、CJK 估算、解析失败不拖垮整批，不写最低公分母模板）；每次运行隔离工作目录（per-run workdir、writer lock、staging、原子发布，并处理中断标记/缓存原子性/失败恢复）。

保持判断：其 Token 报告衡量「回答单个章节问题进入上下文的 tokens」，不能证明生成质量、触发准确率或对 19 个可执行能力的覆盖率；`Update/Fold-in` 靠 Agent 读旧索引语义合并，缺内容哈希/依赖图/最小影响/版本回滚/old-new 回归；统一 Skill description 覆盖宽主题、减少兄弟抢调用，但可能与其他书籍/领域 Skill 竞争，single 仍需独立 trigger precision/recall；公开性能报告 discovery loop 是带假设模型而非真实多轮记录，不移植「24×—51×」结论，同时报告可复现实测与模型估算；上游修复并行任务共用固定工作目录串扰，证明并发与崩溃一致性是一等需求。

结论：借鉴统一入口、主题索引、章节按需加载、决策型 cheatsheet、成本预检、供应链安全；不用它替换 RIA-TV++ 验证、可执行性、边界、反例、依赖图和行为评测。

## 4. 参考链接

Agent Skills：[Specification](https://agentskills.io/specification)、[Adding skills support](https://agentskills.io/client-implementation/adding-skills-support)、[Optimizing descriptions](https://agentskills.io/skill-creation/optimizing-descriptions)、[Evaluating skills](https://agentskills.io/skill-creation/evaluating-skills)、[Best practices](https://github.com/agentskills/agentskills/blob/main/docs/skill-creation/best-practices.mdx)。

单 Skill 编译：[book-to-skill](https://github.com/virgiliojr94/book-to-skill)、[生成规范（评审快照）](https://github.com/virgiliojr94/book-to-skill/blob/3a97a7115ab3c82edf47f315b544fbcefdd8559c/SKILL.md)、[架构](https://github.com/virgiliojr94/book-to-skill/blob/3a97a7115ab3c82edf47f315b544fbcefdd8559c/docs/architecture.md)、[性能方法](https://github.com/virgiliojr94/book-to-skill/blob/3a97a7115ab3c82edf47f315b544fbcefdd8559c/docs/performance.md)、[安全扫描器](https://github.com/virgiliojr94/book-to-skill/blob/3a97a7115ab3c82edf47f315b544fbcefdd8559c/tools/scan_generated_skill.py)、[per-run workdir 修复](https://github.com/virgiliojr94/book-to-skill/commit/7bcfcd5262329f8d57a385903f18a98bc6705e4e)。

增量与内容处理：[LlamaIndex Ingestion Pipeline](https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/)、[Unstructured Chunking](https://docs.unstructured.io/open-source/core-functionality/chunking)、[Docling formats](https://docling-project.github.io/docling/usage/supported_formats/)、[DoclingDocument](https://docling-project.github.io/docling/concepts/docling_document/)、[MinerU](https://github.com/opendatalab/MinerU)。

视频音频：[Docling audio/video](https://docling-project.github.io/docling/usage/processing_audio_media/)、[WhisperX](https://github.com/m-bain/whisperX)、[PySceneDetect](https://www.scenedetect.com/docs/latest/api/detectors.html)、[Gemini video understanding](https://ai.google.dev/gemini-api/docs/video-understanding)。

Token 与缓存：[OpenAI Prompt Caching](https://developers.openai.com/api/docs/guides/prompt-caching)、[Anthropic Prompt Caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)。
