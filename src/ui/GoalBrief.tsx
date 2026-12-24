import {useEffect, useRef, useState} from "react"
import {onSseStatus, sseAutoRefreshEnabled, onGoalInvalidation} from "../sse"
import {formatMicros, GoalCosts, type GoalSpend} from "./GoalProgress"
import {DecisionRooms, type Rooms} from "./DecisionRooms"
import {seatName} from "./GoalRuntimePanel"

export type GoalFocus = "总览" | "沟通" | "任务" | "动态" | "更多"
type Memory = {id:string; source:string; scope:string; version:number; text:string; options?:string[]; withdrawOnly?:boolean}
export type Brain = {
  thought?:import("./DeskPanels").Thought
  direction?:import("./DeskPanels").Direction
  memoryOnly?:boolean
  canReplan?:boolean
  canResume?:boolean
  original?:string
  decisions?:string[]
  waiting?:string
  activity?:{seats:string[];workers:number;released:number;remoteStopped:boolean}
  memories?:Memory[]
  rooms?:Rooms
  spend?:{unit:"CNY"|"USD"|"CREDIT";capMicros:number|string|null;actualMicros:number|string|null}
}

function amount(value:string|number|null, unit:NonNullable<Brain["spend"]>["unit"]){
  if(typeof value==="number" && !Number.isSafeInteger(value))return "待核对"
  return formatMicros(String(value),unit)??"待核对"
}

export function GoalBrief({focus,brain,title,budget,save,compact}:{compact?:boolean;
  focus:GoalFocus;brain?:Brain;title:string;budget?:GoalSpend
  save:(action:string,args:Record<string,unknown>)=>void
}){
  const {activity,memories,spend}=brain??{}
  if(focus==="动态")return <section><h3>当前执行情况</h3>
    {activity?<><p>{activity.seats.length?"活动席位 · "+activity.seats.map(seatName).join("、"):"当前无活动席位"}</p>
      <p>临时执行者 {activity.workers} 人 · 已释放 {activity.released} 人</p></>:<p>暂时无法核对活动席位和临时执行者。</p>}
    <p>{activity?.remoteStopped===true?"已核实外部停止。":"外部是否停止尚未核实。"}</p>
  </section>
  if(focus==="更多")return <>
    {brain?.memoryOnly?<section><h3>仅管理个人记忆</h3>
      <p>当前无法读取任务详情。你仍可管理自己的记录，操作不会恢复执行。</p></section>:
    <section><h3>目标额度与支出</h3>
      {spend?<p>上限 {amount(spend.capMicros,spend.unit)} · 实际支出 {amount(spend.actualMicros,spend.unit)}</p>
        :budget?<GoalCosts budget={budget}/>:<p>额度和实际支出待核对。</p>}
    </section>}
    <section><h3>本项目的个人记忆</h3>
      {!memories?<p>尚未连接个人记忆。</p>:!memories.length?<p>暂无可用记忆。</p>:memories.map(m=>
        <article key={JSON.stringify([m.id,m.version])}>
          <strong>{m.source}</strong><p>适用范围 · {m.scope}</p>
          <form onSubmit={e=>{
            e.preventDefault()
            const value=String(new FormData(e.currentTarget).get("text")??"")
            const text=m.options?value:value.trim()
            if(text&&text!==m.text&&confirm("确认更正此条记忆？"))save("memory-correct",{ref:m.id,version:m.version,text})
          }}>
            {!m.withdrawOnly&&<>{m.options?<label>已记住的选择<select required name="text" defaultValue={m.text}>
              {m.options.map(option=><option key={option}>{option}</option>)}
            </select></label>:<label>记忆内容<textarea required name="text" maxLength={1024} defaultValue={m.text}/></label>}
            <button type="submit">保存更正</button></>}
            <button type="button" onClick={()=>{
              if(confirm("停止使用此条记忆？"))save("memory-withdraw",{ref:m.id,version:m.version})
            }}>撤回记忆</button>
          </form>
        </article>)}
    </section>
  </>
  if(focus==="总览")return <><section>{!compact&&<><h3>{title}</h3>
    <p>{brain?.waiting||"暂无已核实的等待原因。"}</p></>}
    <strong>已决定事项</strong>
    {brain?.decisions?.length?brain.decisions.map((text,i)=><p key={i}>{text}</p>):<p>暂无可显示的决定。</p>}
  </section>
    {brain?.rooms&&<DecisionRooms key={brain.rooms.version} rooms={brain.rooms} save={save}/>}
  </>
  return <>
    {brain?.waiting&&<p>{brain.waiting}</p>}
    {brain?.original&&<details><summary>原始要求</summary><pre>{brain.original}</pre></details>}
  </>
}

export type Inbox={token:string;items:{
  id:string;type:string;title:string;body:string;items:string[]
  recommendation?:string;reason?:string;consequence?:string;expiresAt?:number
}[]}

