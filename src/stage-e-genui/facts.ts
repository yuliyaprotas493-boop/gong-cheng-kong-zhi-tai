// 状态投影适配器：把既有 /api/goal-control 的 list / detail 响应投影成 GenUI 可读的“真实工作状态”。
// 单一事实来源：这里不推断进度、不补数据；读不到就标未连接/未知。动作清单由当前事实推导，
// 每个动作都映射到既有 goal-control 操作，并且执行时仍由服务端按授权与版本裁决。
import type { FactValue, Scalar } from "./protocol";

export type ConnectionState = "disconnected" | "connected" | "unreachable" | "rejected";

export type FactAction = {
  id: string;
  /** 给人看的中文动作名 */
  label: string;
  /** 点了会怎样（审批说人话） */
  effect: string;
  kind: "read" | "goal-intent" | "owner-command" | "local";
  enabled: boolean;
  /** 不可用原因 */
  reason?: string;
  /** 正式写操作需要用户确认 */
  confirm?: string;
  tone?: "primary" | "secondary" | "ghost";
  /** 映射到既有 /api/goal-control 请求 */
  request?: Record<string, FactValue>;
  /** 动作附带的局部输入键 */
  input?: string;
};

export type StepFact = {
  key: string; index: number; text: string; seat: string; state: string; stateLabel: string;
  repairs: number; deps: number[]; delivery: boolean; reviewLabel: string; depsLabel: string;
};

export type DecisionFact = {
  id: string; type: string; title: string; body: string; items: string[];
  recommendation: string; reason: string; consequence: string;
  expired: boolean; answerable: boolean; answerKey: string;
};

export type WorkFacts = {
  revision: string;
  connection: { state: ConnectionState; label: string; note: string };
  intake: { available: boolean; adviceOnly: boolean; note: string; submitLabel: string };
  goals: { id: string; title: string; disabled: boolean }[];
  goal: null | {
    id: string; title: string; phase: string; phaseLabel: string; revision: number; planRevision: number;
    bounds: string; acceptance: string; dispatchCount: number | null; maxDispatches: number | null;
    expiresAt: number | null; expiresLabel: string;
    steps: StepFact[]; stepCount: number; acceptedCount: number;
    decisions: DecisionFact[]; decisionCount: number;
    activity: { workers: number | null; released: number | null; seats: string[] };
    spend: { label: string };
    original: string;
  };
  notices: string[];
  actions: FactAction[];
  readAt: number | null;
};

export const phaseLabel: Record<string, string> = {
  ready: "有就绪步骤", waiting: "等待条件", blocked: "受阻", deadline_reached: "期限已到",
  waiting_user_acceptance: "待用户验收", user_accepted: "用户已验收", completed: "已完成",
  cancelled: "已取消", failed: "失败", paused: "已暂停", authorization_changed: "授权已变化",
};
export const stepLabel: Record<string, string> = {
  ready: "待执行", ready_finalize: "待提交审查成果", ready_recover: "待核对",
  accepted: "文本成果已接受", review_required: "待独立审查", review_rejected: "审查未通过",
  requires_recheck: "需核对资料范围", reconciliation_required: "需核对", approval_or_ancestor: "待审批或上级解除阻塞",
  resource_backoff: "资源等待", goal_expired: "期限已到", goal_dispatch_limit: "调用上限",
  goal_not_active: "目标未激活", goal_or_dependency_unverified: "等待条件",
  failed: "失败", paused: "暂停", cancelled: "取消",
};
const seatNames: Record<string, string> = { muse: "Muse", prince: "太子", zhongshu: "中书", menxia: "门下", shangshu: "尚书", li_personnel: "吏部", hu: "户部", li_ritual: "礼部", bing: "兵部", xing: "刑部", gong: "工部" };
/** 中文名对人：席位编号只给机器，界面显示中文名。 */
export function seatCn(label: string): string {
  const m = label.match(/^([a-z_]+)(?:\.(\d+))?(?:\s*·\s*[a-z_]+\.\d+)?$/);
  if (!m) return label.replace(/\s*·\s*[a-z_]+\.\d+$/, "");
  return (seatNames[m[1]] ?? "待核对席位") + (m[2] ? " · " + m[2] + " 席" : "");
}

