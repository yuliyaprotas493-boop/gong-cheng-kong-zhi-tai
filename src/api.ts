// ============================================================
// 数据接口 —— 前端唯一的数据入口。
//
// 只显示真数据：同源真文件（console-snapshot / sansheng-live /
// realtime-search-live / dashboard-live / bot-quota-live /
// score-ledger）读到什么显示什么；读不到一律回空状态
// （空列表、零计数、未连接），不编造任何成员、任务、群聊、
// 额度或账目。写操作在未接后端时只记本页内存并明说未连接，
// 不冒充已送达、已保存到服务器。
// ============================================================

import { sanshengStale } from "./sanshengPolicy";
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type ApiResponse<_T = unknown, _K extends string = string> = any;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;
import { LEDGER_LIVE_EMPTY, FILE_INDEX_LIVE_EMPTY, parseLedgerLive, parseFileIndexLive } from "./ui/RustLiveCards";

const now = () => new Date().toISOString();
// 第二波延后（2026-12-18 加载慢急修）：实时搜查/三省六部/数据仪表盘/
// 奖惩账本只喂子页与「更多」角标，不喂首屏总览。冷开时它们与 snapshot
// 齐发抢连接与主线程解析；改为首次读取等 snapshot 先回来再发（snapshot
// 挂住时 2 秒兜底放行，不被它绑架），首屏带宽先给真数据。只延后首次，
// 之后的轮询/手动刷新走已放行的闸门不再等；用户抢先点进对应子页时，
// 该页先显空状态明标、数据随后到。注：原想等 requestIdleCallback，实测
// 挂载后主线程立刻空闲、闸门只晚 15ms 放行，等于没延后，故改等 snapshot。
const DEFER_FIRST_FETCH = new Set([
  "./realtime-search-live.json",
  "./sansheng-live.json",
  "./dashboard-live.json",
  "./score-ledger.json",
  "./skill-registry-live.json",
  "./alarm-summary-live.json",
  "./advisory-live.json",
  "./supervisor-liveness-live.json",
  "./snapshot-loop-public.json",
]);
let firstScreenGate: Promise<void> | null = null;
let releaseFirstScreenGate: (() => void) | null = null;
let snapshotSettled = false;
const waitFirstScreenOnce = () =>
  snapshotSettled
    ? Promise.resolve()
    : (firstScreenGate ??= new Promise<void>((resolve) => {
        releaseFirstScreenGate = resolve;
        setTimeout(resolve, 2000);
      }));
// 同源数据文件读取统一超时：服务器挂起/慢响应时 4 秒快速降级为空状态，
// 不让首屏无限停在「读取中…」（开箱无数据文件时 404 本就秒回，超时只兜挂起）。
// getLiveState 捕获超时后回空快照 + diag 明标「还没接上数据（读取超时…）」，
// 主区不无限转圈；重试走界面刷新（live.refetch）。
const fetchJson = async (url: string, timeoutMs = 4000): Promise<Any> => {
  if (DEFER_FIRST_FETCH.has(url)) await waitFirstScreenOnce();
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const r = await fetch(url, { cache: "no-store", signal: ctrl.signal });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError")
      throw new Error(`读取超时（${timeoutMs / 1000} 秒没回应）`);
    // dev 下数据文件缺失会被 SPA 回退成 index.html，r.json() 抛英文
    // SyntaxError；上屏只给人话分类，原始报错进 console（刑部开箱条件）。
    if (e instanceof SyntaxError) {
      console.warn("[api] 返回的不是数据", url, e);
      throw new Error("返回的不是数据（数据文件还没生成或被页面回退）");
    }
    if (e instanceof TypeError) {
      console.warn("[api] 连不上数据服务", url, e);
      throw new Error("连不上数据服务");
    }
    throw e;
  } finally {
    // snapshot 首回（成功或失败都算）放行第二波闸门。
    if (url === "./console-snapshot.json") {
      snapshotSettled = true;
      releaseFirstScreenGate?.();
    }
    clearTimeout(timer);
  }
};
let seq = 1000;
const nextId = (p: string) => `${p}-${++seq}`;
const ok = (extra: Any = {}) =>
  Promise.resolve({ ok: true, message: "未连接", ...extra });

// ---------- 本页内存状态（初始全空，刷新清零） ----------
const state: Any = {
  tasks: [] as Any[],
  decisions: [] as Any[],
  inbox: [] as Any[],
  prefs: { title: "", density: "cozy", fontScale: "m", bots: {} },
  reactions: {} as Record<string, string>,
  rooms: [] as Any[],
  roomMessages: [] as Any[],
  awards: [] as Any[],
  queue: [] as Any[],
  routines: [] as Any[],
  templates: [] as Any[],
  dailyReports: [] as Any[],
  feishu: { status: "unbound", hasAppId: false, hasAppSecret: false, hasChatId: false, groupName: "", responderCn: "", draft: "" },
  handoffs: [] as Any[],
  approvals: [] as Any[],
  approvalHistory: [] as Any[],
  dispositions: [] as Any[],
  contextPolicy: { autoCompact: true, thresholdTokens: 200000, thresholdPct: 80, archiveIdleHours: 72 },
  contextPolicyUpdatedAt: "",
  contextDecisions: [] as Any[],
  contextApprovals: [] as Any[],
  contextLog: [] as Any[],
  memoryAudit: [] as Any[],
  profiles: {} as Record<string, Any>,
  fileTransfers: [] as Any[],
  browserAuth: [] as Any[],
  browserOps: [] as Any[],
  skillsDisk: [] as Any[],
  skillHistory: [] as Any[],
  costRows: [] as Any[],
  events: [] as Any[],
};

const roomMsg = (id: string, roomId: string, fromKind: string, fromCn: string, text: string, extra: Any = {}) => ({
  id, roomId, parentId: "", fromKind, fromKey: fromCn, fromCn, text, mentions: [],
  status: "pending", error: "", createdAt: now(), updatedAt: now(),
  replyMode: "admin", queueStatus: "", queueTo: "", queueError: "", ...extra,
});
const queueEntry = (id: string, from: string, to: string, text: string, status: string, extra: Any = {}) => ({
  id, to, from, text, replyTo: "", status, error: "", priority: 0, roomStatus: "",
  attempts: 0, maxAttempts: 5, nextAttemptAt: "", deliveredAt: "",
  readAt: "", roomId: "", roomMessageId: "", createdAt: now(), updatedAt: now(), ...extra,
});
const pushEvent = (kind: string, summary: string) => {
  const seqNo = (state.events[state.events.length - 1]?.seq ?? 0) + 1;
  state.events.push({ seq: seqNo, kind, summary, source: "本页", createdAt: now() });
};

