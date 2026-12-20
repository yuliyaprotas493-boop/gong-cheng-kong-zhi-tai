// advisory 附加核对接读（DeepSeek编码5）：真读 advisory-live.json
// （advisory-live/v1，scripts/advisory_live.py 只读组装 +
// snapshot_loop 2f 步节流生产、publish_web 同源双发）。
// 三态分开：读取中 / 读不到·形状不对·过期·degraded（明标，不报
// 核过）/ 读到了显五段核对结果。advisory 永不改既有判定，
// 与权威不一致只明标 warning「附加核对·非批准」，不冒充判定。
// 本地接读≠空间已部署≠用户已看到，部署+入口真验前不报用户可见。
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

// 供给节流生产 90 秒一轮，>300 秒没新供给转过期明标（旧核对
// 不冒充现状）；明显未来时间同样不可信。
export const ADVISORY_MAX_AGE_MS = 300 * 1000;

export type AdvisoryView = {
  tone: "alert" | "ok" | "unknown";
  title: string;
  detail: string;
  lines: string[];
};

const SECTION_LABEL: Record<string, string> = {
  deepseek_reserve: "储备核对",
  isolated_queue_plan: "队列计划核对",
  deepseek_freshness: "新鲜度核对",
  deepseek_dedup: "告警去重核对",
  isolated_health_summary: "健康摘要",
};
const SECTIONS = Object.keys(SECTION_LABEL);

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function advisorySummaryView(d: any, nowMs: number = Date.now()): AdvisoryView {
  const bad = (detail: string): AdvisoryView =>
    ({ tone: "unknown", title: "附加核对读不到（非批准）", detail, lines: [] });
  if (!d || d.schema !== "advisory-live/v1"
      || !["ok", "degraded"].includes(d.state)
      || d.advisory_only !== true
      || !Array.isArray(d.reasons)
      || d.reasons.some((r: unknown) => typeof r !== "string"))
    return bad("advisory 数据形状不对，不能当核对通过。既有判定照常。");
  const genMs = Date.parse(typeof d.generatedAt === "string" ? d.generatedAt : "");
  if (!Number.isFinite(genMs))
    return bad("advisory 数据缺生成时间，没法判新鲜，不能当核对通过。");
  const ageMs = nowMs - genMs;
  if (ageMs > ADVISORY_MAX_AGE_MS || ageMs < -60 * 1000)
    return bad(`advisory 最后生成 ${d.generatedAt}（约 ${Math.round(Math.abs(ageMs) / 1000)} 秒${ageMs < 0 ? "后，时钟异常" : "前"}），已过期，旧核对不显示为现状，也不能当核对通过。`);
  const lines: string[] = [];
  const inconsistent: string[] = [];
  const degradedNames: string[] = [];
  let consistentCount = 0;
  let uncomparedCount = 0;
  for (const name of SECTIONS) {
    const s = d[name];
    if (!s || typeof s !== "object" || s.advisory_only !== true
        || typeof s.ok !== "boolean" || typeof s.degraded !== "boolean"
        || (s.consistent !== null && typeof s.consistent !== "boolean")
        || typeof s.warning !== "string"
        || (s.ok && s.degraded)
        // ok=false 只合法伴 degraded（未核成）或 consistent=null
        // （不适用）；ok=false 却 consistent true/false 自相矛盾
        // （含 ok=false/degraded=false/consistent=true 假绿形），
        // 形状坏 unknown，不计一致（刑部条件1返工，与生成器同判）。
        || (!s.ok && s.consistent !== null))
      return bad(`advisory 数据形状不对（${SECTION_LABEL[name]}段字段不全或自相矛盾），不能当核对通过。`);
    if (s.degraded) {
      degradedNames.push(SECTION_LABEL[name]);
      lines.push(`${SECTION_LABEL[name]}：未核成（${s.warning || "degraded"}）`);
    } else if (s.consistent === false) {
      inconsistent.push(SECTION_LABEL[name]);
      lines.push(`${SECTION_LABEL[name]}：与既有判定不一致（warning，以既有判定为准）${s.warning ? `：${s.warning}` : ""}`);
    } else if (s.consistent === true) {
      consistentCount += 1;
      lines.push(`${SECTION_LABEL[name]}：与既有判定一致`);
    } else {
      // consistent=null 分两种，不混同：ok=true 是不直比（如健康
      // 摘要阈值不同）；ok=false 是不适用（如账本未启用），详情
      // 必须带 warning 原文。标题计数同计未直比（刑部口径），
      // 都不冒充核过、也不报不一致。
      uncomparedCount += 1;
      lines.push(s.ok
        ? `${SECTION_LABEL[name]}：已生成，未与既有判定直比（不作核过证据）${s.warning ? `：${s.warning}` : ""}`
        : `${SECTION_LABEL[name]}：不适用${s.warning ? `（${s.warning}）` : ""}，未与既有判定直比（不作核过证据）`);
    }
  }
  if ((d.state === "degraded") !== (degradedNames.length > 0))
    return bad("advisory 数据形状不对（state 与各段 degraded 对不上），不能当核对通过。");
  const auth = d.authoritative;
  const authLine = auth && typeof auth === "object"
    ? `权威判定（既有口径）：储备${auth.reserve_needed === true ? "需要补" : auth.reserve_needed === false ? "暂不需要补" : "未知"}`
      + `，可派 ${typeof auth.dispatchable_pool_count === "number" ? auth.dispatchable_pool_count : "未知"}`
      + ` / 名义 ${typeof auth.nominal_pool_count === "number" ? auth.nominal_pool_count : "未知"}`
      + `，有账在跑 ${typeof auth.ledger_running_counted === "number" ? auth.ledger_running_counted : "未知"}。`
    : "权威判定摘要读不到，以既有探针/判定面为准。";
  if (degradedNames.length > 0)
    return {
      tone: "unknown",
      title: `附加核对·非批准：${degradedNames.join("、")}未核成`,
      detail: `数据时间 ${d.generatedAt}。未核成不等于不一致、也不等于核过；${authLine}本地接读，空间未部署前你入口还看不到这张卡。`,
      lines,
    };
  if (inconsistent.length > 0)
    return {
      tone: "alert",
      title: `附加核对·非批准：${inconsistent.join("、")}与既有判定不一致（warning）`,
      detail: `数据时间 ${d.generatedAt}。advisory 不改判定，以既有判定为准，须人工核来源；${authLine}`,
      lines,
    };
  return {
    tone: "ok",
    title: `附加核对·非批准：一致 ${consistentCount} 项${uncomparedCount ? ` · 未直比 ${uncomparedCount} 项` : ""}`,
    detail: `数据时间 ${d.generatedAt}。核对一致不等于批准、不改任何判定；${authLine}本地接读，空间未部署前你入口还看不到这张卡。`,
    lines,
  };
}

