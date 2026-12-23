// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { ChatHome, ChunkBoundary, ChunkFallback, FleetPanel, GoalEntry, ProfilePage, RoomView, TasksPage } from "./index";
import { lazy, Suspense, type ComponentType } from "react";

// 手机总览、桌面任务页保持同步。组件在模块级创建，避免刷新快照时重置输入和筛选。
function deferredView<P extends object>(load: () => Promise<{ default: ComponentType<P> }>) {
  const View = lazy(load);
  return (props: P) => (
    <ChunkBoundary>
      <Suspense fallback={<ChunkFallback />}>
        <View {...props} />
      </Suspense>
    </ChunkBoundary>
  );
}
const DecisionPage = deferredView(() => import("./DesktopDecision").then(m => ({ default: m.DecisionPage })));
const MobileDecision = deferredView(() => import("./chunk22-mobile-decision").then(m => ({ default: m.MobileDecision })));
const MobileAgents = deferredView(() => import("./chunk26-mobile-agents").then(m => ({ default: m.MobileAgents })));
const MobileTasks = deferredView(() => {
  // 页签随任务列表显示，并行启动下载，失败仍由页签自己的 ChunkBoundary 处理。
  void import("../ui/WorkLens").catch(() => {});
  return import("./chunk24-mobile-tasks").then(m => ({ default: m.MobileTasks }));
});
const GroupChat = deferredView(() => import("./chunk07-group-chat").then(m => ({ default: m.GroupChat })));
const BotChat = deferredView(() => import("./chunk08-bot-chat").then(m => ({ default: m.BotChat })));
const OrchestrationPage = deferredView(() => import("./chunk11-orchestration-page").then(m => ({ default: m.OrchestrationPage })));
const TaskDetail = deferredView(() => import("./chunk10-task-detail").then(m => ({ default: m.TaskDetail })));

export function AppView_chat({ s: __bag }: { s: any }) {
  return (
(
              <div key="chat" className="obs-panel">
                <GoalEntry focus="总览"/>
                <ChatHome
                  snap={__bag.snap}
                  bots={__bag.bots.filter((b) => !__bag.isHidden(b))}
                  chief={__bag.chief}
                  fnOrder={__bag.fnOrder}
                  rooms={__bag.roomsQ.data?.rooms ?? []}
                  chiefUnreplied={__bag.unreplied}
                  onOpenRoom={__bag.openRoom}
                  chiefName={__bag.chief?.name ?? "总指挥"}
                  runningPeople={__bag.runningBots}
                  source={__bag.source}
                  heartbeatAge={__bag.heartbeatAge}
                  inboxMessages={__bag.inboxQ.data?.messages ?? []}
                  onChooseDecision={__bag.chooseDecision}
                  onUndoDecision={__bag.undoDecision}
                  onWriteOwn={__bag.decideTask}
                  onOpenTask={__bag.openTask}
                  onTalkTask={__bag.talkTask}
                  onBot={__bag.openBot}
                  onGoDecision={() => __bag.openView({ kind: "decision" })}
                  onGoTasks={() => __bag.openView({ kind: "tasks" })}
                  onGoGroup={() => __bag.openView({ kind: "group" })}
                  onGoAgents={() => __bag.openView({ kind: "agents" })}
                  onQuickAsk={__bag.quickAsk}
                  onCompose={__bag.composeToChief}
                  onChiefChat={__bag.openChiefInbox}
                  onGoPanel={(panel) => {
                    if (panel === "templates") __bag.setTemplateRoom(null);
                    __bag.openView({ kind: "panel", panel });
                  }}
                  onRefresh={() => {
                    __bag.live.refetch();
                    __bag.routesQ.refetch();
                    __bag.refresh.mutate();
                  }}
                />
              </div>
            )
  );
}

export function AppView_agents({ s: __bag }: { s: any }) {
  return (
(
              <div key="agents" className="obs-panel">
                <GoalEntry focus="动态"/>
                <MobileAgents
                  snap={__bag.snap}
                  bots={__bag.bots.filter((b) => !__bag.isHidden(b))}
                  activityBots={__bag.activityBots}
                  chief={__bag.chief}
                  fnOrder={__bag.fnOrder}
                  honors={__bag.honorByName}
                  tasks={__bag.snap.tasks}
                  rooms={__bag.roomsQ.data?.rooms ?? []}
                  dataMs={__bag.dataMs}
                  now={__bag.now}
                  pushMode={__bag.pushMode}
                  realtime={__bag.realtime}
                  onOpenRealtime={() => __bag.openView({ kind: "panel", panel: "realtime" })}
                  onSingle={__bag.openSingle}
                  onProfile={__bag.openProfile}
                  onOpenRoom={__bag.openRoom}
                  onOpenHonors={() => __bag.openView({ kind: "panel", panel: "honors" })}
                />
              </div>
            )
  );
}

