// 按页懒拆（2026-12-18 工部大规模25）：群聊/单聊详情 RoomView 与
// 交接卡 HandoffFold、离线发件箱/草稿从 App.tsx 抽出，点开房间才下载
// 本 chunk，首屏总览主包不背。共享小件由 App 注入 deps（context 传给
// 内部组件），面板逻辑与 UI 原样，未改文案与样式。
import { createContext, useContext, useEffect, useRef, useState, type ComponentType, type Context } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS } from "../api";
import { returnFocusFromCollapse, returnFocusIfInside } from "../focusCollapse";
type Bot = any;
type Snapshot = any;
type RoomRef = any;
type RoomMemberInput = any;
type RoomData = any;
type RoomMsg = any;
export type RoomDeps = {
  Avatar: ComponentType<any>;
  BottomSheet: ComponentType<any>;
  ChatBubble: ComponentType<any>;
  ChatTimeDivider: ComponentType<any>;
  ICON: any;
  Icon: ComponentType<any>;
  MsgActionsContext: Context<Record<string, any>>;
  STATUS_LABEL: any;
  cleanRecordText: any;
  clockText: any;
  clusterGroups: any;
  fnLabel: any;
  memberInput: any;
  newRoomMsgId: any;
  plainTaskTitle: any;
  platformTag: any;
  showTimeDivider: any;
  singleRoomRef: any;
  usePrefsCtx: any;
  useStickToBottom: any;
  waitedLong: any;
};
const DepsCtx = createContext<RoomDeps>(null as unknown as RoomDeps);
const useDeps = () => useContext(DepsCtx);

