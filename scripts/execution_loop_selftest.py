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
# execution_loop_selftest.py — execution_loop.py 第二十二刀抽出的
# 自测+CLI 整簇（外审修复29 口径定版，施工完成待刑部审）。
#
# 上方模块 docstring 与 execution_loop.py 的 docstring 逐字相同（复制
# 而非改写）：main 的 --help/无参分支 print(__doc__)，搬移后 __doc__
# 指向本模块，逐字复制才使 help 输出与拆前字节等价；两处 docstring
# 今后须同步修改，改一处不改另一处 help 即漂移（execution_loop.py
# docstring 后亦有同步提醒注释）。
#
# 整簇边界论证：_fake_seat+_selftest+main 三者同批搬。_selftest
# 内部调用 main() 共 9 处（CLI 路径真测），main 的 --selftest 分支
# 调用 _selftest()，二者互调不可拆：只搬 _selftest 则须延迟 import
# execution_loop.main（脚本以 __main__ 运行时二次导入原模块、main
# 身份分裂）或由原文件注入命名空间（单独 import 本模块即
# NameError），均劣于整簇。main 同批搬风险逐项核：依赖闭包仅已切
# 兄弟模块+stdlib+同目录 seat_bindings/seat_payload（AST 自由名
# 审计），零 import execution_loop，无循环导入；argparse 定义/
# 退出码/文案随函数体逐字搬移，CLI 入口仍 scripts/execution_loop.py
# 的 __main__ 调 re-export 的同一 main 对象，argv[0]/prog 不变；
# 函数体内无 __name__/__file__ 依赖，唯一 __doc__ 依赖见上。
# HERE/REPO 本模块同式重算（与 execution_loop 等值 Path）。
#
# 打桩语义：globals() 打桩零处；_batch_gate_module.
# _BATCH_GATE_SELFTEST_BYPASS 重绑 4 处与 _ledger_write_module.
# mutate_ledger 竞态打桩 3 处（外审修复27/28 已改模块属性赋值）
# 随簇逐字搬移，本模块 import 同两模块别名，打桩仍打到被测函数
# __globals__ 所在模块（batch_gate/ledger_write），语义不变。
# os.environ 临时改写（CONSOLE_COMPASS_DIR/TMPDIR/CONSOLE_CORE_BIN/
# *_RUST_CHECK 等）随簇逐字搬移，恢复逻辑不变。已知边界：
# monkeypatch/重绑 execution_loop 上的 _selftest/main/_fake_seat
# 不影响本模块内部互调（全仓 grep 零此类打桩点）；日后打桩须打
# 本模块路径。函数 __module__/__globals__ 指向本模块，
# execution_loop 经 import re-export 同一对象。
import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from seat_bindings import bindings_fingerprint  # noqa: E402
from seat_payload import SEAT_SKILLS  # noqa: E402  自测技能夹具与注入同表
from execution_loop_helpers import (  # noqa: E402,F401
    DAILY_SPAWN_HARD_CAP, _tz, file_sha256, fmt_time, is_paused,
    now_dt, parse_time,
)
from execution_loop_coverage import _record_coverage  # noqa: E402,F401
from execution_loop_receipt import _receipt_passes, _receipt_rejects  # noqa: E402,F401
from execution_loop_transition import (  # noqa: E402,F401
    STATUSES, _rust_transition_check, _transition_reject_reason,
)
from execution_loop_quota import family_quota_precheck  # noqa: E402,F401
from execution_loop_prepare_facts import (  # noqa: E402,F401
    DEFAULT_SEAT_BINDINGS, _prepare_decide, _prepare_facts,
    _shared_precheck_facts,
)
from execution_loop_refill_facts import _refill_decide, _refill_facts  # noqa: E402,F401
from execution_loop_rust_core import (  # noqa: E402,F401
    _rust_prepare_check, _rust_refill_check,
)
from execution_loop_record_guard import find_item  # noqa: E402,F401
from execution_loop_selftest_guide import run_guide16_18_checks  # noqa: E402,F401
from execution_loop_selftest_stable13 import run_stable13_checks  # noqa: E402,F401
from execution_loop_selftest_guide8 import run_guide8_checks  # noqa: E402,F401
from execution_loop_selftest_guide4 import run_guide4_checks  # noqa: E402,F401
from execution_loop_selftest_guide11 import run_guide11_checks  # noqa: E402,F401
from execution_loop_selftest_rustdual import run_rustdual_checks  # noqa: E402,F401
from execution_loop_selftest_recongate import run_recongate_checks  # noqa: E402,F401
from execution_loop_selftest_refillgate import run_refillgate_checks  # noqa: E402,F401
from execution_loop_selftest_entrygate import run_entrygate_checks  # noqa: E402,F401
from execution_loop_selftest_familyquota import run_familyquota_checks  # noqa: E402,F401
from execution_loop_selftest_weldledger import run_weldledger_checks  # noqa: E402,F401
from execution_loop_selftest_legacy import run_legacy_checks  # noqa: E402,F401
from execution_loop_selftest_corrupt import run_corrupt_checks  # noqa: E402,F401
from execution_loop_printing import print_reconcile, print_refill  # noqa: E402,F401
from execution_loop_supervisor_alerts import (  # noqa: E402,F401
    CHECK_FUTURE_TOLERANCE_SEC, batch_supervisor_alerts, find_batch,
)
from execution_loop_pure_facts import (  # noqa: E402,F401
    LedgerCorrupt, REQUIRED_FIELDS, _good_task, _ledger_fingerprint,
    empty_ledger,
)
from execution_loop_ledger_read import read_ledger  # noqa: E402,F401
from execution_loop_reconcile import reconcile  # noqa: E402,F401
import execution_loop_batch_gate as _batch_gate_module  # noqa: E402 批次门开关唯一持有者，_selftest 经模块属性重绑
from execution_loop_batch_gate import refill_plan, reserve_assessment  # noqa: E402,F401
import execution_loop_ledger_write as _ledger_write_module  # noqa: E402 账本写簇持有者，_selftest 竞态打桩经模块属性
from execution_loop_ledger_write import (  # noqa: E402,F401
    DEFAULT_LEDGER, DEFAULT_WORKERS, LedgerNoOp, PREPARE_TIMEOUT_SEC,
    _finalize_prepare, add_item, adjudicate, adopt_legacy_ledger,
    batch_close, batch_register, claim_item, dispatch_prepare,
    ensure_worker_commitment, heartbeat_claim, mutate_ledger,
    record_delivery, record_intervention, release_claim,
    remove_test_item, supervisor_handover, supervisor_heartbeat,
    update_fields, update_status,
)


