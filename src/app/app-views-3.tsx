// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { AcpPanel, ArchLogPanel, BrowserPanel, BudgetPanel, ChunkBoundary, ChunkFallback, DailyPanel, DashboardPanel, DisputesPanel, EvalPanel, EventsPanel, FeishuPanel, FilesPanel, GoalEntry, HonorsPanel, MemoryAuditPanel, MemoryPanel, PlatformsPanel, RealtimeSearchPanel, RemotePanel, ReplayPanel, SanshengPanel, SearchPanel, SharedApprovedView, SkillsPanel, TemplatesPanel, VisionPanel } from "./index";
import { Suspense } from "./externals";

export function AppView_panel({ s: __bag }: { s: any }) {
  return (
(
              <div key={__bag.view.panel} className="obs-panel">
                {__bag.view.panel === "honors" && (
                  <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><HonorsPanel
                    snap={__bag.snap}
                    bots={__bag.bots}
                    chief={__bag.chief}
                    awards={__bag.awards}
                    score={__bag.scoreMeta}
                    onBot={__bag.openBot}
                  /></Suspense></ChunkBoundary>
                )}
                {__bag.view.panel === "disputes" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><DisputesPanel snap={__bag.snap} onBot={__bag.openBot} /></Suspense></ChunkBoundary>}
                {(__bag.view.panel === "replay"||__bag.view.panel==="events")&&<SharedApprovedView label="以前的情况与事件流" initial={__bag.view.panel} items={[{id:"replay",label:"以前的情况",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><ReplayPanel snap={__bag.snap} history={__bag.live.data?.history??[]} onBot={__bag.openBot}/></Suspense></ChunkBoundary>},{id:"events",label:"事件流",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><EventsPanel/></Suspense></ChunkBoundary>}]}/>}
                {__bag.view.panel === "vision" && <VisionPanel snap={__bag.snap} bots={__bag.bots} />}
                {(__bag.view.panel === "platforms"||__bag.view.panel==="eval"||__bag.view.panel==="budget")&&<SharedApprovedView label="平台、评测榜与费用" initial={__bag.view.panel} items={[{id:"platforms",label:"平台",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><PlatformsPanel bots={__bag.bots} snap={__bag.snap}/></Suspense></ChunkBoundary>},{id:"eval",label:"评测榜",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><EvalPanel snap={__bag.snap} bots={__bag.bots}/></Suspense></ChunkBoundary>},{id:"budget",label:"费用",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><BudgetPanel
                    snap={__bag.snap}
                    history={__bag.live.data?.history ?? []}
                    refreshing={__bag.refresh.isPending}
                    onRefreshCosts={() => {
                      __bag.refresh.mutate();
                      __bag.quickAsk(
                        "刷新费用和额度数据。",
                      );
                    }}
                  /></Suspense></ChunkBoundary>}]}/>}
                {__bag.view.panel === "templates" && (<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><TemplatesPanel
                    onUse={__bag.useTemplate}
                    targetLabel={__bag.templateRoom ? `「${__bag.templateRoom.title}」` : `跟${__bag.chiefDisplay}的聊天`}
                  /></Suspense></ChunkBoundary>)}
                {__bag.view.panel === "daily" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><DailyPanel/></Suspense></ChunkBoundary>}
                {__bag.view.panel === "archlog" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><ArchLogPanel/></Suspense></ChunkBoundary>}
                {(__bag.view.panel === "memory"||__bag.view.panel==="memaudit")&&<SharedApprovedView label="记忆时间线与记忆审计" initial={__bag.view.panel} items={[{id:"memory",label:"记忆时间线",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><MemoryPanel/></Suspense></ChunkBoundary>},{id:"memaudit",label:"记忆审计",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><MemoryAuditPanel/></Suspense></ChunkBoundary>}]}/>}
                {__bag.view.panel === "skills" && <SkillsPanel onAsk={__bag.quickAsk} />}
                
                {__bag.view.panel === "browser" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><BrowserPanel snap={__bag.snap} bots={__bag.bots.filter((b) => !__bag.isHidden(b))}/></Suspense></ChunkBoundary>}
                {__bag.view.panel === "acp" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><AcpPanel snap={__bag.snap}/></Suspense></ChunkBoundary>}
                {__bag.view.panel === "files" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><FilesPanel bots={__bag.bots.filter((b) => !__bag.isHidden(b))} snap={__bag.snap}/></Suspense></ChunkBoundary>}
                
                
                {__bag.view.panel === "remote" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RemotePanel/></Suspense></ChunkBoundary>}
                {__bag.view.panel === "realtime" && (
                  <RealtimeSearchPanel
                    data={__bag.realtime}
                    onRefresh={() => __bag.realtimeQ.refetch()}
                    refreshing={__bag.realtimeQ.isFetching}
                  />
                )}
                {__bag.view.panel === "sansheng" && (
                  <><GoalEntry resources snapshot={__bag.sansheng}/><SanshengPanel data={__bag.sansheng}
                    onRefresh={() => __bag.sanshengQ.refetch()}
                    refreshing={__bag.sanshengQ.isFetching} /></>
                )}
                {__bag.view.panel === "dashboard" && (
                  <ChunkBoundary><Suspense fallback={<ChunkFallback/>}>
                    <DashboardPanel data={__bag.dashboard}
                      onRefresh={() => __bag.dashboardQ.refetch()}
                      refreshing={__bag.dashboardQ.isFetching}
                      onOrder={__bag.quickAsk} />
                  </Suspense></ChunkBoundary>
                )}
                {__bag.view.panel === "search" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SearchPanel onJump={__bag.jumpToHit}/></Suspense></ChunkBoundary>}
                {__bag.view.panel === "feishu" && (
                  <FeishuPanel bots={__bag.bots} chiefName={__bag.chiefDisplay} />
                )}
                
              </div>
            )
  );
}

export function AppView_panel_fallback({ s: __bag }: { s: any }) {
  return (
null
  );
}
