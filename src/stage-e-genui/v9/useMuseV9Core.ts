// Muse V9 状态核心：后端事实投影、本机持久化状态、决策提交回执与提示。由 MuseV9Shell 拆出，行为不变。
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { adaptFactsToV9 } from "./adapters";
import {
  loadV9LocalState,
  loadV9Prefs,
  parseQuickInput,
  saveV9LocalState,
  saveV9Prefs,
  type V9LocalState,
} from "./storage";
import type { V9Decision, V9Mode, V9Prefs, V9ReturnOrigin, V9SheetTarget, V9Space } from "./types";
import type { MuseV9ShellProps } from "./shellProps";

export function useMuseV9Core({ facts, view, onIntent }: MuseV9ShellProps) {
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

  // Toast with optional undo callback
  const [toast, setToast] = useState<{ text: string; undo?: () => void } | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const showToast = useCallback((text: string, undo?: () => void) => {
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    setToast({ text, undo });
    toastTimerRef.current = window.setTimeout(() => setToast(null), 3200);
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

  return {
    facts, view, onIntent,
    adapted, mode, setMode, space, setSpace, prefs, setPrefs, localState, confirmedIds, unknownIds, submittingIds,
    connectKey, setConnectKey, persistLocal, decisions, tasks, deliverables, setDecisions,
    expandedId, setExpandedId, bloomId, setBloomId, deckFrontId, setDeckFrontId, sheetTarget, setSheetTarget,
    returnOrigin, setReturnOrigin, drawerQuery, setDrawerQuery, quickText, setQuickText,
    toast, setToast, showToast, toggleClause, holdLocally, commitDecision, holdDecision, submitQuickInput,
    orderedDecisions, frontIdx, pendingCount, normQuery, searchMatches,
    activeSheetDecision, activeSheetTask, activeSheetDel,
  };
}

export type MuseV9Core = ReturnType<typeof useMuseV9Core>;
