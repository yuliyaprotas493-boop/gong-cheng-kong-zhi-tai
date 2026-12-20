// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 2641–3010 行。
import { ageText, BOARD_ORDER, type Bot, clockText, DispositionCards, Icon, ICON, ListMoreFooter, OrcaStatusCard, parseTime, plainTaskSentence, plainTaskTitle, type Snapshot, type Status, STATUS_LABEL, StatusDot, type Task, taskStale, tasksUnwiredOf, TaskTree, useDecisionsCtx, useListLimit, useNow, usePrefsCtx, waitingDecisionCount } from "./index";
import { focusWithUnmountFallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "./externals";

// ---------- Orca composition (≥60%): worktree cards, pane tabs, ----------
// ---------- orchestration, decision gates ----------
// Layout language follows Orca (worktree sidebar + status dots, pane tabs
// for terminal/diff/browser, orchestration Run/Task/decision gates,
// pinned + waiting-on-you). On a phone the split panes become single-
// column tab switches. Fields Orca has not fed yet （分支/worktree/diff/
// 预览） read 数据源未接 — never invented. Retained own 35%: budget,
// thinking routes, two-way 传话， rice-yellow + white.

export const waitingLabel = (t: Task, now: number): string =>
  taskStale(t, now)
    ? "可能卡住"
    : t.status === "待拍板"
      ? "等你拍板"
      : t.status === "VERIFYING"
        ? "等验收"
        : t.status === "停滞/待输入"
          ? "停住等补充"
          : STATUS_LABEL[t.status];

export function OrcaSourceLine({ snap }: { snap: Snapshot }) {
  const now = useNow(60000);
  const readMs = parseTime(snap.orca.readAt);
  const age = readMs !== null ? now - readMs : null;
  const expired = age !== null && age > 30 * 60 * 1000;
  const live = snap.orca.connected && !expired && snap.orca.serverRunning === true;
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-[var(--dim)]">
      <span
        aria-hidden="true"
        className="h-2 w-2 shrink-0 rounded-full"
        style={{ background: live ? "var(--green)" : "var(--faint)" }}
      />
      <span className={expired ? "text-[var(--faint)]" : ""}>
        
        {!snap.orca.connected
          ? " · 分支、工作间、改动、预览暂无"
          : expired
            ? ` · 数据已过期（停在 ${clockText(snap.orca.readAt)}，${ageText(age ?? 0)}），暂未运行`
            : ` · Orca 已连接，里面有 ${snap.orca.tasks.length} 件活（聊天页能看）${age !== null ? ` · 数据 ${ageText(age)}` : ""}`}
      </span>
    </p>
  );
}

