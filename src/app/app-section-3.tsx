// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { type DecideArgs, type DecisionEntry, type DecisionsCtx, type Live, plainTaskTitle, PULL_DELIVERY_TIMEOUT_MS, PULL_DISPATCH_TIMEOUT_MS, PULL_IDLE, type Task, type UndoArgs, waitingDecisionCount } from "./index";
import { api, computeHonors, useEffect, useMemo, useQuery } from "./externals";

// App 本体第 3 段（原 11845–12195 行）：hook 顺序与原 App 一致，入参 s 为前面各段的产出袋。
export function useAppSection3(__bag: any) {
useEffect(() => {
    const sessionsStale = !!__bag.snap && __bag.source === "workspace" &&
      (__bag.sessionsAge === null || __bag.sessionsAge > 90 * 1000);
    if (!__bag.dataStale && !sessionsStale) return;
    if (__bag.pullPhase === "dispatching" || __bag.pullPhase === "waiting") return;
    if (typeof document !== "undefined" && document.hidden) return;
    if (Date.now() - __bag.lastAutoRefreshRef.current < 2 * 60 * 1000) return;
    __bag.lastAutoRefreshRef.current = Date.now();
    __bag.autoRefreshMutate();
  }, [__bag.dataStale, __bag.sessionsAge, __bag.snap, __bag.source, __bag.now, __bag.pullPhase, __bag.autoRefreshMutate]);
  // 成功只认时间戳真前进：新数据比本轮 baseline 新才清拉取态；
  // 请求返回但时间戳没动（送达没回来）不算成功，继续等到超时明标。
  useEffect(() => {
    if (__bag.pull.phase === "idle") return;
    const advanced =
      __bag.dataMs !== null && __bag.pull.baselineMs !== null && __bag.dataMs > __bag.pull.baselineMs;
    if (advanced || !__bag.dataStale) __bag.setPull(PULL_IDLE);
  }, [__bag.dataMs, __bag.dataStale, __bag.pull.phase, __bag.pull.baselineMs]);
  // 送达超时明标：派发 15 秒、等送达 60 秒封顶，不无限「正在拉取」。
  useEffect(() => {
    if (__bag.pull.phase !== "dispatching" && __bag.pull.phase !== "waiting") return;
    const limit =
      __bag.pull.phase === "dispatching" ? PULL_DISPATCH_TIMEOUT_MS : PULL_DELIVERY_TIMEOUT_MS;
    if (__bag.now - __bag.pull.startedAt <= limit) return;
    __bag.setPull((prev) =>
      prev.phase === __bag.pull.phase && prev.startedAt === __bag.pull.startedAt
        ? {
            ...prev,
            phase: "failed",
            reason:
              prev.phase === "dispatching"
                ? "派拉取 15 秒没回应，请求可能没派出去。"
                : "这一轮拉取 60 秒还没送达（送达慢，可能还在路上，后台会继续派，可点重试）。",
          }
        : prev,
    );
  }, [__bag.now, __bag.pull.phase, __bag.pull.startedAt]);
  // 回前台立即刷真数据，不等下一个 20 秒轮询点。
  useEffect(() => {
    const onVisible = () => {
      if (document.hidden) return;
      __bag.queryClient.invalidateQueries({ queryKey: ["live"] });
      __bag.queryClient.invalidateQueries({ queryKey: ["inbox"] });
      __bag.queryClient.invalidateQueries({ queryKey: ["rooms"] });
      __bag.queryClient.invalidateQueries({ queryKey: ["routes"] });
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [__bag.queryClient]);
  // 奖惩：她亲授的勋章/加分/扣分（服务端）+ 真实记录算的基础分。
  const awardsQ = useQuery({
    queryKey: ["awards"],
    queryFn: () => api.getAwards({}),
    refetchInterval: __bag.auto ? 15000 : false,
    refetchIntervalInBackground: false,
  });
  const awards = awardsQ.data?.awards ?? [];
  const scoreMeta = awardsQ.data
    ? { wired: !!awardsQ.data.wired, autoCount: awardsQ.data.autoCount ?? 0, readError: awardsQ.data.readError ?? "" }
    : null;
  const honorRows = useMemo(
    () => (__bag.snap ? computeHonors(__bag.bots, __bag.snap, awards) : []),
    [__bag.snap, __bag.bots, awards],
  );
  const honorByName = useMemo(
    () => new Map(honorRows.map((r) => [r.bot.name, r])),
    [honorRows],
  );
  const doneTasks = __bag.snap?.tasks.filter((t) => t.status === "DONE").length ?? 0;
  const openTasks = (__bag.snap?.tasks.length ?? 0) - doneTasks;
  const verifying = __bag.snap?.tasks.filter((t) => t.status === "VERIFYING").length ?? 0;
  // Decided cards vanish from every list/count at once; the card she
  // just tapped lingers a few seconds (justDecided) showing 已定 + 撤销.
  // decided = server decisions merged with the optimistic local copy,
  // so counts drop the moment she taps and stay dropped until the
  // server confirms (local entries are pruned once it does).
  const decidedMap = useMemo(() => {
    const m = new Map<string, DecisionEntry>();
    for (const d of __bag.live.data?.decisions ?? [])
      m.set(d.taskId, { option: d.option, decidedAt: d.decidedAt });
    for (const [k, v] of Object.entries((__bag.localDecided as Record<string, any>))) m.set(k, v);
    return m;
  }, [__bag.live.data?.decisions, __bag.localDecided]);
  const decidedHidden = useMemo(
    () => new Set(decidedMap.keys()),
    [decidedMap],
  );
  const cardHidden = useMemo(() => {
    const s = new Set(decidedHidden);
    for (const k of Object.keys(__bag.justDecided)) s.delete(k);
    return s;
  }, [decidedHidden, __bag.justDecided]);
  useEffect(() => {
    const server = new Set((__bag.live.data?.decisions ?? []).map((d) => d.taskId));
    __bag.setLocalDecided((prev) => {
      const keys = Object.keys(prev).filter((k) => !server.has(k));
      if (keys.length === Object.keys(prev).length) return prev;
      const next: Record<string, DecisionEntry> = {};
      for (const k of keys) {
        const v = prev[k];
        if (v) next[k] = v;
      }
      return next;
    });
  }, [__bag.live.data?.decisions]);
  // 待我定全站同一口径（waitingDecisionCount）：侧栏/底栏角标、待我定
  // 页首句、任务页汇总、页头副标题都用这个数。
  const decisionGates = __bag.snap
    ? waitingDecisionCount(__bag.snap, decidedHidden, decidedMap, __bag.now)
    : 0;
  // Newest visible message identity; a change while scrolled up flags
  // 有新消息 on the back-to-bottom button instead of yanking the reader.
  const latestMsgKey = `${__bag.snap?.messages[0]?.id ?? ""}|${__bag.inboxQ.data?.messages[__bag.inboxQ.data.messages.length - 1]?.id ?? ""}|${__bag.inboxQ.data?.messages[__bag.inboxQ.data.messages.length - 1]?.repliedAt ?? ""}|${__bag.roomsQ.data?.rooms[0]?.id ?? ""}|${__bag.roomsQ.data?.rooms[0]?.lastAt ?? ""}`;
  useEffect(() => {
    if (!__bag.latestSeenRef.current) {
      __bag.latestSeenRef.current = latestMsgKey;
      return;
    }
    if (latestMsgKey !== __bag.latestSeenRef.current) {
      __bag.latestSeenRef.current = latestMsgKey;
      if (__bag.awayFromBottom) __bag.setNewBelow(true);
    }
  }, [latestMsgKey, __bag.awayFromBottom]);
  // Native listener + an immediate position check on view/content
  // change, so 回到底部 is right even before the first scroll event.
  useEffect(() => {
    const el = __bag.scrollRef.current;
    if (!el) return;
    const check = () => {
      const away =
      el.scrollHeight - el.scrollTop - el.clientHeight > 320;
      __bag.setAwayFromBottom(away);
      if (!away) __bag.setNewBelow(false);
    };
    el.addEventListener("scroll", check, { passive: true });
    const raf = requestAnimationFrame(check);
    return () => {
      el.removeEventListener("scroll", check);
      cancelAnimationFrame(raf);
    };
  }, [__bag.view.kind, latestMsgKey]);
  const decideTask = (t: Task) => {
    __bag.setComposerMode("send");
    __bag.setComposer(
      `【等我定的事「${plainTaskTitle(t)}」】我的决定：`,
    );
    __bag.openChiefInbox();
    requestAnimationFrame(() => __bag.composerRef.current?.focus());
  };
  const sendToChief = (text: string) => {
    if (__bag.sendMessage.isPending) return;
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    __bag.sendMessage.mutate({
      id,
      text,
      contextName: "",
      contextSeat: 0,
      contextFn: "",
      contextModel: "",
      contextEffort: "",
      contextLatest: "",
    });
  };
  const newMsgId = () =>
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  // One tap decides, for every 待我定 card kind: the choice is stored
  // server-side under the card's stable key and sent to the chief in
  // the same action. The card shows 已定 + 撤销 for a few seconds, then
  // disappears for good (return, reload, and snapshot refresh
  // included). The optimistic local copy + merging the server's reply
  // into the live cache mean the card cannot flash back while a poll
  // is still in flight; a failed save restores the card and throws so
  // the card itself says it did not save.
  const startJustDecidedTimer = (key: string) => {
    const old = __bag.justDecidedTimers.current[key];
    if (old) clearTimeout(old);
    __bag.justDecidedTimers.current[key] = setTimeout(() => {
      __bag.setJustDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }, 6000);
  };
  const decideCard = async ({ key, title, option, messageText }: DecideArgs) => {
    __bag.setLocalDecided((prev) => ({
      ...prev,
      [key]: { option, decidedAt: new Date().toISOString() },
    }));
    __bag.setJustDecided((prev) => ({ ...prev, [key]: option }));
    try {
      const r = await api.decideGate({
        id: newMsgId(),
        taskId: key,
        taskTitle: title,
        option,
        messageText: messageText ?? "",
      });
      if (r.delivered === false || r.message?.status === "failed") {
        // 未送达执行端：决定只存本地草稿，卡片保留待办，不隐藏假成功。
        const timer = __bag.justDecidedTimers.current[key];
        if (timer) clearTimeout(timer);
        __bag.setLocalDecided((prev) => {
          const next = { ...prev };
          delete next[key];
          return next;
        });
        __bag.setJustDecided((prev) => {
          const next = { ...prev };
          delete next[key];
          return next;
        });
        __bag.queryClient.invalidateQueries({ queryKey: ["inbox"] });
        __bag.setNotice(
          `决定「${option}」已保存本地草稿，但未送达执行端，卡片保留，连接恢复后重发。`,
        );
        __bag.setNoticeAction(null);
        return;
      }
      // Merge the confirmed decision into the live cache at once; the
      // refetch that follows reads the same row back from the server.
      __bag.queryClient.setQueryData(["live"], (old) =>
        old
          ? {
              ...old,
              decisions: [
                ...old.decisions.filter((d) => d.taskId !== r.decision.taskId),
                r.decision,
              ],
            }
          : old,
      );
      __bag.setLocalDecided((prev) => ({
        ...prev,
        [key]: { option: r.decision.option, decidedAt: r.decision.decidedAt },
      }));
      __bag.queryClient.invalidateQueries({ queryKey: ["live"] });
      __bag.queryClient.invalidateQueries({ queryKey: ["inbox"] });
      if (r.message.status === "failed") {
        __bag.setNotice(
          `决定已存下：${option}。但没能唤醒总指挥，去聊天里重发那条。`,
        );
        __bag.setNoticeAction(null);
      }
      startJustDecidedTimer(key);
    } catch (e) {
      const timer = __bag.justDecidedTimers.current[key];
      if (timer) clearTimeout(timer);
      __bag.setLocalDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      __bag.setJustDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      throw e;
    }
  };
  const undoCard = async ({ key, altKeys, title, option, messageText }: UndoArgs) => {
    const keys = [key, ...(altKeys ?? [])];
    const timer = __bag.justDecidedTimers.current[key];
    if (timer) clearTimeout(timer);
    const prevLocal = __bag.localDecided[key];
    __bag.setJustDecided((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    __bag.setLocalDecided((prev) => {
      const next = { ...prev };
      for (const k of keys) delete next[k];
      return next;
    });
    __bag.queryClient.setQueryData(["live"], (old) =>
      old
        ? { ...old, decisions: old.decisions.filter((d) => !keys.includes(d.taskId)) }
        : old,
    );
    try {
      for (const k of keys) {
        await api.undoDecision({
          id: newMsgId(),
          taskId: k,
          // Alt keys are the same card under its fallback key: clear
          // the row silently, one undo message to the chief is enough.
          taskTitle: k === key ? title : "",
          option,
          messageText: k === key ? (messageText ?? "") : "",
        });
      }
    } catch (e) {
      // Undo did not save: the decision stands, say so on the card.
      if (prevLocal)
        __bag.setLocalDecided((prev) => ({ ...prev, [key]: prevLocal }));
      __bag.setJustDecided((prev) => ({ ...prev, [key]: option }));
      startJustDecidedTimer(key);
      __bag.queryClient.invalidateQueries({ queryKey: ["live"] });
      throw e;
    }
    await __bag.queryClient.invalidateQueries({ queryKey: ["live"] });
    __bag.queryClient.invalidateQueries({ queryKey: ["inbox"] });
    __bag.setNotice("已撤销，卡片回来了，重新点就行。");
    __bag.setNoticeAction(null);
  };
  const chooseDecision = (t: Task, option: string) =>
    decideCard({ key: t.id, title: t.title, option });
  const undoDecision = (t: Task, option: string) =>
    undoCard({ key: t.id, title: t.title, option });
  const decisionsCtx = useMemo<DecisionsCtx>(
    () => ({
      hidden: decidedHidden,
      cardHidden,
      decided: decidedMap,
      justDecided: __bag.justDecided,
      decide: decideCard,
      undo: undoCard,
    }),
    // decideCard/undoCard close over fresh state each render; the memo
    // is only to keep the context value stable between polls.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [decidedHidden, cardHidden, decidedMap, __bag.justDecided, __bag.localDecided],
  );
  const quickAsk = (text: string) => {
    sendToChief(text);
    __bag.setNotice("");
    __bag.setNoticeAction(null);
    __bag.openChiefInbox();
  };
  const openTask = (t: Task) => __bag.openView({ kind: "task", id: t.id });
  // Diff annotation relays through the chief (the scheduling lead), who
  // forwards it to the task's workstation; the reply lands in 传话.
  const annotateTask = (t: Task, file: string, text: string) => {
    __bag.setComposerMode("send");
    __bag.setComposer(
      `【改动意见「${plainTaskTitle(t)}」${file ? ` · ${file}` : ""}】${text}（请转给${t.owner ? __bag.displayName(t.owner) : "负责的人"}处理，处理完回我）`,
    );
    __bag.openChiefInbox();
  };
  // Task-card actions （派活/催办/验收） prefill the chief composer with
  // the task named; she confirms before anything is sent.
  const composeTask = (t: Task, verb: string) => {
    __bag.setComposerMode("send");
    __bag.setComposer(`【任务「${plainTaskTitle(t)}」】${verb}`);
    __bag.openChiefInbox();
    requestAnimationFrame(() => __bag.composerRef.current?.focus());
  };
  const talkTask = (t: Task) => {
    __bag.setComposerMode("send");
    __bag.setComposer(`【任务「${plainTaskTitle(t)}」】`);
    __bag.openChiefInbox();
    requestAnimationFrame(() => __bag.composerRef.current?.focus());
  };
  // Prefill the composer (e.g. an Orca diff annotation) so the user
  // writes her own words before anything is sent to the chief.
  const composeToChief = (text: string) => {
    __bag.setComposerMode("send");
    __bag.setComposer(text);
    __bag.openChiefInbox();
    requestAnimationFrame(() => __bag.composerRef.current?.focus());
  };
  return { awardsQ, awards, scoreMeta, honorRows, honorByName, doneTasks, openTasks, verifying, decidedMap, decidedHidden, cardHidden, decisionGates, latestMsgKey, decideTask, sendToChief, newMsgId, startJustDecidedTimer, decideCard, undoCard, chooseDecision, undoDecision, decisionsCtx, quickAsk, openTask, annotateTask, composeTask, talkTask, composeToChief };
}