const PAUSABLE = new Set(["ready", "waiting", "blocked", "waiting_user_acceptance"]);
const TERMINAL = new Set(["cancelled", "completed", "user_accepted", "failed"]);

export type RawList = { goals?: { id: string; title: string; disabled?: boolean }[]; intake?: { adviceOnly?: boolean; objective?: string; bounds?: string } | null };
export type RawDetail = Record<string, unknown> & {
  title?: string; bounds?: string; acceptance?: string; planRevision?: number; expiresAt?: number; maxDispatches?: number;
  status?: { phase?: string; revision?: number; dispatchCount?: number };
  steps?: Record<string, unknown>[];
  inbox?: { token?: string; items?: Record<string, unknown>[] };
  brain?: { canResume?: boolean; original?: string; activity?: { workers?: number; released?: number; seats?: string[] }; spend?: { unit?: string; capMicros?: number | string | null; actualMicros?: number | string | null } };
};

export type ProjectionInput = {
  connection: ConnectionState;
  note?: string;
  list?: RawList | null;
  goalId?: string | null;
  detail?: RawDetail | null;
  readAt?: number | null;
  now?: number;
};

const str = (v: unknown) => (typeof v === "string" ? v : "");
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);

function spendLabel(spend?: { unit?: string; capMicros?: number | string | null; actualMicros?: number | string | null }): string {
  if (!spend) return "未读到费用";
  const unit = spend.unit === "CNY" ? "元" : spend.unit === "USD" ? "美元" : spend.unit === "CREDIT" ? "credits" : "";
  const fmt = (v: number | string | null | undefined) => {
    if (v === null || v === undefined) return null;
    const n = Number(v); return Number.isFinite(n) ? String(n / 1e6) : null;
  };
  const actual = fmt(spend.actualMicros), cap = fmt(spend.capMicros);
  if (actual === null && cap === null) return "费用未读到";
  return "已花 " + (actual ?? "未读到") + unit + " · 上限 " + (cap ?? "未设") + (cap !== null ? unit : "");
}

function timeLabel(sec: number | null): string {
  if (sec === null) return "未读到";
  const d = new Date(sec * 1000);
  return Number.isNaN(d.getTime()) ? "未读到" : d.toLocaleString("zh-CN", { hour12: false });
}

/** 由当前输入计算事实版本：同一真实状态得到同一版本，用于判断界面声明是否过期。 */
export function factsRevision(parts: unknown): string {
  const s = JSON.stringify(parts);
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  return "f" + h.toString(16).padStart(8, "0");
}

