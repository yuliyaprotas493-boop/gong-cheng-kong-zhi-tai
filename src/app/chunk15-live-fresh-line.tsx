// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 4452–4827 行。
import { ageText, ApprovedTabs, clockText, type ContextSession, ContextWaterLine, DetailLine, fmtTokens, LINES, ListMoreFooter, listTimeLabel, orcaStatusLabel, parseTime, sessionAgentLabel, sessionStateLabel, type Snapshot, TOP_CARD_INITIAL, useListLimit, useNow, WaterLine } from "./index";
import { BottomSheet, type ReactNode, useState } from "./externals";

export function LiveFreshLine({ iso, label, staleMin = 30 }: { iso: string; label: string; staleMin?: number }) {
  const now = useNow(30000);
  const ms = parseTime(iso);
  if (ms === null)
    return (
      <p className="text-[13px] leading-5 text-[var(--dim)]">
        {label}时刻未记录
      </p>
    );
  const age = now - ms;
  return (
    <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
      {label} {clockText(iso)} · {ageText(age)}
      {age > staleMin * 60 * 1000 ? " · 已过期，下面的数可能不准" : ""}
    </p>
  );
}

// 谁在干页顶部：会话实时态 + 真上下文水位。有 context-live 就按
// 真水位一行一条（已归档折叠不占首屏，闲着的折叠靠后）；只有
// sessions-live 时明标水位未连接，只显示累计用量不冒充上下文。
export function SessionsLiveCard({ snap }: { snap: Snapshot }) {
  const live = snap.sessionsLive;
  const ctx = snap.contextLive;
  const [sessionTab,setSessionTab]=useState("all"); const [sessionDetail,setSessionDetail]=useState<ReactNode>(null);
  // 加速前端32：会话列表真数据59件（当前28+归档31）原全量渲染，
  // 每行带水位+详情按钮，照顶部卡口径 initial=10 限量；先按状态
  // tab 筛选再限量，标题/tab 计数全量不变，页脚 total 与筛选同源。
  const sessionVisibleTotal = ctx.generatedAt && ctx.sessions.length > 0
    ? sessionTab === "all"
      ? ctx.sessions.length
      : sessionTab === "archived"
        ? ctx.sessions.filter((s) => s.action === "archived").length
        : ctx.sessions.filter((s) => s.action !== "archived" && (sessionTab === "other" ? !["running", "active", "waiting", "idle"].includes(s.state) : sessionTab === "running" ? s.state === "running" || s.state === "active" : s.state === sessionTab)).length
    : live.sessions.filter((s) => sessionTab === "all" || (sessionTab === "other" ? !["running", "waiting", "idle"].includes(s.state) : s.state === sessionTab)).length;
  const sessionList = useListLimit(sessionVisibleTotal, TOP_CARD_INITIAL);
  if (!live.generatedAt && !ctx.generatedAt) {
    return (
      <section aria-label="会话实时态" className="grp px-5 py-4">
        <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          暂无会话数据
        </p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          下面按活动记录统计人数。
        </p>
      </section>
    );
  }
  const stateSpan = (state: string) => (
    <span
      className={
        state === "running"
          ? "shrink-0 font-semibold text-[var(--green)]"
          : state === "waiting"
            ? "shrink-0 font-semibold text-[var(--amber)]"
            : state === "error"
              ? "shrink-0 font-semibold text-[var(--red)]"
              : "shrink-0 text-[var(--dim)]"
      }
    >
      {sessionStateLabel(state)}
    </span>
  );
  if (ctx.generatedAt && ctx.sessions.length > 0) {
    const archived = ctx.sessions.filter((s) => s.action === "archived");
    const current = ctx.sessions.filter((s) => s.action !== "archived");
    const primary = current.filter(
      (s) =>
        s.state !== "idle" ||
        s.overLine ||
        s.action === "queued" ||
        s.action === "compact-pending" ||
        s.action === "compacting" ||
        s.action === "approval" ||
        s.action === "awaiting-approval",
    );
    const idle = current.filter((s) => !primary.includes(s));
    const running = current.filter((s) => s.state === "running" || s.state === "active").length;
    const over = current.filter((s) => s.overLine).length;
    const row = (s: ContextSession, i: number) => (
      <li
        key={`${s.agent}-${s.sessionId || s.title}-${i}`}
        className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-2 text-[14px] leading-5"
      >
        <span className="shrink-0 font-semibold text-[var(--text)]">
          {sessionAgentLabel(s.agent)}
        </span>
        <span className="min-w-0 flex-1 text-[var(--text)]">
          {s.title || "（没标题）"}
          {s.model ? (
            <span className="text-[var(--dim)]"> · {s.model}</span>
          ) : null}
        </span>
        {stateSpan(s.state)}
        {s.lastActivityAt && (
          <span className="shrink-0 tabular-nums text-[12px] text-[var(--dim)]">
            {listTimeLabel(s.lastActivityAt)}
          </span>
        )}
        <span className="w-full">
          <ContextWaterLine s={s} autoCompact={ctx.policy.autoCompact} /><button type="button" className="min-h-[44px] text-[var(--accent)] text-sm" onClick={()=>setSessionDetail(<><p>{sessionAgentLabel(s.agent)} · {s.title}</p><DetailLine label="状态" value={sessionStateLabel(s.state)}/><ContextWaterLine s={s} autoCompact={ctx.policy.autoCompact}/></>)}>会话详情 ›</button>
        </span>
      </li>
    );
    return (
      <section aria-label="会话实时态" className="grp px-5 py-4">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {current.length} 个会话 · {running} 在干
          {over > 0 ? ` · ${over} 过提醒线` : ""}
          {archived.length > 0 ? ` · ${archived.length} 已归档` : ""}
          {ctx.sessionsTruncated > 0 ? ` · 还有 ${ctx.sessionsTruncated} 条水位没显示` : ""}
        </p>
        {current.some((s) => s.contextTokens < 0) && (
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            其中 {current.filter((s) => s.contextTokens < 0).length} 条读不到当前水位，原因写在各自那一行，不编数字。
          </p>
        )}
        <div className="mt-1">
          <LiveFreshLine iso={ctx.generatedAt} label="水位数据" staleMin={3} />
        </div>
        {/* 逐席水位 (2026-12-18 水位B): 14 席逐席显示, 有归属会话给真值+
            活动时间, 读不到明标原因, 不拿 0/空白/同平台会话冒充本席。 */}
        <div className="mt-3" aria-label="逐席水位">
          <p className="text-[15px] font-semibold leading-6 text-[var(--text)]">
            {(ctx.seats?.length ?? 0) > 0
              ? `${ctx.seats.length} 席水位 · ${ctx.seats.filter((s: any) => s.contextTokens >= 0).length} 席有真值 · ${ctx.seats.filter((s: any) => s.contextTokens < 0).length} 席读不到（原因逐席写明）`
              : "逐席水位读不到"}
          </p>
          {ctx.seatsReadError ? (
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--amber)]">{ctx.seatsReadError}</p>
          ) : (
            <ul className="grp-divide">
              {(ctx.seats ?? []).map((s: any) => (
                <li key={s.seatId || s.name} className="py-2 text-[14px] leading-5">
                  <span className="font-semibold text-[var(--text)]">{s.name}</span>
                  <span className="text-[var(--dim)]"> · {s.fn}{s.channel ? ` · ${s.channel}` : ""}</span>
                  <span className="block tabular-nums text-[13px] leading-5 text-[var(--dim)]">
                    {s.contextTokens >= 0
                      ? `${fmtTokens(s.contextTokens)}${s.windowTokens > 0 ? ` / ${fmtTokens(s.windowTokens)}` : ""} token${s.usedPct >= 0 ? ` · ${Math.round(s.usedPct * 10) / 10}%` : " · 窗口未知，占比算不出"}${s.contextEstimated ? " · 占比反推估算" : ""}${s.lastActivityAt ? ` · 最后活动 ${listTimeLabel(s.lastActivityAt)}` : ""}${s.source ? ` · ${s.source}` : ""}`
                      : `读不到当前水位：${s.reasonText || "采集器没给出读数"}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <ApprovedTabs label="会话状态" value={sessionTab} onChange={(v)=>{setSessionTab(v);sessionList.reset();}} items={[{id:"all",label:`全部 ${current.length+archived.length}`},{id:"running",label:`运行 ${running}`},{id:"waiting",label:`等待 ${current.filter(s=>s.state==="waiting").length}`},{id:"idle",label:`空闲 ${current.filter(s=>s.state==="idle").length}`},{id:"archived",label:`归档 ${archived.length}`},{id:"other",label:"其他"}]}/><ul className="grp-divide">{(sessionTab==="all"?[...primary,...idle,...archived]:sessionTab==="archived"?archived:current.filter(s=>sessionTab==="other"?!["running","active","waiting","idle"].includes(s.state):sessionTab==="running"?(s.state==="running"||s.state==="active"):s.state===sessionTab)).slice(0,sessionList.limit).map(row)}</ul><ListMoreFooter label="会话列表" total={sessionVisibleTotal} list={sessionList} /><BottomSheet open={!!sessionDetail} title="会话详情" onClose={()=>setSessionDetail(null)}>{sessionDetail}</BottomSheet>
      </section>
    );
  }
  const active = live.sessions.filter((s) => s.state !== "idle");
  const idle = live.sessions.filter((s) => s.state === "idle");
  const row = (s: Snapshot["sessionsLive"]["sessions"][number], i: number) => (
    <li
      key={`${s.agent}-${s.title}-${i}`}
      className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-2 text-[14px] leading-5"
    >
      <span className="shrink-0 font-semibold text-[var(--text)]">
        {sessionAgentLabel(s.agent)}
      </span>
      <span className="min-w-0 flex-1 text-[var(--text)]">
        {s.title || "（没标题）"}
        {s.model ? (
          <span className="text-[var(--dim)]"> · {s.model}</span>
        ) : null}
      </span>
      {stateSpan(s.state)}
      {s.lastActivityAt && (
        <span className="shrink-0 tabular-nums text-[12px] text-[var(--dim)]">
          {listTimeLabel(s.lastActivityAt)}
        </span>
      )}
      <span className="w-full">
        <WaterLine total={s.tokens.total} /><button type="button" className="min-h-[44px] text-[var(--accent)] text-sm" onClick={()=>setSessionDetail(<><p>{sessionAgentLabel(s.agent)} · {s.title}</p><DetailLine label="状态" value={sessionStateLabel(s.state)}/><WaterLine total={s.tokens.total}/></>)}>会话详情 ›</button>
      </span>
    </li>
  );
  return (
    <section aria-label="会话实时态" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
        {live.counts.sessions} 个会话 · {live.counts.running} 在干 ·{" "}
        {live.counts.waitingForYou ?? live.counts.waiting} 件事等你
      </p>
      {live.byAgent.length > 0 && (
        <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
          {live.byAgent.map((b) => (
            <span key={b.agent}>
              {sessionAgentLabel(b.agent)} {b.count}
            </span>
          ))}
        </p>
      )}
      <div className="mt-1">
        <LiveFreshLine iso={live.generatedAt} label="会话数据" />
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--amber)]">
        {ctx.readError || (ctx.generatedAt ? "水位数据到了但一条会话水位都没有，下面是会话累计用量，不是当前上下文。" : "上下文水位暂无数据，下面是会话累计用量。")}
      </p>
      <ApprovedTabs label="会话状态" value={sessionTab} onChange={(v)=>{setSessionTab(v);sessionList.reset();}} items={[{id:"all",label:`全部 ${live.sessions.length}`},{id:"running",label:`运行 ${live.sessions.filter(s=>s.state==="running").length}`},{id:"waiting",label:`等待 ${live.sessions.filter(s=>s.state==="waiting").length}`},{id:"idle",label:`空闲 ${idle.length}`},{id:"other",label:"其他"}]}/><ul className="grp-divide">{live.sessions.filter(s=>sessionTab==="all"||(sessionTab==="other"?!["running","waiting","idle"].includes(s.state):s.state===sessionTab)).slice(0,sessionList.limit).map(row)}</ul><ListMoreFooter label="会话列表" total={sessionVisibleTotal} list={sessionList} /><BottomSheet open={!!sessionDetail} title="会话详情" onClose={()=>setSessionDetail(null)}>{sessionDetail}</BottomSheet>
    </section>
  );
}

// 费用页：cost-live 按人真口径。真账有数按人列金额；真账为空如实
// 说按人费用还没账 + verdict 人话 + 活动量（明标活动量不等于
// 费用），不把活动量算成钱、不显假 0 元。
export function CostLiveCard({ snap }: { snap: Snapshot }) {
  const live = snap.costLive;
  if (!live.generatedAt) {
    return (
      <section aria-label="按人费用" className="grp px-5 py-4">
        <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
          按人费用
        </h3>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          暂无按人费用，下面是按模型费用。
        </p>
      </section>
    );
  }
  const topActivity = live.activity.byPerson.slice(0, 8);
  return (
    <section aria-label="按人费用" className="grp px-5 py-4">
      <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
        "按人费用"
      </h3>
      <div className="mt-1">
        <LiveFreshLine iso={live.generatedAt} label="费用数据" />
      </div>
      {live.byPerson.length > 0 ? (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {live.byPerson.map((p) => (
            <li
              key={p.name}
              className="flex items-baseline gap-x-2 py-2 text-[15px] leading-6"
            >
              <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
                {p.name}
              </span>
              <span className="shrink-0 tabular-nums text-[var(--text)]">
                ${p.usd.toFixed(2)}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <>
          {live.verdict && (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              {live.verdict}
            </p>
          )}
          <p className="mt-1 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
            共 {live.ledgerRows} 笔 · 活动量共 {live.activity.totalMessages}{" "}
            条消息
          </p>
          {topActivity.length > 0 && (
            <ul className="grp-divide mt-2 border-t border-[var(--border)]">
              {topActivity.map((p) => (
                <li
                  key={p.name}
                  className="flex items-baseline gap-x-2 py-2 text-[15px] leading-6"
                >
                  <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
                    {p.name}
                  </span>
                  <span className="shrink-0 tabular-nums text-[var(--dim)]">
                    {p.messages} 条消息
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

// Orca 状态卡（谁在干/任务页首屏）：六线真派活一行一线，中文名 +
// 状态 + 完成时刻，标读取时刻，过期明标。编号不露。
export function OrcaStatusCard({ snap }: { snap: Snapshot }) {
  const now = useNow(30000);
  const orca = snap.orca;
  if (!orca.connected) return null;
  // 六线优先用 orca-live.json 的 sixLines 原样（名字/状态/完成时刻
  // 都是文件里的真值）；文件没读到才退回按任务推导。
  const liveRows = orca.sixLines.map((l) => ({
    id: l.line || l.name,
    name: l.name || l.line,
    done: l.status === "completed" || l.status === "succeeded",
    status: orcaStatusLabel(l.status),
    at: l.completedAt,
  }));
  const rows = liveRows.length > 0 ? liveRows : LINES.map((line) => {
    const lineTasks = orca.tasks.filter((t) => t.line === line.id);
    const done = lineTasks
      .filter((t) => t.status === "completed" || t.status === "succeeded")
      .sort(
        (a, b) =>
          (parseTime(b.completedAt) ?? 0) - (parseTime(a.completedAt) ?? 0),
      )[0];
    const latest = done ?? lineTasks[0];
    return {
      id: line.id,
      name: latest?.lineName || line.name,
      done: !!done,
      status: latest ? orcaStatusLabel(latest.status) : "还没派过活",
      at: done?.completedAt ?? "",
    };
  });
  const doneCount = rows.filter((r) => r.done).length;
  // 卡上的时刻/服务状态以 orca-live.json 为准（liveReadAt /
  // liveServerRunning），文件没读到才退回直读记录。
  const cardReadAt = orca.liveReadAt || orca.readAt;
  const cardServerRunning = orca.liveServerRunning ?? orca.serverRunning;
  const readMs = parseTime(cardReadAt);
  const stale = readMs !== null && now - readMs > 30 * 60 * 1000;
  const serverText =
    cardServerRunning === true
      ? "服务在跑"
      : cardServerRunning === false
        ? "服务没在跑，按需启停"
        : "服务状态未记录";
  const headline =
    doneCount === rows.length
      ? `派活通道六条线都通 · ${serverText}`
      : `派活通道 ${doneCount}/${rows.length} 条线已通 · ${serverText}`;
  const timeText = (iso: string) => {
    const ms = parseTime(iso);
    if (ms === null) return "";
    return new Date(ms).toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  };
  return (
    <section aria-label="Orca 状态" className="grp px-5 py-4">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span
          aria-hidden="true"
          className={`h-2.5 w-2.5 shrink-0 rounded-full ${cardServerRunning ? "bg-[var(--green)] live-dot" : "bg-[var(--faint)]"}`}
        />
        <span className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          {headline}
        </span>
      </p>
      <ul className="mt-2 space-y-1">
        {rows.map((r) => (
          <li
            key={r.id}
            className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6"
          >
            <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
              {r.name}
            </span>
            <span className={r.done ? "text-[var(--green)]" : "text-[var(--dim)]"}>
              {r.done ? "已完成" : r.status}
            </span>
            {r.at && (
              <span className="tabular-nums text-[var(--dim)]">{timeText(r.at)}</span>
            )}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
        {readMs !== null
          ? `通道状态读于 ${clockText(cardReadAt)} · ${ageText(now - readMs)}${stale ? " · 已过期，下面的状态可能不准" : ""}`
          : "通道状态读取时刻未记录"}
        {" · 这是统筹的派活通道, 不用你管"}
      </p>
    </section>
  );
}