// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { ActivityEvidenceSection, clockText, clusterGroups, clusterRoomRef, fnLabel, Icon, ICON, parseTime, tasksUnwiredOf } from "./index";
import { returnFocusFromCollapse } from "./externals";

export function AppSidebarList({ s: __bag }: { s: any }) {
  return (
    <>
<div ref={__bag.sideScrollRef} className="thin-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-2">
          <a className="block px-4 py-3 font-semibold" href="?">← 返回目标工作台</a>
          <nav aria-label="工作区">
              {(
                [
                  {
                    id: "chat", label: "总览", icon: ICON.chat,
                    sub: "目标与决定", badge: "", active: __bag.view.kind === "chat",
                    run: () => __bag.openView({ kind: "chat" }),
                  },
                  {
                    id: "decision",
                    label: "沟通",
                    icon: ICON.gate,
                    sub: !__bag.snap ? "需要你决定的事项" : __bag.decisionGates ? `${__bag.decisionGates} 件事等你拍板` : "目标待办与团队沟通",
                    badge: __bag.decisionGates > 0 ? String(__bag.decisionGates) : "",
                    active: __bag.view.kind === "decision",
                    run: () => __bag.openView({ kind: "decision" }),
                  },
                  {
                    id: "tasks",
                    label: "任务",
                    icon: ICON.branch,
                    sub: !__bag.snap ? "目标进度与成果" : tasksUnwiredOf(__bag.snap) ? "任务未接通 · 空着不等于没活" : `共 ${__bag.snap.tasks.length} 件 · 做完 ${__bag.doneTasks} 件`,
                    badge: __bag.decisionGates > 0 ? `${__bag.decisionGates} 等你拍板` : "",
                    active: __bag.view.kind === "tasks" || __bag.view.kind === "task",
                    run: () => __bag.openView({ kind: "tasks" }),
                  },
                  {
                    id: "agents", label: "动态", icon: ICON.users,
                    sub: "执行席位与临时协作", badge: "", active: __bag.view.kind === "agents",
                    run: () => __bag.openView({ kind: "agents" }),
                  },
                  {
                    id: "more", label: "更多", icon: ICON.gridDots,
                    sub: "记忆、费用与设置", badge: "", active: __bag.view.kind === "more",
                    run: () => __bag.openView({ kind: "more" }),
                  },
                  {
                    id: "orchestration",
                    label: "谁等谁",
                    icon: ICON.waits,
                    sub: "谁等谁 · 并排对照",
                    badge: "",
                    active: __bag.view.kind === "orchestration",
                    run: () => __bag.openView({ kind: "orchestration" }),
                  },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-label={`打开${item.label}`}
                  aria-current={item.active || undefined}
                  onClick={item.run}
                  className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                    item.active ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                  >
                    <Icon d={item.icon} size={17} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2">
                      <span className="text-sm font-medium text-[var(--text)]">{item.label}</span>
                      {item.badge && (
                        <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--on-accent)]">
                          {item.badge}
                        </span>
                      )}
                    </span>
                    <span className="block truncate text-xs text-[var(--dim)]">{item.sub}</span>
                  </span>
                </button>
              ))}
          </nav>
          {__bag.live.isPending && !__bag.snap ? (
            <p className="px-3 py-10 text-center text-sm text-[var(--dim)]">读取中…</p>
          ) : !__bag.snap ? (
            <div className="px-3 py-10 text-center">
              <p className="text-sm text-[var(--dim)]">还没有数据。</p>
              <button
                type="button"
                onClick={() => __bag.refresh.mutate()}
                className="mt-3 rounded-full bg-[var(--accent)] px-5 py-2 text-sm font-medium text-[var(--on-accent)]"
              >
                从工作区读取
              </button>
            </div>
          ) : (
            <>
              <button
                type="button"
                aria-label="打开大家的记录"
                aria-current={__bag.view.kind === "group" || undefined}
                onClick={() => __bag.openView({ kind: "group" })}
                className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                  __bag.view.kind === "group" ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                >
                  <Icon d={ICON.records} size={17} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-[var(--text)]">大家的记录</span>
                  <span className="block truncate text-sm text-[var(--dim)]">
                    所有人说过的话
                    {__bag.groupMeta.total ? ` · ${__bag.groupMeta.total} 条` : ""}
                    {__bag.snap.messages[0]
                      ? ` · 最近 ${clockText(__bag.snap.messages[0].time)}`
                      : ""}
                  </span>
                </span>
              </button>
              <button
                type="button"
                aria-label="打开所有人全景"
                aria-current={__bag.view.kind === "fleet" || undefined}
                onClick={() => __bag.openView({ kind: "fleet" })}
                className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                  __bag.view.kind === "fleet" ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                >
                  <Icon d={ICON.panorama} size={17} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-[var(--text)]">所有人全景</span>
                  <span className="block truncate text-xs text-[var(--dim)]">
                    所有人 · 任务 · 往来
                  </span>
                  <span className="block truncate text-xs tabular-nums text-[var(--faint)]">
                    {__bag.peopleLabel}{__bag.staleBots ? ` · ${__bag.staleBots} 个可能卡住` : ""}
                  </span>
                </span>
              </button>
              {!__bag.searchQ && !__bag.onlyRunning && __bag.activityBots.length > 0 && (
                <div className="mt-2 px-1"><ActivityEvidenceSection items={__bag.activityBots} /></div>
              )}
              {__bag.chief && (!__bag.searchQ || __bag.visibleBots.includes(__bag.chief)) &&
                (!__bag.onlyRunning || __bag.chief.running) &&
                (__bag.editMode ? __bag.botEditRow(__bag.chief, "chief", [__bag.chief], true) : __bag.botRow(__bag.chief, true))}

              {__bag.pinnedBots.length > 0 && !__bag.searchQ && !__bag.onlyRunning && (
                <div className="mt-2">
                  <p className="px-2.5 py-1 text-xs font-semibold text-[var(--dim)]">
                    置顶{" "}
                    <span className="font-normal tabular-nums text-[var(--faint)]">
                      {__bag.pinnedBots.length} bot
                    </span>
                  </p>
                  <div className={__bag.editMode ? "space-y-1.5" : undefined}>
                    {__bag.pinnedBots.map((b) =>
                      __bag.editMode ? __bag.botEditRow(b, "pinned", __bag.pinnedBots) : __bag.botRow(b),
                    )}
                  </div>
                </div>
              )}

              {__bag.searchQ || __bag.onlyRunning ? (
                <div className={`mt-1 ${__bag.editMode ? "space-y-1.5" : ""}`}>
                  {__bag.visibleBots
                    .filter((b) => b !== __bag.chief)
                    .map((b) =>
                      __bag.editMode
                        ? __bag.botEditRow(b, "search", __bag.visibleBots.filter((x) => x !== __bag.chief))
                        : __bag.botRow(b),
                    )}
                  {__bag.visibleBots.length === 0 && (
                    <p className="px-3 py-8 text-center text-sm text-[var(--dim)]">
                      没有这样的人。
                    </p>
                  )}
                </div>
              ) : (
                clusterGroups(
                  __bag.bots.filter(
                    (b) =>
                      b !== __bag.chief &&
                      !__bag.isHidden(b) &&
                      !__bag.prefs.bots[b.name]?.pinned,
                  ),
                  __bag.fnOrder,
                ).map((g) => {
                  const list = __bag.byCustomOrder(g.bots).sort(
                    (x, y) =>
                      Number(y.running) - Number(x.running) ||
                      (parseTime(y.last) ?? 0) - (parseTime(x.last) ?? 0),
                  );
                  if (list.length === 0) return null;
                  const running = list.filter((b) => b.running).length;
                  const isCollapsed = !__bag.sideOpen.has(g.fn);
                  return (
                    <div key={g.fn} className="mt-1">
                      <div className="sticky top-0 z-10 flex items-center gap-1 rounded-lg bg-[var(--sidebar)] px-1 py-0.5">
                        <button
                          type="button"
                          aria-expanded={!isCollapsed}
                          aria-label={`${isCollapsed ? "展开" : "收起"}${fnLabel(g.fn)}的 ${list.length} 个人`}
                          onClick={(e) => {
                            if (!isCollapsed && !__bag.editMode)
                              returnFocusFromCollapse(e.currentTarget);
                            __bag.setSideOpen((prev) => {
                              const next = new Set(prev);
                              if (next.has(g.fn)) next.delete(g.fn);
                              else next.add(g.fn);
                              return next;
                            });
                          }}
                          className="flex min-h-[48px] min-w-0 flex-1 items-center gap-2 rounded-lg px-1.5 py-1.5 text-left hover:bg-[var(--hover)]"
                        >
                          <span
                            aria-hidden="true"
                            className={`h-2 w-2 shrink-0 rounded-full ${
                              running > 0
                                ? "live-dot bg-[var(--green)]"
                                : "bg-[var(--border)]"
                            }`}
                          />
                          <span className="one-line min-w-0 text-sm font-semibold text-[var(--text)]">
                            {fnLabel(g.fn)}群
                            <span className="ml-1 text-[13px] font-normal text-[var(--faint)]">
                              ({list.length}){running > 0 ? ` · ${running} 人在干活` : ""}
                            </span>
                          </span>
                          <span aria-hidden="true" className={`chevron ml-auto shrink-0 text-[var(--faint)] ${isCollapsed ? "" : "open"}`}>▾</span>
                        </button>
                        <button
                          type="button"
                          aria-label={`进${fnLabel(g.fn)}群聊`}
                          onClick={() =>
                            __bag.openRoom(
                              clusterRoomRef(
                                g.fn,
                                __bag.bots.filter((b) => b.fn === g.fn && !__bag.isHidden(b)),
                                __bag.displayName,
                              ),
                            )
                          }
                          className="flex min-h-[48px] shrink-0 items-center gap-1 rounded-full bg-[var(--surface-alt)] px-3 py-1.5 text-[13px] font-medium text-[var(--text)]"
                        >
                          <Icon d={ICON.users} size={14} />
                          群聊
                        </button>
                      </div>
                      <div className={`obs-collapse ${isCollapsed && !__bag.editMode ? "" : "open"}`} inert={isCollapsed && !__bag.editMode} aria-hidden={isCollapsed && !__bag.editMode}>
                        <div className={__bag.editMode ? "space-y-1.5" : undefined}>
                          {list.map((b) =>
                            __bag.editMode ? __bag.botEditRow(b, `cluster-${g.fn}`, list) : __bag.botRow(b),
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </>
          )}
        </div>
    </>
  );
}
