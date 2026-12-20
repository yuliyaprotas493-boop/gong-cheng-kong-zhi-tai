import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"

const app = await readFile(new URL("../src/App.tsx", import.meta.url), "utf8")
const start = app.indexOf("function QueueStrip() {")
const end = app.indexOf("\nfunction ChatHome(", start)
assert.ok(start >= 0 && end > start, "QueueStrip and ChatHome should remain in App.tsx")
const queueStrip = app.slice(start, end)

test("加载中与读取失败不会被当作成功空队列隐藏", () => {
  assert.match(queueStrip, /if \(queueQ\.isSuccess && entries\.length === 0 && !open\) return null;/)
  assert.match(queueStrip, /const summary = queueQ\.data[\s\S]*?: queueQ\.isFetching[\s\S]*?"读取中…"[\s\S]*?: queueQ\.isError[\s\S]*?"读取失败"/)
  assert.match(queueStrip, /<p role="status"[^>]*>正在读取消息队列…<\/p>/)
  assert.match(queueStrip, /<p role="alert"[^>]*>消息队列读取失败，无法确认当前状态。<\/p>/)
})

test("失败状态可手动重试，后台刷新失败时保留最近一次数据", () => {
  assert.equal((queueStrip.match(/onClick=\{retryRead\}/g) ?? []).length, 2)
  assert.match(queueStrip, /更新失败，以下为最近一次读取的队列状态。/)
  // 21批丢焦修复：重试钮不 disabled（焦点不落 BODY），aria-busy + 同步守卫防连点
  assert.equal((queueStrip.match(/aria-busy=\{queueQ\.isFetching \|\| undefined\}/g) ?? []).length, 2)
  assert.doesNotMatch(queueStrip, /disabled=\{queueQ\.isFetching\}/)
  assert.match(queueStrip, /retryReadInFlight\.current \|\| queueQ\.isFetching/)
  assert.match(queueStrip, /queueSummaryRef\.current\?\.focus/)
})

test("成功空队列仍默认折叠，用户已打开时显示明确空状态", () => {
  assert.match(queueStrip, /if \(queueQ\.isSuccess && entries\.length === 0 && !open\) return null;/)
  assert.match(queueStrip, /latest\.length === 0 \? <p className="py-4 text-sm text-\[var\(--dim\)\]">暂无消息队列记录。<\/p>/)
})

test("加载与重试控件保留易触摸尺寸，首页入口适配全宽布局", () => {
  assert.equal((queueStrip.match(/min-h-\[44px\][^>]*>重试读取<\/button>/g) ?? []).length, 2)
  assert.match(app, /function HomePageRow\(\{title, value, onClick\}[\s\S]*?width:"100%", minHeight:52/)
})