function open(item:Inbox["items"][number],now:number){
  const expires=item.expiresAt
  return expires==null||(Number.isFinite(expires)&&expires*1000>now)
}

// One deadline timer drives both the badge and the actionable cards.
export function usePending(inbox?:Inbox){
  const [,tick]=useState(0)
  const now=Date.now()
  const pending=(inbox?.items||[]).filter(item=>open(item,now))
  const next=pending.reduce((limit,item)=>Math.min(limit,(item.expiresAt??Infinity)*1000),Infinity)
  useEffect(()=>{
    if(!Number.isFinite(next))return
    const timer=setTimeout(()=>tick(v=>v+1),Math.min(2147483647,Math.max(0,next-Date.now())))
    return ()=>clearTimeout(timer)
  },[next,now])
  return new Set(pending.map(item=>item.id))
}

function Pending({item,token,closed,act,say,draft,edit}:{
  draft:string;edit:(value:string)=>void
  item:Inbox["items"][number];token:string;closed:boolean;act:(command:string,question:string)=>void;say:(message:string)=>void
}){
  function submit(action:string,question:string,answer=""){
    if(!open(item,Date.now())){say("已过期，请刷新核对。");return}
    act(action+" "+token+" "+item.id+answer,question)
  }
  return <article><strong>{item.title}</strong><p>{item.body}</p>
    {item.items.map((part,i)=><p key={i}>• {part}</p>)}
    {item.recommendation&&<p>建议 · {item.recommendation}</p>}
    {item.reason&&<p>依据 · {item.reason}</p>}
    {item.consequence&&<p>影响 · {item.consequence}</p>}
    {closed?<p role="status">已过期，请刷新核对。</p>:item.type==="approval"?<>
      <button type="button" className="primary" onClick={()=>submit("approve","同意「"+item.title+"」列出的全部事项？")}>全部同意</button>
      <button type="button" onClick={()=>submit("reject","拒绝全部事项并暂停相关任务？继续执行需重新授权。")}>拒绝</button>
      <button type="button" onClick={()=>say("已保留待办。")}>暂缓决定</button>
    </>:<form onSubmit={e=>{
      e.preventDefault()
      const answer=String(new FormData(e.currentTarget).get("answer")).trim()
      if(answer)submit("answer","提交这条回复？"," "+answer)
    }}><textarea name="answer" required maxLength={2048} placeholder="填写回复" defaultValue={draft} onChange={e=>edit(e.currentTarget.value)}/>
      <button type="submit" className="primary">提交回复</button></form>}
  </article>
}

export function GoalInbox({inbox,active,act,say}:{inbox?:Inbox;active:Set<string>;act:(command:string,question:string)=>void;say:(message:string)=>void}){
  // Browser memory only. The owner/goal/view remount their own inbox; a failed
  // read has no verified controls. Never restore text across a changed grant.
  const drafts=useRef(new Map<string,string>())
  const keyFor=(item:Inbox["items"][number])=>JSON.stringify([inbox?.token,item.id,item.expiresAt])
  useEffect(()=>{
    if(!inbox)return
    const openKeys=new Set(inbox.items.filter(i=>i.type==="question"&&active.has(i.id)).map(keyFor))
    for(const k of drafts.current.keys())if(!openKeys.has(k))drafts.current.delete(k)
  },[inbox,active])
  if(!inbox)return null
  const items=inbox.items
  return <section><h3>需要你处理 · {active.size}</h3>
    {!items.length&&<p>当前目标没有待审批或待回复的事项。</p>}
    {items.map(item=>{
      const k=keyFor(item)
      return <Pending key={k} item={item} token={inbox.token} closed={!active.has(item.id)} act={act} say={say}
        draft={drafts.current.get(k)??""} edit={value=>{if(value)drafts.current.set(k,value);else drafts.current.delete(k)}}/>
    })}
  </section>
}

// No private data travels via SSE. Coalesce invalidations while a command
// is pending and resume reads only when this authenticated view is visible.
export function useGoalRefresh(id:string,busy:boolean,read:()=>void){
  const latest=useRef({busy,read})
  latest.current={busy,read}
  useEffect(()=>{
    if(!id)return
    let timer:ReturnType<typeof setTimeout>|undefined
    function refresh(){
      if(timer||document.hidden||!sseAutoRefreshEnabled())return
      timer=setTimeout(()=>{
        timer=undefined
        if(document.hidden||!sseAutoRefreshEnabled())return
        if(latest.current.busy)refresh()
        else latest.current.read()
      },400)
    }
    const stop=onGoalInvalidation(refresh)
    const status=onSseStatus(s=>{if(s==="live")refresh()})
    document.addEventListener("visibilitychange",refresh)
    return ()=>{
      stop();status();clearTimeout(timer)
      document.removeEventListener("visibilitychange",refresh)
    }
  },[id])
}
