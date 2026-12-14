// ============================================================
// 占位数据接口 —— 这是整个前端壳唯一的数据入口。
//
// 现在所有数据都是下面写的示例（成员叫「示例甲/示例乙」），
// 不连任何服务器、没有密钥、发消息只在本机回一句占位回复。
//
// 想接真数据：把每个函数换成你自己的 fetch 即可，返回形状
// 照示例的字段写。页面代码（App.tsx）不用动。
// 想改示例内容：直接改下面 PLACEHOLDER 里的数据。
// ============================================================

// 页面用 ApiResponse<typeof api, "方法名"> 推导类型；
// 独立壳里放宽为 any，改数据形状时不用先改类型。
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type ApiResponse<_T = unknown, _K extends string = string> = any;

const now = () => new Date().toISOString();
const minsAgo = (m: number) => new Date(Date.now() - m * 60000).toISOString();

const task = (id: string, title: string, status: string, owner: string) => ({
  id, title, status, owner, reviewer: "", dependsOn: [], writePaths: [],
  acceptance: "示例验收标准，改 src/api.ts 里的占位数据。",
  evidence: "", testCommands: [], statusNote: "", lastActivityAt: minsAgo(3),
  branch: "", worktree: "", filesModified: [], diffSummary: "",
  previewUrl: "", line: "console",
});

const agent = (legion: string, seat: number, fn: string, taskTitle: string) => ({
  legion, seat, fn, role: "", model: "示例模型", effort: "中",
  status: "RUNNING", task: taskTitle,
  thinking: "这是占位数据，在 src/api.ts 里改。",
  updatedAt: minsAgo(2),
});

const msg = (id: string, from: string, to: string, text: string, m: number) => ({
  id, from, to, text, time: minsAgo(m), kind: "消息", taskId: "",
  causedBy: "", evidence: "", source: "占位数据",
  fn: "", model: "示例模型", effort: "中", seat: 0, toSeat: 0,
});

const snapshot = {
  updated: now(), heartbeat: now(),
  tasks: [
    task("demo-1", "示例任务：改顶部小按钮", "RUNNING", "示例甲"),
    task("demo-2", "示例任务：等你拍板的事", "待绽定", "示例乙"),
    task("demo-3", "示例任务：已经做完的", "DONE", "示例甲"),
    task("demo-4", "示例任务：排队等派的", "READY", ""),
  ],
  agents: [
    agent("小总", 1, "总指挥", "盯全局、派活、汇总"),
    agent("示例甲", 2, "前端", "示例任务：改顶部小按钮"),
    agent("示例乙", 3, "审查", "示例任务：等你拍板的事"),
  ],
  events: [{ time: minsAgo(5), text: "占位事件：控制台壳已打开，数据来自 src/api.ts。" }],
  messages: [
    msg("m1", "示例甲", "小总", "顶部大标题已经去掉，内容直接顶上来，屏幕小也看得见。", 9),
    msg("m2", "小总", "示例甲", "收到。气泡记住：对方靠左、自己靠右，不许居中。", 7),
    msg("m3", "示例乙", "小总", "底栏恰好五个：聊天、待我定、任务、谁在干、更多。", 4),
  ],
  budget: { balanceUsd: null, priceCapOutputUsdPerM: 0, spendCapPct: 60, compliant: [], banned: [] },
  roles: [{ role: "总指挥", assignee: "小总" }],
  ledger: [], notes: ["这是占位数据说明，改 src/api.ts。"], opportunities: [],
  routes: [], agentMeta: [],
  orca: { connected: false, note: "占位壳未接 Orca", readAt: "", serverRunning: null,
    runCount: -1, messageCount: -1, terminalCount: -1, tasks: [], gates: [],
    sixLines: [], liveReadAt: "", liveServerRunning: null },
  sessionsLive: { generatedAt: "", counts: { sessions: 0, running: 0, waiting: 0 },
    byAgent: [], sessions: [], waitingForYou: [] },
  costLive: { generatedAt: "", byPerson: [], verdict: "", ledgerRows: 0,
    activity: { totalMessages: 0, byPerson: [] } },
  git: { readAt: "", repos: [] },
  institution: { readAt: "", text: "" },
  quota: { fetchedAt: "", source: "", providers: [], pending: [] },
  costs: { checkedAt: "", source: "", balanceUsd: null, balanceNote: "",
    budgetText: "", todaySpentUsd: null, todayNote: "", monthSpentUsd: null,
    monthNote: "", daily: [], models: [], subscriptions: [] },
  infra: { generatedAt: "", source: "", todos: [],
    reminder: { count: 0, line: "", quotaAlerts: [], quotaAt: "" },
    freeCount: 0, freeNote: "",
    evolution: { scores: [], recent: [] }, rules: [] },
};

