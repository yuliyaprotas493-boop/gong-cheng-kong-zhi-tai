import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

// 加速学习24 守卫：技能登记读数读侧 degraded 标志前端明标。
// api 读不到/旧供给缺字段/畸形值归一 null 不假绿；登记区
// true 显示降级警告行（计数上方）、缺失/null 显示降级状态
// 未知、false 不显示警告；原格局只增一行。
// 返工（刑部条件1）：归一处跨字段校验，degraded 与
// reasons/counts 矛盾或 counts 缺失/畸形一律归一 null
// （未知警告，口径选归一 null 不升 true）；行为矩阵真跑
// 提取出的 normalizeSkillRegistryDegraded，不只静态匹配。
const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
const [api, panels] = await Promise.all([
  read("../src/api.ts"), read("../src/pages/ProfilePanels.tsx"),
])
const apiSeg = api.slice(api.indexOf("getSkillRegistry"),
                         api.indexOf("getAlarmSummary"))
const panelSeg = panels.slice(panels.indexOf("function SkillRegistrySectionInner"),
                              panels.indexOf("function SkillsPanelInner"))
const fnSeg = api.slice(api.indexOf("export const normalizeSkillRegistryDegraded"),
                        api.indexOf("export type ApiClient"))
  .replace("export const", "const").replace(/: Any/g, "")
  .replace(/: string/g, "")
const normalize = new Function(
  `${fnSeg}; return normalizeSkillRegistryDegraded;`)()
const ZERO = {legacy: 0, noncanonical: 0, homeResidual: 0,
              unbound: 0, invalid: 0, orphan: 0}

test("api：归一处跨字段校验，读不到回 degraded=null", () => {
  assert.match(apiSeg, /\.\.\.normalizeSkillRegistryDegraded\(d\)/)
  assert.match(api, /矛盾归一 null/)
  assert.match(apiSeg, /wired: false, state: "unavailable"/)
  assert.match(apiSeg, /degraded: null, degradedReasons: \[\]/)
  assert.doesNotMatch(apiSeg, /degraded: false/)
})

test("归一矩阵：干净 false / 真 true / 旧供给缺字段三态不回归", () => {
  assert.equal(normalize({state: "ok", degraded: false,
    degradedReasons: [], residualCounts: {...ZERO}}).degraded, false)
  assert.equal(normalize({state: "empty", degraded: false,
    degradedReasons: [], residualCounts: {...ZERO}}).degraded, false)
  const t = normalize({state: "ok", degraded: true,
    degradedReasons: ["无哈希旧条目1条"],
    residualCounts: {...ZERO, unbound: 1}})
  assert.equal(t.degraded, true)
  assert.deepEqual(t.degradedReasons, ["无哈希旧条目1条"])
  // 旧供给缺 degraded/reasons/counts、畸形布尔值 → null
  for (const d of [{state: "ok"},
                   {state: "ok", degraded: "false",
                    degradedReasons: [], residualCounts: {...ZERO}},
                   {state: "ok", degraded: 1,
                    degradedReasons: [], residualCounts: {...ZERO}}])
    assert.equal(normalize(d).degraded, null, JSON.stringify(d))
})

test("归一矩阵：false 与 counts/reasons 矛盾或 counts 畸形 → null 不假绿", () => {
  const bad = [
    // 刑部探针三例
    {degraded: false, degradedReasons: [],
     residualCounts: {...ZERO, legacy: 3}},
    {degraded: false, degradedReasons: ["无哈希旧条目2条"],
     residualCounts: {...ZERO}},
    {degraded: false, degradedReasons: []},  // counts 缺失
    // counts 畸形
    {degraded: false, degradedReasons: [], residualCounts: null},
    {degraded: false, degradedReasons: [], residualCounts: []},
    {degraded: false, degradedReasons: [],
     residualCounts: {legacy: 0}},  // 缺键
    {degraded: false, degradedReasons: [],
     residualCounts: {...ZERO, extra: 0}},  // 多键
    {degraded: false, degradedReasons: [],
     residualCounts: {...ZERO, legacy: -1}},  // 负数
    {degraded: false, degradedReasons: [],
     residualCounts: {...ZERO, legacy: 0.5}},  // 非整数
    {degraded: false, degradedReasons: [],
     residualCounts: {...ZERO, legacy: "0"}},  // 非数字
    // reasons 畸形
    {degraded: false, residualCounts: {...ZERO}},  // reasons 缺失
    {degraded: false, degradedReasons: "无",
     residualCounts: {...ZERO}},
    {degraded: false, degradedReasons: [1],
     residualCounts: {...ZERO}},
  ]
  for (const d of bad)
    assert.equal(normalize({state: "ok", ...d}).degraded, null,
                 JSON.stringify(d))
})

test("归一矩阵：true 与 counts 全0/reasons 空矛盾 → null", () => {
  const bad = [
    {degraded: true, degradedReasons: [], residualCounts: {...ZERO}},
    {degraded: true, degradedReasons: ["无哈希旧条目1条"],
     residualCounts: {...ZERO}},
    {degraded: true, degradedReasons: [],
     residualCounts: {...ZERO, unbound: 1}},
    {degraded: true, degradedReasons: ["  "],
     residualCounts: {...ZERO, unbound: 1}},
    {degraded: true, degradedReasons: [1],
     residualCounts: {...ZERO, unbound: 1}},
    {degraded: true, degradedReasons: ["无哈希旧条目1条", " "],
     residualCounts: {...ZERO, unbound: 1}},  // 含空白 reasons
    {degraded: true, degradedReasons: ["无哈希旧条目1条"],
     residualCounts: {...ZERO, unbound: 2 ** 53}},  // 非安全整数
    {degraded: true, degradedReasons: ["无哈希旧条目1条"],
     residualCounts: {...ZERO, unbound: true}},  // 布尔冒充计数
  ]
  for (const d of bad)
    assert.equal(normalize({state: "ok", ...d}).degraded, null,
                 JSON.stringify(d))
})

test("归一矩阵：error/unregistered 恒 null 不受残余字段影响", () => {
  for (const state of ["error", "unregistered"]) {
    const r = normalize({state, degraded: false, degradedReasons: [],
                         residualCounts: {...ZERO}})
    assert.equal(r.degraded, null)
    assert.deepEqual(r.degradedReasons, [])
    assert.equal(r.residualCounts, null)
    assert.equal(normalize({state, degraded: true,
      degradedReasons: ["x"],
      residualCounts: {...ZERO, legacy: 1}}).degraded, null)
  }
})

test("登记区：true 警告行点名 reasons，计数上方先状态后数字", () => {
  assert.match(panelSeg, /d\.degraded === true/)
  assert.match(panelSeg, /降级兼容读（degraded，不背书）/)
  assert.match(panelSeg, /d\.degradedReasons\.join\("、"\)/)
  assert.match(panelSeg, /计数照常显示，但证据残余未清/)
  assert.ok(panelSeg.indexOf("降级兼容读") < panelSeg.indexOf("已登记"),
            "警告行须在计数上方")
})

test("登记区：ok/empty 缺失或 null 显示未知，false 不警告", () => {
  assert.match(panelSeg, /d\.degraded !== false/)
  assert.match(panelSeg, /降级状态未知（供给未带 degraded 标志，旧供给）：计数不背书/)
  // 未知/降级行只在 ok/empty 分支（unregistered/error 各自明标在前）
  assert.ok(panelSeg.indexOf('d.state === "unregistered"')
            < panelSeg.indexOf("降级状态未知"))
  assert.match(panelSeg, /role="alert"/)
})
