// ============================================================
// 占位数据接口 —— 这是整个前端壳唯一的数据入口。
//
// 现在所有数据都是下面写的示例（总指挥、示例甲/乙/丙/丁、群负责人），
// 不连任何服务器、没有密钥。所有写操作只改本页内存状态：
// 能点、能看、能改，刷新页面即清零回到示例初始态。
//
// 未真通项在示例里明标未接：ACP 协议、飞书、WebRTC 远程直连、
// 费用真账、Orca 编排——点它们只会看到「未接」说明，不冒充已通。
//
// 想接真数据：把每个函数换成你自己的 fetch 即可，返回形状
// 照示例字段写（与原版 server actions 的返回形状一致）。
// 页面代码（App.tsx）不用动。改示例内容直接改下面数据。
// ============================================================

// 页面用 ApiResponse<typeof api, "方法名"> 推导类型；
// 独立壳里放宽为 any，改数据形状时不用先改类型。
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type ApiResponse<_T = unknown, _K extends string = string> = any;

// 灵光（botbridge）快照：仓内这份是手写示例（演示形状，非真实运行记录）；真实链路由 bridge 落盘生成，产物属私人数据不入库。
import { LINGGUANG } from "./lingguang.generated";
import { DASHBOARD_SNAPSHOT } from "./dashboard.generated";
const LG = (key: string): Any[] =>
  LINGGUANG && Array.isArray(LINGGUANG[key]) ? LINGGUANG[key] : [];
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

const now = () => new Date().toISOString();
const minsAgo = (m: number) => new Date(Date.now() - m * 60000).toISOString();
const hoursAgo = (h: number) => minsAgo(h * 60);
let seq = 1000;
const nextId = (p: string) => `${p}-demo-${++seq}`;
const ok = (extra: Any = {}) =>
  Promise.resolve({ ok: true, message: "示例接口：已记在本页内存，刷新清零，未发往任何服务器。", ...extra });

// ---------- 示例成员 ----------
// 小总 = 总指挥；示例甲是示例工程群的群负责人。
const MEMBERS = [
  { name: "小总", seat: 1, fn: "总指挥", model: "示例模型·总指挥档", effort: "高", role: "总指挥", task: "盯全局、派活、汇总", thinking: "示例：先看等拍板的事，再看谁卡住了。", mins: 1 },
  { name: "示例甲", seat: 2, fn: "前端", model: "示例模型·前端档", effort: "中", role: "群负责人", task: "示例任务：改顶部小按钮", thinking: "示例：按钮改小一号，触控区保持够大。", mins: 2 },
  { name: "示例乙", seat: 3, fn: "审查", model: "示例模型·审查档", effort: "高", role: "审查", task: "示例任务：等你拍板的事", thinking: "示例：两个方案的代价都列出来了，等拍板。", mins: 6 },
  { name: "示例丙", seat: 4, fn: "后端", model: "示例模型·后端档", effort: "中", role: "后端", task: "示例任务：队列投递修复", thinking: "示例：失败重试先看队列里那条。", mins: 14 },
  { name: "示例丁", seat: 5, fn: "测试", model: "示例模型·测试档", effort: "中", role: "测试", task: "示例任务：真机回归清单", thinking: "示例：清单列好了，等新版出来跑。", mins: 45 },
];
const memberOf = (name: string) => MEMBERS.find((m) => m.name === name);
const roomMember = (name: string) => {
  const m = memberOf(name);
  return { key: name, cn: name, fn: m?.fn ?? "", model: m?.model ?? "示例模型", effort: m?.effort ?? "中", latest: m?.thinking ?? "" };
};

// ---------- 示例任务 ----------
const task = (id: string, title: string, status: string, owner: string, line: string, extra: Any = {}) => ({
  id, title, status, owner, reviewer: "示例乙", dependsOn: [], writePaths: ["example/src/"],
  acceptance: "示例验收标准：在 src/api.ts 里改占位数据。",
  evidence: "", testCommands: ["npm run build"], statusNote: "", lastActivityAt: minsAgo(3),
  branch: "example-branch", worktree: "example-worktree", filesModified: ["example/src/App.tsx"],
  diffSummary: "示例改动摘要", previewUrl: "", line, ...extra,
});

// ---------- 本页内存状态（刷新清零） ----------
const state: Any = {
  tasks: [
    task("demo-1", "示例任务：改顶部小按钮", "RUNNING", "示例甲", "console"),
    task("demo-2", "示例任务：等你拍板的事", "待拍板", "示例乙", "demo-project", { statusNote: "示例：两个方案等你选，选完继续。" }),
    task("demo-3", "示例任务：已经做完的", "DONE", "示例甲", "console", { evidence: "示例证据：构建通过，截图在示例报告里。" }),
    task("demo-4", "示例任务：排队等派的", "READY", "", "infra"),
    task("demo-5", "示例任务：卡住等处置的", "FAILED", "示例丙", "infra", { statusNote: "示例：投递失败两次，等处置（恢复/改派/取消）。", lastActivityAt: hoursAgo(2) }),
    task("demo-6", "示例任务：验收中的", "VERIFYING", "示例丁", "egi"),
    task("demo-7", "示例任务：停滞等输入的", "停滞/待输入", "示例丙", "stream", { lastActivityAt: hoursAgo(5) }),
    task("demo-8", "示例任务：被前置挡住的", "BLOCKED", "小总", "k3", { dependsOn: ["demo-2"] }),
  ],
  decisions: [] as Any[],
  inbox: [
    {
      id: "inbox-demo-1", text: "这是示例对话。发一句话试试，只会得到示例回复。",
      contextName: "", contextSeat: 0, contextFn: "", contextModel: "", contextEffort: "", contextLatest: "",
      status: "replied", reply: "示例回复：这是前端壳，接上真数据后这里换成总指挥的真回复。状态只存在本页内存，刷新清零。",
      error: "", createdAt: minsAgo(6), updatedAt: minsAgo(6), repliedAt: minsAgo(5),
    },
  ],
  prefs: { title: "", density: "cozy", fontScale: "m", bots: {} },
  reactions: {} as Record<string, string>,
  rooms: [
    {
      id: "room-demo-group", kind: "cluster", title: "示例工程群",
      members: ["小总", "示例甲", "示例乙", "示例丙"].map(roomMember),
      memory: "示例群记忆：群负责人是示例甲，没 @ 人时由他接话派活。",
      todos: [{ text: "示例待办：顶部小按钮改完截图", done: false }, { text: "示例待办：队列失败条目处置", done: true }],
      leadKey: "示例甲", leadCn: "示例甲", parentRoomId: "", branchFromMessageId: "", updatedAt: minsAgo(4),
    },
    {
      id: "room-demo-topic", kind: "custom", title: "示例专题群",
      members: ["示例乙", "示例丁"].map(roomMember),
      memory: "示例群记忆：只聊验收清单。",
      todos: [], leadKey: "示例乙", leadCn: "示例乙", parentRoomId: "", branchFromMessageId: "", updatedAt: minsAgo(30),
    },
  ],
  roomMessages: [] as Any[],
  awards: [
    { id: "award-demo-1", botKey: "示例甲", botCn: "示例甲", kind: "medal", medal: "qiaosi", points: 0, reason: "示例授勋：顶部按钮改得克制", createdAt: hoursAgo(3) },
    { id: "award-demo-2", botKey: "示例乙", botCn: "示例乙", kind: "points", medal: "", points: 5, reason: "示例加分：方案代价列得清楚", createdAt: hoursAgo(2) },
  ],
  queue: [] as Any[],
  routines: [
    { id: "routine-demo-1", botKey: "小总", botCn: "小总", title: "示例例程：晨间汇总", instruction: "示例：汇总昨天做完、今天要派、等拍板的事，发到聊天页。", scheduleKind: "daily", timeOfDay: "09:00", dayOfWeek: 1, intervalHours: 24, budget: "示例预算：只用免费档", enabled: true, lastRunAt: hoursAgo(5), lastStatus: "示例：已跑完", nextRunAt: minsAgo(-600), runCount: 3, resultTarget: "聊天页", missed: false },
    { id: "routine-demo-2", botKey: "示例甲", botCn: "示例甲", title: "示例例程：额度巡检", instruction: "示例：查各平台额度，低于两成提醒。费用真账未接，示例里只演示形状。", scheduleKind: "interval", timeOfDay: "09:00", dayOfWeek: 1, intervalHours: 6, budget: "示例预算：零花费", enabled: false, lastRunAt: "", lastStatus: "", nextRunAt: "", runCount: 0, resultTarget: "", missed: false },
  ],
  templates: [
    { id: "tpl-demo-1", title: "示例模板：派活一句话", body: "示例：把这件事做完，证据贴回来，卡住就说卡在哪。", source: "preset", updatedAt: hoursAgo(24) },
    { id: "tpl-demo-2", title: "示例模板：验收清单", body: "示例：打开页面、点关键按钮、看结果对不对，三步写清。", source: "mine", updatedAt: hoursAgo(12) },
  ],
  dailyReports: [
    { date: new Date().toISOString().slice(0, 10), generatedAt: minsAgo(90), headline: "示例日报：做完一件、等拍板一件、卡住一件。", done: ["示例任务：已经做完的"], anomalies: ["示例任务：卡住等处置的（投递失败）"], gates: ["示例任务：等你拍板的事"], pending: ["示例任务：排队等派的"], costs: ["费用真账未接，示例不记数"] },
  ],
  feishu: { status: "unbound", hasAppId: false, hasAppSecret: false, hasChatId: false, groupName: "", responderCn: "小总", draft: "" },
  handoffs: [
    { id: "handoff-demo-1", roomId: "room-demo-group", fromCn: "示例甲", toCn: "示例乙", goal: "示例交接：顶部小按钮改完请审查", done: "示例：按钮已改小，构建过", files: "example/src/App.tsx", openQuestions: "示例：触控区够不够大", evidence: "示例：构建输出", nextStep: "示例乙看截图给结论", kind: "handoff", status: "sent", queueId: "", createdAt: minsAgo(20) },
  ],
  approvals: [
    { id: "approval-demo-1", kind: "permission", agent: "示例甲", toolName: "示例工具", summary: "示例审批：要改一个示例文件", detail: "示例详情：这张卡演示处置审批的样子，批/拒只改本页内存。", cwd: "example/", answerable: true, answerHow: "示例：在卡上点允许或拒绝", plan: "", partial: false, createdAtMs: Date.now() - 5 * 60000, expiresAtMs: Date.now() + 55 * 60000, questions: [{ question: "示例问题：按哪个方案改？", options: ["方案甲（小改）", "方案乙（重做）"] }] },
  ],
  approvalHistory: [
    { id: "approval-demo-0", kind: "permission", agent: "示例丙", summary: "示例历史审批：已处理", decisionKind: "allow", approver: "小总", settledAtMs: Date.now() - 3600000 },
  ],
  dispositions: [] as Any[],
  contextPolicy: { autoCompact: true, thresholdTokens: 200000, thresholdPct: 80, archiveIdleHours: 72 },
  contextPolicyUpdatedAt: hoursAgo(4),
  contextDecisions: [] as Any[],
  contextApprovals: [
    { id: "ctx-approval-demo-1", agent: "示例甲", sessionId: "session-demo-jia", title: "示例会话：前端长对话", contextTokens: 186000, estAfterTokens: 42000, estCostUsd: 0, note: "示例压缩审批：上下文接近上限，批了就压缩、跳过就先不动。只改本页内存。", status: "pending", decision: "", decidedAt: "", decisionSynced: false },
  ],
  contextLog: [
    { at: hoursAgo(8), agent: "示例乙", sessionId: "session-demo-yi", approvalId: "", title: "示例会话：审查长对话", beforeTokens: 172000, afterTokens: 38000, trigger: "auto", result: "示例：自动压缩完成", event: "compacted", idleHours: 0 },
  ],
  memoryAudit: [
    { id: "mem-demo-1", who: "小总", action: "saved", detail: "示例记忆：群负责人没 @ 人时接话派活", reversible: true, undone: false, createdAt: hoursAgo(6) },
    { id: "mem-demo-2", who: "示例甲", action: "updated", detail: "示例记忆：顶部按钮触控区不小于 48px", reversible: true, undone: false, createdAt: hoursAgo(3) },
    { id: "mem-demo-3", who: "示例乙", action: "forgotten", detail: "示例记忆：旧的示例说法已作废", reversible: false, undone: false, createdAt: hoursAgo(1) },
  ],
  profiles: {} as Record<string, Any>,
  fileTransfers: [
    { id: "file-demo-1", fromCn: "示例甲", toCn: "示例乙", path: "example/src/App.tsx", note: "示例文件互发：请评审顶部按钮改动", status: "sent", review: "", reviewer: "", createdAt: minsAgo(18) },
    { id: "file-demo-2", fromCn: "示例丙", toCn: "示例丁", path: "example/queue-notes.md", note: "示例：队列失败复盘", status: "reviewed", review: "示例评审：结论清楚，可以按这个修", reviewer: "示例丁", createdAt: hoursAgo(2) },
  ],
  browserAuth: [{ name: "示例甲", grantedBy: "小总", createdAt: hoursAgo(9) }],
  browserOps: [
    { id: "bop-demo-1", actor: "示例甲", op: "打开页面", detail: "示例浏览器操作记录（未接真浏览器事件源）", ok: true, createdAt: minsAgo(25) },
  ],
  skillsDisk: [
    { slug: "example-skill", title: "示例技能", description: "示例：演示技能库形状，未接真磁盘", enabled: true, hasBackup: true, mtimeMs: Date.now() - 86400000 },
  ],
  skillHistory: [{ ts: hoursAgo(24), op: "install", slug: "example-skill", note: "示例记录" }],
  costRows: [
    { ts: hoursAgo(7), who: "示例甲", model: "示例模型·前端档", channel: "subscription", usd: 0, taskId: "demo-1", note: "示例账行：费用真账未接，不记真数" },
  ],
  events: [
    { seq: 1, kind: "task", summary: "示例事件：示例任务开始", source: "示例", createdAt: minsAgo(40) },
    { seq: 2, kind: "message", summary: "示例事件：群里发了新消息", source: "示例", createdAt: minsAgo(15) },
    { seq: 3, kind: "queue", summary: "示例事件：一条投递失败，等处置", source: "示例", createdAt: minsAgo(8) },
  ],
};

