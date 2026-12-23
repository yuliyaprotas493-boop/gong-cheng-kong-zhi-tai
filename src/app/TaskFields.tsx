import { activityText, clockText, CopyPathRow, DetailLine, ExpandableText, plainTaskSentence, type Task, taskStale } from "./index";
import { BottomSheet, useState } from "./externals";

// ---------- quiet panels: tasks / disputes / replay / budget ----------

// Orca-style task board: state-machine status + last real activity per
// task, decision gates pinned on top, parallel tasks compared side by
// side, and per-task branch / worktree / filesModified / diff. Fields the
// data source has not provided read 数据源未接 — never invented.
export function TaskFields({ t, now }: { t: Task; now: number }) {
  const [selected,setSelected]=useState("");
  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: "现在怎样", value: plainTaskSentence(t, now) },
    {
      label: "最后动静",
      value: t.lastActivityAt
        ? `${clockText(t.lastActivityAt)} · ${activityText(t, now)}`
        : "无活动记录",
    },
    { label: "分支", value: t.branch || "暂无", mono: !!t.branch },
    { label: "单独的工作间", value: t.worktree || "暂无", mono: !!t.worktree },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? `${t.filesModified.length} 个文件`
          : "暂无",
    },
    { label: "改动大概", value: t.diffSummary || "暂无" },
    { label: "预览", value: t.previewUrl || "暂无", mono: !!t.previewUrl },
  ];
  return (
    <div className="space-y-1.5">
      {rows.slice(0,2).map(r=><DetailLine key={r.label} label={r.label} value={r.value}/>)}
      <div className="grp p-3 space-y-2" aria-label="任务详情"><div className="flex justify-between"><b>详情</b><span className="wx3-meta">{rows.slice(2).filter(r=>r.value!=="暂无").length}/5 项有记录</span></div><div className="grid grid-cols-2 gap-2">{rows.slice(2).map(r=><button type="button" key={r.label} aria-pressed={selected===r.label} onClick={()=>setSelected(r.label)} className="min-h-[48px] border border-[var(--border)] rounded-lg p-2 text-left text-sm"><span style={{color:r.value==="暂无"?"var(--dim)":"var(--accent)"}}>{r.value==="暂无"?"○":"●"}</span> {r.label}</button>)}</div></div><BottomSheet open={!!selected} title={selected||"技术证据"} onClose={()=>setSelected("")}><div className="space-y-3"><p className="break-all">{rows.find(r=>r.label===selected)?.value}</p>{selected==="改过的文件"&&t.filesModified.map((f,i)=><CopyPathRow key={`${f}-${i}`} path={f}/>)}{rows.find(r=>r.label===selected)?.mono&&<CopyPathRow path={rows.find(r=>r.label===selected)!.value}/>}</div></BottomSheet>
      {taskStale(t, now) && (
        <p className="text-sm font-medium text-[var(--amber)]">
          记着在做，但{t.lastActivityAt ? "最后动静已超过半小时" : "一直没有动静记录"}
          ，可能卡住，我没把它算成正在做。
        </p>
      )}
      {t.statusNote && (
        <div>
          <p className="text-[15px] font-medium text-[var(--text)]">备注</p>
          <ExpandableText text={t.statusNote} />
        </div>
      )}
    </div>
  );
}
