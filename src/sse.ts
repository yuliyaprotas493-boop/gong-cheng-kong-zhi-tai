// SSE 实时推送客户端：替掉 20 秒轮询。
// 后端 sse_server.py 发 AG-UI 词表事件 STATE_SNAPSHOT/STATE_DELTA/CUSTOM，
// 浏览器 EventSource 自动重连并带 Last-Event-ID 续传。
// 地址：同源 /events，或构建时 VITE_SSE_URL 指定（如 http://127.0.0.1:8765/events）。
// 连不上不报错刷屏：轮询兜底（60 秒）仍在，SSE 恢复后自动接管。
export type SseStatus = "connecting" | "live" | "down";
let status: SseStatus = "down";
const listeners = new Set<(s: SseStatus) => void>();
export const sseStatus = () => status;
export function onSseStatus(fn: (s: SseStatus) => void) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
function setStatus(s: SseStatus) {
  if (status === s) return;
  status = s;
  listeners.forEach((f) => f(s));
}

export function startSse(onEvent: (channel: string, type: string) => void) {
  if (typeof EventSource === "undefined") return () => {};
  const url =
    (import.meta as any).env?.VITE_SSE_URL ||
    (typeof window !== "undefined" ? `${window.location.origin}/events` : "/events");
  let es: EventSource | null = null;
  let closed = false;
  setStatus("connecting");
  es = new EventSource(url);
  const handle = (type: string) => (e: MessageEvent) => {
    if (closed) return;
    try {
      const msg = JSON.parse(e.data);
      if (!msg || typeof msg !== "object") return;
      onEvent(typeof msg.channel === "string" ? msg.channel : "", type);
    } catch {
      // Malformed events are not evidence of a state change.
    }
  };
  es.addEventListener("STATE_SNAPSHOT", handle("STATE_SNAPSHOT"));
  es.addEventListener("STATE_DELTA", handle("STATE_DELTA"));
  es.addEventListener("CUSTOM", handle("CUSTOM"));
  es.onopen = () => { if (!closed) setStatus("live"); };
  es.onerror = () => {
    if (!closed) setStatus("down");
    // Keep this EventSource alive: native reconnect retains Last-Event-ID.
  };
  return () => { closed = true; es?.close(); setStatus("down"); };
}
