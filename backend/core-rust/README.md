# console-core(Rust 核心)

控制台核心用 Rust 重写: 不容易出错、要快的部分收进一个零依赖单二进制。

## 干什么

- `snapshot <data_dir> [out]`: 一次读全部 `*-live.json`, 逐份校验
  JSON 可解析、无密钥形状, 原子写一份紧凑总快照
  `console-snapshot.json`(计数/新鲜度/哈希/构建毫秒)。
  前端一次读取, 不再逐份串行等。校验不过退出码 1 并明标哪份坏。
- `translate <cards.json> [out]`: 审批原文转译成直观卡
  (一句话标题/这事干嘛/为什么要你定/选项+点了会怎样),
  原文只进 detail。无选项的卡不许产出。口径与
  `src/approvalPlain.ts` 同步, 改一处改两处。
- `quota-sync <src_json> <out_json> [--prev-fetched <iso>] [--max-age <sec>]`:
  校验 `quota.json` 结构/密钥形状/时间戳新鲜度, 注入 `generatedAt`+`stale=false`
  原子写 `quota-live.json`; 校验不过自动写失效态并退出码 1。
- `ledger <tasks_json> [score_json] [out_json]`:
  与 `backend/collector/ledger_unify.py` 同口径双账本对账
  (`ledgerKey`/`state_mismatch`/`task_not_in_ledger`/`unreconciledTasks` + 按状态/席位汇总)。
- `file-index <root_dir> [out_json] [--query <q>] [--limit <n>]
  [--cache <path>]`: 零依赖并行索引工作区文件(自动跳过
  `.git`/`node_modules`/`target`/`backend/data` 等), 输出扩展名分布、
  最近修改/最大文件 Top 20 与可选路径过滤。索引 hash 含 path+bytes+mtime(sec+nsec), 同秒等长编辑也变 hash。`--cache` 增量缓存(V2 格式,
  文件名转义): 目录 mtime 命中后仍逐文件校验 size+mtime(sec+nsec),
  原地编辑文件不 stale; 任一不一致只重扫该目录。
- `all <data_dir> --quota-src <p> --tasks <p> [--score <p>]
  --index-root <p> [--index-cache <p>] [--only a,b,...] ...`:
  quota-sync/ledger/file-index/snapshot 四段单进程内线程并行, 输出
  `console-all/v1` 合并文档。snapshot 段与三段并行扫 data 目录, join 后
  用本轮内存结果回填 firstScreen 的 ledgerLive/fileIndexLive 摘要与
  sections 条目并重算 hash, 摘要不旧一轮。缺任一段默认 `ok:false`
  退出码 1 不静默缺段; 跑子集须显式 `--only snapshot,quota,ledger,file-index`
  的子集。workspace-scan 不在 all 覆盖内。
- `workspace-scan <root_dir> [out_json] [--budget <sec>]`:
  与 `backend/collector/dashboard.py` 的 `scan_workspace` 同口径并行全量遍历
  (一级目录占用/node_modules 子计/隐私·重要·可清理三类权重/可清理 Top50,
  不跳过 node_modules); dept 归类与 server 采样由 refresh.py 组装。
- `org-check --stdin`: organization 席位绑定纯判定单判定
  (validate_bindings/permits/select_binding/reconcile 四件,
  加速Rust13-A); Python `backend/collector/organization.py` 薄壳
  只提取事实 (保类型 enc 编码+额外字段值过滤不入 stdin) 与按 plan
  组装, 落盘/锁/备份留 Python; 不收 secret, 畸形 exit 2, 回滚
  `ORG_RUST_CHECK=0` 纯 Python 降级非等价; 矩阵
  `scripts/matrix-org.py` (CI 跑 --quick)。
- `resource-config-check --stdin`: resource_config 路由/池纯判定
  单判定 (binding_problem/validate_routes/pool_config 三件,
  validate_bindings 复用 org 判定同 spawn, 加速Rust14-A);
  Python `backend/orca/resource_config.py` 薄壳只提取事实
  (index 只送 platform/models/effortOrder/adapter, 额外字段过滤
  不入 stdin) 与恒等组装, revision/status 组装/IO 锁留 Python;
  不收 secret, 畸形 exit 2, 回滚 `RESOURCE_CONFIG_RUST_CHECK=0`
  纯 Python 降级非等价; 矩阵 `scripts/matrix-resource-config.py`
  (CI 跑 --quick)。
- `goal-replan-check --stdin`: goal_replan_policy.due 判定核
  分阶段单判定 (head/digest/fence/child_compare/child_classify/
  final, 加速Rust15-A); 回调 (ancestry/digest/attention/accepted/
  decision_pending) 留 Python 薄壳在 stage 之间按 oracle 顺序惰性
  调用, 条件访问以 deferred exception 事实在短路点重抛; Python
  `backend/orca/goal_replan_policy.py` 薄壳只提取事实 (额外字段
  过滤、instructions 正文不入 stdin), 原判定留 oracle/回滚
  `GOAL_REPLAN_RUST_CHECK=0` 纯 Python 降级非等价, 判定故障
  fail-closed 返回 False; 薄壳 guard 按可达性逐 stage 拒与
  已提取 deferred 异常/单事实矛盾的假 verdict (刑部条件1
  返工: head/digest/fence/compare/classify/final 必假必抛
  类别, 合法短路不误杀), 语义级假 verdict 属信任边界;
  矩阵 `scripts/matrix-goal-replan.py` 全量 pool=267/
  --quick 118 零不一致 (CI 跑 --quick), 待刑部复核。
