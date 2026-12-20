# 仓颉优化方案细节：契约与架构

> 本文是 `../2026-08-23-cangjie-skill-optimization-plan.md` 的细节文件，保存不需每轮阅读的目录树、字段与不变量。当前实现以仓库 `SKILL.md`、`schemas/`、`scripts/` 为准；本文与代码冲突时以代码和 schema 为准。

## 1. 侧车层 `.cangjie/`

设计意图：不改变用户可见产物，在每个内容包内新增侧车；缓存部分可整体 gitignore，manifest、变更和报告可选择性提交；新能力失败时可回退旧全量流程；对外发布仍是标准 Agent Skill，不把内部元数据塞进用户上下文。

侧车完整形态（各目录按所跑阶段产生，不要求每个内容包齐全）：

```text
books/<content-slug>/
├── PIPELINE_STATE.md / BOOK_OVERVIEW.md / verified.md
├── INDEX.md / GLOSSARY.md / DIGEST.md
├── <skill-slug>/{SKILL.md, references/{evidence,examples}.md,
│   evals/{trigger-train,trigger-validation,output-evals}.json, test-prompts.json}
└── .cangjie/
    ├── manifest.yaml            # 来源及版本清单
    ├── config.yaml              # 模型、解析器、阈值和策略
    ├── normalized/<source-id>/<version-id>/{document.json, document.md, assets/, quality.json}
    ├── chunks/chunks.jsonl
    ├── index/lexical.sqlite     # FTS5，MVP 默认；embeddings.* 可选
    ├── capabilities/{verified.yaml, destinations.json}
    ├── graph/dependencies.json
    ├── changes/<change-id>.json
    ├── cache/<stage>/<cache-key>/
    ├── runs/<run-id>/{run.json, stage-usage.jsonl, timings.jsonl, patch.diff, report.md}
    └── snapshots/<version>/
```

当前实际形态见根 `SKILL.md`「输出结构」：`capabilities/` 下另有 `cards/<slug>.md`（RIA 能力卡）、可选 `resources/`（显式声明的 UTF-8 脚本与 CSV/JSON/Markdown 模板，拒绝越界、符号链接及二进制）、`book/{overview,glossary}.md`；包根另有 `coverage-audit.md`、`references.md`、`needs-review.md`、`candidates/`、`rejected/`。

## 2. `SourceDocument` 最小契约

所有解析后端输出相同最小字段；正式定义在 `schemas/contracts/source-document.schema.json` 与 `chunk.schema.json`。

```json
{
  "schema_version": 1, "source_id": "src-book-main", "version_id": "sha256:...",
  "title": "资料标题", "media_type": "pdf", "language": ["zh-CN"],
  "elements": [{
    "element_id": "el-000123",
    "type": "heading|paragraph|list|table|image|formula|transcript|frame",
    "text": "...", "heading_path": ["第二章", "2.3"], "page": 42,
    "time_start_ms": null, "time_end_ms": null, "bbox": [0.1, 0.2, 0.8, 0.3],
    "asset_ref": null, "confidence": 0.97, "content_hash": "sha256:..."
  }]
}
```

不变量：`source_id` 稳定，文件改名不自动变成新来源；`version_id` 由规范化字节或确定性内容计算；每个 element 可定位回页码、时间戳、坐标或 DOM 路径；Markdown 是展示格式，JSON 是增量计算和审计的事实源；解析器版本、模型版本和参数写入 `quality.json`。块必须尊重章节/表格/列表/页面边界，保留页码、坐标、标题路径和原始元素映射。

边界原则（ADR-003）：**契约留在核心，适配器移出核心。** 外部预处理仓库依赖或复制已发布、带版本的 contracts 并接受兼容性测试；不能各自发展同名但不兼容的 `SourceDocument`。破坏性变化需要迁移期与共享 golden fixtures。

## 3. 缓存键（路线 C 分两类）

**A. 确定性缓存**（规范化、切块、哈希、索引、静态编译、格式校验，默认开启可安全复用）：

```text
deterministic_cache_key = sha256(stage_name + implementation_version
  + stage_schema_version + ordered_input_hashes + normalized_script_parameters)
```

输入块、中间 schema、脚本实现/关键参数、编译模板任一变化都必须使对应缓存失效。缓存可按保留策略垃圾回收，不能承诺永久且无限增长；写入用临时文件 + 原子 rename。

