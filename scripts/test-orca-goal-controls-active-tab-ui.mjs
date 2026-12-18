import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const ui=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")
const change=ui.match(/function change\(tab:View,goal=id\)\{([\s\S]*?)\n  \}/)?.[1]||""

test("重复点击当前页签直接 no-op，不发请求且不清空状态",()=>{
  assert.match(change,/if\(tab===view&&goal===id\)return/)
  assert.ok(change.indexOf("if(tab===view&&goal===id)")<change.indexOf("clear()"))
  assert.doesNotMatch(change,/if\(tab===view&&goal===id\)[^\n]*(?:load|refresh|run)\(/)
})

test("切换页签、选择其他目标仍使用既有清理与刷新流程",()=>{
  assert.match(change,/clear\(\)/)
  assert.match(change,/setView\(tab\);select\(goal\);run\(\(\)=>refresh\(tab,goal\)\)/)
  assert.match(ui,/onClick=\{\(\)=>change\("进度",linkedGoal\.id\)\}/)
})

test("手动刷新按钮仍调用 load",()=>{
  assert.match(ui,/onClick=\{\(\)=>run\(\(\)=>load\(\)\)\}>刷新/)
})
