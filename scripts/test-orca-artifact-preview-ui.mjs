import test from "node:test"
import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import React from "react"
import {renderToStaticMarkup} from "react-dom/server"
import {TEXT_PREVIEW_EXTENSIONS,canPreviewText,textPreview} from "../src/artifactPreview.mjs"
import artifactPolicy from "../shared/orca-artifact-policy.json" with { type: "json" }

const source=await readFile(new URL("../src/GoalControls.tsx",import.meta.url),"utf8")
const required=["log","json","csv","yaml","yml","toml","xml","html","css","js","jsx","ts","tsx","py","go","rs","sh","sql","java","kt","swift","rb","php","vue","svelte","cs","scala","pl","r","m","env","conf","properties","gradle","diff","patch"]

test("仅明确 allowlist 和原有 Markdown/TXT 可请求在线预览",()=>{
  for(const ext of required)assert.ok(TEXT_PREVIEW_EXTENSIONS.has(ext),`missing .${ext}`)
  assert.deepEqual([...TEXT_PREVIEW_EXTENSIONS].sort(),[...required,"md","txt"].sort())
  assert.deepEqual([...TEXT_PREVIEW_EXTENSIONS].sort(),[...artifactPolicy.textPreviewExtensions].sort())
  assert.equal(canPreviewText("change.PATCH"),true)
  assert.equal(canPreviewText("notes.md"),true)
  assert.equal(canPreviewText("notes.txt"),true)
  for(const name of ["image.png","archive.zip","document.pdf","unknown.bin","no-extension"])assert.equal(canPreviewText(name),false,name)
  assert.match(source,/canPreviewText\(f\.name\)/)
})

test("源码与 HTML 作为普通文本展示，Markdown 仍走既有 MarkdownText",()=>{
  assert.match(source,/<pre className="gc-artifact-text">\{preview\.text\}<\/pre>/)
  assert.match(source,/<MarkdownText text=\{preview\.text\|\|""\}\/>/)
  assert.match(source,/kind:ext==="md"\?"markdown":"text"/)
  assert.doesNotMatch(source,/iframe|dangerouslySetInnerHTML/)
  const markup=renderToStaticMarkup(React.createElement("pre",null,"<script>alert(1)</script> & raw"))
  assert.equal(markup,"<pre>&lt;script&gt;alert(1)&lt;/script&gt; &amp; raw</pre>")
})

test("文本预览最多截取 64 KiB，并保留截断状态",()=>{
  const data=new Uint8Array(65537).fill(97)
  const result=textPreview(data)
  assert.equal(result.text.length,65536)
  assert.equal(result.truncated,true)
  assert.match(source,/在线预览限前 64 KiB；下载文件可查看完整内容。/)
})

test("完整文件仍逐块核验主机摘要并做浏览器 SHA-256，下载上限不变",()=>{
  assert.match(source,/r\.sha256!==f\.sha256/)
  assert.match(source,/r\.size>8388608/)
  assert.match(source,/crypto\.subtle\.digest\("SHA-256",await blob\.arrayBuffer\(\)\)/)
  assert.match(source,/if\(hash!==f\.sha256\)throw Error\("校验未通过，请重新获取。"\)/)
})
