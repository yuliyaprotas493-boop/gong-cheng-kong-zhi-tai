import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { adaptFactsToV9, defaultChatThreads } from "./adapters";
import {
  defaultV9Prefs,
  formatNowTime,
  loadV9ChatThreads,
  loadV9Prefs,
  parseQuickInput,
  safeCopyText,
  saveV9ChatThreads,
  saveV9Prefs,
} from "./storage";
import type {
  V9ChatMessage,
  V9ChatThread,
  V9Decision,
  V9Mode,
  V9Prefs,
  V9QuoteAttachment,
  V9QuoteKind,
  V9ReturnOrigin,
  V9SheetTarget,
  V9Space,
} from "./types";
import type { MuseV9ShellProps } from "./shellProps";

export function useMuseV9State({ facts, view, onIntent }: MuseV9ShellProps) {
  const adapted = useMemo(() => adaptFactsToV9(facts, view), [facts, view]);

  const [mode, setMode] = useState<V9Mode>("idle");
  const [space, setSpace] = useState<V9Space>("decisions");
  const [prefs, setPrefs] = useState<V9Prefs>(() => loadV9Prefs());
  const [decisions, setDecisions] = useState<V9Decision[]>(adapted.decisions);
  const [tasks, setTasks] = useState(adapted.tasks);
  const [deliverables, setDeliverables] = useState(adapted.deliverables);

  // Sync live backend updates when connected
  useEffect(() => {
    setDecisions(adapted.decisions);
    setTasks(adapted.tasks);
    setDeliverables(adapted.deliverables);
  }, [adapted]);

  useEffect(() => {
    saveV9Prefs(prefs);
  }, [prefs]);

  // 3-Stage Dynamic Island state: default Stage 1 collapsed (null)
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [bloomId, setBloomId] = useState<string | null>(null);
  const [deckFrontId, setDeckFrontId] = useState<string | null>(decisions[0]?.id ?? null);
  const [sheetTarget, setSheetTarget] = useState<V9SheetTarget | null>(null);
  const [returnOrigin, setReturnOrigin] = useState<V9ReturnOrigin>({ space: "decisions", scrollTop: 0 });

  // Drawer & quick input
  const [drawerQuery, setDrawerQuery] = useState("");
  const [quickText, setQuickText] = useState("");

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

  // Toast with optional undo callback
  const [toast, setToast] = useState<{ text: string; undo?: () => void } | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const showToast = useCallback((text: string, undo?: () => void) => {
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    setToast({ text, undo });
    toastTimerRef.current = window.setTimeout(() => setToast(null), 3200);
  }, []);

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

  // Decision mutations
  const toggleClause = useCallback((decId: string, clauseId: string) => {
    setDecisions((prev) =>
      prev.map((d) =>
        d.id !== decId
          ? d
          : { ...d, clauses: d.clauses.map((c) => (c.id === clauseId ? { ...c, keep: !c.keep } : c)) },
      ),
    );
  }, []);

  const commitDecision = useCallback(
    (dec: V9Decision) => {
      const prevCommitted = dec.committed;
      const prevHeld = Boolean(dec.held);
      const kept = dec.clauses.filter((c) => c.keep).length;
      setDecisions((prev) =>
        prev.map((d) => (d.id === dec.id ? { ...d, committed: d.selected, held: false } : d)),
      );
      if (dec.remoteId && onIntent) {
        onIntent(`decision.approve:${dec.remoteId}`);
      }
      showToast(`已定 · 保留 ${kept}/${dec.clauses.length}`, () => {
        setDecisions((prev) =>
          prev.map((d) => (d.id === dec.id ? { ...d, committed: prevCommitted, held: prevHeld } : d)),
        );
        showToast("已撤回");
      });
    },
    [onIntent, showToast],
  );

  const holdDecision = useCallback(
    (dec: V9Decision) => {
      const prevCommitted = dec.committed;
      const prevHeld = Boolean(dec.held);
      setDecisions((prev) =>
        prev.map((d) => (d.id === dec.id ? { ...d, committed: null, held: true } : d)),
      );
      showToast("已搁置", () => {
        setDecisions((prev) =>
          prev.map((d) => (d.id === dec.id ? { ...d, committed: prevCommitted, held: prevHeld } : d)),
        );
        showToast("已撤回");
      });
    },
    [showToast],
  );

  // Quick input submit (Postel's Law parseQuickInput)
  const submitQuickInput = useCallback(() => {
    const parsed = parseQuickInput(quickText);
    if (!parsed.title) return;
    setTasks((prev) => [
      {
        id: `t-${Date.now().toString(36)}`,
        title: parsed.title,
        summary: parsed.timeBadge ? `时间：${parsed.timeBadge}` : "新添加事项",
        status: "pending",
        progress: 0,
        due: parsed.timeBadge ?? "待排期",
      },
      ...prev,
    ]);
    setQuickText("");
    setMode("idle");
    setSpace("tasks");
    showToast(parsed.timeBadge ? `已记下 · ${parsed.timeBadge}` : "已记下");
  }, [quickText, showToast]);

  // Dot Chat send + streaming
  const sendChatMessage = useCallback(() => {
    const text = chatInput.trim();
    if (!text && pendingQuotes.length === 0) return;
    const finalText = text || "请结合引用内容给建议";
    const quotes = pendingQuotes.slice();
    const replyQuote = replyTarget ? replyTarget.text.slice(0, 24) : null;
    const userMsg: V9ChatMessage = {
      id: `m-u-${Date.now().toString(36)}`,
      role: "user",
      text: finalText,
      time: formatNowTime(),
      attachments: quotes.length > 0 ? quotes : undefined,
      quote: replyQuote,
      reactions: [],
    };
    // 不模拟 Muse 回复：只保留用户自己发出的内容。
    setThreads((prev) =>
      prev.map((t) =>
        t.id === activeThread.id
          ? { ...t, updatedAt: Date.now(), messages: [...t.messages, userMsg] }
          : t,
      ),
    );
    setChatInput("");
    setPendingQuotes([]);
    setReplyTarget(null);
  }, [activeThread.id, chatInput, pendingQuotes, replyTarget]);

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

  // Deck ordering for 裁决
  const orderedDecisions = useMemo(() => {
    if (decisions.length <= 1) return decisions;
    const idx = Math.max(0, decisions.findIndex((d) => d.id === deckFrontId));
    return [...decisions.slice(idx), ...decisions.slice(0, idx)];
  }, [decisions, deckFrontId]);

  const frontIdx = Math.max(0, decisions.findIndex((d) => d.id === deckFrontId));
  const pendingCount = decisions.filter((d) => !d.committed).length;

  // Drawer search (whitespace-insensitive)
  const normQuery = drawerQuery.toLowerCase().replace(/\s+/g, "");
  const searchMatches = useMemo(() => {
    if (!normQuery) return [];
    const pool = [
      ...decisions.map((d) => ({ kind: "decision" as const, id: d.id, title: d.title, space: "decisions" as const })),
      ...tasks.map((t) => ({ kind: "task" as const, id: t.id, title: t.title, space: "tasks" as const })),
      ...deliverables.map((d) => ({ kind: "deliverable" as const, id: d.id, title: d.title, space: "deliverables" as const })),
    ];
    return pool.filter((item) => item.title.toLowerCase().replace(/\s+/g, "").includes(normQuery));
  }, [normQuery, decisions, tasks, deliverables]);

  const activeSheetDecision = sheetTarget?.kind === "decision" ? decisions.find((d) => d.id === sheetTarget.id) : null;
  const activeSheetTask = sheetTarget?.kind === "task" ? tasks.find((t) => t.id === sheetTarget.id) : null;
  const activeSheetDel = sheetTarget?.kind === "deliverable" ? deliverables.find((d) => d.id === sheetTarget.id) : null;


  return {
    adapted, mode, setMode, space, setSpace, prefs, setPrefs, decisions, setDecisions, tasks, setTasks, deliverables, setDeliverables, expandedId, setExpandedId, bloomId, setBloomId, deckFrontId, setDeckFrontId, sheetTarget, setSheetTarget, returnOrigin, setReturnOrigin, drawerQuery, setDrawerQuery, quickText, setQuickText, bookPage, setBookPage, bookPagerRef, bookUserSwipedRef, scrollRef, threads, setThreads, activeThreadId, setActiveThreadId, chatInput, setChatInput, pendingQuotes, setPendingQuotes, replyTarget, setReplyTarget, showTimestamps, setShowTimestamps, cardCtx, setCardCtx, msgCtx, setMsgCtx, pressTimerRef, pressStartRef, pendingTapRef, modeSeqRef, toast, setToast, toastTimerRef, showToast, activeThread, forceBookPage, enterAiBook, quoteIntoChat, cancelPress, startCardLongPress, moveCardLongPress, handleCardTap, toggleClause, commitDecision, holdDecision, submitQuickInput, sendChatMessage, toggleReaction, orderedDecisions, frontIdx, pendingCount, normQuery, searchMatches, activeSheetDecision, activeSheetTask, activeSheetDel,
  };
}

export type MuseV9State = ReturnType<typeof useMuseV9State>;