// 本机占位状态：发出去的话、偏好、反应都只存在这个页面内存里，刷新即清。
let inbox: any[] = [{
  id: "inbox-demo-1", text: "这是占位对话。发一句话试试，只会得到占位回复。",
  contextName: "", contextSeat: 0, contextFn: "", contextModel: "",
  contextEffort: "", contextLatest: "", status: "replied",
  reply: "占位回复：真数据接上后，这里换成总指挥的真回复。",
  error: "", createdAt: minsAgo(6), updatedAt: minsAgo(6), repliedAt: minsAgo(5),
}];
let prefs: any = { title: "", density: "cozy", fontScale: "m", bots: {} };
let reactions: any[] = [];
let rooms: any[] = [];
const ok = (extra: any = {}) => Promise.resolve({ ok: true, message: "占位接口：已在本机记下，未发往任何服务器。", ...extra });

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export const api: any = {
  getLiveState: () => Promise.resolve({
    snapshot, source: "stored", readAt: now(), feedMtimeMs: null, diag: "",
    history: [{ at: now(), heartbeat: now(), total: 4, done: 1, running: 1,
      blocked: 1, agents: ["小总", "示例甲", "示例乙"],
      latestEvent: "占位数据", messageCount: 3 }],
    decisions: [],
  }),
  getRoutes: () => Promise.resolve({ functions: [
    { name: "总指挥", agents: [{ name: "小总", seat: 1, model: "示例模型",
      effort: "中", count: 3, latest: "盯全局", last: minsAgo(2), running: true }] },
    { name: "前端", agents: [{ name: "示例甲", seat: 2, model: "示例模型",
      effort: "中", count: 2, latest: "改顶部小按钮", last: minsAgo(3), running: true }] },
    { name: "审查", agents: [{ name: "示例乙", seat: 3, model: "示例模型",
      effort: "中", count: 1, latest: "等拍板", last: minsAgo(8), running: false }] },
  ] }),
  getAgentRoute: () => Promise.resolve({ name: "", nodes: [] }),
  getInbox: () => Promise.resolve({
    messages: inbox,
    unreplied: inbox.filter((m) => m.status === "pending").length,
  }),
  getPrefs: () => Promise.resolve({ prefs }),
  savePrefs: (a: any) => { prefs = a.prefs; return ok(); },
  getRooms: () => Promise.resolve({ rooms }),
  getRoom: () => Promise.resolve({ room: null, messages: [] }),
  getReactions: () => Promise.resolve({ reactions }),
  getAwards: () => Promise.resolve({ awards: [] }),
  getQueue: () => Promise.resolve({ items: [] }),
  getTemplates: () => Promise.resolve({ templates: [] }),
  getDailyReports: () => Promise.resolve({ reports: [] }),
  getFeishu: () => Promise.resolve({ groupName: "", draft: "", updatedAt: "" }),
  getMessages: () => Promise.resolve({ messages: snapshot.messages }),
  searchHistory: () => Promise.resolve({ results: [], messages: [] }),
  listHandoffs: () => Promise.resolve({ handoffs: [] }),
};

// 写操作：全部只改本机占位状态，形状照页面期望返回。
Object.assign(api, {
  refreshFromWorkspace: () => ok(),
  sendMessage: (a: any) => {
    const m = { id: a.id || `inbox-${Date.now()}`, text: a.text || "",
      contextName: a.contextName || "", contextSeat: a.contextSeat || 0,
      contextFn: a.contextFn || "", contextModel: a.contextModel || "",
      contextEffort: a.contextEffort || "", contextLatest: a.contextLatest || "",
      status: "replied", reply: "占位回复：这是前端壳，接真数据后换成真回复。",
      error: "", createdAt: now(), updatedAt: now(), repliedAt: now() };
    inbox = [...inbox, m];
    return Promise.resolve({ message: m });
  },
  resendMessage: () => ok(),
  sendRoomMessage: (a: any) => Promise.resolve({ message: {
    id: a.id || `room-${Date.now()}`, roomId: a.roomId || "", from: "我",
    text: a.text || "", status: "sent", createdAt: now() } }),
  resendRoomMessage: () => ok(),
  markRoomMessageFailed: () => ok(),
  createRoom: (a: any) => {
    const room = { id: `room-${Date.now()}`, title: a.title || "示例群",
      kind: a.kind || "group", members: a.members || [], memory: "",
      createdAt: now(), updatedAt: now(), lastText: "", lastAt: now(), unread: 0 };
    rooms = [...rooms, room];
    return Promise.resolve({ room });
  },
  updateRoom: () => ok(), deleteRoom: () => ok(),
  decideGate: () => ok(), undoDecision: () => ok(),
  setReaction: (a: any) => { reactions = [...reactions, a]; return ok({ reactions }); },
  grantAward: () => ok(), revokeAward: () => ok(),
  saveTemplate: () => ok(), deleteTemplate: () => ok(),
  saveFeishu: () => ok(), generateDailyReport: () => ok(),
  retryQueue: () => ok(), createHandoff: () => ok(),
  updateHandoffStatus: () => ok(),
});

// 输入框长度上限（原版由服务端 schema 自动生成，壳里手写同一组数字，
// 页面用 {...FIELDS.动作.字段} 展开到 input/textarea 上）。
export const FIELDS: any = {
  createRoom: { title: { maxLength: 60, required: true } },
  updateRoom: { title: { maxLength: 60 }, memory: { maxLength: 6000 } },
  sendRoomMessage: { text: { maxLength: 4000, required: true } },
  sendMessage: { text: { maxLength: 4000, required: true } },
  grantAward: { reason: { maxLength: 200, required: true } },
  saveTemplate: { title: { maxLength: 60, required: true }, body: { maxLength: 4000, required: true } },
  searchHistory: { query: { maxLength: 100, required: true } },
  getMessages: { query: { maxLength: 100 } },
  saveFeishu: { groupName: { maxLength: 80 }, draft: { maxLength: 2000 } },
};
