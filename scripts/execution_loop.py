#!/usr/bin/env python3
"""execution_loop.py — 承诺账本 + 派发包装器 + 队列补满计划（工部 2026-12-19）

治三类翻车：说「继续/已派」背后没真派、交一批缩一批、一句话派活绕注入。
借 Hermes 运行机制（承诺落账→派发过闸→心跳对账→补满计划），不装其代码。

边界（明标，不冒充）：
  - 宿主 spawn 入口本地接不了：本程序**不真 spawn 宿主子代理**，dispatch-prepare
    双过后只输出「可 spawn」清单（含登记命令），由派活方/宿主执行；
    refill-plan 只产计划。cron 定时巡检未接（靠尚书/宿主定时调用 reconcile）。
  - 不改闸门规则：包装器依次真跑 seat-instruction.py 注入与 gate-dispatch.py
    闸门，不传任何放宽参数（如 --no-record 永不默认开）；任一不过账本标阻塞、
    exit 非 0、绝不输出可 spawn 清单。
  - 真账本是本地运行态（默认 backend/data/commitments.json，该目录已 gitignore，
    真实快照/私人账本不入公开仓）；仓库骨架只放 backend/examples/
    commitments.example.json 空示例。审批默认开：无授权来源的承诺拒绝入账，
    待批准项不进补满推荐。

账本字段（每条承诺）：id、目标、授权来源、根目标及版本、范围/保留项、预算、
验收、负责席、审查席、状态（待派/在跑/待审/封驳返工/完成/阻塞）、下一动作、
巡检时间、证据路径、创建时间、更新时间；另有补满用字段：优先级（小者先）、
依赖（账本 id 列表，全部完成才算满足）、写锁（规范化后判冲突：去 ./、绝对转
仓相对、父目录前缀、大小写不敏感；同文件/同写锁不并行推荐）、
待批准（bool）、登记id（workers-live 登记 id，字符串或列表，缺省用账本 id 对账）、
可派（包装器双过标记，绑任务书 sha256 指纹+准备席位+准备时刻，当日有效，
任务书改动即失效）、阻塞原因、任务书、曾在跑、审查回执、准备中 claim。
账本顶层 meta.daily_spawn 记当日已派数（每次转入「在跑」+1），供单日上限护栏。
入账必填非空：id/目标/授权来源/根目标及版本/范围/保留项/预算/验收/负责席/
审查席/下一动作/巡检时间（须可解析），缺项逐条点名拒绝；证据路径可后补
（账本明标证据待补，转待审前必须补齐）。
状态迁移：待派→在跑/阻塞；在跑→待审/阻塞/待派（退回重派）；待审→完成/
封驳返工/阻塞；封驳返工→待派/阻塞；阻塞→待派；完成为终态。非法迁移拒绝、
账本不变。迁移硬校验（不许绕包装器）：→在跑必须可派=True、任务书指纹未变
且准备当日有效、登记 id 在 workers-live 真在跑（心跳≤10 分钟）、kill switch
未生效、单日上限未满；→待审必须曾在跑且证据非空；→完成/封驳返工必须带
审查回执（--review-receipt）：非空文件、JSON 可解析、schema=console-receipt/v1
且 result 为非空字符串，空/坏 JSON/缺字段一律拒绝且账本不变（刑部复审条件1）；
且验结论：迁完成回执结论须明示通过（封驳/不通过回执拒绝迁完成），迁封驳返工
回执结论须明示封驳/不通过（通过回执拒绝迁封驳）；回执含 task_id/seat 时校验
与承诺 id/审查席对应，不对应即审查回执绑定不符、拒绝迁移并点名；缺失在迁移留痕明标未绑定（焊账本刑部审条件1+附带观察；判定实现见 execution_loop_receipt.py）。
阻塞没跑过不许直跳待审。
写入走文件锁 + 原子替换（学 backend/collector/workers.py）；账本损坏先备份
留证（*.corrupt-<时刻>）并大声报错拒绝运行，绝不静默覆盖。

用法：
  # 入账（无 --auth 授权来源拒绝）
  python3 scripts/execution_loop.py add --id P0-1 --goal "…" --auth "绽 2026-12-19 令" \\
      --root "工程控制台 vX" --scope "只动 scripts；不动页面" --budget "订阅内" \\
      --acceptance "selftest 全过" --owner 工部 --reviewer 刑部 \\
      --next "跑 dispatch-prepare" --patrol 2026-12-19T06:00:00+08:00 \\
      --evidence ~/workspace/frontend-20261218/… --priority 1 \\
      [--depends P0-0] [--locks scripts/a.py] [--pending-approval] [--worker-id 路id]
  python3 scripts/execution_loop.py list [--status 待派] [--json]
  python3 scripts/execution_loop.py update-status --id P0-1 --to 在跑 --worker-id 路id
  python3 scripts/execution_loop.py update-status --id P0-1 --to 完成 \\
      --review-receipt receipts/…json [--evidence …]   # 回执须结论通过才许完成、结论封驳才许封驳返工
  # 对账：说了没派/心跳过期/登记无账/状态错位/超巡检/可派失效，点名告警 exit 1
  python3 scripts/execution_loop.py reconcile [--workers backend/data/workers-live.json] [--json]
  # 派发包装器：注入→闸门双过才置待派/可派并输出清单；不过标阻塞 exit 1。
  # kill switch/单日上限同时拦 prepare 与迁在跑；已可派且任务书未变重复 prepare
  # 幂等不双清单（需重备加 --force）；席位/名册只认白名单（仓库 bots/、
  # ~/workspace/bots、backend/data/agent-roster.json），假目录拒绝。
  python3 scripts/execution_loop.py dispatch-prepare --id P0-1 --task 任务书.md \\
      --seats gongbu-1 xingbu [--seats-dir ~/workspace/bots] [--force] \\
      [--timeout-seconds 120]   # 子进程超时须 0<秒≤600，0/负数/超600 拒绝
  # 补满计划：约定在跑规模 N，只产计划不真 spawn；护栏见 refill-plan --help
  python3 scripts/execution_loop.py refill-plan --target 4 [--review-capacity 3] \\
      [--daily-spawn-limit 50] [--kill-switch backend/data/execution-loop.kill] [--json]
  python3 scripts/execution_loop.py --selftest   # 临时目录全真测，不动真账本/真登记表
  # 开路即入账（稳定收口19）：workers.py register/run 成功后自动调本入口
  # 确保账本有绑定该登记id的承诺（幂等，已有不重复建）；新建一律阻塞+
  # 明标「开路自动入账，待 prepare 双过/独审，勿重复派发」，不造在跑/完成、
  # 不冒充 prepare 双过/独审、不编造授权（授权来源明标非新增授权）。
  python3 scripts/execution_loop.py ensure-worker --worker-id 路id \\
      --name 中文名 --fn 工部 --task 任务 [--seat 1]

全局 --ledger 可配账本路径（默认 backend/data/commitments.json，环境变量
CONSOLE_COMMITMENTS 可覆）；--workers 默认 backend/data/workers-live.json
（环境变量 WORKERS_LIVE 可覆，与 workers.py 同口径）；--now ISO 时刻可覆
（巡检演练/自测用，缺省真时钟 Asia/Shanghai；覆写时一切输出明标演练时刻，
JSON 内嵌演练字段）。reconcile --heartbeat-minutes 只许 ≤10（更严可、更松
拒绝，不许洗白过期心跳）。kill switch 缺省为账本同目录 execution-loop.kill
（默认账本即 backend/data/execution-loop.kill）。家族/额度预检已程序化
（第二阶段收口）：dispatch-prepare 与 refill-plan 派发前核负责/审查不同席、
负责家族/审查家族齐全且不同、负责通道/审查通道在 quota-live.json 真读
（默认 backend/data/quota-live.json，--quota-live 可覆）中 ok 且剩余额度>0
且读数未过期（>26 小时/stale/缺失/不可解析一律额度未知）；任一不满足明标
「家族/额度预检阻塞」不放行/不推荐，查不到不编数；Codex 通道一律阻塞
（禁走 Codex）。预检另真读席位绑定真相源 backend/data/seat-bindings.json
（--seat-bindings 可覆，seat_bindings.py generate 生成）：先复算真相源
指纹（与生成端共用 seat_bindings.bindings_fingerprint，缺失/不符疑手改
即拦），再核字段一致性（verificationStatus=已核实须 bindingVerified=true
且 verifiedAt 非空可解析，否则按未核实明标不升级；family 字段须与通道
家族映射推导一致，不一致拦下点名）；负责/审查席须在真相源内解析到
具体席位（双席部门裸名按角色+入账通道唯一解析，解析不到不猜），
真相源绑定缺失/与入账通道或家族不一致/负责与审查家族冲突/真相源
缺失损坏过期（>26 小时）一律明标阻塞；逐席无真测回执的「未核实」
状态在预检 detail 逐条明标、不单独拦派，不冒充已验绑定（严格上岗
口径走 seat_bindings.py precheck）。连续失败熔断与 L1/L2 路数仍未程序化，
不冒充已具备。
退出码：0 成功/无告警；1 告警/拦截/非法迁移/护栏短缺；2 用法或账本损坏。

焊账本（2026-12-19 工部施工，绽授权）：
  - 唯一真相+CAS：commitments.json 为唯一真相，meta.version 每写 +1、
    meta.fingerprint=sha256(规范化 version+commitments+daily_spawn)；
    载入指纹不符=账本被绕机制改动，备份留证拒绝运行；非空账本（commitments
    非空或 version>0）fingerprint 缺失/为空同样拒绝+备份（删指纹不能绕过手改
    检出静默重焊，焊账本刑部审条件2），真旧账本采纳走 adopt-legacy 显式命令
    （必填理由、审计留痕，已焊/指纹不符账本拒绝采纳不洗白）；mutate 持 flock
    原子写，--expect-version/--expect-fingerprint 不符拒绝覆盖（CAS）。
    relay-status/relay-state 等投影与账本不一致由 reconcile 点名报警。
  - 独占领取：claim 原子领取（仅待派、非暂停、非待批准、非未知）带租约
    （60–3600 秒）+凭据 token（账本只存 sha256）；heartbeat 凭 token 续租；
    release 凭 token 释放；租约过期才可被回收重领（留痕回收次数），
    未过期重复触发只能对账、拒绝双派。prepare/迁在跑有活跃领取时须凭 token。
  - 未知不重派：状态「未知」（发送结果未知等）；未知禁止 claim/prepare/
    refill/relay 派发，update-status 不许迁出未知，只能 adjudicate 对账
    裁定（必填裁定理由+证据文件，迁完成另须独立审查回执且结论通过）迁移。
    adjudicate 亦用于历史已完成条目按证据+审查回执正式关闭（留痕）。
  - 父任务以独立审通过晋升：迁完成无合格审查回执一律拒绝（见上）。
  - 暂停项目不领取：is_paused 为唯一实现（relay 复用），结构化标识+
    全文本字段/键名规范化匹配（_norm_text 单一规范化：全角转半角/
    空格/繁体/变体同拦），claim/prepare/refill/迁在跑全拦；暂停条目
    update-status 全迁拦，唯一关闭出口是 adjudicate 限迁阻塞/完成+
    理由+证据+通过回执（刑部审继续开发条件2 方案ii 定版），解除
    暂停本身只许绽令改条目。
  - Rust claim 单判定（2026-12-19 补位批B，全量矩阵 57604 例零不一
    致后由双判定切换）：claim 锁内调 console-core claim-check --stdin
    （env CONSOLE_CORE_BIN 覆二进制，超时 5s），Python 只提取事实
    （状态/待批准/全部字符串键值对/既有领取哈希与租约到期微秒/
    holder/now 微秒/lease）+ 参数校验（holder/租约范围），判定
    （暂停/未知/非待派/待批准/活跃租约/过期回收）唯一来源 Rust，
    真 token 不传子进程只传 sha256，拒绝账本不变；二进制缺失/超时/
    输出畸形/事实提取异常 fail-closed 拒绝并明标回滚法，不回落造绿；
    CLAIM_RUST_CHECK=0 回滚纯 Python 原判定，返回值/留痕明标
    rustCheck=disabled、engine=python、degraded=true 降级非等价，
    限时应急恢复后切回。生产落盘仍 Python mutate_ledger 唯一写者，
    不双写。claim-decide 子命令禁挂生产（需传真 token 给子进程）。
  - Rust 状态迁移单判定（2026-12-19 补位续批B，全量矩阵零不一致
    后由双判定切换）：update-status/adjudicate 锁内写账本前调
    console-core transition-check --stdin（env CONSOLE_CORE_BIN 覆
    二进制，超时 5s，只送入口/起止状态/全部字符串键值对/回执结论
    串，不送 token 与路径），Python 只提取事实，判定（合法迁移表、
    未知只许 adjudicate 出口、完成须回执无条件通过（未通过/有条件
    通过/封驳不算，条件1）/封驳须回执封驳（未封驳不算）、暂停全拦
    +关闭出口、终态不可迁）唯一来源 Rust；任一拒绝账本不变；其余
    护栏（迁在跑登记/指纹、待审证据、回执形态与绑定）仍 Python。
    二进制缺失/超时/输出畸形/事实提取异常 fail-closed 拒绝并明标
    回滚法，不回落造绿；TRANSITION_RUST_CHECK=0 回滚纯 Python 原
    判定，返回值/留痕明标 rustCheck=disabled、engine=python、
    degraded=true 降级非等价，限时应急恢复后切回。
  - Rust prepare/refill 单判定（补位续批B，同上切换）：dispatch-
    prepare 锁外预检+锁内 claim 复检、refill-plan 全池计划，判定
    （可派状态/暂停/领取活跃与过期（微秒）/待批准/kill+单日上限/
    家族额度预检含绑定一致性与阻塞文案/幂等/准备中 claim 新鲜度；
    refill gap/want/池排序/逐项跳过顺序与写锁/审查/名额占用演化
    含跳过 detail）调 console-core prepare-check/refill-check
    --stdin（超时 5s，真 token 不传只传 sha256），Python 只提取
    事实（文件读取/绑定指纹复算/时间解析/任务书指纹等同性/写锁
    路径规范化/席位名册白名单/注入闸门子进程/写账本唯一写者）。
    非法状态收紧拒绝（只认待派/阻塞/封驳返工），锁内补 claim
    过期复检。二进制缺失/超时/畸形/事实提取异常 fail-closed
    （prepare 拒绝账本不变、refill 不推荐明标），不回落造绿；
    PREPARE_RUST_CHECK=0/REFILL_RUST_CHECK=0 回滚纯 Python 原
    判定，输出明标 disabled/engine=python/degraded，降级非等价
    限时应急。回执结论暂缓/延期/待定类只阻通过、不算封驳。
用法追加：
  python3 scripts/execution_loop.py claim --id P0-1 --holder 工部路 [--lease-seconds 900]
  python3 scripts/execution_loop.py heartbeat --id P0-1 --claim-token <token>
  python3 scripts/execution_loop.py release --id P0-1 --claim-token <token>
  python3 scripts/execution_loop.py adjudicate --id P0-1 --to 待派|待审|阻塞|完成 \
      --reason "对账裁定依据" --evidence 证据文件 [--review-receipt 回执] [--next …]
  python3 scripts/execution_loop.py remove-test --id WELD-TEST-… --reason "五例清理"
  python3 scripts/execution_loop.py adopt-legacy --reason "采纳无指纹旧账本依据"  # 显式采纳+审计留痕
  # 原地更新（稳定收口13）：阻塞条目更新下一动作/巡检/阻塞原因/负责
  # 审查席及家族通道，不迁待派、不手改账本。--reason 必填非空、至少
  # 一个字段、无实际变化拒绝；完成/未知/暂停拒绝（未知只许 adjudicate，
  # 更新后变暂停亦拒绝）；--block-reason 仅阻塞可改、--patrol 须可解析；
  # 改负责席仅待派/阻塞+非曾在跑+无活跃 claim 且同批给家族+通道，
  # 改审查席仅待派/阻塞/在跑/封驳返工且同批给家族+通道，家族/通道
  # 单独变更视同改席同受限制；更新后负责≠审查席、家族齐全且不同、
  # 通道禁 codex；席位/家族/通道变更清可派/准备绑定须重跑
  # dispatch-prepare；留痕 action=update-fields 含理由+旧→新，
  # --expect-version/--expect-fingerprint CAS 冲突拒绝，拒绝账本不变。
  python3 scripts/execution_loop.py update-fields --id P0-1 \\
      --reason "阻塞条件变化" --next "等额度重置后重跑 prepare" \\
      --patrol 2026-12-20T12:00:00+08:00 --block-reason "GLM 周额度 0%" \\
      [--owner 兵部 --owner-family DeepSeek --owner-channel deepseek] \\
      [--reviewer 门下 --reviewer-family GLM --reviewer-channel glm] \\
      [--expect-version N] [--expect-fingerprint <sha256>]
监督入账本（2026-12-19 指南落地4，指南 v3 §4.3）：批次是账本顶层
  batches[] 同一记录（不另建心跳记录/队列），字段 batch_id/成员承诺ids/
  监督真id/首次检查期限/失联接替人/升级条件/心跳时间戳/逐路核验记录/
  处置记录/状态（进行中/已收口/监督中断）/登记时刻；指纹纳入 batches
  防手改，旧账本无 batches 键按旧口径验指纹兼容载入、首次机制写入
  迁移补 batches=[] 并按新口径重焊，删 batches 后指纹不符载入拒绝
  （删批次不能洗白）。命令 batch-register（成员须账本已有、监督/接替
  真 id 不得等于成员登记id/承诺id/负责席/审查席兼任拒绝、暂停/未知/
  完成成员拒绝明标）/supervisor-heartbeat（监督真 id 须与批次现任
  一致，冒名/已收口拒绝，追加逐路核验/处置）/supervisor-handover
  （接替人须等于登记失联接替人，例外须 --override-successor
  --override-reason 显式+理由入处置记录，下一接替人不得等于旧/现任
  监督；先对账声明必填、旧监督处置留痕、状态置监督中断明标，现任
  换接替人后以 supervisor-heartbeat 恢复进行中）/batch-close（逐路
  核验与处置均非空、状态进行中、接替后有接手新核验才收口，监督
  中断拒绝收口防洗白）；全部 mutate_ledger+CAS 可选、拒绝账本
  不变。reconcile 与 succession_probe 共用 batch_supervisor_alerts
  覆盖监督心跳：进行中/监督中断批次心跳过期（>10 分钟同口径）、首次
  检查期限已过且无逐路核验（与心跳新鲜度解耦，只处置新鲜心跳压
  不住，有心跳文案点名有心跳无核验）、监督真 id 无 workers 登记/登记过期/已
  finished、成员承诺不存在逐批点名报警，已收口不报；心跳新鲜不证
  进展，只证监督在岗核验（假进展口径不破）。
批次全路径（2026-12-19 指南落地8，刑部有条件通过三条件返工完成、待另一实例复核）：batch-register 增
  --shangshu/--taizi 尚书/太子真 id 字段（旧 CLI 不传兼容、记录明标
  未登记且 reconcile/探针报「批次三方未登记」，传则须同给且尚书/
  监督/太子/接替人两两互异、尚书/太子不得兼任成员施工/审查，拒绝
  账本不变；旧批次无此字段照常心跳/接替/收口/报警不判损坏，接替人/
  下一接替人不得等于尚书/太子防接替后三方塌陷）。supervisor-heartbeat
  逐路核验须覆盖全部成员（成员 id 边界精确匹配，子串不算覆盖；
  --checked-members 结构化声明可补）或明标未覆盖成员（--check 写
  「未覆盖：ids」或 --uncovered-members 与实际未覆盖一致），未明标
  拒绝账本不变，核验记录落覆盖成员/未覆盖成员；batch-close 要求
  最近一条核验覆盖全成员（旧记录无覆盖字段按 detail 同口径复算，
  部分覆盖明标不许收口，须补全覆盖核验）。batch_supervisor_alerts
  增核验新鲜度：已有核验且最近核验时刻距今 >10 分钟报「监督核验
  过期」（只处置新鲜心跳压不住；无核验归首次逾期不重复，核验时刻
  不可解析报「监督核验时刻不可解析」，恰 10 分钟不报，已收口不报），
  reconcile 与探针共用同一判定。返工三条件：①显式未覆盖集（未覆盖
  段点名∪<id>未覆盖/未核/没核/未检查/没检查紧贴形）与提及/checked
  相交 heartbeat 矛盾拒绝账本不变，否定形不算覆盖，旧记录复算以
  未覆盖为准拒收口；②三方同人/兼任报警对已登记每一方恒查、接替人
  纳入（占位除外），半登记借 handover 补齐空缺（已登记值须全等、
  改人拒绝）；③未来核验时刻超 60 秒容差报「监督核验时刻在未来」
  且不参与过期判定（剔除后其余按原口径），恰容差不误报。
  python3 scripts/execution_loop.py batch-register --batch-id B1 --members P0-1,P0-2 --supervisor sup-真id --first-check 2026-12-19T23:00:00+08:00 --successor sup2-真id --escalation "心跳过期10分钟升级尚书接替" --shangshu shang-真id --taizi taizi-真id
  python3 scripts/execution_loop.py supervisor-heartbeat --batch-id B1 --supervisor sup-真id --check "P0-1已开工落盘;P0-2未开工" --action "催办P0-2"
  python3 scripts/execution_loop.py supervisor-handover --batch-id B1 --successor sup2-真id --reconcile "已对账:原批次保留逐路核完" --reason "原监督失联"
  python3 scripts/execution_loop.py batch-close --batch-id B1 --supervisor sup2-真id --note "证据收齐送独审"
批次事前硬拦（2026-12-19 指南落地11，刑部 conditional 两条件返工
  待复核）：claim、dispatch-prepare（含锁外/锁内幂等返回前、锁内
  claim 复检、收尾放行复检）、update-status 迁在跑三入口，成员承诺
  必须属于一个状态=进行中且监督真id非空的已登记批次，否则拒绝，
  错误点名承诺id+须先 batch-register 登记监督席；「账本不变」限
  claim/prepare 预检与锁内复检/迁在跑三入口，prepare 收尾复检拒
  放行时清准备 claim/可派置否落账（文案明标清理落账，非账本不变）。
  监督中断同拦（现任监督缺位、接替未恢复不算有人盯）：点名先
  supervisor-handover 接替+接替人 supervisor-heartbeat 恢复进行中；
  已收口同拦（封驳返工重走须以新 batch_id 重新 batch-register 登记
  新批次监督席，已收口批次不重开）。存量在跑/待审迁待审/完成/封驳返工/
  阻塞不追溯拦（硬拦只卡新派发入口，不卡收尾）。refill-plan 与
  reserve_assessment（探针/交卷 queue 共用）不推荐未入进行中批次者：
  移入 skipped 点名未入批不可派、不计可派储备。selftest 既有夹具大量
  未登记批次：仅 _selftest() 进程内显式置 execution_loop_batch_gate
  ._BATCH_GATE_SELFTEST_BYPASS（外审修复27 批次门专项接线）
  绕过（无 CLI 参数、无环境变量、生产命令无入口置位，进程结束即消；
  同进程 import 后手动置位属代码执行者自担、非生产命令滥用面），
  指南11专例在自测内关回开关真测硬拦。生产默认硬拦。
送达/干预登记（2026-12-20 指南落地16建入口、17收紧送达，待刑部
  审）：record-delivery / record-intervention 两命令走
  mutate_ledger+CAS（--expect-version/--expect-fingerprint），补
  指南 §0.1 指标写入侧字段入口，不回填假历史、不手改账本。
  record-delivery --id --at ISO --channel 渠道
  (--evidence 证据|--reason 理由) [--by 登记席]：仅状态=完成可记
  （未知/未完成/暂停拒绝），写「送达时间」+「送达记录」
  [{at,channel,evidence,reason?,recorded_by?}] 两处一致+迁移留痕
  action=record-delivery；at 可解析（无时区按 +08）且不晚于
  now+60 秒容差（容差内未来明标入记录/留痕、超容差拒绝），审查
  回执 at 可读时送达须 ≥回执 at（不可读明标未核）；同值
  （at+channel+evidence+reason）幂等成功账本不变，异值冲突拒绝
  不追加第二条，既有送达字段单侧/不一致/畸形拒绝洗白补齐。
  record-intervention --id --kind
  催办|纠错|改派|补信息|其他 --by 登记席 --note 说明 [--at ISO
  缺省 now]：追加「干预记录」{at,kind,by,note} 并同步「干预次数」
  =len（恒一致，guide_metrics 矛盾判畸形）；kind 白名单外、note/by
  空、at 未来超容差拒绝；既有干预次数与记录矛盾/有次数无记录拒绝
  先对账不静默改写；alias interventions 在场（非 None/空列表）
  拒绝登记先对账不静默遮蔽历史，既有干预记录条目形状（at 可解析/
  kind 白名单/by·note 非空字符串）畸形拒绝不计数（16返工）。指南落地18：
  record-intervention 同值（at归一+08到秒/kind/by/note strip全等）
  默认幂等成功不追加不涨版明标，合法同值真干预 --force-new 显式
  追加（带 force 重试会再追加）；--at 时区口径写读统一 naive 按
  +08、纯日期午夜+08（guide_metrics 读侧同步，存量写侧恒带偏移
  不受影响）。record-intervention 状态不限、record-delivery
  仅完成（完成终态补送达是主用例，与 update-fields 终态拒绝的
  关键区别，故独立命令不扩 update-fields），两命令暂停项目拒绝
  （暂停不推进、解除只许绽令改条目；登记文本引入
  暂停关键词同样拒绝，is_paused 前后双查同 update-fields 口径）；
  既有送达/干预字段畸形拒绝不覆盖，迁移留痕 action=
  record-delivery/record-intervention，CAS 冲突/坏账本拒绝账本不变。
"""
# 注意：上方 docstring 与 execution_loop_selftest.py 的 docstring 逐字
# 相同（外审修复29：main 的 print(__doc__) 靠此保 --help 等价），
# 两处须同步修改。
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from seat_bindings import PROVIDER_FAMILY, bindings_fingerprint  # noqa: E402
from seat_payload import SEAT_SKILLS  # noqa: E402  自测技能夹具与注入同表
from supervisor_liveness import assess_member as _liveness_assess  # noqa: E402
from execution_loop_helpers import (  # noqa: E402,F401 外审修复7 re-export
    DAILY_SPAWN_HARD_CAP, PAUSED_ID_FIELDS, PAUSED_KEYWORDS,
    PAUSED_PROJECT_IDS, ROSTER_WHITELIST, SEATS_WHITELIST, _all_strings,
    _check_claim_token, _norm_text, _resolved, _token_hash, _trace, _tz,
    claim_active, claim_expired, claim_of, default_kill_switch, file_sha256,
    fmt_time, guard_block_reason, is_paused, lock_key, locks_conflict,
    normalize_lock, now_dt, parse_time, roster_allowed, seats_dir_allowed,
)
from execution_loop_coverage import (  # noqa: E402,F401 外审修复9 re-export
    _NEG_COVER_FORMS, _check_coverage, _explicit_uncovered, _id_mentioned,
    _mention_covered, _record_coverage, _uncovered_marked,
)
from execution_loop_receipt import (  # noqa: E402,F401 外审修复10 re-export
    _SEAT_ALIASES, _VERDICT_NEGATED_REJECT, _VERDICT_PASS_BLOCKERS,
    _VERDICT_REJECT_KEYWORDS, _receipt_binding, _receipt_passes,
    _receipt_path, _receipt_rejects, _receipt_verdict_blob,
    _validate_review_receipt, _verdict_has_pass_word, _verdict_norm,
    _verdict_passes, _verdict_rejects,
)
from execution_loop_reserve_scan import (  # noqa: E402,F401 外审修复11 re-export
    _norm_family,
    _PROVIDER_ALIASES,
    _norm_provider,
    _FAMILY_KEY_ALIASES,
    _family_key,
    _EXT_STRONG_ROOT,
    _EXT_WINDOW,
    _EXT_SUFFIX,
    _EXT_RESULT,
    _EXT_INSERT,
    _EXTERNAL_PATTERNS,
    _EXT_CLAUSE_SEPS,
    _EXT_NEGATIONS,
    _NEGATION_STATE_WORDS,
    _NEGATION_SEMANTIC_RE,
    _strip_declaration_spans,
    _negation_semantic_after,
    _VENDOR_FAMILY_GROUPS,
    _SHELL_CHANNELS_UNVERIFIED,
    _vendor_family_group,
    _NON_GLM_SUBTASK_TYPES,
    _RESERVE_SCAN_FIELDS,
    _reserve_normalize,
    _reserve_scan_text,
    _external_action_hit,
    _SAFE_SUBTASK_PATTERNS,
    _EXTERNAL_DOMAIN_WORDS,
    _EXTERNAL_DOMAIN_RE,
    _FORBIDDEN_MENTION_RE,
    _forbidden_mention_spans,
    _semantic_tail_hit,
    _DECLARATION_OBJECTS,
    _INDEPENDENT_DECLARATION_RE,
    _DECLARATION_VETO_MORPHEMES,
    _DECLARATION_QUALIFIER_WORDS,
    _clause_bounds,
    _adjacent_clause_texts,
    _qualifier_hit,
    _qualifier_around,
    _valid_declaration_spans,
    _DEPENDENCY_MARKERS,
    _DOMAIN_NEGATION_RE,
    _domain_mention_negated,
    _CANONICAL_TEMPLATE_RE,
    _canonical_template_type,
    _COMPACT_STRIP_RE,
    _reserve_compact_text,
    _compact_word,
    _COMPACT_QUALIFIER_WORDS,
    _COMPACT_DEPENDENCY_MARKERS,
    _COMPACT_NEGATION_SEMANTIC_RE,
    _compact_scan_reason,
    _splittable_whitelist,
    _suggested_subtask_types,
)
from execution_loop_claim_decide import (  # noqa: E402,F401 外审修复12 re-export
    CLAIM_RUST_TIMEOUT_SEC, _claim_params_reject, _claim_reject_reason,
    _epoch_us, _rust_claim_check, _string_pairs,
)
from execution_loop_transition import (  # noqa: E402,F401 外审修复13 re-export
    STATUSES, TRANSITIONS, TRANSITION_RUST_TIMEOUT_SEC,
    _receipt_verdict_or_none, _rust_transition_check,
    _transition_check_note, _transition_paused,
    _transition_reject_reason, _transition_single_check,
)
from execution_loop_quota import (  # noqa: E402,F401 外审修复14 re-export
    DEFAULT_QUOTA_LIVE, QUOTA_MAX_AGE_SEC, _BINDING_SEAT_ALIASES,
    _age_fact, _bindings_facts, _family_quota_decide, _precheck_item_facts,
    _quota_facts, _quota_remain, _raw_str_or_none, _sanitize_json_numbers,
    _sanitize_provider_entry, _seat_binding_decide, family_quota_precheck,
    worker_ids_of,
)
from execution_loop_prepare_facts import (  # noqa: E402,F401 外审修复15 re-export
    CLAIM_STALE_SEC, DEFAULT_SEAT_BINDINGS, _claim_facts, _claim_of,
    _guard_decide, _guard_facts, _idempotent_facts, _prepare_claim_facts,
    _prepare_decide, _prepare_facts, _prepare_item_facts,
    _shared_precheck_facts, _strip_private_facts,
)
from execution_loop_refill_facts import (  # noqa: E402,F401 外审修复16 re-export
    _QUOTA_BLOCK_CODES, _dispatchable_from_refill, _refill_decide,
    _refill_facts, _refill_item_facts, _refill_skip_detail,
    _refill_skip_reason,
)
from execution_loop_workers import (  # noqa: E402,F401 外审修复17 re-export
    HEARTBEAT_TTL_SEC, ledger_running_worker_ids, load_workers,
    unledgered_running_warning, worker_state,
)
from execution_loop_rust_core import (  # noqa: E402,F401 外审修复18 re-export
    PREPARE_RUST_TIMEOUT_SEC, REFILL_RUST_TIMEOUT_SEC, _guard_message,
    _prepare_check_note, _prepare_single, _rust_core_call,
    _rust_prepare_check, _rust_prepare_check_coded, _rust_refill_check,
)
from execution_loop_record_guard import (  # noqa: E402,F401 外审修复19 re-export
    INTERVENTION_KINDS, RECORD_FUTURE_TOLERANCE_SEC,
    _delivery_receipt_at, _record_at_or_refuse,
    _record_candidate_paused_refuse, _record_item_or_refuse, find_item,
)
from execution_loop_printing import (  # noqa: E402,F401 外审修复20 re-export
    print_reconcile, print_refill,
)
from execution_loop_reserve_candidates import (  # noqa: E402,F401 外审修复21 re-export
    non_glm_reserve_candidates,
)
from execution_loop_supervisor_alerts import (  # noqa: E402,F401 外审修复22 re-export
    BATCH_STATUSES, CHECK_FUTURE_TOLERANCE_SEC, _batch_member_conflicts,
    _batches_of, batch_supervisor_alerts, find_batch,
)
from execution_loop_pure_facts import (  # noqa: E402,F401 外审修复23 re-export
    AUTO_LEDGER_MARK, DEFAULT_SKILLS_DIR, LEARNING_SCAN_TIMEOUT_SEC,
    LedgerCorrupt, REQUIRED_FIELDS, REQUIRED_NONEMPTY, _FN_OWNER,
    _good_task, _learning_scan_disabled, _ledger_fingerprint,
    _owner_for_fn, _skills_dir_allowed, empty_ledger,
)
from execution_loop_ledger_read import (  # noqa: E402,F401 外审修复24 re-export
    _load_ledger, read_ledger,
)
from execution_loop_reconcile import (  # noqa: E402,F401 外审修复25 re-export
    FINISHED_UNLEDGERED_WINDOW_SEC, reconcile,
)
from execution_loop_completion_hooks import (  # noqa: E402,F401 外审修复26 re-export
    _append_jsonl, _learning_auto_scan, retire_relay_packets,
)
import execution_loop_batch_gate as _batch_gate_module  # noqa: E402 外审修复27 批次门开关唯一持有者，_selftest 经模块属性重绑
from execution_loop_batch_gate import (  # noqa: E402,F401 外审修复27 re-export
    _apply_batch_gate_to_plan, _batch_gate_reason, refill_plan,
    reserve_assessment,
)
import execution_loop_ledger_write as _ledger_write_module  # noqa: E402 外审修复28 账本写簇持有者，_selftest 竞态打桩经模块属性
from execution_loop_ledger_write import (  # noqa: E402,F401 外审修复28 re-export
    DEFAULT_KILL, DEFAULT_LEDGER, DEFAULT_WORKERS, LedgerNoOp,
    PREPARE_TIMEOUT_SEC, _PrepareIdempotent, _PrepareRefuse,
    _finalize_prepare, add_item, adjudicate, adopt_legacy_ledger,
    batch_close, batch_register, claim_item, dispatch_prepare,
    ensure_worker_commitment, heartbeat_claim, mutate_ledger,
    record_delivery, record_intervention, release_claim,
    remove_test_item, supervisor_handover, supervisor_heartbeat,
    update_fields, update_status,
)
from execution_loop_selftest import (  # noqa: E402,F401 外审修复29 re-export
    _fake_seat, _selftest, main,
)
# 监督存活判定唯一实现（supervisor_liveness，只认实际动作不认心跳/自报）
# 真相源指纹/家族映射与生成端共用同一实现，防消费端复算口径漂移
# DEFAULT_LEDGER 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。
# DEFAULT_QUOTA_LIVE 已抽至 execution_loop_quota.py（外审修复14），上方 import re-export 同一对象。
# DEFAULT_SEAT_BINDINGS 已抽至 execution_loop_prepare_facts.py（外审修复15），上方 import re-export 同一对象。
# DEFAULT_SKILLS_DIR/_skills_dir_allowed 已抽至 execution_loop_pure_facts.py
# （外审修复23 第十六刀，逐字搬移）；上方 import re-export 同一对象。