**B. Agent 生成物复用**（默认不跨宿主自动命中）：路线 C 拿不到真实 `model_provider_and_version` 与 `normalized_parameters`，不能构造安全的模型感知缓存键。只允许两种复用：同一次 run 内同一明确任务的断点续跑；或宿主/高级用户显式提供 `host_fingerprint` 后，与 `prompt_template_hash`、输入哈希一起进复用键。

```text
agent_artifact_key = sha256(stage_name + stage_schema_version
  + ordered_input_hashes + prompt_template_hash + host_fingerprint)
```

`host_fingerprint` 格式仍为 TBD（首版建议 `host_name/host_version/model_hint`，用户显式填写，不自动探测）。缺失时旧 Agent 生成物只能作待复核候选，不得静默当命中。即使 fingerprint 相同，高风险纠错、冲突覆盖、安全边界产物仍需重新验证。时间戳、run ID、输出目录不得参与 Prompt 静态前缀，也不应影响语义缓存键；保持 `extractors/*.md` 与 `methodology/*.md` 内容稳定，不注入运行时变量。

## 4. 依赖图与 Capability 生命周期

边必须带类型和证据：

```text
source_version -> contains -> element
element -> grouped_into -> chunk
chunk -> supports|contradicts|examples -> candidate
candidate -> validates_into -> capability
capability -> compiled_as|served_by -> entrypoint
entrypoint -> compared_with|depends_on|composes_with -> sibling_entrypoint
eval_case -> covers -> capability
```

块变更时只沿图向下找直接依赖候选、由其生成的 Skill、依赖/对比/组合邻居、覆盖这些能力的测试——这是 `update`/`repair` 不全量重跑的关键。当前 `impact_analysis.py` 章节级匹配偏保守（宁可多标影响，不漏标）。

能力生命周期字段：`capability_id`（如 `cap.naval.decision-heuristics`）、`revision`、`status: active|deprecated|merged|split`、`aliases`、`supersedes`、`merged_into`、`split_into`、`source_evidence`（source/version/element 定位）。文案润色、证据补充、模板变化只加 `revision`；语义实质拆分/合并才建新 ID 并保留替代关系；single 与 pack 引用同一组 ID；删除默认 `deprecated`，确认无来源、无依赖、无历史兼容需求才物理清理。重要度不得纯自评，每条附依据（INDEX 引用图入度、DIGEST 篇幅占比、任务集命中数或读者任务映射），因为它作加权能力覆盖率权重。

## 5. single 与 compact pack 产物树

single（1 个可发现入口 + 按需能力卡）：

```text
<content-slug>/
├── SKILL.md                  # 触发、总原则、路由、最常用能力
├── references/{overview.md, capability-index.md, glossary.md, patterns.md,
│   cheatsheet.md, capabilities/*.md, chapters/ch01-*.md}
├── scripts/                  # 可选确定性检索/校验
└── evals/{trigger-validation,routing-evals,output-evals}.json
```

主 `SKILL.md` 只保留：何时触发/不触发；3—7 个核心决策原则；意图→能力卡/章节一级索引；加载规则（先最小相关能力卡，证据不足再读章节，禁止默认全量加载）；输出契约、风险边界、判停条件。能力卡继续用 R/I/A1/A2/E/B，无独立 frontmatter 和发现入口。`description` 描述上位意图 + 3—6 个关键主题 + 明确排除项，不堆全部候选关键词；路由表用稳定 `capability_id`。引用保持一层（`SKILL.md -> references/evidence.md`），避免深链。

compact pack（固定混合形态）：

```text
<content-slug>-pack/
├── <content-slug>/            # 来源路由入口：书名/作者/主题查阅 + 未晋级能力
│   ├── SKILL.md
│   └── references/capabilities/   # 全部稳定能力卡，在该 Skill 根内
├── <promoted-skill-a>/{SKILL.md, references/evidence.md}
└── capability-destinations.json   # 发布审计清单，不是发现入口
```

路由入口只覆盖「基于这本书/作者/资料集回答」和未晋级能力；晋级 Skill 只覆盖不依赖书名的独立任务；两者互有正负触发样本防双触发。晋级 Skill 不得依赖跨 Skill 根目录相对路径，需要的最小执行内容从 Bundle 编译进自身目录，路由入口保留完整能力卡。

