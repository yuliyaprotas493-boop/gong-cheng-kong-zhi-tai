import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

// 加速前端12-B 守卫：任务真源 tasks-live.json（console-tasks/v1）接通。
// 首屏并行不延后、schema/state 四分校验、过期 300 秒明标、逐条归一、
// history 接通走 kind=tasks 真件数、未接通维持 sessions 口径。
const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
const [api, worklens, honors, labels, groups, buckets, card, tasks] = await Promise.all([
  read("../src/api.ts"), read("../src/ui/WorkLens.tsx"), read("../src/pages/HonorsPanels.tsx"),
  read("../src/app/chunk02-decided-row.tsx"), read("../src/app/chunk12-decision-page.tsx"),
  read("../src/app/chunk22-mobile-decision.tsx"), read("../src/app/chunk23-mobile-task-card.tsx"),
  read("../src/app/chunk24-mobile-tasks.tsx"),
])

test("fetch tasks-live 与 snapshot 并行，不进第二波延后闸门", () => {
  // 条件6：任务 fetch 单独短超时 1.5 秒，snapshot 仍走 fetchJson 默认 4 秒
  assert.match(api, /const TASKS_LIVE_TIMEOUT_MS = 1500;/)
  assert.match(api, /fetchJson\("\.\/tasks-live\.json", TASKS_LIVE_TIMEOUT_MS\)/)
  assert.match(api, /const fetchJson = async \(url: string, timeoutMs = 4000\)/)
  assert.match(api, /fetchJson\("\.\/console-snapshot\.json"\)/)
  const defer = api.slice(api.indexOf("const DEFER_FIRST_FETCH"), api.indexOf("let firstScreenGate"))
  assert.doesNotMatch(defer, /tasks-live/)
  // getLiveState 先启动任务真源再读 snapshot，两路并行
  const start = api.indexOf("getLiveState: async () => {")
  const block = api.slice(start, api.indexOf('fetchJson("./console-snapshot.json")', start))
  assert.match(block, /const tasksLivePromise = fetchTasksLive\(\);/)
  // 任务读不到自带 catch 回原因，不拖垮 snapshot 分支
  assert.match(api, /catch \(e\) \{\s*\n\s*return tasksLiveFail\(e instanceof Error \? e\.message : "读取失败"\);/)
})

test("schema 与 state 四分校验，unregistered/error 明标不填任务", () => {
  assert.match(api, /d\.schema !== "console-tasks\/v1"/)
  assert.match(api, /\["unregistered", "empty", "ok", "error"\]\.includes\(d\.state\)/)
  assert.match(api, /if \(d\.state === "unregistered"\)\s*\n\s*return tasksLiveFail\(`任务真源还没登记/)
  assert.match(api, /if \(d\.state === "error"\)\s*\n\s*return tasksLiveFail\(`任务真源供给报错/)
  // empty 带条目、total 与条数对不上都算形状不对，不冒充真空/真数
  assert.match(api, /d\.state === "empty" && d\.tasks\.length > 0/)
  // 条件3：total 须整数且=条数（null/缺失/小数都形状不对），ok>0、empty=0
  assert.match(api, /!Number\.isInteger\(d\.total\) \|\| d\.total !== d\.tasks\.length/)
  assert.match(api, /d\.state === "ok" && d\.total === 0/)
  assert.match(api, /d\.state === "empty" && d\.total !== 0/)
  assert.match(api, /!Array\.isArray\(d\.tasks\)/)
})

test("generatedAt 过期阈值 300 秒，读不到/过期保留明标", () => {
  assert.match(api, /const TASKS_LIVE_STALE_SEC = 300;/)
  assert.match(api, /const genMs = Date\.parse\(typeof d\.generatedAt === "string" \? d\.generatedAt : ""\);/)
  assert.match(api, /if \(!Number\.isFinite\(genMs\)\)/)
  assert.match(api, /if \(ageSec > TASKS_LIVE_STALE_SEC\)/)
  // 条件3：generatedAt 在未来（ageSec<-5）明标时间对不上
  assert.match(api, /if \(ageSec < -5\)/)
  assert.match(api, /任务真源时间对不上/)
  assert.match(api, /任务真源读不到：\$\{tasksLive\.reason\}/)
})

test("逐条 id/title/status 校验，字符串与数组字段归一", () => {
  assert.match(api, /typeof t\.id !== "string" \|\| !t\.id/)
  assert.match(api, /typeof t\.title !== "string"/)
  assert.match(api, /typeof t\.status !== "string" \|\| !t\.status/)
  assert.match(api, /const normalizeTasksLiveItem = \(t: Any\): Any => \{/)
  for (const f of ["dependsOn", "filesModified", "writePaths", "testCommands"])
    assert.match(api, new RegExp(`${f}: arr\\(t\\.${f}\\)`), `${f} 数组归一`)
  for (const f of ["owner", "reviewer", "ledgerStatus", "statusNote", "nextAction",
    "acceptance", "line", "createdAt", "lastActivityAt", "completedAt", "evidence",
    "branch", "worktree", "previewUrl", "diffText", "diffSummary", "spec", "body",
    "subject", "dispatchTo"])
    assert.match(api, new RegExp(`${f}: str\\(t\\.${f}\\)`), `${f} 字符串归一`)
  assert.match(api, /tasks: d\.tasks\.map\(normalizeTasksLiveItem\)/)
})

test("history 接通 kind=tasks 真件数，未接通维持 sessions", () => {
  assert.match(api, /kind: "tasks",/)
  assert.match(api, /total: tasksLive\.tasks\.length,/)
  assert.match(api, /done: tasksLive\.tasks\.filter\(\(t: Any\) => t\.status === "DONE"\)\.length,/)
  assert.match(api, /running: tasksLive\.tasks\.filter\(\(t: Any\) => t\.status === "RUNNING"\)\.length,/)
  // 条件7：等待数并入待拍板+停滞/待输入，与任务页一致；文案不再只说在等别人
  assert.match(api, /\["BLOCKED", "待拍板", "停滞\/待输入"\]\.includes\(t\.status\)/)
  assert.match(honors, /件在等（等前面的事、等拍板或等补充）/)
  assert.doesNotMatch(honors, /件在等别人/)
  assert.match(api, /latestEvent: latestTask \? `最近动静：\$\{latestTask\.title\}（\$\{latestTask\.status\}）` : "",/)
  assert.match(api, /kind: "sessions",/)
  // 渲染侧非 sessions 走 done/total，字段须齐（只读核对，不改版式文件）
  assert.match(worklens, /point\.kind==='sessions'\?/)
  assert.match(worklens, /\$\{point\.done\}\/\$\{point\.total\}/)
  assert.match(honors, /isSessions\(h\)/)
  assert.match(honors, /做完 \$\{h\.done\} 件（共 \$\{h\.total\}）/)
})

test("条件1：BLOCKED 单列卡住了桶，waiting 只剩待派显还没开始", () => {
  // taskGroup/bucketOf/groups/stages 四处同口径
  assert.match(groups, /if \(t\.status === "BLOCKED"\) return "blocked";/)
  assert.match(buckets, /type TaskBucket = "gate" \| "doing" \| "verify" \| "blocked" \| "waiting" \| "done";/)
  assert.match(tasks, /if \(g === "blocked"\) return "blocked";/)
  assert.match(tasks, /\{ id: "blocked", label: "卡住了 · 等前面的事", cap: 15 \}/)
  assert.match(card, /\{ id: "blocked", label: "卡住了" \}/)
  assert.match(tasks, /\{ id: "waiting", label: "还没开始", cap: 15 \}/)
  // 卡面状态词与桶名一致；桌面任务页按状态分片（待派/等前面的事分开计数）
  assert.match(labels, /BLOCKED: "等前面的事",/)
  assert.match(labels, /READY: "准备好待派",/)
})
