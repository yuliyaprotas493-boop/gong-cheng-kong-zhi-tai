import { useMemo, useState } from "react";
import "./engineering-evidence.css";

export function snapshotEvidenceLabel(notes: unknown): string {
  return Array.isArray(notes) && notes.some(n => typeof n === "string" && n.includes("示例数据"))
    ? "示例快照 · 非生产数据" : "当前快照记录 · 未核验实时性";
}

export function WorkspaceEvidence({ branch, worktree, sourceLabel }: {
  branch?: string; worktree?: string; sourceLabel: string;
}) {
  const [feedback, setFeedback] = useState("");
  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); setFeedback("已复制路径或分支"); }
    catch { setFeedback("无法自动复制，请选中文字复制"); }
  }
  return <section className="ee-workspace" aria-label="任务工作区">
    <div className="ee-caption">工作区 · {sourceLabel}</div>
    <div className="ee-workspace-row">
      <svg aria-hidden="true" width="25" height="25" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><circle cx="6" cy="5" r="2.5"/><circle cx="6" cy="19" r="2.5"/><circle cx="18" cy="7" r="2.5"/><path d="M6 7.5v9M18 9.5c0 5-5 5-12 5"/></svg>
      <div className="ee-grow"><span className="ee-caption">记录分支</span><strong>{branch || "未记录"}</strong></div>
      {branch && <button type="button" className="ee-action" onClick={()=>void copy(branch)}>复制</button>}
    </div>
    <div className="ee-workspace-row">
      <svg aria-hidden="true" width="25" height="25" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
      <div className="ee-grow"><span className="ee-caption">记录工作间</span><strong>{worktree || "未记录"}</strong></div>
      {worktree && <button type="button" className="ee-action" onClick={()=>void copy(worktree)}>复制</button>}
    </div>
    <p className="ee-caption">路径与分支记录不证明隔离生效、提交或合并。</p>
    {feedback && <p role="status" className="ee-caption">{feedback}</p>}
  </section>;
}

export function groupChangedPaths(paths: readonly string[], query = "") {
  const unique = [...new Set(paths.filter(p => typeof p === "string" && p.trim()))];
  const q = query.trim().toLowerCase();
  const groups = new Map<string, { path: string; name: string }[]>();
  for (const path of unique) {
    if (q && !path.toLowerCase().includes(q)) continue;
    const slash = Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\"));
    const dir = slash < 0 ? "根目录" : path.slice(0, slash) || "/";
    const name = path.slice(slash+1) || path;
    const items = groups.get(dir) ?? [];
    items.push({path, name});
    groups.set(dir, items);
  }
  return { total: unique.length, groups: [...groups.entries()].map(([dir, items])=>({dir,items})), visible: [...groups.values()].reduce((n,items)=>n+items.length,0) };
}

