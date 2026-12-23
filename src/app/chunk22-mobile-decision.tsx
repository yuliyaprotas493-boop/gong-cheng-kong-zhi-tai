// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 7039–7184 行。
import { ContextApprovalCards } from "./chunk31-context-policy-card";
import { ApprovalCards } from "./chunk35-approval-cards";
import { DecisionOptionCard, InfraDecisionCard, ListMoreFooter, openGates, orcaDecisionKey, OrcaGateCard, orcaGateDecided, OverLimitCards, plainTaskTitle, QuotaAlertCards, type Snapshot, STATUS_LABEL, type Task, taskGroup, TOP_CARD_INITIAL, useDecisionsCtx, useListLimit, useNow, waitingDecisionCount } from "./index";
import { DecisionFrontHeader, useState } from "./externals";

export function MobileDecision({
  snap,
  chiefName,
  unreplied,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
  onTalkTask,
  onChiefInbox,
}: {
  snap: Snapshot;
  chiefName: string;
  unreplied: number;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onChiefInbox: () => void;
}) {
  const now = useNow(30000);
  const { hidden: decidedHidden, cardHidden, decided, justDecided } =
    useDecisionsCtx();
  const gates = openGates(snap.tasks, cardHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  // 先筛可见件再限量（加速前端26返工，同 ChatHome）：已决定隐藏件
  // 不占名额、不入页脚共N，刚点件保留已定+撤销卡。
  const orcaGates = snap.orca.gates.filter(
    (g) =>
      g.status !== "resolved" &&
      (justDecided[orcaDecisionKey(g.id)] ||
        !orcaGateDecided(g, decidedHidden)),
  );
  const orcaList = useListLimit(orcaGates.length, TOP_CARD_INITIAL);
  const verify = snap.tasks.filter((t) => t.status === "VERIFYING");
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  // 性能（加速前端23）：三折叠区闭合时内容全量挂载（其余决策卡每卡
  // 多按钮+状态、审批/配额卡与桌面树重复渲染），首次展开才挂载、
  // 展开后保挂载保内部状态（与加速前端22任务页同法）；summary 文案/
  // 件数不变。「其他要定的事」自动展开条件成立时直接挂载——含挂载后
  // 数据后到/gates 清零才变真（刑部审加速前端23条件C1）：渲染认
  // otherEverOpen || otherAutoOpen，不靠程序化 open 的 toggle 事件兜底。
  const otherAutoOpen = waiting > 0 && gates.length === 0;
  const [gatesEverOpen, setGatesEverOpen] = useState(false);
  const [otherEverOpen, setOtherEverOpen] = useState(() => otherAutoOpen);
  const [verifyEverOpen, setVerifyEverOpen] = useState(false);
  // 决策本身在最前面（参考图）：第一件一屏定完，证据在卡里折叠；
  // 其余同类卡、验收、卡住全部收进折叠，不先读报告再决定。
  return (
    <div className="space-y-3">
      <p className="compact-decision-status" role="status">
        {waiting > 0 ? `${waiting} 件等你定` : "暂无待你决定的事项"}
        {unreplied > 0 ? ` · ${unreplied} 条等回复` : waiting > 0 ? "" : "，统筹自己推进"}
      </p>
      {gates.length > 0 ? (
        <section aria-label="等你拍板" className="space-y-3">
          <DecisionFrontHeader index={1} total={gates.length} />
          <DecisionOptionCard
            key={gates[0].id}
            t={gates[0]}
            now={now}
            chiefName={chiefName}
            onChoose={onChooseDecision}
            onUndo={onUndoDecision}
            onWriteOwn={onWriteOwn}
            onOpen={onOpenTask}
          />
          {gates.length > 1 && (
            <details className="rounded-[20px] bg-[var(--surface)] px-4 ring-1 ring-[var(--border)]" onToggle={(e) => { if (e.currentTarget.open) setGatesEverOpen(true); }}>
              <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
                后面还有 {gates.length - 1} 件，定完这件再看
              </summary>
              {gatesEverOpen && (
              <div className="space-y-3 pb-4">
                {gates.slice(1).map((t) => (
                  <DecisionOptionCard
                    key={t.id}
                    t={t}
                    now={now}
                    chiefName={chiefName}
                    onChoose={onChooseDecision}
                    onUndo={onUndoDecision}
                    onWriteOwn={onWriteOwn}
                    onOpen={onOpenTask}
                  />
                ))}
              </div>
              )}
            </details>
          )}
        </section>
      ) : null}
      <details className="compact-detail compact-decision-section" open={otherAutoOpen ? true : undefined} onToggle={(e) => { if (e.currentTarget.open) setOtherEverOpen(true); }}>
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
          其他要定的事
        </summary>
        {(otherEverOpen || otherAutoOpen) && (
        <div className="pb-4">
          <div className="space-y-3">
            <ContextApprovalCards snap={snap} />
            <ApprovalCards snap={snap} chiefCn={chiefName} />
            <OverLimitCards />
            <InfraDecisionCard snap={snap} />
            <QuotaAlertCards snap={snap} />
            {orcaGates.slice(0, orcaList.limit).map((g) => (
              <OrcaGateCard key={g.id} gate={g} />
            ))}
            <ListMoreFooter label="Orca待定卡片" total={orcaGates.length} list={orcaList} />
          </div>
        </div>
        )}
      </details>
      {(verify.length > 0 || stuck.length > 0) && (
        <details className="compact-detail compact-decision-section" onToggle={(e) => { if (e.currentTarget.open) setVerifyEverOpen(true); }}>
          <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
            等验收 {verify.length} 件 · 可能卡住 {stuck.length} 件
          </summary>
          {verifyEverOpen && (
          <div className="space-y-3 pb-4">
            {[...verify, ...stuck].slice(0, 10).map((t) => (
              <button key={t.id} type="button" onClick={() => onOpenTask(t)}
                className="flex min-h-[48px] w-full items-center gap-2 py-2 text-left text-[14px] text-[var(--text)]">
                <span className="min-w-0 flex-1">{plainTaskTitle(t)}</span>
                <span className="shrink-0 text-[13px] text-[var(--dim)]">{STATUS_LABEL[t.status]} · 去看</span>
              </button>
            ))}
          </div>
          )}
        </details>
      )}
      <button
        type="button"
        onClick={onChiefInbox}
        className="compact-more"
      >
        直接跟总指挥说话
      </button>
    </div>
  );
}

// 任务页（2026-12-14 换实现）：不用堆叠交互栏，改简洁分组卡片流。
// 搜索独立一行，筛选横向滑动 chips 吸顶，任务按状态分组上下滑动，
// 每条一张简洁卡，点卡展开目标/证据/操作，长内容折叠，按钮 ≥48px。
export type TaskBucket = "gate" | "doing" | "verify" | "blocked" | "waiting" | "done";