- `goal-schedule-check --stdin`: goal_schedule 注册表校验
  单判定 (_validate_registry/_validate_row 全部判定含
  repository 正则/paused 矛盾/id 重复/条件异常短路顺序,
  加速Rust16-A); Python `backend/orca/goal_schedule.py`
  薄壳只提取事实 (prompt 正文不入 stdin 只送 strip/NUL/
  utf8 长/编码异常事实, id 只送 sha256+hex 事实, 额外键名
  占位, env 仅 PATH), IO/锁与 create 等内联校验留 Python;
  畸形 exit 2, 回滚 `GOAL_SCHEDULE_RUST_CHECK=0` 纯 Python
  降级非等价, 判定故障 fail-closed 抛 ScheduleError;
  矩阵 `scripts/matrix-goal-schedule-review.py` 全量
  pool=337/--quick 178 零不一致 (CI 跑 --quick); 刑部三条件
  返工 (假 TypeError 类别核、repository/state 孤立代理
  encodeError 事实判 invalid_record、假 duplicate 非 None
  hash 护栏) 已落, 刑部复核通过。
- `goal-review-check --stdin`: goal_review decision 结构/
  due 单判定 (加速Rust16-A); Python
  `backend/orca/goal_review.py` 薄壳只提取事实
  (evidence/conditions 正文不入 stdin 只送 string 布尔/
  长度事实, JSON 解析与 marker 访问链留 Python), 畸形
  exit 2, 回滚 `GOAL_REVIEW_RUST_CHECK=0` 纯 Python 降级
  非等价, 判定故障 fail-closed (decision 抛 ValueError、
  due 返回 False); 矩阵同上。
- `model-resources-check --stdin`: model_resources 选择核
  单判定 (goal_funding_allowed/goal_bindings 席位/通道/额度
  选择 + option_values/find_option/confirm ACP option 选择,
  加速Rust17-A 工部施工待刑部独立审); Python
  `backend/orca/model_resources.py` 薄壳只提取事实并保
  oracle 访问/短路顺序 (funding 类别/allow is-True/quota
  真值, value 只送 sha256+string 布尔, category/current
  相等只送布尔, 正文/密钥不入 stdin, env 仅 PATH),
  source_index/quota_delay/effort 档位选择/IO/锁/回调留
  Python 明标未迁; 畸形 exit 2, 回滚
  `MODEL_RESOURCES_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed (funding/confirm False、bindings/
  option_values []、find_option None, 记 LAST_RUST_ERROR),
  假 verdict 护栏拒单事实矛盾类别; 矩阵
  `scripts/matrix-model-resources.py` 全量 pool=716/
  --quick 145 零不一致 (CI 跑 --quick)。
- `cost-amount-check --stdin`: cost_amount 金额口径判定核
  单判定 (_matches/channel_for 渠道匹配 +
  _list_price_estimate 牌价估算 + 每渠道金额/status/
  missing/perTokenRate/isEstimate/unknown, 加速Rust18-A
  工部施工待刑部独立审); Python
  `backend/orca/cost_amount.py` 薄壳只提取事实并保 oracle
  访问/短路顺序 (agent/model/pattern/status 原文不入
  stdin 只送布尔/类别码/排序名次, 数值保类型编码、浮点
  verdict 按 bits 回传, env 仅 PATH), summary 批量一次
  spawn, IO/聚合/totals/对账组装留 Python 明标未迁;
  畸形 exit 2, 回滚 `COST_AMOUNT_RUST_CHECK=0` 纯 Python
  降级非等价, 判定故障 fail-closed (匹配 False/无渠道、
  牌价 usd=null、金额 null+unknown 明标, 记
  LAST_RUST_ERROR), 假 verdict 护栏全事实 expected 严格
  比对只拒不放行; 矩阵 `scripts/matrix-cost-amount.py`
  全量 pool=1854/--quick 266 零不一致
  (CI 跑 --quick)。
- `context-guard-check --stdin`: context_guard 水位判定核
  单判定 (window_for 窗口表 + seat_unknown_reason 通道
  分类 + est_after/claude_est_usd 估算 + collect 行水位
  usedPct/overLine/idleHours + decide 处置 plan,
  加速Rust19 工部施工待刑部独立审); Python
  `backend/orca/context_guard.py` 薄壳只提取事实并保
  oracle 访问/短路顺序 (agent/model/channel/title 原文
  不入 stdin 只送布尔/类别码/数值编码, 浮点 verdict 按
  bits 回传, env 仅 PATH), collect/decide 批量一次
  spawn, read_* 解析/build_seat_water/去重排序/压缩
  执行/落盘组装留 Python 明标未迁; 畸形 exit 2, 回滚
  `CONTEXT_GUARD_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed (window=null/席位
  judge-unavailable/est_after=null/claude_est=inf/
  collect overLine=False/decide 无 job 无 approval,
  记 LAST_RUST_ERROR), 假 verdict 护栏全事实 expected
  严格比对只拒不放行; 矩阵
  `scripts/matrix-context-guard.py` 全量 pool=165/
  --quick 54 零不一致 (CI 跑 --quick)。
