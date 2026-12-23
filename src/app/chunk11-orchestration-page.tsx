// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 3235–3540 行。
import { BOARD_ORDER, CapBar, ExpandableText, openGates, OrcaSourceLine, plainTaskTitle, Plaque, type Snapshot, STATUS_LABEL, StatusDot, type Task, TaskFields, taskStale, useDecisionsCtx, useNow, usePrefsCtx, waitingLabel } from "./index";
import { useState } from "./externals";

export function OrchestrationPage({
  snap,
  onBot,
  onOpenTask,
  onDecision,
  onFleet,
}: {
  snap: Snapshot;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onDecision: () => void;
  onFleet: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [compare, setCompare] = useState<string[]>([]);
  const done = snap.tasks.filter((t) => t.status === "DONE").length;
  const { hidden: decidedHidden } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const active = snap.tasks.filter((t) =>
    ["RUNNING", "VERIFYING", "MERGING", "READY", "停滞/待输入"].includes(t.status),
  );
  const withDeps = snap.tasks
    .filter((t) => t.dependsOn.length > 0)
    .sort((a, b) => {
      const da = a.status === "DONE" ? 1 : 0;
      const db = b.status === "DONE" ? 1 : 0;
      return da - db || BOARD_ORDER.indexOf(a.status) - BOARD_ORDER.indexOf(b.status);
    });
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  const resolved = withDeps.filter(t => t.status === "DONE" || t.dependsOn.every(id => byId.get(id)?.status === "DONE"));
  const waiting = withDeps.filter(t => !resolved.includes(t));
  const compared = compare
    .map((id) => byId.get(id))
    .filter((t): t is Task => !!t);
  const toggleCompare = (id: string) =>
    setCompare((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id].slice(-4)));

  const dependencyRows = (items: Task[]) => (<div className="wx4-dep-list">
            {items.map((t) => {
              const deps = t.dependsOn.map((d) => byId.get(d)).filter((d): d is Task => !!d);
              const blockers = deps.filter((d) => d.status !== "DONE");
              const doneDeps = deps.filter((d) => d.status === "DONE");
              return (
                <div key={t.id} className={t.status === "DONE" ? "opacity-55" : ""}>
                  <p className="dep-up">先做完这些{doneDeps.length > 0 ? `（已解除 ${doneDeps.length} 条）` : ""}</p>
                  <div className="mt-1.5 space-y-2">
                    {deps.map((dep) => (
                      <button key={dep.id} type="button" onClick={() => onOpenTask(dep)}
                        aria-label={`前置任务 ${plainTaskTitle(dep)}，${STATUS_LABEL[dep.status]}`}
                        className={`dep-node flex min-h-[56px] w-full items-center gap-2.5 text-left ${dep.status === "DONE" ? "done" : "waiting"}`}>
                        <StatusDot status={dep.status} stale={taskStale(dep, now)} />
                        <span className="min-w-0 flex-1 text-[15px] font-semibold leading-5 text-[var(--text)]">{plainTaskTitle(dep)}</span>
                        <span className={`status-word ${dep.status === "DONE" ? "done" : "wait"}`}>{dep.status === "DONE" ? "已解除" : STATUS_LABEL[dep.status]}</span>
                      </button>
                    ))}
                    {deps.length === 0 && <p className="dep-node text-[14px] text-[var(--dim)]">前置还没登记</p>}
                  </div>
                  <div aria-hidden="true" className="dep-link" />
                  <div className="dep-down">
                    <p className="dep-up">等它的</p>
                    <button type="button" onClick={() => onOpenTask(t)}
                      aria-label={`等待中的任务 ${plainTaskTitle(t)}`}
                      className="dep-node mt-1.5 flex min-h-[60px] w-full items-center gap-2.5 text-left">
                      <StatusDot status={t.status} stale={taskStale(t, now)} />
                      <span className="min-w-0 flex-1">
                        <span className="block text-[16px] font-bold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</span>
                        <span className="block text-[13px] leading-5 text-[var(--dim)]">
                          {waitingLabel(t, now)}{blockers.length > 0 && t.status !== "DONE" ? ` · 还差 ${blockers.length} 条线` : t.status === "DONE" ? " · 已做完" : " · 前置已齐"}
                        </span>
                      </span>
                      <span aria-hidden="true" className="text-[var(--faint)]">›</span>
                    </button>
                  </div>
                </div>
              );
            })}
</div>);

  return (
    <div>
      <OrcaSourceLine snap={snap} />
      <div className="wx4-dep-stats">
        <Plaque value={String(snap.tasks.length)} label="全部任务" />
        <Plaque value={String(active.length)} label="进行中" />
        <button type="button" onClick={onDecision} aria-label="打开决策页" className="text-left">
          <Plaque value={String(gates.length)} label="等你拍板" danger={gates.length > 0} />
        </button>
        <Plaque value={`${done}/${snap.tasks.length}`} label="任务完成" />
      </div>
      <div className="mt-3">
        <CapBar shown={done} total={snap.tasks.length} label="个任务已完成" />
      </div>
      <button
        type="button"
        onClick={onFleet}
        className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
      >
        所有人全景（所有人 · 任务 · 往来）
      </button>

      <section aria-label="依赖关系" className="mt-5">
        <h3 className="text-base font-semibold text-[var(--text)]">
          谁在等谁{" "}
          <span className="font-normal tabular-nums text-[var(--faint)]">{waiting.length} 件正在等待</span>
        </h3>
        {withDeps.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">现在没有谁在等谁。</p>
        ) : (
          <div className="space-y-3 mt-3">
            {waiting.length ? dependencyRows(waiting) : <p className="text-sm text-[var(--dim)]">目前没有未解除的依赖。</p>}
            {resolved.length > 0 && <details className="grp wx4-disclosure"><summary className="px-3">已解除或完成的依赖（{resolved.length}）<span aria-hidden="true">›</span></summary><div className="px-3 pb-3">{dependencyRows(resolved)}</div></details>}

          </div>
        )}
      </section>

      <details className="fold grp mt-5" aria-label="对比几件在做的事">
        <summary className="fold-head">对比几件在做的事</summary>
        <div className="px-4 pb-4">
        <h3 className="text-base font-semibold text-[var(--text)]">
          
          <span className="font-normal tabular-nums text-[var(--faint)]">
            进行中 {active.length} · 已选 {compared.length}/4
          </span>
        </h3>
        {active.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">现在没有进行中的任务。</p>
        ) : (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {active.map((t) => (
              <button
                key={t.id}
                type="button"
                aria-pressed={compare.includes(t.id)}
                aria-label={`对照 ${plainTaskTitle(t)}`}
                onClick={() => toggleCompare(t.id)}
                className={`flex min-h-[48px] max-w-full items-center gap-1.5 rounded-full px-3 py-1.5 text-left text-sm font-medium leading-5 ${
                  compare.includes(t.id)
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                <StatusDot status={t.status} stale={taskStale(t, now)} />
                <span className="min-w-0 break-words">{plainTaskTitle(t)}</span>
                {waitingLabel(t, now)}
              </button>
            ))}
          </div>
        )}
        {compared.length >= 2 ? (
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {compared.map((t) => (
              <div key={t.id} className="rounded-2xl bg-[var(--surface-alt)] p-3.5">
                <p className="flex flex-wrap items-center gap-2">
                  <StatusDot status={t.status} stale={taskStale(t, now)} />
                  <button
                    type="button"
                    onClick={() => onOpenTask(t)}
                    className="text-left text-[15px] font-semibold text-[var(--text)] hover:underline"
                  >
                    {plainTaskTitle(t)}
                  </button>
                  <span className="text-[13px] text-[var(--dim)]">{waitingLabel(t, now)}</span>
                </p>
                {t.owner && (
                  <p className="mt-1 text-[13px] text-[var(--dim)]">
                    负责{" "}
                    <button type="button" onClick={() => onBot(t.owner)} className="font-medium text-[var(--text)] hover:underline">
                      {displayName(t.owner)}
                    </button>
                  </p>
                )}
                <div className="mt-2">
                  <TaskFields t={t} now={now} />
                </div>
                {t.evidence && (
                  <div className="mt-2">
                    <p className="text-[15px] font-medium text-[var(--text)]">已经交出的</p>
                    <ExpandableText text={t.evidence} />
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : (
          active.length > 0 && <p className="py-2 text-sm text-[var(--faint)]">选两个以上任务并排对照。</p>
        )}
        </div>
      </details>
    </div>
  );
}