// Independent-session handoff (CrewVela design, MIT): implementer ->
// reviewer card with goal/done/files/open questions/evidence/next step,
// sent through the real message queue, recorded with accept/return/
// revoke status; review findings can be sent back the same way.
function HandoffFoldInner({
  roomRef,
  members,
  chiefCn,
}: {
  roomRef: RoomRef;
  members: RoomMemberInput[];
  chiefCn: string;
}) {
  const {BottomSheet,clockText,newRoomMsgId}=useDeps();
  const queryClient = useQueryClient();
  const [section,setSection]=useState("history");
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [goal, setGoal] = useState("");
  const [done, setDone] = useState("");
  const [files, setFiles] = useState("");
  const [openQ, setOpenQ] = useState("");
  const [evidence, setEvidence] = useState("");
  const [nextStep, setNextStep] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const handoffsQ = useQuery({
    queryKey: ["handoffs", roomRef.id],
    queryFn: () => api.listHandoffs({ roomId: roomRef.id, limit: 40 }),
  });
  const handoffs = handoffsQ.data?.handoffs ?? [];
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["handoffs", roomRef.id] });
    queryClient.invalidateQueries({ queryKey: ["queue"] });
  };
  const create = useMutation({
    mutationFn: (kind: "handoff" | "review-return") =>
      api.createHandoff({
        id: `ho-${newRoomMsgId()}`,
        roomId: roomRef.id,
        fromCn: kind === "review-return" ? toCn : fromCn,
        toCn: kind === "review-return" ? fromCn : toCn,
        goal: goal.trim(),
        done: done.trim(),
        files: files.trim(),
        openQuestions: openQ.trim(),
        evidence: evidence.trim(),
        nextStep: nextStep.trim(),
        kind,
      }),
    onSuccess: (_r, kind) => {
      setError("");
      setNotice(
        kind === "review-return"
          ? "审查发现已发回实现的人（进消息队列，投递状态在下面记录里看）。"
          : "交接卡已发送（进消息队列等投递），记录在下面，接手/退回/撤销都能点。",
      );
      invalidate();
    },
    onError: (e) => setError(e instanceof Error ? e.message : "交接卡没发出去，再试一次。"),
  });
  const setStatus = useMutation({
    mutationFn: (args: { id: string; status: "accepted" | "returned" | "revoked" }) =>
      api.updateHandoffStatus(args),
    onSuccess: invalidate,
    onError: (e) => setError(e instanceof Error ? e.message : "状态没改成，再试一次。"),
  });
  const field = (
    label: string,
    value: string,
    set: (v: string) => void,
    placeholder: string,
  ) => (
    <label className="block text-sm text-[var(--dim)]">
      {label}
      <textarea
        aria-label={`交接卡${label}`}
        placeholder={placeholder}
        rows={2}
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 w-full rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
      />
    </label>
  );
  const personSelect = (
    label: string,
    value: string,
    set: (v: string) => void,
  ) => (
    <label className="min-w-0 flex-1 text-sm text-[var(--dim)]">
      {label}
      <select
        aria-label={`交接：${label}`}
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 min-h-[52px] w-full rounded-xl bg-[var(--chat-bg)] px-3 py-2.5 text-base text-[var(--text)] outline-none"
      >
        <option value="">选人</option>
        {[chiefCn, ...members.map((m) => m.cn)]
          .filter((v, i, arr) => arr.indexOf(v) === i)
          .map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
      </select>
    </label>
  );
  const statusLabel = (st: string) =>
    st === "sent"
      ? "已发送，等接手"
      : st === "accepted"
        ? "已接手"
        : st === "returned"
          ? "已退回"
          : "已撤销发送";
  return (
    <div className="obs-panel mt-2 space-y-2.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
      <p className="text-sm leading-6 text-[var(--dim)]">
        独立会话交接：实现的人把资料卡发给审查的人，审查发现再发回。换人先看卡再接手；发送走消息队列，记录可撤销。
      </p>
      <div className="flex items-center justify-between gap-2"><span className="font-medium">交接记录 {handoffsQ.isPending ? "读取中…" : handoffsQ.isError && !handoffsQ.data ? "读取失败" : `${handoffs.length} 条`}</span><button type="button" aria-haspopup="dialog" className="min-h-[44px] px-1 text-[var(--accent)]" onClick={()=>setSection("edit")}>新建交接 ›</button></div>
      {handoffsQ.isError && !handoffsQ.data && <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-[var(--red)]">交接记录读取失败，不是没有记录。<button type="button" onClick={()=>handoffsQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button></p>}
      {handoffsQ.isError && handoffsQ.data && <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-[var(--red)]">交接记录刷新失败，下面是上次读到的。<button type="button" onClick={()=>handoffsQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button></p>}
      <BottomSheet open={section==="edit"||section==="preview"} title={section==="preview"?"核对交接资料":"编辑交接资料"} onClose={()=>setSection("history")}>
      <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm"><span className="flex-1 break-all">{fromCn||"待选交出人"}</span><span aria-hidden="true">→</span><span className="flex-1 text-right break-all">{toCn||"待选接手人"}</span></div>
      <div className="flex items-center gap-2 text-sm"><span>已填写 {[goal,done,files,openQ,evidence,nextStep].filter(v=>v.trim()).length}/6</span><div className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"><div className="h-full bg-[var(--accent)]" style={{width:`${[goal,done,files,openQ,evidence,nextStep].filter(v=>v.trim()).length/6*100}%`,transition:"width 200ms"}}/></div></div>
      <div hidden={section!=="edit"} className="space-y-2">
      <div className="flex gap-1.5">
        {personSelect("交出的人（实现）", fromCn, setFromCn)}
        {personSelect("接手的人（审查）", toCn, setToCn)}
      </div>
      {field("目标", goal, setGoal, "这件事要做成什么样")}
      {field("已做", done, setDone, "已经做到哪了")}
      {field("改动文件", files, setFiles, "改了哪些文件/产物")}
      {field("未决问题", openQ, setOpenQ, "还没定的、卡住的")}
      {field("证据", evidence, setEvidence, "证据链接/测试结果")}
      {field("下一位要做的事", nextStep, setNextStep, "接手后先做什么")}
      <button type="button" className="min-h-[48px] w-full text-[var(--accent)]" onClick={()=>setSection("preview")}>核对交接资料 ›</button></div>
      <div hidden={section!=="preview"} className="space-y-3"><button type="button" className="min-h-[44px] px-1 text-[var(--accent)]" onClick={()=>setSection("edit")}>‹ 返回编辑</button>
      <div className="rounded-2xl bg-[var(--chat-bg)] px-4 py-3 text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
        <p className="font-semibold text-[var(--text)]">交接资料卡（预览）</p>
        <p>{fromCn || "（交出的人）"} → {toCn || "（接手的人）"}</p>
        {goal && <p>目标：{goal}</p>}
        {done && <p>已做：{done}</p>}
        {files && <p>改动文件：{files}</p>}
        {openQ && <p>未决问题：{openQ}</p>}
        {evidence && <p>证据：{evidence}</p>}
        {nextStep && <p>下一位要做的事：{nextStep}</p>}
      </div>
      <div className="flex gap-1.5">
        <button
          type="button"
          aria-label="发送交接卡"
          disabled={create.isPending || !fromCn || !toCn || fromCn === toCn}
          onClick={() => create.mutate("handoff")}
          className="flex min-h-[56px] flex-1 items-center justify-center rounded-2xl bg-[var(--accent)] px-4 py-3 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          发送交接卡
        </button>
        <button
          type="button"
          aria-label="审查发现发回实现的人"
          disabled={create.isPending || !fromCn || !toCn || fromCn === toCn}
          onClick={() => create.mutate("review-return")}
          className="flex min-h-[56px] flex-1 items-center justify-center rounded-2xl bg-[var(--chat-bg)] px-4 py-3 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
        >
          审查发现发回
        </button>
      </div>
      {notice && <p role="status" className="text-sm font-medium text-[var(--text)]">{notice}</p>}
      </div>{error && <p role="alert" className="text-sm text-[var(--red)] [overflow-wrap:anywhere]">{error}</p>}</div></BottomSheet>
      {handoffs.length > 0 && (
        <div className="space-y-2 border-t border-[var(--border)] pt-2.5">
          <p className="text-sm font-semibold text-[var(--text)]">交接记录</p>
          {handoffs.map((h) => (
            <div key={h.id} className="rounded-2xl bg-[var(--chat-bg)] px-4 py-3">
              <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6">
                <span className="font-semibold text-[var(--text)]">
                  {h.kind === "review-return" ? "审查发回" : "交接"} · {h.fromCn} → {h.toCn}
                </span>
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
                  {statusLabel(h.status)}
                </span>
                <span className="tabular-nums text-[13px] text-[var(--faint)]">
                  {clockText(h.createdAt)}
                </span>
              </p>
              {(h.goal || h.nextStep) && (
                <p className="mt-0.5 break-words text-[14px] leading-6 text-[var(--dim)]">
                  {h.goal && `目标：${h.goal} `}
                  {h.nextStep && `下一位：${h.nextStep}`}
                </p>
              )}
              {h.status === "sent" && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    aria-label={`接手交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "accepted" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-4 py-2 text-[14px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
                  >
                    接手
                  </button>
                  <button
                    type="button"
                    aria-label={`退回交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "returned" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--text)] disabled:opacity-50"
                  >
                    退回
                  </button>
                  <button
                    type="button"
                    aria-label={`撤销发送交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "revoked" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--red)] disabled:opacity-50"
                  >
                    撤销发送
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// 手机 outbox 五态（与服务端队列同一状态机）：queued 排队中 ->
// sending 发送中 -> 送到就删行（delivered）；没送到 failed 待重送，
// 试满 5 次 dead 死信（手动重投/改/撤）。幂等 id 只到一次。
type OutboxItem = {
  id: string; roomId: string; kind: "single" | "cluster" | "custom";
  title: string; members: RoomMemberInput[]; text: string;
  mentions: string[]; replyMode: "admin" | "sequential" | "parallel";
  state: "queued" | "sending" | "failed" | "dead";
  attempts: number; lastError: string; createdAt: string;
};
const OUTBOX_MAX_ATTEMPTS = 5;
function loadOutbox(): OutboxItem[] {
  try {
    const raw = localStorage.getItem("u05-outbox");
    const parsed = raw ? (JSON.parse(raw) as Record<string, unknown>[]) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.map((x) => ({
      ...(x as unknown as OutboxItem),
      // 旧版 not-sent 一律按 failed 第 1 次算，不丢消息。
      state: (x.state === "queued" || x.state === "sending" || x.state === "dead"
        ? x.state
        : "failed") as OutboxItem["state"],
      attempts: typeof x.attempts === "number" ? x.attempts : 1,
      lastError: typeof x.lastError === "string" ? x.lastError : "",
    }));
  } catch { return []; }
}
function patchOutbox(id: string, patch: Partial<OutboxItem>) {
  saveOutbox(loadOutbox().map((x) => (x.id === id ? { ...x, ...patch } : x)));
}
function saveOutbox(items: OutboxItem[]) {
  try { localStorage.setItem("u05-outbox", JSON.stringify(items.slice(-50))); } catch { /* 存不下明说在发送错误里 */ }
}
// Local, tab-scoped drafts. No draft is sent or persisted to the server by this helper.
type RoomDraftState={text:string;quote:{who:string;text:string}|null;replyMode?:"admin"|"sequential"|"parallel";replyMembers?:string[]};
const roomDrafts = new Map<string, RoomDraftState>();
const usedTemplateDrafts = new Map<string,number>();
function readRoomDraft(id:string) {
  if (roomDrafts.has(id)) return roomDrafts.get(id)!;
  try { return JSON.parse(sessionStorage.getItem(`wx-room-draft:${id}`) || 'null') as RoomDraftState|null; } catch { return null; }
}
function RoomViewInner({
  roomRef,
  bots,
  chief,
  snap,
  auto,
  scrollRef,
  onOpenRoom,
  onBotDetail,
  onProfile,
  onChiefChat,
  onRename,
  onBack,
  highlightId,
  pendingDraft,
  onOpenTemplates,
}: {
  roomRef: RoomRef;
  highlightId?: string;
  pendingDraft?: { text: string; nonce: number } | null;
  onOpenTemplates?: () => void;
  bots: Bot[];
  chief: Bot | null;
  snap: Snapshot;
  auto: boolean;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  onOpenRoom: (room: RoomRef) => void;
  onBotDetail: (name: string) => void;
  onProfile: (name: string) => void;
  onChiefChat: () => void;
  onRename: (key: string, name: string) => void;
  onBack: () => void;
}) {
  const {Avatar,BottomSheet,ChatBubble,ChatTimeDivider,ICON,Icon,MsgActionsContext,STATUS_LABEL,cleanRecordText,clockText,clusterGroups,fnLabel,memberInput,newRoomMsgId,plainTaskTitle,platformTag,showTimeDivider,singleRoomRef,usePrefsCtx,useStickToBottom,waitedLong}=useDeps();
  const { displayName, prefs } = usePrefsCtx();
  const msgActions = useContext(MsgActionsContext);
  const queryClient = useQueryClient();
  const roomQ = useQuery({
    queryKey: ["room", roomRef.id],
    queryFn: () => api.getRoom({ roomId: roomRef.id, limit: 200 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const recentMessages = roomQ.data?.messages ?? [];
  const needsSearchJump = Boolean(highlightId && roomQ.data && !recentMessages.some((m) => m.id === highlightId));
  const searchJumpQ = useQuery({
    queryKey: ["room", roomRef.id, "search-jump", highlightId],
    queryFn: () => api.getRoom({ roomId: roomRef.id, limit: 1000 }),
    enabled: needsSearchJump,
    refetchInterval: false,
    refetchOnWindowFocus: false,
  });
  const roomData = needsSearchJump ? searchJumpQ.data ?? roomQ.data : roomQ.data;
  const stored = roomData?.room ?? null;
  const messages = roomData?.messages ?? [];
  // Members: fresh roster snapshot wins for single/cluster; custom rooms
  // keep their stored member list (she may have edited it).
  const members: RoomMemberInput[] =
    roomRef.kind === "custom" && stored && stored.members.length > 0
      ? stored.members.map((m) => ({ ...m, cn: displayName(m.key) }))
      : roomRef.members.map((m) => ({ ...m, cn: displayName(m.key) }));
  const title =
    roomRef.kind === "single" && members[0]
      ? members[0].cn
      : roomRef.kind === "custom" && stored?.title
        ? stored.title
        : roomRef.title;
  const botByKey = new Map(bots.map((b) => [b.name, b]));
  // 群负责人：没 @ 人时默认接话派活的人。没设过就是总指挥；设的人
  // 不在群里了也回到总指挥（和服务端同一口径）。只加这一层，不动
  // 头像和任何样式。
  const chiefCn = chief ? displayName(chief.name) : "小总";
  const leadMember =
    roomRef.kind !== "single"
      ? members.find((m) => m.key === stored?.leadKey) ?? null
      : null;
  const leadCn = leadMember?.cn ?? chiefCn;
  const [text, setText] = useState(() => readRoomDraft(roomRef.id)?.text ?? "");
  const [mentionQuery, setMentionQuery] = useState("");
  const [sendError, setSendError] = useState("");
  const [atOpen, setAtOpen] = useState(false);
  const [mentions, setMentions] = useState<Set<string>>(new Set());
  const [fold, setFold] = useState<string>("");
  const [settingsOpen, setSettingsOpen] = useState(false); // 微信式：聊天优先，右上菜单展开已有群功能
  const [memoryDraft, setMemoryDraft] = useState<string | null>(null);
  const [todoDraft, setTodoDraft] = useState("");
  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [manageError, setManageError] = useState("");
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const modeBtnRef = useRef<HTMLButtonElement | null>(null);
  const settingsBtnRef = useRef<HTMLButtonElement | null>(null);
  const atPanelRef = useRef<HTMLDivElement | null>(null);
  // CrewVela reply modes, picked at the composer bottom.
  const [replyMode, setReplyMode] = useState<"admin" | "sequential" | "parallel">(
    ()=>readRoomDraft(roomRef.id)?.replyMode ?? "admin",
  );
  const [modeOpen, setModeOpen] = useState(false);
  const [replyMembers, setReplyMembers] = useState<string[]>(()=>readRoomDraft(roomRef.id)?.replyMembers ?? []);
  const [quote, setQuote] = useState<{ who: string; text: string } | null>(()=>readRoomDraft(roomRef.id)?.quote ?? null);
  const [favNotice, setFavNotice] = useState("");
  const [voiceNote, setVoiceNote] = useState("");
  const [outboxTick, setOutboxTick] = useState(0);
  const outboxFlushingRef = useRef(false);
  useEffect(()=>{const draft={text,quote,replyMode,replyMembers};roomDrafts.set(roomRef.id,draft);try { if(text||quote||replyMode!=="admin") sessionStorage.setItem(`wx-room-draft:${roomRef.id}`,JSON.stringify(draft));else sessionStorage.removeItem(`wx-room-draft:${roomRef.id}`); } catch {} },[roomRef.id,text,quote,replyMode,replyMembers]);
  useEffect(()=>{const el=composerRef.current;if(el){el.style.height="auto";el.style.height=`${Math.min(132,el.scrollHeight)}px`;}},[text,settingsOpen]);
  // 手机发件箱自动串行重送：进房间/网络恢复时，把 queued/failed
  // （未满次数）一条条真发，sending 标在行上，送到删行，失败
  // attempts+1、满 5 次进死信等手动重投。幂等 id 只到一次。
  useEffect(() => {
    let cancelled = false;
    const flush = async () => {
      if (outboxFlushingRef.current) return;
      const pending = loadOutbox().filter(
        (x) => x.roomId === roomRef.id && (x.state === "queued" || x.state === "failed"),
      );
      if (pending.length === 0) return;
      outboxFlushingRef.current = true;
      try {
        for (const x of pending) {
          if (cancelled) return;
          patchOutbox(x.id, { state: "sending" });
          setOutboxTick((v) => v + 1);
          try {
            await api.sendRoomMessage({ id: x.id, roomId: x.roomId, kind: x.kind, title: x.title, members: x.members, text: x.text, mentions: x.mentions, replyMode: x.replyMode });
            saveOutbox(loadOutbox().filter((y) => y.id !== x.id));
            invalidate();
          } catch (e) {
            const attempts = x.attempts + 1;
            patchOutbox(x.id, {
              attempts,
              state: attempts >= OUTBOX_MAX_ATTEMPTS ? "dead" : "failed",
              lastError: e instanceof Error ? e.message : "服务异常",
            });
          }
          setOutboxTick((v) => v + 1);
        }
      } finally {
        outboxFlushingRef.current = false;
      }
    };
    void flush();
    const onOnline = () => void flush();
    window.addEventListener("online", onOnline);
    return () => { cancelled = true; window.removeEventListener("online", onOnline); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roomRef.id]);
  const [editDraft, setEditDraft] = useState<{ id: string; text: string } | null>(null);
  const [editError,setEditError]=useState("");
  const editMessage=useMutation({mutationFn:(args:{id:string;text:string})=>api.editRoomMessage(args),onSuccess:()=>{setEditDraft(null);setEditError("");invalidate();},onError:(e:unknown)=>setEditError(e instanceof Error?e.message:"改不下来，请重试。")});
  const [todoWho, setTodoWho] = useState("");
  const [showEarlier, setShowEarlier] = useState(false);
  const jumpedRoomMessage = useRef("");
  const scheduledRoomMessage = useRef("");
  const roomReadPos = useRef<number|null>(null);
  const queueQ = useQuery({
    queryKey: ["queue"],
    queryFn: () => api.getQueue({ status: "", limit: 60 }),
    refetchInterval: auto ? 8000 : false,
    refetchIntervalInBackground: false,
  });
  const queueEntries = (queueQ.data?.entries ?? []).filter(
    (e) =>
      e.roomId === roomRef.id ||
      (!e.roomId && (e.to === title || e.from === title)),
  );
  // Adding a search hit outside the newest 200 changes the message count.
  // Do not let the normal bottom-stick effect race the explicit history jump.
  const pendingRoomSearchJump = Boolean(
    highlightId && messages.some((m: RoomMsg) => m.id === highlightId) &&
    jumpedRoomMessage.current !== highlightId,
  );
  useStickToBottom(scrollRef, settingsOpen ? 0 : messages.length, `room-${roomRef.id}`, pendingRoomSearchJump);
  const toggleRoomSettings = (next:boolean) => {
    if(next && !settingsOpen){roomReadPos.current=scrollRef.current?.scrollTop??0;setAtOpen(false);setModeOpen(false);}
    if(!next && settingsOpen){
      // 设置区条件渲染卸载：焦点在 fold 面板或 fold 页签内时掉 body
      // （真渲染13 三档实测），关闭前还给设置钮；焦点在别处不动。
      const ae=document.activeElement as HTMLElement|null;
      if(ae && (ae.closest("[data-collapse-panel]") || (ae.getAttribute("aria-controls")||"").startsWith("room-fold-")))
        settingsBtnRef.current?.focus({preventScroll:true});
    }
    setSettingsOpen(next);
    setFold(next?"members":"");
  };
  useEffect(()=>{const el=scrollRef.current;if(!el)return;if(settingsOpen){el.scrollTop=0;}else if(roomReadPos.current!==null){el.scrollTop=roomReadPos.current;roomReadPos.current=null;}},[settingsOpen]);
  // Template filled into this room's draft (never sent directly).
  useEffect(() => {
    if (!pendingDraft || usedTemplateDrafts.get(roomRef.id) === pendingDraft.nonce) return;
    usedTemplateDrafts.set(roomRef.id,pendingDraft.nonce);
    setText(pendingDraft.text);
    requestAnimationFrame(() => composerRef.current?.focus());
  }, [pendingDraft?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps
  // Search jump: scroll the original message into view and ring it.
  useEffect(() => {
    if (!highlightId || messages.length === 0 || jumpedRoomMessage.current===highlightId || scheduledRoomMessage.current===highlightId) return;
    const container = scrollRef.current;
    if (!container) return;
    if (!showEarlier && messages.slice(-30).every((m) => m.id !== highlightId)) {
      setShowEarlier(true);
      return;
    }
    const targetId = `room-msg-${highlightId}`;
    const el = Array.from(container.querySelectorAll<HTMLElement>('[id^="room-msg-"]')).find((node) => node.id === targetId);
    if (el && container) {
      scheduledRoomMessage.current = highlightId;
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (scheduledRoomMessage.current !== highlightId) return;
        const currentContainer = scrollRef.current;
        const currentTarget = currentContainer && Array.from(currentContainer.querySelectorAll<HTMLElement>('[id^="room-msg-"]')).find((node) => node.id === targetId);
        if (currentContainer && currentTarget) {
          jumpedRoomMessage.current = highlightId;
          currentTarget.scrollIntoView({ behavior: "auto", block: "center" });
        }
        scheduledRoomMessage.current = "";
      }));
    }
  }, [highlightId, messages.length, showEarlier]);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["room", roomRef.id] });
    queryClient.invalidateQueries({ queryKey: ["rooms"] });
  };
  const send = useMutation({
    mutationFn: (args: { id: string; text: string; mentions: string[] }) =>
      api.sendRoomMessage({
        id: args.id,
        roomId: roomRef.id,
        kind: roomRef.kind,
        title,
        members,
        text: args.text,
        mentions: args.mentions,
        replyMode,
      }),
    onMutate: async (args) => {
      // Like the main chat: the bubble is on screen the instant she
      // sends, not after the server round-trip.
      await queryClient.cancelQueries({ queryKey: ["room", roomRef.id] });
      const nowIso = new Date().toISOString();
      queryClient.setQueryData<RoomData>(["room", roomRef.id], (old) => ({
        room: old?.room ?? null,
        messages: [
          ...(old?.messages ?? []),
          {
            id: args.id,
            roomId: roomRef.id,
            parentId: "",
            fromKind: "user" as const,
            fromKey: "",
            fromCn: "我",
            text: args.text,
            mentions: args.mentions,
            status: "pending" as const,
            error: "",
            createdAt: nowIso,
            updatedAt: nowIso,
            replyMode,
            queueStatus: "queued" as const,
            queueTo: "",
            queueError: "",
          },
        ],
      }));
    },
    onSuccess: () => {
      invalidate();
      queryClient.invalidateQueries({ queryKey: ["queue"] });
    },
    onError: (e, args) => {
      queryClient.setQueryData<RoomData>(["room", roomRef.id], (old) =>
        old
          ? { ...old, messages: old.messages.filter((m) => m.id !== args.id) }
          : old,
      );
      const items = loadOutbox().filter((x) => x.id !== args.id);
      items.push({
        id: args.id, roomId: roomRef.id, kind: roomRef.kind, title,
        members, text: args.text, mentions: args.mentions, replyMode,
        state: "failed", attempts: 1,
        lastError: e instanceof Error ? e.message : "网络或服务异常",
        createdAt: new Date().toISOString(),
      });
      saveOutbox(items);
      setOutboxTick((v) => v + 1);
      setSendError(
        `没送到：${e instanceof Error ? e.message : "网络或服务异常"}。已落手机发件箱（失败待重送），恢复后自动串行重送，试满 ${OUTBOX_MAX_ATTEMPTS} 次进死信，幂等 id 不重复发两遍。`,
      );
    },
  });
  const resend = useMutation({
    mutationFn: (id: string) => api.resendRoomMessage({ id }),
    onSuccess: invalidate,
    onError: (e) =>
      setSendError(e instanceof Error ? e.message : "重发没成功，再试一次。"),
  });
  const retryQueue = useMutation({
    mutationFn: async (messageId: string) => {
      const entries = (queueQ.data?.entries ?? []).filter(
        (e) => e.roomMessageId === messageId && e.status !== "delivered",
      );
      for (const e of entries) await api.retryQueue({ id: e.id });
      return entries.length;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["queue"] });
      invalidate();
    },
    onError: (e) =>
      setSendError(e instanceof Error ? e.message : "队列重发没成功，再试一次。"),
  });
  const stopReply = useMutation({
    mutationFn: (id: string) =>
      api.markRoomMessageFailed({ id, error: "你停了这次回复。" }),
    onSuccess: invalidate,
    onError: (e) =>
      setSendError(e instanceof Error ? e.message : "停不下来，再试一次。"),
  });
  const favorite = useMutation({
    mutationFn: (m: RoomMsg) =>
      api.saveTemplate({
        id: `fav-${m.id}`.slice(0, 120),
        title: m.text.replace(/\s+/g, " ").slice(0, 24) || "收藏的消息",
        body: m.text.slice(0, 4000),
        source: "favorite" as const,
      }),
    onSuccess: () => {
      setFavNotice("收藏成模板了，在工具箱「任务模板」里用。");
      queryClient.invalidateQueries({ queryKey: ["templates"] });
    },
    onError: (e) =>
      setFavNotice(e instanceof Error ? e.message : "收藏没成，再试一次。"),
  });
  const update = useMutation({
    mutationFn: (args: {
      title?: string;
      members?: RoomMemberInput[];
      memory?: string;
      todos?: { text: string; done: boolean }[];
      leadKey?: string;
      leadCn?: string;
    }) =>
      api.updateRoom({ id: roomRef.id, kind: roomRef.kind, ...args }),
    onSuccess: () => {
      setManageError("");
      invalidate();
    },
    onError: (e) =>
      setManageError(e instanceof Error ? e.message : "没存上，再试一次。"),
  });
  const remove = useMutation({
    mutationFn: () => api.deleteRoom({ id: roomRef.id }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["rooms"] });
      onBack();
    },
    onError: (e) =>
      setManageError(e instanceof Error ? e.message : "群没删掉，再试一次。"),
  });
  const doSend = () => {
    const raw = text.trim();
    const body = quote
      ? `引用 ${quote.who}：「${quote.text.replace(/\s+/g, " ").slice(0, 120)}」\n${raw}`
      : raw;
    if (!raw) {
      setSendError("先写点什么再发。");
      return;
    }
    if (send.isPending) return;
    if (
      roomRef.kind !== "single" &&
      replyMode !== "admin" &&
      replyMembers.filter(k=>members.some(m=>m.key===k)).length < 2
    ) {
      setSendError("顺序/并行回复先选至少 2 位回复成员（在输入框上方点名字）。");
      return;
    }
    setSendError("");
    // @ picked from the list, plus @名字 typed by hand.
    const keys = new Set(
      replyMode !== "admin" && replyMembers.length > 0 ? replyMembers.filter(k=>members.some(m=>m.key===k)) : [],
    );
    const byName=[...members].filter(m=>m.cn).sort((a,b)=>b.cn.length-a.cn.length);
    for (const match of raw.matchAll(/@([^@\s]+)/g)) {
      const exact=byName.find(m=>match[1]===m.cn);
      const target=exact ?? byName.find(m=>match[1].startsWith(m.cn));
      if(target)keys.add(target.key);
    }
    setText("");
    setQuote(null);
    setMentions(new Set());
    setAtOpen(false);
    if (composerRef.current) composerRef.current.style.height = "auto";
    send.mutate({ id: newRoomMsgId(), text: body, mentions: [...keys] });
  };
  const insertMention = (m: RoomMemberInput) => {
    setMentions((prev) => new Set(prev).add(m.key));
    setText((prev) => {
      const pos=composerRef.current?.selectionStart ?? prev.length;
      const head=prev.slice(0,pos), tail=prev.slice(pos);
      const partial=head.match(/(^|\s)@[^\s]*$/);
      const nextHead=partial ? head.slice(0,head.length-partial[0].length)+partial[1]+`@${m.cn} ` : head+(head&&!/\s$/.test(head)?" ":"")+`@${m.cn} `;
      requestAnimationFrame(()=>{const el=composerRef.current;el?.focus();el?.setSelectionRange(nextHead.length,nextHead.length)});
      return nextHead+tail;
    });
    setMentionQuery("");
    setAtOpen(false);
  };
  const todos = stored?.todos ?? [];
  const memberKeys = new Set(members.map((m) => m.key));
  const roomTasks = snap.tasks.filter(
    (t) => memberKeys.has(t.owner) && t.status !== "DONE",
  );
  const singleBot =
    roomRef.kind === "single" && members[0]
      ? botByKey.get(members[0].key) ?? null
      : null;
  const foldBtn = (id: string, label: string) => (
    <button
      type="button"
      aria-expanded={fold === id}
      aria-controls={`room-fold-${id}`}
      aria-label={`${fold === id ? "收起" : "打开"}${label}`}
      onClick={(e) => {
        // 收起本 fold 还焦本钮；切换 fold 关旧面板时焦点在旧面板内
        // 还给旧面板触发钮，不掉 body（真渲染13）。
        if (fold === id) returnFocusFromCollapse(e.currentTarget);
        else if (fold) returnFocusFromCollapse();
        setFold(fold === id ? "" : id);
      }}
      className={`flex min-h-[48px] shrink-0 items-center gap-0.5 whitespace-nowrap rounded-full px-3 py-2 text-sm font-medium ${
        fold === id
          ? "bg-[var(--bubble-me)] text-white"
          : "bg-[var(--bubble-other)] text-[var(--dim)]"
      }`}
    >
      {label}
      <span aria-hidden="true" className={`chevron ${fold === id ? "open" : ""}`}>
        ▾
      </span>
    </button>
  );
  const emptyText =
    roomRef.kind === "single"
      ? `在下面打字，就能跟${title}说话派活。`
      : `在下面打字派活，没 @ 人就由群负责人${leadCn}接，@名字 就派给那个人。`;
  const statusLine =
    roomRef.kind === "single" && singleBot
      ? singleBot.running
        ? "正在干活"
        : singleBot.stale
          ? "可能卡住了"
          : `做${fnLabel(singleBot.fn)}这块`
      : `${members.length} 人 · 群负责人 ${leadCn}`;
  const mentionBold = (text: string) => {
    let out = text;
    for (const m of members) out = out.split(`@${m.cn}`).join(`**@${m.cn}**`);
    return out;
  };
  const waitingReply = messages.some(
    (m: RoomMsg) =>
      m.fromKind === "user" &&
      (m.status === "pending" || m.status === "delivered"),
  );
  return (
    <MsgActionsContext.Provider
      value={{
        ...msgActions,
        onReply: (who, text) => {
          setQuote({ who, text });
          requestAnimationFrame(() => composerRef.current?.focus());
        },
      }}
    >
    <div className={`wx-room ${settingsOpen ? "pb-8" : "pb-32"}`}>
      {/* Chat header, reference-style: back circle, face + name + one
          status line, settings circle. Sticky, white, no second row. */}
      <div className="wx-room-header sticky top-0 z-30 -mx-4 -mt-1 flex items-center gap-2.5 bg-[var(--chat-bg)]/95 px-4 pb-1.5 pt-2 backdrop-blur sm:-mx-4 md:-mt-4">
        <button
          type="button"
          aria-label={settingsOpen ? "回到聊天" : "回到聊天列表"}
          onClick={(e) => { if (settingsOpen) toggleRoomSettings(false); else if(atOpen) { returnFocusIfInside(e.currentTarget, atPanelRef.current); setAtOpen(false); } else onBack(); }}
          className="float-btn md:hidden"
        >
          <Icon d={ICON.back} size={20} />
        </button>
        {roomRef.kind === "single" && members[0] ? (
          <Avatar
            name={members[0].key}
            running={singleBot?.running}
            chief={members[0].key === chief?.name}
            size={40}
          />
        ) : (
          <span
            aria-hidden="true"
            className="grid h-10 w-10 shrink-0 place-items-center rounded-[12px] bg-[var(--surface-alt)] text-[var(--accent)]"
          >
            <Icon d={ICON.users} size={20} />
          </span>
        )}
        <div className="min-w-0 flex-1">
          <p className="one-line text-[16px] font-semibold leading-5 text-[var(--text)]">{settingsOpen ? (roomRef.kind === "single" ? "聊天信息" : "群聊信息") : title}</p>
          <p className="one-line text-[12px] leading-4 text-[var(--chat-meta)]">
            {settingsOpen ? `${title} · ${members.length} 人` : statusLine}
            {todos.some((t) => !t.done)
              ? ` · 待办 ${todos.filter((t) => !t.done).length} 件`
              : ""}
          </p>
        </div>
        {onOpenTemplates && (
          <button
            type="button"
            aria-label="任务模板工具箱"
            onClick={onOpenTemplates}
            className="float-btn"
          >
            <Icon d={ICON.template} size={20} />
          </button>
        )}
        <button
          ref={settingsBtnRef}
          type="button"
          aria-label={settingsOpen ? "收起聊天设置" : "聊天设置：成员、群记忆、待办、任务板、交接"}
          aria-expanded={settingsOpen}
          onClick={() => {
            toggleRoomSettings(!settingsOpen);
          }}
          className={`float-btn ${
            settingsOpen ? "!bg-[var(--bubble-me)] !text-white" : ""
          }`}
        >
          <Icon d={ICON.dots} size={20} />
        </button>
      </div>

      {settingsOpen && (
        <div className="thin-scroll compact-room-tabs">
          {foldBtn("members", roomRef.kind === "single" ? "他的档案" : "群成员")}
          {foldBtn("memory", "群记忆")}
          {foldBtn("todos", `待办${todos.filter((t) => !t.done).length > 0 ? ` ${todos.filter((t) => !t.done).length}` : ""}`)}
          {foldBtn("tasks", `任务板${roomTasks.length > 0 ? ` ${roomTasks.length}` : ""}`)}
          {foldBtn("handoff", "交接")}
          {roomRef.kind === "custom" && foldBtn("manage", "群设置")}
        </div>
      )}

      {settingsOpen && fold === "members" && (
        <div data-collapse-panel id="room-fold-members" className="obs-panel group-func-panel compact-member-list mt-2">
          {members.map((m) => {
            const b = botByKey.get(m.key);
            return (
              <details key={m.key} className="compact-member"><summary className="compact-member-summary">
                <Avatar name={m.key} running={b?.running} chief={m.key === chief?.name} size={40} />
                <span className="min-w-0 flex-1">
                  <span className="one-line block text-[15px] font-medium leading-5 text-[var(--text)]">
                    {m.cn}
                    {leadMember
                      ? m.key === leadMember.key
                        ? " · 群负责人"
                        : ""
                      : m.key === chief?.name
                        ? " · 群负责人"
                        : ""}
                  </span>
                  <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                    做{fnLabel(m.fn || "其他")}这块 · {platformTag(m.model, m.effort, m.key, m.fn)}
                    {b?.running ? " · 正在干活" : b?.stale ? " · 可能卡住" : ""}
                  </span>
                </span>
                <span aria-hidden="true" className="compact-chevron">›</span>
                </summary><div className="compact-actions compact-member-actions">
                {roomRef.kind !== "single" &&
                  (leadMember?.key === m.key ? (
                    <button
                      type="button"
                      aria-label={`把群负责人交回${chiefCn}`}
                      disabled={update.isPending}
                      onClick={() =>
                        update.mutate({
                          title,
                          members,
                          leadKey: "chief",
                          leadCn: chiefCn,
                        })
                      }
                      className="compact-action disabled:opacity-50"
                    >
                      交回
                    </button>
                  ) : (
                    <button
                      type="button"
                      aria-label={`把${m.cn}设为群负责人`}
                      disabled={update.isPending}
                      onClick={() =>
                        update.mutate({
                          title,
                          members,
                          leadKey: m.key,
                          leadCn: m.cn,
                        })
                      }
                      className="compact-action disabled:opacity-50"
                    >
                      设负责人
                    </button>
                  ))}
                <button
                  type="button"
                  aria-label={`看${m.cn}的档案`}
                  onClick={() => onProfile(m.key)}
                  className="compact-action"
                >
                  档案
                </button>
                {roomRef.kind !== "single" && (
                  <button
                    type="button"
                    aria-label={`跟${m.cn}单聊`}
                    onClick={() =>
                      m.key === chief?.name
                        ? onChiefChat()
                        : b
                          ? onOpenRoom(singleRoomRef(b, displayName))
                          : onOpenRoom({
                              id: `single:${m.key}`,
                              kind: "single",
                              title: m.cn,
                              members: [m],
                            })
                    }
                    className="compact-action"
                  >
                    单聊
                  </button>
                )}
              </div></details>
            );
          })}
          {roomRef.kind === "single" && members[0] && (
            <div className="space-y-2 border-t border-[var(--border)] pt-2.5">
              {members[0].latest && (
                <p className="text-sm leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
                  他最新一句：{cleanRecordText(members[0].latest)}
                </p>
              )}
              <label className="block text-sm text-[var(--dim)]">
                给他改个名字（改了就叫新名字，派活也按新名字）
                <input
                  type="text"
                  aria-label={`给${members[0].cn}改名字`}
                  placeholder={`现在叫${members[0].cn}`}
                  maxLength={40}
                  value={prefs.bots[members[0].key]?.displayName ?? ""}
                  onChange={(e) => onRename(members[0]?.key ?? "", e.target.value)}
                  className="mt-1 min-h-[48px] w-full rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
                />
              </label>
              <button
                type="button"
                onClick={() => onBotDetail(members[0]?.key ?? "")}
                className="flex min-h-[56px] w-full items-center justify-center px-5 py-2.5 text-[15px] font-medium text-[var(--dim)]"
              >
                看他说过的话和往来记录
              </button>
            </div>
          )}
        </div>
      )}

      {settingsOpen && fold === "memory" && (
        <div data-collapse-panel id="room-fold-memory" className="obs-panel group-func-panel mt-2 space-y-2 rounded-[24px] bg-[var(--bubble-other)] p-3">
          <p className="text-sm leading-6 text-[var(--dim)]">
            这个聊天共享的记忆：约定、结论、你的偏好写在这里，群里的人干活时会带上。{chief ? displayName(chief.name) : "小总"}也会往里记。
          </p>
          <textarea
            {...FIELDS.updateRoom.memory}
            aria-label="群记忆"
            placeholder="还没有群记忆。写一句约定，比如：汇报先说结论。"
            value={memoryDraft ?? stored?.memory ?? ""}
            onChange={(e) => setMemoryDraft(e.target.value)}
            rows={4}
            className="w-full rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          <button
            type="button"
            disabled={update.isPending || memoryDraft === null}
            onClick={() =>
              update.mutate(
                { memory: memoryDraft ?? "" },
                { onSuccess: () => setMemoryDraft(null) },
              )
            }
            className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
          >
            存下群记忆
          </button>
        </div>
      )}

      {settingsOpen && fold === "todos" && (
        <div data-collapse-panel id="room-fold-todos" className="obs-panel group-func-panel mt-2 space-y-1.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
          {todos.length === 0 && (
            <p className="text-sm leading-6 text-[var(--dim)]">
              还没有待办。在下面加一条，群里的人和{chief ? displayName(chief.name) : "小总"}都看得到。
            </p>
          )}
          {todos.map((t, i) => (
            <div key={`${t.text}-${i}`} className="flex items-center gap-2">
              <button
                type="button"
                aria-pressed={t.done}
                aria-label={`${t.done ? "标回待做" : "标成做完"}：${t.text}`}
                onClick={() =>
                  update.mutate({
                    todos: todos.map((x, j) =>
                      j === i ? { ...x, done: !x.done } : x,
                    ),
                  })
                }
                className={`grid h-12 w-12 shrink-0 place-items-center rounded-full ${
                  t.done
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                <Icon d={ICON.check} size={18} />
              </button>
              <span
                className={`min-w-0 flex-1 text-[15px] leading-6 [overflow-wrap:anywhere] ${
                  t.done ? "text-[var(--faint)] line-through" : "text-[var(--text)]"
                }`}
              >
                {t.text}
              </span>
              <button
                type="button"
                aria-label={`删掉待办：${t.text}`}
                onClick={() =>
                  update.mutate({ todos: todos.filter((_, j) => j !== i) })
                }
                className="grid h-12 w-12 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.x} size={16} />
              </button>
            </div>
          ))}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const v = todoDraft.trim();
              if (!v) return;
              update.mutate(
                {
                  todos: [
                    ...todos,
                    { text: todoWho ? `【${todoWho}】${v}` : v, done: false },
                  ],
                },
                { onSuccess: () => setTodoDraft("") },
              );
            }}
            className="flex gap-1.5 pt-1"
          >
            <select
              aria-label="待办分工给谁"
              value={todoWho}
              onChange={(e) => setTodoWho(e.target.value)}
              className="min-h-[48px] w-[104px] shrink-0 rounded-xl bg-[var(--chat-bg)] px-2 py-2.5 text-base text-[var(--text)] outline-none"
            >
              <option value="">分工</option>
              {members.map((m) => (
                <option key={m.key} value={m.cn}>{m.cn}</option>
              ))}
            </select>
            <input
              type="text"
              aria-label="新待办"
              placeholder="加一条待办"
              maxLength={200}
              value={todoDraft}
              onChange={(e) => setTodoDraft(e.target.value)}
              className="min-h-[48px] min-w-0 flex-1 rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
            <button
              type="submit"
              disabled={update.isPending || !todoDraft.trim()}
              className="flex min-h-[48px] shrink-0 items-center rounded-xl bg-[var(--accent)] px-4 py-2.5 text-[15px] font-medium text-[var(--on-accent)] disabled:opacity-50"
            >
              加上
            </button>
          </form>
        </div>
      )}

      {settingsOpen && fold === "tasks" && (
        <div data-collapse-panel id="room-fold-tasks" className="obs-panel group-func-panel mt-2 space-y-1.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
          {roomTasks.length === 0 ? (
            <p className="text-sm leading-6 text-[var(--dim)]">
              群里的人手上现在没有未做完的任务。
            </p>
          ) : (
            roomTasks.slice(0, 20).map((t) => (
              <p key={t.id} className="text-[15px] leading-6 text-[var(--text)] [overflow-wrap:anywhere]">
                {plainTaskTitle(t)}
                <span className="ml-1.5 text-[13px] text-[var(--dim)]">
                  {STATUS_LABEL[t.status]} · {displayName(t.owner)}负责
                </span>
              </p>
            ))
          )}
        </div>
      )}

      {settingsOpen && fold === "handoff" && (
        <div data-collapse-panel id="room-fold-handoff">
        <HandoffFoldInner
          roomRef={roomRef}
          members={members}
          chiefCn={chief ? displayName(chief.name) : "小总"}
        /></div>
      )}

      {settingsOpen && fold === "manage" && roomRef.kind === "custom" && (
        <div data-collapse-panel id="room-fold-manage" className="obs-panel group-func-panel mt-2 space-y-2.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
          <label className="block text-sm text-[var(--dim)]">
            群名
            <span className="mt-1 flex gap-1.5">
              <input
                {...FIELDS.updateRoom.title}
                type="text"
                aria-label="群名"
                value={titleDraft ?? title}
                onChange={(e) => setTitleDraft(e.target.value)}
                className="min-h-[48px] min-w-0 flex-1 rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none"
              />
              <button
                type="button"
                disabled={update.isPending || titleDraft === null || !titleDraft.trim()}
                onClick={() =>
                  update.mutate(
                    { title: (titleDraft ?? "").trim() },
                    { onSuccess: () => setTitleDraft(null) },
                  )
                }
                className="flex min-h-[48px] shrink-0 items-center rounded-xl bg-[var(--accent)] px-4 py-2.5 text-[15px] font-medium text-[var(--on-accent)] disabled:opacity-50"
              >
                改名
              </button>
            </span>
          </label>
          <div>
            <p className="text-sm text-[var(--dim)]">拉人进群 / 移出群</p>
            <div className="thin-scroll mt-1.5 max-h-[36dvh] space-y-2 overflow-y-auto overscroll-contain pr-1">
              {clusterGroups(bots, []).map((c) => (
                <div key={c.fn}>
                  <p className="px-1 py-0.5 text-[13px] font-semibold text-[var(--faint)]">
                    {fnLabel(c.fn)}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {c.bots.map((b) => {
                      const on = memberKeys.has(b.name);
                      return (
                        <button
                          key={b.name}
                          type="button"
                          aria-pressed={on}
                          aria-label={`${on ? "把" : "拉"}${displayName(b.name)}${on ? "移出群" : "进群"}`}
                          disabled={update.isPending}
                          onClick={() =>
                            update.mutate({
                              members: on
                                ? members.filter((m) => m.key !== b.name)
                                : [...members, memberInput(b, displayName)],
                            })
                          }
                          className={`flex min-h-[48px] items-center rounded-full px-3.5 py-2 text-[15px] font-medium disabled:opacity-50 ${
                            on
                              ? "bg-[var(--accent)] text-[var(--on-accent)]"
                              : "bg-[var(--surface-alt)] text-[var(--text)]"
                          }`}
                        >
                          {on ? "✓ " : ""}
                          {displayName(b.name)}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
          {confirmDelete ? (
            <div className="flex gap-1.5">
              <button
                type="button"
                disabled={remove.isPending}
                onClick={() => remove.mutate()}
                className="flex min-h-[48px] flex-1 items-center justify-center rounded-2xl bg-[var(--red)] px-4 py-2.5 text-[15px] font-semibold text-white disabled:opacity-50"
              >
                确认删掉这个群
              </button>
              <button
                type="button"
                autoFocus
                onClick={() => setConfirmDelete(false)}
                className="flex min-h-[48px] flex-1 items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
              >
                不删了
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--red)]"
            >
              删掉这个群
            </button>
          )}
        </div>
      )}
      {manageError && (
        <p role="alert" className="mt-2 px-1 text-sm text-[var(--red)]">
          {manageError}
        </p>
      )}

      <div className={settingsOpen ? "hidden" : "mt-2"}>
        {roomQ.isError && roomQ.data && <p role="alert" className="mb-2 flex flex-wrap items-center justify-center gap-2 text-center text-[13px] text-[var(--red)]">聊天记录刷新失败，下面是上次读到的。<button type="button" onClick={()=>roomQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button></p>}
        {needsSearchJump && searchJumpQ.isFetching && <p role="status" className="mb-2 text-center text-[13px] text-[var(--dim)]">正在查找更早的消息…</p>}
        {needsSearchJump && searchJumpQ.isError && <p role="alert" className="mb-2 flex flex-wrap items-center justify-center gap-2 text-center text-[13px] text-[var(--red)]">更早的聊天记录没读到，暂时无法定位这条搜索结果。<button type="button" onClick={()=>void searchJumpQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重试查找</button></p>}
        {needsSearchJump && searchJumpQ.isSuccess && !searchJumpQ.data?.messages.some((m) => m.id === highlightId) && <p role="status" className="mb-2 text-center text-[13px] text-[var(--dim)]">在可读取的聊天记录里没找到这条搜索结果。</p>}
        {roomQ.isPending ? (
          <p className="py-10 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
        ) : roomQ.isError && !roomQ.data ? (
          <div className="compact-room-empty"><p>聊天记录读取失败</p><button type="button" onClick={()=>roomQ.refetch()} className="wx3-text-button">重新加载</button></div>
        ) : messages.length === 0 ? (
          <div className="compact-room-empty">
            {roomRef.kind === "single" && members[0] ? (
              <span className="grid place-items-center">
                <Avatar
                  name={members[0].key}
                  running={singleBot?.running}
                  chief={members[0].key === chief?.name}
                  size={64}
                />
              </span>
            ) : (
              <span
                aria-hidden="true"
                className="grid h-16 w-16 place-items-center rounded-full bg-[var(--surface)] text-[var(--accent)]"
              >
                <Icon d={ICON.users} size={30} />
              </span>
            )}
            <p className="compact-row-title">{title}</p>
            <p className="compact-meta">暂无会话消息</p>
            <p className="compact-meta">{emptyText}</p>
          </div>
        ) : (
          <>
          {stored?.parentRoomId && (
            <p className="mb-3 rounded-full bg-[var(--surface-alt)] px-4 py-2 text-center text-[13px] text-[var(--dim)]" role="status">
              这是分支线程，从原会话的一条回复分出来，原线程不动。
              <button type="button" aria-label="切回原会话"
                onClick={() => onOpenRoom({ id: stored.parentRoomId, kind: "custom", title: "原会话", members })}
                className="ml-2 min-h-[48px] rounded-full px-3 font-medium text-[var(--accent)]">切回原会话</button>
            </p>
          )}
          {messages.length > 30 && !showEarlier && (
            <button
              type="button"
              aria-label={`看更早的 ${messages.length - 30} 条消息`}
              onClick={() => setShowEarlier(true)}
              className="mb-3 flex min-h-[52px] w-full items-center justify-center rounded-[24px] bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--accent)]"
            >
              看更早的 {messages.length - 30} 条
            </button>
          )}
          {(showEarlier ? messages : messages.slice(-30)).map((m: RoomMsg, i: number, shownMsgs: RoomMsg[]) => {
            const prev = shownMsgs[i - 1];
            const next = shownMsgs[i + 1];
            const senderOf = (x: RoomMsg) =>
              x.fromKind === "user" ? "user" : `${x.fromKind}:${x.fromKey}`;
            const continued = Boolean(prev && senderOf(prev) === senderOf(m));
            const runEnd = !next || senderOf(next) !== senderOf(m);
            const divider = showTimeDivider(prev?.createdAt ?? "", m.createdAt);
            const gap = continued ? "mt-1.5" : divider ? "" : "mt-[18px]";
            if (m.fromKind === "user") {
              return (
                <div key={m.id} id={`room-msg-${m.id}`} className={highlightId === m.id ? "rounded-[24px] ring-2 ring-[var(--accent)]" : ""}>
                  {divider && <ChatTimeDivider value={m.createdAt} />}
                  <div className={`obs-item flex flex-col items-end ${gap}`}>
                    <div className="max-w-[78%] sm:max-w-[68%]">
                      <ChatBubble text={m.text} mine msgKey={`room:${m.id}`} who="我" onFavorite={() => favorite.mutate(m)} />
                    </div>
                    {(runEnd || m.status === "failed") && (
                      <p className="mt-1 flex flex-wrap items-center justify-end gap-x-2 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                        {m.status === "failed" ? (
                          <>
                            <span className="font-medium text-[var(--red)]">{m.error || "没发出去"}</span>
                            <button
                              type="button"
                              aria-label="重发这条消息"
                              disabled={resend.isPending}
                              onClick={() => resend.mutate(m.id)}
                              className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                            >
                              重发
                            </button>
                          </>
                        ) : (
                          <span>
                            {clockText(m.createdAt)}
                            {" · "}
                            {m.status === "replied"
                              ? "已读"
                              : m.status === "delivered"
                                ? "已送到，等回复"
                                : "发送中…"}
                            {m.queueStatus === "queued"
                              ? ` · 排队中${m.queueTo ? `（给${m.queueTo}）` : ""}，等投递`
                              : m.queueStatus === "sending"
                                ? ` · 发送中${m.queueTo ? `（给${m.queueTo}）` : ""}，投递员在送`
                                : m.queueStatus === "delivered"
                                  ? ` · 已送到${m.queueTo ? `（${m.queueTo}）` : ""}`
                                  : m.queueStatus === "dead"
                                    ? ` · 死信${m.queueError ? `：${m.queueError}` : "，试满次数没送到"}`
                                    : m.queueStatus === "failed"
                                      ? ` · 待核对${m.queueError ? `：${m.queueError}` : ""}`
                                      : ""}
                          </span>
                        )}
                        {m.status !== "failed" &&
                          m.status !== "replied" &&
                          waitedLong(m.updatedAt) && (
                            <button
                              type="button"
                              aria-label="催一下回复这条消息"
                              disabled={resend.isPending}
                              onClick={() => resend.mutate(m.id)}
                              className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                            >
                              催一下
                            </button>
                          )}
                        {m.status === "pending" && (
                          <>
                            <button type="button" aria-label="改这条未送达消息"
                              onClick={() => {setEditError("");setEditDraft({ id: m.id, text: m.text });}}
                              className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 text-[13px] font-medium text-[var(--text)]">改</button>
                            <button type="button" aria-label="撤这条未送达消息"
                              onClick={() => void api.withdrawRoomMessage({ id: m.id }).then(invalidate).catch((e: unknown) => setSendError(e instanceof Error ? e.message : "撤不下来。"))}
                              className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 text-[13px] font-medium text-[var(--red)]">撤</button>
                          </>
                        )}
                        {(m.queueStatus === "failed" ||
                          m.queueStatus === "dead" ||
                          (m.queueStatus === "queued" && waitedLong(m.updatedAt))) && (
                          <button
                            type="button"
                            aria-label={m.queueStatus === "dead" ? "死信重投这条" : m.queueStatus === "failed" ? "重发队列这条" : "催投递队列这条"}
                            disabled={retryQueue.isPending}
                            onClick={() => retryQueue.mutate(m.id)}
                            className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                          >
                            {m.queueStatus === "dead" ? "死信重投" : m.queueStatus === "failed" ? "队列重发" : "催投递"}
                          </button>
                        )}
                      </p>
                    )}
                  </div>
                </div>
              );
            }
            const group = roomRef.kind !== "single";
            return (
              <div key={m.id} id={`room-msg-${m.id}`} className={highlightId === m.id ? "rounded-[24px] ring-2 ring-[var(--accent)]" : ""}>
                {divider && <ChatTimeDivider value={m.createdAt} />}
                <div className={`obs-item flex items-start gap-2.5 ${gap}`}>
                  {group &&
                    (continued ? (
                      <span aria-hidden="true" className="w-9 shrink-0" />
                    ) : (
                      <button
                        type="button"
                        aria-label={`跟${m.fromCn}单聊`}
                        onClick={() => {
                          if (m.fromKind === "chief") { onChiefChat(); return; }
                          const b = botByKey.get(m.fromKey);
                          const mem = members.find((x) => x.key === m.fromKey);
                          if (b) onOpenRoom(singleRoomRef(b, displayName));
                          else if (mem) onOpenRoom({ id: `single:${mem.key}`, kind: "single", title: mem.cn, members: [mem] });
                        }}
                        className="grp-avatar-btn relative grid w-9 shrink-0 place-items-start justify-items-start"
                      >
                        <Avatar
                          name={m.fromKind === "chief" ? chief?.name ?? "总指挥" : m.fromKey}
                          chief={m.fromKind === "chief"}
                          size={36}
                        />
                      </button>
                    ))}
                  <div className="min-w-0 max-w-[78%] sm:max-w-[68%]">
                    {!continued && (
                      <p className="mb-1 px-1 text-[13px] font-medium leading-4 text-[var(--dim)]">
                        {group ? (
                          <button
                            type="button"
                            aria-label={`跟${m.fromCn}单聊`}
                            onClick={() => {
                              if (m.fromKind === "chief") { onChiefChat(); return; }
                              const b = botByKey.get(m.fromKey);
                              const mem = members.find((x) => x.key === m.fromKey);
                              if (b) onOpenRoom(singleRoomRef(b, displayName));
                              else if (mem) onOpenRoom({ id: `single:${mem.key}`, kind: "single", title: mem.cn, members: [mem] });
                            }}
                            className="grp-name-btn -mx-1 -my-[14px] min-h-0 px-1 py-[14px] hover:underline"
                          >
                            {m.fromCn}
                          </button>
                        ) : title}
                        {leadMember
                          ? m.fromKey === leadMember.key
                            ? " · 群负责人"
                            : ""
                          : m.fromKind === "chief"
                            ? " · 群负责人"
                            : ""}
                        <span className="ml-1.5 font-normal tabular-nums text-[var(--chat-meta)]">
                          {clockText(m.createdAt)}
                        </span>
                      </p>
                    )}
                    {(() => {
                      const parent = messages.find((x) => x.id === m.parentId);
                      if (!parent || parent.replyMode === "admin") return null;
                      const order = parent.mentions.indexOf(m.fromKey);
                      return (
                        <p className="mb-1 px-1 text-[12px] font-medium text-[var(--chat-meta)]">
                          {parent.replyMode === "parallel"
                            ? "各自回答"
                            : `第 ${order >= 0 ? order + 1 : "?"} 个回`}
                        </p>
                      );
                    })()}
                    <ChatBubble text={mentionBold(m.text)} mine={false} msgKey={`room:${m.id}`} who={m.fromCn} onFavorite={() => favorite.mutate(m)} />
                    {m.status === "replied" && runEnd && (
                      <button type="button" aria-label={`从这条回复分支：${m.fromCn}`}
                        onClick={() => void (async () => {
                          const newId = `branch-${Date.now()}`;
                          try {
                            const out = await api.branchRoom({ roomId: roomRef.id, messageId: m.id, newRoomId: newId });
                            setFavNotice(`分支好了，复制了 ${out.copied} 条历史，原线程不动。`);
                            onOpenRoom({ id: out.room.id, kind: "custom", title: out.room.title, members });
                          } catch (e) {
                            setSendError(`分支没成：${e instanceof Error ? e.message : "服务异常"}`);
                          }
                        })()}
                        className="mt-1 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3.5 text-[13px] font-medium text-[var(--dim)]">
                        从这里分支
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
          </>
        )}
        <BottomSheet open={!!editDraft} title="编辑未送达消息" onClose={()=>{if(!editMessage.isPending)setEditDraft(null);}}>
          {editDraft && <section aria-label="改未送达消息" className="wx5-message-edit">
            <textarea aria-label="改后的消息" value={editDraft.text} rows={3} {...FIELDS.editRoomMessage.text}
              onChange={(e) => setEditDraft({ ...editDraft, text: e.target.value })}
              className="mt-2 w-full rounded-[16px] bg-[var(--surface-alt)] px-4 py-3 text-[15px] text-[var(--text)] outline-none" />
            <div className="mt-2 flex gap-2">
              <button type="button" aria-label="保存改后的消息"
                disabled={editMessage.isPending||!editDraft.text.trim()} onClick={() => editMessage.mutate({id:editDraft.id,text:editDraft.text.trim()})}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">保存</button>
              <button type="button" aria-label="取消改消息" disabled={editMessage.isPending} onClick={() => setEditDraft(null)}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">取消</button>
            </div>
            {editError && <p role="alert" className="text-sm text-[var(--red)]">{editError}</p>}
          </section>}
        </BottomSheet>
        {(() => {
          void outboxTick;
          const items = loadOutbox().filter((x) => x.roomId === roomRef.id);
          if (items.length === 0) return null;
          return (
            <section aria-label="手机发件箱" className="grp mt-4 px-4 py-3">
              <p className="text-[15px] font-semibold text-[var(--text)]">手机发件箱 {items.length} 条</p>
              <p className="text-[13px] leading-5 text-[var(--dim)]">离线存在手机里：排队中、发送中、已送到、失败待重送。恢复后自动串行重送，幂等 id 只到一次；试满 {OUTBOX_MAX_ATTEMPTS} 次进死信，你重投、改或撤。</p>
              {items.map((x) => (
                <div key={x.id} className="mt-2 flex flex-wrap items-center gap-2">
                  <span className="min-w-0 flex-1 text-[14px] leading-5 text-[var(--text)] [overflow-wrap:anywhere]">
                    {x.text.slice(0, 120)}
                    <span className="block text-[12px] leading-4 text-[var(--dim)]">
                      {x.state === "dead" ? "死信" : x.state === "sending" ? "发送中" : x.state === "queued" ? "排队中" : "失败待重送"}
                      {` · 已试 ${x.attempts} 次`}
                      {x.lastError ? ` · ${x.lastError}` : ""}
                    </span>
                  </span>
                  <button type="button" aria-label={x.state === "dead" ? "死信重投这条消息" : "重送这条没送到的消息"}
                    disabled={x.state === "sending"}
                    onClick={() => void (async () => {
                      patchOutbox(x.id, { state: "sending", attempts: x.state === "dead" ? 0 : x.attempts });
                      setOutboxTick((v) => v + 1);
                      try {
                        await api.sendRoomMessage({ id: x.id, roomId: x.roomId, kind: x.kind, title: x.title, members: x.members, text: x.text, mentions: x.mentions, replyMode: x.replyMode });
                        saveOutbox(loadOutbox().filter((y) => y.id !== x.id));
                        setOutboxTick((v) => v + 1); invalidate();
                      } catch (e) {
                        const attempts = (x.state === "dead" ? 0 : x.attempts) + 1;
                        patchOutbox(x.id, { attempts, state: attempts >= OUTBOX_MAX_ATTEMPTS ? "dead" : "failed", lastError: e instanceof Error ? e.message : "服务异常" });
                        setOutboxTick((v) => v + 1);
                        setSendError(`重送还没成：${e instanceof Error ? e.message : "服务异常"}。还在发件箱里。`);
                      }
                    })()}
                    className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)] disabled:opacity-50">{x.state === "dead" ? "死信重投" : "重送"}</button>
                  <button type="button" aria-label="改这条没送到的消息"
                    onClick={() => { setText(x.text); saveOutbox(loadOutbox().filter((y) => y.id !== x.id)); setOutboxTick((v) => v + 1); composerRef.current?.focus(); }}
                    className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">改</button>
                  <button type="button" aria-label="撤这条没送到的消息"
                    onClick={() => { saveOutbox(loadOutbox().filter((y) => y.id !== x.id)); setOutboxTick((v) => v + 1); }}
                    className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)]">撤</button>
                </div>
              ))}
            </section>
          );
        })()}
        {queueEntries
          .filter((e) => !e.roomMessageId)
          .map((e) => (
            <p
              key={e.id}
              className="mx-auto mt-4 w-fit max-w-[92%] rounded-full bg-[var(--bubble-other)] px-4 py-2 text-center text-[13px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]"
              role="status"
              aria-label={`队列消息：${e.from}发给${e.to}，${e.status === "delivered" ? "已送到" : e.status === "dead" ? "死信" : e.status === "failed" ? "待核对" : e.status === "sending" ? "发送中" : "排队中"}`}
            >
              队列 · {e.from} → {e.to}「{e.text}」·{" "}
              {e.status === "delivered"
                ? "已送到"
                : e.status === "dead"
                  ? `死信${e.error ? `：${e.error}` : ""}`
                  : e.status === "failed"
                    ? `待核对${e.error ? `：${e.error}` : ""}`
                    : e.status === "sending"
                      ? "发送中，投递员在送"
                      : "排队中，等投递"}
              {e.createdAt ? ` · ${clockText(e.createdAt)}` : ""}
            </p>
          ))}
        {favNotice && (
          <p role="status" className="mt-3 text-center text-sm font-medium text-[var(--dim)]">
            {favNotice}
          </p>
        )}
        {waitingReply && (
          <div className="obs-item mt-[18px] flex flex-wrap items-center gap-2" role="status" aria-label="等回复中">
            <p className="flex items-center gap-2 rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 text-[14px] leading-6 text-[var(--dim)]">
              <span aria-hidden="true" className="live-dot h-2 w-2 rounded-full bg-[var(--green)]" />
              {(() => {
                const lastUser = [...messages].reverse().find((m) => m.fromKind === "user");
                if (lastUser?.replyMode === "sequential")
                  return `按顺序回复进行中：${lastUser.mentions.map((k, i) => `${i + 1}. ${members.find((m) => m.key === k)?.cn ?? k}`).join(" → ")}，轮到谁答谁的回复先出现…`;
                if (lastUser?.replyMode === "parallel")
                  return `并行问答中：${lastUser.mentions.map((k) => members.find((m) => m.key === k)?.cn ?? k).join("、")} 各自作答…`;
                return "正在处理，回复会直接出现在这里…";
              })()}
            </p>
            <button
              type="button"
              aria-label="停掉这次回复"
              onClick={() => {
                const lastUser = [...messages].reverse().find(
                  (m) => m.fromKind === "user" && (m.status === "pending" || m.status === "delivered"),
                );
                if (lastUser) stopReply.mutate(lastUser.id);
              }}
              className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--red)]"
            >
              停
            </button>
          </div>
        )}
      </div>

      {/* Composer pinned to the main pane (room renders outside the
          animated panel wrapper so absolute anchors here). */}
      <div className={`wx-room-dock absolute z-20 ${settingsOpen ? "hidden" : ""}`} onKeyDown={(e)=>{if(e.key!=="Escape")return;if(atOpen){e.preventDefault();setAtOpen(false);setMentionQuery("");composerRef.current?.focus();}else if(modeOpen){e.preventDefault();setModeOpen(false);modeBtnRef.current?.focus();}}}>
        <div className="relative mx-auto w-full max-w-[768px]">
          {atOpen && roomRef.kind !== "single" && (
            <div ref={atPanelRef} data-collapse-panel className="obs-item thin-scroll absolute bottom-full left-0 right-0 mb-2 max-h-[46dvh] overflow-y-auto overscroll-contain rounded-[24px] bg-[var(--surface)] p-2 shadow-lg">
              <p className="px-2 py-1 text-sm text-[var(--dim)]">
                @谁就派给谁，@好几个人并行干、各自汇报
              </p>
              <div className="wx5-mention-head"><input type="search" aria-label="搜索要提及的成员" placeholder="搜索成员" value={mentionQuery} onChange={e=>setMentionQuery(e.target.value)} className="min-h-[44px]!" /><button type="button" onClick={()=>{setAtOpen(false);setMentionQuery("");composerRef.current?.focus()}}>取消</button></div>
              {members.filter(m=>`${m.cn} ${fnLabel(m.fn||"其他")}`.toLowerCase().includes(mentionQuery.toLowerCase())).map((m) => (
                <button
                  key={m.key}
                  type="button"
                  aria-label={`@ ${m.cn}`}
                  onClick={() => insertMention(m)}
                  className="flex min-h-[52px] w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left hover:bg-[var(--surface-alt)]"
                >
                  <Avatar name={m.key} chief={m.key === chief?.name} size={32} />
                  <span className="min-w-0 flex-1 truncate text-[15px] font-medium text-[var(--text)]">
                    {m.cn}
                    {text.includes(`@${m.cn} `) ? " ✓" : ""}
                  </span>
                  <span className="shrink-0 text-[13px] text-[var(--dim)]">
                    做{fnLabel(m.fn || "其他")}这块
                  </span>
                </button>
              ))}
            </div>
          )}
          {quote && (
            <div className="obs-item mb-1.5 flex items-center gap-2 rounded-2xl bg-[var(--bubble-other)] px-3.5 py-2">
              <p className="min-w-0 flex-1 truncate text-[13px] leading-5 text-[var(--dim)]">
                引用 {quote.who}：「{quote.text.replace(/\s+/g, " ").slice(0, 80)}」
              </p>
              <button
                type="button"
                aria-label="取消引用"
                onClick={() => { setQuote(null); composerRef.current?.focus(); }}
                className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)]"
              >
                <Icon d={ICON.x} size={16} />
              </button>
            </div>
          )}
          {roomRef.kind !== "single" && (
            <div className="mb-1.5 flex flex-wrap items-center gap-1.5" aria-label="谁来回">
              <button
                ref={modeBtnRef}
                type="button"
                aria-expanded={modeOpen}
                aria-haspopup="true"
                onClick={(e) => {
                  if (modeOpen) returnFocusIfInside(e.currentTarget, e.currentTarget.parentElement);
                  setModeOpen((v) => !v);
                }}
                className="flex min-h-[44px] items-center gap-1 rounded-full px-2.5 text-[13px] text-[var(--chat-meta)]"
              >
                谁来回：{replyMode === "admin" ? "管事的回" : replyMode === "sequential" ? "几个人轮流回" : "几个人各自回"}
                <span aria-hidden="true" className={`chevron ${modeOpen ? "open" : ""}`}>▾</span>
              </button>
              {modeOpen && (
                [
                  { id: "admin", label: "管事的回" },
                  { id: "sequential", label: "几个人轮流回" },
                  { id: "parallel", label: "几个人各自回" },
                ] as const
              ).map((mode) => (
                <button
                  key={mode.id}
                  type="button"
                  aria-label={`谁来回：${mode.label}`}
                  aria-pressed={replyMode === mode.id}
                  onClick={() => {
                    setReplyMode(mode.id);
                    setModeOpen(false);
                    modeBtnRef.current?.focus();
                  }}
                  className={`flex min-h-[44px] items-center rounded-full px-3 py-1.5 text-[13px] font-medium ${
                    replyMode === mode.id
                      ? "bg-[var(--bubble-me)] text-white"
                      : "bg-[var(--bubble-other)] text-[var(--dim)]"
                  }`}
                >
                  {mode.label}
                </button>
              ))}
              {mentions.size > 0 && replyMode === "admin" && (
                <span className="text-[13px] text-[var(--chat-meta)]">
                  已 @ {members.filter((m) => mentions.has(m.key)).map((m) => m.cn).join("、")}
                </span>
              )}
            </div>
          )}
          {roomRef.kind !== "single" && replyMode !== "admin" && (
            <div className="obs-item mb-1.5 rounded-2xl bg-[var(--bubble-other)] px-3 py-2.5">
              <p className="text-[13px] font-medium text-[var(--dim)]">
                选谁来回（至少 2 位{replyMode === "sequential" ? "，按点的先后轮流" : "，各回各的"}）
              </p>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {members.map((m) => {
                  const idx = replyMembers.indexOf(m.key);
                  return (
                    <button
                      key={m.key}
                      type="button"
                      aria-label={`${idx >= 0 ? "取消选" : "选"}${m.cn}回复`}
                      aria-pressed={idx >= 0}
                      onClick={() =>
                        setReplyMembers((prev) =>
                          prev.includes(m.key)
                            ? prev.filter((k) => k !== m.key)
                            : [...prev, m.key],
                        )
                      }
                      className={`flex min-h-[44px] items-center rounded-full px-3 py-1.5 text-[14px] font-medium ${
                        idx >= 0
                          ? "bg-[var(--bubble-me)] text-white"
                          : "bg-[var(--chat-bg)] text-[var(--text)]"
                      }`}
                    >
                      {idx >= 0 && replyMode === "sequential" ? `${idx + 1}. ` : ""}
                      {m.cn}
                    </button>
                  );
                })}
              </div>
              <p className="mt-1.5 text-[13px] leading-5 text-[var(--dim)]" role="status">
                {replyMembers.length === 0
                  ? "还没选人。"
                  : replyMode === "sequential"
                    ? `发送预览：按顺序 ${replyMembers.map((k, i) => `${i + 1}. ${members.find((m) => m.key === k)?.cn ?? ""}`).join(" → ")}，后一位看得到前一位的回答。`
                    : `发送预览：${replyMembers.map((k) => members.find((m) => m.key === k)?.cn ?? "").join("、")} 并行问答。`}
                {replyMembers.length > 0 && replyMembers.length < 2 ? " 还差 1 位。" : ""}
              </p>
            </div>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              doSend();
            }}
            className="wx-composer flex min-h-[56px] items-end gap-1 border border-[var(--chat-line)] py-1.5 pl-1.5 pr-1.5"
          >
            <button
              type="button"
              aria-label={
                roomRef.kind === "single"
                  ? "聊天设置：他的档案、群记忆、待办"
                  : atOpen
                    ? "收起 @ 名单"
                    : "@ 群里的人派活"
              }
              aria-expanded={roomRef.kind === "single" ? settingsOpen : atOpen}
              aria-haspopup={roomRef.kind === "single" ? undefined : "listbox"}
              onClick={(e) => {
                if (roomRef.kind === "single") {
                  toggleRoomSettings(!settingsOpen);
                } else {
                  if (atOpen) returnFocusIfInside(e.currentTarget, atPanelRef.current);
                  setMentionQuery("");
                  setAtOpen((v) => !v);
                }
              }}
              className={`grid h-11 w-11 shrink-0 place-items-center rounded-full ${
                atOpen || (roomRef.kind === "single" && settingsOpen)
                  ? "bg-[var(--bubble-me)] text-white"
                  : "text-[var(--dim)] hover:bg-[var(--bubble-other)]"
              }`}
            >
              <Icon d={ICON.plus} size={22} />
            </button>
            <textarea
              {...FIELDS.sendRoomMessage.text}
              ref={composerRef}
              rows={1}
              aria-label={
                roomRef.kind === "single"
                  ? `跟${title}说话`
                  : `在${title}里说话`
              }
              placeholder={
                roomRef.kind === "single" ? "发消息…" : "发消息，@名字派活…"
              }
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                if (roomRef.kind !== "single") {
                  const partial=e.target.value.slice(0,e.target.selectionStart).match(/(^|\s)@([^\s]*)$/);
                  if(partial){setMentionQuery(partial[2]);setAtOpen(true);}else {setAtOpen(false);setMentionQuery("");}
                  setMentions(prev=>new Set([...prev].filter(k=>members.some(m=>m.key===k && e.target.value.includes(`@${m.cn}`)))));
                }
                setSendError("");
                const el = e.target;
                el.style.height = "auto";
                el.style.height = `${Math.min(132, el.scrollHeight)}px`;
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  doSend();
                }
              }}
              className="thin-scroll ph-center max-h-[132px] min-w-0 flex-1 resize-none bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
            />
            {text.trim() ? (
              <button
                type="submit"
                aria-label="发送"
                disabled={send.isPending}
                className="wx-send h-11 shrink-0 bg-[var(--bubble-me)] text-[var(--on-bubble-me)] disabled:opacity-50"
              >
                发送
              </button>
            ) : (
              <button
                type="button"
                aria-label="语音输入"
                onClick={() =>
                  setVoiceNote("语音暂不可用，先打字发。")
                }
                className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
              >
                <Icon d={ICON.mic} size={22} />
              </button>
            )}
          </form>
          {voiceNote && !sendError && (
            <p role="status" className="pt-1.5 text-center text-sm text-[var(--dim)]">
              {voiceNote}
            </p>
          )}
          {sendError && (
            <p role="alert" className="pt-1.5 text-center text-sm text-[var(--red)]">
              {sendError}
            </p>
          )}
        </div>
      </div>
    </div>
    </MsgActionsContext.Provider>
  );
}

export function RoomView(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><RoomViewInner {...rest} /></DepsCtx.Provider>; }