- `seat-selection-check --stdin`: seat_selection 选源判定核
  单判定 (assess 五段门 + probe 门/author + recent_response
  900 秒新鲜谓词 + recommend qualifies/排序 + apply 门,
  加速Rust20 刑部独立审 pass，限本地判定等价/护栏口径); Python
  `backend/orca/seat_selection.py` 薄壳只提取事实并保
  oracle 访问/短路顺序 (seat/binding/receipt 原文不入
  stdin 只送布尔/数值编码, env 仅 PATH), 配置/回执 IO/
  锁/run_bound/evidenceRevision 组装留 Python 明标未迁;
  畸形 exit 2, 回滚 `SEAT_SELECTION_RUST_CHECK=0` 纯 Python
  降级非等价, 判定故障 fail-closed (assess/probe/
  recommend/apply 抛 rust-unavailable、recent 返回 None,
  记 LAST_RUST_ERROR), 假 verdict 护栏全事实 expected
  严格比对只拒不放行; 矩阵 `scripts/matrix-seat-selection.py`
  全量 pool=683/--quick 256 零不一致 (CI 跑 --quick)。
- `seat-usage-check --stdin`: seat_usage usage 归一判定核
  单判定 (_int 谓词含 bool 子类 + prompt->input 回退 +
  cache_read->details.cached 回退 + cache_creation or 0
  折叠 + completion->output 回退 + anthropic 样式按键
  存在性判定与 contextTokens 两口径, 加速Rust21 刑部独立审
  pass，限本地判定等价/护栏口径); Python `backend/orca/seat_usage.py`
  薄壳只提取事实并保 oracle 访问/短路顺序 (resp/usage/
  details 原文、model、正文不入 stdin 只送布尔/数值
  编码, env 仅 PATH), 账本 IO/CLI/时间戳留 Python
  明标未迁; 畸形 exit 2, 回滚 `SEAT_USAGE_RUST_CHECK=0`
  纯 Python 降级非等价, 判定故障 fail-closed (extract
  返回 None、record 不落账, 记 LAST_RUST_ERROR), 假
  verdict 护栏全事实 expected 严格比对只拒不放行;
  矩阵 `scripts/matrix-seat-usage.py` 全量 pool=993/
  --quick 334 零不一致 (CI 跑 --quick)。
- `bot-continuity-check --stdin`: bot_continuity 健康排序/
  末路保护判定核单判定 (prefer_healthy failed 谓词 source
  空/health 异常/completed is False/type(at) 恰 int/float
  bool 不算/0<=checked-at<300+稳定排序、protect 逐行
  configured/recent 首个违规/zip strict 长度不一致,
  加速Rust22 刑部独立审 pass，限本地判定等价/护栏口径,
  残余 int 超 i128/非 list·Decimal 非等价/spawn 未压测
  见更新记录); Python
  `backend/orca/bot_continuity.py` 薄壳只提取事实并保
  oracle 访问/短路顺序 (seat/binding/source/health/
  department 原文、路径不入 stdin 只送布尔/数值编码,
  env 仅 PATH), workspace/evidence 路径哈希、health IO、
  coverage/councils/deliberate/checkout/duty_status、落盘
  留 Python 明标未迁; 畸形 exit 2, 回滚
  `BOT_CONTINUITY_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed (两函数抛 ValueError
  rust-unavailable 拒绝排序/配置变更, 记 LAST_RUST_ERROR),
  假 verdict 护栏全事实 expected 严格比对只拒不放行;
  矩阵 `scripts/matrix-bot-continuity.py` 全量 pool=289/
  --quick 124 零不一致 (CI 跑 --quick)。
- `receipt-recovery-check --stdin`: receipt_recovery 回执
  恢复判定核单判定 (recover_claim 身份门短路链 state/
  owner/status/claimRevision/identity 六字段/identifier
  首个不等即拒、回执裁决非 dict/字段不等落 fallback 且
  state completed/resource_waiting 才回原回执, 加速Rust23
  刑部独立审 pass, 限本地判定等价/护栏口径, 推云另行
  授权); Python
  `backend/orca/receipt_recovery.py` 薄壳只提取布尔事实
  并保 oracle 访问/短路顺序 (task/run/receipt 原文、
  seat/action/scope/prompt/摘要/invocation/fingerprint、
  路径不入 stdin, env 仅 PATH), 哈希/路径/lock/
  identifier 回调/回执 IO 与 JSON 解析/异常分类留 Python
  明标未迁; 畸形 exit 2, 回滚
  `RECEIPT_RECOVERY_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed (身份门抛 ValueError
  rust-unavailable 拒绝恢复、回执裁决落 fallback
  needs_review, 记 LAST_RUST_ERROR), 假 verdict 护栏
  全事实 expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-receipt-recovery.py` 全量 pool=181/
  --quick 77 零不一致 (CI 跑 --quick)。
- `goal-projection-check --stdin`: goal_projection 交付
  记账判定核单判定 (delivery_recorded proof/evidence 非
  dict 即未记账, schema/outputDigest 相等且为 str、
  evidence 五字段相等、patchApplyVerified is True、
  projectTestsVerified is False、published is False,
  and 短路, 加速Rust24 刑部独立审pass (限本地判定等价/护栏), 推云另行
  授权); Python `backend/collector/goal_projection.py`
  薄壳只提取布尔事实并保 oracle 访问/短路顺序 (task/
  goal/proof/evidence 原文、id/digest/invocation、路径
  不入 stdin, env 仅 PATH), read_projection IO/授权
  摘要/phase/state 集合成员/投影组装/异常分类留 Python
  明标未迁; 畸形 exit 2, 回滚
  `GOAL_PROJECTION_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed 返回 False 绝不误报记账、记
  LAST_RUST_ERROR, 假 verdict 护栏全事实 expected 严格
  比对只拒不放行; 矩阵 `scripts/matrix-goal-projection.py`
  全量 pool=246/--quick 76 零不一致 (CI 跑 --quick)。
