import assert from "node:assert/strict"
import { mkdtemp } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import test from "node:test"
import { build } from "esbuild"

// 刑部审加速前端12条件7：fetchTasksLive 真行为测试（不只正则守卫）。
// esbuild 打包 src/api.ts，mock 全局 fetch 按 URL 分发 snapshot /
// tasks-live，逐情形验 getLiveState 的任务填充、明标与 history 口径：
// 原六情形（ok/empty/unregistered/过期/404/坏条目）+ 新增三情形
// （generatedAt 未来 / total=null / ok 空条）+ 挂起短超时（条件6）
// + history 等待数并入待拍板/停滞（条件7）。

const outDir = await mkdtemp(join(tmpdir(), "tasks-live-behavior-"))
const outfile = join(outDir, "api.mjs")
await build({
  entryPoints: [new URL("../src/api.ts", import.meta.url).pathname],
  bundle: true, format: "esm", platform: "node", outfile,
  logLevel: "silent",
})
const { api } = await import(outfile)

const iso = (offsetSec = 0) => new Date(Date.now() + offsetSec * 1000).toISOString()
const task = (id, status, extra = {}) => ({
  id, title: `任务${id}`, status, owner: "", reviewer: "",
  lastActivityAt: iso(-60), dependsOn: [], filesModified: [], ...extra,
})
const snapshot = () => ({
  schema: "console-snapshot/v2", generatedAt: iso(),
  working: { activeWorking: 2 },
  firstScreen: {
    sessionsLive: {
      generatedAt: iso(),
      counts: { sessions: 59, running: 2, waiting: 3, unverified: 0, truncated: 0 },
      sessions: [],
    },
  },
})
const tasksDoc = (over = {}) => ({
  schema: "console-tasks/v1", state: "ok", generatedAt: iso(),
  total: 3,
  tasks: [task("a", "DONE"), task("b", "RUNNING"), task("c", "BLOCKED")],
  ...over,
})
const jsonRes = (body, ok = true, status = 200) => ({
  ok, status, json: async () => body,
})

// tasksHandler: (url, opts) => Response-like | Promise；缺省回 ok 文档。
async function run(tasksHandler) {
  const prevFetch = globalThis.fetch
  globalThis.fetch = async (url, opts) => {
    if (String(url).includes("console-snapshot")) return jsonRes(snapshot())
    if (String(url).includes("tasks-live")) return tasksHandler(url, opts)
    return jsonRes({}, false, 404)
  }
  try {
    return await api.getLiveState()
  } finally {
    globalThis.fetch = prevFetch
  }
}
const note = (r) => r.snapshot.dataStatus?.tasksNote ?? ""

test("ok：填真任务、去明标、history kind=tasks 真件数", async () => {
  const r = await run(() => jsonRes(tasksDoc({
    tasks: [
      task("a", "DONE"),
      task("b", "RUNNING", { dependsOn: "不是数组", filesModified: [1, "x.ts"] }),
      task("c", "BLOCKED"),
    ],
  })))
  assert.equal(r.snapshot.tasks.length, 3)
  assert.equal(note(r), "")
  assert.deepEqual(r.snapshot.tasks[1].dependsOn, [])
  assert.deepEqual(r.snapshot.tasks[1].filesModified, ["1", "x.ts"])
  const h = r.history[0]
  assert.equal(h.kind, "tasks")
  assert.deepEqual([h.total, h.done, h.running, h.blocked], [3, 1, 1, 1])
})

test("empty：真空共 0 件、去明标、history total=0", async () => {
  const r = await run(() => jsonRes(tasksDoc({ state: "empty", total: 0, tasks: [] })))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.equal(note(r), "")
  assert.equal(r.history[0].kind, "tasks")
  assert.equal(r.history[0].total, 0)
})

test("unregistered：不填任务、明标拼原因、history 维持 sessions", async () => {
  const r = await run(() => jsonRes(tasksDoc({
    state: "unregistered", total: null, tasks: [], reason: "账本没登记",
  })))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /任务真源还没登记：账本没登记/)
  assert.equal(r.history[0].kind, "sessions")
  assert.equal(r.history[0].sessions, 59)
})

test("过期 400 秒：不填任务、明标过期、history sessions", async () => {
  const r = await run(() => jsonRes(tasksDoc({ generatedAt: iso(-400) })))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /已过期 400 秒/)
  assert.equal(r.history[0].kind, "sessions")
})

test("404：不填任务、明标 HTTP 404、history sessions", async () => {
  const r = await run(() => jsonRes({}, false, 404))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /HTTP 404/)
  assert.equal(r.history[0].kind, "sessions")
})

test("坏条目缺 title：整批不填、明标第几件", async () => {
  const bad = task("a", "DONE"); delete bad.title
  const r = await run(() => jsonRes(tasksDoc({ total: 1, tasks: [bad] })))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /第 1 件任务缺 id\/title\/status/)
  assert.equal(r.history[0].kind, "sessions")
})

test("新增：generatedAt 在未来转明标「时间对不上」", async () => {
  const r = await run(() => jsonRes(tasksDoc({ generatedAt: iso(3600) })))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /时间对不上/)
  assert.equal(r.history[0].kind, "sessions")
})

test("新增：total=null 形状不对转明标", async () => {
  const r = await run(() => jsonRes(tasksDoc({ total: null })))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /形状不对（total=null/)
  assert.equal(r.history[0].kind, "sessions")
})

test("新增：state=ok 却 0 条形状不对转明标", async () => {
  const r = await run(() => jsonRes(tasksDoc({ total: 0, tasks: [] })))
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /state=ok 却 0 条/)
  assert.equal(r.history[0].kind, "sessions")
})

test("新增：tasks-live 挂起 1.5 秒短超时转明标，不等满 4 秒", async () => {
  const started = Date.now()
  const r = await run((_url, opts) => new Promise((_resolve, reject) => {
    // 真 fetch 挂起时靠 AbortSignal 拒绝；mock 同口径。
    opts.signal.addEventListener("abort", () =>
      reject(new DOMException("aborted", "AbortError")))
  }))
  const elapsed = Date.now() - started
  assert.equal(r.snapshot.tasks.length, 0)
  assert.match(note(r), /读取超时（1\.5 秒没回应）/)
  assert.ok(elapsed >= 1400, `应等到短超时才回，实际 ${elapsed}ms`)
  assert.ok(elapsed < 3000, `首屏不应等满 snapshot 的 4 秒，实际 ${elapsed}ms`)
  assert.equal(r.history[0].kind, "sessions")
})

test("history 等待数并入待拍板+停滞/待输入，与任务页一致", async () => {
  const tasks = [
    task("a", "BLOCKED"), task("b", "待拍板"), task("c", "停滞/待输入"),
    task("d", "READY"), task("e", "DONE"),
  ]
  const r = await run(() => jsonRes(tasksDoc({ total: tasks.length, tasks })))
  assert.equal(r.snapshot.tasks.length, 5)
  assert.equal(note(r), "")
  assert.equal(r.history[0].blocked, 3)
})
