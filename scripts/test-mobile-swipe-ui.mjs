import assert from "node:assert/strict"
import { readFile } from "node:fs/promises"
import test from "node:test"
import { hasScrollableHorizontalAncestor } from "../src/app/mobile-swipe.mjs"

const shell = await readFile(new URL("../src/app/app-shell.tsx", import.meta.url), "utf8")

function element({ parentElement = null, clientWidth = 0, scrollWidth = 0, overflowX = "visible" } = {}) {
  return { parentElement, clientWidth, scrollWidth, overflowX }
}
const styleOf = (node) => ({ overflowX: node.overflowX })

test("手机：真实横向溢出的筛选轨道把横拖交给轨道，不启动主页面滑动", () => {
  const root = element({ clientWidth: 358, scrollWidth: 358, overflowX: "hidden" })
  const rail = element({ parentElement: root, clientWidth: 150, scrollWidth: 800, overflowX: "auto" })
  const gap = element({ parentElement: rail })
  assert.equal(hasScrollableHorizontalAncestor(gap, root, styleOf), true)
})

test("普通内容、未溢出的标签栏或不可横向滚动的容器不阻止页面滑动", () => {
  const root = element({ clientWidth: 358, scrollWidth: 358, overflowX: "hidden" })
  const fits = element({ parentElement: root, clientWidth: 300, scrollWidth: 300, overflowX: "auto" })
  const gap = element({ parentElement: fits })
  assert.equal(hasScrollableHorizontalAncestor(gap, root, styleOf), false)
  const hiddenOverflow = element({ parentElement: root, clientWidth: 150, scrollWidth: 800, overflowX: "hidden" })
  assert.equal(hasScrollableHorizontalAncestor(hiddenOverflow, root, styleOf), false)
  assert.equal(hasScrollableHorizontalAncestor(root, root, styleOf), false, "主滚动区域本身不是内层滚动条")
})

test("横向滚动保护接入手机主视图手势，桌面仍由既有 768px 断点禁用页面滑动", () => {
  assert.match(shell, /import \{ hasScrollableHorizontalAncestor \} from "\.\/mobile-swipe\.mjs"/)
  assert.match(shell, /hasScrollableHorizontalAncestor\(target,e\.currentTarget,\(element\)=>window\.getComputedStyle\(element\)\)/)
  assert.match(shell, /if \(!start \|\| window\.innerWidth >= 768\) return;/)
})
