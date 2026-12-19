import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import {heartbeatAgeLabel, heartbeatReasonLabel, heartbeatSummaryView, HEARTBEAT_MAX_AGE_MS}
  from "../src/heartbeatSummary.ts"

// 加速学习28 守卫：心跳投影 snapshot-loop-public.json 前端读取方。
// 纯函数真跑（正常/degraded/stale/缺字段/坏形状/年龄）+ 接线
// 源码守卫（第二波延后、schema 校验、抛错三态、总览挂载、
// 触控 44px、无 dangerouslySetInnerHTML）。
const NOW = Date.parse("2026-12-20T02:30:00Z")
const okDoc = (over = {}) => ({
  schema: "snapshot-loop-public/v1",
  generatedAt: "2026-12-20T02:29:30Z",
  state: "ok", reasons: [],
  stale: false, consecutiveFailures: 0,
  degradedCounts: {total: 0, byType: {}},
  ...over,
})
const lines = (v) => v.lines.join("\n")

test("正常：ok 显 state/年龄/stale/连续失败/degradedCounts/reasons", () => {
  const v = heartbeatSummaryView(okDoc({
    degradedCounts: {total: 3, byType: {"snapshot_loop:ValueError": 3}},
  }), NOW)
  assert.equal(v.tone, "ok")
  assert.match(lines(v), /state：ok/)
  assert.match(lines(v), /约 30 秒前/)
  assert.match(lines(v), /stale：否/)
  assert.match(lines(v), /consecutiveFailures：0/)
  assert.match(lines(v), /degradedCounts\.total：3/)
  assert.match(lines(v), /snapshot_loop:ValueError=3/)
  assert.match(lines(v), /reasons：无/)
})

test("degraded：降级明标 unknown，reasons 照显，不报正常", () => {
  const v = heartbeatSummaryView(okDoc({
    state: "degraded", reasons: ["心跳源缺失, 投影未知不编数"],
    stale: null, consecutiveFailures: null,
    degradedCounts: {total: null, byType: {}},
  }), NOW)
  assert.equal(v.tone, "unknown")
  assert.match(v.title, /降级/)
  assert.match(lines(v), /reasons：心跳源缺失/)
  assert.match(lines(v), /consecutiveFailures：未知（字段缺失，不按 0 算）/)
  assert.match(lines(v), /degradedCounts：未知（字段缺失，不按 0 算）/)
  assert.doesNotMatch(lines(v), /total：0/)
})

test("stale/连续失败：alert 明标，数值照显", () => {
  const v = heartbeatSummaryView(okDoc({stale: true, consecutiveFailures: 2}), NOW)
  assert.equal(v.tone, "alert")
  assert.match(v.title, /stale/)
  assert.match(v.title, /连续失败 2 次/)
  assert.match(lines(v), /stale：是/)
  const v2 = heartbeatSummaryView(okDoc({consecutiveFailures: 1}), NOW)
  assert.equal(v2.tone, "alert")
})

test("缺字段：degradedCounts/stale/连续失败缺失明标未知不按 0/正常", () => {
  const d = okDoc(); delete d.degradedCounts; delete d.stale
  delete d.consecutiveFailures
  const v = heartbeatSummaryView(d, NOW)
  assert.equal(v.tone, "unknown")
  assert.match(v.title, /部分未知/)
  assert.match(lines(v), /degradedCounts：未知/)
  assert.match(lines(v), /stale：未知/)
  assert.doesNotMatch(lines(v), /consecutiveFailures：0/)
  // byType 缺失而 total 在场：total 照显、分类未知
  const v2 = heartbeatSummaryView(okDoc({degradedCounts: {total: 5}}), NOW)
  assert.equal(v2.tone, "unknown")
  assert.match(lines(v2), /total：5；byType 分类未知/)
})