# QUOTA_MAX_AGE_SEC 已抽至 execution_loop_quota.py（外审修复14），上方 import re-export 同一对象。
# HEARTBEAT_TTL_SEC 已抽至 execution_loop_workers.py（外审修复17），上方 import re-export 同一对象。
# CHECK_FUTURE_TOLERANCE_SEC 已抽至 execution_loop_supervisor_alerts.py
# （外审修复22），上方 import re-export 同一对象。
# FINISHED_UNLEDGERED_WINDOW_SEC 已抽至 execution_loop_reconcile.py
# （外审修复25 第十八刀，逐字搬移）；上方 import re-export 同一对象。

# STATUSES/TRANSITIONS 已抽至 execution_loop_transition.py
# （外审修复13 第六刀，逐字搬移）；上方 import re-export 同一对象。
# REQUIRED_FIELDS/REQUIRED_NONEMPTY 已抽至 execution_loop_pure_facts.py
# （外审修复23 第十六刀，逐字搬移）；上方 import re-export 同一对象。
# 刑部条件6：入账必填非空（证据路径可后补，账本明标证据待补、转待审前补齐）。
# PREPARE_TIMEOUT_SEC 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。
# CLAIM_STALE_SEC 已抽至 execution_loop_prepare_facts.py（外审修复15），上方 import re-export。
# _BATCH_GATE_SELFTEST_BYPASS 已抽至 execution_loop_batch_gate.py
# （外审修复27 第二十刀批次门专项，新模块持有可变全局、函数体
# 逐字搬移）；上方 import 模块别名 _batch_gate_module，_selftest
# 四处重绑走模块属性，bool 快照不 re-export 防 stale 误读。


