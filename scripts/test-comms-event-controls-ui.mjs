import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const eventSource=await readFile(new URL("../src/dsh/components/commsEvent.tsx",import.meta.url),"utf8")
const panelSource=await readFile(new URL("../src/dsh/components/commsPanel.tsx",import.meta.url),"utf8")

test("折叠通信事件不声明尚未挂载的详情区域",()=>{
  assert.match(eventSource,/aria-expanded=\{props\.open\}\s+aria-controls=\{props\.open \? detailIdOf\(row\.key\) : undefined\}/)
  assert.match(eventSource, /\{props\.open \? props\.children : null\}/)
})

test("展开时 aria-controls 指向唯一详情节点，且详情仅随同一事件展开挂载",()=>{
  assert.match(eventSource,/function detailIdOf\(key: string\): string/)
  assert.match(eventSource,/aria-controls=\{props\.open \? detailIdOf\(row\.key\) : undefined\}/)
  assert.match(eventSource,/id=\{detailIdOf\(row\.key\)\}/)
  assert.match(panelSource,/open=\{openKey === row\.key\}/)
  assert.match(panelSource,/\{openKey === row\.key \? \([\s\S]*?<CommsEventDetail/)
})
