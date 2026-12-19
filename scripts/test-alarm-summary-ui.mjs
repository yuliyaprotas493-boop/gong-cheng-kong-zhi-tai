import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

// 加速学习14 守卫：告警汇总 alarm-summary-live.json 前端接读。
// 第二波延后、schema 校验、读不到不回 count=0、三态明标、
// 过期 36 小时不报无告警、总览横幅挂载、旧文案显示层换口径。
const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
const [api, banner, app] = await Promise.all([
  read("../src/api.ts"), read("../src/alarmSummary.tsx"), read("../src/App.tsx"),
])

test("fetch alarm-summary 第二波延后，schema 校验，读不到不冒充无告警", () => {
  const defer = api.slice(api.indexOf("const DEFER_FIRST_FETCH"), api.indexOf("let firstScreenGate"))
  assert.match(defer, /alarm-summary-live\.json/)
  assert.match(api, /fetchJson\("\.\/alarm-summary-live\.json"\)/)
  assert.match(api, /d\.schema !== "alarm-summary-live\/v1"/)
  assert.match(api, /getAlarmSummary: async \(\) => \{/)
  assert.match(api, /wired: false, state: "unavailable", count: null/)
  assert.doesNotMatch(api.slice(api.indexOf("getAlarmSummary"), api.indexOf("getRoutes")), /count: 0/)
})

test("三态：形状不对/过期/count 对不上都 unknown 不报无告警", () => {
  assert.match(banner, /d\.schema !== "alarm-summary-live\/v1" \|\| d\.state !== "ok"/)
  assert.match(banner, /ALARM_MAX_AGE_MS = 36 \* 60 \* 60 \* 1000/)
  assert.match(banner, /ageMs > ALARM_MAX_AGE_MS \|\| ageMs < -60 \* 1000/)
  assert.match(banner, /d\.count !== d\.entries\.length/)
  assert.match(banner, /count=0 却带 latest/)
  assert.match(banner, /不能当没有告警/)
  assert.match(banner, /暂无未投递汇总卡/)
  assert.match(banner, /不等于所有告警已解决/)
})

test("有告警显未处置/逾期/直达数，详情纯文本，旧文案换现行口径", () => {
  assert.match(banner, /未处置 \$\{latest\.undisposed_count\} 条/)
  assert.match(banner, /逾期 \$\{latest\.overdue_count\} 条/)
  assert.match(banner, /有直达你的/)
  assert.match(banner, /whitespace-pre-wrap/)
  assert.doesNotMatch(banner, /dangerouslySetInnerHTML/)
  assert.match(banner, /OLD_SUPPLY_SENTENCE/)
  assert.match(banner, /前端已接读此文件（本地）/)
  assert.match(banner, /空间未部署前你入口还看不到这张卡/)
  assert.match(banner, /aria-label="告警汇总"/)
  assert.match(banner, /min-h-\[44px\]/)
})

test("总览挂载横幅，紧跟目标自动执行横幅", () => {
  assert.match(app, /import \{ AlarmSummaryBanner \} from "\.\/alarmSummary";/)
  assert.match(app, /<GoalAutorunBanner \/>\s*\n\s*<AlarmSummaryBanner \/>/)
})

test("计数整数/范围/末条一致/0条ok（刑部条件1返工）", () => {
  assert.match(banner, /Number\.isInteger\(latest\.undisposed_count\)/)
  assert.match(banner, /Number\.isInteger\(latest\.overdue_count\)/)
  assert.match(banner, /latest\.overdue_count > latest\.undisposed_count/)
  assert.match(banner, /d\.entries\[d\.entries\.length - 1\]/)
  assert.match(banner, /tail\.undisposed_count !== latest\.undisposed_count/)
  assert.match(banner, /latest 与 entries 末条对不上/)
  assert.match(banner, /暂无未处置告警/)
  assert.match(banner, /未处置 0 条却标直达用户/)
})
