import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source = await readFile(new URL("../src/App.tsx", import.meta.url), "utf8")
const tasksPageStart = source.indexOf("function TasksPage(")
const tasksPageEnd = source.indexOf("\nfunction TaskDetail(", tasksPageStart)
const desktopPage = source.slice(tasksPageStart, tasksPageEnd)
const mobilePageStart = source.indexOf("function MobileTasks(")
const mobilePageEnd = source.indexOf("\n// ---------- 实时搜查", mobilePageStart)
const mobilePage = source.slice(mobilePageStart, mobilePageEnd)

test("桌面和手机任务页均能说明空列表由筛选造成", () => {
  assert.match(desktopPage, /const hasActiveFilter = filter !== "" \|\| q !== ""/)
  assert.match(desktopPage, /hasActiveFilter \? "当前筛选没有符合的任务。" : snap\.dataStatus\?\.tasksNote/)
  assert.match(mobilePage, /q \|\| bucket !== "all"\s*\? "当前筛选没有符合的任务。"\s*: snap\.dataStatus\?\.tasksNote/)
  assert.match(mobilePage, /snap\.dataStatus\?\.tasksNote && \(/)
})

test("清除操作会还原两端的搜索词和状态筛选，并满足触控尺寸", () => {
  assert.equal((source.match(/aria-label="清除任务搜索和状态筛选"/g) ?? []).length, 2)
  assert.match(desktopPage, /onClick=\{\(\) => \{ setQuery\(""\); setFilter\(""\); \}\}/)
  assert.match(mobilePage, /onClick=\{\(\) => \{ setQuery\(""\); setBucket\("all"\); setOwnerFilter\(""\); \}\}/)
  assert.match(desktopPage, /min-h-\[44px\][\s\S]*?>\s*清除筛选\s*<\/button>/)
  assert.match(mobilePage, /min-h-\[48px\][\s\S]*?>\s*清除筛选\s*<\/button>/)
})
