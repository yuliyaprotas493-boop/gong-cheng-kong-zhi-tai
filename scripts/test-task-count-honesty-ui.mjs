import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

// 刑部审加速前端11条件1/2/3 fixture 口径：sessions=59、activeWorking=2、
// tasks=[] 时三页不得假报空/冒充件数；愿景整卡单点击区；历史搜索 Esc 清空。
const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
const [api, home, top, tasks, groups, overview, honors, more, output, worklens] = await Promise.all([
  read("../src/api.ts"), read("../src/app/chunk20-home-subpage.tsx"),
  read("../src/app/chat-home-top.tsx"), read("../src/app/chunk24-mobile-tasks.tsx"),
  read("../src/app/chunk12-decision-page.tsx"), read("../src/ui/OverviewHome.tsx"),
  read("../src/pages/HonorsPanels.tsx"), read("../src/pages/MorePanels.tsx"),
  read("../src/pages/OutputPanels.tsx"), read("../src/ui/WorkLens.tsx"),
])

test("api 历史点未接通是会话口径，不把会话/人数塞进任务件数字段", () => {
  assert.match(api, /kind: "sessions"/)
  assert.match(api, /sessions: base\.sessionsLive\.counts\.sessions/)
  assert.match(api, /activeWorking,/)
  assert.doesNotMatch(api, /total: base\.sessionsLive\.counts\.sessions/)
  assert.doesNotMatch(api, /done: 0, running: activeWorking/)
})

test("任务真源接通去明标，读不到/过期保留明标并拼原因", () => {
  // 接通（ok/empty 形状合格未过期）：填真任务、dataStatus 不带 tasksNote
  assert.match(api, /if \(tasksLive\.wired\) \{\s*\n\s*base\.tasks = tasksLive\.tasks;\s*\n\s*base\.dataStatus = \{ diag, ageSec, demo: isDemo \};/)
  // 未接通：tasks 保持空、保留原明标文案并拼「任务真源读不到：原因」
  assert.match(api, /base\.tasks = \[\];\s*\n\s*base\.dataStatus = \{ diag, ageSec, demo: isDemo,\s*\n\s*tasksNote: `任务链还没接通新数据：任务页空着不等于没活干，人数和任务件数分开看（任务真源读不到：\$\{tasksLive\.reason\}）` \};/)
  // 过期明标：generatedAt 超 300 秒不填任务、原因写明过期
  assert.match(api, /ageSec > TASKS_LIVE_STALE_SEC/)
  assert.match(api, /任务真源数据已过期 \$\{ageSec\} 秒没更新（超过 \$\{TASKS_LIVE_STALE_SEC\} 秒），任务件数读不到，不是没活干/)
  // snapshot 本身失败/形状不对分支仍带 tasksNote 明标（维持现状）
  assert.match(api, /tasksNote: "任务链还没接通新数据：任务页空着不等于没活干" \}/)
})

test("总览 running 只数任务件数，人数另标且未接通不显 0 件", () => {
  assert.match(home, /const running = __bag\.snap\.tasks\.filter\(\(t\) => taskGroup\(t, now\) === "running"\)/)
  assert.match(top, /running=\{__bag\.running\.length\}/)
  assert.doesNotMatch(top, /running=\{Math\.max\(__bag\.running\.length, __bag\.runningPeople\)\}/)
  assert.match(top, /runningPeople=\{__bag\.runningPeople\}/)
  assert.match(top, /tasksNote=\{__bag\.snap\.dataStatus\?\.tasksNote/)
  assert.match(overview, /tasksUnwired \? "—" : runN/)
  assert.match(overview, /人在干活（这是人数，不是任务件数）/)
  assert.match(overview, /任务未接通/)
})

test("任务页 tasksNote 上屏，空文案含未接通明标", () => {
  assert.match(tasks, /\{snap\.dataStatus\?\.tasksNote && \(/)
  assert.match(tasks, /在干的是人数、这里数的是任务件数，两样分开看/)
  assert.match(tasks, /: snap\.dataStatus\?\.tasksNote\s*\n\s*\? `\$\{snap\.dataStatus\.tasksNote\}——所以这里看不到任务，不等于现在没活干。`/)
})

test("以前的情况会话口径渲染，不再做完0件共59", () => {
  assert.match(honors, /isSessions\(h\)/)
  assert.match(honors, /个会话 · \$\{h\.activeWorking/)
  assert.match(honors, /任务历史还没接通：这里是会话和人数，不是任务件数/)
  assert.match(worklens, /point\.kind==='sessions'/)
  assert.match(worklens, /人在干活/)
})

test("愿景导图整卡单点击区，子行非交互文本", () => {
  const start = more.indexOf("{branches.map((b) => {")
  const block = more.slice(start, more.indexOf("mt-2 grid grid-cols-3", start))
  assert.equal((block.match(/<button/g) ?? []).length, 1, "每枝恰一个 button")
  assert.match(block, /onClick=\{\(\) => pick\(b\.id\)\}/)
  assert.doesNotMatch(block, /pick\(c\.id\)/)
  assert.match(block, /vision-child-label/)
})

test("历史搜索 Esc 清空搜索词与已提交词", () => {
  assert.match(output, /e\.key === "Escape" && !e\.nativeEvent\.isComposing/)
  assert.match(output, /setQuery\(""\);\s*\n\s*setSubmitted\(""\);/)
})

test("条件1/3/6/7 返工口径：阻塞单列、校验补洞、短超时、history 等待并入", () => {
  // 阻塞单列「卡住了 · 等前面的事」，还没开始只剩待派，筛选片计数走 groups
  assert.match(tasks, /\{ id: "blocked", label: "卡住了 · 等前面的事", cap: 15 \}/)
  assert.match(groups, /if \(t\.status === "BLOCKED"\) return "blocked";/)
  assert.match(tasks, /\{ id: "blocked", label: "卡住了 · 等前面的事", cap: 15 \},\n    \{ id: "waiting", label: "还没开始", cap: 15 \},/)
  // 未来时间/total 非整数/ok 空条都转明标；任务 fetch 1.5 秒短超时
  assert.match(api, /if \(ageSec < -5\)/)
  assert.match(api, /!Number\.isInteger\(d\.total\)/)
  assert.match(api, /d\.state === "ok" && d\.total === 0/)
  assert.match(api, /const TASKS_LIVE_TIMEOUT_MS = 1500;/)
  // history 等待数并入待拍板+停滞，文案与口径一致
  assert.match(api, /\["BLOCKED", "待拍板", "停滞\/待输入"\]\.includes\(t\.status\)/)
  assert.match(honors, /件在等（等前面的事、等拍板或等补充）/)
})
