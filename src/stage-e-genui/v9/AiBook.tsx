import type { MuseV9Model } from "./shellModel";
import type { V9ChatThread } from "./types";
import { SPACE_LABELS } from "./shellLabels";

export function AiBook({ m }: { m: MuseV9Model }) {
  const { mode, setMode, setSpace, returnOrigin, bookPage, setBookPage, bookPagerRef, bookUserSwipedRef, threads, setThreads, setActiveThreadId, chatInput, setChatInput, pendingQuotes, setPendingQuotes, replyTarget, showTimestamps, setShowTimestamps, setMsgCtx, pressStartRef, activeThread, forceBookPage, sendChatMessage } = m;
  return (
    <>
      {mode === "ai_book" ? (
        <section className="mv9-book" aria-label="对话空间">
          <div className="mv9-book-top">
            <button
              type="button"
              className="mv9-btn mv9-btn-ghost"
              onClick={() => {
                setMode("idle");
                setSpace(returnOrigin.space);
              }}
            >
              ‹ {SPACE_LABELS[returnOrigin.space]}
            </button>
            <div className="mv9-seg" style={{ margin: 0, width: 174 }}>
              {([[0, "创作"], [1, "对话"], [2, "脉络"]] as [number, string][]).map(([pIdx, lbl]) => (
                <button
                  key={pIdx}
                  type="button"
                  className={`mv9-seg-btn${bookPage === pIdx ? " is-active" : ""}`}
                  onClick={() => {
                    bookUserSwipedRef.current = true;
                    forceBookPage(pIdx);
                  }}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          <div
            className="mv9-book-pager"
            ref={bookPagerRef}
            onTouchStart={() => { bookUserSwipedRef.current = true; }}
            onScroll={() => {
              const p = bookPagerRef.current;
              if (p && p.clientWidth > 0) {
                setBookPage(Math.round(p.scrollLeft / p.clientWidth));
              }
            }}
          >
            {/* Page 0: 创作（未接通，不放写死卡） */}
            <div className="mv9-book-page" style={{ padding: 20 }}>
              <article className="mv9-card">
                <h3 className="mv9-card-title">创作未接通</h3>
                <p className="mv9-card-desc">这里还没有接后端，不放示例卡充数。接通后再显示真实创作内容。</p>
              </article>
            </div>

            {/* Page 1: 对话 (Dot-caliber serene chat, text-only Muse header) */}
            <div className="mv9-book-page">
              <div className="mv9-chat-header">
                <button
                  type="button"
                  className="mv9-btn mv9-btn-ghost"
                  aria-label="历史"
                  onClick={() => {
                    const nextIdx = (threads.findIndex((t) => t.id === activeThread.id) + 1) % threads.length;
                    setActiveThreadId(threads[nextIdx].id);
                  }}
                >
                  ≡
                </button>
                <span className="mv9-chat-title">Muse</span>
                <button
                  type="button"
                  className="mv9-btn mv9-btn-ghost"
                  aria-label="新对话"
                  onClick={() => {
                    const nt: V9ChatThread = { id: `th-${Date.now().toString(36)}`, title: "Muse", updatedAt: Date.now(), messages: [] };
                    setThreads((prev) => [nt, ...prev]);
                    setActiveThreadId(nt.id);
                  }}
                >
                  +
                </button>
              </div>

              <p className="mv9-card-desc" style={{ padding: "0 20px" }}>对话未接通后端：下面只存本机草稿，不会发送，也没有回复。</p>
              <div
                className={`mv9-chat-stream${showTimestamps ? " show-timestamps" : ""}`}
                onTouchStart={(e) => {
                  pressStartRef.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
                }}
                onTouchMove={(e) => {
                  if (pressStartRef.current && pressStartRef.current.x - e.touches[0].clientX > 28) {
                    setShowTimestamps(true);
                  }
                }}
                onTouchEnd={() => setShowTimestamps(false)}
              >
                {activeThread.messages.length === 0 ? (
                  <p className="mv9-card-desc" style={{ padding: 20 }}>暂无草稿。写下的内容只存本机。</p>
                ) : (
                  activeThread.messages.map((msg, i) => {
                    const isLastUser = msg.role === "user" && i === activeThread.messages.length - 1;
                    return (
                      <div key={msg.id} className={`mv9-msg-row ${msg.role === "user" ? "is-user" : "is-ai"}`}>
                        {msg.quote ? <span className="mv9-read-receipt">↩ {msg.quote}</span> : null}
                        {msg.attachments?.length ? (
                          <div className="mv9-attach-strip" style={{ padding: 0, marginBottom: 4 }}>
                            {msg.attachments.map((att, ai) => (
                              <span key={ai} className="mv9-quote-chip">
                                <span className={`mv9-dot is-${att.kind}`} aria-hidden="true" />
                                <span>{att.title}</span>
                              </span>
                            ))}
                          </div>
                        ) : null}
                        <div
                          className="mv9-bubble"
                          onContextMenu={(e) => {
                            e.preventDefault();
                            setMsgCtx(msg);
                          }}
                        >
                          {msg.text}
                          {msg.reactions?.length ? (
                            <span className="mv9-react-badge">{msg.reactions.join("")}</span>
                          ) : null}
                          <span className="mv9-time-rail">{msg.time}</span>
                        </div>
                        {isLastUser ? <span className="mv9-read-receipt">本机草稿 · 未发送</span> : null}
                      </div>
                    );
                  })
                )}
              </div>

              {pendingQuotes.length > 0 ? (
                <div className="mv9-attach-strip">
                  {pendingQuotes.map((q, idx) => (
                    <span key={q.title} className="mv9-quote-chip">
                      <span className={`mv9-dot is-${q.kind}`} aria-hidden="true" />
                      <span>{q.title}</span>
                      <button
                        type="button"
                        aria-label="移除引用"
                        onClick={() => setPendingQuotes((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
              ) : null}

              <div className="mv9-composer">
                <textarea
                  rows={1}
                  placeholder={
                    replyTarget
                      ? "回复"
                      : pendingQuotes.length > 0
                        ? `聊聊「${pendingQuotes[0].title}」…`
                        : "写本机草稿（未接通，不发送）…"
                  }
                  value={chatInput}
                  onChange={(e) => setChatInput(e.currentTarget.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      sendChatMessage();
                    }
                  }}
                />
                <button
                  type="button"
                  className="mv9-send-btn"
                  aria-label="存本机草稿"
                  onClick={() => sendChatMessage()}
                >
                  存
                </button>
              </div>
            </div>

            {/* Page 2: 脉络（未接通，不重复成果列表） */}
            <div className="mv9-book-page" style={{ padding: 20 }}>
              <article className="mv9-card">
                <h3 className="mv9-card-title">脉络未接通</h3>
                <p className="mv9-card-desc">这里还没有接后端，不拿成果列表重复充数。</p>
              </article>
            </div>
          </div>
        </section>
      ) : null}
    </>
  );
}
