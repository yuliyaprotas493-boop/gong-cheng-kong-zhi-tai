import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source = await readFile(new URL("../src/app/chunk05-long-press-menu.tsx", import.meta.url), "utf8")
const keyHandler = source.match(/const key = \(e: KeyboardEvent\) => \{([\s\S]*?)\n    \};/)?.[1]

test("消息菜单作为模态框打开时把焦点放进菜单，并在关闭后恢复", () => {
  assert.match(source, /role="dialog"[\s\S]*?aria-modal="true"[\s\S]*?tabIndex=\{-1\}/)
  assert.match(source, /requestAnimationFrame\(\(\) => \{\s*const first = root \? getMenuFocusableElements\(root\)\[0\] : null;\s*\(first \?\? root\)\?\.focus\(\{ preventScroll: true \}\);/)
  assert.match(source, /focusWithUnmountFallback\(prev, \[root\]\)/)
  assert.match(source, /focusWithUnmountFallback\(root, \[root\], \{ anchorGone: true \}\)/)
})

test("Tab 与 Shift+Tab 在菜单首尾循环，背景焦点被拉回，空菜单仍可聚焦", () => {
  assert.ok(keyHandler, "应存在统一键盘处理器")
  assert.match(keyHandler, /e\.key !== "Tab" \|\| !root\) return/)
  assert.match(keyHandler, /if \(!first \|\| !last\) \{\s*e\.preventDefault\(\);\s*root\.focus\(\{ preventScroll: true \}\);/)
  assert.match(keyHandler, /e\.shiftKey && \(active === first \|\| active === root \|\| !root\.contains\(active\)\)/)
  assert.match(keyHandler, /last\.focus\(\)/)
  assert.match(keyHandler, /!e\.shiftKey && \(active === last \|\| active === root \|\| !root\.contains\(active\)\)/)
  assert.match(keyHandler, /first\.focus\(\)/)
})

test("菜单仍支持 Escape 关闭，卸载时移除监听并取消待执行聚焦", () => {
  assert.ok(keyHandler, "应存在统一键盘处理器")
  assert.match(keyHandler, /if \(e\.key === "Escape"\) \{\s*e\.preventDefault\(\);\s*closeRef\.current\(\);\s*return;/)
  assert.match(source, /cancelAnimationFrame\(focusFrame\)/)
  assert.match(source, /document\.removeEventListener\("keydown", key\)/)
})

test("菜单的焦点候选排除禁用、隐藏和不可见控件", () => {
  assert.match(source, /element\.tabIndex >= 0/)
  assert.match(source, /element\.matches\(":disabled"\)/)
  assert.match(source, /element\.closest\("\[hidden\], \[inert\], \[aria-hidden='true'\]"\)/)
  assert.match(source, /element\.getClientRects\(\)\.length > 0/)
  assert.match(source, /getComputedStyle\(element\)\.visibility !== "hidden"/)
})
