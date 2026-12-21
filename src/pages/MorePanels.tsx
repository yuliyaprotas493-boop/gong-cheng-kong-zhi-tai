// 按页懒拆（2026-12-18 工部大规模25）：三省六部/实时搜查/飞书提问/
// 愿景导图/所有人全景/设置/站点从 App.tsx 抽出，点开才下载本 chunk，
// 首屏总览主包不背（愿景导图在总览「全部能力」折叠里也是点开才下）。
// 共享小件由 App 注入 deps（context 传给内部组件），面板逻辑与 UI
// 原样，未改文案与样式。
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ComponentType } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS } from "../api";
import { resourceSummary } from "../sanshengPolicy";
type Bot = any;
type Snapshot = any;
type RoomRef = any;
type RealtimeData = any;
type SanshengData = any;
export type MoreDeps = {
  ApprovedTabs: ComponentType<any>;
  Avatar: ComponentType<any>;
  BottomSearch: ComponentType<any>;
  DetailLine: ComponentType<any>;
  GitSection: ComponentType<any>;
  HomeSubpage: ComponentType<any>;
  ICON: any;
  Icon: ComponentType<any>;
  LINES: any;
  RT_KIND: any;
  cleanRecordText: any;
  clusterGroups: any;
  clusterRoomRef: any;
  fnLabel: any;
  gitShort: any;
  listTimeLabel: any;
  openGates: any;
  parseTime: any;
  plainTaskTitle: any;
  platformOf: any;
  rtChecked: any;
  rtStatus: any;
  shortModel: any;
  taskGroup: any;
  useDecisionsCtx: any;
  useNow: any;
  usePrefsCtx: any;
};
const DepsCtx = createContext<MoreDeps>(null as unknown as MoreDeps);
const useDeps = () => useContext(DepsCtx);

const SS_STAGE: Record<string,string> = { triage:"太子分拣", planning:"中书规划",
  review:"门下审查", dispatch:"尚书派发", executing:"六部执行",
  acceptance:"验收", done:"已完成" };
function SanshengPanelInner({ data, onRefresh, refreshing }: {
  data: SanshengData | null; onRefresh: () => void; refreshing: boolean;
}) {
  const {ApprovedTabs}=useDeps();
  const [stage,setStage]=useState(""); const [tab,setTab]=useState("flow");
  const resources=resourceSummary(data?.resources);
  if (!data) return (
    <section aria-label="三省六部" className="grp px-5 py-4">
      <p className="text-[17px] font-semibold text-[var(--text)]">三省六部</p>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">暂无流转数据（未读到或确无数据）。</p>
      <button type="button" aria-busy={refreshing||undefined} disabled={refreshing} onClick={onRefresh} className="mt-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--accent)] disabled:opacity-50">{refreshing ? "刷新中…" : "重新读取"}</button>
    </section>);
  return (
    <section aria-label="三省六部" className="grp px-5 py-4">
      <div className="flex items-baseline gap-2">
        <p className="min-w-0 flex-1 text-[17px] font-bold leading-6 text-[var(--text)]">三省六部</p>
        
        <button type="button" aria-label="刷新三省六部" aria-busy={refreshing||undefined} onClick={onRefresh} disabled={refreshing}
          className={`ss-refresh min-h-[44px] shrink-0 px-2 text-[13px] font-medium text-[var(--dim)] disabled:opacity-50${refreshing?" ss-refreshing":""}`}>{refreshing ? "刷新中" : "刷新"}</button>
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        太子分拣 → 中书规划 → 门下封驳 → 尚书派发 → 六部执行 → 验收
        
      </p>
      {resources.state==="configured"&&<p className="wx3-meta">已绑定 {resources.boundSeatCount} 席 · 来源 {resources.sourceCount} 个 · 冷却池 {resources.coolingPoolCount} 个 · 临时并发上限 {resources.agentLimit}</p>}
      {data.readError && <details className="wx4-disclosure"><summary>读取失败 · 查看原因<span aria-hidden="true">›</span></summary><p className="wx4-detail text-[13px] text-[var(--dim)]">{data.readError}</p></details>}
      {data.stale && !data.readError && <p role="status" className="mt-1 text-[13px] leading-5 text-[var(--dim)]">数据可能已过期：{data.staleReason || "超过新鲜阈值没更新"}，下面不是现况。</p>}
      <ApprovedTabs label="组织流转视图" value={tab} onChange={setTab} items={[{id:"flow",label:"流转"},{id:"review",label:`封驳 ${data.rejections.length}`},{id:"patrol",label:`巡检 ${data.patrol.length}`},{id:"roles",label:"职责"}]}/>
      {tab==="flow"&&<><div role="group" aria-label="流转阶段" style={{display:"grid",gridTemplateColumns:"repeat(3,minmax(0,1fr))",gap:8,marginTop:12}}>{data.stages.map((st,i)=><button key={st.key} type="button" className={`ss-stage${stage===st.key?" ss-stage-on":""}`} aria-pressed={stage===st.key} onClick={()=>setStage(stage===st.key?"":st.key)} style={{position:"relative",minHeight:64,padding:8,animationDelay:`${i*60}ms`,border:"1px solid var(--border)",borderRadius:10,background:stage===st.key?"var(--accent)":"var(--surface-alt)",color:stage===st.key?"var(--on-accent)":"var(--text)"}}><span style={{display:"block",fontSize:12,overflowWrap:"anywhere"}}>{st.label}</span><b key={st.count} className="ss-count" style={{fontSize:22}}>{st.count}</b>{i<data.stages.length-1&&i%3!==2&&<span aria-hidden="true" className="ss-arrow" style={{position:"absolute",right:-9,top:"36%",color:"var(--dim)",zIndex:1,animationDelay:`${i*180}ms`}}>›</span>}</button>)}</div><button className="min-h-[44px] px-2 text-sm text-[var(--accent)]" type="button" aria-pressed={!stage} onClick={()=>setStage("")}>全部阶段</button>
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">任务流转</p>
      {data.tasks.filter(t=>!stage||t.stage===stage).length === 0 && <p className="mt-1 text-[14px] text-[var(--dim)]">{stage ? "该阶段暂无任务。" : "暂无任务。"}</p>}
      {data.tasks.filter(t=>!stage||t.stage===stage).map((t,ti) => (
        <div key={t.id} className="ss-task-row mt-2 text-[14px] leading-6 [overflow-wrap:anywhere]" style={{animationDelay:`${Math.min(ti,8)*45}ms`}}>
          <span className="font-medium text-[var(--text)]">{t.title}</span>
          <span className="text-[var(--dim)]"> · {SS_STAGE[t.stage] ?? t.stage} · {t.dept} · {t.who}</span>
        </div>))}
      </>}{tab==="review"&&<><p className="mt-4 text-[15px] font-semibold text-[var(--text)]">门下封驳</p>
      {data.rejections.length === 0 && <p className="mt-1 text-[14px] text-[var(--dim)]">暂无封驳。</p>}
      {data.rejections.map((r, i) => (
        <p key={i} className="mt-1 text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">{r.task}：{r.reason}</p>))}
      </>}{tab==="patrol"&&<><p className="mt-4 text-[15px] font-semibold text-[var(--text)]">尚书管家巡检</p>
      {data.patrol.length === 0
        ? <p className="mt-1 text-[14px] text-[var(--dim)]">没有卡住的任务。</p>
        : data.patrol.map((n, i) => (
            <p key={i} className="mt-1 text-[14px] leading-6 text-[var(--red)] [overflow-wrap:anywhere]">{n.task}：{n.text}</p>))}
</>}{tab==="roles"&&<div>      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">三省与管家</p>
      {data.roles.map((r,ri) => (
        <div key={r.role} className="ss-seat-row mt-2 flex flex-wrap gap-x-2 text-[14px] leading-6" style={{animationDelay:`${Math.min(ri,8)*45}ms`}}>
          <span className="w-12 shrink-0 font-semibold text-[var(--text)] [overflow-wrap:anywhere]">{r.role}</span>
          <span className="min-w-[52%] flex-1 text-[var(--dim)] [overflow-wrap:anywhere]">{r.duty}</span>
          <span className="w-full pl-14 text-[var(--dim)] [overflow-wrap:anywhere]">{r.who}</span>
        </div>))}
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">六部专长</p>
      {data.departments.map((d,di) => (
        <div key={d.dept} className="ss-seat-row mt-2 flex flex-wrap gap-x-2 text-[14px] leading-6" style={{animationDelay:`${Math.min(di,8)*45}ms`}}>
          <span className="w-12 shrink-0 font-semibold text-[var(--text)] [overflow-wrap:anywhere]">{d.dept}</span>
          <span className="min-w-[52%] flex-1 text-[var(--dim)] [overflow-wrap:anywhere]">{d.duty}</span>
          <span className="w-full pl-14 text-[var(--dim)] [overflow-wrap:anywhere]">{d.who}</span>
        </div>))}
</div>}
    </section>);
}