export function TaskCard({
  snap,
  t,
  now,
  pinned,
  decided,
  onOpen,
  onPin,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  pinned: boolean;
  decided?: boolean;
  onOpen: (t: Task) => void;
  onPin: (t: Task) => void;
}) {
  const stale = taskStale(t, now);
  const waiting = (t.status === "待拍板" && !decided) || t.status === "VERIFYING" || stale;
  const lastMs = parseTime(t.lastActivityAt);
  void snap;
  return (
    <div className="obs-item flex items-stretch gap-1 rounded-[24px] bg-[var(--surface)] px-2">
      <button
        type="button"
        aria-label={`打开任务 ${plainTaskTitle(t)}`}
        onClick={() => onOpen(t)}
        className="flex min-h-[56px] min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2 py-2 text-left hover:bg-[var(--surface-alt)]"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
            {plainTaskTitle(t)}
          </span>
          <span className="block truncate text-sm leading-5 text-[var(--dim)]">
            {decided
              ? "你已经定了，等总指挥往下派。"
              : plainTaskSentence(t, now)}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span
            className={`block rounded-full px-2 py-0.5 text-xs font-medium ${
              waiting
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            {decided ? "已定" : waitingLabel(t, now)}
          </span>
          {lastMs !== null && (
            <span className="mt-0.5 block text-xs tabular-nums text-[var(--faint)]">
              {ageText(now - lastMs)}
            </span>
          )}
        </span>
      </button>
      <button
        type="button"
        aria-label={pinned ? `取消置顶任务 ${plainTaskTitle(t)}` : `置顶任务 ${plainTaskTitle(t)}`}
        aria-pressed={pinned}
        onClick={() => onPin(t)}
        className={`grid w-11 shrink-0 place-items-center rounded-xl ${
          pinned ? "bg-[var(--accent)] text-[var(--on-accent)]" : "text-[var(--faint)] hover:bg-[var(--surface-alt)]"
        }`}
      >
        <Icon d={ICON.pin} size={17} />
      </button>
    </div>
  );
}

export const PINNED_TASKS_KEY = "u05-pinned-tasks";
export function usePinnedTasks(): [Set<string>, (t: Task) => void] {
  const [pinned, setPinned] = useState<Set<string>>(() => {
    try {
      const raw = localStorage.getItem(PINNED_TASKS_KEY);
      const list = raw ? (JSON.parse(raw) as unknown) : [];
      return new Set(Array.isArray(list) ? list.filter((x): x is string => typeof x === "string") : []);
    } catch {
      return new Set();
    }
  });
  const toggle = (t: Task) =>
    setPinned((cur) => {
      const next = new Set(cur);
      if (next.has(t.id)) next.delete(t.id);
      else next.add(t.id);
      try {
        localStorage.setItem(PINNED_TASKS_KEY, JSON.stringify([...next]));
      } catch {
        // storage unavailable: pin still holds for this session
      }
      return next;
    });
  return [pinned, toggle];
}

export function TasksPage({
  snap,
  bots,
  chiefName,
  onOpenTask,
  onDecision,
}: {
  snap: Snapshot;
  bots: Bot[];
  chiefName: string;
  onOpenTask: (t: Task) => void;
  onDecision: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [filter, setFilter] = useState<Status | "">("");
  const [query, setQuery] = useState("");
  const [showDone, setShowDone] = useState(false);
  // 已完成展开/收起是两颗不同位置的钮，互换卸载时焦点掉 body（真渲染13
  // 768/1280 实测）：动作前置标记，换钮后把焦点接到新钮。
  const doneBtnRef = useRef<HTMLButtonElement>(null);
  const doneFocusPendingRef = useRef(false);
  useLayoutEffect(() => {
    if (!doneFocusPendingRef.current) return;
    doneFocusPendingRef.current = false;
    // 新钮随后又卸载（数据刷新）时走兜底链（真渲染14）。
    if (doneBtnRef.current) focusWithUnmountFallback(doneBtnRef.current);
  }, [showDone]);
  const [pinned, togglePin] = usePinnedTasks();
  const counts = useMemo(() => {
    const c = new Map<Status, number>();
    for (const t of snap.tasks) c.set(t.status, (c.get(t.status) ?? 0) + 1);
    return c;
  }, [snap.tasks]);
  const done = counts.get("DONE") ?? 0;
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const gates = waitingDecisionCount(snap, decidedHidden, decided, now);
  const running = snap.tasks.filter((t) => t.status === "RUNNING" && !taskStale(t, now)).length;
  const stuck =
    (counts.get("停滞/待输入") ?? 0) +
    (counts.get("BLOCKED") ?? 0) +
    (counts.get("FAILED") ?? 0) +
    snap.tasks.filter((t) => taskStale(t, now)).length;
  const q = query.trim().toLowerCase();
  const hasActiveFilter = filter !== "" || q !== "";
  const matches = (t: Task) =>
    (!filter ||
      (filter === "待拍板"
        ? t.status === "待拍板" && !decidedHidden.has(t.id)
        : t.status === filter)) &&
    (!q || `${t.id} ${t.title} ${t.owner} ${t.branch} ${t.worktree}`.toLowerCase().includes(q));
  const sortTasks = (list: Task[]) =>
    [...list].sort((a, b) => {
      const pa = pinned.has(a.id) ? 0 : 1;
      const pb = pinned.has(b.id) ? 0 : 1;
      if (pa !== pb) return pa - pb;
      const sa = BOARD_ORDER.indexOf(a.status);
      const sb = BOARD_ORDER.indexOf(b.status);
      if (sa !== sb) return sa - sb;
      return (parseTime(b.lastActivityAt) ?? 0) - (parseTime(a.lastActivityAt) ?? 0);
    });
  const pinnedList = sortTasks(snap.tasks.filter((t) => pinned.has(t.id) && matches(t)));
  const rest = sortTasks(snap.tasks.filter((t) => !pinned.has(t.id) && matches(t)));
  const activeList = rest.filter((t) => t.status !== "DONE");
  const doneList = rest.filter((t) => t.status === "DONE");
  // 性能（加速前端37）：置顶段同款限量 initial=20（承加速前端29/30）。
  // pinnedList 已先经置顶分流/搜索/状态筛选/排序，页脚 total=筛选后
  // 置顶数，置顶段标题计数仍全量不藏件；筛选/搜索一变复位展开态。
  const pinnedBoardList = useListLimit(pinnedList.length);
  const resetPinnedBoard = pinnedBoardList.reset;
  // 性能（加速前端29）：桌面看板未完成件先经搜索/状态筛选/排序再限量
  // initial=20（桌面口径同任务树/决策页），标题与筛选牌计数仍全量；
  // 筛选/搜索一变复位展开态，不沿用旧筛选的展开件数（加速前端26）。
  const activeBoardList = useListLimit(activeList.length);
  const resetActiveBoard = activeBoardList.reset;
  // 性能（加速前端30）：已完成段同款限量 initial=20。doneList 已先经
  // 搜索/状态筛选/排序/置顶分流，页脚 total=筛选后未置顶 DONE 数
  // （置顶 DONE 在置顶段另列）；标题「做完 M 件」与筛选牌计数仍全量。
  // 筛选/搜索一变复位展开态；「展开/收起已完成」只管整段显隐，
  // 页脚只在展开态出现，收起整段时一并复位件数。
  const doneBoardList = useListLimit(doneList.length);
  const resetDoneBoard = doneBoardList.reset;
  useEffect(() => { resetPinnedBoard(); resetActiveBoard(); resetDoneBoard(); }, [filter, query, resetPinnedBoard, resetActiveBoard, resetDoneBoard]);
  const card = (t: Task) => (
    <TaskCard
      key={t.id}
      snap={snap}
      t={t}
      now={now}
      pinned={pinned.has(t.id)}
      decided={decidedHidden.has(t.id)}
      onOpen={onOpenTask}
      onPin={togglePin}
    />
  );

  return (
    <div>
      <div className="mb-3">
        <OrcaStatusCard snap={snap} />
      </div>
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-[15px] leading-6 text-[var(--text)]">
        <span className="tabular-nums">
          {tasksUnwiredOf(snap) ? "任务还没接通新数据，空着不等于没活干" : `共 ${snap.tasks.length} 件 · 做完 ${done} 件`}
        </span>
        <span
          className="h-1 min-w-16 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
          role="img"
          aria-label={`做完 ${done} 件，一共 ${snap.tasks.length} 件`}
        >
          <span
            className="bar-fill block h-full rounded-full bg-[var(--accent)]"
            style={{
              width: `${snap.tasks.length > 0 ? Math.round((done / snap.tasks.length) * 100) : 0}%`,
            }}
          />
        </span>
        <button
          type="button"
          onClick={onDecision}
          aria-label="打开沟通"
          className="flex min-h-[48px] items-center rounded-full px-2 font-medium text-[var(--accent)] hover:bg-[var(--surface-alt)]"
        >
          {gates} 件等你拍板
        </button>
        <span className="text-sm text-[var(--dim)]">
          {tasksUnwiredOf(snap) ? "正在做几件还看不到（任务未接通）" : `${running} 件正在做 · ${stuck} 件停滞或等前置`}
        </span>
      </p>
      <div className="mt-2"><DispositionCards snap={snap} bots={bots} chiefCn={displayName(chiefName)} /></div>
      <section aria-label="任务树" className="grp mb-3 mt-2 px-2 py-2.5">
        <TaskTree snap={snap} onOpenTask={onOpenTask} />
      </section>
      <div className="relative mt-1.5">
        <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]">
          <Icon d={ICON.search} size={16} />
        </span>
        <input
          type="search"
          aria-label="找任务"
          placeholder="找任务，或找负责的人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="w-full rounded-[20px] bg-[var(--surface)] py-2.5 pl-9 pr-3 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)] md:text-sm"
        />
      </div>
      <div className="sticky top-0 z-10 mt-1.5 flex flex-wrap gap-1.5 bg-[var(--bg)] py-1.5">
        <button
          type="button"
          aria-pressed={filter === ""}
          onClick={() => setFilter("")}
          className={`min-h-[44px] shrink-0 whitespace-nowrap rounded-full px-3.5 py-1.5 text-sm font-medium ${
            filter === "" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {tasksUnwiredOf(snap) ? "未做完（未接通）" : `未做完 ${snap.tasks.length - done}`}
        </button>
        {BOARD_ORDER.filter((s) => (s === "待拍板" ? gates : counts.get(s) ?? 0) > 0).map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={filter === s}
            onClick={() => setFilter(filter === s ? "" : s)}
            className={`flex min-h-[44px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3.5 py-1.5 text-sm font-medium ${
              filter === s ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            <StatusDot status={s} />
            {STATUS_LABEL[s]} {s === "待拍板" ? gates : counts.get(s)}
          </button>
        ))}
      </div>

      {pinnedList.length > 0 && (
        <section aria-label="置顶任务" className="mt-2">
          <h3 className="text-sm font-semibold text-[var(--dim)]">
            置顶 <span className="font-normal tabular-nums text-[var(--faint)]">{pinnedList.length}</span>
          </h3>
          <div className="mt-2 space-y-1.5">{pinnedList.slice(0, pinnedBoardList.limit).map(card)}</div>
          <ListMoreFooter label="置顶任务" total={pinnedList.length} list={pinnedBoardList} />
        </section>
      )}
      <section aria-label="任务列表" className="mt-3">
        <div className="space-y-1.5">{activeList.slice(0, activeBoardList.limit).map(card)}</div>
        <ListMoreFooter label="任务看板" total={activeList.length} list={activeBoardList} />
        {activeList.length === 0 && pinnedList.length === 0 && doneList.length === 0 && (
          <div className="py-12 text-center">
            <p role="status" className="text-sm text-[var(--dim)]">
              {hasActiveFilter ? "当前筛选没有符合的任务。" : snap.dataStatus?.tasksNote ? `${snap.dataStatus.tasksNote}——这里看不到任务，不等于现在没活干。` : "没有符合的任务。"}
            </p>
            {hasActiveFilter && (
              <button
                type="button"
                aria-label="清除任务搜索和状态筛选"
                onClick={() => { setQuery(""); setFilter(""); }}
                className="mt-2 min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
        {doneList.length > 0 &&
          (filter === "DONE" || showDone ? (
            <>
              <div className="mt-2 space-y-1.5">{doneList.slice(0, doneBoardList.limit).map(card)}</div>
              <ListMoreFooter label="已完成任务" total={doneList.length} list={doneBoardList} />
            </>
          ) : (
            <button
              ref={doneBtnRef}
              type="button"
              aria-expanded={false}
              onClick={() => { doneFocusPendingRef.current = true; resetDoneBoard(); setShowDone(true); }}
              className="mt-3 flex min-h-[44px] w-full items-center justify-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-sm font-medium text-[var(--dim)]"
            >
              已完成 {doneList.length} 个，展开
              <span aria-hidden="true">▾</span>
            </button>
          ))}
        {showDone && filter !== "DONE" && doneList.length > 0 && (
          <button
            ref={doneBtnRef}
            type="button"
            aria-expanded={true}
            onClick={() => { doneFocusPendingRef.current = true; setShowDone(false); resetDoneBoard(); }}
            className="mt-3 flex min-h-[44px] w-full items-center justify-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-sm font-medium text-[var(--dim)]"
          >
            收起已完成
            <span aria-hidden="true">▴</span>
          </button>
        )}
      </section>
    </div>
  );
}