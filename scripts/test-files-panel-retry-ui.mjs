import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const app = await readFile(new URL("../src/pages/AccessPanels.tsx", import.meta.url), "utf8")
const css = await readFile(new URL("../src/compact-layout.css", import.meta.url), "utf8")
const start = app.indexOf("export function FilesPanel(")
const end = app.indexOf("export function BrowserPanel(", start)
assert.ok(start >= 0 && end > start, "FilesPanel and BrowserPanel should remain in AccessPanels.tsx")
const filesPanel = app.slice(start, end)

test("文件列表网络错误或服务端错误都提供可执行的重试操作", () => {
  assert.match(filesPanel, /listQ\.isError \|\| listQ\.data\?\.error \? \([\s\S]*?<p role="alert"/)
  assert.match(filesPanel, /onClick=\{\(\) => void listQ\.refetch\(\)\}/)
  assert.match(filesPanel, /disabled=\{listQ\.isFetching\}/)
  assert.match(filesPanel, /listQ\.isFetching \? "正在重试…" : "重试读取"/)
})

test("重试控件在移动端保持44px触控高度，并在各视口占满可用宽度", () => {
  assert.match(filesPanel, /className="wx3-text-button w-full text-left disabled:opacity-50"/)
  assert.match(css, /\.wx3-text-button\{min-height:44px;/)
})

test("加载中与空目录状态仍分别显示，不会误显示为失败", () => {
  assert.match(filesPanel, /listQ\.isPending \? \([\s\S]*?读取中…[\s\S]*?\) : listQ\.isError \|\| listQ\.data\?\.error \?/)
  assert.match(filesPanel, /\) : entries\.length === 0 \? \([\s\S]*?这个目录是空的。/)
})
