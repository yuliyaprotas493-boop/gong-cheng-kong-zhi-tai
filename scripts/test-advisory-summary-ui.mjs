import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

// DeepSeek编码5 守卫：advisory 附加核对 advisory-live.json 前端接读。
// 第二波延后、schema 校验、读不到抛错走三态不冒充核过、过期
// 300 秒明标、五段形状严校验、consistent 三值分开、不一致
// warning 非批准、总览横幅挂载、触控 44px。
const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
const [api, banner, app, pkg] = await Promise.all([
  read("../src/api.ts"), read("../src/advisorySummary.tsx"),
  read("../src/App.tsx"), read("../package.json"),
])

test("fetch advisory 第二波延后，schema 校验，失败抛错不回空冒充", () => {
  const defer = api.slice(api.indexOf("const DEFER_FIRST_FETCH"), api.indexOf("let firstScreenGate"))
  assert.match(defer, /advisory-live\.json/)
  assert.match(api, /fetchJson\("\.\/advisory-live\.json"\)/)
  assert.match(api, /d\.schema !== "advisory-live\/v1"/)
  assert.match(api, /getAdvisorySummary: async \(\) => \{/)
  const seg = api.slice(api.indexOf("getAdvisorySummary"), api.indexOf("getRoutes"))
  assert.match(seg, /throw new Error/)
  assert.doesNotMatch(seg, /wired: false/)
})

test("三态：形状不对/过期/state矛盾都 unknown 不报核过", () => {
  assert.match(banner, /d\.schema !== "advisory-live\/v1"/)
  assert.match(banner, /\["ok", "degraded"\]\.includes\(d\.state\)/)
  assert.match(banner, /ADVISORY_MAX_AGE_MS = 300 \* 1000/)
  assert.match(banner, /ageMs > ADVISORY_MAX_AGE_MS \|\| ageMs < -60 \* 1000/)
  assert.match(banner, /不能当核对通过/)
  assert.match(banner, /state 与各段 degraded 对不上/)
  assert.match(banner, /附加核对读取中（非批准）/)
  assert.match(banner, /附加核对读取失败（非批准）/)
})

test("五段严校验与 consistent 三值分开", () => {
  for (const name of ["deepseek_reserve", "isolated_queue_plan",
                      "deepseek_freshness", "deepseek_dedup",
                      "isolated_health_summary"])
    assert.match(banner, new RegExp(name))
  assert.match(banner, /s\.consistent !== null && typeof s\.consistent !== "boolean"/)
  assert.match(banner, /s\.ok && s\.degraded/)
  // 刑部条件1返工：ok=false 却 consistent 非 null（含假绿形
  // ok=false/degraded=false/consistent=true）形状坏 unknown；
  // consistent=null 且 ok=false 不适用详情带 warning 原文。
  assert.match(banner, /!s\.ok && s\.consistent !== null/)
  assert.match(banner, /不适用\$\{s\.warning \? `（\$\{s\.warning\}）` : ""\}/)
  assert.match(banner, /未核成不等于不一致、也不等于核过/)
  assert.match(banner, /未与既有判定直比（不作核过证据）/)
  assert.match(banner, /与既有判定不一致（warning，以既有判定为准）/)
  assert.match(banner, /核对一致不等于批准、不改任何判定/)
  assert.doesNotMatch(banner, /dangerouslySetInnerHTML/)
})

test("总览挂载横幅，紧跟告警横幅，触控 44px，overflow 兜底", () => {
  assert.match(app, /import \{ AdvisorySummaryBanner \} from "\.\/advisorySummary";/)
  assert.match(app, /<AlarmSummaryBanner \/>\s*\n\s*<AdvisorySummaryBanner \/>/)
  assert.match(banner, /aria-label="advisory 附加核对"/)
  assert.match(banner, /min-h-\[44px\]/)
  assert.match(banner, /overflow-wrap:anywhere/)
  assert.match(pkg, /"test:advisory-summary-ui"/)
})
