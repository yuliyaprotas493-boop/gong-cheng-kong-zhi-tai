import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/dsh/components/taskBoard.tsx",import.meta.url),"utf8")

test("任务状态筛选按钮向辅助技术暴露与视觉选中态一致的按下状态",()=>{
  assert.match(source,/role="group" aria-label=\{t\('fleet\.tasks\.filter'\)\}/)
  assert.match(source,/\(\['all', 'in_progress', 'pending', 'completed'\] as const\)\.map\(key => \([\s\S]*?className=\{'lc-gran-btn' \+ \(status === key \? ' lc-gran-on' : ''\)\}[\s\S]*?aria-pressed=\{status === key\}/)
  assert.match(source,/onClick=\{\(\) => \{ setStatus\(key\) \}\}/)
})
