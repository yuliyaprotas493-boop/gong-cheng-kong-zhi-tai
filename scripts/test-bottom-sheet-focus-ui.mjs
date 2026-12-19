import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/ui/BottomSheet.tsx",import.meta.url),"utf8")
const keyHandler=source.match(/const onKey = \(e: KeyboardEvent\) => \{([\s\S]*?)\n    \};/)?.[1]

test("BottomSheet 暴露模态语义、打开时聚焦面板并在关闭后恢复焦点",()=>{
  assert.match(source,/role="dialog" aria-modal="true" aria-label=\{title\}/)
  assert.match(source,/requestAnimationFrame\(\(\)\s*=>\s*panelRef\.current\?\.focus\(\)\)/)
  assert.match(source,/restoreSheetFocus\(previous,ancestors,panelAtOpen\)/)
  assert.match(source,/if \(!el\.isConnected \|\| inPanel\(el\)\) return false;\s*el\.focus\(\{ preventScroll: true \}\)/)
  assert.match(source,/if \(sheetStack\[sheetStack\.length - 1\] !== sheetToken\) return;/)
  assert.match(source,/removeEventListener\("keydown", onKey\)/)
})

test("Tab 与 Shift+Tab 在抽屉首尾控件间循环，外部焦点也被拉回",()=>{
  assert.ok(keyHandler,"应存在统一键盘处理器")
  assert.match(keyHandler,/e\.key !== "Tab"\) return/)
  assert.match(keyHandler,/const focusable = getFocusableElements\(panel\)/)
  assert.match(keyHandler,/e\.shiftKey && \(active === first \|\| active === panel \|\| !panel\.contains\(active\)\)/)
  assert.match(keyHandler,/last\.focus\(\)/)
  assert.match(keyHandler,/!e\.shiftKey && \(active === last \|\| active === panel \|\| !panel\.contains\(active\)\)/)
  assert.match(keyHandler,/first\.focus\(\)/)
})

test("焦点列表排除禁用、隐藏和不可见元素，空列表时将焦点留在面板",()=>{
  assert.match(source,/element\.tabIndex >= 0/)
  assert.match(source,/element\.matches\(":disabled"\)/)
  assert.match(source,/element\.closest\("\[hidden\], \[inert\], \[aria-hidden='true'\]"\)/)
  assert.match(source,/element\.getClientRects\(\)\.length > 0/)
  assert.match(source,/getComputedStyle\(element\)\.visibility !== "hidden"/)
  assert.match(keyHandler,/if \(!first \|\| !last\) \{\s*e\.preventDefault\(\);\s*panel\.focus\(\);/)
})

test("Escape 仍只关闭抽屉并阻止浏览器默认行为",()=>{
  assert.ok(keyHandler,"应存在统一键盘处理器")
  assert.match(keyHandler,/if \(e\.key === "Escape"\) \{\s*e\.preventDefault\(\);\s*closeRef\.current\(\);\s*return;/)
})