- `issue-inbox-summary-check --stdin`: github_issue_queue
  inbox 摘要有效性判定核单判定 (_valid_inbox_summary 非
  dict/缺 required/有 extra 即无效, status/workflow/
  sourceIssueId/sourceLinearIssueId 四子判定按 kind 分支,
  kind/title/reference/url/receivedAt 终链 and 短路,
  加速Rust25 刑部独立审pass（限本地判定等价/护栏口径）, 推云另行授权);
  Python `backend/orca/github_issue_queue.py` 薄壳只提取
  布尔/枚举事实并保 oracle 访问/短路顺序 (value/title/
  reference/url/kind/source/id 原文、路径不入 stdin,
  env 仅 PATH), _safe_source_url 解析/正则、linear UUID
  正则、队列 IO/锁/签名校验/摘要组装留 Python 明标未迁;
  畸形 exit 2, 回滚 `ISSUE_INBOX_SUMMARY_RUST_CHECK=0`
  纯 Python 降级非等价, 判定故障 fail-closed 返回 False
  绝不放行无效摘要、记 LAST_RUST_ERROR, 假 verdict 护栏
  全事实 expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-issue-inbox-summary.py` 全量 pool=374/
  --quick 84 零不一致 (CI 跑 --quick)。
- `public-model-candidate-check --stdin`: public_model_data
  candidate/named_model 候选判定核单判定 (named: source
  假即否、adapter/protocol 为 ag-ui 时须 modelVerified
  is True; candidate 续链 data dict/version==1、fetchedAt
  类型/新鲜度、发布新鲜度、分值类型/有限/区间逐项短路,
  加速Rust26 刑部独立审pass（限本地判定等价/护栏口径）, 推云另行授权);
  Python `backend/orca/public_model_data.py` 薄壳只提取
  布尔事实并保 oracle 访问/短路顺序 (source/response/
  data/model/价格原文、路径不入 stdin, env 仅 PATH),
  网络抓取/CSV/Decimal 价格解析/查表组装留 Python 明标
  未迁; 畸形 exit 2, 回滚
  `PUBLIC_MODEL_CANDIDATE_RUST_CHECK=0` 纯 Python 降级
  非等价, 判定故障 fail-closed named False/candidate
  None、记 LAST_RUST_ERROR, 假 verdict 护栏全事实
  expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-public-model-candidate.py` 全量
  pool=375/--quick 141 零不一致 (CI 跑 --quick)。
- `engineering-record-check --stdin`: goal_engineering
  _record_matches 交付记录匹配判定核单判定 (proof 缺失
  即否, evidence dict/schema/deliveryId str+摘要等值/
  patchSha256 str+64hex/filesVerified 恰 int 1..32/
  baseCommit/patchApplyVerified is True/projectTests
  Verified/published is False/outputDigest/evidence
  五字段等值 and 短路; hex 不匹配 outcome=none 对应
  oracle 回 None, 加速Rust27 刑部独立审pass（限本地判定等价/护栏口径）,
  推云另行授权); Python `backend/orca/goal_engineering.py`
  薄壳只提取布尔事实并保 oracle 访问/短路顺序 (policy/
  spec/task/proof/evidence 原文、id/digest/invocation、
  路径不入 stdin, env 仅 PATH), identity 摘要计算与
  validate/pending/advance 留 Python 明标未迁; 畸形
  exit 2, 回滚 `ENGINEERING_RECORD_RUST_CHECK=0` 纯
  Python 降级非等价, 判定故障 fail-closed 返回 False
  绝不放行不匹配交付记录、记 LAST_RUST_ERROR, 假
  verdict 护栏全事实 expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-engineering-record.py` 全量
  pool=213/--quick 91 零不一致 (CI 跑 --quick)。
- `rollover-note-check --stdin`: rollover
  validate_note 交接说明非空闸判定核单判定 (空只一条
  说明为空, NOTE_SECTIONS 四节缺节按序, 去 HTML 注释
  后 strip 长度 <80 正文不足在后, errs 逐字;
  加速Rust28 刑部独立审pass (限本地判定等价/护栏口径), 推云另行授权); Python
  `backend/orca/rollover.py` 薄壳只提取布尔/数值事实
  并保 oracle 访问顺序 (非 str 异常形原样, 空短路其余
  null; 说明原文/路径不入 stdin, env 仅 PATH), 注释
  剥离/bodyLen 计算与提案/注入/cycle 留 Python 明标
  未迁; 畸形 exit 2, 回滚
  `ROLLOVER_NOTE_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed 返回 (False, [明确错误串]) 绝不
  放行空/半成品说明、记 LAST_RUST_ERROR, 假 verdict
  护栏全事实 expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-rollover-note.py` 全量 pool=250/
  --quick 99 零不一致 (CI 跑 --quick)。
- `permission-selection-check --stdin`: acp_console_client
  _permission_selection 权限选择安全闸判定核单判定
  (authorized=storage 真值且 approver 在名单, want=
  allow/always/reject_once, selectedKind 先 want 无则
  reject_once 兜底再无 cancelled; 加速Rust29 刑部独立审pass
  (限本地判定等价/护栏口径), 推云另行授权); Python
  `backend/orca/acp_console_client.py` 薄壳只提取布尔
  事实并保 oracle 访问/短路顺序 (短路未取 null 校验
  一致性; approver 原文/optionId 不入 stdin, env 仅
  PATH), decision/opts 过滤、取 opt、outcome 组装与
  hook-inbox IO 留 Python 明标未迁; 畸形 exit 2, 回滚
  `ACP_PERMISSION_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed authorized=False 只选
  reject_once 或 cancelled 绝不 allow、记
  LAST_PERMISSION_RUST_ERROR, 假 verdict 护栏全事实
  expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-permission-selection.py` 全量
  pool=2934/--quick 216 零不一致 (CI 跑 --quick)。
- `safe-path-check --stdin`: engineering_artifact
  safe_path 相对路径安全闸判定核单判定
  (非 str/len>512/空/任一分段不匹配 [A-Za-z0-9_.-]+
  或 lower 在 ./../.git 内则 unsafe raise, 否则原样
  返回; 加速Rust30 刑部独立审pass
  (限本地判定等价/护栏口径), 推云另行
  授权); Python `backend/orca/engineering_artifact.py`
  薄壳只提取 isStr/length/isEmpty/partCount/
  badPartCount 布尔/数值事实并保 oracle 访问/短路顺序
  (短路未取 null 校验一致性; 路径原文/分段不入 stdin,
  env 仅 PATH), 分段正则/lower/split 迭代与
  parse/materialize 留 Python 明标未迁; 畸形 exit 2,
  回滚 `SAFE_PATH_RUST_CHECK=0` 纯 Python 降级非等价,
  判定故障 fail-closed raise 同一 ValueError 绝不放行、
  记 LAST_SAFE_PATH_RUST_ERROR, 假 verdict 护栏全事实
  expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-safe-path.py` 全量
  pool=424/--quick 183 零不一致 (CI 跑 --quick)。
