// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 3542–3816 行。
import { ContextApprovalCards } from "./chunk31-context-policy-card";
import { ApprovalCards } from "./chunk35-approval-cards";
import { activityText, ExpandableText, InfraDecisionCard, ListMoreFooter, openGates, orcaDecisionKey, OrcaGateCard, orcaGateDecided, plainTaskTitle, Plaque, QuotaAlertCards, type Snapshot, StatusDot, type Task, taskStale, useDecisionsCtx, useListLimit, useNow, usePrefsCtx, waitingDecisionCount, waitingLabel } from "./index";
import { type ReactNode } from "./externals";

export function DecisionPage({
  snap,
  chiefName,
  unreplied,
  onBot,
  onOpenTask,
  onDecide,
  onChiefInbox,
}: {
  snap: Snapshot;
  chiefName: string;
  unreplied: number;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onDecide: (t: Task) => void;
  onChiefInbox: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const { hidden: decidedHidden, decided, justDecided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  // 先筛可见件再限量（加速前端27，同手机端26返工）：本地已决定隐藏件
  // 不占初始20/显示更多名额、不入页脚共N，与 OrcaGateCard 渲染谓词一致；
  // 刚点件保留「已定+撤销」卡。total/slice/页脚同用筛后数组同口径。
  const orcaGates = snap.orca.gates.filter(
    (g) =>
      g.status !== "resolved" &&
      (justDecided[orcaDecisionKey(g.id)] ||
        !orcaGateDecided(g, decidedHidden)),
  );
  const verifying = snap.tasks.filter((t) => t.status === "VERIFYING");
  const stalled = snap.tasks.filter(
    (t) => t.status === "停滞/待输入" || taskStale(t, now),
  );
  const orcaList = useListLimit(orcaGates.length);
  const gatesList = useListLimit(gates.length);
  const verifyingList = useListLimit(verifying.length);
  const stalledList = useListLimit(stalled.length);
  const row = (t: Task, action?: ReactNode) => (
    <div key={t.id} className="obs-item decision-row py-3">
      <p className="flex flex-wrap items-center gap-2">
        <StatusDot status={t.status} stale={taskStale(t, now)} />
        <button
          type="button"
          onClick={() => onOpenTask(t)}
          className="min-w-0 text-left text-base font-medium text-[var(--text)] hover:underline"
        >
          {plainTaskTitle(t)}
        </button>
        <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-xs font-medium text-[var(--on-accent)]">
          {waitingLabel(t, now)}
        </span>
        <span className="text-[13px] text-[var(--faint)]">{activityText(t, now)}</span>
        {t.owner && (
          <button type="button" onClick={() => onBot(t.owner)} className="text-[13px] text-[var(--dim)] hover:underline">
            {displayName(t.owner)}
          </button>
        )}
      </p>
      {t.acceptance && (
        <div className="mt-1.5">
          <ExpandableText text={t.acceptance} />
        </div>
      )}
      {t.evidence && (
        <div className="mt-1.5">
          <ExpandableText text={t.evidence} dim />
        </div>
      )}
      {action}
    </div>
  );

  return (
    <div>
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <Plaque value={String(waiting)} label="等你拍板" danger={waiting > 0} />
        <Plaque value={String(verifying.length)} label="待验收" danger={verifying.length > 0} />
        <Plaque value={String(stalled.length)} label="停滞 / 可能卡住" danger={stalled.length > 0} />
        <button type="button" onClick={onChiefInbox} aria-label="打开传话" className="text-left">
          <Plaque value={String(unreplied)} label="传话待回复" danger={unreplied > 0} />
        </button>
      </div>

      <div className="mt-5 space-y-3">
        <ContextApprovalCards snap={snap} />
        <ApprovalCards snap={snap} chiefCn={chiefName} />
        <InfraDecisionCard snap={snap} />
        <QuotaAlertCards snap={snap} />
        {orcaGates.slice(0, orcaList.limit).map((g) => (
          <OrcaGateCard key={g.id} gate={g} />
        ))}
        <ListMoreFooter label="待定卡片" total={orcaGates.length} list={orcaList} />
      </div>

      <section aria-label="决策门" className="mt-5">
        <h3 className="text-base font-semibold text-[var(--text)]">
          决策门 <span className="font-normal tabular-nums text-[var(--faint)]">{gates.length}</span>
        </h3>
        {gates.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">没有等你拍板的任务。</p>
        ) : (
          <div className="mt-1 divide-y divide-[var(--border)]">
            {gates.slice(0, gatesList.limit).map((t) =>
              row(
                t,
                <div className="mt-2 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => onDecide(t)}
                    className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-base font-semibold text-[var(--on-accent)] sm:flex-none sm:px-6"
                  >
                    传话拍板
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenTask(t)}
                    className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-3 text-base font-medium text-[var(--text)] sm:flex-none sm:px-6"
                  >
                    看详情
                  </button>
                </div>,
              ),
            )}
          </div>
        )}
        <ListMoreFooter label="决策门" total={gates.length} list={gatesList} />
      </section>

      {verifying.length > 0 && (
        <section aria-label="待验收" className="mt-5">
          <h3 className="text-base font-semibold text-[var(--text)]">
            待验收 <span className="font-normal tabular-nums text-[var(--faint)]">{verifying.length}</span>
          </h3>
          <div className="mt-1 divide-y divide-[var(--border)]">
            {verifying.slice(0, verifyingList.limit).map((t) => row(t))}
          </div>
          <ListMoreFooter label="待验收" total={verifying.length} list={verifyingList} />
        </section>
      )}

      {stalled.length > 0 && (
        <section aria-label="停滞与可能卡住" className="mt-5">
          <h3 className="text-base font-semibold text-[var(--text)]">
            停滞 / 可能卡住{" "}
            <span className="font-normal tabular-nums text-[var(--faint)]">{stalled.length}</span>
          </h3>
          <p className="mt-0.5 text-[13px] text-[var(--dim)]">
            记着在做、但超过 10 分钟没动静的，按可能卡住算；超 30 分钟是旧记录。
          </p>
          <div className="mt-1 divide-y divide-[var(--border)]">
            {stalled.slice(0, stalledList.limit).map((t) => row(t))}
          </div>
          <ListMoreFooter label="停滞 / 可能卡住" total={stalled.length} list={stalledList} />
        </section>
      )}
    </div>
  );
}
