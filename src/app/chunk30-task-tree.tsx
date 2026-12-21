// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 9112–9433 行。
import { BOARD_ORDER, clockText, ListMoreFooter, parseTime, plainTaskTitle, type Snapshot, STATUS_LABEL, StatusDot, type Task, taskStale, tasksUnwiredOf, useDecisionsCtx, useListLimit, useNow, usePrefsCtx } from "./index";
import { BottomSheet, returnFocusFromCollapse, useState } from "./externals";

// 任务树：按 dependsOn 的父子层级展开——一件任务挂在它等的前置下面，
// 每行带主人和状态，点标题打开完整页，点箭头展开/收起下面挂的。
// 一件任务等多个前置时在每个前置下面都出现，并标明等几件前置。
export function TaskTree({
  snap,
  onOpenTask,
}: {
  snap: Snapshot;
  onOpenTask: (t: Task) => void;
}) {
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden } = useDecisionsCtx();
  const [openOverride, setOpenOverride] = useState<Record<string, boolean>>(
    {},
  );
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  const parentsOf = (t: Task) =>
    [...new Set<string>(t.dependsOn)].filter((d) => byId.has(d) && d !== t.id);
  const childrenOf = new Map<string, Task[]>();
  for (const t of snap.tasks) {
    const parents = parentsOf(t);
    for (const p of parents) {
      const kids = childrenOf.get(p);
      if (kids) kids.push(t);
      else childrenOf.set(p, [t]);
    }
  }
  // Kosaraju SCCs let us distinguish genuine cycles from ordinary descendants
  // that merely sit downstream of a cycle. One representative of each source
  // component becomes a top-level entry, so disconnected cycles are visible.
  const visited = new Set<string>();
  const finish: string[] = [];
  for (const task of snap.tasks) {
    if (visited.has(task.id)) continue;
    visited.add(task.id);
    const stack: { id: string; next: number; kids: Task[] }[] = [
      { id: task.id, next: 0, kids: childrenOf.get(task.id) ?? [] },
    ];
    while (stack.length) {
      const frame = stack[stack.length - 1];
      if (frame.next >= frame.kids.length) {
        finish.push(frame.id);
        stack.pop();
      } else {
        const child = frame.kids[frame.next++];
        if (!visited.has(child.id)) {
          visited.add(child.id);
          stack.push({ id: child.id, next: 0, kids: childrenOf.get(child.id) ?? [] });
        }
      }
    }
  }
  const componentOf = new Map<string, number>();
  const components: string[][] = [];
  for (let i = finish.length - 1; i >= 0; i--) {
    const id = finish[i];
    if (componentOf.has(id)) continue;
    const component = components.length;
    const members: string[] = [];
    const stack = [id];
    componentOf.set(id, component);
    while (stack.length) {
      const current = stack.pop()!;
      members.push(current);
      for (const parent of parentsOf(byId.get(current)!))
        if (!componentOf.has(parent)) { componentOf.set(parent, component); stack.push(parent); }
    }
    components.push(members);
  }
  const incoming = new Set<number>();
  const cyclicIds = new Set<string>();
  for (let c = 0; c < components.length; c++) {
    const members = components[c];
    if (members.length > 1) for (const id of members) cyclicIds.add(id);
    for (const id of members)
      if (byId.get(id)!.dependsOn.includes(id)) cyclicIds.add(id);
    for (const id of members)
      for (const child of childrenOf.get(id) ?? []) {
        const target = componentOf.get(child.id)!;
        if (target !== c) incoming.add(target);
        else if (child.id === id) cyclicIds.add(id);
      }
  }
  const roots = components.flatMap((members, c) =>
    incoming.has(c) ? [] : [byId.get(members[0])!],
  );
  const sortKids = (list: Task[]) =>
    [...list].sort((a, b) => {
      const da = a.status === "DONE" ? 1 : 0;
      const db = b.status === "DONE" ? 1 : 0;
      if (da !== db) return da - db;
      const oa = BOARD_ORDER.indexOf(a.status);
      const ob = BOARD_ORDER.indexOf(b.status);
      if (oa !== ob) return oa - ob;
      return (
        (parseTime(b.lastActivityAt) ?? 0) -
        (parseTime(a.lastActivityAt) ?? 0)
      );
    });
  // 无环图沿用记忆化基线路径；含环时改用显式 DFS 防止环导致递归。
  const belowSets = new Map<string, Set<string>>();
  const hasCycles = cyclicIds.size > 0;
  const belowSetOf = (id: string): Set<string> => {
    const hit = belowSets.get(id);
    if (hit) return hit;
    if (!hasCycles) {
      const out = new Set<string>();
      for (const child of childrenOf.get(id) ?? []) {
        out.add(child.id);
        for (const descendant of belowSetOf(child.id)) out.add(descendant);
      }
      belowSets.set(id, out);
      return out;
    }
    const out = new Set<string>();
    const stack = [...(childrenOf.get(id) ?? [])].map((t) => t.id);
    while (stack.length) {
      const current = stack.pop()!;
      if (current === id || out.has(current)) continue;
      out.add(current);
      for (const child of childrenOf.get(current) ?? []) stack.push(child.id);
    }
    belowSets.set(id, out);
    return out;
  };
  const belowCount = (id: string): number => belowSetOf(id).size;
  const openTasks = snap.tasks.filter((t) => t.status !== "DONE").length;
  const topLevel = sortKids(roots);
  // 性能（加速前端28）：顶层根节点原全量渲染（真数据 826 根），桌面
  // 任务页首屏被长树占满、搜索与看板沉到树后。照既有模式限量：
  // initial=20（桌面口径；手机端同组件在背景折叠层内），页脚 total
  // 为顶层件数，标题「共 N 件 · 未做完 M 件」仍全量不藏件；排序
  // DONE 在后，首屏先露未完成。「全部展开/收起」同步放开/收回
  // 顶层限量，不让按钮只开子层级却看不见其余顶层件。
  const treeList = useListLimit(topLevel.length);
  const setAll = (value: boolean) => {
    setOpenOverride(
      Object.fromEntries(snap.tasks.map((t) => [t.id, value])),
    );
    if (value) treeList.all();
    else treeList.collapse();
  };
  const renderNode = (
    t: Task,
    depth: number,
    path: Set<string>,
  ): React.ReactNode => {
    const kids = sortKids(childrenOf.get(t.id) ?? []).filter(
      (c) => !path.has(c.id),
    );
    const isOpen =
      openOverride[t.id] ?? (depth < 1 && t.status !== "DONE");
    const stale = taskStale(t, now);
    const statusWord = decidedHidden.has(t.id)
      ? "你已定"
      : stale
        ? "可能卡住"
        : STATUS_LABEL[t.status];
    const parents = parentsOf(t).length;
    const below = belowCount(t.id);
    return (
      <div key={`${t.id}-${depth}-${[...path].join("/")}`}>
        <div className="flex items-start gap-1">
          {kids.length > 0 ? (
            <button
              type="button"
              aria-expanded={isOpen}
              aria-label={`${isOpen ? "收起" : "展开"}「${plainTaskTitle(t)}」下面挂的 ${kids.length} 件`}
              onClick={(e) => {
                if (isOpen) returnFocusFromCollapse(e.currentTarget);
                setOpenOverride((prev) => ({ ...prev, [t.id]: !isOpen }));
              }}
              className="grid min-h-[48px] w-11 shrink-0 place-items-center text-[var(--faint)]"
            >
              <span
                aria-hidden="true"
                className={`chevron ${isOpen ? "open" : ""}`}
              >
                ▾
              </span>
            </button>
          ) : (
            <span aria-hidden="true" className="w-11 shrink-0" />
          )}
          <button
            type="button"
            aria-label={`打开任务：${plainTaskTitle(t)}，${t.owner ? displayName(t.owner) : "还没定负责人"}，${statusWord}${cyclicIds.has(t.id) ? "，存在循环依赖，请检查任务前置关系" : ""}`}
            onClick={() => onOpenTask(t)}
            className="min-h-[48px] min-w-0 flex-1 rounded-[14px] px-2 py-1.5 text-left hover:bg-[var(--surface-alt)]"
          >
            <span className="flex items-center gap-2">
              <StatusDot status={t.status} stale={stale} />
              <span
                className={`line-clamp-2 min-w-0 flex-1 text-[15px] font-semibold leading-6 ${
                  t.status === "DONE"
                    ? "text-[var(--faint)]"
                    : "text-[var(--text)]"
                }`}
              >
                {plainTaskTitle(t)}
              </span>
              {below > 0 && (
                <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-medium tabular-nums text-[var(--dim)]">
                  下面 {below} 件
                </span>
              )}
            </span>
            <span className="one-line mt-0.5 block pl-[16px] text-[13px] leading-5 text-[var(--dim)]">
              {t.owner ? displayName(t.owner) : "统筹在派"} ·{" "}
              {statusWord}
              {t.status === "待拍板" && !decidedHidden.has(t.id) ? " · 等你点头" : " · 不用你管"}
              {parents > 1 ? ` · 等 ${parents} 件前置` : ""}
            </span>
            {cyclicIds.has(t.id) && (
              <span className="mt-0.5 block pl-[16px] text-[13px] font-semibold leading-5 text-[var(--danger,var(--accent))]">
                存在循环依赖，请检查任务前置关系
              </span>
            )}
          </button>
        </div>
        {isOpen && kids.length > 0 && (
          <div
            data-collapse-panel
            className={
              depth < 5
                ? "ml-[17px] border-l border-[var(--border)] pl-1.5"
                : ""
            }
          >
            {kids.map((c) =>
              renderNode(c, depth + 1, new Set([...path, t.id])),
            )}
          </div>
        )}
      </div>
    );
  };
  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 pb-1.5">
        <h2 className="text-[17px] font-bold leading-6 text-[var(--text)]">
          任务树
          <span className="ml-1.5 text-[13px] font-normal tabular-nums text-[var(--faint)]">
            {tasksUnwiredOf(snap) ? "任务未接通，空着不等于没活" : `共 ${snap.tasks.length} 件 · 未做完 ${openTasks} 件`}
          </span>
        </h2>
        <span className="ml-auto flex gap-1">
          <button
            type="button"
            aria-label="展开任务树全部层级"
            disabled={snap.tasks.length === 0}
            title={snap.tasks.length === 0 ? "任务树是空的，没有可展开的层级" : undefined}
            onClick={() => setAll(true)}
            className="flex min-h-[48px] items-center rounded-full px-3 text-[13px] font-medium text-[var(--accent)] hover:bg-[var(--surface-alt)]"
          >
            全部展开
          </button>
          <button
            type="button"
            aria-label="收起任务树全部层级"
            disabled={snap.tasks.length === 0}
            title={snap.tasks.length === 0 ? "任务树是空的，没有可收起的层级" : undefined}
            onClick={() => { returnFocusFromCollapse(); setAll(false); }}
            className="flex min-h-[48px] items-center rounded-full px-3 text-[13px] font-medium text-[var(--dim)] hover:bg-[var(--surface-alt)]"
          >
            全部收起
          </button>
        </span>
      </div>
      {snap.tasks.length === 0 ? (
        <p className="py-6 text-center text-[15px] text-[var(--dim)]">
          {tasksUnwiredOf(snap) ? `${snap.dataStatus.tasksNote}——任务树空着不等于没活干。` : "还没有任务，任务树是空的。"}
        </p>
      ) : (
        <>
          <div>
            {topLevel
              .slice(0, treeList.limit)
              .map((t) => renderNode(t, 0, new Set()))}
          </div>
          <ListMoreFooter label="任务树" total={topLevel.length} list={treeList} />
        </>
      )}
    </div>
  );
}

