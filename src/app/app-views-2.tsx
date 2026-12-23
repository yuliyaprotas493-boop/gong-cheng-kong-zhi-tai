// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { ageText, GoalEntry, ICON, MORE_GROUPS, MorePage, SettingsPage, SitesPage } from "./index";

export function AppView_more({ s: __bag }: { s: any }) {
  return (
(
              <div key="more" className="obs-panel">
                <GoalEntry focus="更多"/>
                <MorePage
                  items={[
                    {
                      label: "站点",
                      meta: "项目和工作区",
                      icon: ICON.site,
                      color: "#9a4b27",
                      run: () => __bag.openView({ kind: "sites" }),
                    },
                    {
                      label: "大家的记录",
                      meta: __bag.groupMeta.total ? `${__bag.groupMeta.total} 条` : "全部往来",
                      icon: ICON.records,
                      color: "#0e9f6e",
                      run: () => __bag.openView({ kind: "group" }),
                    },
                    {
                      label: "所有人全景",
                      meta: __bag.peopleLabel,
                      icon: ICON.panorama,
                      color: "#7c5cd6",
                      run: () => __bag.openView({ kind: "fleet" }),
                    },
                    {
                      label: "谁等谁",
                      meta: "依赖和并排对照",
                      icon: ICON.waits,
                      color: "#e07b39",
                      run: () => __bag.openView({ kind: "orchestration" }),
                    },
                    {
                      label: "实时搜查",
                      meta: __bag.realtimeMeta,
                      icon: ICON.search,
                      color: "#9a4b27",
                      run: () => __bag.openView({ kind: "panel", panel: "realtime" }),
                    },
                    {
                      label: "三省六部",
                      meta: __bag.sansheng ? `流转 ${__bag.sansheng.tasks.length} 件 · 封驳 ${__bag.sansheng.rejections.length}` : "调度管家制度",
                      icon: ICON.chart,
                      color: "#9a4b27",
                      run: () => __bag.openView({ kind: "panel", panel: "sansheng" }),
                    },
                    {
                      label: "数据仪表盘",
                      meta: __bag.dashboard ? `工作空间 ${(__bag.dashboard.workspaceTotalBytes / 1e9).toFixed(1)} GB · 可清理 ${(__bag.dashboard.weights.cleanable.bytes / 1e6).toFixed(0)} MB` : "服务器与各空间占比",
                      icon: ICON.chart,
                      color: "#9a4b27",
                      run: () => __bag.openView({ kind: "panel", panel: "dashboard" }),
                    },
                    ...MORE_GROUPS.map(g => ({
                      label: g.label, meta: g.meta, icon: ICON[g.icon], color: "#9a4b27", isGroup: true,
                      run: () => __bag.openView({ kind: "more-group", group: g.label }),
                    })),
                    {
                      label: "设置",
                      meta: "账户和常规",
                      icon: ICON.gear,
                      color: "#111111",
                      run: () => __bag.openView({ kind: "settings" }),
                    },
                  ]}
                />
              </div>
            )
  );
}

export function AppView_more_group({ s: __bag }: { s: any }) {
  return (
(
              <div key={`more-group-${__bag.view.group}`} className="obs-panel">
                <MorePage items={(MORE_GROUPS.find(g => g.label === __bag.view.group)?.ids ?? []).flatMap(id => {
                  const item = __bag.panelNav.find(p => p.id === id);
                  return item ? [{ label: item.label, meta: item.meta, icon: item.icon, color: "#9a4b27", run: () => {
                    if (item.id === "templates") __bag.setTemplateRoom(null);
                    __bag.openView({ kind: "panel", panel: item.id });
                  } }] : [];
                })} />
              </div>
            )
  );
}

