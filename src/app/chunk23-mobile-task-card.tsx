// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 7186–7452 行。
import { ageText, type Bot, cleanRecordText, ExpandableText, HomeSubpage, parseTime, plainTaskTitle, RouteLine, type Snapshot, STATUS_LABEL, StatusDot, type Task, type TaskBucket, taskStale, usePrefsCtx } from "./index";
import { type LensMode, plainTaskStory, returnFocusFromCollapse, useState } from "./externals";

export function MobileTaskCard({
  snap,
  t,
  now,
  bucket,
  decided,
  bots,
  onOpen,
  onTalk,
  onGoDecision,
  onComposeTask,
  onChooseDecision,
  onUndoDecision,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  bucket: TaskBucket;
  decided?: boolean;
  bots: Bot[];
  onOpen: (t: Task) => void;
  onTalk: (t: Task) => void;
  onGoDecision: () => void;
  onComposeTask: (t: Task, verb: string) => void;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
}) {
  const { displayName } = usePrefsCtx();
  const [open, setOpen] = useState(false);
  // 新增交互（原 UI 不动）：详情内直接拍板（两步确认+可撤销）、
  // 分配条换人派（选人→确认→发给总指挥派，不冒充直接改账本）。
  const [pendingChoice, setPendingChoice] = useState("");
  const [sentChoice, setSentChoice] = useState("");
  const [choiceBusy, setChoiceBusy] = useState(false);
  const [choiceError, setChoiceError] = useState("");
  const [assignOpen, setAssignOpen] = useState(false);
  const [pendingAssignee, setPendingAssignee] = useState("");
  const [assigneeQuery, setAssigneeQuery] = useState("");
  const assigneeSearch = assigneeQuery.trim().toLocaleLowerCase();
  const assigneeCandidates = bots.filter((b) =>
    b.name !== t.owner &&
    (!assigneeSearch || [displayName(b.name), b.name, b.fn].some((value) => value.toLocaleLowerCase().includes(assigneeSearch)))
  );
  const stages: { id: TaskBucket; label: string }[] = [
    { id: "gate", label: "待我定" },
    { id: "waiting", label: "还没开始" },
    { id: "blocked", label: "卡住了" },
    { id: "doing", label: "进行中" },
    { id: "verify", label: "等验收" },
    { id: "done", label: "已完成" },
  ];
  const stageIdx = stages.findIndex((s) => s.id === bucket);
  const submitChoice = async () => {
    if (!pendingChoice || choiceBusy) return;
    setChoiceBusy(true);
    setChoiceError("");
    try {
      await onChooseDecision(t, pendingChoice);
      setSentChoice(pendingChoice);
      setPendingChoice("");
    } catch (e) {
      setChoiceError(`没存上：${e instanceof Error ? e.message : "网络或服务异常"}。决定还没生效，再点一次。`);
    } finally {
      setChoiceBusy(false);
    }
  };
  const undoChoice = async () => {
    if (!sentChoice || choiceBusy) return;
    setChoiceBusy(true);
    setChoiceError("");
    try {
      await onUndoDecision(t, sentChoice);
      setSentChoice("");
    } catch (e) {
      setChoiceError(`撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`);
    } finally {
      setChoiceBusy(false);
    }
  };
  const stale = taskStale(t, now);
  const lastMs = parseTime(t.lastActivityAt);
  const statusWord = decided
    ? "你已定"
    : stale
      ? "可能卡住"
      : STATUS_LABEL[t.status];
  // 主路由会先退掉 HomeSubpage 的历史项并卸载抽屉，避免提前关闭造成双重返回。
  const openFullPage = { label: "打开完整页", run: () => onOpen(t), preserveSubpage: true };
  const actions: { label: string; run: () => void; primary?: boolean; preserveSubpage?: boolean }[] =
    bucket === "gate"
      ? [
          { label: "去拍板", run: onGoDecision, primary: true },
          openFullPage,
        ]
      : bucket === "doing"
        ? [
            {
              label: "催办",
              run: () => onComposeTask(t, "催一下这件的进度，现在到哪了、卡在哪？"),
              primary: true,
            },
            { label: "问总指挥", run: () => onTalk(t) },
            openFullPage,
          ]
        : bucket === "verify"
          ? [
              {
                label: "验收",
                run: () =>
                  onComposeTask(t, "这件交上来了，验收一下：做到什么样算过、证据够不够？"),
                primary: true,
              },
              openFullPage,
            ]
          : bucket === "blocked"
            ? [
                {
                  label: "问卡在哪",
                  run: () => onComposeTask(t, "这件卡住了、等前面的事，现在卡在哪、要等谁、谁来解？"),
                  primary: true,
                },
                openFullPage,
              ]
            : bucket === "waiting"
            ? [
                {
                  label: "派活",
                  run: () => onComposeTask(t, "把这件派出去做，派给谁、什么时候交？"),
                  primary: true,
                },
                openFullPage,
              ]
            : [openFullPage];
  return (
    <article className="task-card compact-task-row">
      <button
        type="button"
        aria-haspopup="dialog"
        aria-label={`查看任务：${plainTaskTitle(t)}`}
        onClick={() => setOpen(true)}
        className="compact-task-trigger"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="task-row-title compact-task-title line-clamp-2">{plainTaskTitle(t)}</span>
        <span className="task-row-meta compact-task-meta">{t.owner ? displayName(t.owner) : "统筹在派"}{lastMs !== null ? ` · ${ageText(now - lastMs)}` : ""}</span>
        <span className={`status-word compact-task-status ${/没做成|失败|驳回/.test(statusWord) ? "fail" : bucket === "gate" || bucket === "blocked" || stale || /停住|等待|待/.test(statusWord) ? "wait" : bucket === "doing" ? "run" : bucket === "done" ? "done" : ""}`}>{statusWord}</span>
        <span
          aria-hidden="true"
          className="shrink-0 text-[var(--faint)]"
        >
          ›
        </span>
      </button>
      {open && (
        <HomeSubpage title={plainTaskTitle(t)} onClose={() => setOpen(false)}>
        <div className="grp px-4 py-3 space-y-2"><p className="text-[16px] font-semibold break-words">{plainTaskTitle(t)}</p><p className="text-sm text-[var(--dim)]">{t.owner ? displayName(t.owner) : "统筹在派"} · {statusWord}</p></div>
        <div className="grp compact-task-body px-4 py-3">
          {(() => { const story = plainTaskStory({ title: plainTaskTitle(t), ownerCn: t.owner ? displayName(t.owner) : "", status: t.status, statusWord, stale, acceptance: t.acceptance ? cleanRecordText(t.acceptance) : "", evidence: t.evidence ? cleanRecordText(t.evidence) : "", statusNote: t.statusNote ? cleanRecordText(t.statusNote) : "", decided }); return (
          <div className="space-y-1 text-[15px] leading-6">
            <p className="text-[var(--dim)]">{story.cause}</p>
            <p className="text-[var(--text)]">{story.progress}</p>
            <p className={story.hers ? "font-semibold text-[var(--accent)]" : "text-[var(--dim)]"}>{story.decision}</p>
          </div> ); })()}
          <div aria-label={`现在到哪一步：${stages[stageIdx]?.label ?? statusWord}`} className="flex items-center gap-1 pt-1">
            {stages.map((s, i) => (
              <span key={s.id} className="flex min-w-0 flex-1 flex-col items-center gap-1">
                <span aria-hidden="true" className="h-1.5 w-full rounded-full" style={{ background: i <= stageIdx ? "var(--accent)" : "var(--surface-alt)" }} />
                <span className={`whitespace-nowrap text-[11px] leading-4 ${i === stageIdx ? "font-bold text-[var(--accent)]" : "text-[var(--faint)]"}`}>{s.label}</span>
              </span>
            ))}
          </div>
          <div className="rounded-2xl bg-[var(--surface-alt)] px-3.5 py-3">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[14px] leading-6">
              <span className="text-[var(--dim)]">负责</span>
              <b className="text-[var(--text)]">{t.owner ? displayName(t.owner) : "还没派人"}</b>
              {t.reviewer && <><span aria-hidden="true" className="text-[var(--faint)]">→</span><span className="text-[var(--dim)]">验收</span><b className="text-[var(--text)]">{displayName(t.reviewer)}</b></>}
              <button type="button" aria-expanded={assignOpen} aria-label={`${t.owner ? "换人派" : "派给谁"}：${plainTaskTitle(t)}`} onClick={(e) => { if (assignOpen) returnFocusFromCollapse(e.currentTarget); setAssignOpen((v) => !v); setPendingAssignee(""); setAssigneeQuery(""); }} className="ml-auto flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[14px] font-medium text-[var(--text)]">
                {assignOpen ? "收起" : t.owner ? "换人派" : "派给谁"}
              </button>
            </div>
            {assignOpen && (
              <div data-collapse-panel className="mt-1">
                <div role="group" aria-label="选派给谁">
                  <input type="search" autoComplete="off" aria-label="搜索负责人" placeholder="按姓名或岗位搜索" value={assigneeQuery} onChange={(e) => setAssigneeQuery(e.target.value)} className="min-h-[48px] w-full rounded-xl border border-[var(--line)] bg-[var(--surface)] px-4 text-[14px] text-[var(--text)]" />
                  <div role="group" aria-label="匹配的负责人" className="mt-2 flex max-h-56 flex-wrap content-start gap-2 overflow-y-auto overscroll-contain pr-1">
                    {assigneeCandidates.map((b) => (
                      <button key={b.name} type="button" aria-pressed={pendingAssignee === b.name} aria-label={`拟派给${displayName(b.name)}${b.fn ? `，${b.fn}` : ""}${b.running ? "，正在干" : b.stale ? "，可能卡住" : ""}`} onClick={() => setPendingAssignee(b.name)} className={`flex min-h-[48px] items-center gap-1.5 rounded-full px-4 py-2 text-[14px] font-medium ${pendingAssignee === b.name ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text)]"}`}>
                        <span aria-hidden="true" style={{ color: b.running ? "var(--green, #2e9e5b)" : b.stale ? "var(--amber, #c98a1b)" : "var(--faint)" }}>●</span>
                        {displayName(b.name)}{b.fn ? <span className="text-[12px] opacity-70">{b.fn}</span> : null}
                      </button>
                    ))}
                    {assigneeCandidates.length === 0 && <p role="status" className="py-3 text-[14px] text-[var(--dim)]">没有匹配的负责人</p>}
                  </div>
                  <button type="button" aria-pressed={pendingAssignee === "__chief__"} aria-label="交给负责人定派给谁" onClick={() => setPendingAssignee("__chief__")} className={`flex min-h-[48px] items-center rounded-full px-4 py-2 text-[14px] font-medium ${pendingAssignee === "__chief__" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text)]"}`}>交给负责人定</button>
                </div>
                {pendingAssignee && (
                  <button type="button" aria-label={pendingAssignee === "__chief__" ? "确认：交给负责人定派给谁" : `确认派给${displayName(pendingAssignee)}`} onClick={() => { setOpen(false); onComposeTask(t, pendingAssignee === "__chief__" ? "这件派给谁由负责人定，定了告诉我派给了谁、什么时候交。" : `把这件${t.owner ? `从${displayName(t.owner)}改派` : "派"}给${displayName(pendingAssignee)}，交接清楚：做到什么样、什么时候交，派完回我一句。`); }} className="mt-2 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-medium text-[var(--on-accent)]">
                    {pendingAssignee === "__chief__" ? "确认：交给负责人定" : `确认派给${displayName(pendingAssignee)}`}
                  </button>
                )}
                <p className="mt-1.5 text-[12px] leading-5 text-[var(--faint)]">确认后发给总指挥去派，派完负责人才会变。</p>
              </div>
            )}
          </div>
          {bucket === "gate" && !decided && (
            <div aria-label="直接拍板" className="rounded-2xl ring-1 ring-[var(--accent)] px-3.5 py-3">
              {sentChoice ? (
                <>
                  <p className="text-[15px] font-medium text-[var(--text)]">已定：{sentChoice}。存好了，也发给总指挥了。</p>
                  <button type="button" disabled={choiceBusy} aria-label={`撤销决定：${sentChoice}（${plainTaskTitle(t)}）`} onClick={() => void undoChoice()} className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60">{choiceBusy ? "撤销中…" : "点错了，撤销"}</button>
                </>
              ) : pendingChoice ? (
                <>
                  <p className="text-[15px] font-medium text-[var(--text)]">拟提交：{pendingChoice}。点了确认才生效。</p>
                  <div className="mt-2 flex gap-2">
                    <button type="button" disabled={choiceBusy} aria-label={`确认提交决定：${pendingChoice}`} onClick={() => void submitChoice()} className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-medium text-[var(--on-accent)] disabled:opacity-60">{choiceBusy ? "保存中…" : "确认提交"}</button>
                    <button type="button" disabled={choiceBusy} aria-label="再想想，先不提交" onClick={() => setPendingChoice("")} className="flex min-h-[52px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-[16px] font-medium text-[var(--text)] disabled:opacity-60">再想想</button>
                  </div>
                </>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {[{ value: "就按这个做", label: "批准 · 就按这个做" }, { value: "先别做", label: "先别做" }, { value: "先放着，我再想想", label: "先放着" }, { value: "交给负责人定", label: "交给负责人定" }].map((o) => (
                    <button key={o.value} type="button" aria-label={`决定：${o.label}（${plainTaskTitle(t)}）`} onClick={() => setPendingChoice(o.value)} className={`flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full px-4 py-3 text-[15px] font-medium ${o.value === "就按这个做" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}>{o.label}</button>
                  ))}
                </div>
              )}
              {choiceError && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{choiceError}</p>}
            </div>
          )}
          <details className="compact-detail"><summary>派发与模型规则</summary><RouteLine snap={snap} t={t} /></details>
          {t.acceptance && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">要做什么 · 目标</p>
              <ExpandableText text={cleanRecordText(t.acceptance)} />
            </div>
          )}
          {t.evidence && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">完成了什么</p>
              <ExpandableText text={cleanRecordText(t.evidence)} />
            </div>
          )}
          {t.statusNote && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">备注</p>
              <ExpandableText text={cleanRecordText(t.statusNote)} />
            </div>
          )}
          {t.reviewer && (
            <p className="text-[14px] leading-6 text-[var(--dim)]">
              验收人：{displayName(t.reviewer)}
            </p>
          )}
          <div className="compact-actions">
            {actions.map((a) => (
              <button
                key={a.label}
                type="button"
                aria-label={`${a.label}：${plainTaskTitle(t)}`}
                onClick={() => { if (!a.preserveSubpage) setOpen(false); a.run(); }}
                className={`compact-action ${
                  a.primary
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {a.label}
              </button>
            ))}
          </div>
        </div>
        </HomeSubpage>
      )}
    </article>
  );
}

export const mobileTaskListState:{bucket:TaskBucket|"all";query:string;caps:Record<string,number>;owner:string}={bucket:"all",query:"",caps:{},owner:""};
