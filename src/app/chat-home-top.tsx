// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { ageText, Avatar, cleanRecordText, Icon, ICON, plainTaskTitle, STATUS_LABEL, tasksUnwiredOf } from "./index";
import { AdvisorySummaryBanner, AlarmSummaryBanner, GoalAutorunBanner, HeartbeatSummaryBanner, OverviewHome, returnFocusFromCollapse, returnFocusIfInside, SupervisorLivenessBanner } from "./externals";

export function ChatHomeTop({ s: __bag }: { s: any }) {
  return (
    <>
<GoalAutorunBanner />
      <AlarmSummaryBanner />
      <AdvisorySummaryBanner />
      <SupervisorLivenessBanner />
      <HeartbeatSummaryBanner />
      <OverviewHome
        running={__bag.running.length}
        runningPeople={__bag.runningPeople}
        tasksNote={__bag.snap.dataStatus?.tasksNote ?? ""}
        waiting={__bag.waiting}
        done={__bag.done}
        total={__bag.snap.tasks.length}
        updatedLabel={`全局工作状态${__bag.heartbeatAge !== null ? ` · ${ageText(__bag.heartbeatAge)}更新` : ""}${__bag.snap.dataStatus?.diag && (__bag.source !== "workspace" || (__bag.snap.dataStatus.ageSec ?? 0) > 120 || __bag.snap.dataStatus.diag.includes("过期")) ? ` · ${__bag.snap.dataStatus.diag}` : ""}`}
        projects={__bag.overviewProjects}
        needCount={__bag.waiting}
        needTitle={__bag.firstGate ? plainTaskTitle(__bag.firstGate) : __bag.waiting > 0 ? "有事等你拍板" : ""}
        needNote={
          __bag.firstGate
            ? cleanRecordText(__bag.firstGate.statusNote || "点开看起因、选项和点了会怎样，统筹也能替你定。")
            : __bag.waiting > 0
              ? "点开看每件事的起因和选项，不用你管的不露给你。"
              : ""
        }
        onNeed={__bag.onGoDecision}
        chiefName={__bag.displayName(__bag.chiefName)}
        onAsk={__bag.onQuickAsk}
        liveRunning={__bag.running.length > 0 || __bag.runningPeople > 0}
        parallel={__bag.running.slice(0, 3).map((t) => {
          const proj = __bag.overviewProjects.find((x) => x.name === __bag.lineNameOf(t.line || ""));
          const all = __bag.projectMap.get(t.line || "");
          const pct = all && all.total > 0 ? Math.round((all.done / all.total) * 100) : (proj?.pct ?? 0);
          return {
            title: plainTaskTitle(t),
            owner: t.owner ? __bag.displayName(t.owner) : "还没派人",
            note: STATUS_LABEL[t.status],
            pct,
            barLabel: all ? `所属项目已做完 ${all.done}/${all.total} 件` : "按件数算",
            onOpen: () => __bag.onOpenTask(t),
          };
        })}
        reviewCount={__bag.verify.length}
        deliveredCount={__bag.done}
        onLive={__bag.onGoAgents}
      />
      {/* Phone: no overview/dispatch block on top — the chat list owns the
          first screen (派活 is the composer below, 待我定/快捷 are in the
          bottom bar / 更多）. Desktop keeps the summary + actions. */}
      <div className="grp hidden items-start gap-2.5 px-4 py-3 md:flex">
        <Avatar name={__bag.chiefName} chief size={38} />
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-[16px] font-semibold text-[var(--text)]">
              {__bag.displayName(__bag.chiefName)} · 总指挥
            </span>
            <span className="text-xs tabular-nums text-[var(--faint)]">
              {__bag.source === "workspace" ? "最新情况" : "存下来的情况"}
              {__bag.heartbeatAge !== null ? ` · ${ageText(__bag.heartbeatAge)}更新` : ""}
            </span>
          </p>
          <p className="mt-1 flex items-center gap-2.5 text-[14px] leading-5 text-[var(--text)]">
            <span className="shrink-0 tabular-nums">
              {tasksUnwiredOf(__bag.snap) ? "任务未接通（空着不等于没活）" : `做完 ${__bag.done}/${__bag.snap.tasks.length} 件`}
            </span>
            <span
              className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
              role="img"
              aria-label={tasksUnwiredOf(__bag.snap) ? "任务未接通，完成数读不到" : `做完 ${__bag.done} 件，一共 ${__bag.snap.tasks.length} 件`}
            >
              <span
                className="bar-fill block h-full rounded-full bg-[var(--accent)]"
                style={{ width: `${__bag.donePct}%` }}
              />
            </span>
            <span className="shrink-0 text-sm tabular-nums text-[var(--dim)]">
              {tasksUnwiredOf(__bag.snap) ? "—" : `${__bag.donePct}%`}
            </span>
          </p>
          <p className="one-line mt-0.5 text-[14px] leading-5 text-[var(--dim)]">
            {__bag.summaryLine}
            {__bag.snap.orca.connected ? "" : ""}
          </p>
        </div>
      </div>

      {/* 她的操作区：首屏三块大按钮，派活 / 审批 / 快捷。 */}
      <nav aria-label="你的操作区" className="hidden grid-cols-3 gap-2 md:grid">
        <button
          type="button"
          aria-label={`派活：跟${__bag.displayName(__bag.chiefName)}说要做的事`}
          onClick={() => __bag.onCompose("派个活：")}
          className="flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] bg-[var(--accent)] px-2 py-3 text-center text-[var(--on-accent)]"
        >
          <Icon d={ICON.branch} size={24} />
          <span className="text-[17px] font-bold leading-6">派活</span>
          <span className="one-line max-w-full text-[12px] leading-4 opacity-80">
            跟{__bag.displayName(__bag.chiefName)}说一句
          </span>
        </button>
        <button
          type="button"
          aria-label={
            __bag.waiting > 0
              ? `待我定：${__bag.waiting} 件事等你拍板`
              : "待我定：现在没有等你拍板的事"
          }
          onClick={__bag.onGoDecision}
          className={`flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] px-2 py-3 text-center ${
            __bag.gates.length > 0
              ? "bg-[var(--surface)] font-semibold text-[var(--text)] shadow-[inset_0_0_0_2px_var(--accent)]"
              : "bg-[var(--surface)] text-[var(--text)]"
          }`}
        >
          <span className="relative">
            <Icon d={ICON.gate} size={24} />
            {__bag.waiting > 0 && (
              <span className="absolute -right-3 -top-1.5 rounded-full bg-[var(--accent)] px-1.5 py-px text-[11px] font-semibold tabular-nums leading-4 text-[var(--on-accent)]">
                {__bag.waiting}
              </span>
            )}
          </span>
          <span className="text-[17px] font-bold leading-6">待我定</span>
          <span className="one-line max-w-full text-[12px] leading-4 text-[var(--dim)]">
            {__bag.waiting > 0 ? `${__bag.waiting} 件等你拍板` : "没有等你的事"}
          </span>
        </button>
        <button
          type="button"
          ref={__bag.quickBtnRef}
          aria-label={__bag.quickOpen ? "收起快捷功能" : "快捷功能：刷新、查预算、问情况、看制度"}
          aria-expanded={__bag.quickOpen}
          onClick={(e) => {
            if (__bag.quickOpen) returnFocusFromCollapse(e.currentTarget);
            __bag.setQuickOpen((v) => !v);
          }}
          className={`flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] px-2 py-3 text-center ${
            __bag.quickOpen
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface)] text-[var(--text)]"
          }`}
        >
          <Icon d={ICON.dots} size={24} />
          <span className="text-[17px] font-bold leading-6">快捷</span>
          <span
            className={`one-line max-w-full text-[12px] leading-4 ${
              __bag.quickOpen ? "opacity-80" : "text-[var(--dim)]"
            }`}
          >
            刷新 · 预算 · 制度
          </span>
        </button>
      </nav>
      {__bag.quickOpen && (
        <div data-collapse-panel className="obs-panel hidden grid-cols-4 gap-1.5 rounded-[20px] bg-[var(--surface)] p-2 md:grid">
          {(
            [
              { label: "刷新", icon: ICON.refresh, run: __bag.onRefresh },
              {
                label: "奖惩榜",
                icon: ICON.rank,
                run: () => __bag.onGoPanel("honors"),
              },
              {
                label: "查预算",
                icon: ICON.wallet,
                run: () => __bag.onGoPanel("budget"),
              },
              {
                label: "愿景导图",
                icon: ICON.vision,
                run: () => __bag.onGoPanel("vision"),
              },
              {
                label: "平台",
                icon: ICON.platform,
                run: () => __bag.onGoPanel("platforms"),
              },
              {
                label: "什么情况",
                icon: ICON.chat,
                run: () => __bag.onQuickAsk("现在什么情况？"),
              },
              {
                label: "谁卡住了",
                icon: ICON.search,
                run: () => __bag.onQuickAsk("谁卡住了？"),
              },
              {
                label: "下一步",
                icon: ICON.branch,
                run: () => __bag.onQuickAsk("下一步做什么？"),
              },
              {
                label: "看制度",
                icon: ICON.list,
                run: () => __bag.jumpTo("hook-institution"),
              },
            ] as const
          ).map((item) => (
            <button
              key={item.label}
              type="button"
              aria-label={item.label}
              onClick={(e) => {
                returnFocusIfInside(__bag.quickBtnRef.current, e.currentTarget.closest("[data-collapse-panel]") as HTMLElement | null);
                __bag.setQuickOpen(false);
                item.run();
              }}
              className="flex min-h-[60px] min-w-0 flex-col items-center justify-center gap-1 rounded-2xl bg-[var(--surface-alt)] px-1 py-2 text-[13px] font-medium text-[var(--text)]"
            >
              <Icon d={item.icon} size={19} />
              <span className="one-line max-w-full">{item.label}</span>
            </button>
          ))}
        </div>
      )}
    </>
  );
}
