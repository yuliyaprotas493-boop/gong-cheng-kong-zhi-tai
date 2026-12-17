import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const ui=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")
const backend=await readFile(new URL("../backend/orca/goal_web.py",import.meta.url),"utf8")
const backendTests=await readFile(new URL("../backend/orca/test_goal_web.py",import.meta.url),"utf8")
const queue=await readFile(new URL("../backend/orca/github_issue_queue.py",import.meta.url),"utf8")

test("新目标页读取统一 intake inbox 并支持手动刷新",()=>{
  assert.match(ui,/api\("intake_inbox",\{id:undefined\}\)/)
  assert.match(ui,/void refreshIntakeInbox\(\(\)=>active\)/)
  assert.match(ui,/aria-label="刷新外部工单收件箱"/)
  assert.match(backend,/if action == "intake_inbox"/)
  assert.match(backend,/github_issue_queue\.recent\(queue_path, queue_name, source\)/)
})

test("收件箱只展示固定类型、有限标题和状态，不执行外部 HTML",()=>{
  assert.match(ui,/intakeInbox\.items\.map\(item=>/)
  assert.match(ui,/\{item\.title\|\|"（无标题）"\}/)
  assert.match(ui,/webhook 正文或签名/)
  assert.doesNotMatch(ui,/dangerouslySetInnerHTML/)
  assert.match(queue,/def _display_text\(value, limit\)/)
  assert.match(queue,/"title": _display_text\(title, 160\)/)
  assert.match(queue,/"reference": _display_text\(reference, 128\)/)
  assert.match(queue,/def _safe_source_url\(source, value\)/)
  assert.match(ui,/<a href=\{item\.url\} target="_blank" rel="noopener noreferrer">打开来源<\/a>/)
})

test("Issue 状态只展示已收到并验签的 webhook 事件，不轮询外部状态",()=>{
  assert.match(ui,/issue_status:"GitHub Issue 状态更新"/)
  assert.match(ui,/ticketStatus:Record<string,string>=\{open:"开放",closed:"已关闭"\}/)
  assert.match(ui,/外部 Issue 状态：\{ticketStatus\[item\.ticketStatus\]/)
  assert.match(ui,/状态仅反映已收到并验签的 GitHub 事件，不做外部轮询/)
  assert.match(queue,/if source == "github" and kind == "issue_status"/)
  assert.match(queue,/event\.get\("action"\) == "closed" else "open"/)
  assert.match(backendTests,/status_item\["ticketStatus"\],"closed"/)
  assert.match(backendTests,/status must not plan/)
})

test("处理后的工单只链接到当前可审查的提案",()=>{
  assert.match(queue,/def _valid_proposal_request\(value\)/)
  assert.match(queue,/item\["proposalRequest"\] = payload\["proposalRequest"\]/)
  assert.match(ui,/item\.proposalRequest&&\/\^\[0-9a-f\]\{64\}\$\/\.test\(item\.proposalRequest\)/)
  assert.match(ui,/\.some\(p=>p\.request===item\.proposalRequest\)/)
  assert.match(ui,/href=\{`#proposal-\$\{linkedProposal\}`\}/)
  assert.match(ui,/id=\{"proposal-"\+p\.request\}/)
})

test("本机目标阶段只关联当前频道中仍登记且授权摘要匹配的目标",()=>{
  assert.match(backend,/def active_goal_status\(store, db, registrations, channel, request_id\)/)
  assert.match(backend,/goal\.get\("channel_id"\) != channel/)
  assert.match(backend,/authorization_digest\(db, goal\) != row\.get\("authorizationDigest"\)/)
  assert.match(backend,/status = mobile\.runner\.snapshot_status\(store, goal\["id"\]/)
  assert.match(backend,/load_mobile_intake_policy\(path, policy\)\["channel"\]/)
  assert.match(ui,/item\.activeGoal/)
  assert.match(ui,/index\?\.goals\.some\(g=>g\.id===localGoal\.id&&!g\.disabled\)/)
  assert.match(ui,/change\("进度",linkedGoal\.id\)/)
  assert.match(backendTests,/linked\["items"\]\[0\]\["activeGoal"\]/)
  assert.match(backendTests,/assertNotIn\("activeGoal",isolated\["items"\]\[0\]\)/)
  assert.match(backendTests,/assertNotIn\("activeGoal",revoked\["items"\]\[0\]\)/)
})

test("队列返回上限固定，展示四态且收件箱不接收客户端过滤条件",()=>{
  assert.match(queue,/INBOX_MAX_ITEMS = 100/)
  assert.match(queue,/def recent\(path, queue, source, \*, limit=INBOX_MAX_ITEMS\)/)
  assert.match(queue,/return result\[:limit\]/)
  assert.match(backend,/if set\(body\) != \{"action"\}:[\s\S]*invalid intake inbox request/)
  for(const state of ["pending","processing","processed","failed"])
    assert.match(queue,new RegExp(`"${state}"`))
})
