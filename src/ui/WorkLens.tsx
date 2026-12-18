import { type CSSProperties, useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import './work-lens.css';

// Read-only alternate views of the existing live snapshot. No new polling or writes.
type Task = { id: string; title: string; status: string; owner?: string; dependsOn?: string[]; lastActivityAt?: string; statusNote?: string };
type Snapshot = { tasks: Task[]; agents?: { legion: string; role?: string; status?: string }[]; messages?: { from?: string; to?: string; time?: string; text?: string }[] };
type Point = { at: string; total: number; done: number; running: number; blocked: number; latestEvent?: string };
export type LensMode = 'list' | 'progress' | 'dependencies' | 'collaboration' | 'history';
const names: Record<LensMode, string> = {list:'任务列表',progress:'进度',dependencies:'卡点',collaboration:'协作',history:'回放'};
const statusNames: Record<string,string> = {DONE:'已完成',CANCELLED:'已取消',RUNNING:'执行中',MERGING:'合并中',VERIFYING:'待验收',BLOCKED:'等待前置',READY:'待派发',FAILED:'失败',待拍板:'待决定','停滞/待输入':'等待补充',待补登记:'待登记'};
const status = (t:Task) => statusNames[t.status] || t.status || '未知';
export function WorkLensTabs({mode,onChange}:{mode:LensMode;onChange:(v:LensMode)=>void}) {
 return <div className="wl-tabs" role="group" aria-label="任务视图">{(Object.keys(names) as LensMode[]).map(k=><button type="button" key={k} aria-pressed={mode===k} onClick={()=>onChange(k)}>{names[k]}</button>)}</div>;
}
export function WorkLens({mode,snap,titleOf,displayName,onOpenTask}:{mode:Exclude<LensMode,'list'>;snap:Snapshot;titleOf:(t:any)=>string;displayName:(s:string)=>string;onOpenTask:(t:any)=>void}) {
 const [category,setCategory]=useState('all');
 const [selected,setSelected]=useState('');
 const [person,setPerson]=useState('');
 const [historyIndex,setHistoryIndex]=useState<number|null>(null);
 const [limit,setLimit]=useState(12);
 const [anim,setAnim]=useState(false);
 useEffect(()=>{setAnim(false);const r=requestAnimationFrame(()=>setAnim(true));return ()=>cancelAnimationFrame(r)},[mode]);
 const live=useQueryClient().getQueryData<any>(['live']);
 const tasks=snap.tasks || [];
 const byId=useMemo(()=>new Map(tasks.map(t=>[t.id,t])),[tasks]);
 const groups=[{id:'done',label:'已完成',items:tasks.filter(t=>t.status==='DONE')},{id:'running',label:'执行中',items:tasks.filter(t=>['RUNNING','MERGING'].includes(t.status))},{id:'review',label:'待验收',items:tasks.filter(t=>t.status==='VERIFYING')},{id:'blocked',label:'卡点 / 待决定',items:tasks.filter(t=>['BLOCKED','FAILED','待拍板','停滞/待输入'].includes(t.status))},{id:'other',label:'其他状态',items:tasks.filter(t=>!['DONE','RUNNING','MERGING','VERIFYING','BLOCKED','FAILED','待拍板','停滞/待输入'].includes(t.status))}];
 const shown=category==='all'?tasks:groups.find(g=>g.id===category)?.items||[];
 const waiting=tasks.filter(t=>t.status==='BLOCKED'||((t.dependsOn||[]).some(id=>byId.get(id)?.status!=='DONE')&&!['DONE','CANCELLED'].includes(t.status)));
 const current=waiting.find(t=>t.id===selected)||waiting[0];
 const deps=current?(current.dependsOn||[]):[];
 const msgs=(snap.messages||[]).filter(m=>m.from&&m.to&&m.from!==m.to);
 const people=Array.from(new Set([...(snap.agents||[]).map(a=>a.legion),...msgs.flatMap(m=>[m.from!,m.to!])])).filter(Boolean);
 const active=people.includes(person)?person:(people.find(p=>msgs.some(m=>m.from===p||m.to===p))||people[0]);
 const related=msgs.filter(m=>m.from===active||m.to===active);
	const links=Array.from(new Set(related.map(m=>m.from===active?m.to!:m.from!))).map(p=>({name:p,out:related.filter(m=>m.from===active&&m.to===p).length,incoming:related.filter(m=>m.to===active&&m.from===p).length})).sort((a,b)=>b.out+b.incoming-a.out-a.incoming);
 const history:Point[]=Array.isArray(live?.history)?live.history.filter((p:any)=>p.at&&Number.isFinite(p.total)&&Number.isFinite(p.done)).slice().sort((a:Point,b:Point)=>Date.parse(a.at)-Date.parse(b.at)):[];
 const ix=Math.max(0,Math.min(history.length-1,historyIndex??history.length-1));const point=history[ix];
 const selectedHistoryRef=useRef<HTMLButtonElement|null>(null);
 useEffect(()=>{if(mode==='history')selectedHistoryRef.current?.scrollIntoView({block:'nearest',inline:'nearest'})},[historyIndex,mode,point]);
 const taskRow=(t:Task)=><button key={t.id} type="button" className="wl-row" onClick={()=>onOpenTask(t)}><span><strong>{titleOf(t)}</strong><small>{t.owner?displayName(t.owner):'未分配'} · {status(t)}</small></span><span aria-hidden="true">›</span></button>;
 return <section className={anim?"wl wl-enter":"wl"} data-mode={mode} aria-label={names[mode]+'工作视图'}>
 <span className="wl-sr" role="status">已切换到{names[mode]}视图</span>
 <div className="wl-caption">{snap.tasks?`${tasks.length} 项任务`:''}</div>
 {mode==='progress'&&<><div className="wl-heading"><div><small>任务完成率</small><strong>{tasks.length?Math.round(groups[0].items.length/tasks.length*100):0}%</strong></div><small>{groups[0].items.length}/{tasks.length} 件</small></div><div className="wl-stacked" aria-label="任务状态分布">{groups.map((g,i)=><button key={g.id} type="button" aria-label={`${g.label} ${g.items.length}件`} style={{width:`${tasks.length?g.items.length/tasks.length*100:0}%`,'--wl-seg':`var(--wl-${i})`} as CSSProperties} onClick={()=>{setCategory(g.id);setLimit(12)}} />)}</div><div className="wl-legend">{groups.map((g,i)=><button key={g.id} aria-pressed={category===g.id} onClick={()=>{setCategory(category===g.id?'all':g.id);setLimit(12)}}><i style={{background:`var(--wl-${i})`}}/>{g.label}<b>{g.items.length}</b></button>)}</div><div className="wl-subhead"><b>{category==='all'?'全部任务':groups.find(g=>g.id===category)?.label}</b><button onClick={()=>{setCategory('all');setLimit(12)}}>全部</button></div>{shown.slice(0,limit).map(taskRow)}{shown.length===0&&<p className="wl-caption">没有匹配任务</p>}{shown.length>limit&&<button className="wl-more" onClick={()=>setLimit(n=>n+20)}>查看更多任务</button>}</>}
 {mode==='dependencies'&&<><div className="wl-heading"><div><small>存在等待关系</small><strong>{waiting.length} 件</strong></div></div>{current?<><label className="wl-label">选择任务<select aria-label="选择等待任务" value={current.id} onChange={e=>setSelected(e.target.value)}>{waiting.map(t=><option key={t.id} value={t.id}>{titleOf(t)}</option>)}</select></label><div className="wl-graph"><div className="wl-caption">前置任务</div>{deps.length?deps.map(id=>{const d=byId.get(id);return d?<button className="wl-node" key={id} onClick={()=>onOpenTask(d)}><strong>{titleOf(d)}</strong><small>{status(d)}</small></button>:<div className="wl-node" key={id}>未找到对应前置任务：{id}</div>}):<div className="wl-caption">未登记具体前置任务</div>}<svg viewBox="0 0 300 36" width="100%" height="36" aria-hidden="true"><path d="M150 0 V27 M144 21 L150 27 L156 21" fill="none" stroke="var(--accent)" strokeWidth="1.5" strokeDasharray="4 3"/></svg><div className="wl-caption">等待方</div><button className="wl-node wl-node-current" onClick={()=>onOpenTask(current)}><strong>{titleOf(current)}</strong><small>{status(current)} · {current.owner?displayName(current.owner):'未分配'}</small></button></div><div className="wl-subhead"><b>其他等待任务</b></div>{waiting.filter(t=>t.id!==current.id).slice(0,12).map(taskRow)}</>:<p className="wl-caption">没有记录到等待关系</p>}</>}
 {mode==='collaboration'&&<><div className="wl-heading"><div><small>消息往来</small><strong>{msgs.length} 条</strong></div><small>{people.length} 位关联对象</small></div>{active?<><label className="wl-label">选择人员<select aria-label="选择协作人员" value={active} onChange={e=>setPerson(e.target.value)}>{people.map(p=><option key={p} value={p}>{displayName(p)}</option>)}</select></label><div className="wl-hub"><b>{displayName(active)}</b><small>发出 {related.filter(m=>m.from===active).length} · 收到 {related.filter(m=>m.to===active).length}</small></div><div className="wl-links">{links.slice(0,10).map(l=><button key={l.name} className="wl-link" onClick={()=>setPerson(l.name)}><span>{displayName(l.name)}</span><span className="wl-pair"><i style={{width:`${l.out/(l.out+l.incoming)*100}%`}}/><i style={{width:`${l.incoming/(l.out+l.incoming)*100}%`}}/></span><small>发 {l.out} / 收 {l.incoming}</small></button>)}</div>{!links.length&&<p className="wl-caption">暂无往来</p>}{links.length>10&&<p className="wl-caption">显示往来最多的 10 个对象</p>}<div className="wl-subhead"><b>负责的任务</b></div>{tasks.filter(t=>t.owner===active).slice(0,12).map(taskRow)}<div className="wl-subhead"><b>最近往来</b></div>{related.slice().sort((a,b)=>Date.parse(b.time||'')-Date.parse(a.time||'')).slice(0,5).map((m,i)=><div className="wl-msg" key={i}><small>{displayName(m.from!)} → {displayName(m.to!)}</small><p>{m.text||'无正文'}</p></div>)}</>:<p className="wl-caption">暂无人员与消息数据</p>}</>}
 {mode==='history'&&(point?<><div className="wl-heading"><div><small>历史完成</small><strong>{point.done}/{point.total}</strong></div><small>{new Date(point.at).toLocaleString()}</small></div><div className="wl-history-graph">{history.slice(Math.max(0,ix-20),ix+21).map((p,i)=><button ref={p===point?selectedHistoryRef:undefined} key={`${p.at}-${i}`} aria-label={new Date(p.at).toLocaleString()} className={p===point?'wl-current':''} onClick={()=>setHistoryIndex(history.indexOf(p))} style={{'--wl-bar-height':`${Math.max(5,p.total?100*p.done/p.total:0)}%`} as CSSProperties}/>)}</div><input className="wl-range" aria-label="以前的情况位置" type="range" min={0} max={history.length-1} value={ix} onChange={e=>setHistoryIndex(+e.target.value)}/><div className="wl-history-controls"><button disabled={ix===0} onClick={()=>setHistoryIndex(ix-1)}>‹ 上一条</button><small>{ix+1}/{history.length}</small><button disabled={ix===history.length-1} onClick={()=>setHistoryIndex(ix+1)}>下一条 ›</button></div><div className="wl-metrics"><span><b>{point.running??'—'}</b><small>执行中</small></span><span><b>{point.blocked??'—'}</b><small>等待中</small></span></div><p className="wl-msg">{point.latestEvent||'暂无摘要'}</p></>:<p className="wl-caption">暂无历史记录。</p>)}
 </section>;
}
