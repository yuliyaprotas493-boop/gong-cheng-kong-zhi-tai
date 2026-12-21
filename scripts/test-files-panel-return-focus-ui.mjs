import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const app = await readFile(new URL("../src/pages/AccessPanels.tsx", import.meta.url), "utf8")
const start = app.indexOf("export function FilesPanel(")
const end = app.indexOf("export function BrowserPanel(", start)
assert.ok(start >= 0 && end > start, "FilesPanel should remain in AccessPanels.tsx")
const filesPanel = app.slice(start, end)
const effectEnd = filesPanel.indexOf("\n  const listQ")
const effectStart = filesPanel.lastIndexOf("useEffect(() =>", effectEnd)
assert.ok(effectStart >= 0 && effectEnd > effectStart, "file preview focus/scroll effect should be identifiable")
const focusEffect = filesPanel.slice(effectStart, effectEnd)

test("关闭文件预览后把焦点还给原文件行，并保留滚动位置", () => {
  assert.match(focusEffect, /if \(openPath\) \{[\s\S]*?filePreviewRef\.current\?\.scrollIntoView\(\{ block: "start" \}\)/)
  assert.match(focusEffect, /if \(!lastFile\) return/)
  assert.match(focusEffect, /querySelectorAll<HTMLButtonElement>\("button\[data-file-path\]"\)/)
  assert.match(focusEffect, /\.find\(\(\w+\) => \w+\.dataset\.filePath === lastFile\)/)
  assert.match(focusEffect, /\.focus\(\{ preventScroll: true \}\)/)
  assert.match(focusEffect, /\.scrollIntoView\(\{ block: "nearest" \}\)/)
  assert.match(focusEffect, /\[openPath, lastFile\]/)
})
