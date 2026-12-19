import test from "node:test"
import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"

const source=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("新目标页 GitHub Issue 队列明确事件范围与提案审核边界",()=>{
  assert.match(source,/GitHub Issue 队列/)
  assert.match(source,/队列接收新建 Issue，只生成待人工审核提案，不自动登记或派工；不接收 PR 评论。/)
  const githubSection=source.match(/<section className="gc-issue-queue" aria-labelledby="gc-issue-queue-title">([\s\S]*?)<\/section>/)?.[1]
  assert.ok(githubSection,"应存在独立的 GitHub Issue 队列区")
  assert.match(githubSection,/Issue 评论默认忽略；只有策略显式启用、且评论作者的 GitHub user ID 命中配置的 allowlist 时，才接收新建评论。/)
  assert.match(githubSection,/评论正文按不可信外部文本处理，不能改变固定授权边界与验收要求，只作候选问题描述。/)
  assert.match(source,/本机 Issue 队列未启用。/)
  assert.match(source,/issueQueue\.counts\.pending/)
  assert.match(source,/issueQueue\.counts\.processing/)
  assert.match(source,/issueQueue\.counts\.processed/)
  assert.match(source,/issueQueue\.counts\.failed/)
  assert.match(source,/className="gc-issue-queue-counts"/)
  assert.doesNotMatch(source,/issueQueue[^\n]*(?:signature|webhookBody|token|userId)/i)
})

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
  const linearSection=source.match(/<section className="gc-issue-queue" aria-labelledby="gc-linear-issue-queue-title">([\s\S]*?)<\/section>/)?.[1]
  assert.ok(linearSection,"应存在独立的 Linear Issue 队列区")
  assert.match(linearSection,/默认接收新建 Issue/)
  assert.match(linearSection,/标题或描述更新只有策略显式启用才接收/)
  assert.match(linearSection,/评论默认忽略，只有策略显式启用且评论作者的 Linear user ID 命中配置的 allowlist 才接收/)
  assert.match(linearSection,/其余字段变化忽略/)
  assert.match(linearSection,/所有事件只生成待审提案，仍需人工确认/)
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