const TONE_COLOR: Record<AdvisoryView["tone"], string> = {
  alert: "var(--red)", ok: "var(--green)", unknown: "var(--amber)",
};

export function AdvisorySummaryBanner() {
  const q = useQuery({
    queryKey: ["advisory-live"],
    queryFn: () => api.getAdvisorySummary(),
    refetchInterval: 60000,
    refetchIntervalInBackground: false,
    retry: false,
  });
  const d = q.data;
  const view: AdvisoryView = !d && q.isError
    ? { tone: "unknown", title: q.error instanceof Error && q.error.message.startsWith("演示隔离占位") ? "附加核对未接入演示页（演示隔离占位，非批准）" : "附加核对读取失败（非批准）",
        detail: `advisory 数据没读到（${q.error instanceof Error ? q.error.message : "读取失败"}），不能当核对通过；既有判定照常。`,
        lines: [] }
    : !d
    ? { tone: "unknown", title: "附加核对读取中（非批准）",
        detail: "正在读 advisory 附加核对…", lines: [] }
    : advisorySummaryView(d);
  return (
    <section className="grp px-4 py-3"
      role={view.tone === "alert" ? "alert" : "status"}
      aria-label="advisory 附加核对" aria-busy={q.isFetching}
      data-advisory-summary={view.tone}>
      <p className="text-[15px] font-semibold [overflow-wrap:anywhere]"
        style={{ color: TONE_COLOR[view.tone] }}>
        {view.title}
      </p>
      <p className="text-sm text-[var(--dim)] [overflow-wrap:anywhere]">{view.detail}
        {d && q.isError ? "（下面是上次读到的缓存，可能已过期；本次刷新失败。）" : ""}</p>
      {view.lines.length > 0 && (
        <details className="compact-detail compact-help">
          <summary className="flex min-h-[44px] items-center">看五段核对详情</summary>
          <ul className="text-sm leading-6 text-[var(--dim)]">
            {view.lines.map((line) => (
              <li key={line} className="[overflow-wrap:anywhere]">{line}</li>
            ))}
          </ul>
        </details>
      )}
      {(q.isError || !d) && (
        <button type="button" disabled={q.isFetching} aria-busy={q.isFetching}
          aria-label="重试读取 advisory 附加核对"
          className="mt-1 min-h-[44px] px-3 font-semibold text-[var(--accent)]"
          onClick={() => void q.refetch()}>{q.isFetching ? "正在重试…" : "重试"}</button>
      )}
    </section>
  );
}
