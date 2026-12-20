// 心跳投影横幅（加速学习28）：真读 snapshot-loop-public.json
// （snapshot-loop-public/v1，加速学习27 白名单脱敏投影 +
// publish_web 同源双发）。形状校验与文案在 heartbeatSummary.ts
// 纯函数；本文件只管取数三态与渲染。三态分开：读取中 /
// 读不到·形状不对·过期（明标未知，不显假 0）/ 读到了显
// state、年龄、stale、连续失败、degradedCounts、reasons。
// 字符串一律 React 文本渲染（默认转义），不用原始 HTML 注入。原 UI 只增（grp 米黄白既有样式），
// 底栏五项不动。本地接读≠空间已部署≠用户已看到。
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { heartbeatSummaryView, type HeartbeatView } from "./heartbeatSummary";

const TONE_COLOR: Record<HeartbeatView["tone"], string> = {
  alert: "var(--red)", ok: "var(--green)", unknown: "var(--amber)",
};

export function HeartbeatSummaryBanner() {
  const q = useQuery({
    queryKey: ["snapshot-loop-public"],
    queryFn: () => api.getHeartbeatSummary(),
    refetchInterval: 60000,
    refetchIntervalInBackground: false,
    retry: false,
  });
  const d = q.data;
  const view: HeartbeatView = !d && q.isError
    ? { tone: "unknown", title: q.error instanceof Error && q.error.message.startsWith("演示隔离占位") ? "心跳投影未接入演示页（演示隔离占位，状态未知）" : "心跳投影读取失败（状态未知）",
        detail: `心跳投影没读到（${q.error instanceof Error ? q.error.message : "读取失败"}），不能当心跳正常。`,
        lines: [] }
    : !d
    ? { tone: "unknown", title: "心跳投影读取中（状态未知）",
        detail: "正在读心跳投影…", lines: [] }
    : heartbeatSummaryView(d);
  return (
    <section className="grp px-4 py-3"
      role={view.tone === "alert" ? "alert" : "status"}
      aria-label="心跳投影" aria-busy={q.isFetching}
      data-heartbeat-summary={view.tone}>
      <p className="text-[15px] font-semibold [overflow-wrap:anywhere]"
        style={{ color: TONE_COLOR[view.tone] }}>
        {view.title}
      </p>
      <p className="text-sm text-[var(--dim)] [overflow-wrap:anywhere]">{view.detail}
        {d && q.isError ? "（下面是上次读到的缓存，可能已过期；本次刷新失败。）" : ""}</p>
      {view.lines.length > 0 && (
        <details className="compact-detail compact-help">
          <summary className="flex min-h-[44px] items-center">看心跳投影详情</summary>
          <ul className="text-sm leading-6 text-[var(--dim)]">
            {view.lines.map((line, i) => (
              <li key={`${i}-${line}`} className="[overflow-wrap:anywhere]">{line}</li>
            ))}
          </ul>
        </details>
      )}
      {(q.isError || !d) && (
        <button type="button" disabled={q.isFetching} aria-busy={q.isFetching}
          aria-label="重试读取心跳投影"
          className="mt-1 min-h-[44px] px-3 font-semibold text-[var(--accent)]"
          onClick={() => void q.refetch()}>{q.isFetching ? "正在重试…" : "重试"}</button>
      )}
    </section>
  );
}
