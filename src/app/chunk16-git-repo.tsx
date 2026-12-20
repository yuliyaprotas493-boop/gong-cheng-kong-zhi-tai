// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 4834–5083 行。
import { HomeSubpage, openGates, plainTaskSentence, plainTaskTitle, type Snapshot, STATUS_LABEL, type Task, taskGroup, useDecisionsCtx } from "./index";
import { type ReactNode, returnFocusFromCollapse, useState } from "./externals";

// ---------- 多集群线路 / Orca 功能 / Git 标准 / 工程制度 ----------
// Institution (工程制度.md, 2026-12-14): six fixed lines, Orca as the
// execution layer, git standards visible, everything inside the chat
// feed as folded cards. Every number here is a real reading (task pool,
// Orca's own db, git itself); anything not connected says 未连接.
export type GitRepo = Snapshot["git"]["repos"][number];

export const LINES: {
  id: string;
  name: string;
  desc: string;
  gitKey: string;
  gitNote: string;
}[] = [
  {
    id: "main-project",
    name: "主线",
    desc: "游戏本体",
    gitKey: "main-project-copy",
    gitNote: "工作副本还不是 git 仓，建仓前按制度用文件租约加备份，建仓后再迁 Orca 的单独工作间。",
  },
  { id: "egi", name: "表达智能", desc: "模型自己创造交互", gitKey: "", gitNote: "" },
  { id: "k3", name: "表达内核", desc: "生成和传输的内核", gitKey: "", gitNote: "" },
  {
    id: "stream",
    name: "流式界面编译器",
    desc: "边生成边出界面，两边同时研发",
    gitKey: "",
    gitNote: "",
  },
  {
    id: "console",
    name: "工程控制台",
    desc: "你现在看的这个",
    gitKey: "console",
    gitNote: "控制台目录还不是 git 仓，改动靠构建和存档留底。",
  },
  {
    id: "infra",
    name: "基础设施",
    desc: "Orca、工具和通道",
    gitKey: "infra",
    gitNote: "",
  },
];

