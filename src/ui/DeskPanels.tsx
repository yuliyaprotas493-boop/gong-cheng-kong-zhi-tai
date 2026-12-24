import {DependencyGraph} from "../c-stage/graph"
import {useState} from "react"
import type {Detail} from "../goalControlTypes"
import type {View} from "./GoalWorkspace"
import {phaseLabel, stepLabel} from "./GoalRuntimePanel"
import {IntentPreview} from "./IntentPreview"
import {formatMicros} from "./GoalProgress"

export function ConnectHost({local,busy,connect,primary}:{local:boolean;busy:boolean;primary?:boolean;connect:(key:string,draft:string)=>void}){
  const [draft,setDraft]=useState("")
  const form=<section className="cd-login">
    <h3>连接工作主机</h3>
    <p>连接后可创建目标、处理待办和核对成果。密钥仅在本页内存中使用。</p>
    {local?<form onSubmit={e=>{e.preventDefault();const data=new FormData(e.currentTarget);e.currentTarget.reset();connect(String(data.get("key")).trim(),data.has("carry")?draft:"")}}>
      <label>主机控制密钥<input type="password" required name="key" autoComplete="off" autoCapitalize="none" autoCorrect="off" enterKeyHint="go" placeholder="仅在本页使用"/></label>
      {draft.trim()&&<label className="cd-carry"><input type="checkbox" name="carry"/>带入新目标，仅在本页填写</label>}
      <button type="submit" className="primary" disabled={busy}>{busy?"正在连接…":"连接主机"}</button>
    </form>:<p>未连接。请通过本机控制服务或 SSH 转发打开工作台。</p>}
  </section>
  if(!primary)return form
  return <div className="cd-welcome">
    <div className="cd-start">
      <div className="cd-kicker">目标工作台</div>
      <h1>今天想完成什么？</h1>
      <p>先梳理目标和限制，再决定如何推进。</p>
      <div className="cd-draft">
        <label htmlFor="desk-draft">本地草稿</label>
        <textarea id="desk-draft" value={draft} onChange={e=>setDraft(e.target.value)} maxLength={8000} rows={5} placeholder="例如，帮我比较两种排班方案，优先周末，先不要发布。"/>
        <div><small>连接后默认清除</small><button disabled={!draft} onClick={()=>setDraft("")}>清空</button></div>
      </div>
      <IntentPreview text={draft}/>
      {draft.trim()&&<p>连接时可选择带入草稿。请先核对主机的授权范围。</p>}
    </div>
    <div>{form}<div className="cd-note"><strong>你的决定始终有效</strong><p>授权范围、费用上限和最终验收由你确认。连接主机不会自动派发任务。</p></div></div>
  </div>
}

export type Direction={next:string;blocker:string|null;estimateSec:number|null;samples:number;completed:number;total:number;proposal:string|null}
type Consultations={planned:number;unsent:number;sent:number;replied:number;unknown:number;verifiedPairs:number}
export type Thought={consultation?:Consultations;cognition:{name:string;basis:string;refs:string[]}[];research:{name:string;reason:string;stop:string;question:string;evidence:string[];counterexample:string|null;changeIf:string|null;cost:string}[];review:string}
export function DeskPanels({d,view,change,pending}:{d:Detail;view:View;change:(view:View)=>void;pending:number}){
  const {direction,thought,spend}=d.brain??{}
  const completed=d.steps.filter(s=>s.state==="accepted").length
  const next=pending?"待办":d.status.phase==="waiting_user_acceptance"&&(d.delegated?d.status.canAccept===true:d.status.canAccept!==false)?"成果":"进度"
  const money=(value:number|string|null)=>spend&&value!=null&&!(typeof value==="number"&&!Number.isSafeInteger(value))?formatMicros(String(value),spend.unit)??"待核对":"待核对"
  const consult=thought?.consultation
  if(view==="进度")return <section aria-label="任务依赖"><h3>任务依赖</h3>
    {/* The owner API projects one-based positions in this snapshot. */}
    {d.steps.every(step=>Array.isArray(step.deps)&&step.deps.every(Number.isSafeInteger))?
      <DependencyGraph key={d.handoffSnapshot} nodes={d.steps.map((step,i)=>({
        id:String(i+1), title:`第 ${i+1} 步 · ${step.label}`,
        dependsOn:step.deps.map(String), state:stepLabel[step.state]||"待核对"
      }))}/>:<p role="status">依赖记录不完整，请刷新核对。</p>}
  </section>
  if(view==="记忆与费用"&&thought)return <section><h3>我对你的了解</h3>
    {thought.cognition.map(fact=><article key={fact.name}><strong>{fact.name}</strong><p>{fact.basis}</p></article>)}
    <p>{thought.review}</p></section>
  if(view!=="总览")return null
  return <>
    <div className="cd-action">
      <div className="cd-kicker">{phaseLabel[d.status.phase]||"待核对"} · 第 {d.planRevision} 版</div>
      <h2>{d.title}</h2>
      <p>{direction?.blocker||d.brain?.waiting||"等待核对最新状态"}</p>
      {direction&&<p>下一步 · {direction.next}</p>}
      <button onClick={()=>change(next)}>{pending?"处理 "+pending+" 项待办":next==="成果"?"核对交付证据":"查看任务进度"} →</button>
    </div>
    <div className="cd-stats">
      <button onClick={()=>change("进度")}>步骤已审<strong>{completed} / {d.steps.length}</strong></button>
      <button onClick={()=>change("记忆与费用")}>实际支出<strong>{money(spend?.actualMicros??null)}</strong></button>
      <button onClick={()=>change("动态")}>剩余串行用时<strong>{direction?.estimateSec!=null?"约 "+direction.estimateSec+" 秒":"暂无估计"}</strong>{direction?.estimateSec!=null&&<small>依据 {direction.samples} 个已完成步骤</small>}</button>
    </div>
    {direction?.proposal&&<section><h3>下一阶段建议</h3><p>{direction.proposal}</p></section>}
    {thought&&thought.research.length>0&&<section><h3>可咨询的研究机构</h3>
      {consult&&<p>{consult.planned?`合同咨询共 ${consult.planned} 步 · 未发 ${consult.unsent} · 已发无有效答复 ${consult.sent} · 已答 ${consult.replied} · 待核 ${consult.unknown} · 已核验 ${consult.verifiedPairs} 对意见`:"未登记咨询"}</p>}<p>以下是研究建议，尚未据此派发。</p>
      {thought.research.map(r=><details key={r.name}><summary>{r.name}</summary><p>{r.reason}</p><p>{r.question}</p>
        {!!r.evidence?.length&&<p>依据 · {r.evidence.join("、")}</p>}
        {r.counterexample&&<p>反例 · {r.counterexample}</p>}{r.changeIf&&<p>改变选择的条件 · {r.changeIf}</p>}
        <p>{r.cost}</p><p>停止条件 · {r.stop}</p></details>)}</section>}
  </>
}