const roomMsg = (id: string, roomId: string, fromKind: string, fromCn: string, text: string, mins: number, extra: Any = {}) => ({
  id, roomId, parentId: "", fromKind, fromKey: fromCn, fromCn, text, mentions: [],
  status: "replied", error: "", createdAt: minsAgo(mins), updatedAt: minsAgo(mins),
  replyMode: "admin", queueStatus: "", queueTo: "", queueError: "", ...extra,
});
state.roomMessages = [
  roomMsg("rm-demo-1", "room-demo-group", "bot", "示例甲", "示例群消息：我是群负责人，没 @ 人时我接话派活。顶部小按钮我先改，改完贴截图。", 26),
  roomMsg("rm-demo-2", "room-demo-group", "bot", "示例乙", "示例：等拍板那件两个方案都列好了，代价写在任务卡里。", 19),
  roomMsg("rm-demo-3", "room-demo-group", "chief", "小总", "示例：收到。卡住那件先处置，别让它一直挂着。", 12),
  roomMsg("rm-demo-4", "room-demo-group", "user", "我", "示例：好，群里就按这个节奏走。", 9),
  roomMsg("rm-demo-5", "room-demo-topic", "bot", "示例丁", "示例专题群：验收清单列好了，等新版。", 30),
  roomMsg("rm-demo-6", "room-demo-topic", "bot", "示例乙", "示例：清单我看过，没问题。", 28),
];

const queueEntry = (id: string, from: string, to: string, text: string, status: string, mins: number, extra: Any = {}) => ({
  id, to, from, text, replyTo: "", status, error: "", priority: 0, roomStatus: "",
  // outbox 五态账：queued/sending/delivered/failed/dead（paused/cancelled 是用户处置）。
  attempts: 0, maxAttempts: 5, nextAttemptAt: "", deliveredAt: "",
  readAt: "", roomId: "", roomMessageId: "", createdAt: minsAgo(mins), updatedAt: minsAgo(mins), ...extra,
});
state.queue = [
  queueEntry("queue-demo-1", "小总", "示例甲", "示例队列：顶部小按钮改完把截图发回来。", "queued", 4),
  queueEntry("queue-demo-2", "示例甲", "示例乙", "示例互发：按钮改好了，请审查。", "delivered", 16, { readAt: minsAgo(14) }),
  queueEntry("queue-demo-3", "小总", "示例丙", "示例队列：队列投递失败那条先复盘。", "failed", 8, { error: "示例失败：投递通道未接真服务，点重试只改本页状态。" }),
  queueEntry("queue-demo-4", "示例乙", "示例丁", "示例互发超限：等你放行再投递。", "paused", 6, { error: "待我定：互发超限，等放行（示例）" }),
  queueEntry("queue-demo-5", "小总", "示例丁", "示例队列：投递员正在送这条。", "sending", 1, { attempts: 1 }),
  queueEntry("queue-demo-6", "小总", "示例丙", "示例死信：试满 5 次没送到，等你点死信重投。", "dead", 30, { attempts: 5, error: "示例：投递通道未接真服务" }),
];

const pushEvent = (kind: string, summary: string) => {
  const seqNo = (state.events[state.events.length - 1]?.seq ?? 0) + 1;
  state.events.push({ seq: seqNo, kind, summary, source: "示例", createdAt: now() });
};

// ---------- 实时搜查（realtime_watch 状态） ----------
// 真数据由后端 backend/collector/realtime_search.py 读 realtime_watch 的
// state.json / events.jsonl / sources.json 后写成 realtime-search-live.json，
// 前端从同源地址读；读不到就明显示例，不冒充真数据。
const REALTIME_SEARCH_URL = "/realtime-search-live.json";
const REALTIME_DEMO = {
  schema: "console-realtime-search/v1",
  generatedAt: minsAgo(1),
  stateDir: "example/realtime-search",
  daemon: { running: true, pid: 0, startedAt: hoursAgo(2), logAgeSec: 30 },
  seq: 3,
  pending: 1,
  counts: { sources: 3, ok: 1, noChange: 1, errors: 1, newEntries: 1, pageChanges: 1, hubPushes: 1 },
  eventsTotal: 3,
  eventsShown: 3,
  lastCheckedAt: minsAgo(2),
  lastCheckedAgeSec: 120,
  sources: [
    { name: "示例源·发布说明", url: "https://example.com/releases.atom", type: "feed", interval: 600, status: "ok", rawStatus: "ok", lastCheckedAt: minsAgo(2), lastCheckedAgeSec: 120, items: 10, fails: 0, lastError: "", hub: "", nextCheckAt: minsAgo(-8), baseline: true, stale: false, latestEventAt: minsAgo(8), latestEventTitle: "示例：v2.4.0 修好队列重试" },
    { name: "示例源·页面监控", url: "https://example.com/price", type: "page", interval: 600, status: "nochange", rawStatus: "304", lastCheckedAt: minsAgo(3), lastCheckedAgeSec: 180, items: 0, fails: 0, lastError: "", hub: "", nextCheckAt: minsAgo(-7), baseline: false, stale: false, latestEventAt: minsAgo(15), latestEventTitle: "页面变化" },
    { name: "示例源·会失败的地址", url: "https://example.com/broken", type: "feed", interval: 600, status: "error", rawStatus: "", lastCheckedAt: hoursAgo(1), lastCheckedAgeSec: 3600, items: 0, fails: 2, lastError: "示例：HTTP 404", hub: "", nextCheckAt: minsAgo(-5), baseline: false, stale: true, latestEventAt: "", latestEventTitle: "" },
  ],
  events: [
    { seq: 1, at: minsAgo(20), source: "示例源·推送", sourceUrl: "https://example.com/feed", kind: "hub_push", title: "示例：推送到达，新文章已收", link: "https://example.com/post/1", updated: "", summaryLen: 0, diff: "" },
    { seq: 2, at: minsAgo(15), source: "示例源·页面监控", sourceUrl: "https://example.com/price", kind: "page_changed", title: "页面变化", link: "https://example.com/price", updated: "", summaryLen: 0, diff: "--- before\n+++ after\n-旧价格 $12\n+新价格 $10" },
    { seq: 3, at: minsAgo(8), source: "示例源·发布说明", sourceUrl: "https://example.com/releases.atom", kind: "new_entry", title: "示例：v2.4.0 修好队列重试", link: "https://example.com/releases/2.4.0", updated: "", summaryLen: 120, diff: "" },
  ],
  errors: [{ source: "示例源·会失败的地址", error: "示例：HTTP 404" }],
};