export function AppView_tasks({ s: __bag }: { s: any }) {
  return (
(
              <div key="tasks" className="obs-panel">
                <GoalEntry snapshot={__bag.sansheng}/>
                {!__bag.mdUp ? (
                <div className="md:hidden">
                  <MobileTasks
                    snap={__bag.snap}
                    bots={__bag.bots.filter((b) => !__bag.isHidden(b))}
                    chiefName={__bag.chief?.name ?? "总指挥"}
                    onOpenTask={__bag.openTask}
                    onTalkTask={__bag.talkTask}
                    onGoDecision={() => __bag.openView({ kind: "decision" })}
                    onComposeTask={__bag.composeTask}
                    onChooseDecision={__bag.chooseDecision}
                    onUndoDecision={__bag.undoDecision}
                    onWriteOwn={__bag.decideTask}
                    onQuickAsk={__bag.quickAsk}
                  />
                </div>
                ) : (
                <div className="hidden md:block">
                  <TasksPage
                    snap={__bag.snap}
                    bots={__bag.bots.filter((b) => !__bag.isHidden(b))}
                    chiefName={__bag.chief?.name ?? "总指挥"}
                    onOpenTask={__bag.openTask}
                    onDecision={() => __bag.openView({ kind: "decision" })}
                  />
                </div>
                )}
              </div>
            )
  );
}

export function AppView_task({ s: __bag }: { s: any }) {
  return (
(
              __bag.currentTask ? (
                <div key={__bag.view.id} className="obs-panel">
                  <TaskDetail
                    snap={__bag.snap}
                    task={__bag.currentTask}
                    onBot={__bag.openBot}
                    onOpenTask={__bag.openTask}
                    onBack={__bag.returnFromTask}
                    onDecide={__bag.decideTask}
                    onAnnotate={__bag.annotateTask}
                    onTalk={__bag.talkTask}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  任务池里没有这个任务了。
                </p>
              )
            )
  );
}

export function AppView_orchestration({ s: __bag }: { s: any }) {
  return (
(
              <div key="orchestration" className="obs-panel">
                <OrchestrationPage
                  snap={__bag.snap}
                  onBot={__bag.openBot}
                  onOpenTask={__bag.openTask}
                  onDecision={() => __bag.openView({ kind: "decision" })}
                  onFleet={() => __bag.openView({ kind: "fleet" })}
                />
              </div>
            )
  );
}

export function AppView_decision({ s: __bag }: { s: any }) {
  return (
(
              <div key="decision" className="obs-panel">
                <GoalEntry focus="沟通"/>
                {/* 性能（加速前端23）：决策页原手机/桌面两棵树同时挂载、
                    CSS 藏一棵，隐藏树重复渲染审批/配额卡、决策门/待验收/
                    停滞全量列表并各跑 useNow 定时器。按 md 断点只挂当前
                    一棵（与任务页加速前端22同法），wrapper 类名不变；
                    跨断点往返丢瞬时展开/卡内输入态，件数口径不变。 */}
                {!__bag.mdUp ? (
                <div className="md:hidden">
                  <MobileDecision
                    snap={__bag.snap}
                    chiefName={__bag.chief?.name ?? "总指挥"}
                    unreplied={__bag.unreplied}
                    onChooseDecision={__bag.chooseDecision}
                    onUndoDecision={__bag.undoDecision}
                    onWriteOwn={__bag.decideTask}
                    onOpenTask={__bag.openTask}
                    onTalkTask={__bag.talkTask}
                    onChiefInbox={__bag.openChiefInbox}
                  />
                </div>
                ) : (
                <div className="hidden md:block">
                  <DecisionPage
                    snap={__bag.snap}
                    chiefName={__bag.chief?.name ?? "总指挥"}
                    unreplied={__bag.unreplied}
                    onBot={__bag.openBot}
                    onOpenTask={__bag.openTask}
                    onDecide={__bag.decideTask}
                    onChiefInbox={__bag.openChiefInbox}
                  />
                </div>
                )}
              </div>
            )
  );
}

