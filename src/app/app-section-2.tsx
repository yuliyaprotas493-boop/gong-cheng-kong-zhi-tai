// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { assignCnNames, type Bot, type BotPref, buildBots, DEFAULT_PREFS, EMPTY_BOT_PREF, fallbackCnName, listTimeLabel, modelText, parseTime, type Prefs, type PrefsCtx, type RoomRef, ROUTE_OWNER_STATE_KEY, ROUTE_VIEW_STATE_KEY, routeViewKey, singleRoomRef, type View } from "./index";
import { api, useEffect, useMemo, useMutation, useQuery, useRef, useState } from "./externals";
import { requestTaskReturn } from "./route-history.mjs";

// App 本体第 2 段（原 11496–11844 行）：hook 顺序与原 App 一致，入参 s 为前面各段的产出袋。
export function useAppSection2(__bag: any) {
const resendMessage = useMutation({
    mutationFn: (id: string) => api.resendMessage({ id }),
    onSuccess: (r: { message?: { status?: string; error?: string }; delivered?: boolean }) => {
      if (r?.message?.status === "failed" || r?.delivered === false) {
        __bag.setNotice(r?.message?.error || "重发仍未送达，原文已保存本地草稿。");
      } else {
        __bag.setNotice("已送达总指挥，他回复会直接出现在这里。");
      }
      __bag.setNoticeAction(null);
    },
    onError: (e) =>
      __bag.setNotice(`重发失败：${e instanceof Error ? e.message : "稍后再试。"}`),
    onSettled: () => __bag.queryClient.invalidateQueries({ queryKey: ["inbox"] }),
  });
  const resendingId = resendMessage.isPending
    ? (resendMessage.variables ?? "")
    : "";

  // ----- self-edit （自动编辑）: local prefs state, autosaved whole -----
  const [editMode, setEditMode] = useState(false);
  const [prefs, setPrefs] = useState<Prefs>(DEFAULT_PREFS);
  const [prefsLoaded, setPrefsLoaded] = useState(false);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [confirmReset, setConfirmReset] = useState(false);
  const prefsQ = useQuery({
    queryKey: ["prefs"],
    queryFn: () => api.getPrefs({}),
    staleTime: Infinity,
  });
  useEffect(() => {
    if (prefsQ.data && !prefsLoaded) {
      setPrefs(prefsQ.data.prefs);
      setPrefsLoaded(true);
    }
  }, [prefsQ.data, prefsLoaded]);
  // Text-only font scaling: theme.css keys text sizes off this
  // attribute. Icons/layout are never scaled, so nothing distorts.
  useEffect(() => {
    document.documentElement.dataset.fontscale = prefs.fontScale;
  }, [prefs.fontScale]);
  const savePrefs = useMutation({
    mutationFn: (p: Prefs) => api.savePrefs({ prefs: p }),
    onSuccess: () => setSaveState("saved"),
    onError: () => setSaveState("error"),
  });
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const updatePrefs = (next: Prefs) => {
    setPrefs(next);
    setSaveState("saving");
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => savePrefs.mutate(next), 500);
  };
  const botPref = (name: string): BotPref => prefs.bots[name] ?? EMPTY_BOT_PREF;
  const setBotPref = (name: string, patch: Partial<BotPref>) =>
    updatePrefs({
      ...prefs,
      bots: { ...prefs.bots, [name]: { ...botPref(name), ...patch } },
    });
  const noteOf = (name: string) => prefs.bots[name]?.note.trim() ?? "";
  const consoleTitle = prefs.title.trim() || "工程控制台";

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        __bag.setMobileOpen(false);
        __bag.searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const snap = __bag.live.data?.snapshot ?? null;
  const source = __bag.live.data?.source ?? "none";
  // 三档真状态随时间老化：没新数据时人也会从在干变可能卡住/已停，
  // 所以按 30 秒粒度的时间重算，不等下一次轮询。
  const botNow = Math.floor(__bag.now / 30000) * 30000;
  const allBots = useMemo(
    () => (snap ? buildBots(snap, __bag.routesQ.data, botNow) : []),
    [snap, __bag.routesQ.data, botNow],
  );
  // 真人/活动拆分：bots 只装真人，总人数/在干/群行/下拉/档案全吃这一份；
  // 活动条目单独走 activityBots，只在名册/动态明标呈现，不计人数。
  const bots = useMemo(() => allBots.filter((b) => !b.activity), [allBots]);
  const activityBots = useMemo(() => allBots.filter((b) => b.activity), [allBots]);
  const chief = useMemo(
    () =>
      bots.find((b) => b.name === "总指挥") ??
      bots.find((b) => b.fn === "总控调度" && b.running) ??
      bots.find((b) => b.fn === "总控调度") ??
      null,
    [bots],
  );
  const composerRouteKeyFor = (v: View) =>
    v.kind === "bot" && v.name !== chief?.name ? routeViewKey(v) : "chief";
  const composerRouteKey = composerRouteKeyFor(__bag.viewRef.current);
  const composer = __bag.composerDrafts[composerRouteKey] ?? "";
  const setComposer = (next: string | ((current: string) => string)) =>
    __bag.setComposerForKey(composerRouteKeyFor(__bag.viewRef.current), next);
  // Chinese display names for everyone she can see: roster in seat
  // order first, then anyone else named in records/tasks. Her own
  // rename (prefs) always wins. Internal keys never render.
  const cnNames = useMemo(() => {
    const keys: string[] = [...bots]
      .sort((a, b) => (a.seat || 9999) - (b.seat || 9999))
      .map((b) => b.name);
    for (const m of snap?.messages ?? []) keys.push(m.from, m.to);
    for (const t of snap?.tasks ?? []) keys.push(t.owner, t.reviewer);
    return assignCnNames(keys, chief?.name ?? "");
  }, [bots, snap, chief]);
  const displayName = (name: string) =>
    prefs.bots[name]?.displayName.trim() ||
    cnNames.get(name) ||
    fallbackCnName(name);
  const prefsCtx = useMemo<PrefsCtx>(
    () => ({ prefs, displayName, noteOf }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [prefs, cnNames],
  );
  const sameModel = useMemo(() => {
    const groups = new Map<string, Bot[]>();
    for (const b of bots) {
      const model = modelText(b.model);
      if (model === "模型未记录" || b.seat <= 0) continue;
      groups.set(model, [...(groups.get(model) ?? []), b]);
    }
    const out = new Map<string, { index: number; total: number }>();
    for (const list of groups.values()) {
      [...list]
        .sort((a, b) => a.seat - b.seat)
        .forEach((b, i) => out.set(b.name, { index: i + 1, total: list.length }));
    }
    return out;
  }, [bots]);

  const taskReturnPending = useRef(false);
  const openBot = (name: string) => {
    openView({ kind: "bot", name });
  };
  const openView = (v: View, returning = false) => {
    if (__bag.scrollRef.current) __bag.scrollPosRef.current.set(__bag.viewKeyRef.current, __bag.scrollRef.current.scrollTop);
    if (!returning && v.kind !== __bag.view.kind && !["chat", "decision", "tasks", "agents", "more", "room", "profile"].includes(v.kind)) {
      __bag.detailOrigins.current.set(v.kind === "panel" ? `panel:${v.panel}` : v.kind, __bag.view);
    }
    if (routeViewKey(__bag.viewRef.current) !== routeViewKey(v)) {
      const currentId = __bag.routeIdRef.current;
      const stateObject = window.history.state && typeof window.history.state === "object"
        ? window.history.state as Record<string, unknown>
        : {};
      if (returning) {
        const currentIndex = __bag.routeStackRef.current.indexOf(currentId);
        const previousId = currentIndex > 0 ? __bag.routeStackRef.current[currentIndex - 1] : undefined;
        const previousView = previousId === undefined ? undefined : __bag.routeViewsRef.current.get(previousId);
        if (previousView && routeViewKey(previousView) === routeViewKey(v)) {
          window.history.back();
          __bag.setSearchText("");
          __bag.setComposerError("");
          __bag.setKindFilter("");
          __bag.setMobileOpen(true);
          return;
        }
        const id = __bag.nextRouteIdRef.current++;
        __bag.routeViewsRef.current.set(id, v);
        __bag.routeIdRef.current = id;
        if (currentIndex >= 0) {
          __bag.routeStackRef.current[currentIndex] = id;
          __bag.routeStackRef.current.splice(currentIndex + 1);
        } else __bag.routeStackRef.current = [id];
        window.history.replaceState({ ...stateObject, [ROUTE_OWNER_STATE_KEY]: __bag.routeOwner, [ROUTE_VIEW_STATE_KEY]: id }, "");
      } else {
        const id = __bag.nextRouteIdRef.current++;
        const routeState: Record<string, unknown> = { ...stateObject, [ROUTE_OWNER_STATE_KEY]: __bag.routeOwner, [ROUTE_VIEW_STATE_KEY]: id };
        const activeHomeSubpages = document.querySelectorAll("[data-home-subpage]").length;
        if (stateObject.consoleDetail !== undefined) {
          delete routeState.consoleDetail;
          if (activeHomeSubpages > 0) {
            __bag.pendingRouteRef.current = {
              id,
              fromId: currentId,
              view: v,
              routeState,
              remainingHomeSubpages: activeHomeSubpages,
            };
            window.history.back();
            return;
          }
          // Forward can revisit a closed HomeSubpage history entry. If its UI
          // is no longer mounted, discard that marker and continue navigation.
          const cleanState = { ...stateObject };
          delete cleanState.consoleDetail;
          window.history.replaceState(cleanState, "");
        }
        const currentIndex = __bag.routeStackRef.current.indexOf(currentId);
        if (currentIndex >= 0) __bag.routeStackRef.current.splice(currentIndex + 1);
        else __bag.routeStackRef.current = [currentId];
        __bag.routeStackRef.current.push(id);
        __bag.routeViewsRef.current.set(id, v);
        __bag.routeIdRef.current = id;
        window.history.pushState(routeState, "");
      }
    }
    __bag.viewRef.current = v;
    __bag.setView(v);
    __bag.setSearchText("");
    __bag.setComposerError("");
    __bag.setKindFilter("");
    __bag.setMobileOpen(true);
  };
  const returnFromTask = () => requestTaskReturn({
    routeStack: __bag.routeStackRef.current,
    currentRouteId: __bag.routeIdRef.current,
    routeViews: __bag.routeViewsRef.current,
    pending: taskReturnPending,
    openView,
  });
  useEffect(() => {
    const stateObject = (state: unknown): Record<string, unknown> =>
      state && typeof state === "object" ? state as Record<string, unknown> : {};
    __bag.routeViewsRef.current.clear();
    __bag.routeViewsRef.current.set(0, __bag.viewRef.current);
    __bag.routeStackRef.current = [0];
    __bag.routeIdRef.current = 0;
    __bag.nextRouteIdRef.current = 1;
    const current = stateObject(window.history.state);
    const staleDetailMarker = current.consoleDetail !== undefined;
    if (staleDetailMarker) delete current.consoleDetail;
    if (staleDetailMarker || current[ROUTE_OWNER_STATE_KEY] !== __bag.routeOwner || current[ROUTE_VIEW_STATE_KEY] !== 0) {
      window.history.replaceState({ ...current, [ROUTE_OWNER_STATE_KEY]: __bag.routeOwner, [ROUTE_VIEW_STATE_KEY]: 0 }, "");
    }
    const onPop = (event: PopStateEvent) => {
      taskReturnPending.current = false;
      const state = stateObject(event.state);
      if (state[ROUTE_OWNER_STATE_KEY] !== __bag.routeOwner || typeof state[ROUTE_VIEW_STATE_KEY] !== "number") return;
      if (state.consoleDetail !== undefined && document.querySelectorAll("[data-home-subpage]").length === 0) {
        const cleanState = { ...state };
        delete cleanState.consoleDetail;
        window.history.replaceState(cleanState, "");
      }
      const id = state[ROUTE_VIEW_STATE_KEY] as number;
      const pendingRoute = __bag.pendingRouteRef.current;
      if (pendingRoute && id === pendingRoute.fromId) {
        window.setTimeout(() => {
          if (__bag.pendingRouteRef.current !== pendingRoute) return;
          const activeHomeSubpages = document.querySelectorAll("[data-home-subpage]").length;
          if (activeHomeSubpages >= pendingRoute.remainingHomeSubpages) {
            __bag.pendingRouteRef.current = null;
            return;
          }
          pendingRoute.remainingHomeSubpages = activeHomeSubpages;
          if (activeHomeSubpages > 0) {
            window.history.back();
            return;
          }
          __bag.pendingRouteRef.current = null;
          const currentIndex = __bag.routeStackRef.current.indexOf(id);
          if (currentIndex >= 0) __bag.routeStackRef.current = __bag.routeStackRef.current.slice(0, currentIndex + 1);
          else __bag.routeStackRef.current = [id];
          __bag.routeStackRef.current.push(pendingRoute.id);
          __bag.routeViewsRef.current.set(pendingRoute.id, pendingRoute.view);
          __bag.routeIdRef.current = pendingRoute.id;
          window.history.pushState(pendingRoute.routeState, "");
          __bag.viewRef.current = pendingRoute.view;
          __bag.setView(pendingRoute.view);
          __bag.setSearchText("");
          __bag.setComposerError("");
          __bag.setKindFilter("");
          __bag.setMobileOpen(true);
        }, 0);
        return;
      }
      const restored = __bag.routeViewsRef.current.get(id);
      if (!restored) {
        const currentState = stateObject(window.history.state);
        window.history.replaceState({ ...currentState, [ROUTE_OWNER_STATE_KEY]: __bag.routeOwner, [ROUTE_VIEW_STATE_KEY]: __bag.routeIdRef.current }, "");
        return;
      }
      if (id === __bag.routeIdRef.current) return;
      const index = __bag.routeStackRef.current.indexOf(id);
      if (index >= 0) __bag.routeStackRef.current = __bag.routeStackRef.current.slice(0, index + 1);
      else __bag.routeStackRef.current.push(id);
      __bag.routeIdRef.current = id;
      __bag.viewRef.current = restored;
      __bag.setView(restored);
      __bag.setSearchText("");
      __bag.setComposerError("");
      __bag.setKindFilter("");
      __bag.setMobileOpen(true);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [__bag.routeOwner]);
  const openChiefInbox = () => {
    if (!chief) {
      __bag.setNotice("未连接：总指挥还没接上，暂时说不了话。");
      __bag.setNoticeAction(null);
      return;
    }
    openView({ kind: "bot", name: chief.name });
    __bag.setBotTabRequest({ tab: "inbox", nonce: Date.now() });
  };
  // 刷新钮必须有可见回执：先报正在刷新，完了报清是最新还是未连接的旧情况。
  const refreshNow = () => {
    __bag.setNotice("正在刷新…");
    __bag.setNoticeAction(null);
    __bag.queryClient.invalidateQueries({ queryKey: ["messages"] });
    __bag.queryClient.invalidateQueries({ queryKey: ["agent-route"] });
    void Promise.allSettled([__bag.live.refetch(), __bag.routesQ.refetch()]).then(([r]) => {
      const src = r.status === "fulfilled" ? r.value.data?.source : undefined;
      __bag.setNotice(src === "workspace" ? "已刷新，看到的是最新情况。" : "已刷新。未连接实时数据，看到的是上次留下的。");
    });
  };
  const openRoom = (room: RoomRef) => {
    if (__bag.view.kind !== "room" || __bag.view.room.id !== room.id) {
      const origin=__bag.view.kind==="room"?__bag.roomOrigins.current.get(__bag.view.room.id):undefined;
      if(!(origin?.kind==="room"&&origin.room.id===room.id))__bag.roomOrigins.current.set(room.id,__bag.view);
    }
    openView({ kind: "room", room });
  };
  // Single chat with anyone; the chief's single chat is his own
  // full-screen conversation, same as everyone else's.
  const openSingle = (bot: Bot) => {
    if (chief && bot.name === chief.name) openChiefInbox();
    else openRoom(singleRoomRef(bot, displayName));
  };
  const openProfileByName = (name: string) => {
    if (__bag.view.kind !== "profile") __bag.profileOrigin.current = __bag.view;
    openView({ kind: "profile", name });
  };
  const openProfile = (bot: Bot) => openProfileByName(bot.name);

  const heartbeatMs = snap ? parseTime(snap.heartbeat) : null;
  const heartbeatAge = heartbeatMs !== null ? __bag.now - heartbeatMs : null;
  const fresh =
    source === "workspace" && heartbeatAge !== null && heartbeatAge < 15 * 60 * 1000;
  // 数据本身的更新时间：心跳、feed 文件时间、快照更新时间取最新。
  // 页面读取时间不算——读得再勤，数据旧了就是旧了。
  // 没接上数据（source 非 workspace）时不报更新时间：空快照的 updated
  // 是本页生成时刻，拿它当数据更新就是假新鲜（刑部开箱条件）。
  // 年龄口径与空间版一致（实时A）：只认 heartbeat/sessions，次要源
  // （quota/orca/realtime 等）新鲜不许掩盖干活数据停更；阈值 180 秒。
  // 旧口径取九源最大值+15 分钟阈值，干活数据停 3 分钟横条还不报。
  const sessionsMs = snap ? parseTime(snap.sessionsLive.generatedAt) : null;
  const sessionsAge = sessionsMs !== null ? __bag.now - sessionsMs : null;
  const dataMs = snap && source === "workspace"
    ? Math.max(heartbeatMs ?? 0, sessionsMs ?? 0) || null
    : null;
  __bag.dataMsRef.current = dataMs;
  const dataAge = dataMs !== null ? __bag.now - dataMs : null;
  const dataStale = !!snap && source === "workspace" && (dataMs === null || (dataAge ?? 0) > 180_000);
  const runningBots = bots.filter((b) => b.running).length;
  // 正式人数=制度席位（contextLive逐席表，14席）；小弟=临时Agent单独计数，
  // 心跳新鲜未finish才算在跑，历史登记不混入正式人数。
  const formalSeats = snap?.contextLive?.seats?.length || null;
  const runningXiaodi = bots.filter((b) => b.running && !(b.seat > 0)).length;
  const peopleLabel = `正式${formalSeats ?? "席位未知"}${formalSeats ? "席" : ""} · 小弟${runningXiaodi}个在跑`;
  const realtimeMeta = __bag.realtime
    ? `${__bag.realtime.counts.sources} 源 · 最后查 ${
        __bag.realtime.lastCheckedAt ? listTimeLabel(__bag.realtime.lastCheckedAt) : "还没"
      } · ${__bag.realtime.eventsTotal ?? 0} 条变化`
    : "还没读到";
  const staleBots = bots.filter((b) => b.stale).length;
  const stoppedBots = bots.filter((b) => b.stopped).length;
  // sessions 超 90 秒没新数据就派一轮拉取（不等过期横条），2 分钟内
  // 只派一次防堆积，后台不派；已在派/等送达时不重复派。失败后等
  // 守卫到期自动再派，横条重试钮可立即手动派（绕守卫）。
  const autoRefreshMutate = __bag.autoRefresh.mutate;
  const pullPhase = __bag.pull.phase;
  return { resendMessage, resendingId, editMode, setEditMode, prefs, setPrefs, prefsLoaded, setPrefsLoaded, saveState, setSaveState, confirmReset, setConfirmReset, prefsQ, savePrefs, saveTimer, updatePrefs, botPref, setBotPref, noteOf, consoleTitle, snap, source, botNow, allBots, bots, activityBots, chief, composer, composerRouteKey, setComposer, cnNames, displayName, prefsCtx, sameModel, openBot, openView, returnFromTask, openChiefInbox, refreshNow, openRoom, openSingle, openProfileByName, openProfile, heartbeatMs, heartbeatAge, fresh, sessionsMs, sessionsAge, dataMs, dataAge, dataStale, runningBots, formalSeats, runningXiaodi, peopleLabel, realtimeMeta, staleBots, stoppedBots, autoRefreshMutate, pullPhase };
}
