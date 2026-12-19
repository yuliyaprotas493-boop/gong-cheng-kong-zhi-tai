import test from "node:test"
import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"

const source=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("新目标页周期任务展示授权边界、状态及停止按钮",()=>{
  assert.match(source,/Orca 周期任务/)
  for(const text of ["每个时槽只创建待审规划提案，需人工审阅，不自动登记/派工","worker 不在线时不会执行","错过的时槽不补跑","当前已认领规划和既有提案不会撤回","下次槽位：","错过槽位：","停止周期任务"]){assert.ok(source.includes(text),`missing ${text}`)}
  assert.match(source,/scheduleList\?\.enabled===false/)
  assert.match(source,/type="datetime-local"/)
  assert.match(source,/min=\{60\} max=\{2592000\}/)
  assert.match(source,/min=\{1\} max=\{100\}/)
})

test("周期任务 API 三动作严格匹配契约并不附带目标 id",()=>{
  assert.match(source,/api\("schedule_list",\{id:undefined\}\)/)
  assert.match(source,/api\("schedule_create",\{id:undefined,prompt:schedulePrompt\.trim\(\),repository:repository\|\|null,startAt,intervalSeconds,count\}\)/)
  assert.match(source,/api\("schedule_disable",\{id:undefined,scheduleId\}\)/)
  assert.match(source,/api\("schedule_pause",\{id:undefined,scheduleId\}\)/)
  assert.match(source,/api\("schedule_resume",\{id:undefined,scheduleId\}\)/)
  assert.match(source,/const intervalSeconds=Number\(scheduleInterval\),count=Number\(scheduleCount\),startAt=Math\.floor\(new Date\(scheduleStart\)\.getTime\(\)\/1000\)/)
})

test("仓库规划范围可选、校验 OWNER/REPO 且明确不是仓库连接",()=>{
  assert.match(source,/repository\?:string\|null/)
  assert.match(source,/目标仓库规划范围（可选，OWNER\/REPO）/)
  assert.ok(source.includes('pattern="[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*"'))
  assert.ok(source.includes("if(repository&&!/^[A-Za-z0-9][A-Za-z0-9-]*\\/[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(repository))"))
  for(const text of ["目标仓库规划范围：","repository||\"未指定\"","仅是候选规划范围，不会连接、克隆、读取或写入仓库","需人工审阅"]){assert.ok(source.includes(text),`missing ${text}`)}
  assert.match(source,/task\.repository\|\|"未指定"/)
  assert.match(source,/仓库：\{task\.repository\|\|"未指定"\}/)
  assert.match(source,/目标仓库规划范围：\$\{repository\|\|"未指定"\}/)
  assert.match(source,/repository:\s*repository\|\|null/)
})

test("旧计划缺少 repository 时仍按未指定展示",()=>{
  assert.match(source,/repository\?:string\|null/)
  assert.match(source,/task\.repository\|\|"未指定"/)
  const legacySchedule={id:"legacy",prompt:"旧计划",startAt:0,intervalSeconds:3600,count:1,enabled:true,state:"active",nextSlot:0,skippedSlots:0,inProgress:false,nextAt:null,retryAt:null,createdAt:0,lastProposalAt:null}
  assert.equal(legacySchedule.repository,undefined)
  assert.equal(legacySchedule.repository||"未指定","未指定")
})

test("暂停恢复入口区分状态、保护处理中槽位并依赖有效授权",()=>{
  for(const text of ["已暂停","已停止","暂停周期任务","恢复周期任务","暂停不会取消进行中的任务","暂停期间错过的时槽不会补跑","有已认领或重试槽位时不能暂停","需要有效的原手机 intake 授权"]){assert.ok(source.includes(text),`missing ${text}`)}
  assert.match(source,/disabled=\{task\.inProgress\}/)
  assert.match(source,/disabled=\{!scheduleList\?\.enabled\}/)
  assert.match(source,/await api\("schedule_pause"[\s\S]*await refreshSchedules\(\)/)
  assert.match(source,/await api\("schedule_resume"[\s\S]*await refreshSchedules\(\)/)
  assert.match(source,/task\.state==="paused"\?"已暂停":"已停止"/)
})

test("仓库工作区仅对绑定仓库提供显式查看/创建入口",()=>{
  assert.match(source,/查看\/创建本机仓库工作区/)
  assert.match(source,/api\("schedule_workspace",\{id:undefined,scheduleId:task\.id,operation:"list"\}\)/)
  assert.match(source,/api\("schedule_workspace",\{id:undefined,scheduleId:task\.id,operation:"create"\}\)/)
  for(const text of ["只复制已提交版本","不联网","不执行项目代码/测试","不提交","不发布","不会自动覆盖"]){assert.ok(source.includes(text),`missing ${text}`)}
  assert.match(source,/task\.repository&&<>[\s\S]*查看\/创建本机仓库工作区/)
  assert.match(source,/scheduleWorkspaces\[task\.id\]\.path/)
  for(const field of ["本机仓库工作区状态","绑定仓库：","阶段：","本机路径：","分支：","基线提交：","当前提交："]){assert.ok(source.includes(field),`missing visible workspace field ${field}`)}
  assert.match(source,/scheduleWorkspaces\[task\.id\]\.phase/)
  assert.match(source,/scheduleWorkspaces\[task\.id\]\.currentBranch/)
  assert.match(source,/scheduleWorkspaces\[task\.id\]\.baseCommit/)
})

test("仅 creating 且 recoveryAvailable 时显示显式安全续建入口并请求 recover",()=>{
  assert.match(source,/phase\?:string;recoveryAvailable\?:boolean/)
  assert.match(source,/phase==="creating"&&scheduleWorkspaces\[task\.id\]\.recoveryAvailable===true&&<button type="button" disabled=\{busy\} onClick=\{\(\)=>recoverScheduleWorkspace\(task\)\}>尝试安全续建<\/button>/)
  assert.match(source,/api\("schedule_workspace",\{id:undefined,scheduleId:task\.id,operation:"recover"\}\)/)
  assert.match(source,/current\?\.phase!=="creating"\|\|current\.recoveryAvailable!==true\)return/)
})

test("创建在确认后发请求，停止也经过确认并刷新状态",()=>{
  assert.match(source,/const question=`将创建周期任务：[\s\S]*目标仓库规划范围：[\s\S]*if\(!window\.confirm\(question\)\)return[\s\S]*api\("schedule_create"/)
  assert.match(source,/if\(!window\.confirm\("停止此周期任务？[\s\S]*api\("schedule_disable"/)
  assert.match(source,/new Date\(Date\.now\(\)\+5\*60\*1000\)/)
})
