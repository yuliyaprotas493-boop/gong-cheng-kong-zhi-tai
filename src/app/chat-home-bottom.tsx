// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { Avatar, ChatListSection, cleanRecordText, clockText, DecisionOptionCard, ExpandableText, GitSection, HomePageRow, HomeSubpage, InstitutionSection, isChief, kindLabel, LinesSection, ListMoreFooter, MobileFold, OrcaFeaturesSection, OrcaGateCard, OrcaTaskCard, platformTag, ProactiveCard, QueueStrip, TaskChatCard, VisionMap } from "./index";

export function ChatHomeBottom({ s: __bag }: { s: any }) {
  return (
    <>
<ChatListSection
        bots={__bag.bots}
        chief={__bag.chief}
        fnOrder={__bag.fnOrder}
        rooms={__bag.rooms}
        chiefUnreplied={__bag.chiefUnreplied}
        chiefLast={(() => {
          const last = __bag.inboxMessages[__bag.inboxMessages.length - 1];
          if (!last) return { text: "", at: "" };
          return last.reply
            ? { text: last.reply, at: last.repliedAt ?? last.createdAt }
            : { text: last.text, at: last.createdAt };
        })()}
        onOpenRoom={__bag.onOpenRoom}
        onChiefChat={__bag.onChiefChat}
      />
      <div style={{borderRadius:8, overflow:"hidden", background:"var(--surface)"}}>
        <QueueStrip />
        <div style={{borderBottom:"1px solid var(--border)"}}><HomePageRow title="主动提醒" value={__bag.waiting ? `${__bag.waiting} 件待决定` : undefined} onClick={() => __bag.setHomeDetail("reminder")} /></div>
        <HomePageRow title="全部能力" onClick={() => __bag.setHomeDetail("capabilities")} />
      </div>
      {__bag.homeDetail === "reminder" && <HomeSubpage title="主动提醒" onClose={__bag.closeHomeDetail}>
        <ProactiveCard snap={__bag.snap} now={__bag.now} decidedHidden={__bag.decidedHidden} standalone
          onGoDecision={() => {__bag.closeHomeDetail();__bag.onGoDecision();}} onGoTasks={() => {__bag.closeHomeDetail();__bag.onGoTasks();}}
          onGoPanel={p => {__bag.closeHomeDetail();__bag.onGoPanel(p);}} onQuickAsk={t => {__bag.closeHomeDetail();__bag.onQuickAsk(t);}} />
      </HomeSubpage>}
      {__bag.homeDetail === "capabilities" && <HomeSubpage title="全部能力" onClose={__bag.closeHomeDetail}>
        <div style={{borderRadius:8,overflow:"hidden",background:"var(--surface)"}}>
      {__bag.gates.length > 0 && (
        <MobileFold id="hook-decisions" title="等你拍板的事" value={`${__bag.gates.length} 件`} open={__bag.openSections.has("hook-decisions")} onToggle={() => __bag.toggleSection("hook-decisions")}>
          <div className="space-y-2">
          {__bag.gates.slice(0, 2).map((t) => (
            <DecisionOptionCard
              key={t.id}
              t={t}
              now={__bag.now}
              chiefName={__bag.chiefName}
              onChoose={__bag.onChooseDecision}
              onUndo={__bag.onUndoDecision}
              onWriteOwn={__bag.onWriteOwn}
              onOpen={__bag.onOpenTask}
            />
          ))}
          <button
            type="button"
            onClick={__bag.onGoDecision}
            className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
          >
            {__bag.waiting > 2
              ? `看全部待我定的事（共 ${__bag.waiting} 件）`
              : "看全部待我定的事"}
          </button>
        </div></MobileFold>
      )}

      {__bag.gates.length === 0 && <span id="hook-decisions" className="block scroll-mt-3" />}
      {!(__bag.snap.orca.connected && (__bag.snap.orca.tasks.length > 0 || __bag.snap.orca.gates.length > 0)) && (
        <span id="hook-orca-tasks" className="block scroll-mt-3" />
      )}
      {__bag.snap.orca.connected &&
        (__bag.snap.orca.tasks.length > 0 || __bag.snap.orca.gates.length > 0) && (
          <MobileFold
            id="hook-orca-tasks"
            title="Orca 里的活"
            value={`${__bag.snap.orca.tasks.length} 件活`}
            open={__bag.openSections.has("hook-orca-tasks")}
            onToggle={() => __bag.toggleSection("hook-orca-tasks")}
          >
          <div className="space-y-2">
            <h2 className="px-1 sec-title">
              Orca 里的活
            </h2>
            {__bag.orcaOpenGates.slice(0, __bag.orcaGateList.limit).map((g) => (
              <OrcaGateCard key={g.id} gate={g} />
            ))}
            <ListMoreFooter label="Orca待定卡片" total={__bag.orcaOpenGates.length} list={__bag.orcaGateList} />
            {__bag.snap.orca.tasks.slice(0, __bag.orcaTaskList.limit).map((t) => (
              <OrcaTaskCard key={t.id} t={t} />
            ))}
            <ListMoreFooter label="Orca里的活" total={__bag.snap.orca.tasks.length} list={__bag.orcaTaskList} />
          </div>
          </MobileFold>
        )}

      <MobileFold
        id="hook-vision"
        title="所有人愿景 · 思维导图"
        value="中心总愿景，六条线一屏看全"
        open={__bag.openSections.has("hook-vision")}
        onToggle={() => __bag.toggleSection("hook-vision")}
      >
        <h2 className="px-1 pb-2 sec-title">
          所有人愿景 · 思维导图
        </h2>
        <VisionMap snap={__bag.snap} bots={__bag.bots} compact />
        <button
          type="button"
          onClick={() => __bag.onGoPanel("vision")}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
        >
          打开导图大图
        </button>
      </MobileFold>

      <MobileFold
        id="hook-lines"
        title="六条线路"
        value="每条线的任务、分支和工作间"
        open={__bag.openSections.has("hook-lines")}
        onToggle={() => __bag.toggleSection("hook-lines")}
      >
        <LinesSection
          snap={__bag.snap}
          now={__bag.now}
          onOpenTask={__bag.onOpenTask}
          onGoTasks={__bag.onGoTasks}
        />
      </MobileFold>

      <MobileFold
        id="hook-orca-features"
        title="Orca 功能"
        value={__bag.snap.orca.connected ? "已连接" : "未连接"}
        open={__bag.openSections.has("hook-orca-features")}
        onToggle={() => __bag.toggleSection("hook-orca-features")}
      >
        <OrcaFeaturesSection snap={__bag.snap} onCompose={__bag.onCompose} />
      </MobileFold>

      <MobileFold
        id="hook-git"
        title="Git 标准"
        value={`${__bag.snap.git.repos.filter((r) => r.isRepo).length} 个仓`}
        open={__bag.openSections.has("hook-git")}
        onToggle={() => __bag.toggleSection("hook-git")}
      >
        <GitSection snap={__bag.snap} />
      </MobileFold>

      <MobileFold
        id="hook-institution"
        title="工程制度"
        value={__bag.snap.institution.text ? "全文，按节折叠" : "还没读到"}
        open={__bag.openSections.has("hook-institution")}
        onToggle={() => __bag.toggleSection("hook-institution")}
      >
        <InstitutionSection snap={__bag.snap} />
      </MobileFold>

      {__bag.running.length === 0 && __bag.stuck.length === 0 && (
        <span id="hook-running" className="block scroll-mt-3" />
      )}
      {(__bag.running.length > 0 || __bag.stuck.length > 0) && (
        <MobileFold
          id="hook-running"
          title="正在做的事"
          value={`${__bag.running.length} 件正在做${__bag.stuck.length ? ` · ${__bag.stuck.length} 件可能卡住` : ""}`}
          open={__bag.openSections.has("hook-running")}
          onToggle={() => __bag.toggleSection("hook-running")}
        >
        <div className="space-y-3">
          <h2 className="px-1 sec-title">
            正在做的事
          </h2>
          <div className="grp grp-divide">
          {[...__bag.running, ...__bag.stuck].slice(0, 5).map((t) => (
            <TaskChatCard
              key={t.id}
              snap={__bag.snap}
              t={t}
              now={__bag.now}
              onOpen={__bag.onOpenTask}
              onTalk={__bag.onTalkTask}
            />
          ))}
          </div>
          <button
            type="button"
            onClick={__bag.onGoTasks}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
          >
            看全部任务
          </button>
        </div>
        </MobileFold>
      )}

      {__bag.latest.length === 0 && <span id="hook-latest" className="block scroll-mt-3" />}
      {__bag.latest.length > 0 && (
        <MobileFold id="hook-latest" title="动态" value={`${__bag.latest.length} 条最近消息`} open={__bag.openSections.has("hook-latest")} onToggle={() => __bag.toggleSection("hook-latest")}><div className="space-y-3">
          <h2 className="px-1 sec-title">
            动态
          </h2>
          <div className="grp grp-divide">
          {__bag.latest.map((m) => (
            <div key={m.id} className="flex items-start gap-3 px-5 py-4">
              <button
                type="button"
                aria-label={`打开 ${__bag.displayName(m.from)} 的对话`}
                onClick={() => __bag.onBot(m.from)}
                className="grid min-h-[48px] min-w-[48px] shrink-0 place-items-center rounded-full"
              >
                <Avatar name={m.from} chief={isChief(m.from, m.fn)} size={52} />
              </button>
              <div className="min-w-0 flex-1 pt-1">
                <p className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-[16px] font-semibold text-[var(--text)]">
                    {__bag.displayName(m.from)}
                  </span>
                  <span className="text-[13px] text-[var(--dim)]">
                    {kindLabel(m.kind)}
                    {m.to ? `，说给${__bag.displayName(m.to)}` : ""} · {platformTag(m.model, m.effort, m.from, m.fn)}
                  </span>
                  <span className="ml-auto text-[13px] tabular-nums text-[var(--faint)]">
                    {clockText(m.time)}
                  </span>
                </p>
                <div className="mt-1">
                  <ExpandableText text={cleanRecordText(m.text)} />
                </div>
              </div>
            </div>
          ))}
          </div>
          <button
            type="button"
            onClick={__bag.onGoGroup}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
          >
            看大家的全部记录
          </button>
        </div></MobileFold>
      )}
        </div>
      </HomeSubpage>}
    </>
  );
}
