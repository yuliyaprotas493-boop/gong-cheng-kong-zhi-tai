import assert from "node:assert/strict"
import { readFile } from "node:fs/promises"
import test from "node:test"
import { matchesWorkFilter } from "../src/app/work-filter.mjs"

const source = await readFile(new URL("../src/app/chunk19-chat-list-section.tsx", import.meta.url), "utf8")
const start = source.indexOf("const q = query.trim()")
const end = source.indexOf("useEffect(()=>{if(!creating)", start)
const searchSetup = source.slice(start, end)

test("执行中和待处理筛选分别按会话状态判断，全部保留搜索结果", () => {
  const running = { running: true, pending: false }
  const pending = { running: false, pending: true }
  const idle = { running: false, pending: false }
  assert.equal(matchesWorkFilter("all", idle), true)
  assert.equal(matchesWorkFilter("running", running), true)
  assert.equal(matchesWorkFilter("running", pending), false)
  assert.equal(matchesWorkFilter("pending", pending), true)
  assert.equal(matchesWorkFilter("pending", running), false)
  assert.equal(matchesWorkFilter("pending", idle), false)
})

test("关键词搜索结果同时遵从当前会话状态筛选", () => {
  assert.ok(start >= 0 && end > start, "应能定位会话搜索与结果构造")
  assert.match(searchSetup, /const found = q[\s\S]*?matchesBotFilter\(b\)/)
  assert.match(searchSetup, /const foundClusters = q[\s\S]*?matchesClusterFilter\(c\)/)
  assert.match(searchSetup, /const foundRooms = q[\s\S]*?matchesCustomRoomFilter\(r\)/)
})

test("普通会话列表与搜索共用同一个状态筛选语义", () => {
  assert.match(source, /matchesWorkFilter\(workFilter,\s*\{\s*running:\s*chief\.running,\s*pending:\s*chiefUnreplied > 0\s*\}\)/)
  assert.match(source, /\.filter\(\(x\) => matchesWorkFilter\(workFilter, x\)\)/)
})
