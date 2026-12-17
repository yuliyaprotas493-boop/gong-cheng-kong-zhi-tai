import test from "node:test"
import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"

const source=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("新目标页周期任务展示授权边界、状态及停止按钮",()=>{
  assert.match(source,/Orca 周期任务/)
  for(const text of ["每个时槽只创建待审规划提案，不自动登记/派工","worker 不在线时不会执行","错过的时槽不补跑","当前已认领规划或既有提案","下次槽位：","错过槽位：","停止周期任务"]){assert.ok(source.includes(text),`missing ${text}`)}
  assert.match(source,/scheduleList\?\.enabled===false/)
  assert.match(source,/type="datetime-local"/)
  assert.match(source,/min=\{60\} max=\{2592000\}/)
  assert.match(source,/min=\{1\} max=\{100\}/)
})

test("周期任务 API 三动作严格匹配契约并不附带目标 id",()=>{
  assert.match(source,/api\("schedule_list",\{id:undefined\}\)/)
  assert.match(source,/api\("schedule_create",\{id:undefined,prompt:schedulePrompt\.trim\(\),startAt,intervalSeconds,count\}\)/)
  assert.match(source,/api\("schedule_disable",\{id:undefined,scheduleId\}\)/)
  assert.match(source,/api\("schedule_pause",\{id:undefined,scheduleId\}\)/)
  assert.match(source,/api\("schedule_resume",\{id:undefined,scheduleId\}\)/)
  assert.match(source,/const intervalSeconds=Number\(scheduleInterval\),count=Number\(scheduleCount\),startAt=Math\.floor\(new Date\(scheduleStart\)\.getTime\(\)\/1000\)/)
})

test("暂停恢复入口区分状态、保护处理中槽位并依赖有效授权",()=>{
  for(const text of ["已暂停","已停止","暂停周期任务","恢复周期任务","暂停不会取消进行中的任务","暂停期间错过的时槽不会补跑","有已认领或重试槽位时不能暂停","需要有效的原手机 intake 授权"]){assert.ok(source.includes(text),`missing ${text}`)}
  assert.match(source,/disabled=\{task\.inProgress\}/)
  assert.match(source,/disabled=\{!scheduleList\?\.enabled\}/)
  assert.match(source,/await api\("schedule_pause"[\s\S]*await refreshSchedules\(\)/)
  assert.match(source,/await api\("schedule_resume"[\s\S]*await refreshSchedules\(\)/)
  assert.match(source,/task\.state==="paused"\?"已暂停":"已停止"/)
})

test("创建在确认后发请求，停止也经过确认并刷新状态",()=>{
  assert.match(source,/const question=`将创建周期任务：[\s\S]*if\(!window\.confirm\(question\)\)return[\s\S]*api\("schedule_create"/)
  assert.match(source,/if\(!window\.confirm\("停止此周期任务？[\s\S]*api\("schedule_disable"/)
  assert.match(source,/new Date\(Date\.now\(\)\+5\*60\*1000\)/)
})
