// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { Avatar, type Bot, fnLabel, Icon, ICON, type MsgActions, type Panel, shortModel } from "./index";
import { api, useMutation, useQuery } from "./externals";

// App 本体第 5 段（原 12552–12735 行）：hook 顺序与原 App 一致，入参 s 为前面各段的产出袋。
export function useAppSection5(__bag: any) {
// Edit-mode row: rename, note, pin, hide, move up/down, drag to reorder.
  const botEditRow = (bot: Bot, listKey: string, list: Bot[], chiefRow = false) => {
    const pref = __bag.botPref(bot.name);
    const idx = list.findIndex((b) => b.name === bot.name);
    const iconBtn = (active: boolean) =>
      `grid h-12 w-12 shrink-0 place-items-center rounded-full md:h-11 md:w-11 ${
        active
          ? "bg-[var(--accent)] text-[var(--on-accent)]"
          : "bg-[var(--hover)] text-[var(--dim)]"
      } disabled:opacity-30`;
    return (
      <div
        key={bot.name}
        data-edit-only
        draggable
        onDragStart={() => {
          __bag.dragRef.current = { listKey, name: bot.name };
        }}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          __bag.dropBot(listKey, list, bot);
        }}
        className={`rounded-xl border border-dashed border-[var(--border)] px-2.5 py-2 ${
          pref.hidden ? "opacity-45" : ""
        }`}
      >
        <div className="flex max-w-full flex-wrap items-center gap-2">
          <span aria-hidden="true" className="hidden shrink-0 cursor-grab text-[var(--faint)] sm:block" title="拖动排序">
            ⠿
          </span>
          <Avatar name={bot.name} running={bot.running} chief={chiefRow} size={32} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium text-[var(--text)]">
              {__bag.displayName(bot.name)}
              {pref.hidden ? "（已隐藏）" : ""}
              {pref.pinned ? "（置顶）" : ""}
            </span>
            <span className="block truncate text-xs text-[var(--dim)]">
              {fnLabel(bot.fn)} · {shortModel(bot.model)}
            </span>
          </span>
          <button
            type="button"
            aria-label={`上移 ${__bag.displayName(bot.name)}`}
            disabled={idx <= 0}
            onClick={() => __bag.moveBot(list, bot, -1)}
            className={iconBtn(false)}
          >
            <Icon d={ICON.chevUp} size={16} />
          </button>
          <button
            type="button"
            aria-label={`下移 ${__bag.displayName(bot.name)}`}
            disabled={idx < 0 || idx >= list.length - 1}
            onClick={() => __bag.moveBot(list, bot, 1)}
            className={iconBtn(false)}
          >
            <Icon d={ICON.chevDown} size={16} />
          </button>
          <button
            type="button"
            aria-label={pref.pinned ? `取消置顶 ${__bag.displayName(bot.name)}` : `置顶 ${__bag.displayName(bot.name)}`}
            aria-pressed={pref.pinned}
            onClick={() => __bag.setBotPref(bot.name, { pinned: !pref.pinned })}
            className={iconBtn(pref.pinned)}
          >
            <Icon d={ICON.pin} size={16} />
          </button>
          <button
            type="button"
            aria-label={pref.hidden ? `显示 ${__bag.displayName(bot.name)}` : `隐藏 ${__bag.displayName(bot.name)}`}
            aria-pressed={pref.hidden}
            onClick={() => __bag.setBotPref(bot.name, { hidden: !pref.hidden })}
            className={iconBtn(pref.hidden)}
          >
            <Icon d={pref.hidden ? ICON.eyeOff : ICON.eye} size={16} />
          </button>
        </div>
        <div className="mt-2 flex max-w-full flex-wrap gap-2 sm:pl-6">
          <input
            type="text"
            aria-label={`${__bag.displayName(bot.name)} 的名字`}
            placeholder={`名字（现在叫${__bag.displayName(bot.name)}，改了就叫新名字）`}
            value={pref.displayName}
            maxLength={40}
            onChange={(e) => __bag.setBotPref(bot.name, { displayName: e.target.value })}
            className="min-w-0 flex-1 basis-[130px] rounded-[16px] bg-[var(--surface)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
          />
          <input
            type="text"
            aria-label={`${__bag.displayName(bot.name)} 的备注`}
            placeholder="备注"
            value={pref.note}
            maxLength={200}
            onChange={(e) => __bag.setBotPref(bot.name, { note: e.target.value })}
            className="min-w-0 flex-1 basis-[130px] rounded-[16px] bg-[var(--surface)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
          />
        </div>
      </div>
    );
  };

  // Long-press reactions, persisted server-side; optimistic so the
  // emoji pins to the bubble the instant she taps it.
  const reactionsQ = useQuery({
    queryKey: ["reactions"],
    queryFn: () => api.getReactions({}),
    staleTime: 30000,
  });
  const setReaction = useMutation({
    mutationFn: (args: { messageKey: string; reaction: string }) =>
      api.setReaction(args),
    onMutate: async (args) => {
      await __bag.queryClient.cancelQueries({ queryKey: ["reactions"] });
      __bag.queryClient.setQueryData(
        ["reactions"],
        (old) => {
          const next = { ...(old?.reactions ?? {}) };
          if (args.reaction) next[args.messageKey] = args.reaction;
          else delete next[args.messageKey];
          return { reactions: next };
        },
      );
    },
    onError: () => {
      __bag.setNotice("反应没存上，稍后再试。");
      __bag.setNoticeAction(null);
      __bag.queryClient.invalidateQueries({ queryKey: ["reactions"] });
    },
  });
  const msgActions: MsgActions = {
    reactions: reactionsQ.data?.reactions ?? {},
    toggleReaction: (key, emoji) =>
      setReaction.mutate({
        messageKey: key,
        reaction:
          (reactionsQ.data?.reactions ?? {})[key] === emoji ? "" : emoji,
      }),
    // Quote into the chief composer (rooms override with their own).
    onReply: (who, text) => {
      __bag.setComposerMode("send");
      __bag.setComposer(
        (cur) =>
          `引用 ${who}：「${text.replace(/\s+/g, " ").slice(0, 160)}」\n${cur}`,
      );
      if (__bag.view.kind !== "bot" && __bag.view.kind !== "group") __bag.openChiefInbox();
      requestAnimationFrame(() => __bag.composerRef.current?.focus());
    },
  };

  const panelNav: { id: Panel; label: string; icon: string; meta: string }[] = [
    {
      id: "honors",
      label: "奖惩榜",
      icon: ICON.rank,
      meta: __bag.honorRows[0]
        ? `第一 ${__bag.displayName(__bag.honorRows[0].bot.name)} ${__bag.honorRows[0].total} 分`
        : "",
    },
    { id: "vision", label: "愿景导图", icon: ICON.vision, meta: "六条线" },
    { id: "platforms", label: "平台", icon: ICON.platform, meta: `${13 /* 平台数，与 ResourcePanels PLATFORMS 同步 */} 个平台` },
    { id: "disputes", label: "验收与争议", icon: ICON.disputes, meta: __bag.verifying ? `等验收 ${__bag.verifying}` : "" },
    { id: "replay", label: "以前的情况", icon: ICON.replay2, meta: `${__bag.live.data?.history.length ?? 0} 个时间点` },
    {
      id: "budget",
      label: "费用",
      icon: ICON.cost,
      meta: __bag.snap?.costs.balanceUsd != null ? `$${__bag.snap.costs.balanceUsd.toFixed(2)}` : "",
    },
    { id: "templates", label: "任务模板", icon: ICON.tmpl, meta: "填参填草稿" },
    { id: "daily", label: "日报", icon: ICON.daily2, meta: "" },
    { id: "search", label: "历史搜索", icon: ICON.hsearch, meta: "聊天 · 任务 · 人员 · 文件" },
    { id: "feishu", label: "飞书提问", icon: ICON.feishu2, meta: "未绑定" },
    { id: "archlog", label: "日志与索引", icon: ICON.list, meta: "总索引 528 条" },
    { id: "memory", label: "记忆时间线", icon: ICON.clock, meta: "新说法替代旧说法" },
    { id: "skills", label: "技能库", icon: ICON.star, meta: "席位技能 · 提示词同步真源" },
    { id: "eval", label: "评测榜", icon: ICON.chart, meta: "按记录算" },
    { id: "browser", label: "浏览器", icon: ICON.site, meta: "只看 · 任务事件" },
    { id: "acp", label: "ACP 接入", icon: ICON.platform, meta: "入口状态" },
    { id: "files", label: "文件", icon: ICON.folder, meta: "工作区 · 互发评审" },
    { id: "events", label: "事件流", icon: ICON.list, meta: "游标补齐不漏不重" },
    { id: "memaudit", label: "记忆审计", icon: ICON.clock, meta: "谁改了记忆可查可撤" },
    { id: "remote", label: "远程直连", icon: ICON.site, meta: "待配对" },
  ];
  return { botEditRow, reactionsQ, setReaction, msgActions, panelNav };
}
