import {ComparisonTable} from "../c-stage/comparison"
import "./decisionRooms.css"

type Assessment={
  name:string;short:number|null;long:number|null;eligible:boolean;reversible:boolean
  evidence:string[];failure:string;reopen:string;veto:string|null
}
type Reading={
  method:string;source:string;version:number;basis:string;interpretation:string
  limitations:string;disagreement?:string|null
}
type Question={version:string;responded:boolean;responseState?:"once"|"project"|"withdrawn"|"pending"|"unanswered";options:string[]}
export type Rooms=Question&({blind:true}|Advice)
export type Advice={
  blind?:false;personal:string|null
  professional:{
    recommendation:string|null;alternative:string|null;reason:string;feasible:string[]
    weights:[number,number];assessments:Assessment[];evidence_pending?:string[]
    boundaries:{weight:string;before:string|null;after:string|null}[]
  }
  consultation:{reason:string;extra:number;planned:number;independent_families:number}
  culture?:{views:Reading[]}|null
}

const explanations:Record<string,string>={
  unknown:"材料不足，暂时无法比较。",blocked:"没有符合条件的方案。",sensitive:"首选尚未确定，请核对权重和取舍。",
  stable:"当前权重范围内首选不变。",covered:"已有意见覆盖这个问题。",pending:"已纳入原咨询计划。",
  sources_unverified:"历史意见的来源尚待核对，暂不计为已覆盖。",
  no_change:"继续咨询不会改变行动。",unauthorized:"未获追加咨询授权。",limit:"已达到咨询预算上限。",
  no_peer:"未确认可用的独立同行意见对。",check:"可再核对一次关键分歧，尚未派发。"
}

export function DecisionRooms({rooms,save}:{
  rooms:Rooms;save:(action:string,args:Record<string,unknown>)=>void
}){
  const {version}=rooms
  const form=(
    <section aria-label="我的选择">
      <h3>我的选择</h3>
      {rooms.responseState==="pending"?<>
        <p role="alert">已收到选择，项目记忆尚未写完。恢复时会沿用原选择。</p>
        <button type="button" className="primary" onClick={()=>save("decision-recover",{version})}>恢复项目记忆</button>
      </>:rooms.responseState==="withdrawn"?<p>已撤回此条项目记忆。</p>:rooms.responded?<><p>已记录本次选择。</p>
        {rooms.responseState==="once"&&<p>仅本次有效，未写入项目记忆。</p>}
        {rooms.responseState==="project"&&<p>项目记录已保存。可在更多中更正或撤回。</p>}
      </>:<form onSubmit={event=>{
        event.preventDefault()
        const form=new FormData(event.currentTarget)
        const choice=form.get("choice")
        if(typeof choice==="string"&&rooms.options.includes(choice)){
          save("decision-choice",{version,choice,once:form.get("remember")!=="yes"})
        }
      }}>
        <p>{rooms.blind?"先独立选择，记入项目后可用于预测你的偏好。":"已看过建议的选择会单独记录，不用于预测。"}记录选择不会启动执行。</p>
        <select name="choice" aria-label="我的方案" defaultValue="" required>
          <option value="" disabled>请选择方案</option>
          {rooms.options.map(option=><option key={option} value={option}>{option}</option>)}
        </select>
        <label><input type="checkbox" name="remember" value="yes"/>记入本项目，方便后续更正或撤回</label>
        <button className="primary" type="submit">记录选择</button>
        {rooms.blind&&<button type="button" onClick={()=>save("decision-reveal",{version})}>先看建议</button>}
      </form>}
    </section>
  )
  if(rooms.blind||!("professional" in rooms))return <div className="gc-rooms">{form}</div>
  return <AdvicePanel advice={rooms} send={save} version={version}>{form}</AdvicePanel>
}

export function AdvicePanel({advice:rooms,send:save,version,children}:{
  advice:Advice;send?:(action:string,args:Record<string,unknown>)=>void;version?:string;children?:React.ReactNode
}){
  const {personal,professional:p,consultation}=rooms
  const status=(name:string)=>p.evidence_pending?.includes(name)&&p.feasible.includes(name)?"依据待核":p.feasible.includes(name)?"可行":"已排除"
  const disagreement=personal&&p.recommendation&&personal!==p.recommendation
  function feedback(view?:Reading){
    if(!save||!version)return null
    const send=(outcome:string)=>save("decision-feedback",{
      version,track:view?"culture":"professional",source:view?.source??"professional",
      sourceVersion:view?.version??1,outcome
    })
    return <div className="gc-opinion-actions">
      <span>{view?"对你有帮助吗？":"实际结果支持建议吗？"}</span>
      <button type="button" onClick={()=>send(view?"helpful":"confirmed")}>{view?"有帮助":"支持"}</button>
      <button type="button" onClick={()=>send(view?"unhelpful":"refuted")}>{view?"没帮助":"不支持"}</button>
    </div>
  }
  return <div className="gc-rooms">
    <section aria-label="选择与取舍研究室">
      <h3>选择与取舍研究室</h3>
      <dl className="gc-comparison">
        <div><dt>专业建议</dt><dd>{p.recommendation??"暂无首选"}</dd></div>
        <div><dt>个人倾向预测</dt><dd>{personal??"暂时未知"}</dd></div>
      </dl>
      {disagreement&&<strong>预测与专业建议有分歧</strong>}
      <p>{explanations[p.reason]}{p.alternative&&<>备选为{p.alternative}。</>}</p>
      {consultation.reason!==p.reason&&<p>{explanations[consultation.reason]}</p>}
      <details>
        <summary>查看依据、风险与改选条件</summary>
        <p>长期权重范围 · {p.weights[0]/100}% 至 {p.weights[1]/100}%</p>
        {p.boundaries.map(point=><p key={point.weight}>长期权重跨过 {point.weight} 时，首选从
          {point.before??"并列"}转为{point.after??"并列"}。</p>)}
        <ComparisonTable scores rows={p.assessments.map(option=>({
          label:status(option.name)+" · "+option.name,
          before:option.short, after:option.long, unit:"分"
        }))}/>
        {p.assessments.map(option=><div className="gc-evidence" key={option.name}>
          <strong>{option.name} · {status(option.name)}</strong>
          <p>{option.reversible?"可撤回":"不可撤回"}</p>
          {option.veto&&<p>反例 · {option.veto}</p>}
          <p>风险 · {option.failure}</p><p>改选条件 · {option.reopen}</p>
          <p>依据 · {option.evidence.join("、")}</p>
        </div>)}
      </details>
      {p.recommendation&&feedback()}
    </section>
    {rooms.culture?.views.length?<section aria-label="玄学咨询室">
      <h3>玄学咨询室</h3>
      <p>仅供文化参考，不影响专业判断、授权或验收。</p>
      {rooms.culture.views.map(view=><div key={JSON.stringify([view.source,view.version])}>
        <div className="gc-evidence">
          <strong>{view.method} · {view.source}</strong>
          <p>{view.interpretation}</p>
          {view.disagreement&&<p>分歧 · {view.disagreement}</p>}
          <p>依据 · {view.basis}</p><p>局限 · {view.limitations}</p>
        </div>
        {feedback(view)}
      </div>)}
    </section>:null}
    {children}
  </div>
}
