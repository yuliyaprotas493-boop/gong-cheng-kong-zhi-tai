import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("调整计划理由与最终验收依据是相互独立的输入状态",()=>{
  assert.match(source,/const \[revisionReason,setRevisionReason\]=useState\(""\)/)
  assert.match(source,/const \[acceptanceDraft,setAcceptanceDraft\]=useState<\{token:string,text:string\}>\(\)/)
  assert.doesNotMatch(source,/const \[reason,write\]=useState\(""\)/)
})

test("调整计划字段只读写重排理由并将其提交给 revise",()=>{
  assert.match(source,/textarea placeholder="说明为什么需要重排" value=\{revisionReason\} onChange=\{e=>setRevisionReason\(e\.target\.value\)\}/)
  assert.match(source,/disabled=\{!revisionReason\.trim\(\)\} onClick=\{\(\)=>run\(async\(\)=>setPlan\(await api\("revise",\{reason:revisionReason\}\)\)\)\}/)
})

test("最终验收字段只读写验收依据，空依据时禁用并只提交自己的值",()=>{
  assert.match(source,/textarea maxLength=\{2048\} placeholder="写下核对结果与验收依据" value=\{acceptanceEvidence\} onChange=\{e=>setAcceptanceDraft\(\{token:result\.token,text:e\.target\.value\}\)\}/)
  assert.match(source,/disabled=\{!acceptanceEvidence\.trim\(\)\|\|\(d\.engineering&&!allRecorded\)\} onClick=\{\(\)=>act\("accept "\+result\.token\+" "\+acceptanceEvidence\.trim\(\)/)
  assert.match(source,/function clearGoalDrafts\(\)\{setRevisionReason\(""\);setAcceptanceDraft\(undefined\)\}/)
  assert.match(source,/if\(goal!==id\)clearGoalDrafts\(\)/)
})

test("验收依据只属于当前成果令牌，读到新证据或已知失效时不能复用旧稿",()=>{
  assert.match(source,/acceptanceEvidence=result\?\.token===acceptanceDraft\?\.token\?\(acceptanceDraft\?\.text\?\?""\):""/)
  assert.match(source,/setResult\(delivered\);setAcceptanceDraft\(current=>current\?\.token===delivered\.token\?current:undefined\)/)
  assert.match(source,/if\(!evidenceReady\(d,delivered\)\)\{setAcceptanceDraft\(undefined\);clearArtifacts\(\)/)
})
