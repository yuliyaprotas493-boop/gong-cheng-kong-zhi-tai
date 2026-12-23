import type { QueryClient } from "@tanstack/react-query";

// SSE 实时推送客户端。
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
// 连不上不报错刷屏：轮询兜底仍在，SSE 恢复后自动接管。
export type SseStatus = "connecting" | "live" | "down";
let status: SseStatus = "down";
const goalInvalidations = new Set<() => void>();
export function onGoalInvalidation(fn: () => void) {
  goalInvalidations.add(fn);
  return () => goalInvalidations.delete(fn);
}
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
const resume = new Set<() => void>();
export function setSseAutoRefresh(enabled: boolean) {
  sseAutoRefresh = enabled;
  if (enabled) resume.forEach((fn) => fn());
}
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
  Object.hasOwn(SSE_CHANNEL_QUERIES, channel) ? SSE_CHANNEL_QUERIES[channel] : ["live"];

export function startSse(onEvent: (channel: string, type: string) => void) {
  return connectSse((channel, type) => {
    if (sseAutoRefresh) onEvent(channel, type);
  });
}

function connectSse(onEvent: (channel: string, type: string) => void, recover?: () => void) {
  if (typeof EventSource === "undefined") return () => {};
  const url =
    (import.meta as any).env?.VITE_SSE_URL ||
    (typeof window !== "undefined" ? `${window.location.origin}/events` : "/events");
  let es: EventSource | null = null;
  let closed = false;
  let retry = 0;
  let lastEventId = "";
  let snapshotCursor = false;
  let timer: ReturnType<typeof setTimeout>;
  const connect = () => {
    if (closed) return;
    setStatus("connecting");
    const source = new EventSource(buildUrl(url, lastEventId));
    es = source;
    const handle = (type: string) => (e: MessageEvent) => {
      if (source !== es) return;
      retry = 0;
      setStatus("live");
      if (e.lastEventId) lastEventId = e.lastEventId;
      snapshotCursor = type === "STATE_SNAPSHOT" || type === "CUSTOM";
      let channel = "";
      try {
        const msg = JSON.parse(e.data);
        if (typeof msg?.channel === "string") channel = msg.channel;
      } catch { /* 畸形通知仍走 live 真源刷新。 */ }
      onEvent(channel, type);
      if (type === "STATE_SNAPSHOT" || ["channel", "sansheng", "queue", "goal"].includes(channel))
        goalInvalidations.forEach(refresh => refresh());
    };
    for (const type of ["STATE_SNAPSHOT", "STATE_DELTA", "CUSTOM"]) {
      source.addEventListener(type, handle(type));
    }
    source.onopen = () => {
      if (source !== es) return;
      retry = 0;
      setStatus("live");
      // 同一批快照共享 cursor。若中途断线，续传可能跳过同号的剩余通道。
      if (snapshotCursor) recover?.();
      snapshotCursor = false;
    };
    source.onerror = () => {
      if (source !== es) return;
      es = null;
      source.close();
      setStatus("down");
      if (!closed) timer = setTimeout(connect, Math.min(30000, 1000 * 2 ** retry++));
    };
  };
  connect();
  return () => {
    closed = true;
    clearTimeout(timer);
    es?.close();
    es = null;
    setStatus("down");
  };
}

// Only store query keys, never SSE bodies. Unlike a trailing debounce, the
// deadline stays fixed during bursts. A notification during any fetch (even
// first paint or a manual refresh) queues one follow-up after it settles.
export function watchSseQueries(client: QueryClient, select: typeof sseQueriesForChannel) {
  const pending = new Set<string>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const active = () => sseAutoRefresh && (typeof document === "undefined" || !document.hidden);
  const flush = () => {
    timer = undefined;
    if (!active()) return;
    for (const key of pending) {
      const filters = { queryKey: [key] };
      if (client.isFetching(filters)) continue;
      pending.delete(key);
      void client.invalidateQueries(filters, { cancelRefetch: false });
    }
  };
  const schedule = () => {
    if (pending.size && timer === undefined && active()) timer = setTimeout(flush, 32);
  };
  const unsubscribe = client.getQueryCache().subscribe(({ query }) => {
    const key = query.queryKey[0];
    if (typeof key === "string" && pending.has(key) && query.state.fetchStatus !== "fetching") {
      schedule();
    }
  });
  const enqueue = (keys: string[]) => {
    const before = pending.size;
    for (const key of keys) pending.add(key);
    if (pending.size > before) schedule();
  };
  resume.add(schedule);
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", schedule);
  const stop = connectSse(
    (channel) => enqueue(select(channel)),
    () => enqueue(Object.values(SSE_CHANNEL_QUERIES).flat()),
  );
  return () => {
    stop();
    clearTimeout(timer);
    unsubscribe();
    resume.delete(schedule);
    if (typeof document !== "undefined") document.removeEventListener("visibilitychange", schedule);
  };
}
