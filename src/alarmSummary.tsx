// 告警汇总接读（加速学习14）：真读 alarm-summary-live.json
// （alarm-summary-live/v1，learning_alarms deliver 同源双发）。
// 三态分开：读取中 / 读不到·形状不对·过期（明标，不报无告警）/
// 读到了显未处置·逾期·直达用户数与汇总卡详情。本地接读≠空间
// 已部署≠用户已看到，部署+入口真验前不报用户可见。
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

// 每日汇总卡口径：>36 小时没新汇总转过期明标（旧卡不冒充现状，
// 也不把过期说成无告警）；明显未来时间同样不可信。
export const ALARM_MAX_AGE_MS = 36 * 60 * 60 * 1000;

export type AlarmView = {
  tone: "alert" | "ok" | "unknown";
  title: string;
  detail: string;
  markdown: string;
};

// 旧载荷文案（接读前生成）显示层换现行口径，不改供给文件本身。
const OLD_SUPPLY_SENTENCE =
  "前端尚无页面读此文件，delivered只证供给面同源双发回读一致，≠用户已看到/已送达用户；前端接读+空间部署+入口真验后才可报用户可见";
const NEW_SUPPLY_SENTENCE =
  "前端已接读此文件（本地），delivered只证供给面同源双发回读一致，≠用户已看到/已送达用户；空间部署+入口真验后才可报用户可见";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function alarmSummaryView(d: any, nowMs: number = Date.now()): AlarmView {
  const bad = (detail: string): AlarmView =>
    ({ tone: "unknown", title: "告警汇总读不到", detail, markdown: "" });
  if (!d || d.schema !== "alarm-summary-live/v1" || d.state !== "ok")
    return bad("告警数据形状不对或供给报错，不能当没有告警。");
  const genMs = Date.parse(typeof d.generatedAt === "string" ? d.generatedAt : "");
  if (!Number.isFinite(genMs))
    return bad("告警数据缺生成时间，没法判新鲜，不能当没有告警。");
  const ageMs = nowMs - genMs;
  if (ageMs > ALARM_MAX_AGE_MS || ageMs < -60 * 1000)
    return bad(`告警汇总最后生成 ${d.generatedAt}（约 ${Math.round(Math.abs(ageMs) / 3600000)} 小时${ageMs < 0 ? "后，时钟异常" : "前"}），已过期，旧卡不显示为现状，也不能当没有告警。`);
  if (!Array.isArray(d.entries) || typeof d.count !== "number" || d.count !== d.entries.length)
    return bad("告警数据形状不对（count 与条目数对不上），不能当没有告警。");
  const latest = d.latest ?? null;
  if (d.count === 0) {
    if (latest !== null) return bad("告警数据形状不对（count=0 却带 latest），不能当没有告警。");
    return { tone: "ok", title: "告警汇总：暂无未投递汇总卡",
      detail: `数据时间 ${d.generatedAt}。没有新汇总卡不等于所有告警已解决，已解决/已投递的不重复刷屏。`,
      markdown: "" };
  }
  if (!latest || typeof latest !== "object"
      || !Number.isInteger(latest.undisposed_count) || latest.undisposed_count < 0
      || !Number.isInteger(latest.overdue_count) || latest.overdue_count < 0
      || latest.overdue_count > latest.undisposed_count)
    return bad("告警数据形状不对（latest 未处置/逾期数不是非负整数或逾期多于未处置），不能当没有告警。");
  const tail = d.entries[d.entries.length - 1];
  if (!tail || typeof tail !== "object"
      || tail.undisposed_count !== latest.undisposed_count
      || tail.overdue_count !== latest.overdue_count
      || (tail.direct_to_user === true) !== (latest.direct_to_user === true))
    return bad("告警数据形状不对（latest 与 entries 末条对不上），不能当没有告警。");
  const direct = latest.direct_to_user === true;
  if (latest.undisposed_count === 0 && direct)
    return bad("告警数据形状不对（未处置 0 条却标直达用户），不能当没有告警。");
  if (latest.undisposed_count === 0)
    return { tone: "ok", title: "告警汇总：暂无未处置告警",
      detail: `汇总卡 ${d.count} 张，数据时间 ${d.generatedAt}。没有未处置不等于所有告警已解决，已解决的不重复刷屏。`,
      markdown: "" };
  const md = (typeof d.markdown === "string" && d.markdown
    ? d.markdown
    : typeof latest.markdown === "string" ? latest.markdown : "")
    .split(OLD_SUPPLY_SENTENCE).join(NEW_SUPPLY_SENTENCE);
  return {
    tone: "alert",
    title: `告警汇总：未处置 ${latest.undisposed_count} 条${latest.overdue_count ? ` · 逾期 ${latest.overdue_count} 条` : ""}${direct ? " · 有直达你的" : ""}`,
    detail: `汇总卡 ${d.count} 张，数据时间 ${d.generatedAt}。第一收件人尚书处置升级；本地接读，空间未部署前你入口还看不到这张卡。`,
    markdown: md,
  };
}

const TONE_COLOR: Record<AlarmView["tone"], string> = {
  alert: "var(--red)", ok: "var(--green)", unknown: "var(--amber)",
};

export function AlarmSummaryBanner() {
  const q = useQuery({
    queryKey: ["alarm-summary-live"],
    queryFn: () => api.getAlarmSummary(),
    refetchInterval: 60000,
    refetchIntervalInBackground: false,
    retry: false,
  });
  const d = q.data as { wired?: boolean; readError?: string } | undefined;
  const view: AlarmView = !d && q.isError
    ? { tone: "unknown", title: "告警汇总读取失败", detail: "告警数据没读到（不是没有告警），请重试。", markdown: "" }
    : !d
    ? { tone: "unknown", title: "告警汇总读取中", detail: "正在读告警汇总…", markdown: "" }
    : d.wired === false
      ? { tone: "unknown", title: "告警汇总未接通到页面",
          detail: `${d.readError || "没读到 alarm-summary-live.json"}。供给未接通前不显示无告警。`,
          markdown: "" }
      : alarmSummaryView(d);
  return (
    <section className="grp px-4 py-3"
      role={view.tone === "alert" ? "alert" : "status"}
      aria-label="告警汇总" aria-busy={q.isFetching}
      data-alarm-summary={view.tone}>
      <p className="text-[15px] font-semibold" style={{ color: TONE_COLOR[view.tone] }}>
        {view.title}
      </p>
      <p className="text-sm text-[var(--dim)] [overflow-wrap:anywhere]">{view.detail}
        {d && q.isError ? "（下面是上次读到的缓存，可能已过期；本次刷新失败。）" : ""}</p>
      {view.markdown && (
        <details className="compact-detail compact-help">
          <summary className="flex min-h-[44px] items-center">看汇总卡详情</summary>
          <pre className="whitespace-pre-wrap text-sm leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">{view.markdown}</pre>
        </details>
      )}
      {(q.isError || !d || d.wired === false) && (
        <button type="button" disabled={q.isFetching} aria-busy={q.isFetching}
          aria-label="重试读取告警汇总"
          className="mt-1 min-h-[44px] px-3 font-semibold text-[var(--accent)]"
          onClick={() => void q.refetch()}>{q.isFetching ? "正在重试…" : "重试"}</button>
      )}
    </section>
  );
}
