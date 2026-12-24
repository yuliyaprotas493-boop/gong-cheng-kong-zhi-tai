import {useMemo, useState} from "react"
import {analyzeIntent} from "../intentDraft"
import "./intentPreview.css"

const modes = {discuss:"讨论", suggest:"建议", execute:"执行意向", unknown:"意图不明"}
const changes = {initial:"",same:"内容相同",supplement:"补充",revision:"修订或撤回",edit:"措辞或顺序变化"}
type Version = {id:number, text:string}

function Row({label,items}:{label:string,items:string[]}) {
  return items.length ? <><dt>{label}</dt><dd>{items.join("；")}</dd></> : null
}

export function IntentPreview({text}:{text:string}) {
  if (!text.trim()) return null
  return <DraftHistory text={text}/>
}

function DraftHistory({text}:{text:string}) {
  const [versions,setVersions] = useState<Version[]>([])
  const [selected,select] = useState(0)
  const base = versions.find(v=>v.id===selected)
  const draft = useMemo(()=>analyzeIntent(text,base?.text),[text,base])
  const prohibited = new Set(draft.prohibitions)
  function record() {
    const id = (versions[0]?.id ?? 0)+1
    setVersions([{id,text},...versions.slice(0,4)])
    select(id)
  }
  return <aside className="gc-intent" aria-label="目标理解预览">
    <strong>本地预览 · {draft.awaitingConfirmation?"待确认":modes[draft.mode]}</strong>
    <p>仅供核对。记录草稿不会执行任务或更改现有授权。</p>
    {draft.awaitingConfirmation ? <p>原文要求先确认或审批，不能直接登记执行。请在获准后重新核对任务和授权。</p> : draft.mandateBlocked && <p>当前原文包含讨论、建议或停止要求，不能直接登记执行。</p>}
    {draft.mode==="unknown" && !draft.awaitingConfirmation && <p>待澄清，请明确要讨论、获取建议还是委托执行。</p>}
    <dl>
      <dt>目标</dt><dd>{draft.goal || "待明确"}</dd>
      <Row label="硬要求" items={draft.requirements}/>
      <Row label="建议请求" items={draft.suggestions}/>
      <Row label="禁止" items={draft.prohibitions}/>
      <Row label="时间" items={draft.timing}/>
      <Row label="成本" items={draft.cost}/>
      <Row label="优先顺序" items={draft.priority}/>
      <Row label="边界" items={draft.boundaries.filter(item=>!prohibited.has(item))}/>
      <Row label="已撤回" items={draft.retracted}/>
      <Row label="涉及范围" items={draft.impact}/>
    </dl>
    {base && <div className="gc-intent-compare">
      <label>对比草稿
        <select value={selected} onChange={event=>select(Number(event.target.value))}>
          {versions.map(v=><option key={v.id} value={v.id}>第 {v.id} 版</option>)}
        </select>
      </label>
      <strong>{changes[draft.change]}</strong>
      {draft.previousMode && draft.previousMode!==draft.mode && <> · {modes[draft.previousMode]} → {modes[draft.mode]}</>}
      <dl>
        <Row label="新增" items={draft.added}/>
        <Row label="移除" items={draft.removed}/>
      </dl>
      <details><summary>查看第 {base.id} 版原文</summary><pre>{base.text}</pre></details>
    </div>}
    <button type="button" disabled={!text.trim() || versions[0]?.text===text} onClick={record}>记录当前版本</button>
    <small>本页暂存最近 5 版，删空原文或离开后清除。</small>
  </aside>
}
