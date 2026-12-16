import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { startSse } from "./sse";
import "./theme.css";
import "./refine.css";
import "./interaction-fixes.css";
import "./page-design.css";
import "./polish.css";
import "./construction.css";
import "./compact-layout.css";

// 208项整改：缓存先展示、后台更新；失败保留旧数据，避免整页清空/跳动。
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 15_000, gcTime: 10 * 60_000, retry: 1, refetchOnWindowFocus: false },
    mutations: { retry: 0 },
  },
});
// SSE 实时推送：事件到达即失效缓存刷新，替 20 秒轮询（轮询降 60 秒兜底）
startSse(() => queryClient.invalidateQueries());
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);