export function AppView_group({ s: __bag }: { s: any }) {
  return (
(
              <div key="group" className="obs-panel">
                <GroupChat
                  queryText={__bag.filterText}
                  kind={__bag.kindFilter}
                  onResetFilters={()=>{__bag.setSearchText("");__bag.setKindFilter("");}}
                  auto={__bag.auto}
                  chiefName={__bag.chief?.name ?? "总指挥"}
                  onBot={__bag.openBot}
                  onKinds={(kinds, total, src) => __bag.setGroupMeta({ kinds, total, source: src })}
                  onResend={(id) => __bag.resendMessage.mutate(id)}
                  resendingId={__bag.resendingId}
                  scrollRef={__bag.scrollRef}
                />
              </div>
            )
  );
}

export function AppView_fleet({ s: __bag }: { s: any }) {
  return (
(
              <div key="fleet" className="obs-panel">
                <FleetPanel
                  snap={__bag.snap}
                  bots={__bag.bots}
                  formalSeats={__bag.formalSeats}
                  chief={__bag.chief}
                  fnOrder={__bag.fnOrder}
                  sameModel={__bag.sameModel}
                  auto={__bag.auto}
                  onBot={__bag.openProfileByName}
                />
              </div>
            )
  );
}

export function AppView_room({ s: __bag }: { s: any }) {
  return (
(
              <div key={__bag.view.room.id}>
                <RoomView
                  roomRef={__bag.view.room}
                  bots={__bag.bots}
                  chief={__bag.chief}
                  snap={__bag.snap}
                  auto={__bag.auto}
                  scrollRef={__bag.scrollRef}
                  onOpenRoom={__bag.openRoom}
                  onBotDetail={__bag.openBot}
                  onProfile={__bag.openProfileByName}
                  onChiefChat={__bag.openChiefInbox}
                  onRename={(key, name) => __bag.setBotPref(key, { displayName: name })}
                  onBack={() => __bag.openView(__bag.roomOrigins.current.get(__bag.view.room.id) ?? {kind:"chat"},true)}
                  highlightId={__bag.highlight?.roomId === __bag.view.room.id ? __bag.highlight.messageId : undefined}
                  pendingDraft={
                    __bag.pendingDraft?.roomId === __bag.view.room.id
                      ? { text: __bag.pendingDraft.text, nonce: __bag.pendingDraft.nonce }
                      : null
                  }
                  onOpenTemplates={() => {
                    __bag.setTemplateRoom(__bag.view.room);
                    __bag.openView({ kind: "panel", panel: "templates" });
                  }}
                />
              </div>
            )
  );
}

export function AppView_bot({ s: __bag }: { s: any }) {
  return (
(
              __bag.currentBot ? (
                <div key={__bag.view.name} className="obs-panel">
                  <BotChat
                    bot={__bag.currentBot}
                    sameModel={__bag.sameModel.get(__bag.currentBot.name) ?? null}
                    queryText={__bag.filterText}
                    auto={__bag.auto}
                    chiefBot={__bag.currentBot.name === __bag.chief?.name}
                    tabRequest={__bag.botTabRequest}
                    onBot={__bag.openBot}
                    onSingle={__bag.openSingle}
                    onProfile={__bag.openProfile}
                    onResend={(id) => __bag.resendMessage.mutate(id)}
                    resendingId={__bag.resendingId}
                    scrollRef={__bag.scrollRef}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  名单里没有这个人了。
                </p>
              )
            )
  );
}

export function AppView_profile({ s: __bag }: { s: any }) {
  return (
(
              __bag.currentBot ? (
                <div key={`profile-${__bag.view.name}`} className="obs-panel">
                  <ProfilePage
                    bot={__bag.currentBot}
                    snap={__bag.snap}
                    chief={__bag.chief}
                    honor={__bag.honorByName.get(__bag.currentBot.name)}
                    awards={__bag.awards}
                    onSingle={__bag.openSingle}
                    onOpenTask={__bag.openTask}
                    onGoTasks={() => __bag.openView({ kind: "tasks" })}
                    onGoFiles={() => __bag.openView({ kind: "panel", panel: "files" })}
                    onRecords={() => __bag.openBot(__bag.currentBot.name)}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  名单里没有这个人了。
                </p>
              )
            )
  );
}