硬不变量：每个 active capability 恰好一个主要去向（`promoted_to: <atomic-skill-id>` 或 `served_by: <source-router-id>`）；允许两处含同一能力的不同编译视图，但唯一 owner 是 Capability Bundle，生成目录只读、不可反向各自编辑。编译器为每个生成文件记录发布哈希；重编译前比对，检测到本地手工修改不得静默覆盖，用户三选一：丢弃本地修改 / 回填 Bundle 再重编译 / 中止。

配置持久化示例（`.cangjie/config.yaml`）：`operation`、`output.requested/selected/decision_policy: single-first-v1/skill_budget: 8`（含 1 个路由入口）`preserve_strategy_on_update: true`、`decision_report` 路径。`update`/`repair` 默认保持原输出策略，只有显式 `--replan-output` 才重新评估，且先预览、不自动删除或覆盖已安装版本。

## 6. Registry v1/v2 与官网

Schema 分发（ADR-004）：`registry-entry.schema.json` 为 dispatcher `oneOf(v1, v2)`；`registry-entry-v1.schema.json` 冻结旧契约；`registry-entry-v2.schema.json` 供新输出。v2 字段：`schema_version: 2`、`slug`、`output_mode: single|pack|legacy-pack`（必填）、`skill_count`（兼容别名，必须等于 `entrypoint_count`）、`entrypoint_count`（可发现入口数，single 恒 1）、`capability_count`（经验证能力总数，可大于入口数）、`router_entrypoint`。

规则：v1 条目永远走 v1、语义不变、不补字段、CI 不得因 v2 上线使存量失败；读取层把 v1 规范化为 `output_mode: legacy-pack` 但不回写文件，第三方作者愿意重编时再提交 v2；新 pack 必须有 1 个 `router_entrypoint` 且所有 active capability 有去向，legacy-pack 不强求路由入口；兼容字段移除只能在未来主版本。

官网：迁移期准确显示 legacy 入口数，不能在没有 v2 `capability_count` 时把旧 Skill 总数改名为能力数；单独聚合 v2 的入口/能力数并展示统计覆盖率，绝大部分条目有真实能力计数后才迁移主叙事；详情页显示「安装后新增 N 个可发现 Skill」；`install.ts` 按 `output_mode` 分支；列表支持按 `output_mode` 筛选。CI 先按 `schema_version` 分发校验，再查 v2 不变量；另有独立 workflow 校验 `books/` 产物格式、相对引用与 destinations 完整性（已实现为 `pipeline-check.yml`）。

frontmatter 迁移：官方字段 `name`/`description` + 可选 `license`/`compatibility`/`metadata`/`allowed-tools`；仓颉自有字段（source-title、source-location、version、related-skills）放 `metadata.cangjie.*`。迁移必须可选、向后兼容、旧格式永久可读；不把新格式设为 registry 准入条件；本仓只提供迁移脚本和说明，不代替第三方作者重写。实施前先在目标客户端验证未知顶层字段是否真造成兼容问题。每个 description 含用户意图、正向情境、高价值关键词、关键排除项、与最相近 Skill 的区别；最终版本由 validation 触发率决定，不按字数。

## 7. CLI 边界

```bash
python scripts/cangjie.py doctor
python scripts/cangjie.py compile --bundle books/<slug>/.cangjie/capabilities --out <dist-dir> --output auto
python scripts/cangjie.py update --pack books/<slug> --add <new-source>
python scripts/cangjie.py repair --pack books/<slug> --case failure.yaml
python scripts/cangjie.py replan-output --pack books/<slug> --dry-run
python scripts/cangjie.py eval --help        # 分发到触发/输出评测工具
python scripts/cangjie.py benchmark --help   # 需 --token-config 与 --out
python scripts/cangjie.py rollback --pack books/<slug> --to <version>
```

实际 CLI 另有 `migrate-legacy`。统一入口只做编排和确定性操作；`compile` 输入必须是已验证 Capability Bundle，不能声称纯脚本从原始书籍完成蒸馏；`update`/`repair` 遇语义判断生成待处理任务和下一步说明，由 Agent 按 Skill 指令完成，再交回 CLI 校验与发布；核心 CLI 不伪装拥有外部预处理能力。发布链路：per-run workdir、目标包 writer lock、staging 校验、原子替换、发布前快照。脚本依赖 Python 3.10+ 与 PyYAML，缺失时先跑 `doctor`。
