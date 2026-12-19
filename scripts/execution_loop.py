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
与承诺 id/审查席对应，缺失在迁移留痕明标未绑定（焊账本刑部审条件1+附带观察）。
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
批次全路径（2026-12-19 指南落地8，待刑部审）：batch-register 增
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
  reconcile 与探针共用同一判定。
  python3 scripts/execution_loop.py batch-register --batch-id B1 --members P0-1,P0-2 --supervisor sup-真id --first-check 2026-12-19T23:00:00+08:00 --successor sup2-真id --escalation "心跳过期10分钟升级尚书接替" --shangshu shang-真id --taizi taizi-真id
  python3 scripts/execution_loop.py supervisor-heartbeat --batch-id B1 --supervisor sup-真id --check "P0-1已开工落盘;P0-2未开工" --action "催办P0-2"
  python3 scripts/execution_loop.py supervisor-handover --batch-id B1 --successor sup2-真id --reconcile "已对账:原批次保留逐路核完" --reason "原监督失联"
  python3 scripts/execution_loop.py batch-close --batch-id B1 --supervisor sup2-真id --note "证据收齐送独审"
"""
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
# 真相源指纹/家族映射与生成端共用同一实现，防消费端复算口径漂移
DEFAULT_LEDGER = REPO / "backend" / "data" / "commitments.json"
DEFAULT_WORKERS = REPO / "backend" / "data" / "workers-live.json"
DEFAULT_KILL = REPO / "backend" / "data" / "execution-loop.kill"
DEFAULT_QUOTA_LIVE = REPO / "backend" / "data" / "quota-live.json"
DEFAULT_SEAT_BINDINGS = REPO / "backend" / "data" / "seat-bindings.json"
QUOTA_MAX_AGE_SEC = 26 * 3600  # 额度白天/夜晚各刷新一次；超 26h 按未知不装新鲜
HEARTBEAT_TTL_SEC = 600  # 与 workers.py/collector 10 分钟口径一致
# 稳定收口17 盲区修复：finished 登记无账报警自消掩盖欠账（路一收工，
# 「登记无账」即消失，欠账无人再点名）。reconcile 对 finished 且账本
# 无对应承诺的登记，在 finishedAt 起 24 小时窗内仍逐条报
# 「finished登记无账」不自消：24h 覆盖一整天巡检/补账滞后与额度
# 重置周期，窗外历史 finished 不逐条刷屏、只在结果字段计数明标
# （窗外不报≠已补账）。已有账本条目引用（已补账）不报；正规补登
# 已交付登记（id 以 backfill- 开头且 name/task 带「补登已交付」
# 标记双条件）不误报、计数明标，单有标记或单有前缀仍照报防自报洗白。
FINISHED_UNLEDGERED_WINDOW_SEC = 24 * 3600

STATUSES = ["待派", "在跑", "待审", "封驳返工", "完成", "阻塞", "未知"]
# 刑部条件1：封驳返工/阻塞不许直跳在跑（须重走 dispatch-prepare 置待派/可派），
# 阻塞没跑过不许直跳待审。
TRANSITIONS = {
    "待派": {"在跑", "阻塞", "未知"},
    "在跑": {"待审", "阻塞", "待派", "未知"},
    "待审": {"完成", "封驳返工", "阻塞"},
    "封驳返工": {"待派", "阻塞"},
    "阻塞": {"待派"},
    "完成": set(),
    # 未知不重派：update-status 不许迁出未知，只能 adjudicate 对账裁定。
    "未知": set(),
}
REQUIRED_FIELDS = ["id", "目标", "授权来源", "根目标及版本", "范围/保留项", "预算",
                   "验收", "负责席", "审查席", "状态", "下一动作", "巡检时间",
                   "证据路径", "创建时间", "更新时间"]
# 刑部条件6：入账必填非空（证据路径可后补，账本明标证据待补、转待审前补齐）。
REQUIRED_NONEMPTY = ["id", "目标", "授权来源", "根目标及版本", "范围/保留项",
                     "预算", "验收", "负责席", "审查席", "下一动作", "巡检时间"]
# 刑部条件5：席位/名册来源白名单，假目录/假名册拒绝（CLI 无放行开关）。
SEATS_WHITELIST = [REPO / "bots", Path.home() / "workspace" / "bots"]
ROSTER_WHITELIST = [REPO / "backend" / "data" / "agent-roster.json"]
DAILY_SPAWN_HARD_CAP = 50   # prepare/迁在跑的单日上限参数不许调高过此数
PREPARE_TIMEOUT_SEC = 120   # 注入/闸门子进程超时（刑部条件8）
CLAIM_STALE_SEC = 600       # 准备中 claim 超此秒数视为崩溃残留可接管


def _resolved(p):
    return Path(p).expanduser().resolve()


def seats_dir_allowed(p):
    return _resolved(p) in {_resolved(x) for x in SEATS_WHITELIST}


def roster_allowed(p):
    return _resolved(p) in {_resolved(x) for x in ROSTER_WHITELIST}


def file_sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_lock(raw):
    """写锁规范化（刑部条件7）：去 ./ 与尾斜杠、绝对路径转仓相对（仓外转
    ~/workspace 相对，再不行保留绝对）、折叠 ../ 与重复斜杠。比较键大小写
    不敏感（lock_key），父目录与子路径互斥（locks_conflict）。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    p = Path(s).expanduser()
    if p.is_absolute():
        rp = p.resolve() if p.exists() else Path(os.path.normpath(str(p)))
        for base in (REPO, Path.home() / "workspace"):
            try:
                s = str(rp.relative_to(base.resolve()))
                break
            except ValueError:
                continue
        else:
            s = str(rp)
    s = os.path.normpath(s.replace("\\", "/"))
    return "" if s == "." else s


def lock_key(raw):
    return normalize_lock(raw).casefold()


def locks_conflict(a, b):
    ka, kb = lock_key(a), lock_key(b)
    if not ka or not kb:
        return False
    return ka == kb or ka.startswith(kb + "/") or kb.startswith(ka + "/")


# ---------------------------------------------------------------- 暂停项目（唯一实现，relay 复用）
PAUSED_KEYWORDS = ["种种"]
PAUSED_PROJECT_IDS = {"secondchance", "zhongzhong"}
PAUSED_ID_FIELDS = ("项目", "项目id", "项目ID", "project", "project_id",
                    "projectId", "repo", "仓库")


def _norm_text(s):
    """暂停判定唯一规范化（is_paused/transition 共用，刑部审继续开发
    条件2）：全角 ASCII 转半角、小写、繁体「種」归一、去空白与分隔符。
    与 Rust claim::normalize_text 同口径，claim/prepare/refill/
    update/adjudicate 五入口同拦全角/繁体/空格变体。"""
    half = "".join(chr(ord(ch) - 0xFEE0) if "\uFF01" <= ch <= "\uFF5E"
                   else ch for ch in str(s))
    return "".join(ch for ch in half.lower().replace("種", "种")
                   if not ch.isspace() and ch not in "-_.,/\u00b7\u3001\u200b\u200c\u200d\u2060\u00ad\ufe0f\ufeff")


def _all_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield k
            yield from _all_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _all_strings(v)


def is_paused(item):
    """暂停项目判定唯一实现：结构化标识优先，其次全部文本字段与键名
    规范化（小写、去空白与 -/_、繁体歸一）匹配裸词/标识变体。宁误拦不漏放。"""
    if not isinstance(item, dict):
        return True
    for f in PAUSED_ID_FIELDS:
        v = item.get(f)
        if isinstance(v, str) and _norm_text(v) in PAUSED_PROJECT_IDS:
            return True
    for s_ in _all_strings(item):
        norm = _norm_text(s_)
        if any(_norm_text(k) in norm for k in PAUSED_KEYWORDS):
            return True
        if any(pid in norm for pid in PAUSED_PROJECT_IDS):
            return True
    return False


# ---------------------------------------------------------------- 独占领取凭据
def _token_hash(token):
    return hashlib.sha256(str(token or "").encode()).hexdigest()


def claim_of(item):
    c = item.get("领取") if isinstance(item, dict) else None
    return c if isinstance(c, dict) else {}


def claim_active(item, now):
    c = claim_of(item)
    exp = parse_time(c.get("expires_at"))
    return bool(c.get("token_hash")) and exp is not None and exp > now


def claim_expired(item, now):
    c = claim_of(item)
    exp = parse_time(c.get("expires_at"))
    return bool(c.get("token_hash")) and (exp is None or exp <= now)


def _check_claim_token(item, token, cid):
    c = claim_of(item)
    if not c.get("token_hash"):
        raise ValueError(f"承诺 {cid} 无领取记录，凭据校验拒绝，账本不变")
    if not token or _token_hash(token) != c["token_hash"]:
        raise ValueError(f"承诺 {cid} 领取凭据不符（token 错误/缺失），拒绝，账本不变")


def _trace(item, now, action, detail=""):
    item.setdefault("迁移留痕", []).append(
        {"at": fmt_time(now), "action": action, "detail": str(detail)[:500]})


def default_kill_switch(ledger_path):
    return Path(ledger_path).expanduser().parent / "execution-loop.kill"


def guard_block_reason(ledger_path, doc, now, kill_switch=None,
                       daily_spawn_limit=DAILY_SPAWN_HARD_CAP):
    """kill switch / 单日上限同查（刑部条件4）：prepare 与迁在跑共用。
    返回拦截原因字符串，None=放行。doc 为当前账本（读单日已派数）。"""
    if daily_spawn_limit is not None and int(daily_spawn_limit) > DAILY_SPAWN_HARD_CAP:
        return (f"单日 spawn 上限参数 {daily_spawn_limit} 超硬顶 "
                f"{DAILY_SPAWN_HARD_CAP}，拒绝调高护栏")
    kill = Path(kill_switch).expanduser() if kill_switch \
        else default_kill_switch(ledger_path)
    if kill.exists():
        return f"kill switch 生效（{kill} 存在）：只告警不派，人工确认后删该文件才恢复"
    if daily_spawn_limit is not None:
        day = now.astimezone(_tz()).date().isoformat()
        spawned = int((doc or {}).get("meta", {}).get("daily_spawn", {})
                      .get(day, 0))
        if spawned >= int(daily_spawn_limit):
            return (f"单日 spawn 上限已满：今日已派 {spawned} ≥ 上限 "
                    f"{daily_spawn_limit}，只告警不派（防烧额度凑假集群）")
    return None


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Asia/Shanghai")
    except Exception:
        return timezone(timedelta(hours=8))


def parse_time(s):
    """ISO 时刻/日期 -> aware datetime；解析不了返回 None。无时区按 +08。"""
    if not s:
        return None
    s = str(s).strip()
    try:
        if len(s) == 10:
            return datetime.fromisoformat(s).replace(tzinfo=_tz())
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=_tz())
    except ValueError:
        return None


def fmt_time(dt):
    return dt.astimezone(_tz()).isoformat(timespec="seconds")


def now_dt(override=None):
    if override:
        dt = parse_time(override)
        if dt is None:
            raise SystemExit(f"--now 不是 ISO 时刻：{override!r}")
        return dt
    return datetime.now(_tz())


# ---------------------------------------------------------------- 账本存取
class LedgerCorrupt(Exception):
    pass


def empty_ledger():
    doc = {"schema": "console-commitments/v1",
           "meta": {"daily_spawn": {}, "version": 0},
           "commitments": [], "batches": []}
    doc["meta"]["fingerprint"] = _ledger_fingerprint(doc)
    return doc


def _ledger_fingerprint(doc):
    # 指南落地4：batches 入指纹防手改/删批次洗白。仅当 doc 含 batches
    # 键时入 payload：旧账本无此键按旧口径验指纹兼容载入，首次机制
    # 写入由 mutate_ledger/adopt-legacy 迁移补 batches=[] 后重焊；
    # 已迁移账本删掉 batches 键后按旧口径复算与存指纹不符，载入拒绝。
    payload = {"version": int((doc.get("meta") or {}).get("version", 0)),
               "daily_spawn": (doc.get("meta") or {}).get("daily_spawn", {}),
               "commitments": doc.get("commitments", [])}
    if "batches" in doc:
        payload["batches"] = doc.get("batches")
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def _load_ledger(path):
    if not path.exists():
        return empty_ledger()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("commitments"), list):
            raise ValueError("账本形状不对（缺 commitments 列表）")
        if not isinstance(doc.get("meta", {}), dict):
            raise ValueError("账本形状不对（meta 不是对象）")
        if "batches" in doc and not isinstance(doc.get("batches"), list):
            raise ValueError("账本形状不对（batches 不是列表）")
        doc.setdefault("meta", {}).setdefault("daily_spawn", {})
        doc["meta"].setdefault("version", 0)
        try:
            version = int(doc["meta"].get("version", 0))
        except (TypeError, ValueError):
            raise ValueError("账本 meta.version 不是整数，拒绝运行待人工对账")
        fp = doc["meta"].get("fingerprint")
        nonempty = bool(doc["commitments"]) or version > 0 \
            or bool(doc["meta"].get("daily_spawn")) \
            or bool(doc.get("batches"))
        if nonempty and not (isinstance(fp, str) and fp.strip()):
            # 焊账本刑部审条件2：删 fingerprint 不能绕过手改检出静默重焊。
            raise ValueError(
                "非空账本缺 meta.fingerprint：疑似删指纹绕过手改检出，"
                "拒绝运行、不静默重焊；真旧账本须走 adopt-legacy 显式采纳"
                "（必填理由+审计留痕），人工核对后再采纳")
        if fp and fp != _ledger_fingerprint(doc):
            raise ValueError(
                "账本指纹不符：commitments.json 被绕过机制改动（手改/投影回写），"
                "唯一真相被污染，拒绝运行待人工对账裁定")
        return doc
    except Exception as e:
        bak = path.with_name(path.name + ".corrupt-" +
                             time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        try:
            bak.write_bytes(path.read_bytes())
            where = str(bak)
        except OSError:
            where = "(备份失败)"
        raise LedgerCorrupt(
            f"承诺账本损坏（{e}）：原文件已备份留证到 {where}，拒绝运行、"
            f"不静默覆盖；人工修复 {path} 后再跑")


class LedgerNoOp:
    """mutate_ledger 的 no-op 哨兵（稳定收口20 条件2）：fn 锁内复检
    发现无需变更时返回 LedgerNoOp(result)，mutate 不写文件、不涨
    meta.version、不重算指纹，直接回 result。锁/CAS/指纹校验仍在
    fn 执行前照常跑，不因 no-op 放松；fn 若已改 doc 又返回哨兵，
    改动随 doc 丢弃不落盘。"""
    __slots__ = ("result",)

    def __init__(self, result=None):
        self.result = result


def mutate_ledger(path, fn, expected_version=None, expected_fingerprint=None):
    """持锁读-改-原子写+CAS；fn 抛错则不写、账本不变。
    expected_version/fingerprint 与锁内真值不符拒绝覆盖（冲突不静默）。
    每次成功写 meta.version+1 并重算指纹（焊账本唯一真相）。
    fn 返回 LedgerNoOp(result) 则 no-op：不写不涨版，返回 result
    （并发首登记锁内复检命中走此路，防 version 膨胀造 CAS churn）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = _load_ledger(path)
        cur_v = int(doc["meta"].get("version", 0))
        cur_fp = doc["meta"].get("fingerprint") or _ledger_fingerprint(doc)
        if expected_version is not None and int(expected_version) != cur_v:
            raise ValueError(
                f"CAS 冲突拒绝覆盖：期望账本版本 {expected_version}，"
                f"锁内真值 {cur_v}，先重读对账再写，账本不变")
        if expected_fingerprint and expected_fingerprint != cur_fp:
            raise ValueError(
                "CAS 冲突拒绝覆盖：期望账本指纹与锁内真值不符，"
                "先重读对账再写，账本不变")
        result = fn(doc)
        if isinstance(result, LedgerNoOp):
            return result.result
        # 指南落地4 迁移：旧账本无 batches 键，首次机制写入补齐后
        # 指纹按含 batches 新口径重焊（此后删 batches 载入即拒）。
        doc.setdefault("batches", [])
        doc["meta"]["version"] = cur_v + 1
        doc["meta"]["fingerprint"] = _ledger_fingerprint(doc)
        doc["meta"]["updated_at"] = fmt_time(datetime.now(_tz()))
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:  # 目录 fsync，防崩溃丢替换（刑部建议项）
            dfd = os.open(str(path.parent), os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        return result


def read_ledger(path):
    path = Path(path)
    if not path.exists():
        return empty_ledger()
    lock_path = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        return _load_ledger(path)


def adopt_legacy_ledger(path, now, reason=""):
    """显式采纳无 fingerprint 的真旧账本（焊账本刑部审条件2）：必填理由，
    持锁核形后焊 version+1/fingerprint 并在 commitments-audit.jsonl 留痕。
    已焊指纹（相符无需采纳/不符疑手改）一律拒绝，不许借采纳洗白手改账本；
    默认载入永不静默采纳。审计在账本写入后追加（与 remove-test 同口径，
    崩溃窗口可能丢审计行，meta.adopted_legacy 亦留痕互证）。"""
    if not str(reason or "").strip():
        raise ValueError("adopt-legacy 须 --reason 写明采纳旧账本依据，账本不变")
    path = Path(path).expanduser()
    if not path.exists():
        raise ValueError(f"adopt-legacy 账本不存在：{path}，无可采纳")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            raise ValueError(f"adopt-legacy 账本不可解析（{e}），拒绝采纳，账本不变")
        if not isinstance(doc, dict) \
                or not isinstance(doc.get("commitments"), list) \
                or not isinstance(doc.get("meta", {}), dict) \
                or ("batches" in doc
                    and not isinstance(doc.get("batches"), list)):
            raise ValueError("adopt-legacy 账本形状不对（须含 commitments 列表），拒绝采纳")
        doc.setdefault("meta", {}).setdefault("daily_spawn", {})
        doc["meta"].setdefault("version", 0)
        try:
            prior_version = int(doc["meta"].get("version", 0))
        except (TypeError, ValueError):
            raise ValueError("adopt-legacy meta.version 不是整数，拒绝采纳，账本不变")
        fp = doc["meta"].get("fingerprint")
        if isinstance(fp, str) and fp.strip():
            if fp == _ledger_fingerprint(doc):
                raise ValueError("账本已焊 fingerprint 且相符，无需采纳，账本不变")
            raise ValueError(
                "账本 fingerprint 与内容不符（疑手改），拒绝借 adopt-legacy 洗白，"
                "须人工对账裁定，账本不变")
        doc.setdefault("batches", [])  # 采纳即迁移到含 batches 新口径
        doc["meta"]["version"] = prior_version + 1
        doc["meta"]["fingerprint"] = _ledger_fingerprint(doc)
        doc["meta"]["updated_at"] = fmt_time(now)
        doc["meta"]["adopted_legacy"] = {
            "at": fmt_time(now), "reason": str(reason),
            "prior_version": prior_version,
            "commitments": len(doc["commitments"])}
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        try:
            dfd = os.open(str(path.parent), os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        result = {"adopted": True, "ledger": str(path),
                  "prior_version": prior_version,
                  "version": doc["meta"]["version"],
                  "fingerprint": doc["meta"]["fingerprint"],
                  "commitments": len(doc["commitments"]),
                  "reason": str(reason)}
    audit = path.parent / "commitments-audit.jsonl"
    with open(audit, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": fmt_time(now), "action": "adopt-legacy",
                            **result}, ensure_ascii=False) + "\n")
    result["audit"] = str(audit)
    return result


def find_item(doc, cid):
    for it in doc["commitments"]:
        if it.get("id") == cid:
            return it
    return None


# ---------------------------------------------------------------- 家族/额度预检
def _norm_family(v):
    t = "".join(ch for ch in str(v or "").strip().lower()
                if not ch.isspace() and ch not in "-_/")
    for suf in ("连接", "family", "家族"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t


_PROVIDER_ALIASES = {
    "minimax": "minimax", "minimaxcode": "minimax", "minimaxm4": "minimax",
    "glm": "glm", "glm53": "glm", "zai": "glm", "zaiglm": "glm",
    "kimi": "kimi", "kimicode": "kimi",
    "opencodego": "opencode-go", "opencode": "opencode-go",
    "qoder": "qoder", "qodercn": "qoder-cn",
    "zcode": "zcode", "codex": "codex", "codexcli": "codex",
    "antigravity": "antigravity", "agy": "antigravity",
    "geminicli": "gemini-cli", "claudecode": "claude-code",
}


def _norm_provider(v):
    return _PROVIDER_ALIASES.get(_norm_family(v), _norm_family(v))


def _quota_remain(entry):
    """从 quota-live provider 条目提取真读剩余额度；(数值或None, 说明)。
    只认文件里真有的数：lanes remain_*_pct / raw limits remaining /
    remaining 类字段。任一真读为 0 即耗尽；无可读数返回 None（未知不编）。"""
    vals = []
    lanes = entry.get("lanes")
    if isinstance(lanes, list):
        for lane in lanes:
            if isinstance(lane, dict):
                for k in ("remain_week_pct", "remain_5h_pct", "remain_pct"):
                    v = lane.get(k)
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        vals.append(v)
    raw = entry.get("raw")
    data = raw.get("data") if isinstance(raw, dict) else None
    limits = data.get("limits") if isinstance(data, dict) else None
    if isinstance(limits, list):
        for lim in limits:
            if isinstance(lim, dict):
                v = lim.get("remaining")
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    vals.append(v)
    for k in ("remaining", "remain_pct", "remaining_pct", "balance"):
        v = entry.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.append(v)
    if not vals:
        return None, "quota-live 无可读剩余额度数"
    return min(vals), f"真读剩余最小值 {min(vals)}"



_BINDING_SEAT_ALIASES = {
    "工部一席": "gongbu-1", "工部二席": "gongbu-2",
    "中书一席": "zhongshu-1", "中书二席": "zhongshu-2",
    "兵部一席": "bingbu-1", "兵部二席": "bingbu-2",
    "吏部": "libu-li", "礼部": "libu-li2",
}
_FAMILY_KEY_ALIASES = {
    "glm": "glm", "minimax": "minimax", "kimi": "kimi", "codex": "codex",
    "antigravity": "antigravity", "反重力": "antigravity",
    "gemini": "antigravity", "googlegemini": "antigravity",
    "googlegemini（反重力）": "antigravity", "agy": "antigravity",
    "muse": "muse-host", "muse本体": "muse-host", "musehost": "muse-host",
    "claudecode": "claude-code", "geminicli": "gemini-cli",
}


def _family_key(v):
    t = _norm_family(v)
    return _FAMILY_KEY_ALIASES.get(t, _norm_provider(v))


def _raw_str_or_none(v):
    return v if isinstance(v, str) and v else None


def _age_fact(age_sec):
    """年龄秒事实化：正数向上取整、负数向下取整，使 >上限/<-300 边界
    与原浮点判定同侧（Python 纯判定与 Rust 同吃整数事实）。"""
    import math
    return math.ceil(age_sec) if age_sec > 0 else math.floor(age_sec)


def _bindings_facts(seat_bindings, now):
    """席位绑定真相源事实提取（副作用只读文件）：状态/指纹状态/生成
    年龄/席位最小字段。指纹复算与生成端共用 bindings_fingerprint
    （防漂移，留 Python）；判定在 _seat_binding_decide 与 Rust
    prepare::binding_codes 单判定。返回 (facts, meta)，meta 供
    detail/报错文案（路径/指纹/时刻），不送子进程。"""
    spath = Path(seat_bindings).expanduser()
    meta = {"source": str(seat_bindings), "fingerprint": None,
            "generatedAt": None, "age_sec": None, "error_type": None}
    facts = {"state": "ok", "fingerprintState": None,
             "generatedAgeSec": None, "seats": []}
    try:
        doc = json.loads(spath.read_text(encoding="utf-8"))
    except FileNotFoundError:
        facts["state"] = "missing"
        return facts, meta
    except (OSError, ValueError) as e:
        facts["state"] = "unreadable"
        meta["error_type"] = type(e).__name__
        return facts, meta
    seats = doc.get("seats") if isinstance(doc, dict) else None
    if not isinstance(seats, list) or not seats:
        facts["state"] = "bad_structure"
        return facts, meta
    fp = doc.get("fingerprint")
    meta["fingerprint"] = fp if isinstance(fp, str) else None
    if not isinstance(fp, str) or not fp.strip():
        facts["fingerprintState"] = "missing"
    elif fp != bindings_fingerprint(doc):
        facts["fingerprintState"] = "mismatch"
    else:
        facts["fingerprintState"] = "ok"
    gen = parse_time(doc.get("generatedAt"))
    if gen is not None:
        age = ((now or now_dt()) - gen).total_seconds()
        facts["generatedAgeSec"] = _age_fact(age)
        meta["generatedAt"] = fmt_time(gen)
        meta["age_sec"] = round(age)
    for seat in seats:
        if not isinstance(seat, dict):
            continue
        verified_at = seat.get("verifiedAt")
        verified_at_ok = bool(str(verified_at or "").strip()) \
            and parse_time(verified_at) is not None
        facts["seats"].append({
            "slug": _raw_str_or_none(seat.get("slug")),
            "role": _raw_str_or_none(seat.get("role")),
            "family": seat.get("family") if isinstance(
                seat.get("family"), str) else "",
            "channel": _raw_str_or_none(seat.get("channel")),
            "claimedProvider": _raw_str_or_none(
                seat.get("claimedProvider")),
            "verificationStatus": _raw_str_or_none(
                seat.get("verificationStatus")),
            "bindingVerified": seat.get("bindingVerified") is True,
            "verifiedAtOk": verified_at_ok,
            "_verifiedAt": verified_at if verified_at_ok else None,
            "_bindingVerifiedRaw": seat.get("bindingVerified"),
        })
    return facts, meta


def _seat_binding_decide(owner, reviewer, och, rch, ofam_raw, rfam_raw,
                         facts, meta):
    """绑定真相源一致性 Python 原判定（与 Rust prepare::binding_codes
    同口径同顺序；生产单判定在 Rust）：返回 ([(机器码, 原因)], detail)。拦：真相源缺失/损坏/
    过期、指纹缺失或复算不符、family 字段与通道推导家族不一致、
    席位解析不到、绑定缺失、入账通道/家族与真相源不一致、负责与
    审查家族冲突。核实状态只认三字段自洽，不自洽按未核实明标
    不升级；逐席未核实只在 detail 明标，不冒充已验、也不单独拦。"""
    coded, detail = [], {"source": meta["source"], "seats": {},
                         "unverified": [], "inconsistent": []}
    state = facts["state"]
    if state == "missing":
        return [("bindings_missing",
                 f"绑定缺失：席位绑定真相源不存在（{meta['source']}），"
                 "先跑 seat_bindings.py generate 生成，不凭入账自报放行")], detail
    if state == "unreadable":
        return [("bindings_unreadable",
                 "绑定缺失：席位绑定真相源不可读/不可解析"
                 f"（{meta['error_type'] or '未知错误'}），不凭入账自报放行")], detail
    if state == "bad_structure":
        return [("bindings_bad_structure",
                 "绑定缺失：席位绑定真相源结构不对（缺 seats 列表），"
                 "不凭入账自报放行")], detail
    detail["fingerprint"] = meta["fingerprint"]
    if facts["fingerprintState"] == "missing":
        coded.append(("fingerprint_missing",
                      "绑定真相源指纹缺失：fingerprint 缺失/为空，"
                      "疑手改或删指纹绕检出；重跑 seat_bindings.py "
                      "generate 后再派，不凭入账自报放行"))
    elif facts["fingerprintState"] == "mismatch":
        coded.append(("fingerprint_mismatch",
                      "绑定真相源指纹不符：复算指纹与文件内 fingerprint "
                      "不一致，疑手改真相源；重跑 seat_bindings.py "
                      "generate 后再派，不凭入账自报放行"))
    age = facts["generatedAgeSec"]
    if age is None:
        coded.append(("generated_at_missing",
                      "绑定真相源缺 generatedAt，绑定年龄不可判定，不放行"))
    else:
        detail["generatedAt"] = meta["generatedAt"]
        detail["age_sec"] = meta["age_sec"]
        if age < -300:
            coded.append(("generated_in_future",
                          "绑定真相源 generatedAt 在未来，绑定不可信，不放行"))
        elif age > QUOTA_MAX_AGE_SEC:
            coded.append(("generated_stale",
                          f"绑定真相源已 {age/3600:.1f} 小时未重新生成"
                          f"（>{QUOTA_MAX_AGE_SEC//3600} 小时），旧绑定不装现状；"
                          "重跑 seat_bindings.py generate 后再派"))
    seats = facts["seats"]
    by_slug = {x["slug"]: x for x in seats if x["slug"]}
    by_role = {}
    for x in seats:
        by_role.setdefault(x["role"], []).append(x)

    def resolve(label, name, chan):
        name = str(name or "").strip()
        if name in by_slug:
            return by_slug[name]
        if _BINDING_SEAT_ALIASES.get(name) in by_slug:
            return by_slug[_BINDING_SEAT_ALIASES[name]]
        cands = by_role.get(name) or []
        if len(cands) == 1:
            return cands[0]
        if len(cands) > 1:
            hit = [c for c in cands
                   if _norm_provider(c.get("claimedProvider")
                                     or c.get("channel")) == chan]
            if len(hit) == 1:
                return hit[0]
            coded.append((
                "seat_unresolved",
                f"绑定缺失：{label} {name} 为双席部门，真相源内"
                f"{[str(c.get('slug')) + '=' + str(c.get('claimedProvider')) for c in cands]}"
                f" 无一与入账通道 {chan or '（缺失）'} 唯一对应，"
                "席位不明确不猜（入账写明一席/二席或 slug）"))
            return None
        coded.append((
            "seat_unresolved",
            f"绑定缺失：{label} {name or '（空）'} 不在席位绑定"
            "真相源 14 席内，无法核绑定，不放行"))
        return None

    resolved = {}
    for label, name, chan, fam_raw in (
            ("负责席", owner, och, ofam_raw),
            ("审查席", reviewer, rch, rfam_raw)):
        seat = resolve(label, name, chan)
        if seat is None:
            continue
        resolved[label] = seat
        claimed = seat.get("claimedProvider") or seat.get("channel")
        raw_status = seat.get("verificationStatus")
        binding_verified = seat.get("bindingVerified") is True
        verified_at_ok = seat.get("verifiedAtOk") is True
        status = "已核实" if (raw_status == "已核实" and binding_verified
                              and verified_at_ok) else "未核实"
        status_inconsistent = (
            (raw_status == "已核实" and status != "已核实")
            or (binding_verified and raw_status != "已核实")
            or (verified_at_ok and not binding_verified))
        detail["seats"][label] = {
            "slug": seat.get("slug"), "role": seat.get("role"),
            "family": seat.get("family") or None, "channel": claimed,
            "verificationStatus": status,
            "bindingVerified": binding_verified,
            "verifiedAt": seat.get("_verifiedAt")}
        if status_inconsistent:
            note = (f"{label} {seat.get('slug')} 状态字段与证据不一致："
                    f"verificationStatus={raw_status!r}/"
                    f"bindingVerified={seat.get('_bindingVerifiedRaw')!r}/"
                    f"verifiedAt={seat.get('_verifiedAt')!r}，按未核实明标不升级")
            detail["inconsistent"].append(note)
            detail["unverified"].append(note)
        elif status != "已核实":
            detail["unverified"].append(
                f"{label} {seat.get('slug')} 绑定未核实"
                "（无合格真测回执，档案自报不升级）")
        if not claimed:
            coded.append((
                "binding_channel_missing",
                f"绑定缺失：{label} {seat.get('slug')} 真相源内"
                "无绑定通道，不放行"))
            continue
        if seat.get("channel") and seat.get("claimedProvider") and \
                _norm_provider(seat["channel"]) != \
                _norm_provider(seat["claimedProvider"]):
            coded.append((
                "channel_field_inconsistent",
                f"字段不一致：{label} {seat.get('slug')} 真相源 channel="
                f"{seat['channel']} ≠ claimedProvider="
                f"{seat['claimedProvider']}，字段自相矛盾不放行"))
        derived_family = PROVIDER_FAMILY.get(_norm_provider(claimed))
        if derived_family is not None:
            if _family_key(seat.get("family")) != _family_key(derived_family):
                coded.append((
                    "family_field_inconsistent",
                    f"家族字段不一致：{label} {seat.get('slug')} 真相源 "
                    f"family={seat.get('family') or '（空）'} 与通道 "
                    f"{claimed} 推导家族 {derived_family} 不一致，"
                    "字段自相矛盾不放行"))
        elif seat.get("family"):
            coded.append((
                "family_field_inconsistent",
                f"家族字段不一致：{label} {seat.get('slug')} 通道 {claimed} "
                f"不在家族映射表内，family={seat['family']} 无从推导，"
                "不猜家族不放行"))
        if chan and _norm_provider(claimed) != chan:
            coded.append((
                "binding_channel_mismatch",
                f"绑定不一致：{label} {seat.get('slug')} 真相源通道 "
                f"{claimed} ≠ 入账通道 {chan}，自报对不上不放行"))
        if fam_raw and _family_key(fam_raw) != _family_key(claimed):
            coded.append((
                "binding_family_mismatch",
                f"家族不一致：{label} {seat.get('slug')} 真相源家族 "
                f"{seat.get('family') or claimed} ≠ 入账家族 {fam_raw}，"
                "自报对不上不放行"))
    o_seat, r_seat = resolved.get("负责席"), resolved.get("审查席")
    if o_seat is not None and r_seat is not None:
        if o_seat.get("slug") and o_seat.get("slug") == r_seat.get("slug"):
            coded.append((
                "same_seat_slug",
                f"负责席与审查席同席（真相源解析同为 "
                f"{o_seat.get('slug')}），施工与审查不重叠不满足"))
        o_claimed = o_seat.get("claimedProvider") or o_seat.get("channel")
        r_claimed = r_seat.get("claimedProvider") or r_seat.get("channel")
        if o_claimed and r_claimed and \
                _family_key(o_claimed) == _family_key(r_claimed):
            coded.append((
                "binding_family_conflict",
                f"家族冲突：负责席 {o_seat.get('slug')} 与审查席 "
                f"{r_seat.get('slug')} 真相源家族相同"
                f"（{o_seat.get('family') or o_claimed}），审查须不同家族"))
    return coded, detail


def _sanitize_json_numbers(obj):
    """事实净化: NaN/Infinity 不是合法 JSON 数, 送 Rust 会畸形
    fail-closed 而 Python 判定另算 (矩阵抓到); 提取端统一置 None
    (按无可读数处理, 两侧同吃净化后事实, 方向 fail-safe)。"""
    import math
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, dict):
        return {k: _sanitize_json_numbers(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json_numbers(v) for v in obj]
    return obj


def _sanitize_provider_entry(entry):
    if not isinstance(entry, dict):
        return entry
    out = _sanitize_json_numbers(entry)
    provider = out.get("provider")
    if provider and not isinstance(provider, str):
        # Python 判定 _norm_provider 本就 str() 化; 提取端先 str 化
        # 使 Rust 只认字符串同口径 (123/True/列表等畸形 provider)。
        out["provider"] = str(provider)
    return out


def _quota_facts(quota_live, now):
    """quota-live 事实提取（副作用只读文件）：状态/stale/读数年龄/
    providers 清单（净化后）。判定在 Rust 单判定，Python 原判定仅回滚/矩阵。"""
    qpath = Path(quota_live).expanduser() if quota_live else DEFAULT_QUOTA_LIVE
    meta = {"source": str(qpath), "fetched_at": None, "age_sec": None,
            "error_type": None}
    facts = {"state": "ok", "stale": False, "fetchedAgeSec": None,
             "providers": []}
    try:
        doc = json.loads(qpath.read_text(encoding="utf-8"))
    except FileNotFoundError:
        facts["state"] = "missing"
        return facts, meta
    except (OSError, ValueError) as e:
        facts["state"] = "unreadable"
        meta["error_type"] = type(e).__name__
        return facts, meta
    if not isinstance(doc, dict) or not isinstance(doc.get("providers"), list):
        facts["state"] = "bad_structure"
        return facts, meta
    facts["providers"] = [_sanitize_provider_entry(e)
                           for e in doc["providers"]]
    facts["stale"] = doc.get("stale") is True
    fetched = parse_time(doc.get("fetched_at") or doc.get("generatedAt"))
    if fetched is not None:
        age = ((now or now_dt()) - fetched).total_seconds()
        facts["fetchedAgeSec"] = _age_fact(age)
        meta["fetched_at"] = fmt_time(fetched)
        meta["age_sec"] = round(age)
    return facts, meta


def _precheck_item_facts(item):
    """承诺条目预检相关原始字段事实化（不规范化，规范化判定两侧同做）。"""
    def raw(v):
        return v if isinstance(v, str) else (str(v) if v else "")
    return {
        "owner": raw(item.get("负责席")),
        "reviewer": raw(item.get("审查席")),
        "ownerFamilyRaw": raw(item.get("负责家族")
                              or item.get("施工家族") or ""),
        "reviewerFamilyRaw": raw(item.get("审查家族") or ""),
        "ownerChannelRaw": raw(item.get("负责通道")
                               or item.get("施工通道") or ""),
        "reviewerChannelRaw": raw(item.get("审查通道") or ""),
    }


def _family_quota_decide(item_facts, quota_facts, quota_meta,
                         bindings_facts, bindings_meta):
    """家族/额度预检 Python 原判定（与 Rust prepare::family_quota_precheck
    同口径同顺序；prepare/refill 生产单判定在 Rust，本函数供 relay
    入口/回滚/矩阵）：返回 (ok, [(机器码, 原因)], detail)。核负责/
    审查不同席、家族齐全且不同、通道齐全非 Codex、绑定真相源
    一致性、quota-live 真读 ok 且剩余>0 未过期；查不到不编数。
    bindings_facts=None 为未传真相源（detail 明标未验，不拦）。"""
    coded, detail = [], {}
    owner = item_facts["owner"].strip()
    reviewer = item_facts["reviewer"].strip()
    if not owner or not reviewer:
        coded.append(("owner_reviewer_missing",
                      "负责席/审查席缺失，无法核施工与审查不同席"))
    elif owner == reviewer:
        coded.append(("owner_reviewer_same",
                      f"负责席与审查席同席（{owner}），施工与审查不重叠不满足"))
    ofam_raw = item_facts["ownerFamilyRaw"]
    rfam_raw = item_facts["reviewerFamilyRaw"]
    ofam, rfam = _norm_family(ofam_raw), _norm_family(rfam_raw)
    if not ofam or not rfam:
        coded.append(("family_missing",
                      "家族信息缺失（须入账负责家族与审查家族），不猜家族"))
    elif ofam == rfam:
        coded.append(("family_same",
                      f"负责家族与审查家族相同（{ofam_raw}），审查须不同家族"))
    detail["负责家族"], detail["审查家族"] = ofam_raw, rfam_raw
    och_raw = item_facts["ownerChannelRaw"]
    rch_raw = item_facts["reviewerChannelRaw"]
    och, rch = _norm_provider(och_raw), _norm_provider(rch_raw)
    detail["负责通道"], detail["审查通道"] = och_raw, rch_raw
    if not och or not rch:
        coded.append(("channel_missing",
                      "通道信息缺失（须入账负责通道与审查通道），额度无从真读"))
        return False, coded, detail
    codex = False
    for label, ch in (("负责通道", och), ("审查通道", rch)):
        if ch == "codex":
            coded.append(("codex_channel", f"{label}为 Codex，禁走 Codex 通道"))
            codex = True
    if codex:
        return False, coded, detail
    if bindings_facts is not None:
        b_coded, b_detail = _seat_binding_decide(
            item_facts["owner"], item_facts["reviewer"], och, rch,
            ofam_raw, rfam_raw, bindings_facts, bindings_meta)
        coded.extend(b_coded)
        detail["seat_bindings"] = b_detail
    else:
        detail["seat_bindings"] = {"source": None,
                                   "note": "未传真相源路径，本次未验绑定"}
    detail["quota_source"] = quota_meta["source"]
    qstate = quota_facts["state"]
    if qstate == "missing":
        coded.append(("quota_missing",
                      f"额度未知：quota-live 不存在（{quota_meta['source']}），"
                      "查不到不编数"))
        return False, coded, detail
    if qstate == "unreadable":
        coded.append(("quota_unreadable",
                      "额度未知：quota-live 不可读/不可解析"
                      f"（{quota_meta['error_type'] or '未知错误'}）"))
        return False, coded, detail
    if qstate == "bad_structure":
        coded.append(("quota_bad_structure",
                      "额度未知：quota-live 结构不对（缺 providers 列表）"))
        return False, coded, detail
    if quota_facts["stale"] is True:
        coded.append(("quota_stale",
                      "额度未知：quota-live 明标 stale，旧读数不装新鲜"))
        return False, coded, detail
    age = quota_facts["fetchedAgeSec"]
    if age is None:
        coded.append(("quota_fetched_missing",
                      "额度未知：quota-live 缺 fetched_at，读数年龄不可判定"))
        return False, coded, detail
    detail["quota_fetched_at"] = quota_meta["fetched_at"]
    detail["quota_age_sec"] = quota_meta["age_sec"]
    if age < -300:
        coded.append(("quota_fetched_future",
                      "额度未知：quota-live fetched_at 在未来，读数不可信"))
        return False, coded, detail
    if age > QUOTA_MAX_AGE_SEC:
        coded.append(("quota_fetched_stale",
                      f"额度未知：quota-live 读数已 {age/3600:.1f} 小时未刷新"
                      f"（>{QUOTA_MAX_AGE_SEC//3600} 小时），旧数不装现状"))
        return False, coded, detail
    by_provider = {}
    for entry in quota_facts["providers"]:
        if isinstance(entry, dict) and entry.get("provider"):
            by_provider[_norm_provider(entry["provider"])] = entry
    for label, ch in (("负责通道", och), ("审查通道", rch)):
        entry = by_provider.get(ch)
        if entry is None:
            coded.append(("provider_missing",
                          f"额度未知：{label} {ch} 不在 quota-live 真读清单内"))
            continue
        if entry.get("ok") is not True:
            coded.append(("provider_not_ok",
                          f"额度未知：{label} {ch} quota-live ok≠true"
                          "（待注册/未读到），不编数"))
            continue
        remain, note = _quota_remain(entry)
        detail[f"{label}额度"] = note
        if remain is None:
            coded.append(("remain_unknown", f"额度未知：{label} {ch} {note}"))
        elif remain <= 0:
            coded.append(("remain_exhausted",
                          f"额度耗尽：{label} {ch} {note}≤0，不派发"))
    return not coded, coded, detail


def family_quota_precheck(item, quota_live=None, now=None,
                          seat_bindings=None):
    """派发前家族/额度预检（可判定，查不到不编数）。

    返回 (ok, reasons, detail)。事实提取（读 quota-live/绑定真相源）
    与纯判定分离：prepare/refill 生产路径判定为 Rust 单判定；
    本入口供 relay 巡检调用，仍 Python 判定（未迁，残余明标），
    口径与 Rust 同表。seat_bindings 给
    路径时验绑定真相源；不传为旧调用兼容、detail 明标未验绑定。
    额度数字只来自 quota-live 文件。"""
    quota_facts, quota_meta = _quota_facts(quota_live, now)
    if seat_bindings:
        bindings_facts, bindings_meta = _bindings_facts(seat_bindings, now)
    else:
        bindings_facts, bindings_meta = None, None
    ok, coded, detail = _family_quota_decide(
        _precheck_item_facts(item), quota_facts, quota_meta,
        bindings_facts, bindings_meta)
    return ok, [msg for _code, msg in coded], detail


def worker_ids_of(item):
    raw = item.get("登记id") or item.get("id")
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    return [str(raw)] if raw else []


# ---------------------------------------------------------------- 账本命令
def add_item(path, fields, now):
    # 刑部条件6：核心字段逐项非空，缺项逐条点名；证据路径可后补但明标。
    missing = [k for k in REQUIRED_NONEMPTY
               if not str(fields.get(k) or "").strip()]
    if missing:
        extra = ("；无授权来源的自生任务不进承诺账本/自动派发队列（审批默认开）"
                 if "授权来源" in missing else "")
        raise ValueError("入账必填字段缺失拒绝入账，缺：" + "、".join(missing)
                         + extra)
    if parse_time(fields.get("巡检时间")) is None:
        raise ValueError(f"巡检时间不可解析拒绝入账：{fields.get('巡检时间')!r}"
                         "（须 ISO 时刻，如 2026-12-19T06:00:00+08:00）")
    if fields.get("状态", "待派") not in STATUSES:
        raise ValueError(f"状态非法：{fields.get('状态')!r}，须为 {'/'.join(STATUSES)}")
    if fields.get("状态", "待派") not in ("待派", "阻塞"):
        raise ValueError("新承诺只能入账为待派/阻塞：在跑须经 dispatch-prepare "
                         "双过+登记后迁移，待审/完成须走状态机留痕，不许跳步入账")

    def apply(doc):
        if find_item(doc, fields["id"]):
            raise ValueError(f"账本 id 重复：{fields['id']}（同 id 不覆盖旧承诺）")
        item = {k: fields.get(k, "") for k in REQUIRED_FIELDS}
        locks = []
        for lk in fields.get("写锁", []):
            nl = normalize_lock(lk)
            if nl and nl not in locks:
                locks.append(nl)
        item.update({
            "优先级": fields.get("优先级", 100),
            "依赖": fields.get("依赖", []),
            "写锁": locks,
            "待批准": bool(fields.get("待批准", False)),
            "负责家族": fields.get("负责家族", fields.get("施工家族", "")),
            "审查家族": fields.get("审查家族", ""),
            "负责通道": fields.get("负责通道", fields.get("施工通道", "")),
            "审查通道": fields.get("审查通道", ""),
            "登记id": fields.get("登记id", ""),
            "可派": False,
            "阻塞原因": fields.get("阻塞原因", ""),
            "开路自动入账": bool(fields.get("开路自动入账", False)),
            "任务书": "",
            "任务书指纹": "",
            "准备席位": [],
            "准备时刻": "",
            "准备中": "",
            "曾在跑": False,
            "领取": "",
            "迁移留痕": [{"at": fmt_time(now), "action": "入账",
                          "detail": f"状态={item.get('状态')}"
                          + ("；开路自动入账，待 prepare 双过/独审，"
                             "勿重复派发" if fields.get("开路自动入账")
                             else "")}],
            "审查回执": "",
            "证据待补": not str(fields.get("证据路径") or "").strip(),
            "创建时间": fmt_time(now),
            "更新时间": fmt_time(now),
        })
        doc["commitments"].append(item)
        return dict(item)
    return mutate_ledger(path, apply)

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
AUTO_LEDGER_MARK = "开路自动入账，待 prepare 双过/独审，勿重复派发"
_FN_OWNER = {"工部": "工部一席", "兵部": "兵部一席", "刑部": "刑部",
             "门下": "门下", "尚书": "尚书", "吏部": "吏部",
             "户部": "户部", "礼部": "礼部", "中书": "中书",
             "太子": "太子", "Muse": "Muse", "监督席": "尚书",
             "监督": "尚书"}


def _owner_for_fn(fn, seat=0):
    fn = str(fn or "").strip()
    try:
        seat = int(seat or 0)
    except (TypeError, ValueError):
        seat = 0
    if fn in ("工部", "兵部") and seat == 2:
        return fn + "二席"
    if fn == "中书" and seat == 2:
        return "中书二席"
    if fn in _FN_OWNER:
        return _FN_OWNER[fn]
    # 复合/未知 fn（如 刑部独立审查）：含刑部按刑部、含门下按门下，
    # 其余原样作负责席（登记信息，不编造席位），审查席另行防自审。
    if "刑部" in fn:
        return "刑部"
    if "门下" in fn:
        return "门下"
    return fn or "未明标部门（开路自动入账默认值，待派活方补正）"


def ensure_worker_commitment(path, wid, name, fn, task, now, seat=0):
    """确保账本有绑定登记id=wid 的承诺，幂等。返回 dict：
    created=True 新建阻塞条目；created=False 已有绑定不重复建
    （含同 id 重登记）；已有条目状态完成/未知、或开路自动入账条目
    的登记快照 name/fn/task 与本次登记不一致（同 id 换任务/换 fn
    静默绑旧承诺，稳定收口20 条件1）时带 warning 明标，不静默当
    没事。账本 id 冲突（AUTO-<wid> 已被非绑定条目占用）
    抛 ValueError 大声失败，不覆盖不洗白。"""
    wid = str(wid or "").strip()
    if not wid:
        raise ValueError("ensure-worker 缺登记id，拒绝入账")
    name = str(name or "").strip() or wid
    fn = str(fn or "").strip()
    task = str(task or "").strip() or "未明标任务（开路自动入账默认值）"

    def _existing(doc):
        for item in doc["commitments"]:
            if wid in worker_ids_of(item):
                out = {"ok": True, "created": False, "existing": True,
                       "worker_id": wid, "commitment_id": item.get("id"),
                       "status": item.get("状态"),
                       "auto_ledger": bool(item.get("开路自动入账"))}
                warnings = []
                if item.get("状态") in ("完成", "未知"):
                    warnings.append(
                        f"已有绑定承诺 {item.get('id')} 状态="
                        f"{item.get('状态')}，同 id 重登记未新建："
                        "须核是同活续跑还是新活误用旧 id，"
                        "新活请换登记id或走 adjudicate 对账，勿重复派发")
                # 条件1：自动入账条目比对登记快照，同 id 换 name/fn/
                # task 不许静默绑旧承诺（目标/负责席/审查席仍旧快照，
                # 含工部改刑部审查席仍刑部的自审形）。非自动条目无
                # 快照不强比（维持完成/未知 warning）。
                snap = item.get("自动入账登记")
                if item.get("开路自动入账") and isinstance(snap, dict):
                    cur = {"name": name, "fn": fn, "task": task}
                    diffs = [
                        f"{k} 旧快照「{str(snap.get(k) or '').strip()}」"
                        f"vs 本次「{cur[k]}」"
                        for k in ("name", "fn", "task")
                        if str(snap.get(k) or "").strip() != cur[k]]
                    if diffs:
                        warnings.append(
                            f"同 id 重登记与开路自动入账登记快照不一致"
                            f"（{'；'.join(diffs)}），未新建、账本目标/"
                            "负责席/审查席仍为旧登记快照：须核是同活"
                            "续跑还是新活误用旧 id，新活请换登记id或"
                            "走 adjudicate 对账处置，勿重复派发")
                if warnings:
                    out["warning"] = "；".join(warnings)
                return out
        return None

    # 快路径只读：重复登记不写账本、不涨 version 制造 CAS  churn。
    hit = _existing(read_ledger(path))
    if hit:
        return hit
    owner = _owner_for_fn(fn, seat)
    reviewer = "门下" if owner == "刑部" else "刑部"
    fields = {
        "id": f"AUTO-{wid}",
        "目标": f"{task}（登记 {wid}「{name}」[{fn or '未明标部门'}]"
                "开路自动入账）",
        "授权来源": "开路自动入账（派活方登记触发，非新增授权；"
                    "原授权以派活任务书为准，待派活方核对补正）",
        "根目标及版本": "未明标（开路自动入账默认值，待派活方补正）",
        "范围/保留项": "以派活任务书为准（开路自动入账默认值，"
                       "未核范围/保留项，待派活方补正）",
        "预算": "未明标（开路自动入账默认值，不新增费用授权，待补正）",
        "验收": "待 prepare 双过+独立审回执（开路自动入账默认值，"
                "待派活方补正验收标准）",
        "负责席": owner, "审查席": reviewer, "状态": "阻塞",
        "下一动作": AUTO_LEDGER_MARK + "；派活方核对授权/范围/预算/"
                    "验收并补家族通道后跑 dispatch-prepare，登记真"
                    "在跑后迁在跑，收工迁待审送独审；登记已 "
                    "finished 的走 adjudicate 对账处置",
        "巡检时间": fmt_time(now + timedelta(hours=24)),
        "证据路径": "", "登记id": wid, "开路自动入账": True,
        "阻塞原因": AUTO_LEDGER_MARK,
    }

    def apply(doc):
        hit2 = _existing(doc)  # 锁内复检：并发首登记只建一条
        if hit2:
            # 条件2：复检命中走 no-op 不写不涨版（原照常写使 8 路
            # 并发首登记 version=8 造 CAS churn）；锁/CAS/指纹不放松。
            return LedgerNoOp(hit2)
        if find_item(doc, fields["id"]):
            raise ValueError(
                f"账本 id {fields['id']} 已被非绑定条目占用，"
                f"开路自动入账拒绝覆盖（登记 {wid} 无账，须人工对账）")
        # 复用 add_item 的字段组装口径需在同一把锁内完成，故此处
        # 按同表组装（REQUIRED_FIELDS+补满字段），不另起形状。
        item = {k: fields.get(k, "") for k in REQUIRED_FIELDS}
        item.update({
            "优先级": 100, "依赖": [], "写锁": [], "待批准": False,
            "负责家族": "", "审查家族": "",
            "负责通道": "", "审查通道": "",
            "登记id": wid, "可派": False,
            "阻塞原因": AUTO_LEDGER_MARK,
            "开路自动入账": True,
            "自动入账登记": {"id": wid, "name": name, "fn": fn,
                             "task": task, "at": fmt_time(now)},
            "任务书": "", "任务书指纹": "", "准备席位": [],
            "准备时刻": "", "准备中": "", "曾在跑": False,
            "领取": "",
            "迁移留痕": [{"at": fmt_time(now), "action": "入账",
                          "detail": "状态=阻塞；" + AUTO_LEDGER_MARK}],
            "审查回执": "", "证据待补": True,
            "创建时间": fmt_time(now), "更新时间": fmt_time(now),
        })
        doc["commitments"].append(item)
        return {"ok": True, "created": True, "existing": False,
                "worker_id": wid, "commitment_id": item["id"],
                "status": "阻塞", "auto_ledger": True,
                "owner": owner, "reviewer": reviewer,
                "note": AUTO_LEDGER_MARK}
    return mutate_ledger(path, apply)



def _receipt_path(receipt):
    p = Path(str(receipt)).expanduser()
    if p.is_file():
        return p
    if not p.is_absolute() and (REPO / p).is_file():
        return REPO / p
    return None


def _validate_review_receipt(receipt):
    """刑部复审条件1：回执须非空文件、JSON 可解析、含 schema/result 字段。
    schema 须为 console-receipt/v1，result 须为非空字符串（刑部改法原文只定
    含字段，未定 result 枚举，不自创枚举误拦真回执）。返回错误串，空串=合格。
    只验形态不验内容真伪（审查是否真独立仍靠回执来源与刑部确认）。"""
    if not str(receipt or "").strip():
        return "无审查回执"
    p = _receipt_path(receipt)
    if p is None:
        return f"审查回执路径不存在（{receipt!r}）"
    try:
        text = p.read_text(encoding="utf-8")
    except Exception as e:
        return f"审查回执读不了（{e}）：{receipt!r}"
    if not text.strip():
        return f"审查回执为空文件（{receipt!r}），空回执不算审查"
    try:
        doc = json.loads(text)
    except Exception as e:
        return f"审查回执坏 JSON 不可解析（{e}）：{receipt!r}"
    if not isinstance(doc, dict):
        return f"审查回执 JSON 非对象（{receipt!r}），须含 schema/result 字段"
    if doc.get("schema") != "console-receipt/v1":
        return (f"审查回执 schema 不合格（{doc.get('schema')!r}，"
                f"须 console-receipt/v1）：{receipt!r}")
    if not isinstance(doc.get("result"), str) or not doc["result"].strip():
        return f"审查回执缺 result 字段或为空（{receipt!r}）"
    return ""


_SEAT_ALIASES = {"xingbu": "刑部", "menxia": "门下", "gongbu": "工部",
                 "bingbu": "兵部", "libu": "吏部", "hubu": "户部",
                 "libu-rites": "礼部"}


def _receipt_binding(receipt, cid=None, reviewer=None):
    """回执绑定校验（焊账本刑部审附带观察）：回执含 task_id/commitment_id/id
    时须与承诺 id 对应，含 seat/reviewer/审查席 时须与审查席对应（slug 别名
    归一）；缺失不拒绝但返回明标未绑定的留痕注记。返回 (错误串, 留痕注记)。"""
    err = _validate_review_receipt(receipt)
    if err:
        return err, ""
    doc = json.loads(_receipt_path(receipt).read_text(encoding="utf-8"))
    bound = []
    for key in ("task_id", "commitment_id", "承诺id", "id"):
        v = doc.get(key)
        if isinstance(v, str) and v.strip():
            if cid and v.strip() != str(cid):
                return (f"审查回执绑定不符：回执 {key}={v.strip()!r} 与承诺 "
                        f"{cid} 不对应，任意回执不许完成任意条目，拒绝"), ""
            bound.append(f"承诺id={v.strip()}")
            break
    for key in ("seat", "reviewer", "review_seat", "审查席"):
        v = doc.get(key)
        if isinstance(v, str) and v.strip():
            seat = _SEAT_ALIASES.get(v.strip().lower(), v.strip())
            if reviewer and seat != str(reviewer).strip():
                return (f"审查回执绑定不符：回执 {key}={v.strip()!r} 与审查席 "
                        f"{reviewer} 不对应，拒绝"), ""
            bound.append(f"审查席={seat}")
            break
    if len(bound) == 2:
        return "", "回执绑定已核（" + "、".join(bound) + "）"
    missing = "承诺id" if not any(b.startswith("承诺id") for b in bound) else "审查席"
    return "", (f"回执未完全绑定（缺{missing}绑定"
                + (f"，已核{'、'.join(bound)}" if bound else "，无 task_id/seat")
                + "，明标未绑定）")


def _receipt_verdict_blob(receipt):
    doc = json.loads(_receipt_path(receipt).read_text(encoding="utf-8"))
    return str(doc.get("verdict") or "") + " " + str(doc.get("result") or "")


# 回执结论关键词口径（刑部审继续开发条件1，三处同改）：否定/条件词
# 优先于「通过」子串——「未通过/没通过/不予通过/尚未通过/有条件通过」
# 不得洗白迁完成；对称面「未封驳」等否定封驳不得误迁封驳返工。
# 英文同理：not pass/conditional 不算通过，not reject 不算封驳。
# 暂缓/延期/待定类同理只阻通过不算封驳（推进批小修，枚举漏网收口）。
# 全角转半角+小写后匹配（ＰＡＳＳ/pass/PASS 同口径），pass 须词界
# （password/compass 不算通过）。与 Rust transition::verdict_passes/
# verdict_rejects 同表同序，矩阵对照逐例比机器码。
_VERDICT_PASS_BLOCKERS = (
    "封驳", "封駁", "不通过", "不通過", "未通过", "未通過", "没通过",
    "沒通過", "不予通过", "不予通過", "尚未通过", "尚未通過", "未能通过",
    "未能通過", "无法通过", "無法通過", "暂未通过", "暫未通過", "不得通过",
    "不得通過", "拒绝通过", "拒絕通過", "有条件", "有條件", "附条件",
    "附條件", "带条件", "帶條件",
    # 暂缓类 (推进批小修): 暂缓/延期/待定既非无条件通过、也非封驳,
    # 只进通过阻断表、不进封驳表——「暂缓通过」不得洗白迁完成,
    # 也不得误迁封驳返工。与 Rust VERDICT_PASS_BLOCKERS 同表同序。
    "暂缓", "暫緩", "暂不", "暫不", "暂定", "暫定", "延期", "延後",
    "延后", "推迟", "推遲", "搁置", "擱置", "缓议", "緩議", "待定",
    "待审", "待審", "待复审", "待復審", "待复核", "待復核",
    "fail", "reject", "conditional", "not pass", "never pass",
    "deferred", "defer", "pending", "postponed", "on hold", "on-hold")
_VERDICT_REJECT_KEYWORDS = (
    "封驳", "封駁", "不通过", "不通過", "未通过", "未通過", "没通过",
    "沒通過", "不予通过", "不予通過", "尚未通过", "尚未通過", "未能通过",
    "未能通過", "无法通过", "無法通過", "暂未通过", "暫未通過",
    "拒绝通过", "拒絕通過",
    "fail", "reject", "not pass", "never pass")
_VERDICT_NEGATED_REJECT = (
    "尚未封驳", "尚未封駁", "未被封驳", "未被封駁", "不予封驳", "不予封駁",
    "未封驳", "未封駁", "没封驳", "沒封駁", "非封驳", "非封駁", "无封驳",
    "無封駁", "不封驳", "不封駁",
    "not reject", "no reject", "never reject",
    "not fail", "no fail", "never fail")


def _verdict_norm(blob):
    return "".join(chr(ord(ch) - 0xFEE0) if "\uFF01" <= ch <= "\uFF5E"
                   else ch for ch in str(blob or "")).lower()


def _verdict_has_pass_word(norm):
    """英文 pass 词界匹配：pass/passed/passes/passing 算，password/
    compass 不算（与 Rust 同逻辑）。"""
    start = 0
    while True:
        i = norm.find("pass", start)
        if i < 0:
            return False
        prev_ok = i == 0 or not ("a" <= norm[i - 1] <= "z")
        rest = norm[i + 4:]
        if prev_ok:
            if not rest or not ("a" <= rest[0] <= "z"):
                return True
            for suf in ("ed", "es", "ing"):
                if rest.startswith(suf):
                    tail = rest[len(suf):]
                    if not tail or not ("a" <= tail[0] <= "z"):
                        return True
        start = i + 1


def _verdict_passes(blob):
    """结论明示无条件通过：无否定/条件/封驳词，且含通过/pass。"""
    norm = _verdict_norm(blob)
    if any(k in norm for k in _VERDICT_PASS_BLOCKERS):
        return False
    return "通过" in norm or "通過" in norm or _verdict_has_pass_word(norm)


def _verdict_rejects(blob):
    """结论明示封驳/不通过：先剔否定封驳短语（未封驳等），再查封驳词；
    「有条件通过」不算封驳。"""
    norm = _verdict_norm(blob)
    for k in _VERDICT_NEGATED_REJECT:
        norm = norm.replace(k, "")
    return any(k in norm for k in _VERDICT_REJECT_KEYWORDS)


def _receipt_passes(receipt, cid=None, reviewer=None):
    """迁完成验结论（焊账本刑部审条件1）：格式+绑定合格且结论明示通过、
    非封驳/不通过，才算审过。返回错误串，空串=通过。"""
    err, _note = _receipt_binding(receipt, cid, reviewer)
    if err:
        return err
    blob = _receipt_verdict_blob(receipt)
    if not _verdict_passes(blob):
        return (f"审查回执结论非通过（非无条件通过：{blob[:80]}），未通过/有条件"
                "通过/封驳均不算审过，拒绝晋升")
    return ""


def _receipt_rejects(receipt, cid=None, reviewer=None):
    """迁封驳返工验结论（焊账本刑部审条件1对称面）：结论须明示封驳/不通过，
    通过回执拒绝迁封驳。返回错误串，空串=封驳结论成立。"""
    err, _note = _receipt_binding(receipt, cid, reviewer)
    if err:
        return err
    blob = _receipt_verdict_blob(receipt)
    if _verdict_rejects(blob):
        return ""
    return (f"审查回执结论未明示封驳/不通过（{blob[:80]}），"
            "通过/有条件通过/未封驳回执不许迁封驳返工，拒绝")


# ---------------------------------------------------------------- 状态迁移 Rust 单判定
# 补位续批B：transition-check 单判定（迁移表/未知出口/回执结论/暂停
# 全拦/终态），update-status/adjudicate 锁内写账本前调用，Python 只
# 提取事实，任一拒绝账本不变；其余护栏（迁在跑登记/指纹/额度、待审
# 证据、回执形态与绑定）仍 Python。_transition_reject_reason 仅供
# 回滚与矩阵对照。
# 暂停口径（条件2 定版）：update 全迁拦，adjudicate 只许限迁阻塞/完成
# 关闭出口（理由+证据+通过回执）；规范化只走 _norm_text 单一实现
# （全角已并入 is_paused），claim/prepare/refill/transition 同口径。
# 二进制缺失/超时/输出畸形按
# claim-check 口径 fail-closed 并明标回滚法；TRANSITION_RUST_CHECK=0
# 回滚纯 Python（降级运行非等价，返回值/留痕明标 disabled，限时应急）。
TRANSITION_RUST_TIMEOUT_SEC = 5  # 锁内子进程超时（同 claim-check）


def _transition_paused(fields):
    """fields 为全部字符串键值对，键名与值都扫（同 Rust is_paused_fields）。
    规范化只走 _norm_text 单一实现（全角已并入，条件2），与 is_paused
    同口径，不再另立一套。"""
    keywords = ("种种", "secondchance", "zhongzhong")
    return any(k in _norm_text(text)
               for pair in fields for text in pair for k in keywords)


def _receipt_verdict_or_none(receipt):
    """回执形态合格才给结论串（verdict+result），缺失/不合格给 None；
    形态与绑定细节仍由 _receipt_binding 在原护栏报错。"""
    if _validate_review_receipt(receipt):
        return None
    return _receipt_verdict_blob(receipt)


def _transition_reject_reason(mode, frm, to, fields, receipt_verdict):
    """Python 状态迁移原判定（与 Rust transition::transition_check 同
    口径同顺序）：返回 (机器码, 拒绝原因)，None=可迁移。单判定后仅供
    TRANSITION_RUST_CHECK=0 回滚与矩阵对照。"""
    if mode not in ("update-status", "adjudicate"):
        return ("invalid_mode",
                f"迁移入口非法：{mode!r}，只许 update-status/adjudicate，账本不变")
    frm_s, to_s = str(frm or "").strip(), str(to or "").strip()
    if frm_s not in STATUSES or to_s not in STATUSES:
        return ("invalid_status",
                f"状态非法：{frm!r} → {to!r}，须为 {'/'.join(STATUSES)}，账本不变")
    paused = _transition_paused(fields)
    # 暂停关闭出口定版（刑部审继续开发条件2 方案ii）：暂停条目唯一出口
    # 是 adjudicate 限迁阻塞/完成，且须理由+证据（adjudicate 入口必填）
    # +通过回执（下方 receipt 判定）；update-status 全拦，adjudicate
    # 迁待派/待审等一律 paused。解除暂停本身仍只许绽令改条目。
    paused_exit = paused and mode == "adjudicate" and to_s in ("阻塞", "完成")
    if paused and not paused_exit:
        return ("paused",
                "暂停项目全拦：属暂停项目，update-status 全迁拦、"
                "adjudicate 只许限迁阻塞/完成关闭出口（理由+证据+通过"
                "回执），账本不变")
    if frm_s == "完成":
        return ("terminal", "已完成（终态）不可迁：终态拒绝迁移，账本不变")
    if mode == "update-status":
        if frm_s == "未知":
            return ("unknown_only_adjudicate",
                    "未知不重派：状态=未知，update-status 不许迁出，"
                    "只能 adjudicate 对账裁定，账本不变")
        if to_s not in TRANSITIONS.get(frm_s, set()):
            allowed = "/".join(sorted(TRANSITIONS.get(frm_s, set()))) \
                or "无（终态）"
            return ("illegal_transition",
                    f"非法状态迁移拒绝：{frm_s} → {to_s} 不允许"
                    f"（{frm_s} 只许 → {allowed}），账本不变")
    else:
        if to_s not in ("待派", "待审", "阻塞", "完成"):
            return ("adjudicate_target_invalid",
                    f"裁定目标非法：{to_s}，只许 待派/待审/阻塞/完成，账本不变")
        if to_s != "完成" and frm_s != "未知" and not paused_exit:
            return ("adjudicate_only_from_unknown",
                    f"裁定迁{to_s}只许从未知：状态={frm_s}，"
                    "常规迁移走 update-status，账本不变")
    if (to_s == "完成" or paused_exit) and not (
            receipt_verdict is not None
            and _verdict_passes(receipt_verdict)):
        return ("receipt_not_passed",
                "拒绝迁完成/暂停关闭：审查回执结论未明示无条件通过"
                "（未通过/有条件通过/封驳/无合格回执均不算），"
                "审过才算完成，账本不变")
    if to_s == "封驳返工" and not (
            receipt_verdict is not None
            and _verdict_rejects(receipt_verdict)):
        return ("receipt_not_rejected",
                "拒绝迁封驳返工：审查回执结论未明示封驳/不通过"
                "（或无合格回执），通过回执不许迁封驳，账本不变")
    return None


def _rust_transition_check(mode, frm, to, fields, receipt_verdict):
    """Rust transition-check --stdin 单判定（锁内调用，超时 5s）。

    返回 ("ok"|"disabled", None) 或 ("rejected", (机器码, Rust 拒绝原因))；
    二进制缺失/不可执行/超时/输出畸形一律 fail-closed 抛 ValueError
    并明标回滚开关。TRANSITION_RUST_CHECK=0 关闭回滚纯 Python。
    只送入口/起止状态/全部字符串键值对/回执结论串，不送 token 与文件路径，
    子进程 stdout/stderr 原文不进报错（只取结构化 code/error 并截断）。"""
    if os.environ.get("TRANSITION_RUST_CHECK") == "0":
        return "disabled", None
    payload = {"mode": str(mode or ""), "from": str(frm or ""),
               "to": str(to or ""),
               "fields": [list(pair) for pair in fields],
               "receiptVerdict": receipt_verdict}
    bin_path = os.environ.get("CONSOLE_CORE_BIN") or str(
        REPO / "backend" / "core-rust" / "target" / "release" / "console-core")
    rollback = ("回滚法：TRANSITION_RUST_CHECK=0 关闭 Rust 校验走纯 Python"
                "（返回值/留痕明标 rustCheck=disabled，降级非等价）")

    def fail_closed(detail):
        raise ValueError(
            f"Rust transition-check 不可用（{detail}），fail-closed 拒绝迁移，"
            f"账本不变；{rollback}")

    try:
        # ensure_ascii=True: 孤代理转义后子进程可解析 (同 claim-check)。
        payload_text = json.dumps(payload, ensure_ascii=True)
    except Exception as e:
        fail_closed(f"事实序列化异常 {type(e).__name__}")
    try:
        proc = subprocess.run(
            [bin_path, "transition-check", "--stdin"],
            input=payload_text,
            text=True, capture_output=True,
            timeout=TRANSITION_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        fail_closed(f"子进程超时 {TRANSITION_RUST_TIMEOUT_SEC}s")
    except OSError as e:
        fail_closed(f"二进制缺失/不可执行 {bin_path}（{type(e).__name__}）")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        fail_closed(f"输出畸形非 JSON（rc={proc.returncode}）")
    if not isinstance(out, dict) or not isinstance(out.get("ok"), bool):
        fail_closed(f"输出畸形缺 ok 布尔（rc={proc.returncode}）")
    if out["ok"] and proc.returncode == 0:
        return "ok", None
    if not out["ok"] and proc.returncode == 1:
        return "rejected", (str(out.get("code") or "unknown")[:64],
                             str(out.get("error") or "（Rust 未给原因）")[:300])
    fail_closed(f"输出与退出码矛盾（ok={out['ok']} rc={proc.returncode}）")


def _transition_single_check(item, cid, mode, to, receipt):
    """锁内 Rust transition-check 单判定（补位续批B全量矩阵零不一致
    后由双判定切换）：Python 只提取事实（全部字符串键值对/回执结论
    串），判定（迁移表/未知出口/回执结论/暂停/终态）唯一来源 Rust；
    回执形态/绑定细节仍 Python 护栏报错。TRANSITION_RUST_CHECK=0
    回滚 Python 原判定并明标降级非等价。返回 "ok"|"disabled"。
    receipt 为已解析的回执路径（update 取参数或条目存量，
    adjudicate 取参数）。事实提取异常 fail-closed 拒绝账本不变。"""
    try:
        fields = list(_string_pairs(item))
        verdict = _receipt_verdict_or_none(receipt) \
            if to in ("完成", "封驳返工") or mode == "adjudicate" else None
    except Exception as e:
        raise ValueError(
            f"transition 事实提取异常（{type(e).__name__}），fail-closed "
            "拒绝迁移，账本不变；回滚法：TRANSITION_RUST_CHECK=0 关闭 "
            "Rust 单判定走纯 Python（降级非等价）")
    # 回执形态/绑定细节留 Python 报错：拒绝时附上，不丢空文件/坏
    # JSON/schema/result/绑定不符等具体原因（结论判定本身归 Rust）。
    receipt_detail = ""
    if to in ("完成", "封驳返工") or (
            mode == "adjudicate" and to == "阻塞" and is_paused(item)):
        receipt_detail = _receipt_binding(
            receipt, cid, item.get("审查席"))[0]
    detail_note = (f"；Python 回执形态/绑定校验：{receipt_detail}"
                   if receipt_detail else "")
    rust_check, rust_reject = _rust_transition_check(
        mode, item.get("状态"), to, fields, verdict)
    if rust_check == "disabled":
        py_reject = _transition_reject_reason(
            mode, item.get("状态"), to, fields, verdict)
        if py_reject:
            raise ValueError(
                f"拒绝迁移：承诺 {cid} [{py_reject[0]}] {py_reject[1]}"
                "（TRANSITION_RUST_CHECK=0 回滚纯 Python，降级非等价）"
                + detail_note)
        return "disabled"
    if rust_check == "rejected":
        code, msg = rust_reject
        raise ValueError(
            f"Rust transition-check 拒绝迁移：承诺 {cid} [{code}] {msg}"
            + detail_note)
    return rust_check


def _transition_check_note(rust_check):
    return ("transition判定=rust单判定" if rust_check == "ok" else
            "transition判定=disabled（TRANSITION_RUST_CHECK=0 回滚纯 "
            "Python，降级非等价）")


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
LEARNING_SCAN_TIMEOUT_SEC = 30


def _learning_scan_disabled(flag_off):
    if flag_off:
        return True
    return os.environ.get("LEARNING_AUTO_SCAN", "").strip().lower() in (
        "0", "off", "false", "no")


def _append_jsonl(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _learning_auto_scan(ledger_path, cid, to, now, trigger=None,
                        store=None, flag_off=False):
    """收尾后触发 scan；永不抛错（失败留痕报警，不阻断已落盘迁移）。"""
    if _learning_scan_disabled(flag_off):
        return {"triggered": False, "disabled": True,
                "note": "学习扫描开关已关（--no-learning-scan/"
                        "LEARNING_AUTO_SCAN=0），未生成草稿"}
    explicit_store = store or os.environ.get("LEARNING_STORE") or None
    is_prod = _resolved(ledger_path) == _resolved(DEFAULT_LEDGER)
    if trigger is None:
        trigger = is_prod or bool(explicit_store)
    if not trigger:
        return {"triggered": False,
                "note": "非生产账本且未显式给 --learning-store，"
                        "不灌生产候选区（自测/演练隔离）"}
    store_path = (Path(explicit_store).expanduser() if explicit_store
                  else REPO / "backend" / "data" / "learning")
    source = f"execution:{cid}→{to}"
    cmd = [sys.executable, str(HERE / "learning_loop.py")]
    if explicit_store:
        cmd += ["--store", str(store_path)]
    cmd += ["scan", "--author", "learning-scan",
            "--trigger-source", source]
    row = {"at": fmt_time(now), "commitment": cid, "to": to,
           "source": source, "store": str(store_path)}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=LEARNING_SCAN_TIMEOUT_SEC, cwd=str(REPO))
        if p.returncode != 0:
            raise RuntimeError(
                f"learning_loop scan exit {p.returncode}："
                f"{(p.stderr or p.stdout).strip()[:500]}")
        scan = json.loads(p.stdout.strip().splitlines()[-1])
    except Exception as e:  # 失败不阻断迁移，但必须留痕报警不静默
        row.update({"ok": False, "error": f"{type(e).__name__}: {e}"})
        alarm = store_path / "learning-alarms.jsonl"
        try:
            _append_jsonl(alarm, row)
        except OSError:
            alarm = store_path.parent / "learning-alarms.jsonl"
            try:
                _append_jsonl(alarm, row)
            except OSError as e2:
                alarm = None
                row["alarm_write_error"] = str(e2)
        print(f"⚠ 学习扫描自动触发失败（账本迁移已落盘不回滚）：{cid}→{to} "
              f"{row['error']}；报警留痕 {alarm or '写入失败见结果'}，"
              "须人工补跑 learning_loop.py scan", file=sys.stderr)
        return {"triggered": True, "ok": False, "error": row["error"],
                "alarm": str(alarm) if alarm else None,
                "note": "迁移不阻断；草稿未生成，补跑 scan 后指纹去重不重复"}
    row.update({"ok": True,
                "created_pending": scan.get("created_pending", []),
                "duplicates": scan.get("duplicates", []),
                "skipped": scan.get("skipped", []),
                "malformed_receipts": scan.get("malformed_receipts", [])})
    trace = store_path / "learning-triggers.jsonl"
    try:
        _append_jsonl(trace, row)
    except OSError as e:
        trace = None
        row["trace_write_error"] = str(e)
    return {"triggered": True, "ok": True,
            "created_pending": row["created_pending"],
            "duplicates": row["duplicates"],
            "skipped": row["skipped"],
            "malformed_receipts": row["malformed_receipts"],
            "trace": str(trace) if trace else None,
            "note": "只产 pending 草稿，未自动落盘记忆/未自动审；"
                    "独立审后吏部 routine 回填"}



def update_status(path, cid, to, now, next_action=None, evidence=None,
                  reason=None, worker_id=None, patrol=None,
                  workers_path=None, review_receipt=None,
                  kill_switch=None,
                  daily_spawn_limit=DAILY_SPAWN_HARD_CAP,
                  claim_token=None, learning_trigger=None,
                  learning_store=None, no_learning_scan=False,
                  quota_live=None, seat_bindings=None,
                  review_capacity=3):
    """状态迁移硬校验（刑部条件1/3/4），全部在账本锁内复检，拒绝账本不变：
    →在跑：可派=True、任务书指纹未变、准备当日有效、登记真在跑（心跳≤10分）、
    kill/单日上限未拦、非待批准；→待审：曾在跑且证据非空；
    →完成：审查回执结论明示通过（封驳回执拒绝）；→封驳返工：回执结论明示
    封驳/不通过（通过回执拒绝）；回执绑定 task_id/seat 有则校验、缺则留痕
    明标未绑定；且证据非空（焊账本刑部审条件1）。"""
    if to not in STATUSES:
        raise ValueError(f"状态非法：{to!r}，须为 {'/'.join(STATUSES)}")
    if patrol is not None and parse_time(patrol) is None:
        raise ValueError(f"巡检时间不可解析拒绝：{patrol!r}")
    # 交卷 queue 额度事实锁外预读（稳定收口7 条件1）：quota-live/
    # seat-bindings 只读一次，锁内只用已读 doc+预读事实纯计算
    # reserve_assessment，不在 mutate_ledger 锁内重读账本/quota
    # 文件、不递归调用写账路径。读不到/stale 由预检 fail-closed。
    _reserve_shared = None
    if to in ("完成", "待审"):
        _reserve_shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        cur = item.get("状态")
        # 补位续批B：锁内 Rust transition-check 单判定（迁移表/未知
        # 出口/回执结论/暂停全拦/终态），Python 只提取事实+其余护栏
        # （迁在跑登记/指纹、待审证据、回执形态与绑定）；任一拒绝
        # 账本不变。未知/非法迁移/暂停不再 Python 重判。
        rust_check = _transition_single_check(
            item, cid, "update-status", to,
            review_receipt or item.get("审查回执", ""))
        if to == "未知" and not str(reason or "").strip():
            raise ValueError(
                f"拒绝迁未知：承诺 {cid} 须 --reason 写明未知原因"
                "（如发送结果未知），账本不变")
        eff_evidence = evidence if evidence is not None \
            else item.get("证据路径", "")
        if to == "在跑":
            if claim_active(item, now):
                _check_claim_token(item, claim_token, cid)
            elif claim_expired(item, now):
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 领取租约已过期，须先 claim 回收重领"
                    "再凭新 token 迁在跑，账本不变")
            if item.get("待批准"):
                raise ValueError(f"拒绝迁在跑：承诺 {cid} 待批准，审批默认开，账本不变")
            if not item.get("可派"):
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 未过 dispatch-prepare（可派≠True），"
                    "不许绕包装器直迁在跑；先跑 dispatch-prepare 注入+闸门双过，账本不变")
            task = Path(str(item.get("任务书") or "")).expanduser()
            if not task.is_file() or not item.get("任务书指纹") \
                    or file_sha256(task) != item["任务书指纹"]:
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 可派已失效（任务书缺失或 prepare 后"
                    "被改动，指纹不一致），须重跑 dispatch-prepare，账本不变")
            prep_at = parse_time(item.get("准备时刻"))
            if prep_at is None or prep_at.astimezone(_tz()).date() \
                    != now.astimezone(_tz()).date():
                raise ValueError(
                    f"拒绝迁在跑：承诺 {cid} 可派已过期（准备时刻 "
                    f"{item.get('准备时刻')!r} 非当日），须重跑 dispatch-prepare，账本不变")
            blocked = guard_block_reason(path, doc, now, kill_switch,
                                         daily_spawn_limit)
            if blocked:
                raise ValueError(f"拒绝迁在跑：{blocked}，账本不变")
            wpath = Path(workers_path).expanduser() if workers_path \
                else DEFAULT_WORKERS
            workers, werr = load_workers(wpath)
            wid = worker_id or (worker_ids_of(item) or [cid])[0]
            w = next((x for x in (workers or []) if x.get("id") == wid), None)
            if werr or w is None or worker_state(w, now) != "running":
                raise ValueError(
                    f"拒绝迁在跑：登记 id {wid} 在 workers-live 非真在跑"
                    f"（{werr or ('无此登记' if w is None else '状态=' + worker_state(w, now) + ' 心跳=' + str(w.get('heartbeatAt')))}），"
                    "须先登记且心跳≤10分钟再回账在跑，账本不变")
        if to == "待审":
            if not item.get("曾在跑"):
                raise ValueError(
                    f"拒绝迁待审：承诺 {cid} 从未在跑（曾在跑≠True），"
                    "没跑过不许进待审，账本不变")
            if not str(eff_evidence or "").strip():
                raise ValueError(
                    f"拒绝迁待审：承诺 {cid} 证据路径为空（入账时明标待补），"
                    "先用 --evidence 补证据路径，账本不变")
        binding_note = ""
        if to in ("完成", "封驳返工"):
            receipt = review_receipt or item.get("审查回执", "")
            # 回执结论判定归 Rust 单判定（回滚时 Python 原判定同判）；
            # 此处只验形态与绑定 task_id/seat（焊账本刑部审条件1）。
            rerr, binding_note = _receipt_binding(
                receipt, cid, item.get("审查席"))
            if rerr:
                raise ValueError(
                    f"拒绝迁{to}：承诺 {cid} {rerr}，须 --review-receipt 给"
                    "独立审查回执（非空、JSON 可解析、schema=console-receipt/v1、"
                    "result 非空，且结论"
                    + ("明示通过" if to == "完成" else "明示封驳/不通过")
                    + "），账本不变")
            if not str(eff_evidence or "").strip():
                raise ValueError(
                    f"拒绝迁{to}：承诺 {cid} 证据路径为空，账本不变")
        item["状态"] = to
        item["更新时间"] = fmt_time(now)
        _trace(item, now, f"update-status {cur}→{to}",
               (reason or "") + (f"；{binding_note}" if binding_note else "")
               + f"；{_transition_check_note(rust_check)}")
        if to in ("待审", "完成", "封驳返工", "阻塞", "未知"):
            item["领取"] = ""  # 领取凭据随阶段结束失效（留痕在迁移留痕）
        if next_action is not None:
            item["下一动作"] = next_action
        if evidence is not None:
            item["证据路径"] = evidence
            item["证据待补"] = not str(evidence or "").strip()
        if patrol is not None:
            item["巡检时间"] = patrol
        if worker_id is not None:
            item["登记id"] = worker_id
        if review_receipt is not None:
            item["审查回执"] = review_receipt
        if to == "阻塞":
            item["阻塞原因"] = reason or item.get("阻塞原因") or "未写明（巡检点名）"
            item["可派"] = False
        elif cur == "阻塞":
            item["阻塞原因"] = ""
        if to in ("待审", "完成", "封驳返工"):
            item["可派"] = False
        if to == "在跑":
            item["可派"] = False
            item["曾在跑"] = True
            day = now.astimezone(_tz()).date().isoformat()
            daily = doc["meta"].setdefault("daily_spawn", {})
            daily[day] = int(daily.get(day, 0)) + 1
            item["派发日期"] = day
        result = dict(item)
        result["rustCheck"] = rust_check
        result["engine"] = "rust" if rust_check == "ok" else "python"
        result["degraded"] = rust_check != "ok"
        # 批次完成自动补位闸（2026-12-19 断档教训）：交卷/迁完成同轮
        # 算队列储备，目标未完成且无在跑无可派储备即在结果里大声警告，
        # 汇报前必须先入账至少一批待派储备，不许交完就停等追问。
        # 稳定收口7 条件1：与 refill-plan 同一预检真口径（额度/家族/
        # 依赖/锁/审查容量/claim/暂停/待批准/kill/单日上限），锁内只用
        # 已读 doc+锁外预读 quota/bindings 事实纯计算；额度全挡时
        # reserve_needed/warning 不静默，quota 读不到/stale fail-closed。
        if to in ("完成", "待审"):
            _unf = [str(i.get("id")) for i in doc["commitments"]
                    if i.get("状态") != "完成" and not is_paused(i)]
            _run = sum(1 for i in doc["commitments"]
                       if i.get("状态") == "在跑" and not is_paused(i))
            _pend = sum(1 for i in doc["commitments"]
                        if i.get("状态") == "待派" and not is_paused(i)
                        and not i.get("待批准"))
            _kill = Path(kill_switch).expanduser() if kill_switch \
                else default_kill_switch(path)
            _assess = reserve_assessment(
                doc, _run, now, kill_on=_kill.exists(),
                shared=_reserve_shared,
                review_capacity=review_capacity,
                daily_spawn_limit=daily_spawn_limit)
            result["queue"] = {
                "ledger_running": _run,
                "ledger_pending": _pend,
                "unfinished_ids": _unf,
                "target_reserve_batches": 1,
                **_assess}
            if _assess["reserve_needed"]:
                result["queue_reserve_warning"] = (
                    "队列断档警告：本批交完后目标仍未完成（"
                    + "、".join(_unf) + "）但无在跑、无可派储备（"
                    + (f"名义待派池 {_assess['nominal_pool_count']} 条"
                       "全被挡，挡因见 queue.skipped"
                       if _assess["reserve_blocked"] else "待派池空")
                    + "，refill 预检真口径）；"
                    "汇报完成前必须先生成至少一批待派储备入账并派发"
                    "（全被挡则拆可做子项/等额度重置明标/更新阻塞并报绽），"
                    "不许交完就停")
            elif _assess["reserve_blocked"]:
                result["queue_reserve_warning"] = (
                    "下一批储备全被挡警告：" + _assess["warning"])
        return result
    result = mutate_ledger(path, apply)
    if to in ("完成", "封驳返工"):
        result["learning_scan"] = _learning_auto_scan(
            path, cid, to, now, trigger=learning_trigger,
            store=learning_store, flag_off=no_learning_scan)
    return result


def update_fields(path, cid, now, reason=None, next_action=None,
                  patrol=None, block_reason=None, owner=None, reviewer=None,
                  owner_family=None, owner_channel=None,
                  reviewer_family=None, reviewer_channel=None,
                  expected_version=None, expected_fingerprint=None):
    """原地更新下一动作/巡检/阻塞原因/负责审查席及家族通道（稳定收口13，
    刑部条件4）：阻塞条目不必迁待派或手改账本即可更新。全部校验在
    mutate_ledger 锁内，任一拒绝 fn 抛错不写、账本不变；CAS 走
    mutate_ledger 的 expected_version/expected_fingerprint。
    护栏：reason 必填非空、至少一个字段、各字段 strip 后非空、patrol
    可解析、block_reason 仅状态=阻塞、无实际变化拒绝；完成/未知拒绝
    （未知只许 adjudicate）、暂停条目拒绝且更新后副本（含留痕）变暂停
    也拒绝（is_paused 前后双查，防借改字段洗掉/引入暂停关键词）。
    改负责席仅待派/阻塞、非曾在跑、无活跃 claim，且须同批给
    owner_family+owner_channel；改审查席仅待派/阻塞/在跑/封驳返工，
    须同批给 reviewer_family+reviewer_channel；家族/通道单独变更
    视同改席、同受状态限制。席位/家族/通道任一变更后负责席≠审查席、
    负责家族≠审查家族（任一家族为空拒绝改席类变更）、通道禁 codex，
    并清可派/准备时刻/任务书指纹/准备席位（与 prepare 失败收尾同
    口径，保留任务书路径），旧 prepare 失效须重跑 dispatch-prepare。
    返工（刑部审稳定收口13封驳）：席位/家族/通道比较在本函数内强
    规范化——_norm_text 全角转半角+小写+去分隔符，家族叠加
    _FAMILY_KEY_ALIASES/_PROVIDER_ALIASES 别名表（反重力/gemini/
    antigravity、智谱/zai/glm、moonshot/kimi 等同族），通道规范化后
    含 codex 子串即拒（Ｃｏｄｅｘ/openai-codex 等变体同拦），席位按
    别名表 slug 集合判同席（工部={gongbu-1,gongbu-2}，与
    gate-dispatch SEAT_NAME_TO_SLUGS 同口径）。不动共享 _norm_family
    （prepare/quota 与 Rust 单判定口径），故无 Rust 矩阵牵连。暂停
    双查用未截断 detail 构造副本，长 reason 尾部暂停词同样拒绝。
    返工2（刑部复审封驳）：_strong_norm 内加繁→简映射（席位/家族
    别名表用字全量核：書門禮戶審關譜連體種，其余中下尚吏兵刑工
    太子星辰大地美把清言月之暗面反重力省席部深求接家族本繁简同形
    无须映射；中書/門下/禮部/戶部/尚書/審美把關/智譜清言/連接同判），
    NFKD 分解后去 Cf 格式符（含 U+2063）/Cc 控制符/组合标记
    Mn·Mc·Me（含 U+0301，预组合 ó 同归一）及空白填充符，家族补
    「清言」→glm。仅比较用、不改落账原值。
    返工3（刑部再复审封驳）：_seat_slugs 精确键优先（工部一席/
    工部二席等表内形不变、不同席口径不破），未命中依次剥后缀
    「一席」「二席」「席」再查别名（礼部一席→礼部、审美把关席→
    审美把关、反重力席→反重力、星辰席→星辰），剥后命中才取
    slug、仍未命中维持原 slug；异体映射补戸→户、関/闗→关、
    闁→门，并全量自查席位/家族用字异体补淸→清、闇→暗、
    尙→尚、蓆→席（繁简/日式新字体/常用异体同判，如戸部/
    審美把関/闁下/尙書/淸言/月之闇面/礼部一蓆），其余用字
    繁简同形，冷僻异体按残余记录不无限追。"""
    import copy
    import unicodedata

    # 繁体/日式新字体/常用异体 -> 简体（仅席位/家族词表用字全量
    # 自查：戶戸、關関闗、門闁、禮、書、審、譜、連、體、種、
    # 淸、闇、尙、蓆；其余用字繁简同形，冷僻异体残余不追）。
    _trad_to_simp = str.maketrans({
        "書": "书", "門": "门", "闁": "门", "禮": "礼", "戶": "户",
        "戸": "户", "審": "审", "關": "关", "関": "关", "闗": "关",
        "譜": "谱", "連": "连", "體": "体", "種": "种", "淸": "清",
        "闇": "暗", "尙": "尚", "蓆": "席",
    })
    _blank_fillers = "\u115f\u1160\u3164\uffa0\u2800"

    def _strong_norm(v):
        t = unicodedata.normalize("NFKD", str(v or ""))
        t = "".join(ch for ch in t
                    if unicodedata.category(ch) not in ("Cf", "Cc")
                    and not unicodedata.category(ch).startswith("M")
                    and ch not in _blank_fillers)
        t = _norm_text(t).translate(_trad_to_simp)
        return "".join(ch for ch in t
                       if ch not in "()[]{}<>「」『』【】\"'“”‘’")

    _fam_alias = {}
    for _table in (_PROVIDER_ALIASES, _FAMILY_KEY_ALIASES):
        for _k, _v in _table.items():
            _fam_alias[_strong_norm(_k)] = _strong_norm(_v)
    _fam_alias.update({
        "智谱": "glm", "清言": "glm", "zhipu": "glm", "moonshot": "kimi",
        "月之暗面": "kimi", "claude": "claudecode",
    })
    _fam_prefix = (
        ("geminicli", "geminicli"), ("minimax", "minimax"),
        ("antigravity", "antigravity"), ("gemini", "antigravity"),
        ("moonshot", "kimi"), ("kimi", "kimi"), ("glm", "glm"),
        ("zhipu", "glm"), ("claude", "claudecode"),
        ("deepseek", "deepseek"), ("qwen", "qwen"),
        ("openai", "openai"), ("gpt", "openai"), ("muse", "musehost"),
    )

    def _strong_family(v):
        t = _strong_norm(v)
        for suf in ("连接", "family", "家族"):
            if t.endswith(suf):
                t = t[: -len(suf)]
        if not t:
            return ""
        if t in _fam_alias:
            return _fam_alias[t]
        if "智谱" in t or "清言" in t:
            return "glm"
        if "反重力" in t:
            return "antigravity"
        if "月之暗面" in t:
            return "kimi"
        for pre, key in _fam_prefix:
            if t.startswith(pre):
                return key
        return t

    # 席位别名 -> slug 集合（与 gate-dispatch SEAT_NAME_TO_SLUGS 同
    # 口径：双席部门泛称含两席，任一交集即同席；_BINDING_SEAT_ALIASES
    # 的一席/二席/吏部/礼部映射并入）。键经 _strong_norm 归一，
    # 全角/大小写/分隔符变体同判。
    _seat_alias_raw = {
        "muse": ["muse"], "太子": ["taizi"], "taizi": ["taizi"],
        "星辰": ["zhongshu-1"], "中书一席": ["zhongshu-1"],
        "中书省一席": ["zhongshu-1"], "zhongshu-1": ["zhongshu-1"],
        "大地": ["zhongshu-2"], "中书二席": ["zhongshu-2"],
        "中书省二席": ["zhongshu-2"], "zhongshu-2": ["zhongshu-2"],
        "中书": ["zhongshu-1", "zhongshu-2"],
        "中书省": ["zhongshu-1", "zhongshu-2"],
        "门下": ["menxia"], "门下省": ["menxia"], "opus": ["menxia"],
        "menxia": ["menxia"],
        "尚书": ["shangshu"], "尚书省": ["shangshu"],
        "shangshu": ["shangshu"],
        "吏部": ["libu-li"], "libu-li": ["libu-li"],
        "礼部": ["libu-li2"], "libu-li2": ["libu-li2"],
        "户部": ["hubu"], "hubu": ["hubu"],
        "反重力": ["bingbu-1"], "兵部一席": ["bingbu-1"],
        "bingbu-1": ["bingbu-1"],
        "深求": ["bingbu-2"], "兵部二席": ["bingbu-2"],
        "bingbu-2": ["bingbu-2"],
        "兵部": ["bingbu-1", "bingbu-2"],
        "刑部": ["xingbu"], "kimi": ["xingbu"], "xingbu": ["xingbu"],
        "审美把关": ["gongbu-1"], "工部一席": ["gongbu-1"],
        "gongbu-1": ["gongbu-1"],
        "sonnet": ["gongbu-2"], "工部二席": ["gongbu-2"],
        "gongbu-2": ["gongbu-2"],
        "工部": ["gongbu-1", "gongbu-2"],
    }
    for _k, _v in _BINDING_SEAT_ALIASES.items():
        _seat_alias_raw.setdefault(_k, [_v])
    _seat_alias = {_strong_norm(k): {_strong_norm(s) for s in v}
                   for k, v in _seat_alias_raw.items()}

    def _seat_slugs(v):
        t = _strong_norm(v)
        if not t:
            return set()
        if t in _seat_alias:
            return _seat_alias[t]
        # 精确未命中才剥席位后缀再查（刑部再复审封驳：单席部门
        # 「礼部一席/门下一席/审美把关席/反重力席」等后缀形此前
        # 不在别名表、同席放行）。精确优先保工部一席≠工部二席；
        # 逐层剥「一席」「二席」「席」（工部一席席→工部一席），
        # 剥后命中才取其 slug 集，仍未命中维持原 slug 不误并。
        cur = t
        while True:
            for suf in ("一席", "二席", "席"):
                if cur.endswith(suf) and len(cur) > len(suf):
                    cur = cur[: -len(suf)]
                    break
            else:
                return {t}
            if cur in _seat_alias:
                return _seat_alias[cur]
    field_map = [
        ("下一动作", next_action), ("巡检时间", patrol),
        ("阻塞原因", block_reason), ("负责席", owner),
        ("审查席", reviewer), ("负责家族", owner_family),
        ("负责通道", owner_channel), ("审查家族", reviewer_family),
        ("审查通道", reviewer_channel),
    ]
    provided = [(k, v) for k, v in field_map if v is not None]
    owner_side = ("负责席", "负责家族", "负责通道")
    reviewer_side = ("审查席", "审查家族", "审查通道")
    seat_class = owner_side + reviewer_side

    def apply(doc):
        if not str(reason or "").strip():
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 须 --reason 写明更新理由"
                "（必填非空），账本不变")
        if not provided:
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 至少给一个字段"
                "（--next/--patrol/--block-reason/--owner/--reviewer/"
                "--owner-family/--owner-channel/--reviewer-family/"
                "--reviewer-channel），账本不变")
        proposed = {}
        for k, v in provided:
            if not isinstance(v, str) or not v.strip():
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 字段 {k} 须非空字符串，"
                    "账本不变")
            proposed[k] = v.strip()
        if "巡检时间" in proposed \
                and parse_time(proposed["巡检时间"]) is None:
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 巡检时间不可解析"
                f" {proposed['巡检时间']!r}（须 ISO 时刻），账本不变")
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        cur = item.get("状态")
        if cur == "完成":
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态=完成（终态），"
                "不许原地更新，账本不变")
        if cur == "未知":
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态=未知，未知只许 "
                "adjudicate 对账裁定，不许原地更新，账本不变")
        if is_paused(item):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 属暂停项目，暂停条目"
                "不许原地更新（解除暂停只许绽令改条目），账本不变")
        if "阻塞原因" in proposed and cur != "阻塞":
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态={cur}，阻塞原因"
                "仅状态=阻塞时可改，账本不变")
        changed = {k: [item.get(k, ""), v] for k, v in proposed.items()
                   if item.get(k, "") != v}
        if not changed:
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 所给字段与账本现值全同、"
                "无实际变化，账本不变")
        # 改席同批家族+通道（防家族/通道残留旧席）；家族/通道单独
        # 变更视同改席，同受下方状态限制。
        if "负责席" in changed and (owner_family is None
                                    or owner_channel is None):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 改负责席须同批给 "
                "--owner-family 与 --owner-channel（防家族通道残留旧席），"
                "账本不变")
        if "审查席" in changed and (reviewer_family is None
                                    or reviewer_channel is None):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 改审查席须同批给 "
                "--reviewer-family 与 --reviewer-channel"
                "（防家族通道残留旧席），账本不变")
        if any(k in changed for k in owner_side):
            if cur not in ("待派", "阻塞"):
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 状态={cur}，负责席/"
                    "家族/通道仅状态待派/阻塞可改，账本不变")
            if item.get("曾在跑"):
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 曾在跑，负责席/"
                    "家族/通道不许原地改（防绕预检换施工方），账本不变")
            if claim_active(item, now):
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 有活跃独占领取，"
                    "负责席/家族/通道不许原地改，账本不变")
        if any(k in changed for k in reviewer_side) \
                and cur not in ("待派", "阻塞", "在跑", "封驳返工"):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 状态={cur}，审查席/"
                "家族/通道仅状态待派/阻塞/在跑/封驳返工可改，账本不变")
        seat_changed = any(k in changed for k in seat_class)
        if seat_changed:
            eff = {k: proposed.get(k, item.get(k, "")) for k in seat_class}
            # 强规范化判同席：全角/大小写/分隔符归一 + 别名 slug
            # 集合交集（工部 vs gongbu-1、工部一席 vs ＧＯＮＧＢＵ－１
            # 等变体同席拒，刑部审稳定收口13封驳点3）。
            oseats = _seat_slugs(eff["负责席"])
            rseats = _seat_slugs(eff["审查席"])
            if not oseats or not rseats or oseats & rseats:
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 更新后负责席与审查席"
                    "须非空且不同席（施工不自审），账本不变")
            # 家族强规范化：_family_key 别名表 + 全角归一（反重力/
            # gemini vs antigravity、ＭｉｎｉＭａｘ vs MiniMax、智谱/
            # zai vs GLM 等同族拒，封驳点2/6）。
            ofam = _strong_family(eff["负责家族"])
            rfam = _strong_family(eff["审查家族"])
            if not ofam or not rfam:
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 负责家族/审查家族"
                    "有一边为空，拒绝改席类变更（家族须齐全才许改席），"
                    "账本不变")
            if ofam == rfam:
                raise ValueError(
                    f"拒绝 update-fields：承诺 {cid} 更新后负责家族与"
                    "审查家族同家族，拒绝改席类变更，账本不变")
            for label in ("负责家族", "审查家族"):
                if "codex" in _strong_norm(eff[label]):
                    raise ValueError(
                        f"拒绝 update-fields：承诺 {cid} {label}为 codex"
                        "（禁走 Codex），拒绝改席类变更，账本不变")
            # 通道强规范化后含 codex 子串即拒（Ｃｏｄｅｘ/
            # openai-codex/ＣＯＤＥＸ-ＣＬＩ 等变体同拦，封驳点1）；
            # 通道规范化后为空（纯分隔符）同样拒绝。
            for label in ("负责通道", "审查通道"):
                chan = _strong_norm(eff[label])
                if not chan:
                    raise ValueError(
                        f"拒绝 update-fields：承诺 {cid} {label}为空，"
                        "拒绝改席类变更，账本不变")
                if "codex" in chan:
                    raise ValueError(
                        f"拒绝 update-fields：承诺 {cid} {label}为 codex"
                        "（禁走 Codex），拒绝改席类变更，账本不变")
        detail = "理由：" + str(reason).strip() + "".join(
            f"；{k}：{old!r}→{new!r}" for k, (old, new) in changed.items())
        if seat_changed:
            detail += ("；席位/家族/通道变更，旧 prepare 失效"
                       "（清可派/准备时刻/任务书指纹/准备席位），"
                       "须重跑 dispatch-prepare")
        # 更新后副本（含将写入的留痕）暂停双查：理由/新值引入暂停
        # 关键词同样拒绝，防条目被原地更新洗成暂停或借更新解暂停。
        candidate = copy.deepcopy(item)
        candidate.update(proposed)
        if seat_changed:
            candidate["可派"] = False
            candidate["准备时刻"] = ""
            candidate["任务书指纹"] = ""
            candidate["准备席位"] = []
        candidate["更新时间"] = fmt_time(now)
        # 双查副本留痕用未截断 detail（刑部审稳定收口13封驳点4）：
        # _trace 落痕截断 500 字，长 reason 尾部暂停词若只查截断后
        # 副本会被漏放；此处先以完整 detail 查 is_paused 再落痕截断。
        candidate.setdefault("迁移留痕", []).append(
            {"at": fmt_time(now), "action": "update-fields",
             "detail": detail})
        if is_paused(candidate):
            raise ValueError(
                f"拒绝 update-fields：承诺 {cid} 更新后将属暂停项目"
                "（新值/理由含暂停关键词），不许借原地更新引入或洗掉"
                "暂停标识，账本不变")
        item.update(proposed)
        if seat_changed:
            item["可派"] = False
            item["准备时刻"] = ""
            item["任务书指纹"] = ""
            item["准备席位"] = []
        item["更新时间"] = fmt_time(now)
        _trace(item, now, "update-fields", detail)
        result = dict(item)
        result["changed"] = changed
        return result
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)


# ---------------------------------------------------------------- 独占领取/裁定
CLAIM_RUST_TIMEOUT_SEC = 5  # 锁内子进程超时（Rust接线第二批路C）


def _string_pairs(obj):
    """全部字符串键值对（_all_strings 口径，键名也送）：每个字符串要么作
    键、要么作值出现在某一对里，供 Rust 做暂停变体扫描。非字符串键
    （int/bytes/tuple 等）下的字符串值也要送（补位批B矩阵抓到旧版丢值，
    claim/transition/prepare/refill 共用本提取，同修）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                yield [k, v if isinstance(v, str) else ""]
            elif isinstance(v, str):
                yield ["", v]
            if not isinstance(v, str):
                yield from _string_pairs(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            if isinstance(v, str):
                yield ["", v]
            else:
                yield from _string_pairs(v)


def _claim_params_reject(holder, lease_seconds):
    """claim 参数校验（薄壳，判定外）：holder 非空、租约 60–3600 秒。
    返回拒绝原因，None=参数合法。类型畸形（None/list/非数字串）同拒。"""
    if not str(holder or "").strip():
        return "claim 须 --holder 写明领取席/路，账本不变"
    try:
        lease = int(lease_seconds)
    except (TypeError, ValueError):
        return f"租约 {lease_seconds!r} 秒非法：须 60–3600，账本不变"
    if not (60 <= lease <= 3600):
        return f"租约 {lease_seconds} 秒非法：须 60–3600，账本不变"
    return None


def _epoch_us(dt):
    """aware datetime -> epoch 微秒整数（整数运算，不经 float 不丢精度）。"""
    return (dt - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(
        microseconds=1)


def _claim_reject_reason(item, cid, now):
    """Python claim 原判定：返回拒绝原因，None=可领。只判定不落盘。
    2026-12-19 补位批B 全量矩阵零不一致后生产切 Rust 单判定，本函数
    仅供 CLAIM_RUST_CHECK=0 回滚（降级非等价明标）与矩阵对照。"""
    if is_paused(item):
        return f"暂停项目不领取：承诺 {cid} 属暂停项目，拒绝 claim，账本不变"
    if item.get("状态") == "未知":
        return (f"未知不重派：承诺 {cid} 状态=未知，禁止 claim，"
                "只能 adjudicate 对账裁定，账本不变")
    if item.get("状态") != "待派":
        return f"拒绝 claim：承诺 {cid} 状态={item.get('状态')} 非待派，账本不变"
    if item.get("待批准"):
        return f"拒绝 claim：承诺 {cid} 待批准，审批默认开，账本不变"
    if claim_active(item, now):
        c = claim_of(item)
        return (f"重复触发不双派：承诺 {cid} 已被 {c.get('holder')} 独占领取"
                f"（租约至 {c.get('expires_at')}），本路拒绝；"
                "只能 reconcile 对账，账本不变")
    return None


def _rust_claim_check(item, holder, now, lease_seconds):
    """Rust claim-check --stdin 单判定（锁内调用，超时 5s；补位批B）。

    Python 只提取事实（状态/待批准/全部字符串键值对/既有领取 holder+
    token 的 sha256 哈希+租约到期微秒+回收次数/holder/now 微秒/lease），
    判定（暂停/未知/非待派/待批准/活跃租约/过期回收）唯一来源 Rust；
    真 token 永不传给子进程、不落日志，落盘唯一写者仍 Python
    mutate_ledger。返回 ("ok", None, reclaimed) /
    ("rejected", Rust 拒绝原因, None) / ("disabled", None, None)
    （CLAIM_RUST_CHECK=0 回滚，调用方走 Python 原判定并明标降级）。
    二进制缺失/不可执行/超时/输出畸形/事实提取异常一律 fail-closed
    抛 ValueError 并明标回滚法，不回落 Python 造绿。"""
    if os.environ.get("CLAIM_RUST_CHECK") == "0":
        return "disabled", None, None
    bin_path = os.environ.get("CONSOLE_CORE_BIN") or str(
        REPO / "backend" / "core-rust" / "target" / "release" / "console-core")
    rollback = ("回滚法：CLAIM_RUST_CHECK=0 关闭 Rust 单判定走纯 Python"
                "（降级运行非等价，返回值明标 rustCheck=disabled/"
                "degraded=true，恢复后立即切回）")

    def fail_closed(detail):
        raise ValueError(
            f"Rust claim-check 不可用（{detail}），fail-closed 拒绝 claim，"
            f"账本不变；{rollback}")

    try:
        c = claim_of(item)
        existing = None
        if c.get("token_hash"):
            exp = parse_time(c.get("expires_at"))
            try:
                reclaims = max(0, int(c.get("reclaims", 0)))
            except (TypeError, ValueError):
                reclaims = 0
            existing = {"holder": str(c.get("holder") or ""),
                        "tokenHash": str(c["token_hash"]),
                        "expiresAtUs": str(_epoch_us(exp)) if exp else None,
                        "reclaims": reclaims}
        payload = {"status": str(item.get("状态") or ""),
                   "pendingApproval": bool(item.get("待批准")),
                   "fields": list(_string_pairs(item)),
                   "holder": str(holder),
                   "nowUs": str(_epoch_us(now)),
                   "leaseSeconds": int(lease_seconds),
                   "existing": existing}
        # ensure_ascii=True: 孤代理等畸形字符串转义后子进程可解析
        # (Rust 侧落 U+FFFD, 不改变暂停关键词判定), 不再 UnicodeEncodeError 崩。
        payload_text = json.dumps(payload, ensure_ascii=True)
    except Exception as e:
        fail_closed(f"事实提取异常 {type(e).__name__}")
    try:
        proc = subprocess.run(
            [bin_path, "claim-check", "--stdin"],
            input=payload_text,
            text=True, capture_output=True,
            timeout=CLAIM_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        fail_closed(f"子进程超时 {CLAIM_RUST_TIMEOUT_SEC}s")
    except OSError as e:
        fail_closed(f"二进制缺失/不可执行 {bin_path}（{type(e).__name__}）")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        fail_closed(f"输出畸形非 JSON（rc={proc.returncode}）")
    if not isinstance(out, dict) or not isinstance(out.get("ok"), bool):
        fail_closed(f"输出畸形缺 ok 布尔（rc={proc.returncode}）")
    if out["ok"] and proc.returncode == 0:
        if not isinstance(out.get("reclaimed"), bool):
            fail_closed(f"输出畸形缺 reclaimed 布尔（rc={proc.returncode}）")
        return "ok", None, out["reclaimed"]
    if not out["ok"] and proc.returncode == 1:
        return ("rejected",
                str(out.get("error") or "（Rust 未给原因）")[:300], None)
    fail_closed(f"输出与退出码矛盾（ok={out['ok']} rc={proc.returncode}）")

def claim_item(path, cid, holder, now, lease_seconds=900,
               expected_version=None, expected_fingerprint=None):
    """原子独占领取：仅待派、非暂停/待批准/未知；活跃租约重复触发拒绝
    （只能对账不能重派）；过期租约回收重领并留痕。返回含 token 的凭据
    （token 只在返回值出现一次，账本只存 sha256）。"""
    param_reason = _claim_params_reject(holder, lease_seconds)
    if param_reason:
        raise ValueError(param_reason)
    token = uuid.uuid4().hex

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        # 补位批B：锁内 Rust claim-check 单判定（全量矩阵零不一致后切换），
        # Python 只提取事实+唯一写者落盘；CLAIM_RUST_CHECK=0 回滚纯 Python
        # 原判定并明标降级非等价。任一拒绝账本不变。
        rust_check, rust_error, rust_reclaimed = _rust_claim_check(
            item, holder, now, lease_seconds)
        if rust_check == "rejected":
            raise ValueError(
                f"Rust claim-check 拒绝 claim：承诺 {cid} {rust_error}")
        if rust_check == "disabled":
            reason = _claim_reject_reason(item, cid, now)
            if reason:
                raise ValueError(
                    reason + "（CLAIM_RUST_CHECK=0 回滚纯 Python，"
                    "降级运行非等价）")
            reclaimed = claim_expired(item, now)
        else:
            reclaimed = bool(rust_reclaimed)
        if reclaimed:
            old = claim_of(item)
            _trace(item, now, "领取过期回收",
                   f"原领取 {old.get('holder')} 租约至 {old.get('expires_at')} 已过期，回收重领")
        try:
            prev_reclaims = max(0, int(claim_of(item).get("reclaims", 0)))
        except (TypeError, ValueError):
            prev_reclaims = 0
        item["领取"] = {
            "holder": str(holder), "token_hash": _token_hash(token),
            "claimed_at": fmt_time(now), "heartbeat_at": fmt_time(now),
            "expires_at": fmt_time(now + timedelta(seconds=int(lease_seconds))),
            "lease_seconds": int(lease_seconds),
            "reclaims": prev_reclaims + (1 if reclaimed else 0),
        }
        item["更新时间"] = fmt_time(now)
        judge_note = ("claim判定=rust单判定" if rust_check == "ok" else
                      "claim判定=disabled（CLAIM_RUST_CHECK=0 回滚纯 Python，"
                      "降级非等价）")
        _trace(item, now, "claim 独占领取",
               f"holder={holder} 租约{lease_seconds}秒"
               f"{'（过期回收）' if reclaimed else ''}；{judge_note}")
        return {"id": cid, "holder": str(holder), "claim_token": token,
                "expires_at": item["领取"]["expires_at"],
                "reclaimed_expired": reclaimed,
                "rustCheck": rust_check,
                "engine": "rust" if rust_check == "ok" else "python",
                "degraded": rust_check != "ok",
                "note": "token 只出现一次，heartbeat/release/prepare/迁在跑凭此校验；账本只存 sha256"
                        + ("" if rust_check == "ok" else
                           "；CLAIM_RUST_CHECK=0 回滚纯 Python，降级运行非等价，恢复后切回")}
    return mutate_ledger(path, apply, expected_version, expected_fingerprint)


def heartbeat_claim(path, cid, token, now, lease_seconds=None):
    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        _check_claim_token(item, token, cid)
        if claim_expired(item, now):
            raise ValueError(f"承诺 {cid} 租约已过期，心跳续租拒绝；须 claim 回收重领，账本不变")
        lease = int(lease_seconds or claim_of(item).get("lease_seconds", 900))
        if not (60 <= lease <= 3600):
            raise ValueError(f"租约 {lease} 秒非法：须 60–3600，账本不变")
        item["领取"]["heartbeat_at"] = fmt_time(now)
        item["领取"]["expires_at"] = fmt_time(now + timedelta(seconds=lease))
        item["领取"]["lease_seconds"] = lease
        item["更新时间"] = fmt_time(now)
        _trace(item, now, "heartbeat 续租", f"租约至 {item['领取']['expires_at']}")
        return {"id": cid, "expires_at": item["领取"]["expires_at"],
                "heartbeat_at": fmt_time(now)}
    return mutate_ledger(path, apply)


def release_claim(path, cid, token, now, reason=""):
    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        _check_claim_token(item, token, cid)
        holder = claim_of(item).get("holder")
        item["领取"] = ""
        item["更新时间"] = fmt_time(now)
        _trace(item, now, "release 释放领取", f"holder={holder} {reason}")
        return {"id": cid, "released": True, "holder": holder}
    return mutate_ledger(path, apply)


def adjudicate(path, cid, to, now, reason=None, evidence=None,
               review_receipt=None, next_action=None,
               learning_trigger=None, learning_store=None,
               no_learning_scan=False):
    """对账裁定迁移：未知迁出唯一入口；亦关闭历史已完成条目。
    必填裁定理由+证据文件（真存在）；迁完成另须独立审查回执且结论通过；
    迁待派/待审/阻塞只许从未知（待审另须证据）。全程留痕，不手改 JSON。"""
    if to not in ("待派", "待审", "阻塞", "完成"):
        raise ValueError(f"裁定目标非法：{to!r}，只许 待派/待审/阻塞/完成，账本不变")
    if not str(reason or "").strip():
        raise ValueError("adjudicate 须 --reason 写明对账裁定依据，账本不变")
    ev = evidence
    if not str(ev or "").strip():
        raise ValueError("adjudicate 须 --evidence 给证据文件路径，账本不变")
    evp = Path(str(ev)).expanduser()
    if not evp.is_file() and not (REPO / str(ev)).is_file():
        raise ValueError(f"adjudicate 证据文件不存在：{ev!r}，账本不变")
    if to == "完成":
        # 结论判定在锁内单判定；锁外只验回执形态/承诺绑定。
        rerr = _receipt_binding(review_receipt, cid)[0]
        if rerr:
            raise ValueError(f"拒绝裁定完成：承诺 {cid} {rerr}，账本不变")

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        # 补位续批B：锁内 Rust 单判定（裁定规则/回执结论/暂停全拦/
        # 终态），再走 Python 绑定等护栏；任一拒绝账本不变。
        rust_check = _transition_single_check(
            item, cid, "adjudicate", to, review_receipt)
        binding_note = ""
        if to == "完成" or (to == "阻塞" and is_paused(item)):
            # 锁内复检绑定审查席（预检时不知条目审查席）；暂停关闭出口
            # 迁阻塞同须通过回执（条件2 方案ii），非暂停迁阻塞不须回执。
            rerr, binding_note = _receipt_binding(
                review_receipt, cid, item.get("审查席"))
            if rerr:
                raise ValueError(f"拒绝裁定{to}：承诺 {cid} {rerr}，账本不变")
            if to == "阻塞":
                binding_note = ("暂停关闭出口（adjudicate 限迁阻塞，"
                                "理由+证据+通过回执）；" + binding_note)
        cur = item.get("状态")
        # 终态/只许从未知/暂停关闭出口已由单判定判过，不再 Python 重判。
        item["状态"] = to
        item["证据路径"] = str(ev)
        item["证据待补"] = False
        if review_receipt:
            item["审查回执"] = str(review_receipt)
        if next_action is not None:
            item["下一动作"] = next_action
        elif to == "完成":
            item["下一动作"] = "已按证据+独立审查回执裁定关闭，不再派发"
        item["领取"] = ""
        item["可派"] = False
        if to == "阻塞":
            item["阻塞原因"] = str(reason)
        item["更新时间"] = fmt_time(now)
        _trace(item, now, f"adjudicate 裁定 {cur}→{to}",
               f"依据：{reason}；证据：{ev}"
               + (f"；审查回执：{review_receipt}" if review_receipt else "")
               + (f"；{binding_note}" if binding_note else "")
               + f"；{_transition_check_note(rust_check)}")
        result = dict(item)
        result["rustCheck"] = rust_check
        result["engine"] = "rust" if rust_check == "ok" else "python"
        result["degraded"] = rust_check != "ok"
        return result
    item = mutate_ledger(path, apply)
    if to == "完成":
        item["_投影退役"] = retire_relay_packets(path, cid, now)
        item["learning_scan"] = _learning_auto_scan(
            path, cid, to, now, trigger=learning_trigger,
            store=learning_store, flag_off=no_learning_scan)
    return item


def retire_relay_packets(ledger_path, cid, now):
    """账本裁定完成后退役同目录 relay-state 中该承诺未 ack 旧唤醒包投影
    （机制内 ack 留痕，非手改）；投影文件不存在/损坏只报告不静默。"""
    state_path = Path(ledger_path).expanduser().parent / "relay-state.json"
    if not state_path.exists():
        return {"retired": 0, "note": "无 relay-state 投影"}
    lock_path = state_path.parent / "relay.lock"
    try:
        with open(lock_path, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            doc = json.loads(state_path.read_text(encoding="utf-8"))
            packets = doc.get("packets") if isinstance(doc, dict) else None
            if not isinstance(packets, dict):
                return {"retired": 0, "note": "relay-state 结构不对，未退役，待人工核"}
            n = 0
            for pkt in packets.values():
                if isinstance(pkt, dict) and pkt.get("commitment_id") == cid \
                        and not pkt.get("acked_at"):
                    pkt["acked_at"] = fmt_time(now)
                    pkt["acked_by"] = "execution_loop adjudicate 账本裁定关闭退役投影"
                    n += 1
            if n:
                tmp = state_path.with_name(state_path.name + ".tmp")
                tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                               encoding="utf-8")
                os.replace(tmp, state_path)
            return {"retired": n, "note": f"退役旧唤醒包投影 {n} 个"}
    except Exception as e:
        return {"retired": 0, "note": f"relay-state 退役失败（{e}），投影不一致将由 reconcile 报警"}


def remove_test_item(path, cid, now, reason=""):
    """清理可撤销测试条目：只许 WELD-TEST-/TEST- 前缀，经机制移除并在
    同目录 commitments-audit.jsonl 留痕（不删真承诺、不静默）。"""
    if not (cid.startswith("WELD-TEST-") or cid.startswith("TEST-")):
        raise ValueError(f"remove-test 只许测试前缀条目，{cid} 拒绝，账本不变")
    if not str(reason or "").strip():
        raise ValueError("remove-test 须 --reason，账本不变")

    def apply(doc):
        item = find_item(doc, cid)
        if item is None:
            raise ValueError(f"账本无此 id：{cid}")
        doc["commitments"] = [i for i in doc["commitments"]
                              if i.get("id") != cid]
        return dict(item)
    removed = mutate_ledger(path, apply)
    audit = Path(path).expanduser().parent / "commitments-audit.jsonl"
    with open(audit, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": fmt_time(now), "action": "remove-test",
                            "id": cid, "reason": reason,
                            "removed_status": removed.get("状态"),
                            "迁移留痕": removed.get("迁移留痕", [])},
                           ensure_ascii=False) + "\n")
    return {"id": cid, "removed": True, "audit": str(audit)}


# ---------------------------------------------------------------- 对账
def load_workers(path):
    path = Path(path)
    if not path.exists():
        return None, f"登记表不存在：{path}"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc.get("workers"), list):
            raise ValueError("缺 workers 列表")
        return doc["workers"], ""
    except Exception as e:
        return None, f"登记表读不了（{e}）：{path}，不假装无人登记"


def worker_state(w, now, ttl_sec=HEARTBEAT_TTL_SEC):
    if w.get("finishedAt"):
        return "finished"
    hb = parse_time(w.get("heartbeatAt") or w.get("startedAt"))
    if hb is None:
        return "expired"
    return "running" if (now - hb).total_seconds() <= ttl_sec else "expired"


def ledger_running_worker_ids(doc, workers, now,
                              ttl_sec=HEARTBEAT_TTL_SEC):
    """储备/gap 计入口径（稳定收口10 盲区二）：只认有账在跑——登记
    心跳新鲜（≤ttl）且被账本「在跑」（非暂停）承诺的登记id 对应。
    账本标在跑但无活心跳不算（在跑无心跳不算储备旧口径保留）；
    登记新鲜但账本无在跑对应（无账/状态错位）单独列 unledgered，
    不得压 reserve_needed=false、不得缩小 gap，须补账或收工对账。
    返回 (counted_ids, unledgered_ids)，同 id 重复登记只计一路。"""
    claimed = {wid for item in doc["commitments"]
               if item.get("状态") == "在跑" and not is_paused(item)
               for wid in worker_ids_of(item)}
    counted, unledgered, seen = [], [], set()
    for w in workers or []:
        wid = w.get("id")
        if wid in seen or worker_state(w, now, ttl_sec) != "running":
            continue
        seen.add(wid)
        (counted if wid in claimed else unledgered).append(wid)
    return counted, unledgered


def unledgered_running_warning(unledgered_ids):
    """无账在跑单独明标文案（字段+warning 双明标，不静默）。"""
    if not unledgered_ids:
        return ""
    return (f"无账在跑 {len(unledgered_ids)} 路"
            f"（{'、'.join(str(x) for x in unledgered_ids)}）"
            "不计入储备/gap：登记真在跑但账本无在跑承诺对应"
            "（无账，或开路自动入账阻塞待 prepare 未迁在跑），"
            "须补账/prepare 双过迁在跑或收工对账，"
            "不得以无账在跑压 reserve_needed=false")



# ---------------------------------------------------------------- 监督入账本（指南落地4）
BATCH_STATUSES = ("进行中", "已收口", "监督中断")


def _batches_of(doc):
    b = doc.get("batches") if isinstance(doc, dict) else None
    return b if isinstance(b, list) else []


def find_batch(doc, batch_id):
    for b in _batches_of(doc):
        if isinstance(b, dict) and b.get("batch_id") == batch_id:
            return b
    return None


def _batch_member_conflicts(doc, member_ids, sup_id, role):
    """兼任校验：监督/接替真 id 不得等于成员登记id/承诺id/负责席/
    审查席（§4.3 不得兼任本批施工/审查；席位名与真 id 同串亦拦，
    保守误拦明标，换真 id 即可）。返回冲突说明列表。"""
    out = []
    for cid in member_ids:
        it = find_item(doc, cid)
        if it is None:
            continue
        ids = set(worker_ids_of(it)) | {str(cid),
                                        str(it.get("负责席") or ""),
                                        str(it.get("审查席") or "")}
        if sup_id in ids:
            out.append(f"{role}真id {sup_id} 与成员 {cid} 的登记id/承诺id/"
                       "负责席/审查席冲突（兼任施工/审查）")
    return out


def _id_mentioned(text, mid):
    """成员 id 边界精确匹配（指南落地8）：id 前后不得紧贴
    [A-Za-z0-9_-]，B-m10 的提及不算覆盖 B-m1（子串误判堵死）；
    中文紧贴（B-m1已开工）算提及。"""
    if not mid:
        return False
    return re.search(r"(?<![A-Za-z0-9_-])" + re.escape(str(mid))
                     + r"(?![A-Za-z0-9_-])", str(text or "")) is not None


def _check_coverage(members, detail, checked=None):
    """逐路核验覆盖复算（指南落地8）：覆盖=detail 提及（剔除
    「未覆盖：…」段与「<id>未覆盖」形，未覆盖段里点名不算已核）
    ∪ 结构化 checked 声明（限成员内）。返回 (覆盖, 未覆盖)
    均按成员原序。旧核验记录无覆盖字段时同口径按 detail 复算。"""
    members = [str(m) for m in (members or [])]
    text = str(detail or "")
    cleaned = re.sub(r"未覆盖[^；;。\n]*", "", text)
    for m in members:
        cleaned = re.sub(re.escape(m) + r"\s*未覆盖", "", cleaned)
    declared = {str(x).strip() for x in (checked or []) if str(x).strip()}
    covered = [m for m in members
               if m in declared or _id_mentioned(cleaned, m)]
    uncovered = [m for m in members if m not in covered]
    return covered, uncovered


def _uncovered_marked(detail, uncovered):
    """未覆盖明标判定：detail 含「未覆盖：ids」段且段内点全每个
    未覆盖成员，或逐个「<id>未覆盖」形；只写「未覆盖：无」而实际
    有未覆盖成员不算明标（伪造堵死）。"""
    text = str(detail or "")
    if not uncovered:
        return True
    segments = re.findall(r"未覆盖([^；;。\n]*)", text)
    if any(all(_id_mentioned(seg, m) for m in uncovered)
           for seg in segments):
        return True
    return all(re.search(re.escape(m) + r"\s*未覆盖", text)
               for m in uncovered)


def _record_coverage(members, record):
    """一条核验记录的覆盖：新记录有覆盖成员字段以之为准（限成员
    内、未覆盖按成员差集复算不信自报未覆盖）；旧记录无字段按
    detail 同口径复算（旧批次兼容）。"""
    members = [str(m) for m in (members or [])]
    if not isinstance(record, dict):
        return [], list(members)
    cov = record.get("覆盖成员")
    if isinstance(cov, list):
        covered = [m for m in members if m in
                   {str(x).strip() for x in cov}]
        return covered, [m for m in members if m not in covered]
    return _check_coverage(members, record.get("detail"))


def batch_register(path, batch_id, member_ids, supervisor, first_check,
                   successor, escalation, now, shangshu="", taizi="",
                   expected_version=None, expected_fingerprint=None):
    """派发前登记监督席入账本同一批次记录（§4.3）。成员须账本已有
    承诺；暂停/未知成员拒绝明标（暂停不推进、未知先裁定，不许借批次
    洗状态）；完成成员拒绝（已收口活不入新批）；batch_id 重复拒绝
    （已收口批次不得借重登记重开）。指南落地8：尚书/太子真 id
    旧 CLI 不传兼容（记录空字段明标未登记、报警点名），传则须同给
    且尚书/监督/太子/接替人两两互异、尚书/太子不得兼任成员施工/
    审查。拒绝账本不变。"""
    batch_id = str(batch_id or "").strip()
    supervisor = str(supervisor or "").strip()
    successor = str(successor or "").strip()
    escalation = str(escalation or "").strip()
    shangshu = str(shangshu or "").strip()
    taizi = str(taizi or "").strip()
    members = [str(x).strip() for x in (member_ids or []) if str(x).strip()]
    missing = [k for k, v in (("batch_id", batch_id),
                              ("监督真id", supervisor),
                              ("失联接替人", successor),
                              ("升级条件", escalation)) if not v]
    if not members:
        missing.append("成员承诺ids")
    if missing:
        raise ValueError("batch-register 必填缺失拒绝，缺：" + "、".join(missing)
                         + "，账本不变")
    if len(set(members)) != len(members):
        raise ValueError("batch-register 成员承诺ids 重复拒绝，账本不变")
    if supervisor == successor:
        raise ValueError("batch-register 监督真id 与失联接替人同人拒绝"
                         "（失联时无人接替），账本不变")
    if bool(shangshu) != bool(taizi):
        raise ValueError("batch-register 尚书真id/太子真id 须同给拒绝"
                         "只给一方（三方互异无法核），账本不变；旧 CLI "
                         "两者都不传兼容明标未登记")
    if shangshu:
        parties = [("尚书", shangshu), ("监督", supervisor),
                   ("太子", taizi), ("接替人", successor)]
        dup = [f"{a}与{b}同人（{x}）"
               for i, (a, x) in enumerate(parties)
               for b, y in parties[i + 1:] if x == y]
        if dup:
            raise ValueError("batch-register 三方互异拒绝："
                             + "；".join(dup)
                             + "（尚书/监督/太子/接替人须两两不同人），"
                             "账本不变")
    fc = parse_time(first_check)
    if fc is None:
        raise ValueError(f"batch-register 首次检查期限不可解析拒绝："
                         f"{first_check!r}（须 ISO 时刻），账本不变")

    def apply(doc):
        if find_batch(doc, batch_id) is not None:
            raise ValueError(f"batch-register 批次 {batch_id} 已登记拒绝"
                             "重复登记（已收口亦不许重开），账本不变")
        absent = [c for c in members if find_item(doc, c) is None]
        if absent:
            raise ValueError("batch-register 成员承诺不在账本拒绝："
                             + "、".join(absent) + "，账本不变")
        bad = []
        for cid in members:
            it = find_item(doc, cid)
            if is_paused(it):
                bad.append(f"{cid}=暂停（暂停不推进，不入监督批次）")
            elif it.get("状态") == "未知":
                bad.append(f"{cid}=未知（先 adjudicate 裁定，不入批次）")
            elif it.get("状态") == "完成":
                bad.append(f"{cid}=完成（已收口不入新批）")
        if bad:
            raise ValueError("batch-register 成员状态不许入批拒绝："
                             + "；".join(bad) + "，账本不变")
        conflicts = (_batch_member_conflicts(doc, members, supervisor, "监督")
                     + _batch_member_conflicts(doc, members, successor, "接替人"))
        if shangshu:
            conflicts += (_batch_member_conflicts(doc, members, shangshu, "尚书")
                          + _batch_member_conflicts(doc, members, taizi, "太子"))
        if conflicts:
            raise ValueError("batch-register 兼任拒绝：" + "；".join(conflicts)
                             + "，账本不变")
        batch = {
            "batch_id": batch_id,
            "成员承诺ids": members,
            "监督真id": supervisor,
            "尚书真id": shangshu,
            "太子真id": taizi,
            "首次检查期限": fmt_time(fc),
            "失联接替人": successor,
            "升级条件": escalation,
            "心跳时间戳": "",
            "逐路核验记录": [],
            "处置记录": [{"at": fmt_time(now), "by": supervisor,
                          "action": "登记",
                          "detail": f"监督登记入账本同一批次记录，成员 "
                                    f"{'、'.join(members)}，首次检查期限 "
                                    f"{fmt_time(fc)}，接替人 {successor}，"
                                    f"升级条件：{escalation}；"
                                    + (f"尚书真id {shangshu}、太子真id "
                                       f"{taizi}，三方互异已核"
                                       if shangshu else
                                       "尚书/太子真id未登记（旧 CLI 兼容，"
                                       "三方互异未核，报警明标）")}],
            "状态": "进行中",
            "登记时刻": fmt_time(now),
        }
        doc.setdefault("batches", []).append(batch)
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)


def supervisor_heartbeat(path, batch_id, supervisor, check, action, now,
                         checked_members=None, uncovered_members=None,
                         expected_version=None, expected_fingerprint=None):
    """监督真 id 心跳写入同一批次记录：真 id 须与批次现任一致（冒名/
    旧监督接替后心跳拒绝），已收口拒绝；逐路核验/处置至少一项非空
    追加记录并更新心跳时间戳；监督中断状态下现任（接替人）首个心跳
    恢复进行中并留痕。指南落地8：逐路核验须覆盖全部成员（id 边界
    精确匹配、--checked-members 结构化声明可补）或明标未覆盖成员
    （--check 写「未覆盖：ids」或 --uncovered-members 与实际一致），
    未明标/声明与实际不符/声明非成员拒绝；核验记录落覆盖成员/
    未覆盖成员。只处置心跳仍可（核验过期报警兜底）。拒绝账本不变。"""
    supervisor = str(supervisor or "").strip()
    check = str(check or "").strip()
    action = str(action or "").strip()
    checked = None if checked_members is None else [
        str(x).strip() for x in checked_members if str(x).strip()]
    uncovered_decl = None if uncovered_members is None else [
        str(x).strip() for x in uncovered_members if str(x).strip()]
    if not supervisor:
        raise ValueError("supervisor-heartbeat 缺监督真id拒绝，账本不变")
    if checked and not check:
        check = "逐路核验覆盖：" + "、".join(checked)
    if uncovered_decl is not None and not check:
        raise ValueError("supervisor-heartbeat 未覆盖声明须随逐路核验"
                         "同给拒绝（只声明未覆盖不算核验），账本不变")
    if not check and not action:
        raise ValueError("supervisor-heartbeat 逐路核验与处置至少一项非空"
                         "拒绝空心跳（只有存活不算核验），账本不变")

    def apply(doc):
        batch = find_batch(doc, batch_id)
        if batch is None:
            raise ValueError(f"supervisor-heartbeat 批次 {batch_id} 未登记"
                             "拒绝（先 batch-register），账本不变")
        if batch.get("状态") == "已收口":
            raise ValueError(f"supervisor-heartbeat 批次 {batch_id} 已收口"
                             "拒绝心跳，账本不变")
        if supervisor != batch.get("监督真id"):
            raise ValueError(
                f"supervisor-heartbeat 监督真id不符拒绝：批次 {batch_id} "
                f"现任监督={batch.get('监督真id')}，来者={supervisor}"
                "（冒名或旧监督接替后残留心跳），账本不变")
        members = [str(m) for m in (batch.get("成员承诺ids") or [])]
        covered = uncovered = None
        if check:
            for label, decl in (("已核成员", checked),
                                ("未覆盖成员", uncovered_decl)):
                bad = [x for x in (decl or []) if x not in members]
                if bad:
                    raise ValueError(
                        f"supervisor-heartbeat {label}声明含非本批成员"
                        f"拒绝：{'、'.join(bad)}（成员 "
                        f"{'、'.join(members)}），账本不变")
            covered, uncovered = _check_coverage(members, check, checked)
            if uncovered_decl is not None \
                    and set(uncovered_decl) != set(uncovered):
                raise ValueError(
                    "supervisor-heartbeat 未覆盖声明与实际未覆盖不符"
                    f"拒绝：声明 {'、'.join(uncovered_decl) or '无'}，"
                    f"实际 {'、'.join(uncovered) or '无'}，账本不变")
            if uncovered and uncovered_decl is None \
                    and not _uncovered_marked(check, uncovered):
                raise ValueError(
                    "supervisor-heartbeat 逐路核验未覆盖全部成员且未"
                    f"明标拒绝：未覆盖 {'、'.join(uncovered)}（须在 "
                    "--check 写「未覆盖：ids」或给 "
                    "--uncovered-members 明标），账本不变")
        was = batch.get("状态")
        batch["心跳时间戳"] = fmt_time(now)
        if check:
            batch.setdefault("逐路核验记录", []).append(
                {"at": fmt_time(now), "by": supervisor, "detail": check,
                 "覆盖成员": covered, "未覆盖成员": uncovered})
        if action:
            batch.setdefault("处置记录", []).append(
                {"at": fmt_time(now), "by": supervisor,
                 "action": "处置", "detail": action})
        if was == "监督中断":
            batch["状态"] = "进行中"
            batch.setdefault("处置记录", []).append(
                {"at": fmt_time(now), "by": supervisor,
                 "action": "接替恢复",
                 "detail": "接替人首个心跳+核验，监督中断恢复进行中"})
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)


def supervisor_handover(path, batch_id, successor, reconcile_note, reason,
                        now, next_successor="",
                        override_successor=False, override_reason="",
                        shangshu="", taizi="",
                        expected_version=None,
                        expected_fingerprint=None):
    """失联接替（指南落地4返工条件2）：接替人须等于批次登记的失联
    接替人，任意新人不得绕登记接替；例外须显式 override_successor
    + override_reason 非空，override 与理由写入处置记录留痕（登记
    接替人为「待尚书另行登记」占位时同理，须 override 不通配）。
    下一接替人不得等于旧监督/现任监督（override 不豁免此禁配）。
    先对账声明必填，旧监督处置留痕，状态置监督中断明标（不假报
    监督正常），心跳清零待接替人首个 supervisor-heartbeat 恢复
    进行中；接替时逐路核验条数记入处置记录，供 batch-close 判
    接手后新核验。拒绝账本不变。"""
    successor = str(successor or "").strip()
    reconcile_note = str(reconcile_note or "").strip()
    reason = str(reason or "").strip()
    override_reason = str(override_reason or "").strip()
    shangshu = str(shangshu or "").strip()
    taizi = str(taizi or "").strip()
    if bool(shangshu) != bool(taizi):
        raise ValueError("supervisor-handover 补登记尚书真id/太子真id "
                         "须同给拒绝只给一方，账本不变")
    if not successor or not reconcile_note or not reason:
        raise ValueError("supervisor-handover 接替人/先对账声明/接替理由"
                         "必填非空拒绝，账本不变")
    if override_reason and not override_successor:
        raise ValueError("supervisor-handover override 理由须与显式 "
                         "--override-successor 同给拒绝（只给理由不算"
                         "显式 override），账本不变")
    if override_successor and not override_reason:
        raise ValueError("supervisor-handover --override-successor 须"
                         "同时给 --override-reason 非空理由拒绝，账本不变")

    def apply(doc):
        batch = find_batch(doc, batch_id)
        if batch is None:
            raise ValueError(f"supervisor-handover 批次 {batch_id} 未登记"
                             "拒绝，账本不变")
        if batch.get("状态") == "已收口":
            raise ValueError(f"supervisor-handover 批次 {batch_id} 已收口"
                             "拒绝接替，账本不变")
        old = batch.get("监督真id")
        if successor == old:
            raise ValueError("supervisor-handover 接替人与现任监督同人"
                             "拒绝，账本不变")
        registered = batch.get("失联接替人")
        if successor != registered and not override_successor:
            raise ValueError(
                f"supervisor-handover 接替人 {successor} 不等于批次 "
                f"{batch_id} 登记失联接替人 {registered} 拒绝绕登记"
                "接替（例外须显式 --override-successor "
                "--override-reason 理由留痕），账本不变")
        # 指南落地8：接替人/下一接替人不得等于尚书/太子（接替后
        # 监督换人，三方互异不得塌陷；override 不豁免；旧批次无
        # 三方字段跳过兼容）。
        parties = [(k, str(batch.get(k) or "").strip())
                   for k in ("尚书真id", "太子真id")]
        parties = [(k, v) for k, v in parties if v]
        for k, v in parties:
            if successor == v:
                raise ValueError(
                    f"supervisor-handover 接替人与{k}同人拒绝三方塌陷："
                    f"接替人={successor}，{k}={v}，账本不变")
        conflicts = _batch_member_conflicts(
            doc, batch.get("成员承诺ids") or [], successor, "接替人")
        ns = str(next_successor or "").strip()
        for k, v in parties:
            if ns and ns == v:
                raise ValueError(
                    f"supervisor-handover 下一接替人与{k}同人拒绝三方"
                    f"塌陷：下一接替人={ns}，{k}={v}，账本不变")
        if ns:
            if ns == old or ns == successor:
                raise ValueError(
                    "supervisor-handover 下一接替人不得等于旧监督/"
                    f"现任监督拒绝：下一接替人={ns}，旧监督={old}，"
                    f"现任监督（接替人）={successor}，账本不变")
            conflicts += _batch_member_conflicts(
                doc, batch.get("成员承诺ids") or [], ns, "下一接替人")
        if conflicts:
            raise ValueError("supervisor-handover 兼任拒绝："
                             + "；".join(conflicts) + "，账本不变")
        # 指南落地8 旧批次三方补登记处置入口：仅批次尚书/太子
        # 均空缺时可借接替补登记（报警可处置不永久滚动）；已登记
        # 不许借接替改人（与现值全等才放行无操作），补登记同过
        # 三方互异（对新监督/下一接替人）+兼任闸，处置留痕。
        party_note = ""
        if shangshu:
            cur_s = str(batch.get("尚书真id") or "").strip()
            cur_t = str(batch.get("太子真id") or "").strip()
            if cur_s or cur_t:
                if (cur_s, cur_t) != (shangshu, taizi):
                    raise ValueError(
                        "supervisor-handover 尚书/太子已登记不许借"
                        f"接替改人拒绝：现尚书={cur_s or '未登记'}、"
                        f"太子={cur_t or '未登记'}，来者尚书={shangshu}、"
                        f"太子={taizi}，账本不变")
            else:
                parties2 = [("尚书", shangshu), ("监督", successor),
                            ("太子", taizi)]
                if ns:
                    parties2.append(("下一接替人", ns))
                dup = [f"{a}与{b}同人（{x}）"
                       for i, (a, x) in enumerate(parties2)
                       for b, y in parties2[i + 1:] if x == y]
                if dup:
                    raise ValueError("supervisor-handover 补登记三方"
                                     "互异拒绝：" + "；".join(dup)
                                     + "，账本不变")
                pc = (_batch_member_conflicts(
                        doc, batch.get("成员承诺ids") or [],
                        shangshu, "尚书")
                      + _batch_member_conflicts(
                        doc, batch.get("成员承诺ids") or [],
                        taizi, "太子"))
                if pc:
                    raise ValueError("supervisor-handover 补登记兼任"
                                     "拒绝：" + "；".join(pc)
                                     + "，账本不变")
                batch["尚书真id"] = shangshu
                batch["太子真id"] = taizi
                party_note = (f"；旧批次三方补登记：尚书真id "
                              f"{shangshu}、太子真id {taizi}，"
                              "三方互异已核")
        override_note = ""
        if override_successor:
            override_note = (
                f"；override 接替留痕：登记失联接替人 {registered} "
                f"被显式 override，实际接替人 {successor}，"
                f"override 理由：{override_reason}")
        batch.setdefault("处置记录", []).append(
            {"at": fmt_time(now), "by": successor, "action": "接替对账",
             "接替时核验条数": len(batch.get("逐路核验记录") or []),
             "detail": f"旧监督 {old} 处置留痕（接替理由：{reason}）；"
                       f"接替人先对账声明：{reconcile_note}；"
                       "监督中断明标，待接替人首个心跳恢复"
                       + override_note + party_note})
        batch["监督真id"] = successor
        # 原接替人已接替：下一接替人另行登记，未给明标待登记不冒充。
        batch["失联接替人"] = (str(next_successor or "").strip()
                               or "待尚书另行登记")
        batch["心跳时间戳"] = ""
        batch["状态"] = "监督中断"
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)


def batch_close(path, batch_id, supervisor, note, now,
                expected_version=None, expected_fingerprint=None):
    """收口（指南落地4返工条件3）：现任监督真 id 操作，逐路核验与
    处置记录均非空（抽查指不出心跳/处置即不合格，空记录不许收口
    洗白），收口说明必填。状态=监督中断拒绝收口（凭旧监督核验
    收口会把中断洗白）；发生过接替的批次须已恢复进行中且有接手
    后新逐路核验——接替时刻后、by=现任监督的核验记录（以接替
    对账处置记录的接替时核验条数为界，其后新增且 by 相符才算，
    同秒接替/核验不误判；旧批次接替记录无条数时退化为 by=现任
    且时刻不早于接替时刻），只恢复心跳无新核验仍拒绝。"""
    supervisor = str(supervisor or "").strip()
    note = str(note or "").strip()
    if not supervisor or not note:
        raise ValueError("batch-close 监督真id/收口说明必填非空拒绝，账本不变")

    def apply(doc):
        batch = find_batch(doc, batch_id)
        if batch is None:
            raise ValueError(f"batch-close 批次 {batch_id} 未登记拒绝，账本不变")
        if batch.get("状态") == "已收口":
            raise ValueError(f"batch-close 批次 {batch_id} 已收口拒绝重复收口，账本不变")
        if supervisor != batch.get("监督真id"):
            raise ValueError(f"batch-close 监督真id不符拒绝：现任="
                             f"{batch.get('监督真id')}，来者={supervisor}，账本不变")
        if batch.get("状态") == "监督中断":
            raise ValueError(f"batch-close 批次 {batch_id} 状态=监督中断"
                             "拒绝收口（接替人未恢复，凭旧核验收口会"
                             "洗白中断）：须接替人先 supervisor-heartbeat "
                             "恢复进行中且留接手后新逐路核验，账本不变")
        if batch.get("状态") != "进行中":
            raise ValueError(f"batch-close 批次 {batch_id} 状态="
                             f"{batch.get('状态')!r} 非进行中拒绝收口，"
                             "账本不变")
        checks = batch.get("逐路核验记录") or []
        if not checks:
            raise ValueError(f"batch-close 批次 {batch_id} 无逐路核验记录"
                             "拒绝收口（指不出核验即不合格），账本不变")
        handovers = [d for d in (batch.get("处置记录") or [])
                     if isinstance(d, dict)
                     and d.get("action") == "接替对账"]
        if handovers:
            last = handovers[-1]
            before = last.get("接替时核验条数")
            if isinstance(before, int) and not isinstance(before, bool) \
                    and 0 <= before <= len(checks):
                fresh = [c for c in checks[before:]
                         if isinstance(c, dict)
                         and c.get("by") == supervisor]
            else:
                at = parse_time(last.get("at"))
                fresh = [c for c in checks
                         if isinstance(c, dict)
                         and c.get("by") == supervisor
                         and at is not None
                         and parse_time(c.get("at")) is not None
                         and parse_time(c.get("at")) >= at]
            if not fresh:
                raise ValueError(
                    f"batch-close 批次 {batch_id} 无接手后新逐路核验"
                    f"拒绝收口（最近接替时刻 {last.get('at')} 后无 "
                    f"by={supervisor} 的核验记录，旧监督核验不算接替人"
                    "已核）：接替人先逐路核验发 supervisor-heartbeat "
                    "--check，账本不变")
        # 指南落地8：最近一条核验须覆盖全成员（部分覆盖明标的
        # 核验可入账催办，但不许凭它收口；旧记录无覆盖字段按
        # detail 同口径复算，须补全覆盖核验后收口）。
        members = [str(m) for m in (batch.get("成员承诺ids") or [])]
        _cov, _uncov = _record_coverage(members, checks[-1])
        if _uncov:
            raise ValueError(
                f"batch-close 批次 {batch_id} 最近核验未覆盖全成员"
                f"拒绝收口：未覆盖 {'、'.join(_uncov)}（最近核验 "
                f"{checks[-1].get('at') if isinstance(checks[-1], dict) else checks[-1]!r} "
                f"覆盖 {'、'.join(_cov) or '无'}）：监督先逐路核验"
                "覆盖全部成员发 supervisor-heartbeat，账本不变")
        if not batch.get("处置记录"):
            raise ValueError(f"batch-close 批次 {batch_id} 无处置记录"
                             "拒绝收口，账本不变")
        batch["状态"] = "已收口"
        batch.setdefault("处置记录", []).append(
            {"at": fmt_time(now), "by": supervisor, "action": "收口",
             "detail": note})
        return dict(batch)
    return mutate_ledger(path, apply, expected_version=expected_version,
                         expected_fingerprint=expected_fingerprint)


def batch_supervisor_alerts(doc, workers_by_id, now,
                            ttl_sec=HEARTBEAT_TTL_SEC):
    """监督心跳覆盖判定唯一实现（reconcile 与 succession_probe 共用，
    不双判）：进行中/监督中断批次逐批核——成员承诺不存在、心跳过期
    （>ttl 同 10 分钟口径）、首次检查逾期（指南落地4返工条件1：
    与心跳新鲜度解耦，期限已过且逐路核验记录为空即报，只处置的
    新鲜心跳压不住，有心跳文案点名「有心跳无核验」）、监督真 id
    无 workers 登记/登记过期/已 finished。指南落地8 增：尚书/太子
    真 id 未登记（旧批次兼容明标）/三方同人/尚书太子兼任成员报警；
    已有核验且最近核验 >ttl 报「监督核验过期」（只处置新鲜心跳
    压不住，无核验归首次逾期不重复，时刻不可解析报异常不报过期，
    恰 ttl 不报）。已收口不报。
    心跳新鲜只证监督在岗核验，不证成员进展（假进展口径不破）；
    报警分型：监督失联=机制/处置问题须接替，成员不存在=账本契约
    缺口，文案分开不混报。返回 alerts [{type,id,detail}]。"""
    alerts = []
    by_cid = {i.get("id"): i for i in doc.get("commitments", [])
              if isinstance(i, dict)}
    for batch in _batches_of(doc):
        if not isinstance(batch, dict):
            alerts.append({"type": "批次记录畸形", "id": "",
                           "detail": f"batches 条目不是对象：{batch!r:.80}，"
                                     "账本批次记录损坏待人工对账"})
            continue
        bid = batch.get("batch_id")
        status = batch.get("状态")
        if status == "已收口":
            continue
        sup = batch.get("监督真id")
        if status not in ("进行中", "监督中断"):
            alerts.append({"type": "批次状态非法", "id": bid,
                           "detail": f"批次 {bid} 状态={status!r} 不在"
                                     f"{'/'.join(BATCH_STATUSES)}，待人工对账"})
            continue
        absent = [c for c in (batch.get("成员承诺ids") or [])
                  if c not in by_cid]
        if absent:
            alerts.append({"type": "批次成员不存在", "id": bid,
                           "detail": f"批次 {bid}（监督 {sup}）成员承诺"
                                     f"不在账本：{'、'.join(map(str, absent))}"
                                     "（账本契约缺口，补账或修批次记录，"
                                     "不默认清）"})
        # 指南落地8 三方：未登记明标（旧批次兼容不判损坏）、
        # 同人/兼任点名（登记闸已拦，报警兜旧账/接替塌陷）。
        shang = str(batch.get("尚书真id") or "").strip()
        taizi = str(batch.get("太子真id") or "").strip()
        if not shang or not taizi:
            alerts.append({"type": "批次三方未登记", "id": bid,
                           "detail": f"批次 {bid} 尚书/太子真id未登记"
                                     f"（尚书={shang or '未登记'}，太子="
                                     f"{taizi or '未登记'}，监督={sup}）："
                                     "三方不同人未核，旧批次兼容运行，"
                                     "新批次 batch-register 须给 "
                                     "--shangshu/--taizi 真id"})
        else:
            parties = [("尚书", shang), ("监督", str(sup or "")),
                       ("太子", taizi)]
            dup = [f"{a}与{b}同人（{x}）"
                   for i, (a, x) in enumerate(parties)
                   for b, y in parties[i + 1:] if x and x == y]
            if dup:
                alerts.append({"type": "批次三方同人", "id": bid,
                               "detail": f"批次 {bid} 三方互异被破："
                                         + "；".join(dup)
                                         + "，尚书当场换人对账，"
                                         "不默认清"})
            for role, pid in (("尚书", shang), ("太子", taizi)):
                for c in _batch_member_conflicts(
                        doc, batch.get("成员承诺ids") or [], pid, role):
                    alerts.append({"type": "批次三方兼任", "id": bid,
                                   "detail": f"批次 {bid} {c}，"
                                             "尚书当场换人对账"})
        hb = parse_time(batch.get("心跳时间戳"))
        first_check = parse_time(batch.get("首次检查期限"))
        checks = batch.get("逐路核验记录") or []
        if status == "监督中断":
            alerts.append({"type": "监督中断待恢复", "id": bid,
                           "detail": f"批次 {bid} 监督中断（现任接替人 "
                                     f"{sup} 尚未首个心跳恢复，处置记录见"
                                     "账本同一批次记录）：接替人立即逐路"
                                     "核验发 supervisor-heartbeat，不得"
                                     "假报监督正常"})
        elif hb is not None and (now - hb).total_seconds() > ttl_sec:
            alerts.append({"type": "监督心跳过期", "id": bid,
                           "detail": f"批次 {bid} 监督 {sup} 心跳="
                                     f"{batch.get('心跳时间戳')} 已过期约 "
                                     f"{int((now - hb).total_seconds() // 60)} "
                                     f"分钟（>{ttl_sec // 60} 分钟）：查监督"
                                     "会话/落盘，无回应按升级条件"
                                     f"（{batch.get('升级条件')}）安排接替人 "
                                     f"{batch.get('失联接替人')} 接替"})
        # 条件1：首次逾期与心跳新鲜度解耦独立判定（不进 elif 链）——
        # 每 9 分钟只带处置的新鲜心跳压不住逾期；有核验记录才不报。
        if first_check is not None and first_check < now and not checks:
            hb_note = (f"有心跳无核验（心跳={batch.get('心跳时间戳')}，"
                       "只处置心跳不算逐路核验）" if hb is not None
                       else "无逐路核验记录/心跳")
            alerts.append({"type": "监督首次检查逾期", "id": bid,
                           "detail": f"批次 {bid} 监督 {sup} 首次检查期限 "
                                     f"{batch.get('首次检查期限')} 已过且"
                                     f"{hb_note}：监督未逐路核验或失联，"
                                     "当场催办逐路核验，无回应按升级条件"
                                     f"（{batch.get('升级条件')}）安排接替人 "
                                     f"{batch.get('失联接替人')} 接替"})
        # 指南落地8 核验新鲜度：已有核验且最近核验 >ttl 即报，
        # 与心跳新鲜度解耦（只处置心跳保鲜压不住核验过期）；
        # 无核验归首次逾期不重复报，时刻全不可解析报异常。
        if checks:
            ats = [parse_time(c.get("at")) for c in checks
                   if isinstance(c, dict)]
            ats = [a for a in ats if a is not None]
            if not ats:
                alerts.append({"type": "监督核验时刻不可解析", "id": bid,
                               "detail": f"批次 {bid} 监督 {sup} 逐路"
                                         "核验记录时刻全不可解析，核验"
                                         "新鲜度无法核：监督立即补逐路"
                                         "核验发 supervisor-heartbeat，"
                                         "账本记录待人工对账"})
            elif int((now - max(ats)).total_seconds()) > ttl_sec:
                # 整秒判：时刻落盘秒精度，恰 ttl 分钟不报（微秒截断
                # 不误报），超过 ttl 整秒才报。
                alerts.append({"type": "监督核验过期", "id": bid,
                               "detail": f"批次 {bid} 监督 {sup} 最近"
                                         f"逐路核验={fmt_time(max(ats))} "
                                         f"已过期约 {int((now - max(ats)).total_seconds() // 60)} "
                                         f"分钟（>{ttl_sec // 60} 分钟，"
                                         "心跳新鲜不算核验）：监督立即"
                                         "逐路核验覆盖全部成员或明标"
                                         "未覆盖，无回应按升级条件"
                                         f"（{batch.get('升级条件')}）"
                                         "安排接替人 "
                                         f"{batch.get('失联接替人')} 接替"})
        w = (workers_by_id or {}).get(sup)
        if w is None:
            alerts.append({"type": "监督无登记", "id": bid,
                           "detail": f"批次 {bid} 监督真id {sup} 在 "
                                     "workers-live 无登记：监督未真开工或"
                                     "登记漏了，补登记或换监督（心跳文本"
                                     "不替代真登记）"})
        elif worker_state(w, now, ttl_sec) != "running":
            alerts.append({"type": "监督登记过期", "id": bid,
                           "detail": f"批次 {bid} 监督真id {sup} 登记状态="
                                     f"{worker_state(w, now, ttl_sec)} 心跳="
                                     f"{w.get('heartbeatAt')}：登记过期/"
                                     "已结束下批次心跳不作在岗证据，核"
                                     "监督会话后补登记心跳或接替"})
    return alerts


def reconcile(ledger_path, workers_path, now, ttl_sec=HEARTBEAT_TTL_SEC):
    # 刑部条件4：心跳口径只许更严不许更松，>10 分钟拒绝（不许洗白过期心跳）。
    if ttl_sec is None or int(ttl_sec) <= 0 or int(ttl_sec) > HEARTBEAT_TTL_SEC:
        raise ValueError(f"心跳口径 {ttl_sec} 秒非法：只许 1–{HEARTBEAT_TTL_SEC} 秒"
                         "（--heartbeat-minutes 只许 ≤10，更松拒绝）")
    doc = read_ledger(ledger_path)
    workers, werr = load_workers(workers_path)
    alerts = []
    if werr:
        alerts.append({"type": "登记表不可读", "id": "", "detail": werr})
        workers = workers or []
    by_id = {w.get("id"): w for w in workers}
    # 指南落地4：监督心跳覆盖（与探针共用 batch_supervisor_alerts）。
    batch_alerts = batch_supervisor_alerts(doc, by_id, now, ttl_sec)
    alerts.extend(batch_alerts)
    # 刑部条件2：claimed 只认在跑承诺；登记真在跑但账本非在跑逐条报状态错位。
    claimed = {}  # worker id -> 在跑账本 id
    refs = {}     # worker id -> [引用它的承诺]
    for item in doc["commitments"]:
        for wid in worker_ids_of(item):
            refs.setdefault(wid, []).append(item)
            if item.get("状态") == "在跑":
                claimed.setdefault(wid, item.get("id"))
    for item in doc["commitments"]:
        cid, status = item.get("id"), item.get("状态")
        if status == "在跑":
            wids = worker_ids_of(item)
            live = [w for w in (by_id.get(x) for x in wids) if w]
            if not live:
                alerts.append({
                    "type": "说了没派-在跑无登记", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」账本标在跑，但 "
                              f"workers-live 无登记（查登记id {'/'.join(wids)}）："
                              "说已派/继续背后没真派，或登记漏了，尚书当场核"})
            elif all(worker_state(w, now, ttl_sec) != "running" for w in live):
                desc = "；".join(
                    f"{w.get('id')} 状态={worker_state(w, now, ttl_sec)} "
                    f"心跳={w.get('heartbeatAt')}" for w in live)
                alerts.append({
                    "type": "心跳过期-在跑无活心跳", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」账本标在跑，但登记"
                              f"心跳过期（>{ttl_sec // 60} 分钟）或已结束：{desc}；"
                              "先查产物与会话状态，无心跳通道标未知不自动判死亡"})
        # 刑部条件2：待派/阻塞/待审/封驳返工超巡检同样告警（原只查待派）。
        # 稳定收口15：暂停条目不报超巡检——暂停即不许推进，update-fields
        # 又拒改暂停条目巡检时间，报警不可处置只会永久滚动；误入暂停词
        # 的重复条目同理（R 条承载真实工作、其超巡检照报，负控守）。
        if status in ("待派", "阻塞", "待审", "封驳返工", "未知") \
                and not is_paused(item):
            patrol = parse_time(item.get("巡检时间"))
            if patrol is not None and patrol < now:
                alerts.append({
                    "type": f"{status}超巡检", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」{status}已超巡检时间 "
                              f"{item.get('巡检时间')}（现在 {fmt_time(now)}）："
                              "没人推进也没人报阻塞，尚书当场处置或更新巡检时间"})
        # 刑部条件3：可派失效（任务书改动/过期）对账点名，不等迁在跑才发现。
        if status == "待派" and item.get("可派"):
            task = Path(str(item.get("任务书") or "")).expanduser()
            prep_at = parse_time(item.get("准备时刻"))
            stale = (not task.is_file() or not item.get("任务书指纹")
                     or file_sha256(task) != item.get("任务书指纹")
                     or prep_at is None
                     or prep_at.astimezone(_tz()).date()
                     != now.astimezone(_tz()).date())
            if stale:
                alerts.append({
                    "type": "可派失效", "id": cid,
                    "detail": f"承诺 {cid}「{item.get('目标')}」标可派但任务书"
                              "已改动/缺失或准备已过期：可派失效，须重跑 "
                              "dispatch-prepare，不得按旧清单派"})
    expired_unfinished = []
    _expired_seen = set()
    finished_unledgered = []
    finished_unledgered_outside = 0
    finished_backfill_excluded = 0
    _finished_seen = set()
    for w in workers:
        state = worker_state(w, now, ttl_sec)
        wid = w.get("id")
        if state == "finished":
            # 稳定收口17：finished 无账不自消（见常量注释）。已补账
            # （refs 有引用）不报；补登已交付双条件豁免计数明标；
            # 窗内逐条报，窗外只计数；finishedAt 不可解析/未来时刻
            # 无法证明在窗外，照报并明标。
            if wid in _finished_seen:
                continue
            if wid in refs:
                # 稳定收口19：开路自动入账条目登记已 finished 仍
                # 阻塞待处置——不报 finished登记无账（已有账），
                # 但单独点名待 adjudicate/prepare 处置，不假清零。
                for item in refs[wid]:
                    if item.get("开路自动入账") \
                            and item.get("状态") == "阻塞":
                        alerts.append({
                            "type": "开路自动入账待处置",
                            "id": item.get("id"),
                            "detail": f"登记 {wid}（{w.get('name')}）已 "
                                      f"finished，开路自动入账承诺 "
                                      f"{item.get('id')} 仍阻塞："
                                      + AUTO_LEDGER_MARK
                                      + "；须 adjudicate 对账处置"
                                      "（证据+独审回执）或 prepare "
                                      "双过后按状态机推进，不许收工"
                                      "即清零"})
                continue
            _finished_seen.add(wid)
            if str(wid).startswith("backfill-") and (
                    str(w.get("name") or "").startswith("补登已交付")
                    or str(w.get("task") or "").startswith("补登已交付")):
                finished_backfill_excluded += 1
                continue
            fin = parse_time(w.get("finishedAt"))
            if fin is not None and (now - fin).total_seconds() \
                    > FINISHED_UNLEDGERED_WINDOW_SEC:
                finished_unledgered_outside += 1
                continue
            finished_unledgered.append(wid)
            when = (f"finishedAt={w.get('finishedAt')}"
                    if fin is not None and fin <= now else
                    f"finishedAt={w.get('finishedAt')}（不可解析或未来时刻，"
                    "无法证明在窗外）")
            alerts.append({
                "type": "finished登记无账", "id": wid,
                "detail": f"workers-live 登记 {wid}（{w.get('name')} "
                          f"[{w.get('fn')}] {w.get('task')}）已 finished"
                          f"（{when}，24 小时窗内）但账本无对应承诺："
                          "收工不消欠账，须正规补账（add+任务书四要素，"
                          "prepare 被预检挡迁阻塞留痕勿重复派发）或核明"
                          "为补登已交付后按双条件标记"})
            continue
        if state == "expired":
            # 盲区一（稳定收口10）：登记无 finishedAt 且心跳过期
            # （>ttl 或无心跳）必须报警点名，旧口径只查新鲜在跑路，
            # 过期未收工路（如 xu16-a）漏报。已 finished 不报；
            # 被账本在跑承诺引用者已由「心跳过期-在跑无活心跳」
            # 点名，不重复报；无账/引用非在跑者在此点名。
            if wid in _expired_seen:
                continue
            _expired_seen.add(wid)
            expired_unfinished.append(wid)
            if any(i.get("状态") == "在跑" for i in refs.get(wid, [])):
                continue
            hb = parse_time(w.get("heartbeatAt") or w.get("startedAt"))
            age = (f"，心跳已过期约 "
                   f"{int((now - hb).total_seconds() // 60)} 分钟"
                   if hb is not None else "，无可解析心跳")
            ref_desc = ("账本无对应承诺" if wid not in refs else
                        "账本引用状态=" + "、".join(
                            f"{i.get('id')}:{i.get('状态')}"
                            for i in refs[wid]))
            alerts.append({
                "type": "登记过期未收工", "id": wid,
                "detail": f"workers-live 登记 {wid}（{w.get('name')} "
                          f"[{w.get('fn')}] {w.get('task')}）无 "
                          f"finishedAt、心跳={w.get('heartbeatAt')}"
                          f"{age}（>{ttl_sec // 60} 分钟），{ref_desc}："
                          "过期未决不可默认清，须核会话/产物后补 "
                          "finished，或确认真在跑续心跳并补账"})
            continue
        if state != "running":
            continue
        if wid not in refs:
            alerts.append({
                "type": "登记无账", "id": wid,
                "detail": f"workers-live 在跑登记 {wid}（{w.get('name')} "
                          f"[{w.get('fn')}] {w.get('task')}）账本无对应承诺："
                          "绕账本派活或账本漏登，补账或收工"})
        else:
            for item in refs[wid]:
                if item.get("状态") != "在跑":
                    if item.get("开路自动入账") \
                            and item.get("状态") == "阻塞":
                        # 稳定收口19：已有账不误报登记无账；状态
                        # 错位不洗掉，换单独类型+计数持续点名，
                        # prepare 双过迁在跑前一直可见（防假清零）。
                        alerts.append({
                            "type": "开路自动入账待prepare",
                            "id": item.get("id"),
                            "detail": f"登记 {wid} 真在跑（心跳 "
                                      f"{w.get('heartbeatAt')}），账本"
                                      f"承诺 {item.get('id')}「"
                                      f"{item.get('目标')}」为开路自动"
                                      "入账阻塞条目：" + AUTO_LEDGER_MARK
                                      + "；派活方补家族通道跑 "
                                      "dispatch-prepare 双过后迁在跑，"
                                      "未迁前持续点名不洗白"})
                        continue
                    alerts.append({
                        "type": "状态错位", "id": item.get("id"),
                        "detail": f"登记 {wid} 真在跑（心跳 {w.get('heartbeatAt')}），"
                                  f"但账本承诺 {item.get('id')}「{item.get('目标')}」"
                                  f"状态={item.get('状态')} 非在跑：绕账派活或回账"
                                  "漏了，尚书当场核（待派/阻塞/待审/封驳返工/完成"
                                  "撞上在跑登记一律点名）"})
    # 焊账本：未知/领取/投影不一致报警（账本唯一真相，投影只报警不回写）
    if not doc["meta"].get("fingerprint"):
        # 非空账本缺指纹已在载入时拒绝（条件2），此处只剩空旧账本。
        alerts.append({"type": "账本未焊CAS", "id": "",
                       "detail": "空账本 meta 无 fingerprint（旧格式），下一次机制写入将焊上；"
                                 "非空账本缺指纹载入即拒绝，旧账本须 adopt-legacy 显式采纳留痕"})
    for item in doc["commitments"]:
        cid, status = item.get("id"), item.get("状态")
        if status == "未知":
            alerts.append({"type": "未知待裁定", "id": cid,
                           "detail": f"承诺 {cid}「{item.get('目标')}」状态=未知："
                                     "禁止自动重派，只能 adjudicate 对账裁定后迁移"})
        if claim_expired(item, now) and status in ("待派", "在跑"):
            alerts.append({"type": "领取过期可回收", "id": cid,
                           "detail": f"承诺 {cid} 领取租约已过期"
                                     f"（{claim_of(item).get('holder')} 至 "
                                     f"{claim_of(item).get('expires_at')}）：可 claim 回收重领，"
                                     "旧 token 已失效"})
        if claim_active(item, now) and status not in ("待派", "在跑"):
            alerts.append({"type": "领取状态错位", "id": cid,
                           "detail": f"承诺 {cid} 状态={status} 却有活跃领取"
                                     f"（{claim_of(item).get('holder')}），账本与领取不一致待核"})
    by_cid = {i.get("id"): i for i in doc["commitments"]}
    proj_dir = Path(ledger_path).expanduser().parent
    rs_path = proj_dir / "relay-status.json"
    if rs_path.exists():
        try:
            rs = json.loads(rs_path.read_text(encoding="utf-8"))
            for cid in rs.get("pending_authorized", []) or []:
                it = by_cid.get(cid)
                if it is None or it.get("状态") not in ("待派", "封驳返工", "阻塞"):
                    alerts.append({"type": "投影不一致-relay-status", "id": cid,
                                   "detail": f"relay-status 投影把 {cid} 列待推进，但账本"
                                             f"状态={it.get('状态') if it else '无此承诺'}："
                                             "以账本为准，跑 relay tick 只读巡检刷新投影"})
        except Exception as e:
            alerts.append({"type": "投影不可读-relay-status", "id": "",
                           "detail": f"relay-status.json 不可解析（{e}），以账本为准报警不静默"})
    rstate_path = proj_dir / "relay-state.json"
    if rstate_path.exists():
        try:
            rstate = json.loads(rstate_path.read_text(encoding="utf-8"))
            for pid, pkt in (rstate.get("packets") or {}).items():
                if not isinstance(pkt, dict) or pkt.get("acked_at"):
                    continue
                cid = pkt.get("commitment_id")
                it = by_cid.get(cid)
                if it is None or it.get("状态") in ("完成", "未知"):
                    alerts.append({"type": "投影不一致-relay-state", "id": cid,
                                   "detail": f"relay-state 旧唤醒包 {pid} 未 ack，但账本"
                                             f"{cid} 状态={it.get('状态') if it else '无此承诺'}："
                                             "以账本为准，该包不得再派，裁定关闭时机制退役"})
        except Exception as e:
            alerts.append({"type": "投影不可读-relay-state", "id": "",
                           "detail": f"relay-state.json 不可解析（{e}），以账本为准报警不静默"})
    running = [w.get("id") for w in workers
               if worker_state(w, now, ttl_sec) == "running"]
    auto_pending = [i.get("id") for i in doc["commitments"]
                    if i.get("开路自动入账") and i.get("状态") == "阻塞"]
    return {
        "schema": "execution-loop-reconcile/v1",
        "at": fmt_time(now),
        "ledger": str(ledger_path), "workers": str(workers_path),
        "commitments": len(doc["commitments"]),
        "ledger_version": int(doc["meta"].get("version", 0)),
        "ledger_fingerprint": doc["meta"].get("fingerprint", ""),
        "ledger_running": [i.get("id") for i in doc["commitments"]
                           if i.get("状态") == "在跑"],
        "workers_running": running,
        "workers_expired_unfinished": expired_unfinished,
        "workers_finished_unledgered": finished_unledgered,
        "finished_unledgered_window_hours":
            FINISHED_UNLEDGERED_WINDOW_SEC // 3600,
        "finished_unledgered_outside_window_count":
            finished_unledgered_outside,
        "finished_backfill_excluded_count": finished_backfill_excluded,
        "batches": len(_batches_of(doc)),
        "batches_open": [b.get("batch_id") for b in _batches_of(doc)
                         if isinstance(b, dict)
                         and b.get("状态") != "已收口"],
        "batch_supervisor_alert_count": len(batch_alerts),
        "auto_ledger_pending_prepare_count": len(auto_pending),
        "auto_ledger_pending_prepare_ids": auto_pending,
        "alerts": alerts,
        "ok": not alerts,
        "note": "事后对账检出并告警（宿主回合钩子未接通，不称事前拦截）；"
                "在跑只认登记+心跳≤10分钟；无 finishedAt 且心跳过期"
                "登记逐路点名（登记过期未收工），不默认清；finished "
                "无账 24 小时窗内逐条报 finished登记无账不自消，窗外"
                f"历史 {finished_unledgered_outside} 条不逐条报（计数明标，"
                "窗外不报≠已补账），补登已交付双条件豁免 "
                f"{finished_backfill_excluded} 条（计数明标）；"
                f"开路自动入账阻塞待 prepare {len(auto_pending)} 条"
                "（单独计数明标，登记真在跑逐条报开路自动入账"
                "待prepare、已 finished 报开路自动入账待处置，"
                "不报登记无账亦不洗状态错位）。",
    }


# ---------------------------------------------------------------- 派发包装器
class _PrepareRefuse(Exception):
    pass


class _PrepareIdempotent(Exception):
    pass


def _claim_of(item):
    c = item.get("准备中")
    return c if isinstance(c, dict) else {}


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
PREPARE_RUST_TIMEOUT_SEC = 5  # 子进程超时（同 claim/transition-check）
REFILL_RUST_TIMEOUT_SEC = 5


def _strip_private_facts(obj):
    """送 Rust 前剥掉下划线开头的 Python-only 事实（文案/路径/原值）。"""
    if isinstance(obj, dict):
        return {k: _strip_private_facts(v) for k, v in obj.items()
                if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [_strip_private_facts(v) for v in obj]
    return obj


def _claim_facts(item, now, claim_token=None):
    c = claim_of(item)
    exp = parse_time(c.get("expires_at"))
    return {
        "tokenHash": c.get("token_hash") if isinstance(
            c.get("token_hash"), str) and c.get("token_hash") else None,
        "providedTokenHash": _token_hash(claim_token or ""),
        "expiresAt": int(exp.timestamp()) if exp else None,
        # 微秒整数串: 秒截断曾误判同秒内活跃租约过期 (矩阵抓到),
        # Rust 优先 expiresAtUs, 旧二进制仍读 expiresAt 秒协议。
        "expiresAtUs": str(_epoch_us(exp)) if exp else None,
        "_holder": c.get("holder"),
        "_expiresAtRaw": c.get("expires_at"),
    }


def _guard_facts(ledger_path, doc, now, kill_switch=None,
                 daily_spawn_limit=DAILY_SPAWN_HARD_CAP):
    kill = Path(kill_switch).expanduser() if kill_switch \
        else default_kill_switch(ledger_path)
    day = now.astimezone(_tz()).date().isoformat()
    meta = (doc or {}).get("meta") if isinstance(doc, dict) else None
    daily = meta.get("daily_spawn") if isinstance(meta, dict) else None
    try:
        spawned = int(daily.get(day, 0)) if isinstance(daily, dict) else 0
    except (TypeError, ValueError):
        raise ValueError(
            "账本 meta.daily_spawn 当日已派数畸形，fail-closed 拒绝派发，"
            "账本不变；人工核对账本后重试")
    return {
        "killOn": kill.exists(),
        "dailySpawnLimit": int(daily_spawn_limit)
        if daily_spawn_limit is not None else None,
        "spawnedToday": spawned,
        "hardCap": DAILY_SPAWN_HARD_CAP,
        "_killPath": str(kill),
    }


def _guard_decide(guard):
    """guard_block_reason 纯判定版（同序同文案）：返回 (机器码, 原因)
    或 None。kill 文件存在性/单日已派数由 _guard_facts 提取。"""
    limit = guard["dailySpawnLimit"]
    if limit is not None and limit > guard["hardCap"]:
        return ("daily_limit_over_hard_cap",
                f"单日 spawn 上限参数 {limit} 超硬顶 "
                f"{guard['hardCap']}，拒绝调高护栏")
    if guard["killOn"]:
        return ("kill_switch_on",
                f"kill switch 生效（{guard['_killPath']} 存在）：只告警不派，"
                "人工确认后删该文件才恢复")
    if limit is not None and guard["spawnedToday"] >= limit:
        return ("daily_spawn_full",
                f"单日 spawn 上限已满：今日已派 {guard['spawnedToday']} ≥ 上限 "
                f"{limit}，只告警不派（防烧额度凑假集群）")
    return None


def _idempotent_facts(item, task_path, seats, now, force=False):
    """幂等事实提取：路径/席位/当日/指纹等同性（文件 IO 留 Python），
    合取判定两侧同做（状态须待派在 _prepare_decide/Rust 内判）。"""
    prep_at = parse_time(item.get("准备时刻"))
    return {
        "force": bool(force),
        "dispatchable": bool(item.get("可派")),
        "taskPathSame": _resolved(item.get("任务书") or "/nonexistent")
        == _resolved(task_path),
        "seatsSame": list(item.get("准备席位") or []) == list(seats),
        "preparedToday": prep_at is not None
        and prep_at.astimezone(_tz()).date() == now.astimezone(_tz()).date(),
        "fingerprintSame": Path(task_path).is_file()
        and file_sha256(task_path) == item.get("任务书指纹"),
    }


def _prepare_claim_facts(item, now):
    c = _claim_of(item)
    cat = parse_time(c.get("at"))
    return {
        "hasToken": bool(c.get("token")),
        "ageSec": _age_fact((now - cat).total_seconds())
        if cat is not None else None,
        "_at": c.get("at"),
    }


def _prepare_item_facts(item, claim_token=None):
    facts = {
        "status": str(item.get("状态") or ""),
        "pendingApproval": bool(item.get("待批准")),
        "fields": [list(pair) for pair in _string_pairs(item)],
        "claim": _claim_facts(item, None, claim_token),
    }
    facts.update(_precheck_item_facts(item))
    return facts


def _shared_precheck_facts(quota_live, seat_bindings, now):
    """quota/bindings 文件事实只读一次（prepare 单条/refill 全池共用）。"""
    quota_facts, quota_meta = _quota_facts(quota_live, now)
    if seat_bindings:
        bindings_facts, bindings_meta = _bindings_facts(seat_bindings, now)
    else:
        bindings_facts, bindings_meta = None, None
    return quota_facts, quota_meta, bindings_facts, bindings_meta


def _prepare_facts(phase, item, doc, ledger_path, task_path, seats, now,
                   force=False, kill_switch=None,
                   daily_spawn_limit=DAILY_SPAWN_HARD_CAP,
                   quota_live=None, seat_bindings=None, claim_token=None,
                   shared=None):
    if shared is None:
        shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)
    quota_facts, quota_meta, bindings_facts, bindings_meta = shared
    return {
        "phase": phase,
        "now": int(now.timestamp()),
        "nowUs": str(_epoch_us(now)),
        "item": _prepare_item_facts(item, claim_token),
        "guard": _guard_facts(ledger_path, doc, now, kill_switch,
                              daily_spawn_limit),
        "quota": quota_facts,
        "bindings": bindings_facts,
        "idempotent": _idempotent_facts(item, task_path, seats, now, force),
        "prepareClaim": _prepare_claim_facts(item, now),
        # meta 只供 Rust 预检文案 (source/errorType), 非判定输入。
        "quotaMeta": {"source": quota_meta["source"],
                      "errorType": quota_meta["error_type"] or ""},
        "bindingsMeta": ({"source": bindings_meta["source"],
                          "errorType": bindings_meta["error_type"] or ""}
                         if bindings_meta else None),
        "_quota_meta": quota_meta,
        "_bindings_meta": bindings_meta,
    }


def _prepare_decide(facts):
    """Python prepare 原判定（与 Rust prepare::prepare_check 同口径
    同顺序，仅供回滚与矩阵对照）：返回 (outcome, code, precheck_coded)。
    outcome=proceed/idempotent/reject；phase=pre 含家族额度预检，
    phase=claim 含准备中 claim 新鲜度、不重跑预检；claim_expired
    两阶段同拦（锁内补齐过期复检，防预检后租约过期仍放行）；
    状态只认待派/阻塞/封驳返工（非法状态收紧拒绝，不再漏放注入）。"""
    item = facts["item"]
    status = item["status"]
    if status not in ("待派", "阻塞", "封驳返工"):
        return "reject", "status_not_preparable", []
    if _transition_paused([tuple(pair) for pair in item["fields"]]):
        return "reject", "paused", []
    claim = item["claim"]
    has_hash = bool(claim["tokenHash"])
    expires_us = claim.get("expiresAtUs")
    expires_us = int(expires_us) if expires_us is not None else (
        claim["expiresAt"] * 1_000_000
        if claim["expiresAt"] is not None else None)
    now_us = int(facts["nowUs"]) if facts.get("nowUs") is not None \
        else facts["now"] * 1_000_000
    active = has_hash and expires_us is not None and expires_us > now_us
    expired = has_hash and not active
    if active and claim["providedTokenHash"] != claim["tokenHash"]:
        return "reject", "claim_active_token_mismatch", []
    if expired:
        return "reject", "claim_expired", []
    if item["pendingApproval"]:
        return "reject", "pending_approval", []
    guard = _guard_decide(facts["guard"])
    if guard:
        return "reject", guard[0], []
    if facts["phase"] == "pre":
        _ok, coded, _detail = _family_quota_decide(
            item, facts["quota"], facts["_quota_meta"],
            facts["bindings"], facts["_bindings_meta"])
        if coded:
            return "reject", "family_quota_blocked", coded
    idem = facts["idempotent"]
    if (not idem["force"] and idem["dispatchable"] and status == "待派"
            and idem["taskPathSame"] and idem["seatsSame"]
            and idem["preparedToday"] and idem["fingerprintSame"]):
        return "idempotent", "idempotent", []
    if facts["phase"] == "claim":
        pc = facts["prepareClaim"]
        if pc["hasToken"] and pc["ageSec"] is not None \
                and pc["ageSec"] <= CLAIM_STALE_SEC:
            return "reject", "prepare_in_progress", []
    return "proceed", "proceed", []


def _rust_core_call(subcommand, facts, env_switch, timeout_sec):
    """调 console-core 子命令单判定：返回 (rust_check, 输出dict)。
    env_switch=0 回滚 disabled；缺失/超时/畸形 fail-closed 抛
    ValueError 并明标回滚法。子进程原文不进报错。"""
    if os.environ.get(env_switch) == "0":
        return "disabled", None
    bin_path = os.environ.get("CONSOLE_CORE_BIN") or str(
        REPO / "backend" / "core-rust" / "target" / "release" / "console-core")
    rollback = (f"回滚法：{env_switch}=0 关闭 Rust 校验走纯 Python"
                "（明标 rustCheck=disabled，降级非等价）")

    def fail_closed(detail):
        raise ValueError(
            f"Rust {subcommand} 不可用（{detail}），fail-closed 拒绝，"
            f"账本不变；{rollback}")

    try:
        # ensure_ascii=True: 孤代理等畸形字符串转义后子进程可解析
        # (Rust 侧落 U+FFFD, 不改变暂停关键词判定, 同 claim-check)。
        payload_text = json.dumps(_strip_private_facts(facts),
                                  ensure_ascii=True)
    except Exception as e:
        fail_closed(f"事实序列化异常 {type(e).__name__}")
    try:
        proc = subprocess.run(
            [bin_path, subcommand, "--stdin"],
            input=payload_text,
            text=True, capture_output=True, timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        fail_closed(f"子进程超时 {timeout_sec}s")
    except OSError as e:
        fail_closed(f"二进制缺失/不可执行 {bin_path}（{type(e).__name__}）")
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        fail_closed(f"输出畸形非 JSON（rc={proc.returncode}）")
    if not isinstance(out, dict) or not isinstance(out.get("ok"), bool):
        fail_closed(f"输出畸形缺 ok 布尔（rc={proc.returncode}）")
    return proc, out


def _rust_prepare_check_coded(facts):
    """Rust prepare-check 单判定：返回 (rust_check, outcome, code,
    [(预检机器码, 文案)])；fail-closed 抛 ValueError。文案随判定
    返回，Python 不再重判生成。旧二进制无 precheckMessages 时
    以机器码作文案（仍拒绝，文案降级明标在报告口径）。"""
    got = _rust_core_call("prepare-check", facts, "PREPARE_RUST_CHECK",
                          PREPARE_RUST_TIMEOUT_SEC)
    if got[0] == "disabled":
        return "disabled", None, None, []
    proc, out = got
    if out["ok"] and proc.returncode == 0 \
            and out.get("outcome") in ("proceed", "idempotent"):
        return "ok", out["outcome"], out["outcome"], []
    if not out["ok"] and proc.returncode == 1 \
            and isinstance(out.get("code"), str):
        codes = out.get("precheckCodes")
        codes = [str(c)[:64] for c in codes] if isinstance(codes, list) \
            else []
        messages = out.get("precheckMessages")
        messages = [str(m)[:500] for m in messages] \
            if isinstance(messages, list) else []
        coded = [(c, messages[i] if i < len(messages) else c)
                 for i, c in enumerate(codes)]
        return "rejected", "reject", out["code"][:64], coded
    raise ValueError(
        f"Rust prepare-check 输出与退出码矛盾（ok={out['ok']} "
        f"rc={proc.returncode}），fail-closed 拒绝，账本不变；"
        "回滚法：PREPARE_RUST_CHECK=0 关闭 Rust 单判定走纯 Python"
        "（明标 rustCheck=disabled，降级非等价）")


def _rust_prepare_check(facts):
    """兼容签名（矩阵/自测比机器码）：返回 (rust_check, outcome,
    code, precheck_codes)。"""
    rust_check, outcome, code, coded = _rust_prepare_check_coded(facts)
    return rust_check, outcome, code, [c for c, _m in coded]


def _prepare_single(facts):
    """prepare Rust 单判定（补位续批B全量矩阵零不一致后由双判定
    切换）：返回 (outcome, code, precheck_coded, rust_check, "")。
    Python 只提取事实；PREPARE_RUST_CHECK=0 回滚 Python 原判定
    并明标降级非等价。"""
    rust_check, outcome, code, coded = _rust_prepare_check_coded(facts)
    if rust_check == "disabled":
        py_outcome, py_code, py_coded = _prepare_decide(facts)
        return py_outcome, py_code, py_coded, "disabled", ""
    return outcome, code, coded, "ok", ""



def _prepare_check_note(rust_check):
    return ("prepare判定=rust单判定" if rust_check == "ok" else
            "prepare判定=disabled（PREPARE_RUST_CHECK=0 回滚纯 "
            "Python，降级非等价）")


def _guard_message(facts):
    """guard 拒绝文案（事实组装，非判定）：判定码已由单判定给出。"""
    decided = _guard_decide(facts["guard"])
    if decided:
        return decided[1]
    return "guard 护栏拦截（kill switch/单日上限），不注入不过闸不派"



def _refill_item_facts(item):
    priority = item.get("优先级", 100)
    if not isinstance(priority, (int, float)) or isinstance(priority, bool):
        priority = 100
    else:
        # NaN/Infinity 排序两侧口径不一且非合法 JSON 数; 超大整数
        # f64 舍入会改排序。提取端统一有限 float (同 claim 微秒口径:
        # 两侧同吃净化事实), 非有限按缺省 100。
        import math
        try:
            priority = float(priority)
        except OverflowError:
            priority = math.copysign(1.7976931348623157e308, priority)
        if not math.isfinite(priority):
            priority = 100.0
    depends = item.get("依赖", [])
    locks = item.get("写锁", [])
    facts = {
        "id": str(item.get("id") or ""),
        "status": str(item.get("状态") or ""),
        "priority": priority,
        "createdAt": str(item.get("创建时间") or ""),
        "pendingApproval": bool(item.get("待批准")),
        "fields": [list(pair) for pair in _string_pairs(item)],
        "claim": _claim_facts(item, None),
        "depends": [str(d) for d in depends] if isinstance(depends, list)
        else [],
        "locksNormalized": [normalize_lock(lk) for lk in locks]
        if isinstance(locks, list) else [],
        "dispatchable": bool(item.get("可派")),
        "_item": item,
    }
    facts.update(_precheck_item_facts(item))
    facts["reviewer"] = str(item.get("审查席") or "")
    return facts


def _refill_facts(doc, running_count, target, now, review_capacity=3,
                  daily_spawn_limit=50, kill_on=False, quota_live=None,
                  seat_bindings=None, shared=None):
    if shared is None:
        shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)
    quota_facts, quota_meta, bindings_facts, bindings_meta = shared
    day = now.astimezone(_tz()).date().isoformat()
    meta = doc.get("meta") if isinstance(doc, dict) else None
    daily = meta.get("daily_spawn") if isinstance(meta, dict) else None
    try:
        spawned = int(daily.get(day, 0)) if isinstance(daily, dict) else 0
    except (TypeError, ValueError):
        raise ValueError(
            "账本 meta.daily_spawn 当日已派数畸形，fail-closed 不推荐补派；"
            "人工核对账本后重试")
    return {
        "now": int(now.timestamp()),
        "nowUs": str(_epoch_us(now)),
        "target": int(target),
        "runningCount": int(running_count),
        "killOn": bool(kill_on),
        "dailySpawnLimit": int(daily_spawn_limit)
        if daily_spawn_limit is not None else None,
        "spawnedToday": spawned,
        "reviewCapacity": int(review_capacity)
        if review_capacity is not None else None,
        "quota": quota_facts,
        "bindings": bindings_facts,
        "items": [_refill_item_facts(it) for it in doc["commitments"]],
        "quotaMeta": {"source": quota_meta["source"],
                      "errorType": quota_meta["error_type"] or ""},
        "bindingsMeta": ({"source": bindings_meta["source"],
                          "errorType": bindings_meta["error_type"] or ""}
                         if bindings_meta else None),
        "_quota_meta": quota_meta,
        "_bindings_meta": bindings_meta,
        "_spawned_today": spawned,
    }


def _refill_decide(facts):
    """Python refill 原判定（与 Rust prepare::refill_check 同口径
    同顺序，仅供回滚与矩阵对照）：返回 dict(gap/want/daily_left/recommend/skipped)，
    skipped 每项 {id, code, precheck_coded, detail}，detail 供
    原因文案（领取人/未满足依赖/写锁冲突/审查负载）。"""
    items = facts["items"]
    gap = max(0, facts["target"] - facts["runningCount"])
    limit = facts["dailySpawnLimit"]
    daily_left = limit - facts["spawnedToday"] if limit is not None else None
    if facts["killOn"] or (daily_left is not None and daily_left <= 0):
        want = 0
    elif daily_left is not None:
        want = min(gap, daily_left)
    else:
        want = gap
    status_by_id = {}
    for it in items:
        status_by_id[it["id"]] = it["status"]
    held_locks = []  # [(规范化锁, 占用承诺id, 状态)]
    for it in items:
        if it["status"] in ("在跑", "待审"):
            for nl in it["locksNormalized"]:
                if nl:
                    held_locks.append((nl, it["id"], it["status"]))
    review_load = {}
    for it in items:
        if it["status"] == "待审" and it["reviewer"]:
            review_load[it["reviewer"]] = \
                review_load.get(it["reviewer"], 0) + 1
    pool = [i for i in items if i["status"] in ("待派", "封驳返工")]
    pool.sort(key=lambda i: (i["priority"], i["createdAt"], i["id"]))
    recommend, skipped = [], []
    for it in pool:
        cid = it["id"]

        def skip(code, coded=None, detail=None):
            skipped.append({"id": cid, "code": code,
                            "precheck_coded": coded or [],
                            "detail": detail or {}})

        if it["pendingApproval"]:
            skip("pending_approval")
            continue
        if _transition_paused([tuple(p) for p in it["fields"]]):
            skip("paused")
            continue
        claim = it["claim"]
        _exp_us = claim.get("expiresAtUs")
        _exp_us = int(_exp_us) if _exp_us is not None else (
            claim["expiresAt"] * 1_000_000
            if claim["expiresAt"] is not None else None)
        _now_us = int(facts["nowUs"]) if facts.get("nowUs") is not None \
            else facts["now"] * 1_000_000
        if claim["tokenHash"] and _exp_us is not None and _exp_us > _now_us:
            skip("claim_active", detail={
                "holder": claim["_holder"],
                "expires_at": claim["_expiresAtRaw"]})
            continue
        _ok, coded, _detail = _family_quota_decide(
            it, facts["quota"], facts["_quota_meta"],
            facts["bindings"], facts["_bindings_meta"])
        if coded:
            skip("family_quota_blocked", coded=coded)
            continue
        unmet = [d for d in it["depends"]
                 if status_by_id.get(d) != "完成"]
        if unmet:
            skip("dependency_unmet", detail={"unmet": unmet})
            continue
        clash = []
        for lk in it["locksNormalized"]:
            for held, owner, ostatus in held_locks:
                if locks_conflict(lk, held):
                    clash.append((lk, held, owner, ostatus))
        if clash:
            skip("lock_conflict", detail={"clash": clash})
            continue
        reviewer = it["reviewer"]
        capacity = facts["reviewCapacity"]
        if reviewer and capacity is not None \
                and review_load.get(reviewer, 0) >= capacity:
            skip("review_capacity_full", detail={
                "reviewer": reviewer, "capacity": capacity,
                "load": review_load.get(reviewer, 0)})
            continue
        if len(recommend) >= want:
            skip("refill_quota_full")
            continue
        recommend.append(cid)
        for nl in it["locksNormalized"]:
            if nl:
                held_locks.append((nl, cid, "已推荐"))
        if reviewer:
            review_load[reviewer] = review_load.get(reviewer, 0) + 1
    return {"gap": gap, "want": want, "daily_left": daily_left,
            "recommend": recommend, "skipped": skipped,
            "pool_ids": [i["id"] for i in pool]}


def _refill_skip_detail(code, detail, clash):
    """Rust detail 按跳过码只留相关键（与 Python 原判定 detail 同形）。"""
    if code == "dependency_unmet":
        return {"unmet": [str(d) for d in detail.get("unmet") or []
                          if isinstance(d, str)]}
    if code == "lock_conflict":
        return {"clash": [[str(v) for v in row] for row in clash
                          if isinstance(row, list) and len(row) == 4]
                if isinstance(clash, list) else []}
    if code == "review_capacity_full":
        return {
            "reviewer": detail.get("reviewer")
            if isinstance(detail.get("reviewer"), str) else "",
            "capacity": int(detail["capacity"])
            if isinstance(detail.get("capacity"), (int, float)) else None,
            "load": int(detail["load"])
            if isinstance(detail.get("load"), (int, float)) else 0,
        }
    return {}


def _rust_refill_check(facts):
    """Rust refill-check 单判定：返回 (rust_check, outcome_dict)；
    fail-closed 抛 ValueError（调用方不推荐明标）。skipped 含
    precheck_coded 文案与 detail（依赖/写锁/审查负载）。"""
    got = _rust_core_call("refill-check", facts, "REFILL_RUST_CHECK",
                          REFILL_RUST_TIMEOUT_SEC)
    if got[0] == "disabled":
        return "disabled", None
    proc, out = got
    valid = out["ok"] and proc.returncode == 0 \
        and isinstance(out.get("gap"), (int, float)) \
        and isinstance(out.get("want"), (int, float)) \
        and isinstance(out.get("recommend"), list) \
        and all(isinstance(x, str) for x in out["recommend"]) \
        and isinstance(out.get("skipped"), list) \
        and all(isinstance(x, dict) and isinstance(x.get("id"), str)
                and isinstance(x.get("code"), str)
                for x in out["skipped"])
    if not valid:
        raise ValueError(
            f"Rust refill-check 输出畸形（ok={out['ok']} "
            f"rc={proc.returncode}），fail-closed 拒绝，账本不变；"
            "回滚法：REFILL_RUST_CHECK=0 关闭 Rust 单判定走纯 Python"
            "（明标 rustCheck=disabled，降级非等价）")

    def skipped_entry(x):
        codes = [str(c)[:64] for c in x.get("precheckCodes") or []
                 if isinstance(c, str)]
        messages = x.get("precheckMessages")
        messages = [str(m)[:500] for m in messages] \
            if isinstance(messages, list) else []
        detail = x.get("detail") if isinstance(x.get("detail"), dict) \
            else {}
        clash = detail.get("clash")
        return {
            "id": x["id"], "code": x["code"][:64],
            "precheck_codes": codes,
            "precheck_coded": [(c, messages[i] if i < len(messages) else c)
                               for i, c in enumerate(codes)],
            "detail": _refill_skip_detail(x["code"], detail, clash),
        }
    return "ok", {
        "gap": int(out["gap"]), "want": int(out["want"]),
        "daily_left": int(out["dailyLeft"])
        if isinstance(out.get("dailyLeft"), (int, float)) else None,
        "recommend": list(out["recommend"]),
        "skipped": [skipped_entry(x) for x in out["skipped"]],
    }




def _refill_skip_reason(entry, kill_on=False, daily_left=None,
                        dispatchable=True):
    """refill 跳过挡因文案唯一口径：refill-plan 与 reserve_assessment
    （探针 queue.skipped/actions）共用，不各写一套。entry 形状
    {code, precheck_coded, detail}，_reason 显式覆盖优先。
    refill_quota_full 且非 dispatchable（want 被 kill/单日上限封顶
    为 0、不是真可派）点名真因，不写「名额已满留待下一批」误导
    只看 skipped 的读者；dispatchable 的名额已满类仍写名额已满。"""
    if entry.get("_reason"):
        return entry["_reason"]
    code, detail = entry["code"], entry.get("detail") or {}
    if code == "refill_quota_full" and not dispatchable:
        if kill_on:
            return "kill switch 生效，只告警不派"
        if daily_left is not None and daily_left <= 0:
            return "单日 spawn 上限已满，只告警不派"
    if code == "pending_approval":
        return "待批准（审批默认开，不先斩后奏）"
    if code == "paused":
        return "暂停项目不领取（规范化全字段匹配）"
    if code == "claim_active":
        return (f"已被 {detail.get('holder')} 独占领取"
                f"（租约至 {detail.get('expires_at')}），重复触发不双派")
    if code == "family_quota_blocked":
        return ("家族/额度预检阻塞："
                + "；".join(msg for _c, msg in entry["precheck_coded"]))
    if code == "dependency_unmet":
        return f"依赖未满足：{'、'.join(detail['unmet'])} 未完成/不存在"
    if code == "lock_conflict":
        return "写锁冲突不并行（规范化后判）：" + "；".join(
            f"{lk} 与 {held} 冲突，已被 {owner}（{ostatus}）占用"
            for lk, held, owner, ostatus in detail["clash"])
    if code == "review_capacity_full":
        return (f"审查席 {detail['reviewer']} 待审已达容量上限 "
                f"{detail['capacity']}（现 {detail['load']}）")
    if code == "fail_closed":
        return "预检判定不可用 fail-closed，不标可派"
    return "本轮补满名额已满，留待下一批"


def _dispatchable_from_refill(plan, kill_on, daily_left):
    """refill 计划 → 真可派 id（reserve 语义唯一口径）：recommend +
    仅因补满名额已满（refill_quota_full）跳过者；kill 生效或单日
    上限已满时名额已满不是真可派、不计。额度/依赖/锁/审查容量/
    claim/暂停/待批准/fail-closed 挡一律不算。"""
    quota_full_ok = not kill_on and not (
        daily_left is not None and daily_left <= 0)
    return list(plan["recommend"]) + [
        e["id"] for e in plan["skipped"]
        if e.get("code") == "refill_quota_full" and quota_full_ok]


# ------------------------------------------------ 不依赖 GLM 储备候选
# 指南 v3 硬差距2 / 指南落地2：reserve_needed 且待派被额度挡时，
# 程序化给出「不依赖 GLM 编码」的储备子项候选建议，不再靠人记性
# 拆。候选只是建议：不自动入账、不自动派发、不绕 claim/prepare
# 预检、不改原条目负责席冒充已改派；GLM 编码路数仍明标降级未
# 达标，候选不计 GLM 路数。席位只认 seat-bindings 真相源、额度
# 只认 quota-live 真读，任一读不到/stale/指纹不符 fail-closed
# 明标不可生成，不编造席位与额度。
_QUOTA_BLOCK_CODES = {
    "remain_exhausted", "remain_unknown", "provider_missing",
    "provider_not_ok", "quota_missing", "quota_unreadable",
    "quota_bad_structure", "quota_stale", "quota_fetched_missing",
    "quota_fetched_future", "quota_fetched_stale",
}
# 目标/下一动作/阻塞原因/验收明示须外部条件才成立的动作：拆
# 子项不得绕过。只扫目标+下一动作+阻塞原因+验收（范围/保留项
# 常写「未推云端」等禁区，扫它会把禁区误判成待办；阻塞原因/
# 验收写明外部条件与目标同义，必须扫）。判定三层（指南落地2
# 返工4，刑部终复核封驳第四次同面后共现收口，不再逐词补表）：
# ①外部模式：强词根后 0–4 字窗口（不跨分句）内出现后/以后/
# 之后/完成/完毕/结束/成功/通过/生效/就绪即命中，任意短插入
# （成功/通过/PR/进去/完等）不再逐个枚举；等/待/须/收到/拿到
# +强词根同判；目的地/人称/英文/额度重置/通道恢复补齐。弱词
# 根（同意/确认）不放窗口、只认人称或等/待/须语境，防误伤。
# ②共现默认不可拆（_splittable_whitelist）：安全子项类型与外
# 部域提及（强词根裸用+状态/决策词+外部域名词+英文域词）在扫
# 描字段中共现即默认不可拆点名共现词——依赖换才/时/一旦/如果
# /拍板/到手等任何说法都不再逐词追。
# ③规范模板唯一 generated 路径（指南落地2返工10收口明示、
# 返工11刑部终复核8后取消否定禁区自由文本 generated 路径、
# 返工12刑部终复核9后规范化扩 C*/M*+compact 第二扫描）：
# 明示只认下一动作经 _reserve_normalize（NFKC+剔 Unicode 类
# 别 C* 全部与 M* 全部，三处扫描与模板判定共用同一函数）后
# 严格全等规范模板「现在可独立做：只读核查/清单重冻/390核
# 验/文档脱敏」且其它字段无未覆盖外部域提及/限定/否定语义/
# 依赖标记（原分句文本与 compact 第二文本双扫，compact 只留
# [a-z0-9\u4e00-\u9fff] 再跑四类检查、只加挡不加豁免，空白
# 字形/分隔符/标点拆已知脏词同判）；自由
# 文本声明与否定禁区自由文本（未推云端只读核查等）一律不算
# 明示默认不可拆明标「非规范模板」，否定禁区提及仅作模板正
# 例其它字段豁免。限定扩全文、尾扫补莫/甭/非/毋与分句末语
# 素及状态子类保留。生成率下降属预期保守代价（一条一模板类
# 型）；候选仍建议-only 派活核对模板属实。
_EXT_STRONG_ROOT = (
    r"(?:部署|上线|发布|发版|上架|切流|灰度|合并|并入|批准|审批|"
    r"审核|授权|点头|登录|上传|推送|同步|付款|支付|充值|续费|"
    r"开通|回复)")
_EXT_WINDOW = r"[^；。，、：:/\n|,;.!?]{0,4}?"
_EXT_SUFFIX = r"(?:以后|之后|后)"
_EXT_RESULT = r"(?:完成|完毕|结束|成功|通过|生效|就绪)"
_EXT_INSERT = (r"(?:了|完|结束|完毕|完成|好|同意|确认|过|上|"
               r"看过|试过|验收|主干|主分支|main|到云端|到远程|"
               r"到线上|到生产|云端|远程|线上|生产|仓库)*")
_EXTERNAL_PATTERNS = tuple(re.compile(pat) for pat in (
    # 强词根+0–4字窗口+后/以后/之后/完成/完毕/结束/成功/通过/
    # 生效/就绪（部署成功后/审批通过后/合并PR后/登录进去以后/
    # 支付完成以后/她回复后/账号开通后/上架后/切流后/灰度后）
    _EXT_STRONG_ROOT + _EXT_WINDOW
    + r"(?:以后|之后|后|完成|完毕|结束|成功|通过|生效|就绪)",
    # 强词根+完/好了（部署完/上线好了，无后缀亦算）
    _EXT_STRONG_ROOT + r"(?:完|好了)(?:了)?" + _EXT_SUFFIX + r"?",
    # 上完线以后（上线词根被插入拆开）/上生产以后
    r"上(?:完|好|了)?(?:线|生产)" + _EXT_INSERT + _EXT_SUFFIX,
    # 等/待/须/收到/拿到(+她/用户/绽)+强词根（等授权/待批准/
    # 须批准/等回复/收到回复后/拿到授权）
    r"(?:等|待|须|收到|拿到)(?:她|用户|绽)?" + _EXT_STRONG_ROOT
    + _EXT_WINDOW + _EXT_SUFFIX + r"?",
    # 弱词根只认等/待/须语境（等同意/等确认；清单确认后不误判）
    r"(?:等|待|须)(?:她|用户|绽)?(?:同意|确认)",
    # 等/待/须+真机（等真机）
    r"(?:等|待|须)(?:她|用户|绽)?真机",
    # 额度重置/通道恢复算外部条件（返工3裁定）：等额度重置后/
    # 通道恢复后/等额度/等通道恢复
    r"额度[^；。，、：:/\n|,;.!?]{0,2}?重置|通道[^；。，、：:/\n|,;.!?]{0,2}?恢复",
    r"(?:等|待|须)(?:额度|通道)(?:重置|恢复)?",
    # 目的地：动作+(到/入/至)+云端/远程/线上/生产/正式环境/
    # 生产环境/服务器/GitHub/仓库/主分支/分支/PR/main（推到
    # GitHub后/上传到服务器以后/发布到生产环境后/更新到云端
    # 以后/发到线上以后/传到云端以后/合并分支后）
    r"(?:同步|推送|推|上传|部署|合并|并入|发布|更新|发|传)"
    r"(?:到|入|至)"
    r"(?:云端|远程|线上|生产环境|正式环境|生产|正式|服务器|"
    r"github|仓库|主分支|分支|pr|main)"
    + _EXT_INSERT + _EXT_SUFFIX + r"?",
    # 无「到」目的地（推云端/同步到云端以后/合并主分支/推仓库）
    r"(?:同步|推送|推|上传|部署|合并|并入)(?:到|入|至)?"
    r"(?:云端|远程|线上|生产|服务器|github|主分支|分支|pr|"
    r"主干|main|仓库)"
    + _EXT_INSERT + _EXT_SUFFIX + r"?",
    # 部署到（裸「部署到」亦为外部动作）
    r"部署到",
    # 正式上线/发布上线/部署上线
    r"(?:正式|发布|部署)上线",
    # 正式版/线上/空间/空间版/云端/正式环境/生产环境+更新
    # （正式版更新后/线上更新后/空间更新后/云端更新后）
    r"(?:正式版|线上|空间版|空间|云端|正式环境|生产环境)更新"
    + _EXT_SUFFIX + r"?",
    # 她/用户/绽+看过/试过/验收/回复/同意/确认/点头/批准/授权/
    # 真机（她回复后/绽看过以后/用户看过后/她试过后/她同意以后）
    r"(?:她|用户|绽)(?:看过|试过|验收|回复|同意|确认|点头|批准|"
    r"授权|真机)" + _EXT_INSERT + _EXT_SUFFIX + r"?",
    # 真机/手机(上)+看完/试完/看过/试过/验收/确认/后（真机看完
    # 以后/真机上看过以后/手机上验收后/真机后）
    r"(?:真机|手机)上?(?:看完|试完|看过|试过|验收|确认)?(?:了)?"
    + _EXT_SUFFIX,
    r"真机(?:验收|看过|试过|确认|看完|试完)",
    # 登录账号/重新登录/用户登录/登进去以后/登上账号以后
    r"登录账号|重新登录|用户登录|登上账号",
    r"登(?:进去|入|上)" + _EXT_INSERT + _EXT_SUFFIX,
    # 换(新/了新/好/了)钥匙/密钥（换新钥匙以后/换了新密钥后）
    r"换(?:了新|新|好|了)?(?:钥匙|密钥)(?:了)?" + _EXT_SUFFIX + r"?",
    # 付(完)款（付完款以后）；裸付款/充值亦为外部动作（原88词）
    r"付(?:完|了)?款(?:了)?" + _EXT_SUFFIX + r"?|充值|付款",
    # 真发后/真回复
    r"真发" + _EXT_SUFFIX + r"|真回复",
    # 英文 deploy/push/merge+0–4字窗口+后/以后（deploy完以后/
    # deploy成功后/push到远程以后）；deployed/merged/pushed/
    # released+后/以后
    r"(?:deploy|push|merge)" + _EXT_WINDOW + _EXT_SUFFIX,
    r"(?:deployed|merged|pushed|released)" + _EXT_SUFFIX,
))
# 分句分隔符：否定不跨分句（；。，、：:/换行| 全认，指南落地2
# 返工2刑部复审封驳：换分隔符不得吞外部条件）。
_EXT_CLAUSE_SEPS = "；。，、：:/\n|,;.!?"
# 否定只认紧邻命中词前（未推云端/禁止推云端/不得推云端/不推
# 云端）；不只是/不难等非紧邻否定不吞；不得不/不能不为双重
# 否定不吞命中（不得不等部署后/不能不等授权后仍为外部条件）。
_EXT_NEGATIONS = ("禁止", "不得", "不能", "不", "未", "勿", "禁")
# 否定语义例外（返工9尾扫补齐，刑部终复核6封驳项2）：提及/
# 命中/声明之后出现否定语义形态任一，否定不覆盖/声明不算明示
# ——「未推云端只读核查，难搞/未上线只读核查，未能进行/不部
# 署只读核查，不通/现在可独立做只读核查，别做/与部署无关只
# 读核查，禁止进行/现在可独立做只读核查，有困难/先搁置/暂
# 停/受阻/卡住了/暂缓进行/有障碍/推迟进行/条件欠缺/
# impossible」语义恰是做不了，不得被否定禁区豁免或明示放行。
# 语义判定结构化为形态类+状态闭类词，不再逐说法补表：任意汉
# 字+不+任意汉字（X不Z，行不通/做不来同判）+分句起头（分隔
# 符后/扫描尾起头）不+任意汉字（，不通/，不成同判）+没/无/
# 未/难/别/勿/禁+任意汉字（没戏/无力/未能/难搞/别做/勿推
# 进/禁止进行同判，与没/无同构泛化）+状态类闭类词（搁置/暂
# 停/停滞/受阻/遇阻/卡住/暂缓/推迟/障碍/阻碍/僵局/瓶颈/欠
# 缺/尚缺/困难等+英文 impossible/cannot/stuck 等）。扫描前剔
# 除有效明示声明片段与否定禁区提及片段（不依赖上线内「不」/
# 与部署无关内「无」/双禁区未推云端，未上线内后一禁区的
# 「未」不自伤，剔除处以分句分隔符占位防跨界拼形；伪明示不
# 剔除、不作盾），跨分句分隔符（；。，、：:/换行|）续看至扫
# 描文本尾，不以安全子项为停点（语义在安全子项之后照判，安
# 全子项写法不作盾）。三处判定（_external_action_hit 外部模
# 式/_domain_mention_negated 共现否定覆盖/_valid_declaration
# _spans 声明后否决）共用同一形态与尾扫；真禁区（未推云端只
# 读核查/禁止推云端清单重冻/不部署只读核查现状/未上线/不登
# 录）尾部无此形态仍豁免。保守误挡明标接受：尾部带未定/难
# 得/别名/禁区/查不改/无误类字样亦挡，生成率下降属预期保守
# 代价，与甲保守口径一致。不宣称状态同义全覆盖。
_NEGATION_STATE_WORDS = (
    "搁置", "暂停", "停滞", "停摆", "受阻", "遇阻", "卡住",
    "卡壳", "暂缓", "推迟", "延后", "延期", "障碍", "阻碍",
    "僵局", "瓶颈", "欠缺", "尚缺", "困难", "难题", "困境",
    "受限", "中断", "中止", "悬置", "挂起", "待定", "堵塞",
    "堵住", "悬着", "黄了", "泡汤", "告吹", "瘫痪", "趴窝",
    "冻住", "停工", "崩了", "挂了", "举步维艰", "干瞪眼",
    "爱莫能助", "是假的", "纯属虚构", "空谈",
    "impossible", "cannot", "can't", "unable", "stuck",
    "postponed", "delayed", "suspended", "onhold", "failed",
    "broken", "unavailable", "notpossible")
_NEGATION_SEMANTIC_RE = re.compile(
    r"[\u4e00-\u9fff]不[\u4e00-\u9fff]"
    r"|(?:^|[；。，、：:/\n|,;.!?])不[\u4e00-\u9fff]"
    r"|[没无未难别勿禁莫甭非毋][\u4e00-\u9fff]"
    r"|[不没未难别勿禁莫甭非毋无](?=[；。，、：:/\n|,;.!?]|$)"
    r"|" + "|".join(re.escape(w) for w in _NEGATION_STATE_WORDS))


def _strip_declaration_spans(text, spans, start=0):
    """text[start:] 剔除 spans 片段（以；占位防跨界拼形）后返回。"""
    parts, prev = [], start
    for s, e in sorted(spans):
        if e <= start or e <= prev:
            continue
        s = max(s, start)
        if s < prev:
            prev = e
            continue
        parts.append(text[prev:s])
        parts.append("；")
        prev = e
    parts.append(text[prev:])
    return "".join(parts)


def _negation_semantic_after(text, end):
    """end 之后（跨分句至文本尾）有无泛化否定语义。

    扫描前剔除有效明示声明片段与否定禁区提及片段
    （_valid_declaration_spans/_semantic_tail_hit 定义在下方，
    调用时已加载；伪明示不剔除、不作盾，双禁区后一禁区的未/
    禁不自伤），不以安全子项为停点（语义在安全子项之后照
    判），保真禁区正例（未推云端只读核查后文处置/验收字样无
    语义形态不误挡）。声明后否决在 _valid_declaration_spans
    内以同一尾扫只查声明之后（右至左逐命中剔除其后有效声明
    片段），不经本函数防递归。"""
    return _semantic_tail_hit(text, end, _valid_declaration_spans(text))
# 厂商家族组键（指南落地2返工，刑部封驳2）：家族按厂商模型线计，
# 同厂商不同通道同组不得配对。只用于候选建议配对判定，不改
# 预检/Rust 判定口径。余通道各组（组键=通道键）。
_VENDOR_FAMILY_GROUPS = {
    "antigravity": "google-gemini", "gemini-cli": "google-gemini",
    "claude-code": "anthropic-claude", "muse-host": "anthropic-claude",
    "qoder": "qoder", "qoder-cn": "qoder",
}
# 壳通道（指南落地2返工2附带项）：zcode 跑 GLM 模型线、
# opencode-go 为多模型壳，背后模型线未核实前不列可用、不参与
# 配对（配对独立性与「不依赖 GLM」均无据），明标原因；绑定
# 真相源带已核模型线后再按模型线组键判，不在此猜。
_SHELL_CHANNELS_UNVERIFIED = {"zcode", "opencode-go"}


def _vendor_family_group(chan):
    key = _family_key(chan) if chan else ""
    return _VENDOR_FAMILY_GROUPS.get(key, key)


_NON_GLM_SUBTASK_TYPES = {
    "只读核查": "只读核对现状/证据/入口并落盘结论，不改生产、不编码",
    "清单重冻": "重冻清单/对账口径并逐项标注差异，不改账本真相",
    "390核验": "390px 视口只读核验布局/溢出/触控并留截图证据",
    "文档脱敏": "文档/仓库文本脱敏核查（路径/密钥/私人信息扫描）",
}


_RESERVE_SCAN_FIELDS = ("目标", "下一动作", "阻塞原因", "验收")


def _reserve_normalize(raw, strip_only=False):
    """储备判定规范化唯一函数（返工11 NFKC+类别剔除、返工12
    刑部终复核9封驳项1扩类别全收）：unicodedata.normalize
    ("NFKC", raw) 后小写，再按 Unicode 类别剔除 C* 全部
    （Cc/Cf/Co/Cn/Cs）与 M* 全部（Mn/Mc/Me）（保守剔除明
    标：扫描判定文本中控制/格式/私用/未赋值/代理与组合记号
    一律剔除，按类别收口不逐字符补表；模板被 C/M 类字符拆
    字/尾随经剔除后认模板，与原 Cf/Mn 同口径明标），分句分
    隔符保留（全角；，：？经 NFKC 折半角同认；换行属 Cc 剔
    除）。外部模式/共现否定覆盖/规范模板其它字段三处扫描文
    本与模板判定同源共用本函数：扫描文本去全部空白
    （strip_only=False，推 云端/deploy 以后同判）；模板判定
    只剔首尾空白、保留内部空白（strip_only=True，内部空格仍
    为近似模板不可拆）。全角/圈字/数学粗体 maybe、零宽与未
    列格式字符（U+2064/U+200E/U+2061 等 Cf）、Mc U+093E/
    Cc U+0000/U+0001/Co U+E000/Cn U+0378/Me 等拆可能/暂
    停/未能/部署/maybe、组合记号 U+0301 拆可能，规范化后
    与已知脏词同判；空白字形（Lo U+3164/U+115F、So
    U+2800）与分隔符/标点拆词由 compact 第二扫描收口（见
    _compact_scan_reason）；全角数字３９０/全角冒号经 NFKC
    折半角照认模板。"""
    text = unicodedata.normalize("NFKC", str(raw or "")).lower()
    text = "".join(ch for ch in text
                   if unicodedata.category(ch)[0] not in ("C", "M"))
    if strip_only:
        return text.strip()
    return "".join(text.split())


def _reserve_scan_text(item):
    raw = "；".join(str(item.get(k) or "")
                    for k in _RESERVE_SCAN_FIELDS)
    return _reserve_normalize(raw)


def _external_action_hit(item):
    """目标/下一动作/阻塞原因/验收含外部条件模式时返回命中文本。

    匹配前去空格并小写（推 云端/部署 后/deploy 以后同判）；
    字段间以分句分隔符拼接，否定不跨字段/分句。否定只认同
    分句内紧邻命中词前的未/不/勿/禁止/不得/不能/禁，且
    不得不/不能不双重否定不吞命中。逐个命中判定：前一命中
    被否定吞掉时继续看后一命中（未等授权…等授权后登记）。
    范围/保留项不扫（禁区表述不误判成待办）。"""
    text = _reserve_scan_text(item)
    hits = []
    for pat in _EXTERNAL_PATTERNS:
        for m in pat.finditer(text):
            hits.append((m.start(), m.end(), m.group()))
    # 左most优先；同起点长命中优先（等授权后胜等授权），原因点名更准
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    for start, end, word in hits:
        clause_start = max(text.rfind(sep, 0, start)
                           for sep in _EXT_CLAUSE_SEPS) + 1
        before = text[clause_start:start]
        if before.endswith(("不得不", "不能不")):
            return word
        if not any(before.endswith(n) for n in _EXT_NEGATIONS):
            return word
        # 否定语义/限定例外（返工9，刑部终复核6）：命中后跨分
        # 句尾扫（至文本尾，剔除有效声明与禁区提及片段后扫，
        # 不以安全子项为停点）出现泛化语义形态（X不Z/分句起
        # 头不Z/没无未难别勿禁+汉字/状态闭类词），或命中分句
        # 及紧邻前后分句有限定闭类词（疑问/推测/传闻假设/程
        # 度/非现在意愿/英文，与声明同口径）时否定不吞——
        # 「未推云端只读核查，难搞/未上线只读核查，未能进行/
        # 可能未推云端只读核查」语义恰是必须做外部动作或禁区
        # 未明示。真禁区尾部干净且无限定照吞。
        if _negation_semantic_after(text, end):
            return word
        if _qualifier_around(text, start, end):
            return word
        continue
    return None


# 保守白名单+共现默认不可拆+规范模板唯一路径（指南落地2返
# 工11）：generated 只认规范模板一条路（下一动作严格全等且其
# 它字段干净），否定禁区自由文本 generated 路径已取消、禁区
# 提及仅作其它字段豁免（全部提及均在否定禁区内才豁免，限定
# 全文/尾扫语素状态三处共用）；自由文本声明与否定自由文本均
# 不算明示，任一提及未被否定覆盖即共现不可拆点名共现词。依
# 赖标记表为第二层。模式不宣称同义变体全覆盖，候选仍建议-
# only 派活核对。
_SAFE_SUBTASK_PATTERNS = (
    ("只读核查", re.compile(r"只读(?:核查|核对|盘点|采样|核验|验证)")),
    ("清单重冻", re.compile(
        r"清单(?:重冻|核查|核对|盘点|对账)|重冻清单|"
        r"(?:账本|名册)对账")),
    ("390核验", re.compile(r"390(?:px)?(?:核验|核查|验证|检查)")),
    ("文档脱敏", re.compile(r"文档脱敏|脱敏(?:核查|扫描|检查)|隐私扫描")),
)
# 外部域提及：强词根裸用（不再要求后/完成/成功等后缀）+状态/
# 决策词+外部域名词+英文域词。长词在前防短词先吞（空间版先于
# 空间类、推送先于推类、deployment 先于 deploy）。
_EXTERNAL_DOMAIN_WORDS = (
    # 强词根裸用
    "部署", "上线", "发布", "发版", "上架", "切流", "灰度", "合并",
    "并入", "批准", "审批", "审核", "授权", "点头", "登录", "上传",
    "推送", "同步", "付款", "支付", "充值", "续费", "开通", "回复",
    # 状态/决策词
    "拍板", "定夺", "批复", "看完", "试完", "到手", "到位", "切过去",
    "弄好", "能登", "回来", "通了", "发出去", "定下来", "到账",
    # 外部域名词
    "正式环境", "生产环境", "空间版", "正式版", "真机", "手机",
    "云端", "服务器", "新版", "额度", "通道", "钥匙", "密钥",
    "账号", "名单",
    # 英文域词
    "deployment", "deployed", "deploy", "approval", "approved",
    "approve", "pending", "awaiting", "blocked", "released",
    "release", "merged", "merge", "pushed", "push",
)
_EXTERNAL_DOMAIN_RE = re.compile("|".join(
    re.escape(w) for w in sorted(_EXTERNAL_DOMAIN_WORDS,
                                 key=len, reverse=True)))
# 否定禁区提及片段（返工9尾扫防自伤）：否定+可选动作动词+外
# 部域词（未推云端/禁止推云端/不部署/未上线/不登录）。尾扫
# 前剔除之，双禁区（未推云端，未上线只读核查）后一禁区的
# 未/禁不误伤前一提及/声明；未能上线（未后非域词）/禁止进
# 行（进行非域词）不剔除，照被尾扫语素判。剔除只防自伤，不
# 作盾：片段外语义（行不通/难搞/暂停等）照判。
_FORBIDDEN_MENTION_RE = re.compile(
    r"(?:禁止|不得|不能|不|未|勿|禁)"
    r"(?:推送|推|上传|同步|部署|发布|上线|发|传)?(?:"
    + "|".join(re.escape(w) for w in sorted(
        _EXTERNAL_DOMAIN_WORDS, key=len, reverse=True)) + r")")


def _forbidden_mention_spans(text):
    return [(m.start(), m.end())
            for m in _FORBIDDEN_MENTION_RE.finditer(text)]


def _semantic_tail_hit(text, start, valid_spans):
    """start 后尾扫共用判定（三处共用，返工9）：剔除有效声明
    与否定禁区提及片段（；占位防跨界拼形）后查泛化语义形态
    +状态闭类词，跨分句至文本尾、不以安全子项为停点。"""
    tail = _strip_declaration_spans(
        text, list(valid_spans) + _forbidden_mention_spans(text),
        start)
    return bool(_NEGATION_SEMANTIC_RE.search(tail))


# 明示独立声明：有效命中片段从共现/依赖扫描中剔除后，余文仍
# 有外部域提及或依赖标记照样不可拆（与部署无关+上线时只读核查
# 仍挡）；声明本身含的依赖字样（不依赖上线）不自挡。一票否决
# 守卫（返工9，刑部终复核6封驳项1）：逐命中判定（右至左，保
# 逐命中不吞真明示与双声明），任一成立即该命中不算明示且不得
# 从余文剔除——①限定检查扩到声明分句+紧邻前/后非空分句任
# 一处出现限定闭类词（前分句不再要求独占：可能吧/情况也许会
# 变，与部署无关照挡；后分句不确定照挡：与部署无关只读核查，
# 未必/可能有变照挡；同分句照挡：是否与部署无关/与部署无关
# 吗/现在可独立做只读核查？/据称可独立做/理论上可独立做/将
# 来可独立做/maybe可独立做照挡）。限定闭类词按词类补齐非逐
# 说法补表：疑问（是否/能否/可否/是不是/会不会/吗/？/?）、
# 推测情态（可能/也许/或许/兴许/大概/恐怕/疑似/应该+未必/
# 不见得/不好说/难以/难说/难讲/说不准/存疑/谁知道/似乎/好
# 像/看似/貌似/仿佛/想必/估计/多半/八成/怕是等）、传闻假设
# （据称/号称/自称/声称/宣称/所谓/听说/据说/假设/假定/设想
# 等）、程度限定（理论上/原则上/名义上/表面上/基本/大体/几
# 乎/算是/姑且等）、非现在/意愿（将来/曾经/以前/原先/迟早/
# 终将/预计/预期/有望/争取/打算/希望/但愿等）、英文（maybe/
# perhaps/probably/possibly/likely/seem 等）。只查限定词类、
# 不查否定语素全表于紧邻分句，保逐命中正例（现在不可独立
# 做，但与部署无关只读核查现状：前分句无限定词照认）与双声
# 明正例（同分句/紧邻分句声明片段剔除后无限定照认）。否定
# 禁区路径同口径：提及分句/紧邻分句有限定词时禁区不算全覆
# 盖（可能未推云端类照挡），真禁区无限定照豁免。②声明同分
# 句余文（剔除声明片段与安全子项类型词）含否定语素（不/没/
# 未/非/难/别/勿/禁/无）；③声明后紧跟不/没/未/难/别/勿/禁
# 起头；④声明后跨分句至扫描文本尾尾扫（剔除其后有效声明与
# 禁区提及片段，与两处否定判定共用泛化语义形态+状态闭类
# 词）出现否定语义（现在可独立做只读核查，未能进行/难搞/不
# 通/别做/禁止进行/有困难/先搁置/暂停/受阻/impossible 照
# 挡）——只查声明之后不查之前，保逐命中与双声明正例（现在
# 可独立做不依赖上线只读核查：其后有效声明剔除后无语义照
# 认）。不依赖上线内「不」/与部署无关内「无」随片段剔除不误
# 伤；真明示三处分句无限定、余文干净、声明后无语义照认。同
# 分句真禁区+明示（不推云端现在可独立做）声明被否决时靠否
# 定禁区全覆盖路径判，保守误挡（紧邻分句带希望/基本、尾部
# 带未定/难得/别名类字样）明标接受、生成率下降属预期。不宣
# 称限定/状态同义全覆盖。
_DECLARATION_OBJECTS = (
    r"(?:部署|上线|发布|发版|上架|合并|推送|同步|登录|云端|"
    r"线上|生产|正式服|正式版|空间版|服务器|真机|手机|授权|"
    r"批准|审批|外部条件|额度|通道|账号|密钥|钥匙|名单|合同)")
_INDEPENDENT_DECLARATION_RE = re.compile(
    r"与" + _DECLARATION_OBJECTS + r"无关"
    + r"|不依赖" + _DECLARATION_OBJECTS
    + r"|(?:部署|上线|发布|发版|推云端|上传云端|上生产|授权|"
      r"批准|登录|合并|真机|云端)前可独立(?:做|进行|完成)?"
    + r"|(?:现在|现|当前|此刻)(?:就)?可独立(?:做|进行|完成)?"
    + r"|可独立(?:做|进行|完成)|独立(?:可做|进行|完成)")
_DECLARATION_VETO_MORPHEMES = "不没未非难别勿禁无"
# 限定闭类词（返工9）：声明/提及分句+紧邻前后分句任一含任一
# 即否决明示/禁区全覆盖。按词类分组，非逐说法补表。
_DECLARATION_QUALIFIER_WORDS = (
    # 疑问
    "是否", "能否", "可否", "是不是", "会不会", "吗", "？", "?",
    # 推测情态
    "可能", "也许", "或许", "兴许", "大概", "恐怕", "疑似",
    "应该", "未必", "不见得", "不好说", "难以", "难说", "难讲",
    "说不准", "说不好", "说不定", "不一定", "存疑", "谁知道",
    "似乎", "好像", "看似", "貌似", "仿佛", "想必", "估计",
    "多半", "八成", "怕是", "莫非", "难道", "大约", "差不多",
    "怀疑", "猜测", "推测", "说不上", "算不上", "不能说",
    # 传闻假设
    "据称", "号称", "自称", "声称", "宣称", "所谓", "听说",
    "据说", "据传", "传闻", "假设", "假定", "设想", "假如",
    "如果", "若是", "倘若", "万一",
    # 程度限定
    "理论上", "原则上", "名义上", "表面上", "形式上", "基本",
    "大体", "大抵", "几乎", "算是", "姑且", "勉强", "大致",
    "某种程度上", "一定程度上",
    # 非现在/意愿
    "将来", "未来", "今后", "曾经", "以前", "原先", "过去",
    "以往", "从前", "迟早", "终将", "预计", "预期", "有望",
    "争取", "打算", "希望", "但愿", "想要", "愿意", "力争",
    "计划", "预定",
    # 推测/传闻/假设/情态/临时/非现在补齐（返工10，终复核7）
    "十有八九", "没准", "指不定", "保不齐", "大概率", "据悉",
    "传言", "他说", "有人说", "要是", "假使", "假若", "设若",
    "应当", "按理", "看来", "感觉", "暂时", "暂且", "改天",
    "此前", "当初", "总体上", "某种意义上", "口头上", "日后",
    "吧", "呢",
    # 英文（扫描文本已规范化小写去空格，子串判）
    "maybe", "perhaps", "probably", "possibly", "likely",
    "tentatively", "conditionally", "unclear", "assuming",
    "seem", "apparently", "presumably", "supposedly",
    "allegedly", "reportedly", "hypothetically",
    "theoretically", "basically", "almost", "nearly",
    "hopefully", "eventually")


def _clause_bounds(text, start, end):
    clause_start = max(text.rfind(sep, 0, start)
                       for sep in _EXT_CLAUSE_SEPS) + 1
    ends = [i for i in (text.find(sep, end)
                        for sep in _EXT_CLAUSE_SEPS) if i != -1]
    return clause_start, (min(ends) if ends else len(text))


def _adjacent_clause_texts(text, clause_start, clause_end):
    """紧邻前/后非空分句文本（跳过空分句/字段占位）。"""
    out = []
    end = clause_start - 1
    while end >= 0:
        start = max(text.rfind(sep, 0, end)
                    for sep in _EXT_CLAUSE_SEPS) + 1
        if text[start:end]:
            out.append(text[start:end])
            break
        end = start - 1
    start = clause_end + 1
    while start <= len(text):
        ends = [i for i in (text.find(sep, start)
                            for sep in _EXT_CLAUSE_SEPS) if i != -1]
        end = min(ends) if ends else len(text)
        if text[start:end]:
            out.append(text[start:end])
            break
        if end >= len(text):
            break
        start = end + 1
    return out


def _qualifier_hit(segment):
    """分句片段（剔除声明片段与安全子项类型词后）有限定词否。

    剔除声明片段保双声明（紧邻分句是另一声明时不自伤）；限
    定词在声明外（可能与部署无关剔除后剩可能）照判。"""
    rest = _INDEPENDENT_DECLARATION_RE.sub("", segment)
    for _t, pat in _SAFE_SUBTASK_PATTERNS:
        rest = pat.sub("", rest)
    return any(w in rest for w in _DECLARATION_QUALIFIER_WORDS)


def _qualifier_around(text, start, end):
    """扫描文本全文任一分句有限定词否（返工10，终复核7封驳项1：
    限定隔填充句/重复洗白照挡，不再只查紧邻分句）。

    否定禁区提及/外部命中/规范模板其它字段共用同口径；只查
    限定词类，声明/安全子项片段剔除后判（_qualifier_hit）。
    保守误挡明标接受：其它字段带希望/基本/吧/呢类字样亦挡，
    生成率下降属预期。start/end 保留签名兼容三处调用。"""
    return _qualifier_hit(text)


def _valid_declaration_spans(text):
    """逐命中过一票否决守卫的明示声明片段 [(start, end), …]。

    右至左逐命中判定（其后有效声明先定，声明后尾扫剔除之，
    双声明不互伤）：声明分句+紧邻前后分句有限定闭类词（前分
    句不要求独占、后分句照查）、同分句余文含否定语素、声明
    后紧跟否定语素起头、或声明后跨分句至文本尾尾扫（剔除其
    后有效声明与禁区提及片段）出现泛化否定语义/状态词，任一
    成立该命中不入列、不从余文剔除（是否与部署无关/可能吧，
    与部署无关/与部署无关只读核查，未必/将来可独立做/现在可
    独立做只读核查，未能进行等伪明示）；真明示三处分句无限
    定、余文干净且声明后无语义照常入列。尾扫只查声明之后不
    查之前，一处伪明示不吞另一分句真明示（前分句无限定词
    时）。"""
    matches = list(_INDEPENDENT_DECLARATION_RE.finditer(text))
    spans = []
    for m in reversed(matches):
        if text[m.end():].startswith(
                ("不", "没", "未", "难", "别", "勿", "禁")):
            continue
        if _qualifier_around(text, m.start(), m.end()):
            continue
        clause_start, clause_end = _clause_bounds(
            text, m.start(), m.end())
        parts, prev = [], clause_start
        for other in matches:
            if (clause_start <= other.start()
                    and other.end() <= clause_end
                    and other.start() >= prev):
                parts.append(text[prev:other.start()])
                prev = other.end()
        parts.append(text[prev:clause_end])
        remainder = "".join(parts)
        for _t, pat in _SAFE_SUBTASK_PATTERNS:
            remainder = pat.sub("", remainder)
        if any(ch in remainder for ch in _DECLARATION_VETO_MORPHEMES):
            continue
        if _semantic_tail_hit(text, m.end(), spans):
            continue
        spans.append((m.start(), m.end()))
    return sorted(spans)


# 依赖标记第二层：补齐才/届时/到时/一旦/如果/若/假如/前提/取
# 决于/卡在/阻塞在/尚未/还没/明日/今晚/下周/预定/计划/upon/
# when/pending/awaiting/post-（时/就/没单字不入表，靠共现）。
_DEPENDENCY_MARKERS = (
    "以后", "之后", "才能", "方可", "取决于", "阻塞在", "假如",
    "如果", "前提", "卡在", "尚未", "还没", "届时", "到时",
    "一旦", "明日", "明天", "今晚", "下周", "预定", "计划",
    "依赖", "前置", "完成", "完毕", "成功", "通过", "生效",
    "就绪", "收到", "拿到", "接着", "awaiting", "pending",
    "after", "once", "upon", "when", "post-",
    "后", "等", "待", "须", "需", "再", "才", "若")
# 否定禁区覆盖：提及紧邻前为否定（不部署/未上线），或否定+动
# 作动词（未推云端/禁止推云端/不得推云端/不推云端）；不得不/
# 不能不双重否定不覆盖，提及后跨分句尾扫（至文本尾，剔除有效
# 明示声明与禁区提及片段后扫，不以安全子项为停点）出现泛化否
# 定语义形态+状态闭类词（X不Z/分句起头不Z/没无未难别勿禁+
# 汉字/搁置暂停受阻卡住暂缓障碍推迟欠缺困难等）时否定不覆
# 盖（未推云端只读核查，难搞/未上线只读核查，未能进行/不部
# 署只读核查，不通/未推云端只读核查，暂停语义恰是必须做），
# 提及分句+紧邻前后分句有限定闭类词时亦不覆盖（可能未推云
# 端/未上线只读核查，也许类禁区未明示，与声明同口径返工9），
# 与外部模式判定、声明后否决三处共用同一尾扫与限定检查。真
# 禁区尾部干净且三处分句无限定照覆盖，双禁区后一禁区剔除防
# 自伤（未推云端，未上线只读核查照认）。
_DOMAIN_NEGATION_RE = re.compile(
    r"(?:禁止|不得|不能|不|未|勿|禁)"
    r"(?:推送|推|上传|同步|部署|发布|上线|发|传)?$")


def _domain_mention_negated(text, start, end):
    clause_start = max(text.rfind(sep, 0, start)
                       for sep in _EXT_CLAUSE_SEPS) + 1
    before = text[clause_start:start]
    if before.endswith(("不得不", "不能不")):
        return False
    if not _DOMAIN_NEGATION_RE.search(before):
        return False
    if _negation_semantic_after(text, end):
        return False
    if _qualifier_around(text, start, end):
        return False
    return True


# 规范模板唯一 generated 路径（指南落地2返工11，刑部终复核8
# 封驳项1按改法(a)取消否定禁区自由文本 generated 路径；返工
# 12刑部终复核9规范化扩 C*/M*+compact 第二扫描）：明示独立
# 声明只认下一动作字段经 _reserve_normalize（NFKC+剔 C* 全
# 部与 M* 全部、首尾空白剔除，内部多字/限定/重复一律不算，
# C/M 类拆模板字/尾随剔除后认模板明标）后与模板
# 严格全等 ^现在可独立做[:：](只读核查|清单重冻|390核验|文档
# 脱敏)$，且目标/阻塞原因/验收无未覆盖外部域提及（否定禁区内
# 提及除外，见下）/限定/否定语义/依赖标记。自由文本声明（与
# 部署无关/不依赖上线/部署前可独立做/现在可独立做只读核查等）
# 与否定禁区自由文本（未推云端只读核查/禁止推云端清单重冻/不
# 部署只读核查现状等）一律不算明示、默认不可拆明标「非规范模
# 板」——机器不再从自由文本猜独立性，限定/状态/伪装同义尾巴
# （凉了/已取消/假装/估摸着等）枚举循环在两条自由文本路径一
# 并终结，不再逐说法补表。否定禁区提及只保留其它字段豁免作
# 用：模板正例目标/阻塞写未推云端等禁区提及不误挡（全部提及
# 均在否定禁区内才豁免，任一未覆盖即共现不可拆），但禁区全
# 覆盖本身不再生成候选。生成率代价明标：一条只认一个模板子
# 项类型、旧自由文本明示与否定自由文本与多类型并写不再生成，
# 派活方须按模板填写下一动作（禁区信息可写目标，不影响模板
# 判定）；候选仍建议-only，模板属实须派活方核对。
_CANONICAL_TEMPLATE_RE = re.compile(
    r"^现在可独立做[:：](只读核查|清单重冻|390核验|文档脱敏)$")


def _canonical_template_type(item):
    """下一动作规范化后严格全等规范模板时返回子项类型，否则 None。

    与扫描文本共用 _reserve_normalize（NFKC+剔 C*/M* 全部类
    别），只剔首尾空白、不去内部空白、不容多字/限定/重复/尾
    随标点（近似模板不可拆）；全角冒号/数字经 NFKC 折半角照
    认、零宽与 C/M 类字符拆模板字/尾随剔除后照认明标。"""
    normalized = _reserve_normalize(item.get("下一动作"),
                                    strip_only=True)
    m = _CANONICAL_TEMPLATE_RE.match(normalized)
    return m.group(1) if m else None


# compact 第二扫描文本（指南落地2返工12，刑部终复核9封驳项1
# 改法②）：规范化后扫描文本只保留已知词脚本集
# [a-z0-9\u4e00-\u9fff]（限定/否定语义状态词/外部域词/依赖
# 标记的全部已知词均在此集内，含标点的已知词 can't/post-/
# ？按同一 compact 变换 cant/post/剔除后判），在 compact 文
# 本上再跑限定词/否定语义/外部域提及（含 compact 内否定禁
# 区覆盖判定，保未推云端等真禁区正例不误挡）/依赖标记检
# 查，任一命中即不可拆点名。原分句文本保留作外部模式/否定
# 作用域/分句语素判定，compact 只加挡不加豁免：compact 内
# 禁区覆盖只防 compact 误挡真禁区正例，原文本已挡者（未。推
# 云端等标点拆禁区）不因 compact 覆盖而放行。空白字形
# （Lo U+3164/U+115F、So U+2800）、分隔符、标点、符号插入
# 拆已知脏词（可。能/may-be/m.a.y.b.e/暂|停/部·署/未*能/
# 莫#推进）在 compact 中全部塌缩、已知词同判，不逐字符/逐
# 标点补表。compact 守规范模板唯一 generated 出口
# （_splittable_whitelist 放行前最后一查；非模板/共现/依赖
# 等既有挡不经 compact 解除），故全部 generated 均过双扫。
# 跨字段/跨分句拼形（如阻塞末「可」+验收首「能」）保守误挡
# 明标接受、生成率代价同既有口径。不宣称表外同义全覆盖。
_COMPACT_STRIP_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]")


def _reserve_compact_text(text):
    return _COMPACT_STRIP_RE.sub("", text)


def _compact_word(word):
    return _reserve_compact_text(word.lower())


_COMPACT_QUALIFIER_WORDS = tuple(
    w for w in (_compact_word(w)
                for w in _DECLARATION_QUALIFIER_WORDS) if w)
_COMPACT_DEPENDENCY_MARKERS = tuple(
    w for w in (_compact_word(w) for w in _DEPENDENCY_MARKERS)
    if w)
_COMPACT_NEGATION_SEMANTIC_RE = re.compile(
    r"[\u4e00-\u9fff]不[\u4e00-\u9fff]"
    r"|(?:^|[；。，、：:/\n|,;.!?])不[\u4e00-\u9fff]"
    r"|[没无未难别勿禁莫甭非毋][\u4e00-\u9fff]"
    r"|[不没未难别勿禁莫甭非毋无](?=[；。，、：:/\n|,;.!?]|$)"
    r"|" + "|".join(re.escape(_compact_word(w))
                    for w in _NEGATION_STATE_WORDS
                    if _compact_word(w)))


def _compact_scan_reason(text, safe):
    """compact 第二文本四类检查，命中返回不可拆原因，否则 None。

    只加挡不加豁免：调用方在规范模板原文本四类检查全过、放
    行前调用；compact 未命中不解除任何既有挡。否定语义扫前
    剔除 compact 内有效声明与否定禁区提及片段（；占位防跨界
    拼形，与原文本尾扫同口径），域提及逐个判 compact 内否定
    禁区覆盖（_domain_mention_negated 同函数，含 compact 内
    尾扫语义与全文限定），真禁区正例（未推云端写目标/阻塞）
    不误挡。"""
    compact = _reserve_compact_text(text)
    rest = _INDEPENDENT_DECLARATION_RE.sub("", compact)
    for _t, pat in _SAFE_SUBTASK_PATTERNS:
        rest = pat.sub("", rest)
    word = next((w for w in _COMPACT_QUALIFIER_WORDS
                 if w in rest), None)
    if word:
        return (f"含限定词「{word}」不可拆：compact 第二文本"
                "（只留 [a-z0-9\\u4e00-\\u9fff]）检出限定/推测/"
                "传闻/非现在语义，空白字形/分隔符/标点插入拆限"
                "定词与明写同判，规范模板不覆盖限定，默认不可"
                "拆；清掉限定说法后再判")
    tail = _strip_declaration_spans(
        compact, _valid_declaration_spans(compact)
        + _forbidden_mention_spans(compact), 0)
    if _COMPACT_NEGATION_SEMANTIC_RE.search(tail):
        return ("含否定语义不可拆：compact 第二文本（只留 "
                "[a-z0-9\\u4e00-\\u9fff]）检出做不了/受阻/暂停类"
                "否定语义，空白字形/分隔符/标点插入拆否定语义"
                "词与明写同判，规范模板不覆盖否定语义，默认不"
                "可拆；清掉否定语义或外部条件闭环后再判")
    mentions = [(m.start(), m.end(), m.group())
                for m in _EXTERNAL_DOMAIN_RE.finditer(compact)]
    uncovered = [w for s_, e_, w in mentions
                 if not _domain_mention_negated(compact, s_, e_)]
    if uncovered:
        words = "、".join(dict.fromkeys(uncovered))
        return (f"共现默认不可拆：安全子项类型"
                f"（{'/'.join(safe)}）与外部域提及「{words}」在 "
                "compact 第二文本（只留 [a-z0-9\\u4e00-\\u9fff]）"
                "中共现且未全在否定禁区内，空白字形/分隔符/标"
                "点插入拆外部域词与明写同判，默认按被外部条件"
                "限定判不可拆，子项不得绕未闭环条件；其它字段"
                "清掉提及或外部条件闭环后再判")
    found = [(compact.find(m), m)
             for m in _COMPACT_DEPENDENCY_MARKERS if m in compact]
    if found:
        _pos, marker = min(found, key=lambda x: (x[0], -len(x[1])))
        return (f"含依赖标记「{marker}」不可拆：compact 第二文"
                "本（只留 [a-z0-9\\u4e00-\\u9fff]）检出依赖标记，"
                "空白字形/分隔符/标点插入拆依赖标记与明写同判，"
                "保守白名单默认不可拆，子项不得绕未闭环条件")
    return None


def _splittable_whitelist(item):
    """规范模板唯一路径判定：返回 (safe_types, reason)。

    generated 只认规范模板一条路（返工11取消否定禁区自由文本
    generated 路径）：下一动作严格全等模板且目标/阻塞原因/验
    收无未覆盖外部域提及/限定/否定语义/依赖标记，建议子项只
    给模板类型。否定禁区提及仅作其它字段豁免（模板+未推云端
    写进目标/阻塞不误挡），禁区全覆盖本身不生成。自由文本声
    明与否定自由文本一律不算明示，非规范模板默认不可拆明标
    「非规范模板/缺明示独立声明」。外部模式命中由候选判定先
    查，本函数不重复判。共现/依赖标记原因优先点名（既有具名
    原因不回归），非模板时原因尾部同标非规范模板。"""
    text = _reserve_scan_text(item)
    template_type = _canonical_template_type(item)
    safe = [t for t, pat in _SAFE_SUBTASK_PATTERNS if pat.search(text)]
    if template_type and template_type not in safe:
        safe = [template_type] + safe
    if not safe:
        return [], ("保守白名单未命中不可拆（非规范模板）：目标/"
                    "下一动作/阻塞原因/验收未明确含安全子项类型"
                    "（只读核查/清单重冻/390核验/文档脱敏），默认"
                    "不可拆，generated 假储备宁缺毋滥；下一动作按"
                    "规范模板填「现在可独立做：只读核查」等后再判")
    mentions = [(m.start(), m.end(), m.group())
                for m in _EXTERNAL_DOMAIN_RE.finditer(text)]
    uncovered = [w for s_, e_, w in mentions
                 if not _domain_mention_negated(text, s_, e_)]
    if uncovered:
        words = "、".join(dict.fromkeys(uncovered))
        return safe, (f"共现默认不可拆：安全子项类型"
                      f"（{'/'.join(safe)}）与外部域提及「{words}」"
                      "在目标/下一动作/阻塞原因/验收中共现，提及未"
                      "全在否定禁区内（自由文本声明不算明示、规范"
                      "模板不覆盖其它字段提及），默认按被外部条件"
                      "限定判不可拆，子项不得绕未闭环条件；其它字"
                      "段清掉提及或外部条件闭环后再判"
                      + ("" if template_type else
                         "（非规范模板：下一动作未严格等于规范"
                         "模板，自由文本声明与否定禁区自由文本均"
                         "不算明示）"))
    # 自由文本声明子串（仅作原因优先：非规范模板点名，不让余文
    # 依赖标记抢先，如无法独立完成类；声明本身不算明示不剔除）
    has_free_declaration = bool(
        _INDEPENDENT_DECLARATION_RE.search(text))
    noncanonical_reason = (
        f"非规范模板不可拆：条目虽明确含安全子项类型"
        f"（{'/'.join(safe)}），但下一动作未严格等于规范模板"
        "「现在可独立做：只读核查/清单重冻/390核验/文档脱敏」"
        "之一，缺明示独立声明（自由文本声明与部署无关/不依赖"
        "上线/现在可独立做、否定禁区自由文本未推云端只读核查"
        "等一律不算明示，generated 只认规范模板一条路）；默认"
        "不可拆，派活方按规范模板填写下一动作且目标/阻塞原因/"
        "验收清掉未覆盖外部域提及/限定/否定语义后再判")
    if has_free_declaration and not template_type:
        return safe, noncanonical_reason
    found = [(text.find(m), m) for m in _DEPENDENCY_MARKERS
             if m in text]
    if found:
        _pos, marker = min(found, key=lambda x: (x[0], -len(x[1])))
        return safe, (f"含依赖标记「{marker}」不可拆：条目虽明确含"
                      f"安全子项类型（{'/'.join(safe)}），但目标/下一"
                      "动作/阻塞原因/验收带依赖标记（后/等/待/须/"
                      "需/才能/方可/才/如果/前提/尚未/明日/upon/"
                      "when 等），保守白名单默认不可拆，子项不得绕"
                      "未闭环条件"
                      + ("" if template_type else
                         "（非规范模板：下一动作未严格等于规范"
                         "模板）"))
    if not template_type:
        return safe, noncanonical_reason
    # 规范模板仍须全文干净：限定词（全文任一分句，隔句/重复洗
    # 白照挡）或否定语义（剔除否定禁区提及与声明片段防自伤后
    # 扫，莫/甭/非/毋/分句末语素/状态子类同判）任一命中即不
    # 可拆——模板不作整条放行证，否定禁区提及豁免不覆盖限定/
    # 否定语义。
    if _qualifier_hit(text):
        word = next((w for w in _DECLARATION_QUALIFIER_WORDS
                     if w in _INDEPENDENT_DECLARATION_RE.sub("", text)),
                    "限定")
        return safe, (f"含限定词「{word}」不可拆：目标/阻塞原因/验收"
                      "带限定/推测/传闻/非现在语义，规范模板不覆盖"
                      "限定，默认不可拆；清掉限定说法后再判")
    tail = _strip_declaration_spans(
        text, _valid_declaration_spans(text)
        + _forbidden_mention_spans(text), 0)
    if _NEGATION_SEMANTIC_RE.search(tail):
        return safe, ("含否定语义不可拆：目标/阻塞原因/验收带做不"
                      "了/受阻/暂停类否定语义，规范模板不覆盖否定"
                      "语义，默认不可拆；清掉否定语义或外部条件闭"
                      "环后再判")
    # compact 第二扫描（返工12，刑部终复核9）：原分句文本四类
    # 检查全过后、放行前再跑 compact 文本限定/否定语义/域提
    # 及（含 compact 内禁区覆盖）/依赖标记，只加挡不加豁免，
    # 空白字形/分隔符/标点拆已知脏词同判；compact 未命中不解
    # 除任何既有挡。
    compact_reason = _compact_scan_reason(text, safe)
    if compact_reason:
        return safe, compact_reason
    return [template_type], ""

def _suggested_subtask_types(safe_types):
    # 建议子项只给条目明确写出的安全子项类型（保守白名单），
    # 不再按界面/文档/清单等关键词猜型、更不恒加只读核查凑型。
    return [{"type": t, "scope": _NON_GLM_SUBTASK_TYPES[t],
             "depends_on_glm_coding": False} for t in safe_types]


def non_glm_reserve_candidates(doc, skipped_entries, reserve_needed,
                               quota_facts, quota_meta,
                               bindings_facts, bindings_meta):
    """不依赖 GLM 储备候选（建议-only，纯计算不写账）。

    skipped_entries 为 refill 判定 skipped（{id, code,
    precheck_coded}）；quota/bindings 为 _quota_facts/_bindings_facts
    已提取事实（与预检同源同读，不重读文件）。返回 dict：
    status=not_applicable（reserve_needed=false 或无待派被额度挡）
    / fail_closed（quota/bindings 读不到、stale、指纹不符等，
    明标不可生成）/ no_available_non_glm_seat（真相源+真读齐但
    无额度>0 的非 GLM 席位）/ no_splittable_candidate（有可用席
    但被挡条目全不可拆或无不同家族配对）/ generated。
    available_non_glm_seats 逐席带通道真读剩余与核实状态（未核实
    只明标不升级，同预检口径）；candidates 逐条被挡待派给可拆
    子项类型+不同家族配对建议或不可拆原因。"""
    base = {
        "schema": "non-glm-reserve-candidates/v1",
        "suggestion_only": True, "auto_ledger": False,
        "auto_dispatch": False, "bypasses_precheck": False,
        "glm_coding_routes": "GLM 编码路数仍降级未达标：候选为非 GLM "
                             "子项建议，不计 GLM 编码路数、不冒充达标",
        "available_non_glm_seats": [], "unavailable_seats": [],
        "candidates": [], "reason": "",
    }
    if not reserve_needed:
        return {**base, "status": "not_applicable",
                "reason": "reserve_needed=false，不生成不依赖 GLM "
                          "储备候选（储备口径见 reserve_basis）"}
    entries = [e for e in (skipped_entries or []) if isinstance(e, dict)]
    if any(e.get("code") == "fail_closed" for e in entries):
        return {**base, "status": "fail_closed",
                "reason": "不可生成不依赖 GLM 储备候选（fail-closed）："
                          "refill 预检判定不可用，挡因不可判定；"
                          "不编造席位额度，修判定后下一轮再判",
                "blocked_item_ids": [str(e["id"]) for e in entries]}
    quota_blocked = [
        e for e in entries if e.get("code") == "family_quota_blocked"
        and _QUOTA_BLOCK_CODES & {c for c, _m in
                                  e.get("precheck_coded") or []}]
    if not quota_blocked:
        return {**base, "status": "not_applicable",
                "reason": "reserve_needed=true 但无待派被额度挡"
                          "（挡因见 skipped），不生成不依赖 GLM 候选"}
    # fail-closed：quota/bindings 任一不可信即不可生成，不编数。
    problems = []
    qf = quota_facts or {}
    if qf.get("state") != "ok":
        problems.append(f"quota-live 状态={qf.get('state') or '未知'}"
                        "（读不到/结构不对），额度不可真读")
    elif qf.get("stale") is True:
        problems.append("quota-live 明标 stale，旧读数不装新鲜")
    elif qf.get("fetchedAgeSec") is None:
        problems.append("quota-live 缺 fetched_at，读数年龄不可判定")
    elif qf["fetchedAgeSec"] < -300:
        problems.append("quota-live fetched_at 在未来，读数不可信")
    elif qf["fetchedAgeSec"] > QUOTA_MAX_AGE_SEC:
        problems.append(
            f"quota-live 读数已 {qf['fetchedAgeSec'] / 3600:.1f} 小时"
            f"未刷新（>{QUOTA_MAX_AGE_SEC // 3600} 小时），按 stale 处理")
    bf = bindings_facts
    if bf is None:
        problems.append("seat-bindings 真相源未传/缺失，席位无从核")
    elif bf.get("state") != "ok":
        problems.append(f"seat-bindings 真相源状态={bf.get('state')}"
                        "（缺失/不可读/结构不对），席位无从核")
    else:
        if bf.get("fingerprintState") != "ok":
            problems.append("seat-bindings 指纹"
                            f"{bf.get('fingerprintState') or '未知'}"
                            "（疑手改），不凭自报席位生成候选")
        age = bf.get("generatedAgeSec")
        if age is None:
            problems.append("seat-bindings 缺 generatedAt，绑定年龄"
                            "不可判定")
        elif age < -300:
            problems.append("seat-bindings generatedAt 在未来，"
                            "绑定不可信")
        elif age > QUOTA_MAX_AGE_SEC:
            problems.append(
                f"seat-bindings 已 {age / 3600:.1f} 小时未重新生成"
                f"（>{QUOTA_MAX_AGE_SEC // 3600} 小时），旧绑定不装现状")
    by_id = {str(i.get("id")): i for i in doc["commitments"]}
    blocked_ids = [str(e["id"]) for e in entries]
    if problems:
        return {**base, "status": "fail_closed",
                "reason": "不可生成不依赖 GLM 储备候选（fail-closed）："
                          + "；".join(problems)
                          + "；不编造席位额度，修供给后下一轮再判",
                "blocked_item_ids": blocked_ids}
    by_provider = {}
    for entry in qf.get("providers") or []:
        if isinstance(entry, dict) and entry.get("provider"):
            key = _norm_provider(entry["provider"])
            # 候选查表局部别名（指南落地2返工2附带项）：quota
            # provider 写 muse/Muse/Muse 时 muse-host 席须真读
            # 到，不再误报不在清单；只动候选查表，不动预检/Rust
            # 规范化口径。musehost 规范形已由 _norm_provider
            # 去连字符得到，muse 单写在此并入同一键。
            if key == "muse":
                key = "musehost"
            by_provider[key] = entry
    glm_entry = by_provider.get("glm") or {}
    glm_remain = (_quota_remain(glm_entry)[0]
                  if glm_entry.get("ok") is True else None)
    available, unavailable = [], []
    for seat in bf.get("seats") or []:
        slug, role = seat.get("slug"), seat.get("role")
        claimed = seat.get("claimedProvider") or seat.get("channel")
        # _family_key 兼通道规范化（muse-host 不被去连字符误判家族
        # 不一致）；只用于候选建议，不改预检/Rust 判定口径。
        chan = _family_key(claimed) if claimed else ""
        verified = (seat.get("verificationStatus") == "已核实"
                    and seat.get("bindingVerified") is True
                    and seat.get("verifiedAtOk") is True)
        row = {"slug": slug, "role": role, "channel": claimed,
               "family": seat.get("family") or None,
               "verification_status": "已核实" if verified else "未核实"}
        if not chan:
            unavailable.append({**row, "reason": "真相源无绑定通道"})
            continue
        if chan == "glm":
            unavailable.append({**row, "reason": "GLM 通道（本机制只列"
                                                 "非 GLM 席位）"})
            continue
        if chan == "codex":
            unavailable.append({**row, "reason": "Codex 通道禁用"})
            continue
        if chan in _SHELL_CHANNELS_UNVERIFIED:
            unavailable.append({**row, "reason": f"壳通道 {chan} 背后"
                                "模型线未核实（zcode 跑 GLM 模型线/"
                                "opencode-go 多模型壳），不列可用、"
                                "不参与配对；绑定真相源带已核模型线"
                                "后再按模型线判"})
            continue
        if seat.get("channel") and seat.get("claimedProvider") and \
                _family_key(seat["channel"]) != chan:
            unavailable.append({**row, "reason": "真相源 channel 与 "
                                "claimedProvider 不一致，字段自相矛盾"})
            continue
        derived = PROVIDER_FAMILY.get(chan)
        if derived is None or _family_key(seat.get("family")) != \
                _family_key(derived):
            unavailable.append({**row, "reason": "家族字段与通道推导"
                                "家族不一致/不在映射表，不猜家族"})
            continue
        # 查表键与 by_provider 同规范化（_norm_provider）：muse-host
        # 席 chan=_family_key→muse-host、by_provider 键→musehost，
        # 不统一则 quota 注册 muse-host ok 也永远查不到误报不在清单。
        entry = by_provider.get(_norm_provider(chan))
        if entry is None or entry.get("ok") is not True:
            unavailable.append({**row, "reason": f"通道 {chan} 不在 "
                                "quota-live 真读 ok 清单内（待注册/"
                                "未读到），不编数"})
            continue
        remain, note = _quota_remain(entry)
        if remain is None:
            unavailable.append({**row, "reason": f"通道 {chan} {note}，"
                                                 "额度未知不编数"})
            continue
        if remain <= 0:
            unavailable.append({**row, "reason": f"通道 {chan} 额度"
                                                 f"耗尽（{note}≤0）"})
            continue
        available.append({**row, "family_key": _family_key(chan),
                          "vendor_family_group":
                              _vendor_family_group(chan),
                          "quota_remain": remain, "quota_note": note})
    candidates = []
    for entry in entries:
        cid = str(entry["id"])
        item = by_id.get(cid) or {}
        code = entry.get("code")
        cand = {"id": cid, "目标": item.get("目标"),
                "blocked_code": code,
                "blocked_reason": _refill_skip_reason(entry),
                "负责席": item.get("负责席"),
                "审查席": item.get("审查席"),
                "splittable": False, "suggested_subtasks": [],
                "pairings": [], "unsplittable_reason": ""}
        if code == "paused":
            cand["unsplittable_reason"] = ("暂停项目不可拆：拆子项不得"
                                           "绕暂停，等恢复授权")
        elif code == "pending_approval":
            cand["unsplittable_reason"] = ("待批准不可拆：审批默认开，"
                                           "批准前不拆子项先斩后奏")
        elif code == "claim_active":
            cand["unsplittable_reason"] = ("已被独占领取不可拆：等租约"
                                           "处置，不重复生成子项双派")
        elif code == "dependency_unmet":
            cand["unsplittable_reason"] = ("依赖未满足不可拆：拆子项"
                                           "不得绕依赖，等依赖完成")
        elif code == "lock_conflict":
            cand["unsplittable_reason"] = ("写锁冲突不可拆：等占用释放，"
                                           "不并行抢锁")
        elif code == "review_capacity_full":
            cand["unsplittable_reason"] = ("审查容量已满不可拆：等审查"
                                           "容量释放，不堆待审")
        elif code == "fail_closed":
            cand["unsplittable_reason"] = ("预检判定不可用 fail-closed "
                                           "不可拆，不标可派")
        elif code == "refill_quota_full":
            cand["unsplittable_reason"] = ("kill switch/单日上限封顶"
                                           "不可拆：只告警不派")
        elif code != "family_quota_blocked":
            cand["unsplittable_reason"] = (f"挡因 {code} 非额度挡，"
                                           "不生成不依赖 GLM 子项")
        else:
            hit = _external_action_hit(item)
            safe_types, whitelist_reason = _splittable_whitelist(item)
            if hit:
                cand["unsplittable_reason"] = (
                    f"不可拆：目标/下一动作/阻塞原因/验收含外部条件"
                    f"动作「{hit}」（部署/授权/真回复等），子项不得"
                    "绕外部条件；等外部条件闭环或更新阻塞报绽"
                    + ("" if _canonical_template_type(item) else
                       "（非规范模板：下一动作未严格等于规范模板，"
                       "generated 只认规范模板一条路）"))
            elif whitelist_reason:
                # 保守白名单+共现+规范模板唯一路径：未明确含安
                # 全子项类型、与外部域提及共现、带依赖标记或非
                # 规范模板缺明示独立声明默认不可拆明标原因。
                cand["unsplittable_reason"] = whitelist_reason
            elif not available:
                cand["unsplittable_reason"] = (
                    "无可用非 GLM 席位（见 unavailable_seats 逐席"
                    "原因），不可拆派；等额度重置/通道恢复")
            else:
                # 配对：施工/审查均取可用非 GLM 席、不同席、不同厂商
                # 家族组（antigravity/gemini-cli、claude-code/muse-host、
                # qoder/qoder-cn 同组不得配对）；原审查席可用且组不同
                # 时优先保留原审查席。
                reviewer_name = str(item.get("审查席") or "").strip()
                pairings = []
                for owner in available:
                    reviewers = [s for s in available
                                 if s["slug"] != owner["slug"]
                                 and s["vendor_family_group"]
                                 != owner["vendor_family_group"]]
                    reviewers.sort(key=lambda s: (
                        0 if reviewer_name in (s["slug"], s["role"])
                        else 1, str(s["slug"])))
                    for reviewer in reviewers[:1]:
                        pairings.append({
                            "owner_seat": owner["slug"],
                            "owner_role": owner["role"],
                            "owner_channel": owner["channel"],
                            "owner_family": owner["family"],
                            "owner_vendor_family_group":
                                owner["vendor_family_group"],
                            "owner_verification_status":
                                owner["verification_status"],
                            "reviewer_seat": reviewer["slug"],
                            "reviewer_role": reviewer["role"],
                            "reviewer_channel": reviewer["channel"],
                            "reviewer_family": reviewer["family"],
                            "reviewer_vendor_family_group":
                                reviewer["vendor_family_group"],
                            "reviewer_verification_status":
                                reviewer["verification_status"],
                            "keeps_original_reviewer": reviewer_name in
                            (reviewer["slug"], reviewer["role"])})
                # 原审查席优先的配对排前，去重后至多 3 组建议。
                pairings.sort(key=lambda p: (
                    0 if p["keeps_original_reviewer"] else 1,
                    str(p["owner_seat"])))
                seen_pairs, uniq = set(), []
                for p in pairings:
                    key = (p["owner_seat"], p["reviewer_seat"])
                    if key not in seen_pairs:
                        seen_pairs.add(key)
                        uniq.append(p)
                pairings = uniq[:3]
                if not pairings:
                    cand["unsplittable_reason"] = (
                        "可用非 GLM 席位无不同家族审查配对（厂商家族"
                        "组口径：可用席全同厂商家族组或只剩一席，"
                        "同厂商不同通道不算不同家族），不可拆派；"
                        "等其他家族通道额度恢复")
                else:
                    cand["splittable"] = True
                    cand["suggested_subtasks"] = \
                        _suggested_subtask_types(safe_types)
                    cand["pairings"] = pairings
        candidates.append(cand)
    if not available:
        status = "no_available_non_glm_seat"
        reason = ("reserve_needed 且待派被额度挡，但无额度>0 的非 GLM "
                  "可用席位（逐席原因见 unavailable_seats）；不编造"
                  "席位，等额度重置/通道恢复并明标报绽")
    elif not any(c["splittable"] for c in candidates):
        status = "no_splittable_candidate"
        reason = ("有可用非 GLM 席位，但被挡条目全不可拆或无不同"
                  "家族配对（逐条原因见 candidates）；不强拆、不绕"
                  "外部条件")
    else:
        status = "generated"
        reason = ("已生成不依赖 GLM 储备子项候选建议：尚书/派活方"
                  "核对后按任务书四要素落文件、execution_loop add "
                  "入账，再走 claim→dispatch-prepare 预检派发；"
                  "候选本身不自动入账、不自动派发、不改原条目"
                  "负责席")
    return {**base, "status": status, "reason": reason,
            "glm_quota_remain": glm_remain,
            "quota_source": (quota_meta or {}).get("source"),
            "quota_fetched_at": (quota_meta or {}).get("fetched_at"),
            "seat_bindings_source": (bindings_meta or {}).get("source"),
            "seat_bindings_generated_at":
                (bindings_meta or {}).get("generatedAt"),
            "available_non_glm_seats": available,
            "unavailable_seats": unavailable,
            "candidates": candidates,
            "blocked_item_ids": blocked_ids}


def reserve_assessment(doc, ledger_running_count, now, kill_on=False,
                       quota_live=None, seat_bindings=None, shared=None,
                       review_capacity=3, daily_spawn_limit=50,
                       unledgered_running_ids=()):
    """队列储备真口径评估（稳定收口7 条件1）：探针 queue 与交卷
    queue 共用，与 refill-plan 同一预检（family/quota precheck、
    依赖/写锁/审查容量/claim/暂停/待批准/kill/单日上限，Rust
    refill-check 单判定，REFILL_RUST_CHECK=0 回滚 Python 原判定
    明标 degraded）。

    纯计算：只吃调用方已读的 doc 与 quota/bindings 事实（shared
    可锁外预读传入，交卷锁内不重读账本/quota 文件、不写账）；
    shared=None 时只读 quota-live/seat-bindings 文件提取事实
    （与 refill 同源同默认路径），不读不写账本、不发包。
    quota 读不到/stale/绑定缺失走预检 coded 挡下，Rust 不可用
    fail-closed：dispatchable=0 明标，不造绿、不静默。

    target 取 running+池+1 使 want 只受 kill/单日上限封顶：
    名额已满类 skipped 按 refill 口径算真可派，储备数与
    refill-plan 对照一致（gap 不同只影响 recommend 切分）。
    reserve_needed 只认有账在跑（稳定收口10 盲区二）：
    ledger_running_count 由调用方按 ledger_running_worker_ids
    口径传（登记新鲜且账本在跑对应；交卷锁内无登记事实时传
    账本在跑条数）；无账在跑经 unledgered_running_ids 单独
    明标字段+warning，不得压 reserve_needed=false。
    唯一未完成是未知时不生成储备（先 adjudicate）。"""
    items = doc["commitments"]
    pool_ids = [str(i.get("id")) for i in items
                if i.get("状态") in ("待派", "封驳返工")]
    unfinished_ids = [str(i.get("id")) for i in items
                      if i.get("状态") != "完成" and not is_paused(i)]
    by_id = {str(i.get("id")): i for i in items}
    only_unknown = bool(unfinished_ids) and all(
        (by_id.get(cid) or {}).get("状态") == "未知"
        for cid in unfinished_ids)
    facts = None
    try:
        facts = _refill_facts(
            doc, int(ledger_running_count),
            int(ledger_running_count) + len(pool_ids) + 1, now,
            review_capacity=review_capacity,
            daily_spawn_limit=daily_spawn_limit, kill_on=kill_on,
            quota_live=quota_live, seat_bindings=seat_bindings,
            shared=shared)
        rust_check, rust = _rust_refill_check(facts)
        if rust_check == "disabled":
            plan = _refill_decide(facts)
        else:
            plan = rust
    except ValueError as e:
        rust_check, plan = "fail_closed", None
        fail_reason = str(e)
    quota_facts = facts["quota"] if facts else {}
    quota_meta = facts["_quota_meta"] if facts else {}
    if plan is not None:
        dispatchable_ids = _dispatchable_from_refill(
            plan, kill_on, plan["daily_left"])
        # claim_active 文案 detail 回填事实（同 refill-plan），判定不变
        claim_by_id = {it["id"]: it["claim"] for it in facts["items"]}
        for entry in plan["skipped"]:
            if entry["code"] == "claim_active":
                claim = claim_by_id.get(entry["id"]) or {}
                entry["detail"] = {
                    "holder": claim.get("_holder"),
                    "expires_at": claim.get("_expiresAtRaw")}
        # skipped 带 reason（与 refill-plan 同一文案函数）：探针
        # actions 逐条点名挡因靠它，不另起一套挡因判定/文案。
        # refill_quota_full 且非 dispatchable（kill/单日已满封顶）
        # reason 同步点名真因，与 actions 逐字一致（刑部条件）。
        _dispatchable_set = set(dispatchable_ids)
        skipped = [{"id": e["id"], "code": e["code"],
                    "precheck_codes": [c for c, _m in
                                       e.get("precheck_coded") or []],
                    "reason": _refill_skip_reason(
                        e, kill_on=kill_on,
                        daily_left=plan["daily_left"],
                        dispatchable=e["id"] in _dispatchable_set)}
                   for e in plan["skipped"]]
        daily_left = plan["daily_left"]
    else:
        dispatchable_ids = []
        skipped = [{"id": cid, "code": "fail_closed",
                    "precheck_codes": [],
                    "reason": (f"预检判定不可用 fail-closed，不标可派"
                               f"（{fail_reason}）")}
                   for cid in pool_ids]
        daily_left = None
    dispatchable_pool_count = len(dispatchable_ids)
    nominal_pool_count = len(pool_ids)
    reserve_blocked = bool(unfinished_ids and not only_unknown
                           and dispatchable_pool_count == 0
                           and nominal_pool_count > 0)
    reserve_needed = bool(unfinished_ids and not only_unknown
                          and not ledger_running_count
                          and dispatchable_pool_count == 0)
    warning = ""
    if reserve_blocked and not reserve_needed:
        warning = (f"下一批储备全被挡：名义待派池 {nominal_pool_count} 条"
                   "无一可派（refill 预检口径，挡因见 queue.skipped），"
                   "下一批无可派储备；须拆可做子项或等挡因解除"
                   "（额度重置/依赖满足/审查容量释放）明标巡检，"
                   "不得静默")
    elif reserve_needed and reserve_blocked:
        warning = (f"队列储备全被挡：名义待派池 {nominal_pool_count} 条"
                   "无一可派（refill 预检口径，挡因见 queue.skipped）；"
                   "拆可做子项入账派发或等挡因解除明标报绽，不静默")
    unledgered_ids = list(unledgered_running_ids or ())
    unledgered_warning = unledgered_running_warning(unledgered_ids)
    if unledgered_warning:
        warning = (f"{warning}；{unledgered_warning}" if warning
                   else unledgered_warning)
    # 指南落地2：reserve_needed 且待派被额度挡时程序化生成不依赖
    # GLM 储备候选建议（与 refill-plan 同一函数同口径，探针 queue
    # 经本函数透传）；只吃已提取 quota/bindings 事实，纯计算不写账。
    candidates = non_glm_reserve_candidates(
        doc, plan["skipped"] if plan is not None else skipped,
        reserve_needed, quota_facts, quota_meta,
        facts.get("bindings") if facts else None,
        facts.get("_bindings_meta") if facts else None)
    return {
        "dispatchable_pool_count": dispatchable_pool_count,
        "dispatchable_ids": dispatchable_ids,
        "nominal_pool_count": nominal_pool_count,
        "reserve_blocked": reserve_blocked,
        "reserve_needed": reserve_needed,
        "ledger_running_counted": int(ledger_running_count),
        "unledgered_running_ids": unledgered_ids,
        "unledgered_running_count": len(unledgered_ids),
        "unledgered_running_warning": unledgered_warning,
        "reserve_basis": "dispatchable_refill_precheck",
        "non_glm_reserve_candidates": candidates,
        "warning": warning,
        "alert": warning,
        "skipped": skipped,
        "daily_left": daily_left,
        "kill_switch_on": bool(kill_on),
        "quota_state": quota_facts.get("state"),
        "quota_stale": quota_facts.get("stale"),
        "quota_source": quota_meta.get("source"),
        "quota_fetched_at": quota_meta.get("fetched_at"),
        "quota_age_sec": quota_meta.get("age_sec"),
        "rustCheck": rust_check,
        "engine": "rust" if rust_check == "ok" else "python",
        "degraded": rust_check != "ok",
        **({"fail_closed_reason": fail_reason}
           if rust_check == "fail_closed" else {}),
    }


def _finalize_prepare(ledger_path, cid, token, state_at_claim, now, ok,
                      reason="", task_path=None, seats=None, fingerprint=""):
    """prepare 收尾 mutate 复检（刑部条件8）：claim token、状态、待批准、
    任务书指纹任一在子进程期间被改，都拒绝覆盖（只清自己的 claim）。
    返回 (是否落账, 承诺dict或拒绝原因)。"""
    def apply(doc):
        it = find_item(doc, cid)
        if it is None:
            return False, f"承诺 {cid} 已不在账本"
        if _claim_of(it).get("token") != token:
            return False, f"承诺 {cid} 准备 claim 已被接管/清除，不覆盖"
        it["准备中"] = ""
        if it.get("状态") != state_at_claim or it.get("待批准"):
            it["可派"] = False
            return False, (f"承诺 {cid} 在 prepare 期间状态已变"
                           f"（{state_at_claim}→{it.get('状态')}，"
                           f"待批准={bool(it.get('待批准'))}），拒绝覆盖回待派/阻塞")
        if ok and (not Path(task_path).is_file()
                   or file_sha256(task_path) != fingerprint):
            it["可派"] = False
            return False, f"承诺 {cid} 任务书在过闸后被改动（指纹不一致），拒绝放行"
        it["任务书"] = str(task_path)
        it["更新时间"] = fmt_time(now)
        if ok:
            it["状态"] = "待派"
            it["可派"] = True
            it["阻塞原因"] = ""
            it["任务书指纹"] = fingerprint
            it["准备席位"] = list(seats or [])
            it["准备时刻"] = fmt_time(now)
            it["下一动作"] = "派活方按清单 spawn 并登记，登记后 update-status --to 在跑"
        else:
            it["状态"] = "阻塞"
            it["阻塞原因"] = reason
            it["可派"] = False
            it["任务书指纹"] = ""
            it["准备席位"] = []
            it["准备时刻"] = ""
            it["下一动作"] = "按阻塞原因修任务书，重跑 dispatch-prepare"
        return True, dict(it)
    return mutate_ledger(ledger_path, apply)


def dispatch_prepare(ledger_path, cid, task_path, seats, seats_dir, now,
                     roster=None, record_dir=None, force=False,
                     kill_switch=None,
                     daily_spawn_limit=DAILY_SPAWN_HARD_CAP,
                     timeout_sec=PREPARE_TIMEOUT_SEC, quota_live=None,
                     seat_bindings=None,
                     claim_token=None):
    """注入→闸门双过才放行。返回 (exit_code, 输出文本)。

    任一步不过：账本标阻塞写明原因、exit 1、输出绝不含派发清单。
    不传任何闸门放宽参数；--record-dir 只是落盘位置。席位/名册只认白名单
    （刑部条件5）；kill switch/单日上限先拦（条件4）；同 id 准备中 claim
    防双清单、收尾 mutate 复检、子进程超时（条件8）；双过记任务书指纹+
    席位+时刻，重复 prepare 幂等不双清单（条件3，--force 才重备）。
    判定（可派状态/暂停/领取/待批准/guard/家族额度预检/幂等）为
    Rust prepare-check 单判定（补位续批B），Python 只提取事实；
    任一拒绝账本不变；PREPARE_RUST_CHECK=0 回滚纯 Python 降级
    非等价明标。
    """
    if not seats_dir_allowed(seats_dir):
        return 1, (f"✗ 派发包装器拒绝：--seats-dir {seats_dir} 非白名单席位来源"
                   f"（只认 {'、'.join(str(x) for x in SEATS_WHITELIST)}），"
                   "假席位目录不双过，账本不变")
    if roster and not roster_allowed(roster):
        return 1, (f"✗ 派发包装器拒绝：--roster {roster} 非白名单名册来源"
                   f"（只认 {'、'.join(str(x) for x in ROSTER_WHITELIST)}），"
                   "假名册不双过，账本不变")
    if not seats:
        return 2, "✗ 派发包装器拒绝：缺席位 slug 列表（施工与审查席都要注）"
    task_path = Path(task_path).expanduser()
    if not task_path.is_file():
        return 2, f"✗ 派发包装器拒绝：任务书不存在：{task_path}"
    if timeout_sec is None or not (0 < float(timeout_sec) <= 600):
        return 2, f"✗ 派发包装器拒绝：子进程超时参数非法：{timeout_sec!r}（须 0<秒≤600）"
    doc = read_ledger(ledger_path)
    item = find_item(doc, cid)
    if item is None:
        return 2, f"✗ 派发包装器拒绝：账本无此 id：{cid}（先 add 入账再派）"
    # 补位续批B：锁外预检 Rust 单判定（可派状态/暂停/领取/待批准/
    # guard/家族额度预检/幂等），任一拒绝不注入不过闸、账本不变；
    # 事实提取异常 fail-closed 同拒。
    try:
        shared = _shared_precheck_facts(
            quota_live, seat_bindings or DEFAULT_SEAT_BINDINGS, now)
        pre_facts = _prepare_facts(
            "pre", item, doc, ledger_path, task_path, seats, now,
            force=force, kill_switch=kill_switch,
            daily_spawn_limit=daily_spawn_limit, claim_token=claim_token,
            shared=shared)
        outcome, code, coded, rust_check, drift = _prepare_single(pre_facts)
    except ValueError as e:
        return 1, f"✗ 派发包装器拒绝：{e}"
    if outcome == "reject":
        claim_facts = pre_facts["item"]["claim"]
        if code == "status_not_preparable":
            return 1, (f"✗ 派发包装器拒绝：承诺 {cid} 状态={item.get('状态')}，"
                       "不在可准备派发状态（待派/阻塞/封驳返工才走包装器；"
                       f"未知不重派只能 adjudicate 裁定），账本不变{drift}")
        if code == "paused":
            return 1, (f"✗ 暂停项目不领取：承诺 {cid} 属暂停项目，"
                       f"包装器拒绝，账本不变{drift}")
        if code == "claim_active_token_mismatch":
            return 1, (f"✗ 独占领取拦截：承诺 {cid} 已被 "
                       f"{claim_facts['_holder']} 领取，prepare 须凭 "
                       f"--claim-token，重复触发不双派，账本不变{drift}")
        if code == "claim_expired":
            return 1, (f"✗ 领取过期：承诺 {cid} 租约已过期，先 claim 回收重领"
                       f"再凭新 token prepare，账本不变{drift}")
        if code == "pending_approval":
            return 1, (f"✗ 派发包装器拒绝：承诺 {cid} 待批准，审批默认开，"
                       f"批准前不注入不过闸不派，账本不变{drift}")
        if code in ("daily_limit_over_hard_cap", "kill_switch_on",
                    "daily_spawn_full"):
            blocked = _guard_message(pre_facts)
            return 1, (f"✗ 派发包装器拒绝：{blocked}，"
                       f"不注入不过闸不派，账本不变{drift}")
        if code == "family_quota_blocked":
            return 1, ("✗ 家族/额度预检阻塞："
                       + "；".join(msg for _c, msg in coded)
                       + "。明标阻塞，不注入不过闸不派，账本不变；补齐家族/通道"
                         f"入账或等 quota-live 真读刷新后再派，查不到不编数。{drift}")
        return 1, (f"✗ 派发包装器拒绝：承诺 {cid} prepare 纯判定拒绝 "
                   f"[{code}]，账本不变{drift}")
    if outcome == "idempotent":
        return 0, (f"✓ 承诺 {cid} 已准备（幂等）：任务书指纹/席位/当日未变，"
                   "不重复输出派发清单；需重备加 --force，派活方按原清单执行。"
                   f"（{_prepare_check_note(rust_check)}{drift}）")

    token = uuid.uuid4().hex
    claim_rust = {"check": rust_check}

    def claim(doc):
        it = find_item(doc, cid)
        if it is None:
            raise _PrepareRefuse(f"账本无此 id：{cid}")
        # 锁内复检 Rust 单判定（状态/暂停/领取含过期/待批准/guard/
        # 幂等/准备中 claim 新鲜度），任一拒绝账本不变；预检锁外
        # 已单判，锁内不重读 quota/bindings 文件。
        try:
            facts = _prepare_facts(
                "claim", it, doc, ledger_path, task_path, seats, now,
                force=force, kill_switch=kill_switch,
                daily_spawn_limit=daily_spawn_limit, claim_token=claim_token,
                shared=shared)
            outcome, code, _coded, rust_check, drift = _prepare_single(facts)
        except ValueError as e:
            raise _PrepareRefuse(str(e))
        claim_rust["check"] = rust_check
        claim_rust["drift"] = drift
        if outcome == "idempotent":
            raise _PrepareIdempotent()
        if outcome == "reject":
            if code == "status_not_preparable":
                raise _PrepareRefuse(
                    f"承诺 {cid} 状态={it.get('状态')} 不可准备派发{drift}")
            if code == "paused":
                raise _PrepareRefuse(f"承诺 {cid} 属暂停项目，不领取{drift}")
            if code == "claim_active_token_mismatch":
                raise _PrepareRefuse(
                    f"承诺 {cid} 已被独占领取，prepare 凭据不符{drift}")
            if code == "claim_expired":
                raise _PrepareRefuse(
                    f"承诺 {cid} 领取租约已过期，先 claim 回收重领"
                    f"再凭新 token prepare{drift}")
            if code == "pending_approval":
                raise _PrepareRefuse(f"承诺 {cid} 待批准，批准前不派{drift}")
            if code in ("daily_limit_over_hard_cap", "kill_switch_on",
                        "daily_spawn_full"):
                raise _PrepareRefuse(_guard_message(facts) + drift)
            if code == "prepare_in_progress":
                raise _PrepareRefuse(
                    f"承诺 {cid} 已有 prepare 在进行"
                    f"（claim {facts['prepareClaim']['_at']}），"
                    f"同 id 并发只许一清单，本路拒绝{drift}")
            raise _PrepareRefuse(
                f"承诺 {cid} prepare 纯判定拒绝 [{code}]{drift}")
        it["准备中"] = {"token": token, "pid": os.getpid(),
                        "at": fmt_time(now)}
        return it.get("状态")
    try:
        state_at_claim = mutate_ledger(ledger_path, claim)
    except _PrepareIdempotent:
        return 0, (f"✓ 承诺 {cid} 已准备（幂等）：并发路已双过且任务书未变，"
                   "不重复输出派发清单；需重备加 --force。"
                   f"（{_prepare_check_note(claim_rust['check'])}"
                   f"{claim_rust.get('drift', '')}）")
    except _PrepareRefuse as e:
        return 1, f"✗ 派发包装器拒绝：{e}，账本不变"

    steps = [
        ("常驻指令注入", [sys.executable, str(HERE / "seat-instruction.py"),
                          str(task_path), *seats,
                          "--seats-dir", str(Path(seats_dir).expanduser())]),
        ("派活闸门", [sys.executable, str(HERE / "gate-dispatch.py"),
                      str(task_path),
                      "--seats-dir", str(Path(seats_dir).expanduser())]
                     + (["--roster", str(roster)] if roster else [])
                     + (["--record-dir", str(record_dir)] if record_dir else [])),
    ]
    out_lines = [f"派发包装器：承诺 {cid}「{item.get('目标')}」任务书 {task_path} "
                 f"席位 {' '.join(seats)}"]
    try:
        for name, cmd in steps:
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=float(timeout_sec))
            except subprocess.TimeoutExpired:
                reason = (f"{name}子进程超时（>{timeout_sec} 秒被杀），"
                          "见包装器输出；查注入/闸门卡死原因后重跑包装器")
                applied, res = _finalize_prepare(
                    ledger_path, cid, token, state_at_claim, now, False,
                    reason=reason, task_path=task_path, seats=seats)
                out_lines.append(f"--- {name}（超时 >{timeout_sec} 秒）---")
                out_lines.append(
                    f"✗ {name}超时：承诺 {cid} "
                    + (f"账本已标阻塞（{reason}）" if applied
                       else f"收尾复检拒绝覆盖（{res}）")
                    + "，不放行、不派活。")
                return 1, "\n".join(out_lines)
            out_lines.append(f"--- {name}（exit {proc.returncode}）---")
            out_lines.append((proc.stdout + proc.stderr).strip())
            if proc.returncode != 0:
                reason = f"{name}未过（exit {proc.returncode}），见包装器输出；修任务书后重跑包装器"
                applied, res = _finalize_prepare(
                    ledger_path, cid, token, state_at_claim, now, False,
                    reason=reason, task_path=task_path, seats=seats)
                out_lines.append(
                    f"✗ {name}未过：承诺 {cid} "
                    + (f"账本已标阻塞（{reason}）" if applied
                       else f"收尾复检拒绝覆盖（{res}）")
                    + "，不放行、不派活。")
                return 1, "\n".join(out_lines)
        fingerprint = file_sha256(task_path)
        applied, res = _finalize_prepare(
            ledger_path, cid, token, state_at_claim, now, True,
            task_path=task_path, seats=seats, fingerprint=fingerprint)
        if not applied:
            out_lines.append(f"✗ 收尾复检拒绝放行：{res}，不输出派发清单。")
            return 1, "\n".join(out_lines)
        item = res
    except Exception:
        # 异常清自己的 claim，不留假准备中（账本其余字段不动）。
        try:
            def clear(doc):
                it = find_item(doc, cid)
                if it is not None and _claim_of(it).get("token") == token:
                    it["准备中"] = ""
            mutate_ledger(ledger_path, clear)
        except Exception:
            pass
        raise
    wid = (worker_ids_of(item) or [cid])[0]
    out_lines += [
        f"✓ 注入+闸门双过：承诺 {cid} 账本置待派/可派"
        f"（任务书指纹 {fingerprint[:12]}…，准备时刻 {item.get('准备时刻')}，"
        f"当日有效，任务书改动即失效须重备；"
        f"{_prepare_check_note(claim_rust['check'])}"
        f"{claim_rust.get('drift', '')}）。",
        "可 spawn 清单（宿主 spawn 未接通，本程序不真 spawn，由派活方执行）：",
        f"  - 承诺: {cid}「{item.get('目标')}」负责席 {item.get('负责席')} "
        f"审查席 {item.get('审查席')}",
        f"  - 任务书: {task_path}（已注入 {' '.join(seats)}）",
        f"  - 登记命令: python3 backend/collector/workers.py register "
        f"--id {wid} --name {item.get('负责席') or cid} "
        f"--fn {item.get('负责席') or '工部'} --task \"{item.get('目标')}\"",
        f"  - 登记后回账: python3 scripts/execution_loop.py update-status "
        f"--id {cid} --to 在跑 --worker-id {wid}",
    ]
    return 0, "\n".join(out_lines)


# ---------------------------------------------------------------- 队列补满
def refill_plan(ledger_path, workers_path, target, now, review_capacity=3,
                daily_spawn_limit=50, kill_switch=None,
                ttl_sec=HEARTBEAT_TTL_SEC, quota_live=None,
                seat_bindings=None):
    """只产计划不真 spawn。护栏：依赖/待批准/家族额度预检/写锁（规范化+
    父目录+大小写，占用方含在跑与待审）/审查容量/单日上限/kill switch。
    家族/额度预检不过明标阻塞不推荐。判定（gap/want/池排序/逐项
    跳过与占用演化）为 Rust refill-check 单判定（补位续批B全量
    矩阵零不一致后由双判定切换），Python 只提取事实+组装文案；
    二进制缺失/超时/畸形/事实提取异常 fail-closed 不推荐明标；
    REFILL_RUST_CHECK=0 回滚纯 Python 降级非等价明标
    （rustCheck/engine/degraded 字段）。"""
    if ttl_sec is None or int(ttl_sec) <= 0 or int(ttl_sec) > HEARTBEAT_TTL_SEC:
        raise ValueError(f"心跳口径 {ttl_sec} 秒非法：只许 ≤{HEARTBEAT_TTL_SEC} 秒")
    if kill_switch is None:
        kill_switch = default_kill_switch(ledger_path)
    doc = read_ledger(ledger_path)
    workers, werr = load_workers(workers_path)
    workers = workers or []
    running_workers = [w for w in workers
                       if worker_state(w, now, ttl_sec) == "running"]
    # 盲区二：gap/储备只认有账在跑（登记新鲜且账本在跑对应）；
    # 无账在跑单独明标，不缩小 gap、不压 reserve_needed=false。
    counted_ids, unledgered_ids = ledger_running_worker_ids(
        doc, workers, now, ttl_sec)
    unledgered_warning = unledgered_running_warning(unledgered_ids)
    kill = Path(kill_switch).expanduser() if kill_switch else None
    kill_on = bool(kill and kill.exists())
    alerts, shrink_reasons = [], []
    if werr:
        alerts.append(werr)
    # 单判定：事实提取 -> Rust refill-check；回滚才走 Python 原判定。
    # 事实提取/Rust 不可用 fail-closed 本轮不推荐并明标，不回落造绿。
    facts = None
    plan = None
    try:
        facts = _refill_facts(
            doc, len(counted_ids), target, now,
            review_capacity=review_capacity,
            daily_spawn_limit=daily_spawn_limit, kill_on=kill_on,
            quota_live=quota_live, seat_bindings=seat_bindings)
        rust_check, rust = _rust_refill_check(facts)
        if rust_check == "disabled":
            plan = _refill_decide(facts)
        else:
            plan = rust
            # claim_active 文案 detail（领取人/租约至）按 id 回填事实，
            # 判定本身已由 Rust 给出。
            claim_by_id = {it["id"]: it["claim"] for it in facts["items"]}
            for entry in plan["skipped"]:
                if entry["code"] == "claim_active":
                    claim = claim_by_id.get(entry["id"]) or {}
                    entry["detail"] = {
                        "holder": claim.get("_holder"),
                        "expires_at": claim.get("_expiresAtRaw")}
    except ValueError as e:
        rust_check, plan = "fail_closed", None
        alerts.append(f"{e}；本轮不推荐补派（fail-closed）")
        shrink_reasons.append("Rust refill-check 不可用 fail-closed 不推荐")
    spawned_today = facts["_spawned_today"] if facts else 0
    if plan is not None:
        gap, daily_left = plan["gap"], plan["daily_left"]
        recommend_ids = list(plan["recommend"])
        skipped_entries = plan["skipped"]
        pool_ids = plan.get("pool_ids") or [
            it["id"] for it in facts["items"]
            if it["status"] in ("待派", "封驳返工")]
    else:
        gap = max(0, int(target) - len(counted_ids))
        daily_left = None
        recommend_ids = []
        pool_items = [it for it in (facts["items"] if facts else [])
                      if it["status"] in ("待派", "封驳返工")]
        pool_items.sort(key=lambda i: (i["priority"], i["createdAt"],
                                       i["id"]))
        pool_ids = [it["id"] for it in pool_items]
        skipped_entries = [{
            "id": cid, "code": "fail_closed", "precheck_coded": [],
            "detail": {},
            "_reason": ("Rust refill-check 不可用 fail-closed，本轮不推荐"
                        "（REFILL_RUST_CHECK=0 回滚纯 Python 降级非等价）"),
        } for cid in pool_ids]
    if kill_on:
        alerts.append(f"kill switch 生效（{kill} 存在）：只告警不推荐补派，"
                      "人工确认后删该文件才恢复")
        shrink_reasons.append("kill switch 生效")
    if daily_left is not None and daily_left <= 0:
        alerts.append(f"单日 spawn 上限已满：今日已派 {spawned_today} ≥ "
                      f"上限 {daily_spawn_limit}，只告警不推荐（防烧额度凑假集群）")
        shrink_reasons.append("单日 spawn 上限已满")

    by_id = {}
    for it in doc["commitments"]:
        by_id[str(it.get("id") or "")] = it
    recommend = []
    for cid in recommend_ids:
        it = by_id.get(cid) or {}
        recommend.append({
            "id": it.get("id"), "目标": it.get("目标"),
            "负责席": it.get("负责席"),
            "审查席": it.get("审查席") or "", "状态": it.get("状态"),
            "优先级": it.get("优先级", 100), "写锁": it.get("写锁", []),
            "可派": bool(it.get("可派")),
            "下一动作": ("已过包装器，可按清单派" if it.get("可派")
                         else "先跑 dispatch-prepare 注入+过闸，双过才派"),
        })

    # dispatchable 先算（skipped 文案要用）：refill_quota_full 且非
    # dispatchable（kill/单日已满）reason 点名真因，与探针
    # queue.skipped/actions 同一文案函数同一口径（刑部条件）。
    dispatchable_ids = _dispatchable_from_refill(
        {"recommend": recommend_ids, "skipped": skipped_entries},
        kill_on, daily_left)
    _dispatchable_set = set(dispatchable_ids)
    skipped = [{"id": (by_id.get(e["id"]) or {}).get("id", e["id"]),
                "reason": _refill_skip_reason(
                    e, kill_on=kill_on, daily_left=daily_left,
                    dispatchable=e["id"] in _dispatchable_set)}
               for e in skipped_entries]

    # 队列断档（2026-12-19 15:26 交批断档教训）：目标未完成（非暂停）
    # 且无真在跑、无可派储备 = 储备为零，报警并生成补位动作，
    # 不许只报池空静默等用户追问。储备下限至少一批待派。
    # reserve 语义修复（刑部审稳定收口5 改法3）：储备以真正可派数为准，
    # 不以名义待派池为准。dispatchable = recommend + 仅因本轮补满名额
    # 已满/已达约定规模（code=refill_quota_full）被跳过的待派；被额度/
    # 家族预检、依赖、写锁、审查容量、活跃 claim、暂停、待批准、
    # fail-closed 挡下的不算可派储备（旧口径只剔暂停/待批准，待派全被
    # 额度挡时 reserve_needed=false 静默，属口径假阴性）。kill switch
    # 生效或单日上限已满时 want=0，refill_quota_full 不是真可派、不计。
    # reserve_blocked = 未完成非空、非仅未知、可派数=0 且名义待派池
    # 非空（有待派但全被挡）；唯一未完成是未知时不生成储备、先
    # adjudicate（条件 C2，与探针同口径）。
    unfinished_ids = [str(it.get("id")) for it in doc["commitments"]
                      if it.get("状态") != "完成" and not is_paused(it)]
    _by_id = {str(it.get("id")): it for it in doc["commitments"]}
    _only_unknown = bool(unfinished_ids) and all(
        (_by_id.get(cid) or {}).get("状态") == "未知"
        for cid in unfinished_ids)
    dispatchable_pool_count = len(dispatchable_ids)
    nominal_pool_count = len(pool_ids)
    reserve_blocked = bool(unfinished_ids and not _only_unknown
                           and dispatchable_pool_count == 0
                           and nominal_pool_count > 0)
    queue_starved = bool(unfinished_ids and not _only_unknown
                         and not counted_ids
                         and dispatchable_pool_count == 0)
    if queue_starved and not pool_ids:
        reserve_action = (
            "生成储备（待派池空）：先核登记/会话/落盘真在跑（有则补登记入账不重复生成）；"
            "确认无人后从未完成条目下一动作/阻塞原因拆可做子项（未知条目先 adjudicate、不从未知拆），任务书四要素"
            "落文件后 execution_loop add 入账至少一批待派，同轮 claim→"
            "dispatch-prepare→登记→迁在跑；全卡外部条件拆可做部分或更新阻塞"
            "原因+巡检并报绽一次，不静默")
    elif reserve_blocked:
        reserve_action = (
            f"储备全被挡：名义待派池 {nominal_pool_count} 条无一可派"
            "（挡因见 skipped 逐条：额度/依赖/锁/审查容量/claim/暂停/"
            "待批准），不生成重复储备冒充可派；先看 "
            "non_glm_reserve_candidates 程序化候选（不依赖 GLM 子项"
            "建议-only，不自动入账/派发），核对后拆不被挡的可做子项"
            "入账至少一批待派同轮派发，或等挡因解除（额度重置/"
            "依赖满足/审查容量释放）并更新阻塞原因+巡检时间明标报绽"
            "一次，不静默")
    else:
        reserve_action = ""
    # gap=0 且下一批储备全被挡：ok 可为 true（本轮规模已满），但必须
    # 带 warning 明标，不得只靠 skipped 一栏静默（刑部改法3）。
    warning = ""
    if reserve_blocked and gap == 0:
        warning = (f"下一批储备全被挡：有账真在跑已达约定规模，但名义待派池 "
                   f"{nominal_pool_count} 条无一可派（见 skipped），下一批"
                   "无可派储备；须拆可做子项或等挡因解除（额度重置/依赖"
                   "满足）明标巡检，不得静默")
    if unledgered_warning:
        warning = (f"{warning}；{unledgered_warning}" if warning
                   else unledgered_warning)
        shrink_reasons.append(unledgered_warning)
    if queue_starved:
        alerts.append("队列断档报警：目标未完成（"
                      + "、".join(unfinished_ids)
                      + "）但无有账在跑、无可派储备（"
                      + (f"名义待派池 {nominal_pool_count} 条全被挡，"
                         "见 skipped" if reserve_blocked else "待派池空")
                      + "），储备为零，须本轮生成补位储备")
    elif gap > 0 and dispatchable_pool_count == 0 and unfinished_ids \
            and not _only_unknown:
        alerts.append(
            f"储备全被挡报警：应补 {gap} 路但无可派储备（"
            + (f"名义待派池 {nominal_pool_count} 条全被挡，见 skipped"
               if reserve_blocked else "待派池空")
            + "），拆可做子项或等挡因解除明标，不静默")
    shortfall = gap - len(recommend)
    if gap == 0:
        shrink_reasons.append("真在跑已达约定规模，无需补派"
                              + ("；但下一批储备全被挡（见 warning）"
                                 if reserve_blocked else ""))
    elif shortfall > 0 and not kill_on:
        if not pool_ids:
            shrink_reasons.append("待派池空：无待派/封驳返工承诺可补（池空明报，不凑无用任务）"
                                  if not queue_starved else
                                  "队列断档：目标未完成但无在跑无待派，储备为零，"
                                  "须生成至少一批待派储备（见 reserve_action），"
                                  "不许池空静默")
        elif len(recommend) == 0:
            shrink_reasons.append("待派池全被护栏挡下（见 skipped 逐条原因）")
        else:
            shrink_reasons.append(f"待派池可派项不足：应补 {gap} 路只凑出 "
                                  f"{len(recommend)} 路（其余见 skipped）")
        if daily_left is not None and 0 < daily_left < gap:
            shrink_reasons.append(f"单日 spawn 余量只剩 {daily_left}，补派封顶")
    # 指南落地2：与 reserve_assessment/探针 queue 同一候选函数。
    candidates = non_glm_reserve_candidates(
        doc, skipped_entries, queue_starved,
        facts.get("quota") if facts else {},
        facts.get("_quota_meta") if facts else {},
        facts.get("bindings") if facts else None,
        facts.get("_bindings_meta") if facts else None)
    dual_note = {
        "ok": "refill判定=rust单判定；",
        "disabled": "refill判定=disabled（REFILL_RUST_CHECK=0 回滚纯 "
                    "Python，降级非等价）；",
        "fail_closed": "refill判定=fail-closed（Rust 不可用本轮不推荐）；",
    }[rust_check]
    return {
        "schema": "execution-loop-refill/v1",
        "at": fmt_time(now),
        "target_running": int(target),
        "workers_running": [w.get("id") for w in running_workers],
        "workers_running_count": len(running_workers),
        "ledger_running": [i.get("id") for i in doc["commitments"]
                           if i.get("状态") == "在跑"
                           and not is_paused(i)],
        "ledger_running_worker_ids": counted_ids,
        "ledger_running_counted": len(counted_ids),
        "unledgered_running_ids": unledgered_ids,
        "unledgered_running_count": len(unledgered_ids),
        "unledgered_running_warning": unledgered_warning,
        "running_count": len(counted_ids),
        "gap": gap,
        "recommend_count": len(recommend),
        "recommend": recommend,
        "skipped": skipped,
        "shrink_reasons": shrink_reasons,
        "alerts": alerts,
        "spawned_today": spawned_today,
        "daily_spawn_limit": daily_spawn_limit,
        "review_capacity": review_capacity,
        "kill_switch_on": kill_on,
        "queue_starved": queue_starved,
        "reserve_needed": queue_starved,
        "dispatchable_pool_count": dispatchable_pool_count,
        "dispatchable_ids": dispatchable_ids,
        "nominal_pool_count": nominal_pool_count,
        "reserve_blocked": reserve_blocked,
        "reserve_basis": "dispatchable_refill_precheck",
        "non_glm_reserve_candidates": candidates,
        "warning": warning,
        "target_reserve_batches": 1,
        "unfinished_ids": unfinished_ids,
        "reserve_action": reserve_action,
        "rustCheck": rust_check,
        "engine": "rust" if rust_check == "ok" else "python",
        "degraded": rust_check != "ok",
        "ok": shortfall <= 0 and not alerts,
        "note": "只产补满计划，不真 spawn 宿主子代理（宿主入口未接通）；"
                + dual_note
                + "推荐项仍须逐条过 dispatch-prepare 注入+闸门才许派；"
                "补满路数本身不是成功标准。",
    }


def print_reconcile(rep, as_json):
    if not as_json:
        print(f"对账 {rep['at']}：账本承诺 {rep['commitments']} 条，"
              f"账本在跑 {rep['ledger_running'] or '无'}，"
              f"登记真在跑 {rep['workers_running'] or '无'}")
        if rep["ok"]:
            print("✓ 对账无告警：承诺与登记对得上。")
        for a in rep["alerts"]:
            print(f"  ✗ [{a['type']}] {a['detail']}")
        print(rep["note"])
    print(json.dumps(rep, ensure_ascii=False, indent=1))


def print_refill(plan, as_json):
    if not as_json:
        print(f"补满计划 {plan['at']}：约定在跑 {plan['target_running']} 路，"
              f"有账真在跑 {plan['running_count']} 路 "
              f"{plan.get('ledger_running_worker_ids') or ''}，"
              f"登记真在跑 {plan['workers_running'] or '无'}"
              f"（无账 {plan.get('unledgered_running_ids') or '无'}），"
              f"应补 {plan['gap']} 路，推荐 {plan['recommend_count']} 路")
        for r in plan["recommend"]:
            print(f"  → 补派 {r['id']}「{r['目标']}」负责 {r['负责席']} "
                  f"审查 {r['审查席']}（{r['下一动作']}）")
        for s in plan["skipped"]:
            print(f"  · 未推荐 {s['id']}：{s['reason']}")
        for a in plan["alerts"]:
            print(f"  ✗ 告警：{a}")
        if plan.get("warning"):
            print(f"  ⚠ 警告：{plan['warning']}")
        if plan.get("reserve_blocked"):
            print(f"  · 储备全被挡：名义待派池 {plan.get('nominal_pool_count')} "
                  f"条、可派 {plan.get('dispatchable_pool_count')} 条"
                  f"（reserve_action：{plan.get('reserve_action')}）")
        cand = plan.get("non_glm_reserve_candidates") or {}
        if cand.get("status") not in (None, "not_applicable"):
            seats = "、".join(
                f"{s['slug']}({s['channel']} 剩{s['quota_remain']})"
                for s in cand.get("available_non_glm_seats") or [])
            print(f"  · 不依赖GLM储备候选[{cand['status']}]："
                  f"{cand.get('reason')}"
                  + (f"；可用非GLM席 {seats}" if seats else ""))
            for c in cand.get("candidates") or []:
                if c.get("splittable"):
                    types = "/".join(t["type"] for t in
                                     c["suggested_subtasks"])
                    pairs = "；".join(
                        f"{p['owner_seat']}施工+{p['reviewer_seat']}审查"
                        for p in c["pairings"])
                    print(f"    - {c['id']} 可拆建议：{types}（{pairs}）"
                          "，建议-only 不自动入账/派发")
                else:
                    print(f"    - {c['id']} 不可拆："
                          f"{c.get('unsplittable_reason')}")
        if plan["shrink_reasons"]:
            print("缩路/未补满原因：" + "；".join(plan["shrink_reasons"]))
        print(plan["note"])
    print(json.dumps(plan, ensure_ascii=False, indent=1))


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


def _good_task(today):
    return f"""# 任务书 — 自测
- 级别：L0

## 目标
交付自测产物并真测，报告落盘。

## 原文输入
用户原话全文在任务原话.md，执行者先回执确认收到全文。

## 边界禁区
- 只动 scripts；禁止 push 仓库。

## 席位通道
- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次
- 刑部 | 通道: Kimi K3.1 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期

## 编成
- 施工路1: 工部@MiniMax M4 | 工作区: wt/路1 分支: feat/selftest 产出: out/路1.md
- 审查: 刑部@Kimi K3.1
- 统筹: Muse
- 登记路1: python3 backend/collector/workers.py register --id selftest-route1 --name 工部路1 --fn 工部 --task 自测施工
- 登记审查: python3 backend/collector/workers.py register --id selftest-review --name 刑部审查 --fn 刑部 --task 自测审查

## MiniMax+DeepSeek 大量真派
- MiniMax路1: 编码自测片段 | 产出: out/minimax-1.md
- MiniMax路2: 审查自测逻辑 | 产出: out/minimax-2.md
- DeepSeek路1: 编码自测用例 | 产出: out/deepseek-1.md
- DeepSeek路2: 审查自测结果 | 产出: out/deepseek-2.md

## 验收回执
产物与自测输出落盘，证据路径写回账本。
"""


def _selftest():
    import contextlib
    import io
    import threading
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
        # gongbu-1=minimax/gongbu-2=glm，刑部=minimax，门下=glm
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
                 "verificationStatus": "未核实", "bindingVerified": False},
                {"slug": "gongbu-2", "role": "工部", "family": "GLM",
                 "channel": "glm", "claimedProvider": "glm",
                 "verificationStatus": "未核实", "bindingVerified": False},
                {"slug": "xingbu", "role": "刑部", "family": "MiniMax",
                 "channel": "minimax", "claimedProvider": "minimax",
                 "verificationStatus": "未核实", "bindingVerified": False},
                {"slug": "menxia", "role": "门下", "family": "GLM",
                 "channel": "glm", "claimedProvider": "glm",
                 "verificationStatus": "未核实", "bindingVerified": False},
            ]})
        seats_dir = REPO / "bots"  # 标准白名单席位（真席位，不造假目录放行）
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
        # ---- 条件6 入账必填
        err = refused(lambda: add_item(
            ledger, {**base, "id": "T-noauth", "授权来源": "  "}, now))
        check("无授权来源拒绝入账", "授权来源" in err
              and (not ledger.exists()
                   or find_item(read_ledger(ledger), "T-noauth") is None))
        err = refused(lambda: add_item(
            ledger, {"id": "T-empty", "目标": "x", "授权来源": "y"}, now))
        check("条件6空核心字段拒绝并逐条点名",
              all(k in err for k in ("根目标及版本", "验收", "负责席",
                                     "审查席", "巡检时间"))
              and find_item(read_ledger(ledger), "T-empty") is None, f" err={err}")
        err = refused(lambda: add_item(
            ledger, {**base, "id": "T-badpatrol", "巡检时间": "明天"}, now))
        check("条件6巡检时间不可解析拒绝", "巡检时间" in err)
        add_item(ledger, {**base, "id": "T-evidence", "证据路径": ""}, now)
        check("条件6证据可后补且明标待补",
              state_of("T-evidence")["证据待补"] is True)
        update_status(ledger, "T-evidence", "阻塞", now, reason="自测暂置")
        add_item(ledger, {**base, "id": "T1", "优先级": 1,
                          "登记id": "route-t1",
                          "写锁": ["./scripts/held.py"]}, now)
        item = state_of("T1")
        check("账本字段齐全+写锁入账规范化",
              all(k in item for k in REQUIRED_FIELDS)
              and item["写锁"] == ["scripts/held.py"])
        # ---- 条件1 未过包装器不许迁在跑；阻塞不许直跳待审
        err = refused(lambda: update_status(
            ledger, "T1", "在跑", now, workers_path=workers))
        check("条件1未prepare迁在跑拒绝账本不变",
              "dispatch-prepare" in err and state_of("T1")["状态"] == "待派")
        err = refused(lambda: update_status(ledger, "T1", "完成", now))
        check("非法迁移拒绝(待派→完成)", bool(err)
              and state_of("T1")["状态"] == "待派")
        add_item(ledger, {**base, "id": "T-blocked", "状态": "阻塞"}, now)
        err = refused(lambda: update_status(ledger, "T-blocked", "待审", now))
        check("条件1阻塞直跳待审拒绝", bool(err)
              and state_of("T-blocked")["状态"] == "阻塞")
        # ---- 条件5 标准路径不回归 + 条件3 幂等/指纹
        rc, out = prepare("T1")
        it = state_of("T1")
        check("条件5标准席位路径好任务书双过放行",
              rc == 0 and it["状态"] == "待派" and it["可派"]
              and "可 spawn" in out and "workers.py register" in out
              and bool(it["任务书指纹"]) and it["准备席位"] == ["gongbu-1", "xingbu"],
              "" if rc == 0 else f" rc={rc} out尾={out[-300:]}")
        rc, out = prepare("T1")
        check("条件3重复prepare幂等不双清单",
              rc == 0 and "幂等" in out and "可 spawn" not in out)
        rc, out = prepare("T1", force=True)
        check("条件3--force重备才再出清单", rc == 0 and "可 spawn" in out)
        err = refused(lambda: update_status(
            ledger, "T1", "在跑", now, workers_path=workers,
            worker_id="route-t1"))
        check("条件1登记未真在跑迁在跑拒绝",
              "真在跑" in err and state_of("T1")["状态"] == "待派")
        add_item(ledger, {**base, "id": "T-fingerprint",
                          "登记id": "route-fp"}, now)
        fp_task = td / "指纹任务书.md"
        fp_task.write_text(_good_task(now.date().isoformat()), encoding="utf-8")
        rc, out = prepare("T-fingerprint", task=fp_task)
        fp_task.write_text(fp_task.read_text(encoding="utf-8")
                           + "\n<!-- prepare后改坏 -->\n", encoding="utf-8")
        register("route-fp")
        err = refused(lambda: update_status(
            ledger, "T-fingerprint", "在跑", now, workers_path=workers,
            worker_id="route-fp"))
        rep = reconcile(ledger, workers, now)
        check("条件3任务书改动后可派失效迁在跑拒绝",
              rc == 0 and "指纹" in err
              and state_of("T-fingerprint")["状态"] == "待派"
              and any(a["type"] == "可派失效" and a["id"] == "T-fingerprint"
                      for a in rep["alerts"]))
        unregister("route-fp")
        # 收尾防崩（稳定收口7）：prepare 若已把条目标阻塞，重复迁
        # 阻塞→阻塞会被 transition 单判定拒绝并崩掉整个自测、掩盖
        # 后续检查；已阻塞直接收尾，未阻塞才迁，并断言终态。
        if state_of("T-fingerprint")["状态"] != "阻塞":
            update_status(ledger, "T-fingerprint", "阻塞", now,
                          reason="自测收尾")
        check("条件3指纹条目收尾阻塞",
              state_of("T-fingerprint")["状态"] == "阻塞")
        # 正路：登记真在跑后回账在跑
        register("route-t1")
        update_status(ledger, "T1", "在跑", now, workers_path=workers,
                      worker_id="route-t1")
        check("正路prepare→登记→回账在跑通",
              state_of("T1")["状态"] == "在跑" and state_of("T1")["曾在跑"])
        # ---- 对账：说了没派/心跳过期/登记无账
        wstate.clear()
        write_workers()
        rep = reconcile(ledger, workers, now)
        check("说了没派对账抓出", not rep["ok"] and any(
            a["type"] == "说了没派-在跑无登记" and a["id"] == "T1"
            for a in rep["alerts"]))
        register("route-t1", ago=11)
        register("ghost-route")
        rep = reconcile(ledger, workers, now)
        check("心跳过期抓出", any(a["type"] == "心跳过期-在跑无活心跳"
                                   for a in rep["alerts"]))
        check("登记无账抓出", any(a["type"] == "登记无账"
                                   and a["id"] == "ghost-route"
                                   for a in rep["alerts"]))
        # 盲区一：过期未收工无账路点名；在跑引用过期不重复报
        register("expired-ghost", ago=11)
        rep = reconcile(ledger, workers, now)
        check("登记过期未收工点名不漏报不重复",
              any(a["type"] == "登记过期未收工"
                  and a["id"] == "expired-ghost" for a in rep["alerts"])
              and not any(a["type"] == "登记过期未收工"
                          and a["id"] == "route-t1"
                          for a in rep["alerts"])
              and "expired-ghost" in rep["workers_expired_unfinished"])
        unregister("expired-ghost")
        # ---- 稳定收口17：finished 无账不自消（24h 窗+负控）
        def _fin(wid, hours_ago, name=None, task="自测", fin_at=None):
            return {"id": wid, "name": name or wid, "fn": "工部",
                    "task": task,
                    "heartbeatAt": fmt_time(now - timedelta(hours=hours_ago)),
                    "finishedAt": fin_at or fmt_time(
                        now - timedelta(hours=hours_ago))}
        workers.write_text(json.dumps({"workers": [
            _fin("fin-ghost", 1),
            _fin("route-t1", 1),          # T1 已引用=已补账不报
            _fin("fin-old", 25),          # 窗外只计数不逐条报
            _fin("backfill-x", 1, name="补登已交付·自测"),
            _fin("fin-marker-only", 1, name="补登已交付·自测"),
            _fin("backfill-nomarker", 1),
            _fin("fin-bad", 1, fin_at="not-a-time"),
        ]}), encoding="utf-8")
        rep = reconcile(ledger, workers, now)
        _fin_alerts = {a["id"] for a in rep["alerts"]
                       if a["type"] == "finished登记无账"}
        check("finished无账窗内不自消逐条报",
              _fin_alerts == {"fin-ghost", "fin-marker-only",
                              "backfill-nomarker", "fin-bad"}
              and set(rep["workers_finished_unledgered"]) == _fin_alerts)
        check("finished已补账/补登双条件/窗外不误报且计数明标",
              "route-t1" not in _fin_alerts
              and "backfill-x" not in _fin_alerts
              and "fin-old" not in _fin_alerts
              and rep["finished_unledgered_outside_window_count"] == 1
              and rep["finished_backfill_excluded_count"] == 1
              and rep["finished_unledgered_window_hours"] == 24)
        write_workers()
        # ---- 稳定收口19 开路即入账（ensure-worker 幂等/阻塞/不绕闸）
        out = ensure_worker_commitment(
            ledger, "auto-route", "自动路", "工部", "自测自动入账", now)
        auto_item = state_of("AUTO-auto-route")
        check("开路自动入账新建阻塞明标不造在跑",
              out["created"] and out["status"] == "阻塞"
              and auto_item["状态"] == "阻塞"
              and auto_item["开路自动入账"] is True
              and auto_item["登记id"] == "auto-route"
              and auto_item["负责席"] == "工部一席"
              and auto_item["审查席"] == "刑部"
              and "非新增授权" in auto_item["授权来源"]
              and "勿重复派发" in auto_item["阻塞原因"]
              and "勿重复派发" in auto_item["下一动作"]
              and not auto_item["可派"] and not auto_item["曾在跑"]
              and auto_item["负责家族"] == ""
              and abs((parse_time(auto_item["巡检时间"]) - now)
                      .total_seconds() - 24 * 3600) < 2)
        ver_before = read_ledger(ledger)["meta"]["version"]
        out2 = ensure_worker_commitment(
            ledger, "auto-route", "自动路", "工部", "自测自动入账", now)
        check("开路自动入账重复登记幂等不重复建不涨版",
              not out2["created"] and out2["existing"]
              and out2["commitment_id"] == "AUTO-auto-route"
              and read_ledger(ledger)["meta"]["version"] == ver_before
              and sum(1 for i in read_ledger(ledger)["commitments"]
                      if i["id"] == "AUTO-auto-route") == 1)
        out3 = ensure_worker_commitment(
            ledger, "route-t1", "已有路", "工部", "已有承诺", now)
        check("开路自动入账已有绑定承诺不重复建",
              not out3["created"] and out3["commitment_id"] == "T1")
        # ---- 稳定收口20 条件1 同 id 换活 warning / 条件2 并发不涨版
        check("同id同信息重登记无warning不误伤",
              "warning" not in out2 and "warning" not in out3)
        ver_before = read_ledger(ledger)["meta"]["version"]
        out_swap = ensure_worker_commitment(
            ledger, "auto-route", "新活路", "刑部", "完全不同的新活", now)
        auto_item = state_of("AUTO-auto-route")
        check("同id换task/fn重登记warning明标不新建不涨版",
              not out_swap["created"] and out_swap["existing"]
              and "旧快照「工部」vs 本次「刑部」" in out_swap.get(
                  "warning", "")
              and "旧快照「自测自动入账」vs 本次「完全不同的新活」"
              in out_swap["warning"]
              and "换登记id" in out_swap["warning"]
              and "adjudicate" in out_swap["warning"]
              and auto_item["负责席"] == "工部一席"
              and auto_item["审查席"] == "刑部"
              and read_ledger(ledger)["meta"]["version"] == ver_before
              and sum(1 for i in read_ledger(ledger)["commitments"]
                      if i["id"] == "AUTO-auto-route") == 1)
        out_nonauto = ensure_worker_commitment(
            ledger, "route-t1", "别的名", "兵部", "别的活", now)
        check("非自动条目无快照不强比无warning",
              not out_nonauto["created"]
              and out_nonauto["commitment_id"] == "T1"
              and "warning" not in out_nonauto)
        conc_ledger = td / "并发首登记账本.json"
        barrier = threading.Barrier(8)
        conc_results, conc_errors = [], []

        def _conc_ensure():
            try:
                barrier.wait(timeout=10)
                conc_results.append(ensure_worker_commitment(
                    conc_ledger, "conc-route", "并发路", "工部",
                    "并发首登记", now))
            except Exception as e:  # noqa: BLE001 自测收集后断言
                conc_errors.append(repr(e))
        conc_threads = [threading.Thread(target=_conc_ensure)
                        for _ in range(8)]
        for t in conc_threads:
            t.start()
        for t in conc_threads:
            t.join(timeout=30)
        conc_doc = read_ledger(conc_ledger)
        check("并发8路首登记只建一条version只涨1",
              not conc_errors and len(conc_results) == 8
              and sum(1 for r in conc_results if r["created"]) == 1
              and sum(1 for r in conc_results if r["existing"]) == 7
              and len(conc_doc["commitments"]) == 1
              and conc_doc["meta"]["version"] == 1,
              f" errors={conc_errors} version="
              f"{conc_doc['meta'].get('version')}")
        out_seq = ensure_worker_commitment(
            conc_ledger, "conc-route", "并发路", "工部", "并发首登记", now)
        check("并发后顺序重复登记仍不涨版无warning",
              out_seq["existing"] and "warning" not in out_seq
              and read_ledger(conc_ledger)["meta"]["version"] == 1)
        noop_out = mutate_ledger(
            conc_ledger, lambda doc: LedgerNoOp({"noop": True}))
        cas_err = refused(lambda: mutate_ledger(
            conc_ledger, lambda doc: LedgerNoOp({"noop": True}),
            expected_version=999))
        check("mutate no-op不写不涨版且CAS照常拦截",
              noop_out == {"noop": True} and bool(cas_err)
              and "CAS 冲突" in cas_err
              and read_ledger(conc_ledger)["meta"]["version"] == 1)
        out4 = ensure_worker_commitment(
            ledger, "auto-xingbu", "审查路", "刑部", "自测审查入账", now)
        xb = state_of("AUTO-auto-xingbu")
        check("开路自动入账刑部施工审查换门下防自审",
              out4["created"] and xb["负责席"] == "刑部"
              and xb["审查席"] == "门下")
        err = refused(lambda: claim_item(
            ledger, "AUTO-auto-route", "自测领取", now))
        check("开路自动入账阻塞不可领取不重复派发",
              bool(err) and state_of("AUTO-auto-route")["状态"] == "阻塞")
        wstate.clear()
        register("auto-route")
        register("ghost-auto")
        rep = reconcile(ledger, workers, now)
        check("reconcile自动入账不误报登记无账且单独点名不洗错位",
              not any(a["type"] == "登记无账" and a["id"] == "auto-route"
                      for a in rep["alerts"])
              and any(a["type"] == "开路自动入账待prepare"
                      and a["id"] == "AUTO-auto-route"
                      for a in rep["alerts"])
              and any(a["type"] == "登记无账" and a["id"] == "ghost-auto"
                      for a in rep["alerts"])
              and "AUTO-auto-route"
              in rep["auto_ledger_pending_prepare_ids"]
              and rep["auto_ledger_pending_prepare_count"]
              == len(rep["auto_ledger_pending_prepare_ids"]) >= 1
              and not rep["ok"])
        workers.write_text(json.dumps({"workers": [
            _fin("auto-route", 1)]}), encoding="utf-8")
        rep = reconcile(ledger, workers, now)
        check("reconcile自动入账finished待处置不假清零",
              any(a["type"] == "开路自动入账待处置"
                  and a["id"] == "AUTO-auto-route" for a in rep["alerts"])
              and not any(a["type"] == "finished登记无账"
                          and a["id"] == "auto-route"
                          for a in rep["alerts"]))
        wstate.clear()
        write_workers()
        # ---- 条件2 状态错位 + 超巡检全状态
        add_item(ledger, {**base, "id": "T-mismatch",
                          "登记id": "route-mismatch"}, now)
        register("route-mismatch")
        rep = reconcile(ledger, workers, now)
        check("条件2账本待派+登记真在跑报状态错位",
              not rep["ok"] and any(a["type"] == "状态错位"
                                    and a["id"] == "T-mismatch"
                                    for a in rep["alerts"]))
        unregister("route-mismatch")
        update_status(ledger, "T-mismatch", "阻塞", now, reason="自测收尾")
        past = fmt_time(now - timedelta(minutes=5))
        add_item(ledger, {**base, "id": "T-late", "巡检时间": past}, now)
        add_item(ledger, {**base, "id": "T-patrol-blocked", "状态": "阻塞",
                          "巡检时间": past}, now)
        add_item(ledger, {**base, "id": "T-patrol-review",
                          "巡检时间": past,
                          "写锁": ["scripts/review-held.py"]}, now)
        good_run, extra = make_running("T-patrol-review", "route-pr")
        update_status(ledger, "T-patrol-review", "待审", now)
        unregister("route-pr")
        add_item(ledger, {**base, "id": "T-patrol-rework",
                          "巡检时间": past}, now)
        good_run2, extra2 = make_running("T-patrol-rework", "route-pw")
        update_status(ledger, "T-patrol-rework", "待审", now)
        patrol_reject = td / "巡检封驳回执.json"
        patrol_reject.write_text(
            '{"schema":"console-receipt/v1","result":"封驳返工"}',
            encoding="utf-8")
        update_status(ledger, "T-patrol-rework", "封驳返工", now,
                      review_receipt=str(patrol_reject))
        unregister("route-pw")
        rep = reconcile(ledger, workers, now)
        types = {a["type"] for a in rep["alerts"]}
        check("条件2待派/阻塞/待审/封驳超巡检全告警",
              good_run and good_run2 and {"待派超巡检", "阻塞超巡检",
              "待审超巡检", "封驳返工超巡检"} <= types,
              f" types={sorted(types)} {extra}{extra2}")
        # 稳定收口15：暂停条目超巡检不报（不可处置），非暂停负控照报
        add_item(ledger, {**base, "id": "T-patrol-paused", "状态": "阻塞",
                          "巡检时间": past,
                          "范围/保留项": "不动种种只自测"}, now)
        rep = reconcile(ledger, workers, now)
        check("暂停条目超巡检不报且非暂停仍报",
              not any(a["id"] == "T-patrol-paused"
                      and a["type"].endswith("超巡检")
                      for a in rep["alerts"])
              and any(a["id"] == "T-patrol-blocked"
                      and a["type"] == "阻塞超巡检"
                      for a in rep["alerts"]))
        # ---- 包装器拦截 + 条件5 假目录/假名册
        add_item(ledger, {**base, "id": "T-bad"}, now)
        bad = td / "坏任务书.md"
        bad.write_text("# 一句话派活\n去干活。\n", encoding="utf-8")
        rc, out = prepare("T-bad", task=bad)
        it = state_of("T-bad")
        check("坏任务书包装器拦截标阻塞", rc != 0 and it["状态"] == "阻塞"
              and bool(it["阻塞原因"]) and not it["可派"])
        check("不过闸绝不输出可 spawn", "可 spawn" not in out)
        add_item(ledger, {**base, "id": "T-noseat"}, now)
        rc, out = prepare("T-noseat", seats=("no-such-seat",))
        check("注入失败不放行", rc != 0 and "可 spawn" not in out
              and state_of("T-noseat")["状态"] == "阻塞")
        fake_seats = td / "fake-bots"
        _fake_seat(fake_seats, "gongbu-1")
        _fake_seat(fake_seats, "xingbu")
        add_item(ledger, {**base, "id": "T-fake", "优先级": 98}, now)
        rc, out = dispatch_prepare(ledger, "T-fake", good,
                                   ["gongbu-1", "xingbu"], fake_seats, now,
                                   record_dir=td / "receipts")
        check("条件5假席位目录拒绝不双过账本不变",
              rc != 0 and "非白名单" in out and "可 spawn" not in out
              and state_of("T-fake")["状态"] == "待派"
              and not state_of("T-fake")["可派"])
        fake_roster = td / "fake-roster.json"
        fake_roster.write_text('{"agents":[]}', encoding="utf-8")
        rc, out = prepare("T-fake", roster=fake_roster)
        check("条件5假名册拒绝不双过账本不变",
              rc != 0 and "非白名单" in out and "可 spawn" not in out
              and state_of("T-fake")["状态"] == "待派")
        # ---- 条件1 完成须审查回执；证据待补迁待审拒
        add_item(ledger, {**base, "id": "T-dep-done", "优先级": 1}, now)
        good_run, extra = make_running("T-dep-done", "route-dep")
        update_status(ledger, "T-dep-done", "待审", now)
        unregister("route-dep")
        err1 = refused(lambda: update_status(ledger, "T-dep-done", "完成", now))
        err2 = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(td / "不存在的回执.json")))
        check("条件1无审查回执/回执不存在迁完成拒绝",
              good_run and "审查回执" in err1 and "审查回执" in err2
              and state_of("T-dep-done")["状态"] == "待审", extra)
        # ---- 刑部复审条件1：空回执/坏 JSON/缺字段拒绝且账本不变
        empty_receipt = td / "空回执.json"
        empty_receipt.write_text("", encoding="utf-8")
        bad_receipt = td / "坏回执.json"
        bad_receipt.write_text("{不是JSON", encoding="utf-8")
        ledger_before = ledger.read_bytes()
        err_empty = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(empty_receipt)))
        err_bad = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(bad_receipt)))
        check("复审条件1空回执/坏JSON迁完成拒绝账本不变",
              "空" in err_empty and "坏 JSON" in err_bad
              and state_of("T-dep-done")["状态"] == "待审"
              and ledger.read_bytes() == ledger_before,
              f" {err_empty} | {err_bad}")
        nofield = td / "缺字段回执.json"
        nofield.write_text('{"schema":"console-receipt/v1"}', encoding="utf-8")
        wrongschema = td / "错schema回执.json"
        wrongschema.write_text('{"schema":"别的/v9","result":"pass"}',
                               encoding="utf-8")
        err_nofield = refused(lambda: update_status(
            ledger, "T-dep-done", "封驳返工", now,
            review_receipt=str(nofield)))
        err_schema = refused(lambda: update_status(
            ledger, "T-dep-done", "完成", now,
            review_receipt=str(wrongschema)))
        check("复审条件1缺result/错schema回执拒绝账本不变",
              "result" in err_nofield and "schema" in err_schema
              and state_of("T-dep-done")["状态"] == "待审"
              and ledger.read_bytes() == ledger_before,
              f" {err_nofield} | {err_schema}")
        update_status(ledger, "T-dep-done", "完成", now,
                      review_receipt=str(receipt))
        check("条件1带审查回执迁完成通",
              state_of("T-dep-done")["状态"] == "完成"
              and state_of("T-dep-done")["审查回执"] == str(receipt))
        # ---- 焊账本刑部审条件1：迁完成/封驳验结论不只验格式 + 回执绑定
        add_item(ledger, {**base, "id": "T-receipt-verdict", "优先级": 99}, now)
        good_run, extra = make_running("T-receipt-verdict", "route-rv")
        update_status(ledger, "T-receipt-verdict", "待审", now)
        unregister("route-rv")
        reject_receipt = td / "封驳回执.json"
        reject_receipt.write_text(json.dumps(
            {"schema": "console-receipt/v1", "result": "封驳：不通过返工",
             "verdict": "封驳"}, ensure_ascii=False), encoding="utf-8")
        ledger_before = ledger.read_bytes()
        err_reject_done = refused(lambda: update_status(
            ledger, "T-receipt-verdict", "完成", now,
            review_receipt=str(reject_receipt)))
        check("返工条件1封驳回执迁完成拒绝账本不变",
              good_run and "receipt_not_passed" in err_reject_done
              and state_of("T-receipt-verdict")["状态"] == "待审"
              and ledger.read_bytes() == ledger_before, extra)
        err_pass_reject = refused(lambda: update_status(
            ledger, "T-receipt-verdict", "封驳返工", now,
            review_receipt=str(receipt)))
        check("返工条件1通过回执迁封驳拒绝账本不变",
              "未明示封驳" in err_pass_reject
              and state_of("T-receipt-verdict")["状态"] == "待审"
              and ledger.read_bytes() == ledger_before)
        other_receipt = td / "他人回执.json"
        other_receipt.write_text(json.dumps(
            {"schema": "console-receipt/v1", "result": "通过",
             "task_id": "T-别的条目", "seat": "刑部"},
            ensure_ascii=False), encoding="utf-8")
        err_bind = refused(lambda: update_status(
            ledger, "T-receipt-verdict", "完成", now,
            review_receipt=str(other_receipt)))
        check("附带观察回执绑定承诺id不符拒绝账本不变",
              "绑定不符" in err_bind
              and state_of("T-receipt-verdict")["状态"] == "待审"
              and ledger.read_bytes() == ledger_before)
        update_status(ledger, "T-receipt-verdict", "封驳返工", now,
                      review_receipt=str(reject_receipt))
        check("返工条件1真封驳回执迁封驳通+未绑定留痕明标",
              state_of("T-receipt-verdict")["状态"] == "封驳返工"
              and any("未完全绑定" in t.get("detail", "")
                      for t in state_of("T-receipt-verdict")["迁移留痕"]))
        update_status(ledger, "T-evidence", "待派", now)
        good_run, extra = make_running("T-evidence", "route-ev")
        err = refused(lambda: update_status(ledger, "T-evidence", "待审", now))
        update_status(ledger, "T-evidence", "待审", now,
                      evidence=str(td / "evidence.md"))
        unregister("route-ev")
        check("条件6证据待补迁待审拒绝补齐后通",
              good_run and "证据" in err
              and state_of("T-evidence")["状态"] == "待审"
              and state_of("T-evidence")["证据待补"] is False, extra)
        # ---- 补满 + 条件7 写锁变体
        add_item(ledger, {**base, "id": "T-a", "优先级": 1,
                          "依赖": ["T-dep-done"],
                          "写锁": ["scripts/a.py"]}, now)
        add_item(ledger, {**base, "id": "T-b", "优先级": 2,
                          "写锁": ["scripts/a.py"]}, now)
        add_item(ledger, {**base, "id": "T-c", "优先级": 3,
                          "依赖": ["T-a"]}, now)
        add_item(ledger, {**base, "id": "T-d", "优先级": 4,
                          "待批准": True}, now)
        add_item(ledger, {**base, "id": "T-e", "优先级": 5}, now)
        add_item(ledger, {**base, "id": "T-f", "优先级": 6}, now)
        lock_variants = {
            "T-lock-dot": ["./scripts/held.py"],
            "T-lock-abs": [str(REPO / "scripts" / "held.py")],
            "T-lock-parent": ["scripts"],
            "T-lock-case": ["SCRIPTS/HELD.PY"],
            "T-lock-child": ["scripts/held.py/sub.py"],
            "T-lock-review": ["./scripts/review-held.py"],
        }
        for cid, locks in lock_variants.items():
            add_item(ledger, {**base, "id": cid, "优先级": 1,
                              "写锁": locks}, now)
        # 审查容量护栏另有专例；算数例放宽容量参数免待审存量干扰
        # 盲区二口径：gap 只认有账在跑，route-t1 续新鲜心跳对应
        # 账本 T1 在跑=有账1路；ghost-route 无账注销免干扰算数
        register("route-t1")
        unregister("ghost-route")
        plan = refill_plan(ledger, workers, 4, now, review_capacity=10,
                           kill_switch=td / "no.kill", quota_live=quota_live,
                           seat_bindings=seat_bindings)
        rec_ids = [r["id"] for r in plan["recommend"]]
        skipped = {s["id"]: s["reason"] for s in plan["skipped"]}
        check("补满算数对(有账真在跑1/约定4/应补3)",
              plan["running_count"] == 1 and plan["gap"] == 3
              and plan["recommend_count"] == 3, f" rec={rec_ids}")
        check("写锁冲突不并行推荐", "T-a" in rec_ids and "T-b" not in rec_ids
              and "写锁" in skipped.get("T-b", ""))
        check("条件7写锁./绝对/父目录/大小写/子路径/待审占用全拦",
              all(cid not in rec_ids and "写锁" in skipped.get(cid, "")
                  for cid in lock_variants)
              and "待审" in skipped.get("T-lock-review", ""),
              f" skipped={ {k: skipped.get(k) for k in lock_variants} }")
        check("依赖未满足/待批准不推荐",
              "T-c" not in rec_ids and "T-d" not in rec_ids)
        kill = td / "execution-loop.kill"
        kill.write_text("stop\n", encoding="utf-8")
        plan = refill_plan(ledger, workers, 4, now, kill_switch=kill,
                           quota_live=quota_live,
                           seat_bindings=seat_bindings)
        check("kill switch 生效只告警不推荐",
              plan["kill_switch_on"] and plan["recommend_count"] == 0
              and bool(plan["alerts"]))
        plan = refill_plan(ledger, workers, 4, now, daily_spawn_limit=1,
                           kill_switch=td / "no.kill", quota_live=quota_live,
                           seat_bindings=seat_bindings)
        check("单日 spawn 上限超限不推荐",
              plan["spawned_today"] >= 2 and plan["recommend_count"] == 0
              and bool(plan["alerts"]))
        plan = refill_plan(ledger, workers, 4, now, review_capacity=1,
                           kill_switch=td / "no.kill", quota_live=quota_live,
                           seat_bindings=seat_bindings)
        check("审查席容量满不推荐同审查席",
              plan["recommend_count"] == 0
              and any("审查席" in s["reason"] for s in plan["skipped"]))
        # ---- 条件4 kill/单日上限拦 prepare 与迁在跑
        add_item(ledger, {**base, "id": "T-guard", "优先级": 97}, now)
        rc, out = prepare("T-guard")  # kill 文件尚在账本同目录（缺省路径）
        check("条件4kill拦dispatch-prepare",
              rc != 0 and "kill switch" in out and "可 spawn" not in out
              and state_of("T-guard")["状态"] == "待派")
        kill.unlink()
        rc, out = prepare("T-guard")
        register("route-guard")
        kill.write_text("stop\n", encoding="utf-8")
        err = refused(lambda: update_status(
            ledger, "T-guard", "在跑", now, workers_path=workers,
            worker_id="route-guard"))
        kill.unlink()
        update_status(ledger, "T-guard", "在跑", now, workers_path=workers,
                      worker_id="route-guard")
        unregister("route-guard")
        update_status(ledger, "T-guard", "阻塞", now, reason="自测收尾")
        check("条件4kill拦迁在跑解除后通",
              rc == 0 and "kill switch" in err
              and state_of("T-guard")["状态"] == "阻塞")
        add_item(ledger, {**base, "id": "T-daily", "优先级": 97}, now)
        add_item(ledger, {**base, "id": "T-daily2", "优先级": 97}, now)
        rc, out = prepare("T-daily2")
        register("route-daily")
        day = now.astimezone(_tz()).date().isoformat()

        def set_daily(n):
            def apply(doc):
                doc["meta"].setdefault("daily_spawn", {})[day] = n
            mutate_ledger(ledger, apply)
        set_daily(DAILY_SPAWN_HARD_CAP)
        rc2, out2 = prepare("T-daily")
        err = refused(lambda: update_status(
            ledger, "T-daily2", "在跑", now, workers_path=workers,
            worker_id="route-daily"))
        check("条件4单日上限满拦prepare与迁在跑",
              rc == 0 and rc2 != 0 and "单日" in out2
              and "可 spawn" not in out2 and "单日" in err
              and state_of("T-daily2")["状态"] == "待派")
        set_daily(0)
        update_status(ledger, "T-daily2", "在跑", now, workers_path=workers,
                      worker_id="route-daily")
        unregister("route-daily")
        update_status(ledger, "T-daily2", "阻塞", now, reason="自测收尾")
        # ---- 条件4 心跳封顶 + --now 演练明标
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), \
                contextlib.redirect_stderr(buf):
            rc_hb = main(["--ledger", str(ledger), "--workers", str(workers),
                          "reconcile", "--heartbeat-minutes", "99999"])
        err = refused(lambda: reconcile(ledger, workers, now,
                                        ttl_sec=99999 * 60))
        check("条件4heartbeat-minutes超10拒绝不洗白",
              rc_hb == 2 and "只许" in buf.getvalue() and bool(err))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["--ledger", str(ledger), "--workers", str(workers),
                  "--now", fmt_time(now), "reconcile"])
        drill_text = buf.getvalue()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["--ledger", str(ledger), "--workers", str(workers),
                  "--now", fmt_time(now), "refill-plan", "--target", "4",
                  "--json"])
        try:
            drill_json = json.loads(buf.getvalue())
        except Exception:
            drill_json = {}
        check("条件4--now演练明标(人读+JSON)",
              "演练时刻" in drill_text
              and drill_json.get("演练时刻") == fmt_time(now))
        # ---- 条件8 claim/复检/并发/超时
        add_item(ledger, {**base, "id": "T-claim", "优先级": 97}, now)

        def set_claim(cid, token):
            def apply(doc):
                find_item(doc, cid)["准备中"] = {
                    "token": token, "pid": 0, "at": fmt_time(now)}
            mutate_ledger(ledger, apply)
        set_claim("T-claim", "other-token")
        rc, out = prepare("T-claim")
        check("条件8同id准备中claim拒绝不双清单",
              rc != 0 and "claim" in out and "可 spawn" not in out
              and state_of("T-claim")["状态"] == "待派")
        set_claim("T-claim", "test-token")

        def set_pending(cid):
            def apply(doc):
                find_item(doc, cid)["待批准"] = True
            mutate_ledger(ledger, apply)
        set_pending("T-claim")
        applied, res = _finalize_prepare(
            ledger, "T-claim", "test-token", "待派", now, True,
            task_path=good, seats=["gongbu-1", "xingbu"],
            fingerprint=file_sha256(good))
        it = state_of("T-claim")
        check("条件8收尾复检状态已变拒绝覆盖",
              not applied and it["状态"] == "待派" and it["待批准"]
              and not it["可派"] and it["准备中"] == "")
        add_item(ledger, {**base, "id": "T-concurrent", "优先级": 97}, now)
        results = []
        threads = [threading.Thread(
            target=lambda: results.append(prepare("T-concurrent")))
            for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        check("条件8并发同id只一清单",
              sum(1 for _rc, o in results if "可 spawn" in o) == 1,
              f" rcs={[r for r, _o in results]}")
        add_item(ledger, {**base, "id": "T-timeout", "优先级": 97}, now)
        rc, out = prepare("T-timeout", timeout_sec=0.01)
        it = state_of("T-timeout")
        check("条件8子进程超时标阻塞写明",
              rc != 0 and it["状态"] == "阻塞" and "超时" in it["阻塞原因"]
              and "可 spawn" not in out)
        # ---- 家族/额度预检（第二阶段收口）
        pq_item = {**base, "id": "T-pq"}
        check("预检不同席不同家族额度真读放行",
              family_quota_precheck(pq_item, quota_live, now)[0])
        check("预检同席阻塞", not family_quota_precheck(
            {**pq_item, "审查席": "工部"}, quota_live, now)[0])
        check("预检同家族阻塞", not family_quota_precheck(
            {**pq_item, "审查家族": "glm"}, quota_live, now)[0])
        check("预检家族缺失阻塞不猜", not family_quota_precheck(
            {**pq_item, "负责家族": "", "审查家族": ""}, quota_live, now)[0])
        check("预检额度未知(ok≠true)阻塞不编数", not family_quota_precheck(
            {**pq_item, "审查通道": "kimi"}, quota_live, now)[0])
        check("预检Codex通道阻塞", not family_quota_precheck(
            {**pq_item, "负责通道": "codex"}, quota_live, now)[0])
        check("预检quota文件缺失阻塞", not family_quota_precheck(
            pq_item, td / "no-quota.json", now)[0])
        stale_q = td / "quota-stale.json"
        stale_q.write_text(json.dumps({
            "fetched_at": fmt_time(now - timedelta(hours=30)),
            "stale": False, "providers": [
                {"provider": "glm", "ok": True,
                 "raw": {"data": {"limits": [{"remaining": 9}]}}},
                {"provider": "minimax", "ok": True,
                 "lanes": [{"remain_week_pct": 9}]}]}), encoding="utf-8")
        check("预检额度读数过期阻塞", not family_quota_precheck(
            pq_item, stale_q, now)[0])
        add_item(ledger, {**base, "id": "T-pq-block", "优先级": 98,
                          "负责家族": "", "审查家族": ""}, now)
        rc, out = prepare("T-pq-block")
        check("预检阻塞拦dispatch-prepare明标",
              rc != 0 and "家族/额度预检阻塞" in out and "可 spawn" not in out
              and state_of("T-pq-block")["状态"] == "待派")
        plan = refill_plan(ledger, workers, 99, now, review_capacity=99,
                           daily_spawn_limit=99,
                           kill_switch=td / "no.kill", quota_live=quota_live,
                           seat_bindings=seat_bindings)
        # ---- 席位绑定真相源预检（2026-12-19 工部接线，临时夹具）----
        sb_ok, sb_reasons, sb_detail = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=seat_bindings)
        check("绑定真相源一致放行且未核实明标",
              sb_ok and sb_detail["seat_bindings"]["seats"]["负责席"]["slug"]
              == "gongbu-2" and len(sb_detail["seat_bindings"]["unverified"]) == 2,
              f" reasons={sb_reasons}")
        sb_missing = td / "seat-bindings-missing.json"
        write_bindings(sb_missing, {
            "schema": "seat-bindings/v1", "generatedAt": fmt_time(now),
            "seats": [{"slug": "gongbu-2", "role": "工部", "family": "GLM",
                       "channel": "glm", "claimedProvider": "glm",
                       "verificationStatus": "未核实",
                       "bindingVerified": False}]})
        sb_ok2, sb_reasons2, _ = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=sb_missing)
        check("绑定缺失被拦（审查席不在真相源）",
              not sb_ok2 and any("绑定缺失" in r for r in sb_reasons2),
              f" reasons={sb_reasons2}")
        sb_ok3, sb_reasons3, _ = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=td / "no-bindings.json")
        check("绑定真相源文件缺失被拦",
              not sb_ok3 and any("绑定缺失" in r for r in sb_reasons3),
              f" reasons={sb_reasons3}")
        sb_ok4, sb_reasons4, _ = family_quota_precheck(
            {**pq_item, "审查席": "门下"}, quota_live, now,
            seat_bindings=seat_bindings)
        check("家族冲突被拦（真相源负责审查同家族）",
              not sb_ok4 and any("家族冲突" in r for r in sb_reasons4),
              f" reasons={sb_reasons4}")
        sb_ok5, sb_reasons5, _ = family_quota_precheck(
            {**pq_item, "负责席": "工部一席"}, quota_live, now,
            seat_bindings=seat_bindings)
        check("绑定不一致被拦（入账通道≠真相源）",
              not sb_ok5 and any("绑定不一致" in r for r in sb_reasons5),
              f" reasons={sb_reasons5}")
        # ---- 刑部审返工负例：手改真相源三探针 + 生成器出 bug 两例 ----
        def sb_variant(name, mutate, resign=False):
            doc_ = json.loads(seat_bindings.read_text(encoding="utf-8"))
            mutate({x["slug"]: x for x in doc_["seats"]}, doc_)
            return write_bindings(td / name, doc_, resign=resign)

        # 探针E：只改刑部 family=GLM、通道仍 minimax（指纹不重算）
        sb_e = sb_variant("sb-e.json",
                          lambda by, d: by["xingbu"].update(family="GLM"))
        ok_e, rs_e, _ = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=sb_e)
        check("手改family字段被拦（指纹不符+家族字段不一致）",
              not ok_e and any("指纹不符" in r for r in rs_e)
              and any("家族字段不一致" in r for r in rs_e),
              f" reasons={rs_e}")
        # 探针F：两席手改已核实（verifiedAt 空/bindingVerified false）
        def _fake_verified(by, d):
            for slug in ("gongbu-2", "xingbu"):
                by[slug].update(verificationStatus="已核实",
                                bindingVerified=False, verifiedAt=None)
        sb_f = sb_variant("sb-f.json", _fake_verified)
        ok_f, rs_f, dt_f = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=sb_f)
        check("手改伪造已核实被拦且明标不升级",
              not ok_f and any("指纹不符" in r for r in rs_f)
              and len(dt_f["seat_bindings"]["unverified"]) == 2
              and all(v["verificationStatus"] == "未核实" for v in
                      dt_f["seat_bindings"]["seats"].values())
              and len(dt_f["seat_bindings"]["inconsistent"]) == 2,
              f" reasons={rs_f}")
        # 探针G：手改真相源刑部改绑 GLM + 入账同步配合（指纹失效）
        sb_g = sb_variant("sb-g.json", lambda by, d: by["xingbu"].update(
            family="GLM", channel="glm", claimedProvider="glm"))
        ok_g, rs_g, _ = family_quota_precheck(
            {**pq_item, "负责席": "工部一席", "负责家族": "MiniMax",
             "负责通道": "minimax", "审查家族": "GLM", "审查通道": "glm"},
            quota_live, now, seat_bindings=sb_g)
        check("手改改绑+入账配合被拦（指纹不符）",
              not ok_g and any("指纹不符" in r for r in rs_g),
              f" reasons={rs_g}")
        # 删指纹不能绕过
        sb_nofp = sb_variant("sb-nofp.json",
                             lambda by, d: d.pop("fingerprint", None))
        ok_n, rs_n, _ = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=sb_nofp)
        check("真相源指纹缺失被拦",
              not ok_n and any("指纹缺失" in r for r in rs_n),
              f" reasons={rs_n}")
        # 生成器出 bug（指纹重算正确）：状态伪造只明标不出现假已核实
        sb_f2 = sb_variant("sb-f2.json", _fake_verified, resign=True)
        ok_f2, rs_f2, dt_f2 = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=sb_f2)
        check("指纹正确但状态伪造明标未核实不升级",
              ok_f2 and len(dt_f2["seat_bindings"]["unverified"]) == 2
              and all(v["verificationStatus"] == "未核实" for v in
                      dt_f2["seat_bindings"]["seats"].values()),
              f" reasons={rs_f2}")
        # 生成器出 bug（指纹重算正确）：family 矛盾仍拦
        sb_e2 = sb_variant("sb-e2.json",
                           lambda by, d: by["xingbu"].update(family="GLM"),
                           resign=True)
        ok_e2, rs_e2, _ = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=sb_e2)
        check("指纹正确但family矛盾被拦",
              not ok_e2 and any("家族字段不一致" in r for r in rs_e2)
              and not any("指纹" in r for r in rs_e2),
              f" reasons={rs_e2}")
        # 三字段自洽的已核实正常认（不一刀切拦）
        def _real_verified(by, d):
            by["xingbu"].update(verificationStatus="已核实",
                                bindingVerified=True,
                                verifiedAt=now.date().isoformat())
        sb_v = sb_variant("sb-v.json", _real_verified, resign=True)
        ok_v, rs_v, dt_v = family_quota_precheck(
            pq_item, quota_live, now, seat_bindings=sb_v)
        check("三字段自洽已核实认账未核实只剩一席",
              ok_v and dt_v["seat_bindings"]["seats"]["审查席"]
              ["verificationStatus"] == "已核实"
              and len(dt_v["seat_bindings"]["unverified"]) == 1,
              f" reasons={rs_v}")
        add_item(ledger, {**base, "id": "T-sb-block", "优先级": 98}, now)
        rc, out = prepare("T-sb-block", seat_bindings=sb_missing)
        check("绑定缺失拦dispatch-prepare明标账本不变",
              rc != 0 and "绑定缺失" in out and "可 spawn" not in out
              and state_of("T-sb-block")["状态"] == "待派")
        check("预检阻塞refill不推荐明标原因",
              "T-pq-block" not in [r["id"] for r in plan["recommend"]]
              and any(s["id"] == "T-pq-block"
                      and "家族/额度预检阻塞" in s["reason"]
                      for s in plan["skipped"]))
        # ---- 焊账本：CAS/独占领取/未知/暂停/审过晋升
        (td / "evidence.md").write_text("证据", encoding="utf-8")
        v0 = read_ledger(ledger)["meta"]["version"]
        add_item(ledger, {**base, "id": "WELD-TEST-self", "优先级": 99}, now)
        check("焊账本CAS版本递增+指纹存在",
              read_ledger(ledger)["meta"]["version"] == v0 + 1
              and len(read_ledger(ledger)["meta"]["fingerprint"]) == 64)
        err = refused(lambda: claim_item(ledger, "WELD-TEST-self", "路A", now,
                                         expected_version=v0))
        check("焊账本CAS冲突拒绝覆盖", "CAS 冲突" in err)
        c1 = claim_item(ledger, "WELD-TEST-self", "路A", now, lease_seconds=60)
        err = refused(lambda: claim_item(ledger, "WELD-TEST-self", "路B", now))
        check("独占领取重复触发不双派", "不双派" in err)
        err = refused(lambda: heartbeat_claim(ledger, "WELD-TEST-self", "错token", now))
        hb = heartbeat_claim(ledger, "WELD-TEST-self", c1["claim_token"], now)
        check("领取凭据校验+心跳续租", "凭据不符" in err and bool(hb["expires_at"]))
        later = now + timedelta(seconds=61)
        c2 = claim_item(ledger, "WELD-TEST-self", "路B", later, lease_seconds=60)
        err = refused(lambda: heartbeat_claim(ledger, "WELD-TEST-self",
                                              c1["claim_token"], later))
        check("领取过期回收+旧token失效", c2["reclaimed_expired"] and "凭据不符" in err)
        release_claim(ledger, "WELD-TEST-self", c2["claim_token"], later)
        update_status(ledger, "WELD-TEST-self", "未知", later,
                      reason="发送结果未知自测")
        err1 = refused(lambda: claim_item(ledger, "WELD-TEST-self", "路C", later))
        err2 = refused(lambda: update_status(ledger, "WELD-TEST-self", "待派", later))
        rc_u, out_u = prepare("WELD-TEST-self")
        check("未知不重派claim/update/prepare全拦",
              "未知不重派" in err1 and "未知不重派" in err2 and rc_u != 0)
        adjudicate(ledger, "WELD-TEST-self", "待派", later,
                   reason="对账确认未发出", evidence=str(td / "evidence.md"))
        check("未知经裁定才迁移+留痕",
              state_of("WELD-TEST-self")["状态"] == "待派"
              and any("adjudicate" in t["action"]
                      for t in state_of("WELD-TEST-self")["迁移留痕"]))
        add_item(ledger, {**base, "id": "WELD-TEST-paused", "优先级": 99,
                          "目标": "種 種 暂停探针"}, now)
        err = refused(lambda: claim_item(ledger, "WELD-TEST-paused", "路A", now))
        check("暂停项目繁体空格变体不领取", "暂停项目不领取" in err)
        # ---- 补位批B：Rust claim-check 单判定（须真二进制）
        add_item(ledger, {**base, "id": "WELD-TEST-rust", "优先级": 99}, now)
        cr = claim_item(ledger, "WELD-TEST-rust", "路A", now, lease_seconds=60)
        check("Rust单判定正常领取rustCheck=ok/engine=rust/非降级",
              cr.get("rustCheck") == "ok" and cr.get("engine") == "rust"
              and cr.get("degraded") is False)
        before = ledger.read_bytes()
        err = refused(lambda: claim_item(ledger, "WELD-TEST-rust", "路B", now))
        check("Rust拒绝重复领取账本不变",
              "Rust claim-check 拒绝" in err and "不双派" in err
              and ledger.read_bytes() == before, f" {err}")
        before = ledger.read_bytes()
        err = refused(lambda: claim_item(ledger, "WELD-TEST-paused", "路A", now))
        check("Rust拒绝暂停变体账本不变",
              "Rust claim-check 拒绝" in err and "暂停项目不领取" in err
              and ledger.read_bytes() == before, f" {err}")
        add_item(ledger, {**base, "id": "WELD-TEST-rust-unknown",
                          "优先级": 99}, now)
        update_status(ledger, "WELD-TEST-rust-unknown", "未知", now,
                      reason="Rust未知拒绝自测")
        before = ledger.read_bytes()
        err = refused(lambda: claim_item(
            ledger, "WELD-TEST-rust-unknown", "路A", now))
        check("Rust拒绝未知账本不变",
              "Rust claim-check 拒绝" in err and "未知不重派" in err
              and ledger.read_bytes() == before, f" {err}")
        add_item(ledger, {**base, "id": "WELD-TEST-rust-missing",
                          "优先级": 99}, now)
        saved_env = {k: os.environ.get(k) for k in
                     ("CONSOLE_CORE_BIN", "CLAIM_RUST_CHECK")}
        try:
            os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
            os.environ.pop("CLAIM_RUST_CHECK", None)
            before = ledger.read_bytes()
            err = refused(lambda: claim_item(
                ledger, "WELD-TEST-rust-missing", "路A", now))
            check("Rust二进制缺失fail-closed账本不变明标回滚",
                  "fail-closed" in err and "CLAIM_RUST_CHECK=0" in err
                  and ledger.read_bytes() == before, f" {err}")
            os.environ["CLAIM_RUST_CHECK"] = "0"
            before = ledger.read_bytes()
            err = refused(lambda: claim_item(
                ledger, "WELD-TEST-paused", "路A", now))
            check("CLAIM_RUST_CHECK=0回滚拒绝明标降级账本不变",
                  "暂停项目不领取" in err and "降级运行非等价" in err
                  and ledger.read_bytes() == before, f" {err}")
            cd = claim_item(ledger, "WELD-TEST-rust-missing", "路A", now,
                            lease_seconds=60)
            check("CLAIM_RUST_CHECK=0回滚纯Python明标disabled/degraded",
                  cd.get("rustCheck") == "disabled"
                  and cd.get("engine") == "python"
                  and cd.get("degraded") is True
                  and "降级运行非等价" in cd.get("note", ""))
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        err = refused(lambda: adjudicate(
            ledger, "WELD-TEST-self", "完成", later, reason="无回执探针",
            evidence=str(td / "evidence.md")))
        check("审过才算完成无回执裁定拒绝", "审查回执" in err
              and state_of("WELD-TEST-self")["状态"] == "待派")
        pass_receipt = td / "pass-receipt.json"
        pass_receipt.write_text(json.dumps(
            {"schema": "console-receipt/v1", "result": "pass: 通过"},
            ensure_ascii=False), encoding="utf-8")
        adjudicate(ledger, "WELD-TEST-self", "完成", later,
                   reason="证据+独审通过", evidence=str(td / "evidence.md"),
                   review_receipt=str(pass_receipt))
        check("有审查通过回执才晋升完成",
              state_of("WELD-TEST-self")["状态"] == "完成")
        # ---- transition-check 单判定对照+生产探针（补位续批B）
        # 同输入同输出全矩阵：入口2×起态8(含乱态)×止态8(含乱态)×回执结论9
        # (含条件1五串未通过/没通过/不予通过/尚未通过/有条件通过)
        # ×字段2(普通/暂停变体)=2304 例，Python 纯判定机器码 vs Rust 逐例比。
        tc_cases = 0
        tc_mismatch = []
        for tc_mode in ("update-status", "adjudicate"):
            for tc_from in STATUSES + ["乱态"]:
                for tc_to in STATUSES + ["乱态"]:
                    for tc_verdict in (None, "通过", "封驳: 不通过", "有条件",
                                       "未通过", "没通过", "不予通过",
                                       "尚未通过", "有条件通过"):
                        for tc_fields in ([["目标", "普通目标"]],
                                          [["目标", "種 種 暂停探针"]]):
                            tc_cases += 1
                            py = _transition_reject_reason(
                                tc_mode, tc_from, tc_to, tc_fields, tc_verdict)
                            py_code = py[0] if py else "ok"
                            rust, rust_reject = _rust_transition_check(
                                tc_mode, tc_from, tc_to, tc_fields, tc_verdict)
                            rust_code = rust_reject[0] \
                                if rust == "rejected" else rust
                            if py_code != rust_code:
                                tc_mismatch.append(
                                    (tc_mode, tc_from, tc_to, tc_verdict,
                                     tc_fields, py_code, rust_code))
        check(f"transition单判定对照全矩阵{tc_cases}例零不一致",
              tc_cases == 2304 and not tc_mismatch,
              f" mismatch={tc_mismatch[:5]}")
        # 暂停变体额外字段形（键名/标识/全角）对照同拒 paused。
        tc_paused_ok = True
        for tc_fields in ([["種種项目", "x"]], [["project", "Zhong-Zhong"]],
                          [["目标", "second chance 续作"]],
                          [["目标", "ｓｅｃｏｎｄｃｈａｎｃｅ"]]):
            for tc_mode, tc_from, tc_to in (
                    ("update-status", "待派", "阻塞"),
                    ("adjudicate", "未知", "待派")):
                py = _transition_reject_reason(
                    tc_mode, tc_from, tc_to, tc_fields, None)
                rust, rust_reject = _rust_transition_check(
                    tc_mode, tc_from, tc_to, tc_fields, None)
                if not (py and py[0] == "paused" and rust == "rejected"
                        and rust_reject[0] == "paused"):
                    tc_paused_ok = False
        check("transition暂停变体键名/标识/全角对照同拒", tc_paused_ok)
        # 生产路径：非法迁移 Rust 拒绝账本不变。
        before = ledger.read_bytes()
        err = refused(lambda: update_status(
            ledger, "WELD-TEST-rust", "完成", now,
            review_receipt=str(pass_receipt)))
        check("Rust拒绝非法迁移账本不变",
              "Rust transition-check 拒绝" in err
              and "illegal_transition" in err
              and ledger.read_bytes() == before, f" {err}")
        # 生产路径：暂停全拦+关闭出口（条件2 方案ii）：update 全拦、
        # adjudicate 迁待派拦、迁阻塞无通过回执拒，账本不变。
        before = ledger.read_bytes()
        err1 = refused(lambda: update_status(
            ledger, "WELD-TEST-paused", "阻塞", now, reason="暂停探针"))
        err2 = refused(lambda: adjudicate(
            ledger, "WELD-TEST-paused", "待派", now, reason="暂停探针",
            evidence=str(td / "evidence.md")))
        err3 = refused(lambda: adjudicate(
            ledger, "WELD-TEST-paused", "阻塞", now, reason="暂停探针",
            evidence=str(td / "evidence.md")))
        check("暂停项目update全拦/adjudicate非出口拦/出口无回执拒账本不变",
              "paused" in err1 and "paused" in err2
              and "receipt_not_passed" in err3
              and ledger.read_bytes() == before,
              f" {err1} | {err2} | {err3}")
        # 条件1 原回执校验：否定/条件结论不得迁完成，未封驳不得迁封驳。
        def verdict_receipt(name, verdict):
            rp = td / name
            rp.write_text(json.dumps(
                {"schema": "console-receipt/v1", "result": verdict},
                ensure_ascii=False), encoding="utf-8")
            return str(rp)
        tc_receipt_ok = True
        for v in ("未通过", "没通过", "不予通过", "尚未通过", "有条件通过",
                  "有条件", "封驳", "不通过", "conditional pass",
                  "not passed", "password", "暂缓通过", "暫緩通過",
                  "暂缓", "延期通过", "待定", "待复审", "deferred",
                  "pending pass", "on hold"):
            if not _receipt_passes(verdict_receipt("v-receipt.json", v)):
                tc_receipt_ok = False
        for v in ("通过", "无条件通过", "pass", "PASS", "ＰＡＳＳ"):
            if _receipt_passes(verdict_receipt("v-receipt.json", v)):
                tc_receipt_ok = False
        for v in ("未封驳", "尚未封驳", "有条件通过", "通过",
                  "not rejected", "暂缓通过", "暂缓", "延期", "待定",
                  "deferred", "pending"):
            if not _receipt_rejects(verdict_receipt("v-receipt.json", v)):
                tc_receipt_ok = False
        for v in ("封驳", "不通过", "未通过", "reject", "fail"):
            if _receipt_rejects(verdict_receipt("v-receipt.json", v)):
                tc_receipt_ok = False
        check("条件1原回执校验否定/条件/未封驳变体同口径", tc_receipt_ok)
        # 条件1 定向对照：变体结论迁完成/封驳双侧同码。
        tc_verdict_ok = True
        for v in ("未通过", "有条件通过", "不通过", "封驳", "通过",
                  "无条件通过", "未封驳", "conditional pass",
                  "not passed", "not rejected", "ＰＡＳＳ", "password",
                  "暂缓通过", "暂缓", "延期通过", "待定", "deferred"):
            for tc_to in ("完成", "封驳返工"):
                py = _transition_reject_reason(
                    "update-status", "待审", tc_to,
                    [["目标", "普通目标"]], v)
                py_code = py[0] if py else "ok"
                rust, rust_reject = _rust_transition_check(
                    "update-status", "待审", tc_to,
                    [["目标", "普通目标"]], v)
                rust_code = rust_reject[0] if rust == "rejected" else rust
                if py_code != rust_code:
                    tc_verdict_ok = False
        check("条件1回执变体对照同码(完成/封驳)", tc_verdict_ok)
        # 条件2 五入口同拦暂停变体（全角/繁体/空格）：claim/prepare/
        # refill/update/adjudicate 非出口全拦，is_paused 单一实现。
        add_item(ledger, {**base, "id": "WELD-TEST-paused-fw",
                          "优先级": 99,
                          "目标": "ｓｅｃｏｎｄｃｈａｎｃｅ 续作"}, now)
        fw_item = state_of("WELD-TEST-paused-fw")
        err_claim = refused(lambda: claim_item(
            ledger, "WELD-TEST-paused-fw", "路A", now))
        rc_fw, out_fw = prepare("WELD-TEST-paused-fw")
        plan_fw = refill_plan(ledger, workers, 50, now,
                              review_capacity=10,
                              kill_switch=td / "no.kill",
                              quota_live=quota_live,
                              seat_bindings=seat_bindings)
        fw_skipped = {x["id"]: x["reason"] for x in plan_fw["skipped"]}
        err_update = refused(lambda: update_status(
            ledger, "WELD-TEST-paused-fw", "阻塞", now, reason="全角探针"))
        err_adj = refused(lambda: adjudicate(
            ledger, "WELD-TEST-paused-fw", "待派", now, reason="全角探针",
            evidence=str(td / "evidence.md")))
        check("条件2全角暂停五入口同拦(claim/prepare/refill/update/adjudicate)",
              is_paused(fw_item)
              and is_paused({"目标": "種 種 探针"})
              and is_paused({"目标": "second chance"})
              and "暂停" in err_claim and rc_fw != 0 and "暂停" in out_fw
              and "WELD-TEST-paused-fw" not in
              [r["id"] for r in plan_fw["recommend"]]
              and "暂停" in fw_skipped.get("WELD-TEST-paused-fw", "")
              and "paused" in err_update and "paused" in err_adj,
              f" {err_claim} | {out_fw[-120:]} | {err_update} | {err_adj}")
        # 条件2 关闭出口真走：全角暂停条目 adjudicate 迁阻塞须
        # 理由+证据+通过回执，有条件通过回执拒、通过回执放行留痕。
        cond_receipt = verdict_receipt("cond-receipt.json", "有条件通过")
        before = ledger.read_bytes()
        err_cond = refused(lambda: adjudicate(
            ledger, "WELD-TEST-paused-fw", "阻塞", now,
            reason="历史暂停条目关闭", evidence=str(td / "evidence.md"),
            review_receipt=cond_receipt))
        adjudicate(ledger, "WELD-TEST-paused-fw", "阻塞", now,
                   reason="历史暂停条目关闭",
                   evidence=str(td / "evidence.md"),
                   review_receipt=str(pass_receipt))
        fw_after = state_of("WELD-TEST-paused-fw")
        check("条件2暂停关闭出口迁阻塞(有条件拒/通过放行+留痕)",
              "receipt_not_passed" in err_cond
              and fw_after["状态"] == "阻塞"
              and any("暂停关闭出口" in t["detail"]
                      for t in fw_after["迁移留痕"]))
        # 出口迁完成同口径：暂停条目有条件通过拒、通过放行关闭。
        add_item(ledger, {**base, "id": "WELD-TEST-paused-done",
                          "优先级": 99, "目标": "种种历史条目"}, now)
        err_cond2 = refused(lambda: adjudicate(
            ledger, "WELD-TEST-paused-done", "完成", now,
            reason="历史关闭", evidence=str(td / "evidence.md"),
            review_receipt=cond_receipt))
        adjudicate(ledger, "WELD-TEST-paused-done", "完成", now,
                   reason="历史关闭", evidence=str(td / "evidence.md"),
                   review_receipt=str(pass_receipt))
        check("条件2暂停关闭出口迁完成(有条件拒/通过放行)",
              bool(err_cond2)
              and state_of("WELD-TEST-paused-done")["状态"] == "完成")
        # 生产路径：终态不可迁（update 与 adjudicate 都拦）。
        before = ledger.read_bytes()
        err1 = refused(lambda: update_status(
            ledger, "WELD-TEST-self", "待派", now))
        err2 = refused(lambda: adjudicate(
            ledger, "WELD-TEST-self", "待派", now, reason="终态探针",
            evidence=str(td / "evidence.md")))
        check("终态update/adjudicate不可迁账本不变",
              "terminal" in err1 and "terminal" in err2
              and ledger.read_bytes() == before, f" {err1} | {err2}")
        # 二进制缺失 fail-closed + TRANSITION_RUST_CHECK=0 回滚明标。
        saved_env = {k: os.environ.get(k) for k in
                     ("CONSOLE_CORE_BIN", "TRANSITION_RUST_CHECK")}
        try:
            os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
            os.environ.pop("TRANSITION_RUST_CHECK", None)
            before = ledger.read_bytes()
            err = refused(lambda: update_status(
                ledger, "WELD-TEST-rust", "阻塞", now, reason="缺失探针"))
            check("transition二进制缺失fail-closed账本不变明标回滚",
                  "fail-closed" in err and "TRANSITION_RUST_CHECK=0" in err
                  and ledger.read_bytes() == before, f" {err}")
            os.environ["TRANSITION_RUST_CHECK"] = "0"
            rolled = update_status(ledger, "WELD-TEST-rust", "阻塞", now,
                                   reason="回滚探针")
            check("TRANSITION_RUST_CHECK=0回滚纯Python明标disabled降级",
                  rolled.get("rustCheck") == "disabled"
                  and rolled.get("engine") == "python"
                  and rolled.get("degraded") is True
                  and any("disabled" in tr["detail"]
                          for tr in state_of("WELD-TEST-rust")["迁移留痕"]))
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        back = update_status(ledger, "WELD-TEST-rust", "待派", now)
        check("transition单判定正常迁移rustCheck=ok/engine=rust",
              back.get("rustCheck") == "ok"
              and back.get("engine") == "rust"
              and back.get("degraded") is False
              and state_of("WELD-TEST-rust")["状态"] == "待派")
        # ---- prepare/refill Rust 单判定生产探针+对照小矩阵（补位续批B）
        add_item(ledger, {**base, "id": "T-dual", "优先级": 96}, now)
        rc, out = prepare("T-dual")
        check("prepare单判定正常放行明标rust单判定",
              rc == 0 and "prepare判定=rust单判定" in out
              and "可 spawn" in out, f" rc={rc} out尾={out[-200:]}")
        rc, out = prepare("T-dual")
        check("prepare单判定幂等明标不双清单",
              rc == 0 and "幂等" in out and "rust单判定" in out
              and "可 spawn" not in out)
        add_item(ledger, {**base, "id": "T-dual-badstatus",
                          "优先级": 96}, now)

        def _set_status(cid, status):
            def apply(doc):
                find_item(doc, cid)["状态"] = status
            mutate_ledger(ledger, apply)
        _set_status("T-dual-badstatus", "乱态")
        before = ledger.read_bytes()
        rc, out = prepare("T-dual-badstatus")
        check("prepare非法状态单判定拒绝账本不变",
              rc != 0 and "状态=乱态" in out and "可 spawn" not in out
              and ledger.read_bytes() == before, f" {out[-200:]}")
        _set_status("T-dual-badstatus", "阻塞")
        plan_dual = refill_plan(ledger, workers, 99, now,
                                review_capacity=99, daily_spawn_limit=99,
                                kill_switch=td / "no.kill",
                                quota_live=quota_live,
                                seat_bindings=seat_bindings)
        check("refill单判定正常计划rustCheck=ok/engine=rust",
              plan_dual.get("rustCheck") == "ok"
              and "refill判定=rust单判定" in plan_dual["note"]
              and plan_dual.get("engine") == "rust"
              and plan_dual.get("degraded") is False)
        saved_env = {k: os.environ.get(k) for k in
                     ("CONSOLE_CORE_BIN", "PREPARE_RUST_CHECK",
                      "REFILL_RUST_CHECK")}
        try:
            os.environ["CONSOLE_CORE_BIN"] = "/nonexistent/console-core"
            os.environ.pop("PREPARE_RUST_CHECK", None)
            os.environ.pop("REFILL_RUST_CHECK", None)
            add_item(ledger, {**base, "id": "T-dual-missing",
                              "优先级": 96}, now)
            before = ledger.read_bytes()
            rc, out = prepare("T-dual-missing")
            check("prepare二进制缺失fail-closed账本不变明标回滚",
                  rc != 0 and "fail-closed" in out
                  and "PREPARE_RUST_CHECK=0" in out
                  and "可 spawn" not in out
                  and ledger.read_bytes() == before, f" {out[-200:]}")
            plan_missing = refill_plan(
                ledger, workers, 99, now, review_capacity=99,
                daily_spawn_limit=99, kill_switch=td / "no.kill",
                quota_live=quota_live, seat_bindings=seat_bindings)
            check("refill二进制缺失fail-closed不推荐明标",
                  plan_missing.get("rustCheck") == "fail_closed"
                  and plan_missing.get("degraded") is True
                  and plan_missing["recommend"] == []
                  and any("fail-closed" in a
                          for a in plan_missing["alerts"]))
            os.environ.pop("CONSOLE_CORE_BIN", None)
            os.environ["PREPARE_RUST_CHECK"] = "0"
            os.environ["REFILL_RUST_CHECK"] = "0"
            rc, out = prepare("T-dual-missing")
            plan_off = refill_plan(
                ledger, workers, 99, now, review_capacity=99,
                daily_spawn_limit=99, kill_switch=td / "no.kill",
                quota_live=quota_live, seat_bindings=seat_bindings)
            check("PREPARE/REFILL_RUST_CHECK=0回滚纯Python明标disabled降级",
                  rc == 0 and "prepare判定=disabled" in out
                  and "降级非等价" in out
                  and plan_off.get("rustCheck") == "disabled"
                  and plan_off.get("engine") == "python"
                  and plan_off.get("degraded") is True
                  and "降级非等价" in plan_off["note"])
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        # 对照小矩阵（全量矩阵见推进-A-矩阵测试.py）：prepare 状态×
        # 领取×guard×阶段、precheck 通道×额度、refill 合成场景，
        # Python 纯判定机器码 vs Rust 逐例比。
        dual_mismatch = []
        dual_cases = 0
        shared_facts = _shared_precheck_facts(quota_live, seat_bindings,
                                              now)
        for d_status in STATUSES + ["乱态"]:
            for d_claim in ("none", "active-mismatch", "expired"):
                for d_guard in ("ok", "kill", "full"):
                    for d_phase in ("pre", "claim"):
                        d_item = {**base, "id": "T-matrix",
                                  "状态": d_status}
                        if d_claim != "none":
                            d_item["领取"] = {
                                "holder": "路A", "token_hash": "h",
                                "expires_at": fmt_time(
                                    now + timedelta(seconds=600)
                                    if d_claim == "active-mismatch"
                                    else now - timedelta(seconds=1))}
                        d_doc = {"meta": {"daily_spawn": {
                            now.date().isoformat():
                            50 if d_guard == "full" else 0}},
                            "commitments": [d_item]}
                        kill_path = td / "matrix.kill"
                        if d_guard == "kill":
                            kill_path.write_text("x", encoding="utf-8")
                        elif kill_path.exists():
                            kill_path.unlink()
                        d_facts = _prepare_facts(
                            d_phase, d_item, d_doc, ledger, good,
                            ["gongbu-1", "xingbu"], now,
                            kill_switch=kill_path, shared=shared_facts)
                        py_outcome, py_code, py_coded = \
                            _prepare_decide(d_facts)
                        _rc, rust_outcome, rust_code, rust_pq = \
                            _rust_prepare_check(d_facts)
                        dual_cases += 1
                        if (py_outcome, py_code,
                                [c for c, _m in py_coded]) != \
                                (rust_outcome, rust_code, rust_pq):
                            dual_mismatch.append(
                                (d_status, d_claim, d_guard, d_phase,
                                 py_code, rust_code))
        if (td / "matrix.kill").exists():
            (td / "matrix.kill").unlink()
        for d_channel in ("glm", "codex", "kimi", ""):
            for d_quota in (quota_live, td / "no-quota.json", stale_q):
                d_item = {**base, "id": "T-matrix", "负责通道": d_channel}
                d_shared = _shared_precheck_facts(d_quota, seat_bindings,
                                                  now)
                d_facts = _prepare_facts(
                    "pre", d_item, {"meta": {"daily_spawn": {}}},
                    ledger, good, ["gongbu-1", "xingbu"], now,
                    shared=d_shared)
                py_outcome, py_code, py_coded = _prepare_decide(d_facts)
                _rc, rust_outcome, rust_code, rust_pq = \
                    _rust_prepare_check(d_facts)
                dual_cases += 1
                if (py_outcome, py_code, [c for c, _m in py_coded]) != \
                        (rust_outcome, rust_code, rust_pq):
                    dual_mismatch.append((d_channel, str(d_quota),
                                          py_code, rust_code))
        refill_cases = 0
        for d_target, d_kill, d_cap in (
                (0, False, 3), (2, False, 3), (9, False, 1),
                (9, True, 3), (9, False, 0)):
            d_doc = {"meta": {"daily_spawn": {}}, "commitments": [
                {**base, "id": "M-run", "状态": "在跑",
                 "写锁": ["scripts/a.py"]},
                {**base, "id": "M-1", "状态": "待派", "优先级": 1},
                {**base, "id": "M-2", "状态": "待派", "优先级": 2,
                 "写锁": ["scripts"]},
                {**base, "id": "M-3", "状态": "封驳返工", "优先级": 3,
                 "依赖": ["M-1"]},
                {**base, "id": "M-4", "状态": "待派", "优先级": 4,
                 "待批准": True},
                {**base, "id": "M-5", "状态": "待审", "优先级": 5},
            ]}
            d_facts = _refill_facts(
                d_doc, 1, d_target, now, review_capacity=d_cap,
                daily_spawn_limit=50, kill_on=d_kill,
                shared=shared_facts)
            py_plan = _refill_decide(d_facts)
            _rc, rust_plan = _rust_refill_check(d_facts)
            refill_cases += 1
            if (py_plan["gap"], py_plan["want"], py_plan["recommend"],
                    [(s["id"], s["code"]) for s in py_plan["skipped"]]) != \
                    (rust_plan["gap"], rust_plan["want"],
                     rust_plan["recommend"],
                     [(s["id"], s["code"]) for s in rust_plan["skipped"]]):
                dual_mismatch.append((d_target, d_kill, d_cap,
                                      py_plan, rust_plan))
        check(f"prepare/refill单判定对照小矩阵{dual_cases}+{refill_cases}例零不一致",
              not dual_mismatch, f" mismatch={dual_mismatch[:3]}")
        # ---- 焊账本刑部审条件2：删/缺指纹不绕过 + adopt-legacy 显式采纳
        legacy_dir = td / "legacy"
        legacy_dir.mkdir()
        legacy = legacy_dir / "commitments.json"
        legacy.write_text(json.dumps(
            {"schema": "console-commitments/v1",
             "meta": {"daily_spawn": {}},
             "commitments": [{"id": "OLD-1", "状态": "待派",
                              "目标": "旧账本条目"}]},
            ensure_ascii=False), encoding="utf-8")
        legacy_before = legacy.read_bytes()
        try:
            read_ledger(legacy)
            check("返工条件2非空账本缺指纹拒绝+备份留证", False)
        except LedgerCorrupt as e:
            check("返工条件2非空账本缺指纹拒绝+备份留证",
                  "缺 meta.fingerprint" in str(e)
                  and "adopt-legacy" in str(e)
                  and legacy.read_bytes() == legacy_before
                  and len(list(legacy_dir.glob(
                      "commitments.json.corrupt-*"))) >= 1)
        err = refused(lambda: adopt_legacy_ledger(legacy, now, reason=""))
        adopted = adopt_legacy_ledger(legacy, now,
                                      reason="自测显式采纳旧账本")
        audit_text = (legacy_dir / "commitments-audit.jsonl").read_text(
            encoding="utf-8")
        check("返工条件2adopt-legacy显式采纳焊指纹+审计留痕",
              "须 --reason" in err and adopted["adopted"]
              and len(read_ledger(legacy)["meta"]["fingerprint"]) == 64
              and read_ledger(legacy)["meta"]["adopted_legacy"]["reason"]
              == "自测显式采纳旧账本"
              and "adopt-legacy" in audit_text
              and "自测显式采纳旧账本" in audit_text)
        err = refused(lambda: adopt_legacy_ledger(
            legacy, now, reason="重复采纳探针"))
        check("返工条件2已焊账本adopt拒绝不洗白", "无需采纳" in err)
        raw = json.loads(legacy.read_text(encoding="utf-8"))
        raw["commitments"][0]["状态"] = "完成"
        del raw["meta"]["fingerprint"]
        legacy.write_text(json.dumps(raw, ensure_ascii=False),
                          encoding="utf-8")
        legacy_before = legacy.read_bytes()
        try:
            claim_item(legacy, "OLD-1", "路A", now)
            check("返工条件2删指纹手改探针claim拒绝不重焊", False)
        except LedgerCorrupt as e:
            check("返工条件2删指纹手改探针claim拒绝不重焊",
                  "缺 meta.fingerprint" in str(e)
                  and legacy.read_bytes() == legacy_before)
        empty_legacy = legacy_dir / "empty.json"
        empty_legacy.write_text(json.dumps(
            {"schema": "console-commitments/v1", "meta": {},
             "commitments": []}), encoding="utf-8")
        check("返工条件2空旧账本缺指纹放行不误拦",
              read_ledger(empty_legacy)["commitments"] == [])
        # ---- 稳定收口13 update-fields 原地更新（刑部条件4）
        add_item(ledger, {**base, "id": "UF-1", "优先级": 99}, now)
        update_status(ledger, "UF-1", "阻塞", now, reason="初始阻塞")
        uf_patrol = fmt_time(now + timedelta(hours=5))
        uf_out = update_fields(
            ledger, "UF-1", now, reason="阻塞条件变化",
            next_action="等额度重置后重跑 prepare", patrol=uf_patrol,
            block_reason="周额度耗尽")
        uf_item = state_of("UF-1")
        check("收口13阻塞条目原地改next/patrol/block-reason成功+留痕+changed",
              uf_item["状态"] == "阻塞"
              and uf_item["下一动作"] == "等额度重置后重跑 prepare"
              and uf_item["巡检时间"] == uf_patrol
              and uf_item["阻塞原因"] == "周额度耗尽"
              and uf_out["changed"]["下一动作"]
              == ["派发", "等额度重置后重跑 prepare"]
              and set(uf_out["changed"]) == {"下一动作", "巡检时间",
                                             "阻塞原因"}
              and uf_item["迁移留痕"][-1]["action"] == "update-fields"
              and "理由：阻塞条件变化" in uf_item["迁移留痕"][-1]["detail"]
              and "阻塞原因：'初始阻塞'→'周额度耗尽'"
              in uf_item["迁移留痕"][-1]["detail"]
              and uf_item["更新时间"] == fmt_time(now))
        uf_before = ledger.read_bytes()
        err_noreason = refused(lambda: update_fields(
            ledger, "UF-1", now, reason="  ", next_action="新动作"))
        err_nofield = refused(lambda: update_fields(
            ledger, "UF-1", now, reason="探针"))
        err_nochange = refused(lambda: update_fields(
            ledger, "UF-1", now, reason="探针",
            next_action="等额度重置后重跑 prepare"))
        check("收口13无reason/无字段/无实际变化拒绝账本不变",
              "须 --reason" in err_noreason and "至少给一个字段" in err_nofield
              and "无实际变化" in err_nochange
              and ledger.read_bytes() == uf_before)
        err_done = refused(lambda: update_fields(
            ledger, "T-dep-done", now, reason="探针", next_action="新动作"))
        err_unknown = refused(lambda: update_fields(
            ledger, "WELD-TEST-rust-unknown", now, reason="探针",
            next_action="新动作"))
        check("收口13完成/未知条目原地更新拒绝",
              state_of("T-dep-done")["状态"] == "完成" and "终态" in err_done
              and state_of("WELD-TEST-rust-unknown")["状态"] == "未知"
              and "只许 adjudicate" in err_unknown)
        uf_before = ledger.read_bytes()
        err_paused = refused(lambda: update_fields(
            ledger, "WELD-TEST-paused", now, reason="探针",
            next_action="新动作"))
        err_introduce = refused(lambda: update_fields(
            ledger, "UF-1", now, reason="探针",
            next_action="等种种恢复再派"))
        check("收口13暂停条目拒绝+改next引入暂停词拒绝账本不变",
              is_paused(state_of("WELD-TEST-paused"))
              and "暂停条目" in err_paused
              and "更新后将属暂停项目" in err_introduce
              and ledger.read_bytes() == uf_before
              and not is_paused(state_of("UF-1")))
        add_item(ledger, {**base, "id": "UF-8", "优先级": 99}, now)
        uf_rc, uf_prep_out = prepare("UF-8")
        uf_prepared = state_of("UF-8")["可派"] is True
        err_rev_nofam = refused(lambda: update_fields(
            ledger, "UF-8", now, reason="换审查席", reviewer="礼部"))
        err_rev_noch = refused(lambda: update_fields(
            ledger, "UF-8", now, reason="换审查席", reviewer="礼部",
            reviewer_family="Kimi"))
        uf_out = update_fields(
            ledger, "UF-8", now, reason="换审查席", reviewer="礼部",
            reviewer_family="Kimi", reviewer_channel="kimi")
        uf_item = state_of("UF-8")
        check("收口13改审查席缺家族/通道拒绝齐全成功且清可派绑定",
              uf_rc == 0 and uf_prepared
              and "同批给 --reviewer-family" in err_rev_nofam
              and "同批给 --reviewer-family" in err_rev_noch
              and uf_item["审查席"] == "礼部"
              and uf_item["审查家族"] == "Kimi"
              and uf_item["审查通道"] == "kimi"
              and uf_item["可派"] is False and uf_item["准备时刻"] == ""
              and uf_item["任务书指纹"] == "" and uf_item["准备席位"] == []
              and "须重跑 dispatch-prepare"
              in uf_item["迁移留痕"][-1]["detail"], f" prep={uf_prep_out[-200:]}")
        add_item(ledger, {**base, "id": "UF-9", "优先级": 99}, now)
        uf_run, uf_extra = make_running("UF-9", "route-uf9")
        update_fields(ledger, "UF-9", now, reason="在跑换审查席",
                      reviewer="礼部", reviewer_family="Kimi",
                      reviewer_channel="kimi")
        err_owner_running = refused(lambda: update_fields(
            ledger, "UF-9", now, reason="探针", owner="兵部",
            owner_family="DeepSeek", owner_channel="deepseek"))
        update_status(ledger, "UF-9", "阻塞", now, reason="自测暂置")
        unregister("route-uf9")
        err_owner_ran = refused(lambda: update_fields(
            ledger, "UF-9", now, reason="探针", owner="兵部",
            owner_family="DeepSeek", owner_channel="deepseek"))
        check("收口13在跑可改审查席但在跑/曾在跑改负责席拒绝",
              uf_run and state_of("UF-9")["审查席"] == "礼部"
              and "仅状态待派/阻塞可改" in err_owner_running
              and state_of("UF-9")["曾在跑"] is True
              and "曾在跑" in err_owner_ran
              and state_of("UF-9")["负责席"] == "工部", uf_extra)
        err_rev_review = refused(lambda: update_fields(
            ledger, "T-evidence", now, reason="探针", reviewer="礼部",
            reviewer_family="Kimi", reviewer_channel="kimi"))
        update_fields(ledger, "T-evidence", now, reason="待审更新巡检动作",
                      next_action="等审查回执")
        check("收口13待审改审查席拒绝但可原地改下一动作",
              state_of("T-evidence")["状态"] == "待审"
              and "仅状态待派/阻塞/在跑/封驳返工可改" in err_rev_review
              and state_of("T-evidence")["下一动作"] == "等审查回执")
        add_item(ledger, {**base, "id": "UF-11", "优先级": 99}, now)
        uf_before = ledger.read_bytes()
        err_block = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", block_reason="没阻塞"))
        err_patrol = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", patrol="明天"))
        err_empty = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", next_action="  "))
        err_samefam1 = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", reviewer_family="GLM"))
        err_samefam2 = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", owner_family="MiniMax"))
        err_codex1 = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", reviewer_channel="codex"))
        err_codex2 = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", owner_channel="codex-cli"))
        err_sameseat = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="探针", reviewer="工部",
            reviewer_family="Kimi", reviewer_channel="kimi"))
        check("收口13非阻塞改阻塞原因/坏巡检/空字段/同家族/codex/同席拒绝账本不变",
              "仅状态=阻塞时可改" in err_block
              and "巡检时间不可解析" in err_patrol
              and "须非空字符串" in err_empty
              and "同家族" in err_samefam1 and "同家族" in err_samefam2
              and "禁走 Codex" in err_codex1 and "禁走 Codex" in err_codex2
              and "不同席" in err_sameseat
              and ledger.read_bytes() == uf_before)
        err_owner_nofam = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="换负责席", owner="兵部"))
        err_owner_noch = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="换负责席", owner="兵部",
            owner_family="DeepSeek"))
        uf_claim = claim_item(ledger, "UF-11", "路UF", now, lease_seconds=60)
        err_owner_claim = refused(lambda: update_fields(
            ledger, "UF-11", now, reason="换负责席", owner="兵部",
            owner_family="DeepSeek", owner_channel="deepseek"))
        release_claim(ledger, "UF-11", uf_claim["claim_token"], now)
        update_fields(ledger, "UF-11", now, reason="换负责席", owner="兵部",
                      owner_family="DeepSeek", owner_channel="deepseek")
        check("收口13改负责席缺家族/通道/活跃claim拒绝齐全成功",
              "同批给 --owner-family" in err_owner_nofam
              and "同批给 --owner-family" in err_owner_noch
              and "活跃独占领取" in err_owner_claim
              and state_of("UF-11")["负责席"] == "兵部"
              and state_of("UF-11")["负责家族"] == "DeepSeek"
              and state_of("UF-11")["负责通道"] == "deepseek"
              and state_of("UF-11")["可派"] is False)
        add_item(ledger, {**base, "id": "UF-12", "优先级": 99,
                          "审查家族": ""}, now)
        err_emptyfam = refused(lambda: update_fields(
            ledger, "UF-12", now, reason="探针", owner_family="DeepSeek"))
        update_fields(ledger, "UF-12", now, reason="只改下一动作",
                      next_action="家族待补齐")
        check("收口13家族一边为空拒绝改席类但可改下一动作",
              "有一边为空" in err_emptyfam
              and state_of("UF-12")["下一动作"] == "家族待补齐"
              and state_of("UF-12")["负责家族"] == "GLM")
        uf_meta = read_ledger(ledger)["meta"]
        uf_before = ledger.read_bytes()
        err_cas_v = refused(lambda: update_fields(
            ledger, "UF-1", now, reason="CAS探针", next_action="CAS动作",
            expected_version=uf_meta["version"] + 999))
        err_cas_fp = refused(lambda: update_fields(
            ledger, "UF-1", now, reason="CAS探针", next_action="CAS动作",
            expected_fingerprint="0" * 64))
        uf_cas_ok = ledger.read_bytes() == uf_before
        update_fields(ledger, "UF-1", now, reason="CAS探针",
                      next_action="CAS动作",
                      expected_version=uf_meta["version"],
                      expected_fingerprint=uf_meta["fingerprint"])
        check("收口13CAS版本/指纹不符拒绝账本不变相符成功",
              "CAS 冲突" in err_cas_v and "CAS 冲突" in err_cas_fp
              and uf_cas_ok and state_of("UF-1")["下一动作"] == "CAS动作")
        # ---- 稳定收口13返工（刑部封驳）：变体强规范化 + 长reason双查
        add_item(ledger, {**base, "id": "UF-13", "优先级": 99}, now)
        uf_before = ledger.read_bytes()
        uf_ver = read_ledger(ledger)["meta"]["version"]
        uf_codex_errs = [refused(lambda ch=ch: update_fields(
            ledger, "UF-13", now, reason="探针", owner_channel=ch))
            for ch in ("Ｃｏｄｅｘ", "openai-codex", "ＣＯＤＥＸ-ＣＬＩ",
                       "codex_cli", "c o d e x", "Codex.Cli")]
        uf_codex_errs += [refused(lambda ch=ch: update_fields(
            ledger, "UF-13", now, reason="探针", reviewer_channel=ch))
            for ch in ("ＣＯＤＥＸ", "openai_codex", "my-codex-2")]
        uf_codex_errs.append(refused(lambda: update_fields(
            ledger, "UF-13", now, reason="探针", owner_family="Ｃｏｄｅｘ")))
        check("收口13返工codex通道全角/子串变体双向拒绝账本不变",
              all("禁走 Codex" in e for e in uf_codex_errs)
              and ledger.read_bytes() == uf_before
              and read_ledger(ledger)["meta"]["version"] == uf_ver)
        uf_fam_errs = [refused(lambda f=f: update_fields(
            ledger, "UF-13", now, reason="探针", reviewer_family=f))
            for f in ("ｇｌｍ", "智谱", "zai", "ＺＡＩ", "glm-5.3",
                      "GLM连接", "智谱GLM")]
        uf_fam_errs += [refused(lambda f=f: update_fields(
            ledger, "UF-13", now, reason="探针", owner_family=f))
            for f in ("ＭｉｎｉＭａｘ", "mini-max", "MiniMax家族",
                      "minimax_m4")]
        check("收口13返工同家族全角/别名变体拒绝账本不变",
              all("同家族" in e for e in uf_fam_errs)
              and ledger.read_bytes() == uf_before
              and read_ledger(ledger)["meta"]["version"] == uf_ver)
        uf_seat_errs = [refused(lambda s=s: update_fields(
            ledger, "UF-13", now, reason="探针", reviewer=s,
            reviewer_family="Kimi", reviewer_channel="kimi"))
            for s in ("gongbu-1", "工部一席", "ＧＯＮＧＢＵ－１",
                      "gongbu_2", "审美把关", " 工部 ")]
        uf_seat_errs += [refused(lambda s=s: update_fields(
            ledger, "UF-13", now, reason="探针", owner=s,
            owner_family="DeepSeek", owner_channel="deepseek"))
            for s in ("xingbu", "Ｘｉｎｇｂｕ", "Kimi")]
        check("收口13返工同席别名/全角变体拒绝账本不变",
              all("不同席" in e for e in uf_seat_errs)
              and ledger.read_bytes() == uf_before
              and read_ledger(ledger)["meta"]["version"] == uf_ver)
        add_item(ledger, {**base, "id": "UF-14", "优先级": 99}, now)
        update_fields(ledger, "UF-14", now, reason="负责家族换反重力系",
                      owner_family="antigravity")
        uf_before = ledger.read_bytes()
        uf_ver = read_ledger(ledger)["meta"]["version"]
        uf_agy_errs = [refused(lambda f=f: update_fields(
            ledger, "UF-14", now, reason="探针", reviewer_family=f))
            for f in ("反重力", "gemini", "Ｇｅｍｉｎｉ", "agy",
                      "Google Gemini（反重力）")]
        uf_agy_unchanged = ledger.read_bytes() == uf_before \
            and read_ledger(ledger)["meta"]["version"] == uf_ver
        add_item(ledger, {**base, "id": "UF-15", "优先级": 99}, now)
        update_fields(ledger, "UF-15", now, reason="审查家族换Kimi系",
                      reviewer_family="kimi")
        uf_before15 = ledger.read_bytes()
        uf_ver15 = read_ledger(ledger)["meta"]["version"]
        uf_kimi_errs = [refused(lambda f=f: update_fields(
            ledger, "UF-15", now, reason="探针", owner_family=f))
            for f in ("Moonshot", "月之暗面", "kimi-code", "ＫＩＭＩ")]
        check("收口13返工反重力/gemini与kimi别名同家族拒绝账本不变",
              all("同家族" in e for e in uf_agy_errs + uf_kimi_errs)
              and uf_agy_unchanged
              and state_of("UF-14")["负责家族"] == "antigravity"
              and state_of("UF-14")["审查家族"] == "MiniMax"
              and ledger.read_bytes() == uf_before15
              and read_ledger(ledger)["meta"]["version"] == uf_ver15)
        uf_before = ledger.read_bytes()
        uf_ver = read_ledger(ledger)["meta"]["version"]
        err_long_paused = refused(lambda: update_fields(
            ledger, "UF-13", now, reason="理" * 600 + "种种",
            next_action="长理由探针"))
        err_long_paused2 = refused(lambda: update_fields(
            ledger, "UF-13", now, reason="由" * 600 + "second-chance",
            next_action="长理由探针"))
        uf_long_ok = ledger.read_bytes() == uf_before
        update_fields(ledger, "UF-13", now, reason="理" * 600,
                      next_action="长理由合法更新")
        check("收口13返工长reason尾部暂停词拒绝账本不变合法长reason放行",
              "更新后将属暂停项目" in err_long_paused
              and "更新后将属暂停项目" in err_long_paused2
              and uf_long_ok
              and state_of("UF-13")["下一动作"] == "长理由合法更新"
              and len(state_of("UF-13")["迁移留痕"][-1]["detail"]) == 500)
        # ---- 稳定收口13返工2（刑部复审封驳）：繁体/不可见符/清言
        add_item(ledger, {**base, "id": "UF-16", "优先级": 99}, now)
        uf_before = ledger.read_bytes()
        uf_ver = read_ledger(ledger)["meta"]["version"]
        uf_trad_fam_errs = [refused(lambda f=f: update_fields(
            ledger, "UF-16", now, reason="探针", reviewer_family=f))
            for f in ("智譜", "智譜清言", "清言", "智譜連接", "清言家族",
                      "智\u2063譜", "清\u0301言", "智谱\u2064清言")]
        check("收口13返工2繁体家族智譜/智譜清言与清言别名同家族拒绝账本不变",
              all("同家族" in e for e in uf_trad_fam_errs)
              and ledger.read_bytes() == uf_before
              and read_ledger(ledger)["meta"]["version"] == uf_ver)
        uf_invis_errs = [refused(lambda ch=ch: update_fields(
            ledger, "UF-16", now, reason="探针", owner_channel=ch))
            for ch in ("co\u2063dex", "co\u0301dex", "códex",
                       "co\u2064dex", "co\u061cdex", "co\u200edex",
                       "co\u034fdex", "co\u0300dex", "co\x00dex",
                       "co\u3164dex", "co\u20dddex", "Ｃｏｄｅｘ連接")]
        uf_invis_errs += [refused(lambda ch=ch: update_fields(
            ledger, "UF-16", now, reason="探针", reviewer_channel=ch))
            for ch in ("cod\u2063ex", "code\u0301x", "co\u180edex")]
        uf_invis_errs.append(refused(lambda: update_fields(
            ledger, "UF-16", now, reason="探针",
            reviewer="工\u0301部", reviewer_family="Kimi",
            reviewer_channel="kimi")))
        uf_invis_errs.append(refused(lambda: update_fields(
            ledger, "UF-16", now, reason="探针",
            reviewer="工\u2063部", reviewer_family="Kimi",
            reviewer_channel="kimi")))
        check("收口13返工2不可见符U+2063与组合符U+0301拼codex及同席拒绝账本不变",
              all("禁走 Codex" in e for e in uf_invis_errs[:-2])
              and all("不同席" in e for e in uf_invis_errs[-2:])
              and ledger.read_bytes() == uf_before
              and read_ledger(ledger)["meta"]["version"] == uf_ver)
        uf_trad_seat_errs, uf_trad_unchanged = [], True
        for uf_owner, uf_rev_trad in (
                ("中书一席", "中書"), ("中书一席", "中書一席"),
                ("门下", "門下"), ("礼部", "禮部"), ("户部", "戶部"),
                ("尚书", "尚書"), ("工部", "審美把關")):
            if state_of("UF-16")["负责席"] != uf_owner:
                update_fields(ledger, "UF-16", now, reason="换负责席探针",
                              owner=uf_owner, owner_family="GLM",
                              owner_channel="glm")
            uf_b = ledger.read_bytes()
            uf_v = read_ledger(ledger)["meta"]["version"]
            uf_trad_seat_errs.append(refused(lambda s=uf_rev_trad:
                update_fields(ledger, "UF-16", now, reason="探针",
                              reviewer=s, reviewer_family="Kimi",
                              reviewer_channel="kimi")))
            uf_trad_unchanged = uf_trad_unchanged \
                and ledger.read_bytes() == uf_b \
                and read_ledger(ledger)["meta"]["version"] == uf_v
        check("收口13返工2繁体同席中書門下禮部戶部尚書審美把關拒绝账本不变",
              all("不同席" in e for e in uf_trad_seat_errs)
              and uf_trad_unchanged)
        add_item(ledger, {**base, "id": "UF-17", "优先级": 99}, now)
        update_fields(ledger, "UF-17", now, reason="合法繁体审查席",
                      reviewer="禮部", reviewer_family="Kimi",
                      reviewer_channel="kimi")
        add_item(ledger, {**base, "id": "UF-18", "优先级": 99}, now)
        update_fields(ledger, "UF-18", now, reason="合法一席",
                      owner="工部一席", owner_family="GLM",
                      owner_channel="glm")
        update_fields(ledger, "UF-18", now, reason="合法二席审查",
                      reviewer="工部二席", reviewer_family="MiniMax",
                      reviewer_channel="minimax")
        check("收口13返工2合法不误拦繁体禮部审查席与工部一席对二席放行原值落账",
              state_of("UF-17")["审查席"] == "禮部"
              and state_of("UF-17")["审查家族"] == "Kimi"
              and state_of("UF-18")["负责席"] == "工部一席"
              and state_of("UF-18")["审查席"] == "工部二席")
        # ---- 稳定收口13返工3（刑部再复审封驳）：席位后缀/异体字
        uf_suf_errs, uf_suf_unchanged = [], True
        for uf_i, (uf_owner, uf_rev) in enumerate((
                ("礼部", "礼部一席"), ("户部", "戶部一席"),
                ("礼部", "禮部一席"), ("门下", "門下一席"),
                ("尚书", "尚書一席"), ("刑部", "刑部一席"),
                ("吏部", "吏部一席"), ("工部", "審美把關席"),
                ("兵部一席", "反重力席"), ("中书一席", "星辰席"),
                ("工部二席", "Sonnet席"), ("太子", "太子席"),
                ("门下", "Opus席"), ("工部", "工部席"),
                ("刑部", "刑部席"), ("礼部", "禮部席"),
                ("户部", "戶部席"), ("中书一席", "中书席"),
                ("工部一席", "审美把关席"), ("工部二席", "工部二席席"))):
            uf_id = f"UF-S{uf_i}"
            add_item(ledger, {**base, "id": uf_id, "优先级": 99,
                              "负责席": uf_owner}, now)
            uf_b = ledger.read_bytes()
            uf_v = read_ledger(ledger)["meta"]["version"]
            uf_suf_errs.append(refused(lambda i=uf_id, s=uf_rev:
                update_fields(ledger, i, now, reason="探针",
                              reviewer=s, reviewer_family="Kimi",
                              reviewer_channel="kimi")))
            uf_suf_unchanged = uf_suf_unchanged \
                and ledger.read_bytes() == uf_b \
                and read_ledger(ledger)["meta"]["version"] == uf_v
        check("收口13返工3席位后缀一席/席同席礼部门下尚书刑吏审美反重力星辰拒绝账本不变",
              all("不同席" in e for e in uf_suf_errs)
              and uf_suf_unchanged)
        uf_var_errs, uf_var_unchanged = [], True
        for uf_i, (uf_owner, uf_rev) in enumerate((
                ("户部", "戸部"), ("工部", "審美把関"),
                ("门下", "闁下"), ("尚书", "尙書"),
                ("工部", "審美把闗"), ("礼部", "礼部一蓆"),
                ("户部", "戸部一席"), ("门下", "闁下一席"))):
            uf_id = f"UF-V{uf_i}"
            add_item(ledger, {**base, "id": uf_id, "优先级": 99,
                              "负责席": uf_owner}, now)
            uf_b = ledger.read_bytes()
            uf_v = read_ledger(ledger)["meta"]["version"]
            uf_var_errs.append(refused(lambda i=uf_id, s=uf_rev:
                update_fields(ledger, i, now, reason="探针",
                              reviewer=s, reviewer_family="Kimi",
                              reviewer_channel="kimi")))
            uf_var_unchanged = uf_var_unchanged \
                and ledger.read_bytes() == uf_b \
                and read_ledger(ledger)["meta"]["version"] == uf_v
        uf_b = ledger.read_bytes()
        uf_v = read_ledger(ledger)["meta"]["version"]
        uf_var_fam_errs = [refused(lambda: update_fields(
            ledger, "UF-V0", now, reason="探针", reviewer_family="淸言"))]
        uf_var_unchanged = uf_var_unchanged \
            and ledger.read_bytes() == uf_b \
            and read_ledger(ledger)["meta"]["version"] == uf_v
        add_item(ledger, {**base, "id": "UF-V8", "优先级": 99,
                          "负责家族": "kimi"}, now)
        uf_b = ledger.read_bytes()
        uf_v = read_ledger(ledger)["meta"]["version"]
        uf_var_fam_errs.append(refused(lambda: update_fields(
            ledger, "UF-V8", now, reason="探针",
            reviewer_family="月之闇面")))
        uf_var_unchanged = uf_var_unchanged \
            and ledger.read_bytes() == uf_b \
            and read_ledger(ledger)["meta"]["version"] == uf_v
        check("收口13返工3异体字戸関闁尙蓆同席与淸言月之闇面同家族拒绝账本不变",
              all("不同席" in e for e in uf_var_errs)
              and all("同家族" in e for e in uf_var_fam_errs)
              and uf_var_unchanged)
        add_item(ledger, {**base, "id": "UF-19", "优先级": 99}, now)
        update_fields(ledger, "UF-19", now, reason="合法后缀形审查席",
                      reviewer="礼部一席", reviewer_family="Kimi",
                      reviewer_channel="kimi")
        add_item(ledger, {**base, "id": "UF-20", "优先级": 99,
                          "负责席": "中书一席"}, now)
        update_fields(ledger, "UF-20", now, reason="合法二席后缀审查",
                      reviewer="大地席", reviewer_family="MiniMax",
                      reviewer_channel="minimax")
        add_item(ledger, {**base, "id": "UF-21", "优先级": 99,
                          "负责席": "吏部"}, now)
        update_fields(ledger, "UF-21", now, reason="合法礼部审查吏部",
                      reviewer="礼部一席", reviewer_family="Kimi",
                      reviewer_channel="kimi")
        check("收口13返工3合法不误拦礼部一席审查工部与大地席审查中书一席原值落账",
              state_of("UF-19")["负责席"] == "工部"
              and state_of("UF-19")["审查席"] == "礼部一席"
              and state_of("UF-20")["负责席"] == "中书一席"
              and state_of("UF-20")["审查席"] == "大地席"
              and state_of("UF-21")["负责席"] == "吏部"
              and state_of("UF-21")["审查席"] == "礼部一席")
        # ---- 指南落地4 监督入账本（批次同一记录/心跳/接替/收口/指纹）
        add_item(ledger, {**base, "id": "B-m1", "登记id": "route-b1"}, now)
        add_item(ledger, {**base, "id": "B-m2", "登记id": "route-b2"}, now)
        add_item(ledger, {**base, "id": "B-paused", "目标": "种种暂停项"}, now)
        _bb = ledger.read_bytes()
        _errs = [
            refused(lambda: batch_register(
                ledger, "BATCH-X", ["B-m1"], "route-b1",
                fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
            refused(lambda: batch_register(
                ledger, "BATCH-X", ["B-m1"], "刑部",
                fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
            refused(lambda: batch_register(
                ledger, "BATCH-X", ["B-absent"], "sup-1",
                fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
            refused(lambda: batch_register(
                ledger, "BATCH-X", ["B-paused"], "sup-1",
                fmt_time(now + timedelta(minutes=30)), "sup-2", "升级尚书", now)),
            refused(lambda: batch_register(
                ledger, "BATCH-X", ["B-m1"], "sup-1",
                fmt_time(now + timedelta(minutes=30)), "sup-1", "升级尚书", now)),
        ]
        check("落地4批次登记兼任/成员不存在/暂停/接替同人拒绝账本不变",
              all(_errs) and "兼任" in _errs[0] and "兼任" in _errs[1]
              and "不在账本" in _errs[2] and "暂停" in _errs[3]
              and ledger.read_bytes() == _bb
              and find_batch(read_ledger(ledger), "BATCH-X") is None,
              f" errs={_errs}")
        _batch = batch_register(
            ledger, "BATCH-1", ["B-m1", "B-m2"], "sup-1",
            fmt_time(now + timedelta(minutes=30)), "sup-2",
            "心跳过期10分钟升级尚书接替", now)
        check("落地4批次登记入账本同一记录字段齐",
              _batch["状态"] == "进行中" and _batch["监督真id"] == "sup-1"
              and _batch["成员承诺ids"] == ["B-m1", "B-m2"]
              and _batch["首次检查期限"] and _batch["失联接替人"] == "sup-2"
              and _batch["升级条件"] and _batch["登记时刻"]
              and _batch["心跳时间戳"] == "" and _batch["逐路核验记录"] == []
              and len(_batch["处置记录"]) == 1
              and find_batch(read_ledger(ledger), "BATCH-1") is not None)
        _err = refused(lambda: batch_register(
            ledger, "BATCH-1", ["B-m1"], "sup-9",
            fmt_time(now + timedelta(minutes=30)), "sup-8", "升级", now))
        check("落地4批次重复登记拒绝", "已登记" in _err)
        # 首次检查逾期+监督无登记报警（now+31min 演练口径直调 reconcile）
        register("route-b1"); register("route-b2")
        _rep = reconcile(ledger, workers, now + timedelta(minutes=31))
        _types = {(a["type"], a["id"]) for a in _rep["alerts"]}
        check("落地4首次检查逾期无核验+监督无登记逐批报警",
              ("监督首次检查逾期", "BATCH-1") in _types
              and ("监督无登记", "BATCH-1") in _types
              and _rep["batches_open"] == ["BATCH-1"]
              and _rep["batch_supervisor_alert_count"] >= 2,
              f" types={sorted(t for t in _types if t[1] == 'BATCH-1')}")
        _bb = ledger.read_bytes()
        _err = refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-1", "sup-冒名", "B-m1已开工", "", now))
        _err2 = refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-1", "sup-1", "", "", now))
        check("落地4心跳冒名/空心跳拒绝账本不变",
              "不符" in _err and "空心跳" in _err2
              and ledger.read_bytes() == _bb)
        register("sup-1")
        _batch = supervisor_heartbeat(
            ledger, "BATCH-1", "sup-1", "B-m1已开工落盘;B-m2未开工",
            "催办B-m2", now)
        check("落地4心跳匹配追加核验处置同记录",
              _batch["心跳时间戳"] == fmt_time(now)
              and len(_batch["逐路核验记录"]) == 1
              and _batch["处置记录"][-1]["detail"] == "催办B-m2")
        _rep = reconcile(ledger, workers, now + timedelta(minutes=11))
        _types = {(a["type"], a["id"]) for a in _rep["alerts"]}
        check("落地4心跳过期>10分钟+监督登记过期报警",
              ("监督心跳过期", "BATCH-1") in _types
              and ("监督登记过期", "BATCH-1") in _types)
        _err = refused(lambda: supervisor_handover(
            ledger, "BATCH-1", "sup-2", "", "原监督失联", now))
        check("落地4接替无对账声明拒绝", "对账" in _err)
        _batch = supervisor_handover(
            ledger, "BATCH-1", "sup-2", "已对账原批次保留逐路核完",
            "原监督失联", now, next_successor="sup-3")
        _rep = reconcile(ledger, workers, now)
        _types = {(a["type"], a["id"]) for a in _rep["alerts"]}
        check("落地4接替留痕监督中断明标+报警",
              _batch["状态"] == "监督中断" and _batch["监督真id"] == "sup-2"
              and _batch["失联接替人"] == "sup-3"
              and _batch["心跳时间戳"] == ""
              and any("旧监督 sup-1" in d["detail"]
                      for d in _batch["处置记录"])
              and ("监督中断待恢复", "BATCH-1") in _types)
        _err = refused(lambda: supervisor_heartbeat(
            ledger, "BATCH-1", "sup-1", "旧监督残留心跳", "", now))
        register("sup-2")
        _batch = supervisor_heartbeat(
            ledger, "BATCH-1", "sup-2", "B-m1在跑;B-m2已催办", "", now)
        check("落地4旧监督心跳拒绝+接替人首心跳恢复进行中",
              "不符" in _err and _batch["状态"] == "进行中"
              and any(d["action"] == "接替恢复"
                      for d in _batch["处置记录"]))
        # 空核验批次不许收口；正常收口后不再报警
        batch_register(ledger, "BATCH-2", ["B-m1"], "sup-2",
                       fmt_time(now + timedelta(minutes=30)), "sup-3",
                       "升级尚书", now)
        _err = refused(lambda: batch_close(
            ledger, "BATCH-2", "sup-2", "想收口", now))
        _batch = batch_close(ledger, "BATCH-1", "sup-2",
                             "证据收齐送独审", now)
        _rep = reconcile(ledger, workers,
                         now + timedelta(minutes=60))
        check("落地4无核验收口拒绝+已收口不报警",
              "无逐路核验" in _err and _batch["状态"] == "已收口"
              and not any(a["id"] == "BATCH-1" for a in _rep["alerts"])
              and "BATCH-1" not in _rep["batches_open"])
        # 指纹含 batches：手改批次/删 batches 均检出
        _raw = json.loads(ledger.read_text(encoding="utf-8"))
        _raw["batches"][0]["监督真id"] = "手改监督"
        _tamper = td / "tamper-batches.json"
        _tamper.write_text(json.dumps(_raw, ensure_ascii=False),
                           encoding="utf-8")
        try:
            read_ledger(_tamper); _tamper_ok = False
        except LedgerCorrupt as e:
            _tamper_ok = "指纹不符" in str(e)
        _raw2 = json.loads(ledger.read_text(encoding="utf-8"))
        del _raw2["batches"]
        _del = td / "del-batches.json"
        _del.write_text(json.dumps(_raw2, ensure_ascii=False),
                        encoding="utf-8")
        try:
            read_ledger(_del); _del_ok = False
        except LedgerCorrupt as e:
            _del_ok = "指纹不符" in str(e)
        check("落地4指纹含batches手改/删batches检出拒绝",
              _tamper_ok and _del_ok)
        # 旧账兼容：无 batches 键+旧口径指纹载入，首次机制写入迁移
        _legacy = td / "legacy-nobatches.json"
        _ldoc = {"schema": "console-commitments/v1",
                 "meta": {"daily_spawn": {}, "version": 3},
                 "commitments": [dict(find_item(read_ledger(ledger), "B-m1"))]}
        _ldoc["meta"]["fingerprint"] = _ledger_fingerprint(_ldoc)
        _legacy.write_text(json.dumps(_ldoc, ensure_ascii=False),
                           encoding="utf-8")
        _lread = read_ledger(_legacy)
        add_item(_legacy, {**base, "id": "B-legacy-new"}, now)
        _lraw = json.loads(_legacy.read_text(encoding="utf-8"))
        check("落地4旧账无batches兼容载入+首次写入迁移重焊",
              len(_lread["commitments"]) == 1
              and _lraw.get("batches") == []
              and _lraw["meta"]["fingerprint"]
              == _ledger_fingerprint(_lraw)
              and read_ledger(_legacy)["batches"] == [])
        # ---- 指南落地4返工（刑部条件1-3）
        # 条件1：只处置新鲜心跳压不住首次逾期；有核验后不报
        batch_register(ledger, "BATCH-R1", ["B-m1"], "sup-r1",
                       fmt_time(now + timedelta(minutes=10)), "sup-r2",
                       "升级尚书", now)
        register("sup-r1")
        supervisor_heartbeat(ledger, "BATCH-R1", "sup-r1", "",
                             "只处置未核验", now + timedelta(minutes=9))
        _rep = reconcile(ledger, workers, now + timedelta(minutes=11))
        _r1 = [a for a in _rep["alerts"] if a["id"] == "BATCH-R1"]
        _r1_overdue = [a for a in _r1 if a["type"] == "监督首次检查逾期"]
        supervisor_heartbeat(ledger, "BATCH-R1", "sup-r1",
                             "B-m1已开工落盘", "",
                             now + timedelta(minutes=11))
        _rep = reconcile(ledger, workers, now + timedelta(minutes=12))
        check("落地4返工1只处置新鲜心跳压不住首次逾期+有核验后不报",
              len(_r1_overdue) == 1
              and "有心跳无核验" in _r1_overdue[0]["detail"]
              and not any(a["type"] == "监督心跳过期" for a in _r1)
              and not any(a["id"] == "BATCH-R1"
                          and a["type"] == "监督首次检查逾期"
                          for a in _rep["alerts"]),
              f" r1={[(a['type'], a['detail'][:40]) for a in _r1]}")
        unregister("sup-r1")
        # 条件2：任意新人绕登记/override 无理由/下一接替人=旧或现任
        # 监督一律拒绝账本不变；登记接替人成功；override 留痕成功
        batch_register(ledger, "BATCH-R2", ["B-m1"], "sup-a",
                       fmt_time(now + timedelta(minutes=30)), "sup-b",
                       "升级尚书", now)
        supervisor_heartbeat(ledger, "BATCH-R2", "sup-a",
                             "B-m1旧监督已核验", "", now)
        _bb = ledger.read_bytes()
        _errs = [
            refused(lambda: supervisor_handover(
                ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now)),
            refused(lambda: supervisor_handover(
                ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now,
                override_successor=True)),
            refused(lambda: supervisor_handover(
                ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now,
                override_reason="登记接替人也失联")),
            refused(lambda: supervisor_handover(
                ledger, "BATCH-R2", "sup-b", "已对账", "失联", now,
                next_successor="sup-a")),
            refused(lambda: supervisor_handover(
                ledger, "BATCH-R2", "sup-b", "已对账", "失联", now,
                next_successor="sup-b")),
            refused(lambda: supervisor_handover(
                ledger, "BATCH-R2", "stranger-x", "已对账", "失联", now,
                next_successor="sup-a", override_successor=True,
                override_reason="登记接替人也失联")),
        ]
        check("落地4返工2任意新人绕登记/override缺件/下一接替人等于旧或现任拒绝账本不变",
              "不等于" in _errs[0] and "登记失联接替人" in _errs[0]
              and "override" in _errs[1] and "override" in _errs[2]
              and "下一接替人不得等于旧监督/现任监督" in _errs[3]
              and "下一接替人不得等于旧监督/现任监督" in _errs[4]
              and "下一接替人不得等于旧监督/现任监督" in _errs[5]
              and ledger.read_bytes() == _bb
              and find_batch(read_ledger(ledger), "BATCH-R2")["监督真id"]
              == "sup-a",
              f" errs={_errs}")
        _batch = supervisor_handover(
            ledger, "BATCH-R2", "sup-b", "已对账原批次保留",
            "原监督失联", now, next_successor="sup-c")
        batch_register(ledger, "BATCH-R3", ["B-m1"], "sup-d",
                       fmt_time(now + timedelta(minutes=30)), "sup-e",
                       "升级尚书", now)
        _batch3 = supervisor_handover(
            ledger, "BATCH-R3", "stranger-x", "已对账原批次保留",
            "原监督与登记接替人均失联", now, next_successor="sup-f",
            override_successor=True,
            override_reason="登记接替人 sup-e 同步失联，尚书改派")
        check("落地4返工2登记接替人接替成功+显式override理由入处置记录",
              _batch["监督真id"] == "sup-b" and _batch["状态"] == "监督中断"
              and _batch3["监督真id"] == "stranger-x"
              and any("override 接替留痕" in d["detail"]
                      and "登记失联接替人 sup-e" in d["detail"]
                      and "尚书改派" in d["detail"]
                      for d in _batch3["处置记录"]))
        # 条件3：监督中断凭旧核验收口拒绝；只处置心跳恢复进行中
        # 无接手后新核验仍拒绝；新核验后收口成功
        _bb = ledger.read_bytes()
        _err = refused(lambda: batch_close(
            ledger, "BATCH-R2", "sup-b", "想凭旧核验收口", now))
        _unchanged = ledger.read_bytes() == _bb
        supervisor_heartbeat(ledger, "BATCH-R2", "sup-b", "",
                             "接手只处置未核验", now)
        _bb = ledger.read_bytes()
        _err2 = refused(lambda: batch_close(
            ledger, "BATCH-R2", "sup-b", "恢复了想收口", now))
        _unchanged = _unchanged and ledger.read_bytes() == _bb
        supervisor_heartbeat(ledger, "BATCH-R2", "sup-b",
                             "B-m1接手后逐路核验", "", now)
        _batch = batch_close(ledger, "BATCH-R2", "sup-b",
                             "接手核验后收口", now)
        check("落地4返工3监督中断拒绝收口+无接手新核验拒绝+新核验后收口成功",
              "监督中断" in _err and "无接手后新逐路核验" in _err2
              and _unchanged and _batch["状态"] == "已收口",
              f" err={_err} err2={_err2}")
        # ---- 指南落地8 三方互异/核验覆盖/核验过期（待刑部审）
        _fc8 = fmt_time(now + timedelta(minutes=30))
        _bb = ledger.read_bytes()
        _errs = [
            refused(lambda: batch_register(
                ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
                "升级", now, shangshu="sup-8", taizi="taizi-1")),
            refused(lambda: batch_register(
                ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
                "升级", now, shangshu="shang-1", taizi="sup-8")),
            refused(lambda: batch_register(
                ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
                "升级", now, shangshu="same-1", taizi="same-1")),
            refused(lambda: batch_register(
                ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "shang-1",
                "升级", now, shangshu="shang-1", taizi="taizi-1")),
            refused(lambda: batch_register(
                ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
                "升级", now, shangshu="route-b1", taizi="taizi-1")),
            refused(lambda: batch_register(
                ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
                "升级", now, shangshu="shang-1", taizi="刑部")),
            refused(lambda: batch_register(
                ledger, "BATCH-8X", ["B-m1"], "sup-8", _fc8, "sup-9",
                "升级", now, shangshu="shang-1")),
        ]
        check("落地8三方同人/接替撞尚书/尚书太子兼任成员审查/只给一方拒绝账本不变",
              all("三方互异" in e for e in _errs[:4])
              and "兼任" in _errs[4] and "兼任" in _errs[5]
              and "须同给" in _errs[6]
              and ledger.read_bytes() == _bb
              and find_batch(read_ledger(ledger), "BATCH-8X") is None,
              f" errs={_errs}")
        _batch = batch_register(
            ledger, "BATCH-8", ["B-m1", "B-m2"], "sup-8", _fc8,
            "sup-9", "核验过期10分钟升级尚书接替", now,
            shangshu="shang-1", taizi="taizi-1")
        check("落地8三方真id入同一批次记录字段齐",
              _batch["尚书真id"] == "shang-1"
              and _batch["太子真id"] == "taizi-1"
              and "三方互异已核" in _batch["处置记录"][0]["detail"])
        _bb = ledger.read_bytes()
        _errs = [
            refused(lambda: supervisor_heartbeat(
                ledger, "BATCH-8", "sup-8", "B-m1已核", "", now)),
            refused(lambda: supervisor_heartbeat(
                ledger, "BATCH-8", "sup-8",
                "B-m10已核；未覆盖：B-m2", "", now)),
            refused(lambda: supervisor_heartbeat(
                ledger, "BATCH-8", "sup-8", "B-m1已核；未覆盖：无",
                "", now)),
            refused(lambda: supervisor_heartbeat(
                ledger, "BATCH-8", "sup-8", "B-m1已核", "", now,
                uncovered_members=["B-m1"])),
            refused(lambda: supervisor_heartbeat(
                ledger, "BATCH-8", "sup-8", "逐路核完", "", now,
                checked_members=["B-m1", "B-absent"])),
        ]
        check("落地8核验未覆盖未明标/子串冒充/未覆盖无伪造/声明不符/非成员拒绝账本不变",
              "未覆盖全部成员且未明标" in _errs[0]
              and "B-m2" in _errs[0]
              and "未明标" in _errs[1] and "B-m1" in _errs[1]
              and "未明标" in _errs[2]
              and "不符" in _errs[3] and "非本批成员" in _errs[4]
              and ledger.read_bytes() == _bb,
              f" errs={_errs}")
        _batch = supervisor_heartbeat(
            ledger, "BATCH-8", "sup-8", "B-m1已核落盘；未覆盖：B-m2",
            "催办B-m2", now)
        _rec = _batch["逐路核验记录"][-1]
        _bb = ledger.read_bytes()
        _err = refused(lambda: batch_close(
            ledger, "BATCH-8", "sup-8", "想凭部分核验收口", now))
        check("落地8部分覆盖明标入账落覆盖未覆盖字段+最近核验未全覆盖拒绝收口账本不变",
              _rec["覆盖成员"] == ["B-m1"]
              and _rec["未覆盖成员"] == ["B-m2"]
              and "最近核验未覆盖全成员" in _err and "B-m2" in _err
              and ledger.read_bytes() == _bb)
        register("sup-8")
        supervisor_heartbeat(ledger, "BATCH-8", "sup-8", "",
                             "只处置保鲜心跳", now + timedelta(minutes=11))
        _rep = reconcile(ledger, workers, now + timedelta(minutes=12))
        _b8 = [a for a in _rep["alerts"] if a["id"] == "BATCH-8"]
        check("落地8核验过期>10分钟报警且只处置新鲜心跳压不住",
              any(a["type"] == "监督核验过期" for a in _b8)
              and not any(a["type"] == "监督心跳过期" for a in _b8)
              and not any(a["type"] == "批次三方未登记" for a in _b8),
              f" b8={[(a['type'], a['detail'][:40]) for a in _b8]}")
        _batch = supervisor_heartbeat(
            ledger, "BATCH-8", "sup-8", "逐路核完", "",
            now + timedelta(minutes=12),
            checked_members=["B-m1", "B-m2"])
        _batch = batch_close(ledger, "BATCH-8", "sup-8",
                             "全覆盖核验后收口", now + timedelta(minutes=12))
        _rep = reconcile(ledger, workers, now + timedelta(minutes=60))
        check("落地8结构化全覆盖核验后收口成功+已收口核验过期不报",
              _batch["状态"] == "已收口"
              and _batch["逐路核验记录"][-1]["覆盖成员"]
              == ["B-m1", "B-m2"]
              and not any(a["id"] == "BATCH-8" for a in _rep["alerts"]))
        unregister("sup-8")
        # 接替三方防塌陷：override 接替人=尚书/下一接替人=太子拒绝
        batch_register(ledger, "BATCH-8B", ["B-m1"], "sup-8b", _fc8,
                       "sup-9b", "升级尚书", now,
                       shangshu="shang-1", taizi="taizi-1")
        supervisor_heartbeat(ledger, "BATCH-8B", "sup-8b",
                             "B-m1已核", "", now)
        _bb = ledger.read_bytes()
        _errs = [
            refused(lambda: supervisor_handover(
                ledger, "BATCH-8B", "shang-1", "已对账", "失联", now,
                override_successor=True,
                override_reason="登记接替人失联")),
            refused(lambda: supervisor_handover(
                ledger, "BATCH-8B", "sup-9b", "已对账", "失联", now,
                next_successor="taizi-1")),
        ]
        _unchanged8 = ledger.read_bytes() == _bb
        _batch = supervisor_handover(
            ledger, "BATCH-8B", "sup-9b", "已对账原批次保留",
            "原监督失联", now, next_successor="sup-10b")
        supervisor_heartbeat(ledger, "BATCH-8B", "sup-9b",
                             "B-m1接手全覆盖核验", "", now)
        _batch = batch_close(ledger, "BATCH-8B", "sup-9b",
                             "接替全覆盖后收口", now)
        check("落地8接替人撞尚书/下一接替人撞太子拒绝账本不变+正常接替收口",
              all("三方塌陷" in e for e in _errs) and _unchanged8
              and _batch["状态"] == "已收口")
        # 旧批次兼容：无尚书/太子字段+旧核验无覆盖字段不判损坏，
        # 三方未登记明标报警；恰10分钟核验不报过期；时刻垃圾报异常
        _legacy_doc = {"commitments": [dict(
            find_item(read_ledger(ledger), "B-m1"))],
            "batches": [{"batch_id": "BATCH-OLD",
                         "成员承诺ids": ["B-m1"],
                         "监督真id": "sup-old",
                         "首次检查期限": fmt_time(now),
                         "失联接替人": "sup-old2",
                         "升级条件": "升级尚书",
                         "心跳时间戳": fmt_time(now),
                         "逐路核验记录": [
                             {"at": fmt_time(now - timedelta(minutes=10)),
                              "by": "sup-old", "detail": "B-m1已核"}],
                         "处置记录": [], "状态": "进行中"}]}
        _types = {a["type"] for a in batch_supervisor_alerts(
            _legacy_doc, {"sup-old": {"id": "sup-old",
                                      "heartbeatAt": fmt_time(now)}},
            now)}
        _legacy_doc["batches"][0]["逐路核验记录"][0]["at"] = "垃圾时刻"
        _types2 = {a["type"] for a in batch_supervisor_alerts(
            _legacy_doc, {"sup-old": {"id": "sup-old",
                                      "heartbeatAt": fmt_time(now)}},
            now)}
        check("落地8旧批次无三方字段明标未登记不判损坏+恰10分钟不报核验过期+时刻不可解析报异常",
              "批次三方未登记" in _types
              and "监督核验过期" not in _types
              and "批次记录畸形" not in _types
              and "监督核验时刻不可解析" in _types2
              and "监督核验过期" not in _types2,
              f" types={_types} types2={_types2}")
        # 旧批次三方补登记处置入口：空缺借接替补齐，已登记不许改人
        batch_register(ledger, "BATCH-8C", ["B-m1"], "sup-8c", _fc8,
                       "sup-9c", "升级尚书", now)
        supervisor_heartbeat(ledger, "BATCH-8C", "sup-8c",
                             "B-m1已核", "", now)
        _err = refused(lambda: supervisor_handover(
            ledger, "BATCH-8C", "sup-9c", "已对账", "失联", now,
            shangshu="sup-9c", taizi="taizi-1"))
        _batch = supervisor_handover(
            ledger, "BATCH-8C", "sup-9c", "已对账原批次保留",
            "原监督失联", now, next_successor="sup-10c",
            shangshu="shang-1", taizi="taizi-1")
        _bb = ledger.read_bytes()
        _err2 = refused(lambda: supervisor_handover(
            ledger, "BATCH-8C", "sup-10c", "已对账", "再失联", now,
            shangshu="shang-2", taizi="taizi-1"))
        check("落地8旧批次三方借接替补登记+补登记撞新监督拒绝+已登记不许改人账本不变",
              "补登记三方互异" in _err
              and _batch["尚书真id"] == "shang-1"
              and _batch["太子真id"] == "taizi-1"
              and any("三方补登记" in d["detail"]
                      for d in _batch["处置记录"])
              and "不许借接替改人" in _err2
              and ledger.read_bytes() == _bb,
              f" err={_err} err2={_err2}")
        unregister("sup-1"); unregister("sup-2")
        unregister("route-b1"); unregister("route-b2")
        # 手改账本指纹检出
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        raw["commitments"][0]["目标"] = "手改污染"
        ledger.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        try:
            read_ledger(ledger)
            check("手改账本指纹检出拒绝", False)
        except LedgerCorrupt as e:
            check("手改账本指纹检出拒绝", "指纹不符" in str(e))
        # ---- 账本损坏
        ledger.write_text("{坏掉的账本", encoding="utf-8")
        try:
            read_ledger(ledger)
            check("损坏账本拒绝运行", False)
        except LedgerCorrupt:
            baks = list(td.glob("commitments.json.corrupt-*"))
            check("损坏账本备份留证不覆盖",
                  len(baks) == 1 and "坏掉" in baks[0].read_text(encoding="utf-8")
                  and ledger.read_text(encoding="utf-8") == "{坏掉的账本")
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
                   help="逐路核验结果文本（须覆盖全部成员id或写「未覆盖：ids」明标）")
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
                   help="旧批次三方补登记尚书真id（与--taizi同给，仅空缺可补）")
    p.add_argument("--taizi", default="",
                   help="旧批次三方补登记太子真id（与--shangshu同给，仅空缺可补）")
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


if __name__ == "__main__":
    sys.exit(main())
