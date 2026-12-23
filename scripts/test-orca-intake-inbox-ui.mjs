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

test("GitHub 与 Linear 工单按需展开本机回执时间线",()=>{
  assert.match(ui,/api\("intake_ticket_history",\{queue:item\.queue,source:item\.source,itemId:item\.id,id:undefined\}\)/)
  assert.match(ui,/function loadTicketHistory\(item:IntakeEvent\)/)
  assert.match(ui,/\["issue","issue_update","issue_status","issue_comment"\]/)
  assert.match(ui,/\["linear_issue","linear_issue_update","linear_issue_status","linear_issue_comment"\]/)
  assert.match(ui,/history\?"收起记录":"查看记录"/)
  assert.match(ui,/aria-expanded=\{Boolean\(history\)\}/)
  // 展开和重试在请求中都保留键盘焦点，点击必须在发请求前被拦下。
  const actions = ui.split("\n").filter(line => line.includes("void loadTicketHistory(item)"))
  assert.equal(actions.length, 2)
  for (const action of actions) {
    assert.match(action,/aria-busy=\{ticketHistoryLoading\[item\.id\]\|\|undefined\}/)
    assert.match(action,/onClick=\{\(e\)=>\{if\(ticketHistoryLoading\[item\.id\]\)return;.*void loadTicketHistory\(item\)/)
  }
  assert.match(ui,/aria-label="工单记录"/)
  assert.match(ui,/history\.events\.map\(/)
  assert.match(ui,/const eventProposalRequest=event\.proposalRequest\|\|event\.relatedProposalRequest/)
  assert.match(ui,/const linkedEventProposal=eventProposalRequest&&\/\^\[0-9a-f\]\{64\}\$\/\.test\(eventProposalRequest\)/)
  assert.match(ui,/\[\.\.\.\(existing\|\|\[\]\),\.\.\.\(dismissed\|\|\[\]\)\]\.some\(p=>p\.request===eventProposalRequest\)/)
  assert.match(ui,/href=\{`#proposal-\$\{linkedEventProposal\}`\}/)
  assert.match(ui,/>查看关联提案<\/a>/)
  assert.match(ui,/仅显示最近 \{history\.limit\} 条。/)
  assert.doesNotMatch(ui,/dangerouslySetInnerHTML/)
})

test("收件箱只展示固定类型、有限标题和状态，不执行外部 HTML",()=>{
  assert.match(ui,/visibleIntakeItems\.map\(item=>/)
  assert.match(ui,/\{item\.title\|\|"（无标题）"\}/)
  assert.match(ui,/webhook 正文或签名/)
  assert.doesNotMatch(ui,/dangerouslySetInnerHTML/)
  assert.match(queue,/def _display_text\(value, limit\)/)
  assert.match(queue,/"title": _display_text\(title, 160\)/)
  assert.match(queue,/"reference": _display_text\(reference, 128\)/)
  assert.match(queue,/def _safe_source_url\(source, value\)/)
  assert.match(ui,/<a href=\{item\.url\} target="_blank" rel="noopener noreferrer">打开来源<\/a>/)
})

test("GitHub Issue 编辑以显式策略生成内容更新摘要",()=>{
  assert.match(ui,/issue_update:"GitHub Issue 内容更新"/)
  assert.match(queue,/elif action == "edited":[\s\S]*kind = "issue_update"/)
  assert.match(queue,/"issue_update", "issue_status"/)
  assert.match(backendTests,/test_github_issue_update_webhook_is_opt_in_and_reviewable/)
})

test("Issue 状态只展示已收到并验签的 webhook 事件，不轮询外部状态",()=>{
  assert.match(ui,/issue_status:"GitHub Issue 状态更新"/)
  assert.match(ui,/ticketStatus:Record<string,string>=\{open:"开放",closed:"已关闭"\}/)
  assert.match(ui,/外部 Issue 状态：\{ticketStatus\[item\.ticketStatus\]/)
  assert.match(ui,/以下为已收到并验签的外部事件记录，不轮询外部状态，可能不是当前状态，不代表外部状态同步；不展示 webhook 正文或签名。/)
  assert.match(queue,/if source == "github" and kind == "issue_status"/)
  assert.match(queue,/event\.get\("action"\) == "closed" else "open"/)
  assert.match(backendTests,/status_item\["ticketStatus"\],"closed"/)
  assert.match(backendTests,/status must not plan/)
})

test("Linear Issue 状态只展示事件摘要与可选工作流状态",()=>{
  assert.match(ui,/workflowStatus\?:string/)
  assert.match(ui,/linear_issue_status:"Linear Issue 状态更新"/)
  assert.match(ui,/item\.kind==="linear_issue_status"&&item\.workflowStatus&&<p>Linear 工作流状态：\{item\.workflowStatus\}<\/p>/)
  assert.match(ui,/以下为已收到并验签的外部事件记录，不轮询外部状态，可能不是当前状态，不代表外部状态同步；不展示 webhook 正文或签名。/)
  assert.doesNotMatch(ui,/dangerouslySetInnerHTML/)
})

test("Issue 状态通知仅关联同一 Issue 已生成的提案和当前获授权目标",()=>{
  assert.match(queue,/result\["sourceIssueId"\]\s*=\s*issue\["id"\]/)
  assert.match(backend,/issue_proposals\s*=\s*\{[\s\S]*item\["sourceIssueId"\][\s\S]*item\["proposalRequest"\]/)
  assert.match(backend,/item\["relatedProposalRequest"\]\s*=\s*related/)
  assert.match(backend,/item\.get\("proposalRequest"\)\s*or\s*item\.get\("relatedProposalRequest"\)/)
  assert.match(ui,/item\.proposalRequest\|\|item\.relatedProposalRequest/)
  assert.match(backendTests,/status_item\["relatedProposalRequest"\]/)
  assert.match(backendTests,/linked_status\["activeGoal"\]/)
})

test("处理后的工单只链接到当前可审查的提案",()=>{
  assert.match(queue,/def _valid_proposal_request\(value\)/)
  assert.match(queue,/item\["proposalRequest"\] = payload\["proposalRequest"\]/)
  assert.match(ui,/const proposalRequest=item\.proposalRequest\|\|item\.relatedProposalRequest/)
  assert.match(ui,/\.some\(p=>p\.request===proposalRequest\)/)
  assert.match(ui,/href=\{`#proposal-\$\{linkedProposal\}`\}/)
  assert.match(ui,/id=\{"proposal-"\+p\.request\}/)
  assert.match(ui,/item\.source==="github"&&item\.kind==="issue_status"&&item\.relatedProposalRequest\?"查看关联提案"/)
  assert.match(ui,/item\.source==="linear"&&item\.kind==="linear_issue_status"&&item\.relatedProposalRequest\?"查看关联提案":"查看关联提案"/)
  assert.match(ui,/以下为已收到并验签的外部事件记录，不轮询外部状态，可能不是当前状态，不代表外部状态同步；不展示 webhook 正文或签名。/)
  assert.match(ui,/<p>\{item\.title\|\|"（无标题）"\}<\/p>/)
  assert.match(ui,/<a href=\{item\.url\} target="_blank" rel="noopener noreferrer">打开来源<\/a>/)
  assert.doesNotMatch(ui,/dangerouslySetInnerHTML/)
})

test("本机目标阶段只关联当前频道中仍登记且授权摘要匹配的目标",()=>{
  assert.match(backend,/def active_goal_status\(store, db, registrations, channel, request_id, data_dir=None\)/)
  assert.match(backend,/load_goal\(store, goal\["id"\]\), db=db, data_dir=data_dir\)/)
  assert.match(backend,/item\.get\("relatedProposalRequest"\), cfg\["dataDir"\]\)/)
  assert.match(backend,/goal\.get\("channel_id"\) != channel/)
  assert.match(backend,/authorization_digest\(db, goal\) != row\.get\("authorizationDigest"\)/)
  assert.match(backend,/status = mobile\.runner\.snapshot_status\(store, goal\["id"\]/)
  assert.match(backend,/load_mobile_intake_policy\(path, policy\)\["channel"\]/)
  assert.match(ui,/item\.activeGoal/)
  assert.match(ui,/index\?\.goals\.some\(g=>g\.id===localGoal\.id&&!g\.disabled\)/)
  assert.match(ui,/change\("进度",linkedGoal\.id\)/)
  assert.match(backendTests,/linked_issue\["activeGoal"\]/)
  assert.match(backendTests,/linked_status\["activeGoal"\]/)
  assert.match(backendTests,/assertNotIn\("activeGoal",isolated_issue\)/)
  assert.match(backendTests,/assertNotIn\("activeGoal",isolated_status\)/)
  assert.match(backendTests,/assertNotIn\("activeGoal",revoked_issue\)/)
  assert.match(backendTests,/assertNotIn\("activeGoal",revoked_status\)/)
})

test("队列返回上限固定，展示四态且收件箱不接收客户端过滤条件",()=>{
  assert.match(queue,/INBOX_MAX_ITEMS = 100/)
  assert.match(queue,/def recent\(path, queue, source, \*, limit=INBOX_MAX_ITEMS, policy=None\)/)
  assert.match(queue,/return result\[:limit\]/)
  assert.match(backend,/if set\(body\) != \{"action"\}:[\s\S]*invalid intake inbox request/)
  for(const state of ["pending","processing","processed","failed"])
    assert.match(queue,new RegExp(`"${state}"`))
})

test("收件箱支持本地互斥分类筛选、可访问状态与空筛选提示",()=>{
  assert.match(ui,/type IntakeFilter="all"\|"github"\|"linear"\|"other"/)
  assert.match(ui,/const githubTicketKinds=\["issue","issue_update","issue_status","issue_comment"\]/)
  assert.match(ui,/const linearTicketKinds=\["linear_issue","linear_issue_update","linear_issue_status","linear_issue_comment"\]/)
  assert.match(ui,/function filterIntakeItems\(items:IntakeEvent\[\],filter:IntakeFilter\)/)
  assert.match(ui,/item=>!\(item\.source==="github"&&githubTicketKinds\.includes\(item\.kind\)\)&&!\(item\.source==="linear"&&linearTicketKinds\.includes\(item\.kind\)\)/)
  assert.match(ui,/role="group" aria-label="外部工单收件箱筛选"/)
  assert.match(ui,/aria-pressed=\{intakeFilter===filter\}/)
  assert.match(ui,/显示 \{visibleIntakeItems\.length\} \/ \{intakeInbox\.items\.length\} 条。/)
  assert.match(ui,/此分类暂无记录。/)
  assert.match(ui,/筛选仅作用于当前返回的记录，不会请求更早事件。/)
  assert.match(ui,/api\("intake_inbox",\{id:undefined\}\)/)
  assert.doesNotMatch(ui,/api\("intake_inbox",\{[^}]*filter/)
})

test("收件箱响应仅允许当前页的最新请求写入状态，切页同步作废旧请求",()=>{
  const refresh=ui.match(/async function refreshIntakeInbox\(isCurrent:[\s\S]*?\n  }/)?.[0]||""
  const effect=ui.match(/useEffect\(\(\)=>\{\n    if\(view!=="新目标"\|\|!index\)return[\s\S]*?\n  \},\[view,index\]\)/)?.[0]||""
  assert.match(ui,/const intakeInboxRequest=useRef\(0\)/)
  assert.match(ui,/const intakeInboxActive=useRef\(false\)/)
  assert.match(refresh,/const request=\+\+intakeInboxRequest\.current/)
  assert.match(refresh,/const current=\(\)=>intakeInboxActive\.current&&request===intakeInboxRequest\.current&&isCurrent\(\)/)
  assert.match(refresh,/if\(current\(\)\)setIntakeInbox\(inbox\)/)
  assert.match(refresh,/if\(current\(\)\)setIntakeInboxError/)
  assert.match(refresh,/if\(current\(\)\)setIntakeInboxLoading\(false\)/)
  assert.match(effect,/intakeInboxActive\.current=true/)
  assert.match(effect,/void refreshIntakeInbox\(\(\)=>active\)/)
  assert.match(effect,/active=false;intakeInboxActive\.current=false;intakeInboxRequest\.current\+\+;setIntakeInboxLoading\(false\);setIntakeInboxError\(""\)/)
  const change=ui.match(/function change\(tab:View,goal=id\)\{[\s\S]*?\n  }/)?.[0]||""
  assert.match(change,/if\(view==="新目标"&&tab!=="新目标"\)\{intakeInboxActive\.current=false;intakeInboxRequest\.current\+\+;setIntakeInboxLoading\(false\);setIntakeInboxError\(""\)\}/)
  assert.ok(change.indexOf("intakeInboxActive.current=false")<change.indexOf("clear()"),"切页时必须在清理与状态提交前同步作废请求")
  assert.match(ui,/onClick=\{\(\)=>void refreshIntakeInbox\(\)\}/)
})