# 基础助手簇（白名单/写锁/暂停判定/领取凭据/护栏/时间）已抽至
# execution_loop_helpers.py（外审修复7 第一刀，逐字搬移）；上方 import
# re-export 全部原名，原入口与外部 import 路径不变。

# ---------------------------------------------------------------- 账本存取
# LedgerCorrupt/empty_ledger/_ledger_fingerprint 已抽至
# execution_loop_pure_facts.py（外审修复23 第十六刀，逐字搬移）；上方 import re-export。


# _load_ledger 已抽至 execution_loop_ledger_read.py（外审修复24
# 第十七刀，逐字搬移）；上方 import re-export 同一对象。


# LedgerNoOp 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# mutate_ledger 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# read_ledger 已抽至 execution_loop_ledger_read.py（外审修复24
# 第十七刀，逐字搬移）；上方 import re-export 同一对象。


# adopt_legacy_ledger 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# find_item 已抽至 execution_loop_record_guard.py（外审修复19
# 第十二刀，逐字搬移）；上方 import re-export 同一对象。


# 家族/额度预检簇已抽至 execution_loop_quota.py（外审修复14 第七刀，
# 逐字搬移）；上方 import re-export 全部原名，原入口不变。


# ---------------------------------------------------------------- 账本命令
# add_item 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。

