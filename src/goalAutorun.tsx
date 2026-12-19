// 目标自动执行状态横幅（第二阶段 A 返工，刑部审条件 A-1/A-2）。
// 数据层 health-live.json 已报 goalAutorun 受阻，但前端此前零消费，
// 入口只可能读到 ok=true 显示通畅。本组件单独呈现：基础服务与
// 目标自动执行分开说；读不到 health-live 时明标未接通原因，
// 不把「没数据」说成通畅。四状态可区分：无获准任务（不报故障）/
// 等审批 / 已开工（真实回执）/ 受阻或未知（报受阻）。
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type GoalAutorunView = {
  tone: "blocked" | "waiting" | "ok" | "unknown";
  title: string;
  detail: string;
};

export const HEALTH_MAX_AGE_MS = 5 * 60 * 1000; // >5 分钟转 unknown（刑部 A 条件2）

// 纯映射（可单测）：health-live 原始 JSON -> 横幅文案。
// 年龄校验：at 缺失/不可解析/>5 分钟/明显在未来 -> unknown 明标最后更新，
// 旧状态（尤其旧「通畅」）不显示为现状，防假新鲜。
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function goalAutorunView(d: any, nowMs: number = Date.now()): GoalAutorunView {
  if (!d || d.schema !== "console-health/v1" || !d.goalAutorun) {
    return {
      tone: "unknown",
      title: "目标自动执行状态未知",
      detail: "健康数据形状不对或缺 goalAutorun，不能当通畅。",
    };
  }
  const atRaw = typeof d.at === "string" ? d.at : "";
  const atMs = atRaw ? Date.parse(atRaw) : NaN;
  if (!Number.isFinite(atMs)) {
    return {
      tone: "unknown",
      title: "目标自动执行状态未知（数据年龄未知）",
      detail: `健康数据缺最后更新时间或不可解析（at=${atRaw || "缺失"}），不能当通畅。`,
    };
  }
  const ageMs = nowMs - atMs;
  if (ageMs > HEALTH_MAX_AGE_MS || ageMs < -60 * 1000) {
    const mins = Math.round(Math.abs(ageMs) / 60000);
    return {
      tone: "unknown",
      title: "目标自动执行状态未知（数据已过期）",
      detail: `健康数据最后更新 ${atRaw}（约 ${mins} 分钟${ageMs < 0 ? "后，时钟异常" : "前"}），旧状态不显示为现状或通畅。`,
    };
  }
  const g = d.goalAutorun;
  const base = d.baseOk ? "基础服务通畅" : "基础服务有异常/未知";
  const label = typeof g.label === "string" && g.label ? g.label : "状态未知";
  if (g.blocked) {
    return { tone: "blocked", title: "目标自动执行受阻", detail: `${base}，但${label}。` };
  }
  if (g.state === "awaiting_approval") {
    return { tone: "waiting", title: "目标自动执行：等审批", detail: `${base}；${label}。` };
  }
  if (g.state === "no_approved_task") {
    return { tone: "ok", title: "目标自动执行：无获准任务", detail: `${base}；${label}，不报故障。` };
  }
  if (g.startedConfirmed) {
    return { tone: "ok", title: "目标自动执行：已确认开工", detail: `${base}；${label}。` };
  }
  return { tone: "waiting", title: "目标自动执行：开工未确认", detail: `${base}；${label}。` };
}

const TONE_COLOR: Record<GoalAutorunView["tone"], string> = {
  blocked: "var(--red)",
  waiting: "var(--amber)",
  ok: "var(--green)",
  unknown: "var(--amber)",
};

export function GoalAutorunBanner() {
  const q = useQuery({
    queryKey: ["health-live"],
    queryFn: () => api.getHealth({}),
    refetchInterval: 30000,
    refetchIntervalInBackground: false,
    retry: false,
  });
  const d = q.data as { wired?: boolean; readError?: string } | undefined;
  const view: GoalAutorunView = !d && q.isError
    ? { tone: "unknown", title: "目标自动执行状态读取失败", detail: "健康数据没读到（不是没有状态，也不能当通畅），请重试。" }
    : !d
    ? { tone: "unknown", title: "目标自动执行状态读取中", detail: "正在读健康数据…" }
    : d.wired === false
      ? {
          tone: "unknown",
          title: "目标自动执行状态未接通到页面",
          detail: `${d.readError || "没读到 health-live.json"}。供给未接通前不显示通畅。`,
        }
      : goalAutorunView(d);
  return (
    <section
      className="grp px-4 py-3"
      role={view.tone === "blocked" ? "alert" : "status"}
      aria-label="目标自动执行状态"
      aria-busy={q.isFetching}
      data-goal-autorun={view.tone}
    >
      <p className="text-[15px] font-semibold" style={{ color: TONE_COLOR[view.tone] }}>
        {view.title}
      </p>
      <p className="text-sm text-[var(--dim)] [overflow-wrap:anywhere]">{view.detail}
        {d && q.isError ? "（下面是上次读到的缓存，可能已过期；本次刷新失败。）" : ""}</p>
      {(q.isError || !d) && (
        <button type="button" disabled={q.isFetching} aria-busy={q.isFetching}
          aria-label="重试读取目标自动执行状态"
          className="mt-1 min-h-[44px] px-3 font-semibold text-[var(--accent)]"
          onClick={() => void q.refetch()}>{q.isFetching ? "正在重试…" : "重试"}</button>
      )}
    </section>
  );
}
