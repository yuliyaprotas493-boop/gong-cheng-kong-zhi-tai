import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { WorkbenchFacts, WorkbenchView } from "../workbenchFacts";
import { adaptFactsToV9, defaultChatThreads } from "./adapters";
import {
  defaultV9Prefs,
  formatNowTime,
  loadV9ChatThreads,
  loadV9LocalState,
  loadV9Prefs,
  parseQuickInput,
  safeCopyText,
  saveV9ChatThreads,
  saveV9LocalState,
  saveV9Prefs,
  type V9LocalState,
} from "./storage";
import type {
  V9ChatMessage,
  V9ChatThread,
  V9Decision,
  V9Density,
  V9IntentResult,
  V9Mode,
  V9Prefs,
  V9QuoteAttachment,
  V9QuoteKind,
  V9ReturnOrigin,
  V9SheetTarget,
  V9Space,
  V9Theme,
} from "./types";
import "./muse-v9.css";

export interface MuseV9ShellProps {
  facts?: WorkbenchFacts | null;
  view?: WorkbenchView | null;
  /** 必须等后端回执：confirmed 才算已定，failed/unknown 不得报成功。 */
  onIntent?: (actionId: string) => Promise<V9IntentResult>;
  onConnect?: (key: string) => Promise<void>;
  onExitV9?: () => void;
}

const SPACE_LABELS: Record<V9Space, string> = {
  home: "今日速览",
  decisions: "裁决",
  tasks: "任务",
  deliverables: "成果",
  global: "全局",
};

const DOT_REACTIONS = ["❤️", "👍", "👎", "‼️", "😊", "✓"];

