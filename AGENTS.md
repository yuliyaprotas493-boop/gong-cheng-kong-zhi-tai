# AGENTS.md — 给接手这个仓库的 AI 助手（Muse 等）

你拉取的是「工程控制台」：手机上指挥多 Agent 干活的工作台。
本文件封顶二百行（Context Compiler 第一刀，2026-12-20）：
全文守则已逐字归档 `docs/AGENTS-全文归档-20261220.md`
（sha256 88d0ff928992c3b4…，与瘦身前逐字节一致，裁决原文不丢），
并编译成结构化规则库 `docs/rules-compiled.json`（319 条）。
**不要整份读归档**：按席位+目标文件注入 ≤3KB 相关规则：
`python3 scripts/context_compiler.py inject --seat 工部 --file src/App.tsx`
根文件行数闸门：`python3 scripts/context_compiler.py check`（超二百行 exit 1）。

## 先读这五份

1. `README.md` — 这是什么、怎么跑起来
2. `功能与真通状态.md` — 什么真通、什么只是界面、什么没接通
3. `docs/Muse接入与板块对应.md` — 板块与你的能力怎么对应
4. `docs/运行制度-三省六部与BOT定制.md` — 整套运行制度
5. `更新记录.md` — 最近改了什么、怎么验证

自动进化唯一定义在运行制度第九节，本文件不复述；文件层自检跑
`npm run check:evolution`，未接通项以第九节 9.9 明标为准。
技能版在 `skills/engineering-console/SKILL.md`。

## 铁律（摘要，全文见归档「铁律」节与规则库注入）

- **真通才说真通。** 没接通、没真数据、没验过的明说明标，
  不拿编造数据、本地截图、构建通过冒充能用。
- **开箱是空状态。** 读不到真数据就显示空/未连接，不编造。
- **消息必达。** 走 outbox 五态，只有对方真确认才算送达。
- **审批说人话。** 一句话标题、干嘛、为什么要他定、选项后果，
  永远留「交给负责人定」。
- **中文名对人，编号对机器。** 界面用中文名，编号不露用户。
- **底栏恰好五个**：总览 / 沟通 / 任务 / 动态 / 更多，不另起别名；
  产品格局定版不擅自重构。入口唯一名表见归档。
- **正式人数只算制度席位**（三省六部 14 席）；集群单个 Agent 是
  小弟，用完释放归档，不进正式人数、不在活跃集累积。
- **信息不许无限积累。** 历史归档压缩、日志轮转、容量水位报警，
  见 `scripts/data_governance.py`；账本唯一真相绝不手改。
- **进化做减法。** 新规则/技能须过留出集对照+长度预算闸门
  `scripts/subtraction_gate.py`，变长不换提升一律拒。
- **L1 机器闸门先行。** L1 不绿禁止耗刑部审查 token；
  封驳沉淀为 L1 用例，见 `scripts/l1_gate.py`。

## 组织方式（摘要，全文见归档「组织方式」节）

三省六部是职能不是官：太子沟通、中书规划、门下独立封驳、
尚书派活催办查落盘管额度、六部按专长。常驻 14 席硬上限，
部门席位是单独 BOT 单聊不是群聊。每一项独立审核，施工与
审查不重叠、不同家族，封驳给改法。真集群报实数：参与人数、
每路模型、审查者；没派不说在跑，单模型不叫集群。
小弟层轻量 swarm：文件属主声明+共享板+静默 monitor+完工
销毁，见 `scripts/swarm_board.py`。

## 已代码化条款（不再靠读长文，跑程序）

| 条款 | 程序 |
|---|---|
| 派活闸门/任务书四要素 | `scripts/gate-dispatch.py` |
| 报完成闸门 | `scripts/gate-complete.py` |
| 推仓扫描 | gate-push-scan CI |
| 防膨胀/归档/僵尸 TTL/熔断 | `scripts/data_governance.py` |
| 规则注入 ≤3KB/根文件封顶 | `scripts/context_compiler.py` |
| 减法进化准入 | `scripts/subtraction_gate.py` |
| 小弟属主锁/共享板/monitor | `scripts/swarm_board.py` |
| L1 前置闸门 | `scripts/l1_gate.py` |
| 同步一致防漂移 | `scripts/sync_registry.py --check` |

## 你接手后的第一件事

读五份文档 → 跑 context_compiler inject 拿本席规则 →
核真实状态（入口真数据、席位、额度）→ 按授权推进，
整包汇报：做了什么、证据、没做完什么、用户在哪验收。

## 干活显示单链

谁在干活只有一个来源：workers 登记心跳。登记≠开工，
以第一个实际动作/落盘为开工证据。全文见归档同名节。
