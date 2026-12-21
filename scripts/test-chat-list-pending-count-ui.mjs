import assert from "node:assert/strict"
import { readFile } from "node:fs/promises"
import test from "node:test"
import { countPendingVisibleRows } from "../src/app/chat-list-pending-count.mjs"

const component = await readFile(new URL("../src/app/chunk19-chat-list-section.tsx", import.meta.url), "utf8")
const shell = await readFile(new URL("../src/app/app-shell.tsx", import.meta.url), "utf8")
const chatView = await readFile(new URL("../src/app/app-views-1.tsx", import.meta.url), "utf8")
const home = await readFile(new URL("../src/app/chunk20-home-subpage.tsx", import.meta.url), "utf8")
const homeBottom = await readFile(new URL("../src/app/chat-home-bottom.tsx", import.meta.url), "utf8")

test("待处理徽标只数当前列表能显示的行，不把待回复单聊算进去", () => {
  const roomById = new Map([
    ["single:bot-a", { unreplied: 5 }],
    ["cluster:工部", { unreplied: 2 }],
    ["cluster:礼部", { unreplied: 0 }],
    ["cluster:无可见分组", { unreplied: 7 }],
  ])
  const count = countPendingVisibleRows({
    chiefUnreplied: 3,
    customRooms: [{ unreplied: 1 }, { unreplied: 0 }],
    clusters: [{ fn: "工部" }, { fn: "礼部" }],
    roomById,
  })
  assert.equal(count, 3, "总指挥、一个自定义群和一个可见职能群各是一条待处理行")
})

test("只有待回复单聊或没有待处理行时计数为零", () => {
  const singleOnly = new Map([["single:bot-a", { unreplied: 1 }]])
  assert.equal(countPendingVisibleRows({ chiefUnreplied: 0, customRooms: [], clusters: [], roomById: singleOnly }), 0)
  assert.equal(countPendingVisibleRows({ chiefUnreplied: 0, customRooms: [{ unreplied: 0 }], clusters: [], roomById: new Map() }), 0)
})

test("计数与筛选共用同一批可见会话类型，其他筛选口径不变", () => {
  assert.match(component, /pending: countPendingVisibleRows\(/)
  assert.match(component, /customRooms\.map\(/)
  assert.match(component, /\.\.\.clusters\.map\(/)
  assert.match(component, /\.filter\(\(x\) => workFilter === "all" \|\| \(workFilter === "running" \? x\.running : x\.pending\)\)/)
  assert.doesNotMatch(component, /pending: rooms\.filter\(\(r\) => r\.unreplied > 0\)\.length/)
  assert.match(component, /all: clusters\.length \+ customRooms\.length \+ \(chief \? 1 : 0\)/)
  assert.match(component, /running: clusters\.filter\(\(c\) => c\.bots\.some\(\(b\) => b\.running\)\)\.length \+ \(chief\?\.running \? 1 : 0\)/)
})

test("手机和桌面共用总览里的同一工作会话列表入口", () => {
  assert.match(shell, /__bag\.mobileOpen \? "flex" : "hidden"[\s\S]*?md:flex/)
  assert.match(shell, /__bag\.view\.kind === "chat" \? <AppView_chat s=\{__bag\} \/>/)
  assert.match(chatView, /<ChatHome[\s\S]*?\/>/)
  assert.match(home, /<ChatHomeBottom s=\{s\} \/>/)
  assert.match(homeBottom, /<ChatListSection[\s\S]*?\/>/)
})
