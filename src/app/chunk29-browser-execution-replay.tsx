// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 8846–9107 行。
import { activityText, ApprovedTabs, DecisionOptionCard, HomePageRow, HomeSubpage, plainTaskTitle, type Snapshot, STATUS_LABEL, StatusDot, type Task, taskStale, useDecisionsCtx } from "./index";
import { useEffect, useMemo, useState } from "./externals";

// 浏览器任务卡（browser-use 式一步一行）：事件源未连接，明标不编步骤；
// 撞验证的两个选项可以直接发给总指挥。
// Authorized component #39: shared browser-event replay, read-only and evidence-bound.
export function BrowserExecutionReplay({ events }: { events: Snapshot["browserEvents"] }) {
  type Event = Snapshot["browserEvents"][number];
  const groups = useMemo(() => {
    const map = new Map<string, Event[]>();
    for (const e of events ?? []) {
      if (e.source === "comms-mention") continue;
      const key = String(e.taskId || "未归属任务");
      const list = map.get(key) ?? []; list.push(e); map.set(key, list);
    }
    // Preserve source order when timestamps are unavailable; never manufacture missing steps.
    return [...map.entries()].map(([id,list]) => ({id, list: list.every(e => e.ts && Number.isFinite(Date.parse(e.ts))) ? [...list].sort((a,b)=>Date.parse(a.ts)-Date.parse(b.ts)) : list}));
  }, [events]);
  const [task,setTask] = useState("");
  const [selected,setSelected] = useState<string|null>(null);
  const [playing,setPlaying] = useState(false);
  const [speed,setSpeed] = useState(1);
  const [failedImage,setFailedImage] = useState("");
  const group = groups.find(g=>g.id===task) ?? groups[0];
  const list = group?.list ?? [];
  const keyOf = (e:Event,i:number) => String(e.id || `${e.ts}-${e.step}-${i}`);
  const found = selected===null ? -1 : list.findIndex((e,i)=>keyOf(e,i)===selected);
  const pos = found>=0 ? found : Math.max(0,list.length-1);
  const current = list[pos];
  
  const word = (s:string) => ({running:"执行中",done:"本步完成",timeout:"超时",waiting_user:"等待接管",failed:"失败",idle_unknown:"闲置 · 结果未知"} as Record<string,string>)[s] ?? (s || "状态未知");
  const tone = (s:string) => s==="failed"||s==="timeout"||s==="waiting_user" ? "var(--red)" : s==="done" ? "var(--green)" : "var(--dim)";
  const time = (s:string) => { const n=Date.parse(s);return Number.isFinite(n)?new Date(n).toLocaleString("zh-CN",{hour12:false,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"}):s||"时间未记录"; };
  const jump = (n:number) => {setPlaying(false); if(list[n])setSelected(keyOf(list[n],n));};
  useEffect(()=>{
    if(!playing || pos>=list.length-1){if(playing)setPlaying(false);return;}
    const timer=window.setTimeout(()=>{if(document.visibilityState!=="visible"){setPlaying(false);return;}const n=pos+1;setSelected(keyOf(list[n],n));if(n===list.length-1)setPlaying(false);},1000/speed);
    return ()=>window.clearTimeout(timer);
  },[playing,pos,list,speed]);
  useEffect(()=>{const stop=()=>{if(document.visibilityState!=="visible")setPlaying(false);};document.addEventListener("visibilitychange",stop);return()=>document.removeEventListener("visibilitychange",stop);},[]);
  // Only display supplied raster data or an explicit same-origin HTTP(S) image URL.
  // Local paths / arbitrary external URLs are evidence references, not fetchable screenshots.
  const raw = typeof current?.screenshot === "string" ? current.screenshot.trim() : "";
  let imageSrc = "";
  if (/^data:image\/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(raw)) imageSrc=raw;
  else if (/^https?:\/\//i.test(raw)) {try{const u=new URL(raw);if(u.origin===window.location.origin && !u.username && !u.password && /\.(png|jpe?g|webp|gif)$/i.test(u.pathname))imageSrc=u.href;}catch{/* unsupported reference */}}
  if(!current) return <div aria-label="浏览器执行轨迹"><p className="text-[14px] leading-6 text-[var(--dim)]">暂无浏览器步骤记录。</p></div>;
  const flagged = list.filter(e=>["failed","timeout","waiting_user"].includes(e.state)).length;
  return <div aria-label="浏览器执行轨迹" className="space-y-3 min-w-0">
    <div className="flex flex-wrap items-center gap-2 text-[13px] text-[var(--dim)]"><span>"回放"</span><span className="ml-auto tabular-nums">{groups.length} 个任务 · {list.length} 步</span></div>
    {groups.length>1 && <select aria-label="选择回放任务" value={group.id} onChange={e=>{setTask(e.target.value);setSelected(null);setPlaying(false);}} className="min-h-[44px] w-full min-w-0 rounded-xl bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">{groups.map(g=><option key={g.id} value={g.id}>{g.list[g.list.length-1]?.title||g.id} · {g.list.length}步</option>)}</select>}
    <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
      <div className="flex items-center gap-2 border-b border-[var(--border)] px-3 py-2"><span aria-hidden="true" className="text-[var(--dim)]">◎</span><span className="min-w-0 flex-1 break-all text-[12px] text-[var(--dim)]">{current.url||"地址未记录"}</span><span className="shrink-0 text-[11px]" style={{color:tone(current.state)}}>{word(current.state)}</span></div>
      {imageSrc && failedImage!==imageSrc ? <img key={imageSrc} src={imageSrc} alt={`步骤 ${pos+1} 的已记录截图`} onError={()=>setFailedImage(imageSrc)} referrerPolicy="no-referrer" className="block max-h-[320px] w-full object-contain bg-[var(--surface-alt)]"/> : <div className="flex min-h-[108px] flex-col items-center justify-center gap-1 bg-[var(--surface-alt)] px-4 py-5 text-center"><span aria-hidden="true" className="text-[24px] text-[var(--dim)]">▧</span><span className="text-[13px] text-[var(--dim)]">{!raw?"本步没有截图记录":failedImage===imageSrc&&imageSrc?"截图加载失败":"暂无截图"}</span></div>}
      <div className="space-y-1 px-3 py-3"><p className="break-words text-[15px] font-semibold text-[var(--text)]">{current.step||"步骤未记录"}</p>{current.title&&<p className="break-words text-[13px] text-[var(--dim)]">{current.title}</p>}<p className="tabular-nums text-[12px] text-[var(--dim)]">{time(current.ts)}</p>{current.note&&<p className="whitespace-pre-wrap break-words text-[13px] leading-5 text-[var(--dim)]">{current.note}</p>}{raw&&!raw.startsWith("data:")&&<p className="break-all text-[12px] text-[var(--dim)]">截图来源：{raw}</p>}</div>
    </div>
    <div className="space-y-1" aria-label="轨迹回放控制">
      <div className="flex items-center justify-between gap-2 text-[12px] text-[var(--dim)]"><span>第 {pos+1} / {list.length} 步</span><span>{flagged?`${flagged} 条异常或接管记录`:"未记录异常或接管"}</span></div>
      <input aria-label="拖动浏览器回放进度" type="range" min={0} max={Math.max(0,list.length-1)} value={pos} disabled={list.length<2} onChange={e=>jump(Number(e.target.value))} style={{accentColor:"var(--accent)",width:"100%",height:36}}/>
      <div className="flex items-center justify-between gap-1">
        <button type="button" aria-label="上一步浏览器轨迹" disabled={pos===0} onClick={()=>jump(pos-1)} className="min-h-[44px] min-w-[44px] rounded-xl bg-[var(--surface-alt)] px-2 text-[14px] disabled:opacity-40">‹ 上一步</button>
        <button type="button" aria-label={playing?"暂停轨迹回放":"播放轨迹回放"} disabled={list.length<2} onClick={()=>{if(playing){setPlaying(false);return;}if(pos===list.length-1)setSelected(keyOf(list[0],0));setPlaying(true);}} className="min-h-[44px] flex-1 rounded-xl bg-[var(--accent)] px-2 text-[14px] text-[var(--on-accent)] disabled:opacity-40">{playing?"Ⅱ 暂停":"▷ 播放"}</button>
        <button type="button" aria-label="下一步浏览器轨迹" disabled={pos>=list.length-1} onClick={()=>jump(pos+1)} className="min-h-[44px] min-w-[44px] rounded-xl bg-[var(--surface-alt)] px-2 text-[14px] disabled:opacity-40">下一步 ›</button>
        <select aria-label="回放速度" value={speed} onChange={e=>setSpeed(Number(e.target.value))} className="min-h-[44px] rounded-xl bg-[var(--surface-alt)] px-1 text-[13px]"><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option></select>
      </div>
      <p className="text-[11px] text-[var(--faint)]">按记录顺序回放。</p>
    </div>
    <div className="flex items-center justify-between text-[13px]"><span className="font-semibold">完整步骤</span><button type="button" className="min-h-[44px] text-[var(--accent)]" onClick={()=>{const i=list.findIndex(e=>["failed","timeout","waiting_user"].includes(e.state));if(i>=0)jump(i);}} disabled={!flagged} title={!flagged ? "没有异常步骤" : undefined}>定位异常</button></div>
    <div aria-label="浏览器步骤时间轴" className="max-h-[290px] overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)]" style={{scrollbarWidth:"thin"}}>
      {list.map((e,i)=><button key={`${keyOf(e,i)}-${i}`} type="button" aria-current={i===pos?"step":undefined} aria-label={`查看浏览器步骤 ${i+1}`} onClick={()=>jump(i)} className="flex min-h-[54px] w-full items-start gap-2 border-b border-[var(--border)] px-3 py-2 text-left last:border-b-0" style={{background:i===pos?"var(--surface-alt)":"var(--surface)"}}><span className="mt-1 grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] tabular-nums" style={{background:i===pos?"var(--accent)":"var(--bg)",color:i===pos?"var(--on-accent)":"var(--dim)"}}>{i+1}</span><span className="min-w-0 flex-1"><span className="block break-words text-[13px] text-[var(--text)]">{e.step}</span><span className="block text-[11px] text-[var(--dim)]">{time(e.ts)}</span></span><span className="shrink-0 text-[11px]" style={{color:tone(e.state)}}>{word(e.state)}</span></button>)}
    </div>
  </div>;
}

export function BrowserTaskCard({ snap, onAsk }: { snap: Snapshot; onAsk: (text: string) => void }) {
  const [open, setOpen] = useState(false);
  return <section aria-label="浏览器任务" className="rounded-[24px] bg-[var(--surface)] px-5 py-1">
    <HomePageRow title="浏览器任务" value={`${snap.browserEvents.length} 条步骤记录`} onClick={()=>setOpen(true)}/>
    {open && <HomeSubpage title="浏览器任务回放" onClose={()=>setOpen(false)} nested>
      <BrowserExecutionReplay events={snap.browserEvents}/>
          <p className="text-[15px] leading-6 text-[var(--dim)]">
            撞到人机验证时记住：换一个 IP 再试，机房 IP 必撞验证。
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              aria-label="浏览器任务撞验证：换 IP 重试"
              onClick={() =>
                onAsk("浏览器任务撞验证了：换一个 IP 重试，别用机房 IP 硬撞。")
              }
              className="flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)]"
            >
              换 IP 重试
            </button>
            <button
              type="button"
              aria-label="浏览器任务：我来接管"
              onClick={() => onAsk("浏览器任务我来接管，你把页面停在验证那一步等我。")}
              className="flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]"
            >
              我来接管
            </button>
          </div>
    </HomeSubpage>}
  </section>;
}

// 任务依赖分层（langgraph 状态机 + n8n 汇合）：竖排分层，点卡只亮
// 上下游其余变淡；汇合卡写清差哪条线；拍板卡点选回写；失败回池明标。
export function TaskDag({
  snap,
  now,
  chiefName,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
}: {
  snap: Snapshot;
  now: number;
  chiefName: string;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
}) {
  const [selected, setSelected] = useState<string>(""); const [mode,setMode]=useState("list");
  const { hidden: decidedHidden, cardHidden } = useDecisionsCtx();
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  // 未做完的 + 它们直接依赖的已做完（汇合上下文），其余已做完不占屏。
  const unfinished = snap.tasks.filter((t) => t.status !== "DONE");
  const keep = new Set<string>(unfinished.map((t) => t.id));
  for (const t of unfinished)
    for (const d of t.dependsOn) if (byId.has(d)) keep.add(d);
  const nodes = snap.tasks.filter((t) => keep.has(t.id));
  const depths=new Map<string,number>(); const incoming=new Map<string,number>(); const downstream=new Map<string,string[]>();
  for(const t of nodes){const deps=Array.from(new Set<string>(t.dependsOn.filter(d=>keep.has(d))));incoming.set(t.id,deps.length);depths.set(t.id,0);for(const d of deps)downstream.set(d,[...(downstream.get(d)||[]),t.id]);}
  const ready=nodes.filter(t=>incoming.get(t.id)===0).map(t=>t.id);
  for(let i=0;i<ready.length;i++){const id=ready[i];for(const child of downstream.get(id)||[]){depths.set(child,Math.max(depths.get(child)||0,(depths.get(id)||0)+1));const left=(incoming.get(child)||0)-1;incoming.set(child,left);if(left===0)ready.push(child);}}
  const unplaced=nodes.filter(t=>(incoming.get(t.id)||0)>0);const lastDepth=Math.max(0,...ready.map(id=>depths.get(id)||0))+1;
  const layers=new Map<number,Task[]>();for(const t of nodes){const d=(incoming.get(t.id)||0)>0?lastDepth:depths.get(t.id)||0;layers.set(d,[...(layers.get(d)||[]),t]);}
  const layerIds = [...layers.keys()].sort((a, b) => a - b);
  const related = new Set<string>();
  if (selected && byId.has(selected)) {
    const walkUp = (id: string) => {
      if (related.has(id)) return;
      related.add(id);
      for (const d of byId.get(id)?.dependsOn ?? []) walkUp(d);
    };
    const walkDown = (id: string) => {
      for (const t of snap.tasks)
        if (t.dependsOn.includes(id) && !related.has(t.id)) {
          related.add(t.id);
          walkDown(t.id);
        }
    };
    walkUp(selected);
    walkDown(selected);
  }
  const sel = selected ? byId.get(selected) : undefined;
  const missingDeps = sel
    ? sel.dependsOn
        .map((d) => byId.get(d))
        .filter((d): d is Task => !!d && d.status !== "DONE")
    : [];
  if (nodes.length === 0)
    return (
      <p className="py-8 text-center text-[15px] text-[var(--dim)]">
        没有未做完的任务，依赖图是空的。
      </p>
    );
  return (
    <div className="space-y-4">
      {unplaced.length>0&&<p role="status" className="wx3-meta">{unplaced.length} 件任务处于循环依赖或其下游，层级无法确定，请核对依赖。</p>}<ApprovedTabs label="任务依赖视图" value={mode} onChange={setMode} items={[{id:"list",label:"分层列表"},{id:"graph",label:"连线图"}]}/>
      {mode==="graph"&&(()=>{const width=Math.max(300,...Array.from(layers.values()).map(a=>a.length*148+16));const height=layerIds.length*92+16;const points=new Map<string,{x:number;y:number}>();layerIds.forEach((d,row)=>(layers.get(d)||[]).forEach((t,i)=>points.set(t.id,{x:(width-((layers.get(d)||[]).length*148))/2+i*148+8,y:8+row*92})));return <div className="grp p-2"><p className="wx3-meta">点击任务高亮上下游；横向滚动查看完整依赖。箭头从前置指向后续。</p><div style={{overflow:"auto",maxHeight:"65dvh"}}><div style={{position:"relative",width,height}}><svg width={width} height={height} style={{position:"absolute",inset:0,pointerEvents:"none"}} aria-hidden="true">{nodes.flatMap(t=>t.dependsOn.filter(d=>points.has(d)).map(d=>{const a=points.get(d)!;const b=points.get(t.id)!;const bright=!selected||related.has(d)&&related.has(t.id);return <g key={d+":"+t.id} opacity={bright?1:.18}><path d={`M${a.x+66} ${a.y+54} C${a.x+66} ${a.y+72},${b.x+66} ${b.y-18},${b.x+66} ${b.y}`} stroke={bright?"var(--accent)":"var(--border)"} strokeWidth={1.6} fill="none"/><path d={`M${b.x+61} ${b.y-6} L${b.x+66} ${b.y} L${b.x+71} ${b.y-6}`} stroke="var(--accent)" fill="none"/></g>}))}</svg>{nodes.map(t=>{const p=points.get(t.id)!;return <button key={t.id} type="button" aria-pressed={selected===t.id} onClick={()=>setSelected(v=>v===t.id?"":t.id)} title={plainTaskTitle(t)} style={{position:"absolute",left:p.x,top:p.y,width:132,height:54,opacity:selected&&!related.has(t.id)?0.35:1,border:`1px solid ${selected===t.id?"var(--accent)":"var(--border)"}`,background:"var(--surface)",borderRadius:8,transition:"opacity 150ms",padding:5,textAlign:"left"}}><span className="line-clamp-2 text-xs font-medium">{plainTaskTitle(t)}</span><span className="block text-xs text-[var(--dim)]">{STATUS_LABEL[t.status]||t.status}</span></button>})}</div></div></div>})()}
      {mode==="list"&&layerIds.map((d) => (
        <section key={d} aria-label={`依赖第 ${d + 1} 层`}>
          <h3 className="px-1 pb-2 text-[14px] font-semibold text-[var(--dim)]">
            第 {d + 1} 层
            {d === 0 ? " · 不等别人" : " · 等上面汇合"}
          </h3>
          <div className="space-y-2">
            {(layers.get(d) ?? []).map((t) => {
              const stale = taskStale(t, now);
              const decided = decidedHidden.has(t.id);
              const dimmed = selected !== "" && !related.has(t.id);
              const deps = t.dependsOn
                .map((x) => byId.get(x))
                .filter((x): x is Task => !!x);
              const missing = deps.filter((x) => x.status !== "DONE");
              const word = decided
                ? "你已定，等往下派"
                : stale
                  ? `可能卡住 · ${activityText(t, now)}`
                  : t.status === "BLOCKED" && missing.length > 0
                    ? `等汇合，差 ${missing.length} 条线`
                    : t.status === "FAILED"
                      ? "没做成，已回池等重派（重试次数未记录）"
                      : STATUS_LABEL[t.status];
              return (
                <button
                  key={t.id}
                  type="button"
                  aria-pressed={selected === t.id}
                  aria-label={`依赖卡：${plainTaskTitle(t)}，${word}`}
                  onClick={() =>
                    setSelected((cur) => (cur === t.id ? "" : t.id))
                  }
                  className={`block min-h-[56px] w-full rounded-[20px] bg-[var(--surface)] px-4 py-3 text-left transition-opacity ${
                    dimmed ? "opacity-40" : ""
                  } ${selected === t.id ? "shadow-[inset_0_0_0_2px_var(--accent)]" : ""}`}
                >
                  <span className="flex items-center gap-2.5">
                    <StatusDot status={t.status} stale={stale} />
                    <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                      {plainTaskTitle(t)}
                    </span>
                  </span>
                  <span className="mt-1 block pl-[18px] text-[13px] leading-5 text-[var(--dim)]">
                    {word}
                    {deps.length > 0
                      ? ` · 等：${deps.map((x) => plainTaskTitle(x)).join("、")}`
                      : ""}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      ))}
      {sel && (
        <div className="obs-item space-y-3">
          {missingDeps.length > 0 && sel.status !== "待拍板" && (
            <p className="grp px-5 py-4 text-[15px] leading-6 text-[var(--text)]">
              「{plainTaskTitle(sel)}」等汇合，还差{" "}
              {missingDeps.map((d) => `「${plainTaskTitle(d)}」`).join("、")}
              这{missingDeps.length}条线做完才能往下走。等汇合不算卡住。
            </p>
          )}
          {sel.status === "待拍板" && !cardHidden.has(sel.id) && (
            <DecisionOptionCard
              t={sel}
              now={now}
              chiefName={chiefName}
              onChoose={onChooseDecision}
              onUndo={onUndoDecision}
              onWriteOwn={onWriteOwn}
              onOpen={onOpenTask}
            />
          )}
          {sel.status === "待拍板" && cardHidden.has(sel.id) && (
            <p className="grp px-5 py-4 text-[15px] leading-6 text-[var(--text)]">
              你已经定过这件了，下游等总指挥往下派就会亮起来。
            </p>
          )}
          <button
            type="button"
            aria-label={`打开完整页：${plainTaskTitle(sel)}`}
            onClick={() => onOpenTask(sel)}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-semibold text-[var(--text)]"
          >
            打开完整页
          </button>
        </div>
      )}
    </div>
  );
}