function RealtimeSearchPanelInner({
  data,
  onRefresh,
  refreshing,
}: {
  data: RealtimeData | null;
  onRefresh: () => void;
  refreshing: boolean;
}) {
  const {ApprovedTabs,DetailLine,HomeSubpage,RT_KIND,listTimeLabel,rtChecked,rtStatus}=useDeps();
  const [tab,setTab]=useState("sources"); const [filter,setFilter]=useState("all"); const [source,setSource]=useState("");
  // 2026-12-18 增补（只增加）：刷新动作真结束（或快照生成时间变了）才报
  // 「已刷新」，不拿点击冒充刷新成功；没新数据也只报已刷新。
  const [justUpdated,setJustUpdated]=useState(false);
  const prevGen=useRef<string|undefined>(undefined);
  const wasRefreshing=useRef(false);
  useEffect(()=>{
    const g=data?.generatedAt;
    const genChanged=Boolean(g&&prevGen.current&&prevGen.current!==g);
    const refreshDone=wasRefreshing.current&&!refreshing;
    prevGen.current=g;
    wasRefreshing.current=refreshing;
    if(genChanged||refreshDone){
      setJustUpdated(true);
      const t=setTimeout(()=>setJustUpdated(false),3200);
      return ()=>clearTimeout(t);
    }
  },[data?.generatedAt,refreshing]);
  if (!data) {
    return (
      <section aria-label="实时搜查" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">实时搜查</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          还没读到搜查数据（未读到或确无数据）。
        </p>
        <button type="button" aria-busy={refreshing||undefined} disabled={refreshing} onClick={onRefresh} className="mt-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--accent)] disabled:opacity-50">{refreshing ? "刷新中…" : "重新读取"}</button>
      </section>
    );
  }
  const c = data.counts;
  const now = Date.now();
  return (
    <div className="space-y-3">
      <section aria-label="实时搜查概况" className="grp px-5 py-4">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-[17px] font-semibold text-[var(--text)]">实时搜查</p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              {data.daemon.running
                ? `常驻在跑${data.daemon.pid ? ` · pid ${data.daemon.pid}` : ""}`
                : "常驻没在跑"}
              {data.daemon.startedAt ? ` · ${listTimeLabel(data.daemon.startedAt)} 起` : ""}
              {" · "}
              {c.sources} 个源
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              最后查 {rtChecked(data.lastCheckedAt ?? "", now)} ·{" "}
              {data.eventsTotal ?? 0} 条变化
              {data.pending ? ` · ${data.pending} 条待插件取走` : ""}
              {data.seq ? ` · 事件序号到 ${data.seq}` : ""}
            </p>
            {!data.wired && (
              <p
                role="status"
                className="mt-1 text-[13px] leading-5 text-[var(--amber)]"
              >
                暂无实时数据
              </p>
            )}
            {data.readError && <details className="wx4-disclosure"><summary>查看连接失败原因<span aria-hidden="true">›</span></summary><p className="wx4-detail text-[13px] text-[var(--dim)]">{data.readError}</p></details>}
          </div>
          <button
            type="button"
            aria-label="刷新实时搜查"
            aria-busy={refreshing || undefined}
            disabled={refreshing}
            onClick={onRefresh}
            className={`rt-refresh flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--accent)]${refreshing ? " rt-refreshing" : ""}${justUpdated && !refreshing ? " rt-updated" : ""}`}
          >
            <span aria-hidden="true" className="rt-refresh-ico">↻</span>
            {refreshing ? "刷新中" : justUpdated ? "已刷新" : "刷新"}
          </button>
        </div>
      </section>

      <ApprovedTabs label="实时搜查视图" value={tab} onChange={setTab} items={[{id:"sources",label:`监控源 ${data.sources.length}`},{id:"events",label:`变化 ${data.events.length}`},{id:"errors",label:`失败 ${data.errors.length}`}]}/>
      {tab==="sources"&&<section aria-label="搜查源" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">搜查源</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          每个源的最后查时间、状态和条目数。
        </p>
        {data.sources.length === 0 ? (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
            {data.readError ? "读取失败，暂无可显示的搜查源。" : "还没有搜查源。"}
          </p>
        ) : (
          <div><ApprovedTabs label="监控状态筛选" value={filter} onChange={setFilter} items={[{id:"all",label:"全部"},{id:"bad",label:"异常"},{id:"unknown",label:"未知"}]}/><div style={{display:"grid",gridTemplateColumns:"repeat(2,minmax(0,1fr))",gap:8,marginTop:12}}>{data.sources.filter(s=>filter==="all"||(filter==="bad"&&(s.status==="error"||s.stale))||(filter==="unknown"&&!['ok','nochange','error'].includes(s.status))).map((s,si)=>{const rtCls=s.stale?"rt-stale":s.status==="error"?"rt-error":s.status==="ok"?"rt-ok":s.status==="nochange"?"rt-nochange":"rt-never";const freshPct=s.lastCheckedAgeSec===null||!s.interval?0:Math.max(4,Math.min(100,100*(1-s.lastCheckedAgeSec/(3*s.interval))));return <button key={s.url} type="button" onClick={()=>setSource(s.url)} aria-label={`监控源 ${s.name}`} aria-haspopup="dialog" aria-pressed={source===s.url} className={`rt-source-card ${rtCls}`} style={{minHeight:76,textAlign:"left",border:"1px solid var(--border)",borderRadius:10,padding:10,animationDelay:`${Math.min(si,8)*55}ms`}}><span style={{color:s.status==="error"?"var(--red)":s.stale?"var(--amber)":s.status==="ok"?"var(--green)":"var(--dim)"}}><span aria-hidden="true" className="rt-dot">●</span> {s.stale?"可能过期":rtStatus(s.status).text}</span><b style={{display:"block",overflowWrap:"anywhere"}}>{s.name}</b><span className="rt-source-meta" style={{overflowWrap:"anywhere"}}>{rtChecked(s.lastCheckedAt,now)}</span><span aria-hidden="true" className="rt-fresh"><span className={`rt-fresh-fill ${rtCls}`} style={{width:`${freshPct}%`}}/></span></button>;})}</div>{!data.sources.some(s=>filter==="all"||(filter==="bad"&&(s.status==="error"||s.stale))||(filter==="unknown"&&!['ok','nochange','error'].includes(s.status)))&&<p className="wx3-meta">此分类没有监控源。</p>}{data.sources.filter(s=>s.url===source).map(s=><HomeSubpage key={s.url} title={s.name} onClose={()=>setSource("")} nested><section className="grp px-4 py-3"><DetailLine label="状态" value={rtStatus(s.status).text}/><DetailLine label="最后检查" value={rtChecked(s.lastCheckedAt,now)}/><DetailLine label="间隔（秒）" value={String(s.interval??"未知")}/><DetailLine label="条目" value={String(s.items??"未知")}/><DetailLine label="连续失败" value={String(s.fails??"未知")}/>{s.hub&&<DetailLine label="推送 hub" value={s.hub}/>}<DetailLine label="错误" value={s.lastError||"未记录"}/>{s.stale&&<p>超过三个间隔没查，可能卡住。</p>}</section></HomeSubpage>)}</div>
        )}
      </section>}

      {tab==="events"&&<section aria-label="变化事件" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">变化事件</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          最近的在前。
        </p>
        {data.events.length === 0 ? (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
            {data.readError ? "读取失败，暂无可显示的变化事件。" : "还没有变化事件。源有更新时这里会出现。"}
          </p>
        ) : (
          <ol className="mt-2 border-t border-[var(--border)]">
            {[...data.events].reverse().map((e, ei) => (
              <li
                key={`${e.seq}-${e.source}-${e.at}`}
                className="rt-event-row border-b border-[var(--border)] py-2.5 last:border-b-0"
                style={{ animationDelay: `${Math.min(ei, 8) * 45}ms` }}
              >
                <div className="flex items-baseline gap-2">
                  <span className="min-w-0 flex-1 text-[15px] font-semibold leading-5 text-[var(--text)] [overflow-wrap:anywhere]">
                    {e.title || RT_KIND[e.kind] || e.kind}
                  </span>
                  <span className="shrink-0 text-[12px] tabular-nums text-[var(--dim)]">
                    {listTimeLabel(e.at)}
                  </span>
                </div>
                <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]">
                  {e.source} · {RT_KIND[e.kind] ?? (e.kind || "事件")}
                  {e.seq ? ` · #${e.seq}` : ""}
                </p>
                {e.link && (
                  <a
                    href={e.link}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={`打开变化链接（新窗口）：${e.title || e.link}`}
                    title={e.link}
                    className="mt-0.5 block min-h-[44px] truncate py-3 text-[13px] leading-5 text-[var(--accent)]"
                  >
                    {e.link}
                  </a>
                )}
                {e.diff && (
                  <details className="mt-1">
                    <summary className="flex min-h-[44px] cursor-pointer items-center text-[13px] leading-5 text-[var(--accent)]">
                      看改动
                    </summary>
                    <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-[12px] bg-[var(--surface-alt)] p-3 text-[12px] leading-5 text-[var(--text)]">
                      {e.diff}
                    </pre>
                  </details>
                )}
              </li>
            ))}
          </ol>
        )}
        {data.events.length > 0 && data.eventsTotal && data.eventsTotal > data.events.length && (
          <p className="mt-2 text-[13px] leading-5 text-[var(--faint)]">
            只显示最近 {data.events.length} 条，共 {data.eventsTotal} 条。
          </p>
        )}
      </section>}

      {tab==="errors" && (
        <section aria-label="搜查错误" className="grp px-5 py-4">
          <p className="text-[17px] font-semibold text-[var(--text)]">失败的源</p>
          {data.errors.length===0&&<p className="wx3-meta">{data.readError ? "读取失败，暂无可显示的失败源。" : "没有失败的源。"}</p>}<ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {data.errors.map((e, i) => (
              <li key={`${e.source}-${i}`} className="rt-error-row py-2 text-[14px] leading-6 [overflow-wrap:anywhere]" style={{ animationDelay: `${Math.min(i, 8) * 45}ms` }}>
                <span className="font-semibold text-[var(--text)]">{e.source}</span>
                <span className="text-[var(--red)]"> · {e.error}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

// Design borrowed from CrewVela (token-hunter/CrewVela, MIT): session-top
// toolbox with cross-session search, task templates with {{占位符}}
// parameters previewed into the draft (never sent directly), Bot daily
// report, and Feishu group questions. Feishu is unbound until a real
// binding exists and says so.
function FeishuPanelInner({ bots, chiefName }: { bots: Bot[]; chiefName: string }) {
  const {usePrefsCtx}=useDeps();
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const feishuQ = useQuery({
    queryKey: ["feishu"],
    queryFn: () => api.getFeishu({}),
  });
  const saved = feishuQ.data;
  const [groupName, setGroupName] = useState<string | null>(null);
  const [responder, setResponder] = useState<string | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const group = groupName ?? saved?.groupName ?? "";
  const responderCn = responder ?? saved?.responderCn ?? chiefName;
  const draftText =
    draft ??
    saved?.draft ??
    `@机器人 现在什么情况？做完几件、谁在干活、有没有等我定的？`;
  const bound = saved?.status === "bound";
  const send = useMutation({
    mutationFn: () => api.feishuSend({ text: draftText.trim() }),
    onSuccess: (r) => {
      setError("");
      setNotice(r.message);
    },
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : "飞书没发出去。");
    },
  });
  const save = useMutation({
    mutationFn: () =>
      api.saveFeishu({ groupName: group.trim(), responderCn, draft: draftText }),
    onSuccess: () => {
      setError("");
      setNotice(bound ? "存好了。" : "存好了。还没绑定。");
      queryClient.invalidateQueries({ queryKey: ["feishu"] });
    },
    onError: (e) => setError(e instanceof Error ? e.message : "没存上，再试一次。"),
  });
  const copyDraft = async () => {
    try {
      await navigator.clipboard.writeText(draftText);
      setError("");
      setNotice("测试提问复制好了，粘到飞书群里就能用。");
    } catch {
      setError("复制没成，长按选中文字手动复制。");
    }
  };
  const sectionStyle = { background: "var(--surface)", borderRadius: 8, overflow: "hidden" };
  const rowStyle = { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, minHeight: 52, padding: "8px 14px" };
  const lineStyle = { borderTop: "1px solid var(--surface-alt)" };
  const fieldStyle = { background: "transparent", border: 0, minWidth: 0, width: "55%", fontSize: 15, color: "var(--text)", textAlign: "right" as const, minHeight: 48 };
  const labelStyle = { fontSize: 13, color: "var(--dim)", margin: "0 14px 7px" };
  const buttonStyle = { minHeight: 48, borderRadius: 6, flex: 1, padding: "8px 12px", fontSize: 15 };
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <section aria-label="飞书绑定状态" style={sectionStyle}>
        <details>
          <summary style={{ ...rowStyle, listStyle: "none", cursor: "pointer" }}>
            <span style={{ fontWeight: 600 }}>飞书连接</span>
            <span style={{ color: feishuQ.isError ? "var(--red)" : bound ? "var(--accent)" : "var(--dim)", fontSize: 14 }}>{feishuQ.isError ? "查询失败" : feishuQ.isPending ? "查询中" : bound ? "已绑定" : "未绑定"}　›</span>
          </summary>
          <div style={{ ...lineStyle, padding: "10px 14px", fontSize: 13, color: "var(--dim)", lineHeight: 1.65 }}>
            <p>{feishuQ.isError ? "查询失败，绑定状态未知。" : bound ? "已绑定，可以往飞书群发消息。" : "未绑定。"}</p>{feishuQ.isError && <button type="button" aria-busy={feishuQ.isFetching||undefined} disabled={feishuQ.isFetching} onClick={() => void feishuQ.refetch()} className="mt-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重新查询</button>}
            {!feishuQ.isPending && !feishuQ.isError && <div style={{ marginTop: 8 }}>{[["应用编号", saved?.hasAppId], ["应用密钥", saved?.hasAppSecret], ["群编号", saved?.hasChatId]].map(([label, ready]) => <div key={String(label)} style={{ display: "flex", justifyContent: "space-between", padding: "4px 0" }}><span>{label}</span><span>{ready ? "已注入" : "未注入"}</span></div>)}</div>}
          </div>
        </details>
      </section>
      <div>
        <p style={labelStyle}>群聊设置</p>
        <section aria-label="飞书预留设置" style={sectionStyle}>
          <label style={rowStyle}><span>飞书群名</span><input {...FIELDS.saveFeishu.groupName} type="text" aria-label="飞书群名" placeholder="未填写" value={group} onChange={(e) => setGroupName(e.target.value)} style={fieldStyle} /></label>
          <label style={{ ...rowStyle, ...lineStyle }}><span>负责回复的人</span><select aria-label="飞书负责回复的人" value={responderCn} onChange={(e) => setResponder(e.target.value)} style={fieldStyle}>{[chiefName, ...bots.map((b) => displayName(b.name))].filter((v,i,arr) => arr.indexOf(v) === i).slice(0,60).map(name => <option key={name} value={name}>{name}</option>)}</select></label>
        </section>
      </div>
      <div>
        <p style={labelStyle}>测试提问</p>
        <section style={{ ...sectionStyle, padding: 14 }}>
          <textarea {...FIELDS.saveFeishu.draft} aria-label="飞书测试提问草稿" placeholder="输入想在飞书群里测试的问题" rows={3} value={draftText} onChange={e => setDraft(e.target.value)} style={{ display: "block", width: "100%", minHeight: 84, resize: "vertical", background: "transparent", fontSize: 15, lineHeight: 1.6, color: "var(--text)" }} />
          <div style={{ ...lineStyle, display: "flex", gap: 8, paddingTop: 10, marginTop: 6 }}>
            <button type="button" aria-label="复制测试提问" disabled={!draftText.trim()} title={!draftText.trim() ? "先写测试提问" : undefined} onClick={() => void copyDraft()} className="disabled:opacity-50" style={{ ...buttonStyle, background: "var(--surface-alt)", color: "var(--text)" }}>复制提问</button>
            {bound && <button type="button" aria-label="把草稿发到飞书群" aria-busy={send.isPending||undefined} disabled={send.isPending || !draftText.trim()} onClick={() => send.mutate()} className="disabled:opacity-50" style={{ ...buttonStyle, background: "var(--accent)", color: "var(--on-accent)" }}>{send.isPending ? "发送中…" : "发到飞书群"}</button>}
          </div>
        </section>
      </div>
      <button type="button" aria-label="存下飞书预留设置" aria-busy={save.isPending||undefined} disabled={save.isPending} onClick={() => save.mutate()} className="disabled:opacity-50" style={{ ...buttonStyle, flex: "none", width: "100%", background: "var(--accent)", color: "var(--on-accent)", fontWeight: 600 }}>{save.isPending ? "保存中…" : "保存设置"}</button>
      {notice && <p role="status" className="text-sm text-[var(--text)] [overflow-wrap:anywhere]">{notice}</p>}
      {error && <p role="alert" className="text-sm text-[var(--red)] [overflow-wrap:anywhere]">{error}</p>}
      <section style={sectionStyle}>
        <details aria-label="绑定步骤"><summary style={{ ...rowStyle, listStyle: "none", cursor: "pointer" }}><span>绑定步骤</span><span style={{ color: "var(--dim)" }}>›</span></summary><div style={{ ...lineStyle, padding: "0 14px 14px" }}>
        <ol className="mt-2 list-decimal space-y-2 pl-5 text-[15px] leading-6 text-[var(--dim)]">
          <li>在飞书开放平台建一个企业自建应用，开启机器人能力，拿到应用编号和密钥。</li>
          <li>把机器人拉进要提问的飞书群，取到群编号；群名填到下面。</li>
          <li>凭据存放在安全保管中。</li>
          <li>事件订阅二选一：长连接常驻进程，或公网回调转发进控制台消息队列。收到的提问进现有队列状态机，不另建一套待我定。</li>
          <li>负责回复的人在下面选好（按中文名）；绑好后这里能直接发测试消息到群里。</li>
        </ol>
        </div></details>
      </section>
    </div>
  );
}


// ---------- 愿景思维导图 / 平台清单 / 费用额度 ----------

// Vision is a real mind map: one centre, six branch lines, two child
// nodes per branch, dashed cross-line dependencies. Drag to pan, pinch
// or +/- to zoom, tap any node for its detail card. Platform and cost
// data are the recorded facts from the brief (2026-12-14); anything not
// recorded says 未记录 / 未连接 — numbers are never invented.

const VISION_LINES: Record<
  string,
  { vision: string; stage: string; next: string; platform: string; sStage: string; sNext: string }
> = {
  "main-project": {
    vision: "通用开放世界小说运行时，模型原生表达、界面退到不可见",
    stage: "测试站持续迭代，创角闭环与表达自主权在攻",
    sStage: "创角闭环在攻",
    sNext: "真机验收",
    next: "第一个完整创角闭环真机验收",
    platform: "多平台协作 · 小总调度",
  },
  egi: {
    vision: "模型自己创造交互，不是套固定组件",
    stage: "解除历史表达限制，认知与可发现性实验中",
    sStage: "解除表达限制",
    sNext: "无预制组合实验",
    next: "无预制组合的真实多模型实验",
    platform: "Claude Code · Sonnet 5",
  },
  k3: {
    vision: "生成与传输的表达内核，模型像写正文一样用组件",
    stage: "内核研发推进中，渲染器已换新",
    sStage: "渲染器已换新",
    sNext: "能力矩阵验证",
    next: "内核能力矩阵与等价性验证",
    platform: "首席科学家带队 · Muse 子代理",
  },
  stream: {
    vision: "边生成边出界面，生成与呈现同步",
    stage: "复刻流式机制，两边同时研发",
    sStage: "两边同时研发",
    sNext: "编译器进生产",
    next: "增量界面编译器落地生产",
    platform: "多平台协作 · 小总调度",
  },
  console: {
    vision: "你看得见、点得动、派得了活的工程控制台",
    stage: "聊天式 + Orca 融入，愿景导图与平台费用补齐中",
    sStage: "导图平台费用",
    sNext: "自动刷新接通",
    next: "数据自动刷新",
    platform: "DeepSeek / Claude Code",
  },
  infra: {
    vision: "Orca 编排、工具与通道稳稳托住六条线",
    stage: "Orca 按需启停，多集群工程制度已立",
    sStage: "工程制度已立",
    sNext: "六线登记补齐",
    next: "六线任务登记与 Git 仓补齐",
    platform: "Orca 编排层",
  },
};
// Phone-first mind map geometry: portrait stage (390x516 design units),
// centre on top, six branches in two columns of three, each branch card
// carries its 当前阶段 / 下一目标 rows inside the card. The stage scales
// uniformly to the container width (aspect-ratio + container-query font
// sizes), so at 320/360/390/430px nothing overflows, clips or truncates.
// Zoom controls live below the stage in normal flow — never overlaid,
// never cut off.
const VISION_LAYOUT: Record<string, { col: 0 | 1; row: 0 | 1 | 2 }> = {
  "main-project": { col: 0, row: 0 },
  egi: { col: 0, row: 1 },
  stream: { col: 0, row: 2 },
  k3: { col: 1, row: 0 },
  console: { col: 1, row: 1 },
  infra: { col: 1, row: 2 },
};
const VISION_W = 390;
const VISION_H = 516;
const VISION_COL_X = [98, 292];
const VISION_ROW_Y = [146, 294, 442];
const VISION_DEPS: { from: string; to: string; label: string; lx: number; ly: number }[] = [
  { from: "k3", to: "egi", label: "内核供表达", lx: 195, ly: 220 },
  { from: "egi", to: "main-project", label: "表达进游戏", lx: 98, ly: 220 },
  { from: "stream", to: "main-project", label: "流式进游戏", lx: 195, ly: 368 },
  { from: "infra", to: "console", label: "数据供控制台", lx: 292, ly: 368 },
];

type VisionDetail = { label: string; value: string }[];
type VisionChild = { id: string; title: string; short: string; detail: VisionDetail };
type VisionBranch = {
  id: string;
  title: string;
  sub: string;
  x: number;
  y: number;
  detail: VisionDetail;
  children: VisionChild[];
};

function VisionMapInner({
  snap,
  bots,
}: {
  snap: Snapshot;
  bots: Bot[];
  compact?: boolean;
}) {
  const {DetailLine,LINES,openGates,taskGroup,useDecisionsCtx,useNow,usePrefsCtx}=useDeps();
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden } = useDecisionsCtx();
  const now = useNow(60000);
  const [selected, setSelected] = useState<string>("centre");
  const [view, setView] = useState({ scale: 1, x: 0, y: 0 });
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ dist: number; scale: number } | null>(null);
  const dragged = useRef(false);

  const centreDetail = useMemo<VisionDetail>(() => {
    const done = snap.tasks.filter((t) => t.status === "DONE").length;
    return [
      { label: "总愿景", value: "通用开放世界小说运行时，模型原生表达、界面退到不可见" },
      { label: "进度", value: snap.dataStatus?.tasksNote && snap.tasks.length === 0 ? "任务还没接通新数据，完成数读不到（空着不等于没活）" : `任务做完 ${done}/${snap.tasks.length} 件` },
      { label: "负责人", value: "小总（总指挥）" },
      { label: "平台模型", value: "Muse · Muse Spark" },
    ];
  }, [snap]);

  const branches = useMemo<VisionBranch[]>(() => {
    const out: VisionBranch[] = [];
    for (const line of LINES) {
      const v = VISION_LINES[line.id];
      const pos = VISION_LAYOUT[line.id];
      if (!v || !pos) continue;
      const tasks = snap.tasks.filter((t) => t.line === line.id);
      const lineDone = tasks.filter((t) => t.status === "DONE").length;
      const running = tasks.filter((t) => taskGroup(t, now) === "running").length;
      const gates = openGates(tasks, decidedHidden).length;
      const owners = [...new Set<string>(tasks.map((t) => t.owner).filter(Boolean))].map(
        (o) => displayName(o),
      );
      const status =
        tasks.length === 0
          ? snap.dataStatus?.tasksNote
            ? "任务还没接通新数据，这条线有没有活还看不到"
            : "还没任务登记到这条线"
          : `${tasks.length} 件任务 · 做完 ${lineDone}${running ? ` · 正在做 ${running}` : ""}${gates ? ` · ${gates} 件等你拍板` : ""}`;
      const ownerText = owners.length
        ? owners.slice(0, 4).join("、") + (owners.length > 4 ? ` 等 ${owners.length} 人` : "")
        : "还没登记负责人";
      out.push({
        id: line.id,
        title: line.name,
        sub: line.desc,
        x: VISION_COL_X[pos.col] ?? 98,
        y: VISION_ROW_Y[pos.row] ?? 146,
        detail: [
          { label: "愿景", value: v.vision },
          { label: "当前阶段", value: v.stage },
          { label: "下一目标", value: v.next },
          { label: "状态", value: status },
          { label: "负责人", value: ownerText },
          { label: "平台模型", value: v.platform },
        ],
        children: [
          {
            id: `${line.id}-stage`,
            title: "当前阶段",
            short: v.sStage,
            detail: [
              { label: "属于", value: line.name },
              { label: "当前阶段", value: v.stage },
              { label: "状态", value: status },
              { label: "负责人", value: ownerText },
              { label: "平台模型", value: v.platform },
            ],
          },
          {
            id: `${line.id}-next`,
            title: "下一目标",
            short: v.sNext,
            detail: [
              { label: "属于", value: line.name },
              { label: "下一目标", value: v.next },
              { label: "状态", value: status },
              { label: "负责人", value: ownerText },
              { label: "平台模型", value: v.platform },
            ],
          },
        ],
      });
    }
    return out;
  }, [snap, now, decidedHidden, displayName]);

  const byId = new Map(branches.map((b) => [b.id, b]));
  const selTitle =
    selected === "centre" ? "主线项目" : (byId.get(selected)?.title ?? "主线项目");
  const selDetail =
    selected === "centre" ? centreDetail : (byId.get(selected)?.detail ?? centreDetail);

  const clampScale = (v: number) => Math.min(2.4, Math.max(1, v));
  const clampPan = (v: number) => Math.min(220, Math.max(-220, v));
  const zoom = (factor: number) =>
    setView((v) => {
      const scale = clampScale(v.scale * factor);
      return scale === 1 ? { scale: 1, x: 0, y: 0 } : { ...v, scale };
    });

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    // Touch: never capture — a vertical finger swipe must scroll the page
    // (touch-action: pan-y hands it to the browser, which cancels our
    // pointer). Capture only mouse/pen drags; pinch still arrives as two
    // pointers because pan-y does not claim pinch-zoom.
    if (e.pointerType !== "touch")
      (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    dragged.current = false;
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      if (a && b)
        gesture.current = {
          dist: Math.hypot(a.x - b.x, a.y - b.y),
          scale: view.scale,
        };
    }
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const prev = pointers.current.get(e.pointerId);
    if (!prev) return;
    const dx = e.clientX - prev.x;
    const dy = e.clientY - prev.y;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const canPan = pointers.current.size === 1 && view.scale > 1;
    const canPinch = pointers.current.size === 2 && gesture.current !== null;
    // Only consume clicks for gestures that actually pan or zoom the map.
    if ((canPan || canPinch) && Math.abs(dx) + Math.abs(dy) > 3)
      dragged.current = true;
    if (pointers.current.size === 2 && gesture.current) {
      const [a, b] = [...pointers.current.values()];
      if (a && b && gesture.current.dist > 0) {
        const dist = Math.hypot(a.x - b.x, a.y - b.y);
        const g = gesture.current;
        setView((v) => ({ ...v, scale: clampScale(g.scale * (dist / g.dist)) }));
      }
    } else if (pointers.current.size === 1 && view.scale > 1) {
      setView((v) => ({ ...v, x: clampPan(v.x + dx), y: clampPan(v.y + dy) }));
    }
  };
  const endPointer = (e: React.PointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) gesture.current = null;
  };
  const pick = (id: string) => {
    // 拖动后 dragged 残留会误吞随后的键盘 Enter 激活，消费一次即清。
    if (dragged.current) { dragged.current = false; return; }
    setSelected(id);
  };

  return (
    <div className="mx-auto w-full max-w-[560px]">
      <p className="px-1 pb-2 text-[13px] leading-5 text-[var(--dim)]">
        点卡片看详情 · 虚线是跨线依赖 · 上下滑动翻页，双指捏合放大
      </p>
      <div
        role="group"
        aria-label="愿景思维导图，点节点看详情，上下滑动翻页，可双指缩放"
        className="vision-stage relative touch-pan-y select-none overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--sidebar)]"
        style={{ aspectRatio: `${VISION_W} / ${VISION_H}` }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endPointer}
        onPointerCancel={endPointer}
      >
        <div
          className="absolute inset-0"
          style={{
            transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
            transformOrigin: "center center",
          }}
        >
          <svg
            className="absolute inset-0 h-full w-full"
            viewBox={`0 0 ${VISION_W} ${VISION_H}`}
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            {branches.map((b) => (
              <path
                key={`c-${b.id}`}
                d={`M 195 62 L 195 ${b.y - 14} Q 195 ${b.y} ${b.x < 195 ? 181 : 209} ${b.y} L ${b.x < 195 ? 186 : 204} ${b.y}`}
                fill="none"
                stroke="var(--accent)"
                strokeWidth={2.5}
                vectorEffect="non-scaling-stroke"
                opacity={0.7}
              />
            ))}
            {VISION_DEPS.map((d) => {
              const a = byId.get(d.from);
              const b = byId.get(d.to);
              if (!a || !b) return null;
              return (
                <path
                  key={`${d.from}-${d.to}`}
                  d={`M ${a.x} ${a.y} Q 195 ${(a.y + b.y) / 2} ${b.x} ${b.y}`}
                  fill="none"
                  stroke="var(--amber)"
                  strokeWidth={2}
                  strokeDasharray="5 4"
                  vectorEffect="non-scaling-stroke"
                  opacity={0.85}
                />
              );
            })}
          </svg>
          {VISION_DEPS.map((d) => (
            <span
              key={`label-${d.from}-${d.to}`}
              aria-hidden="true"
              className="vision-dep-label pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-full bg-[var(--sidebar)] px-1.5 py-px font-medium text-[var(--amber)]"
              style={{
                left: `${(d.lx / VISION_W) * 100}%`,
                top: `${(d.ly / VISION_H) * 100}%`,
              }}
            >
              {d.label}
            </span>
          ))}
          <button
            type="button"
            aria-label="看节点详情：主线项目总愿景"
            aria-pressed={selected === "centre"}
            onClick={() => pick("centre")}
            className="absolute z-20 flex -translate-x-1/2 -translate-y-1/2 flex-col items-center justify-center rounded-2xl ring-1 ring-[var(--accent)] bg-[var(--accent)] px-2 text-center text-[var(--on-accent)] shadow-sm"
            style={{
              left: "50%",
              top: `${(35 / VISION_H) * 100}%`,
              width: `${(168 / VISION_W) * 100}%`,
              height: `${(54 / VISION_H) * 100}%`,
            }}
          >
            <span className="vision-centre-title block font-bold leading-tight">主线项目</span>
            <span className="vision-centre-sub block leading-tight opacity-90 [overflow-wrap:anywhere]">
              通用开放世界小说运行时
            </span>
          </button>
          {branches.map((b) => {
            const branchSelected = selected === b.id;
            // 整卡一个点击区（刑部审加速前端11条件1）：阶段/目标子行是
            // 信息行不是独立小按钮，改非交互文本；点卡任意处开该枝详情，
            // 详情里已有当前阶段/下一目标。布局/卡高/一屏六卡不变，
            // 拖动守卫 pick() 的 dragged 吞点击保留。
            return (
              <button
                key={b.id}
                type="button"
                aria-label={`看节点详情：${b.title}（含当前阶段和下一目标）`}
                aria-pressed={branchSelected}
                onClick={() => pick(b.id)}
                className={`absolute z-10 flex -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border bg-[var(--surface)] text-left shadow-sm ${
                  branchSelected
                    ? "border-[var(--accent)] ring-1 ring-[var(--accent)]"
                    : "border-[var(--border)]"
                }`}
                style={{
                  left: `${(b.x / VISION_W) * 100}%`,
                  top: `${(b.y / VISION_H) * 100}%`,
                  width: `${(176 / VISION_W) * 100}%`,
                  height: `${(132 / VISION_H) * 100}%`,
                  padding: "2cqw",
                }}
              >
                <span className="vision-branch-title block font-semibold leading-tight text-[var(--text)] [overflow-wrap:anywhere]">
                  {b.title}
                </span>
                <span className="vision-branch-sub mt-[0.6cqw] block leading-snug text-[var(--dim)] [overflow-wrap:anywhere]">
                  {b.sub}
                </span>
                <span className="mt-auto block border-t border-[var(--border)] pt-[1.2cqw]">
                  {b.children.map((c) => (
                    <span
                      key={c.id}
                      className="flex w-full items-baseline gap-[1.2cqw] rounded-lg px-[1cqw] py-[0.7cqw] leading-snug"
                    >
                      <span className="vision-child-label shrink-0 text-[var(--faint)]">
                        {c.title === "当前阶段" ? "阶段" : "目标"}
                      </span>
                      <span className="vision-child-text min-w-0 font-medium text-[var(--text)] [overflow-wrap:anywhere]">
                        {c.short}
                      </span>
                    </span>
                  ))}
                </span>
              </button>
            );
          })}
        </div>
      </div>
      <div className="mt-2 grid grid-cols-3 gap-2">
        <button
          type="button"
          aria-label="导图缩小"
          disabled={view.scale <= 1}
          onClick={() => zoom(0.8)}
          className="flex min-h-[48px] items-center justify-center gap-1 rounded-full bg-[var(--surface)] text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
        >
          <span aria-hidden="true" className="text-xl leading-none">−</span> 缩小
        </button>
        <button
          type="button"
          aria-label="导图放大"
          disabled={view.scale >= 2.4}
          onClick={() => zoom(1.25)}
          className="flex min-h-[48px] items-center justify-center gap-1 rounded-full bg-[var(--surface)] text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
        >
          <span aria-hidden="true" className="text-xl leading-none">+</span> 放大
        </button>
        <button
          type="button"
          aria-label="导图回到全图"
          disabled={view.scale === 1 && view.x === 0 && view.y === 0}
          onClick={() => setView({ scale: 1, x: 0, y: 0 })}
          className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface)] text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
        >
          全图
        </button>
      </div>
      <div aria-live="polite" className="obs-item vp-vision-detail mt-2.5 rounded-[24px] bg-[var(--surface)] px-4 py-3">
        <h3 className="text-base font-semibold text-[var(--text)]">{selTitle}</h3>
        <div className="mt-1.5 space-y-1">
          {selDetail.map((d) => (
            <DetailLine key={d.label} label={d.label} value={d.value} />
          ))}
        </div>
      </div>
      <p className="mt-2 px-1 text-[13px] leading-5 text-[var(--faint)]">
        在干活的人 {bots.filter((b) => b.running).length} 个 · 六条线任务登记到线后，状态和负责人会自动跟上。
      </p>
    </div>
  );
}

