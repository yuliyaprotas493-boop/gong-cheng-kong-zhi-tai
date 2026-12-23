import type {Plan} from "../goalControlTypes"
import {AdvicePanel} from "./DecisionRooms"
import {formatMicros} from "./GoalProgress"

const actions = new Map([
  ["research","调研"], ["document","编写文档"], ["strategy","制定策略"], ["plan","规划"],
  ["decompose","拆分任务"], ["communicate","沟通"], ["skills","整理技能"], ["budget","核算预算"],
  ["patrol","巡查"], ["risk_report","报告风险"], ["operations_report","报告运行情况"],
])

export function Proposal({plan,apply}:{plan:Plan;apply:()=>void}){
  if(plan.state==="advice_only"&&plan.advice)return <section>
    <p role="status">仅提供建议，未启动执行。</p>
    <AdvicePanel advice={plan.advice}/>
  </section>
  if(plan.state==="mandate_ready"&&plan.mandate){
    const m=plan.mandate
    return <section>
      <h3>核对文本委托</h3>
      <p>项目 {m.project} · 授权上限 {formatMicros(m.cap,m.unit)??"待核对"}</p>
      <p>允许的操作 · {m.actions.map(action=>actions.get(action)??action).join("、")}</p>
      <p>截止 {new Date(m.expires*1000).toLocaleString("zh-CN",{hour12:false})}</p>
      <p>{m.repairLimit>0?`独审驳回后可自动返工，整份委托最多 ${m.repairLimit} 次，费用计入原上限。`:"未授权自动返工。"}</p>
      <h4>逐项验收条件</h4>
      <p style={{whiteSpace:"pre-wrap"}}>{m.acceptance}</p>
      <p>确认后将调用规划模型，合规方案可自动执行和独审。最终验收由你决定。</p>
      <button type="button" className="primary" onClick={apply}>确认委托并开始规划</button>
    </section>
  }
  if(plan.state!=="proposal_ready")return <p role="status">{plan.state==="no_revision_proposal"?"当前没有待确认的修订。":plan.state==="resource_waiting"?"规划资源暂不可用。":"提案不可用，请核对授权与版本。"}</p>
  return <section><h3>{plan.title}</h3>{plan.source&&<p>{plan.source}</p>}{plan.steps.map((s,i)=><p key={i}>{i+1}. {s.label} · {s.dependencies} 项依赖<br/>{s.text}</p>)}
    <button type="button" className="primary" onClick={apply}>确认并启用此计划</button></section>
}
