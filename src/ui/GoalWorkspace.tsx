import type {KeyboardEvent} from "react"
import type {GoalFocus} from "./GoalBrief"
import type {Index} from "../goalControlTypes"
import "./goalWorkspace.css"

const sections = ["总览","待办","进度","成果","动态"] as const
const tools = ["记忆与费用","终端","资源"] as const
export type View = typeof sections[number] | typeof tools[number] | "新目标"
const landing:Record<GoalFocus,View> = {
  总览:"总览", 沟通:"待办", 任务:"进度", 动态:"动态", 更多:"记忆与费用"
}
export const viewTitle:Record<View,string>={
  总览:"目标与决定", 待办:"目标待办", 进度:"目标指挥台", 成果:"交付与验收", 动态:"目标执行情况",
  记忆与费用:"个人记忆与费用", 终端:"共享程序", 资源:"职能保底与资源", 新目标:"新目标"
}
export const initialView = (focus:GoalFocus,resources:boolean):View=>resources?"资源":landing[focus]
export const briefFocus = (view:View):GoalFocus|undefined=>{
  if(view==="进度")return "任务"
  if(view==="记忆与费用")return "更多"
  if(view==="总览"||view==="动态")return view
}

function navKeys(e:KeyboardEvent<HTMLElement>){
  if(!["ArrowRight","ArrowDown","ArrowLeft","ArrowUp","Home","End"].includes(e.key))return
  const buttons=[...e.currentTarget.querySelectorAll("button")]
  const current=buttons.indexOf(document.activeElement as HTMLButtonElement)
  if(current<0)return
  e.preventDefault()
  const next=e.key==="Home"?0:e.key==="End"?buttons.length-1:(current+(e.key==="ArrowRight"||e.key==="ArrowDown"?1:-1)+buttons.length)%buttons.length
  buttons[next]?.focus()
}

type Workspace = {
  index:Index;id:string;view:View;pending:number
  change:(view:View,goal?:string)=>void;refresh:()=>void;disconnect:()=>void
}

export function GoalWorkspace({index,id,view,pending,change,refresh,disconnect}:Workspace){
  const tabs=(items:readonly View[])=>items.map(item=>
    <button key={item} type="button" aria-current={view===item?"page":undefined} onClick={()=>change(item)}>
      {item}{item==="待办"&&pending>0&&<span className="gw-badge"> {pending}</span>}
    </button>)
  return <header className="gw">
    <div className="gw-session">
      <strong>已连接 · {index.goals.length} 个登记目标</strong>
      <button type="button" onClick={refresh}>刷新</button>
      <button type="button" onClick={disconnect}>断开</button>
    </div>
    <div className="gw-target">
      {index.goals.some(g=>!g.disabled)?<select aria-label="选择目标" value={id} disabled={view==="新目标"||view==="资源"} onChange={e=>change(view,e.target.value)}>
        {!id&&<option value="" disabled>请选择目标</option>}
        {index.goals.map((goal,i)=><option key={goal.id} value={goal.id} disabled={goal.disabled}>{i+1}. {goal.title}</option>)}
      </select>:<span>暂无可用目标，请核对登记或创建新目标。</span>}
      <button aria-current={view==="新目标"?"page":undefined} type="button" onClick={()=>change("新目标")}>新目标</button>
    </div>
    <nav aria-label="目标指挥台视图" onKeyDown={navKeys}>{tabs(sections)}</nav>
    <nav aria-label="目标工具" onKeyDown={navKeys}>{tabs(tools)}</nav>
  </header>
}