export function MuseV9Shell({ facts, view, onIntent, onConnect, onExitV9 }: MuseV9ShellProps) {
  const adapted = useMemo(() => adaptFactsToV9(facts, view), [facts, view]);

  const [mode, setMode] = useState<V9Mode>("idle");
  // 默认首页是今日速览入口，不是批奏折牌堆。
  const [space, setSpace] = useState<V9Space>("home");
  const [prefs, setPrefs] = useState<V9Prefs>(() => loadV9Prefs());
  // 本机状态（搁置/选择/记事草稿）独立持久化，后端同步只换后端数据，不冲掉本机状态。
  const [localState, setLocalState] = useState<V9LocalState>(() => loadV9LocalState());
  const [confirmedIds, setConfirmedIds] = useState<Set<string>>(new Set());
  const [unknownIds, setUnknownIds] = useState<Set<string>>(new Set());
  const [submittingIds, setSubmittingIds] = useState<Set<string>>(new Set());
  const [connectKey, setConnectKey] = useState("");
  const localStateRef = useRef(localState);
  localStateRef.current = localState;
  const persistLocal = useCallback((next: V9LocalState | ((prev: V9LocalState) => V9LocalState)): boolean => {
    const resolved = typeof next === "function" ? (next as (p: V9LocalState) => V9LocalState)(localStateRef.current) : next;
    if (!saveV9LocalState(resolved)) return false;
    localStateRef.current = resolved;
    setLocalState(resolved);
    return true;
  }, []);
  const inFlightRef = useRef<Set<string>>(new Set());
  const decisions = useMemo<V9Decision[]>(
    () =>
      adapted.decisions.map((d) => ({
        ...d,
        selected: localState.selectedById[d.id] ?? d.selected,
        held: Boolean(d.pending) && localState.heldIds.includes(d.id) && !confirmedIds.has(d.id),
        committed: confirmedIds.has(d.id) ? "A" : d.committed,
      })),
    [adapted.decisions, localState, confirmedIds],
  );
  // 后端刷新后若该决策已不 pending，解除 unknown 锁（已生效或已结束）。
  useEffect(() => {
    setUnknownIds((prev) => {
      if (prev.size === 0) return prev;
      const still = new Set([...prev].filter((id) => adapted.decisions.some((d) => d.id === id && d.pending)));
      return still.size === prev.size ? prev : still;
    });
  }, [adapted.decisions]);
  const tasks = adapted.tasks;
  const deliverables = adapted.deliverables;
  const setDecisions = useCallback(
    (updater: (prev: V9Decision[]) => V9Decision[]) => {
      // 兼容旧调用点：只把 selected 变化落进本机状态，其余以后端为准。
      const next = updater(decisions);
      const ok = persistLocal((prev) => {
        const selectedById = { ...prev.selectedById };
        for (const d of next) selectedById[d.id] = d.selected;
        return { ...prev, selectedById };
      });
      if (!ok) showToast("本机存储不可用，选择没存住");
    },
    [decisions, persistLocal],
  );

  useEffect(() => {
    saveV9Prefs(prefs);
  }, [prefs]);

  // 3-Stage Dynamic Island state: default Stage 1 collapsed (null)
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [bloomId, setBloomId] = useState<string | null>(null);
  const [deckFrontId, setDeckFrontId] = useState<string | null>(null);
  const [sheetTarget, setSheetTarget] = useState<V9SheetTarget | null>(null);
  const [returnOrigin, setReturnOrigin] = useState<V9ReturnOrigin>({ space: "home", scrollTop: 0 });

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

  // 后端无条款字段，界面不渲染条款勾选，避免勾了却发不出去。
  const toggleClause = useCallback((_decId: string, _clauseId: string) => {}, []);

  const holdLocally = useCallback(
    (dec: V9Decision) => {
      if (dec.committed || !dec.pending || unknownIds.has(dec.id) || inFlightRef.current.has(dec.id)) return;
      const saved = persistLocal((prev) => ({ ...prev, heldIds: Array.from(new Set([...prev.heldIds, dec.id])) }));
      if (!saved) {
        showToast("本机存储不可用，搁置没存住 · 未发送后端");
        return;
      }
      showToast("已在本机搁置 · 未发送后端（后端无暂缓接口）", () => {
        const ok = persistLocal((prev) => ({ ...prev, heldIds: prev.heldIds.filter((id) => id !== dec.id) }));
        showToast(ok ? "已取消本机搁置" : "本机存储不可用，取消没存住");
      });
    },
    [persistLocal, showToast, unknownIds],
  );

  const commitDecision = useCallback(
    async (dec: V9Decision) => {
      if (inFlightRef.current.has(dec.id) || unknownIds.has(dec.id) || dec.committed || !dec.pending) return;
      // 选 B / 提问类先放着：只本机搁置，绝不发 approve。
      if (dec.selected !== "A" || dec.kind !== "approval") {
        holdLocally(dec);
        return;
      }
      if (!dec.remoteId || !onIntent) {
        showToast("未接通后端，没有发送，也没有定下来");
        return;
      }
      inFlightRef.current.add(dec.id);
      setSubmittingIds((prev) => new Set(prev).add(dec.id));
      try {
        const result = await onIntent(`decision.approve:${dec.remoteId}`);
        if (result.status === "confirmed") {
          setConfirmedIds((prev) => new Set(prev).add(dec.id));
          setUnknownIds((prev) => { const n = new Set(prev); n.delete(dec.id); return n; });
          // 已发出的同意后端无撤回接口，不提供假撤回。
          showToast("已定 · 后端已确认（不可撤回）");
        } else if (result.status === "unknown") {
          setUnknownIds((prev) => new Set(prev).add(dec.id));
          showToast(`结果未知：${result.message} 请刷新核对，不要重复点同意`);
        } else {
          showToast(`没有定下来：${result.message}`);
        }
      } catch {
        setUnknownIds((prev) => new Set(prev).add(dec.id));
        showToast("结果未知：请求异常，请刷新核对，不要重复点同意");
      } finally {
        inFlightRef.current.delete(dec.id);
        setSubmittingIds((prev) => { const n = new Set(prev); n.delete(dec.id); return n; });
      }
    },
    [holdLocally, onIntent, showToast, unknownIds],
  );

  const holdDecision = useCallback((dec: V9Decision) => holdLocally(dec), [holdLocally]);

  // 快速记事：后端无记事接口，只存本机草稿并明标未同步，独立持久化不被同步冲掉。
  const submitQuickInput = useCallback(() => {
    const parsed = parseQuickInput(quickText);
    if (!parsed.title) return;
    const note = { id: `note-${Date.now().toString(36)}`, title: parsed.title, timeBadge: parsed.timeBadge, createdAt: Date.now() };
    const saved = persistLocal((prev) => ({ ...prev, quickNotes: [note, ...prev.quickNotes] }));
    if (!saved) {
      showToast("本机存储不可用，这条没存住，草稿保留");
      return;
    }
    setQuickText("");
    setMode("idle");
    setSpace("tasks");
    showToast("已存本机草稿 · 未同步后端");
  }, [persistLocal, quickText, showToast]);

  // 对话未接通后端：只存本机草稿，不生成回复、不模拟流式、不显示阅读回执。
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

  // Deck ordering for 裁决
  const orderedDecisions = useMemo(() => {
    if (decisions.length <= 1) return decisions;
    const idx = Math.max(0, decisions.findIndex((d) => d.id === deckFrontId));
    return [...decisions.slice(idx), ...decisions.slice(0, idx)];
  }, [decisions, deckFrontId]);

  const frontIdx = Math.max(0, decisions.findIndex((d) => d.id === deckFrontId));
  const pendingCount = decisions.filter((d) => d.pending && !d.committed && !d.held).length;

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

  const isMainInert = mode !== "idle" || Boolean(cardCtx);

  const renderDecisionBody = (dec: V9Decision, inSheet = false) => {
    const activeOpt = dec.options.find((o) => o.key === dec.selected) ?? dec.options[0];
    const statusLabel = dec.committed === "resolved" ? "已处理" : dec.committed ? "已定" : unknownIds.has(dec.id) ? "结果未知" : dec.held ? "本机搁置" : "待定";
    return (
      <>
        <div className="mv9-card-head">
          <div>
            <h3 className="mv9-card-title">{dec.title}</h3>
            <p className="mv9-card-desc">{dec.summary}</p>
          </div>
          <span className={`mv9-status-chip${dec.committed ? " is-done" : dec.held ? " is-hold" : ""}`}>
            {statusLabel}
          </span>
        </div>

        <div className="mv9-seg" onClick={(e) => e.stopPropagation()}>
          {dec.options.map((opt) => (
            <button
              key={opt.key}
              type="button"
              className={`mv9-seg-btn${dec.selected === opt.key ? " is-active" : ""}`}
              disabled={Boolean(dec.committed) || unknownIds.has(dec.id) || submittingIds.has(dec.id)}
              onClick={() =>
                setDecisions((prev) => prev.map((d) => (d.id === dec.id ? { ...d, selected: opt.key } : d)))
              }
            >
              {opt.key} {opt.label}
            </button>
          ))}
        </div>

        {activeOpt ? <div className="mv9-option-note">{activeOpt.note}</div> : null}

        {dec.clauses.length > 0 ? (
        <div className="mv9-clause-cluster" onClick={(e) => e.stopPropagation()}>
          {dec.clauses.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`mv9-clause-pill${c.keep ? "" : " is-rejected"}`}
              aria-pressed={c.keep}
              onClick={() => toggleClause(dec.id, c.id)}
            >
              <span className="mv9-seal-dot" aria-hidden="true" />
              <span>{c.text}</span>
            </button>
          ))}
        </div>
        ) : null}

        {inSheet ? (
          <div className="mv9-process" onClick={(e) => e.stopPropagation()}>
            <div className="mv9-compact-meta">过程</div>
            <p className="mv9-card-desc">谁提出：{dec.process?.proposer ?? "暂无（后端未提供）"}</p>
            <p className="mv9-card-desc">谁反对：{dec.process?.opponents ?? "暂无（后端未提供）"}</p>
            <p className="mv9-card-desc">为什么：{dec.process?.reason ?? "暂无（后端未提供）"}</p>
            <p className="mv9-card-desc">证据：{dec.process?.evidence ?? "暂无（后端未提供）"}</p>
          </div>
        ) : null}

        <div className="mv9-card-actions" onClick={(e) => e.stopPropagation()}>
          <button type="button" className="mv9-btn mv9-btn-ghost" disabled={submittingIds.has(dec.id) || Boolean(dec.committed) || unknownIds.has(dec.id)} onClick={() => holdDecision(dec)}>
            先放着
          </button>
          <button type="button" className="mv9-btn mv9-btn-primary" disabled={submittingIds.has(dec.id) || Boolean(dec.committed) || unknownIds.has(dec.id)} onClick={() => void commitDecision(dec)}>
            {dec.committed === "resolved" ? "已处理" : dec.committed ? "已定" : unknownIds.has(dec.id) ? "结果未知 · 请刷新核对" : submittingIds.has(dec.id) ? "发送中…" : dec.selected === "A" && dec.kind === "approval" ? "定下来" : "本机搁置"}
          </button>
        </div>

        {inSheet ? null : null}
      </>
    );
  };

  return (
    <div
      className="mv9-app"
      data-mode={mode}
      data-theme={prefs.theme}
      data-density={prefs.density}
      data-space={space}
    >
      {/* Main Content Stack (inert when modal overlay is active) */}
      <header className="mv9-header" aria-hidden={isMainInert || undefined}>
        <div className="mv9-header-title-wrap">
          <h1 className="mv9-header-title">{SPACE_LABELS[space]}</h1>
          <span className="mv9-header-sub">
            {!adapted.isLiveBackend
              ? "未连接"
              : space === "home"
                ? `${pendingCount} 项待拍板`
                : space === "decisions"
                  ? `${pendingCount} 项待定`
                  : space === "tasks"
                    ? `${tasks.length} 项`
                    : space === "global"
                      ? adapted.connectionLabel
                      : `${deliverables.length} 项`}
          </span>
        </div>
        {onExitV9 ? (
          <button type="button" className="mv9-btn mv9-btn-ghost" onClick={onExitV9}>
            标准视图
          </button>
        ) : null}
      </header>

      <main className="mv9-scroll" ref={scrollRef} aria-hidden={isMainInert || undefined}>
        {!adapted.isLiveBackend ? (
          <article className="mv9-card">
            <h3 className="mv9-card-title">未连接</h3>
            <p className="mv9-card-desc">{adapted.connectionLabel}。下面没有数据，不会拿示例充数。输入连接密钥后看真实状态。</p>
            {onConnect ? (
              <form onSubmit={(e) => { e.preventDefault(); void onConnect(connectKey.trim()); setConnectKey(""); }}>
                <input type="password" autoComplete="off" className="mv9-search" placeholder="输入连接密钥" value={connectKey} onChange={(e) => setConnectKey(e.currentTarget.value)} />
                <div className="mv9-card-actions"><button type="submit" className="mv9-btn mv9-btn-primary">连接</button></div>
              </form>
            ) : null}
          </article>
        ) : null}

        {space === "home" ? (
          <div className="mv9-card-list">
            {([
              ["decisions", "待拍板", !adapted.isLiveBackend ? "未连接，暂无数据" : view ? `${pendingCount} 项等你定，点进去看过程再拍板` : "先在任务里打开一个现场"],
              ["tasks", "任务", adapted.isLiveBackend ? `${tasks.length} 项` : "未连接，暂无数据"],
              ["deliverables", "成果", adapted.isLiveBackend ? `${deliverables.length} 项` : "未连接，暂无数据"],
              ["global", "全局", adapted.isLiveBackend ? adapted.connectionLabel : "未连接"],
            ] as [V9Space, string, string][]).map(([target, title, sub]) => (
              <article key={target} className="mv9-card is-collapsed" onClick={() => { setSpace(target); setExpandedId(null); }}>
                <div className="mv9-compact-row">
                  <span className="mv9-compact-title">{title}</span>
                  <span className="mv9-compact-meta">{sub}</span>
                </div>
              </article>
            ))}
          </div>
        ) : null}

        {space === "decisions" ? (
          <>
            {decisions.length === 0 ? <p className="mv9-card-desc">{!adapted.isLiveBackend ? "未连接，暂无数据。" : view ? "暂无待拍板事项。" : "先在任务里打开一个现场。"}</p> : null}
            <div className="mv9-deck-meta">
              <span>轻点展开 · 双击全屏 · 长按引用</span>
              <span className="mv9-deck-pos">
                {decisions.length === 0 ? "0 / 0" : `${frontIdx + 1} / ${decisions.length}`}
              </span>
            </div>
            <div className={`mv9-card-list${decisions.length > 1 ? " is-deck" : ""}`}>
              {orderedDecisions.map((dec, idx) => {
                const isFront = idx === 0;
                const role = isFront ? "front" : idx === 1 ? "peek-1" : "peek-2";
                const isExpanded = isFront && expandedId === dec.id;
                const isBlooming = bloomId === dec.id;
                const statusLabel = dec.committed === "resolved" ? "已处理" : dec.committed ? "已定" : unknownIds.has(dec.id) ? "结果未知" : dec.held ? "本机搁置" : "待定";
                return (
                  <article
                    key={dec.id}
                    data-card-id={dec.id}
                    data-deck-role={decisions.length > 1 ? role : undefined}
                    className={`mv9-card${isExpanded ? "" : " is-collapsed"}${isBlooming ? " is-blooming" : ""}`}
                    onClick={() => {
                      if (!isFront) {
                        setDeckFrontId(dec.id);
                        setExpandedId(null);
                      } else {
                        handleCardTap("decision", dec.id);
                      }
                    }}
                    onTouchStart={(e) =>
                      startCardLongPress(e, {
                        kind: "decision",
                        id: dec.id,
                        title: dec.title,
                        sub: dec.summary,
                        inSheet: false,
                      })
                    }
                    onTouchMove={moveCardLongPress}
                    onTouchEnd={cancelPress}
                    onTouchCancel={cancelPress}
                    onContextMenu={(e) => {
                      e.preventDefault();
                      setCardCtx({
                        kind: "decision",
                        id: dec.id,
                        title: dec.title,
                        sub: dec.summary,
                        inSheet: false,
                      });
                    }}
                  >
                    {isExpanded ? (
                      renderDecisionBody(dec, false)
                    ) : (
                      <div className="mv9-compact-row">
                        <div className="mv9-compact-left">
                          <span className="mv9-dot is-decision" aria-hidden="true" />
                          <span className="mv9-compact-title">{dec.title}</span>
                        </div>
                        <span className="mv9-compact-meta">{statusLabel}</span>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          </>
        ) : null}

        {space === "tasks" ? (
          <div className="mv9-card-list">
            {localState.quickNotes.length > 0 ? (
              <>
                <p className="mv9-card-desc">本机草稿 · 未同步后端（{localState.quickNotes.length} 条）</p>
                {localState.quickNotes.map((note) => (
                  <article key={note.id} className="mv9-card is-collapsed">
                    <div className="mv9-compact-row">
                      <span className="mv9-compact-title">{note.title}</span>
                      <span className="mv9-compact-meta">{note.timeBadge ?? "本机草稿"}</span>
                      <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => { const ok = persistLocal((prev) => ({ ...prev, quickNotes: prev.quickNotes.filter((n) => n.id !== note.id) })); if (!ok) showToast("本机存储不可用，删除没存住"); }}>删</button>
                    </div>
                  </article>
                ))}
              </>
            ) : null}
            {tasks.length === 0 ? <p className="mv9-card-desc">{adapted.isLiveBackend ? "暂无任务。" : "未连接，暂无数据。"}</p> : null}
            {tasks.map((task) => {
              const isExpanded = expandedId === task.id;
              return (
                <article
                  key={task.id}
                  data-card-id={task.id}
                  className={`mv9-card${isExpanded ? "" : " is-collapsed"}${bloomId === task.id ? " is-blooming" : ""}`}
                  onClick={() => handleCardTap("task", task.id)}
                  onTouchStart={(e) =>
                    startCardLongPress(e, { kind: "task", id: task.id, title: task.title, sub: task.summary, inSheet: false })
                  }
                  onTouchMove={moveCardLongPress}
                  onTouchEnd={cancelPress}
                  onTouchCancel={cancelPress}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCardCtx({ kind: "task", id: task.id, title: task.title, sub: task.summary, inSheet: false });
                  }}
                >
                  {isExpanded ? (
                    <>
                      <div className="mv9-card-head">
                        <div>
                          <h3 className="mv9-card-title">{task.title}</h3>
                          <p className="mv9-card-desc">{task.summary}</p>
                        </div>
                        <span className={`mv9-status-chip${task.status === "done" ? " is-done" : ""}`}>
                          {task.progress !== undefined ? `${task.progress}%` : task.statusLabel ?? ""}
                        </span>
                      </div>
                      <div className="mv9-compact-meta">{task.due ?? "待排期"}</div>
                      {task.remoteId && onIntent ? (
                        <div className="mv9-card-actions" onClick={(e) => e.stopPropagation()}>
                          <button type="button" className="mv9-btn mv9-btn-primary" onClick={() => { void onIntent(`goal.open:${task.remoteId}`).then((r) => { showToast(r.message); if (r.status === "confirmed") setSpace("decisions"); }).catch(() => showToast("打开现场失败")); }}>打开现场</button>
                        </div>
                      ) : null}
                    </>
                  ) : (
                    <div className="mv9-compact-row">
                      <div className="mv9-compact-left">
                        <span className="mv9-dot is-task" aria-hidden="true" />
                        <span className="mv9-compact-title">{task.title}</span>
                      </div>
                      <span className="mv9-compact-meta">{task.progress !== undefined ? `${task.progress}%` : task.statusLabel ?? ""}</span>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        ) : null}

        {space === "global" ? (
          <div className="mv9-card-list">
            <article className="mv9-card">
              <h3 className="mv9-card-title">连接状态</h3>
              <p className="mv9-card-desc">{adapted.isLiveBackend ? adapted.connectionLabel : "未连接，暂无数据。"}</p>
              <p className="mv9-card-desc">待拍板 {adapted.isLiveBackend ? pendingCount : "—"} · 任务 {adapted.isLiveBackend ? tasks.length : "—"} · 成果 {adapted.isLiveBackend ? deliverables.length : "—"}</p>
              <div className="mv9-card-actions">
                <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setSpace("decisions")}>待拍板</button>
                <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setSpace("tasks")}>任务</button>
                <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setSpace("deliverables")}>成果</button>
                {onIntent ? <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => { void onIntent("workspace.refresh").then((r) => showToast(r.message)).catch(() => showToast("刷新失败")); }}>刷新核对</button> : null}
              </div>
            </article>
          </div>
        ) : null}

        {space === "deliverables" ? (
          <div className="mv9-card-list">
            {deliverables.length === 0 ? <p className="mv9-card-desc">{adapted.isLiveBackend ? "暂无成果。先在任务里打开一个现场。" : "未连接，暂无数据。"}</p> : null}
            {deliverables.map((del) => {
              const isExpanded = expandedId === del.id;
              return (
                <article
                  key={del.id}
                  data-card-id={del.id}
                  className={`mv9-card${isExpanded ? "" : " is-collapsed"}${bloomId === del.id ? " is-blooming" : ""}`}
                  onClick={() => handleCardTap("deliverable", del.id)}
                  onTouchStart={(e) =>
                    startCardLongPress(e, { kind: "deliverable", id: del.id, title: del.title, sub: del.summary, inSheet: false })
                  }
                  onTouchMove={moveCardLongPress}
                  onTouchEnd={cancelPress}
                  onTouchCancel={cancelPress}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCardCtx({ kind: "deliverable", id: del.id, title: del.title, sub: del.summary, inSheet: false });
                  }}
                >
                  {isExpanded ? (
                    <>
                      <div className="mv9-card-head">
                        <div>
                          <h3 className="mv9-card-title">{del.title}</h3>
                          <p className="mv9-card-desc">{del.summary}</p>
                        </div>
                        <span className="mv9-status-chip is-done">{del.metric}</span>
                      </div>
                    </>
                  ) : (
                    <div className="mv9-compact-row">
                      <div className="mv9-compact-left">
                        <span className="mv9-dot is-deliverable" aria-hidden="true" />
                        <span className="mv9-compact-title">{del.title}</span>
                      </div>
                      <span className="mv9-compact-meta">{del.metric}</span>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        ) : null}
      </main>

      {/* Bottom floating dock */}
      {mode === "idle" ? (
        <nav className="mv9-dock" aria-label="快捷入口">
          <button
            type="button"
            className="mv9-dock-btn"
            aria-label="切换空间"
            onClick={() => setMode("wheel")}
          >
            ⊙
          </button>
          <button
            type="button"
            className="mv9-dock-input"
            onClick={() => setMode("input")}
          >
            + 记一件事…
          </button>
          <button
            type="button"
            className="mv9-dock-btn"
            aria-label="菜单与对话"
            onClick={() => setMode("drawer")}
            onContextMenu={(e) => {
              e.preventDefault();
              enterAiBook(space);
            }}
          >
            ≡
          </button>
        </nav>
      ) : null}

      {/* Radial Wheel */}
      {mode === "wheel" ? (
        <div className="mv9-scrim" onClick={() => setMode("idle")}>
          <div className="mv9-wheel" onClick={(e) => e.stopPropagation()}>
            {(["home", "decisions", "tasks", "deliverables", "global"] as V9Space[]).map((sKey) => (
              <button
                key={sKey}
                type="button"
                className={`mv9-wheel-node${space === sKey ? " is-active" : ""}`}
                onClick={() => {
                  setSpace(sKey);
                  setExpandedId(null);
                  setMode("idle");
                }}
              >
                {SPACE_LABELS[sKey]}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {/* Quick Input Sheet */}
      {mode === "input" ? (
        <div className="mv9-scrim is-center" onClick={() => setMode("idle")}>
          <form
            className="mv9-ctx-preview"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              submitQuickInput();
            }}
          >
            <input
              type="text"
              autoFocus
              className="mv9-search"
              placeholder="记一件事（只存本机草稿）"
              value={quickText}
              onChange={(e) => setQuickText(e.currentTarget.value)}
            />
            <div className="mv9-card-actions" style={{ marginTop: 12 }}>
              <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setMode("idle")}>
                取消
              </button>
              <button type="submit" className="mv9-btn mv9-btn-primary">
                记下
              </button>
            </div>
          </form>
        </div>
      ) : null}

      {/* Utility Drawer */}
      {mode === "drawer" ? (
        <div className="mv9-scrim" onClick={() => setMode("idle")}>
          <aside className="mv9-drawer" onClick={(e) => e.stopPropagation()} aria-label="工具抽屉">
            <div className="mv9-compact-row">
              <strong>Muse</strong>
              <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setMode("idle")}>
                关闭
              </button>
            </div>

            <button
              type="button"
              className="mv9-btn mv9-btn-primary"
              onClick={() => enterAiBook(space)}
            >
              打开对话 · 创作 · 脉络
            </button>

            <input
              type="search"
              className="mv9-search"
              placeholder="搜索卡片…"
              value={drawerQuery}
              onChange={(e) => setDrawerQuery(e.currentTarget.value)}
            />

            {normQuery ? (
              <div className="mv9-card-list">
                {searchMatches.length > 0 ? (
                  searchMatches.map((m) => (
                    <button
                      key={`${m.kind}-${m.id}`}
                      type="button"
                      className="mv9-ctx-item"
                      onClick={() => {
                        setSpace(m.space);
                        if (m.kind === "decision") setDeckFrontId(m.id);
                        setExpandedId(m.id);
                        setMode("idle");
                      }}
                    >
                      <span>{m.title}</span>
                    </button>
                  ))
                ) : (
                  <p className="mv9-card-desc">无匹配项</p>
                )}
              </div>
            ) : null}

            <div style={{ marginTop: "auto", display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="mv9-compact-meta">主题</div>
              <div className="mv9-seg">
                {([["light", "浅色"], ["dark", "深色"], ["paper", "暖纸"]] as [V9Theme, string][]).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    className={`mv9-seg-btn${prefs.theme === val ? " is-active" : ""}`}
                    onClick={() => setPrefs((p) => ({ ...p, theme: val }))}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <div className="mv9-compact-meta">密度</div>
              <div className="mv9-seg">
                {([["comfortable", "舒展"], ["compact", "紧凑"]] as [V9Density, string][]).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    className={`mv9-seg-btn${prefs.density === val ? " is-active" : ""}`}
                    onClick={() => setPrefs((p) => ({ ...p, density: val }))}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <button
                type="button"
                className="mv9-btn mv9-btn-ghost"
                onClick={() => {
                  setPrefs(defaultV9Prefs());
                  showToast("已重置外观偏好");
                }}
              >
                重置布局
              </button>
            </div>
          </aside>
        </div>
      ) : null}

      {/* Full-Screen Sheet (Stage 3) */}
      {mode === "sheet" && sheetTarget ? (
        <section className="mv9-sheet" role="dialog" aria-modal="true" aria-label="详情">
          <div className="mv9-sheet-bar">
            <button
              type="button"
              className="mv9-btn mv9-btn-ghost"
              onClick={() => {
                setMode("idle");
                setSheetTarget(null);
              }}
            >
              ‹ 返回
            </button>
            <span className="mv9-compact-meta">
              {activeSheetDecision ? "裁决详情" : activeSheetTask ? "任务详情" : "成果详情"}
            </span>
            <span style={{ width: 56 }} />
          </div>

          <div
            className="mv9-sheet-body"
            onDoubleClick={() => {
              setMode("idle");
              setSheetTarget(null);
            }}
          >
            {activeSheetDecision ? (
              <>
                <div className="mv9-kpi-row">
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">{activeSheetDecision.selected}</div>
                    <div className="mv9-kpi-lbl">当前倾向</div>
                  </div>
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">{activeSheetDecision.kind === "approval" ? "审批" : "提问"}</div>
                    <div className="mv9-kpi-lbl">类型</div>
                  </div>
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">
                      {activeSheetDecision.committed === "resolved" ? "已处理" : activeSheetDecision.committed ? "已定" : unknownIds.has(activeSheetDecision.id) ? "结果未知" : activeSheetDecision.held ? "本机搁置" : "待定"}
                    </div>
                    <div className="mv9-kpi-lbl">状态</div>
                  </div>
                </div>
                <article
                  className="mv9-card"
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCardCtx({
                      kind: "decision",
                      id: activeSheetDecision.id,
                      title: activeSheetDecision.title,
                      sub: activeSheetDecision.summary,
                      inSheet: true,
                    });
                  }}
                >
                  {renderDecisionBody(activeSheetDecision, true)}
                </article>
              </>
            ) : null}

            {activeSheetTask ? (
              <article className="mv9-card">
                <h3 className="mv9-card-title">{activeSheetTask.title}</h3>
                <p className="mv9-card-desc">{activeSheetTask.summary}</p>
                {activeSheetTask.remoteId && onIntent ? (
                  <div className="mv9-card-actions">
                    <button type="button" className="mv9-btn mv9-btn-primary" onClick={() => { void onIntent(`goal.open:${activeSheetTask.remoteId}`).then((r) => { showToast(r.message); if (r.status === "confirmed") { setMode("idle"); setSheetTarget(null); setSpace("decisions"); } }).catch(() => showToast("打开现场失败")); }}>打开现场</button>
                  </div>
                ) : null}
              </article>
            ) : null}

            {activeSheetDel ? (
              <article className="mv9-card">
                <h3 className="mv9-card-title">{activeSheetDel.title}</h3>
                <p className="mv9-card-desc">{activeSheetDel.summary}</p>
              </article>
            ) : null}
          </div>
        </section>
      ) : null}

      {/* 3-Page AI Book (创作 ↔ 对话 ↔ 脉络) */}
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

      {/* Card Long-Press Frosted Context Menu */}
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
    </div>
  );
}
