import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const ui=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("每个已登记交付均以自己的 deliveryId 路由 diff、worktree、bundle 和 draft",()=>{
  assert.match(ui,/command\("diff "\+deliveryId\)/)
  assert.match(ui,/api\("worktree",\{delivery:deliveryId,operation\}\)/)
  assert.match(ui,/api\("worktree",\{delivery:deliveryId,operation:"list"\}\)/)
  assert.match(ui,/api\("bundle",\{delivery:deliveryId\}\)/)
  assert.match(ui,/api\("draft",\{delivery:deliveryId,repository:d\.repository,commit:commits\[deliveryId\]\}\)/)
  assert.match(ui,/setWorktrees\(current=>\(\{\.\.\.current,\[deliveryId\]:updated\}\)\)/)
  assert.match(ui,/setCommits\(current=>\(\{\.\.\.current,\[deliveryId\]:r\.commit\}\)\)/)
  assert.match(ui,/setDraftUrls\(current=>\(\{\.\.\.current,\[deliveryId\]:r\.url\}\)\)/)
  assert.match(ui,/if\(confirm\("将已审补丁提交 /)
})

test("只有全部配置交付均已登记才启用最终验收，并显示缺少数",()=>{
  assert.match(ui,/const complete=deliveries\.filter\(item=>item\.state==="delivery_recorded"&&Boolean\(item\.deliveryId\)\)\.length/)
  assert.match(ui,/const allRecorded=deliveries\.length>0&&complete===deliveries\.length/)
  assert.match(ui,/交付登记完成 \{complete\}\/\{deliveries\.length\}/)
  assert.match(ui,/尚缺 \{deliveries\.length-complete\} 个交付登记，最终验收已禁用。/)
  assert.match(ui,/disabled=\{!acceptanceEvidence\.trim\(\)\|\|\(d\.engineering&&!allRecorded\)\}/)
  assert.match(ui,/d\.status\.phase==="waiting_user_acceptance"&&\(!d\.engineering\|\|allRecorded\)&&<>/)
  assert.match(ui,/d\.status\.phase==="waiting_user_acceptance"&&d\.engineering&&!allRecorded&&<button type="button" className="primary" disabled title="尚缺交付登记，补齐后才能验收">确认最终验收<\/button>/)
  assert.match(ui,/result\.deliveryId\?\[\{step:result\.results\[0\]/)
})

test("显式提示补丁应用不等同项目测试通过或发布",()=>{
  assert.match(ui,/只应用已审核补丁，不会运行项目代码、项目测试或发布/)
  assert.match(ui,/不会自动发布/)
})