// 评测榜（promptfoo 式）：按真实记录算每个模型的交活/汇报，样本少明标。
// ---------- 上下文水位 / 自动压缩 / 压缩审批 ----------
// 真水位只认 context-live.json 的 contextTokens（当前上下文）和
// usedPct（窗口占比）；cumulativeTokens 是累计用量，单独小字显示，
// 永不冒充水位。context-live 读不到就明标未连接，不编数字、
// 不拿累计过线干提醒。
export const fmtTokens = (n: number): string =>
  n >= 10000 ? `${(n / 10000).toFixed(1).replace(/\.0$/, "")} 万` : String(n);
export type ContextSession = Snapshot["contextLive"]["sessions"][number];
export type ContextApproval = Snapshot["contextLive"]["approvals"][number];
export const DEFAULT_CONTEXT_POLICY_UI = {
  autoCompact: true,
  thresholdTokens: 200000,
  thresholdPct: 80,
  archiveIdleHours: 72,
};
export function contextApprovalPending(a: ContextApproval): boolean {
  return (
    !a.decision &&
    !["done", "executed", "approved", "skipped", "skip", "archived", "compacted"].includes(
      a.status,
    )
  );
}
export const compactTriggerLabel = (t: string): string =>
  t === "auto"
    ? "自动"
    : t === "approved" || t === "approve"
      ? "你批准"
      : t === "manual"
        ? "手动"
        : t === "chief"
          ? "统筹"
          : t || "未记录";

