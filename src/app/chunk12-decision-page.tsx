// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 3542–3816 行。
import { activityText, ageText, ApprovalCards, ContextApprovalCards, ExpandableText, InfraDecisionCard, ListMoreFooter, openGates, orcaDecisionKey, OrcaGateCard, orcaGateDecided, parseTime, Plaque, QuotaAlertCards, type Snapshot, StatusDot, type Task, taskStale, useDecisionsCtx, useListLimit, useNow, usePrefsCtx, waitingDecisionCount, waitingLabel } from "./index";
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


// ---------- phone-first chat surfaces ----------
// On a phone the console reads like a chat: one plain sentence per task,
// decisions as tappable options in the feed, big touch targets, and the
// Orca details (branch / worktree / diff / preview) folded inside each
// card until tapped. Desktop keeps the complex views above.

export function plainTaskSentence(t: Task, now: number): string {
  const ms = parseTime(t.lastActivityAt);
  const ago = ms !== null ? ageText(now - ms) : "";
  if (taskStale(t, now))
    return ms !== null
      ? `记着在做，但最后动静是${ago}，可能卡住了。`
      : "记着在做，但一直没有动静记录，可能卡住了。";
  switch (t.status) {
    case "DONE":
      return "已经做完了。";
    case "RUNNING":
      return ago ? `正在做，最后动静是${ago}。` : "正在做。";
    case "MERGING":
      return "正在把做好的部分合到一起。";
    case "待拍板":
      return "停在这里，等你拍板才能往下走，不算卡住。";
    case "VERIFYING":
      return "做完了，等验收过关。";
    case "BLOCKED":
      return "等汇合，要等前面的事做完，不算卡住。";
    case "READY":
      return "准备好了，还没派出去。";
    case "FAILED":
      return "没做成，需要看看怎么办。";
    case "待补登记":
      return "还差登记，没正式排上。";
    case "停滞/待输入":
      return "停住了，等补充信息。";
    case "CANCELLED":
      return "已经取消了，不再推进。";
  }
}

// Record text is full of codes and file paths. The phone feed shows a
// cleaned reading; the original stays in the detail views.
export function cleanRecordText(text: string): string {
  return text
    // Numbers stay private: seat numbers, record codes and internal
    // workstation codes never reach her screen.
    .replace(/工位\s*\d+/g, "他")
    .replace(/编号\s*[A-Za-z0-9][A-Za-z0-9-]*/g, "这件事")
    .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "这件事")
    .replace(/\b(?:U05|P1|K3)-[A-Za-z0-9-]+\b/g, "这件事")
    .replace(/\bK3\b/g, "表达内核")
    .replace(/\bU05\b/g, "工程")
    .replace(/\bEGI\b/g, "表达智能")
    .replace(/\bFAST\b/g, "")
    .replace(/\s{2,}/g, " ")
    .replace(/^\s*Done[:：]\s*/gim, "已做完：")
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z?/g, "")
    .replace(/\bstatusNote\b/g, "备注")
    .replace(/\bpending\b/gi, "等待中")
    .replace(/\bworker_done\b/g, "交活")
    .replace(/\bfilesModified\b/g, "改过的文件")
    .replace(/[\w@./-]+\.(?:md|json|tsx?|jsx?|css|html|jsonl)\b/g, "一份记录文件")
    .replace(/\b[\w-]+(?:\/[\w.-]+)+\/?/g, "记录文件")
    .replace(/\bwork\/[\w./-]+/g, "记录文件")
    .replace(/\bDONE\b/g, "已做完")
    .replace(/\bREADY\b/g, "准备好待派")
    .replace(/\bBLOCKED\b/g, "等前面的事")
    .replace(/\bRUNNING\b/g, "正在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bMERGING\b/g, "正在合并")
    .replace(/\bFAILED\b/g, "没做成")
    .replace(/\bfeed\b/gi, "记录")
    .replace(/\bAgent\b/g, "干活的人")
    .replace(/\bdiff\b/gi, "改动")
    .replace(/\bworktree\b/gi, "工作间")
    .replace(/\bbranch\b/gi, "分支");
}
export function plainTaskTitle(t: Task): string {
  // 施工09：不许大量「一件事」——标题无信息时从验收/备注/证据真实内容提取，
  // 还没有就「未命名任务」带编号，不虚构。原始名称编号在详情完整保留。
  const cleaned = /[\u4e00-\u9fff]/.test(t.title)
    ? cleanRecordText(t.title)
        .replace(/^[A-Za-z]{1,4}-?\d+[A-Za-z]?\s*[·:：-]\s*/, "")
        .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "")
        .replace(/\bV\d+\b/g, "新版")
        .replace(/^这件事\s+/, "")
        .replace(/\bcomms\b/gi, "通信记录")
        .replace(/\bmodel\b/gi, "模型")
        .trim()
    : "";
  if (cleaned && !/^(一件事|这件事|任务|未命名)$/.test(cleaned)) return cleaned;
  for (const src of [t.acceptance, t.statusNote, t.evidence]) {
    const first = cleanRecordText(src ?? "").split(/[；。\n]/)[0]?.trim();
    if (first && /[\u4e00-\u9fff]/.test(first) && first.length >= 4)
      return first.length > 42 ? `${first.slice(0, 42)}…` : first;
  }
  return `未命名任务${t.id ? ` · ${String(t.id).slice(0, 8)}` : ""}`;
}

export type TaskGroup = "gate" | "running" | "stuck" | "verify" | "blocked" | "waiting" | "done";
export function taskGroup(t: Task, now: number): TaskGroup {
  if (t.status === "待拍板") return "gate";
  if (t.status === "DONE" || t.status === "CANCELLED") return "done";
  if (t.status === "VERIFYING") return "verify";
  if (taskStale(t, now) || t.status === "停滞/待输入" || t.status === "FAILED")
    return "stuck";
  if (t.status === "RUNNING" || t.status === "MERGING") return "running";
  // 刑部审加速前端12条件1：BLOCKED 单列 blocked（卡住了），不再混进
  // waiting 显「还没开始」——阻塞多为已干过等前面的事，与卡面
  // 「等前面的事」一致；waiting 只剩 READY（待派）显「还没开始」，
  // 旧快照的「待补登记」未正式排上、同属还没开始（账本映射不产此态）。
  if (t.status === "BLOCKED") return "blocked";
  return "waiting";
}