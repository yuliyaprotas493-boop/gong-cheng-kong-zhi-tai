import test from "node:test"
import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import React from "react"
import {renderToStaticMarkup} from "react-dom/server"

const source=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")

test("待启用提案的来源文本仅由用户按需请求并可收起",()=>{
  assert.match(source,/api\("proposal_source",\{request,id:undefined\}\)/)
  assert.match(source,/查看提案来源文本/)
  assert.match(source,/隐藏来源文本/)
  assert.match(source,/aria-expanded=\{proposalSource\?\.request===p\.request&&proposalSource\.open\}/)
  assert.match(source,/proposalSource\?\.request===p\.request&&proposalSource\.open/)
})

test("来源文本以普通文本呈现，不执行 Markdown 或 HTML",()=>{
  assert.match(source,/<pre>\{proposalSource\.text\}<\/pre>/)
  assert.doesNotMatch(source,/dangerouslySetInnerHTML/)
  const value="<script>alert(1)</script> & external text"
  assert.equal(renderToStaticMarkup(React.createElement("pre",null,value)),
    "<pre>&lt;script&gt;alert(1)&lt;/script&gt; &amp; external text</pre>")
  assert.match(source,/不包含 Webhook 原始 JSON、附件或席位上下文文件/)
})

test("超过 16 KiB 时显示准确字节数和截断说明",()=>{
  assert.match(source,/前 16 KiB/)
  assert.match(source,/proposalSource\.bytes\.toLocaleString\("zh-CN"\)/)
  assert.match(source,/已在 UTF-8 字符边界截断/)
})
