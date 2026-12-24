# E 阶段第 5 路：记忆、验证与连续性（候选设计，供交叉审查）

分支：stage-e/track-5-continuity，基线 task/d3-muse-validation@7709819。
本文是研究候选，不是新制度；不改 D 阶段验收、授权、预算口径，不在 main 施工。

## 0. 依据与现状

读过的原文：AGENTS.md、docs/生成式组织研发总纲.md（尤其第四节评价单位、第七节“不让用户再次承担讲解责任”）、docs/生成式组织研发对话逐字稿-20261224.md（用户 17:46 “不希望再重复和另外一个AI聊这个东西”）。

现有可复用底座（只读研究，未修改）：

| 能力 | 现有实现 | 本路关系 |
|---|---|---|
| 单步交接给新会话 | backend/orca/organization_handoff.py（Grant 绑定 owner/project/generation/expires/依赖证据摘要，授权失效即拒） | 胶囊不替代 Grant；胶囊只投影，接手执行仍须过原授权 |
| 结果不明不重发 | backend/orca/receipt_recovery.py、durable_journal.py、D5 | 沿用：running/unknown 步骤与 sent/unknown 调用进入 needs_reconcile，绝不自动重放 |
| 交接简报格式 | docs/通用交接简报.md（八节） | 接手简报沿用八节格式 |
| 防膨胀 | scripts/data_governance.py（活跃集/归档分离、gzip、索引、dry-run 默认） | 胶囊压缩沿用同一口径 |
| 单一写者与原子写 | backend/orca/atomic_envelope.py | 胶囊写入用 flock + tmp + fsync + rename |
| 可信验证 | scripts/trusted_verifier.py（先写 FAIL、结构化结果、拒伪造输出） | 验证器沿用“先写 FAIL”“不采信 stdout 通过字样” |

缺口：现有交接面向“一个已授权步骤”，没有面向 E 阶段“生成式工作现场”（生成的工作结构、工位关系、能力清单、生成界面规格、决策、产物、调用、预算）的整体快照；也没有把跨会话接手的重复解释/重复劳动量化出来。

## 1. 工作现场连续性胶囊（Workspace Continuity Capsule）

实现：backend/stage_e/continuity/capsule.py、canonical.py。

### 1.1 原则
- **投影，不是账本。** 每个事实带来源引用与哈希（sources[]、artifacts[].sha256、environment.git）。恢复时重新对照权威来源；胶囊不产生任何新权限。
- **确定性序列化。** 键排序、无空白、UTF-8、拒绝浮点（金额用整数微单位）、拒绝超 64 位整数。同一对象在任何进程/模型宿主得到逐字节相同编码。
- **完整性。** integrity = sha256(canonical(胶囊去掉 integrity))；文件名含 seq 与 integrity；读取时要求文件本身就是规范形式。
- **哈希链交接账本。** seq 单调递增，prev 指向上一胶囊 integrity；ledger.jsonl 追加写，每行带 entry_hash。
- **不落凭据。** 封存前扫描疑似密钥形状，命中即拒绝。

### 1.2 数据模型（schema = "stage-e.continuity.capsule", schema_version = 1）

