// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 3818–4075 行。
import { activityText, Avatar, cleanRecordText, ExpandableText, HomeSubpage, MarkdownText, plainTaskTitle, STATUS_LABEL, type Task, useDecisionsCtx, usePrefsCtx } from "./index";
import { returnFocusFromCollapse, useState } from "./externals";

export function DecisionOptionCard({
  t,
  now,
  chiefName,
  onChoose,
  onUndo,
  onWriteOwn,
  onOpen,
}: {
  t: Task;
  now: number;
  chiefName: string;
  onChoose: (t: Task, option: string) => Promise<void>;
  onUndo: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpen: (t: Task) => void;
}) {
  const { displayName } = usePrefsCtx();
  const { justDecided } = useDecisionsCtx();
  const [sending, setSending] = useState("");
  const [pendingChoice,setPendingChoice]=useState("");
  const [sent, setSent] = useState(justDecided[t.id] ?? "");
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState("");
  const [showDetail, setShowDetail] = useState(false);
  // One tap decides and saves; no second 发送 button to miss.
  const choose = async (option: string) => {
    if (sending || sent) return false;
    setSending(option);
    setError("");
    try {
      await onChoose(t, option);
      setSent(option);
      return true;
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。再点一次。`,
      );
      return false;
    } finally {
      setSending("");
    }
  };
  const undo = async () => {
    if (!sent || undoing) return;
    setUndoing(true);
    setError("");
    try {
      await onUndo(t, sent);
      setSent("");
    } catch (e) {
      setError(
        `撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`,
      );
    } finally {
      setUndoing(false);
    }
  };
  // Approval/question card (Agent HUD design): approve / reject / hold,
  // answer the question inline, or jump back into the conversation.
  // Stored option values stay the recorded ones the refresh reads.
  const options = [
    { value: "就按这个做", label: "批准 · 就按这个做" },
    { value: "先别做", label: "拒绝 · 先别做" },
    { value: "先放着，我再想想", label: "先放着，我再想想" },
  ];
  const [answer, setAnswer] = useState("");
  const [more, setMore] = useState(false);
  // 后果预览：手指碰到/聚焦选项先展开「点了会怎样」，不改变点选流程。
  const [preview, setPreview] = useState("");
  const effectOf = (v: string) =>
    v === "就按这个做"
      ? "点了会怎样：先核对一次，确认后存好并发给总指挥，他按这个接着干。"
      : v === "先别做"
        ? "点了会怎样：先核对一次，确认后这件事停下，他换办法或等指示。"
        : "点了会怎样：先核对一次，确认后先搁置，其他活不受影响，你想好了再定。";
  const quick = options.slice(0, 2);
  const rest = options.slice(2);
  return (
    <div className="decision-card approve-card obs-item bg-[var(--surface)] ring-1 ring-[var(--accent)]">
      <div className="flex items-center gap-2.5">
        <Avatar name={chiefName} chief size={36} />
        <p className="min-w-0 flex-1 text-[15px] font-semibold text-[var(--text)]">
          {t.owner ? `${displayName(t.owner)}在等你定` : "有件事等你定"}
        </p>
        <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
          {activityText(t, now)}
        </span>
      </div>
      <p className="decision-kicker mt-3">{STATUS_LABEL[t.status] ?? t.status}</p>
      <p className="decision-title mt-1 text-[var(--text)]">
        {plainTaskTitle(t)}
      </p>
      {t.acceptance && plainTaskTitle(t) !== cleanRecordText(t.acceptance).split(/[；。]/)[0]?.trim() && (
        <div className="decision-advice mt-3">
          <p className="text-[12px] font-bold tracking-wide text-[var(--accent)]">建议依据 · 要做到什么样</p>
          <div className="mt-1"><ExpandableText text={cleanRecordText(t.acceptance)} /></div>
        </div>
      )}
      {sent ? (
        <div className="mt-3 rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
          <p className="text-[15px] font-medium text-[var(--text)]">
            已定：{sent}。存好了，也发给总指挥了，这张卡马上消失。
          </p>
          <button
            type="button"
            aria-label={`撤销决定：${sent}（${plainTaskTitle(t)}）`}
            disabled={undoing}
            onClick={() => void undo()}
            className="approve-act mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60"
          >
            {undoing ? "撤销中…" : "点错了，撤销"}
          </button>
          {error && (
            <p role="alert" className="mt-2 text-sm text-[var(--red)]">
              {error}
            </p>
          )}
        </div>
      ) : (
        <>
          <div className="mt-3 flex gap-2">
            {quick.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={`决定：${option.label}（${plainTaskTitle(t)}）`}
                disabled={!!sending}
                onClick={() => setPendingChoice(option.value)}
                onFocus={() => setPreview(effectOf(option.value))}
                onMouseEnter={() => setPreview(effectOf(option.value))}
                onTouchStart={() => setPreview(effectOf(option.value))}
                className={`approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
                  sending === option.value
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : option.value === "就按这个做"
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {sending === option.value ? "保存中…" : option.value === "就按这个做" ? "批准" : "先别做"}
              </button>
            ))}
          </div>
          <div className={`approve-consequence ${preview ? "open" : ""}`} aria-live="polite">
            <div className="approve-consequence-inner">
              <p className="text-[13px] leading-5 text-[var(--dim)]">{preview}</p>
            </div>
          </div>
          <button
            type="button"
            aria-expanded={more}
            onClick={(e) => {
              if (more) returnFocusFromCollapse(e.currentTarget);
              setMore((v) => !v);
            }}
            className="mt-1 flex min-h-[48px] w-full items-center justify-start gap-1 text-[14px] font-medium text-[var(--dim)]"
          >
            {more ? "收起" : "其他回答"}
            <span aria-hidden="true" className={`chevron ${more ? "open" : ""}`}>▾</span>
          </button>
          <div className={`approve-expand ${more ? "open" : ""}`} aria-hidden={!more} inert={!more}>
          <div className="approve-expand-inner obs-item space-y-2">
            {rest.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={`决定：${option.label}（${plainTaskTitle(t)}）`}
                disabled={!!sending}
                onClick={() => setPendingChoice(option.value)}
                onFocus={() => setPreview(effectOf(option.value))}
                onMouseEnter={() => setPreview(effectOf(option.value))}
                onTouchStart={() => setPreview(effectOf(option.value))}
                className={`approve-act flex min-h-[56px] w-full items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
                  sending === option.value
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : option.value === "就按这个做"
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {sending === option.value ? `${option.label}（保存中…）` : option.label}
              </button>
            ))}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const v = answer.trim();
                if (!v) return;
                setPendingChoice(`我的回答：${v}`);
              }}
              className="flex gap-1.5"
            >
              <input
                type="text"
                aria-label={`回答提问（${plainTaskTitle(t)}）`}
                placeholder="直接回答这个问题…"
                value={answer}
                onChange={(e) => setAnswer(e.target.value)}
                className="min-h-[52px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
              />
              <button
                type="submit"
                aria-label={`提交回答（${plainTaskTitle(t)}）`}
                disabled={!!sending || !answer.trim()}
                className="approve-act flex min-h-[52px] shrink-0 items-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
              >
                回答
              </button>
            </form>
            <button
              type="button"
              aria-label={`回会话里聊这件事（${plainTaskTitle(t)}）`}
              disabled={!!sending}
              onClick={() => onWriteOwn(t)}
              className="approve-act flex min-h-[56px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-5 py-3 text-center text-[16px] font-medium text-[var(--dim)] ring-1 ring-[var(--border)] disabled:opacity-60"
            >
              回会话里聊这件事…
            </button>
          </div>
          </div>
          {error && (
            <p role="alert" className="mt-2 text-sm text-[var(--red)]">
              {error}
            </p>
          )}
        </>
      )}
      <button
        type="button"
        aria-expanded={showDetail}
        aria-label={`${showDetail ? "收起" : "看看"}这件事的细节：${plainTaskTitle(t)}`}
        onClick={(e) => {
          if (showDetail) returnFocusFromCollapse(e.currentTarget);
          setShowDetail((v) => !v);
        }}
        className="mt-1 flex min-h-[48px] w-full items-center px-1 text-[15px] font-medium text-[var(--dim)] underline-offset-2 hover:underline"
      >
        {showDetail ? "收起细节" : "看细节"}
      </button>
      {pendingChoice && <HomeSubpage title="核对任务决定" nested onClose={()=>{if(!sending)setPendingChoice("")}}><section className="grp p-4 space-y-3"><p className="font-semibold">{plainTaskTitle(t)}</p><p>拟提交：{pendingChoice}</p><p className="wx3-meta">{t.owner?`负责人：${displayName(t.owner)}`:"负责人未记录"}</p>{t.acceptance&&<MarkdownText text={cleanRecordText(t.acceptance)}/>}{t.evidence&&<MarkdownText text={cleanRecordText(t.evidence)}/>}<button type="button" disabled={!!sending||!!sent} className="approve-act min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]" onClick={async()=>{if(await choose(pendingChoice))setPendingChoice("")}}>确认提交决定</button>{error&&<p role="alert">{error}</p>}</section></HomeSubpage>}
      <div className={`approve-expand ${showDetail ? "open" : ""}`} aria-hidden={!showDetail} inert={!showDetail}>
          <div className="approve-expand-inner obs-item space-y-2 border-t border-[var(--border)] pt-3 text-[15px] leading-6 text-[var(--dim)]">
            {t.acceptance && <p>要定的是：{cleanRecordText(t.acceptance)}</p>}
            {t.evidence && <p>已经做到哪了：{cleanRecordText(t.evidence)}</p>}
            <button
              type="button"
              aria-label={`打开完整页：${plainTaskTitle(t)}`}
              onClick={() => onOpen(t)}
              className="approve-act flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              打开完整页
            </button>
          </div>
      </div>
    </div>
  );
}