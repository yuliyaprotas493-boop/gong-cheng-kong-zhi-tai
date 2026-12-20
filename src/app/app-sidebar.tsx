// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { ageText, DEFAULT_PREFS, Icon, ICON } from "./index";
import { returnFocusFromCollapse } from "./externals";

export function AppSidebarTop({ s: __bag }: { s: any }) {
  return (
    <>
<div className="shrink-0 px-4 pb-2 pt-2 md:pt-4">
          <div className="mt-2 flex max-w-full flex-wrap items-center gap-2 px-1">
            <h2 className="hidden min-w-0 flex-1 truncate text-[22px] font-bold tracking-tight md:block">{__bag.consoleTitle}</h2>
            <button
              type="button"
              aria-pressed={__bag.editMode}
              aria-label={__bag.editMode ? "改完了" : "改这个页面"}
              onClick={(e) => {
                if (__bag.editMode)
                  returnFocusFromCollapse(e.currentTarget, { editExit: true });
                __bag.setEditMode((v) => !v);
                __bag.setConfirmReset(false);
              }}
              className={`flex min-h-[44px] shrink-0 items-center gap-1 rounded-full px-3 py-1.5 text-xs font-medium ${
                __bag.editMode
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--hover)] text-[var(--dim)]"
              }`}
            >
              <Icon d={__bag.editMode ? ICON.check : ICON.pencil} size={13} />
              {__bag.editMode ? "完成" : "编辑"}
            </button>
          </div>
          {__bag.editMode && (
            <div data-edit-only className="obs-panel thin-scroll mt-3 max-h-[52dvh] overflow-y-auto rounded-[24px] bg-[var(--surface)] px-5 py-4">
              <p className="flex items-center gap-2 text-xs font-semibold text-[var(--text)]">
                编辑中
                <span role="status" className="font-normal text-[var(--dim)]">
                  {__bag.saveState === "saving"
                    ? "保存中…"
                    : __bag.saveState === "saved"
                      ? "已自动保存"
                      : __bag.saveState === "error"
                        ? "保存失败，改动还在页面上，再改一下重试"
                        : "改动自动保存"}
                </span>
              </p>
              <label className="mt-2 block text-xs text-[var(--dim)]">
                标题
                <input
                  type="text"
                  aria-label="控制台标题"
                  placeholder="工程控制台"
                  value={__bag.prefs.title}
                  maxLength={40}
                  onChange={(e) => __bag.updatePrefs({ ...__bag.prefs, title: e.target.value })}
                  className="mt-1 w-full rounded-lg bg-[var(--surface-alt)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
                />
              </label>
              <div className="mt-2.5 flex max-w-full flex-wrap items-center gap-x-4 gap-y-2">
                <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs text-[var(--dim)]">
                  密度
                  {(
                    [
                      ["compact", "紧凑"],
                      ["cozy", "宽松"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={__bag.prefs.density === id}
                      aria-label={`密度${label}`}
                      onClick={() => __bag.updatePrefs({ ...__bag.prefs, density: id })}
                      className={`flex min-h-[44px] min-w-[64px] shrink-0 items-center justify-center whitespace-nowrap rounded-full px-3 py-1.5 text-xs font-medium ${
                        __bag.prefs.density === id
                          ? "bg-[var(--accent)] text-[var(--on-accent)]"
                          : "bg-[var(--surface-alt)] text-[var(--dim)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </span>
                <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs text-[var(--dim)]">
                  字号
                  {(
                    [
                      ["s", "小"],
                      ["m", "中"],
                      ["l", "大"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={__bag.prefs.fontScale === id}
                      aria-label={`字号${label}`}
                      onClick={() => __bag.updatePrefs({ ...__bag.prefs, fontScale: id })}
                      className={`flex min-h-[44px] min-w-[64px] shrink-0 items-center justify-center whitespace-nowrap rounded-full px-3 py-1.5 text-xs font-medium ${
                        __bag.prefs.fontScale === id
                          ? "bg-[var(--accent)] text-[var(--on-accent)]"
                          : "bg-[var(--surface-alt)] text-[var(--dim)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </span>
                {__bag.confirmReset ? (
                  <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs">
                    <span className="text-[var(--dim)]">恢复默认？改名/备注/置顶/隐藏/排序全清。</span>
                    <button
                      type="button"
                      onClick={() => {
                        __bag.updatePrefs(DEFAULT_PREFS);
                        __bag.setConfirmReset(false);
                      }}
                      className="inline-flex min-h-[44px] items-center rounded-full bg-[var(--red)] px-2.5 py-1 font-medium text-white"
                    >
                      确认恢复
                    </button>
                    <button
                      type="button"
                      onClick={() => __bag.setConfirmReset(false)}
                      className="inline-flex min-h-[44px] items-center rounded-full bg-[var(--hover)] px-2.5 py-1 font-medium text-[var(--dim)]"
                    >
                      取消
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => __bag.setConfirmReset(true)}
                    className="ml-auto inline-flex min-h-[44px] shrink-0 items-center whitespace-nowrap rounded-full bg-[var(--hover)] px-2.5 py-1 text-xs font-medium text-[var(--dim)]"
                  >
                    恢复默认
                  </button>
                )}
              </div>
              <p className="mt-2 text-xs leading-5 text-[var(--dim)]">
                下面每个人可改显示名、加备注、置顶、隐藏，上下移或拖动排序。隐藏的人
                退出编辑后不显示{__bag.hiddenCount > 0 ? `（现在隐藏 ${__bag.hiddenCount} 个）` : ""}。
              </p>
            </div>
          )}
          <div className="relative mt-2">
            <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]">
              <Icon d={ICON.search} size={16} />
            </span>
            <input
              ref={__bag.searchRef}
              type="search"
              aria-label="找人"
              placeholder="找人"
              value={__bag.sideSearch}
              onChange={(e) => __bag.setSideSearch(e.target.value)}
              className="w-full rounded-[20px] bg-[var(--surface)] py-2 pl-9 pr-3 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)] md:text-sm"
            />
          </div>
          <div className="mt-2 flex max-w-full flex-wrap items-center gap-2 px-1 text-xs text-[var(--dim)]">
            <span className="tabular-nums">
              <span className="text-base font-semibold text-[var(--text)]">{__bag.formalSeats}</span> 正式席
              {" · "}
              <span className="text-base font-semibold text-[var(--text)]">{__bag.runningXiaodi}</span> 小弟在跑
            </span>
            <button
              type="button"
              aria-pressed={__bag.onlyRunning}
              onClick={() => __bag.setOnlyRunning((v) => !v)}
              className={`ml-auto inline-flex min-h-[44px] shrink-0 items-center whitespace-nowrap rounded-full px-2.5 py-1 font-medium ${
                __bag.onlyRunning
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--hover)] text-[var(--dim)]"
              }`}
            >
              只看正在干活的
            </button>
          </div>
        </div>
    </>
  );
}

export function AppSidebarBottom({ s: __bag }: { s: any }) {
  return (
    <>
<div className="hidden shrink-0 border-t border-[var(--border)] px-2 py-2 md:block">
          <div className="grid grid-cols-5 gap-1">
            {__bag.panelNav.map((p) => {
              const selected = __bag.view.kind === "panel" && __bag.view.panel === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  aria-label={`查看${p.label}`}
                  aria-current={selected || undefined}
                  onClick={() => __bag.openView({ kind: "panel", panel: p.id })}
                  className={`flex flex-col items-center gap-0.5 rounded-xl px-1 py-1.5 text-xs font-medium ${
                    selected
                      ? "bg-[var(--hover)] text-[var(--text)]"
                      : "text-[var(--dim)] hover:bg-[var(--hover)]"
                  }`}
                >
                  <Icon d={p.icon} size={16} />
                  <span className="one-line max-w-full">{p.label}</span>
                </button>
              );
            })}
          </div>
          <div className="mt-1.5 flex items-center gap-2 px-1.5 text-xs text-[var(--dim)]">
            <span
              aria-hidden="true"
              className={`h-2 w-2 shrink-0 rounded-full ${__bag.fresh ? "live-dot bg-[var(--green)]" : "bg-[var(--faint)]"}`}
            />
            <span className="min-w-0 flex-1 truncate">
              {__bag.source === "workspace" ? "实时数据" : "未连接 · 上次留下的"}
              {__bag.heartbeatAge !== null ? ` · 最后更新 ${ageText(__bag.heartbeatAge)}` : ""}
            </span>
            <button
              type="button"
              aria-pressed={__bag.auto}
              aria-label={__bag.auto ? "暂停自动更新" : "恢复自动更新"}
              onClick={() => __bag.setAuto((v) => !v)}
              className="inline-flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--hover)] px-2.5 py-1 font-medium"
            >
              自动{__bag.auto ? "开" : "关"}
            </button>
            <button
              type="button"
              aria-label="刷新看看最新情况"
              disabled={__bag.refresh.isPending}
              onClick={() => {
                __bag.live.refetch();
                __bag.routesQ.refetch();
                __bag.refresh.mutate();
              }}
              className="inline-flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--accent)] px-3 py-1 font-medium text-[var(--on-accent)] disabled:opacity-50"
            >
              {__bag.refresh.isPending ? "派发中…" : "刷新"}
            </button>
          </div>
        </div>
    </>
  );
}