# ---------------------------------------------------------------- 自测
def _fake_seat(root, slug):
    sys.path.insert(0, str(HERE))
    from seat_payload import FIXED_SECTIONS
    d = Path(root) / slug
    d.mkdir(parents=True)
    (d / "INSTRUCTION.md").write_text(
        "# 常驻指令\n\n" + "\n\n".join(
            f"## {s}\n本席{s}的实质内容，逐项写实可核验。" for s in FIXED_SECTIONS) + "\n",
        encoding="utf-8")
    (d / "BOT.md").write_text(f"# {slug}\n\n- 职责：测试席\n", encoding="utf-8")
    (d / "MEMORY.md").write_text(f"# {slug} 专业记忆\n\n（占位）\n", encoding="utf-8")


# _good_task 已抽至 execution_loop_pure_facts.py
# （外审修复23 第十六刀，逐字搬移）；上方 import re-export 同一对象。


def _selftest():
    import contextlib
    import io
    import threading
    # 指南11：既有夹具大量未登记批次，仅本自测进程内显式绕过批次
    # 硬拦；指南11专例关回开关真测，结束恢复默认硬拦。
    _batch_gate_module._BATCH_GATE_SELFTEST_BYPASS = True
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        print(f"[自测] {name}: {'PASS' if cond else 'FAIL'}{extra}")
        ok = ok and bool(cond)

    def refused(fn):
        try:
            fn()
            return ""
        except ValueError as e:
            return str(e)

    now = datetime.now(_tz())
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ledger, workers = td / "commitments.json", td / "workers-live.json"
        # 检查12罗盘夹具（指南落地13）：临时罗盘五件+基准登记进临时
        # 账本，dispatch-prepare 闸门子进程经 --ledger 读本账基准、
        # 经 CONSOLE_COMPASS_DIR 读临时罗盘，与真账本/真罗盘隔离。
        from compass_fingerprint import COMPASS_FILES as _CF
        from compass_fingerprint import register_baseline as _reg_base
        _compass_dir = td / "compass"
        _compass_dir.mkdir()
        for _n in _CF:
            (_compass_dir / _n).write_text(f"# {_n}\n自测罗盘\n",
                                           encoding="utf-8")
        _reg_base(ledger, _compass_dir, version="selftest",
                  rulings=["每项必审"], registrar="尚书",
                  confirmed_by="Muse")
        _old_compass_env = os.environ.get("CONSOLE_COMPASS_DIR")
        os.environ["CONSOLE_COMPASS_DIR"] = str(_compass_dir)
        quota_live = td / "quota-live.json"
        quota_live.write_text(json.dumps({
            "fetched_at": fmt_time(now), "stale": False, "providers": [
                {"provider": "glm", "ok": True, "raw": {"data": {"limits": [
                    {"remaining": 1100}]}}},
                {"provider": "minimax", "ok": True, "lanes": [
                    {"remain_5h_pct": 99, "remain_week_pct": 99}]},
                {"provider": "kimi", "ok": False},
                {"provider": "codex", "ok": True, "lanes": [
                    {"remain_week_pct": 50}]},
            ]}), encoding="utf-8")
        # 席位绑定真相源夹具（临时副本，不污染真真相源）：工部双席
        # gongbu-1=minimax/gongbu-2=glm，刑部=minimax，门下=glm。
        # 好任务书声明工部（注入定席 gongbu-1）+刑部：两席补齐
        # 已核实已上岗四字段（verificationStatus/bindingVerified/
        # verifiedAt 可解析/onboarded），使 dispatch-prepare 闸门
        # 检查11只依赖本夹具、与真真相源隔离（指南落地10条件2）；
        # gongbu-2/门下保留未核实，预检未核实明标口径照旧有例。
        seat_bindings = td / "seat-bindings.json"

        def write_bindings(path, doc, resign=True):
            # 夹具按生成端口径焊指纹；resign=False 模拟手改不重算
            if resign:
                doc["fingerprint"] = bindings_fingerprint(doc)
            path.write_text(json.dumps(doc, ensure_ascii=False),
                            encoding="utf-8")
            return path

        write_bindings(seat_bindings, {
            "schema": "seat-bindings/v1", "generatedAt": fmt_time(now),
            "seats": [
                {"slug": "gongbu-1", "role": "工部", "family": "MiniMax",
                 "channel": "minimax", "claimedProvider": "minimax",
                 "verificationStatus": "已核实", "bindingVerified": True,
                 "verifiedAt": now.date().isoformat(),
                 "onboarded": True, "status": "已上岗"},
                {"slug": "gongbu-2", "role": "工部", "family": "GLM",
                 "channel": "glm", "claimedProvider": "glm",
                 "verificationStatus": "未核实", "bindingVerified": False},
                {"slug": "xingbu", "role": "刑部", "family": "MiniMax",
                 "channel": "minimax", "claimedProvider": "minimax",
                 "verificationStatus": "已核实", "bindingVerified": True,
                 "verifiedAt": now.date().isoformat(),
                 "onboarded": True, "status": "已上岗"},
                {"slug": "menxia", "role": "门下", "family": "GLM",
                 "channel": "glm", "claimedProvider": "glm",
                 "verificationStatus": "未核实", "bindingVerified": False},
            ]})
        seats_dir = REPO / "bots"  # 标准白名单席位（真席位，不造假目录放行）
        # 高端审查已知未闭11：技能文件只核存在、不注入内容，自测在
        # 临时目录按 SEAT_SKILLS 同表造占位夹具（明标非宿主技能），
        # 经 skills_dir 透传注入子进程；干净克隆无宿主
        # ~/workspace/custom-skills 亦可跑，不隐式耦合。
        skills_dir = td / "custom-skills"
        for _rel in sorted({r for _rels in SEAT_SKILLS.values()
                            for r in _rels}):
            _sp = skills_dir / _rel
            _sp.parent.mkdir(parents=True, exist_ok=True)
            _sp.write_text("# 自测技能夹具占位（非宿主技能，只核存在）\n",
                           encoding="utf-8")
        base = {"目标": "自测目标", "授权来源": "自测授权", "根目标及版本": "根 v1",
                "范围/保留项": "只动自测", "预算": "订阅内", "验收": "自测过",
                "负责席": "工部", "审查席": "刑部", "状态": "待派",
                "负责家族": "GLM", "审查家族": "MiniMax",
                "负责通道": "glm", "审查通道": "minimax",
                "下一动作": "派发", "巡检时间": fmt_time(now + timedelta(hours=1)),
                "证据路径": str(td / "evidence.md"), "优先级": 90}
        good = td / "好任务书.md"
        good.write_text(_good_task(now.date().isoformat()), encoding="utf-8")
        receipt = td / "review-receipt.json"
        receipt.write_text('{"schema":"console-receipt/v1","result":"pass"}',
                           encoding="utf-8")
        wstate = {}

        def write_workers():
            workers.write_text(json.dumps({"workers": [
                {"id": wid, "name": wid, "fn": "工部", "task": "自测",
                 "heartbeatAt": fmt_time(now - timedelta(minutes=ago))}
                for wid, ago in wstate.items()]}), encoding="utf-8")

        def register(wid, ago=0):
            wstate[wid] = ago
            write_workers()

        def unregister(wid):
            wstate.pop(wid, None)
            write_workers()

        def state_of(cid):
            return find_item(read_ledger(ledger), cid)

        def prepare(cid, task=good, seats=("gongbu-1", "xingbu"), **kw):
            kw.setdefault("quota_live", quota_live)
            kw.setdefault("seat_bindings", seat_bindings)
            kw.setdefault("skills_dir", skills_dir)
            return dispatch_prepare(ledger, cid, task, list(seats), seats_dir,
                                    now, record_dir=td / "receipts", **kw)

        def make_running(cid, wid):
            rc, out = prepare(cid)
            if rc != 0:
                return False, out[-300:]
            register(wid)
            try:
                update_status(ledger, cid, "在跑", now, workers_path=workers,
                              worker_id=wid)
            except ValueError as e:
                return False, str(e)
            return state_of(cid)["状态"] == "在跑", ""

        write_workers()
        run_entrygate_checks(check, refused, base, now, td, ledger, workers, register, unregister, state_of, prepare)
        run_recongate_checks(check, refused, base, now, td, ledger, workers, wstate, write_workers, register, unregister, state_of, prepare, make_running, good, receipt, quota_live, seat_bindings, seats_dir, skills_dir, _fake_seat)
        run_refillgate_checks(check, refused, base, now, td, ledger, workers, register, unregister, state_of, prepare, good, quota_live, seat_bindings, main)
        stale_q = run_familyquota_checks(check, base, now, td, ledger, workers, quota_live, seat_bindings, prepare, state_of, write_bindings)
        pass_receipt = run_weldledger_checks(check, refused, base, now, td, ledger, prepare, state_of)
        run_rustdual_checks(check, refused, prepare, state_of, base, now, td, ledger, workers, good, quota_live, seat_bindings, pass_receipt, stale_q)
        run_legacy_checks(check, refused, now, td)
        run_stable13_checks(check, refused, base, now, ledger, state_of, prepare, make_running, unregister)
        run_guide4_checks(check, refused, base, now, ledger, workers, td, register, unregister)
        run_guide8_checks(check, refused, now, ledger, workers, register, unregister)
        run_guide11_checks(check, refused, base, now, td, workers, register, unregister, _reg_base, _compass_dir, good, seats_dir, quota_live, seat_bindings, skills_dir, receipt)
        run_guide16_18_checks(check, refused, base, now, td, main)
        run_corrupt_checks(check, ledger, td)
    _batch_gate_module._BATCH_GATE_SELFTEST_BYPASS = False
    if _old_compass_env is None:
        os.environ.pop("CONSOLE_COMPASS_DIR", None)
    else:
        os.environ["CONSOLE_COMPASS_DIR"] = _old_compass_env
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


