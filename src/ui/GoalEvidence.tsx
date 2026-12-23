import type {Detail, Results} from "../goalControlTypes"

export function evidenceReady(detail:Detail, result:Results){
  const status=detail.status
  if(!detail.delegated){
    if(status.phase!=="user_accepted")return result.verified!==false
    return status.verified===true&&result.verified===true&&
      status.canAccept===false&&result.canAccept===false
  }
  if(!status.verified||!result.verified||!result.evidenceSnapshot)return false
  if(status.phase==="user_accepted"){
    return result.acceptanceSnapshot===status.acceptanceSnapshot&&
      result.acceptanceSnapshot===result.evidenceSnapshot&&
      status.canAccept===false&&result.canAccept===false
  }
  return status.phase==="waiting_user_acceptance"&&status.canAccept===true&&result.canAccept===true
}

export function GoalEvidence({detail,result,act}:{
  detail:Detail;result:Results;act:(command:string,question:string)=>void
}){
  const verified=evidenceReady(detail,result)
  const accepted=detail.status.phase==="user_accepted"
  const label=(step:string)=>detail.steps.find(t=>t.key===step)?.label||"未匹配步骤"
  return <>
    <h3>{verified?"独审通过的成果":"待核实的成果"}{verified&&<> · {result.results.length}</>}</h3>
    {accepted&&<p>此目标已有验收记录。</p>}
    {!verified&&<p role="alert">{accepted?"当前证据与原验收记录无法核对，已隐藏成果正文。":
      "独审证据未通过核验，暂不能验收。请核对每项要求、产物与回执。"}</p>}
    {result.checks?.map(check=><p key={check.line}>{check.verified?"已核实":"待核实"} · {check.criterion}（{label(check.step)}）</p>)}
    {verified&&!result.results.length&&<p>还没有通过独审的步骤。</p>}
    {verified&&result.results.map((s,i)=><details key={s.step}><summary>{i+1}. {label(s.step)} · 查看成果</summary>
      <pre>{s.output}</pre>
      {accepted&&<button type="button" onClick={()=>act("remember "+s.step+" "+s.sha256,"将完整文本保存为此频道该席位的记忆？")}>保存为席位记忆</button>}
    </details>)}
  </>
}