test("坏形状：schema/state/reasons/类型/对账矛盾整卡 unknown 无假数", () => {
  const bads = [
    null, [], "x",
    okDoc({schema: "snapshot-loop/v1"}),
    okDoc({state: "green"}),
    okDoc({reasons: "无"}),
    okDoc({reasons: [1]}),
    okDoc({state: "ok", reasons: ["有因却报 ok"]}),
    okDoc({state: "degraded", reasons: []}),
    okDoc({generatedAt: "不是时间"}),
    okDoc({generatedAt: undefined}),
    okDoc({consecutiveFailures: "0"}),
    okDoc({consecutiveFailures: -1}),
    okDoc({consecutiveFailures: 1.5}),
    okDoc({stale: "false"}),
    okDoc({degradedCounts: []}),
    okDoc({degradedCounts: {total: -1, byType: {}}}),
    okDoc({degradedCounts: {total: 1, byType: {"a:b": -1}}}),
    okDoc({degradedCounts: {total: 1, byType: {"a:b": 2}}}),
    okDoc({degradedCounts: {total: 3, byType: {"a:b": 1}}}),
    okDoc({degradedCounts: {total: 1, byType: {"/home/x:y": 1}}}),
  ]
  for (const d of bads) {
    const v = heartbeatSummaryView(d, NOW)
    assert.equal(v.tone, "unknown", JSON.stringify(d))
    assert.equal(v.lines.length, 0, JSON.stringify(d))
    assert.match(v.title, /读不到|未知/)
  }
  // degraded 且 byType 合计<total（含未回显键）合法，只认 total
  const v = heartbeatSummaryView(okDoc({
    state: "degraded", reasons: ["degradedCounts byType 和与 total 不一致"],
    degradedCounts: {total: 3, byType: {"a:b": 1}},
  }), NOW)
  assert.equal(v.tone, "unknown")
  assert.match(lines(v), /只认 total/)
})

test("加速学习29：byType 键对齐生产者严正则，裸token/XSS/路径键整卡unknown不回显", () => {
  const badKeys = [
    "Ab3dEf6hIjKlMnOpQrSt", // 裸 token 形（无冒号段）
    "<img src=x onerror=alert(1)>",
    "snapshot_loop:ValueError:logfail:extra:more", // 4 冒号段超生产者上限
    "9site:ValueError", // 数字起头
    "site:1234567", // 行号段超 6 位
    "a".repeat(33) + ":ValueError", // 段超 32
    "site:", ":ValueError", "site:Value Error",
  ]
  for (const k of badKeys) {
    const v = heartbeatSummaryView(okDoc({
      degradedCounts: {total: 1, byType: {[k]: 1}},
    }), NOW)
    assert.equal(v.tone, "unknown", k)
    assert.equal(v.lines.length, 0, k)
    assert.doesNotMatch(v.detail + v.title, /onerror|Ab3dEf6h/)
  }
  // 生产者合规键照显（含行号段与 logfail 段）
  const ok = heartbeatSummaryView(okDoc({
    degradedCounts: {total: 2, byType: {"snapshot_loop:123:ValueError": 1, "publish_web:OSError:logfail": 1}},
  }), NOW)
  assert.equal(ok.tone, "ok")
  assert.match(lines(ok), /snapshot_loop:123:ValueError=1/)
})

test("加速学习29：reasons 疑似未脱敏串遮蔽不回显，正常原因照显", () => {
  const dirty = [
    "读取 /home/someone/secret.txt 失败",
    "C:\\Users\\someone\\key.txt 读取失败",
    "\\\\server\\share\\key 读取失败",
    "~/workspace/key 读取失败",
    "../outside/key 读取失败",
    "Authorization: Bearer example-token-1234567890",
    "token=abcdefgh12345678 已失效",
    "上游 https://user:pass1234@example.com/x 失败",
    "含控制符\u0001原因",
  ]
  for (const r of dirty) {
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
    const v = heartbeatSummaryView(okDoc({
      state: "degraded", reasons: [r, "心跳源缺失, 投影未知不编数"],
    }), NOW)
    assert.equal(v.tone, "unknown")
    assert.match(lines(v), /含疑似未脱敏内容，前端不回显/)
    assert.match(lines(v), /reasons：心跳源缺失/)
    assert.doesNotMatch(lines(v), /someone|abcdefgh|pass1234/)
  }
  // 正常原因（含斜杠 schema 名、冒号中文）不误伤
  assert.equal(heartbeatReasonLabel("snapshot-loop-public/v1 投影过期: stale"),
    "snapshot-loop-public/v1 投影过期: stale")
})

