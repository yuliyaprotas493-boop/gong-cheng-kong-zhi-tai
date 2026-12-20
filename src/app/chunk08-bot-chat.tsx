// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 2265–2630 行。
import { ACTIVITY_KINDS, ActivityRow, activityText, Avatar, type Bot, ChatBubble, ChatTimeDivider, cleanRecordText, clockText, CopyPathRow, DetailLine, effortText, ExpandableText, fnLabel, Icon, ICON, InboxThread, isChief, keepScrollAnchor, kindLabel, LoadEarlier, MessageRow, modelText, plainTaskSentence, showTimeDivider, type Task, taskStale, usePrefsCtx, useStickToBottom } from "./index";
import { api, BottomSheet, useDeferredValue, useEffect, useMemo, useQuery, useRef, useState } from "./externals";

// ---------- one bot's continuous conversation ----------

export function BotChat({
  bot,
  sameModel,
  queryText,
  auto,
  chiefBot,
  tabRequest,
  onBot,
  onSingle,
  onProfile,
  onResend,
  resendingId,
  scrollRef,
}: {
  bot: Bot;
  sameModel: { index: number; total: number } | null;
  queryText: string;
  auto: boolean;
  chiefBot: boolean;
  tabRequest: { tab: "inbox" | "route" | "traffic"; nonce: number } | null;
  onBot: (name: string) => void;
  onSingle: (bot: Bot) => void;
  onProfile: (bot: Bot) => void;
  onResend: (id: string) => void;
  resendingId: string;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const { displayName, noteOf } = usePrefsCtx();
  // The chief's conversation opens on the 传话 thread — that's where the
  // user talks to the scheduling lead and reads replies.
  const [tab, setTab] = useState<"inbox" | "route" | "traffic">(
    chiefBot ? "inbox" : "route",
  );
  useEffect(() => {
    if (tabRequest && (tabRequest.tab !== "inbox" || chiefBot)) {
      setTab(tabRequest.tab);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabRequest?.nonce]);
  const [limit, setLimit] = useState(60);
  const deferred = useDeferredValue(queryText);
  const route = useQuery({
    queryKey: ["agent-route", bot.name, deferred, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["agent-route", bot.name, deferred, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () => api.getAgentRoute({ name: bot.name, query: deferred, limit }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "route",
  });
  const traffic = useQuery({
    queryKey: ["messages", "bot", bot.name, deferred, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["messages", "bot", bot.name, deferred, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind: "", agent: bot.name }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "traffic",
  });
  const routeLast=useRef<{key:string;data:typeof route.data}|null>(null), trafficLast=useRef<{key:string;data:typeof traffic.data}|null>(null);const historyKey=JSON.stringify([bot.name,deferred]);
  if(route.data)routeLast.current={key:historyKey,data:route.data}; if(traffic.data)trafficLast.current={key:historyKey,data:traffic.data};
  const routeData=route.data??(routeLast.current?.key===historyKey?routeLast.current.data:undefined),trafficData=traffic.data??(trafficLast.current?.key===historyKey?trafficLast.current.data:undefined);
  const nodes = routeData?.nodes ?? [];
  const trafficMsgs = useMemo(()=>[...(trafficData?.messages??[])].reverse(),[trafficData?.messages]);
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
    enabled: chiefBot,
  });
  const inboxMessages = inboxQ.data?.messages ?? [];
  useStickToBottom(
    scrollRef,
    tab === "route"
      ? nodes.length
      : tab === "traffic"
        ? trafficMsgs.length
        : inboxMessages.length,
    `bot-${bot.name}-${tab}-${deferred}`,
  );

  // The chief's page IS the chat: bubbles full-screen, nothing else.
  // His records live one tap away behind 记录, not as tabs over the talk.
  if (chiefBot && tab === "inbox") {
    return (
      <div>
        <div className="flex justify-center pb-1 pt-1">
          <button
            type="button"
            aria-label="看总指挥说过的话和往来记录"
            onClick={() => setTab("route")}
            className="flex min-h-[44px] items-center rounded-full bg-[var(--bubble-other)] px-4 py-1.5 text-[13px] font-medium text-[var(--dim)]"
          >
            记录
          </button>
        </div>
        {inboxQ.isPending ? (
          <p className="py-16 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
        ) : (
          <InboxThread
            messages={inboxMessages}
            chiefName={bot.name}
            onResend={onResend}
            resendingId={resendingId}
            emptyText="有事在下面打字发给他就行，他会回复，或者转给干活的人。"
          />
        )}
      </div>
    );
  }
  return (
    <div>
      {chiefBot ? (
        <div className="flex justify-center pb-2 pt-1">
          <button
            type="button"
            aria-label="回到跟总指挥的聊天"
            onClick={() => setTab("inbox")}
            className="flex min-h-[44px] items-center gap-1 rounded-full bg-[var(--bubble-me)] px-4 py-1.5 text-[13px] font-medium text-white"
          >
            <Icon d={ICON.back} size={14} />
            回到聊天
          </button>
        </div>
      ) : (
        <>
          <div className="flex items-center gap-3 pb-3 pt-1">
            <Avatar name={bot.name} running={bot.running} chief={isChief(bot.name, bot.fn)} size={52} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[17px] font-semibold leading-6 text-[var(--text)]">
                {displayName(bot.name)}
              </p>
              <p className="one-line text-[13px] leading-5 text-[var(--dim)]">
                {noteOf(bot.name) || `做${fnLabel(bot.fn)}这块`}
                {bot.running ? " · 正在干活" : bot.stale ? " · 可能卡住了" : ""}
                {bot.last ? ` · 最近 ${clockText(bot.last)}` : ""}
              </p>
              <p className="one-line hidden text-[12px] leading-4 text-[var(--faint)] md:block">
                {modelText(bot.model)} · {effortText(bot.effort)} · 共 {bot.count} 条记录
                {sameModel && sameModel.total > 1
                  ? ` · 同模型还有 ${sameModel.total - 1} 个人，各聊各的互不通`
                  : ""}
              </p>
            </div>
          </div>
          <div className="compact-profile-actions">
            <button
              type="button"
              aria-label={`跟${displayName(bot.name)}单聊派活`}
              onClick={() => onSingle(bot)}
              className="compact-profile-main"
            >
              <Icon d={ICON.chat} size={18} />
              发消息 / 派活
            </button>
            <button
              type="button"
              aria-label={`看${displayName(bot.name)}的档案`}
              onClick={() => onProfile(bot)}
              className="compact-action"
            >
              档案
            </button>
          </div>
        </>
      )}
      <div className="sticky top-0 z-10 -mt-1 bg-[var(--chat-bg)] py-2">
        <div className="compact-profile-tabs" role="tablist" aria-label="看他的哪部分">
          {(
            [
              ["route", "发言记录"],
              ["traffic", "协作记录"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => {
                setTab(id);
                setLimit(60);
              }}
              className={`flex min-h-[44px] flex-1 items-center justify-center whitespace-nowrap rounded-full px-3.5 py-2 text-[15px] font-medium sm:flex-none ${
                tab === id
                  ? "bg-[var(--surface)] text-[var(--text)] shadow-sm"
                  : "text-[var(--dim)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {(bot.running || bot.stale) && bot.thinking && (
        <div className="mt-4 max-w-[78%] rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 sm:max-w-[68%]">
          <p className="text-sm font-medium text-[var(--dim)]">
            {bot.running ? "正在想" : "最后记录的想法"}<span className="think-cursor">▍</span>
          </p>
          <div className="mt-1.5">
            <ExpandableText text={cleanRecordText(bot.thinking)} dim />
          </div>
        </div>
      )}

      {tab === "route" || tab === "inbox" ? (
        route.isPending && !routeData ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">读取对话…</p>
        ) : nodes.length === 0 ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">
            {deferred ? "没有找到这样的话。" : "他还没有留下记录。"}
          </p>
        ) : (
          <div>
            <LoadEarlier
              shown={nodes.length} loading={route.isFetching} error={route.isError} onRetry={()=>void route.refetch()} limitReached={limit>=1000}
              total={routeData?.matched ?? nodes.length}
              label="条"
              onMore={() => {
                keepScrollAnchor(scrollRef);
                setLimit((v) => Math.min(1000, v + 120));
              }}
            />
            {nodes.map((n, i) => {
              if (ACTIVITY_KINDS.has(n.kind)) {
                return (
                  <ActivityRow
                    key={`${n.time}-${i}`}
                    time={n.time}
                    text={n.text}
                    label={
                      <>
                        {kindLabel(n.kind)}
                        {n.to ? ` → ${displayName(n.to)}` : ""} · {cleanRecordText(n.text).slice(0, 60)}
                      </>
                    }
                  />
                );
              }
              const prev = nodes[i - 1];
              const next = nodes[i + 1];
              const continued = Boolean(prev && !ACTIVITY_KINDS.has(prev.kind));
              const runEnd = !next || ACTIVITY_KINDS.has(next.kind);
              return (
                <div key={`${n.time}-${i}`}>
                  {showTimeDivider(prev?.time ?? "", n.time) && <ChatTimeDivider value={n.time} />}
                  <div className={`obs-item flex flex-col items-start ${continued ? "mt-1.5" : "mt-[18px]"}`}>
                    <div className="max-w-[78%] sm:max-w-[68%]">
                      <ChatBubble text={cleanRecordText(n.text)} mine={false} msgKey={`route:${bot.name}:${n.time}`} who={displayName(bot.name)} />
                    </div>
                    {(n.causedBy || n.evidence) && (
                      <div className="mt-2 max-w-[78%] space-y-1 border-l-2 border-[var(--chat-line)] pl-3 text-[13px] leading-5 text-[var(--dim)]">
                        {n.causedBy && (
                          <p className="break-words">
                            <span className="text-[var(--faint)]">因 </span>
                            {n.causedBy}
                          </p>
                        )}
                        {n.evidence && (
                          <p className="break-words">
                            <span className="text-[var(--faint)]">证据 </span>
                            {n.evidence}
                          </p>
                        )}
                      </div>
                    )}
                    {runEnd && (
                      <p className="mt-1 flex flex-wrap items-center gap-x-1.5 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                        <span>{kindLabel(n.kind)}</span>
                        {n.to && (
                          <button type="button" onClick={() => onBot(n.to)} className="min-h-0 hover:underline">
                            说给{displayName(n.to)}
                          </button>
                        )}
                        <span className="tabular-nums">{clockText(n.time)}</span>
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )
      ) : traffic.isPending && !trafficData ? (
        <p className="py-16 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
      ) : trafficMsgs.length === 0 ? (
        <p className="py-16 text-center text-sm text-[var(--dim)]">没有他跟别人的往来记录。</p>
      ) : (
        <div>
          <LoadEarlier
            shown={trafficMsgs.length} loading={traffic.isFetching} error={traffic.isError} onRetry={()=>void traffic.refetch()} limitReached={limit>=200}
            total={trafficData?.matched ?? trafficMsgs.length}
            label="条"
            onMore={() => {
              keepScrollAnchor(scrollRef);
              setLimit((v) => Math.min(200, v + 60));
            }}
          />
          {trafficMsgs.map((m, i) => {
            const prev = trafficMsgs[i - 1];
            const next = trafficMsgs[i + 1];
            const continued = Boolean(
              prev && prev.from === m.from && !ACTIVITY_KINDS.has(m.kind) && !ACTIVITY_KINDS.has(prev.kind),
            );
            const runEnd = !next || next.from !== m.from || ACTIVITY_KINDS.has(next.kind);
            return (
              <div key={m.id}>
                {showTimeDivider(prev?.time ?? "", m.time) && <ChatTimeDivider value={m.time} />}
                <MessageRow m={m} onBot={onBot} continued={continued} runEnd={runEnd} />
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ---------- quiet panels: tasks / disputes / replay / budget ----------

// Orca-style task board: state-machine status + last real activity per
// task, decision gates pinned on top, parallel tasks compared side by
// side, and per-task branch / worktree / filesModified / diff. Fields the
// data source has not provided read 数据源未接 — never invented.
export function TaskFields({ t, now }: { t: Task; now: number }) {
  const [selected,setSelected]=useState("");
  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: "现在怎样", value: plainTaskSentence(t, now) },
    {
      label: "最后动静",
      value: t.lastActivityAt
        ? `${clockText(t.lastActivityAt)} · ${activityText(t, now)}`
        : "无活动记录",
    },
    { label: "分支", value: t.branch || "暂无", mono: !!t.branch },
    { label: "单独的工作间", value: t.worktree || "暂无", mono: !!t.worktree },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? `${t.filesModified.length} 个文件`
          : "暂无",
    },
    { label: "改动大概", value: t.diffSummary || "暂无" },
    { label: "预览", value: t.previewUrl || "暂无", mono: !!t.previewUrl },
  ];
  return (
    <div className="space-y-1.5">
      {rows.slice(0,2).map(r=><DetailLine key={r.label} label={r.label} value={r.value}/>)}
      <div className="grp p-3 space-y-2" aria-label="任务详情"><div className="flex justify-between"><b>详情</b><span className="wx3-meta">{rows.slice(2).filter(r=>r.value!=="暂无").length}/5 项有记录</span></div><div className="grid grid-cols-2 gap-2">{rows.slice(2).map(r=><button type="button" key={r.label} aria-pressed={selected===r.label} onClick={()=>setSelected(r.label)} className="min-h-[48px] border border-[var(--border)] rounded-lg p-2 text-left text-sm"><span style={{color:r.value==="暂无"?"var(--dim)":"var(--accent)"}}>{r.value==="暂无"?"○":"●"}</span> {r.label}</button>)}</div></div><BottomSheet open={!!selected} title={selected||"技术证据"} onClose={()=>setSelected("")}><div className="space-y-3"><p className="break-all">{rows.find(r=>r.label===selected)?.value}</p>{selected==="改过的文件"&&t.filesModified.map((f,i)=><CopyPathRow key={`${f}-${i}`} path={f}/>)}{rows.find(r=>r.label===selected)?.mono&&<CopyPathRow path={rows.find(r=>r.label===selected)!.value}/>}</div></BottomSheet>
      {taskStale(t, now) && (
        <p className="text-sm font-medium text-[var(--amber)]">
          记着在做，但{t.lastActivityAt ? "最后动静已超过半小时" : "一直没有动静记录"}
          ，可能卡住，我没把它算成正在做。
        </p>
      )}
      {t.statusNote && (
        <div>
          <p className="text-[15px] font-medium text-[var(--text)]">备注</p>
          <ExpandableText text={t.statusNote} />
        </div>
      )}
    </div>
  );
}