export function ChangedFilesNavigator({ paths, sourceLabel }: { paths: readonly string[]; sourceLabel: string }) {
  const [query,setQuery] = useState("");
  const [closed,setClosed] = useState<Set<string>>(()=>new Set());
  const [selected,setSelected] = useState("");
  const [limit,setLimit] = useState(80);
  const [feedback,setFeedback] = useState("");
  const data = useMemo(()=>groupChangedPaths(paths,query),[paths,query]);
  const displayed = data.groups.reduce<{dir:string;items:{path:string;name:string}[]}[]>((out,g)=>{
    const used = out.reduce((n,v)=>n+1+v.items.length,0);
    if (used < limit) out.push({dir:g.dir,items:g.items.slice(0,Math.max(0,limit-used-1))});
    return out;
  },[]);
  const selectedPresent = paths.includes(selected);
  async function copy() {
    if (!selectedPresent) return;
    try { await navigator.clipboard.writeText(selected); setFeedback("已复制文件路径"); }
    catch { setFeedback("无法自动复制，请选中文字复制"); }
  }
  return <section className="ee-files" aria-label="多文件变更导航">
    <div className="ee-head"><strong>变更文件</strong><span className="ee-caption">{data.total} 个路径记录</span></div>
    <p className="ee-caption">{sourceLabel} · 不代表文件已上传或已验收</p>
    <input className="ee-search" type="search" aria-label="筛选改动文件" placeholder="搜索文件名或路径" value={query} onChange={e=>{setQuery(e.target.value);setLimit(80)}}/>
    <div className="ee-head ee-caption"><span>{data.visible} / {data.total} 个匹配</span><button type="button" className="ee-action" onClick={()=>setClosed(closed.size?new Set():new Set(data.groups.map(g=>g.dir)))}>{closed.size?"全部展开":"全部折叠"}</button></div>
    {data.visible===0 && <p className="ee-empty">{data.total?"没有匹配的文件":"未取得改动文件记录"}</p>}
    <div className="ee-tree">
      {displayed.map(g=><div key={g.dir}>
        <button type="button" className="ee-dir" aria-expanded={!closed.has(g.dir)} onClick={()=>setClosed(prev=>{const next=new Set(prev);next.has(g.dir)?next.delete(g.dir):next.add(g.dir);return next;})}><span aria-hidden="true">{closed.has(g.dir)?"›":"⌄"}</span><svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg><span className="ee-grow">{g.dir}</span><span className="ee-caption">{data.groups.find(d=>d.dir===g.dir)?.items.length}</span></button>
        {!closed.has(g.dir)&&g.items.map(f=><button key={f.path} type="button" aria-pressed={selected===f.path} className="ee-file" onClick={()=>{setSelected(f.path);setFeedback("")}}><svg aria-hidden="true" width="16" height="19" viewBox="0 0 20 24" fill="none" stroke="currentColor" strokeWidth="1.4"><path d="M3 1h9l5 5v15a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V3a2 2 0 0 1 2-2zM12 1v6h5M5 12h8M5 16h6"/></svg><span className="ee-grow">{f.name}</span><span aria-hidden="true">›</span></button>)}
      </div>)}
    </div>
    {data.visible+data.groups.length>limit && <button type="button" className="ee-action ee-more" onClick={()=>setLimit(n=>n+80)}>继续显示文件</button>}
    {selectedPresent && <div className="ee-selected"><span className="ee-caption">选中文件 · 仅定位</span><div className="ee-head"><strong className="ee-grow">{selected}</strong><button type="button" className="ee-action" onClick={()=>void copy()}>复制</button></div>{feedback&&<p role="status" className="ee-caption">{feedback}</p>}</div>}
    <p className="ee-caption">没有逐文件增删行数记录时，不生成统计。</p>
  </section>;
}

type ReplayEntry={key:string;time:string;from:string;kind:string;text:string};
export function ReplayEvidence({ entries, position, onSeek, sourceLabel, formatTime }: {
  entries: readonly ReplayEntry[]; position:number; onSeek:(n:number)=>void; sourceLabel:string; formatTime:(s:string)=>string;
}) {
  const pos = Math.max(0,Math.min(entries.length,position));
  const current=entries[pos-1];
  const offset=Math.max(0,Math.min(pos-6,entries.length-12));
  const window=entries.slice(offset,offset+12);
  return <section className="ee-replay" aria-label="集群工作回放时间点">
    <div className="ee-head"><strong>事件定位</strong><span className="ee-caption">{pos} / {entries.length}</span></div>
    <p className="ee-caption">{sourceLabel} · 按事件顺序，间隔不代表真实耗时</p>
    {entries.length>0&&<div className="ee-replay-track" role="group" aria-label="事件时间点">
      {window.map((e,i)=><button key={e.key} type="button" aria-label={formatTime(e.time)+" "+e.from+" "+e.kind} aria-current={pos===offset+i+1?"step":undefined} className={"ee-point"+(pos===offset+i+1?" ee-point-current":"")} onClick={()=>onSeek(offset+i+1)}><span aria-hidden="true"/><small>{offset+i+1}</small></button>)}
    </div>}
    <div className="ee-selected">
      <div className="ee-head"><span className="ee-caption">{current?formatTime(current.time):"尚未播放"}</span><span className="ee-caption">{current?.kind||""}</span></div>
      <strong>{current?.from||"没有选中事件"}</strong>
      <p className="ee-event-text">{current?.text||"通过时间点或原有播放控制查看已记录事件。"}</p>
    </div>
    <div className="ee-head"><button type="button" className="ee-action" disabled={pos===0} onClick={()=>onSeek(pos-1)}>‹ 上一事件</button><button type="button" className="ee-action" disabled={pos>=entries.length} onClick={()=>onSeek(pos+1)}>下一事件 ›</button></div>
  </section>;
}
