// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { cleanRecordText, DecisionsContext, MsgActionsContext, PrefsContext } from "./index";
import { OneScreen } from "./externals";
import { AppSidebarTop, AppSidebarBottom } from "./app-sidebar";
import { GoalEntrance } from "./goalEntry";
import { StageEMount } from "./stageEEntry";
import { AppSidebarList } from "./app-sidebar-list";
import { AppMainHeader, AppMainBanners } from "./app-header";
import { AppView_chat, AppView_agents, AppView_tasks, AppView_task, AppView_orchestration, AppView_decision, AppView_group, AppView_fleet, AppView_room, AppView_bot, AppView_profile } from "./app-views-1";
import { AppView_more, AppView_more_group, AppView_settings, AppView_sites } from "./app-views-2";
import { AppView_panel, AppView_panel_fallback } from "./app-views-3";
import { AppComposerBar } from "./app-composer";
import { AppNoticeMenu, AppBottomNav } from "./app-tail";
import { hasScrollableHorizontalAncestor } from "./mobile-swipe.mjs";

export function AppShell({ s: __bag }: { s: any }) {
  return (
    <PrefsContext.Provider value={__bag.prefsCtx}>
    <DecisionsContext.Provider value={__bag.decisionsCtx}>
    <MsgActionsContext.Provider value={__bag.msgActions}>
    <OneScreen
      maxWidth="100%"
      className="relative overflow-hidden bg-[var(--bg)] text-[var(--text)]"
    >
      <OneScreen.Fill className="overflow-hidden">
        {/* Font size scales text only (theme.css html[data-fontscale]):
            no transform/zoom on the page, so icons and layout keep
            their real shapes and reflow instead of distorting. */}
        <div className="flex h-full w-full max-w-none">
      {/* ---------- sidebar: the bot roster ---------- */}
      <aside
        aria-label="bot 列表"
        className={`${__bag.mobileOpen ? "hidden" : "flex"} min-h-0 min-w-0 w-full shrink-0 flex-col bg-[var(--sidebar)] md:flex md:w-[300px]`}
      >
        <AppSidebarTop s={__bag} />

        <AppSidebarList s={__bag} />

        <AppSidebarBottom s={__bag} />
      </aside>

      {/* ---------- main: conversation ---------- */}
      <main
        data-view={__bag.view.kind} data-panel={__bag.view.kind === "panel" ? __bag.view.panel : undefined} className={`wx-main ${__bag.mobileOpen ? "flex" : "hidden"} relative min-h-0 min-w-0 flex-1 flex-col md:flex ${__bag.chatSurface ? "bg-[var(--chat-bg)]" : "bg-[var(--bg)]"}`}
      >
        <AppMainHeader s={__bag} />
        <AppMainBanners s={__bag} />

        <div
          ref={__bag.scrollRef}
          onScroll={__bag.onMainScroll}
          onTouchStart={(e) => {
            const t = e.touches[0];
            const target=e.target as HTMLElement;
            const innerScroll=target.closest(".thin-scroll");
            if(e.touches.length!==1||target.closest("input,textarea,button,a,[role=dialog],.wx-picker,.compact-room-tabs,svg")||(innerScroll&&innerScroll!==e.currentTarget)){__bag.touchRef.current=null;return;}
            if(hasScrollableHorizontalAncestor(target,e.currentTarget,(element)=>window.getComputedStyle(element))){__bag.touchRef.current=null;return;}
            __bag.touchRef.current = { x: t.clientX, y: t.clientY };
          }}
          onTouchCancel={()=>{__bag.touchRef.current=null;}}
          onTouchEnd={(e) => {
            const start = __bag.touchRef.current;
            __bag.touchRef.current = null;
            if (!start || window.innerWidth >= 768) return;
            const t = e.changedTouches[0];
            const dx = t.clientX - start.x;
            const dy = t.clientY - start.y;
            if (Math.abs(dx) < 90 || Math.abs(dy) > 60) return;
            const order = ["chat", "decision", "tasks", "agents", "more"] as const;
            const i = order.indexOf(__bag.view.kind as (typeof order)[number]);
            if (i < 0) return;
            const next = order[i + (dx < 0 ? 1 : -1)];
            if (next) __bag.openView({ kind: next });
          }}
          className="thin-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain"
        >
          <div
            className={`mx-auto w-full max-w-[768px] px-4 pt-1 sm:px-4 md:pt-4 ${
              __bag.view.kind === "room" ? "pb-4" : "pb-8"
            } `}
          >
            <GoalEntrance kind={__bag.view.kind} snapshot={__bag.sansheng}/>
            <StageEMount kind={__bag.view.kind} />
            {!__bag.snap ? (
              <p className="py-16 text-center text-sm text-[var(--dim)]">
                {__bag.live.isPending ? "读取中…" : "工作区快照暂不可用。目标入口可单独连接工作主机。"}
              </p>
            ) : __bag.view.kind === "chat" ? <AppView_chat s={__bag} /> : __bag.view.kind === "agents" ? <AppView_agents s={__bag} /> : __bag.view.kind === "tasks" ? <AppView_tasks s={__bag} /> : __bag.view.kind === "task" ? <AppView_task s={__bag} /> : __bag.view.kind === "orchestration" ? <AppView_orchestration s={__bag} /> : __bag.view.kind === "decision" ? <AppView_decision s={__bag} /> : __bag.view.kind === "group" ? <AppView_group s={__bag} /> : __bag.view.kind === "fleet" ? <AppView_fleet s={__bag} /> : __bag.view.kind === "room" ? <AppView_room s={__bag} /> : __bag.view.kind === "bot" ? <AppView_bot s={__bag} /> : __bag.view.kind === "profile" ? <AppView_profile s={__bag} /> : __bag.view.kind === "more" ? <AppView_more s={__bag} /> : __bag.view.kind === "more-group" ? <AppView_more_group s={__bag} /> : __bag.view.kind === "settings" ? <AppView_settings s={__bag} /> : __bag.view.kind === "sites" ? <AppView_sites s={__bag} /> : __bag.view.kind === "panel" ? <AppView_panel s={__bag} /> : <AppView_panel_fallback s={__bag} />}
            {__bag.routesQ.data?.modelNote && __bag.view.kind === "bot" && !__bag.chiefChat && (
              <p className="mt-8 text-xs leading-5 text-[var(--faint)]">{cleanRecordText(__bag.routesQ.data.modelNote)}</p>
            )}
          </div>
        </div>

        <AppComposerBar s={__bag} />
              </main>
        </div>
      </OneScreen.Fill>

      <AppNoticeMenu s={__bag} />

      {/* ---------- phone: fixed bottom navigation, exactly 5 ---------- */}
      <AppBottomNav s={__bag} />
    </OneScreen>
    </MsgActionsContext.Provider>
    </DecisionsContext.Provider>
    </PrefsContext.Provider>
  );
}