| 字段 | 含义 | 归属/来源 |
|---|---|---|
| goal_id, goal{text, intent_generation, acceptance[], boundaries[]} | 用户目标原文与意图代次 | 目标合同/意图入口 |
| decisions[]{id, text, by, at, supersedes?} | 已定决定，接手者不得重议；被取代须显式 supersedes | 用户/可信宿主 |
| plan{structure, generated_by, structure_blob?} | 第 1 路生成的工作结构，原样保存 | 第 1 路 |
| organization{seats[], relations[]} | 第 2 路工位与责任关系快照 | 第 2 路 |
| environment{git{head, branch, dirty_paths}, capabilities[]} | 代码现场与第 3 路能力清单 | git / 第 3 路 |
| presentation{spec, spec_digest, spec_blob?} | 第 4 路生成界面规格 | 第 4 路 |
| steps[]{id, title, state, depends_on[], output_blob?, output_digest?, evidence[], attempts} | 步骤状态：pending/running/done/failed/unknown/blocked | 执行记录 |
| artifacts[]{path, sha256, bytes, role, present} | 产物，封存时由程序重新哈希 | 文件系统 |
| calls[]{call_id, kind, state: sent/completed/unknown/unsent, receipt_digest?, cost_micros?} | 调用身份与回执，用于防重放 | 回执/日志 |
| authorization{boundaries[], allowed_write_roots[], forbidden_branches[], source_ref} | 授权边界投影 | D 阶段授权 |
| budget{unit, cap_micros, spent_micros, held_micros, extra_paid_api, source_ref} | 预算投影 | spend_account |
| sources[]{kind, ref, sha256} | 权威来源指纹 | 各账本 |
| open_questions[] | 只有确实需要用户决定的事项 | — |
| next_actions[] | 下一步 | — |
| producer{session, model, track} | 产出者记录，仅记录、不作授权 | — |
| seq, prev, created_at, integrity | 链与完整性 | — |

未知字段允许保留（前向兼容），但 schema_version 不认识即拒绝。

