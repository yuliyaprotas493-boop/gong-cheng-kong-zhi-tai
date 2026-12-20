// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 7916–8297 行。
import { ActivityEvidenceSection, AgentMsgSection, ageText, ApprovedTabs, Avatar, type Bot, chatTimeLabel, cleanRecordText, clockText, clusterGroups, clusterRoomRef, ContextLogCard, ContextPolicyCard, fnLabel, groupPreview, GroupRow, HomePageRow, HomeSubpage, Icon, ICON, listTimeLabel, OrcaStatusCard, parseTime, PatrolCard, QueueBoard, type RealtimeData, RealtimeSearchCard, type RoomListItem, type RoomRef, SessionsLiveCard, type Snapshot, type Task, usePrefsCtx } from "./index";
import { type HonorRow, returnFocusFromListCollapse, useState } from "./externals";

export function MobileAgents({
  snap,
  bots,
  activityBots = [],
  chief,
  fnOrder,
  honors,
  tasks,
  rooms,
  dataMs,
  now,
  pushMode,
  realtime,
  onOpenRealtime,
  onSingle,
  onProfile,
  onOpenRoom,
  onOpenHonors,
}: {
  snap: Snapshot;
  bots: Bot[];
  activityBots?: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  honors: Map<string, HonorRow>;
  tasks: Task[];
  rooms: RoomListItem[];
  // 数据本身的更新时间（心跳/文件时间取新），不是页面读取时间。
  dataMs: number | null;
  now: number;
  // SSE 推送真状态：live=推送中，fallback=SSE 没接上明标轮询，off=自动关。
  pushMode?: "live" | "fallback" | "off";
  realtime: RealtimeData | null;
  onOpenRealtime: () => void;
  onSingle: (bot: Bot) => void;
  onProfile: (bot: Bot) => void;
  onOpenRoom: (room: RoomRef) => void;
  onOpenHonors: () => void;
}) {
  const { displayName } = usePrefsCtx();
  void onSingle;
  const [query, setQuery] = useState("");
  const [backstage,setBackstage]=useState(false);
  const [backTab,setBackTab]=useState("run");
  const [onlyRunning, setOnlyRunning] = useState(false);
  const [showAllStuck, setShowAllStuck] = useState(false);
  // 2026-12-18 增补（只增加）：状态筛选片 + 最近活动优先，原列表/群行原样。
  const [statusFilter, setStatusFilter] = useState<"" | "running" | "stuck" | "idle">("");
  const [sortRecent, setSortRecent] = useState(false);
  // 首屏汇总口径（与下面列表同一套三档，buildBots 算好）：10 分钟内
  // 有活动 = 在干；10–30 分钟 = 可能卡住；超 30 分钟/没记录 = 已停，
  // 不算在干。等验收 = VERIFYING 任务件数。
  const runningBots = bots.filter((b) => b.running);
  // 首屏在干以实时会话为准（sessions-live 30 秒一更）；名册口径只作补充，
  // 不再让历史名册的「0 人在干」盖住真正在干的会话。
  // 过期明标 (P4): 会话数据超 2 分钟没更新, 不拿旧 running 当现况
  const sessMs = parseTime(snap.sessionsLive.generatedAt);
  const sessAgeMin = sessMs === null ? null : Math.floor((Date.now() - sessMs) / 60000);
  const liveRunning = sessAgeMin !== null && sessAgeMin >= 2
    ? `数据过期${sessAgeMin}分钟, 最后 ${snap.sessionsLive.counts.running}`
    : snap.sessionsLive.counts.running;
  const stuckBots = bots
    .filter((b) => b.stale)
    .sort((a, b) => (parseTime(a.last) ?? 0) - (parseTime(b.last) ?? 0));
  const verifyingTasks = tasks.filter((t) => t.status === "VERIFYING");
  const shownStuck = showAllStuck ? stuckBots : stuckBots.slice(0, 3);
  // Member lists fold by default: first screen is one row per cluster
  // （群名 + 人数 + 在干活几人）, tap to see the people.
  const q = query.trim().toLowerCase();
  const statusOf = (b: Bot) => b.running ? "running" : b.stale ? "stuck" : "idle";
  const matches = (b: Bot) =>
    (!onlyRunning || b.running) &&
    (!statusFilter || statusOf(b) === statusFilter) &&
    (!q || `${displayName(b.name)} ${b.fn}`.toLowerCase().includes(q));
  const clusters = clusterGroups(bots.filter(matches), fnOrder);
  const flatBots = clusters.flatMap((c) => c.bots);
  const shownBots = sortRecent
    ? [...flatBots].sort((a, b) => (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0))
    : flatBots;
  const filtering = Boolean(q || onlyRunning || statusFilter || sortRecent);
  const clearFilters = () => { setQuery(""); setOnlyRunning(false); setStatusFilter(""); setSortRecent(false); };
  const row = (b: Bot) => {
    const line = b.running && b.task
      ? `正在干活：${cleanRecordText(b.task)}`
      : b.stale
        ? "可能卡住了，10 分钟以上没动静"
        : b.stopped
          ? "已停 · 旧记录，不算在干"
          : b.latest || b.thinking
          ? cleanRecordText(b.latest || b.thinking)
          : `做${fnLabel(b.fn)}这块`;
    const h = honors.get(b.name);
    const mc = h ? h.autoMedals.length + h.medals.length : 0;
    return (
      <button
        key={b.name}
        type="button"
        aria-label={`看${displayName(b.name)}的档案`}
        onClick={() => onProfile(b)}
        className="person-row flex w-full items-center text-left hover:bg-[var(--surface-alt)]"
      >
        <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={44} />
        <span className="min-w-0 flex-1">
          <span className="compact-person-head">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {displayName(b.name)}
              {b.name === chief?.name && (
                <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">总指挥</span>
              )}
              {h && !(h.tier === "新手" && mc === 0) && (
                <span className="ml-1.5 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 align-middle text-xs font-medium text-[var(--accent)]">
                  <TierTag tier={h.tier} /> · {h.total} 分{mc > 0 ? ` · ${mc} 章` : ""}
                </span>
              )}
            </span>
            <span className={`person-status ${b.running ? "run" : b.stale ? "stuck" : b.stopped ? "stop" : ""}`}>
              {b.running ? "在干" : b.stale ? "可能卡住" : b.stopped ? "已停" : "待命"}
            </span>
          </span>
          <span className="one-line mt-0.5 block text-[14px] leading-5 text-[var(--dim)]">
            {fnLabel(b.fn)} · {line}
          </span>
          {b.last && <span className="compact-meta block">最近活动 {listTimeLabel(b.last)}</span>}
          {(() => {
            const lastMs = parseTime(b.last);
            if (lastMs === null) return null;
            const ageMin = Math.max(0, (now - lastMs) / 60000);
            const pct = ageMin <= 10 ? 100 - ageMin * 3 : ageMin <= 30 ? 70 - (ageMin - 10) * 2 : Math.max(8, 30 - (ageMin - 30) / 6);
            return <span aria-hidden="true" className="fresh-track"><span
              className={`fresh-fill ${ageMin <= 10 ? "run" : ageMin <= 30 ? "stuck" : "stop"}`}
              style={{ width: `${pct}%` }} /></span>;
          })()}
        </span>
      </button>
    );
  };
  const topHonor = [...honors.values()].sort((a, b) => b.total - a.total)[0];
  return (
    <div>
      <div className="mb-3 space-y-3">
        <QueueBoard bots={bots} />
        <section className="grp"><HomePageRow title="统筹后台情况" value={`${liveRunning} 个会话在干`} onClick={()=>setBackstage(true)}/></section>
        {backstage&&<HomeSubpage title="统筹后台情况" onClose={()=>setBackstage(false)}><ApprovedTabs label="后台情况分类" value={backTab} onChange={setBackTab} items={[{id:"run",label:"运行"},{id:"resource",label:"资源"},{id:"event",label:"巡检与动态"}]}/>
          {backTab==="run"&&<><SessionsLiveCard snap={snap}/><AgentMsgSection bots={bots}/><OrcaStatusCard snap={snap}/></>}
          {backTab==="resource"&&<><ContextPolicyCard snap={snap}/><ContextLogCard snap={snap}/></>}
          {backTab==="event"&&<><PatrolCard snap={snap} pushMode={pushMode}/><RealtimeSearchCard data={realtime} now={now} onOpen={()=>{setBackstage(false);onOpenRealtime();}}/></>}
        </HomeSubpage>}

      </div>
      {/* 首屏先给结论：几人在干、几人可能卡住、几人等验收；
          可能卡住的人紧跟置顶，一行一人，标最后活动时间。 */}
      <section aria-label="谁在干汇总" className="grp mb-3 px-4 py-3.5">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {liveRunning} 个会话在干
          {runningBots.length > 0 ? ` · ${runningBots.length} 个名册在干` : ""}
          {stuckBots.length > 0 ? ` · ${stuckBots.length} 人可能卡住` : ""}
          {verifyingTasks.length > 0 ? ` · ${verifyingTasks.length} 件等验收` : ""}
          {activityBots.length > 0 ? ` · ${activityBots.length} 条落盘活动（不计人数）` : ""}
        </p>
        <p
          role="status"
          className="mt-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]"
        >
          {dataMs !== null
            ? `数据更新 ${clockText(new Date(dataMs).toISOString())} · ${ageText(now - dataMs)} · ${pushMode === "live" ? "实时更新中" : pushMode === "off" ? "自动更新已关" : "20 秒刷新一次"}`
            : `还没接上数据 · 仓库根跑 npm run doctor 看怎么接 · ${pushMode === "live" ? "实时更新中" : pushMode === "off" ? "自动更新已关" : "20 秒刷新一次"}`}
        </p>
        {stuckBots.length > 0 && (
          <div className="grp-divide mt-2 border-t border-[var(--border)]">
            {shownStuck.map((b) => {
              const lastMs = parseTime(b.last);
              return (
                <button
                  key={b.name}
                  type="button"
                  aria-label={`看${displayName(b.name)}的档案，他可能卡住了`}
                  onClick={() => onProfile(b)}
                  className="flex min-h-[56px] w-full items-center gap-3 py-2 text-left"
                >
                  <Avatar
                    name={b.name}
                    running={false}
                    chief={b.name === chief?.name}
                    size={40}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5 text-[15px] font-semibold leading-5 text-[var(--text)]">
                      <span className="shrink-0 whitespace-nowrap">{displayName(b.name)}</span>
                      <span className="shrink-0 whitespace-nowrap rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--amber)]">
                        可能卡住
                      </span>
                    </span>
                    <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                      {b.task
                        ? cleanRecordText(b.task)
                        : b.latest || b.thinking
                          ? cleanRecordText(b.latest || b.thinking)
                          : `做${fnLabel(b.fn)}这块`}
                    </span>
                  </span>
                  <span className="shrink-0 text-right text-[12px] leading-4 tabular-nums text-[var(--dim)]">
                    <span className="block">最后活动</span>
                    <span className="block font-medium text-[var(--text)]">
                      {lastMs !== null
                        ? `${chatTimeLabel(b.last)} · ${ageText(Date.now() - lastMs)}`
                        : "没记录"}
                    </span>
                  </span>
                </button>
              );
            })}
            {stuckBots.length > 3 && (
              <button
                type="button"
                aria-label={
                  showAllStuck
                    ? "收起可能卡住的人"
                    : `展开其余 ${stuckBots.length - 3} 个可能卡住的人`
                }
                aria-expanded={showAllStuck}
                onClick={(e) => {
                  if (showAllStuck)
                    returnFocusFromListCollapse(e.currentTarget, e.currentTarget.parentElement, 3);
                  setShowAllStuck((v) => !v);
                }}
                className="flex min-h-[48px] w-full items-center justify-center py-2 text-[15px] font-medium text-[var(--accent)]"
              >
                {showAllStuck
                  ? "收起"
                  : `还有 ${stuckBots.length - 3} 人可能卡住，展开看`}
              </button>
            )}
          </div>
        )}
      </section>
      <ActivityEvidenceSection items={activityBots} limit={5} />
      <button
        type="button"
        aria-label="打开奖惩榜：积分排行榜、授勋章、扣分"
        onClick={onOpenHonors}
        className="grp mb-3 flex min-h-[60px] w-full items-center gap-3 px-4 py-2.5 text-left"
      >
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--accent)] text-[var(--on-accent)]">
          <Icon d={ICON.medal} size={22} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[16px] font-bold leading-6 text-[var(--text)]">
            奖惩榜
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
            {topHonor
              ? `第一 ${displayName(topHonor.bot.name)} ${topHonor.total} 分 · 点开授勋章`
              : "积分排行榜 · 点开授勋章"}
          </span>
        </span>
        <Icon d={ICON.chevRight} size={18} />
      </button>
      <div className="flex items-center gap-2">
        <input
          type="search"
          aria-label="按名字找人"
          placeholder="按名字找人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[48px] min-w-0 flex-1 bg-[var(--surface)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {query && (
          <button type="button" aria-label="清空找人" onClick={() => setQuery("")}
            className="grid h-12 w-11 shrink-0 place-items-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
            <Icon d={ICON.x} size={18} />
          </button>
        )}
        <button
          type="button"
          aria-pressed={onlyRunning}
          onClick={() => { setOnlyRunning((v) => !v); setStatusFilter(""); }}
          className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-3.5 py-2 text-sm font-medium ${
            onlyRunning
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface)] text-[var(--dim)]"
          }`}
        >
          只看在干活的
        </button>
      </div>
      <div className="chips-scroll dyn-chips" role="group" aria-label="按状态筛选">
        {([
          ["", "全部", bots.length],
          ["running", "在干", bots.filter((b) => statusOf(b) === "running").length],
          ["stuck", "可能卡住", bots.filter((b) => statusOf(b) === "stuck").length],
          ["idle", "待命", bots.filter((b) => statusOf(b) === "idle").length],
        ] as const).map(([id, label, count]) => (
          <button key={label} type="button" aria-pressed={statusFilter === id && !onlyRunning}
            onClick={() => { setStatusFilter(id); setOnlyRunning(false); }}
            className={`dyn-chip ${statusFilter === id && !onlyRunning ? "on" : ""}`}>
            {label}<span className="dyn-chip-n">{count}</span>
          </button>
        ))}
        <button type="button" aria-pressed={sortRecent} onClick={() => setSortRecent((v) => !v)}
          className={`dyn-chip ${sortRecent ? "on" : ""}`}>最近活动优先</button>
      </div>
      {filtering && (
        <p role="status" className="dyn-result-count">
          显示 {shownBots.length} 人
          <button type="button" onClick={clearFilters} className="dyn-clear">清除筛选</button>
        </p>
      )}
      <div className="grp grp-divide mt-3">
        {filtering
          ? shownBots.map(row)
          : clusters.map((c) => {
          const room = rooms.find((r) => r.id === `cluster:${c.fn}`);
          const pv = groupPreview(c.bots, room, displayName);
          return (
            <GroupRow
              key={c.fn}
              title={`${fnLabel(c.fn)}群`}
              count={
                c.bots.length -
                (chief && c.bots.some((b) => b.name === chief.name) ? 1 : 0)
              }
              faces={c.bots.map((b) => b.name)}
              running={c.bots.some((b) => b.running)}
              preview={pv.text}
              at={pv.at}
              unreplied={room?.unreplied ?? 0}
              onOpen={() =>
                onOpenRoom(
                  clusterRoomRef(
                    c.fn,
                    bots.filter((b) => b.fn === c.fn),
                    displayName,
                  ),
                )
              }
            />
          );
        })}
        {clusters.length === 0 && (
          <div className="py-10 text-center">
            <p className="text-[15px] text-[var(--dim)]">没有这样的人。</p>
            {filtering && <button type="button" onClick={clearFilters}
              className="mt-3 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-5 text-[15px] font-medium text-[var(--accent)]">
              清除筛选，看全部</button>}
          </div>
        )}
      </div>
    </div>
  );
}

export const TIER_ICON: Record<string,string> = {新手:"tierXinshou",帮手:"tierBangshou",干将:"tierGanjiang",骨干:"tierGugan",主干:"tierZhugan"};
export function TierTag({ tier }: { tier: string }) {
  return (
    <span className="inline-flex items-center gap-1 align-middle">
      {TIER_ICON[tier] && <Icon d={TIER_ICON[tier]} size={13} />}
      {tier}
    </span>
  );
}

// 机器日志 → 人话：去掉时间戳、英文状态码换中文、去掉无意义的统计口径。
export function humanizeLog(raw: string): string {
  return cleanRecordText(raw)
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z/g, "")
    .replace(/[（(]\s*[)）]/g, "")
    .replace(/\bDONE\b/g, "做完")
    .replace(/\bREADY\b/g, "可以开工")
    .replace(/\bBLOCKED\b/g, "在等别人")
    .replace(/\bRUNNING\b/g, "在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bcomms\b/gi, "消息")
    .replace(/\bfeed\b/gi, "名单")
    .replace(/\bAgent\b/g, " 个 AI")
    .replace(/\s+([，。；：、])/g, "$1")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

// ---------- CrewVela toolbox: templates / daily / search / feishu ----------

export type QuotaData = Snapshot["quota"];