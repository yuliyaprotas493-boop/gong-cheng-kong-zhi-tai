import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/ui/RecordSearch.tsx",import.meta.url),"utf8")

test("按收件人命中的结果行展示用户可读的发送方和收件人，并高亮匹配词",()=>{
  assert.match(source,/const\s+sender\s*=\s*displayName\(it\.from\)/)
  assert.match(source,/const\s+recipient\s*=\s*it\.to\s*&&\s*it\.to\s*!==\s*it\.from\s*\?\s*displayName\(it\.to\)\s*:\s*""/)
  assert.match(source,/const\s+name\s*=\s*recipient\s*\?\s*`\$\{sender\} → \$\{recipient\}`\s*:\s*sender/)
  assert.match(source,/highlight\(name,\s*query\)/)
})

test("没有不同收件人的记录保持发送方单独展示，检索仍覆盖 to 字段",()=>{
  assert.match(source,/const\s+recipient\s*=\s*it\.to\s*&&\s*it\.to\s*!==\s*it\.from\s*\?\s*displayName\(it\.to\)\s*:\s*""/)
  assert.match(source,/const\s+name\s*=\s*recipient\s*\?\s*`\$\{sender\} → \$\{recipient\}`\s*:\s*sender/)
  assert.match(source,/const\s+hay\s*=\s*`\$\{displayName\(it\.from\)\} \$\{it\.from\} \$\{it\.to \?\? ""\}/)
  assert.match(source,/it\.to \? displayName\(it\.to\) : ""/)
})
