import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode, lazy, Suspense, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { watchSseQueries, sseQueriesForChannel } from "./sse";
import "./theme.css";
import "./refine.css";
import "./interaction-fixes.css";
import "./page-design.css";
import "./polish.css";
import "./construction.css";
import "./compact-layout.css";
// subpages-interactions.css 不再静态导入（2026-12-18 兵部路A 首屏分包）：
// 该文件按其头注只作用于模板/日报/日志/技能等子页的独有类名，首屏总览
// 用不上，却占首屏渲染阻塞 CSS 约 12kB。改为首屏渲染后的空闲时动态
// 导入，单独成 chunk（cssCodeSplit）；它原本就是导入顺序的最后一个，
// 延后加载后层叠顺序不变，最终样式与原来一致。用户切到子页前通常已
// 加载完；极端情况下子页先以无增补样式呈现、样式到达后补上动画/触控高。

// 208项整改：缓存先展示、后台更新；失败保留旧数据，避免整页清空/跳动。
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 15_000, gcTime: 10 * 60_000, retry: 1, refetchOnWindowFocus: false },
    mutations: { retry: 0 },
  },
});
const team = new URLSearchParams(location.search).get("team")==="1";
function LoadFailure() {
  return <p role="alert">工作台加载失败。<button onClick={()=>location.reload()}>重新加载</button></p>
}
const Entry = lazy(async () => {
  try {
    return team ? {default:(await import("./App")).App} : await import("./ui/CompanyDesk")
  } catch {
    return {default:LoadFailure}
  }
})
function Ready() {
  useEffect(()=>{
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
      const selector = team ? 'nav[aria-label="主导航"] button' : '.cd-start textarea'
      if(document.querySelector(selector))bootMark(team?"tabbar-clickable":"draft-ready")
    }))
  },[])
  return <Entry/>
}
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <Suspense fallback={<p role="status">正在打开工作台…</p>}><Ready/></Suspense>
    </QueryClientProvider>
  </StrictMode>,
);

// 埋点最小版（2026-12-18 加载慢急修）：三时刻打 console + 挂
// window.__bootMarks，performance.now 以导航开始为原点，本地/真机同一
// 口径可比。①骨架可见在 index.html 内联脚本打；②底栏可点≈React 首帧
// 绘制完成（双 rAF，骨架的假底栏不可点，不冒充）；③真数据渲染=live
// 查询首次成功返回后下一帧绘制（source 区分真快照 workspace 与读不到
// 的空状态 stored，空状态不冒充真数据）。
type BootMarks = Record<string, number | string>;
const bootMark = (name: string, extra = "") => {
  const w = window as unknown as { __bootMarks?: BootMarks };
  const marks = (w.__bootMarks ??= {});
  if (marks[name] !== undefined) return;
  const t = Math.round(performance.now());
  marks[name] = t;
  console.info(`[boot] ${name} ${t}ms${extra ? ` ${extra}` : ""}`);
};
queryClient.getQueryCache().subscribe((event) => {
  const q = event.query as {
    queryKey?: unknown[];
    state?: { data?: { source?: string } };
  };
  if (event.type !== "updated" || q.queryKey?.[0] !== "live") return;
  const source = q.state?.data?.source;
  if (!source) return;
  requestAnimationFrame(() =>
    bootMark("live-rendered", `source=${source}`),
  );
});

// 非首屏必需的初始化挪到浏览器空闲时（最迟约 1.2 秒）：SSE 连接与子页
// 样式不与首屏渲染、首批数据请求抢主线程和连接。SSE 延后期间的数据
// 新鲜度由首批查询本身保证，任务轮询兜底不变；事件通道连上后照常
// 失效缓存刷新。
const whenIdle = (fn: () => void) => {
  if (typeof requestIdleCallback === "function") {
    requestIdleCallback(fn, { timeout: 1200 });
  } else {
    setTimeout(fn, 200);
  }
};
// mass1 三份作用于任务页直接可见区域（Orca 状态/任务树等），延后到
// 空闲会迟到闪烁/跳高（刑部审大规模1 条件4）：render 后立即动态导入，
// 仍是独立 chunk 不阻塞首屏 css，赶在数据到达与用户切页之前落地。
if(team){
void import("./mass1-a.css");
void import("./mass1-b.css");
void import("./mass1-c.css");
whenIdle(() => {
  const stop = watchSseQueries(queryClient, (channel) => sseQueriesForChannel(channel));
  import.meta.hot?.dispose(stop);
  void import("./subpages-interactions.css");
});
}
