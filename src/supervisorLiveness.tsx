// 监督存活 display 接读（免费池11）：真读 supervisor-liveness-live.json
// （supervisor-liveness-live/v1，scripts/supervisor_liveness_live.py
// 只读组装 supervisor_liveness 判定+display，snapshot_loop 2h 步
// 每轮生产、publish_web 同源双发）。三态分开：读取中 / 读不到·形状
// 不对·过期·供给降级（明标未知，不假报无卡死）/ 读到了显判定与
// display 明细。无可判成员不报全员存活，未知不等于正常，供给过期
// 不把旧判定当现状、也不把过期本身判成成员卡死。
// 本地接读≠空间已部署≠用户已看到，部署+入口真验前不报用户可见。
// 免费池11返工（刑部 conditional 条件1）：degraded 不得压过
// suspected_stuck 报警——stuck>0 时 alert 优先、降级叠标；
// degraded+数值 counts+displayErrors=0 是形状矛盾判 unknown。
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

// 供给每轮（30 秒）生产，>300 秒没新供给转过期明标（旧判定不冒充
// 现状）；明显未来时间同样不可信。与 advisory 同口径。
export const SUPERVISOR_LIVENESS_MAX_AGE_MS = 300 * 1000;

export type SupervisorLivenessView = {
  tone: "alert" | "ok" | "unknown";
  title: string;
  detail: string;
  lines: string[];
};

const VERDICT_LABEL: Record<string, string> = {
  suspected_stuck: "疑似卡死",
  ok: "阈值内有实际动作",
  unknown: "存活未知（不等于正常）",
};
const VERDICT_ORDER: Record<string, number> = {
  suspected_stuck: 0, unknown: 1, ok: 2,
};

const isCount = (v: unknown): v is number =>
  typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const isNumOrNull = (v: unknown): v is number | null =>
  v === null || (typeof v === "number" && Number.isFinite(v));
