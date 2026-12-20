// 本地草稿持久化（整改2路1，自 api.ts 抽出守棘轮）：仓库版无执行端
// 送达通道，发送/拍板只落本地草稿，刷新可恢复，绝不冒充已送达。
// delivery 三档：local-draft（仅本页）/ saved-local（已保存本地）/
// delivered（执行端确认，本版不会出现）。
type Any = any;
const KEY = "u05-local-outbox-v1";
export const initLocalOutbox = (state: Any) => {
  const persist = (): boolean => {
    try {
      localStorage.setItem(KEY, JSON.stringify({
        inbox: state.inbox.slice(-100), decisions: state.decisions.slice(-100) }));
      return true;
    } catch { return false; }
  };
  try {
    const raw = localStorage.getItem(KEY);
    const saved = raw ? JSON.parse(raw) : null;
    if (Array.isArray(saved?.inbox)) state.inbox = saved.inbox;
    if (Array.isArray(saved?.decisions)) state.decisions = saved.decisions;
  } catch { /* 读不到本地草稿就空着，不编造 */ }
  try { // 多标签同步，避免旧标签覆盖新状态
    window.addEventListener("storage", (e) => {
      if (e.key !== KEY || !e.newValue) return;
      try {
        const saved = JSON.parse(e.newValue);
        if (Array.isArray(saved?.inbox)) state.inbox = saved.inbox;
        if (Array.isArray(saved?.decisions)) state.decisions = saved.decisions;
      } catch { /* 坏数据不覆盖本页状态 */ }
    });
  } catch { /* 非浏览器环境无 window */ }
  return persist;
};
const draftMsg = (now: () => string, id: string, text: string, a: Any, error: string): Any => ({
  id, text, contextName: a.contextName || "", contextSeat: a.contextSeat || 0,
  contextFn: a.contextFn || "", contextModel: a.contextModel || "",
  contextEffort: a.contextEffort || "", contextLatest: a.contextLatest || "",
  status: "failed", delivery: "local-draft", attempts: 1, reply: "", error,
  createdAt: now(), updatedAt: now(), repliedAt: "",
});
export const sendLocal = (state: Any, persist: () => boolean, now: () => string, nextId: (p: string) => string, a: Any) => {
  const m = draftMsg(now, a.id || nextId("inbox"), a.text || "", a, "未送达：未连接执行端");
  state.inbox = [...state.inbox, m];
  if (persist()) { m.delivery = "saved-local"; m.error = "未送达：未连接执行端，已保存本地草稿"; }
  else m.error = "未送达：未连接执行端，本地保存也失败，原文只在本页";
  return Promise.resolve({ message: m, delivered: false });
};
export const resendLocal = (state: Any, persist: () => boolean, now: () => string, a: Any) => {
  const m = state.inbox.find((x: Any) => x.id === a.id) ?? state.inbox[state.inbox.length - 1];
  if (!m) return Promise.resolve({ message: m, delivered: false });
  m.attempts = Math.min((m.attempts || 1) + 1, 99);
  m.status = "failed"; m.updatedAt = now();
  m.delivery = persist() ? "saved-local" : "local-draft";
  m.error = m.delivery === "saved-local"
    ? "重发仍未送达：未连接执行端，已保存本地草稿"
    : "重发仍未送达：未连接执行端，本地保存也失败，原文只在本页";
  return Promise.resolve({ message: { ...m }, delivered: false });
};
export const decideLocal = (state: Any, persist: () => boolean, now: () => string, nextId: (p: string) => string, a: Any) => {
  const decision: Any = { taskId: a.taskId, option: a.option, decidedAt: now(), delivery: "local-draft", delivered: false };
  state.decisions = [...state.decisions.filter((d: Any) => d.taskId !== a.taskId), decision];
  const message = draftMsg(now, a.id || nextId("inbox"),
    a.messageText || `拍板：${a.taskTitle || a.taskId} 选「${a.option}」`, {}, "未送达：拍板未连接执行端");
  state.inbox = [...state.inbox, message];
  if (persist()) {
    decision.delivery = "saved-local"; message.delivery = "saved-local";
    message.error = "未送达：拍板已保存本地草稿，未连接执行端";
  }
  return Promise.resolve({ message, decision, delivered: false });
};
