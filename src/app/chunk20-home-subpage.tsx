// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 5999–6755 行。
import { type Bot, type InboxMessage, LINES, openGates, ORCA_TASK_INITIAL, orcaDecisionKey, orcaGateDecided, type Panel, prefersReducedMotion, type RoomListItem, type RoomRef, type Snapshot, type Task, taskGroup, TOP_CARD_INITIAL, useDecisionsCtx, useListLimit, useNow, usePrefsCtx, waitedLong, waitingDecisionCount } from "./index";
import { api, createPortal, type ReactNode, useEffect, useId, useMutation, useQuery, useQueryClient, useRef, useState } from "./externals";
import { ChatHomeTop } from "./chat-home-top";
import { ChatHomeBottom } from "./chat-home-bottom";

// Phone section fold: on the phone each deep section （导图/六线/Orca/Git/
// 制度/正在做） is its own tappable 板块 — header row always visible with
// its key number, body opens in place. Desktop keeps everything open.
// Home-only subpages: browsing the detail must not extend the conversation list.
export function HomeSubpage({ title, onClose, children, nested = false, dirty=false }: { title: string; onClose: () => void; children: ReactNode; nested?: boolean; dirty?:boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const backRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const dirtyRef=useRef(dirty);dirtyRef.current=dirty;
  const marker=useId(); const closing=useRef(false); const mounted=useRef(false);
  const requestClose=()=>{if(closing.current)return;if(dirtyRef.current&&!window.confirm("有未保存的修改。返回后保留草稿，确定离开？"))return;closing.current=true;if(history.state?.consoleDetail===marker)history.back();else closeRef.current();};
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    mounted.current=true; closing.current=false;
    const previous=history.state; if(previous?.consoleDetail!==marker)history.pushState({...previous,consoleDetail:marker},"");
    const pages=()=>Array.from(document.querySelectorAll<HTMLElement>("[data-home-subpage]"));
    if(ref.current)ref.current.style.zIndex=String(45+Math.min(4,pages().indexOf(ref.current)));
    const isTop=()=>pages().at(-1)===ref.current;
    const pop=(e:PopStateEvent)=>{if(!isTop()||e.state?.consoleDetail===marker)return;if(!closing.current&&document.querySelector('[aria-modal="true"]:not([data-home-subpage])')){history.pushState({...e.state,consoleDetail:marker},"");return;}if(!closing.current&&dirtyRef.current&&!window.confirm("有未保存的修改。返回后保留草稿，确定离开？")){history.pushState({...e.state,consoleDetail:marker},"");return;}closing.current=true;closeRef.current();};
    window.addEventListener("popstate",pop);
    if(!prefersReducedMotion())ref.current?.animate([{opacity:.7,transform:"translateX(12px)"},{opacity:1,transform:"translateX(0)"}],{duration:160,easing:"ease-out"});
    backRef.current?.focus({ preventScroll: true });
    const handle = (e: KeyboardEvent) => {
      if (e.defaultPrevented || !isTop()) return;
      if (document.querySelector('[aria-modal="true"]:not([data-home-subpage])')) return;
      if (e.key === "Escape") {
        e.preventDefault();
        requestClose();
        return;
      }
      if (e.key !== "Tab") return;
      const container = ref.current;
      if (!container) return;
      const focusable = Array.from(container.querySelectorAll<HTMLElement>(
        'a[href],area[href],button,input,select,textarea,iframe,object,embed,summary,[contenteditable="true"],[tabindex]',
      )).filter((el) => el.tabIndex >= 0 && !el.matches(":disabled") &&
        !el.closest('[inert],[aria-hidden="true"]') && el.getClientRects().length > 0 &&
        getComputedStyle(el).visibility !== "hidden");
      // Match browser order: positive tabindex first, then tabindex=0 in DOM order.
      focusable.sort((a, b) => {
        if (a.tabIndex > 0 && b.tabIndex > 0) return a.tabIndex - b.tabIndex;
        if (a.tabIndex > 0) return -1;
        if (b.tabIndex > 0) return 1;
        return 0;
      });
      if (focusable.length === 0) {
        e.preventDefault();
        container.focus({ preventScroll: true });
        return;
      }
      const active = document.activeElement as HTMLElement | null;
      const index = active ? focusable.indexOf(active) : -1;
      const nextIndex = e.shiftKey
        ? index <= 0 ? focusable.length - 1 : index - 1
        : index < 0 || index >= focusable.length - 1 ? 0 : index + 1;
      e.preventDefault();
      focusable[nextIndex].focus({ preventScroll: true });
    };
    document.addEventListener("keydown", handle);
    return () => {
      document.removeEventListener("keydown", handle);
      window.removeEventListener("popstate",pop);
      mounted.current=false;queueMicrotask(()=>{if(!mounted.current&&history.state?.consoleDetail===marker)history.back()});
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, [nested,marker]);
  return createPortal(
    <div ref={ref} data-home-subpage={nested ? "1" : "0"} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title} style={{position:"fixed", inset:0, height:"100dvh", maxHeight:"none", maxWidth:"none", borderRadius:0, overflow:"hidden", zIndex:nested ? 46 : 45, background:"var(--bg)", color:"var(--text)", display:"flex", flexDirection:"column", overscrollBehavior:"contain", paddingTop:"env(safe-area-inset-top)"}}>
      <header style={{flexShrink:0, display:"grid", gridTemplateColumns:"48px minmax(0,1fr) 48px", alignItems:"center", minHeight:52, borderBottom:"1px solid var(--border)", background:"var(--surface)"}}>
        <button ref={backRef} type="button" aria-label={`返回${title}的上一级`} onClick={requestClose} style={{height:48, width:48, display:"grid", placeItems:"center"}}><span aria-hidden="true" style={{fontSize:30,lineHeight:1}}>‹</span></button>
        <h1 style={{textAlign:"center", fontSize:17, fontWeight:600, overflow:"hidden", textOverflow:"ellipsis", whiteSpace:"nowrap"}}>{title}</h1>
        <span />
      </header>
      <div style={{flex:"1 1 auto", minHeight:0, overflowY:"auto", overscrollBehavior:"contain", paddingBottom:"env(safe-area-inset-bottom)"}}>
        <div className="space-y-3" style={{maxWidth:768, margin:"0 auto", padding:"12px 16px 24px"}}>{children}</div>
      </div>
    </div>, document.body
  );
}
export function HomePageRow({title, value, onClick}: {title:string; value?:string; onClick:()=>void}) {
  return <button type="button" onClick={onClick} aria-haspopup="dialog" aria-label={value ? `${title}：${value}` : title} style={{display:"flex", alignItems:"center", width:"100%", minHeight:52, gap:10, padding:"10px 14px", textAlign:"left", background:"var(--surface)", color:"var(--text)"}}>
    <span style={{fontSize:15,fontWeight:600,flexShrink:0}}>{title}</span><span style={{minWidth:0,flex:1,textAlign:"right",fontSize:13,color:"var(--dim)",overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}>{value}</span><span aria-hidden="true" style={{fontSize:21,color:"var(--faint)",flexShrink:0}}>›</span>
  </button>;
}
export function MobileFold({ id, title, value, open, onToggle, children }: { id:string; title:string; value:string; open:boolean; onToggle:()=>void; children:ReactNode }) {
  return <section id={id} aria-label={title} style={{borderBottom:"1px solid var(--border)"}}>
    <HomePageRow title={title} value={value} onClick={onToggle} />
    {open && <HomeSubpage title={title} onClose={onToggle} nested>{children}</HomeSubpage>}
  </section>;
}

// Message queue at a glance on the chat home: latest entries with their
// true state （已入队/已投递/失败）, including file-side history folded in
// from messages.jsonl. Failed entries can be resent right here.
export function QueueStrip() {
  const queryClient = useQueryClient();
  const queueQ = useQuery({
    queryKey: ["queue"],
    queryFn: () => api.getQueue({ status: "", limit: 60 }),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const retry = useMutation({
    mutationFn: (id: string) => api.retryQueue({ id }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["queue"] }),
  });
  const entries = queueQ.data?.entries ?? [];
  const [open, setOpen] = useState(false);
  // 重试读取丢焦修复（21批）：两钮去 disabled 改 aria-busy+同步守卫防连点重复请求；
  // 读取期错误段/横幅保持挂载焦点留钮，成功后其卸载则焦点落计数行，不落 BODY。
  // pending 只由用户点重试置位，后台轮询成功不抢焦；失败清 pending，焦点留重试钮。
  // 无数据时 refetch 会把 status 打回 pending（isError 变 false），靠此记忆保持错误段挂载。
  const [queueReadFailed, setQueueReadFailed] = useState(false);
  useEffect(() => {
    if (queueQ.isError) setQueueReadFailed(true);
    else if (queueQ.isSuccess) setQueueReadFailed(false);
  }, [queueQ.isError, queueQ.isSuccess]);
  const retryReadInFlight = useRef(false);
  const retryReadFocusPending = useRef(false);
  const queueSummaryRef = useRef<HTMLParagraphElement>(null);
  const retryRead = () => {
    retryReadFocusPending.current = true;
    if (retryReadInFlight.current || queueQ.isFetching) return;
    retryReadInFlight.current = true;
    void queueQ.refetch().finally(() => { retryReadInFlight.current = false; });
  };
  useEffect(() => {
    if (!retryReadFocusPending.current || queueQ.isFetching) return;
    if (queueQ.isSuccess) {
      retryReadFocusPending.current = false;
      queueSummaryRef.current?.focus({ preventScroll: true });
    } else if (queueQ.isError) {
      retryReadFocusPending.current = false;
    }
  }, [queueQ.isSuccess, queueQ.isError, queueQ.isFetching, queueQ.data]);
  const countSummary = `在跑 ${queueQ.data?.running ?? 0} · 排队 ${queueQ.data?.queued ?? 0}${(queueQ.data?.failed ?? 0) > 0 ? ` · 失败 ${queueQ.data?.failed}` : ""}`;
  const summary = queueQ.data
    ? `${countSummary}${queueQ.isError ? " · 更新失败" : ""}`
    : queueQ.isFetching
      ? "读取中…"
      : queueQ.isError
        ? "读取失败"
        : "读取中…";
  if (queueQ.isSuccess && entries.length === 0 && !open) return null;
  const latest = entries.slice(0, 3);
  
  return (
    <section aria-label="消息队列" style={{borderBottom:"1px solid var(--border)"}}>
      <HomePageRow title="消息队列" value={summary} onClick={() => setOpen(true)} />
      {open && <HomeSubpage title="消息队列" onClose={() => setOpen(false)}>
      {!queueQ.data ? queueQ.isError || queueReadFailed ? (
        <div className="space-y-3">
          <p role="alert" className="text-sm text-[var(--red)]">消息队列读取失败，无法确认当前状态。</p>
          <button type="button" onClick={retryRead} aria-busy={queueQ.isFetching || undefined} className={`min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 text-sm font-medium text-[var(--text)] ${queueQ.isFetching ? "opacity-50" : ""}`}>重试读取</button>
        </div>
      ) : queueQ.isFetching || queueQ.isPending ? (
        <p role="status" className="text-sm text-[var(--dim)]">正在读取消息队列…</p>
      ) : null : <>
      {queueQ.isError && <div role="alert" className="space-y-2 text-sm text-[var(--red)]">
        <p>更新失败，以下为最近一次读取的队列状态。</p>
        <button type="button" onClick={retryRead} aria-busy={queueQ.isFetching || undefined} className={`min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 text-sm font-medium text-[var(--text)] ${queueQ.isFetching ? "opacity-50" : ""}`}>重试读取</button>
      </div>}
      <p ref={queueSummaryRef} tabIndex={-1} className="text-sm text-[var(--dim)]">在跑 {queueQ.data.running ?? 0} · 排队中 {queueQ.data.queued ?? 0} · 已暂停 {queueQ.data.paused ?? 0} · 失败 {queueQ.data.failed ?? 0}</p>
      {latest.length === 0 ? <p className="py-4 text-sm text-[var(--dim)]">暂无消息队列记录。</p> : <div className="grp grp-divide">
        {latest.map((e) => (
          <p key={e.id} className="flex flex-wrap items-center gap-2 px-4 py-3 text-[14px] leading-5 text-[var(--dim)]">
            <span className="min-w-0 flex-1 break-words">
              {e.from} → {e.to}「{e.text}」
            </span>
            <span
              className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${
                e.status === "delivered"
                  ? "bg-[var(--surface-alt)] text-[var(--dim)]"
                  : e.status === "failed"
                    ? "bg-[var(--surface-alt)] text-[var(--red)]"
                    : "bg-[var(--accent)] text-[var(--on-accent)]"
              }`}
            >
              {e.status === "delivered" ? "已投递" : e.status === "failed" ? "待核对" : e.status === "paused" ? "已暂停" : e.status === "cancelled" ? "已取消" : "排队中"}
            </span>
            {(e.status === "failed" ||
              (e.status === "queued" && waitedLong(e.updatedAt))) && (
              <button
                type="button"
                aria-label={e.status === "failed" ? `重发队列消息给${e.to}` : `催投递给${e.to}的队列消息`}
                disabled={retry.isPending}
                onClick={() => retry.mutate(e.id)}
                className="flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3 py-1 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
              >
                {e.status === "failed" ? "重发" : "催投递"}
              </button>
            )}
          </p>
        ))}
      </div>}
      </>}
      </HomeSubpage>}
    </section>
  );
}// ChatHome 本体拆分：body 段 + 上下两块视图，局部变量经 s 袋子传递，呈现不变。
function useChatHomeBody(__bag: any) {
const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden, cardHidden, decided, justDecided } =
    useDecisionsCtx();
  const gates = openGates(__bag.snap.tasks, cardHidden);
  const waiting = waitingDecisionCount(__bag.snap, decidedHidden, decided, now);
  // 手机 orca 卡限量（加速前端26）：待定卡初始10、任务卡沿首看5，
  // 显示更多增量展开。先筛可见件再限量（26返工）：本地已决定隐藏件
  // 不占名额、不入页脚共N，与标题等待数同口径；刚点件保留已定+撤销卡。
  const orcaOpenGates = __bag.snap.orca.gates.filter(
    (g) =>
      g.status !== "resolved" &&
      (justDecided[orcaDecisionKey(g.id)] ||
        !orcaGateDecided(g, decidedHidden)),
  );
  const orcaGateList = useListLimit(orcaOpenGates.length, TOP_CARD_INITIAL);
  const orcaTaskList = useListLimit(__bag.snap.orca.tasks.length, ORCA_TASK_INITIAL);
  const running = __bag.snap.tasks.filter((t) => taskGroup(t, now) === "running");
  const stuck = __bag.snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  const verify = __bag.snap.tasks.filter((t) => t.status === "VERIFYING");
  const done = __bag.snap.tasks.filter((t) => t.status === "DONE").length;
  const latest = __bag.snap.messages
    .filter((m) => !m.taskId.startsWith("inbox:") && m.from !== "我")
    .slice(0, 8);
  // Two plain lines only: progress, then what needs her / what's moving.
  // Every count here is the same source the lists below use.
  const summaryLine = [
    running.length > 0
      ? `${running.length} 件正在做`
      : __bag.runningPeople > 0
        ? `${__bag.runningPeople} 个人在忙`
        : "现在没人在做事",
    ...(verify.length > 0 ? [`${verify.length} 件等验收`] : []),
    ...(stuck.length > 0 ? [`${stuck.length} 件可能卡住`] : []),
  ].join(" · ");
  const donePct =
    __bag.snap.tasks.length > 0 ? Math.round((done / __bag.snap.tasks.length) * 100) : 0;
  // Her control space first: three big actions on the first screen
  // （派活 / 待我定 / 快捷）. Everything the old eight small tiles did
  // lives inside 快捷， one tap away, instead of eating two rows.
  const [quickOpen, setQuickOpen] = useState(false);
  const quickBtnRef = useRef<HTMLButtonElement>(null);
  const [homeDetail, setHomeDetail] = useState<"reminder" | "capabilities" | null>(null);
  const [openSections, setOpenSections] = useState<Set<string>>(new Set());
  const toggleSection = (id: string) => setOpenSections(prev => prev.has(id) ? new Set() : new Set([id]));
  const closeHomeDetail = () => { setOpenSections(new Set()); setHomeDetail(null); };
  const jumpTo = (id: string) => { setHomeDetail("capabilities"); setOpenSections(new Set([id])); };
  // 参考图二三四（2026-12-15）：总览首页先给全局状态/当前项目/
  // 需要你处理/全局输入/实时研发动态，数全是真任务算的：项目进度
  // 按该线已做完件数÷总件数，不编百分比；并行小卡进度条同口径。
  const lineNameOf = (id: string) =>
    LINES.find((l) => l.id === id)?.name ??
    (/[\u4e00-\u9fff]/.test(id) ? id : "未分线的活");
  const projectMap = new Map<string, { done: number; total: number }>();
  for (const t of __bag.snap.tasks) {
    const key = t.line || "";
    const cur = projectMap.get(key) ?? { done: 0, total: 0 };
    cur.total += 1;
    if (t.status === "DONE") cur.done += 1;
    projectMap.set(key, cur);
  }
  const overviewProjects = [...projectMap.entries()]
    .map(([id, v]) => ({
      name: lineNameOf(id),
      done: v.done,
      total: v.total,
      pct: v.total > 0 ? Math.round((v.done / v.total) * 100) : 0,
    }))
    .sort((a, b) => b.total - a.total)
    .slice(0, 2);
  const firstGate = gates[0];
  return { now, displayName, decidedHidden, cardHidden, decided, justDecided, gates, waiting, orcaOpenGates, orcaGateList, orcaTaskList, running, stuck, verify, done, latest, summaryLine, donePct, quickOpen, setQuickOpen, quickBtnRef, homeDetail, setHomeDetail, openSections, setOpenSections, toggleSection, closeHomeDetail, jumpTo, lineNameOf, projectMap, overviewProjects, firstGate };
}
export function ChatHome({
  snap,
  bots,
  chief,
  fnOrder,
  rooms,
  chiefUnreplied,
  onOpenRoom,
  chiefName,
  runningPeople,
  source,
  heartbeatAge,
  inboxMessages,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
  onTalkTask,
  onBot,
  onGoDecision,
  onGoTasks,
  onGoGroup,
  onGoAgents,
  onQuickAsk,
  onCompose,
  onChiefChat,
  onGoPanel,
  onRefresh,
}: {
  snap: Snapshot;
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  rooms: RoomListItem[];
  chiefUnreplied: number;
  onOpenRoom: (room: RoomRef) => void;
  chiefName: string;
  runningPeople: number;
  source: string;
  heartbeatAge: number | null;
  inboxMessages: InboxMessage[];
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onBot: (name: string) => void;
  onGoDecision: () => void;
  onGoTasks: () => void;
  onGoGroup: () => void;
  onGoAgents: () => void;
  onQuickAsk: (text: string) => void;
  onCompose: (text: string) => void;
  onChiefChat: () => void;
  onGoPanel: (panel: Panel) => void;
  onRefresh: () => void;
}) {
  const s: any = { snap, bots, chief, fnOrder, rooms, chiefUnreplied, onOpenRoom, chiefName, runningPeople, source, heartbeatAge, inboxMessages, onChooseDecision, onUndoDecision, onWriteOwn, onOpenTask, onTalkTask, onBot, onGoDecision, onGoTasks, onGoGroup, onGoAgents, onQuickAsk, onCompose, onChiefChat, onGoPanel, onRefresh };
  Object.assign(s, useChatHomeBody(s));
  return (
    <div className="space-y-2">
      <ChatHomeTop s={s} />
      <ChatHomeBottom s={s} />
    </div>
  );
}
