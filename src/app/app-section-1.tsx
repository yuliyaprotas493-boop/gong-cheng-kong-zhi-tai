// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { type DecisionEntry, type InboxData, prefersReducedMotion, PULL_DISPATCH_TIMEOUT_MS, PULL_IDLE, type PullState, type RealtimeData, type RoomRef, routeViewKey, type SanshengData, useMdUp, useNow, type View, withPullTimeout } from "./index";
import { api, type DashboardData, returnFocusIfInside, useEffect, useId, useMutation, useQuery, useQueryClient, useRef, useState } from "./externals";
import { setSseAutoRefresh } from "../sse";

// App 本体第 1 段（原 11148–11495 行）：hook 顺序与原 App 一致，入参 s 为前面各段的产出袋。
export function useAppSection1(__bag: any) {
const mdUp = useMdUp();
  const routeOwner = useId();
  const queryClient = useQueryClient();
  const [auto, setAuto] = useState(true);
  useEffect(() => { setSseAutoRefresh(auto); }, [auto]); // SSE 与轮询同受自动更新开关（整改2路5）
  const [notice, setNotice] = useState("");
  const [view, setView] = useState<View>(() =>
    typeof window !== "undefined" &&
    window.matchMedia("(max-width: 767px)").matches
      ? { kind: "chat" }
      : { kind: "tasks" },
  );
  const viewRef = useRef(view);
  viewRef.current = view;
  const routeIdRef = useRef(0);
  const nextRouteIdRef = useRef(1);
  const routeViewsRef = useRef(new Map<number, View>());
  const routeStackRef = useRef<number[]>([0]);
  const pendingRouteRef = useRef<{
    id: number;
    fromId: number;
    view: View;
    routeState: Record<string, unknown>;
    remainingHomeSubpages: number;
  } | null>(null);
  const profileOrigin = useRef<View>({ kind: "agents" });
  const roomOrigins = useRef<Map<string,View>>(new Map());
  const detailOrigins = useRef<Map<string, View>>(new Map());
  const [mobileOpen, setMobileOpen] = useState(true);
  // Side big-type menu （照截图） + the three reference pages' local state.
  const [menuOpen, setMenuOpen] = useState(false);
  const [settingsQuery, setSettingsQuery] = useState("");
  const [sitesQuery, setSitesQuery] = useState("");
  const [sitesTab, setSitesTab] = useState<"mine" | "shared">("mine");
  const [sitesOpen, setSitesOpen] = useState("");
  const [sideSearch, setSideSearch] = useState("");
  const [onlyRunning, setOnlyRunning] = useState(false);
  // Sidebar clusters fold by default too: one row per cluster
  // （群名 + 人数）, member list only when tapped open (or editing).
  const [sideOpen, setSideOpen] = useState<Set<string>>(new Set());
  const [composerDrafts, setComposerDrafts] = useState<Record<string, string>>({});
  const setComposerForKey = (key: string, next: string | ((current: string) => string)) => {
    setComposerDrafts((drafts) => {
      const previous = drafts[key] ?? "";
      const value = typeof next === "function" ? next(previous) : next;
      if (value === previous) return drafts;
      const updated = { ...drafts };
      if (value) updated[key] = value;
      else delete updated[key];
      return updated;
    });
  };
  const [templateRoom, setTemplateRoom] = useState<RoomRef | null>(null);
  const [pendingDraft, setPendingDraft] = useState<{
    roomId: string;
    text: string;
    nonce: number;
  } | null>(null);
  const [highlight, setHighlight] = useState<{ roomId: string; messageId: string } | null>(null);
  const [searchText, setSearchText] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [groupMeta, setGroupMeta] = useState<{
    kinds: { name: string; count: number }[];
    total: number;
    source: string;
  }>({ kinds: [], total: 0, source: "" });
  const now = useNow(1000);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  // Chat scroll state: away from the newest message shows 回到底部；
  // a message landing while reading above turns it into 有新消息.
  const [awayFromBottom, setAwayFromBottom] = useState(false);
  const [newBelow, setNewBelow] = useState(false);
  const latestSeenRef = useRef("");
  const scrollPosRef = useRef<Map<string, number>>(new Map());
  const touchRef = useRef<{ x: number; y: number } | null>(null);
  const onMainScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    scrollPosRef.current.set(viewKeyRef.current, el.scrollTop);
    const away =
      el.scrollHeight - el.scrollTop - el.clientHeight > 320;
    setAwayFromBottom(away);
    if (!away) setNewBelow(false);
  };
  const scrollToBottom = () => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({
      top: el.scrollHeight,
      behavior: prefersReducedMotion() ? "auto" : "smooth",
    });
    setNewBelow(false);
  };
  const sideScrollRef = useRef<HTMLDivElement | null>(null);
  // Each page starts at its top on the phone; conversation pages keep
  // their own stick-to-bottom behaviour instead.
  const viewKey = routeViewKey(view);
  const viewKeyRef = useRef(viewKey);
  viewKeyRef.current = viewKey;
  useEffect(() => {
    if (["room", "bot", "group"].includes(view.kind)) return;
    // 返回主页面恢复上次位置，不每次回顶部重找（参考图 P1）
    scrollRef.current?.scrollTo({ top: scrollPosRef.current.get(viewKey) ?? 0 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey]);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);

  // 实时态：SSE 推送为主（服务端 waitLiveEvents 持宿主 sse_server.py
  // 的 EventSource，sessions/quota/health/context 一变就推，页面收到
  // 立即刷 live/队列）；SSE 没接上时明标 fallback、20 秒轮询兜底，
  // 巡检（watchdog sse 线）负责拉起。切后台暂停，回前台立即刷。
  const [pushMode, setPushMode] = useState<"live" | "fallback" | "off">("fallback");
  useEffect(() => {
    if (!auto) { setPushMode("off"); return; }
    let cancelled = false;
    let seq = 0;
    const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
    void (async () => {
      while (!cancelled) {
        if (typeof document !== "undefined" && document.hidden) { await sleep(2000); continue; }
        try {
          const r = await api.waitLiveEvents({ sinceSeq: seq, waitMs: seq === 0 ? 0 : 20000 });
          if (cancelled) return;
          if (!r.ok) { setPushMode("fallback"); await sleep(5000); continue; }
          setPushMode("live");
          seq = Math.max(seq, r.latestSeq);
          if (r.resync || r.events.length > 0) {
            queryClient.invalidateQueries({ queryKey: ["live"] });
            queryClient.invalidateQueries({ queryKey: ["queue"] });
            queryClient.invalidateQueries({ queryKey: ["queue-board"] });
          }
        } catch {
          if (cancelled) return;
          setPushMode("fallback");
          await sleep(5000);
        }
      }
    })();
    return () => { cancelled = true; };
  }, [auto, queryClient]);
  const [pull, setPull] = useState<PullState>(PULL_IDLE);
  const dataMsRef = useRef<number | null>(null);
  const live = useQuery({
    queryKey: ["live"],
    // 后台轮询也设上限：请求挂住 15 秒就报错进状态机，不无限等；
    // react-query 保留上一份真数据，横条继续如实标年龄。
    queryFn: () =>
      withPullTimeout(
        api.getLiveState({}),
        PULL_DISPATCH_TIMEOUT_MS,
        "读取超时：15 秒还没回来，可能是网络慢或服务忙。",
      ),
    retry: false,
    // 推送通时只留 60 秒安全网；没通才 20 秒轮询兜底。
    refetchInterval: auto ? (pushMode === "live" ? 60000 : 20000) : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const routesQ = useQuery({
    queryKey: ["routes"],
    queryFn: () => api.getRoutes({}),
    // 名册变化远慢于消息：60 秒一轮，减轻整份 routes 解析的卡顿。
    refetchInterval: auto ? 60000 : false,
    refetchIntervalInBackground: false,
  });
  // 实时搜查：后端 realtime_search.py 读 realtime_watch 账本后写快照；
  // 30 秒一轮与搜查器自身节奏相当，读不到时 api 层回空状态。
  const realtimeQ = useQuery({
    queryKey: ["realtime-search"],
    queryFn: () => api.getRealtimeSearch({}),
    refetchInterval: auto ? 30000 : false,
    refetchIntervalInBackground: false,
  });
  const realtime = (realtimeQ.data ?? null) as RealtimeData | null;
  const sanshengQ = useQuery({
    queryKey: ["sansheng"],
    queryFn: () => api.getSansheng({}),
    refetchInterval: auto ? 30000 : false,
    refetchIntervalInBackground: false,
  });
  const sansheng = (sanshengQ.data ?? null) as SanshengData | null;
  const dashboardQ = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.getDashboard({}),
    refetchInterval: auto ? 60000 : false,
    refetchIntervalInBackground: false,
  });
  const dashboard = (dashboardQ.data ?? null) as DashboardData | null;
  const pullOnMutate = () =>
    setPull({
      phase: "dispatching",
      startedAt: Date.now(),
      baselineMs: dataMsRef.current,
      reason: "",
    });
  const pullOnSuccess = (r: { ok?: boolean; message?: string }) => {
    if (r && r.ok === false) {
      setPull((prev) => ({
        ...prev,
        phase: "failed",
        reason: r.message || "拉取没派出去。",
      }));
      return;
    }
    setPull((prev) =>
      prev.phase === "dispatching"
        ? { ...prev, phase: "waiting", reason: r?.message ?? "" }
        : prev,
    );
  };
  const pullOnError = (e: unknown) =>
    setPull((prev) => ({
      ...prev,
      phase: "failed",
      reason: e instanceof Error ? e.message : "拉取请求失败，网络或服务异常。",
    }));
  const refresh = useMutation({
    mutationFn: () =>
      withPullTimeout(
        api.refreshFromWorkspace({}),
        PULL_DISPATCH_TIMEOUT_MS,
        "派拉取超时：15 秒没回应，请求可能没派出去。",
      ),
    onMutate: pullOnMutate,
    onSuccess: (r) => {
      pullOnSuccess(r);
      setNotice(r.message);
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["messages"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
      queryClient.invalidateQueries({ queryKey: ["agent-route"] });
    },
    onError: (e) => {
      pullOnError(e);
      setNotice("刷新没派出去，稍后再试。");
    },
  });
  // 数据过期时自动拉取（静默，不弹通知）；2 分钟内只触发一次，
  // 防重复派活。触发条件在下面 dataStale 的 effect 里。
  const autoRefresh = useMutation({
    mutationFn: () =>
      withPullTimeout(
        api.refreshFromWorkspace({}),
        PULL_DISPATCH_TIMEOUT_MS,
        "派拉取超时：15 秒没回应，请求可能没派出去。",
      ),
    onMutate: pullOnMutate,
    onSuccess: (r) => {
      pullOnSuccess(r);
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
    },
    onError: pullOnError,
  });
  const lastAutoRefreshRef = useRef(0);

  // ----- 传话： composer sends to the chief; search mode keeps filtering --
  const [composerMode, setComposerMode] = useState<"send" | "search">("send");
  const [quickOpen, setQuickOpen] = useState(false);
  // 输入区快捷面板/侧边大菜单条件渲染卸载时焦点掉 body（真渲染13 390
  // 实测）：关闭前焦点在面板/菜单内则还给各自触发钮。
  const quickBtnRef = useRef<HTMLButtonElement>(null);
  const quickPanelRef = useRef<HTMLDivElement>(null);
  const menuBtnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const closeMenu = () => {
    returnFocusIfInside(menuBtnRef.current, menuRef.current);
    setMenuOpen(false);
  };
  useEffect(() => {
    if (!menuOpen) return;
    const menu = menuRef.current;
    if (!menu) return;
    const focusable = () => Array.from(menu.querySelectorAll<HTMLElement>(
      'a[href],button:not(:disabled),input:not([type="hidden"]),select,textarea,[tabindex]:not([tabindex="-1"])',
    )).filter((el) => el.tabIndex >= 0
      && !el.closest("[hidden], [inert], [aria-hidden='true']")
      && el.getClientRects().length > 0
      && window.getComputedStyle(el).visibility !== "hidden");
    const frame = requestAnimationFrame(() => (focusable()[0] ?? menu).focus({ preventScroll: true }));
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeMenu();
        return;
      }
      if (e.key !== "Tab") return;
      const items = focusable();
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (!first || !last) {
        e.preventDefault();
        menu.focus();
      } else if (e.shiftKey && (active === first || active === menu || !menu.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || active === menu || !menu.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuOpen]);
  const [composerError, setComposerError] = useState("");
  const [noticeAction, setNoticeAction] = useState<{
    label: string;
    run: () => void;
  } | null>(null);
  const [botTabRequest, setBotTabRequest] = useState<{
    tab: "inbox" | "route" | "traffic";
    nonce: number;
  } | null>(null);
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const unreplied = inboxQ.data?.unreplied ?? 0;
  const roomsQ = useQuery({
    queryKey: ["rooms"],
    queryFn: () => api.getRooms({}),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
  });
  // Cards she just decided: key -> chosen option. Keeps the card on
  // screen briefly （已定 + 撤销） before it joins the hidden decided set.
  // localDecided is the optimistic copy of decisions not yet confirmed
  // by a live fetch: it keeps the card hidden (and the count dropped)
  // even if the linger timer expires before the server list refreshes,
  // so a decided card can never flash back.
  const [justDecided, setJustDecided] = useState<Record<string, string>>({});
  const [localDecided, setLocalDecided] = useState<Record<string, DecisionEntry>>({});
  const justDecidedTimers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const sendMessage = useMutation({
    mutationFn: (args: Parameters<typeof api.sendMessage>[0] & { composerRouteKey?: string }) => {
      const { composerRouteKey: _composerRouteKey, ...messageArgs } = args;
      return api.sendMessage(messageArgs);
    },
    onMutate: async (args) => {
      await queryClient.cancelQueries({ queryKey: ["inbox"] });
      const nowIso = new Date().toISOString();
      queryClient.setQueryData<InboxData>(["inbox"], (old) => ({
        messages: [
          ...(old?.messages ?? []),
          {
            id: args.id,
            text: args.text,
            contextName: args.contextName ?? "",
            contextSeat: args.contextSeat ?? 0,
            contextFn: args.contextFn ?? "",
            contextModel: args.contextModel ?? "",
            contextEffort: args.contextEffort ?? "",
            contextLatest: args.contextLatest ?? "",
            status: "pending" as const,
            reply: "",
            error: "",
            createdAt: nowIso,
            updatedAt: nowIso,
            repliedAt: null,
          },
        ],
        unreplied: (old?.unreplied ?? 0) + 1,
      }));
    },
    onSuccess: (r) => {
      queryClient.setQueryData<InboxData>(["inbox"], (old) =>
        old
          ? {
              ...old,
              messages: old.messages.map((m) => (m.id === r.message.id ? r.message : m)),
            }
          : old,
      );
      if (r.message.status === "failed") {
        setNotice(r.message.error || "没能唤醒总指挥，稍后重发。");
        setNoticeAction(null);
      }
    },
    onError: (e, args) => {
      queryClient.setQueryData<InboxData>(["inbox"], (old) =>
        old
          ? { ...old, messages: old.messages.filter((m) => m.id !== args.id) }
          : old,
      );
      setComposerForKey(
        args.composerRouteKey ?? routeViewKey(viewRef.current),
        (cur) => (cur.trim() ? cur : args.text),
      );
      setNotice(
        `没发出去：${e instanceof Error ? e.message : "网络或服务异常"}。原文已放回输入框。`,
      );
      setNoticeAction(null);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["inbox"] }),
  });
  return { mdUp, routeOwner, queryClient, auto, setAuto, notice, setNotice, view, setView, viewRef, routeIdRef, nextRouteIdRef, routeViewsRef, routeStackRef, pendingRouteRef, profileOrigin, roomOrigins, detailOrigins, mobileOpen, setMobileOpen, menuOpen, setMenuOpen, settingsQuery, setSettingsQuery, sitesQuery, setSitesQuery, sitesTab, setSitesTab, sitesOpen, setSitesOpen, sideSearch, setSideSearch, onlyRunning, setOnlyRunning, sideOpen, setSideOpen, composerDrafts, setComposerForKey, templateRoom, setTemplateRoom, pendingDraft, setPendingDraft, highlight, setHighlight, searchText, setSearchText, kindFilter, setKindFilter, groupMeta, setGroupMeta, now, searchRef, scrollRef, awayFromBottom, setAwayFromBottom, newBelow, setNewBelow, latestSeenRef, scrollPosRef, touchRef, onMainScroll, scrollToBottom, sideScrollRef, viewKey, viewKeyRef, composerRef, pushMode, setPushMode, pull, setPull, dataMsRef, live, routesQ, realtimeQ, realtime, sanshengQ, sansheng, dashboardQ, dashboard, pullOnMutate, pullOnSuccess, pullOnError, refresh, autoRefresh, lastAutoRefreshRef, composerMode, setComposerMode, quickOpen, setQuickOpen, quickBtnRef, quickPanelRef, menuBtnRef, menuRef, closeMenu, composerError, setComposerError, noticeAction, setNoticeAction, botTabRequest, setBotTabRequest, inboxQ, unreplied, roomsQ, justDecided, setJustDecided, localDecided, setLocalDecided, justDecidedTimers, sendMessage };
}