// ---------- 空快照（getLiveState 的 snapshot 形状，数值全零/空） ----------
function buildSnapshot(): Any {
  return {
    updated: "", heartbeat: "",
    tasks: [...state.tasks],
    agents: [],
    events: [],
    messages: [],
    budget: { relayUsd: null, priceCapOutputUsdPerM: 0, spendCapPct: 0, compliant: [], banned: [] },
    roles: [],
    ledger: [],
    patrol: { at: "", healed: [], lines: [] },
    notes: [],
    opportunities: [],
    routes: [],
    agentMeta: [],
    orca: {
      connected: false, note: "未连接", readAt: "",
      serverRunning: null, runCount: -1, messageCount: -1, terminalCount: -1,
      sixLines: [], liveReadAt: "", liveServerRunning: null, tasks: [], gates: [],
    },
    git: { readAt: "", repos: [] },
    institution: { readAt: "", text: "" },
    quota: { fetchedAt: "", source: "", providers: [], pending: [] },
    costs: {
      checkedAt: "", source: "", balanceUsd: null, balanceNote: "未连接",
      budgetText: "", todaySpentUsd: null, todayNote: "未连接",
      monthSpentUsd: null, monthNote: "未连接",
      daily: [], models: [], subscriptions: [],
    },
    infra: {
      generatedAt: "", source: "", todos: [],
      reminder: { count: 0, line: "", quotaAlerts: [], quotaAt: "" },
      freeCount: 0, freeNote: "",
      evolution: { scores: [], recent: [] },
      rules: [],
    },
    sessionsLive: {
      generatedAt: "", counts: { sessions: 0, running: 0, waiting: 0 },
      byAgent: [], waitingForYou: [], sessions: [],
    },
    contextLive: {
      generatedAt: "", policy: state.contextPolicy, counts: {},
      sessions: [], seats: [], seatsReadError: "",
      sessionsTotal: 0, sessionsTruncated: 0, readError: "",
      approvals: state.contextApprovals, log: state.contextLog,
    },
    costLive: {
      generatedAt: "", verdict: "", ledgerRows: 0, unknownUsd: 0, rows: [],
      byPerson: [], activity: { totalMessages: 0, byPerson: [] },
      amountAccount: { generatedAt: "", estimateNote: "", channels: [], totalsByCurrency: {} },
    },
    browserEvents: [],
    ledgerLive: LEDGER_LIVE_EMPTY,
    fileIndexLive: FILE_INDEX_LIVE_EMPTY,
  };
}

// ---------- 通道类型台账（bot-quota-live.json v2，真测事实，宁缺不编） ----------
export type ChannelLedgerRow = {
  provider: string; label: string; channelTypeLabel: string; statusLabel: string;
  weekRemainPct: number | null; statusBasis: string; quotaRead: string;
  flags: string[]; action: { login: string; fillKey: string; rotateKey: string }; note: string;
};
export type ChannelLedger = {
  wired: boolean; checkedAt: string; stale: boolean; staleReason: string;
  readError?: string; typeLabels: Record<string, string>;
  statusLabels: Record<string, string>; channels: ChannelLedgerRow[];
};
const CHANNEL_LEDGER_EMPTY: ChannelLedger = {
  wired: false, checkedAt: "", stale: false, staleReason: "",
  typeLabels: {}, statusLabels: {}, channels: [],
};