- `image-dimensions-check --stdin`: acp_images
  _dimensions 图片宽高范围判定核单判定
  (type 精确 int 且 1..8192 且乘积<=20_000_000
  否则 raise ImageInputError, 否则返回宽高;
  加速Rust31 刑部独立审pass（限本地判定等价/护栏口径），本地未推云端); Python
  `backend/orca/acp_images.py` 薄壳只提取
  widthExactInt/heightExactInt/width/height
  布尔/钳制数值事实并保 oracle 短路顺序
  (短路未取 null 校验一致性, 钳制 [-1,8193]
  等价; 图片字节/路径不入 stdin, env 仅
  PATH), PNG/JPEG 解析与文件读取留 Python
  明标未迁; 畸形 exit 2, 回滚
  `IMAGE_DIMENSIONS_RUST_CHECK=0` 纯 Python
  降级非等价, 判定故障 fail-closed raise 同一
  ImageInputError 绝不放行、记
  LAST_IMAGE_DIMENSIONS_RUST_ERROR, 假 verdict
  护栏全事实 expected 严格比对只拒不放行; 矩阵
  `scripts/matrix-image-dimensions.py` 全量
  pool=702/--quick 181 零不一致 (CI 跑 --quick)。
- `context-text-check --stdin`: terminal_context
  validate_text 上下文文本校验判定核单判定
  (非 str/空 required、UTF-8 编码失败
  invalid_utf8、字节长>16384 too_large、
  控制字符 control、否则返回字节长;
  加速Rust32 刑部独立审pass（限本地判定等价/护栏口径），本地未推云端); Python
  `backend/orca/terminal_context.py` 薄壳只提取
  isStr/nonEmpty/utf8Ok/byteSize/hasControl
  布尔/钳制数值事实并保 oracle 短路顺序
  (短路未取 null 校验一致性, byteSize 钳制
  min(字节长,16385) 等价; 文本原文/路径不入
  stdin, env 仅 PATH), session 校验、私有
  目录/文件读写与 packet 校验留 Python
  明标未迁; 畸形 exit 2, 回滚
  `CONTEXT_TEXT_RUST_CHECK=0` 纯 Python
  降级非等价, 判定故障 fail-closed raise
  ValueError('context text required') 绝不
  放行、记 LAST_CONTEXT_TEXT_RUST_ERROR, 假
  verdict 护栏全事实 expected 严格比对只拒
  不放行; 矩阵 `scripts/matrix-context-text.py`
  全量 pool=268/--quick 160 零不一致
  (CI 跑 --quick)。
- `session-id-check --stdin`: acp_conversation_store
  _safe_session_id 会话标识校验判定核单判定
  (非 str/空、UTF-8 编码失败、字节长>512、
  控制字符 ord<32 或 127 四档同 raise
  StoreError('session_id_invalid')、否则返回原串;
  加速Rust33 刑部独立审pass，本地未推云端); Python
  `backend/orca/acp_conversation_store.py` 薄壳只提取
  isStr/nonEmpty/utf8Ok/byteSize/hasControl
  布尔/钳制数值事实并保 oracle 短路顺序
  (短路未取 null 校验一致性, byteSize 钳制
  min(字节长,513) 等价; 标识原文/路径不入
  stdin, env 仅 PATH), 私有目录/文件读写、
  状态校验与锁逻辑留 Python
  明标未迁; 畸形 exit 2, 回滚
  `SESSION_ID_RUST_CHECK=0` 纯 Python
  降级非等价, 判定故障 fail-closed raise
  StoreError('session_id_invalid') 绝不
  放行、记 LAST_SESSION_ID_RUST_ERROR, 假
  verdict 护栏全事实 expected 严格比对只拒
  不放行; 矩阵 `scripts/matrix-session-id.py`
  全量 pool=262/--quick 160 零不一致
  (CI 跑 --quick)。
