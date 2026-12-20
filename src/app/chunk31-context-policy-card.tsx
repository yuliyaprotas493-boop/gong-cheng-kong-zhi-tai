// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 9437–9791 行。
import { clockText, compactTriggerLabel, type ContextApproval, DEFAULT_CONTEXT_POLICY_UI, DetailLine, FIELDS, fmtTokens, ListMoreFooter, sessionAgentLabel, type Snapshot, TOP_CARD_INITIAL, useListLimit } from "./index";
import { api, type ApiResponse, BottomSheet, useMutation, useQuery, useQueryClient, useState } from "./externals";

// 自动压缩策略（谁在干顶部）：开关 + 提醒线 + 占比线，保存写后端
// context-policy.json 并通知统筹；写不了明标后端未同步。
export function ContextPolicyCard({ snap }: { snap: Snapshot }) {
  const queryClient = useQueryClient();
  const controlQ = useQuery({
    queryKey: ["context-control"],
    queryFn: () => api.getContextControl({}),
    refetchInterval: 20000,
  });
  const hostPolicy = snap.contextLive.generatedAt
    ? snap.contextLive.policy
    : null;
  const effective =
    controlQ.data?.policy ?? hostPolicy ?? DEFAULT_CONTEXT_POLICY_UI;
  const [draft, setDraft] = useState<typeof effective | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const cur = draft ?? effective;
  const dirty =
    draft !== null && JSON.stringify(draft) !== JSON.stringify(effective);
  const save = useMutation({
    mutationFn: () =>
      api.saveContextPolicy({
        autoCompact: cur.autoCompact,
        thresholdTokens: cur.thresholdTokens,
        thresholdPct: Math.round(cur.thresholdPct),
        archiveIdleHours: Math.round(cur.archiveIdleHours) || 72,
      }),
    onSuccess: async (r) => {
      setDraft(null);
      setError("");
      setNotice(
        r.synced
          ? "已保存。"
          : `已保存，待同步。`,
      );
      await queryClient.invalidateQueries({ queryKey: ["context-control"] });
      await queryClient.invalidateQueries({ queryKey: ["live"] });
    },
    onError: (e) => {
      setNotice("");
      setError(
        `没存上：${e instanceof Error ? e.message : "服务异常"}。改动还在页面上，再点一次保存。`,
      );
    },
  });
  const savedUnsynced =
    !!controlQ.data?.policy && !controlQ.data.policySynced && !dirty;
  const statusLine = savedUnsynced
    ? `上次保存待同步。`
    : controlQ.data?.policy
      ? "已保存。过线自动处置，需要你拍板的进待我定。"
      : hostPolicy
        ? "改了点保存。"
        : "默认自动开。水位未连接。";
  return (
    <section aria-label="自动压缩策略" className="grp px-5 py-4 cw-policy">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-[17px] font-semibold text-[var(--text)]">
          自动压缩
        </p>
        <span className="text-[13px] text-[var(--dim)]">
          {cur.autoCompact ? "开着，过线自动压" : "关着，过线等你批准"}
        </span>
        <button
          type="button"
          aria-pressed={cur.autoCompact}
          aria-label={cur.autoCompact ? "关掉自动压缩" : "打开自动压缩"}
          onClick={() => setDraft({ ...cur, autoCompact: !cur.autoCompact })}
          className={`ml-auto flex min-h-[48px] items-center rounded-full px-4 text-[14px] font-semibold ${
            cur.autoCompact
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {cur.autoCompact ? "自动开" : "自动关"}
        </button>
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        {statusLine}
      </p>
      <div className="mt-3 space-y-2"><div className="flex items-baseline justify-between"><b className="text-[25px] tabular-nums">{Math.round(cur.thresholdPct)}%</b><span className="wx3-meta">占比阈值</span></div><div style={{height:12,background:"var(--surface-alt)",borderRadius:6,position:"relative"}}><div style={{width:`${Math.max(0,Math.min(100,cur.thresholdPct))}%`,height:"100%",background:"var(--accent)",borderRadius:6,transition:"width .15s"}}/></div><input type="range" aria-label="拖动压缩占比阈值" min={10} max={99} step={1} value={Math.max(10,Math.min(99,cur.thresholdPct))} onChange={e=>setDraft({...cur,thresholdPct:Number(e.target.value)})} className="w-full accent-[var(--accent)]"/><p className="wx3-meta">这里显示策略阈值，不是实际占用。Token 提醒线独立生效，按原有策略保存。</p></div>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="min-w-[150px] flex-1 text-[13px] text-[var(--dim)]">
          提醒线（token，{fmtTokens(cur.thresholdTokens)}）
          <input
            {...FIELDS.saveContextPolicy.thresholdTokens}
            aria-label="压缩提醒线 token 数"
            value={cur.thresholdTokens}
            onChange={(e) =>
              setDraft({
                ...cur,
                thresholdTokens: Math.max(
                  0,
                  Math.trunc(Number(e.target.value) || 0),
                ),
              })
            }
            className="mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base tabular-nums text-[var(--text)] outline-none"
          />
        </label>
        <label className="min-w-[110px] flex-1 text-[13px] text-[var(--dim)]">
          占比线（%）
          <input
            {...FIELDS.saveContextPolicy.thresholdPct}
            aria-label="压缩占比线百分比"
            value={Math.round(cur.thresholdPct)}
            onChange={(e) =>
              setDraft({
                ...cur,
                thresholdPct: Math.max(
                  0,
                  Math.trunc(Number(e.target.value) || 0),
                ),
              })
            }
            className="mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base tabular-nums text-[var(--text)] outline-none"
          />
        </label>
        <button
          type="button"
          aria-label="保存自动压缩策略"
          disabled={!dirty || save.isPending}
          onClick={() => {
            if (cur.thresholdTokens < 10000) {
              setError("提醒线至少 1 万 token，改大一点再保存。");
              return;
            }
            if (cur.thresholdPct < 10 || cur.thresholdPct > 99) {
              setError("占比线填 10 到 99 之间的数。");
              return;
            }
            save.mutate();
          }}
          className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          {save.isPending ? "保存中…" : "保存策略"}
        </button>
      </div>
      {notice && (
        <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--text)]">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </section>
  );
}

// 最近压缩记录（负责人留痕）：谁、何时、压前压后、自动还是批准。
// 数据来自 context-live log；没有就明说还没有。
export function ContextLogCard({ snap }: { snap: Snapshot }) {
  const log = [...snap.contextLive.log].reverse(); const [selected,setSelected]=useState(0); const entry=log[Math.min(selected,Math.max(0,log.length-1))];
  const eventLabel = (e: (typeof log)[number]): string =>
    e.event === "archived"
      ? `已归档${e.idleHours > 0 ? `（闲置 ${Math.round(e.idleHours)} 小时）` : ""}`
      : e.event === "policy-created"
        ? "自动压缩策略已建立"
        : e.event === "compacted"
          ? "已压缩"
          : e.event === "approved"
            ? "批准压缩"
            : e.event === "skipped" || e.event === "skip"
              ? "先别做"
              : e.event === "failed"
                ? "压缩失败"
                : e.event || "";
  const titleOf = (e: (typeof log)[number]): string =>
    e.title ||
    snap.contextLive.sessions.find((x) => x.sessionId === e.sessionId)
      ?.title ||
    "";
  return (
    <section aria-label="最近压缩记录" className="grp px-5 py-4 cw-log">
      <p className="text-[17px] font-semibold text-[var(--text)]">
        最近压缩记录
      </p>
      {log.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          还没有压缩记录。
          {snap.contextLive.generatedAt
            ? "暂无记录。"
            : "水位未连接。"}
        </p>
      ) : (
        <><div className="space-y-3 py-3">{entry&&<><div className="text-sm text-[var(--dim)]">{eventLabel(entry)} · {entry.at?clockText(entry.at):"未知时间"}</div>{entry.event==="compacted"&&entry.beforeTokens>0&&entry.afterTokens>=0?<><div className="text-2xl font-semibold tabular-nums">{fmtTokens(entry.beforeTokens-entry.afterTokens)} token 净释放</div>{[["压缩前",entry.beforeTokens],["压缩后",entry.afterTokens]].map(([label,v])=><div key={label}><div className="flex justify-between text-sm"><span>{label}</span><span>{fmtTokens(Number(v))}</span></div><div className="h-3 rounded-full bg-[var(--surface-alt)] overflow-hidden"><div className="h-full bg-[var(--accent)]" style={{width:`${Number(v)/Math.max(entry.beforeTokens,entry.afterTokens,1)*100}%`,transition:"width 200ms"}}/></div></div>)}</>:<p className="text-sm text-[var(--dim)]">没有可核实的实际压缩前后值</p>}<input aria-label="压缩记录回放" type="range" min={0} max={Math.max(0,log.length-1)} value={Math.min(selected,log.length-1)} onChange={e=>setSelected(Number(e.target.value))} className="w-full accent-[var(--accent)]"/><div className="flex justify-between text-xs text-[var(--dim)]"><span>最新</span><span>{Math.min(selected+1,log.length)} / {log.length}</span><span>较早</span></div></>}</div><ul className="grp-divide mt-1">
          {log.map((e, i) => (
            <li
              key={`${e.at}-${e.agent}-${i}`}
              className="py-2 text-[14px] leading-6 text-[var(--dim)]"
            >
              <button type="button" className="block w-full text-left cw-log-row" onClick={()=>setSelected(i)}>{e.agent ? (
                <span className="font-semibold text-[var(--text)]">
                  {sessionAgentLabel(e.agent)}
                </span>
              ) : null}
              {titleOf(e) ? `「${titleOf(e)}」` : ""}
              {eventLabel(e) ? ` ${eventLabel(e)}` : ""}
              {e.at ? ` · ${clockText(e.at)}` : ""}
              {(e.beforeTokens > 0 || e.afterTokens > 0) && (
                <span className="tabular-nums">
                  {" "}
                  · {fmtTokens(e.beforeTokens)} → {fmtTokens(e.afterTokens)}{" "}
                  token
                </span>
              )}
              {e.trigger ? ` · ${compactTriggerLabel(e.trigger)}` : ""}
              {e.result ? ` · ${e.result}` : ""}</button>
            </li>
          ))}
        </ul></>
      )}
    </section>
  );
}

// 待我定压缩审批卡：读 context-live approvals，谁、当前多少、预计
// 压后多少写清；批准立刻写后端并通知统筹执行，先别做卡不复活。
export function ContextApprovalCards({ snap }: { snap: Snapshot }) {
  const queryClient = useQueryClient();
  const [local, setLocal] = useState<
    Record<string, { decision: string; synced: boolean }>
  >({});
  const [pending,setPending]=useState<{id:string;decision:"approve"|"skip"}|null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const approvals = snap.contextLive.approvals;
  const list = useListLimit(approvals.length, TOP_CARD_INITIAL);
  if (approvals.length === 0) return null;
  const executedOf = (a: ContextApproval) =>
    snap.contextLive.log.find(
      (e) =>
        (e.approvalId && e.approvalId === a.id) ||
        (a.sessionId && e.sessionId === a.sessionId && e.afterTokens > 0),
    );
  const decide = async (a: ContextApproval, decision: "approve" | "skip") => {
    if (busy) return;
    setBusy(`${a.id}-${decision}`);
    setError("");
    try {
      const r = await api.decideContextApproval({
        id: a.id,
        decision,
        agent: a.agent,
        sessionId: a.sessionId,
        title: a.title,
        contextTokens: a.contextTokens,
        estAfterTokens: a.estAfterTokens,
      });
      setLocal((cur) => ({
        ...cur,
        [a.id]: { decision: r.decision.decision, synced: r.decision.synced },
      }));
      await queryClient.invalidateQueries({ queryKey: ["live"] });
      await queryClient.invalidateQueries({ queryKey: ["context-control"] });
    } catch (e) {
      setError(
        `决定没存上：${e instanceof Error ? e.message : "服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setBusy("");
    }
  };
  return (
    <>
      {error && (
        <p role="alert" className="text-sm text-[var(--red)]">
          {error}
        </p>
      )}
      {approvals.slice(0, list.limit).map((a) => {
        const decision = local[a.id]?.decision || a.decision;
        const synced = local[a.id]?.synced ?? a.decisionSynced;
        const executed = decision === "approve" ? executedOf(a) : undefined;
        const saved = Math.max(0, a.contextTokens - a.estAfterTokens);
        return (
          <section
            key={a.id}
            aria-label={`压缩审批：${sessionAgentLabel(a.agent)}`}
            className="grp approve-card px-5 py-4"
          >
            <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
              压缩审批：{sessionAgentLabel(a.agent)}
              {a.title ? `「${a.title}」` : ""}
            </p>
            <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
              当前上下文 {fmtTokens(a.contextTokens)} token
              {a.estAfterTokens > 0
                ? `，预计压后约 ${fmtTokens(a.estAfterTokens)} token${saved > 0 ? `（省 ${fmtTokens(saved)}）` : ""}`
                : ""}
              。统筹也可以直接批，你点了立刻执行。
            </p>
            {a.contextTokens>0&&a.estAfterTokens>0&&<div className="my-3 space-y-2"><div className="flex justify-between text-sm"><span>预计保留 {fmtTokens(a.estAfterTokens)}</span><span>预计释放 {fmtTokens(saved)}</span></div><div className="h-3 overflow-hidden rounded-full bg-[var(--surface-alt)]"><div className="h-full bg-[var(--accent)]" style={{width:`${Math.min(100,a.estAfterTokens/a.contextTokens*100)}%`}}/></div><p className="text-xs text-[var(--dim)]">预计值</p></div>}
            {(a.note || a.estCostUsd > 0) && (
              <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                {a.note ? `为什么要你批：${a.note}` : ""}
                {a.estCostUsd > 0
                  ? `${a.note ? " · " : ""}预计花费约 $${a.estCostUsd.toFixed(2)}`
                  : ""}
              </p>
            )}
            {executed ? (
              <p role="status" className="mt-2 text-[14px] font-medium leading-6 text-[var(--text)]">
                已执行：{fmtTokens(executed.beforeTokens)} →{" "}
                {fmtTokens(executed.afterTokens)} token
                {executed.at ? `（${clockText(executed.at)}）` : ""}
              </p>
            ) : decision === "approve" ? (
              <p role="status" className="mt-2 text-[14px] font-medium leading-6 text-[var(--text)]">
                已批准，等统筹执行。
                {synced
                  ? "已保存。"
                  : "已保存，待同步。"}
              </p>
            ) : decision === "skip" ? (
              <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
                已定先别做，这张卡不会再回来。
              </p>
            ) : (
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  aria-label={`批准压缩${sessionAgentLabel(a.agent)}的会话`}
                  disabled={!!busy}
                  onClick={() => setPending({id:a.id,decision:"approve"})}
                  className="approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
                >
                  {busy === `${a.id}-approve` ? "批准中…" : "批准压缩"}
                </button>
                <button
                  type="button"
                  aria-label={`先别压缩${sessionAgentLabel(a.agent)}的会话`}
                  disabled={!!busy}
                  onClick={() => setPending({id:a.id,decision:"skip"})}
                  className="approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
                >
                  {busy === `${a.id}-skip` ? "保存中…" : "先别做"}
                </button>
              </div>
            )}
            <BottomSheet open={pending?.id===a.id} title="核对压缩决定" onClose={()=>setPending(null)}><div className="space-y-3 py-3"><DetailLine label="会话" value={a.title||sessionAgentLabel(a.agent)}/><DetailLine label="决定" value={pending?.decision==="approve"?"批准压缩":"先别做"}/><DetailLine label="预计压缩后" value={a.estAfterTokens>0?fmtTokens(a.estAfterTokens):"未知"}/><button disabled={!!busy||!!decision} className="approve-act min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]" onClick={()=>{if(pending&&pending.id===a.id&&!decision){const op=pending.decision;setPending(null);void decide(a,op)}}}>确认决定</button></div></BottomSheet>
          </section>
        );
      })}
      <ListMoreFooter label="压缩审批" total={approvals.length} list={list} />
    </>
  );
}

// 队列区（谁在干页）：四类真计数 + 待核对单列 + 按队员分道。
// 暂停/继续/取消/插队/确认已送到都走服务端落盘，失败明说；
// 已取消不复活（服务端保证），在跑的已投递不放假暂停按钮。
export type QueueEntry = ApiResponse<typeof api, "getQueue">["entries"][number];