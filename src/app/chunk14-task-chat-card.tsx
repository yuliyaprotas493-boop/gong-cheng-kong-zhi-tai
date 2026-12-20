// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 4077–4450 行。
import { ageText, ApprovedTabs, cleanRecordText, clockText, DecidedRow, ExpandableText, HomeSubpage, LINES, ListMoreFooter, orcaAltKey, orcaDecisionKey, orcaGateDecided, parseTime, plainTaskSentence, plainTaskTitle, type Snapshot, STATUS_LABEL, StatusDot, type Task, taskStale, TOP_CARD_INITIAL, useDecisionsCtx, useListLimit } from "./index";
import { returnFocusFromCollapse, useEffect, useState } from "./externals";

export function TaskChatCard({
  snap,
  t,
  now,
  decided,
  onOpen,
  onTalk,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  decided?: boolean;
  onOpen: (t: Task) => void;
  onTalk: (t: Task) => void;
}) {
  const [open, setOpen] = useState(false);
  const stale = taskStale(t, now);
  const notConnected = "暂无";
  const detailRows: { label: string; value: string }[] = [
    { label: "谁在做", value: t.owner || "还没定" },
    ...(t.dependsOn.length > 0
      ? [
          {
            label: "等谁先做完",
            value: t.dependsOn
              .map((id) => snap.tasks.find((x) => x.id === id)?.title || id)
              .join("、"),
          },
        ]
      : []),
    ...(t.acceptance ? [{ label: "要做到什么样", value: cleanRecordText(t.acceptance) }] : []),
    ...(t.evidence ? [{ label: "已经交出的", value: cleanRecordText(t.evidence) }] : []),
    ...(t.statusNote ? [{ label: "备注", value: cleanRecordText(t.statusNote) }] : []),
    { label: "代码分支", value: t.branch || notConnected },
    { label: "单独的工作间", value: t.worktree || notConnected },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? t.filesModified.join("、")
          : notConnected,
    },
    { label: "改动大概", value: t.diffSummary || notConnected },
    { label: "预览", value: t.previewUrl || notConnected },
    {
      label: "哪条线",
      value:
        LINES.find((l) => l.id === t.line)?.name ??
        "还没按线路登记",
    },
  ].filter((r) => r.value !== notConnected);
  // Compact row: title + one plain sentence + last activity. Owner,
  // branch, worktree, notes and the raw record live in the tap-open
  // detail, so a screen holds ten-plus tasks.
  const lastMs = parseTime(t.lastActivityAt);
  return (
    <div className="obs-item px-5">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "看看"}细节：${plainTaskTitle(t)}`}
        onClick={(e) => {
          if (open) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[68px] w-full items-center gap-3 py-3 text-left"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
            {plainTaskTitle(t)}
          </span>
          <span className="block truncate text-sm leading-5 text-[var(--dim)]">
            {decided
              ? "你已经定了，等总指挥往下派。"
              : plainTaskSentence(t, now)}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span
            className={`block rounded-full px-2 py-0.5 text-xs font-medium ${
              (t.status === "待拍板" && !decided) || stale
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            {decided ? "已定" : stale ? "可能卡住" : STATUS_LABEL[t.status]}
          </span>
          {lastMs !== null && (
            <span className="mt-0.5 block text-xs tabular-nums text-[var(--faint)]">
              {ageText(now - lastMs)}
            </span>
          )}
        </span>
        <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}>
          ▾
        </span>
      </button>
      {open && (
        <div data-collapse-panel className="obs-item space-y-2 border-t border-[var(--border)] pb-4 pt-3">
          {detailRows.map((r) => (
            <p key={r.label} className="text-[15px] leading-6">
              <span className="text-[var(--faint)]">{r.label}：</span>
              <span className="break-words text-[var(--text)]">{r.value}</span>
            </p>
          ))}
          {!snap.orca.connected && (
            <p className="text-sm leading-6 text-[var(--dim)]">
              分支、工作间、改动暂无记录。
            </p>
          )}
          <div className="flex gap-2 pt-1">
            <button
              type="button"
              aria-label={`问总指挥这件事：${plainTaskTitle(t)}`}
              onClick={() => onTalk(t)}
              className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-3 py-2 text-sm font-semibold text-[var(--accent)]"
            >
              问总指挥
            </button>
            <button
              type="button"
              aria-label={`打开完整页：${plainTaskTitle(t)}`}
              onClick={() => onOpen(t)}
              className="flex min-h-[48px] flex-1 items-center justify-center rounded-xl bg-[var(--surface-alt)] px-3 py-2 text-sm font-medium text-[var(--text)]"
            >
              打开完整页
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------- Orca in the chat feed ----------
// Orca's own tasks as chat cards: status in plain words, branch and
// worktree, files it changed, and its report folded to a summary.
// Values are Orca's recorded ones; absent stays absent.
export type OrcaTask = Snapshot["orca"]["tasks"][number];
export type OrcaGate = Snapshot["orca"]["gates"][number];

export const ORCA_STATUS_LABEL: Record<string, string> = {
  completed: "已做完",
  succeeded: "已做完",
  running: "正在做",
  dispatched: "已派出去",
  pending: "还没开始",
  queued: "排队等着",
  failed: "没做成",
  cancelled: "已取消",
  blocked: "卡住了",
};
export const orcaStatusLabel = (s: string) =>
  ORCA_STATUS_LABEL[s] ??
  (s ? `状态没认出来（Orca 记的是 ${s}）` : "状态未记录");

export function OrcaTaskCard({ t }: { t: OrcaTask }) {
  const [open, setOpen] = useState(false); const [tab,setTab]=useState("task"); const [filter,setFilter]=useState("");
  const filteredFiles = t.filesModified.filter(f=>f.toLowerCase().includes(filter.toLowerCase()));
  const fileList = useListLimit(filteredFiles.length, TOP_CARD_INITIAL);
  // 筛选一变复位展开态，不沿用旧筛选的展开件数（加速前端26）。
  const resetFiles = fileList.reset;
  useEffect(() => { resetFiles(); }, [filter, resetFiles]);
  const done = t.status === "completed" || t.outcome === "succeeded";
  return (
    <div className="obs-item rounded-[24px] bg-[var(--surface)] px-4 py-3">
      <div className="flex items-start gap-2.5">
        <span className="mt-2">
          <span
            aria-hidden="true"
            className={`block h-2 w-2 rounded-full ${done ? "" : "live-dot"}`}
            style={{ background: done ? "var(--faint)" : "var(--green)" }}
          />
        </span>
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 text-[15px] font-semibold leading-5 text-[var(--text)]">
            {t.title || "Orca 里的活"}
          </p>
          <p className="mt-0.5 text-sm leading-5 text-[var(--dim)]">
            {orcaStatusLabel(t.outcome || t.status)}
            {t.completedAt ? ` · ${clockText(t.completedAt)} 交的活` : ""}
            {t.updatedAt && !t.completedAt ? ` · 最后动静 ${clockText(t.updatedAt)}` : ""}
          </p>
        </div>
        <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] font-medium text-[var(--dim)]">
          Orca
        </span>
      </div>
      {(t.subject || t.branch || t.worktree || t.spec || t.body || t.diffText || t.filesModified.length > 0) && (
        <>
          <button
            type="button"
            aria-expanded={open}
            aria-label={`${open ? "收起" : "看看"} Orca 这件活的细节：${t.title}`}
            onClick={() => setOpen((v) => !v)}
            className="mt-2 flex min-h-[44px] w-full items-center justify-center rounded-xl bg-[var(--surface-alt)] px-3 py-2 text-sm font-medium text-[var(--text)]"
          >
            {open ? "收起细节" : "看看细节（派的活和回报）"}
          </button>
          {open && (
            <HomeSubpage title={t.title||"Orca 任务详情"} nested onClose={()=>setOpen(false)}><ApprovedTabs label="Orca 任务详情分类" value={tab} onChange={setTab} items={[{id:"task",label:"任务"},{id:"files",label:"文件"},{id:"diff",label:"差异"}]}/><div className="grp p-4 space-y-3">{tab==="task"&&<>
      {t.subject && (
        <div className="mt-2.5">
          <ExpandableText text={cleanRecordText(t.subject)} />
        </div>
      )}
      {(t.branch || t.worktree) && (
        <p className="mt-2 break-words text-sm leading-6 text-[var(--dim)]">
          {t.branch && (
            <>
              分支 <span className="font-medium text-[var(--text)]">{t.branch}</span>
            </>
          )}
          {t.branch && t.worktree ? " · " : ""}
          {t.worktree && <>单独的工作间 {t.worktree}</>}
        </p>
      )}
      </>}{tab==="files"&&<>
      <input aria-label="筛选改动文件" placeholder="搜索文件名" value={filter} onChange={e=>setFilter(e.target.value)} className="w-full min-h-[44px] bg-[var(--surface-alt)] rounded-lg px-3"/>
      <p className="wx3-meta">{filteredFiles.length} / {t.filesModified.length} 个文件</p>
      {t.filesModified.length > 0 && (
        <div className="mt-2.5">
          <p className="text-sm font-medium text-[var(--dim)]">
            改过的文件（{t.filesModified.length}）
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {filteredFiles.slice(0, fileList.limit).map((f) => (
              <span
                key={f}
                className="max-w-full break-all rounded-lg bg-[var(--surface-alt)] px-2.5 py-1.5 text-[13px] leading-5 text-[var(--text)]"
              >
                {f}
              </span>
            ))}
          </div>
          <ListMoreFooter label="改过的文件" total={filteredFiles.length} list={fileList} />
        </div>
      )}
              </>}{tab==="task"&&<>{t.spec && (
                <div>
                  <p className="text-sm font-medium text-[var(--faint)]">派给它的活</p>
                  <ExpandableText text={cleanRecordText(t.spec)} />
                </div>
              )}
              {t.body && (
                <div>
                  <p className="text-sm font-medium text-[var(--faint)]">它的回报</p>
                  <ExpandableText text={cleanRecordText(t.body)} />
                </div>
              )}
              </>}{tab==="diff"&&<div>
                <p className="text-sm font-medium text-[var(--faint)]">
                  改动（diff）
                </p>
                {t.diffText ? (
                  <pre className="thin-scroll mt-1.5 overflow-auto rounded-xl bg-[var(--surface-alt)] p-3 text-[13px] leading-5 text-[var(--text)]">
                    {t.diffText}
                  </pre>
                ) : (
                  <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
                    工作间里现在没有没提交的改动，或者改动读不到。
                  </p>
                )}
              </div>}</div></HomeSubpage>
          )}
        </>
      )}
    </div>
  );
}

export function OrcaGateCard({ gate }: { gate: OrcaGate }) {
  const { hidden, justDecided, decide, undo } = useDecisionsCtx();
  const key = orcaDecisionKey(gate.id);
  const [sending, setSending] = useState("");
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  if (!chosen && orcaGateDecided(gate, hidden)) return null;
  const choose = async (option: string) => {
    if (sending || chosen) return;
    setSending(option);
    setError("");
    try {
      await decide({
        key,
        title: gate.question.slice(0, 200),
        option,
        messageText: `【Orca 等我定的事】${gate.question} 我的决定：${option}`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending("");
    }
  };
  return (
    <div className="obs-item rounded-[24px] bg-[var(--surface)] ring-1 ring-[var(--accent)] px-4 py-3">
      <p className="text-[15px] font-semibold text-[var(--text)]">
        Orca 里有件事等你定
      </p>
      <div className="mt-1.5">
        <ExpandableText text={gate.question} />
      </div>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              altKeys: [orcaAltKey(gate.question)],
              title: gate.question.slice(0, 200),
              option: chosen,
              messageText: `【Orca 等我定的事】${gate.question} 刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <div className="mt-3 space-y-2">
          {(gate.options.length > 0 ? gate.options : ["就按这个做", "先别做"]).map(
            (option) => (
              <button
                key={option}
                type="button"
                aria-label={`决定：${option}`}
                disabled={!!sending}
                onClick={() => void choose(option)}
                className="flex min-h-[52px] w-full items-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-left text-base font-medium text-[var(--text)] disabled:opacity-60"
              >
                {sending === option ? `${option}（保存中…）` : option}
              </button>
            ),
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

// ---------- sessions-live / cost-live 真数据上屏 ----------
// 直读数据目录的 sessions-live.json 与 cost-live.json（服务端合并
// 进快照）。没读到就明说还没读到，不显假数；数据时刻常显，超 30
// 分钟明标已过期。编号（sessionId 等）服务端已丢弃，不露给我。
export const SESSION_AGENT_LABEL: Record<string, string> = {
  "claude-code": "Claude Code",
  qoder: "Qoder",
  "qoder-cn": "Qoder CN",
  codex: "Codex",
  opencode: "OpenCode",
  zcode: "ZCode",
  "muse-activity": "Muse",
  muse: "Muse",
  gemini: "Gemini CLI",
};
export const sessionAgentLabel = (a: string) => SESSION_AGENT_LABEL[a] ?? a;
export const sessionStateLabel = (s: string) =>
  s === "running" || s === "active"
    ? "在干"
    : s === "unverified"
      ? "可能卡住"
    : s === "waiting"
      ? "等你"
      : s === "idle"
        ? "闲着"
        : s === "error"
          ? "出错了"
          : s || "状态未记录";