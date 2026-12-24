import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const ui=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")
const load=ui.match(/async function load\([^)]*\)\{([\s\S]*?)\n  \}/)?.[1]
assert.ok(load,"找不到目标加载函数，不能验证快照选择")

test("新目标加载不继承 intake policy 的 MEMORY 或 SOUL 快照选择",()=>{
  assert.match(load,/if\(!sameMemoryScope\)return \{\}/)
  assert.match(load,/if\(!sameSoulScope\)return \{\}/)
  assert.doesNotMatch(load,/selectedMemories|selectedSouls/)
})

test("刷新时仅保留同作用域且仍在候选列表中的显式快照",()=>{
  assert.match(load,/sameScope\(index\?\.intake\?\.memoryScopes,list\.intake\?\.memoryScopes\)/)
  assert.match(load,/availableMemories\.has\(seat\+":"\+digest\)/)
  assert.match(load,/sameScope\(index\?\.intake\?\.soulScopes,list\.intake\?\.soulScopes\)/)
  assert.match(load,/availableSouls\.has\(seat\+":"\+digest\)/)
})

test("新目标默认选择本次不复用，明确选择仍写入当前选择状态",()=>{
  assert.match(ui,/checked=\{!memorySelection\[seat\]\} onChange=\{\(\)=>chooseMemory\(seat,""\)\}/)
  assert.match(ui,/checked=\{memorySelection\[seat\]===choice\.sha256\} onChange=\{\(\)=>chooseMemory\(seat,choice\.sha256\)\}/)
  assert.match(ui,/function chooseMemory\(seat:string,digest:string\)\{\s*setMemorySelection\(current=>\{const next=\{\.\.\.current\};if\(digest\)next\[seat\]=digest;else delete next\[seat\];return next\}\)/)
  assert.match(ui,/checked=\{!soulSelection\[seat\]\} onChange=\{\(\)=>chooseSoul\(seat,""\)\}/)
  assert.match(ui,/checked=\{soulSelection\[seat\]===choice\.sha256\} onChange=\{\(\)=>chooseSoul\(seat,choice\.sha256\)\}/)
})

test("同一显式快照选择在 plan 与 activate 请求中传递",()=>{
  assert.match(ui,/api\(intake\.adviceOnly\?"advice":"plan",\{text:packet\.current,memories:memorySelection,souls:soulSelection\}\)/)
  assert.match(ui,/api\("activate",\{text:packet\.current,digest:plan\.digest,memories:memorySelection,souls:soulSelection\}\)/)
})

test("进入新目标或断开连接时重置选择，刷新保留有效选择",()=>{
  const change=ui.match(/function change\(tab:View,goal=id\)\{([\s\S]*?)\n  \}/)?.[1]||""
  assert.match(change,/const startsNewGoal=tab==="新目标"&&view!=="新目标"/)
  assert.match(change,/if\(startsNewGoal\)\{setMemorySelection\(\{\}\);setSoulSelection\(\{\}\)\}/)
  assert.match(load,/setMemorySelection\(current=>/)
  assert.match(load,/setSoulSelection\(current=>/)
  // The whole private subtree, including both selections, is recreated on disconnect.
  assert.match(ui,/<OwnerConsole key=\{connection\.epoch\}/)
  assert.match(ui,/reset\(\{epoch:connection\.epoch\+1,message\}\)/)
  assert.match(ui,/function disconnect\(message=""\)\{key\.current="";session\.current="";reset\(message\)\}/)
  for(const selection of ["memorySelection","soulSelection"]){
    assert.ok(ui.indexOf("const ["+selection+",")>ui.indexOf("function OwnerConsole("))
  }

})
