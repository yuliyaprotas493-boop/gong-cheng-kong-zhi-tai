import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source = await readFile(new URL("../src/App.tsx", import.meta.url), "utf8")
const appStart = source.indexOf("export function App() {")
assert.ok(appStart >= 0, "App should own the page-view navigation")
const app = source.slice(appStart)

test("主视图导航写入浏览器历史，系统返回恢复前一页", () => {
  assert.match(app, /const routeState: Record<string, unknown> = \{ \.\.\.stateObject, \[ROUTE_OWNER_STATE_KEY\]: routeOwner, \[ROUTE_VIEW_STATE_KEY\]: id \}/)
  assert.match(app, /window\.history\.pushState\(routeState, ""\)/)
  assert.match(app, /window\.addEventListener\("popstate", onPop\)/)
  assert.match(app, /routeViewsRef\.current\.get\(id\)/)
  assert.match(app, /viewRef\.current = restored;\s*setView\(restored\)/)
  assert.match(app, /setMobileOpen\(true\)/)
})

test("应用内返回复用上一条历史记录，根页面不额外插入退出陷阱", () => {
  assert.match(app, /if \(previousView && routeViewKey\(previousView\) === routeViewKey\(v\)\)\s*\{\s*window\.history\.back\(\)/)
  assert.match(app, /window\.history\.replaceState\(\{ \.\.\.current, \[ROUTE_OWNER_STATE_KEY\]: routeOwner, \[ROUTE_VIEW_STATE_KEY\]: 0 \}, ""\)/)
  assert.doesNotMatch(app, /window\.history\.pushState\(\{ \.\.\.current, \[ROUTE_OWNER_STATE_KEY\]: routeOwner, \[ROUTE_VIEW_STATE_KEY\]: 0 \}, ""\)/)
})

test("从嵌套详情弹层跳转时逐层返回，尊重取消确认后再写入目标路由", () => {
  assert.match(app, /const activeHomeSubpages = document\.querySelectorAll\("\[data-home-subpage\]"\)\.length/)
  assert.match(app, /remainingHomeSubpages: activeHomeSubpages/)
  assert.match(app, /if \(stateObject\.consoleDetail !== undefined\) \{\s*delete routeState\.consoleDetail;\s*if \(activeHomeSubpages > 0\) \{/)
  assert.match(app, /if \(activeHomeSubpages >= pendingRoute\.remainingHomeSubpages\) \{\s*pendingRouteRef\.current = null;\s*return;/)
  assert.match(app, /pendingRoute\.remainingHomeSubpages = activeHomeSubpages;\s*if \(activeHomeSubpages > 0\) \{\s*window\.history\.back\(\)/)
  assert.match(app, /window\.history\.pushState\(pendingRoute\.routeState, ""\);\s*viewRef\.current = pendingRoute\.view;\s*setView\(pendingRoute\.view\)/)
  assert.doesNotMatch(app, /window\.history\.go\(/)
})

test("刷新或前进遇到未挂载的详情标记时清理，避免吞掉后续导航", () => {
  assert.match(app, /const staleDetailMarker = current\.consoleDetail !== undefined;\s*if \(staleDetailMarker\) delete current\.consoleDetail;/)
  assert.match(app, /if \(state\.consoleDetail !== undefined && document\.querySelectorAll\("\[data-home-subpage\]"\)\.length === 0\) \{\s*const cleanState = \{ \.\.\.state \};\s*delete cleanState\.consoleDetail;\s*window\.history\.replaceState\(cleanState, ""\);/)
  assert.match(app, /if \(stateObject\.consoleDetail !== undefined\) \{\s*delete routeState\.consoleDetail;\s*if \(activeHomeSubpages > 0\)/)
})

test("个人、总指挥和群聊页面都经统一路由入口记录历史", () => {
  assert.match(app, /const openBot = \(name: string\) => \{\s*openView\(\{ kind: "bot", name \}\);/)
  assert.match(app, /const openChiefInbox = \(\) => \{[\s\S]*?openView\(\{ kind: "bot", name: chief\.name \}\)/)
  assert.match(app, /const openRoom = \(room: RoomRef\) => \{[\s\S]*?openView\(\{ kind: "room", room \}\)/)
})
