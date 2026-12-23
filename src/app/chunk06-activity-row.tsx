// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 1719–2034 行。
import { ChatBubble, ChatTimeDivider } from "./chunk05-long-press-menu";
import { ACTIVITY_KINDS, Avatar, cleanRecordText, clockText, ExpandableText, fnLabel, type InboxMessage, isChief, type Message, parseTime, showTimeDivider, usePrefsCtx, waitedLong } from "./index";
import { type ReactNode, returnFocusFromCollapse, useEffect, useState } from "./externals";

// ---------- conversation rows ----------

export function ActivityRow({
  label,
  time,
  text,
}: {
  label: ReactNode;
  time: string;
  text: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="obs-item">
      <button
        type="button"
        aria-expanded={open}
        onClick={(e) => {
          if (open) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[48px] w-full min-w-0 items-center gap-2 rounded-lg px-2 py-2 text-left text-[15px] leading-6 text-[var(--dim)] hover:bg-[var(--surface-alt)]"
      >
        <span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--faint)]" />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        <span className="shrink-0 tabular-nums text-[var(--faint)]">{clockText(time)}</span>
        <span aria-hidden="true" className={`chevron shrink-0 ${open ? "open" : ""}`}>▾</span>
      </button>
      <div className={`obs-collapse ${open ? "open" : ""}`} inert={!open} aria-hidden={!open}>
        <div>
          <div className="px-2 pb-3 pl-6">
            <ExpandableText text={text} />
          </div>
        </div>
      </div>
    </div>
  );
}

export function MessageRow({
  m,
  onBot,
  continued = false,
  runEnd = true,
  conversationView = false,
}: {
  m: Message;
  onBot: (name: string) => void;
  // Same sender as the message above: no repeated avatar/name, tight
  // 6px spacing; a new sender gets 18px of air. runEnd carries the
  // quiet meta line (kind / who it was for / time) under the bubble.
  continued?: boolean;
  runEnd?: boolean;
  conversationView?: boolean;
}) {
  const { displayName } = usePrefsCtx();
  if (ACTIVITY_KINDS.has(m.kind)) {
    return (
      <ActivityRow
        time={m.time}
        text={m.text}
        label={
          <>
            <span className="font-medium text-[var(--text)]">
              {displayName(m.from)}
            </span>{" "}
            {m.to ? <span className="text-[var(--faint)]"> 对 </span> : null}
            {m.to ? <span className="font-medium text-[var(--text)]">{displayName(m.to)}</span> : null}
            <span className="text-[var(--faint)]">：</span>
            {cleanRecordText(m.text).slice(0, 40)}
          </>
        }
      />
    );
  }
  const mine = m.from === "我";
  // AI 之间互发的话不当聊天气泡：缩成一行旁白「谁 对 谁：一句话」，点开看原文。
  if (!conversationView && !mine && m.to && m.to !== "我") {
    const body = cleanRecordText(m.text);
    const first = (body.split(/(?<=[。！？!?\n])/)[0] ?? body).trim();
    const gist = first.length > 36 ? `${first.slice(0, 36)}…` : first;
    const full = [body, m.causedBy ? `因：${m.causedBy}` : "", m.evidence ? `证据：${m.evidence}` : ""]
      .filter(Boolean)
      .join("\n");
    return (
      <ActivityRow
        time={m.time}
        text={full}
        label={
          <>
            <span className="font-medium text-[var(--text)]">{displayName(m.from)}</span>
            <span className="text-[var(--faint)]"> 对 </span>
            <span className="font-medium text-[var(--text)]">{displayName(m.to)}</span>
            <span className="text-[var(--faint)]">：</span>
            {gist}
          </>
        }
      />
    );
  }
  const meta = (
    <p className={`mt-1 flex flex-wrap items-center gap-x-1.5 px-1 text-[12px] leading-4 text-[var(--chat-meta)] ${mine ? "justify-end" : ""}`}>
      <span className="tabular-nums">{clockText(m.time)}</span>
    </p>
  );
  if (mine) {
    return (
      <div className={`obs-item flex flex-col items-end ${continued ? "mt-1.5" : "mt-[18px]"}`}>
        <div className="max-w-[78%] sm:max-w-[68%]">
          <ChatBubble text={cleanRecordText(m.text)} mine msgKey={`rec:${m.id}`} who="我" />
        </div>
        {runEnd && meta}
      </div>
    );
  }
  return (
    <div className={`obs-item flex items-start gap-2.5 ${continued ? "mt-1.5" : "mt-[18px]"}`}>
      {continued ? (
        <span aria-hidden="true" className="w-9 shrink-0" />
      ) : (
        <button
          type="button"
          aria-label={`打开 ${displayName(m.from)} 的对话`}
          onClick={() => onBot(m.from)}
          className="grp-avatar-btn grid min-h-[44px] min-w-[44px] shrink-0 place-items-start justify-items-start"
        >
          <Avatar name={m.from} chief={isChief(m.from, m.fn)} size={36} />
        </button>
      )}
      <div className="min-w-0 max-w-[78%] sm:max-w-[68%]">
        {!continued && (
          <p className="mb-1 px-1 text-[13px] font-medium leading-4 text-[var(--dim)]">
            <button type="button" onClick={() => onBot(m.from)} className="grp-name-btn min-h-0 hover:underline">
              {displayName(m.from)}
            </button>
          </p>
        )}
        {conversationView && m.to && m.to !== "我" && <p className="wx3-message-to">发给 {displayName(m.to)}</p>}
        <ChatBubble text={cleanRecordText(m.text)} mine={false} msgKey={`rec:${m.id}`} who={displayName(m.from)} />
        {(m.causedBy || m.evidence) && (
          <div className="mt-2 space-y-1 border-l-2 border-[var(--chat-line)] pl-3 text-[13px] leading-5 text-[var(--dim)]">
            {m.causedBy && (
              <p className="break-words">
                <span className="text-[var(--faint)]">因 </span>
                {m.causedBy}
              </p>
            )}
            {m.evidence && (
              <p className="break-words">
                <span className="text-[var(--faint)]">证据 </span>
                {m.evidence}
              </p>
            )}
          </div>
        )}
        {runEnd && meta}
      </div>
    </div>
  );
}