# ---------------------------------------------------------------- 开路即入账
# 稳定收口19：新路开路只 register 登记、无账本承诺，事后靠补账，
# finished 后报警自消掩盖欠账（17 修 finished 24h 报警、18 补账 297
# 条，时序病未根治）。workers.py register/run 成功后自动调
# ensure-worker 确保账本有绑定该登记id的承诺：已有绑定不重复建
# （同 id 重登记亦然）；新建一律「阻塞」——待派可被 claim/refill
# 推荐有重复派发风险，阻塞不可领取/不进储备、prepare 可从阻塞
# 双过迁待派，正是待 prepare 的真状态。不造在跑/完成、不冒充
# prepare 双过/独审、不编造授权：必填字段用登记信息+明标默认值，
# 家族/通道留空待派活方补（预检照挡，不绕闸门）。
# AUTO_LEDGER_MARK/_FN_OWNER/_owner_for_fn 已抽至
# execution_loop_pure_facts.py（外审修复23 第十六刀，逐字搬移）；上方 import re-export。


# ensure_worker_commitment 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。



# 回执判定簇（回执形态/绑定/结论关键词）已抽至
# execution_loop_receipt.py（外审修复10 第三刀，逐字搬移）；上方 import
# re-export 全部原名，原入口与外部 import 路径不变。


