import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/dsh/components/agentGraph.tsx",import.meta.url),"utf8")
const card=source.slice(source.indexOf("function AgentCard"))

test("提供打开回调时，当前 Agent 卡片可聚焦并用 Enter/Space 打开",()=>{
  assert.match(source,/onOpen=\{props\.onOpen\}/)
  assert.match(card,/const interactive = selectable \|\| props\.onOpen !== undefined/)
  assert.match(card,/role=\{interactive \? 'button' : undefined\}/)
  assert.match(card,/tabIndex=\{interactive \? 0 : undefined\}/)
  assert.match(card,/onKeyDown=\{interactive \? \(ev\) => \{[\s\S]*?props\.onKeyOpen\(ev\)[\s\S]*?\} : undefined\}/)
  assert.match(source,/if \(ev\.key !== 'Enter' && ev\.key !== ' '\) return[\s\S]*?else open\(id\)/)
})

test("没有选择或打开回调时，不将卡片渲染为无动作按钮",()=>{
  assert.match(card,/const interactive = selectable \|\| props\.onOpen !== undefined/)
  assert.match(card,/onClick=\{interactive \? \(\) => \{[\s\S]*?\} : undefined\}/)
  assert.match(card,/onKeyDown=\{interactive \? \(ev\) => \{[\s\S]*?props\.onKeyOpen\(ev\)[\s\S]*?\} : undefined\}/)
  assert.match(card,/aria-pressed=\{selectable \? props\.pinned : undefined\}/)
})
