// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 2038–2261 行。
import { ACTIVITY_KINDS, Avatar, ChatTimeDivider, ChunkBoundary, ChunkFallback, cleanRecordText, InboxThread, kindLabel, LoadEarlier, type Message, MessageRow, prefersReducedMotion, RecordSearch, showTimeDivider, usePrefsCtx } from "./index";
import { api, returnFocusFromCollapse, Suspense, useDeferredValue, useEffect, useMemo, useQuery, useRef, useState } from "./externals";

// ---------- group chat ----------

export function GroupChat({
  queryText,
  kind,
  onResetFilters,
  auto,
  chiefName,
  onBot,
  onKinds,
  onResend,
  resendingId,
  scrollRef,
}: {
  queryText: string;
  kind: string;
  onResetFilters: () => void;
  auto: boolean;
  chiefName: string;
  onBot: (name: string) => void;
  onKinds: (kinds: { name: string; count: number }[], total: number, source: string) => void;
  onResend: (id: string) => void;
  resendingId: string;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const [limit, setLimit] = useState(60);
  // 微信式记录（2026-12-15 绽令）：顶部「查找聊天记录」入口，点开是
  // 搜索框+搜索指定内容分类，结果微信式行，点行跳回上下文高亮。
  const [searchOpen, setSearchOpen] = useState(false);
  const [focusId, setFocusId] = useState("");
  const pendingRecordJump = useRef("");
  const { displayName } = usePrefsCtx();
  const searchQ = useQuery({
    queryKey: ["messages", "record-search"],
    queryFn: () => api.getMessages({ offset: 0, limit: 200, query: "", kind: "", agent: "" }),
    enabled: searchOpen,
    refetchInterval: false,
  });
  const deferred = useDeferredValue(queryText);
  const q = useQuery({
    queryKey: ["messages", "group", deferred, kind, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["messages", "group", deferred, kind, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind, agent: "" }),
    refetchInterval: auto ? 8000 : false,
    refetchIntervalInBackground: false,
  });
  const lastGroupData=useRef<{key:string;data:typeof q.data}|null>(null); const groupKey=JSON.stringify([deferred,kind]);
  if(q.data)lastGroupData.current={key:groupKey,data:q.data};
  const data=q.data??(lastGroupData.current?.key===groupKey?lastGroupData.current.data:undefined);
  useEffect(() => {
    if (data) onKinds(data.kinds, data.total, data.source);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.total, data?.source]);
  const messages = useMemo(
    () => [...(data?.messages ?? [])].reverse(),
    [data?.messages],
  );
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const inboxMessages = inboxQ.data?.messages ?? [];
  const showInbox = !deferred && !kind && inboxMessages.length > 0;
  useStickToBottom(
    scrollRef,
    messages.length + (showInbox ? inboxMessages.length : 0),
    `group-${kind}-${deferred}`,
  );

  useEffect(()=>{const id=pendingRecordJump.current;if(!id)return;const el=scrollRef.current?.querySelector(`[data-record-id="${CSS.escape(id)}"]`);if(el){pendingRecordJump.current="";el.scrollIntoView({block:"center",behavior:"auto"});}},[focusId,messages,searchOpen]);
  if (q.isPending && !data && !searchOpen) return <p className="py-16 text-center text-sm text-[var(--dim)]">读取群聊…</p>;

  const pickRecord = (id: string) => {
    setSearchOpen(false);
    pendingRecordJump.current=id;
    setFocusId(id);
    onResetFilters();
    if (!messages.some(m=>m.id===id)) setLimit(200);
  };
  return (
    <div>
      <div className="flex items-center justify-between gap-2 pb-2 pt-1">
        <p className="text-[13px] text-[var(--dim)]">大家的往来记录</p>
        <button
          type="button"
          aria-expanded={searchOpen}
          onClick={(e) => {
            if (searchOpen) returnFocusFromCollapse(e.currentTarget);
            setSearchOpen((v) => !v);
          }}
          className="wx3-text-button shrink-0"
        >
          {searchOpen ? "收起查找" : "查找聊天记录"}
        </button>
      </div>
      {searchOpen && (
        <section data-collapse-panel aria-label="查找聊天记录" className="mb-3 rounded-[20px] bg-[var(--surface)] p-3 ring-1 ring-[var(--border)]">
          {searchQ.isPending ? (
            <p className="py-6 text-center text-sm text-[var(--dim)]">读取记录…</p>
          ) : (
            <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RecordSearch
              items={[...(searchQ.data?.messages ?? [])]
                .sort((a: Message, b: Message) => String(b.time).localeCompare(String(a.time)))
                .map((m: Message) => ({ id: m.id, from: m.from, to: m.to, time: m.time, kind: m.kind, text: m.text }))}
              kinds={searchQ.data?.kinds ?? data?.kinds ?? []}
              onPick={pickRecord}
              renderAvatar={(name) => <Avatar name={name} size={44} />}
              displayName={displayName}
              cleanText={cleanRecordText}
              kindLabel={kindLabel}
            /></Suspense></ChunkBoundary>
          )}
          <p className="px-1 pt-2 text-[12px] leading-5 text-[var(--faint)]">
            先搜最近 200 条；更早的用下面的类型筛选翻。
          </p>
        </section>
      )}
      {!searchOpen && !messages.length && !showInbox && <p className="py-12 text-center text-sm text-[var(--dim)]">{q.isError ? "记录读取失败，请刷新重试。" : deferred || kind ? "没有符合的消息，换个词试试。" : "还没有通信记录。"}</p>}
      {data && messages.length > 0 && (
        <>
          <LoadEarlier
            shown={messages.length} loading={q.isFetching} error={q.isError} onRetry={()=>void q.refetch()} limitReached={limit>=200}
            total={data.matched}
            label="条"
            onMore={() => {
              keepScrollAnchor(scrollRef);
              setLimit((v) => Math.min(200, v + 60));
            }}
          />
          {messages.map((m, i) => {
            const prev = messages[i - 1];
            const next = messages[i + 1];
            const continued = Boolean(
              prev &&
                prev.from === m.from &&
                !ACTIVITY_KINDS.has(m.kind) &&
                !ACTIVITY_KINDS.has(prev.kind),
            );
            const runEnd = !next || next.from !== m.from || ACTIVITY_KINDS.has(next.kind);
            return (
              <div
                key={m.id}
                data-record-id={m.id}
                className={focusId === m.id ? "rounded-[20px] ring-2 ring-[var(--accent)]" : ""}
              >
                {showTimeDivider(prev?.time ?? "", m.time) && <ChatTimeDivider value={m.time} />}
                <MessageRow m={m} onBot={onBot} continued={continued} runEnd={runEnd} conversationView />
              </div>
            );
          })}
        </>
      )}
      {showInbox && (
        <>
          <div className="mt-4 flex items-center gap-3" aria-hidden="true">
            <span className="h-px flex-1 bg-[var(--border)]" />
            <span className="text-[12px] font-medium text-[var(--chat-meta)]">与总指挥的传话</span>
            <span className="h-px flex-1 bg-[var(--border)]" />
          </div>
          <InboxThread
            messages={inboxMessages}
            chiefName={chiefName}
            onResend={onResend}
            resendingId={resendingId}
          />
        </>
      )}
    </div>
  );
}

// Keep the reading position when older messages prepend, and stick to the
// newest message while the reader is already at the bottom.
export const anchorStore = new WeakMap<object, number>();
export function keepScrollAnchor(ref: React.RefObject<HTMLDivElement | null>) {
  const el = ref.current;
  if (el) anchorStore.set(el, el.scrollHeight - el.scrollTop);
}
export function useStickToBottom(
  ref: React.RefObject<HTMLDivElement | null>,
  count: number,
  viewKey: string,
  suppressAutoStick = false,
) {
  const stick = useRef(true);
  const lastKey = useRef("");
  const lastCount = useRef(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onScroll = () => {
      stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [ref]);
  useEffect(() => {
    const el = ref.current;
    if (!el || count === 0) return;
    if (suppressAutoStick) {
      lastKey.current = viewKey;
      lastCount.current = count;
      stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
      return;
    }
    const anchor = anchorStore.get(el);
    if (anchor !== undefined) {
      anchorStore.delete(el);
      el.scrollTop = el.scrollHeight - anchor;
      lastCount.current = count;
      return;
    }
    const viewChanged = lastKey.current !== viewKey;
    if (viewChanged) {
      lastKey.current = viewKey;
      stick.current = true;
    }
    if (stick.current) {
      // First paint / view switch: land at the newest message at once.
      // New message while already at the bottom: glide, never jump.
      // Reading older messages (not sticking): never yank the reader.
      if (viewChanged || lastCount.current === 0 || prefersReducedMotion()) {
        el.scrollTop = el.scrollHeight;
      } else if (count !== lastCount.current) {
        el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
      }
    }
    lastCount.current = count;
  }, [ref, count, viewKey, suppressAutoStick]);
}
