// 用户意图回流：界面上的操作先在这里裁决，再交给宿主执行。
// 原则（借鉴《种种》actions 的分离）：只有用户主动触发、当前可见且可用的动作才可能成为正式行动；
// 动作必须存在于当前真实工作状态给出的动作清单；写操作需要用户确认；
// 发送后结果未知时不自动重发，提示刷新核对。局部交互只改浏览器局部状态。
import type { FactAction, WorkFacts } from "./facts";

export type IntentRequest = {
  actionId: string;
  userInitiated: boolean;
  visible: boolean;
  /** 局部输入（目标草稿、回复等） */
  inputs?: Record<string, string>;
  confirmed?: boolean;
};

export type IntentDecision =
  | { kind: "reject"; message: string }
  | { kind: "needs-confirm"; message: string }
  | { kind: "local"; actionId: string }
  | { kind: "read"; actionId: string; goalId?: string }
  | { kind: "request"; actionId: string; body: Record<string, unknown>; label: string };

export function findAction(facts: WorkFacts, id: string): FactAction | undefined {
  const direct = facts.actions.find((a) => a.id === id);
  if (direct) return direct;
  if (id.startsWith("goal.open:")) {
    const gid = id.slice(10);
    const g = facts.goals.find((x) => x.id === gid);
    if (g) return { id, label: "打开「" + g.title + "」", effect: "查看这个目标的工作现场。", kind: "read", enabled: !g.disabled };
  }
  return undefined;
}

export function decideIntent(facts: WorkFacts, req: IntentRequest): IntentDecision {
  if (req.userInitiated !== true) return { kind: "reject", message: "只有你本人的操作才会执行。" };
  if (req.visible !== true) return { kind: "reject", message: "这个操作当前不可见，未执行。" };
  const action = findAction(facts, req.actionId);
  if (!action) return { kind: "reject", message: "当前工作状态没有这个可执行动作，未执行。" };
  if (!action.enabled) return { kind: "reject", message: action.reason ?? "这个操作当前不可用。" };
  if (action.kind === "local") return { kind: "local", actionId: action.id };
  if (action.kind === "read") return { kind: "read", actionId: action.id, goalId: action.id.startsWith("goal.open:") ? action.id.slice(10) : undefined };
  if (action.confirm && req.confirmed !== true) return { kind: "needs-confirm", message: action.confirm };
  if (action.id === "goal.submit") {
    const text = (req.inputs?.["draft.goal"] ?? "").trim();
    if (!text) return { kind: "reject", message: "先写下目标再提交。" };
    if (text.length > 4000) return { kind: "reject", message: "目标太长，请精简到 4000 字以内。" };
    return { kind: "request", actionId: action.id, body: { ...(action.request ?? {}), text }, label: action.label };
  }
  if (action.input && action.request) {
    const answer = (req.inputs?.[action.input] ?? "").trim();
    if (!answer) return { kind: "reject", message: "先填写回复再提交。" };
    if (answer.length > 2048) return { kind: "reject", message: "回复太长，请精简到 2048 字以内。" };
    if (/\s/.test(String(action.request.command ?? "")) === false) return { kind: "reject", message: "动作格式异常，未执行。" };
    return { kind: "request", actionId: action.id, body: { ...action.request, command: String(action.request.command) + " " + answer }, label: action.label };
  }
  if (!action.request) return { kind: "reject", message: "这个动作没有对应的服务端操作，未执行。" };
  return { kind: "request", actionId: action.id, body: { ...action.request }, label: action.label };
}

export type Outcome =
  | { state: "confirmed"; message: string }
  | { state: "refused"; message: string }
  | { state: "unknown"; message: string };

/** 把服务端响应翻译成人话；网络中断或超时一律是“结果未知”，不冒充成功或失败。 */
export function interpretResponse(label: string, status: number | null, body: unknown): Outcome {
  if (status === null) return { state: "unknown", message: "「" + label + "」的结果未知：连接中断或超时。请先刷新核对，避免重复提交。" };
  if (status === 200) return { state: "confirmed", message: "「" + label + "」已由服务端确认。" };
  if (status === 409 || status === 412) return { state: "refused", message: "「" + label + "」没有执行：状态或授权已变化，请刷新后再决定。" };
  if (status === 401 || status === 403) return { state: "refused", message: "「" + label + "」被拒绝：连接密钥或来源不被接受。" };
  if (status >= 500) return { state: "unknown", message: "「" + label + "」的结果未知：服务端出错。请刷新核对。" };
  void body;
  return { state: "refused", message: "「" + label + "」没有执行（服务端返回 " + status + "）。" };
}
