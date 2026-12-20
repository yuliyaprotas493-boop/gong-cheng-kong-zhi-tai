// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 10391–10608 行。
import { ApprovedTabs, Avatar, type Bot, ListMoreFooter, listTimeLabel, type QueueEntry, TOP_CARD_INITIAL, useListLimit, usePrefsCtx } from "./index";
import { api, type ApiResponse, BottomSheet, plainQueueStory, useMutation, useQuery, useQueryClient, useState } from "./externals";

export function QueueBoard({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [queueTab,setQueueTab]=useState("active");
  const [queueMenu,setQueueMenu]=useState("");
  const queueQ = useQuery({
    queryKey: ["queue-board"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["queue-board"] });
    queryClient.invalidateQueries({ queryKey: ["queue"] });
  };
  const op = useMutation({
    mutationFn: (args: { id: string; op: "pause" | "resume" | "cancel" | "bump" | "confirmDelivered" }) =>
      api.queueOp(args),
    onSuccess: (_r, args) => {
      setError("");
      setNotice(
        args.op === "pause"
          ? "暂停了，投递员会跳过这条。"
          : args.op === "resume"
            ? "继续排队，已叫投递员。"
            : args.op === "cancel"
              ? "取消了，不会再投递，也不会复活。"
              : args.op === "bump"
                ? "插队到最前面了。"
                : "确认已送到，这条结了。",
      );
      invalidate();
    },
    onError: (e) => {
      setNotice("");
      setError(`没成：${e instanceof Error ? e.message : "服务异常"}。状态没变。`);
    },
  });
  const retry = useMutation({
    mutationFn: (id: string) => api.retryQueue({ id }),
    onSuccess: () => {
      setError("");
      setNotice("重新发送已入队，等投递确认。");
      invalidate();
    },
    onError: (e) => {
      setNotice("");
      setError(`重发没成：${e instanceof Error ? e.message : "服务异常"}。`);
    },
  });
  const data = queueQ.data;
  const entries = data?.entries ?? [];
  const isRunning = (e: QueueEntry) =>
    e.status === "delivered" && (e.roomStatus === "pending" || e.roomStatus === "delivered");
  const needsCheck = entries.filter((e) => e.status === "failed");
  const dead = entries.filter((e) => e.status === "dead");
  const active = entries.filter(
    (e) => e.status === "queued" || e.status === "sending" || e.status === "paused" || isRunning(e),
  );
  const history = entries.filter(
    (e) => e.status === "cancelled" || (e.status === "delivered" && !isRunning(e)),
  );
  // 加速前端33：消息队列历史（getQueue 上限200）原全量渲染，桌面手机
  // 共用本卡照顶部卡口径 initial=10 限量；先按状态筛选再限量，
  // tab「历史 N」与页脚 total 同源全量，页脚可展开全部。
  const historyList = useListLimit(history.length, TOP_CARD_INITIAL);
  // 加速前端34：进行中 tab（默认 tab，getQueue 上限200）原按道全量渲染，
  // 照顶部卡口径 initial=10 全局限量；先按状态筛选再 slice 后分道，
  // tab「进行中 N」、道头「N 条」与页脚 total 同源全量，页脚可展开全部。
  const activeList = useListLimit(active.length, TOP_CARD_INITIAL);
  // 加速前端35：异常 tab（getQueue 上限200）原 [...needsCheck,...dead]
  // 全量渲染，照顶部卡口径 initial=10 限量；先按状态筛选合并再 slice，
  // tab「异常 N」与页脚 total 同源全量，页脚可展开全部。
  const errorEntries = [...needsCheck, ...dead];
  const errorList = useListLimit(errorEntries.length, TOP_CARD_INITIAL);
  const lanes = new Map<string, QueueEntry[]>();
  for (const e of active) {
    const list = lanes.get(e.to) ?? [];
    list.push(e);
    lanes.set(e.to, list);
  }
  const visibleLanes = new Map<string, QueueEntry[]>();
  for (const e of active.slice(0, activeList.limit)) {
    const list = visibleLanes.get(e.to) ?? [];
    list.push(e);
    visibleLanes.set(e.to, list);
  }
  const botByCn = new Map(bots.map((b) => [displayName(b.name), b]));
  const statusWord = (e: QueueEntry) =>
    e.status === "dead"
      ? "死信"
      : e.status === "failed"
        ? "待核对"
        : e.status === "sending"
          ? "发送中"
          : e.status === "paused"
        ? "已暂停"
        : e.status === "queued"
          ? "排队中"
          : isRunning(e)
            ? "在跑，等回复"
            : e.status === "cancelled"
              ? "已取消"
              : "已投递";
  const btn =
    "q-op flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const entryRow = (e: QueueEntry, qi = 0) => (
    <li key={e.id} className={`q-row q-st-${e.status} py-2.5`} style={{ animationDelay: `${Math.min(qi, 8) * 45}ms` }}>
      <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6">
        <span className="shrink-0 font-semibold text-[var(--text)]">{e.from} → {e.to}</span>
        <span
          className={`q-badge shrink-0 rounded-full px-2 py-0.5 text-[12px] font-semibold ${
            e.status === "failed" || e.status === "dead"
              ? "bg-[var(--accent-soft)] text-[var(--red)]"
              : e.status === "paused"
                ? "bg-[var(--surface-alt)] text-[var(--amber)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {statusWord(e)}
          {e.priority > 0 && (e.status === "queued" || e.status === "paused") ? " · 已插队" : ""}
        </span>
        <span className="shrink-0 tabular-nums text-[12px] text-[var(--faint)]">
          {listTimeLabel(e.createdAt)}{e.attempts > 0 ? ` · 第 ${e.attempts}/${e.maxAttempts} 次` : ""}
        </span>
      </p>
      <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plainQueueStory(e).cause}。{plainQueueStory(e).progress}。</p>
      {e.error && (e.status === "failed" || e.status === "dead") && (
        <details className="mt-0.5">
          <summary className="flex min-h-[32px] cursor-pointer items-center text-[13px] text-[var(--dim)]">看技术原文</summary>
          <p className="text-[13px] leading-5 text-[var(--dim)]">{e.error}</p>
        </details>
      )}
      <div className="q-flow" style={{display:"flex",gap:4,alignItems:"center",marginTop:8}} aria-label={`投递状态：${statusWord(e)}`}>
        {(["提交","排队","投递","结果"] as const).map((stage,i)=>{const step=e.status==="queued"||e.status==="paused"?1:e.status==="sending"?2:3; return <span key={stage} className={`q-stage${i===step?" q-stage-now":""}${i<step?" q-stage-done":""}`} style={{flex:1,minWidth:0,display:"grid",gap:4,textAlign:"center",fontSize:11,color:i===step?"var(--text)":"var(--dim)"}}><span className="q-seg" style={{height:4,borderRadius:2,background:i<=step?(e.status==="failed"||e.status==="dead"?"var(--amber)":"var(--accent)"):"var(--border)",animationDelay:`${i*90}ms`}}/>{stage}</span>})}
      </div>
      {(["queued","paused","failed","dead"].includes(e.status))&&<button type="button" aria-label={`管理给${e.to}的消息`} onClick={()=>setQueueMenu(e.id)} className="q-more mt-2 inline-flex min-h-[44px] items-center text-[14px] text-[var(--accent)]">更多操作 ···</button>}
      {queueMenu===e.id&&<BottomSheet open title={`消息操作 · ${e.to}`} onClose={()=>setQueueMenu("")}><p className="text-sm text-[var(--dim)]">{statusWord(e)}</p>      <div className="mt-2 flex flex-wrap gap-2">
        {(e.status === "failed" || e.status === "dead") && (
          <>
            <button type="button" aria-label={`确认给${e.to}的消息已送到`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "confirmDelivered" })} className={btn}>
              已送到
            </button>
            <button type="button" aria-label={`重新发送给${e.to}的消息`} disabled={retry.isPending}
              onClick={() => retry.mutate(e.id)} className={btn}>
              {e.status === "dead" ? "死信重投" : "重新发送"}
            </button>
            <button type="button" aria-label={`丢弃给${e.to}的待核对消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>
              丢弃
            </button>
          </>
        )}
        {e.status === "queued" && (
          <>
            <button type="button" aria-label={`暂停给${e.to}的排队消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "pause" })} className={btn}>暂停</button>
            <button type="button" aria-label={`给${e.to}的消息插队提前`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "bump" })} className={btn}>插队</button>
            <button type="button" aria-label={`取消给${e.to}的排队消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>取消</button>
          </>
        )}
        {e.status === "paused" && (
          <>
            <button type="button" aria-label={`继续给${e.to}的已暂停消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "resume" })} className={btn}>继续</button>
            <button type="button" aria-label={`给${e.to}的已暂停消息插队`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "bump" })} className={btn}>插队</button>
            <button type="button" aria-label={`取消给${e.to}的已暂停消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>取消</button>
          </>
        )}
      </div>{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}</BottomSheet>}

    </li>
  );
  return (
    <section aria-label="消息队列" className="q-board grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">派活消息送到没有</p>
      {queueQ.isPending ? (
        <p className="mt-1 text-[14px] text-[var(--dim)]">读取队列中…</p>
      ) : queueQ.isError ? (
        <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">
          队列暂无数据。
        </p>
      ) : (
        <>
          <p className="q-counts mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
            <span>在跑 <b className="text-[var(--text)]">{data?.running ?? 0}</b></span>
            <span>排队中 <b className="text-[var(--text)]">{data?.queued ?? 0}</b></span>
            <span>发送中 <b className="text-[var(--text)]">{data?.sending ?? 0}</b></span>
            <span>已送到 <b className="text-[var(--text)]">{data?.delivered ?? 0}</b></span>
            <span>已暂停 <b className="text-[var(--text)]">{data?.paused ?? 0}</b></span>
            <span>
              统筹核对中 <b>{(data?.needsCheck ?? 0) + (data?.dead ?? 0)}</b>
            </span>
          </p>
          {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
          {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
          <ApprovedTabs label="消息队列分类" value={queueTab} onChange={v=>{setQueueTab(v);setQueueMenu("");historyList.reset();activeList.reset();errorList.reset();}} items={[{id:"active",label:`进行中 ${active.length}`},{id:"error",label:`异常 ${errorEntries.length}`},{id:"history",label:`历史 ${history.length}`}]} />
          {queueTab==="active" && (active.length===0?<p className="py-4 text-sm text-[var(--dim)]">没有在跑或排队的消息。</p>:<>{[...visibleLanes.entries()].map(([to,list],li)=><div key={to} className="q-lane mt-2 border-t border-[var(--border)] pt-2" style={{animationDelay:`${Math.min(li,6)*60}ms`}}><p className="flex items-center gap-2">{botByCn.get(to)&&<Avatar name={botByCn.get(to)!.name} running={botByCn.get(to)!.running} size={32}/>}<b>{to}</b><span className="text-sm text-[var(--dim)]">{lanes.get(to)?.length ?? list.length} 条</span></p><ul className="q-pane grp-divide">{list.map(entryRow)}</ul></div>)}<ListMoreFooter label="消息队列进行中" total={active.length} list={activeList} /></>)}
          {queueTab==="error"&&<><p className="py-2 text-sm text-[var(--dim)]">统筹负责核对未确认投递的消息。{errorEntries.length===0?"暂无异常。":"未确认前不当作成功。"}</p><ul className="q-pane grp-divide">{errorEntries.slice(0,errorList.limit).map(entryRow)}</ul><ListMoreFooter label="消息队列异常" total={errorEntries.length} list={errorList} /></>}
          {queueTab==="history"&&<>{history.length===0?<p className="py-4 text-sm text-[var(--dim)]">暂无历史消息。</p>:<><ul className="q-pane grp-divide">{history.slice(0,historyList.limit).map(entryRow)}</ul><ListMoreFooter label="消息队列历史" total={history.length} list={historyList} /></>}</>}

        </>
      )}
    </section>
  );
}

// 审批闭环卡：hook pending 卡可一键批（决策文件回写执行者），
// 归口默认统筹/频道负责人，我本人也能批，谁批留痕。原文不全
// （partial）绝不显批准；答不了的只给跳回命令，不拦截。
export type ApprovalCard = ApiResponse<typeof api, "getApprovals">["cards"][number];