// ---------- 三省六部（调度管家制度） ----------
// 真数据由 backend/collector/sansheng.py 读账本写 sansheng-live.json；
// 读不到回示例并明标，不冒充。
const SANSHENG_URL = "/sansheng-live.json";
const SANSHENG_DEMO = {
  schema: "console-sansheng/v1", generatedAt: minsAgo(1), demo: true, stuckMin: 30,
  roles: [
    { role: "绽", duty: "定方向、验收", who: "绽" },
    { role: "太子", duty: "分拣：小事自动办，大事建任务写清验收", who: "程序规则 + Muse 判断" },
    { role: "中书", duty: "规划判断，不亲力亲为", who: "Muse" },
    { role: "门下", duty: "独立审方案，封驳带理由；作者不自审", who: "Claude Opus 5.5" },
    { role: "尚书", duty: "调度管家：派活催活查落盘、卡住换人、额度分配、更新记录入仓库", who: "程序巡检 + GLM-5.3 处理异常" },
  ],
  departments: [
    { dept: "工部", duty: "前端、界面、动画、排版落地", who: "MiniMax M4" },
    { dept: "兵部", duty: "最难架构、核心研发，只许愿不定形", who: "GPT-6.3 Astra" },
    { dept: "户部", duty: "费用账、额度读数、每日查余额、超限立刻报", who: "账本程序 + GLM-5.3 核对" },
    { dept: "吏部", duty: "名册、职能统计、奖惩榜、履历更新", who: "SubQ Savant 1.4 Free 整理 + Muse 定稿" },
    { dept: "礼部", duty: "文档、文本、审计报告", who: "Gemini" },
    { dept: "刑部", duty: "审成品：密钥、权限、未真通明标、逐文件验", who: "门下轮换（Opus 主、Sonnet 副）" },
  ],
  stages: [
    { key: "triage", label: "太子分拣", count: 0 }, { key: "planning", label: "中书规划", count: 1 },
    { key: "review", label: "门下审查", count: 1 }, { key: "dispatch", label: "尚书派发", count: 0 },
    { key: "executing", label: "六部执行", count: 1 }, { key: "acceptance", label: "验收", count: 0 },
    { key: "done", label: "已完成", count: 0 },
  ],
  tasks: [
    { id: "demo-1", title: "示例：控制台三省六部看板", stage: "executing", dept: "工部", who: "MiniMax M4", lastActivityAt: minsAgo(2), rejections: [] },
    { id: "demo-2", title: "示例：后端巡检优化", stage: "review", dept: "兵部", who: "Claude Opus 5.5", lastActivityAt: minsAgo(5), rejections: [{ reason: "示例封驳：没真测证据，退回补", at: minsAgo(9) }] },
    { id: "demo-3", title: "示例：费用账本核对", stage: "planning", dept: "户部", who: "Muse", lastActivityAt: minsAgo(12), rejections: [] },
  ],
  rejections: [{ task: "示例：后端巡检优化", reason: "示例封驳：没真测证据，退回补", at: minsAgo(9) }],
  patrol: [],
};

// ---------- 自动记分账本（score-ledger.json） ----------
// 真链路：执行者回执落盘 backend/data/receipts/ → backend/collector/score_ledger.py
// 自动记分写 score-ledger.json（含 gate-dispatch.py 拦派活违规的 gate_violation 扣分），
// backend/orca/refresh.py 每轮刷新、backend/hud/publish_web.py 发布同源。
// 读不到不编自动分：奖惩榜只回亲授/示例记录并明标未接通。
const SCORE_LEDGER_URL = "/score-ledger.json";

// ---------- 通道类型台账（bot-quota-live.json v2） ----------
// 真数据由 backend/hud/bot_quota.py 产出：每条通道标类型（API密钥壳=填key即用/
// 账号订阅=需登录账号）、当前状态（真测可用/没登录/密钥失效/无额度/待注册/未核验）
// 与操作入口（去哪登录/填key/换钥匙）。前端从同源读 /bot-quota-live.json；
// 读不到只明标未接通，通道状态是真测事实，不备示例假数。
const BOT_QUOTA_URL = "/bot-quota-live.json";
export type ChannelLedgerRow = {
  provider: string;
  label: string;
  channelTypeLabel: string;
  statusLabel: string;
  weekRemainPct: number | null;
  statusBasis: string;
  quotaRead: string;
  flags: string[];
  action: { login: string; fillKey: string; rotateKey: string };
  note: string;
};
export type ChannelLedger = {
  wired: boolean;
  checkedAt: string;
  stale: boolean;
  staleReason: string;
  readError?: string;
  typeLabels: Record<string, string>;
  statusLabels: Record<string, string>;
  channels: ChannelLedgerRow[];
};
const CHANNEL_LEDGER_EMPTY: ChannelLedger = {
  wired: false, checkedAt: "", stale: false, staleReason: "",
  typeLabels: {}, statusLabels: {}, channels: [],
};

// ---------- 示例快照（getLiveState 的 snapshot） ----------
const msg = (id: string, from: string, to: string, text: string, mins: number) => {
  const f = memberOf(from);
  return {
    id, time: minsAgo(mins), from, to, kind: "消息", text, taskId: "", causedBy: "",
    evidence: "", source: "示例数据", fn: f?.fn ?? "", model: f?.model ?? "示例模型",
    effort: f?.effort ?? "中", seat: f?.seat ?? 0, toSeat: memberOf(to)?.seat ?? 0,
  };
};
const SNAP_MESSAGES = [
  msg("m-demo-1", "示例甲", "小总", "示例：顶部大标题已经去掉，内容直接顶上来，屏幕小也看得见。", 22),
  msg("m-demo-2", "小总", "示例甲", "示例：收到。气泡记住：对方靠左、自己靠右，不许居中。", 20),
  msg("m-demo-3", "示例乙", "小总", "示例：底栏恰好五个：聊天、待我定、任务、谁在干、更多。", 17),
  msg("m-demo-4", "小总", "示例丙", "示例：队列失败那条先复盘，处置卡在任务页能点。", 11),
  msg("m-demo-5", "示例丙", "小总", "示例：复盘写好了，文件互发给示例丁评审。", 7),
  msg("m-demo-6", "示例丁", "示例乙", "示例：验收清单列好了，等新版出来跑。", 5),
];