- `selftest`: 37 项(JSON 解析/密钥扫描/转译/快照/额度同步含等长改动与
  生产形幂等/账本对账/文件索引含原地 append 与 tab 文件名缓存反例/
  all 合并与摘要新鲜与 --only 子集/工作空间扫描)。

## 怎么用

```bash
cd backend/core-rust
cargo build --release
./target/release/console-core selftest
./target/release/console-core snapshot ../data
./target/release/console-core translate cards.json
```

`backend/orca/refresh.py` 并行管线自动调用 quota-sync(前置单跑) /
workspace-scan / 终局 all 四段单进程: 各 lane 跑完后一次
`console-core all` 产 quota-live(复验)/ledger-live/file-index-live
(持久缓存 `backend/data/.file-index.cache`)/console-snapshot, 读取方是
console_wire 接线清单 + console-snapshot 的
`firstScreen.ledgerLive/fileIndexLive` 摘要; dashboard-live.json 由
workspace-scan + refresh.py 组装(同 dashboard.py 形状)。
quota-sync 前置单跑是依赖所迫: bot_quota/collector 必须在本轮
quota-live 落盘后才读; 终局 all 的 quota 段同源复验(逐字节相同跳写,
`--prev-fetched` 同口径, 时间戳未更新同判失败写失效态, 与早期结果
一致不双标)。snapshot_loop 持锁时终局 all 用
`--only quota,ledger,file-index` 跳过 snapshot 段不双写。
all 子文档与落盘对不上自动回退分段调用, `REFRESH_RUST_ALL=0` 退回
旧分段拓扑。quota 跳写判据是目标与应落盘文本逐字节相同(大小+mtime
不作数, 等长改动不 stale; 生产形源无 generatedAt/stale 注入后同样
可跳写)。二进制没构建时: quota-sync 与 dashboard(workspace-scan)有 Python fallback;
ledger/file-index/snapshot 无 Python fallback, 明标跳过(skipped)、产物保旧不覆盖,
refresh 汇总顶层 `skipped` 列出被跳步名、steps 里逐条带 skipped 原因, 不冒充已用 Rust。
部署须先 `cargo build --release`(PATH 含 ~/.cargo/bin), 二进制不入仓。

## 实测(2026-12-15)

1.4MB 六份数据快照: Rust 16ms, 同口径 Python 46ms;
自测 10 项全过。首版字符串解析曾是平方级(51 秒),
真测发现后已修为逐字解码——核心也要真测, 不靠语言名头。

## 实测(2026-12-18, 沙箱副本同口径)

refresh 全管线沙箱中位曾测 125.67s -> 7.15s, 但那是旧版先跑
(冷缓存)新版后跑(暖缓存)的冷对暖口径, 不是稳态倍数(刑部审续3封驳)。
如实口径: 暖机扫描本体约 5 倍(刑部复测 Python 31.71s 对 Rust
5.9~6.9s); 缓存未暖时扫描本体只有约 1.2~2 倍, workspace 约
24.8GB 大于本机内存, 页缓存装不下, 倍数随缓存状态大幅波动。
2026-12-18 交错复测(Rust/Python 交替)扫描本体原始轮次:
109.15/133.35s、27.92/56.13s、6.61/80.23s, 中位比约 2.9 倍;
同日沙箱全管线两轮 wall 20.98s/13.29s(dashboard 步占满)。
权重与 Python 版逐项一致。快照单步约 4.4~4.7ms, 本来就不是
瓶颈, 不宣称快照倍数。

## 实测(2026-12-18, all 接线)

ledger+file-index 两段: 旧两进程并行中位 7.7ms, 新单进程 all
(snapshot 段空目录丢弃)中位 8.3ms, 交错配对差中位 +1.0ms——省下
的一次进程启动(约 1.8ms)被解析 all 合并输出抵消, 墙钟基本持平,
且该 lane 藏在 dashboard 秒级耗时下, 对 refresh 总墙钟无可测影响。
合并的收益是进程数 5->4 与单次调用, 不是速度, 不宣称提速。
四段全串行对照(非 refresh 实际拓扑): 分段串行中位 19.5ms,
all 四段中位 8.9ms。

## 新增子命令(2026-12-19, Rust接线第二批路A)
- `health <w:<wakeup>|none> <age|none> [yes|no|unknown] [started0|1]
  [unconfirmed|none] [awaiting0|1] [configured|-1] [receipt_kind|none]
  [unconfirmed_bad0|1] [receipt_note0..3]`: 目标唤醒健康判定,
  生产单判定 (2026-12-19 下一批D, Python 薄壳只提取事实, 二进制
  缺失 fail-closed 受阻, `HEALTH_RUST=0` 回滚纯 Python 降级非等价);
  `health.rs assess_full` 全口径镜像 `backend/orca/health.py`
  回滚原判定 (state/blocked/startedConfirmed/label 逐项同, 矩阵
  83720 例零不一致; wakeup 带 `w:` 前缀与缺失哨兵 `none` 区分):
  等审批正常等待、未登记 configured=0、目标数未知 configured=-1、
  供给矛盾、回执 kind started/result 分 state、未确认时长供给异常)。
  旧位置参兼容(前五参位置不变), age/unconfirmed 支持浮点秒;
  扩展参缺省 awaiting=0、configured=-1(目标数未知)、receipt_kind=none、
  unconfirmed_bad=0、receipt_note=0(0无/1真实回执/2已选中查过/3不匹配)。
  输出 JSON `{state,level,blocked,startedConfirmed,label}`;
  exit 0=未受阻(exit0 不等于健康, 须看 level/state)、1=blocked、2=用法错误。
