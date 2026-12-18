import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import {bucketOf,dayDiff,msUntilNextLocalMidnight} from "../src/ui/recordDateBuckets.mjs"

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

test("23:59:59.500 到下一本地日界恰为 500 毫秒",()=>{
  assert.equal(msUntilNextLocalMidnight(new Date(2026,11,18,23,59,59,500)),500)
})

test("跨月和跨年日界后，今天/昨天分桶随本地日期更新",()=>{
  const monthEdge=new Date(2026,3,30,23,59,59,500)
  const monthNext=new Date(monthEdge.getFullYear(),monthEdge.getMonth(),monthEdge.getDate()+1)
  assert.equal(msUntilNextLocalMidnight(monthEdge),500)
  assert.equal(bucketOf("2026-04-30",monthEdge),"today")
  assert.equal(bucketOf("2026-04-30",monthNext),"yesterday")
  assert.equal(bucketOf("2026-05-01",monthNext),"today")
  const yearEdge=new Date(2026,11,31,23,59,59,500)
  const yearNext=new Date(yearEdge.getFullYear(),yearEdge.getMonth(),yearEdge.getDate()+1)
  assert.equal(msUntilNextLocalMidnight(yearEdge),500)
  assert.equal(bucketOf("2026-12-31",yearEdge),"today")
  assert.equal(bucketOf("2026-12-31",yearNext),"yesterday")
  assert.equal(bucketOf("2027-01-01",yearNext),"today")
})

test("RecordSearch 安排下一本地午夜刷新并在卸载时清除 timer 与监听器",()=>{
  assert.match(ui,/useState\(\(\)\s*=>\s*new Date\(\)\)/)
  assert.match(ui,/setTimeout\([\s\S]*?msUntilNextLocalMidnight\(new Date\(\)\)/)
  assert.match(ui,/setNow\(new Date\(\)\);\s*scheduleMidnight\(\);/)
  assert.match(ui,/addEventListener\("focus",\s*refreshOnReturn\)/)
  assert.match(ui,/addEventListener\("visibilitychange",\s*refreshOnReturn\)/)
  assert.match(ui,/clearTimeout\(timer\)/)
  assert.match(ui,/removeEventListener\("focus",\s*refreshOnReturn\)/)
  assert.match(ui,/removeEventListener\("visibilitychange",\s*refreshOnReturn\)/)
})

test("夏令时短日与长日仍按下一本地日界调度",()=>{
  const originalTimezone=process.env.TZ
  process.env.TZ="America/New_York"
  try{
    const springForward=new Date(2026,2,8,0,0,0)
    const fallBack=new Date(2026,10,1,0,0,0)
    assert.equal(msUntilNextLocalMidnight(springForward),23*60*60*1000)
    assert.equal(msUntilNextLocalMidnight(fallBack),25*60*60*1000)
  }finally{
    if(originalTimezone===undefined)delete process.env.TZ
    else process.env.TZ=originalTimezone
  }
})
