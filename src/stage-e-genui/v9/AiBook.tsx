import { useRef } from "react";
import type { MuseV9Model } from "./shellModel";
import type { V9ChatThread } from "./types";

export function AiBook({ m }: { m: MuseV9Model }) {
  const gestureRef = useRef<{ x: number; y: number; left: number } | null>(null);
  const closeBook = () => {
    m.setMode("idle");
    m.setSpace(m.returnOrigin.space);
  };
  const point = (e: React.TouchEvent) => e.changedTouches[0] ?? e.touches[0];
  return (
    <>
      {/* 3-Page AI Book (创作 ↔ 对话 ↔ 脉络) */}
      {m.mode === "ai_book" ? (
        <section className="mv9-book" aria-label="对话空间">
          <div
            className="mv9-book-top"
            style={{ justifyContent: "center" }}
            onDoubleClick={closeBook}
            onTouchStart={(e) => {
              const t0 = point(e);
              gestureRef.current = { x: t0.clientX, y: t0.clientY, left: -1 };
            }}
            onTouchEnd={(e) => {
              const start = gestureRef.current;
              gestureRef.current = null;
              if (!start) return;
              const t0 = point(e);
              const dx = t0.clientX - start.x;
              const dy = t0.clientY - start.y;
              if (dy > 70 && dy > Math.abs(dx)) closeBook();
            }}
          >
            <div className="mv9-seg" style={{ margin: 0, width: 174 }}>
              {([[0, "创作"], [1, "对话"], [2, "脉络"]] as [number, string][]).map(([pIdx, lbl]) => (
                <button
                  key={pIdx}
                  type="button"
                  className={`mv9-seg-btn${m.bookPage === pIdx ? " is-active" : ""}`}
                  onClick={() => {
                    m.bookUserSwipedRef.current = true;
                    m.forceBookPage(pIdx);
                  }}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          <div
            className="mv9-book-pager"
            ref={m.bookPagerRef}
            onTouchStart={(e) => {
              m.bookUserSwipedRef.current = true;
              const t0 = point(e);
              const pager = m.bookPagerRef.current;
              gestureRef.current = { x: t0.clientX, y: t0.clientY, left: pager?.scrollLeft ?? 0 };
            }}
            onTouchEnd={(e) => {
              const start = gestureRef.current;
              gestureRef.current = null;
              if (!start || start.left > 8) return;
              const t0 = point(e);
              const dx = t0.clientX - start.x;
              const dy = t0.clientY - start.y;
              if (dx > 70 && dx > Math.abs(dy)) closeBook();
            }}
            onScroll={() => {
              const p = m.bookPagerRef.current;
              if (p && p.clientWidth > 0) {
                m.setBookPage(Math.round(p.scrollLeft / p.clientWidth));
              }
            }}
          >
            {/* Page 0: 创作 */}
            <div className="mv9-book-page" style={{ padding: 20 }}>

            </div>

            {/* Page 1: 对话 (Dot-caliber serene chat, text-only Muse header) */}
            <div className="mv9-book-page">
              <div className="mv9-chat-header">
                <button
                  type="button"
                  className="mv9-btn mv9-btn-ghost"
                  aria-label="历史"
                  onClick={() => {
                    const nextIdx = (m.threads.findIndex((t) => t.id === m.activeThread.id) + 1) % m.threads.length;
                    m.setActiveThreadId(m.threads[nextIdx].id);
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
                    m.setThreads((prev) => [nt, ...prev]);
                    m.setActiveThreadId(nt.id);
                  }}
                >
                  +
                </button>
              </div>

              <div
                className={`mv9-chat-stream${m.showTimestamps ? " show-timestamps" : ""}`}
                onTouchStart={(e) => {
                  m.pressStartRef.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
                }}
                onTouchMove={(e) => {
                  if (m.pressStartRef.current && m.pressStartRef.current.x - e.touches[0].clientX > 28) {
                    m.setShowTimestamps(true);
                  }
                }}
                onTouchEnd={() => m.setShowTimestamps(false)}
              >
                {m.activeThread.messages.map((msg) => {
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
                            m.setMsgCtx(msg);
                          }}
                        >
                          {msg.text}
                          {msg.reactions?.length ? (
                            <span className="mv9-react-badge">{msg.reactions.join("")}</span>
                          ) : null}
                          <span className="mv9-time-rail">{msg.time}</span>
                        </div>
                      </div>
                    );
                  })}
              </div>

              {m.pendingQuotes.length > 0 ? (
                <div className="mv9-attach-strip">
                  {m.pendingQuotes.map((q, idx) => (
                    <span key={q.title} className="mv9-quote-chip">
                      <span className={`mv9-dot is-${q.kind}`} aria-hidden="true" />
                      <span>{q.title}</span>
                      <button
                        type="button"
                        aria-label="移除引用"
                        onClick={() => m.setPendingQuotes((prev) => prev.filter((_, i) => i !== idx))}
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
                    m.replyTarget
                      ? "回复"
                      : m.pendingQuotes.length > 0
                        ? `聊聊「${m.pendingQuotes[0].title}」…`
                        : "问 Muse 点消息…"
                  }
                  value={m.chatInput}
                  onChange={(e) => m.setChatInput(e.currentTarget.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      m.sendChatMessage();
                    }
                  }}
                />
                <button
                  type="button"
                  className="mv9-send-btn"
                  aria-label="发送"
                  onClick={() => m.sendChatMessage()}
                >
                  ↑
                </button>
              </div>
            </div>

            {/* Page 2: 脉络 */}
            <div className="mv9-book-page" style={{ padding: 20 }}>
              <div className="mv9-card-list">
                {m.deliverables.map((d) => (
                  <article key={d.id} className="mv9-card is-collapsed">
                    <div className="mv9-compact-row">
                      <span className="mv9-compact-title">{d.title}</span>
                      <span className="mv9-compact-meta">{d.metric}</span>
                    </div>
                  </article>
                ))}
              </div>
            </div>
          </div>
        </section>
      ) : null}

    </>
  );
}