function buildSnapshot(): Any {
  const costByPerson = new Map<string, number>();
  for (const r of state.costRows) costByPerson.set(r.who, (costByPerson.get(r.who) ?? 0) + r.usd);
  const base: Any = {
    updated: now(), heartbeat: now(),
    tasks: [...state.tasks, ...LG("tasks")],
    agents: [
      ...MEMBERS.map((m) => ({
        legion: m.name, role: m.role, fn: m.fn, model: m.model, effort: m.effort,
        status: "RUNNING", task: m.task, thinking: m.thinking, updatedAt: minsAgo(m.mins), seat: m.seat,
      })),
      ...LG("agents"),
    ],
    events: [
      ...LG("events"),
      { time: minsAgo(8), text: "示例事件：一条投递失败，等处置。" },
      { time: minsAgo(15), text: "示例事件：群里发了新消息，群负责人已接话。" },
      { time: minsAgo(40), text: "示例事件：控制台壳已打开，数据来自 src/api.ts 示例，刷新清零。" },
    ],
    messages: [...LG("messages"), ...SNAP_MESSAGES],
    budget: {
      // 预算口径为占位示例值，不是任何人的真实红线；接真账后由使用方自己配置。
      relayUsd: null, priceCapOutputUsdPerM: 0, spendCapPct: 50,
      compliant: ["示例模型·免费档", "示例模型·订阅档"], banned: ["示例：超价模型不用"],
    },
    roles: [
      { role: "总指挥", assignee: "小总（示例）" },
      { role: "群负责人", assignee: "示例甲（示例工程群）" },
      { role: "审查", assignee: "示例乙" },
    ],
    ledger: [
      { item: "示例中转站余额", budget: "未接", used: "费用真账未接，示例不记数", alert: "接真账后才显示" },
      { item: "示例订阅", budget: "示例", used: "示例", alert: "—" },
    ],
    patrol: {
      at: minsAgo(1), healed: [],
      lines: ["collector", "quota", "orca", "infra", "cost", "context", "queue", "backup", "sse"].map((key) => ({
        key, ok: key !== "sse", lastError: key === "sse" ? "示例壳未接推送服务" : "",
      })),
    },
    notes: ["这是示例数据说明：全部状态只在本页内存，刷新清零。改 src/api.ts 换成你的真接口。"],
    opportunities: ["示例机会：把示例接口换成真接口"],
    routes: MEMBERS.map((m) => ({
      name: m.name, fn: m.fn, model: m.model, effort: m.effort,
      nodes: SNAP_MESSAGES.filter((x) => x.from === m.name).map((x) => ({
        time: x.time, kind: x.kind, to: x.to, text: x.text, causedBy: "", evidence: "",
      })),
    })),
    agentMeta: MEMBERS.map((m) => ({ name: m.name, fn: m.fn, model: m.model, effort: m.effort, seat: m.seat })),
    orca: {
      connected: false, note: "示例壳未接 Orca 编排（未真通），下面是示例形状", readAt: "",
      serverRunning: null, runCount: -1, messageCount: -1, terminalCount: -1,
      sixLines: [
        { line: "demo-project", name: "示例主线", status: "示例：进行中", completedAt: "" },
        { line: "console", name: "工程控制台", status: "示例：进行中", completedAt: "" },
        { line: "infra", name: "基础设施", status: "示例：等处置", completedAt: "" },
      ],
      liveReadAt: "", liveServerRunning: null, tasks: [],
      gates: [
        { id: "gate-demo-1", taskId: "demo-2", question: "示例决策门（未接真 Orca）：等拍板那件选哪个方案？", options: ["方案甲（小改）", "方案乙（重做）"], status: "pending", resolution: "", createdAt: minsAgo(30) },
      ],
    },
    git: {
      readAt: minsAgo(10),
      repos: [
        { key: "demo-project-copy", name: "示例主线", pathLabel: "example/demo-project", exists: true, isRepo: true, branch: "example-branch", dirty: 2, lastCommit: "示例提交：改顶部小按钮", branches: ["example-branch", "main"], unmerged: [], worktrees: [{ pathLabel: "example/demo-project-wt", branch: "example-branch", head: "demo000", dirty: 1 }] },
        { key: "console", name: "工程控制台", pathLabel: "example/console", exists: true, isRepo: true, branch: "main", dirty: 0, lastCommit: "示例提交：同步前端壳", branches: ["main"], unmerged: [], worktrees: [] },
        { key: "infra-demo", name: "基础设施", pathLabel: "example/infra", exists: true, isRepo: false, branch: "", dirty: -1, lastCommit: "", branches: [], unmerged: [], worktrees: [] },
      ],
    },
    institution: {
      readAt: minsAgo(60),
      text: "# 示例工程制度\n\n这是示例制度文本，演示形状。\n\n- 群负责人没 @ 人时接话派活。\n- 卡住的任务进处置卡：恢复、改派、取消三选一。\n- 未接的通道明标未接，不冒充已通。\n",
    },
    quota: {
      fetchedAt: minsAgo(12), source: "示例额度（未接真额度）",
      providers: [
        { provider: "example", label: "示例平台", ok: true, level: "示例档", lanes: [{ model: "示例模型", remain5hPct: 82, remainWeekPct: 64 }], windows: [{ label: "5小时窗", used: 18, total: 100, remaining: 82, usedPct: 18, nextResetAt: "" }] },
      ],
      pending: [
        { provider: "acp", label: "ACP", note: "未接：ACP 协议还没接通，示例不探真进程" },
        { provider: "feishu", label: "飞书", note: "未接：飞书还没绑定，示例不会往飞书发任何东西" },
        { provider: "webrtc", label: "WebRTC 直连", note: "未接：远程直连待配对，示例不冒充直连" },
        { provider: "cost", label: "费用真账", note: "未接：费用真账没接，示例数字不作数" },
      ],
    },
    costs: {
      checkedAt: "", source: "示例（费用真账未接）", balanceUsd: null,
      balanceNote: "费用真账未接，余额不显示", budgetText: "示例预算",
      todaySpentUsd: null, todayNote: "费用真账未接", monthSpentUsd: null, monthNote: "费用真账未接",
      daily: [], models: [
        { name: "示例模型·订阅档", channel: "订阅", status: "示例", priceInUsdPerM: null, priceOutUsdPerM: null, priceNote: "示例价", usageText: "示例用量", calls: null, tokensText: "", window: "", spentUsd: null, spentNote: "费用真账未接", spentDate: "", remainText: "示例剩余", resetText: "", detail: "示例行，演示费用形状" },
      ],
      subscriptions: [{ name: "示例订阅", monthlyText: "示例月费", state: "待核对" }],
    },
    infra: {
      generatedAt: minsAgo(9), source: "示例基础设施数据",
      todos: [
        { title: "示例待办：控制台真机验收", owner: "我", status: "open", lastActivity: "12分钟前", dispatchTo: "等拍板", model: "", reason: "", fallback: [], filtered: ["需我拍板，不自动派（示例）"], free: false },
        { title: "示例待办：索引核对", owner: "示例丁", status: "open", lastActivity: "3分钟前", dispatchTo: "示例丁", model: "示例模型·测试档", reason: "示例：免费档够用", fallback: ["示例模型·订阅档"], filtered: [], free: true },
      ],
      reminder: { count: 2, line: "示例提醒：1 件等拍板、1 条投递失败等处置", quotaAlerts: ["示例额度提醒：费用真账未接"], quotaAt: minsAgo(12) },
      freeCount: 1, freeNote: "示例：免费档够用的活先派免费",
      evolution: {
        scores: [{ who: "小总", points: 12 }, { who: "示例甲", points: 8 }],
        recent: [{ ts: hoursAgo(3), kind: "verify", who: "示例甲", text: "示例进化记录：改完先构建再报", points: 5 }],
      },
      rules: [{ rule: "示例规则：未接的通道明标未接", recurrences: 1, promoted: true }],
    },
    sessionsLive: {
      generatedAt: minsAgo(2), counts: { sessions: 3, running: 2, waiting: 1 },
      byAgent: [{ agent: "示例甲", count: 1 }, { agent: "示例乙", count: 1 }, { agent: "示例丙", count: 1 }],
      waitingForYou: [
        { id: "wait-demo-1", kind: "permission", agent: "示例甲", title: "示例会话：前端长对话", text: "示例等待：要改一个示例文件，等你批", toolName: "示例工具", detail: "示例详情", cwd: "example/", answerable: true, answerHow: "示例：在审批卡上点", plan: "", partial: false, jumpCommand: "", createdAt: minsAgo(5), questions: [{ question: "示例问题：按哪个方案改？", options: ["方案甲（小改）", "方案乙（重做）"] }] },
      ],
      sessions: MEMBERS.slice(1, 4).map((m) => ({
        agent: m.name, title: `示例会话：${m.task}`, model: m.model, state: "running",
        lastActivityAt: minsAgo(m.mins), tokens: { input: 12000, output: 3000, cacheRead: 8000, cacheWrite: 1000, total: 24000 },
      })),
    },
    contextLive: {
      generatedAt: minsAgo(2), policy: state.contextPolicy,
      sessions: [
        { agent: "示例甲", sessionId: "session-demo-jia", title: "示例会话：前端长对话", model: "示例模型·前端档", state: "running", lastActivityAt: minsAgo(2), contextTokens: 186000, cumulativeTokens: 920000, windowTokens: 200000, usedPct: 93, overLine: true, action: "await-approval", actionNote: "示例：超线，等压缩审批", unknownReason: "", contextEstimated: false, fallbackLowerBound: 0, lastCompact: null },
        { agent: "示例乙", sessionId: "session-demo-yi", title: "示例会话：审查长对话", model: "示例模型·审查档", state: "idle", lastActivityAt: minsAgo(20), contextTokens: 38000, cumulativeTokens: 640000, windowTokens: 200000, usedPct: 19, overLine: false, action: "", actionNote: "", lastCompact: { at: hoursAgo(8), beforeTokens: 172000, afterTokens: 38000, trigger: "auto" } },
        { agent: "示例丙", sessionId: "session-demo-bing", title: "示例会话：后端长对话", model: "示例模型·后端档", state: "running", lastActivityAt: minsAgo(14), contextTokens: 96000, cumulativeTokens: 410000, windowTokens: 200000, usedPct: 48, overLine: false, action: "", actionNote: "", lastCompact: null },
      ],
      approvals: state.contextApprovals,
      log: state.contextLog,
    },
    costLive: {
      generatedAt: minsAgo(12), verdict: "示例费用汇总：费用真账未接，数字只演示形状",
      ledgerRows: state.costRows.length, unknownUsd: 0, rows: state.costRows,
      byPerson: [...costByPerson.entries()].map(([name, usd]) => ({ name, usd })),
      activity: { totalMessages: SNAP_MESSAGES.length, byPerson: MEMBERS.map((m) => ({ name: m.name, messages: SNAP_MESSAGES.filter((x) => x.from === m.name).length })) },
      amountAccount: {
        generatedAt: minsAgo(12),
        estimateNote: "示例：订阅按月费摊销、按量按实价、免费记 0；估算不是账单实付，待填不编。",
        channels: [
          { label: "示例订阅渠道", currency: "CNY", amount: null, amountStatus: "待填实付月费", rows: 3, tokensTotal: 120000, creditsUsed: null, missingConfig: ["monthlyFee"] },
          { label: "示例免费模型", currency: "USD", amount: 0, amountStatus: "免费（真数）", rows: 5, tokensTotal: 300000, creditsUsed: null, missingConfig: [] },
        ],
        totalsByCurrency: { USD: 0 },
      },
    },
    browserEvents: [
      { id: "bev-demo-1", ts: minsAgo(25), taskId: "demo-1", step: "示例浏览器步骤：打开示例页面", state: "done", url: "https://example.com/", title: "示例页面", note: "未接真浏览器事件源，示例形状", screenshot: "" },
      { id: "bev-demo-2", ts: minsAgo(23), taskId: "demo-1", step: "示例浏览器步骤：点顶部小按钮", state: "done", url: "https://example.com/", title: "示例页面", note: "示例", screenshot: "" },
    ],
  };
  // 灵光（botbridge 快照，仓内为示例数据）合入聊天列表、任务与事件流。
  if (LINGGUANG) {
    base.agents = [...base.agents, ...(LINGGUANG.agents || [])];
    base.messages = [...(LINGGUANG.messages || []), ...base.messages];
    base.tasks = [...base.tasks, ...(LINGGUANG.tasks || [])];
    base.events = [...(LINGGUANG.events || []), ...base.events];
  }
  return base;
}

// ---------- 接口实现（全部内存态，刷新清零） ----------
const roomOf = (id: string) => state.rooms.find((r: Any) => r.id === id);
const roomListItem = (r: Any) => {
  const msgs = state.roomMessages.filter((m: Any) => m.roomId === r.id);
  const last = msgs[msgs.length - 1];
  return {
    ...r, lastText: last?.text ?? "", lastFromCn: last?.fromCn ?? "",
    lastAt: last?.createdAt ?? r.updatedAt,
    unreplied: msgs.filter((m: Any) => m.status === "pending").length,
  };
};
const profileOf = (botKey: string): Any => {
  if (!state.profiles[botKey]) {
    const m = memberOf(botKey);
    state.profiles[botKey] = {
      botKey, duty: m ? `示例职责：${m.fn}这块` : "示例职责",
      instructions: "示例常驻指令：改完先构建，证据贴回来，卡住就说卡在哪。",
      modelOverride: "", effortOverride: "", backupModel: "示例模型·备用档",
      routeNote: "示例线路", memoryOn: true, skills: ["example-skill"],
      routines: state.routines.filter((r: Any) => r.botKey === botKey).map((r: Any) => r.title),
      updatedAt: hoursAgo(4),
    };
  }
  return state.profiles[botKey];
};
const queueCounts = () => ({
  queued: state.queue.filter((e: Any) => e.status === "queued").length,
  sending: state.queue.filter((e: Any) => e.status === "sending").length,
  dead: state.queue.filter((e: Any) => e.status === "dead").length,
  delivered: state.queue.filter((e: Any) => e.status === "delivered").length,
  failed: state.queue.filter((e: Any) => e.status === "failed").length,
  running: state.queue.filter((e: Any) => e.status === "queued").length,
  paused: state.queue.filter((e: Any) => e.status === "paused").length,
  needsCheck: state.queue.filter((e: Any) => e.status === "failed" || (e.status === "paused" && e.error.includes("待我定"))).length,
  cancelled: state.queue.filter((e: Any) => e.status === "cancelled").length,
});