# 状态迁移判定簇（迁移表/暂停/终态/回执结论/Rust 单判定包装）已抽至
# execution_loop_transition.py（外审修复13 第六刀，逐字搬移）；上方
# import re-export 全部原名，原入口与外部 import 路径不变。


# 学习闭环任务后自动触发（加速学习续批）：迁完成/封驳返工（及
# adjudicate 裁定完成）成功后自动调 learning_loop scan 生成 pending
# 草稿（只草稿：不自动落盘记忆、不自动审，须独立审后吏部 routine
# 回填）。失败不阻断账本迁移（迁移已落盘不回滚），但留痕报警：
# 结果 learning_scan.ok=false + <store>/learning-alarms.jsonl 追加 +
# stderr 大声警告。幂等靠 scan 指纹去重，重复触发不重复候选。
# 开关：--no-learning-scan 或环境 LEARNING_AUTO_SCAN=0/off/false 关；
# --learning-store/LEARNING_STORE 指隔离 store。缺省仅生产账本
# （DEFAULT_LEDGER）自动触发——自测/演练临时账本不灌生产候选区，
# 显式给 store 或 learning_trigger=True 才在非生产账本触发。
# LEARNING_SCAN_TIMEOUT_SEC/_learning_scan_disabled 已抽至
# execution_loop_pure_facts.py（外审修复23 第十六刀，逐字搬移）；上方 import re-export。