- `scan <file>`: 单文件密钥/快照扫描, 命中逐行 `行号:类别:规则`,
  末行 `hits=N`; exit 0=无命中、1=有命中或读失败拒绝放行、2=用法错误。
- `scan --batch`: stdin 逐行读路径(空行跳过, 路径含 tab 退 2),
  每文件内容命中+路径级命中(line 0)逐行输出 TSV
  `path<TAB>line<TAB>category<TAB>rule`, 末行 `hits=N files=M`;
  exit 0=无命中、1=有命中、2=用法错误、3=任一文件读失败
  (stderr 明标哪份, stdout 无 `hits=` 行, 整批拒绝不产部分结果)。
- `claim-check`: 裸跑是独占领取纯状态机探针(行为不变)。
- `claim-check --stdin`: 生产单判定(2026-12-19 补位批B 全量矩阵
  57604 例零不一致后由双判定切换)。stdin 读 JSON
  `{status,pendingApproval,fields:[[k,v],...],holder,nowUs:"<epoch微秒
  整数串>",leaseSeconds,existing:{holder,tokenHash,
  expiresAtUs:"<微秒串>"|null,reclaims}|null}`(兼容旧 now/expiresAt
  epoch 秒数), 构造 ClaimState 真 claim 一次(校验 token 用占位,
  不收真 token 只收 tokenHash, 结果不落盘; Python 薄壳提取事实+
  参数校验, 落盘唯一写者仍 Python mutate_ledger; 二进制缺失/超时/
  畸形 Python 侧 fail-closed 拒绝, CLAIM_RUST_CHECK=0 回滚纯 Python
  明标 degraded 降级非等价)。状态精确匹配不 trim(claim 口径)。
  输出 JSON `{ok:true,reclaimed}` 或 `{ok:false,error}`;
  exit 0=可领取、1=拒绝(含状态串未知/重复领取/未知不重派/暂停/待批准)、
  2=输入畸形(非 JSON/缺字段/类型不对)。
- `transition-check --stdin`: 生产单判定(2026-12-19 补位续批B
  全量矩阵零不一致后由双判定切换)。stdin 读 JSON 状态迁移判定
  (迁移表/未知出口/回执结论含暂缓类阻断/暂停全拦/终态), Python
  薄壳只提取事实; exit 0=可迁移、1=拒绝、2=输入畸形。二进制
  缺失/超时/畸形 Python 侧 fail-closed 拒绝, TRANSITION_RUST_CHECK=0
  回滚纯 Python 明标 degraded 降级非等价。
- `prepare-check --stdin`: 生产单判定(补位续批B 同上切换)。stdin
  读 JSON dispatch-prepare 判定事实(phase=pre 锁外预检含家族额度
  预检 / phase=claim 锁内复检含准备中 claim 新鲜度; 可派状态/暂停/
  领取活跃与过期(微秒 nowUs/expiresAtUs, 兼容旧秒协议)/待批准/
  kill+单日上限/绑定一致性/幂等), 输出 `{ok:true,outcome}` 或
  `{ok:false,code,precheckCodes,precheckMessages}`(阻塞文案随判定
  返回, quotaMeta/bindingsMeta 只供文案); exit 0=放行/幂等、
  1=拒绝、2=输入畸形。文件事实由 Python 提取, 真 token 不传入
  (只传 sha256), 落盘唯一写者仍 Python; PREPARE_RUST_CHECK=0
  回滚纯 Python 明标 degraded。
- `refill-check --stdin`: 生产单判定(补位续批B 同上切换)。stdin
  读 JSON refill-plan 判定事实(gap/want/池过滤排序/逐项跳过顺序
  与写锁/审查/名额占用演化), 输出 `{ok:true,gap,want,dailyLeft,
  recommend,skipped}`(skipped 含 precheckMessages 与 detail);
  exit 0=判定完成(推荐即单判定结果)、2=输入畸形。
  REFILL_RUST_CHECK=0 回滚纯 Python 明标 degraded。