export function AppView_settings({ s: __bag }: { s: any }) {
  return (
(
              <div key="settings" className="obs-panel">
                <SettingsPage
                  chiefKey={__bag.chief?.name ?? "总指挥"}
                  chiefCn={__bag.chiefDisplay}
                  query={__bag.settingsQuery}
                  setQuery={__bag.setSettingsQuery}
                  footer={`${__bag.heartbeatAge !== null ? `最后更新 ${ageText(__bag.heartbeatAge)} · ` : ""}${__bag.peopleLabel}${__bag.staleBots ? ` · ${__bag.staleBots} 个可能卡住` : ""}`}
                  groups={[
                    [
                      {
                        label: "自定义控制台",
                        icon: ICON.sliders,
                        sub: "标题、字号、密度、每个人的名字和置顶",
                        run: () => {
                          __bag.setEditMode(true);
                          __bag.setMobileOpen(false);
                        },
                      },
                    ],
                    [
                      {
                        label: "费用",
                        icon: ICON.chart,
                        meta:
                          __bag.snap.costs.balanceUsd != null
                            ? `$${__bag.snap.costs.balanceUsd.toFixed(2)}`
                            : "额度",
                        run: () => __bag.openView({ kind: "panel", panel: "budget" }),
                      },
                      {
                        label: "平台",
                        icon: ICON.platform,
                        meta: `${13 /* 平台数，与 ResourcePanels PLATFORMS 同步 */} 个`,
                        run: () =>
                          __bag.openView({ kind: "panel", panel: "platforms" }),
                      },
                      {
                        label: "奖惩榜",
                        icon: ICON.rank,
                        meta: __bag.honorRows[0]
                          ? `第一 ${__bag.displayName(__bag.honorRows[0].bot.name)}`
                          : "",
                        run: () => __bag.openView({ kind: "panel", panel: "honors" }),
                      },
                      {
                        label: "通知",
                        icon: ICON.bell,
                        meta: "未连接",
                        run: () => {
                          __bag.setNotice("通知未开启。等你拍板的事在「沟通」里。");
                          __bag.setNoticeAction({
                            label: "看沟通",
                            run: () => __bag.openView({ kind: "decision" }),
                          });
                        },
                      },
                      {
                        label: "语音",
                        icon: ICON.wave,
                        meta: "未连接",
                        run: () => {
                          __bag.setNotice("语音暂不可用，先打字发。");
                          __bag.setNoticeAction(null);
                        },
                      },
                      {
                        label: "以前的情况",
                        icon: ICON.database,
                        meta: `${__bag.live.data?.history.length ?? 0} 个时间点`,
                        run: () => __bag.openView({ kind: "panel", panel: "replay" }),
                      },
                      {
                        label: "日志与索引",
                        icon: ICON.list,
                        meta: "528 条",
                        run: () => __bag.openView({ kind: "panel", panel: "archlog" }),
                      },
                    ],
                    [
                      {
                        label: "任务模板",
                        icon: ICON.tmpl,
                        meta: "填参填草稿",
                        run: () => {
                          __bag.setTemplateRoom(null);
                          __bag.openView({ kind: "panel", panel: "templates" });
                        },
                      },
                      {
                        label: "日报",
                        icon: ICON.daily2,
                        meta: "",
                        run: () => __bag.openView({ kind: "panel", panel: "daily" }),
                      },
                      {
                        label: "历史搜索",
                        icon: ICON.hsearch,
                        meta: "聊天 · 任务 · 人员 · 文件",
                        run: () => __bag.openView({ kind: "panel", panel: "search" }),
                      },
                      {
                        label: "飞书提问",
                        icon: ICON.feishu2,
                        meta: "未绑定",
                        run: () => __bag.openView({ kind: "panel", panel: "feishu" }),
                      },
                      {
                        label: "愿景导图",
                        icon: ICON.vision,
                        meta: "六条线",
                        run: () => __bag.openView({ kind: "panel", panel: "vision" }),
                      },
                      {
                        label: "验收与争议",
                        icon: ICON.disputes,
                        meta: __bag.verifying ? `等验收 ${__bag.verifying}` : "",
                        run: () =>
                          __bag.openView({ kind: "panel", panel: "disputes" }),
                      },
                    ],
                    [
                      {
                        label: "自动更新",
                        icon: ICON.refresh,
                        meta: __bag.auto ? "开" : "关",
                        run: () => __bag.setAuto((v) => !v),
                      },
                      {
                        label: __bag.refresh.isPending ? "正在刷新…" : "刷新看看",
                        icon: ICON.refresh,
                        run: () => {
                          __bag.live.refetch();
                          __bag.routesQ.refetch();
                          __bag.refresh.mutate();
                        },
                      },
                    ],
                  ]}
                />
              </div>
            )
  );
}

export function AppView_sites({ s: __bag }: { s: any }) {
  return (
(
              <div key="sites" className="obs-panel">
                <SitesPage
                  snap={__bag.snap}
                  bots={__bag.bots.filter((b) => !__bag.isHidden(b))}
                  fnOrder={__bag.fnOrder}
                  tab={__bag.sitesTab}
                  setTab={__bag.setSitesTab}
                  query={__bag.sitesQuery}
                  setQuery={__bag.setSitesQuery}
                  open={__bag.sitesOpen}
                  setOpen={__bag.setSitesOpen}
                  onTasks={() => __bag.openView({ kind: "tasks" })}
                  onComposeLine={(name) =>
                    __bag.composeToChief(`【站点「${name}」】`)
                  }
                  onOpenRoom={__bag.openRoom}
                />
              </div>
            )
  );
}
