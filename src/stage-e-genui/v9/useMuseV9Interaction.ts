// Muse V9 交互：AI 书翻页、对话本机草稿、长按/单击/双击手势、引用与 Esc 关闭。由 MuseV9Shell 拆出，行为不变。
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { defaultChatThreads } from "./adapters";
import { formatNowTime, loadV9ChatThreads, saveV9ChatThreads } from "./storage";
import type { V9ChatMessage, V9ChatThread, V9QuoteAttachment, V9QuoteKind, V9Space } from "./types";
import type { MuseV9Core } from "./useMuseV9Core";

export function useMuseV9Interaction(core: MuseV9Core) {
  const { space, mode, showToast, setMode, setSheetTarget, setReturnOrigin, setExpandedId, setBloomId } = core;

  // AI Book (Page 0 创作 / Page 1 对话 / Page 2 脉络)
  const [bookPage, setBookPage] = useState(1);
  const bookPagerRef = useRef<HTMLDivElement | null>(null);
  const bookUserSwipedRef = useRef(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  // Dot Chat state (persisted in localStorage)
  const [threads, setThreads] = useState<V9ChatThread[]>(() => loadV9ChatThreads(defaultChatThreads()));
  const [activeThreadId, setActiveThreadId] = useState<string>(() => threads[0]?.id ?? "th-main");
  const [chatInput, setChatInput] = useState("");
  const [pendingQuotes, setPendingQuotes] = useState<V9QuoteAttachment[]>([]);
  const [replyTarget, setReplyTarget] = useState<V9ChatMessage | null>(null);
  const [showTimestamps, setShowTimestamps] = useState(false);

  useEffect(() => {
    saveV9ChatThreads(threads);
  }, [threads]);

  // Long-press context menus (cards + chat messages)
  const [cardCtx, setCardCtx] = useState<{ kind: V9QuoteKind; id: string; title: string; sub: string; inSheet: boolean } | null>(null);
  const [msgCtx, setMsgCtx] = useState<V9ChatMessage | null>(null);
  const pressTimerRef = useRef<number | null>(null);
  const pressStartRef = useRef<{ x: number; y: number } | null>(null);
  const pendingTapRef = useRef<{ id: string; time: number; timer: number | null } | null>(null);
  const modeSeqRef = useRef(0);

  const activeThread = useMemo(
    () => threads.find((t) => t.id === activeThreadId) ?? threads[0],
    [threads, activeThreadId],
  );

  // Deterministic book pager landing (bypasses CSS smooth & snap race)
  const forceBookPage = useCallback((target: number) => {
    const pager = bookPagerRef.current;
    setBookPage(target);
    if (!pager) return;
    void pager.offsetWidth;
    const w = pager.clientWidth;
    if (w <= 0) return;
    const prevSnap = pager.style.scrollSnapType;
    pager.style.scrollSnapType = "none";
    pager.scrollLeft = target * w;
    void pager.offsetWidth;
    pager.style.scrollSnapType = prevSnap;
  }, []);

  const enterAiBook = useCallback(
    (sourceSpace: V9Space) => {
      modeSeqRef.current += 1;
      const seq = modeSeqRef.current;
      bookUserSwipedRef.current = false;
      setReturnOrigin({ space: sourceSpace, scrollTop: scrollRef.current?.scrollTop ?? 0 });
      setMode("ai_book");
      requestAnimationFrame(() => {
        if (modeSeqRef.current !== seq) return;
        forceBookPage(1);
        requestAnimationFrame(() => {
          if (modeSeqRef.current !== seq || bookUserSwipedRef.current) return;
          forceBookPage(1);
        });
      });
    },
    [forceBookPage],
  );

  const quoteIntoChat = useCallback(
    (kind: V9QuoteKind, title: string) => {
      const clean = title.trim();
      const short = clean.length > 16 ? clean.slice(0, 16) + "…" : clean;
      setPendingQuotes((prev) =>
        prev.some((q) => q.title === short) ? prev : [...prev, { kind, title: short }],
      );
      setCardCtx(null);
      setSheetTarget(null);
      enterAiBook(space);
    },
    [enterAiBook, space],
  );

  // Escape topmost-layer priority dismissal
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (cardCtx) {
        setCardCtx(null);
        return;
      }
      if (msgCtx) {
        setMsgCtx(null);
        return;
      }
      if (replyTarget) {
        setReplyTarget(null);
        return;
      }
      if (mode !== "idle") {
        setMode("idle");
        setSheetTarget(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cardCtx, msgCtx, replyTarget, mode]);

  // Long-press helpers (cancels cleanly on >10px scroll/swipe)
  const cancelPress = useCallback(() => {
    if (pressTimerRef.current) {
      window.clearTimeout(pressTimerRef.current);
      pressTimerRef.current = null;
    }
    pressStartRef.current = null;
  }, []);

  const startCardLongPress = useCallback(
    (e: React.TouchEvent, item: { kind: V9QuoteKind; id: string; title: string; sub: string; inSheet: boolean }) => {
      if (e.touches.length !== 1) return;
      cancelPress();
      const t = e.touches[0];
      pressStartRef.current = { x: t.clientX, y: t.clientY };
      pressTimerRef.current = window.setTimeout(() => {
        pressTimerRef.current = null;
        if (navigator.vibrate) {
          try { navigator.vibrate(10); } catch { /* ignore */ }
        }
        setCardCtx(item);
      }, 400);
    },
    [cancelPress],
  );

  const moveCardLongPress = useCallback(
    (e: React.TouchEvent) => {
      if (!pressStartRef.current || !pressTimerRef.current || e.touches.length !== 1) return;
      const t = e.touches[0];
      if (Math.hypot(t.clientX - pressStartRef.current.x, t.clientY - pressStartRef.current.y) > 10) {
        cancelPress();
      }
    },
    [cancelPress],
  );

  // 3-Stage Dynamic Island tap handler (230ms single vs 280ms double-tap)
  const handleCardTap = useCallback((kind: V9QuoteKind, id: string) => {
    const now = performance.now();
    const pending = pendingTapRef.current;
    if (pending && pending.id === id && now - pending.time <= 280) {
      if (pending.timer) window.clearTimeout(pending.timer);
      pendingTapRef.current = null;
      setSheetTarget({ kind, id });
      setMode("sheet");
      return;
    }
    if (pending?.timer) window.clearTimeout(pending.timer);
    const timer = window.setTimeout(() => {
      pendingTapRef.current = null;
      setExpandedId((curr) => {
        const next = curr === id ? null : id;
        if (next) {
          setBloomId(next);
          window.setTimeout(() => setBloomId((b) => (b === next ? null : b)), 380);
        }
        return next;
      });
    }, 230);
    pendingTapRef.current = { id, time: now, timer };
  }, []);

  const sendChatMessage = useCallback(() => {
    const text = chatInput.trim();
    if (!text && pendingQuotes.length === 0) return;
    const userMsg: V9ChatMessage = {
      id: `m-u-${Date.now().toString(36)}`,
      role: "user",
      text: text || "（引用草稿）",
      time: formatNowTime(),
      attachments: pendingQuotes.length > 0 ? pendingQuotes.slice() : undefined,
      quote: replyTarget ? replyTarget.text.slice(0, 24) : null,
      reactions: [],
    };
    const nextThreads = threads.map((t) => (t.id === activeThread.id ? { ...t, updatedAt: Date.now(), messages: [...t.messages, userMsg] } : t));
    if (!saveV9ChatThreads(nextThreads)) {
      showToast("本机存储不可用，草稿没存住");
      return;
    }
    setThreads(nextThreads);
    setChatInput("");
    setPendingQuotes([]);
    setReplyTarget(null);
    showToast("已存本机草稿 · 对话未接通，未发送");
  }, [activeThread.id, chatInput, pendingQuotes, replyTarget, showToast, threads]);

  const toggleReaction = useCallback((msgId: string, emoji: string) => {
    setThreads((prev) =>
      prev.map((t) =>
        t.id !== activeThread.id
          ? t
          : {
              ...t,
              messages: t.messages.map((m) => {
                if (m.id !== msgId) return m;
                const list = m.reactions ?? [];
                return { ...m, reactions: list.includes(emoji) ? list.filter((x) => x !== emoji) : [...list, emoji] };
              }),
            },
      ),
    );
    setMsgCtx(null);
  }, [activeThread.id]);

  return {
    bookPage, setBookPage, bookPagerRef, bookUserSwipedRef, scrollRef,
    threads, setThreads, activeThreadId, setActiveThreadId, chatInput, setChatInput,
    pendingQuotes, setPendingQuotes, replyTarget, setReplyTarget, showTimestamps, setShowTimestamps,
    cardCtx, setCardCtx, msgCtx, setMsgCtx, pressStartRef,
    activeThread, forceBookPage, enterAiBook, quoteIntoChat,
    cancelPress, startCardLongPress, moveCardLongPress, handleCardTap,
    sendChatMessage, toggleReaction,
  };
}

export type MuseV9Interaction = ReturnType<typeof useMuseV9Interaction>;