const isStrOrNull = (v: unknown): v is string | null =>
  v === null || typeof v === "string";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function memberLine(m: any): string {
  const d = m.display;
  const who = `${m.fn || "未明部门"} ${d.member_id_masked || "（id 未显）"}`;
  if (typeof d.display_error === "string")
    return `${who}：${VERDICT_LABEL[m.verdict]}（display 明细读不到：${d.display_error}，只显判定）`;
  const parts = [
    `${who}：${VERDICT_LABEL[m.verdict]}${m.applicable ? "" : "（本判定不适用，静默由既有报警管）"}`,
    `安静 ${d.quiet_text} / 阈值 ${d.threshold_text}`
      + (d.quiet_of_threshold_percent === null
        ? "（占比未知）"
        : `（占比 ${d.quiet_of_threshold_text}`
          + (typeof d.quiet_over_threshold_multiple === "number"
            ? `，${d.quiet_over_threshold_multiple}× 阈值` : "") + "）"),
    m.last_action
      ? `最后实际动作 ${m.last_action}${m.last_action_source ? `（${m.last_action_source}）` : ""}`
      : "无实际动作证据",
    m.baseline === "insufficient"
      ? `历史样本不足（${m.baseline_samples}），用默认阈值`
      : `历史基线样本 ${m.baseline_samples}`,
  ];
  if (m.evidence_missing) parts.push("证据未落盘/不存在（不免检）");
  if (m.notes.length) parts.push(m.notes.join("；"));
  return parts.join(" · ");
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function supervisorLivenessView(d: any, nowMs: number = Date.now()): SupervisorLivenessView {
  const bad = (detail: string): SupervisorLivenessView =>
    ({ tone: "unknown", title: "监督存活读不到（未知）", detail, lines: [] });
  if (!d || d.schema !== "supervisor-liveness-live/v1"
      || !["ok", "degraded"].includes(d.state)
      || typeof d.degraded !== "boolean"
      || (d.state === "degraded") !== d.degraded
      || !Array.isArray(d.reasons)
      || d.reasons.some((r: unknown) => typeof r !== "string")
      || d.degraded !== (d.reasons.length > 0)
      || !d.counts || typeof d.counts !== "object"
      || !Array.isArray(d.members))
    return bad("监督存活数据形状不对，不能当无卡死。既有报警照常。");
  const genMs = Date.parse(typeof d.generatedAt === "string" ? d.generatedAt : "");
  if (!Number.isFinite(genMs))
    return bad("监督存活数据缺生成时间，没法判新鲜，不能当无卡死。");
  const ageMs = nowMs - genMs;
  if (ageMs > SUPERVISOR_LIVENESS_MAX_AGE_MS || ageMs < -60 * 1000)
    return bad(`监督存活供给最后生成 ${d.generatedAt}（约 ${Math.round(Math.abs(ageMs) / 1000)} 秒${ageMs < 0 ? "后，时钟异常" : "前"}），已过期/断供，旧判定不显示为现状，也不能当无卡死（过期本身不判成员卡死）。`);
  const counts = d.counts;
  const countKeys = ["members", "suspected_stuck", "ok", "unknown"];
  const countsNull = countKeys.every((k) => counts[k] === null);
  if (!countsNull && !countKeys.every((k) => isCount(counts[k])))
    return bad("监督存活计数形状不对（须全为非负整数或全为未知），不能当无卡死。");
  if (countsNull) {
    if (d.members.length > 0 || !d.degraded)
      return bad("监督存活数据自相矛盾（计数未知却有成员行或未标降级），不能当无卡死。");
    return bad(`监督存活供给降级：${d.reasons.join("；")}。成员存活未知，不假报无卡死；既有报警照常。数据时间 ${d.generatedAt}。`);
  }
  let displayErrors = 0;
  for (const m of d.members) {
    const disp = m && typeof m === "object" ? m.display : null;
    if (!m || typeof m !== "object"
        || !(m.verdict in VERDICT_LABEL)
        || typeof m.applicable !== "boolean"
        || typeof m.fn !== "string"
        || !isStrOrNull(m.batch_id)
        || !isStrOrNull(m.last_action)
        || !isStrOrNull(m.last_action_source)
        || !isNumOrNull(m.quiet_sec)
        || (typeof m.quiet_sec === "number" && m.quiet_sec < 0)
        || typeof m.threshold_sec !== "number"
        || !Number.isFinite(m.threshold_sec) || m.threshold_sec <= 0
        || typeof m.baseline !== "string"
        || !isCount(m.baseline_samples)
        || typeof m.evidence_missing !== "boolean"
        || !Array.isArray(m.notes)
        || m.notes.some((n: unknown) => typeof n !== "string")
        // 生成器不变量：不适用判定恒 unknown；last_action/source/
        // quiet_sec 同有同无（assess_member 两出口），手造矛盾不放行。
        || (!m.applicable && m.verdict !== "unknown")
        || (m.last_action === null) !== (m.last_action_source === null)
        || (m.quiet_sec === null) !== (m.last_action === null)
        || !disp || typeof disp !== "object")
      return bad("监督存活成员行形状不对，不能当无卡死。");
    if (typeof disp.display_error === "string") {
      displayErrors += 1;
    } else if (typeof disp.member_id_masked !== "string"
        || typeof disp.quiet_text !== "string"
        || typeof disp.threshold_text !== "string"
        || typeof disp.quiet_of_threshold_text !== "string"
        || !isNumOrNull(disp.quiet_of_threshold_percent)
        || (typeof disp.quiet_of_threshold_percent === "number"
            && (disp.quiet_of_threshold_percent < 0
                || disp.quiet_of_threshold_percent > 100))
        || !isNumOrNull(disp.quiet_over_threshold_multiple)
        || (typeof disp.quiet_over_threshold_multiple === "number"
            && disp.quiet_over_threshold_multiple < 0)
        || (disp.quiet_of_threshold_percent === null)
            !== (disp.quiet_over_threshold_multiple === null)
        || (m.quiet_sec === null)
            !== (disp.quiet_of_threshold_percent === null)
        || !isNumOrNull(disp.threshold_clamped_sec))
      return bad("监督存活 display 明细形状不对，不能当无卡死。");
  }
  const tally = (v: string) =>
    d.members.filter((m: { verdict: string }) => m.verdict === v).length;
  if (counts.members !== d.members.length
      || counts.suspected_stuck !== tally("suspected_stuck")
      || counts.ok !== tally("ok")
      || counts.unknown !== tally("unknown"))
    return bad("监督存活计数与成员行对不上，不能当无卡死。");
  if (displayErrors > 0 && !d.degraded)
    return bad("监督存活数据自相矛盾（display 失败却未标降级），不能当无卡死。");
  if (d.degraded && displayErrors === 0)
    return bad("监督存活数据自相矛盾（标了降级却无 display 失败行），不能当无卡死。");
  const lines = [...d.members]
    .sort((a, b) => VERDICT_ORDER[a.verdict] - VERDICT_ORDER[b.verdict])
    .map(memberLine);
  const basis = "只认实际动作（登记起止/证据落盘/账本更新），心跳与自报不算进展；阈值为同类历史总时长代理，疑似卡死须监督核实。";
  // alert 优先于 degraded：判定已成立时降级只叠标，不降报警等级。
  if (counts.suspected_stuck > 0)
    return {
      tone: "alert",
      title: `监督存活：疑似卡死 ${counts.suspected_stuck} 人`
        + (d.degraded ? `（display 明细 ${displayErrors} 行读不到）` : ""),
      detail: `数据时间 ${d.generatedAt}。共判 ${counts.members} 人：未知 ${counts.unknown} · 阈值内 ${counts.ok}。`
        + (d.degraded ? `供给降级：${d.reasons.join("；")}。` : "") + basis,
      lines,
    };
  if (d.degraded)
    return {
      tone: "unknown",
      title: `监督存活：display 明细部分读不到（${displayErrors} 行）`,
      detail: `数据时间 ${d.generatedAt}。判定照显：疑似卡死 ${counts.suspected_stuck} · 未知 ${counts.unknown} · 阈值内 ${counts.ok}（共 ${counts.members}）。${d.reasons.join("；")}。${basis}`,
      lines,
    };
  if (counts.members === 0)
    return {
      tone: "unknown",
      title: "监督存活：无进行中批次成员可判",
      detail: `数据时间 ${d.generatedAt}。没有可判成员，不假报全员存活；新批次进行中后这里逐人显示。${basis}`,
      lines,
    };
  if (counts.unknown > 0)
    return {
      tone: "unknown",
      title: `监督存活：存活未知 ${counts.unknown} 人（不等于正常）`,
      detail: `数据时间 ${d.generatedAt}。共判 ${counts.members} 人，阈值内 ${counts.ok} 人；未知是实际动作证据缺失，须核登记/证据。${basis}`,
      lines,
    };
  return {
    tone: "ok",
    title: `监督存活：在判 ${counts.members} 人均在阈值内有实际动作`,
    detail: `数据时间 ${d.generatedAt}。${basis}本地接读，空间未部署前你入口还看不到这张卡。`,
    lines,
  };
}

const TONE_COLOR: Record<SupervisorLivenessView["tone"], string> = {
  alert: "var(--red)", ok: "var(--green)", unknown: "var(--amber)",
};

export function SupervisorLivenessBanner() {
  const q = useQuery({
    queryKey: ["supervisor-liveness-live"],
    queryFn: () => api.getSupervisorLiveness(),
    refetchInterval: 60000,
    refetchIntervalInBackground: false,
    retry: false,
  });
  const d = q.data;
  const view: SupervisorLivenessView = !d && q.isError
    ? { tone: "unknown", title: q.error instanceof Error && q.error.message.startsWith("演示隔离占位") ? "监督存活未接入演示页（演示隔离占位，未知）" : "监督存活读取失败（未知）",
        detail: `监督存活数据没读到（${q.error instanceof Error ? q.error.message : "读取失败"}），不能当无卡死；既有报警照常。`,
        lines: [] }
    : !d
    ? { tone: "unknown", title: "监督存活读取中（未知）",
        detail: "正在读监督存活判定…", lines: [] }
    : supervisorLivenessView(d);
  return (
    <section className="grp px-4 py-3"
      role={view.tone === "alert" ? "alert" : "status"}
      aria-label="监督存活" aria-busy={q.isFetching}
      data-supervisor-liveness={view.tone}>
      <p className="text-[15px] font-semibold [overflow-wrap:anywhere]"
        style={{ color: TONE_COLOR[view.tone] }}>
        {view.title}
      </p>
      <p className="text-sm text-[var(--dim)] [overflow-wrap:anywhere]">{view.detail}
        {d && q.isError ? "（下面是上次读到的缓存，可能已过期；本次刷新失败。）" : ""}</p>
      {view.lines.length > 0 && (
        <details className="compact-detail compact-help">
          <summary className="flex min-h-[44px] items-center">看逐人存活明细</summary>
          <ul className="text-sm leading-6 text-[var(--dim)]">
            {view.lines.map((line, i) => (
              <li key={`${i}-${line}`} className="[overflow-wrap:anywhere]">{line}</li>
            ))}
          </ul>
        </details>
      )}
      {(q.isError || !d) && (
        <button type="button" disabled={q.isFetching} aria-busy={q.isFetching}
          aria-label="重试读取监督存活"
          className="mt-1 min-h-[44px] px-3 font-semibold text-[var(--accent)]"
          onClick={() => void q.refetch()}>{q.isFetching ? "正在重试…" : "重试"}</button>
      )}
    </section>
  );
}