// 每个方法都收一个参数对象、回 Promise<any>：页面按原版形状消费，
// 壳里不逐个写类型。接真接口时可换成逐方法的真类型。
export type ApiClient = Record<string, (args?: Any) => Promise<Any>>;
export const api: ApiClient = {
  // ----- 全局状态 / 名册 / 消息记录 -----
  getLiveState: () => Promise.resolve({
    snapshot: buildSnapshot(), source: "stored", readAt: now(), feedMtimeMs: null,
    diag: "示例数据：本页内存态，刷新清零", decisions: state.decisions,
    history: [
      { at: hoursAgo(2), heartbeat: hoursAgo(2), total: 8, done: 0, running: 2, blocked: 1, agents: MEMBERS.map((m) => m.name), latestEvent: "示例历史点", messageCount: 3 },
      { at: minsAgo(30), heartbeat: minsAgo(30), total: 8, done: 1, running: 1, blocked: 1, agents: MEMBERS.map((m) => m.name), latestEvent: "示例事件：一条投递失败，等处置。", messageCount: SNAP_MESSAGES.length },
    ],
  }),
  // SSE 实时推送等待：原版服务端持宿主 sse_server.py 的真连接，
  // 事件一到就回、页面立刻刷新；示例壳没接推送服务，明标没接上，
  // 页面自动退回 20 秒轮询兜底（接真服务见 backend/orca/sse_server.py）。
  waitLiveEvents: (_a: Any = {}) => Promise.resolve({
    ok: false, latestSeq: 0, events: [], resync: false,
    error: "示例壳未接 SSE 推送服务，20 秒轮询兜底", healthJson: "",
  }),
  // 实时搜查：后端 realtime_search.py 产出的快照；读不到回示例并明标。
  getRealtimeSearch: async () => {
    try {
      const r = await fetch(REALTIME_SEARCH_URL, { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (!d || d.schema !== "console-realtime-search/v1") throw new Error("数据形状不对");
      return { ...d, demo: false, wired: true };
    } catch (e) {
      return {
        ...REALTIME_DEMO, demo: true, wired: false,
        readError: `没读到实时搜查数据（${e instanceof Error ? e.message : "读取失败"}），下面是示例`,
      };
    }
  },

  // 三省六部：后端 sansheng.py 快照；读不到回示例并明标。
  getSansheng: async () => {
    try {
      const r = await fetch(SANSHENG_URL, { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (!d || d.schema !== "console-sansheng/v1") throw new Error("数据形状不对");
      return { ...d, wired: true };
    } catch (e) {
      return { ...SANSHENG_DEMO, demo: true, wired: false,
        readError: `没读到三省六部数据（${e instanceof Error ? e.message : "读取失败"}），下面是示例` };
    }
  },
  // 通道类型台账：backend/hud/bot_quota.py v2 写 bot-quota-live.json（通道类型/
  // 真测状态/操作入口）；读不到不回示例——通道状态是真测事实，宁缺不编。
  getChannelLedger: async (): Promise<ChannelLedger> => {
    try {
      const r = await fetch(BOT_QUOTA_URL, { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (!d || d.schema !== "bot-quota/v2") throw new Error("数据形状不对（旧版无 channels 节）");
      return {
        wired: true,
        checkedAt: typeof d.checkedAt === "string" ? d.checkedAt : "",
        stale: !!d.stale,
        staleReason: d.staleReason || "",
        typeLabels: d.channelTypeLabels || {},
        statusLabels: d.channelStatusLabels || {},
        channels: (d.channels || []).map((c: Any) => ({
          provider: String(c.provider || ""),
          label: String(c.label || c.provider || ""),
          channelTypeLabel: String(c.channelTypeLabel || c.channelType || ""),
          statusLabel: String(c.statusLabel || c.status || ""),
          weekRemainPct: typeof c.weekRemainPct === "number" ? c.weekRemainPct : null,
          statusBasis: String(c.statusBasis || ""),
          quotaRead: String(c.quotaRead || ""),
          flags: Array.isArray(c.flags) ? c.flags.map(String) : [],
          action: {
            login: String(c.action?.login || ""),
            fillKey: String(c.action?.fillKey || ""),
            rotateKey: String(c.action?.rotateKey || ""),
          },
          note: String(c.note || ""),
        })),
      };
    } catch (e) {
      return { ...CHANNEL_LEDGER_EMPTY, wired: false,
        readError: `没读到通道台账（${e instanceof Error ? e.message : "读取失败"}），bot-quota-live.json 未生成或未发布同源（跑 backend/hud/publish_web.py）` };
    }
  },
  // 数据仪表盘：后端 dashboard.py 真采集快照（publish_web.py 发布同源）；
  // 读不到回内置示例快照并明标示例——那不是你的机器数据。
  getDashboard: async () => {
    try {
      const r = await fetch("/dashboard-live.json", { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (!d || d.schema !== "console-dashboard/v1") throw new Error("数据形状不对");
      return { ...d, wired: true };
    } catch (e) {
      return { ...DASHBOARD_SNAPSHOT, wired: false,
        readError: `没读到采集快照（${e instanceof Error ? e.message : "读取失败"}），下面是内置示例数据，不是真实机器信息` };
    }
  },
  getRoutes: () => Promise.resolve({
    source: "stored", updated: now(), modelNote: "示例名册：模型都是示例档，接真数据后换真名册",
    totalRecords: SNAP_MESSAGES.length, agentCount: MEMBERS.length,
    functions: [...new Set(MEMBERS.map((m) => m.fn))].map((fn) => {
      const agents = MEMBERS.filter((m) => m.fn === fn);
      const first = agents[0];
      return {
        name: fn, agentCount: agents.length,
        recordCount: SNAP_MESSAGES.filter((x) => agents.some((a) => a.name === x.from)).length,
        latestTime: minsAgo(first.mins), latestAgent: first.name, latestSeat: first.seat,
        latestModel: first.model, latestEffort: first.effort, latestText: first.thinking,
        agents: agents.map((m) => ({
          name: m.name, seat: m.seat, model: m.model, effort: m.effort,
          count: SNAP_MESSAGES.filter((x) => x.from === m.name).length,
          first: hoursAgo(2), last: minsAgo(m.mins), latest: m.thinking, running: m.mins <= 15,
        })),
      };
    }),
  }),
  getAgentRoute: (a: Any) => {
    const m = memberOf(a?.name ?? "");
    const nodes = SNAP_MESSAGES.filter((x) => x.from === a?.name).map((x) => ({
      time: x.time, kind: x.kind, to: x.to, text: x.text, causedBy: "", evidence: "",
    }));
    return Promise.resolve({
      source: "stored", name: a?.name ?? "", seat: m?.seat ?? 0, fn: m?.fn ?? "",
      model: m?.model ?? "", effort: m?.effort ?? "", total: nodes.length, matched: nodes.length, nodes,
    });
  },
  getMessages: (a: Any = {}) => {
    const q = (a.query ?? "").trim();
    const matched = SNAP_MESSAGES.filter((x) =>
      (!q || x.text.includes(q) || x.from.includes(q)) &&
      (!a.kind || x.kind === a.kind) && (!a.agent || x.from === a.agent || x.to === a.agent));
    const offset = a.offset ?? 0, limit = a.limit ?? 60;
    return Promise.resolve({
      messages: matched.slice(offset, offset + limit), total: SNAP_MESSAGES.length,
      matched: matched.length, source: "stored",
      kinds: [{ name: "消息", count: SNAP_MESSAGES.length }],
      agents: MEMBERS.map((m) => ({ name: m.name, seat: m.seat, count: SNAP_MESSAGES.filter((x) => x.from === m.name).length, fn: m.fn, model: m.model, effort: m.effort })),
      agentMeta: MEMBERS.map((m) => ({ name: m.name, fn: m.fn, model: m.model, effort: m.effort, seat: m.seat })),
      edges: SNAP_MESSAGES.map((x) => ({ from: x.from, to: x.to, count: 1 })),
      channels: SNAP_MESSAGES.map((x) => ({
        a: x.from, b: x.to, aSeat: x.seat, bSeat: x.toSeat, ab: 1, ba: 0, total: 1,
        latestTime: x.time, latestFrom: x.from, latestKind: x.kind, latestText: x.text.slice(0, 300),
      })),
    });
  },
  searchHistory: (a: Any) => {
    const q = (a?.query ?? "").trim();
    const hits: Any[] = [];
    for (const x of SNAP_MESSAGES) if (x.text.includes(q)) hits.push({ kind: "record", who: x.from, where: "示例往来记录", at: x.time, snippet: x.text.slice(0, 300), roomId: "", roomKind: "custom", roomTitle: "", roomMembers: [], messageId: x.id, taskId: "", botKey: x.from });
    for (const m of state.roomMessages) if (m.text.includes(q)) { const r = roomOf(m.roomId); hits.push({ kind: "chat", who: m.fromCn, where: r?.title ?? "示例群", at: m.createdAt, snippet: m.text.slice(0, 300), roomId: m.roomId, roomKind: r?.kind ?? "custom", roomTitle: r?.title ?? "", roomMembers: r?.members ?? [], messageId: m.id, taskId: "", botKey: m.fromCn }); }
    for (const t of state.tasks) if (t.title.includes(q)) hits.push({ kind: "task", who: t.owner, where: "示例任务", at: t.lastActivityAt, snippet: t.title, roomId: "", roomKind: "custom", roomTitle: "", roomMembers: [], messageId: "", taskId: t.id, botKey: t.owner });
    for (const e of state.queue) if (e.text.includes(q)) hits.push({ kind: "queue", who: e.from, where: "示例队列", at: e.createdAt, snippet: e.text.slice(0, 300), roomId: "", roomKind: "custom", roomTitle: "", roomMembers: [], messageId: e.id, taskId: "", botKey: e.from });
    return Promise.resolve({ hits: hits.slice(0, a?.limit ?? 60), total: hits.length });
  },
  refreshFromWorkspace: () => { pushEvent("refresh", "示例事件：刷新示例数据"); return ok({ message: "示例数据已刷新（本页内存态，未连真工作区）。" }); },

  // ----- 偏好 / 收件箱 / 拍板 -----
  getPrefs: () => Promise.resolve({ prefs: state.prefs }),
  savePrefs: (a: Any) => { state.prefs = a.prefs; return ok({ savedAt: now() }); },
  getInbox: (a: Any = {}) => Promise.resolve({
    messages: state.inbox.slice(-(a.limit ?? 100)),
    unreplied: state.inbox.filter((m: Any) => m.status === "pending").length,
  }),
  sendMessage: (a: Any) => {
    const m = {
      id: a.id || nextId("inbox"), text: a.text || "", contextName: a.contextName || "",
      contextSeat: a.contextSeat || 0, contextFn: a.contextFn || "", contextModel: a.contextModel || "",
      contextEffort: a.contextEffort || "", contextLatest: a.contextLatest || "",
      status: "replied", reply: "示例回复：收到。这是前端壳的内存态回复，接真数据后换成总指挥真回复。",
      error: "", createdAt: now(), updatedAt: now(), repliedAt: now(),
    };
    state.inbox = [...state.inbox, m]; pushEvent("message", "示例事件：发了一句话给总指挥");
    return Promise.resolve({ message: m });
  },
  resendMessage: (a: Any) => {
    const m = state.inbox.find((x: Any) => x.id === a.id) ?? state.inbox[state.inbox.length - 1];
    return Promise.resolve({ message: { ...m, status: "replied", updatedAt: now() } });
  },
  decideGate: (a: Any) => {
    const decision = { taskId: a.taskId, option: a.option, decidedAt: now() };
    state.decisions = [...state.decisions.filter((d: Any) => d.taskId !== a.taskId), decision];
    const message = {
      id: a.id || nextId("inbox"), text: a.messageText || `示例拍板：${a.taskTitle || a.taskId} 选「${a.option}」`,
      contextName: "", contextSeat: 0, contextFn: "", contextModel: "", contextEffort: "", contextLatest: "",
      status: "replied", reply: "示例回复：拍板记下了（本页内存，刷新清零）。", error: "",
      createdAt: now(), updatedAt: now(), repliedAt: now(),
    };
    state.inbox = [...state.inbox, message]; pushEvent("decision", `示例事件：拍板「${a.option}」`);
    return Promise.resolve({ message, decision });
  },
  undoDecision: (a: Any) => {
    state.decisions = state.decisions.filter((d: Any) => d.taskId !== a.taskId);
    return ok();
  },
  getReactions: () => Promise.resolve({ reactions: state.reactions }),
  setReaction: (a: Any) => {
    if (a.reaction) state.reactions[a.messageKey] = a.reaction;
    else delete state.reactions[a.messageKey];
    return ok();
  },

  // ----- 房间 / 群聊 / 群负责人 / 分支 -----
  getRooms: () => Promise.resolve({ rooms: state.rooms.map(roomListItem) }),
  getRoom: (a: Any) => {
    const room = roomOf(a.roomId) ?? null;
    const messages = state.roomMessages.filter((m: Any) => m.roomId === a.roomId).slice(-(a.limit ?? 200));
    return Promise.resolve({ room, messages });
  },
  createRoom: (a: Any) => {
    const room = {
      id: a.id || nextId("room"), kind: "custom", title: a.title || "示例群",
      members: a.members?.length ? a.members : [roomMember("示例甲")],
      memory: "", todos: [], leadKey: a.leadKey || a.members?.[0]?.key || "示例甲",
      leadCn: a.leadCn || a.members?.[0]?.cn || "示例甲",
      parentRoomId: "", branchFromMessageId: "", updatedAt: now(),
    };
    state.rooms = [...state.rooms, room]; pushEvent("room", `示例事件：建了群「${room.title}」`);
    return Promise.resolve({ room });
  },
  updateRoom: (a: Any) => {
    let room = roomOf(a.id);
    if (!room) {
      room = { id: a.id, kind: a.kind || "custom", title: a.title || "示例群", members: a.members || [], memory: a.memory || "", todos: a.todos || [], leadKey: a.leadKey || "", leadCn: a.leadCn || "", parentRoomId: "", branchFromMessageId: "", updatedAt: now() };
      state.rooms = [...state.rooms, room];
    } else {
      if (a.title !== undefined) room.title = a.title;
      if (a.members !== undefined) room.members = a.members;
      if (a.memory !== undefined) room.memory = a.memory;
      if (a.todos !== undefined) room.todos = a.todos;
      if (a.leadKey !== undefined) room.leadKey = a.leadKey;
      if (a.leadCn !== undefined) room.leadCn = a.leadCn;
      if (a.kind !== undefined) room.kind = a.kind;
      room.updatedAt = now();
    }
    return Promise.resolve({ room });
  },
  deleteRoom: (a: Any) => {
    state.rooms = state.rooms.filter((r: Any) => r.id !== a.id);
    state.roomMessages = state.roomMessages.filter((m: Any) => m.roomId !== a.id);
    return ok();
  },
  sendRoomMessage: (a: Any) => {
    let room = roomOf(a.roomId);
    if (!room) {
      room = { id: a.roomId, kind: a.kind || "custom", title: a.title || "示例群", members: a.members || [], memory: "", todos: [], leadKey: "", leadCn: "", parentRoomId: "", branchFromMessageId: "", updatedAt: now() };
      state.rooms = [...state.rooms, room];
    }
    const message = roomMsg(a.id || nextId("rm"), a.roomId, "user", "我", a.text || "", 0, {
      mentions: a.mentions || [], replyMode: a.replyMode || "admin", status: "replied",
    });
    state.roomMessages = [...state.roomMessages, message];
    // 群负责人接话（示例）：没 @ 人时负责人回，@ 了谁谁回。
    const leadCn = room.leadCn && room.leadKey !== "chief" ? room.leadCn : "小总";
    const replier = (a.mentions?.[0] && memberOf(a.mentions[0])) ? a.mentions[0] : leadCn;
    const reply = roomMsg(nextId("rm"), a.roomId, replier === "小总" ? "chief" : "bot", replier,
      `示例回复：${replier === leadCn && replier !== "小总" ? "我是群负责人，" : ""}收到。示例壳只记本页内存，接真数据后这里是真回复。`, 0);
    state.roomMessages = [...state.roomMessages, reply];
    room.updatedAt = now(); pushEvent("room", `示例事件：群「${room.title}」有新消息`);
    return Promise.resolve({ message, room });
  },
  resendRoomMessage: (a: Any) => {
    const m = state.roomMessages.find((x: Any) => x.id === a.id) ?? state.roomMessages[state.roomMessages.length - 1];
    return Promise.resolve({ message: { ...m, status: "replied", updatedAt: now() } });
  },
  markRoomMessageFailed: (a: Any) => {
    const m = state.roomMessages.find((x: Any) => x.id === a.id);
    if (m) { m.status = "failed"; m.error = a.error || "示例失败"; m.updatedAt = now(); }
    return Promise.resolve({ message: m ?? roomMsg(a.id, "", "user", "我", "", 0, { status: "failed", error: a.error || "" }) });
  },
  editRoomMessage: (a: Any) => {
    const m = state.roomMessages.find((x: Any) => x.id === a.id);
    if (m) { m.text = a.text; m.updatedAt = now(); }
    return ok();
  },
  withdrawRoomMessage: (a: Any) => {
    state.roomMessages = state.roomMessages.filter((m: Any) => m.id !== a.id);
    return ok();
  },
  branchRoom: (a: Any) => {
    const src = roomOf(a.roomId);
    const srcMsgs = state.roomMessages.filter((m: Any) => m.roomId === a.roomId);
    const cut = srcMsgs.findIndex((m: Any) => m.id === a.messageId);
    const copiedMsgs = (cut >= 0 ? srcMsgs.slice(0, cut + 1) : srcMsgs).map((m: Any) => ({
      ...m, id: `${a.newRoomId}-${m.id}`.slice(0, 200), roomId: a.newRoomId,
    }));
    const room = {
      id: a.newRoomId, kind: src?.kind || "custom", title: `${src?.title || "示例会话"} · 分支`,
      members: src?.members || [], memory: src?.memory || "", todos: src?.todos || [],
      leadKey: src?.leadKey || "", leadCn: src?.leadCn || "",
      parentRoomId: a.roomId, branchFromMessageId: a.messageId, updatedAt: now(),
    };
    state.rooms = [...state.rooms, room];
    state.roomMessages = [...state.roomMessages, ...copiedMsgs];
    pushEvent("room", `示例事件：分支了群「${room.title}」`);
    return Promise.resolve({ room, copied: copiedMsgs.length });
  },

  // ----- 队员档案 / 奖惩 / 例程 -----
  getMemberProfile: (a: Any) => Promise.resolve({ profile: profileOf(a.botKey) }),
  saveMemberProfile: (a: Any) => {
    const profile = { ...profileOf(a.botKey), ...a, updatedAt: now() };
    state.profiles[a.botKey] = profile; pushEvent("profile", `示例事件：改了 ${a.botKey} 的档案`);
    return Promise.resolve({ profile });
  },
  getMemberDiscovery: () => Promise.resolve({
    members: MEMBERS.map((m) => ({
      key: m.name, cn: m.name, duty: profileOf(m.name).duty, fn: m.fn, model: m.model,
      busy: m.mins <= 15 ? "正在干活（示例）" : "空闲（示例）",
      queued: state.queue.filter((e: Any) => e.to === m.name && e.status === "queued").length,
      sentToday: state.queue.filter((e: Any) => e.from === m.name).length,
      gate: "示例门控：订阅档直发，计费档要放行",
    })),
    dailyLimit: 20, chainLimit: 5,
  }),
  // 奖惩榜 = 自动记分账本（回执落盘程序记账，auto:true）+ 你亲授的记录。
  // 账本读不到时不编自动分，明标未接通（见 readError）。
  getAwards: async () => {
    try {
      const r = await fetch(SCORE_LEDGER_URL, { cache: "no-store" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const d = await r.json();
      if (!d || d.schema !== "console-score-ledger/v1") throw new Error("数据形状不对");
      const auto = (d.entries || []).map((e: Any) => ({
        id: `auto-${e.id}`,
        botKey: String(e.who || ""),
        botCn: String(e.who || ""),
        kind: (Number(e.points) || 0) < 0 ? "deduct" : "points",
        medal: "",
        points: Number(e.points) || 0,
        reason: `自动记分 · ${e.reason || e.rule || e.kind}${e.task_id ? `（${e.task_id}）` : ""}`,
        createdAt: e.ts || d.generatedAt,
        auto: true,
        ledgerKey: String(e.ledgerKey || ""), taskState: String(e.taskState || ""),
        flags: Array.isArray(e.flags) ? e.flags.map(String) : [],
      }));
      return {
        awards: [...auto, ...state.awards],
        wired: true, autoCount: auto.length,
        totals: d.totals || [], rules: d.rules || [],
        reconcile: d.reconcile || null,
      };
    } catch (e) {
      return {
        awards: state.awards, wired: false, autoCount: 0, totals: [], rules: [],
        readError: `没读到记分账本（${e instanceof Error ? e.message : "读取失败"}），`
          + "score-ledger.json 未生成或未发布同源（跑 backend/orca/refresh.py + backend/hud/publish_web.py）；"
          + "自动记分未接通，下面是仓内示例的亲授记录，不是真实记分",
      };
    }
  },
  grantAward: (a: Any) => {
    state.awards = [...state.awards, { id: a.id || nextId("award"), botKey: a.botKey, botCn: a.botCn, kind: a.kind, medal: a.medal || "", points: a.points || 0, reason: a.reason, createdAt: now() }];
    return ok();
  },
  revokeAward: (a: Any) => { state.awards = state.awards.filter((x: Any) => x.id !== a.id); return ok(); },
  getRoutines: (a: Any = {}) => Promise.resolve({
    routines: a.botKey ? state.routines.filter((r: Any) => r.botKey === a.botKey) : state.routines,
  }),
  saveRoutine: (a: Any) => {
    const old = state.routines.find((r: Any) => r.id === a.id);
    const routine = {
      id: a.id, botKey: a.botKey, botCn: a.botCn, title: a.title, instruction: a.instruction,
      scheduleKind: a.scheduleKind, timeOfDay: a.timeOfDay || "09:00", dayOfWeek: a.dayOfWeek ?? 1,
      intervalHours: a.intervalHours ?? 24, budget: a.budget || "", enabled: a.enabled ?? false,
      lastRunAt: old?.lastRunAt || "", lastStatus: old?.lastStatus || "",
      nextRunAt: old?.nextRunAt || "", runCount: old?.runCount || 0,
      resultTarget: a.resultTarget || "", missed: old?.missed || false,
    };
    state.routines = old ? state.routines.map((r: Any) => (r.id === a.id ? routine : r)) : [...state.routines, routine];
    return Promise.resolve({ routine });
  },
  deleteRoutine: (a: Any) => { state.routines = state.routines.filter((r: Any) => r.id !== a.id); return ok(); },
  runRoutineNow: (a: Any) => {
    const routine = state.routines.find((r: Any) => r.id === a.id) ?? state.routines[0];
    if (routine) { routine.lastRunAt = now(); routine.lastStatus = "示例：刚跑完（内存态）"; routine.runCount += 1; routine.missed = false; }
    pushEvent("routine", `示例事件：例程「${routine?.title ?? ""}」跑了一次`);
    return Promise.resolve({ routine });
  },

  // ----- 队列 / 互发 -----
  getQueue: (a: Any = {}) => Promise.resolve({
    entries: state.queue.filter((e: Any) => !a.status || e.status === a.status).slice(0, a.limit ?? 60),
    ...queueCounts(),
  }),
  retryQueue: (a: Any) => {
    const e = state.queue.find((x: Any) => x.id === a.id);
    if (e) { e.status = "queued"; e.error = ""; e.updatedAt = now(); }
    return ok();
  },
  queueOp: (a: Any) => {
    const e = state.queue.find((x: Any) => x.id === a.id);
    let status = e?.status ?? "";
    if (e) {
      if (a.op === "pause") e.status = "paused";
      else if (a.op === "resume") { e.status = "queued"; e.error = ""; }
      else if (a.op === "cancel") e.status = "cancelled";
      else if (a.op === "confirmDelivered") { e.status = "delivered"; e.readAt = now(); }
      else if (a.op === "bump") { e.priority += 1; state.queue = [e, ...state.queue.filter((x: Any) => x.id !== e.id)]; }
      e.updatedAt = now(); status = e.status;
    }
    return Promise.resolve({ ok: true, status });
  },
  sendAgentMessage: (a: Any) => {
    const entry = queueEntry(a.id || nextId("queue"), a.fromCn, a.toCn, a.text, "queued", 0, { replyTo: a.replyTo || "" });
    state.queue = [...state.queue, entry]; pushEvent("queue", `示例事件：${a.fromCn} 互发给 ${a.toCn}`);
    return Promise.resolve({ entry, gated: "" });
  },
  markAgentMsgRead: (a: Any) => {
    const entry = state.queue.find((x: Any) => x.id === a.id) ?? state.queue[state.queue.length - 1];
    if (entry) { entry.readAt = now(); if (entry.status === "queued") entry.status = "delivered"; entry.updatedAt = now(); }
    return Promise.resolve({ entry });
  },

  // ----- 上下文水位 / 压缩审批 / 自动压缩 -----
  getContextControl: () => Promise.resolve({
    policy: state.contextPolicy, policySynced: false,
    policySyncError: "示例壳未接宿主同步，策略只存本页内存，刷新清零",
    policyUpdatedAt: state.contextPolicyUpdatedAt, decisions: state.contextDecisions,
  }),
  saveContextPolicy: (a: Any) => {
    state.contextPolicy = { autoCompact: a.autoCompact, thresholdTokens: a.thresholdTokens, thresholdPct: a.thresholdPct, archiveIdleHours: a.archiveIdleHours ?? 72 };
    state.contextPolicyUpdatedAt = now();
    pushEvent("context", "示例事件：改了自动压缩策略");
    return Promise.resolve({ policy: state.contextPolicy, synced: false, syncError: "示例壳未接宿主同步，只存本页内存", queueStatus: "example" });
  },
  decideContextApproval: (a: Any) => {
    const approval = state.contextApprovals.find((x: Any) => x.id === a.id);
    const alreadyDecided = Boolean(approval && approval.decision);
    if (approval && !alreadyDecided) {
      approval.decision = a.decision; approval.status = a.decision === "approve" ? "approved" : "skipped";
      approval.decidedAt = now(); approval.decisionSynced = false;
      if (a.decision === "approve") {
        state.contextLog = [{ at: now(), agent: approval.agent, sessionId: approval.sessionId, approvalId: approval.id, title: approval.title, beforeTokens: approval.contextTokens, afterTokens: approval.estAfterTokens, trigger: "approval", result: "示例：批准后压缩完成（内存态）", event: "compacted", idleHours: 0 }, ...state.contextLog];
      }
    }
    const decision = {
      id: a.id, decision: a.decision, agent: a.agent || approval?.agent || "",
      title: a.title || approval?.title || "", contextTokens: a.contextTokens || approval?.contextTokens || 0,
      estAfterTokens: a.estAfterTokens || approval?.estAfterTokens || 0,
      synced: false, syncError: "示例壳未接宿主同步", decidedAt: now(),
    };
    if (!alreadyDecided) state.contextDecisions = [decision, ...state.contextDecisions];
    pushEvent("context", `示例事件：压缩审批${a.decision === "approve" ? "已批准" : "已跳过"}`);
    return Promise.resolve({ decision, alreadyDecided, queueStatus: "example" });
  },
  requestContextCompress: (a: Any) => {
    const entry = queueEntry(nextId("queue"), "我", a.botCn, `示例：请压缩上下文（${a.platform || "示例平台"}），压完回报水位。`, "queued", 0);
    state.queue = [...state.queue, entry];
    return Promise.resolve({ entry });
  },

  // ----- 处置卡 / 审批卡 -----
  disposeTask: (a: Any) => {
    const t = state.tasks.find((x: Any) => x.id === a.taskId);
    const fromOwner = t?.owner ?? "";
    if (t) {
      if (a.op === "resume") { t.status = "RUNNING"; t.statusNote = "示例处置：已恢复"; }
      else if (a.op === "cancel") { t.status = "CANCELLED"; t.statusNote = "示例处置：已取消"; }
      else if (a.op === "reassign") { t.owner = a.toOwnerCn || a.toOwner || t.owner; t.status = "RUNNING"; t.statusNote = `示例处置：改派给 ${t.owner}`; }
      t.lastActivityAt = now();
    }
    const disposition = {
      id: nextId("disp"), taskId: a.taskId, op: a.op, actor: a.actor,
      fromOwner, toOwner: a.op === "reassign" ? (a.toOwnerCn || a.toOwner || "") : "",
      note: a.note || "", createdAt: now(),
    };
    state.dispositions = [disposition, ...state.dispositions];
    pushEvent("disposition", `示例事件：处置任务 ${a.taskId}（${a.op}）`);
    return Promise.resolve({ disposition, affected: [a.taskId], queueStatus: "queued" });
  },
  getDispositions: () => Promise.resolve({ dispositions: state.dispositions }),
  getApprovals: () => Promise.resolve({ cards: state.approvals, history: state.approvalHistory, hookInstalled: false, hookByAgent: [
    { agent: "claude-code", label: "Claude Code", installed: false, note: "示例壳未装" },
    { agent: "minimax", label: "MiniMax", installed: false, note: "无 hook，走 ACP" },
  ], error: "示例壳未接审批钩子，下面是示例卡" }),
  decideApproval: (a: Any) => {
    const card = state.approvals.find((x: Any) => x.id === a.cardId);
    state.approvals = state.approvals.filter((x: Any) => x.id !== a.cardId);
    if (card) state.approvalHistory = [{ id: card.id, kind: card.kind, agent: card.agent, summary: card.summary, decisionKind: a.kind, approver: a.approver, settledAtMs: Date.now() }, ...state.approvalHistory];
    pushEvent("approval", `示例事件：审批卡已${a.kind === "deny" ? "拒绝" : "处理"}`);
    return Promise.resolve({ ok: true, decidedAt: now() });
  },

  // ----- 事件流 / 记忆审计 -----
  getEvents: (a: Any = {}) => {
    const after = a.afterSeq ?? 0;
    const events = state.events.filter((e: Any) => e.seq > after);
    return Promise.resolve({ events, latestSeq: state.events[state.events.length - 1]?.seq ?? 0, gap: false });
  },
  getMemoryAudit: () => Promise.resolve({
    counts: {
      saved: state.memoryAudit.filter((e: Any) => e.action === "saved").length,
      updated: state.memoryAudit.filter((e: Any) => e.action === "updated").length,
      forgotten: state.memoryAudit.filter((e: Any) => e.action === "forgotten").length,
    },
    entries: state.memoryAudit,
  }),
  undoMemoryChange: (a: Any) => {
    const e = state.memoryAudit.find((x: Any) => x.id === a.id);
    if (e) e.undone = true;
    const entry = queueEntry(nextId("queue"), "我", "小总", `示例：请回滚这条记忆变更：${e?.detail ?? a.id}。回滚完回报。`, "queued", 0);
    state.queue = [...state.queue, entry];
    return Promise.resolve({ ok: true, queueStatus: "queued" });
  },

  // ----- 文件浏览 / 文件互发 -----
  listWorkFiles: (a: Any = {}) => {
    const dir = a.dir || "";
    const tree: Record<string, Any[]> = {
      "": [
        { name: "src", path: "src", isDir: true, size: 0, mtimeMs: Date.now() - 3600000 },
        { name: "README-示例.md", path: "README-示例.md", isDir: false, size: 512, mtimeMs: Date.now() - 86400000 },
        { name: "queue-notes.md", path: "queue-notes.md", isDir: false, size: 1024, mtimeMs: Date.now() - 7200000 },
      ],
      src: [
        { name: "App.tsx", path: "src/App.tsx", isDir: false, size: 20480, mtimeMs: Date.now() - 1800000 },
        { name: "api.ts", path: "src/api.ts", isDir: false, size: 8192, mtimeMs: Date.now() - 1800000 },
      ],
    };
    return Promise.resolve({ dir, entries: tree[dir] ?? [], error: tree[dir] ? "" : "示例文件树里没有这个目录（未接真工作区）" });
  },
  readWorkFile: (a: Any) => Promise.resolve({
    path: a.path, size: 256, truncated: false, error: "",
    text: `# 示例文件：${a.path}\n\n这是示例内容，演示文件浏览形状。未接真工作区，刷新清零。\n`,
  }),
  getFileTransfers: () => Promise.resolve({ transfers: state.fileTransfers }),
  sendFileTransfer: (a: Any) => {
    const transfer = { id: a.id || nextId("file"), fromCn: a.fromCn, toCn: a.toCn, path: a.path, note: a.note || "", status: "sent", review: "", reviewer: "", createdAt: now() };
    state.fileTransfers = [transfer, ...state.fileTransfers];
    const entry = queueEntry(nextId("queue"), a.fromCn, a.toCn, `示例文件互发：${a.path} 请评审。${a.note || ""}`, "queued", 0);
    state.queue = [...state.queue, entry];
    return Promise.resolve({ ok: true, queueStatus: "queued" });
  },
  reviewFileTransfer: (a: Any) => {
    const t = state.fileTransfers.find((x: Any) => x.id === a.id);
    if (t) { t.status = "reviewed"; t.review = a.review; t.reviewer = a.reviewer; }
    return ok();
  },

  // ----- 浏览器操控 / 配对 / 截屏 -----
  getBrowserControl: () => Promise.resolve({ authorized: state.browserAuth, ops: state.browserOps }),
  setBrowserAuth: (a: Any) => {
    if (a.grant && !state.browserAuth.some((x: Any) => x.name === a.name))
      state.browserAuth = [...state.browserAuth, { name: a.name, grantedBy: a.grantedBy, createdAt: now() }];
    if (!a.grant) state.browserAuth = state.browserAuth.filter((x: Any) => x.name !== a.name);
    return ok();
  },
  recordBrowserOp: (a: Any) => {
    state.browserOps = [{ id: a.id || nextId("bop"), actor: a.actor, op: a.op, detail: a.detail || "", ok: a.ok, createdAt: now() }, ...state.browserOps];
    return ok();
  },
  createPairingCode: (a: Any) => Promise.resolve({
    code: "示例-0000", status: "waiting",
    note: `未接：WebRTC 远程直连还没通。${a.device ? `设备「${a.device}」` : "设备"}配对需要配对端扫码确认，示例只登记意向，不冒充直连。`,
  }),
  sendScreenshotAsk: (a: Any) => {
    const entry = queueEntry(nextId("queue"), "我", a.toCn, `示例截屏提问（涂黑确认${a.redacted ? "已勾" : "未勾"}）：${a.note}`, "queued", 0);
    state.queue = [...state.queue, entry];
    return Promise.resolve({ entry, blobKey: "example-screenshot" });
  },

  // ----- 模板 / 日报 / 交接 -----
  getTemplates: () => Promise.resolve({ templates: state.templates }),
  saveTemplate: (a: Any) => {
    const template = { id: a.id, title: a.title, body: a.body, source: a.source || "mine", updatedAt: now() };
    state.templates = state.templates.some((t: Any) => t.id === a.id)
      ? state.templates.map((t: Any) => (t.id === a.id ? template : t))
      : [...state.templates, template];
    return Promise.resolve({ template });
  },
  deleteTemplate: (a: Any) => { state.templates = state.templates.filter((t: Any) => t.id !== a.id); return ok(); },
  getDailyReports: () => Promise.resolve({ reports: state.dailyReports }),
  generateDailyReport: (a: Any) => {
    const report = {
      date: a.date, generatedAt: now(),
      headline: `示例日报（${a.date}）：做完 ${state.tasks.filter((t: Any) => t.status === "DONE").length} 件，等拍板 ${state.tasks.filter((t: Any) => t.status === "待拍板").length} 件。`,
      done: state.tasks.filter((t: Any) => t.status === "DONE").map((t: Any) => t.title),
      anomalies: state.tasks.filter((t: Any) => t.status === "FAILED").map((t: Any) => t.title),
      gates: state.tasks.filter((t: Any) => t.status === "待拍板").map((t: Any) => t.title),
      pending: state.tasks.filter((t: Any) => t.status === "READY").map((t: Any) => t.title),
      costs: ["费用真账未接，示例不记数"],
    };
    state.dailyReports = [report, ...state.dailyReports.filter((r: Any) => r.date !== a.date)];
    return Promise.resolve({ report });
  },
  createHandoff: (a: Any) => {
    const handoff = { id: a.id || nextId("handoff"), roomId: a.roomId || "", fromCn: a.fromCn, toCn: a.toCn, goal: a.goal || "", done: a.done || "", files: a.files || "", openQuestions: a.openQuestions || "", evidence: a.evidence || "", nextStep: a.nextStep || "", kind: a.kind || "handoff", status: "sent", queueId: "", createdAt: now() };
    state.handoffs = [handoff, ...state.handoffs];
    return Promise.resolve({ handoff });
  },
  listHandoffs: (a: Any = {}) => Promise.resolve({
    handoffs: state.handoffs.filter((h: Any) => !a.roomId || h.roomId === a.roomId).slice(0, a.limit ?? 40),
  }),
  updateHandoffStatus: (a: Any) => {
    const handoff = state.handoffs.find((h: Any) => h.id === a.id) ?? state.handoffs[0];
    if (handoff) handoff.status = a.status;
    return Promise.resolve({ handoff });
  },

  // ----- 未真通项：ACP / 飞书 / 费用 / 技能磁盘 -----
  acpSession: () => Promise.resolve({ ok: false, sessionId: "", streamedText: "", permissionCards: 0, stopReason: "", error: "示例壳未接 ACP 真进程；真版走 acp_console_client.py（免费模型，权限卡进待我定）。" }),
  acpProbe: () => Promise.resolve({
    providers: [
      { id: "acp-example", command: "示例命令", found: false, version: "未接：ACP 协议还没接通，示例不探真进程" },
    ],
    probedAt: now(),
  }),
  getFeishu: () => Promise.resolve({ ...state.feishu }),
  saveFeishu: (a: Any) => {
    state.feishu = { ...state.feishu, groupName: a.groupName || "", responderCn: a.responderCn || "小总", draft: a.draft || "", status: "unbound" };
    return Promise.resolve({ ok: true, status: "unbound" });
  },
  feishuSend: () => Promise.resolve({ ok: false, message: "未接：飞书还没绑定，示例不会往飞书发任何东西。绑好真凭据后才发。" }),
  recordCost: (a: Any) => {
    state.costRows = [...state.costRows, { ts: now(), who: a.who || "示例", model: a.model || "示例模型", channel: a.channel || "metered", usd: a.costUsd || 0, taskId: a.taskId || "", note: `${a.note || ""}（示例账行，费用真账未接）` }];
    return ok();
  },
  getSkillsDisk: () => Promise.resolve({ skills: state.skillsDisk, history: state.skillHistory, error: "示例壳未接真技能磁盘，下面是示例形状" }),
  skillOp: (a: Any) => {
    if (a.op === "install") {
      if (!state.skillsDisk.some((s: Any) => s.slug === a.slug))
        state.skillsDisk = [...state.skillsDisk, { slug: a.slug, title: a.name || a.slug, description: a.description || "示例技能", enabled: true, hasBackup: false, mtimeMs: Date.now() }];
    } else if (a.op === "uninstall") state.skillsDisk = state.skillsDisk.filter((s: Any) => s.slug !== a.slug);
    else {
      const s = state.skillsDisk.find((x: Any) => x.slug === a.slug);
      if (s) { s.enabled = a.op === "enable" ? true : a.op === "disable" ? false : s.enabled; s.mtimeMs = Date.now(); }
    }
    state.skillHistory = [{ ts: now(), op: a.op, slug: a.slug, note: "示例操作（内存态）" }, ...state.skillHistory];
    return Promise.resolve({ ok: true, message: `示例技能操作已记下（${a.op} ${a.slug}），未接真磁盘，刷新清零。` });
  },
};

// 输入框长度上限（原版由服务端 schema 自动生成，壳里手写同一组数字，
// 页面用 {...FIELDS.动作.字段} 展开到 input/textarea 上）。
export const FIELDS: Any = {
  createRoom: { title: { maxLength: 60, required: true } },
  updateRoom: { title: { maxLength: 60 }, memory: { maxLength: 6000 } },
  sendRoomMessage: { text: { maxLength: 4000, required: true } },
  editRoomMessage: { text: { maxLength: 4000, required: true } },
  sendMessage: { text: { maxLength: 4000, required: true } },
  sendAgentMessage: { text: { maxLength: 4000, required: true } },
  grantAward: { reason: { maxLength: 200, required: true } },
  saveTemplate: { title: { maxLength: 60, required: true }, body: { maxLength: 4000, required: true } },
  searchHistory: { query: { maxLength: 100, required: true } },
  getMessages: { query: { maxLength: 100 } },
  saveFeishu: { groupName: { maxLength: 80 }, draft: { maxLength: 2000 } },
  decideApproval: { message: { maxLength: 1000 } },
  saveContextPolicy: { thresholdTokens: { min: 10000, max: 5000000 }, thresholdPct: { min: 10, max: 99 } },
  createPairingCode: { device: { maxLength: 80 } },
  sendFileTransfer: { path: { maxLength: 500, required: true }, note: { maxLength: 1000 } },
  reviewFileTransfer: { review: { maxLength: 4000, required: true } },
  saveRoutine: { title: { maxLength: 80, required: true }, instruction: { maxLength: 2000, required: true }, intervalHours: { min: 1, max: 720 }, budget: { maxLength: 80 } },
  saveMemberProfile: { duty: { maxLength: 120 }, instructions: { maxLength: 2000 }, modelOverride: { maxLength: 80 }, effortOverride: { maxLength: 30 }, backupModel: { maxLength: 80 }, routeNote: { maxLength: 80 } },
  recordBrowserOp: { detail: { maxLength: 500 } },
  skillOp: { slug: { maxLength: 64, required: true }, name: { maxLength: 80 }, description: { maxLength: 300 }, body: { maxLength: 20000 } },
  recordCost: { who: { maxLength: 80 }, model: { maxLength: 80 }, costUsd: {}, taskId: { maxLength: 80 }, note: { maxLength: 300 } },
  sendScreenshotAsk: { note: { maxLength: 2000, required: true } },
};
