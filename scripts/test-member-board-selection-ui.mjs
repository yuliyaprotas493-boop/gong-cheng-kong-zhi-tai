import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/dsh/components/memberBoard.tsx",import.meta.url),"utf8")
const styles=await readFile(new URL("../src/dsh/styles/fleet.css",import.meta.url),"utf8")
const memberCards=source.slice(source.indexOf("members.map((member) => {"),source.indexOf("others.map((node) => {"))
const otherCards=source.slice(source.indexOf("others.map((node) => {"))

function selectButtonEnd(block) {
  const start=block.indexOf('className="lc-member-select"')
  assert.ok(start >= 0,"卡片应存在独立选择按钮")
  const end=block.indexOf("</button>",start)
  assert.ok(end > start,"选择按钮应有明确闭合边界")
  return end
}

test("团队成员与其他成员均用原生按压按钮选择，卡片本身不再模拟按钮",()=>{
  assert.equal((source.match(/className="lc-member-select"/g) ?? []).length,2)
  for (const [name,block] of [["团队成员",memberCards],["其他成员",otherCards]]) {
    assert.doesNotMatch(block,/role="button"|tabIndex=\{0\}|onKeyDown=/,`${name} 卡片不应拦截子按钮键盘事件`)
    assert.match(block,/className="lc-member-select"[\s\S]*?aria-pressed=\{props\.pinnedId === (?:member|node)\.id\}[\s\S]*?onClick=\{\(\) => \{ props\.onPin\((?:member|node)\.id\) \}\}/,`${name} 选择控件应报告按压状态并响应原生按钮激活`)
  }
})

test("任务、侧栏与进入控件位于选择按钮之外；卡片其他区域仍可鼠标选择",()=>{
  const memberEnd=selectButtonEnd(memberCards)
  assert.ok(memberCards.indexOf("lc-member-tasks",memberEnd) > memberEnd)
  assert.ok(memberCards.indexOf("opens(member.id)",memberEnd) > memberEnd)
  const otherEnd=selectButtonEnd(otherCards)
  assert.ok(otherCards.indexOf("opens(node.id)",otherEnd) > otherEnd)
  assert.equal((source.match(/target\.closest\('button, a'\) !== null\) return/g) ?? []).length,2)
})

test("原生选择按钮有可见键盘焦点样式",()=>{
  assert.match(styles,/\.lc-member-select:focus-visible\s*\{/)
  assert.match(styles,/\.lc-member-select:focus-visible[^\{]*\{[^}]*outline:\s*2px solid/)
})