# ---------------------------------------------------------------- CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="承诺账本+派发包装器+队列补满计划",
                                 add_help=False)
    ap.add_argument("--ledger", default=os.environ.get(
        "CONSOLE_COMMITMENTS", str(DEFAULT_LEDGER)))
    ap.add_argument("--workers", default=os.environ.get(
        "WORKERS_LIVE", str(DEFAULT_WORKERS)))
    ap.add_argument("--now", default=None, help="ISO 时刻覆写（演练/自测）")
    ap.add_argument("--quota-live", default=None,
                    help="额度真读文件（缺省 backend/data/quota-live.json）")
    ap.add_argument("--seat-bindings", default=str(DEFAULT_SEAT_BINDINGS),
                    help="席位绑定真相源（缺省 backend/data/seat-bindings.json，"
                         "预检真读验绑定）")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("-h", "--help", action="store_true")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("add", help="承诺入账（核心字段必填，证据可后补明标）")
    p.add_argument("--id", required=True)
    p.add_argument("--goal", required=True)
    p.add_argument("--auth", required=True, help="授权来源（必填）")
    p.add_argument("--root", required=True, help="根目标及版本（必填）")
    p.add_argument("--scope", required=True, help="范围/保留项（必填）")
    p.add_argument("--budget", required=True)
    p.add_argument("--acceptance", required=True)
    p.add_argument("--owner", required=True, help="负责席（必填）")
    p.add_argument("--reviewer", required=True, help="审查席（必填）")
    p.add_argument("--status", default="待派")
    p.add_argument("--next", required=True, help="下一动作（必填）")
    p.add_argument("--patrol", required=True, help="巡检时间 ISO（必填）")
    p.add_argument("--evidence", default="", help="证据路径（可后补，账本明标证据待补）")
    p.add_argument("--priority", type=int, default=100)
    p.add_argument("--depends", default="", help="逗号分隔账本 id")
    p.add_argument("--locks", default="", help="逗号分隔写锁/文件路径")
    p.add_argument("--pending-approval", action="store_true")
    p.add_argument("--worker-id", default="")
    p.add_argument("--owner-family", default="", help="负责家族（预检必填）")
    p.add_argument("--reviewer-family", default="", help="审查家族（须≠负责家族）")
    p.add_argument("--owner-channel", default="", help="负责通道 provider（quota-live 真读）")
    p.add_argument("--reviewer-channel", default="", help="审查通道 provider（禁 codex）")

    p = sub.add_parser("ensure-worker",
                       help="开路即入账：确保账本有绑定登记id的承诺"
                            "（幂等，新建阻塞明标待 prepare/独审）")
    p.add_argument("--worker-id", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--fn", default="")
    p.add_argument("--task", default="")
    p.add_argument("--seat", type=int, default=0)

    p = sub.add_parser("list", help="列账本")
    p.add_argument("--status", default=None)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("update-status", help="状态迁移（硬校验：可派/登记/审查回执/护栏）")
    p.add_argument("--id", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--next", default=None)
    p.add_argument("--evidence", default=None)
    p.add_argument("--reason", default=None)
    p.add_argument("--worker-id", default=None)
    p.add_argument("--patrol", default=None)
    p.add_argument("--review-receipt", default=None,
                   help="独立审查回执路径（迁完成须结论明示通过、迁封驳返工须结论"
                   "明示封驳/不通过；非空、JSON 可解析、schema=console-receipt/v1、"
                   "result 非空，task_id/seat 有则校验绑定）")
    p.add_argument("--kill-switch", default=None,
                   help="缺省账本同目录 execution-loop.kill")
    p.add_argument("--daily-spawn-limit", type=int,
                   default=DAILY_SPAWN_HARD_CAP)
    p.add_argument("--claim-token", default=None,
                   help="活跃独占领取时迁在跑须凭 token")
    p.add_argument("--no-learning-scan", action="store_true",
                   help="关学习闭环自动触发（迁完成/封驳后不调 learning scan；"
                        "亦可用环境 LEARNING_AUTO_SCAN=0）")
    p.add_argument("--learning-store", default=None,
                   help="学习候选 store（缺省生产 backend/data/learning；"
                        "给隔离 store 时非生产账本也触发）")
    p.add_argument("--review-capacity", type=int, default=3,
                   help="交卷 queue 储备预检审查容量（与 refill-plan 同口径）")

    p = sub.add_parser(
        "update-fields",
        help="原地更新下一动作/巡检/阻塞原因/负责审查席及家族通道"
             "（必填理由+至少一字段；完成/未知/暂停拒绝，改席清可派"
             "须重跑 dispatch-prepare，拒绝账本不变）")
    p.add_argument("--id", required=True)
    p.add_argument("--reason", required=True,
                   help="更新理由（必填非空，写入迁移留痕）")
    p.add_argument("--next", default=None, help="下一动作")
    p.add_argument("--patrol", default=None, help="巡检时间 ISO（须可解析）")
    p.add_argument("--block-reason", default=None,
                   help="阻塞原因（仅状态=阻塞可改）")
    p.add_argument("--owner", default=None,
                   help="负责席（仅待派/阻塞、非曾在跑、无活跃 claim；"
                        "须同批 --owner-family+--owner-channel）")
    p.add_argument("--reviewer", default=None,
                   help="审查席（仅待派/阻塞/在跑/封驳返工；"
                        "须同批 --reviewer-family+--reviewer-channel）")
    p.add_argument("--owner-family", default=None, help="负责家族")
    p.add_argument("--owner-channel", default=None,
                   help="负责通道 provider（禁 codex）")
    p.add_argument("--reviewer-family", default=None, help="审查家族")
    p.add_argument("--reviewer-channel", default=None,
                   help="审查通道 provider（禁 codex）")
    p.add_argument("--expect-version", type=int, default=None,
                   help="CAS 期望账本版本")
    p.add_argument("--expect-fingerprint", default=None,
                   help="CAS 期望账本指纹")

    p = sub.add_parser(
        "record-delivery",
        help="登记送达（指南落地17：仅完成可记，送达时间+送达记录"
             "两处一致；同值幂等、异值冲突/单侧既有/暂停/未知拒绝）")
    p.add_argument("--id", required=True)
    p.add_argument("--at", required=True,
                   help="送达时刻 ISO（不晚于now+60秒容差，容差内明标；"
                        "回执at可读时须≥回执at）")
    p.add_argument("--channel", required=True, help="送达渠道（非空）")
    p.add_argument("--evidence", default=None,
                   help="证据路径/说明（与--reason至少一必填）")
    p.add_argument("--reason", default=None,
                   help="送达理由/说明（与--evidence至少一必填）")
    p.add_argument("--by", default=None, help="登记席（可选，给了须非空）")
    p.add_argument("--expect-version", type=int, default=None,
                   help="CAS 期望账本版本")
    p.add_argument("--expect-fingerprint", default=None,
                   help="CAS 期望账本指纹")

    p = sub.add_parser(
        "record-intervention",
        help="登记干预（指南落地16：追加干预记录+同步干预次数=len；"
             "kind白名单，暂停拒绝）")
    p.add_argument("--id", required=True)
    p.add_argument("--kind", required=True,
                   help="催办|纠错|改派|补信息|其他")
    p.add_argument("--by", required=True, help="登记席（非空）")
    p.add_argument("--note", required=True, help="说明（非空）")
    p.add_argument("--at", default=None,
                   help="干预时刻 ISO（缺省 now，不晚于now+60秒容差；"
                        "naive 按+08、纯日期午夜+08）")
    p.add_argument("--force-new", action="store_true",
                   help="显式追加（指南落地18：默认同值"
                        "at/kind/by/note 全等幂等不追加不涨版，"
                        "同值真干预加此参数；留痕按追加前有无同值"
                        "分档，异值不谎称同值；带 force 重试会再"
                        "追加，幂等重试勿带）")
    p.add_argument("--expect-version", type=int, default=None,
                   help="CAS 期望账本版本")
    p.add_argument("--expect-fingerprint", default=None,
                   help="CAS 期望账本指纹")

    p = sub.add_parser("claim", help="原子独占领取（租约+凭据，重复触发不双派）")
    p.add_argument("--id", required=True)
    p.add_argument("--holder", required=True, help="领取席/路")
    p.add_argument("--lease-seconds", type=int, default=900)
    p.add_argument("--expect-version", type=int, default=None, help="CAS 期望账本版本")
    p.add_argument("--expect-fingerprint", default=None, help="CAS 期望账本指纹")

    p = sub.add_parser("heartbeat", help="凭 token 心跳续租")
    p.add_argument("--id", required=True)
    p.add_argument("--claim-token", required=True)
    p.add_argument("--lease-seconds", type=int, default=None)

    p = sub.add_parser("release", help="凭 token 释放领取")
    p.add_argument("--id", required=True)
    p.add_argument("--claim-token", required=True)
    p.add_argument("--reason", default="")

    p = sub.add_parser("adjudicate", help="对账裁定迁移（未知唯一出口/历史关闭，理由+证据，迁完成须审查通过回执）")
    p.add_argument("--id", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--evidence", required=True)
    p.add_argument("--review-receipt", default=None)
    p.add_argument("--next", default=None)
    p.add_argument("--no-learning-scan", action="store_true",
                   help="关学习闭环自动触发（裁定完成不调 learning scan）")
    p.add_argument("--learning-store", default=None,
                   help="学习候选 store（缺省生产 backend/data/learning）")

    p = sub.add_parser("remove-test", help="清理 WELD-TEST-/TEST- 测试条目（审计留痕）")
    p.add_argument("--id", required=True)
    p.add_argument("--reason", required=True)

    p = sub.add_parser("adopt-legacy",
                       help="显式采纳无 fingerprint 真旧账本（必填理由+审计留痕，已焊/不符拒绝）")
    p.add_argument("--reason", required=True)

    p = sub.add_parser("reconcile", help="账本与登记对账，有告警 exit 1")
    p.add_argument("--json", action="store_true")
    p.add_argument("--heartbeat-minutes", type=int, default=10,
                   help="只许 ≤10（更严可、更松拒绝，不许洗白过期心跳）")

    p = sub.add_parser("dispatch-prepare", help="注入→闸门双过才放行")
    p.add_argument("--id", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--seats", nargs="+", required=True)
    p.add_argument("--seats-dir", default=str(REPO / "bots"))
    p.add_argument("--skills-dir", default=None,
                   help="已审技能目录（缺省 ~/workspace/custom-skills；"
                        "生产只认默认目录，临时夹具仅限账本同在/tmp的自测语境且临时根钉死/tmp不认TMPDIR）")
    p.add_argument("--roster", default=None)
    p.add_argument("--record-dir", default=None,
                   help="闸门违规回执目录（缺省走闸门默认落盘，不放宽）")
    p.add_argument("--force", action="store_true",
                   help="已可派也重备（缺省幂等不双清单）")
    p.add_argument("--kill-switch", default=None,
                   help="缺省账本同目录 execution-loop.kill")
    p.add_argument("--daily-spawn-limit", type=int,
                   default=DAILY_SPAWN_HARD_CAP)
    p.add_argument("--timeout-seconds", type=float,
                   default=PREPARE_TIMEOUT_SEC,
                   help="注入/闸门子进程超时秒数（须 0<秒≤600）")
    p.add_argument("--claim-token", default=None,
                   help="活跃独占领取时 prepare 须凭 token")

    p = sub.add_parser("batch-register",
                       help="派发前登记监督席入账本同一批次记录（指南§4.3）")
    p.add_argument("--batch-id", required=True)
    p.add_argument("--members", required=True, help="逗号分隔成员承诺ids（须账本已有）")
    p.add_argument("--supervisor", required=True, help="监督真id（不得兼任成员施工/审查）")
    p.add_argument("--first-check", required=True, help="首次检查期限 ISO")
    p.add_argument("--successor", required=True, help="失联接替人真id")
    p.add_argument("--escalation", required=True, help="升级条件")
    p.add_argument("--shangshu", default="",
                   help="尚书真id（与--taizi同给，三方互异；旧CLI不传兼容明标未登记）")
    p.add_argument("--taizi", default="",
                   help="太子真id（与--shangshu同给，三方互异；旧CLI不传兼容明标未登记）")
    p.add_argument("--expect-version", type=int, default=None)
    p.add_argument("--expect-fingerprint", default=None)

    p = sub.add_parser("supervisor-heartbeat",
                       help="监督真id心跳+逐路核验/处置写入同一批次记录")
    p.add_argument("--batch-id", required=True)
    p.add_argument("--supervisor", required=True, help="监督真id（须与批次现任一致）")
    p.add_argument("--check", default="",
                   help="逐路核验结果文本（须覆盖全部成员id或写「未覆盖：ids」/「<id>未核」明标；已核与显式未覆盖矛盾拒绝）")
    p.add_argument("--checked-members", default=None,
                   help="结构化已核成员ids逗号分隔（补--check覆盖判定）")
    p.add_argument("--uncovered-members", default=None,
                   help="结构化未覆盖成员ids逗号分隔（须与实际未覆盖一致）")
    p.add_argument("--action", default="", help="催办/改派/接替处置文本")
    p.add_argument("--expect-version", type=int, default=None)
    p.add_argument("--expect-fingerprint", default=None)

    p = sub.add_parser("supervisor-handover",
                       help="监督失联接替（先对账声明必填，状态置监督中断明标）")
    p.add_argument("--batch-id", required=True)
    p.add_argument("--successor", required=True, help="接替人真id")
    p.add_argument("--reconcile", required=True, help="接替人先对账声明")
    p.add_argument("--reason", required=True, help="接替理由（旧监督处置留痕）")
    p.add_argument("--next-successor", default="", help="下一接替人真id（缺省明标待登记；不得等于旧监督/现任监督）")
    p.add_argument("--override-successor", action="store_true",
                   help="显式 override：接替人不等于登记失联接替人时必填")
    p.add_argument("--override-reason", default="",
                   help="override 理由（与 --override-successor 同给，入处置记录留痕）")
    p.add_argument("--shangshu", default="",
                   help="旧批次三方补登记尚书真id（双空缺与--taizi同给；半登记可只给空缺一方或同给且已登记值全等）")
    p.add_argument("--taizi", default="",
                   help="旧批次三方补登记太子真id（双空缺与--shangshu同给；半登记可只给空缺一方或同给且已登记值全等）")
    p.add_argument("--expect-version", type=int, default=None)
    p.add_argument("--expect-fingerprint", default=None)

    p = sub.add_parser("batch-close",
                       help="批次收口（逐路核验与处置均非空才收口）")
    p.add_argument("--batch-id", required=True)
    p.add_argument("--supervisor", required=True)
    p.add_argument("--note", required=True, help="收口说明")
    p.add_argument("--expect-version", type=int, default=None)
    p.add_argument("--expect-fingerprint", default=None)

    p = sub.add_parser("refill-plan", help="队列补满计划（只产计划不真 spawn）")
    p.add_argument("--target", type=int, required=True)
    p.add_argument("--review-capacity", type=int, default=3)
    p.add_argument("--daily-spawn-limit", type=int, default=50)
    p.add_argument("--kill-switch", default=None,
                   help="缺省账本同目录 execution-loop.kill")
    p.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    if args.help or (not args.cmd and not args.selftest):
        print(__doc__)
        return 0 if args.help else 2
    if args.selftest:
        return _selftest()
    ledger = Path(args.ledger).expanduser()
    workers = Path(args.workers).expanduser()
    drill = bool(args.now)  # 刑部条件4：--now 覆写一切输出明标演练
    try:
        now = now_dt(args.now)
        if drill and not getattr(args, "json", False) \
                and args.cmd not in ("add", "update-status", "update-fields",
                                 "record-delivery", "record-intervention",
                                 "claim", "heartbeat",
                                 "release", "adjudicate", "remove-test",
                                 "adopt-legacy", "batch-register",
                                 "supervisor-heartbeat",
                                 "supervisor-handover", "batch-close"):
            print(f"【演练时刻 --now={args.now}，非真时钟，结果不作真状态】")
        if args.cmd == "add":
            item = add_item(ledger, {
                "id": args.id, "目标": args.goal, "授权来源": args.auth,
                "根目标及版本": args.root, "范围/保留项": args.scope,
                "预算": args.budget, "验收": args.acceptance,
                "负责席": args.owner, "审查席": args.reviewer,
                "状态": args.status, "下一动作": args.next,
                "巡检时间": args.patrol, "证据路径": args.evidence,
                "优先级": args.priority,
                "依赖": [x.strip() for x in args.depends.split(",") if x.strip()],
                "写锁": [x.strip() for x in args.locks.split(",") if x.strip()],
                "待批准": args.pending_approval, "登记id": args.worker_id,
                "负责家族": args.owner_family, "审查家族": args.reviewer_family,
                "负责通道": args.owner_channel, "审查通道": args.reviewer_channel,
            }, now)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "ensure-worker":
            out = ensure_worker_commitment(
                ledger, args.worker_id, args.name, args.fn, args.task,
                now, seat=args.seat)
            if drill:
                out = {**out, "_演练时刻": args.now}
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "list":
            doc = read_ledger(ledger)
            items = [i for i in doc["commitments"]
                     if not args.status or i.get("状态") == args.status]
            if args.json:
                out = {"meta": doc["meta"], "commitments": items}
                if drill:
                    out["演练时刻"] = args.now
                print(json.dumps(out, ensure_ascii=False, indent=1))
            else:
                for i in items:
                    print(f"{i.get('状态'):6} {i.get('id')}「{i.get('目标')}」"
                          f"负责 {i.get('负责席')} 审查 {i.get('审查席')} "
                          f"下一动作 {i.get('下一动作')} 巡检 {i.get('巡检时间')}")
                if not items:
                    print("（账本为空）")
            return 0
        if args.cmd == "update-status":
            item = update_status(ledger, args.id, args.to, now,
                                 next_action=args.next, evidence=args.evidence,
                                 reason=args.reason, worker_id=args.worker_id,
                                 patrol=args.patrol, workers_path=workers,
                                 review_receipt=args.review_receipt,
                                 kill_switch=args.kill_switch,
                                 daily_spawn_limit=args.daily_spawn_limit,
                                 claim_token=args.claim_token,
                                 learning_store=args.learning_store,
                                 no_learning_scan=args.no_learning_scan,
                                 quota_live=args.quota_live,
                                 seat_bindings=args.seat_bindings,
                                 review_capacity=args.review_capacity)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "update-fields":
            item = update_fields(
                ledger, args.id, now, reason=args.reason,
                next_action=args.next, patrol=args.patrol,
                block_reason=args.block_reason, owner=args.owner,
                reviewer=args.reviewer, owner_family=args.owner_family,
                owner_channel=args.owner_channel,
                reviewer_family=args.reviewer_family,
                reviewer_channel=args.reviewer_channel,
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "record-delivery":
            item = record_delivery(
                ledger, args.id, args.at, args.channel, args.evidence,
                now, recorded_by=args.by, reason=args.reason,
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "record-intervention":
            item = record_intervention(
                ledger, args.id, args.kind, args.by, args.note, now,
                at=args.at, force_new=args.force_new,
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "claim":
            out = claim_item(ledger, args.id, args.holder, now,
                             lease_seconds=args.lease_seconds,
                             expected_version=args.expect_version,
                             expected_fingerprint=args.expect_fingerprint)
            if drill:
                out = {**out, "_演练时刻": args.now}
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "heartbeat":
            out = heartbeat_claim(ledger, args.id, args.claim_token, now,
                                  lease_seconds=args.lease_seconds)
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "release":
            out = release_claim(ledger, args.id, args.claim_token, now,
                                reason=args.reason)
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "adjudicate":
            item = adjudicate(ledger, args.id, args.to, now,
                              reason=args.reason, evidence=args.evidence,
                              review_receipt=args.review_receipt,
                              next_action=args.next,
                              learning_store=args.learning_store,
                              no_learning_scan=args.no_learning_scan)
            if drill:
                item = {**item, "_演练时刻": args.now}
            print(json.dumps(item, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "remove-test":
            out = remove_test_item(ledger, args.id, now, reason=args.reason)
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "adopt-legacy":
            out = adopt_legacy_ledger(ledger, now, reason=args.reason)
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "reconcile":
            if not (1 <= args.heartbeat_minutes <= 10):
                print(f"✗ --heartbeat-minutes {args.heartbeat_minutes} 拒绝："
                      "只许 1–10（更严可、更松不许洗白过期心跳）",
                      file=sys.stderr)
                return 2
            rep = reconcile(ledger, workers, now,
                            ttl_sec=args.heartbeat_minutes * 60)
            if drill:
                rep["演练时刻"] = args.now
                rep["note"] = f"【演练时刻 --now={args.now}】" + rep["note"]
            print_reconcile(rep, args.json)
            return 0 if rep["ok"] else 1
        if args.cmd == "dispatch-prepare":
            rc, out = dispatch_prepare(ledger, args.id, args.task, args.seats,
                                       args.seats_dir, now, roster=args.roster,
                                       record_dir=args.record_dir,
                                       force=args.force,
                                       kill_switch=args.kill_switch,
                                       daily_spawn_limit=args.daily_spawn_limit,
                                       timeout_sec=args.timeout_seconds,
                                       quota_live=args.quota_live,
                                       seat_bindings=args.seat_bindings,
                                       skills_dir=args.skills_dir,
                                       claim_token=args.claim_token)
            print(out)
            return rc
        if args.cmd == "batch-register":
            out = batch_register(
                ledger, args.batch_id,
                [x.strip() for x in args.members.split(",") if x.strip()],
                args.supervisor, args.first_check, args.successor,
                args.escalation, now,
                shangshu=args.shangshu, taizi=args.taizi,
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
            if drill:
                out = {**out, "_演练时刻": args.now}
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "supervisor-heartbeat":
            out = supervisor_heartbeat(
                ledger, args.batch_id, args.supervisor, args.check,
                args.action, now,
                checked_members=(None if args.checked_members is None
                                 else [x.strip() for x in
                                       args.checked_members.split(",")
                                       if x.strip()]),
                uncovered_members=(None if args.uncovered_members is None
                                   else [x.strip() for x in
                                         args.uncovered_members.split(",")
                                         if x.strip()]),
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
            if drill:
                out = {**out, "_演练时刻": args.now}
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "supervisor-handover":
            out = supervisor_handover(
                ledger, args.batch_id, args.successor, args.reconcile,
                args.reason, now, next_successor=args.next_successor,
                override_successor=args.override_successor,
                override_reason=args.override_reason,
                shangshu=args.shangshu, taizi=args.taizi,
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
            if drill:
                out = {**out, "_演练时刻": args.now}
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "batch-close":
            out = batch_close(
                ledger, args.batch_id, args.supervisor, args.note, now,
                expected_version=args.expect_version,
                expected_fingerprint=args.expect_fingerprint)
            if drill:
                out = {**out, "_演练时刻": args.now}
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "refill-plan":
            plan = refill_plan(ledger, workers, args.target, now,
                               review_capacity=args.review_capacity,
                               daily_spawn_limit=args.daily_spawn_limit,
                               kill_switch=args.kill_switch,
                               quota_live=args.quota_live,
                               seat_bindings=args.seat_bindings)
            if drill:
                plan["演练时刻"] = args.now
                plan["note"] = f"【演练时刻 --now={args.now}】" + plan["note"]
            print_refill(plan, args.json)
            return 0 if plan["ok"] else 1
    except LedgerCorrupt as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    return 2
