import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const source=await readFile(new URL("../src/dsh/components/commsPanel.tsx",import.meta.url),"utf8")
const channelsAt=source.indexOf("const channels = useMemo(() => channelsOf(scoped, props.anchorId)")
const reconcileAt=source.indexOf("useEffect(() => {\n    if (channelKey === null",channelsAt)
const activeAt=source.indexOf("const activeChannel =",channelsAt)
const reconcile=source.slice(reconcileAt,activeAt)

test("频道选择失效时清空选择并关闭旧行详情",()=>{
  assert.ok(channelsAt >= 0 && reconcileAt > channelsAt && activeAt > reconcileAt)
  assert.match(reconcile,/if \(channelKey === null \|\| channels\.some\(channel => channel\.key === channelKey\)\) return/)
  assert.match(reconcile,/setChannelKey\(null\)/)
  assert.match(reconcile,/setOpenKey\(null\)/)
  assert.match(reconcile,/\}, \[channelKey, channels\]\)/)
})

test("频道数据更新但所选 key 仍存在时保留选择",()=>{
  assert.match(reconcile,/channels\.some\(channel => channel\.key === channelKey\)\) return/)
  assert.doesNotMatch(reconcile,/setChannelKey\(current/)
})
