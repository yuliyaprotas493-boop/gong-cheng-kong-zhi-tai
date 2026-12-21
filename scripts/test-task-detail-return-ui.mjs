import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import {previousRouteView, requestTaskReturn} from "../src/app/route-history.mjs"

const header = await readFile(new URL("../src/app/app-header.tsx", import.meta.url), "utf8")
const taskView = await readFile(new URL("../src/app/app-views-1.tsx", import.meta.url), "utf8")
const taskDetail = await readFile(new URL("../src/app/chunk10-task-detail.tsx", import.meta.url), "utf8")
const taskCard = await readFile(new URL("../src/app/chunk23-mobile-task-card.tsx", import.meta.url), "utf8")
const navigation = await readFile(new URL("../src/app/app-section-2.tsx", import.meta.url), "utf8")

test("从依赖任务 B 连续返回会先回到任务 A，再回到任务列表", () => {
  const routeStack = [0, 1, 2]
  const routeViews = new Map([
    [0, {kind: "tasks"}],
    [1, {kind: "task", id: "A"}],
    [2, {kind: "task", id: "B"}],
  ])
  assert.deepEqual(previousRouteView(routeStack, 2, routeViews), {kind: "task", id: "A"})
  assert.deepEqual(previousRouteView(routeStack, 1, routeViews), {kind: "tasks"})
})

test("根路由或失效的路由 id 使用任务列表作为安全回退", () => {
  const routeViews = new Map([[0, {kind: "tasks"}]])
  assert.equal(previousRouteView([0], 0, routeViews), undefined)
  assert.equal(previousRouteView([0], 42, routeViews), undefined)
  assert.equal(previousRouteView([0, 9], 9, new Map([[9, {kind: "task", id: "missing-parent"}]])), undefined)
  const calls = []
  const pending = {current: false}
  requestTaskReturn({routeStack: [0], currentRouteId: 0, routeViews, pending, openView: (...args) => calls.push(args)})
  assert.deepEqual(calls, [[{kind: "tasks"}, true]])
  assert.equal(pending.current, false)
})

test("两次快速返回只发起一次浏览器回退，恢复后才能再返回", () => {
  const routeStack = [0, 1, 2]
  const routeViews = new Map([[0, {kind: "tasks"}], [1, {kind: "task", id: "A"}], [2, {kind: "task", id: "B"}]])
  const pending = {current: false}
  const calls = []
  const openView = (...args) => calls.push(args)
  const params = {routeStack, currentRouteId: 2, routeViews, pending, openView}
  requestTaskReturn(params)
  requestTaskReturn(params)
  assert.deepEqual(calls, [[{kind: "task", id: "A"}, true]])
  assert.equal(pending.current, true)
  // The app clears the lock on popstate, then the next click returns from A.
  pending.current = false
  requestTaskReturn({...params, currentRouteId: 1})
  assert.deepEqual(calls[1], [{kind: "tasks"}, true])
})

test("手机标题栏和桌面详情复用相同返回入口，popstate 释放返回锁", () => {
  assert.match(header, /__bag\.view\.kind === "task"\) __bag\.returnFromTask\(\)/)
  assert.match(taskView, /onBack=\{__bag\.returnFromTask\}/)
  assert.match(navigation, /const returnFromTask = \(\) => requestTaskReturn\(/)
  assert.match(navigation, /const onPop = \(event: PopStateEvent\) => \{\s*taskReturnPending\.current = false;/)
  assert.match(navigation, /if \(previousView && routeViewKey\(previousView\) === routeViewKey\(v\)\)\s*\{\s*window\.history\.back\(\)/)
  const mobileBackStart = header.indexOf('aria-label="返回上一页"')
  const mobileBackEnd = header.indexOf("</button>", mobileBackStart)
  const mobileBack = header.slice(mobileBackStart, mobileBackEnd)
  assert.match(mobileBack, /className=\{`float-btn/)
  assert.match(mobileBack, /md:hidden/)
  assert.match(taskDetail, /aria-label="返回上一页"[\s\S]*?className="max-md:hidden/)
  assert.match(taskDetail, /<Icon d=\{ICON\.back\} size=\{18\} \/>\s*返回/)
})

test("手机任务卡打开完整页时由主路由关闭抽屉，避免触发两次历史后退", () => {
  assert.match(taskCard, /const openFullPage = \{ label: "打开完整页", run: \(\) => onOpen\(t\), preserveSubpage: true \}/)
  assert.match(taskCard, /onClick=\{\(\) => \{ if \(!a\.preserveSubpage\) setOpen\(false\); a\.run\(\); \}\}/)
  assert.equal((taskCard.match(/\bopenFullPage\b/g) ?? []).length, 7)
})
