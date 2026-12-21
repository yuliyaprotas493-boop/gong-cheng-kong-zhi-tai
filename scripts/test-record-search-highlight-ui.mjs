import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import {searchHighlightRanges} from "../src/ui/searchHighlightRanges.mjs"

const source=await readFile(new URL("../src/ui/RecordSearch.tsx",import.meta.url),"utf8")

test("Unicode 小写展开后的搜索命中仍映射到正确的原文字符",()=>{
  assert.deepEqual(searchHighlightRanges("İstanbul","s"),[{start:1,end:2}])
  assert.deepEqual(searchHighlightRanges("İstanbul","i"),[{start:0,end:1}])
  assert.deepEqual(searchHighlightRanges("İstanbul","i\u0307"),[{start:0,end:1}])
  assert.deepEqual(searchHighlightRanges("😀İstanbul","S"),[{start:3,end:4}])
})

test("保留大小写不敏感、多次命中及查询两侧空白行为",()=>{
  assert.deepEqual(searchHighlightRanges("Echo echo"," ECHO "),[
    {start:0,end:4},
    {start:5,end:9},
  ])
  assert.deepEqual(searchHighlightRanges("无匹配","x"),[])
})

test("记录搜索组件按映射后的原文范围构造 mark，不再直接用小写偏移切原文",()=>{
  assert.match(source,/import \{ searchHighlightRanges \} from "\.\/searchHighlightRanges\.mjs"/)
  assert.match(source,/const ranges = searchHighlightRanges\(text, query\)/)
  assert.match(source,/text\.slice\(range\.start, range\.end\)/)
})
