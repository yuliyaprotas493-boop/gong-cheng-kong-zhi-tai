import type { MuseV9Model } from "./shellModel";
import { DOT_REACTIONS } from "./shellLabels";
import { safeCopyText } from "./storage";

export function ContextMenus({ m }: { m: MuseV9Model }) {
  const { setMode, setSheetTarget, toast, setToast, showToast, setThreads, setReplyTarget, cardCtx, setCardCtx, msgCtx, setMsgCtx, activeThread, quoteIntoChat, toggleReaction } = m;
  return (
    <>
      {cardCtx ? (
        <div className="mv9-ctx-overlay" role="dialog" aria-modal="true" onClick={() => setCardCtx(null)}>
          <div className="mv9-ctx-preview" onClick={(e) => e.stopPropagation()}>
            <div className="mv9-compact-left">
              <span className={`mv9-dot is-${cardCtx.kind}`} aria-hidden="true" />
              <span className="mv9-compact-title">{cardCtx.title}</span>
            </div>
            {cardCtx.sub ? <p className="mv9-card-desc">{cardCtx.sub}</p> : null}
          </div>
          <div className="mv9-ctx-menu" role="menu" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              className="mv9-ctx-item"
              onClick={() => quoteIntoChat(cardCtx.kind, cardCtx.title)}
            >
              <span>引用到对话</span>
              <span>↗</span>
            </button>
            {!cardCtx.inSheet && cardCtx.kind !== "create" ? (
              <button
                type="button"
                className="mv9-ctx-item"
                onClick={() => {
                  const { kind, id } = cardCtx;
                  setCardCtx(null);
                  setSheetTarget({ kind, id });
                  setMode("sheet");
                }}
              >
                <span>展开详情</span>
              </button>
            ) : null}
            <button
              type="button"
              className="mv9-ctx-item"
              onClick={() => {
                const payload = cardCtx.sub ? `${cardCtx.title}\n${cardCtx.sub}` : cardCtx.title;
                setCardCtx(null);
                void safeCopyText(payload).then((ok) => showToast(ok ? "已复制" : "复制失败"));
              }}
            >
              <span>复制文本</span>
            </button>
          </div>
        </div>
      ) : null}

      {/* Chat Message Long-Press Frosted Focus Overlay */}
      {msgCtx ? (
        <div className="mv9-ctx-overlay" role="dialog" aria-modal="true" onClick={() => setMsgCtx(null)}>
          <div className="mv9-react-pill" onClick={(e) => e.stopPropagation()}>
            {DOT_REACTIONS.map((emoji) => (
              <button key={emoji} type="button" onClick={() => toggleReaction(msgCtx.id, emoji)}>
                {emoji}
              </button>
            ))}
          </div>
          <div className="mv9-ctx-preview" onClick={(e) => e.stopPropagation()}>
            <div>{msgCtx.text}</div>
          </div>
          <div className="mv9-ctx-menu" role="menu" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              className="mv9-ctx-item"
              onClick={() => {
                setReplyTarget(msgCtx);
                setMsgCtx(null);
              }}
            >
              <span>回复</span>
            </button>
            <button
              type="button"
              className="mv9-ctx-item"
              onClick={() => {
                const txt = msgCtx.text;
                setMsgCtx(null);
                void safeCopyText(txt).then((ok) => showToast(ok ? "已复制" : "复制失败"));
              }}
            >
              <span>复制</span>
            </button>
            <button
              type="button"
              className="mv9-ctx-item"
              style={{ color: "#e5484d" }}
              onClick={() => {
                const id = msgCtx.id;
                setThreads((prev) =>
                  prev.map((t) =>
                    t.id === activeThread.id ? { ...t, messages: t.messages.filter((m) => m.id !== id) } : t,
                  ),
                );
                setMsgCtx(null);
              }}
            >
              <span>删除</span>
            </button>
          </div>
        </div>
      ) : null}

      {/* Toast */}
      {toast ? (
        <div className="mv9-toast" role="status" aria-live="polite">
          <span>{toast.text}</span>
          {toast.undo ? (
            <button
              type="button"
              onClick={() => {
                const fn = toast.undo;
                setToast(null);
                fn?.();
              }}
            >
              撤回
            </button>
          ) : null}
        </div>
      ) : null}
    </>
  );
}