# _append_jsonl 已抽至 execution_loop_completion_hooks.py（外审修复26
# 第十九刀，逐字搬移）；上方 import re-export 同一对象。


# _learning_auto_scan 已抽至 execution_loop_completion_hooks.py（外审修复26
# 第十九刀，逐字搬移）；上方 import re-export 同一对象。



# update_status 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# update_fields 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。



# ---------------------------------------------------------------- 送达/干预登记（指南落地16）
# 记录守卫簇（INTERVENTION_KINDS/RECORD_FUTURE_TOLERANCE_SEC/
# _record_item_or_refuse/_record_at_or_refuse/
# _record_candidate_paused_refuse/_delivery_receipt_at）已抽至
# execution_loop_record_guard.py（外审修复19 第十二刀，逐字搬移）；
# 上方 import re-export 全部原名，原入口不变。写路径已抽至
# execution_loop_ledger_write.py（外审修复28 第二十一刀）。


# record_delivery 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# record_intervention 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# ---------------------------------------------------------------- 独占领取/裁定
# 领取判定簇（字符串键值对/参数校验/epoch微秒/Python原判定/Rust
# claim-check 包装）已抽至 execution_loop_claim_decide.py（外审修复12
# 第五刀，逐字搬移）；上方 import re-export 全部原名，账本写路径
# claim_item/heartbeat/release 已抽至
# execution_loop_ledger_write.py（外审修复28 第二十一刀）。

