import test from "node:test"
import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"

const source=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("新目标页独立读取并展示 GitHub Check Run 队列状态",()=>{
  assert.match(source,/api\("check_run_queue_status"/)
  assert.match(source,/void refreshIssueQueue\(\(\)=>active\)[\s\S]*void refreshCheckRunQueue\(\(\)=>active\)/)
  assert.match(source,/GitHub Check Run 队列/)
  assert.match(source,/aria-label="刷新 GitHub Check Run 队列状态"/)
  assert.match(source,/aria-labelledby="gc-check-run-queue-title"/)
  assert.match(source,/checkRunQueue\?\.enabled===false/)
  assert.match(source,/checkRunQueue\?\.enabled===true/)
  assert.match(source,/checkRunQueue\.counts\.pending/)
  assert.match(source,/checkRunQueue\.counts\.processing/)
  assert.match(source,/checkRunQueue\.counts\.processed/)
  assert.match(source,/checkRunQueue\.counts\.failed/)
  assert.match(source,/Webhook Recent Deliveries 中对原始投递执行 Redeliver/)
  assert.match(source,/className="gc-issue-queue-counts"/)
  assert.doesNotMatch(source,/checkRunQueue[^\n]*(?:webhookBody|secret|token)/i)
})

test("新目标页自动读取并展示 Linear Issue 队列状态",()=>{
  assert.match(source,/api\("linear_issue_queue_status"/)
  assert.match(source,/void refreshReviewQueue\(\(\)=>active\)[\s\S]*void refreshLinearIssueQueue\(\(\)=>active\)/)
  assert.match(source,/Linear Issue 队列/)
  assert.match(source,/来源：Linear/)
  assert.match(source,/aria-label="刷新 Linear Issue 队列状态"/)
  assert.match(source,/aria-labelledby="gc-linear-issue-queue-title"/)
  assert.match(source,/linearIssueQueue\?\.enabled===false/)
  assert.match(source,/linearIssueQueue\?\.enabled===true/)
  for(const count of ["pending","processing","processed","failed"]){
    assert.match(source,new RegExp(`linearIssueQueue\\.counts\\.${count}`))
  }
  assert.match(source,/Linear Webhook delivery 页面检查详情并重试/)
  assert.match(source,/className="gc-issue-queue-counts"/)
  assert.doesNotMatch(source,/linearIssueQueue[^\n]*(?:webhookBody|signature|token)/i)
})
