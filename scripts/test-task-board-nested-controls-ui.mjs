import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/dsh/components/taskBoard.tsx",import.meta.url),"utf8")
const styles=await readFile(new URL("../src/dsh/styles/fleet.css",import.meta.url),"utf8")
const agentRow=source.slice(source.indexOf("const renderAgentRow"),source.indexOf("const renderTeamRow"))
const teamRow=source.slice(source.indexOf("const renderTeamRow"),source.indexOf("const renderGroup"))

function liOpening(block) {
  return block.match(/<li([\s\S]*?)>/)?.[1] ?? ""
}

test("Agent 与团队任务行使用独立原生展开按钮，而非带按钮后代的 role=button 列表项",()=>{
  for (const [name, block] of [["Agent", agentRow], ["团队任务", teamRow]]) {
    const opening=liOpening(block)
    assert.notEqual(opening,"",`${name} 行应存在列表项`)
    assert.doesNotMatch(opening,/role="button"|tabIndex=|aria-expanded=|onKeyDown=/,`${name} 列表项不应充当按钮`)
    assert.match(block,/className="lc-team-task-toggle"/)
    assert.match(block,/aria-expanded=\{open\}/)
    assert.match(block,/onClick=\{\(\) => \{ toggleOpen\(row\) \}\}/)
  }
})

test("负责人和依赖按钮位于展开按钮之外，整行鼠标点击仍跳过按钮目标",()=>{
  const toggleEnd=teamRow.indexOf("</button>")
  const ownerButton=teamRow.indexOf('className="lc-team-task-owner"')
  const dependencyButton=teamRow.indexOf('className="lc-team-task-dep"')
  assert.ok(toggleEnd >= 0 && ownerButton > toggleEnd && dependencyButton > toggleEnd)
  assert.match(source,/target\.closest\('button'\) !== null \|\| target\.closest\('a'\) !== null\) return/)
})

test("新展开按钮仍提供可见的键盘焦点样式",()=>{
  assert.match(styles,/\.lc-team-task-toggle:focus-visible[^{}]*\{[^}]*outline:\s*2px solid/)
})