# claim_item 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# heartbeat_claim 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# release_claim 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# adjudicate 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# retire_relay_packets 已抽至 execution_loop_completion_hooks.py（外审修复26
# 第十九刀，逐字搬移）；上方 import re-export 同一对象。


# remove_test_item 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# ---------------------------------------------------------------- 对账
# workers 登记表读取/在跑判定簇（load_workers/worker_state/
# ledger_running_worker_ids/unledgered_running_warning）已抽至
# execution_loop_workers.py（外审修复17 第十刀，逐字搬移）；
# 上方 import re-export 全部原名。



# ---------------------------------------------------------------- 监督入账本（指南落地4）
# BATCH_STATUSES/_batches_of/find_batch 已抽至
# execution_loop_supervisor_alerts.py（外审修复22），上方 import
# re-export 全部原名，原入口与外部 import 路径不变。


# _batch_gate_reason/_apply_batch_gate_to_plan 已抽至
# execution_loop_batch_gate.py（外审修复27 第二十刀批次门专项，
# 逐字搬移）；上方 import re-export 全部原名。


# _batch_member_conflicts 已抽至 execution_loop_supervisor_alerts.py
# （外审修复22），上方 import re-export 同一对象。


# 批次覆盖判定簇（提及/显式未覆盖/覆盖复算）已抽至
# execution_loop_coverage.py（外审修复9 第二刀，逐字搬移）；上方 import
# re-export 全部原名，原入口与外部 import 路径不变。


