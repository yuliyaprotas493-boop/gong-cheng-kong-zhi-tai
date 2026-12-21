import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const jsx=await readFile(new URL("../src/ui/WorkLens.tsx",import.meta.url),"utf8")
const css=await readFile(new URL("../src/ui/work-lens.css",import.meta.url),"utf8")
const desktopRules=Array.from(css.matchAll(/@media \(hover:hover\) and \(pointer:fine\)\{@container wl \(min-width:580px\)\{(\.wl-history-graph\{[^}]*\}\.wl-history-graph button\{[^}]*\}\.wl-history-graph button::before\{[^}]*\})\}\}/g),match=>match[1])

test("历史回放当前快照始终自动滚入图表视野，柱高只控制视觉条",()=>{
  assert.match(jsx,/selectedHistoryRef=useRef<HTMLButtonElement\|null>\(null\)/)
  assert.match(jsx,/scrollIntoView\(\{block:'nearest',inline:'nearest'\}\)/)
  assert.match(jsx,/ref=\{p===point\?selectedHistoryRef:undefined\}/)
  assert.match(jsx,/--wl-bar-height.*p\.kind==='sessions'.*p\.activeWorking.*p\.total\?100\*\(p\.done\?\?0\)\/p\.total/)
})

test("手机历史图表可横向浏览，宽屏触控卡片仍保留44px目标",()=>{
  assert.match(css,/\.wl-history-graph\{[^}]*overflow-x:auto/)
  assert.match(css,/\.wl-history-graph button\{[^}]*flex:0 0 24px;width:24px;min-width:24px;height:100%/)
  assert.match(css,/\.wl-history-graph button\{flex:0 0 44px;width:44px;min-width:44px\}/)
  assert.match(css,/\.wl-history-graph button::before\{[^}]*height:var\(--wl-bar-height\)/)
  assert.equal(Array.from(css.matchAll(/@container wl \(min-width:580px\)/g)).length,1,"只有一条宽卡片压缩规则")
  assert.equal(desktopRules.length,1,"580px 压缩阈值仅在可悬停的精细指针设备启用")
})

test("宽卡片桌面规则压缩常见历史且超长记录仍可滚动",()=>{
  const effectiveDesktopRule=desktopRules.at(-1)
  assert.ok(effectiveDesktopRule,"应存在宽卡片容器查询")
  assert.match(effectiveDesktopRule,/\.wl-history-graph\{overflow-x:auto;gap:2px\}/)
  assert.match(effectiveDesktopRule,/\.wl-history-graph button\{flex:1 1 12px;width:auto;min-width:12px\}/)
  assert.match(effectiveDesktopRule,/\.wl-history-graph button::before\{left:0;right:0\}/)
  assert.ok(css.lastIndexOf("@container wl (min-width:580px)")>css.indexOf(".wl-history-graph button{flex:0 0 44px;width:44px;min-width:44px}"),"桌面压缩规则须在通用44px触控规则之后生效")
})
