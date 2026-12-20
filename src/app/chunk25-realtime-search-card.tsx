// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 7817–7913 行。
import { listTimeLabel, type RealtimeData, RT_KIND, rtChecked, rtStatus } from "./index";

export function RealtimeSearchCard({
  data,
  now,
  onOpen,
}: {
  data: RealtimeData | null;
  now: number;
  onOpen: () => void;
}) {
  if (!data) {
    return (
      <section aria-label="实时搜查" className="grp px-5 py-4">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">实时搜查</p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          暂无搜查数据。
        </p>
      </section>
    );
  }
  const c = data.counts;
  const recent = [...data.events].slice(-3).reverse();
  return (
    <section aria-label="实时搜查" className="grp px-5 py-4">
      <div className="flex items-baseline gap-2">
        <p className="min-w-0 flex-1 text-[17px] font-bold leading-6 text-[var(--text)]">
          实时搜查
        </p>
        <span
          className={`shrink-0 rounded-full px-2.5 py-1 text-[12px] font-medium ${
            data.daemon.running
              ? "rt-daemon-running bg-[var(--surface-alt)] text-[var(--green)]"
              : "bg-[var(--accent-soft)] text-[var(--red)]"
          }`}
        >
          <span aria-hidden="true" className="rt-daemon-dot">●</span>
          {data.daemon.running ? "常驻在跑" : "常驻没在跑"}
        </span>

      </div>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        {c.sources} 个源 · 最后查 {rtChecked(data.lastCheckedAt ?? "", now)} ·{" "}
        {data.eventsTotal ?? c.newEntries + c.pageChanges + c.hubPushes} 条变化
        {c.errors > 0 ? ` · ${c.errors} 个源失败` : ""}
      </p>
      {data.sources.length > 0 && (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {data.sources.slice(0, 5).map((s, si) => {
            const st = rtStatus(s.status);
            return (
              <li
                key={s.url}
                className="rt-card-row flex items-baseline gap-2 py-1.5 text-[14px] leading-5"
                style={{ animationDelay: `${Math.min(si, 8) * 45}ms` }}
              >
                <span className="one-line min-w-0 flex-1 font-medium text-[var(--text)]">
                  {s.name}
                </span>
                <span className="shrink-0 text-[12px] tabular-nums text-[var(--dim)]">
                  {rtChecked(s.lastCheckedAt, now)}
                </span>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[12px] font-medium ${st.cls}`}
                >
                  {st.text}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {recent.length > 0 && (
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <p className="text-[13px] font-semibold text-[var(--text)]">最近变化</p>
          {recent.map((e) => (
            <p
              key={`${e.seq}-${e.source}-${e.at}`}
              className="one-line mt-0.5 text-[13px] leading-5 text-[var(--dim)]"
            >
              <span className="font-medium text-[var(--text)]">{e.source}</span>
              {" · "}
              {e.title || RT_KIND[e.kind] || e.kind}
              {" · "}
              {listTimeLabel(e.at)}
            </p>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={onOpen}
        className="rt-open-btn mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 text-[15px] font-medium text-[var(--accent)]"
      >
        看全部搜查源和变化
      </button>
    </section>
  );
}