import assert from "node:assert/strict"
import {mkdtemp, readFile} from "node:fs/promises"
import {tmpdir} from "node:os"
import {join} from "node:path"
import test from "node:test"
import {build} from "esbuild"

// 免费池11 守卫：监督存活 display supervisor-liveness-live.json
// 前端接读。第二波延后、schema 校验、读不到抛错走三态不冒充无
// 卡死、过期 300 秒明标、计数与成员行对账、空成员不假报全员
// 存活、未知不等于正常、总览横幅挂载、触控 44px。
const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
const [api, banner, app, pkg] = await Promise.all([
  read("../src/api.ts"), read("../src/supervisorLiveness.tsx"),
  read("../src/App.tsx"), read("../package.json"),
])

test("fetch 第二波延后，schema 校验，失败抛错不回空冒充", () => {
  const defer = api.slice(api.indexOf("const DEFER_FIRST_FETCH"), api.indexOf("let firstScreenGate"))
  assert.match(defer, /supervisor-liveness-live\.json/)
  assert.match(api, /fetchJson\("\.\/supervisor-liveness-live\.json"\)/)
  assert.match(api, /d\.schema !== "supervisor-liveness-live\/v1"/)
  assert.match(api, /getSupervisorLiveness: async \(\) => \{/)
  const seg = api.slice(api.indexOf("getSupervisorLiveness"), api.indexOf("getRoutes"))
  assert.match(seg, /throw new Error/)
  assert.doesNotMatch(seg, /wired: false/)
})

test("三态：形状不对/过期/计数矛盾都 unknown 不报无卡死", () => {
  assert.match(banner, /d\.schema !== "supervisor-liveness-live\/v1"/)
  assert.match(banner, /\["ok", "degraded"\]\.includes\(d\.state\)/)
  assert.match(banner, /SUPERVISOR_LIVENESS_MAX_AGE_MS = 300 \* 1000/)
  assert.match(banner, /ageMs > SUPERVISOR_LIVENESS_MAX_AGE_MS \|\| ageMs < -60 \* 1000/)
  assert.match(banner, /已过期\/断供，旧判定不显示为现状/)
  assert.match(banner, /过期本身不判成员卡死/)
  assert.match(banner, /计数与成员行对不上/)
  assert.match(banner, /监督存活读取中（未知）/)
  assert.match(banner, /监督存活读取失败（未知）/)
})

test("诚实口径：空成员不假绿、未知非正常、display 失败降级", () => {
  assert.match(banner, /无进行中批次成员可判/)
  assert.match(banner, /不假报全员存活/)
  assert.match(banner, /存活未知.*不等于正常/)
  assert.match(banner, /countsNull/)
  assert.match(banner, /不假报无卡死/)
  assert.match(banner, /display 明细部分读不到/)
  assert.match(banner, /quiet_over_threshold_multiple/)
  assert.match(banner, /member_id_masked/)
  assert.match(banner, /心跳与自报不算进展/)
  assert.doesNotMatch(banner, /dangerouslySetInnerHTML/)
})

test("总览挂载横幅，紧跟 advisory 横幅，触控 44px，overflow 兜底", () => {
  assert.match(app, /import \{ SupervisorLivenessBanner \} from "\.\/supervisorLiveness";/)
  assert.match(app, /<AdvisorySummaryBanner \/>\s*\n\s*<SupervisorLivenessBanner \/>/)
  assert.match(banner, /aria-label="监督存活"/)
  assert.match(banner, /min-h-\[44px\]/)
  assert.match(banner, /overflow-wrap:anywhere/)
  assert.match(pkg, /"test:supervisor-liveness-ui"/)
})

// 免费池11返工条件1运行时用例（刑部算过口径：不只正则文案）。
// esbuild 打包真 supervisorLivenessView，桩 react-query/api/jsx。
const stubPlugin = {
  name: "stub",
  setup(b) {
    b.onResolve({filter: /^@tanstack\/react-query$|^\.\/api$|^react\/jsx-runtime$/},
      (a) => ({path: a.path, namespace: "stub"}))
    b.onLoad({filter: /.*/, namespace: "stub"}, () => ({
      contents: "export const useQuery=()=>({});export const api={};"
        + "export const jsx=()=>null;export const jsxs=()=>null;"
        + "export const Fragment=null;",
      loader: "js",
    }))
  },
}
const outDir = await mkdtemp(join(tmpdir(), "supervisor-liveness-ui-"))
const outfile = join(outDir, "view.mjs")
await build({
  entryPoints: [new URL("../src/supervisorLiveness.tsx", import.meta.url).pathname],
  bundle: true, format: "esm", platform: "node", outfile,
  logLevel: "silent", plugins: [stubPlugin],
})
const {supervisorLivenessView} = await import(outfile)
const NOW = Date.parse("2026-12-20T00:00:00Z")
const member = (verdict, displayError = false) => ({
  batch_id: null, fn: "工部", verdict, applicable: true,
  last_action: "2026-12-19T21:00:00+00:00",
  last_action_source: "workers startedAt（work***9999）",
  quiet_sec: 10800, threshold_sec: 1800, baseline: "insufficient",
  baseline_samples: 0, evidence_missing: true, notes: [],
  display: displayError ? {display_error: "SystemExit"} : {
    member_id_masked: "memb***5678", quiet_text: "3h00m00s",
    threshold_text: "30m00s", quiet_of_threshold_text: "100%",
    quiet_of_threshold_percent: 100,
    quiet_over_threshold_multiple: 6, threshold_clamped_sec: 1800,
  },
})
const doc = (members, degraded) => ({
  schema: "supervisor-liveness-live/v1",
  generatedAt: new Date(NOW).toISOString(),
  state: degraded ? "degraded" : "ok", degraded,
  reasons: degraded ? ["成员 display 计算失败（SystemExit）"] : [],
  counts: {
    members: members.length,
    suspected_stuck: members.filter((m) => m.verdict === "suspected_stuck").length,
    ok: members.filter((m) => m.verdict === "ok").length,
    unknown: members.filter((m) => m.verdict === "unknown").length,
  },
  members,
})

test("返工条件1三形：degraded+stuck alert叠标/0err矛盾/无stuck仍unknown", () => {
  const alert = supervisorLivenessView(
    doc([member("suspected_stuck", true)], true), NOW)
  assert.equal(alert.tone, "alert")
  assert.match(alert.title, /疑似卡死 1 人/)
  assert.match(alert.title, /display 明细 1 行读不到/)
  assert.match(alert.detail, /供给降级/)

  const contra = supervisorLivenessView(doc([member("ok")], true), NOW)
  assert.equal(contra.tone, "unknown")
  assert.match(contra.detail, /自相矛盾（标了降级却无 display 失败行）/)
  assert.doesNotMatch(contra.title, /读不到（0 行）/)

  const deg = supervisorLivenessView(
    doc([member("unknown", true)], true), NOW)
  assert.equal(deg.tone, "unknown")
  assert.match(deg.title, /display 明细部分读不到（1 行）/)

  // 非降级 stuck 不回归；不适用却判 stuck 的手造形判矛盾。
  assert.equal(supervisorLivenessView(
    doc([member("suspected_stuck")], false), NOW).tone, "alert")
  const badApplicable = member("suspected_stuck")
  badApplicable.applicable = false
  assert.equal(supervisorLivenessView(
    doc([badApplicable], false), NOW).tone, "unknown")
})
