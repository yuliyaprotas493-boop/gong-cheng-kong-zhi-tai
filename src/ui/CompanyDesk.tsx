import {useState} from "react"
import GoalControls from "../GoalControls"
import "./companyDesk.css"

export default function CompanyDesk(){
  const [title,setTitle]=useState("")
  return <main className="company-desk" data-connected={!!title}>
    <header className="cd-top">
      <div className="cd-brand"><svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
        <rect width="32" height="32" rx="10" fill="currentColor"/>
        <path d="M8 23V10l8 8 8-8v13" fill="none" stroke="white" strokeWidth="2.5" strokeLinejoin="round"/>
        <circle cx="16" cy="9" r="2.5" fill="#efbd72"/>
      </svg>Muse <span>工作台</span></div>
      {title&&<strong>{title}</strong>}
      <a href="?team=1" onClick={e=>{if(title&&!confirm("离开将断开目标连接，并清除本页草稿。打开团队工具？"))e.preventDefault()}}>团队工具 ↗</a>
    </header>
    <div className="cd-inner"><GoalControls primary focus="总览" onTitle={setTitle}/></div>
  </main>
}
