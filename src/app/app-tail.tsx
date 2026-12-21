// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { Avatar, Icon, ICON, listTimeLabel, parseTime, TabIcon } from "./index";

export function AppNoticeMenu({ s: __bag }: { s: any }) {
  return (
    <>
{__bag.notice && (
        <div className="shrink-0 border-t border-[var(--border)] bg-[var(--bg)] px-4">
          <div className="flex items-center gap-2 py-1.5">
            <p role="status" className="obs-item min-w-0 flex-1 text-sm leading-6 text-[var(--dim)]">
              {__bag.notice}
            </p>
            {__bag.noticeAction && (
              <button
                type="button"
                onClick={() => {
                  __bag.noticeAction.run();
                  __bag.setNotice("");
                  __bag.setNoticeAction(null);
                }}
                className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                {__bag.noticeAction.label}
              </button>
            )}
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => {
                __bag.setNotice("");
                __bag.setNoticeAction(null);
              }}
              className="grid h-12 w-12 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)] md:h-7 md:w-7"
            >
              <Icon d={ICON.x} size={13} />
            </button>
          </div>
        </div>
      )}

      {/* ---------- side big-type menu （照截图） ---------- */}
      {__bag.menuOpen && (
        <div
          ref={__bag.menuRef}
          className="mist-strong absolute inset-0 z-40 flex flex-col md:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="菜单"
          tabIndex={-1}
        >
          <div className="thin-scroll min-h-0 flex-1 overflow-y-auto px-7 pb-4 pt-14">
            <nav aria-label="大菜单" className="space-y-1">
              {(
                [
                  { label: "总览", icon: ICON.chat, run: () => __bag.openView({ kind: "chat" }) },
                  { label: "站点", icon: ICON.site, run: () => __bag.openView({ kind: "sites" }) },
                  { label: "任务", icon: ICON.tasks, run: () => __bag.openView({ kind: "tasks" }) },
                  {
                    label: "沟通",
                    icon: ICON.gate,
                    badge: __bag.decisionGates,
                    run: () => __bag.openView({ kind: "decision" }),
                  },
                  { label: "动态", icon: ICON.users, run: () => __bag.openView({ kind: "agents" }) },
                  { label: "更多", icon: ICON.gridDots, run: () => __bag.openView({ kind: "more" }) },
                ] as const
              ).map((item) => (
                <button
                  key={item.label}
                  type="button"
                  aria-label={item.label}
                  onClick={() => {
                    __bag.closeMenu();
                    item.run();
                  }}
                  className="flex min-h-[60px] w-full items-center gap-5 py-2 text-left text-[28px] font-semibold leading-9 text-[var(--text)]"
                >
                  <Icon d={item.icon} size={30} />
                  <span className="flex-1">{item.label}</span>
                  {"badge" in item && item.badge > 0 && (
                    <span className="rounded-full bg-[var(--primary)] px-2.5 py-0.5 text-[14px] font-semibold tabular-nums text-white">
                      {item.badge}
                    </span>
                  )}
                </button>
              ))}
            </nav>

            <p className="mt-9 text-[15px] font-medium text-[var(--dim)]">置顶</p>
            <div className="mt-1">
              {__bag.chief && (
                <button
                  type="button"
                  aria-label={`跟${__bag.chiefDisplay}聊天`}
                  onClick={() => {
                    __bag.closeMenu();
                    __bag.openChiefInbox();
                  }}
                  className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                >
                  <Avatar name={__bag.chief.name} running={__bag.chief.running} chief size={30} />
                  <span className="one-line min-w-0 flex-1">
                    {__bag.chiefDisplay}
                    <span className="ml-1.5 text-[13px] text-[var(--faint)]">总指挥</span>
                  </span>
                  {__bag.unreplied > 0 && (
                    <span className="rounded-full bg-[var(--primary)] px-2 py-0.5 text-[12px] font-semibold tabular-nums text-white">
                      {__bag.unreplied}
                    </span>
                  )}
                </button>
              )}
              {__bag.pinnedBots.map((b) => (
                <button
                  key={b.name}
                  type="button"
                  aria-label={`跟${__bag.displayName(b.name)}单聊`}
                  onClick={() => {
                    __bag.closeMenu();
                    __bag.openSingle(b);
                  }}
                  className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                >
                  <Avatar name={b.name} running={b.running} size={30} />
                  <span className="one-line min-w-0 flex-1">{__bag.displayName(b.name)}</span>
                </button>
              ))}
            </div>

            <p className="mt-8 text-[15px] font-medium text-[var(--dim)]">聊天</p>
            <div className="mt-1">
              {(__bag.roomsQ.data?.rooms ?? [])
                .filter((r) => r.lastAt)
                .sort((a, b) => (parseTime(b.lastAt) ?? 0) - (parseTime(a.lastAt) ?? 0))
                .slice(0, 6)
                .map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    aria-label={`打开聊天 ${r.title}`}
                    onClick={() => {
                      __bag.closeMenu();
                      if (r.kind === "single" && __bag.chief && r.id === `single:${__bag.chief.name}`)
                        __bag.openChiefInbox();
                      else
                        __bag.openRoom({
                          id: r.id,
                          kind: r.kind,
                          title: r.title,
                          members: r.members,
                        });
                    }}
                    className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                  >
                    <span className="shrink-0 text-[var(--dim)]">
                      <Icon d={r.kind === "single" ? ICON.chat : ICON.users} size={22} />
                    </span>
                    <span className="one-line min-w-0 flex-1">{r.title}</span>
                    <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
                      {listTimeLabel(r.lastAt)}
                    </span>
                  </button>
                ))}
              {(__bag.roomsQ.data?.rooms ?? []).filter((r) => r.lastAt).length === 0 && (
                <p className="py-2 text-[15px] text-[var(--dim)]">
                  还没有聊过，点下面新建跟总指挥说话。
                </p>
              )}
              <button
                type="button"
                aria-label="查看全部聊天"
                onClick={() => {
                  __bag.closeMenu();
                  __bag.openView({ kind: "chat" });
                }}
                className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--dim)]"
              >
                <span aria-hidden="true" className="grid w-[22px] place-items-center">
                  ▾
                </span>
                查看全部
              </button>
            </div>
          </div>
          <div className="flex shrink-0 items-center justify-between gap-3 px-5 pb-safe pt-2">
            <button
              type="button"
              aria-label="新建：跟总指挥派活"
              onClick={() => {
                __bag.closeMenu();
                __bag.composeToChief("派个活：");
              }}
              className="flex min-h-[56px] items-center gap-2 rounded-full bg-[var(--primary)] px-7 py-3 text-[17px] font-semibold text-white shadow-[0_10px_28px_-8px_rgba(154,75,39,0.45)]"
            >
              <Icon d={ICON.compose} size={20} />
              新建
            </button>
            <div className="flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--surface)] p-1.5 shadow-[0_6px_24px_-8px_rgba(0,0,0,0.18)]">
              <button
                type="button"
                aria-label="历史搜索"
                onClick={() => {
                  __bag.closeMenu();
                  __bag.openView({ kind: "panel", panel: "search" });
                }}
                className="grid h-12 w-12 place-items-center rounded-full text-[var(--text)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.search} size={22} />
              </button>
              <button
                type="button"
                aria-label="打开设置"
                onClick={() => {
                  __bag.closeMenu();
                  __bag.openView({ kind: "settings" });
                }}
                className="grid h-12 w-12 place-items-center rounded-full text-[var(--text)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.gear} size={22} />
              </button>
            </div>
          </div>
          <button
            type="button"
            aria-label="关闭菜单"
            onClick={__bag.closeMenu}
            className="float-btn absolute right-4 top-4"
          >
            <Icon d={ICON.x} size={20} />
          </button>
        </div>
      )}
    </>
  );
}

