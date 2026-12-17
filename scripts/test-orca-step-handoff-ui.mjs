import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const ui=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")
test("handoff is rendered only for backend-eligible steps and only offers backend seats",()=>{
  assert.match(ui, /s\.handoffEligible===true&&<section className="gc-manual-review" aria-label=\{`步骤负责人转交：\$\{s\.label\}`\}>/)
  assert.match(ui, /s\.handoffSeats\.map\(seat=><option key=\{seat\.id\} value=\{seat\.id\}>\{seat\.label\}<\/option>\)/)
  assert.match(ui, /<option value="">请选择负责人席位<\/option>/)
  assert.doesNotMatch(ui, /handoffSeat\[s\.key\]\|\|s\.handoffSeats\[0\]/)
  assert.match(ui, /转交审计依据（必填/)
  assert.match(ui, /disabled=\{!handoffSeat\[s\.key\]\|\|!handoffEvidence\[s\.key\]\?\.trim\(\)\}/)
})
test("handoff binds plan, task revision and snapshot; requires evidence and refreshes without advancing",()=>{
  assert.match(ui, /api\("handoff_step",\{step:step\.key,targetSeat,planRevision:current\.planRevision,taskRevision:step\.handoffTaskRevision,expectedSnapshot:current\.handoffSnapshot,evidence\}\)/)
  assert.match(ui, /step\.handoffEligible!==true\|\|step\.handoffTaskRevision==null/)
  assert.match(ui, /!step\.handoffSeats\.some\(seat=>seat\.id===targetSeat\)/)
  assert.match(ui, /!evidence\.trim\(\)\|\|new TextEncoder\(\)\.encode\(evidence\)\.length>16384/)
  assert.match(ui, /await refresh\("进度"\)[\s\S]*say\(`已提交「\$\{step\.label\}」的负责人转交，状态已刷新。`\)/)
  const submit=ui.slice(ui.indexOf("function handoffStep"),ui.indexOf("async function refreshSchedules"))
  assert.doesNotMatch(submit, /api\("advance"|command\(/)
  assert.match(submit, /未自动重试/)
})
test("handoff fields stay in component state and are cleared on navigation",()=>{
  assert.match(ui, /const \[handoffSeat,setHandoffSeat\]=useState<Record<string,string>>\(\{\}\)/)
  assert.match(ui, /const \[handoffEvidence,setHandoffEvidence\]=useState<Record<string,string>>\(\{\}\)/)
  assert.match(ui, /setHandoffSeat\(\{\}\);setHandoffEvidence\(\{\}\)/)
  assert.doesNotMatch(ui, /localStorage\.(?:setItem|getItem).*handoff|sessionStorage\.(?:setItem|getItem).*handoff/)
})
