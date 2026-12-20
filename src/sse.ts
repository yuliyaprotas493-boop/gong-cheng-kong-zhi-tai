// SSE 实时推送客户端：替掉 20 秒轮询。
// 后端 sse_server.py 发 AG-UI 词表事件 STATE_SNAPSHOT/STATE_DELTA/CUSTOM。
// 续传口径（手动）：onerror 时主动 close 并退避新建 EventSource，
// 浏览器原生 Last-Event-ID 自动续传随之失效——故手动记录最后收到的
// e.lastEventId（非空才更新，空 id 事件不覆盖），重连时以
// ?lastEventId=<seq> 查询参数带回（服务端 sse_server.py 已支持该参数，
// 也读 Last-Event-ID 头）；首连不带参数。
// 鉴权边界（直连明标）：原生 EventSource 不能带自定义头，无法带
// X-Console-Token；VITE_SSE_URL 若直连宿主 sse_server（如
// http://127.0.0.1:8765/events）必恒 403 无限退避。直连仅限可信反代
// 注入令牌（或同源反代转发 /events 时注入），令牌永不进前端代码/
// 构建变量（VITE_* 会打进产物，严禁放令牌）。
// 地址：同源 /events，或构建时 VITE_SSE_URL 指定（须为反代地址，见上）。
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

// 从基础 URL 重建连接 URL：先剥掉基础 URL 里已有的全部 lastEventId
// 参数（防重连多次叠加、也防配置里残留旧值），有已记录 seq 才追加
// 唯一一个。字符串拼接兼容相对/绝对 URL，不假设 URL 构造成功；
// hash 段原样保留在 query 之后，其余 query 参数原样保留不重编码。
function buildUrl(base: string, lastEventId: string): string {
  const hashAt = base.indexOf("#");
  const hash = hashAt >= 0 ? base.slice(hashAt) : "";
  const pathAndQuery = hashAt >= 0 ? base.slice(0, hashAt) : base;
  const queryAt = pathAndQuery.indexOf("?");
  const path = queryAt >= 0 ? pathAndQuery.slice(0, queryAt) : pathAndQuery;
  const kept = (queryAt >= 0 ? pathAndQuery.slice(queryAt + 1) : "")
    .split("&")
    .filter((pair) => pair !== "" && pair.split("=")[0] !== "lastEventId");
  if (lastEventId) kept.push(`lastEventId=${encodeURIComponent(lastEventId)}`);
  return path + (kept.length ? `?${kept.join("&")}` : "") + hash;
}

// 自动更新开关（整改2路5）：关时 SSE 事件不触发任何刷新，与轮询
// refetchInterval 同口径；App 侧 setAuto 同步此旗（统一刷新入口）。
let sseAutoRefresh = true;
export function setSseAutoRefresh(enabled: boolean) { sseAutoRefresh = enabled; }
export const sseAutoRefreshEnabled = () => sseAutoRefresh;
// channel -> 只失效相关查询（局部更新，不再全局 invalidateQueries）。
// 未知 channel 只刷 live，不叠加全量。
export const SSE_CHANNEL_QUERIES: Record<string, string[]> = {
  feed: ["live"], sessions: ["live"], context: ["live"], orcaLive: ["live"],
  quota: ["live", "channel-ledger"], cost: ["live"], infra: ["live"],
  watchdog: ["live"], queue: ["queue", "queue-board", "inbox"],
  realtime: ["realtime-search"], sansheng: ["sansheng"],
  taskpool: ["live"], comms: ["inbox", "rooms"], routes: ["routes"],
  channel: ["inbox"], dashboard: ["dashboard"],
};
export const sseQueriesForChannel = (channel: string): string[] =>
  SSE_CHANNEL_QUERIES[channel] ?? ["live"];

export function startSse(onEvent: (channel: string, type: string) => void) {
  if (typeof EventSource === "undefined") return () => {};
  const url =
    (import.meta as any).env?.VITE_SSE_URL ||
    (typeof window !== "undefined" ? `${window.location.origin}/events` : "/events");
  let es: EventSource | null = null;
  let closed = false;
  let retry = 0;
  let lastEventId = "";
  const connect = () => {
    if (closed) return;
    setStatus("connecting");
    es = new EventSource(buildUrl(url, lastEventId));
    const handle = (type: string) => (e: MessageEvent) => {
      retry = 0;
      setStatus("live");
      if (e.lastEventId) lastEventId = e.lastEventId;
      if (!sseAutoRefresh) return; // 关自动更新：只记 seq 不刷新
      try {
        const msg = JSON.parse(e.data);
        onEvent(msg.channel || "", type);
      } catch {
        onEvent("", type);
      }
    };
    es.addEventListener("STATE_SNAPSHOT", handle("STATE_SNAPSHOT"));
    es.addEventListener("STATE_DELTA", handle("STATE_DELTA"));
    es.addEventListener("CUSTOM", handle("CUSTOM"));
    es.onopen = () => { retry = 0; setStatus("live"); };
    es.onerror = () => {
      setStatus("down");
      es?.close();
      if (!closed) setTimeout(connect, Math.min(30000, 1000 * 2 ** retry++));
    };
  };
  connect();
  return () => { closed = true; es?.close(); setStatus("down"); };
}
