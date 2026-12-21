// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 3012–3233 行。
import { activityText, Avatar, cleanRecordText, clockText, ExpandableText, Icon, ICON, plainTaskSentence, plainTaskTitle, type Snapshot, STATUS_LABEL, type Task, TaskFields, taskStale, useNow, usePrefsCtx } from "./index";
import { useMemo, useState } from "./externals";

export function TaskDetail({
  snap,
  task,
  onBot,
  onOpenTask,
  onBack,
  onDecide,
  onAnnotate,
  onTalk,
}: {
  snap: Snapshot;
  task: Task;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onBack: () => void;
  onDecide: (t: Task) => void;
  onAnnotate: (t: Task, file: string, text: string) => void;
  onTalk: (t: Task) => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [annotateFile, setAnnotateFile] = useState("");
  const [annotateText, setAnnotateText] = useState("");
  const [annotateError, setAnnotateError] = useState("");
  const t = task;
  const stale = taskStale(t, now);
  const related = useMemo(
    () => snap.messages.filter((m) => m.taskId === t.id),
    [snap.messages, t.id],
  );
  const ownerAgent = snap.agents.find((a) => a.legion === t.owner);
  const sendAnnotate = () => {
    const text = annotateText.trim();
    if (!text) {
      setAnnotateError("先写要改的地方再发。");
      return;
    }
    setAnnotateError("");
    onAnnotate(t, annotateFile, text);
  };

  const waitingYou = t.status === "待拍板";
  const fileBtn = (f: string) => (
    <button
      type="button"
      aria-pressed={annotateFile === f}
      onClick={() => setAnnotateFile(annotateFile === f ? "" : f)}
      className={`inline-flex min-h-[44px] shrink-0 items-center rounded-full px-3 py-1 text-[13px] ${
        annotateFile === f ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
      }`}
    >
      {annotateFile === f ? "已选" : "说这个"}
    </button>
  );
  return (
    <div className="moment">
      <button
        type="button"
        aria-label="返回上一页"
        onClick={onBack}
        className="max-md:hidden flex min-h-[44px] items-center gap-1 rounded-full px-2 text-[15px] text-[var(--dim)]"
      >
        <Icon d={ICON.back} size={18} />
        返回
      </button>

      {/* 帖子：谁、什么事、要你做什么 */}
      <article className="moment-post">
        <div className="flex items-start gap-3">
          <button type="button" aria-label={`打开 ${displayName(t.owner || "总指挥")} 的对话`} onClick={() => t.owner && onBot(t.owner)} className="shrink-0">
            <Avatar name={t.owner || "总指挥"} size={42} />
          </button>
          <div className="min-w-0 flex-1">
            <p className="flex items-baseline gap-2">
              <button type="button" onClick={() => t.owner && onBot(t.owner)} className="text-[15px] font-semibold text-[var(--text)]">
                {t.owner ? displayName(t.owner) : "还没人负责"}
              </button>
              <span className="text-[12px] text-[var(--faint)]">{activityText(t, now)}</span>
            </p>
            <h2 className="mt-1 break-words text-[17px] font-semibold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</h2>
            <p className={`mt-1 text-[14px] leading-6 ${waitingYou || stale ? "text-[var(--text)]" : "text-[var(--dim)]"}`}>
              {waitingYou ? "要你拍板：同意就按这个做，不同意就先停。" : plainTaskSentence(t, now)}
            </p>
            {t.acceptance && (
              <div className="mt-1.5 text-[14px]">
                <ExpandableText text={cleanRecordText(t.acceptance)} />
              </div>
            )}
            {t.previewUrl && (
              <a href={t.previewUrl} target="_blank" rel="noreferrer" className="moment-link">
                <Icon d={ICON.chevRight} size={16} />
                打开预览看效果
              </a>
            )}
            {t.dependsOn.length > 0 && (
              <p className="mt-2 flex flex-wrap items-center gap-1.5 text-[13px] text-[var(--dim)]">
                先等：
                {t.dependsOn.map((d) => {
                  const dep = snap.tasks.find((x) => x.id === d);
                  return (
                    <button
                      key={d}
                      type="button"
                      disabled={!dep}
                      title={!dep ? "这件前置的事还没登记，暂时打不开" : undefined}
                      onClick={() => dep && onOpenTask(dep)}
                      className="inline-flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] text-[var(--text)]"
                    >
                      {dep ? `${plainTaskTitle(dep)} · ${STATUS_LABEL[dep.status]}` : "还没登记的事"}
                    </button>
                  );
                })}
              </p>
            )}
            <div className="mt-3 flex gap-2">
              {waitingYou && (
                <button
                  type="button"
                  onClick={() => onDecide(t)}
                  className="flex min-h-[44px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 text-[15px] font-semibold text-[var(--on-accent)]"
                >
                  我来定
                </button>
              )}
              <button
                type="button"
                onClick={() => onTalk(t)}
                className="flex min-h-[44px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 text-[15px] font-medium text-[var(--text)]"
              >
                问总指挥
              </button>
            </div>
          </div>
        </div>

        {/* 评论区：进展一条条往下排 */}
        <div className="moment-comments">
          {t.evidence && (
            <div className="moment-c">
              <span className="moment-who">{t.owner ? displayName(t.owner) : "负责的人"}</span>
              <span className="text-[var(--faint)]">交了：</span>
              <ExpandableText text={cleanRecordText(t.evidence)} />
            </div>
          )}
          {related.map((m) => (
            <div key={m.id} className="moment-c">
              <button type="button" onClick={() => onBot(m.from)} className="moment-who">
                {displayName(m.from)}
              </button>
              {m.to && m.to !== m.from && (
                <>
                  <span className="text-[var(--faint)]"> 回复 </span>
                  <button type="button" onClick={() => onBot(m.to)} className="moment-who">
                    {displayName(m.to)}
                  </button>
                </>
              )}
              <span className="text-[var(--faint)]">：</span>
              <ExpandableText text={cleanRecordText(m.text)} />
              <span className="moment-time">{clockText(m.time)}</span>
            </div>
          ))}
          {ownerAgent?.thinking && (
            <div className="moment-c">
              <span className="moment-who">{displayName(t.owner)}</span>
              <span className="text-[var(--faint)]"> 正在想：</span>
              <ExpandableText text={ownerAgent.thinking} dim />
            </div>
          )}
          {!t.evidence && related.length === 0 && !ownerAgent?.thinking && (
            <p className="moment-c text-[var(--faint)]">还没有进展。</p>
          )}
          <form
            className="moment-reply"
            onSubmit={(e) => {
              e.preventDefault();
              sendAnnotate();
            }}
          >
            <input
              aria-label="对这件事说点什么"
              value={annotateText}
              onChange={(e) => {
                setAnnotateText(e.target.value);
                setAnnotateError("");
              }}
              placeholder={annotateFile ? `说说 ${annotateFile.split("/").pop()}…` : "说点什么，转给负责的人…"}
            />
            <button type="submit" disabled={!annotateText.trim()}>发送</button>
          </form>
          {annotateError && (
            <p role="alert" className="px-1 text-[13px] text-[var(--red)]">{annotateError}</p>
          )}
        </div>
      </article>

      {/* 技术细节：分支、工作间、文件、检查办法，平时收起 */}
      <details className="fold grp mt-3">
        <summary className="fold-head">技术细节</summary>
        <div className="space-y-3 px-4 pb-4 text-[13px]">
          <TaskFields t={t} now={now} />
          {t.testCommands.length > 0 && (
            <p className="break-all text-[var(--dim)]">检查办法：{t.testCommands.join("  ")}</p>
          )}
          {t.diffSummary && <ExpandableText text={t.diffSummary} dim />}
          {t.filesModified.length > 0 && (
            <div className="divide-y divide-[var(--border)]">
              {t.filesModified.map((f) => (
                <div key={f} className="flex items-center gap-2 py-1.5">
                  <span className="min-w-0 flex-1 break-all font-mono text-[12px] text-[var(--text)]">{f}</span>
                  {fileBtn(f)}
                </div>
              ))}
            </div>
          )}
          {t.writePaths.length > 0 && (
            <p className="break-all font-mono text-[12px] text-[var(--dim)]">能改的地方：{t.writePaths.join("  ")}</p>
          )}
        </div>
      </details>
    </div>
  );
}