test("过期/未来：>300 秒或明显未来 unknown，旧数不显为现状", () => {
  assert.equal(HEARTBEAT_MAX_AGE_MS, 300 * 1000)
  const old = heartbeatSummaryView(okDoc({
    generatedAt: "2026-12-20T02:24:59Z", consecutiveFailures: 7,
  }), NOW)
  assert.equal(old.tone, "unknown")
  assert.match(old.detail, /已过期/)
  assert.equal(old.lines.length, 0)
  const fut = heartbeatSummaryView(okDoc({
    generatedAt: "2026-12-20T02:32:00Z",
  }), NOW)
  assert.equal(fut.tone, "unknown")
  assert.match(fut.detail, /时钟超前/)
  // 恰 300 秒未过期
  assert.equal(heartbeatSummaryView(okDoc({
    generatedAt: "2026-12-20T02:25:00Z",
  }), NOW).tone, "ok")
})

test("年龄计算：秒/分钟/小时/未来/非有限", () => {
  assert.equal(heartbeatAgeLabel(0), "约 0 秒前")
  assert.equal(heartbeatAgeLabel(30_000), "约 30 秒前")
  assert.equal(heartbeatAgeLabel(90_000), "约 2 分钟前")
  assert.equal(heartbeatAgeLabel(3600_000), "约 1 小时前")
  assert.equal(heartbeatAgeLabel(5400_000), "约 1.5 小时前")
  assert.match(heartbeatAgeLabel(-30_000), /时钟超前/)
  assert.equal(heartbeatAgeLabel(Number.NaN), "年龄未知")
})

test("接线：第二波延后、schema 校验、失败抛错、总览挂载、44px、无 XSS 注入面", async () => {
  const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
  const [api, banner, app, pkg] = await Promise.all([
    read("../src/api.ts"), read("../src/heartbeatBanner.tsx"),
    read("../src/App.tsx"), read("../package.json"),
  ])
  const defer = api.slice(api.indexOf("const DEFER_FIRST_FETCH"),
                          api.indexOf("let firstScreenGate"))
  assert.match(defer, /snapshot-loop-public\.json/)
  assert.match(api, /fetchJson\("\.\/snapshot-loop-public\.json"\)/)
  assert.match(api, /d\.schema !== "snapshot-loop-public\/v1"/)
  const seg = api.slice(api.indexOf("getHeartbeatSummary"),
                        api.indexOf("getRoutes"))
  assert.match(seg, /throw new Error/)
  assert.doesNotMatch(seg, /wired: false/)
  assert.match(app, /import \{ HeartbeatSummaryBanner \} from "\.\/heartbeatBanner";/)
  assert.match(app, /<SupervisorLivenessBanner \/>\s*\n\s*<HeartbeatSummaryBanner \/>/)
  assert.match(banner, /aria-label="心跳投影"/)
  assert.match(banner, /心跳投影读取中（状态未知）/)
  assert.match(banner, /心跳投影读取失败（状态未知）/)
  assert.match(banner, /min-h-\[44px\]/)
  assert.match(banner, /overflow-wrap:anywhere/)
  assert.doesNotMatch(banner, /dangerouslySetInnerHTML/)
  assert.match(pkg, /"test:heartbeat-summary-ui"/)
})