// 实时搜查 / 三省六部读不到时的空状态（形状齐全、计数为零）
const realtimeEmpty = (readError: string) => ({
  schema: "console-realtime-search/v1", generatedAt: "", stateDir: "",
  wired: false, readError,
  daemon: { running: false, pid: null, startedAt: "", logAgeSec: null },
  seq: 0, pending: 0,
  counts: { sources: 0, ok: 0, noChange: 0, errors: 0, newEntries: 0, pageChanges: 0, hubPushes: 0 },
  eventsTotal: 0, eventsShown: 0, lastCheckedAt: "", lastCheckedAgeSec: null,
  sources: [], events: [], errors: [],
});
const sanshengEmpty = (readError: string) => ({
  schema: "console-sansheng/v1", generatedAt: "", wired: false, readError,
  stale: true, staleReason: "没读到数据",
  ledgerStatus: "unknown", stuckMin: 30,
  roles: [], departments: [],
  stages: [
    { key: "triage", label: "太子分拣", count: null }, { key: "planning", label: "中书规划", count: null },
    { key: "review", label: "门下审查", count: null }, { key: "dispatch", label: "尚书派发", count: null },
    { key: "executing", label: "六部执行", count: null }, { key: "acceptance", label: "验收", count: null },
    { key: "done", label: "已完成", count: null },
  ],
  tasks: [], rejections: [], patrol: [],
});
const dashboardEmpty = (readError: string) => ({
  schema: "console-dashboard/v1", generatedAt: "", source: "", wired: false, readError,
  scanSeconds: 0, scanComplete: false,
  server: {
    cpuPercent: 0, cpuCores: 0, loadAvg: [],
    memory: { total: 0, used: 0, available: 0, swapTotal: 0, swapUsed: 0 },
    diskHome: { path: "", total: 0, used: 0, free: 0 },
    diskRoot: { path: "", total: 0, used: 0, free: 0 },
  },
  workspaceTotalBytes: 0, workspaces: [], departments: [], deptRules: [],
  weights: { privacy: { bytes: 0, count: 0 }, important: { bytes: 0, count: 0 }, cleanable: { bytes: 0, count: 0 } },
  cleanable: { items: [], whitelist: "" }, cleanChannel: "",
});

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
    state.profiles[botKey] = {
      botKey, duty: "", instructions: "", modelOverride: "", effortOverride: "",
      backupModel: "", routeNote: "", memoryOn: true, skills: [],
      routines: state.routines.filter((r: Any) => r.botKey === botKey).map((r: Any) => r.title),
      updatedAt: "",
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

// 上下文水位归一 (2026-12-18 水位急修): 快照里 sessions 缺失 (旧版
// Rust 把水位行裁掉) 时明标 readError, 不让 generatedAt 有值、列表
// 恒空冒充"0 个会话"; null 数值归一 -1/0 (null>=0 为 true 会显假数),
// 字符串 null 归一 ""。真读数原样保留, 不编不补。
const normalizeContextLive = (raw: Any, fallback: Any): Any => {
  if (!raw || typeof raw !== "object") return fallback;
  const num = (v: Any, fb: number) =>
    typeof v === "number" && Number.isFinite(v) ? v : fb;
  const str = (v: Any) => (typeof v === "string" ? v : "");
  const hasSessions = Array.isArray(raw.sessions);
  const sessions = (hasSessions ? raw.sessions : []).map((s: Any) => ({
    agent: str(s?.agent), sessionId: str(s?.sessionId ?? s?.id),
    title: str(s?.title), model: str(s?.model), state: str(s?.state),
    lastActivityAt: str(s?.lastActivityAt),
    contextTokens: num(s?.contextTokens, -1),
    cumulativeTokens: num(s?.cumulativeTokens, 0),
    windowTokens: num(s?.windowTokens, 0),
    usedPct: num(s?.usedPct, -1),
    overLine: s?.overLine === true,
    action: str(s?.action), actionNote: str(s?.actionNote),
    unknownReason: str(s?.unknownReason),
    contextEstimated: s?.contextEstimated === true,
    seatId: str(s?.seatId), seatName: str(s?.seatName),
    fallbackLowerBound: num(
      s?.fallbackLowerBound ?? s?.fallbackEstimate?.tokensLowerBound, 0),
    lastCompact: s?.lastCompact && typeof s.lastCompact === "object"
      ? { at: str(s.lastCompact.at),
          beforeTokens: num(s.lastCompact.beforeTokens, 0),
          afterTokens: num(s.lastCompact.afterTokens, 0),
          trigger: str(s.lastCompact.trigger) }
      : null,
  }));
  // 逐席水位 (2026-12-18 水位B): seats 缺失 = 旧版快照没带逐席行,
  // 明标 seatsReadError, 不让页面拿同平台会话冒充本席, 不显 0/空白。
  const hasSeats = Array.isArray(raw.seats);
  const seats = (hasSeats ? raw.seats : []).map((s: Any) => ({
    seatId: str(s?.seatId), name: str(s?.name), fn: str(s?.fn),
    channel: str(s?.channel),
    contextTokens: num(s?.contextTokens, -1),
    windowTokens: num(s?.windowTokens, 0),
    usedPct: num(s?.usedPct, -1),
    agent: str(s?.agent), model: str(s?.model), title: str(s?.title),
    lastActivityAt: str(s?.lastActivityAt),
    contextEstimated: s?.contextEstimated === true,
    source: str(s?.source),
    unknownReason: str(s?.unknownReason), reasonText: str(s?.reasonText),
  }));
  return {
    ...fallback, ...raw,
    generatedAt: str(raw.generatedAt),
    policy: raw.policy && typeof raw.policy === "object"
      ? { ...fallback.policy, ...raw.policy } : fallback.policy,
    counts: raw.counts && typeof raw.counts === "object" ? raw.counts : {},
    sessions,
    seats,
    seatsReadError: hasSeats ? "" :
      "逐席水位行没进快照（旧版快照裁掉了），每席水位读不到，不是 0；等新快照生成。",
    sessionsTotal: num(raw.sessionsTotal, sessions.length),
    sessionsTruncated: num(raw.sessionsTruncated, 0),
    approvals: Array.isArray(raw.approvals) ? raw.approvals : fallback.approvals,
    log: Array.isArray(raw.log) ? raw.log : fallback.log,
    readError: hasSessions ? "" :
      "水位汇总到了，但每条会话的水位行没进快照（旧版快照裁掉了），每个 BOT 的水位读不到，不是 0。",
  };
};

// 任务真源（加速前端12-B）：同源 tasks-live.json（console-tasks/v1，
// A 路后端产）。任务是首屏总览真数，不进 DEFER_FIRST_FETCH 第二波，
// 与 snapshot 并行发；读不到/形状不对/过期只回明标原因，绝不拖垮
// snapshot 分支、绝不编任务件数。state 四分 unregistered/empty/ok/
// error 由后端明标；只有 ok/empty 且逐条形状合格才填任务并去明标，
// empty 是真空（共 0 件），unregistered/error 不是真空。
// generatedAt 过期阈值 300 秒，与技能供给（skill-registry-live）同口径。
const TASKS_LIVE_STALE_SEC = 300;
// 刑部审加速前端12条件6：任务 fetch 单独短超时 1.5 秒（snapshot 仍
// 4 秒不变）——供给挂起时首屏不等满 4 秒，超时转明标，任务数据
// 下轮轮询补上；正常供给仍首屏真数。
const TASKS_LIVE_TIMEOUT_MS = 1500;
const normalizeTasksLiveItem = (t: Any): Any => {
  const str = (v: Any) => (typeof v === "string" ? v : "");
  const arr = (v: Any) => (Array.isArray(v) ? v.map((x) => String(x)) : []);
  return {
    id: str(t.id), title: str(t.title), owner: str(t.owner),
    reviewer: str(t.reviewer), status: str(t.status),
    ledgerStatus: str(t.ledgerStatus), statusNote: str(t.statusNote),
    nextAction: str(t.nextAction), acceptance: str(t.acceptance),
    dependsOn: arr(t.dependsOn), line: str(t.line),
    priority: typeof t.priority === "number" || typeof t.priority === "string" ? t.priority : "",
    createdAt: str(t.createdAt), lastActivityAt: str(t.lastActivityAt),
    completedAt: str(t.completedAt), evidence: str(t.evidence),
    branch: str(t.branch), worktree: str(t.worktree),
    previewUrl: str(t.previewUrl), diffText: str(t.diffText),
    diffSummary: str(t.diffSummary), spec: str(t.spec), body: str(t.body),
    subject: str(t.subject), dispatchTo: str(t.dispatchTo),
    filesModified: arr(t.filesModified), writePaths: arr(t.writePaths),
    testCommands: arr(t.testCommands),
  };
};
type TasksLiveResult = { wired: boolean; tasks: Any[]; generatedAt: string; reason: string; demo: boolean };
const tasksLiveFail = (reason: string, demo = false): TasksLiveResult =>
  ({ wired: false, tasks: [], generatedAt: "", reason, demo });
const fetchTasksLive = async (): Promise<TasksLiveResult> => {
  try {
    const d = await fetchJson("./tasks-live.json", TASKS_LIVE_TIMEOUT_MS);
    // demo 标记双源取或（刑部改法）：tasks-live 单独 demo:true 横幅也要亮，
    // 故形状校验前先摘标记，失败分支也透传。
    const isDemo = !!d && d.demo === true;
    if (!d || d.schema !== "console-tasks/v1")
      return tasksLiveFail("数据形状不对（schema 不是 console-tasks/v1）", isDemo);
    if (!["unregistered", "empty", "ok", "error"].includes(d.state))
      return tasksLiveFail(`数据形状不对（state=${String(d.state ?? "")} 不认）`, isDemo);
    const reason = typeof d.reason === "string" && d.reason ? `：${d.reason}` : "";
    if (d.state === "unregistered")
      return tasksLiveFail(`任务真源还没登记${reason}`, isDemo);
    if (d.state === "error")
      return tasksLiveFail(`任务真源供给报错${reason}`, isDemo);
    const genMs = Date.parse(typeof d.generatedAt === "string" ? d.generatedAt : "");
    if (!Number.isFinite(genMs))
      return tasksLiveFail("数据形状不对（generatedAt 读不到，没法判新鲜）", isDemo);
    const ageSec = Math.round((Date.now() - genMs) / 1000);
    // 刑部审加速前端12条件3：generatedAt 在未来（时钟/供给时间对不上）
    // 不接通，与 snapshot_loop 心跳 <-5 守卫同口径，保留明标。
    if (ageSec < -5)
      return tasksLiveFail(`任务真源时间对不上（generatedAt 在未来 ${-ageSec} 秒），任务件数读不到，不是没活干`, isDemo);
    if (ageSec > TASKS_LIVE_STALE_SEC)
      return tasksLiveFail(`任务真源数据已过期 ${ageSec} 秒没更新（超过 ${TASKS_LIVE_STALE_SEC} 秒），任务件数读不到，不是没活干`, isDemo);
    if (!Array.isArray(d.tasks))
      return tasksLiveFail("数据形状不对（tasks 不是数组）", isDemo);
    if (d.state === "empty" && d.tasks.length > 0)
      return tasksLiveFail("数据形状不对（state=empty 却带着任务条目）", isDemo);
    // 条件3：total 须整数且=条数（缺失/null/小数/字符串都算形状不对，
    // 不再只在 typeof=number 时比对）；ok 须 total>0、empty 须 total=0。
    if (!Number.isInteger(d.total) || d.total !== d.tasks.length)
      return tasksLiveFail(`数据形状不对（total=${String(d.total)} 与任务条数 ${d.tasks.length} 对不上）`, isDemo);
    if (d.state === "ok" && d.total === 0)
      return tasksLiveFail("数据形状不对（state=ok 却 0 条任务）", isDemo);
    if (d.state === "empty" && d.total !== 0)
      return tasksLiveFail("数据形状不对（state=empty 却 total 不是 0）", isDemo);
    for (let i = 0; i < d.tasks.length; i++) {
      const t = d.tasks[i];
      if (!t || typeof t !== "object"
          || typeof t.id !== "string" || !t.id
          || typeof t.title !== "string"
          || typeof t.status !== "string" || !t.status)
        return tasksLiveFail(`数据形状不对（第 ${i + 1} 件任务缺 id/title/status）`, isDemo);
    }
    return { wired: true, tasks: d.tasks.map(normalizeTasksLiveItem), generatedAt: d.generatedAt, reason: "", demo: isDemo };
  } catch (e) {
    return tasksLiveFail(e instanceof Error ? e.message : "读取失败");
  }
};

// 技能登记 degraded 跨字段归一（加速学习24返工，刑部条件1）：
// 口径选「矛盾归一 null（未知警告）」，不升 true 冒充已确认降级。
// ok/empty 时 false 仅当 reasons 为空数组且 residualCounts 六键
// 齐全（不多不少）、均为非负整数且全0；true 仅当 reasons 非空、
// 全为非空字符串且 counts 至少一键>0。degraded 非布尔、reasons
// 缺失/非数组/含非字符串、counts 缺失/非对象/缺键/多键/负数/
// 非整数，或 degraded 与 reasons/counts 互相矛盾，一律 null
// （面板显「降级状态未知」不假绿）。error/unregistered 恒 null
// +reasons=[]+counts=null，不受供给残余字段影响。
export const normalizeSkillRegistryDegraded = (d: Any): Any => {
  if (!d || (d.state !== "ok" && d.state !== "empty"))
    return { degraded: null, degradedReasons: [], residualCounts: null };
  const keys = ["legacy", "noncanonical", "homeResidual",
                "unbound", "invalid", "orphan"];
  const reasonsOk = Array.isArray(d.degradedReasons)
    && d.degradedReasons.every((x: Any) =>
         typeof x === "string" && x.trim() !== "");
  const c = d.residualCounts;
  const countsOk = !!c && typeof c === "object" && !Array.isArray(c)
    && Object.keys(c).length === keys.length
    && keys.every((k) => Number.isSafeInteger(c[k]) && c[k] >= 0);
  if (typeof d.degraded !== "boolean" || !reasonsOk || !countsOk)
    return { degraded: null,
             degradedReasons: reasonsOk ? d.degradedReasons : [],
             residualCounts: countsOk ? c : null };
  const anyResidual = keys.some((k) => c[k] > 0);
  const consistent = d.degraded
    ? d.degradedReasons.length > 0 && anyResidual
    : d.degradedReasons.length === 0 && !anyResidual;
  return { degraded: consistent ? d.degraded : null,
           degradedReasons: d.degradedReasons, residualCounts: c };
};

// demo 隔离占位（demo.mjs 写的 demo:true 无真 schema 文件）空态措辞：
// 占位是故意隔离、不是供给没发布，逐源严格判 d.demo===true 才换话，
// 真缺失/形状不对保留「供给还没发布」原话（真渲染2）。
const DEMO_PLACEHOLDER_NOTE = "演示隔离占位（demo:true），不是现况，真供给未接入演示页";
const isDemoPlaceholder = (d: Any) => !!d && d.demo === true;

export type ApiClient = Record<string, (args?: Any) => Promise<Any>>;
export const api: ApiClient = {
  // ----- 全局状态：优先读 Rust 核心真快照，读不到回空状态 -----
  getLiveState: async () => {
    const base = buildSnapshot();
    // 任务真源与 snapshot 并行发（首屏真数，不延后第二波）；它自带
    // catch 回明标原因，读不到不拖垮 snapshot 分支。snapshot 本身
    // 失败/形状不对时维持原分支，不拿任务数据冒充整页数据。
    const tasksLivePromise = fetchTasksLive();
    try {
      const d = await fetchJson("./console-snapshot.json");
      if (d && d.schema === "console-snapshot/v2" && d.firstScreen) {
        const fs = d.firstScreen;
        if (fs.sessionsLive) {
          base.sessionsLive = { ...base.sessionsLive, ...fs.sessionsLive,
            counts: { ...base.sessionsLive.counts, ...(fs.sessionsLive.counts || {}) } };
        }
        if (fs.contextLive) base.contextLive = normalizeContextLive(fs.contextLive, base.contextLive);
        if (fs.costLive) {
          base.costLive = { ...base.costLive,
            generatedAt: fs.costLive.generatedAt || base.costLive.generatedAt,
            verdict: fs.costLive.verdict || base.costLive.verdict,
            ledgerRows: typeof fs.costLive.ledgerRows === "number" ? fs.costLive.ledgerRows : base.costLive.ledgerRows };
        }
        // 人员列表接真会话 (P2/P3): 真名/席位来自 collector bots_map 映射,
        // 标题不是文件名; unverified 映射「可能卡住」不丢弃; 去重键 sessionId。
        const sess = Array.isArray(base.sessionsLive.sessions) ? base.sessionsLive.sessions : [];
        const seenName = new Map<string, number>();
        base.agents = sess
          .filter((s: Any) => s.state === "running" || s.state === "unverified")
          .map((s: Any, i: number) => {
            let name = s.displayName || s.seatName || s.agent || `会话${i + 1}`;
            const n = (seenName.get(name) ?? 0) + 1;
            seenName.set(name, n);
            if (n > 1) name = `${name}·${String(s.title || s.sessionId || n).slice(0, 18)}`;
            return {
              legion: name,
              sessionId: s.sessionId || "",
              seat: 0,
              fn: s.fn || "其他职能",
              model: s.model || s.agent || "",
              effort: "",
              status: s.state === "running" ? "RUNNING" : "UNVERIFIED",
              thinking: s.state === "unverified" ? "可能卡住(10-30分钟没动静)" : "",
              task: s.title || "",
              updatedAt: s.lastActivityAt || d.generatedAt || now(),
            };
          });
        base.ledgerLive = parseLedgerLive(fs.ledgerLive);
        base.fileIndexLive = parseFileIndexLive(fs.fileIndexLive);
        const activeWorking = d.working?.activeWorking ?? base.sessionsLive.counts.running ?? 0;
        const genMs = typeof d.generatedAtMs === "number" ? d.generatedAtMs
          : Date.parse(d.generatedAt || "");
        const ageSec = Number.isFinite(genMs) ? Math.max(0, Math.round((Date.now() - genMs) / 1000)) : null;
        const unverified = base.sessionsLive.counts.unverified ?? d.working?.sessionsUnverified ?? 0;
        const truncated = base.sessionsLive.counts.truncated ?? d.working?.sessionsTruncated ?? 0;
        // 四态明标 (P4): 过期 / 真没人 / 有人在干 (+可能卡住/截断); 读不到与形状不对在下面分支
        const diag = ageSec !== null && ageSec > 120
          ? `数据已过期 ${Math.floor(ageSec / 60)} 分钟没更新, 下面不是现况(最后 ${activeWorking} 人在干)`
          : activeWorking > 0
            ? `正在干活 ${activeWorking} 人${unverified ? ` · ${unverified} 人可能卡住` : ""}${truncated ? ` · 还有 ${truncated} 个会话没显示` : ""}`
            : `数据新鲜(${ageSec ?? "?"}秒前), 现在真没人在干${unverified ? ` · ${unverified} 人可能卡住` : ""}`;
        // 任务真源接通（ok/empty 且形状合格、未过期）才填真任务并去
        // tasksNote 明标；其余情况 tasks 保持空、保留明标并拼原因，
        // 不编数（加速前端12-B）。
        const tasksLive = await tasksLivePromise;
        const isDemo = d.demo === true || tasksLive.demo === true;
        if (tasksLive.wired) {
          base.tasks = tasksLive.tasks;
          base.dataStatus = { diag, ageSec, demo: isDemo };
        } else {
          base.tasks = [];
          base.dataStatus = { diag, ageSec, demo: isDemo,
            tasksNote: `任务链还没接通新数据：任务页空着不等于没活干，人数和任务件数分开看（任务真源读不到：${tasksLive.reason}）` };
        }
        // 最后更新/存活以快照生成时刻为准: 不写回 heartbeat/updated 时
        // 页面年龄标签整行消失、dataStale 永不触发, 旧数据冒充新鲜。
        base.heartbeat = d.generatedAt || "";
        base.updated = d.generatedAt || "";
        // 历史点：任务接通时是真任务件数口径（kind=tasks，字段齐
        // total/done/running/blocked/latestEvent，WorkLens/HonorsPanels
        // 非 sessions 分支按 done/total 渲染）；未接通维持会话口径，
        // 不许把会话数/在干人数塞进 total/done/running 冒充件数。
        const latestTask = tasksLive.wired
          ? [...tasksLive.tasks].sort((a, b) =>
              (Date.parse(b.lastActivityAt || "") || 0) - (Date.parse(a.lastActivityAt || "") || 0))[0]
          : undefined;
        const history = tasksLive.wired
          ? [{ at: tasksLive.generatedAt || d.generatedAt || now(),
              heartbeat: tasksLive.generatedAt || d.generatedAt || now(),
              kind: "tasks",
              total: tasksLive.tasks.length,
              done: tasksLive.tasks.filter((t: Any) => t.status === "DONE").length,
              running: tasksLive.tasks.filter((t: Any) => t.status === "RUNNING").length,
              // 条件7：等待数与任务页同口径——卡住了（BLOCKED）+待拍板
              // +停滞/待输入都算在等，不再只数 BLOCKED 少报。
              blocked: tasksLive.tasks.filter((t: Any) =>
                ["BLOCKED", "待拍板", "停滞/待输入"].includes(t.status)).length,
              latestEvent: latestTask ? `最近动静：${latestTask.title}（${latestTask.status}）` : "",
              agents: [], messageCount: 0 }]
          : [{ at: d.generatedAt || now(), heartbeat: d.generatedAt || now(),
              kind: "sessions",
              sessions: base.sessionsLive.counts.sessions ?? 0,
              activeWorking,
              waitingPeople: base.sessionsLive.counts.waiting ?? 0,
              tasksNote: "任务历史还没接通：这里是会话和人数，不是任务件数",
              agents: [], latestEvent: "", messageCount: 0 }];
        return {
          snapshot: base, source: "workspace",
          readAt: d.generatedAt || now(), feedMtimeMs: d.generatedAtMs ?? null,
          diag,
          decisions: state.decisions,
          history,
        };
      }
      // demo 双源取或（刑部条件1）：快照形状不对也看两源标记，
      // tasks-live 单独 demo:true 横幅也要亮，不拿任务数据冒充整页。
      const tasksLiveBadShape = await tasksLivePromise;
      base.dataStatus = { diag: "数据形状不对: 快照版本不认, 不是没人在干", ageSec: null,
        demo: (!!d && d.demo === true) || tasksLiveBadShape.demo === true,
        tasksNote: "任务链还没接通新数据：任务页空着不等于没活干" };
      return {
        snapshot: base, source: "stored", readAt: now(), feedMtimeMs: null,
        diag: base.dataStatus.diag, decisions: state.decisions, history: [],
      };
    } catch (e) {
      // 文案按错误分(刑部审开箱条件2): 404=还没接数据(开箱空状态);
      // 5xx/超时/网络失败=数据服务真没回应, 不许也说"不是坏了"。
      const msg = e instanceof Error ? e.message : "读取失败";
      const diag = msg === "HTTP 404"
        ? `还没接上数据(${msg}): 开箱空状态, 不是坏了, 也不是没人在干; 仓库根跑 npm run doctor 看怎么接`
        : `数据服务没回应/报错(${msg}): 可能没起或坏了, 也不是没人在干; 仓库根跑 npm run doctor 查`;
      // demo 双源取或（刑部条件1）：快照 fetch 失败没读到其标记，
      // 仍 await tasks-live（自带 catch 与超时）透传其 demo，
      // tasks-live 单独 demo:true 横幅也要亮。
      const tasksLiveFetchFail = await tasksLivePromise;
      base.dataStatus = { diag,
        ageSec: null, demo: tasksLiveFetchFail.demo === true,
        tasksNote: "任务链还没接通新数据：任务页空着不等于没活干" };
      return {
        snapshot: base, source: "stored", readAt: now(), feedMtimeMs: null,
        diag: base.dataStatus.diag, decisions: state.decisions, history: [],
      };
    }
  },
  waitLiveEvents: (_a: Any = {}) => Promise.resolve({
    ok: false, latestSeq: 0, events: [], resync: false,
    error: "未连接", healthJson: "",
  }),
  getRealtimeSearch: async () => {
    try {
      const d = await fetchJson("./realtime-search-live.json");
      if (!d || d.schema !== "console-realtime-search/v1") throw new Error("数据形状不对");
      return { ...d, wired: true };
    } catch (e) {
      return realtimeEmpty(`没读到实时搜查数据（${e instanceof Error ? e.message : "读取失败"}）`);
    }
  },
  getSansheng: async () => {
    try {
      const d = await fetchJson("./sansheng-live.json");
      if (!d || d.schema !== "console-sansheng/v1") throw new Error("数据形状不对");
      // 过期标 stale 不丢数据（邮箱意见P2 条目16，阈值后端 staleAfterSec）。
      return { ...d, wired: true, ...sanshengStale(d.generatedAt, d.staleAfterSec, Date.now()) };
    } catch (e) {
      return sanshengEmpty(`没读到三省六部数据（${e instanceof Error ? e.message : "读取失败"}）`);
    }
  },
  getChannelLedger: async (): Promise<ChannelLedger> => {
    try {
      const d = await fetchJson("./bot-quota-live.json");
      if (!d || d.schema !== "bot-quota/v2") throw new Error("数据形状不对（旧版无 channels 节）");
      return {
        wired: true,
        checkedAt: typeof d.checkedAt === "string" ? d.checkedAt : "",
        stale: !!d.stale, staleReason: d.staleReason || "",
        typeLabels: d.channelTypeLabels || {}, statusLabels: d.channelStatusLabels || {},
        channels: (d.channels || []).map((c: Any) => ({
          provider: String(c.provider || ""), label: String(c.label || c.provider || ""),
          channelTypeLabel: String(c.channelTypeLabel || c.channelType || ""),
          statusLabel: String(c.statusLabel || c.status || ""),
          weekRemainPct: typeof c.weekRemainPct === "number" ? c.weekRemainPct : null,
          statusBasis: String(c.statusBasis || ""), quotaRead: String(c.quotaRead || ""),
          flags: Array.isArray(c.flags) ? c.flags.map(String) : [],
          action: { login: String(c.action?.login || ""), fillKey: String(c.action?.fillKey || ""), rotateKey: String(c.action?.rotateKey || "") },
          note: String(c.note || ""),
        })),
      };
    } catch (e) {
      return { ...CHANNEL_LEDGER_EMPTY, wired: false,
        readError: `没读到通道台账（${e instanceof Error ? e.message : "读取失败"}）` };
    }
  },
  getDashboard: async () => {
    try {
      const d = await fetchJson("./dashboard-live.json");
      if (!d || d.schema !== "console-dashboard/v1") throw new Error("数据形状不对");
      return { ...d, wired: true };
    } catch (e) {
      return dashboardEmpty(`暂无数据（${e instanceof Error ? e.message : "读取失败"}）`);
    }
  },
  // 健康聚合（基础线 + goalAutorun 分开）：读不到明标未接通，
  // 不回 ok 冒充通畅（第二阶段 A，刑部条件 A-1/A-2；年龄校验在横幅）。
  getHealth: async () => {
    try {
      const d = await fetchJson("./health-live.json");
      if (!d || d.schema !== "console-health/v1" || !d.goalAutorun)
        throw new Error(isDemoPlaceholder(d) ? DEMO_PLACEHOLDER_NOTE : "数据形状不对（缺 goalAutorun）");
      return { ...d, wired: true };
    } catch (e) {
      const msg = e instanceof Error ? e.message : "读取失败";
      return { wired: false,
        readError: `没读到 health-live.json（${msg}）${msg === DEMO_PLACEHOLDER_NOTE ? "" : "：健康供给还没发布到页面同源"}` };
    }
  },
  // 技能登记读数（加速学习7-B）：只读 skill-registry-live.json（后端
  // 只读重放 skills.jsonl 计数）。state 四分 unregistered/empty/ok/
  // error 由后端明标；供给读不到回 wired=false + readError，
  // 不回 total=0 冒充真空。读侧 degraded（加速学习24+返工）：后端
  // 重放成功回真布尔、error/unregistered 回 null；归一处跨字段
  // 校验（normalizeSkillRegistryDegraded），旧供给缺字段/畸形值/
  // degraded 与 reasons/counts 矛盾一律归一 null（降级状态
  // 未知），不回 false 假绿；读不到同 null。
  getSkillRegistry: async () => {
    try {
      const d = await fetchJson("./skill-registry-live.json");
      if (!d || d.schema !== "console-skill-registry/v1"
          || !["unregistered", "empty", "ok", "error"].includes(d.state))
        throw new Error(isDemoPlaceholder(d) ? DEMO_PLACEHOLDER_NOTE : "数据形状不对");
      return { ...d, wired: true, ...normalizeSkillRegistryDegraded(d) };
    } catch (e) {
      const msg = e instanceof Error ? e.message : "读取失败";
      return { wired: false, state: "unavailable", total: null,
        byStatus: null, recent: [], eventCount: null, generatedAt: "",
        storeMtime: "", reason: "", degraded: null, degradedReasons: [],
        residualCounts: null,
        readError: `没读到技能登记读数（${msg}）${msg === DEMO_PLACEHOLDER_NOTE ? "" : "：供给还没发布到页面同源"}` };
    }
  },
  // 同步登记真读（2026-12-20 绽定全体一致）：scripts/sync_registry.py
  // 生成 sync-registry-live.json，席位技能/何时用/提示词指纹真源，
  // 读不到明标不回写死假数据。
  getSyncRegistry: async () => {
    try {
      const d = await fetchJson("./sync-registry-live.json");
      if (!d || d.schema !== "console-sync-registry/v1" || !Array.isArray(d.seats))
        throw new Error("数据形状不对");
      return { ...d, wired: true };
    } catch (e) {
      return { wired: false, seats: [], counts: null, generatedAt: "",
        readError: "同步登记读不到：供给还没发布到页面同源" };
    }
  },
  // 告警汇总接读（加速学习14）：只读 alarm-summary-live.json
  // （alarm-summary-live/v1，learning_alarms deliver 双发）。形状
  // 校验在 alarmSummaryView；读不到回 wired=false + readError，
  // 不回 count=0 冒充无告警。
  getAlarmSummary: async () => {
    try {
      const d = await fetchJson("./alarm-summary-live.json");
      if (!d || d.schema !== "alarm-summary-live/v1")
        throw new Error(isDemoPlaceholder(d) ? DEMO_PLACEHOLDER_NOTE : "数据形状不对（schema 不是 alarm-summary-live/v1）");
      return { ...d, wired: true };
    } catch (e) {
      const msg = e instanceof Error ? e.message : "读取失败";
      return { wired: false, state: "unavailable", count: null,
        latest: null, entries: [], generatedAt: "", markdown: "",
        readError: `没读到告警汇总（${msg}）${msg === DEMO_PLACEHOLDER_NOTE ? "" : "：供给还没发布到页面同源"}` };
    }
  },
  // advisory 附加核对接读（DeepSeek编码5）：只读 advisory-live.json
  // （advisory-live/v1，advisory_live.py 只读组装 + snapshot_loop
  // 2f 双发）。形状校验在 advisorySummaryView；读不到/形状不对
  // 直接抛错走横幅三态（读取失败明标），不回空对象冒充核对通过，
  // advisory 永不改既有判定。
  getAdvisorySummary: async () => {
    const d = await fetchJson("./advisory-live.json");
    if (!d || d.schema !== "advisory-live/v1")
      throw new Error(isDemoPlaceholder(d) ? DEMO_PLACEHOLDER_NOTE : "数据形状不对（schema 不是 advisory-live/v1），供给还没发布到页面同源");
    return { ...d, wired: true };
  },
  // 监督存活 display 接读（免费池11）：只读
  // supervisor-liveness-live.json（supervisor-liveness-live/v1，
  // supervisor_liveness_live.py 只读组装 + snapshot_loop 2h 双发）。
  // 形状校验在 supervisorLivenessView；读不到/形状不对直接抛错走
  // 横幅三态（读取失败明标未知），不回空对象冒充无卡死。
  getSupervisorLiveness: async () => {
    const d = await fetchJson("./supervisor-liveness-live.json");
    if (!d || d.schema !== "supervisor-liveness-live/v1")
      throw new Error(isDemoPlaceholder(d) ? DEMO_PLACEHOLDER_NOTE : "数据形状不对（schema 不是 supervisor-liveness-live/v1），供给还没发布到页面同源");
    return { ...d, wired: true };
  },
  // 心跳投影接读（加速学习28）：只读 snapshot-loop-public.json
  // （snapshot-loop-public/v1，heartbeat_projection.py 白名单脱敏
  // 投影 + publish_web 同源双发）。形状校验在
  // heartbeatSummaryView；读不到/形状不对直接抛错走横幅三态
  // （读取失败明标未知），不回空对象冒充心跳正常。
  getHeartbeatSummary: async () => {
    const d = await fetchJson("./snapshot-loop-public.json");
    if (!d || d.schema !== "snapshot-loop-public/v1")
      throw new Error(isDemoPlaceholder(d) ? DEMO_PLACEHOLDER_NOTE : "数据形状不对（schema 不是 snapshot-loop-public/v1），供给还没发布到页面同源");
    return { ...d, wired: true };
  },
  getRoutes: () => Promise.resolve({
    source: "stored", updated: now(), modelNote: "",
    totalRecords: 0, agentCount: 0, functions: [],
  }),
  getAgentRoute: (a: Any) => Promise.resolve({
    source: "stored", name: a?.name ?? "", seat: 0, fn: "", model: "", effort: "",
    total: 0, matched: 0, nodes: [],
  }),
  getMessages: (_a: Any = {}) => Promise.resolve({
    messages: [], total: 0, matched: 0, source: "stored",
    kinds: [], agents: [], agentMeta: [], edges: [], channels: [],
  }),
  searchHistory: (a: Any) => {
    const q = (a?.query ?? "").trim();
    const hits: Any[] = [];
    if (q) {
      for (const m of state.roomMessages) if (m.text.includes(q)) { const r = roomOf(m.roomId); hits.push({ kind: "chat", who: m.fromCn, where: r?.title ?? "", at: m.createdAt, snippet: m.text.slice(0, 300), roomId: m.roomId, roomKind: r?.kind ?? "custom", roomTitle: r?.title ?? "", roomMembers: r?.members ?? [], messageId: m.id, taskId: "", botKey: m.fromCn }); }
      for (const t of state.tasks) if (t.title.includes(q)) hits.push({ kind: "task", who: t.owner, where: "任务", at: t.lastActivityAt, snippet: t.title, roomId: "", roomKind: "custom", roomTitle: "", roomMembers: [], messageId: "", taskId: t.id, botKey: t.owner });
      for (const e of state.queue) if (e.text.includes(q)) hits.push({ kind: "queue", who: e.from, where: "队列", at: e.createdAt, snippet: e.text.slice(0, 300), roomId: "", roomKind: "custom", roomTitle: "", roomMembers: [], messageId: e.id, taskId: "", botKey: e.from });
    }
    return Promise.resolve({ hits: hits.slice(0, a?.limit ?? 60), total: hits.length });
  },
  refreshFromWorkspace: () =>
    Promise.resolve({ ok: false, message: "未连接：没有可刷新的实时数据（仓库版无送达通道）。" }),

  // ----- 偏好 / 收件箱 / 拍板（未连接后端时只记本页） -----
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
      status: "pending", reply: "", error: "未连接：消息未送达",
      createdAt: now(), updatedAt: now(), repliedAt: "",
    };
    state.inbox = [...state.inbox, m];
    return Promise.resolve({ message: m });
  },
  resendMessage: (a: Any) => {
    const m = state.inbox.find((x: Any) => x.id === a.id) ?? state.inbox[state.inbox.length - 1];
    return Promise.resolve({ message: m ? { ...m, updatedAt: now() } : m });
  },
  decideGate: (a: Any) => {
    const decision = { taskId: a.taskId, option: a.option, decidedAt: now() };
    state.decisions = [...state.decisions.filter((d: Any) => d.taskId !== a.taskId), decision];
    const message = {
      id: a.id || nextId("inbox"), text: a.messageText || `拍板：${a.taskTitle || a.taskId} 选「${a.option}」`,
      contextName: "", contextSeat: 0, contextFn: "", contextModel: "", contextEffort: "", contextLatest: "",
      status: "pending", reply: "", error: "未连接：拍板只记本页",
      createdAt: now(), updatedAt: now(), repliedAt: "",
    };
    state.inbox = [...state.inbox, message];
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

  // ----- 房间 / 群聊（初始无群，用户自建才有） -----
  getRooms: () => Promise.resolve({ rooms: state.rooms.map(roomListItem) }),
  getRoom: (a: Any) => Promise.resolve({
    room: roomOf(a.roomId) ?? null,
    messages: state.roomMessages.filter((m: Any) => m.roomId === a.roomId).slice(-(a.limit ?? 200)),
  }),
  createRoom: (a: Any) => {
    const room = {
      id: a.id || nextId("room"), kind: a.kind || "custom", title: a.title || "新群聊",
      members: a.members?.length ? a.members : [],
      memory: "", todos: [], leadKey: a.leadKey || a.members?.[0]?.key || "",
      leadCn: a.leadCn || a.members?.[0]?.cn || "",
      parentRoomId: "", branchFromMessageId: "", updatedAt: now(),
    };
    state.rooms = [...state.rooms, room];
    return Promise.resolve({ room });
  },
  updateRoom: (a: Any) => {
    let room = roomOf(a.id);
    if (!room) {
      room = { id: a.id, kind: a.kind || "custom", title: a.title || "新群聊", members: a.members || [], memory: a.memory || "", todos: a.todos || [], leadKey: a.leadKey || "", leadCn: a.leadCn || "", parentRoomId: "", branchFromMessageId: "", updatedAt: now() };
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
      room = { id: a.roomId, kind: a.kind || "custom", title: a.title || "新群聊", members: a.members || [], memory: "", todos: [], leadKey: "", leadCn: "", parentRoomId: "", branchFromMessageId: "", updatedAt: now() };
      state.rooms = [...state.rooms, room];
    }
    const message = roomMsg(a.id || nextId("rm"), a.roomId, "user", "我", a.text || "", {
      mentions: a.mentions || [], replyMode: a.replyMode || "admin",
      status: "failed", error: "未连接：消息未送达",
    });
    state.roomMessages = [...state.roomMessages, message];
    room.updatedAt = now();
    return Promise.resolve({ message, room });
  },
  resendRoomMessage: (a: Any) => {
    const m = state.roomMessages.find((x: Any) => x.id === a.id) ?? state.roomMessages[state.roomMessages.length - 1];
    return Promise.resolve({ message: m ? { ...m, updatedAt: now() } : m });
  },
  markRoomMessageFailed: (a: Any) => {
    const m = state.roomMessages.find((x: Any) => x.id === a.id);
    if (m) { m.status = "failed"; m.error = a.error || "发送失败"; m.updatedAt = now(); }
    return Promise.resolve({ message: m ?? roomMsg(a.id, "", "user", "我", "", { status: "failed", error: a.error || "" }) });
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
      id: a.newRoomId, kind: src?.kind || "custom", title: `${src?.title || "会话"} · 分支`,
      members: src?.members || [], memory: src?.memory || "", todos: src?.todos || [],
      leadKey: src?.leadKey || "", leadCn: src?.leadCn || "",
      parentRoomId: a.roomId, branchFromMessageId: a.messageId, updatedAt: now(),
    };
    state.rooms = [...state.rooms, room];
    state.roomMessages = [...state.roomMessages, ...copiedMsgs];
    return Promise.resolve({ room, copied: copiedMsgs.length });
  },

  // ----- 队员档案 / 奖惩 / 例程 -----
  getMemberProfile: (a: Any) => Promise.resolve({ profile: profileOf(a.botKey) }),
  saveMemberProfile: (a: Any) => {
    const profile = { ...profileOf(a.botKey), ...a, updatedAt: now() };
    state.profiles[a.botKey] = profile;
    return Promise.resolve({ profile });
  },
  getMemberDiscovery: () => Promise.resolve({ members: [], dailyLimit: 20, chainLimit: 5 }),
  getAwards: async () => {
    try {
      const d = await fetchJson("./score-ledger.json");
      if (!d || d.schema !== "console-score-ledger/v1") throw new Error("数据形状不对");
      const auto = (d.entries || []).map((e: Any) => ({
        id: `auto-${e.id}`, botKey: String(e.who || ""), botCn: String(e.who || ""),
        kind: (Number(e.points) || 0) < 0 ? "deduct" : "points", medal: "",
        points: Number(e.points) || 0,
        reason: `自动记分 · ${e.reason || e.rule || e.kind}${e.task_id ? `（${e.task_id}）` : ""}`,
        createdAt: e.ts || d.generatedAt, auto: true,
        ledgerKey: String(e.ledgerKey || ""), taskState: String(e.taskState || ""),
        flags: Array.isArray(e.flags) ? e.flags.map(String) : [],
      }));
      return { awards: [...auto, ...state.awards], wired: true, autoCount: auto.length,
        totals: d.totals || [], rules: d.rules || [], reconcile: d.reconcile || null };
    } catch (e) {
      return { awards: state.awards, wired: false, autoCount: 0, totals: [], rules: [],
        readError: `暂无记分（${e instanceof Error ? e.message : "读取失败"}）` };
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
    const routine = state.routines.find((r: Any) => r.id === a.id) ?? null;
    return Promise.resolve({ routine, ok: false, message: "未连接：例程未运行" });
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
    const entry = queueEntry(a.id || nextId("queue"), a.fromCn, a.toCn, a.text, "failed",
      { replyTo: a.replyTo || "", error: "未连接：未送达" });
    state.queue = [...state.queue, entry];
    return Promise.resolve({ entry, gated: "" });
  },
  markAgentMsgRead: (a: Any) => {
    const entry = state.queue.find((x: Any) => x.id === a.id) ?? state.queue[state.queue.length - 1];
    if (entry) { entry.readAt = now(); entry.updatedAt = now(); }
    return Promise.resolve({ entry });
  },

  // ----- 上下文水位 / 压缩审批 -----
  getContextControl: () => Promise.resolve({
    policy: state.contextPolicy, policySynced: false,
    policySyncError: "未连接：策略只存本页，刷新清空",
    policyUpdatedAt: state.contextPolicyUpdatedAt, decisions: state.contextDecisions,
  }),
  saveContextPolicy: (a: Any) => {
    state.contextPolicy = { autoCompact: a.autoCompact, thresholdTokens: a.thresholdTokens, thresholdPct: a.thresholdPct, archiveIdleHours: a.archiveIdleHours ?? 72 };
    state.contextPolicyUpdatedAt = now();
    return Promise.resolve({ policy: state.contextPolicy, synced: false, syncError: "未连接：只存本页", queueStatus: "" });
  },
  decideContextApproval: (a: Any) => {
    const approval = state.contextApprovals.find((x: Any) => x.id === a.id);
    const alreadyDecided = Boolean(approval && approval.decision);
    if (approval && !alreadyDecided) {
      approval.decision = a.decision; approval.status = a.decision === "approve" ? "approved" : "skipped";
      approval.decidedAt = now(); approval.decisionSynced = false;
    }
    const decision = {
      id: a.id, decision: a.decision, agent: a.agent || approval?.agent || "",
      title: a.title || approval?.title || "", contextTokens: a.contextTokens || approval?.contextTokens || 0,
      estAfterTokens: a.estAfterTokens || approval?.estAfterTokens || 0,
      synced: false, syncError: "未连接", decidedAt: now(),
    };
    if (!alreadyDecided) state.contextDecisions = [decision, ...state.contextDecisions];
    return Promise.resolve({ decision, alreadyDecided, queueStatus: "" });
  },
  requestContextCompress: (a: Any) => {
    const entry = queueEntry(nextId("queue"), "我", a.botCn, `请压缩上下文（${a.platform || ""}），压完回报水位。`, "failed", { error: "未连接：未送达" });
    state.queue = [...state.queue, entry];
    return Promise.resolve({ entry });
  },

  // ----- 处置卡 / 审批卡 -----
  disposeTask: (a: Any) => {
    const t = state.tasks.find((x: Any) => x.id === a.taskId);
    const fromOwner = t?.owner ?? "";
    if (t) {
      if (a.op === "resume") { t.status = "RUNNING"; t.statusNote = "已恢复（本页）"; }
      else if (a.op === "cancel") { t.status = "CANCELLED"; t.statusNote = "已取消（本页）"; }
      else if (a.op === "reassign") { t.owner = a.toOwnerCn || a.toOwner || t.owner; t.status = "RUNNING"; t.statusNote = `改派给 ${t.owner}（本页）`; }
      t.lastActivityAt = now();
    }
    const disposition = {
      id: nextId("disp"), taskId: a.taskId, op: a.op, actor: a.actor,
      fromOwner, toOwner: a.op === "reassign" ? (a.toOwnerCn || a.toOwner || "") : "",
      note: a.note || "", createdAt: now(),
    };
    state.dispositions = [disposition, ...state.dispositions];
    return Promise.resolve({ disposition, affected: [a.taskId], queueStatus: "" });
  },
  getDispositions: () => Promise.resolve({ dispositions: state.dispositions }),
  getApprovals: () => Promise.resolve({ cards: state.approvals, history: state.approvalHistory,
    hookInstalled: false, hookByAgent: [], error: "未连接审批服务" }),
  decideApproval: (a: Any) => {
    const card = state.approvals.find((x: Any) => x.id === a.cardId);
    state.approvals = state.approvals.filter((x: Any) => x.id !== a.cardId);
    if (card) state.approvalHistory = [{ id: card.id, kind: card.kind, agent: card.agent, summary: card.summary, decisionKind: a.kind, approver: a.approver, settledAtMs: Date.now() }, ...state.approvalHistory];
    return Promise.resolve({ ok: true, decidedAt: now() });
  },

  // ----- 事件流 / 记忆审计 -----
  getEvents: (a: Any = {}) => {
    const after = a.afterSeq ?? 0;
    return Promise.resolve({
      events: state.events.filter((e: Any) => e.seq > after),
      latestSeq: state.events[state.events.length - 1]?.seq ?? 0, gap: false,
    });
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
    return Promise.resolve({ ok: false, queueStatus: "", message: "未连接：回滚未送达" });
  },

  // ----- 文件浏览 / 文件互发（未连接真工作区时为空） -----
  listWorkFiles: (a: Any = {}) => Promise.resolve({
    dir: a.dir || "", entries: [], error: "未连接工作区",
  }),
  readWorkFile: (a: Any) => Promise.resolve({
    path: a.path, size: 0, truncated: false, error: "未连接工作区", text: "",
  }),
  getFileTransfers: () => Promise.resolve({ transfers: state.fileTransfers }),
  sendFileTransfer: (a: Any) => {
    const transfer = { id: a.id || nextId("file"), fromCn: a.fromCn, toCn: a.toCn, path: a.path, note: a.note || "", status: "failed", review: "", reviewer: "", createdAt: now() };
    state.fileTransfers = [transfer, ...state.fileTransfers];
    return Promise.resolve({ ok: false, queueStatus: "", message: "未连接：未送达" });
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
  createPairingCode: (_a: Any) => Promise.resolve({
    code: "", status: "unavailable", note: "未连接：远程直连还没通，配对需要配对端扫码确认。",
  }),
  sendScreenshotAsk: (a: Any) => {
    const entry = queueEntry(nextId("queue"), "我", a.toCn, `截屏提问：${a.note}`, "failed", { error: "未连接：未送达" });
    state.queue = [...state.queue, entry];
    return Promise.resolve({ entry, blobKey: "" });
  },

  // ----- 模板 / 日报 / 交接（初始为空） -----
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
      headline: `日报（${a.date}）：暂无记录。`,
      done: [], anomalies: [], gates: [], pending: [], costs: [],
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
    const handoff = state.handoffs.find((h: Any) => h.id === a.id) ?? null;
    if (handoff) handoff.status = a.status;
    return Promise.resolve({ handoff });
  },

  // ----- 未连接项：ACP / 飞书 / 费用 / 技能磁盘 -----
  acpSession: () => Promise.resolve({ ok: false, sessionId: "", streamedText: "", permissionCards: 0, stopReason: "", error: "未连接 ACP。" }),
  acpProbe: () => Promise.resolve({ providers: [], probedAt: now() }),
  getFeishu: () => Promise.resolve({ ...state.feishu }),
  saveFeishu: (a: Any) => {
    state.feishu = { ...state.feishu, groupName: a.groupName || "", responderCn: a.responderCn || "", draft: a.draft || "", status: "unbound" };
    return Promise.resolve({ ok: true, status: "unbound" });
  },
  feishuSend: () => Promise.resolve({ ok: false, message: "未连接：飞书还没绑定，不会往飞书发任何东西。" }),
  recordCost: (_a: Any) => Promise.resolve({ ok: false, message: "未连接，未记录。" }),
  getSkillsDisk: () => Promise.resolve({ skills: state.skillsDisk, history: state.skillHistory, error: "未连接技能磁盘" }),
  skillOp: (a: Any) => {
    if (a.op === "install") {
      if (!state.skillsDisk.some((s: Any) => s.slug === a.slug))
        state.skillsDisk = [...state.skillsDisk, { slug: a.slug, title: a.name || a.slug, description: a.description || "", enabled: true, hasBackup: false, mtimeMs: Date.now() }];
    } else if (a.op === "uninstall") state.skillsDisk = state.skillsDisk.filter((s: Any) => s.slug !== a.slug);
    else {
      const s = state.skillsDisk.find((x: Any) => x.slug === a.slug);
      if (s) { s.enabled = a.op === "enable" ? true : a.op === "disable" ? false : s.enabled; s.mtimeMs = Date.now(); }
    }
    state.skillHistory = [{ ts: now(), op: a.op, slug: a.slug, note: "本页操作" }, ...state.skillHistory];
    return Promise.resolve({ ok: true, message: "未连接技能磁盘，只记本页，刷新清空。" });
  },
};

// 输入框长度上限（页面用 {...FIELDS.动作.字段} 展开到 input/textarea 上）。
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
