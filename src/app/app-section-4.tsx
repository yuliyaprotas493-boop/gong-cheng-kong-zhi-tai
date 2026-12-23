// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { Avatar, type Bot, cleanRecordText, clockText, EMPTY_BOT_PREF, fnLabel, plainTaskSentence, plainTaskTitle, platformTag, type RoomRef, seatText, shortBotName, tasksUnwiredOf } from "./index";
import { type SearchHitItem, useMemo, useRef } from "./externals";

// App 本体第 4 段（原 12197–12549 行）：hook 顺序与原 App 一致，入参 s 为前面各段的产出袋。
export function useAppSection4(__bag: any) {
const useTemplate = (text: string) => {
    if (__bag.templateRoom) {
      __bag.setPendingDraft({ roomId: __bag.templateRoom.id, text, nonce: Date.now() });
      __bag.openRoom(__bag.templateRoom);
      __bag.setNotice(`模板填进「${__bag.templateRoom.title}」草稿了，确认再发。`);
    } else {
      __bag.composeToChief(text);
      __bag.setNotice(`模板填进跟${chiefDisplay}的草稿了，确认再发。`);
    }
    __bag.setNoticeAction(null);
  };
  const jumpToHit = (hit: SearchHitItem) => {
    if (hit.roomId) {
      const room: RoomRef = {
        id: hit.roomId,
        kind: hit.roomKind,
        title: hit.roomTitle || hit.where,
        members: hit.roomMembers,
      };
      __bag.setHighlight({ roomId: hit.roomId, messageId: hit.messageId });
      __bag.openRoom(room);
      return;
    }
    if (hit.kind === "task" && hit.taskId) {
      __bag.openView({ kind: "task", id: hit.taskId });
      return;
    }
    if (hit.botKey === "chief") {
      __bag.openChiefInbox();
      return;
    }
    if (hit.botKey && __bag.bots.some((b) => b.name === hit.botKey)) {
      __bag.openBot(hit.botKey);
      return;
    }
    __bag.setNotice("这条的原处现在打不开（人或任务不在名单里了）。");
    __bag.setNoticeAction(null);
  };

  const searchQ = __bag.sideSearch.trim().toLowerCase();
  // Custom order first (edit mode), then the roster's own order. Hidden
  // bots leave the list outside edit mode; pinned bots get their own
  // section on top.
  const byCustomOrder = (list: Bot[]) =>
    [...list].sort((a, b) => {
      const oa = __bag.prefs.bots[a.name]?.order;
      const ob = __bag.prefs.bots[b.name]?.order;
      if (oa != null && ob != null) return oa - ob;
      if (oa != null) return -1;
      if (ob != null) return 1;
      return 0;
    });
  const isHidden = (b: Bot) => !__bag.editMode && Boolean(__bag.prefs.bots[b.name]?.hidden);
  const hiddenCount = __bag.bots.filter((b) => __bag.prefs.bots[b.name]?.hidden).length;
  const pinnedBots = byCustomOrder(
    __bag.bots.filter((b) => b !== __bag.chief && __bag.prefs.bots[b.name]?.pinned && !isHidden(b)),
  );
  const visibleBots = byCustomOrder(
    __bag.bots.filter(
      (b) =>
        !isHidden(b) &&
        (!__bag.onlyRunning || b.running) &&
        (!searchQ ||
          `${b.name} ${__bag.displayName(b.name)} ${__bag.noteOf(b.name)} ${b.fn} ${b.model} ${seatText(b.seat)}`
            .toLowerCase()
            .includes(searchQ)),
    ),
  );
  // Move within the list the bot currently sits in (pinned section or its
  // function group); order values are rewritten for that whole list.
  const moveBot = (list: Bot[], bot: Bot, dir: -1 | 1) => {
    const i = list.findIndex((b) => b.name === bot.name);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= list.length) return;
    const next = [...list];
    const [moved] = next.splice(i, 1);
    if (!moved) return;
    next.splice(j, 0, moved);
    const botsNext = { ...__bag.prefs.bots };
    next.forEach((b, idx) => {
      botsNext[b.name] = { ...(botsNext[b.name] ?? EMPTY_BOT_PREF), order: idx };
    });
    __bag.updatePrefs({ ...__bag.prefs, bots: botsNext });
  };
  const dragRef = useRef<{ listKey: string; name: string } | null>(null);
  const dropBot = (listKey: string, list: Bot[], target: Bot) => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (!drag || drag.listKey !== listKey || drag.name === target.name) return;
    const from = list.findIndex((b) => b.name === drag.name);
    const to = list.findIndex((b) => b.name === target.name);
    if (from < 0 || to < 0) return;
    const next = [...list];
    const [moved] = next.splice(from, 1);
    if (!moved) return;
    next.splice(to, 0, moved);
    const botsNext = { ...__bag.prefs.bots };
    next.forEach((b, idx) => {
      botsNext[b.name] = { ...(botsNext[b.name] ?? EMPTY_BOT_PREF), order: idx };
    });
    __bag.updatePrefs({ ...__bag.prefs, bots: botsNext });
  };
  const fnOrder = useMemo(() => {
    const order = (__bag.routesQ.data?.functions ?? []).map((f) => f.name);
    for (const b of __bag.bots) if (!order.includes(b.fn)) order.push(b.fn);
    return order;
  }, [__bag.routesQ.data, __bag.bots]);

  const currentBot =
    __bag.view.kind === "bot" || __bag.view.kind === "profile"
      ? __bag.bots.find((b) => b.name === __bag.view.name) ?? null
      : null;
  const currentTask =
    __bag.view.kind === "task" ? __bag.snap?.tasks.find((t) => t.id === __bag.view.id) ?? null : null;
  const headerTitle =
    __bag.view.kind === "chat"
      ? "总览"
      : __bag.view.kind === "more"
        ? "更多"
        : __bag.view.kind === "more-group"
          ? __bag.view.group
        : __bag.view.kind === "settings"
          ? "设置"
          : __bag.view.kind === "sites"
            ? "站点"
      : __bag.view.kind === "agents"
        ? "动态"
        : __bag.view.kind === "tasks"
          ? "任务"
      : __bag.view.kind === "task"
        ? (currentTask ? plainTaskTitle(currentTask) : "一件事")
        : __bag.view.kind === "orchestration"
          ? "谁等谁"
          : __bag.view.kind === "decision"
            ? "沟通"
            : __bag.view.kind === "group"
              ? "大家的记录"
              : __bag.view.kind === "fleet"
                ? "所有人全景"
                : __bag.view.kind === "bot"
                  ? __bag.displayName(__bag.view.name)
                  : __bag.view.kind === "profile"
                    ? `${__bag.displayName(__bag.view.name)}的档案`
                  : __bag.view.kind === "room"
                    ? __bag.view.room.title
                    : { honors: "奖惩榜", vision: "愿景导图", platforms: "平台", disputes: "验收与争议", replay: "以前的情况", budget: "费用", templates: "任务模板", daily: "日报", search: "历史搜索", feishu: "飞书提问", archlog: "日志与索引", memory: "记忆时间线", skills: "技能库", eval: "评测榜", browser: "浏览器", acp: "ACP 接入", files: "文件", events: "事件流", memaudit: "记忆审计", remote: "远程直连", realtime: "实时搜查", sansheng: "三省六部", dashboard: "数据仪表盘" }[__bag.view.panel];
  const headerSub =
    __bag.view.kind === "more"
      ? "细分功能都在这里"
      : __bag.view.kind === "more-group"
        ? "选择功能"
      : __bag.view.kind === "settings"
        ? "费用、平台、奖惩和常规设置"
        : __bag.view.kind === "sites"
          ? "项目、站点和工作区"
          : __bag.view.kind === "chat"
      ? __bag.decisionGates
        ? `${__bag.decisionGates} 件事等你拍板，点选项就行`
        : "团队消息在下方，目标待办请到沟通查看"
      : __bag.view.kind === "agents"
        ? `${__bag.peopleLabel}${__bag.staleBots ? ` · ${__bag.staleBots} 个可能卡住` : ""}（历史登记不计人数）`
        : __bag.view.kind === "tasks"
      ? __bag.snap && tasksUnwiredOf(__bag.snap) ? "任务未接通 · 空着不等于没活" : `${__bag.snap?.tasks.length ?? 0} 个任务 · 完成 ${__bag.doneTasks}/${__bag.snap?.tasks.length ?? 0}${__bag.decisionGates ? ` · ${__bag.decisionGates} 个等你拍板` : ""}`
      : __bag.view.kind === "task" && currentTask
        ? plainTaskSentence(currentTask, __bag.now)
        : __bag.view.kind === "orchestration"
          ? __bag.snap && tasksUnwiredOf(__bag.snap) ? "任务未接通 · 谁等谁、并排对照" : `${__bag.snap?.tasks.length ?? 0} 件事 · 做完 ${__bag.doneTasks} 件 · 谁等谁、并排对照`
          : __bag.view.kind === "decision"
            ? __bag.decisionGates
              ? `${__bag.decisionGates} 件事等你拍板`
              : "查看目标待办与团队消息"
            : __bag.view.kind === "fleet"
      ? `${__bag.peopleLabel} · 点一个人只看他`
      : __bag.view.kind === "group"
      ? `${__bag.peopleLabel} · ${__bag.groupMeta.total || __bag.snap?.messages.length || 0} 条记录${
          __bag.groupMeta.source === "stored" ? " · 存下来的情况" : ""
        }`
      : __bag.view.kind === "profile" && currentBot
        ? `${fnLabel(currentBot.fn)}集群 · 职责模型技能例程都在这改`
        : __bag.view.kind === "bot" && currentBot
        ? currentBot.name === __bag.chief?.name
          ? `总指挥 · 管派活的${currentBot.running ? " · 正在干活" : ""}`
          : `${fnLabel(currentBot.fn)}${currentBot.running ? " · 正在干活" : currentBot.stale ? " · 可能卡住" : " · 现在没在干活"}`
        : __bag.view.kind === "room"
          ? __bag.view.room.kind === "single"
            ? "单聊 · 直接跟他说话派活"
            : `${__bag.view.room.members.length} 人群聊 · @名字派给那个人`
          : __bag.view.kind === "panel"
            ? {
              honors: __bag.honorRows[0]
                ? `第一名 ${__bag.displayName(__bag.honorRows[0].bot.name)} ${__bag.honorRows[0].total} 分 · 你可以亲授勋章`
                : "积分排行榜 · 你可以亲授勋章",
              vision: "六条线 · 点卡片看详情",
              platforms: `${13 /* 平台数，与 ResourcePanels PLATFORMS 同步 */} 个平台 · 等级 · 模型 · 思考程度`,
              disputes: `等验收 ${__bag.verifying} 件`,
              replay: `${__bag.live.data?.history.length ?? 0} 个以前的时间点`,
              budget: __bag.snap?.costs.balanceUsd != null ? `中转还剩 $${__bag.snap.costs.balanceUsd.toFixed(2)} · 每模型费用明细` : "每模型费用明细",
              templates: "填参预览后填入草稿，不直接发",
              daily: "结论先行",
              search: "跨聊天任务想法，点跳回原处",
              feishu: "未绑定 · 绑定步骤和测试草稿",
              archlog: "现行 v1.3.164 RC6 · 总索引 528 条",
              memory: "新说法在上，旧说法已作废",
              skills: "装卸启停",
              eval: "按记录统计",
              browser: "只看面 · 任务步骤真事件",
              acp: "入口状态",
              files: "共享工作区 · 互发评审",
              events: "游标补齐 · 每行标数据源与时刻",
              memaudit: "谁改了记忆 · 可查可撤",
              remote: "待配对",
            }[__bag.view.panel]
          : "";

  // Chat surfaces are white and full-screen: a room or the chief's
  // conversation hides the phone tab bar so the talk owns the screen,
  // exactly like the reference; records pages share the white surface.
  const chiefChat = __bag.view.kind === "bot" && __bag.view.name === __bag.chief?.name;
  const fullChat = __bag.view.kind === "room" || chiefChat;
  const chatSurface = fullChat || __bag.view.kind === "bot" || __bag.view.kind === "group";

  // "@名字" alone jumps to a bot; anything longer is a message to send.
  const activeText = __bag.composerMode === "send" ? __bag.composer : __bag.searchText;
  const atQuery = /^@[^\s]*$/.test(activeText.trim())
    ? activeText.trim().slice(1).toLowerCase()
    : null;
  const atMatches =
    atQuery !== null
      ? __bag.bots
          .filter(
            (b) =>
              !__bag.prefs.bots[b.name]?.hidden &&
              (!atQuery ||
                `${b.name} ${__bag.displayName(b.name)} ${b.fn} ${seatText(b.seat)}`
                  .toLowerCase()
                  .includes(atQuery)),
          )
          .slice(0, 8)
      : [];
  const filterText =
    __bag.composerMode === "search" && atQuery === null ? __bag.searchText : "";
  // Sending from a workstation's conversation carries that bot as context;
  // the chief relays or answers — the message never pretends to reach a
  // closed workstation directly.
  const contextBot =
    __bag.view.kind === "bot" && currentBot && currentBot.name !== __bag.chief?.name
      ? currentBot
      : null;
  const chiefDisplay = __bag.chief ? __bag.displayName(__bag.chief.name) : "小总";
  const composerPlaceholder =
    __bag.composerMode === "search"
      ? "找这条对话里的话，或 @ 找人"
      : contextBot
        ? `关于${__bag.displayName(contextBot.name)}，跟${chiefDisplay}说…`
        : chiefChat
          ? "发消息…"
          : `跟${chiefDisplay}说话…`;
  const doSend = () => {
    const text = __bag.composer.trim();
    if (!text) {
      __bag.setComposerError("先写点什么再发。");
      return;
    }
    if (__bag.sendMessage.isPending) return;
    __bag.setComposerError("");
    __bag.setComposer("");
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    __bag.sendMessage.mutate({
      id,
      text,
      contextName: contextBot?.name ?? "",
      contextSeat: contextBot?.seat ?? 0,
      contextFn: contextBot?.fn ?? "",
      contextModel: contextBot?.model ?? "",
      contextEffort: contextBot?.effort ?? "",
      contextLatest: (contextBot?.thinking || contextBot?.latest || "").slice(0, 1000),
      composerRouteKey: __bag.composerRouteKey,
    });
    if (contextBot) {
      __bag.setNotice(
        `已提交给${chiefDisplay}（带${__bag.displayName(contextBot.name)}上下文），送达状态以聊天里的标记为准，未送达会明说。`,
      );
      __bag.setNoticeAction({ label: "看聊天", run: __bag.openChiefInbox });
    } else {
      __bag.setNotice("");
      __bag.setNoticeAction(null);
      if (__bag.view.kind === "chat" || __bag.view.kind === "group") __bag.openChiefInbox();
    }
  };

  const botRow = (bot: Bot, chiefRow = false) => {
    const selected = __bag.view.kind === "bot" && __bag.view.name === bot.name;
    const note = __bag.noteOf(bot.name);
    // One plain line only; seat / model / thinking live in the detail.
    const line =
      note ||
      (chiefRow && bot.stale
        ? "可能卡住了，很久没动静"
        : bot.running
        ? bot.task
          ? `正在干活：${cleanRecordText(bot.task)}`
          : "正在干活"
          : `做${fnLabel(bot.fn)}这块`);
    return (
      <button
        key={bot.name}
        type="button"
        aria-label={`跟${__bag.displayName(bot.name)}单聊`}
        aria-current={selected || undefined}
        onClick={() => __bag.openSingle(bot)}
        className={`flex min-h-[64px] w-full items-center gap-3 rounded-[20px] px-3 py-2.5 text-left ${
          selected ? "md:bg-[var(--surface)]" : ""
        } hover:bg-[var(--surface)]`}
      >
        <Avatar name={bot.name} running={bot.running} chief={chiefRow} size={44} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-1.5">
            <span className="min-w-0 flex-1 truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
              {chiefRow ? `${shortBotName(__bag.displayName(bot.name))} · 管派活的` : shortBotName(__bag.displayName(bot.name))}
              {__bag.prefs.bots[bot.name]?.pinned && !chiefRow ? " 📌" : ""}
            </span>
            {chiefRow && __bag.unreplied > 0 && (
              <span className="shrink-0 rounded-full bg-[var(--accent)] px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-[var(--on-accent)]">
                {__bag.unreplied} 待回复
              </span>
            )}
            {bot.last && (
              <span className="shrink-0 text-xs tabular-nums text-[var(--faint)]">
                {clockText(bot.last)}
              </span>
            )}
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
            {bot.running && bot.task
              ? line
              : `${line} · ${platformTag(bot.model, bot.effort, bot.name, bot.fn)}`}
          </span>
        </span>
        <span
          aria-hidden="true"
          className={`h-2.5 w-2.5 shrink-0 rounded-full ${
            bot.running
              ? "live-dot bg-[var(--green)]"
              : bot.stale
                ? "bg-[var(--amber)]"
                : "bg-[var(--border)]"
          }`}
        />
      </button>
    );
  };
  return { useTemplate, jumpToHit, searchQ, byCustomOrder, isHidden, hiddenCount, pinnedBots, visibleBots, moveBot, dragRef, dropBot, fnOrder, currentBot, currentTask, headerTitle, headerSub, chiefChat, fullChat, chatSurface, activeText, atQuery, atMatches, filterText, contextBot, chiefDisplay, composerPlaceholder, doSend, botRow };
}