export function LoadEarlier({shown,total,label,onMore,loading=false,error=false,onRetry,limitReached=false}: {shown:number;total:number;label:string;onMore:()=>void;loading?:boolean;error?:boolean;onRetry?:()=>void;limitReached?:boolean}) {
  if(total<=shown&&!error)return null;
  return <div className="flex items-center gap-2 py-2" aria-busy={loading}><span className="h-px flex-1 bg-[var(--border)]"/><button type="button" disabled={loading||limitReached&&!error} onClick={error&&onRetry?onRetry:onMore} className="min-h-[44px] text-sm text-[var(--dim)] disabled:opacity-60">{loading?"读取历史中…":error?"读取失败 · 重试":limitReached?"已达到当前查询上限":"看更早的"} · {shown} / {total} {label}</button><span className="h-px flex-1 bg-[var(--border)]"/></div>;
}
// ---------- console ↔ chief thread （传话） ----------
// The user talks to the chief (the scheduling lead); the chief answers
// here or delegates to a workstation and reports back. Status is real:
// pending = stored, delivered = chief woken, replied = chief wrote back,
// failed = reason shown, resend available. No fake replies.

// Replies already on screen this session don't re-stream on re-render;
// a reply that lands while watching streams in like a chat answer.
export const seenReplyIds = new Set<string>();