function VisionPanelInner({ snap, bots }: { snap: Snapshot; bots: Bot[] }) {
  return (
    <div>
      <p className="px-1 pb-2.5 text-[15px] leading-6 text-[var(--dim)]">
        中心是总愿景，六条线各一条主枝，每枝挂当前阶段和下一目标，虚线是跨线依赖。一屏看全貌，点任何节点看详情。
      </p>
      <VisionMapInner snap={snap} bots={bots} />
    </div>
  );
}

// 所有人全景（2026-12-14 串台修复）：不再用编队图谱的绝对定位卡片
// （87 人时卡片层层叠压、搜索与筛选被压住、连线穿过列表）。改成
// 简洁纵向列表：一行一人，搜索独立一行，筛选条吸顶在列表上方
// （不透明底，不与卡片重叠），分页加载，点人进他的对话。
type PeopleFilter = "all" | "running" | "stale" | "stopped" | "idle" | "norecord";

function FleetPanelInner({
  bots,
  chief,
  onBot,
  formalSeats = null,
}: {
  snap: Snapshot;
  bots: Bot[];
  formalSeats?: number | null;
  chief: Bot | null;
  fnOrder: string[];
  sameModel: Map<string, { index: number; total: number }>;
  auto: boolean;
  onBot: (name: string) => void;
}) {
  const {Avatar,cleanRecordText,clusterGroups,fnLabel,listTimeLabel,parseTime,platformOf,shortModel,usePrefsCtx}=useDeps();
  const { displayName, noteOf } = usePrefsCtx();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<PeopleFilter>("all");
  const [visible, setVisible] = useState(30);
  const fleetEndRef = useRef<HTMLParagraphElement>(null);
  const q = query.trim().toLowerCase();
  const bucket = (b: Bot): Exclude<PeopleFilter, "all"> =>
    b.running ? "running" : b.stale ? "stale" : b.stopped ? "stopped" : b.count > 0 ? "idle" : "norecord";
  const counts: Record<PeopleFilter, number> = {
    all: bots.length,
    running: bots.filter((b) => bucket(b) === "running").length,
    stale: bots.filter(b=>bucket(b)==="stale").length,
    stopped: bots.filter(b=>bucket(b)==="stopped").length,
    idle: bots.filter((b) => bucket(b) === "idle").length,
    norecord: bots.filter((b) => bucket(b) === "norecord").length,
  };
  const rank = (b: Bot) =>
    b.name === chief?.name ? 0 : b.running ? 1 : b.stale ? 2 : 3;
  const list = bots
    .filter(
      (b) =>
        (filter === "all" || bucket(b) === filter) &&
        (!q ||
          `${displayName(b.name)} ${fnLabel(b.fn)} ${platformOf(b.model, b.name, b.fn)} ${shortModel(b.model)}`
            .toLowerCase()
            .includes(q)),
    )
    .sort(
      (a, b) =>
        rank(a) - rank(b) ||
        (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0) ||
        b.count - a.count,
    );
  const groups = clusterGroups(list, []);
  const grouped = groups.flatMap((g) => g.bots.map((bot, i) => ({bot, first: i === 0, count: g.bots.length, department: g.fn})));
  const shown = grouped.slice(0, visible);
  const filters: { id: PeopleFilter; label: string }[] = [
    { id: "all", label: "全部" },
    { id: "running", label: "运行中" },
    { id: "stale", label: "可能卡住" }, { id: "stopped", label: "已停" }, { id: "idle", label: "空闲" },
    { id: "norecord", label: "无记录" },
  ];
  const statusOf = (b: Bot) =>
    b.running
      ? { word: "正在干活", color: "var(--green)" }
      : b.stale
        ? { word: "可能卡住", color: "var(--amber)" }
        : b.stopped
          ? { word: "已停", color: "var(--faint)" }
          : b.count > 0
          ? { word: "没在跑", color: "var(--faint)" }
          : { word: "无记录", color: "var(--border)" };
  return (
    <div>
      <section className="grp p-3 space-y-3" aria-label="团队人员状态"><div className="flex items-center gap-3"><div className="shrink-0 text-center"><b className="text-2xl">{formalSeats ?? "—"}</b><p className="wx3-meta">正式席位</p><p className="wx3-meta">小弟{counts.running}个在跑</p></div><div className="min-w-0 flex-1"><div aria-hidden="true" className="flex h-3 overflow-hidden rounded-full bg-[var(--surface-alt)]">{filters.slice(1).map((f,i)=><span key={f.id} style={{flex:counts[f.id],background:["var(--green)","var(--amber)","var(--dim)","var(--faint)","var(--border)"][i],transition:"flex 240ms"}}/>)}</div><div className="mt-2 grid grid-cols-2 gap-1">{filters.slice(1).map(f=><button key={f.id} type="button" aria-label={`只看${f.label}的人，共 ${counts[f.id]} 个`} aria-pressed={filter===f.id} onClick={()=>{setFilter(f.id);setVisible(30)}} className="min-h-[44px] px-1 text-left text-sm">{f.label} <b>{counts[f.id]}</b></button>)}</div></div></div><p className="wx3-meta">口径：正式人数只算三省六部制度席位；集群临时Agent是小弟单独计数，心跳新鲜未收工才算在跑，历史登记归档不计人数。</p></section>
      {/* 搜索 + 筛选吸顶：不透明米黄底，滚动时盖住列表但不与卡片叠压混排 */}
      <div className="sticky top-0 z-10 -mx-1 bg-[var(--bg)] px-1 pb-2.5 pt-1">
        <input
          type="search"
          aria-label="按名字、职能或平台找人"
          placeholder="按名字、职能或平台找人"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setVisible(30);
          }}
          onKeyDown={(e) => { if (e.key === "Escape" && query) { e.preventDefault(); setQuery(""); setVisible(30); } }}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        <div
          className="chips-scroll mt-2 flex gap-2 overflow-x-auto pb-0.5"
          role="group"
          aria-label="按状态筛选"
        >
          {filters.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={filter === f.id}
              aria-label={`只看${f.label}的人，共 ${counts[f.id]} 个`}
              onClick={() => {
                setFilter(f.id);
                setVisible(30);
              }}
              className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                filter === f.id
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--surface)] text-[var(--dim)]"
              }`}
            >
              {f.label} {counts[f.id]}
            </button>
          ))}
        </div>
      </div>
      <div className="wx-contacts grp grp-divide">
        {shown.map(({bot: b, first, count, department}) => {
          const st = statusOf(b);
          const note = noteOf(b.name);
          return (
            <div key={b.name}>
            {first && <p className="wx-contact-group">{department} · {count} 人</p>}
            <button
              type="button"
              aria-label={`打开${displayName(b.name)}的档案，${st.word}，${fnLabel(b.fn)}`}
              onClick={() => onBot(b.name)}
              className="person-row flex w-full items-center text-left hover:bg-[var(--surface-alt)]"
            >
              <Avatar
                name={b.name}
                running={b.running}
                chief={b.name === chief?.name}
                size={44}
              />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2">
                  <span
                    aria-hidden="true"
                    className={`h-2.5 w-2.5 shrink-0 rounded-full ${b.running ? "live-dot" : ""}`}
                    style={{ background: st.color }}
                  />
                  <span className="one-line min-w-0 text-[17px] font-semibold leading-6 text-[var(--text)]">
                    {displayName(b.name)}
                    {b.name === chief?.name && (
                      <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">
                        总指挥
                      </span>
                    )}
                  </span>
                  <span className="shrink-0 text-[13px] font-medium" style={{ color: st.color }}>
                    {st.word}
                  </span>
                </span>
                <span className="one-line mt-0.5 block text-[14px] leading-5 text-[var(--dim)]">
                  {fnLabel(b.fn)}
                  {note ? ` · ${note}` : ""}
                  {b.running && b.task
                    ? ` · ${cleanRecordText(b.task)}`
                    : b.latest
                      ? ` · ${cleanRecordText(b.latest)}`
                      : ""}
                </span>
              </span>
              <span className="shrink-0 self-start pt-0.5 text-[12px] tabular-nums text-[var(--faint)]">
                {b.last ? listTimeLabel(b.last) : ""}
              </span>
            </button></div>
          );
        })}
        {list.length === 0 && (
          <p className="py-12 text-center text-[15px] text-[var(--dim)]">
            没有这样的人，换个词或换个筛选看看。
          </p>
        )}
      </div>
      {list.length > shown.length && (
        <button
          type="button"
          aria-label={`再看 30 个人，还剩 ${list.length - shown.length} 个`}
          onClick={() => { const next = visible + 30; setVisible(next); if (next >= list.length) requestAnimationFrame(() => fleetEndRef.current?.focus()); }}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
        >
          再看 30 个（已显示 {shown.length} / {list.length} 人）
        </button>
      )}
      {list.length > 0 && list.length <= shown.length && list.length > 30 && (
        <p ref={fleetEndRef} tabIndex={-1} className="py-3 text-center text-[13px] tabular-nums text-[var(--faint)]">
          {list.length} 个人都显示完了
        </p>
      )}
    </div>
  );
}

type SettingsRow = {
  label: string;
  icon: string;
  meta?: string;
  sub?: string;
  run?: () => void;
};

// 设置：账户卡 + 自定义卡 + 分组大圆角卡列表，底部搜索设置胶囊（照截图）.
function SettingsPageInner({
  chiefKey,
  chiefCn,
  groups,
  query,
  setQuery,
  footer,
}: {
  chiefKey: string;
  chiefCn: string;
  groups: SettingsRow[][];
  query: string;
  setQuery: (v: string) => void;
  footer: string;
}) {
  const {Avatar,BottomSearch,ICON,Icon}=useDeps();
  const q = query.trim().toLowerCase();
  const accountMatches = !q || "账户 我".includes(q);
  const match = (r: SettingsRow) =>
    !q || `${r.label} ${r.meta ?? ""} ${r.sub ?? ""}`.toLowerCase().includes(q);
  const shownGroups = groups
    .map((g) => g.filter(match))
    .filter((g) => g.length > 0);
  const row = (r: SettingsRow) => {
    const inner = (<>
      <span className="s-ico">
        <Icon d={r.icon} size={21} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[17px] leading-6 text-[var(--text)] [overflow-wrap:anywhere]">
          {r.label}
        </span>
        {r.sub && (
          <span className="block text-[14px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]">
            {r.sub}
          </span>
        )}
      </span>
      {r.meta && (
        <span className="s-meta shrink-0 text-[14.5px] tabular-nums text-[var(--dim)]">
          {r.meta}
        </span>
      )}
      {r.run && <span className="shrink-0 text-[var(--faint)]"><Icon d={ICON.chevRight} size={18} /></span>}
    </>);
    // 无动作的行不是按钮：不进 Tab 序、不冒充可点；有动作的行标签带副文与 meta。
    return r.run ? (
      <button key={r.label} type="button" aria-label={[r.label, r.sub, r.meta].filter(Boolean).join("，")} onClick={r.run} className="settings-row flex w-full items-center text-left hover:bg-[var(--surface-alt)]">{inner}</button>
    ) : (
      <div key={r.label} className="settings-row flex w-full items-center text-left">{inner}</div>
    );
  };
  return (
    <div className="wx3-settings space-y-3">
      {accountMatches && (
        <div className="grp grp-divide">
          <div className="flex min-h-[62px] items-center gap-4 px-5 py-3">
            <Avatar name={chiefKey} chief size={34} />
            <span className="flex-1 text-[17px] text-[var(--text)]">账户</span>
            <span className="text-[15px] text-[var(--dim)]">我</span>
          </div>
          <div className="flex min-h-[62px] items-center gap-4 px-5 py-3">
            <span className="shrink-0 text-[var(--text)]">
              <Icon d={ICON.refresh} size={24} />
            </span>
            <span className="flex-1 text-[17px] text-[var(--text)]">总指挥</span>
            <span className="text-[15px] text-[var(--dim)]">{chiefCn}</span>
          </div>
        </div>
      )}
      {shownGroups.map((g, i) => (
        <div key={i} className="grp grp-divide">
          {g.map(row)}
        </div>
      ))}
      {q && !accountMatches && shownGroups.length === 0 && (
        <p className="py-10 text-center text-[15px] text-[var(--dim)]">
          设置里没有这个，换个词试试。
        </p>
      )}
      <p className="px-2 text-[14px] leading-6 text-[var(--dim)]">{footer}</p>
      <BottomSearch
        value={query}
        onChange={setQuery}
        placeholder="搜索设置"
        label="搜索设置"
      />
    </div>
  );
}

// 站点：标题下分段（由你所有/与我共享），列表行缩略图+名字+状态，
// 底部搜索胶囊（照截图）。由你所有 = 六条线/仓；与我共享 = 集群工作区。
function SitesPageInner({
  snap,
  bots,
  fnOrder,
  tab,
  setTab,
  query,
  setQuery,
  open,
  setOpen,
  onTasks,
  onComposeLine,
  onOpenRoom,
}: {
  snap: Snapshot;
  bots: Bot[];
  fnOrder: string[];
  tab: "mine" | "shared";
  setTab: (t: "mine" | "shared") => void;
  query: string;
  setQuery: (v: string) => void;
  open: string;
  setOpen: (v: string) => void;
  onTasks: () => void;
  onComposeLine: (name: string) => void;
  onOpenRoom: (room: RoomRef) => void;
}) {
  const {ApprovedTabs,BottomSearch,DetailLine,GitSection,HomeSubpage,ICON,Icon,LINES,clusterGroups,clusterRoomRef,fnLabel,gitShort,plainTaskTitle,usePrefsCtx}=useDeps();
  const { displayName } = usePrefsCtx(); const [projectTab,setProjectTab]=useState("tasks");
  const q = query.trim().toLowerCase();
  const lineRows = LINES.map((line) => {
    const repo = line.gitKey
      ? snap.git.repos.find((r) => r.key === line.gitKey)
      : undefined;
    const tasks = snap.tasks.filter((t) => t.line === line.id);
    const done = tasks.filter((t) => t.status === "DONE").length;
    const running = tasks.filter((t) => t.status === "RUNNING").length;
    return { line, repo, tasks, done, running };
  }).filter(
    ({ line }) => !q || `${line.name} ${line.desc}`.toLowerCase().includes(q),
  );
  const extraRepos = snap.git.repos.filter(
    (r) => !LINES.some((l) => l.gitKey === r.key) &&
      (!q || `${r.name || ""} ${r.pathLabel || ""}`.toLowerCase().includes(q)),
  );
  const clusters = clusterGroups(bots, fnOrder).filter(
    (c) => !q || fnLabel(c.fn).toLowerCase().includes(q),
  );
  const seg = (id: "mine" | "shared", label: string) => (
    <button
      key={id}
      type="button"
      aria-pressed={tab === id}
      aria-label={label}
      onClick={() => setTab(id)}
      className={`flex min-h-[52px] items-center rounded-full px-6 py-2.5 text-[17px] ${
        tab === id
          ? "bg-[var(--hover)] font-semibold text-[var(--text)]"
          : "font-medium text-[var(--dim)]"
      }`}
    >
      {label}
    </button>
  );
  return (
    <div>
      <div className="flex items-center gap-1" role="group" aria-label="站点分类">
        {seg("mine", "由你所有")}
        {seg("shared", "与我共享")}
      </div>
      {tab === "mine" ? (
        <div className="mt-4">
          {lineRows.map(({ line, repo, tasks, done, running }) => {
            const expanded = open === line.id;
            return (
              <div key={line.id} className="border-b border-[var(--border)]">
                <button
                  type="button"
                  aria-haspopup="dialog"
                  aria-label={`${line.name}，${line.desc}`}
                  onClick={() => {setOpen(line.id);setProjectTab("tasks");}}
                  className="flex min-h-[76px] w-full items-center gap-4 px-1 py-3 text-left hover:bg-[var(--surface-alt)]"
                >
                  <span
                    aria-hidden="true"
                    className="grid h-[54px] w-[54px] shrink-0 place-items-center rounded-[16px] border border-[var(--border)] bg-[var(--surface-alt)] text-[20px] font-semibold text-[var(--text)]"
                  >
                    {line.name.slice(0, 1)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="one-line block text-[17px] font-semibold leading-6 text-[var(--text)]">
                      {line.name}
                    </span>
                    <span className="one-line block text-[14px] leading-5 text-[var(--dim)]">
                      {tasks.length > 0
                        ? `${tasks.length} 件任务 · 做完 ${done} 件${running ? ` · ${running} 件在做` : ""}`
                        : line.desc}
                      {repo ? ` · ${gitShort(repo)}` : ""}
                    </span>
                  </span>
                  <span
                    aria-hidden="true"
                    className={`chevron shrink-0 text-[var(--faint)] ${expanded ? "open" : ""}`}
                  >
                    ›
                  </span>
                </button>
                {expanded && (
                  <HomeSubpage title={line.name} onClose={()=>setOpen("")}><section className="grp px-4 py-3 space-y-3"><p>{line.desc}</p><p className="text-xl font-semibold">{done} / {tasks.length} 件完成</p><div style={{height:8,borderRadius:4,background:"var(--surface-alt)",overflow:"hidden"}}><div style={{height:"100%",background:"var(--accent)",width:`${tasks.length?done/tasks.length*100:0}%`}}/></div><ApprovedTabs label="项目详情分类" value={projectTab} onChange={setProjectTab} items={[{id:"tasks",label:"任务"},{id:"repo",label:"仓库"},{id:"deploy",label:"部署与验收"}]}/>{projectTab==="tasks"&&<>{tasks.map(t=><DetailLine key={t.id} label={plainTaskTitle(t)} value={t.status}/>)}{!tasks.length&&<p className="wx3-meta">没有已关联任务</p>}</>}{projectTab==="repo"&&(repo?<><DetailLine label="仓库位置" value={repo.pathLabel}/><GitSection snap={{...snap,git:{...snap.git,repos:[repo]}}}/></>:<p>{line.gitNote||"还没登记 git 仓。"}</p>)}{projectTab==="deploy"&&<><DetailLine label="最近提交" value={repo?.lastCommit||"未记录"}/><p className="wx3-meta">暂无部署记录。</p>{tasks.filter(t=>t.status==="VERIFYING"||t.status==="FAILED").map(t=><details key={t.id}><summary className="flex min-h-[44px] cursor-pointer items-center [overflow-wrap:anywhere]">{plainTaskTitle(t)} · {t.status}</summary><p className="[overflow-wrap:anywhere]">{t.evidence||"暂无验收证据"}</p></details>)}</>}                    <div className="flex flex-wrap gap-2 pt-1">
                      <button
                        type="button"
                        onClick={()=>{setOpen("");onTasks();}}
                        className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 py-2.5 text-[15px] font-medium text-[var(--on-accent)]"
                      >
                        看这条线的任务
                      </button>
                      <button
                        type="button"
                        onClick={() => {setOpen("");onComposeLine(line.name);}}
                        className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-5 py-2.5 text-[15px] font-medium text-[var(--text)]"
                      >
                        跟总指挥说这个站点
                      </button>
                    </div>
</section></HomeSubpage>
                )}
              </div>
            );
          })}
          {extraRepos.map((repo) => (
            <div
              key={repo.key}
              className="flex min-h-[76px] items-center gap-4 border-b border-[var(--border)] px-1 py-3"
            >
              <span
                aria-hidden="true"
                className="grid h-[54px] w-[54px] shrink-0 place-items-center rounded-[16px] border border-[var(--border)] bg-[var(--surface-alt)] text-[var(--text)]"
              >
                <Icon d={ICON.folder} size={24} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="one-line block text-[17px] font-semibold leading-6 text-[var(--text)]">
                  {repo.name || repo.pathLabel}
                </span>
                <span className="one-line block text-[14px] leading-5 text-[var(--dim)]">
                  {gitShort(repo)}
                </span>
              </span>
            </div>
          ))}
          {lineRows.length === 0 && extraRepos.length === 0 && (
            <p className="py-16 text-center text-[15px] text-[var(--dim)]">
              {q ? "没有这个站点，换个词试试。" : "还没读到站点，刷新看看。"}
            </p>
          )}
        </div>
      ) : (
        <div className="mt-4">
          {clusters.map((c) => {
            const running = c.bots.filter((b) => b.running).length;
            return (
              <button
                key={c.fn}
                type="button"
                aria-label={`打开${fnLabel(c.fn)}群工作区`}
                onClick={() => onOpenRoom(clusterRoomRef(c.fn, c.bots, displayName))}
                className="flex min-h-[76px] w-full items-center gap-4 border-b border-[var(--border)] px-1 py-3 text-left hover:bg-[var(--surface-alt)]"
              >
                <span
                  aria-hidden="true"
                  className="grid h-[54px] w-[54px] shrink-0 place-items-center rounded-[16px] border border-[var(--border)] bg-[var(--surface-alt)] text-[var(--text)]"
                >
                  <Icon d={ICON.users} size={24} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="one-line block text-[17px] font-semibold leading-6 text-[var(--text)]">
                    {fnLabel(c.fn)}群
                  </span>
                  <span className="one-line block text-[14px] leading-5 text-[var(--dim)]">
                    {c.bots.length} 个人共享这个工作区
                    {running ? ` · ${running} 人在干活` : ""}
                  </span>
                </span>
                <span className="shrink-0 text-[var(--faint)]">
                  <Icon d={ICON.chevRight} size={18} />
                </span>
              </button>
            );
          })}
          {clusters.length === 0 && (
            <p className="py-16 text-center text-[15px] text-[var(--dim)]">
              {q ? "没有这个共享工作区，换个词试试。" : "没有共享的工作区。"}
            </p>
          )}
        </div>
      )}
      <BottomSearch
        value={query}
        onChange={setQuery}
        placeholder="搜索网站"
        label="搜索站点"
      />
    </div>
  );
}

export function SanshengPanel(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><SanshengPanelInner {...rest} /></DepsCtx.Provider>; }
export function RealtimeSearchPanel(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><RealtimeSearchPanelInner {...rest} /></DepsCtx.Provider>; }
export function FeishuPanel(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><FeishuPanelInner {...rest} /></DepsCtx.Provider>; }
export function VisionMap(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><VisionMapInner {...rest} /></DepsCtx.Provider>; }
export function VisionPanel(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><VisionPanelInner {...rest} /></DepsCtx.Provider>; }
export function FleetPanel(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><FleetPanelInner {...rest} /></DepsCtx.Provider>; }
export function SettingsPage(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><SettingsPageInner {...rest} /></DepsCtx.Provider>; }
export function SitesPage(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><SitesPageInner {...rest} /></DepsCtx.Provider>; }