- `artifact-check --stdin`: 生产单判定(2026-12-19 加速并行路2-A
  切换, 刑部有条件通过2条返工待复审)。stdin 读 JSON
  `{policy:{attachmentExtensions:[...],textPreviewExtensions:[...]},
  names:[<文件名>,...]}`, 策略 schema/取值/必需格式校验与文件名
  判定(`[\w-]{1,80}\.([A-Za-z0-9]{1,16})`, \w 为冻结码点
  白名单 `shared/orca-artifact-word-ranges.json`(Python 3.12
  re \w/Unicode 15.0 一次冻结 748 区间/137936 码点, Rust
  include_str! 内嵌、Python 读同一文件, 两侧不依赖运行时
  Unicode 分类, 高端审查 F4), 扩展名小写后须在
  attachmentExtensions 内)唯一来源 Rust; Python
  `backend/orca/artifact_policy.py` 只读
  `shared/orca-artifact-policy.json` 解析组装、非字符串与孤代理名
  事实过滤恒 False。输出 `{ok:true,attachmentExtensions,
  textPreviewExtensions,valid:[bool...]}` exit 0; 策略不合法
  `{ok:false,code:"policy-invalid",error:<原 Python 错误串>}`
  exit 1; 输入畸形 `{ok:false,code:"malformed",error}` exit 2
  (含 NaN/Infinity 字面量: Python 口径为 invalid values, Rust
  解析不收退 malformed, 明标差异, 生产导入期 fail-closed 仅
  错误串不同)。导入期依赖: `seat_files`/`mobile_download` 经
  artifact_policy 在 import 期即 spawn 本子命令, 二进制缺失/
  旧版无此子命令/超时/畸形时导入整体抛 RuntimeError
  fail-closed 不回落造绿; 部署须先 `cargo build --release`
  再部署 Python, 构建后冒烟
  `cd backend/orca && python3 -c "import seat_files, mobile_download"`
  (CI gate workflow 已加此步)。回滚 `ARTIFACT_RUST_CHECK=0`
  纯 Python 判定, 与 Rust 共读同一冻结码点表等价, 仍以
  ENGINE=python+DEGRADED=True 明标降级, 只许限时应急、恢复
  后切回。仓内全量矩阵 `python3 scripts/matrix-artifact-
  policy.py` 任意 Python 版本应 exit 0(CI 跑 --quick 抽样
  档守卫漂移), 改表须同步两侧计数/sha 锚并重跑全量。
- `snapshot-check --stdin` / `quota-evidence-check --stdin`: 生产单判定
  (2026-12-19 加速Rust续切换, 待刑部审)。前者 snapshot_guard
  validate_snapshot 判定 (seq 单调/生成时刻倒退/心跳新鲜, 含
  bool seq、心跳银行家舍入、类型错误原口径), 后者 quota_evidence
  route_evidence/freshness 判定 (新鲜度/provider 行/各厂家车道/
  低额度/未知, remainPct 保 int/float 类型)。Python 薄壳只提取事实
  (ISO 时间解析、env max_age、now/reset/expires 时间事实、数值标签),
  stamp/next_seq/age_seconds/max_age/reset_instant/read_json 留 Python。
  二进制缺失/超时/畸形 fail-closed (快照拒收、额度 unknown),
  回滚 `SNAPSHOT_RUST_CHECK=0`/`QUOTA_EVIDENCE_RUST_CHECK=0` 纯 Python
  降级非等价明标。仓内矩阵 `scripts/matrix-guard-evidence.py`
  全量 88100 例零不一致, CI 跑 --quick。
- `bot-quota-check --stdin`: 生产单判定(2026-12-19 加速Rust3切换,
  待刑部审)。bot_quota.evaluate 席位判定核(每席 status/routeStatus
  合并/fallback_candidate 候选选择/alerts 文案/truth 透传且
  boundProvider 恒 None 不升级)唯一来源 Rust 新模块
  `src/bot_quota.rs`; Python `backend/hud/bot_quota.py` 只提取事实
  (registry/index/quota/truth 查找、route_evidence 结果、
  binding_problem、funding、stale_reason、时间)并组装顶层投影。
  事实值编码保类型/键序(int/float 标签、tuple/dict 标记对),
  KeyError/TypeError 原异常口径保留。二进制缺失/超时/畸形
  fail-closed(stale 明标+席位 status=unavailable+
  engine=rust-unavailable, 不出候选/alert), 回滚
  `BOT_QUOTA_RUST_CHECK=0` 纯 Python 原判定降级非等价明标
  (engine=python-degraded)。仓内矩阵 `scripts/matrix-bot-quota.py`
  全量 48355 例零不一致(无绑定/单多路由/stale/routeStatus/
  metered_disabled/quota 各状态/fallback 同 provider 跳过/truth
  透传/alerts 文案/真输入全输出/失败关闭探针), CI 跑 --quick。
- `goal-contract-check --stdin`: 生产单判定(2026-12-19 加速Rust4切换,
  GLM 两路真派后额度 429 耗尽至 2026-12-20 11:08:50, GLM 原文段
  保留、主体工部补写明标非 GLM; 刑部有条件通过 2 条返工待复审)。
  goal_contract 纯判定(validate/allows_subscription/accepted/
  repair_due/manual_repair_due)唯一来源 Rust 模块
  `src/goal_contract.rs`; Python `backend/channels/goal_contract.py`
  只提取 permits 允许对与保类型编码(int/float 标签、tuple/dict
  标记对、超 digit 上限大整数分块保真), digest 与 store 依赖函数
  留 Python。validate 的 ok 值恒为 true, false 按 malformed
  fail-closed; 二进制缺失/超时/畸形 validate 抛 ValueError、其余
  返回 False, 不回落造绿; 回滚 `GOAL_CONTRACT_RUST_CHECK=0` 纯
  Python 原判定降级非等价明标。仓内矩阵
  `scripts/matrix-goal-contract.py` 全量 6307 例零不一致
  (digest 明标 EXCLUDED 未迁, oracle 走 Python 原判定不自比),
  CI 在 cargo build 后跑 --quick 303 例, 二进制缺失/未接通
  SKIP 明标且非零退出硬失败。
