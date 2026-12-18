import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const jsx=await readFile(new URL("../src/ui/WorkLens.tsx",import.meta.url),"utf8")
const css=await readFile(new URL("../src/ui/work-lens.css",import.meta.url),"utf8")

test("历史回放当前快照始终自动滚入图表视野，柱高只控制视觉条",()=>{
  assert.match(jsx,/selectedHistoryRef=useRef<HTMLButtonElement\|null>\(null\)/)
  assert.match(jsx,/scrollIntoView\(\{block:'nearest',inline:'nearest'\}\)/)
  assert.match(jsx,/ref=\{p===point\?selectedHistoryRef:undefined\}/)
  assert.match(jsx,/style=\{\{'--wl-bar-height':`\$\{Math\.max\(5,p\.total\?100\*p\.done\/p\.total:0\)\}%`\} as CSSProperties\}/)
})

test("手机历史图表支持横向浏览且每个柱按钮占满纵向触控区域",()=>{
  assert.match(css,/\.wl-history-graph\{[^}]*overflow-x:auto/)
  assert.match(css,/\.wl-history-graph button\{[^}]*flex:0 0 24px;width:24px;min-width:24px;height:100%/)
  assert.match(css,/\.wl-history-graph button::before\{[^}]*height:var\(--wl-bar-height\)/)
})

test("足够宽的桌面卡片会压缩柱宽并关闭横向滚动",()=>{
  assert.match(css,/@container wl \(min-width:580px\)\{\.wl-history-graph\{overflow-x:hidden;gap:2px\}\.wl-history-graph button\{flex:1 1 12px;width:auto;min-width:12px\}\}/)
})