export function InboxThread({
  messages,
  chiefName,
  onResend,
  resendingId,
  emptyText,
}: {
  messages: InboxMessage[];
  chiefName: string;
  onResend: (id: string) => void;
  resendingId: string;
  emptyText?: string;
}) {
  const { displayName } = usePrefsCtx();
  useEffect(() => {
    for (const m of messages) if (m.reply) seenReplyIds.add(m.id);
  }, [messages]);
  if (messages.length === 0) {
    return emptyText ? (
      <div className="flex flex-col items-center px-6 pb-4 pt-10 text-center">
        <Avatar name={chiefName} chief size={64} />
        <p className="mt-3 text-[17px] font-semibold leading-6 text-[var(--text)]">
          {displayName(chiefName)}
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">{emptyText}</p>
      </div>
    ) : null;
  }
  // Flatten to one bubble stream: her message, then his reply, each
  // with its own time. Status sits quietly under her bubble, the way
  // 已读 sits under the blue bubble in the reference.
  type Entry =
    | { kind: "me"; m: InboxMessage; at: string }
    | { kind: "chief"; m: InboxMessage; at: string };
  const entries: Entry[] = [];
  for (const m of messages) {
    entries.push({ kind: "me", m, at: m.createdAt });
    if (m.reply) entries.push({ kind: "chief", m, at: m.repliedAt ?? m.createdAt });
  }
  return (
    <div>
      {entries.map((e, i) => {
        const prev = entries[i - 1];
        const next = entries[i + 1];
        const continued = Boolean(prev && prev.kind === e.kind);
        const runEnd = !next || next.kind !== e.kind;
        const divider = showTimeDivider(prev?.at ?? "", e.at);
        if (e.kind === "chief") {
          return (
            <div key={`${e.m.id}-reply`}>
              {divider && <ChatTimeDivider value={e.at} />}
              <div className={`obs-item flex flex-col items-start ${continued ? "mt-1.5" : divider ? "" : "mt-[18px]"}`}>
                <div className="max-w-[78%] sm:max-w-[68%]">
                  <ChatBubble
                    msgKey={`inbox:${e.m.id}:reply`}
                    who={displayName(chiefName)}
                    text={e.m.reply}
                    mine={false}
                    streamOnMount={Boolean(
                      e.m.repliedAt &&
                        !seenReplyIds.has(e.m.id) &&
                        Date.now() - (parseTime(e.m.repliedAt) ?? 0) < 5 * 60 * 1000,
                    )}
                  />
                </div>
              </div>
            </div>
          );
        }
        const m = e.m;
        return (
          <div key={m.id}>
            {divider && <ChatTimeDivider value={e.at} />}
            <div className={`obs-item flex flex-col items-end ${continued ? "mt-1.5" : divider ? "" : "mt-[18px]"}`}>
              {m.contextName && (
                <p className="mb-1 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                  关于{displayName(m.contextName)}
                  {m.contextFn ? `（做${fnLabel(m.contextFn)}这块）` : ""}
                </p>
              )}
              <div className="max-w-[78%] sm:max-w-[68%]">
                <ChatBubble text={m.text} mine msgKey={`inbox:${m.id}`} who="我" />
              </div>
              {(runEnd || m.status === "failed") && (
                <p className="mt-1 flex flex-wrap items-center justify-end gap-x-2 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                  {m.status === "failed" ? (
                    <>
                      <span className="font-medium text-[var(--red)]">{m.delivery === "saved-local" ? "已保存本地草稿 · " : m.delivery === "local-draft" ? "本地草稿 · " : ""}{m.error || "没发出去"}</span>
                      <button
                        type="button"
                        disabled={resendingId === m.id}
                        onClick={() => onResend(m.id)}
                        className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                      >
                        {resendingId === m.id ? "重发中…" : "重发"}
                      </button>
                    </>
                  ) : (
                    <>
                      <span>
                        {m.status === "replied"
                          ? "已读"
                          : m.status === "delivered"
                            ? "已送到总指挥，等回复"
                            : "送到未确认（Not confirmed）"}
                      </span>
                      {m.status !== "replied" && waitedLong(m.updatedAt) && (
                        <button
                          type="button"
                          aria-label="催一下总指挥回复这条"
                          disabled={resendingId === m.id}
                          onClick={() => onResend(m.id)}
                          className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                        >
                          {resendingId === m.id ? "催中…" : "催一下"}
                        </button>
                      )}
                    </>
                  )}
                </p>
              )}
            </div>
          </div>
        );
      })}
      {(() => {
        const last = messages[messages.length - 1];
        if (!last || (last.status !== "pending" && last.status !== "delivered"))
          return null;
        return (
          <div className="obs-item mt-[18px] flex" role="status" aria-label="等总指挥回复中">
            <p className="flex items-center gap-2 rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 text-[14px] leading-6 text-[var(--dim)]">
              <span aria-hidden="true" className="live-dot h-2 w-2 rounded-full bg-[var(--green)]" />
              {last.status === "delivered"
                ? "总指挥已收到，正在处理，回复会直接出现在这里…"
                : "正在送到总指挥…"}
            </p>
          </div>
        );
      })()}
    </div>
  );
}