### 1.3 存储布局
root 建议为 backend/data/stage-e-continuity/<goal_id>/（backend/data/* 已被 .gitignore 忽略，真实运行数据不进公开仓）：
blobs/<sha256>（内容寻址）、capsules/<seq>-<integrity>.json、ledger.jsonl、HEAD、archive/。

## 2. 新会话恢复协议（零解释接手）

实现：backend/stage_e/continuity/resume.py。

1. verify_chain：校验规范形式、每个 integrity、文件名、seq 连续、prev 链、ledger entry_hash、HEAD 指向。任一不符 → 拒绝恢复（exit 2），不按残缺现场继续。
2. 读最新胶囊。
3. 对照权威来源：产物重新哈希（changed/missing/refused）；git HEAD/分支漂移明标；sources[] 指纹变化明标。
4. 步骤分类：done（勿重做）、ready（依赖全 done）、waiting、needs_reconcile（running/unknown）、failed、blocked。calls 中 sent/unknown → 需核对。
5. 状态：有 needs_reconcile/failed/blocked → needs_decision；否则有 ready → continue；否则 waiting；否则 complete。产物漂移时 continue 降为 needs_decision。
6. 输出八节接手简报：目标与验收、已定决定、已做带证据（勿重做）、未做与下一步、产物及状态、风险卡点与待用户决定事项、验收标准、回执要求。新会话只需读简报，不需要用户复述。
7. 差异恢复：--since-seq N 给出两胶囊间结构差异（步骤增删改、决定新增、**决定无 supersedes 丢失**、产物变化、预算增量），用于用户中途改方向时区分“已完成成果”与“确需调整部分”（总纲第七节）。

不变量：
- 零重复执行：done 步骤列入 do_not_redo。
- 零重放：结果不明项列入 do_not_replay，由接手方先核对回执。
- 零已确认成果丢失：产物哈希与决定丢失检测。
- 接手不扩大权限：简报只描述，执行仍走原授权与预算。

### 2.1 结果不明项的人工核对
实现：reconcile.py / CLI reconcile。核对者给出 not_executed（证明未产生效果 → 回到 pending，允许重新调度）或 completed（必须附存在的证据文件 → 记 done），并写明 reviewed_by 与 reason；核对作为 decision 写入胶囊链，可追溯。模块本身不判断是否已执行。

## 3. 独立验证框架

实现：backend/stage_e/continuity/verify.py。输入 JSON spec，输出结构化报告（schema stage-e.continuity.verification-report）。

| 维度 | 做法 | 防伪 |
|---|---|---|
| 结果真实性 | 验证器自己执行验收命令，看退出码；产物存在、非空、sha256；胶囊链完整 | 命令 stdout 只作诊断，不作通过依据；报告先写 FAIL 再执行 |
| 资源消耗 | 墙钟 ms、CPU ms、被验进程树峰值 RSS（/proc 采样 VmRSS 含子进程求和）、峰值进程数；对照 8GiB 目标与 spec 限额 | 明标采样可能低估瞬时峰值 |
| 授权边界 | 当前分支为 main / task/d3-muse-validation → 失败；运行前后 git status 差异中新写入路径须在 allowed_write_roots 内；不得触碰 docs/D阶段施工与验收.md、docs/D阶段工位/、docs/Muse四核8GB验收.md；仓库不可用 → 失败 | fail-closed |
| 预算 | spent+held ≤ cap；extra_paid_api=true → 失败；spent 未知 → unknown_spend，不按 0 | — |
| 效率 | 候选接手：用户解释次数 0、重复步骤 0、接手上下文 = 简报字节数；与 baseline（无胶囊接手：解释次数、重复步骤、全量历史字节）比较，输出万分比下降 | 基线须由调用方提供真实测量，不内置假设值 |

限制（如实说明）：验证器与被验代码同用户运行，不是沙箱；它防的是误报绿、陈旧报告、伪造输出，不防恶意代码。边界检查基于 git status 差异，运行中写入又还原的文件不可见。

## 4. 记忆压缩、防膨胀与单一事实来源

实现：backend/stage_e/continuity/compact.py。
- 活跃集保留创世胶囊 + 最近 keep 个；中间胶囊 gzip（mtime=0，确定性）进 archive/，index.jsonl 记 seq/integrity/原文 sha256/字节。默认 dry-run。
- 归档前先写归档并回读校验，再删除原文件。
- 链可验证：verify_chain 读取归档胶囊的 prev 并核对原文哈希，活跃+归档共同构成连续链。
- 决策不丢：归档时把被归档胶囊的 decisions 合并进 archive/decisions-ledger.json；effective_decisions 合并归档与最新胶囊并剔除被 supersedes 的决定。
- 孤儿 blob 回收：未被任何活跃或归档胶囊引用的 blob 可清理（默认 dry-run）。
- 单一事实来源：胶囊只引用权威来源（目标合同、spend_account、回执、git），不复制账本内容；来源变化以漂移形式报告，由接手方判断影响，不由胶囊覆盖权威记录。
- 与 data_governance 的关系：胶囊根位于 backend/data/ 下，可后续纳入其水位巡检；本路不改 data_governance 本体。

## 5. 与其他四路的集成契约要点

1. 目录隔离：本路只新增 backend/stage_e/continuity/ 与 docs/stage-e/track-5-continuity.md，未改任何既有文件；backend/stage_e/__init__.py 为命名空间占位，若他路也新增同名文件，集成时保留其一即可。
2. 各路写入胶囊的位置：第 1 路 → plan.structure；第 2 路 → organization；第 3 路 → environment.capabilities 与 calls；第 4 路 → presentation.spec。各路内容对本路不透明，只做规范化与哈希。
3. 步骤状态词表固定为 pending/running/done/failed/unknown/blocked；调用状态固定为 sent/completed/unknown/unsent。
4. 金额一律整数微单位（micros），禁止浮点。
5. 恢复接口：resume(root, artifacts_base, repo, source_base, since_seq) 返回 JSON（含 brief）；前端（第 4 路）可直接投影 status/steps/blockers 展示“可继续/需决定/已完成”。
6. 验证接口：verify(spec) 返回 {verdict, checks[], runs[], efficiency}，可供总负责人作为 E 阶段候选的统一验收报告。
7. CLI：python3 -m stage_e.continuity.cli {seal|resume|verify-chain|compact|prune-blobs|footprint|verify}。

## 6. 已验证与未验证

已验证（真实子进程、真实文件、真实 SIGKILL）：见最终汇报中的测试输出。
未验证：真实大模型会话的接手质量（本路测试用不同 model 标签的独立进程模拟换模型，不含模型推理）；8GB 目标机上的长期运行；与其他四路产物的实际联调。这些不能由本路单方面宣称完成。