// 只有累计数时的一行：明说是累计用量，不是当前上下文，不画假水位条。
export function WaterLine({ total }: { total: number }) {
  if (!total)
    return (
      <span className="text-[13px] text-[var(--dim)]">
        累计用量没读数，当前上下文未知
      </span>
    );
  return (
    <span className="text-[13px] tabular-nums text-[var(--dim)]">
      累计用量 {fmtTokens(total)} token（不是当前上下文）
    </span>
  );
}

// 读不到水位的人话原因 (采集器 unknownReason 原码只进详情, 行内给人话):
// 不编数字, 也不只写"未知"让人猜是坏了还是没接。
export function contextUnknownText(s: ContextSession): string {
  const r = s.unknownReason || "";
  if (r.startsWith("unsupported")) return "这个平台还没接水位采集，读不到";
  if (r.startsWith("api-error")) return "上次请求失败，没拿到用量读数";
  if (r.startsWith("usage-zero")) return "上次用量是 0，算不出水位";
  if (r.startsWith("transcript-missing")) return "会话记录文件没找到，读不到";
  if (r.startsWith("empty")) return "会话还没产生用量读数";
  if (r) return "采集器没给出读数，原因在详情里";
  return "采集器没给出读数";
}

// 真水位一行：上下文 token + 占比（窗口未知明标未知但给绝对值）+
// 处置状态（排队/正在压缩/已压缩前后对比/已归档/等批准）+ 累计小字。
export function ContextWaterLine({
  s,
  autoCompact,
  reference = false,
}: {
  s: ContextSession;
  autoCompact: boolean;
  reference?: boolean;
}) {
  const pct = s.usedPct >= 0 ? Math.min(100, s.usedPct) : -1;
  const last = s.lastCompact;
  const actionText =
    s.action === "archived"
      ? "已归档"
      : s.action === "compacting"
        ? "正在压缩"
        : s.action === "queued" || s.action === "compact-pending"
          ? "已排队等自动压缩"
          : s.action === "compacted"
            ? last && (last.beforeTokens || last.afterTokens)
              ? `已压缩 ${fmtTokens(last.beforeTokens)} → ${fmtTokens(last.afterTokens)} token`
              : "已压缩"
            : s.action === "awaiting-approval" ||
                s.action === "awaiting_approval" ||
                s.action === "approval"
              ? "等你批准压缩（去待我定）"
              : s.overLine
                ? autoCompact
                  ? "已过提醒线，自动压缩开着，等统筹处置"
                  : "已过提醒线，自动压缩关着，去待我定批准"
                : "";
  const [showSource,setShowSource]=useState(false);
  return <span style={{display:"inline-flex",maxWidth:"100%",minWidth:0,alignItems:"center",gap:10,flexWrap:"wrap"}}>
    <span className={`cw-ring${s.overLine?" cw-over":""}`} style={{position:"relative",width:54,height:54,display:"grid",placeItems:"center",flexShrink:0,borderRadius:"50%",background:pct>=0?`conic-gradient(${s.overLine?"var(--amber)":"var(--accent)"} ${pct}%, var(--border) 0)` : "var(--border)"}} aria-label={pct>=0?`上下文占用 ${pct}%`:"上下文占比未知"}>
      <span style={{width:43,height:43,display:"grid",placeItems:"center",borderRadius:"50%",background:"var(--surface)",fontSize:12,fontWeight:600}}>{pct>=0?`${Math.round(pct)}%`:"未知"}</span>
    </span>
    <span style={{flex:"1 1 120px",minWidth:0,fontSize:13,lineHeight:1.6}}><span style={{display:"block",fontWeight:600}}>{s.contextTokens>=0?`${fmtTokens(s.contextTokens)}${s.windowTokens>0?` / ${fmtTokens(s.windowTokens)}`:""} token`:"当前上下文无读数"}</span><span style={{display:"block",color:"var(--dim)"}}>{reference?"同平台参考，非本人 · ":""}{s.contextTokens<0?contextUnknownText(s):s.contextEstimated?"占比反推估算":pct<0?"窗口未知，占比算不出":"会话读数"}{actionText?` · ${actionText}`:""}</span><button type="button" className="cw-detail-btn" onClick={()=>setShowSource(true)} style={{fontSize:12,minHeight:36,color:"var(--accent)"}}>用量与压缩详情 ›</button></span>
    {showSource&&<BottomSheet open title="上下文用量与压缩记录" onClose={()=>setShowSource(false)}><div className="space-y-3 text-sm text-[var(--text)]"><p>当前上下文：{s.contextTokens>=0?`${fmtTokens(s.contextTokens)} token`:"无读数"}</p><p>窗口：{s.windowTokens>0?fmtTokens(s.windowTokens):"未知"} · 占比：{pct>=0?`${pct}%`:"未知"}</p><p>{reference?"同平台最近会话参考。":""}{s.contextEstimated?"占比为估算。":""}</p>{actionText&&<p>{actionText}</p>}{s.unknownReason&&<p>没读数原因：{s.unknownReason}</p>}{s.fallbackLowerBound>0&&<p>可见下限约 {fmtTokens(s.fallbackLowerBound)} token（不作占比）</p>}{last&&(last.beforeTokens>0||last.afterTokens>0)&&<p>上次压缩 {fmtTokens(last.beforeTokens)} → {fmtTokens(last.afterTokens)} token {last.at?clockText(last.at):""}</p>}{s.cumulativeTokens>0&&<p>累计用量 {fmtTokens(s.cumulativeTokens)} token</p>}{s.actionNote&&<p>{s.actionNote}</p>}</div></BottomSheet>}
  </span>;
}
