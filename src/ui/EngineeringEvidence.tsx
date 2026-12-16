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

export function ArtifactGlyph({ extension }: { extension: string }) {
  const ext=(extension||"文件").slice(0,5).toUpperCase();
  return <svg className="ee-artifact-glyph" viewBox="0 0 42 52" width="36" height="45" aria-hidden="true">
    <path d="M5 1h23l12 12v34q0 4-4 4H5q-4 0-4-4V5q0-4 4-4z" fill="currentColor" opacity=".10"/>
    <path d="M28 1v12h12M10 21h20M10 26h15M10 31h20" stroke="currentColor" opacity=".65" strokeWidth="1.4" fill="none" strokeLinecap="round"/>
    <rect x="5" y="37" width="32" height="11" rx="3" fill="currentColor"/>
    <text x="21" y="45" fontSize="7.5" fontWeight="650" textAnchor="middle" fill="var(--on-accent)">{ext}</text>
  </svg>;
}
export function KnowledgeOutline({ text, demo, truncated }: { text:string; demo:boolean; truncated:boolean }) {
  const [query,setQuery]=useState("");
  const [selected,setSelected]=useState<number|null>(null);
  const [limit,setLimit]=useState(30);
  const sections=useMemo(()=>{
    const rows=text.split(/\r?\n/);
    const out:{index:number;level:number;title:string;excerpt:string}[]=[];
    let fence="";
    for(let i=0;i<rows.length;i++){
      const line=rows[i];
      const marker=line.match(/^ {0,3}(`{3,}|~{3,})/);
      if(marker){if(!fence)fence=marker[1];else if(marker[1][0]===fence[0]&&marker[1].length>=fence.length)fence="";continue;}
      if(fence)continue;
      const h=line.match(/^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$/);
      if(h){out.push({index:i,level:h[1].length,title:h[2],excerpt:""});}
    }
    return out.map((h,i)=>({...h,excerpt:rows.slice(h.index+1,Math.min(out[i+1]?.index??rows.length,h.index+9)).join("\n").trim()}));
  },[text]);
  const filtered=sections.filter(s=>s.title.toLowerCase().includes(query.trim().toLowerCase()));
  const active=filtered.find(s=>s.index===selected);
  return <section className="ee-knowledge" aria-label="项目知识透视">
    <div className="ee-head"><strong>知识目录</strong><span className="ee-caption">{sections.length} 个已读取标题</span></div>
    <p className="ee-caption">{demo?"示例文件 · 非生产知识": "按当前读到的 CURRENT.md 原文整理"}{truncated?" · 原文已截断":""}；不代表完整知识库或模型实际装载。</p>
    {sections.length>0&&<><input type="search" className="ee-search" aria-label="搜索知识标题" placeholder="搜索知识标题" value={query} onChange={e=>{setQuery(e.target.value);setLimit(30)}}/>
    <div className="ee-tree">{filtered.slice(0,limit).map(s=><button type="button" key={s.index} aria-pressed={selected===s.index} className="ee-file" style={{paddingLeft:8+Math.min(s.level-1,4)*10}} onClick={()=>setSelected(selected===s.index?null:s.index)}><span className="ee-caption">H{s.level}</span><span className="ee-grow">{s.title}</span><span aria-hidden="true">{selected===s.index?"⌄":"›"}</span></button>)}</div>
    {!filtered.length&&<p className="ee-empty">没有匹配标题</p>}
    {filtered.length>limit&&<button type="button" className="ee-action" onClick={()=>setLimit(n=>n+30)}>继续显示</button>}
    {active&&<div className="ee-selected"><span className="ee-caption">原文摘录 · 第 {active.index+1} 行标题</span><strong>{active.title}</strong><pre className="ee-event-text">{active.excerpt||"该标题后没有可展示的正文片段。"}</pre></div>}</>}
    {!sections.length&&<p className="ee-caption">这份文件没有可识别的 Markdown 标题，请查看下方原文。</p>}
  </section>;
}
export function ContextEvidence({ used, capacity, estimated, reference, sourceLabel }: {
  used:unknown; capacity:unknown; estimated:boolean; reference:boolean; sourceLabel:string;
}) {
  const valid=typeof used==="number"&&Number.isFinite(used)&&used>=0&&typeof capacity==="number"&&Number.isFinite(capacity)&&capacity>0;
  const pct=valid?Math.max(0,Math.min(100,Number(used)/Number(capacity)*100)):null;
  return <section className="ee-context" aria-label="上下文装载透视">
    <div className="ee-head"><strong>窗口占用</strong><span className="ee-caption">{pct===null?"无完整读数":(Number(used)/Number(capacity)*100).toFixed(1)+"%"}</span></div>
    <p className="ee-caption">{sourceLabel}{reference?" · 同平台参考，非本人":""}{estimated?" · 估算值":""}</p>
    {pct!==null?<><div className="ee-context-bar" role="img" aria-label={"窗口占用 "+pct.toFixed(1)+"%"}><span style={{width:pct+"%"}}/></div><div className="ee-head ee-caption"><span>已占用 {Number(used).toLocaleString()} token</span><span>窗口 {Number(capacity).toLocaleString()}</span></div>{Number(used)>Number(capacity)&&<p className="ee-caption">读数超过窗口，保留原值，需核对统计口径。</p>}</>:<p className="ee-empty">实际用量或窗口容量未取得</p>}
    <div className="ee-caption">分类装载数据未接入：系统规则、目标、历史、记忆与工具结果的 Token 构成未知，不生成占比。</div>
  </section>;
}
