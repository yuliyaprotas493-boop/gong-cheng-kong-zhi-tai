import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const desktopSource = await readFile(new URL("../src/app/chunk09-waiting-label.tsx", import.meta.url), "utf8")
const mobileSource = await readFile(new URL("../src/app/chunk24-mobile-tasks.tsx", import.meta.url), "utf8")

test("桌面和移动任务页分别基于当前拆分源码说明筛选空列表", () => {
  assert.match(desktopSource, /const hasActiveFilter = filter !== "" \|\| q !== ""/)
  assert.match(desktopSource, /hasActiveFilter \? "当前筛选没有符合的任务。" : snap\.dataStatus\?\.tasksNote/)
  assert.match(mobileSource, /q \|\| bucket !== "all" \|\| ownerFilter\s*\? "当前筛选没有符合的任务。"\s*: snap\.dataStatus\?\.tasksNote/)
  assert.match(mobileSource, /snap\.dataStatus\?\.tasksNote && \(/)
})

test("移动端负责人筛选单独导致无匹配时提示筛选空态并显示恢复按钮", () => {
  // 状态筛选/搜索均关闭、负责人有值时，两处空态条件必须仍为真。
  assert.match(mobileSource, /q \|\| bucket !== "all" \|\| ownerFilter/)
  assert.match(mobileSource, /\{\(q \|\| bucket !== "all" \|\| ownerFilter\) && \(/)
  assert.match(mobileSource, /aria-label="清除任务搜索、状态和负责人筛选"/)
  assert.match(mobileSource, /onClick=\{\(\) => \{ setQuery\(""\); setBucket\("all"\); setOwnerFilter\(""\); \}\}/)
  assert.match(mobileSource, /\(!ownerFilter \|\| \(t\.owner \|\| "__none__"\) === ownerFilter\)/)
})

test("未启用筛选时空任务不显示恢复按钮，任一过滤维度启用则可恢复", () => {
  assert.match(mobileSource, /\{\(q \|\| bucket !== "all" \|\| ownerFilter\) && \(/)
  for (const [q, bucket, owner, expected] of [
    ["", "all", "", false],
    ["", "all", "owner-a", true],
    ["needle", "all", "", true],
    ["", "doing", "", true],
    ["needle", "doing", "owner-a", true],
  ]) {
    assert.equal(Boolean(q || bucket !== "all" || owner), expected, `q=${q}, bucket=${bucket}, owner=${owner}`)
  }
})

test("清除操作恢复移动端全部筛选，桌面仍恢复搜索和状态筛选且保留触控尺寸", () => {
  assert.equal((desktopSource.match(/aria-label="清除任务搜索和状态筛选"/g) ?? []).length, 1)
  assert.match(desktopSource, /onClick=\{\(\) => \{ setQuery\(""\); setFilter\(""\); \}\}/)
  assert.match(mobileSource, /onClick=\{\(\) => \{ setQuery\(""\); setBucket\("all"\); setOwnerFilter\(""\); \}\}/)
  assert.match(desktopSource, /min-h-\[44px\][\s\S]*?>\s*清除筛选\s*<\/button>/)
  assert.match(mobileSource, /min-h-\[48px\][\s\S]*?>\s*清除筛选\s*<\/button>/)
})
