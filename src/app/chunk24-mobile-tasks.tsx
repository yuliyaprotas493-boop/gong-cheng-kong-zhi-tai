// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 7453–7816 行。
import { BrowserTaskCard, TaskDag } from "./chunk29-browser-execution-replay";
import { MobileTaskCard, mobileTaskListState } from "./chunk23-mobile-task-card";
import { type Bot, ChunkBoundary, ChunkFallback, DispositionCards, InfraTodoSection, OrcaStatusCard, parseTime, plainTaskTitle, type Snapshot, type Task, type TaskBucket, taskGroup, tasksUnwiredOf, TaskTree, useDecisionsCtx, useNow, usePrefsCtx, waitingDecisionCount, WorkLens, WorkLensTabs } from "./index";
import { type LensMode, Suspense, useEffect, useState } from "./externals";

let mobileLensMode: LensMode = "list";
export function MobileTasks({
  snap,
  bots,
  chiefName,
  onOpenTask,
  onTalkTask,
  onGoDecision,
  onComposeTask,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onQuickAsk,
}: {
  snap: Snapshot;
  bots: Bot[];
  chiefName: string;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onGoDecision: () => void;
  onComposeTask: (t: Task, verb: string) => void;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onQuickAsk: (text: string) => void;
}) {
  const [lensMode,setLensMode] = useState<LensMode>(()=>mobileLensMode);
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const [bucket, setBucket] = useState<TaskBucket | "all">(()=>mobileTaskListState.bucket);
  const [query, setQuery] = useState(()=>mobileTaskListState.query);
  const [caps, setCaps] = useState<Record<string, number>>(()=>mobileTaskListState.caps);
  const [ownerFilter, setOwnerFilter] = useState(()=>mobileTaskListState.owner);
  useEffect(() => {
    if (tasksUnwiredOf(snap)) return;
    if (ownerFilter && !snap.tasks.some((t) => (t.owner || "__none__") === ownerFilter)) setOwnerFilter("");
  }, [ownerFilter, snap.tasks, snap.dataStatus?.tasksNote]);
  // 性能（加速前端22）：依赖图/背景两折叠区闭合时不挂载——447 件时
  // 闭合 details 内仍有 1293 个按钮、整页 3109 按钮/19272 DOM 节点，
  // 每次重渲染（轮询/时钟）都要重算依赖分层与任务树，量测切页 2.4–3.3s、
  // 长任务频繁。首次展开才挂载，展开后保持挂载保住内部状态；
  // 件数口径、原 UI 风格、触控尺寸均不变。
  const [dagEverOpen, setDagEverOpen] = useState(false);
  const [bgEverOpen, setBgEverOpen] = useState(false);
  useEffect(()=>{Object.assign(mobileTaskListState,{bucket,query,caps,owner:ownerFilter});},[bucket,query,caps,ownerFilter]);
  const bucketOf = (t: Task): TaskBucket => {
    if (t.status === "待拍板" && !decidedHidden.has(t.id)) return "gate";
    const g = taskGroup(t, now);
    if (g === "done") return "done";
    if (g === "verify") return "verify";
    if (g === "running" || g === "stuck") return "doing";
    if (g === "blocked") return "blocked";
    return "waiting";
  };
  const q = query.trim().toLowerCase();
  const matches = (t: Task) =>
    (!ownerFilter || (t.owner || "__none__") === ownerFilter) &&
    (!q ||
      `${plainTaskTitle(t)} ${t.title} ${t.owner ? displayName(t.owner) : ""}`
        .toLowerCase()
        .includes(q));
  // 按负责人筛选全量任务；已完成历史也保留负责人入口，计数与任务列表一致。
  const ownerCounts = (() => {
    const m = new Map<string, number>();
    for (const t of snap.tasks) m.set(t.owner || "__none__", (m.get(t.owner || "__none__") ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]);
  })();
  const byActivity = (list: Task[]) =>
    [...list].sort(
      (x, y) =>
        (parseTime(y.lastActivityAt) ?? 0) - (parseTime(x.lastActivityAt) ?? 0),
    );
  const groups: { id: TaskBucket; label: string; cap: number }[] = [
    { id: "gate", label: "待我定", cap: 15 },
    { id: "doing", label: "进行中", cap: 15 },
    { id: "verify", label: "等验收", cap: 15 },
    { id: "blocked", label: "卡住了 · 等前面的事", cap: 15 },
    { id: "waiting", label: "还没开始", cap: 15 },
    { id: "done", label: "已完成", cap: 10 },
  ];
  const inBucket = (id: TaskBucket) =>
    byActivity(snap.tasks.filter((t) => bucketOf(t) === id && matches(t)));
  const totalOf = (id: TaskBucket | "all") =>
    id === "all"
      ? snap.tasks.length
      : snap.tasks.filter((t) => bucketOf(t) === id).length;
  // Status chips mirror the visible list after owner and text filters; the page lede stays global.
  const countOf = (id: TaskBucket | "all") =>
    snap.tasks.filter((t) => matches(t) && (id === "all" || bucketOf(t) === id)).length;
  const visibleGroups = groups.filter(
    (g) => bucket === "all" || bucket === g.id,
  );
  const anyShown = visibleGroups.some((g) => inBucket(g.id).length > 0);
  return (
    <div>
      <ChunkBoundary h={49}><Suspense fallback={<ChunkFallback h={49}/>}><WorkLensTabs mode={lensMode} onChange={v=>{mobileLensMode=v;setLensMode(v)}} /></Suspense></ChunkBoundary>
      {lensMode !== "list" ? <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><WorkLens mode={lensMode} snap={snap} titleOf={plainTaskTitle} displayName={displayName} onOpenTask={onOpenTask}/></Suspense></ChunkBoundary> : <>
      <p className="page-lede pb-3">
        {tasksUnwiredOf(snap)
          ? "任务还没接通新数据，下面空着不等于没活干"
          : `共 ${snap.tasks.length} 件 · 做完 ${totalOf("done")} 件${waiting > 0 ? ` · ${waiting} 等你定` : ""}${totalOf("doing") > 0 ? ` · ${totalOf("doing")} 进行中` : ""}`}
      </p>
      {snap.dataStatus?.tasksNote && (
        <p role="status" className="mx-1 mb-2.5 break-words rounded-[16px] bg-[var(--surface)] px-4 py-2.5 text-[13px] leading-5 text-[var(--dim)] ring-1 ring-[var(--border)]">
          {snap.dataStatus.tasksNote}。在干的是人数、这里数的是任务件数，两样分开看。
        </p>
      )}
      <div className="sticky top-0 z-10 -mx-1 bg-[var(--bg)] px-1 pb-2.5 pt-1">
        <input
          type="search"
          aria-label="找任务"
          placeholder="找任务，或找负责的人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        <div
          className="chips-scroll mt-1.5 flex gap-2 overflow-x-auto pb-0.5"
          role="group"
          aria-label="按状态筛选任务"
        >
          {(
            [
              { id: "all" as const, label: "全部" },
              ...groups.map((g) => ({ id: g.id, label: g.label })),
            ] as { id: TaskBucket | "all"; label: string }[]
          )
            .filter((g) => g.id === "all" || g.id === bucket || countOf(g.id) > 0)
            .map((g) => (
              <button
                key={g.id}
                type="button"
                aria-pressed={bucket === g.id}
                aria-label={`只看${g.label}的任务，共 ${countOf(g.id)} 件`}
                onClick={() => setBucket(g.id)}
                className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                  bucket === g.id
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface)] text-[var(--dim)]"
                }`}
              >
                {g.label}{tasksUnwiredOf(snap) ? "" : ` ${countOf(g.id)}`}
              </button>
            ))}
        </div>
        {ownerCounts.length > 1 && (
          <div className="chips-scroll mt-1 flex gap-2 overflow-x-auto pb-0.5" role="group" aria-label="按负责人筛选任务">
            <button type="button" aria-pressed={!ownerFilter} aria-label="看所有人的任务" onClick={() => setOwnerFilter("")} className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${!ownerFilter ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--dim)]"}`}>所有人</button>
            {ownerCounts.map(([owner, n]) => (
              <button key={owner} type="button" aria-pressed={ownerFilter === owner} aria-label={`只看${owner === "__none__" ? "还没派人" : displayName(owner)}手上的任务，共 ${n} 件`} onClick={() => setOwnerFilter(ownerFilter === owner ? "" : owner)} className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${ownerFilter === owner ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--dim)]"}`}>
                {owner === "__none__" ? "还没派人" : displayName(owner)} {n}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="space-y-3">
        {visibleGroups.map((g) => {
          const list = inBucket(g.id);
          if (list.length === 0) return null;
          const cap = caps[g.id] ?? g.cap;
          const shown = list.slice(0, cap);
          return (
            <section key={g.id} aria-label={`${g.label}的任务`}>
              <h2 className="px-1 pb-2 text-[17px] font-bold leading-6 text-[var(--text)]">
                {g.label}
                <span className="ml-1.5 text-[13px] font-normal tabular-nums text-[var(--faint)]">
                  {list.length} 件
                </span>
              </h2>
              <div className="compact-list task-list">
                {shown.map((t) => (
                  <MobileTaskCard
                    key={t.id}
                    snap={snap}
                    t={t}
                    now={now}
                    bucket={g.id}
                    decided={decidedHidden.has(t.id)}
                    bots={bots}
                    onOpen={onOpenTask}
                    onTalk={onTalkTask}
                    onGoDecision={onGoDecision}
                    onComposeTask={onComposeTask}
                    onChooseDecision={onChooseDecision}
                    onUndoDecision={onUndoDecision}
                  />
                ))}
                {list.length > shown.length && (
                  <button
                    type="button"
                    aria-label={`展开${g.label}其余 ${list.length - shown.length} 件任务`}
                    onClick={() =>
                      setCaps((prev) => ({ ...prev, [g.id]: cap + 20 }))
                    }
                    className="compact-more"
                  >
                    还有 {list.length - shown.length} 件，展开看
                  </button>
                )}
              </div>
            </section>
          );
        })}
        <details aria-label="任务依赖图" className="fold grp" onToggle={(e) => { if (e.currentTarget.open) setDagEverOpen(true); }}>
          <summary className="fold-head">依赖关系</summary>
          {dagEverOpen && (
          <div className="fold-body space-y-3">
          <TaskDag
            snap={snap}
            now={now}
            chiefName={chiefName}
            onChooseDecision={onChooseDecision}
            onUndoDecision={onUndoDecision}
            onWriteOwn={onWriteOwn}
            onOpenTask={onOpenTask}
          />
          <BrowserTaskCard snap={snap} onAsk={onQuickAsk} />
          </div>
          )}
        </details>
      <details className="rounded-[20px] bg-[var(--surface)] px-4 ring-1 ring-[var(--border)]" onToggle={(e) => { if (e.currentTarget.open) setBgEverOpen(true); }}>
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
          背景：处置区、主动待办、任务树（统筹在处理）
        </summary>
        {bgEverOpen && (
        <div className="pb-3">
          <DispositionCards snap={snap} bots={bots} chiefCn={displayName(chiefName)} />
          <div className="pb-3">
            <OrcaStatusCard snap={snap} />
          </div>
          <InfraTodoSection snap={snap} onGoDecision={onGoDecision} />
          <section aria-label="任务树" className="grp mb-3 px-2 py-2.5">
            <TaskTree snap={snap} onOpenTask={onOpenTask} />
          </section>
        </div>
        )}
      </details>
        {!anyShown && (
          <div className="py-12 text-center">
            <p role="status" className="text-[15px] text-[var(--dim)]">
              {q || bucket !== "all" || ownerFilter
                ? "当前筛选没有符合的任务。"
                : snap.dataStatus?.tasksNote
                  ? `${snap.dataStatus.tasksNote}——所以这里看不到任务，不等于现在没活干。`
                  : snap.dataStatus?.ageSec == null
                    ? "这里没有任务。还没接上数据时这里为空，不等于没活——回总览看顶部说明，或在仓库根跑 npm run doctor 看怎么接。"
                    : "这里没有任务。"}
            </p>
            {(q || bucket !== "all" || ownerFilter) && (
              <button
                type="button"
                aria-label="清除任务搜索、状态和负责人筛选"
                onClick={() => { setQuery(""); setBucket("all"); setOwnerFilter(""); }}
                className="mt-2 min-h-[48px] rounded-full bg-[var(--surface)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
      </div>
      </>}
    </div>
  );
}
