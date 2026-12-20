import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
const api = await readFile(new URL("../src/api.ts", import.meta.url), "utf8") + await readFile(new URL("../src/localOutbox.ts", import.meta.url), "utf8")
const s2 = await readFile(new URL("../src/app/app-section-2.tsx", import.meta.url), "utf8")
const s3 = await readFile(new URL("../src/app/app-section-3.tsx", import.meta.url), "utf8")
const s4 = await readFile(new URL("../src/app/app-section-4.tsx", import.meta.url), "utf8")

test("未连接发送明标未送达并持久化本地草稿", () => {
  assert.match(api, /u05-local-outbox-v1/)
  assert.match(api, /status: "failed", delivery: "local-draft"/)
  assert.match(api, /未送达：未连接执行端，已保存本地草稿/)
  assert.match(api, /delivered: false/)
})
test("重发仍未送达不假成功", () => {
  assert.match(api, /重发仍未送达/)
  assert.match(s2, /r\?\.delivered === false/)
  assert.doesNotMatch(s2, /已叫总指挥了/)
})
test("带上下文发送不提示已发给", () => {
  assert.doesNotMatch(s4, /已发给\$\{chiefDisplay\}/)
  assert.match(s4, /送达状态以聊天里的标记为准/)
})
test("拍板未送达保留卡片且快照不隐藏", () => {
  assert.match(s3, /决定「\$\{option\}」已保存本地草稿，但未送达执行端，卡片保留/)
  assert.match(api, /decisions: state\.decisions\.filter\(\(d: Any\) => d\.delivered === true\)/)
})
