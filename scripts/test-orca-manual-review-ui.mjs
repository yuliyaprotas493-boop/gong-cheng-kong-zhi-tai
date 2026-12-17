import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import React from "react"
import {renderToStaticMarkup} from "react-dom/server"

const ui=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("待审输出按需读取，并将步骤、版本和摘要绑定到两个动作",()=>{
  assert.match(ui,/s\.reviewPending&&<section className="gc-manual-review"/)
  assert.match(ui,/>查看待审输出<\/button>/)
  assert.match(ui,/api\("review_artifact",\{step:step\.key,revision:step\.reviewRevision,digest:step\.reviewDigest\}\)/)
  assert.match(ui,/api\("review_step",\{step:step\.key,revision:artifact\.revision,digest:artifact\.digest,reviewer,decision,evidence\}\)/)
  assert.match(ui,/artifact\.goalId!==id/)
  assert.match(ui,/reviewArtifact\?\.goalId===id/)
  assert.match(ui,/if\(!sameArtifact\)setReviewEvidence\(current=>\(\{\.\.\.current,\[step\.key\]:""\}\)\)/)
  assert.match(ui,/artifact\.step!==step\.key\|\|artifact\.revision!==step\.reviewRevision\|\|artifact\.digest!==step\.reviewDigest/)
  assert.match(ui,/step\.reviewRevision!==artifact\.revision\|\|step\.reviewDigest!==artifact\.digest/)
  assert.match(ui,/step=>step\.key===current\.step&&step\.reviewPending&&step\.reviewRevision===current\.revision&&step\.reviewDigest===current\.digest/)
  assert.match(ui,/function reviewArtifactFor[\s\S]*setReviewArtifact\(undefined\)[\s\S]*run\(/)
  assert.match(ui,/待审步骤或授权可能已变化；当前输出已作废，进度已刷新，请重新查看。/)
})

test("输出作为转义纯文本放入 pre，不解释 Markdown 或 HTML",()=>{
  assert.match(ui,/<pre>\{reviewArtifact\.output\}<\/pre>/)
  assert.doesNotMatch(ui,/dangerouslySetInnerHTML/)
  const output="<script>alert(1)</script> **plain text** & text"
  assert.equal(renderToStaticMarkup(React.createElement("pre",null,output)),"<pre>&lt;script&gt;alert(1)&lt;/script&gt; **plain text** &amp; text</pre>")
})

test("两种结论均需说明仅写回执且不推进，并刷新而不调用 advance",()=>{
  assert.match(ui,/确认记录「\$\{verdict\}」？这会写入人工审查回执；不会派发、推进或启动后续工作。/)
  assert.match(ui,/submitManualReview\(s,"approve"\)/)
  assert.match(ui,/submitManualReview\(s,"reject"\)/)
  assert.match(ui,/await refresh\("进度"\)[\s\S]*say\(decision===\"approve\"\?"已记录人工通过回执/)
  assert.match(ui,/state!=="review_recorded"&&result\.state!=="review_rejected"/)
  const submit=ui.slice(ui.indexOf("function submitManualReview"),ui.indexOf("async function refreshSchedules"))
  assert.doesNotMatch(submit,/api\("advance"/)
})

test("审查需要可选席位和非空、最多 16 KiB UTF-8 的依据",()=>{
  assert.match(ui,/当前没有可用的独立审查席位/)
  assert.match(ui,/reviewArtifact\.reviewers\.map\(seat=><option key=\{seat\.id\} value=\{seat\.id\}>\{seat\.label\}<\/option>\)/)
  assert.doesNotMatch(ui,/>\{seat\.id\}<\/option>/)
  assert.match(ui,/!reviewer\|\|!artifact\.reviewers\.some\(seat=>seat\.id===reviewer\)/)
  assert.match(ui,/!evidence\.trim\(\)\|\|new TextEncoder\(\)\.encode\(evidence\)\.length>16384/)
  assert.match(ui,/if\(new TextEncoder\(\)\.encode\(next\)\.length<=16384\)/)
  assert.match(ui,/disabled=\{!reviewEvidence\[s\.key\]\?\.trim\(\)\}/)
  assert.match(ui,/reviewers\.map\(seat=>/)
})