export function AppBottomNav({ s: __bag }: { s: any }) {
  return (
    <>
<div className={`relative z-30 shrink-0 pb-safe md:hidden ${__bag.fullChat ? "hidden" : ""}`}>
        <nav aria-label="主导航" className="tabbar mist">
          <div className="tabbar-grid">
            {(
              [
                {
                  id: "chat",
                  label: "总览",
                  icon: ICON.tabChat,
                  active: __bag.mobileOpen && (__bag.view.kind === "chat" || __bag.view.kind === "room" || __bag.chiefChat),
                  badge: __bag.unreplied,
                  run: () => __bag.openView({ kind: "chat" }),
                },
                {
                  id: "decision",
                  label: "沟通",
                  icon: ICON.tabGate,
                  active: __bag.mobileOpen && __bag.view.kind === "decision",
                  badge: __bag.decisionGates,
                  run: () => __bag.openView({ kind: "decision" }),
                },
                {
                  id: "tasks",
                  label: "任务",
                  icon: ICON.tabTasks,
                  active: __bag.mobileOpen && (__bag.view.kind === "tasks" || __bag.view.kind === "task"),
                  badge: __bag.openTasks,
                  run: () => __bag.openView({ kind: "tasks" }),
                },
                {
                  id: "agents",
                  label: "动态",
                  icon: ICON.tabAgents,
                  active: __bag.mobileOpen && (__bag.view.kind === "agents" || __bag.view.kind === "bot" || __bag.view.kind === "profile"),
                  badge: 0,
                  run: () => __bag.openView({ kind: "agents" }),
                },
                {
                  id: "more",
                  label: "更多",
                  icon: ICON.tabMore,
                  active:
                    __bag.mobileOpen &&
                    (__bag.view.kind === "more" ||
                      __bag.view.kind === "more-group" ||
                      __bag.view.kind === "settings" ||
                      __bag.view.kind === "sites" ||
                      __bag.view.kind === "panel" ||
                      __bag.view.kind === "group" ||
                      __bag.view.kind === "fleet" ||
                      __bag.view.kind === "orchestration"),
                  badge: __bag.verifying,
                  run: () => __bag.openView({ kind: "more" }),
                },
              ] as const
            ).map((tab, ti, all) => (
              <button
                key={tab.id}
                type="button"
                aria-label={tab.label}
                aria-current={tab.active || undefined}
                onClick={tab.run}
                data-on={tab.active || undefined}
                className="tab-btn"
              >
                {ti === 0 && (
                  <span
                    aria-hidden="true"
                    className="tab-slider"
                    style={{
                      "--ti": all.findIndex((t) => t.active),
                      opacity: all.some((t) => t.active) ? 1 : 0,
                    } as React.CSSProperties}
                  />
                )}
                <span className="tab-inner">
                  <span
                    className="tab-ico"
                  >
                    <TabIcon name={tab.icon} size={24} />
                    {tab.badge > 0 && (
                      <span key={tab.badge} className="tab-badge">
                        {tab.badge}
                      </span>
                    )}
                  </span>
                  <span
                    className="tab-label"
                  >
                    {tab.label}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </nav>
      </div>
    </>
  );
}