export function projectFacts(input: ProjectionInput): WorkFacts {
  const now = input.now ?? Date.now();
  const notices: string[] = [];
  const connected = input.connection === "connected";
  const connectionLabel: Record<ConnectionState, string> = {
    disconnected: "未连接本机控制服务", connected: "已连接本机控制服务", unreachable: "本机控制服务没有回应", rejected: "连接被拒绝",
  };
  const goals = connected && Array.isArray(input.list?.goals)
    ? input.list!.goals!.map((g) => ({ id: String(g.id), title: str(g.title) || "（无标题目标）", disabled: g.disabled === true }))
    : [];
  const intakeAvailable = connected && !!input.list?.intake;
  const facts: WorkFacts = {
    revision: "",
    connection: { state: input.connection, label: connectionLabel[input.connection], note: input.note ?? "" },
    intake: {
      available: intakeAvailable, adviceOnly: input.list?.intake?.adviceOnly === true,
      submitLabel: "交给系统",
      note: !connected ? "连接后才能把目标交给系统。" : intakeAvailable ? (input.list?.intake?.adviceOnly ? "当前只提供建议，不会自动执行。" : "提交后先形成方案，需你确认授权才会执行。") : "本机控制服务没有开启目标受理，目标可以先写在这里，但还不能交给系统。",
    },
    goals,
    goal: null,
    notices,
    actions: [],
    readAt: input.readAt ?? null,
  };

  const d = connected && input.goalId && input.detail ? input.detail : null;
  if (connected && input.goalId && !input.detail) notices.push("目标详情没有读到，下面只显示目标列表。");
  if (d) {
    const phase = str(d.status?.phase) || "unknown";
    const revision = num(d.status?.revision) ?? -1;
    const inboxToken = str(d.inbox?.token);
    const steps: StepFact[] = (Array.isArray(d.steps) ? d.steps : []).map((s, i) => {
      const state = str(s.state) || "unknown";
      const receipt = s.reviewReceipt as { decision?: string } | null | undefined;
      return {
        key: str(s.key) || String(i + 1), index: i + 1, text: str(s.text), seat: seatCn(str(s.label)),
        state, stateLabel: stepLabel[state] ?? "状态待核对", repairs: num(s.repairs) ?? 0,
        deps: Array.isArray(s.deps) ? (s.deps as unknown[]).filter((x): x is number => typeof x === "number") : [],
        delivery: s.delivery === true,
        depsLabel: Array.isArray(s.deps) && (s.deps as unknown[]).length ? "依赖步骤 " + (s.deps as unknown[]).join("、") : "无前置依赖",
        reviewLabel: receipt?.decision ? ({ approve: "审查通过", conditional: "有条件通过", reject: "审查未通过" } as Record<string, string>)[receipt.decision] ?? "审查结果待核对" : s.reviewPending === true ? "等待审查" : "",
      };
    });
    const decisions: DecisionFact[] = (Array.isArray(d.inbox?.items) ? d.inbox!.items! : []).map((it) => {
      const exp = num(it.expiresAt);
      return {
        id: str(it.id), type: str(it.type), title: str(it.title), body: str(it.body),
        items: Array.isArray(it.items) ? (it.items as unknown[]).map(String) : [],
        recommendation: str(it.recommendation), reason: str(it.reason), consequence: str(it.consequence),
        expired: exp !== null && exp * 1000 <= now, answerable: str(it.type) !== "approval", answerKey: "answer:" + str(it.id),
      };
    });
    const expiresAt = num(d.expiresAt);
    facts.goal = {
      id: input.goalId!, title: str(d.title) || "（无标题目标）", phase, phaseLabel: phaseLabel[phase] ?? "状态待核对",
      revision, planRevision: num(d.planRevision) ?? -1,
      bounds: str(d.bounds), acceptance: str(d.acceptance),
      dispatchCount: num(d.status?.dispatchCount), maxDispatches: num(d.maxDispatches),
      expiresAt, expiresLabel: timeLabel(expiresAt),
      steps, stepCount: steps.length, acceptedCount: steps.filter((s) => s.state === "accepted").length,
      decisions, decisionCount: decisions.filter((x) => !x.expired).length,
      activity: { workers: num(d.brain?.activity?.workers), released: num(d.brain?.activity?.released), seats: (d.brain?.activity?.seats ?? []).map(seatCn) },
      spend: { label: spendLabel(d.brain?.spend) },
      original: str(d.brain?.original),
    };
    const g = facts.goal;
    const canResume = d.brain?.canResume !== false;
    if (phase === "paused") facts.actions.push({ id: "goal.resume", label: "恢复执行", effect: "目标继续按原授权推进。", kind: "owner-command", enabled: canResume && revision >= 0, reason: canResume ? undefined : "当前不能恢复，请先处理阻塞原因。", confirm: "恢复这个目标的执行？", request: { action: "command", id: g.id, command: "resume " + revision } });
    else if (PAUSABLE.has(phase)) facts.actions.push({ id: "goal.pause", label: "暂停目标", effect: "停止新的派发；已经发出的调用无法撤回。", kind: "owner-command", enabled: revision >= 0, confirm: "暂停后将停止新派发。已发送的调用无法撤回。确定暂停？", request: { action: "command", id: g.id, command: "pause " + revision } });
    for (const dec of decisions) {
      if (dec.expired) continue;
      if (dec.type === "approval") {
        facts.actions.push({ id: "decision.approve:" + dec.id, label: "全部同意", effect: "同意「" + dec.title + "」列出的全部事项。", kind: "owner-command", enabled: !!inboxToken, tone: "primary", confirm: "同意「" + dec.title + "」列出的全部事项？", request: { action: "command", id: g.id, command: "approve " + inboxToken + " " + dec.id } });
        facts.actions.push({ id: "decision.reject:" + dec.id, label: "拒绝", effect: "拒绝全部事项并暂停相关任务；继续执行需重新授权。", kind: "owner-command", enabled: !!inboxToken, confirm: "拒绝全部事项并暂停相关任务？继续执行需重新授权。", request: { action: "command", id: g.id, command: "reject " + inboxToken + " " + dec.id } });
      } else {
        facts.actions.push({ id: "decision.answer:" + dec.id, label: "提交回复", effect: "把你的回复交给这个目标，作为后续推进依据。", kind: "owner-command", enabled: !!inboxToken, tone: "primary", input: "answer:" + dec.id, confirm: "提交这条回复？", request: { action: "command", id: g.id, command: "answer " + inboxToken + " " + dec.id } });
      }
    }
    if (!TERMINAL.has(phase)) facts.actions.push({ id: "goal.refresh", label: "刷新现场", effect: "重新读取这个目标的真实状态。", kind: "read", enabled: true, tone: "ghost" });
  }

  if (connected) {
    facts.actions.push({ id: "workspace.refresh", label: "刷新", effect: "重新读取目标列表。", kind: "read", enabled: true, tone: "ghost" });
    for (const g of goals) if (!g.disabled && g.id !== input.goalId) facts.actions.push({ id: "goal.open:" + g.id, label: "打开「" + g.title + "」", effect: "查看这个目标的工作现场。", kind: "read", enabled: true });
    if (input.goalId) facts.actions.push({ id: "goal.close", label: "返回目标列表", effect: "回到目标列表。", kind: "local", enabled: true, tone: "ghost" });
  }
  facts.actions.push({
    id: "goal.submit", label: intakeAvailable ? (facts.intake.adviceOnly ? "请系统给出建议" : "交给系统形成方案") : "交给系统",
    effect: intakeAvailable ? "把目标原文交给本机控制服务；形成方案后仍需你确认授权。" : "目标受理未开启，现在不能提交。",
    kind: "goal-intent", enabled: intakeAvailable, reason: intakeAvailable ? undefined : facts.intake.note, input: "draft.goal", tone: "primary",
    request: intakeAvailable ? { action: facts.intake.adviceOnly ? "advice" : "plan" } : undefined,
  });

  facts.intake.submitLabel = facts.actions.find((a) => a.id === "goal.submit")?.label ?? "交给系统";
  facts.revision = factsRevision({ c: facts.connection, i: facts.intake, g: facts.goals, goal: facts.goal, a: facts.actions.map((a) => [a.id, a.enabled]) });
  return facts;
}

/** 读取事实路径。支持点号与数组下标；不存在返回 undefined。 */
export function lookupFact(facts: WorkFacts, path: string, item?: unknown): FactValue | undefined {
  let cur: unknown = path.startsWith("$item") ? item : facts;
  const parts = path.split(".");
  if (path.startsWith("$item")) parts.shift();
  for (const part of parts) {
    if (cur === null || cur === undefined) return undefined;
    if (Array.isArray(cur)) { const i = Number(part); if (!Number.isInteger(i)) return undefined; cur = cur[i]; }
    else if (typeof cur === "object") { if (!Object.hasOwn(cur, part)) return undefined; cur = (cur as Record<string, unknown>)[part]; }
    else return undefined;
  }
  return cur as FactValue | undefined;
}

export const isScalarValue = (v: unknown): v is Scalar => v === null || ["string", "number", "boolean"].includes(typeof v);
