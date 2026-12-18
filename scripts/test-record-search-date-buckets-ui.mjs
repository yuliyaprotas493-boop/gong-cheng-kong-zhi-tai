import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import {bucketOf,dayDiff} from "../src/ui/recordDateBuckets.mjs"

const ui=await readFile(new URL("../src/ui/RecordSearch.tsx",import.meta.url),"utf8")
const now=new Date(2026,11,18,12,0,0)
const records=[
  {id:"today",time:"2026-12-18"},
  {id:"yesterday",time:"2026-12-17"},
  {id:"week-edge",time:"2026-12-12"},
  {id:"earlier",time:"2026-12-11"},
  {id:"future",time:"2026-12-19"},
  {id:"unknown",time:"unrecognized"},
]

test("固定当前日期时，今天、昨天、近七天和更早边界互不混淆",()=>{
  assert.equal(dayDiff("2026-12-18",now),0)
  assert.equal(dayDiff("2026-12-17",now),1)
  assert.equal(dayDiff("2026-12-12",now),6)
  assert.equal(dayDiff("2026-12-11",now),7)
  assert.equal(bucketOf("2026-12-18",now),"today")
  assert.equal(bucketOf("2026-12-17",now),"yesterday")
  assert.equal(bucketOf("2026-12-12",now),"week")
  assert.equal(bucketOf("2026-12-11",now),"earlier")
})

test("晚于今天的未来日期不属于过去日期档，无法解析时间沿用更早归类",()=>{
  assert.equal(dayDiff("2026-12-19",now),-1)
  assert.equal(bucketOf("2026-12-19",now),null)
  assert.equal(bucketOf("unrecognized",now),"earlier")
})

test("日期档计数和过滤共用同一分桶，未来记录不计入今天",()=>{
  const counts={today:0,yesterday:0,week:0,earlier:0}
  for(const record of records){const bucket=bucketOf(record.time,now);if(bucket!==null)counts[bucket]++}
  assert.deepEqual(counts,{today:1,yesterday:1,week:1,earlier:2})
  const today=records.filter(record=>bucketOf(record.time,now)==="today")
  assert.deepEqual(today.map(record=>record.id),["today"])
  assert.match(ui,/const\s+bucket\s*=\s*bucketOf\(it\.time,\s*now\);\s*if\s*\(bucket\s*!==\s*null\)\s*counts\[bucket\]\s*\+=\s*1/)
  assert.match(ui,/return bucketOf\(it\.time,\s*now\)\s*===\s*filter\.bucket/)
  assert.match(ui,/晚于今天的日期不会计入这四档/)
})
