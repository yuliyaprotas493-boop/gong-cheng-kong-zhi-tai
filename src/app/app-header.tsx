// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { ageText, Avatar, clockText, Icon, ICON, isChief, kindLabel, tasksUnwiredOf } from "./index";
import { returnFocusFromCollapse } from "./externals";

export function AppMainHeader({ s: __bag }: { s: any }) {
  return (
    <>
<header className={`wx-page-header relative z-20 shrink-0 bg-[var(--bg)] ${__bag.view.kind === "room" ? "hidden" : ""}`}>
          {/* Reference top bar: circular floating button left (menu on
              main pages, back on sub pages), centred title, circular
              action right. Desktop keeps title left + text actions. */}
          <div className="mx-auto flex w-full max-w-[768px] items-center justify-between gap-2.5 px-4 pb-1 pt-2 md:justify-start md:px-5 md:py-2.5">
            {["chat", "decision", "tasks", "agents", "more"].includes(__bag.view.kind) ? (
              <button
                ref={__bag.menuBtnRef}
                type="button"
                aria-label="打开菜单"
                aria-expanded={__bag.menuOpen}
                onClick={() => __bag.setMenuOpen(true)}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.menu} size={22} />
              </button>
            ) : (
              <button
                type="button"
                aria-label="返回上一页"
                onClick={() => {
                  if (__bag.view.kind === "profile") __bag.openView(__bag.profileOrigin.current, true);
                  else if (__bag.view.kind === "task") __bag.returnFromTask();
                  else {
                    const origin = __bag.detailOrigins.current.get(__bag.view.kind === "panel" ? `panel:${__bag.view.panel}` : __bag.view.kind);
                    __bag.openView(origin ?? (__bag.view.kind === "task" ? {kind:"tasks"} : __bag.view.kind === "bot" ? {kind:"chat"} : {kind:"more"}), true);
                  }
                }}
                className={`float-btn ${__bag.view.kind === "more-group" || (__bag.view.kind === "panel" && __bag.detailOrigins.current.get(`panel:${__bag.view.panel}`)?.kind === "more-group") ? "" : "md:hidden"}`}
              >
                <Icon d={ICON.back} size={20} />
              </button>
            )}
            <div className="wx-page-title min-w-0 flex-1 text-center md:text-left">
              <h1
className="flex items-center justify-center gap-2 truncate text-base font-bold leading-6 tracking-tight text-[var(--text)] md:justify-start"
              >
                {__bag.view.kind === "bot" && __bag.currentBot && (
                  <Avatar
                    name={__bag.currentBot.name}
                    running={__bag.currentBot.running}
                    chief={isChief(__bag.currentBot.name, __bag.currentBot.fn)}
                    size={32}
                  />
                )}
                <span className="one-line min-w-0">{__bag.headerTitle}</span>
              </h1>
              {__bag.headerSub && (
                <p
                  className="one-line hidden text-[12px] leading-4 text-[var(--chat-meta)] md:block md:text-xs"
                >
                  {__bag.headerSub}
                </p>
              )}
            </div>
            {/* phone right action, per page */}
            {__bag.view.kind === "chat" || __bag.view.kind === "tasks" ? (
              <button
                type="button"
                aria-label="新建：跟总指挥派活"
                onClick={() => __bag.composeToChief("派个活：")}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.plus} size={22} />
              </button>
            ) : __bag.view.kind === "more" ? (
              <button
                type="button"
                aria-label="打开设置"
                onClick={() => __bag.openView({ kind: "settings" })}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.gear} size={22} />
              </button>
            ) : __bag.view.kind === "sites" ? (
              <button
                type="button"
                aria-label="新建站点：跟总指挥说"
                onClick={() => __bag.composeToChief("建个新站点：")}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.plus} size={22} />
              </button>
            ) : __bag.view.kind === "settings" ? (
              <button
                type="button"
                aria-label="数据从哪来"
                onClick={() => {
                  __bag.setNotice(
                    `${__bag.source === "workspace" ? "数据来自这台机器" : "未连接实时数据，看到的是上次留下的"}${__bag.heartbeatAge !== null ? `，最后更新 ${ageText(__bag.heartbeatAge)}` : ""}。`,
                  );
                  __bag.setNoticeAction(null);
                }}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.info} size={22} />
              </button>
            ) : (
              <button
                type="button"
                aria-label="刷新看看最新情况"
                onClick={__bag.refreshNow}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.refresh} size={20} />
              </button>
            )}
            <span className={`hidden shrink-0 items-center gap-3 text-xs tabular-nums text-[var(--dim)] ${__bag.chatSurface ? "" : "md:flex"}`}>
              <span>
                <span className="text-base font-semibold text-[var(--text)]">{__bag.runningBots}</span> 人在干活
              </span>
              <span>
                任务{" "}
                <span className="text-base font-semibold text-[var(--text)]">
                  {__bag.snap && tasksUnwiredOf(__bag.snap) ? "未接通" : `${__bag.doneTasks}/${__bag.snap?.tasks.length ?? 0}`}
                </span>
              </span>
            </span>
            <button
              type="button"
              aria-label={__bag.editMode ? "改完了" : "改这个页面"}
              aria-pressed={__bag.editMode}
              onClick={(e) => {
                if (__bag.editMode)
                  returnFocusFromCollapse(e.currentTarget, { editExit: true });
                __bag.setEditMode((v) => !v);
                __bag.setMobileOpen(false);
              }}
              className={`hidden min-h-[44px] w-auto shrink-0 items-center gap-1 rounded-full px-3.5 text-sm font-medium md:flex ${
                __bag.editMode
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "text-[var(--dim)] hover:bg-[var(--surface-alt)]"
              }`}
            >
              <Icon d={__bag.editMode ? ICON.check : ICON.pencil} size={16} />
              <span>{__bag.editMode ? "改完了" : "改页面"}</span>
            </button>
            <button
              type="button"
              aria-label="刷新看看最新情况"
              onClick={__bag.refreshNow}
              className="hidden min-h-[44px] w-auto shrink-0 items-center gap-1 rounded-full px-3.5 text-sm font-medium text-[var(--dim)] hover:bg-[var(--surface-alt)] md:flex"
            >
              <Icon d={ICON.refresh} size={16} />
              <span>刷新</span>
            </button>
          </div>
          {__bag.view.kind === "group" && __bag.groupMeta.kinds.length > 0 && (
            <div className="record-filter mx-auto w-full max-w-[768px] px-3 sm:px-4" role="group" aria-label="记录分类">
              <button
                type="button"
                aria-pressed={__bag.kindFilter === ""}
                onClick={() => __bag.setKindFilter("")}
                className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                  __bag.kindFilter === ""
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                全部<span className="n">{__bag.groupMeta.total}</span>
              </button>
              {__bag.groupMeta.kinds.map((k) => (
                <button
                  key={k.name}
                  type="button"
                  aria-pressed={__bag.kindFilter === k.name}
                  onClick={() => __bag.setKindFilter(__bag.kindFilter === k.name ? "" : k.name)}
                  className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                    __bag.kindFilter === k.name
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--dim)]"
                  }`}
                >
                  {kindLabel(k.name)}<span className="n">{k.count}</span>
                </button>
              ))}
            </div>
          )}
        </header>
    </>
  );
}

export function AppMainBanners({ s: __bag }: { s: any }) {
  return (
    <>
{__bag.snap?.dataStatus?.demo && (
          <div
            role="status"
            data-testid="demo-banner"
            className="shrink-0 border-b border-[var(--border)] bg-[var(--accent-soft)] px-4 py-2 text-center text-[13px] font-semibold leading-5 text-[var(--accent)]"
          >
            含演示数据，不是现况 · 仅用于本地预览，勿当真通账本
          </div>
        )}
        {/* App 层 stale 徽标（邮箱意见P5）：三省快照过期时全局明标，
            不必进面板才看得见；面板内已有横幅故该页不重复，demo
            横幅已明标不是现况故 demo 时不叠加，底栏五项不变。 */}
        {__bag.sansheng?.stale && !__bag.sansheng.readError && !__bag.snap?.dataStatus?.demo
          && !(__bag.view.kind === "panel" && __bag.view.panel === "sansheng") && (
          <div role="status" data-testid="sansheng-stale-badge"
            className="shrink-0 border-b border-[var(--border)] bg-[var(--accent-soft)] px-4 py-2 text-center text-[13px] font-medium leading-5 tabular-nums text-[var(--amber)]">
            三省六部数据已过期{__bag.sansheng.staleReason ? `：${__bag.sansheng.staleReason}` : ""}，下面不是现况
          </div>
        )}
        {__bag.dataStale && (
          <div
            role={__bag.pull.phase === "failed" ? "alert" : "status"}
            className="shrink-0 border-b border-[var(--border)] bg-[var(--accent-soft)] px-4 py-2 text-center text-[13px] font-medium leading-5 tabular-nums text-[var(--amber)]"
          >
            数据已过期
            {__bag.dataMs !== null
              ? ` · 最后更新 ${clockText(new Date(__bag.dataMs).toISOString())}（${ageText(__bag.dataAge ?? 0)}）`
              : " · 更新时间未知"}
            {__bag.pull.phase === "dispatching"
              ? ` · 正在派拉取（已等 ${Math.max(0, Math.floor((__bag.now - __bag.pull.startedAt) / 1000))} 秒，上限 15 秒）`
              : __bag.pull.phase === "waiting"
                ? ` · 已派拉取，等送达（送达通常要几分钟，已等 ${Math.max(0, Math.floor((__bag.now - __bag.pull.startedAt) / 1000))} 秒，60 秒还没送达会明标）`
                : __bag.pull.phase === "failed"
                  ? ` · 拉取失败：${__bag.pull.reason}`
                  : " · 还没派拉取"}
            <button
              type="button"
              aria-label="重试拉取最新数据"
              disabled={__bag.pull.phase === "dispatching" || __bag.pull.phase === "waiting"}
              onClick={() => {
                __bag.lastAutoRefreshRef.current = Date.now();
                __bag.autoRefreshMutate();
              }}
              className="ml-2 min-h-[44px] px-2 font-semibold text-[var(--accent)] underline disabled:opacity-40"
            >
              重试拉取
            </button>
          </div>
        )}
    </>
  );
}