# batch_register 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# supervisor_heartbeat 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# supervisor_handover 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# batch_close 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# batch_supervisor_alerts 已抽至 execution_loop_supervisor_alerts.py
# （外审修复22 第十五刀，逐字搬移）；上方 import re-export 同一对象，
# reconcile/succession_probe 调用路径不变。


# reconcile 已抽至 execution_loop_reconcile.py（外审修复25
# 第十八刀，逐字搬移）；上方 import re-export 同一对象。


# ---------------------------------------------------------------- 派发包装器
# _PrepareRefuse 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# _PrepareIdempotent 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# ---------------------------------------------------------------- prepare/refill Rust 单判定
# 补位续批B（2026-12-19）：dispatch-prepare 与 refill-plan 判定为
# Rust core 单判定（prepare-check/refill-check --stdin，全量矩阵
# 零不一致后由双判定切换），Python 只提取事实+组装文案；
# _prepare_decide/_refill_decide/_family_quota_decide 仅供回滚
# （降级非等价明标）与矩阵对照。副作用留 Python：注入/闸门
# 子进程、写账本（唯一写者仍 mutate_ledger）、席位/名册白名单与
# 任务书存在性、kill switch 文件存在性、quota/bindings 文件读取、
# 绑定指纹复算、时间解析、任务书路径/指纹等同性、写锁路径规范化。
# 真 claim token 不传子进程（只传账本 token_hash 与所给 token 的
# sha256，同 claim-check 口径）。二进制缺失/超时/输出畸形/事实提取
# 异常 fail-closed（prepare 拒绝账本不变、refill 不推荐明标），
# 不回落造绿；PREPARE_RUST_CHECK=0 / REFILL_RUST_CHECK=0 回滚
# 纯 Python，降级运行非等价，限时应急明标。
# PREPARE_RUST_TIMEOUT_SEC/REFILL_RUST_TIMEOUT_SEC 已抽至
# execution_loop_rust_core.py（外审修复18 第十一刀，逐字搬移）；
# 上方 import re-export 同一对象。


# prepare 事实/判定簇（_strip_private_facts/_claim_facts/_guard_facts/
# _guard_decide/_idempotent_facts/_prepare_claim_facts/_prepare_item_facts/
# _shared_precheck_facts/_prepare_facts/_prepare_decide 及 _claim_of）已抽至
# execution_loop_prepare_facts.py（外审修复15 第八刀，逐字搬移）；上方
# import re-export 全部原名，原入口与外部 import 路径不变。


# Rust 单判定调用簇（_rust_core_call/_rust_prepare_check_coded/
# _rust_prepare_check/_prepare_single/_prepare_check_note/
# _guard_message/_rust_refill_check）已抽至
# execution_loop_rust_core.py（外审修复18 第十一刀，逐字搬移）；
# 上方 import re-export 全部原名，原入口与外部 import 路径不变。


# refill 事实/判定簇（_refill_item_facts/_refill_facts/_refill_decide/
# _refill_skip_detail）已抽至 execution_loop_refill_facts.py
# （外审修复16 第九刀，逐字搬移）；上方 import re-export 全部原名，
# 原入口与外部 import 路径不变。_rust_refill_check 已随 _rust_core_call
# 簇抽至 execution_loop_rust_core.py（外审修复18 第十一刀，逐字搬移）。


# refill 跳过文案/真可派口径（_refill_skip_reason/
# _dispatchable_from_refill）已抽至 execution_loop_refill_facts.py
# （外审修复16 第九刀，逐字搬移）；上方 import re-export 全部原名。


# ------------------------------------------------ 不依赖 GLM 储备候选
# 指南 v3 硬差距2 / 指南落地2：reserve_needed 且待派被额度挡时，
# 程序化给出「不依赖 GLM 编码」的储备子项候选建议，不再靠人记性
# 拆。候选只是建议：不自动入账、不自动派发、不绕 claim/prepare
# 预检、不改原条目负责席冒充已改派；GLM 编码路数仍明标降级未
# 达标，候选不计 GLM 路数。席位只认 seat-bindings 真相源、额度
# 只认 quota-live 真读，任一读不到/stale/指纹不符 fail-closed
# 明标不可生成，不编造席位与额度。
# _QUOTA_BLOCK_CODES 已抽至 execution_loop_refill_facts.py
# （外审修复16 第九刀，逐字搬移）；上方 import re-export 同一对象。
# 储备扫描簇已抽至 execution_loop_reserve_scan.py（外审修复11 第四刀，逐字搬移）；上方 import re-export。


# 不依赖 GLM 储备候选簇（non_glm_reserve_candidates）已抽至
# execution_loop_reserve_candidates.py（外审修复21 第十四刀，
# 逐字搬移）；上方 import re-export 原名。


# reserve_assessment 已抽至 execution_loop_batch_gate.py
# （外审修复27 第二十刀批次门专项，逐字搬移）；上方 import
# re-export 原名。


# _finalize_prepare 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# dispatch_prepare 已抽至 execution_loop_ledger_write.py（外审修复28 第二十一刀账本写整簇，逐字搬移）；上方 import re-export 同一对象。


# ---------------------------------------------------------------- 队列补满
# refill_plan 已抽至 execution_loop_batch_gate.py（外审修复27
# 第二十刀批次门专项，逐字搬移）；上方 import re-export 原名。


# 打印输出簇（print_reconcile/print_refill）已抽至
# execution_loop_printing.py（外审修复20 第十三刀，逐字搬移）；
# 上方 import re-export 全部原名。


# ---------------------------------------------------------------- 自测
# _fake_seat/_selftest/main 已抽至 execution_loop_selftest.py
# （外审修复29 第二十二刀自测+CLI 整簇，逐字搬移；_selftest 与
# main 互调不可拆，main 的 print(__doc__) 靠新模块 docstring 与
# 本文件 docstring 逐字相同保 help 等价，两处 docstring 须同步
# 修改）；上方 import re-export 同一对象，CLI 入口不变。


# _good_task 已抽至 execution_loop_pure_facts.py
# （外审修复23 第十六刀，逐字搬移）；上方 import re-export 同一对象。




if __name__ == "__main__":
    sys.exit(main())