export function FoldRow({
  title,
  badge,
  summary,
  children,
  page = false,
}: {
  title: string;
  badge?: string;
  summary: string;
  children: ReactNode;
  page?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-t border-[var(--border)] first:border-t-0">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "点开看"}：${title}`}
        onClick={(e) => {
          if (open && !page) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[48px] w-full items-center gap-2 py-2 text-left"
      >
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-baseline gap-x-2">
            <span className="text-[15px] font-semibold leading-5 text-[var(--text)]">
              {title}
            </span>
            {badge && (
              <span className="rounded-full bg-[var(--surface-alt)] px-1.5 py-px text-xs font-medium text-[var(--dim)]">
                {badge}
              </span>
            )}
          </span>
          <span className="mt-0.5 block text-sm leading-5 text-[var(--dim)]">
            {summary}
          </span>
        </span>
        <span aria-hidden="true" className="shrink-0 text-[var(--faint)]">
          {page?"›":open ? "▴" : "▾"}
        </span>
      </button>
      {open && (page?<HomeSubpage title={title} nested onClose={()=>setOpen(false)}>{children}</HomeSubpage>:<div data-collapse-panel className="obs-item pb-3">{children}</div>)}
    </div>
  );
}

export function DetailLine({ label, value }: { label: string; value: string }) {
  return (
    <p className="text-sm leading-5">
      <span className="text-[var(--faint)]">{label}：</span>
      <span className="break-words text-[var(--text)]">{value}</span>
    </p>
  );
}

export function gitShort(repo: GitRepo | undefined): string {
  if (!repo) return "暂无";
  if (!repo.exists) return "目录读不到";
  if (!repo.isRepo) return "还不是 git 仓";
  const dirty =
    repo.dirty < 0
      ? "改动数读不到"
      : repo.dirty === 0
        ? "没有没提交的改动"
        : `${repo.dirty} 个文件改了还没提交`;
  return `git 仓，分支 ${repo.branch || "未记录"}，${dirty}`;
}

export function LinesSection({
  snap,
  now,
  onOpenTask,
  onGoTasks,
}: {
  snap: Snapshot;
  now: number;
  onOpenTask: (t: Task) => void;
  onGoTasks: () => void;
}) {
  const [selected,setSelected]=useState("");
  const { hidden: decidedHidden } = useDecisionsCtx();
  const unassigned = snap.tasks.filter(
    (t) => !LINES.some((l) => l.id === t.line),
  );
  return (
    <section
      aria-label="六条线路"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">六条线路</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        按工程制度，一条线一个集群：任务、分支、单独的工作间都归到线里。点开一条看它的任务和
        Git 状态。
      </p>
      <div className="mt-2">
        {LINES.map((line) => {
          const tasks = snap.tasks.filter((t) => t.line === line.id);
          const done = tasks.filter((t) => t.status === "DONE").length;
          const gates = openGates(tasks, decidedHidden).length;
          const running = tasks.filter(
            (t) => taskGroup(t, now) === "running",
          ).length;
          const repo = line.gitKey
            ? snap.git.repos.find((r) => r.key === line.gitKey)
            : undefined;
          const summary =
            tasks.length === 0
              ? `还没任务登记到这条线。${line.gitKey ? gitShort(repo) + "。" : "还没登记 git 仓。"}`
              : `${tasks.length} 件任务，做完 ${done} 件${running > 0 ? `，正在做 ${running} 件` : ""}${gates > 0 ? `，${gates} 件等你拍板` : ""}。${line.gitKey ? gitShort(repo) + "。" : ""}`;
          return (
            <div key={line.id} className="border-b border-[var(--border)] py-2"><button type="button" aria-label={`查看线路 ${line.name}`} onClick={()=>setSelected(line.id)} className="w-full min-h-[48px] text-left"><div className="flex items-center gap-2"><b className="min-w-0 flex-1">{line.name}</b><span className="tabular-nums text-sm">{done}/{tasks.length} · {tasks.length?Math.round(done/tasks.length*100)+"%":"无任务"}</span><span>›</span></div><div style={{height:7,margin:"6px 0",borderRadius:4,background:"var(--surface-alt)",overflow:"hidden"}}><div style={{height:"100%",width:`${tasks.length?done/tasks.length*100:0}%`,background:"var(--accent)",transition:"width .2s"}}/></div><p className="wx3-meta">{summary}</p></button>{selected===line.id&&<HomeSubpage title={line.name} onClose={()=>setSelected("")} nested><p>{line.desc}</p>
              <div className="space-y-1.5">
                <DetailLine
                  label="任务怎么起名"
                  value="按「线路-序号-短名」起名，编号只在内部用"
                />
                <DetailLine
                  label="分支怎么起名"
                  value="分支按「task/线路/序号-短名」起名，单独的工作间同名；做完合回主干或本线分支"
                />
                <DetailLine
                  label="Orca 里"
                  value="一条线一个 Run，Run 里任务带先后依赖，依赖没做完不派活"
                />
                {line.gitKey ? (
                  <>
                    <DetailLine
                      label="Git 状态"
                      value={
                        repo
                          ? `${repo.name}（${repo.pathLabel}）：${gitShort(repo)}`
                          : "暂无"
                      }
                    />
                    {repo?.isRepo && repo.lastCommit && (
                      <DetailLine label="最近一次提交" value={repo.lastCommit} />
                    )}
                    {line.gitNote && (
                      <DetailLine label="说明" value={line.gitNote} />
                    )}
                  </>
                ) : (
                  <DetailLine
                    label="Git 状态"
                    value="暂无仓库记录"
                  />
                )}
              </div>
              {tasks.length > 0 ? (
                <div className="mt-3 space-y-2">
                  {tasks.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      aria-label={`打开任务：${plainTaskTitle(t)}`}
                      onClick={() => onOpenTask(t)}
                      className="flex min-h-[48px] w-full items-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-left"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[15px] font-medium text-[var(--text)]">
                          {plainTaskTitle(t)}
                        </span>
                        <span className="block text-sm text-[var(--dim)]">
                          {plainTaskSentence(t, now)}
                        </span>
                      </span>
                      <span className="shrink-0 text-sm text-[var(--faint)]">
                        {STATUS_LABEL[t.status]}
                      </span>
                    </button>
                  ))}

                </div>
              ) : (
                <p className="mt-2 text-[15px] leading-6 text-[var(--dim)]">
                  暂无任务。
                </p>
              )}
            </HomeSubpage>}</div>
          );
        })}
        {unassigned.length > 0 && (
          <FoldRow
            title="还没分线的旧任务"
            badge={`${unassigned.length} 件`}
            summary={`${unassigned.length} 件任务还没分线。`}
          >
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              这些任务都在任务页里，状态照常看。以后新派的活会登记到线，旧的由总指挥逐步补登记。
            </p>
            <button
              type="button"
              onClick={onGoTasks}
              className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              看全部任务
            </button>
          </FoldRow>
        )}
      </div>
    </section>
  );
}

export function ApprovedOrcaDetail({active,title,badge,summary,children}:{active:boolean;title:string;badge?:string;summary:string;children:ReactNode}){return <div hidden={!active} className="space-y-2 border-t border-[var(--border)] pt-3"><div className="flex items-center justify-between gap-2"><strong>{title}</strong><span className="text-xs text-[var(--dim)]">{badge}</span></div><p className="text-sm text-[var(--dim)]">{summary}</p>{children}</div>}