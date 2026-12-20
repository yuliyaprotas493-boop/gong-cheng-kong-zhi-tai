import assert from "node:assert/strict"
import {readFile} from "node:fs/promises"
import test from "node:test"
import {heartbeatAgeLabel, heartbeatReasonLabel, heartbeatSummaryView, HEARTBEAT_MAX_AGE_MS}
  from "../src/heartbeatSummary.ts"

// 加速学习28 守卫：心跳投影 snapshot-loop-public.json 前端读取方。
// 纯函数真跑（正常/degraded/stale/缺字段/坏形状/年龄）+ 接线
// 源码守卫（第二波延后、schema 校验、抛错三态、总览挂载、
// 触控 44px、无 dangerouslySetInnerHTML）。
const NOW = Date.parse("2026-12-20T02:30:00Z")
const okDoc = (over = {}) => ({
  schema: "snapshot-loop-public/v1",
  generatedAt: "2026-12-20T02:29:30Z",
  state: "ok", reasons: [],
  stale: false, consecutiveFailures: 0,
  degradedCounts: {total: 0, byType: {}},
  readFailedProviders: [],
  ...over,
})
const lines = (v) => v.lines.join("\n")

test("正常：ok 显 state/年龄/stale/连续失败/degradedCounts/reasons", () => {
  const v = heartbeatSummaryView(okDoc({
    degradedCounts: {total: 3, byType: {"snapshot_loop:ValueError": 3}},
  }), NOW)
  assert.equal(v.tone, "ok")
  assert.match(lines(v), /state：ok/)
  assert.match(lines(v), /约 30 秒前/)
  assert.match(lines(v), /stale：否/)
  assert.match(lines(v), /consecutiveFailures：0/)
  assert.match(lines(v), /degradedCounts\.total：3/)
  assert.match(lines(v), /snapshot_loop:ValueError=3/)
  assert.match(lines(v), /reasons：无/)
})

test("degraded：降级明标 unknown，reasons 照显，不报正常", () => {
  const v = heartbeatSummaryView(okDoc({
    state: "degraded", reasons: ["心跳源缺失, 投影未知不编数"],
    stale: null, consecutiveFailures: null,
    degradedCounts: {total: null, byType: {}},
  }), NOW)
  assert.equal(v.tone, "unknown")
  assert.match(v.title, /降级/)
  assert.match(lines(v), /reasons：心跳源缺失/)
  assert.match(lines(v), /consecutiveFailures：未知（字段缺失，不按 0 算）/)
  assert.match(lines(v), /degradedCounts：未知（字段缺失，不按 0 算）/)
  assert.doesNotMatch(lines(v), /total：0/)
})

test("stale/连续失败：alert 明标，数值照显", () => {
  const v = heartbeatSummaryView(okDoc({stale: true, consecutiveFailures: 2}), NOW)
  assert.equal(v.tone, "alert")
  assert.match(v.title, /stale/)
  assert.match(v.title, /连续失败 2 次/)
  assert.match(lines(v), /stale：是/)
  const v2 = heartbeatSummaryView(okDoc({consecutiveFailures: 1}), NOW)
  assert.equal(v2.tone, "alert")
})

test("缺字段：degradedCounts/stale/连续失败缺失明标未知不按 0/正常", () => {
  const d = okDoc(); delete d.degradedCounts; delete d.stale
  delete d.consecutiveFailures
  const v = heartbeatSummaryView(d, NOW)
  assert.equal(v.tone, "unknown")
  assert.match(v.title, /部分未知/)
  assert.match(lines(v), /degradedCounts：未知/)
  assert.match(lines(v), /stale：未知/)
  assert.doesNotMatch(lines(v), /consecutiveFailures：0/)
  // byType 缺失而 total 在场：total 照显、分类未知
  const v2 = heartbeatSummaryView(okDoc({degradedCounts: {total: 5}}), NOW)
  assert.equal(v2.tone, "unknown")
  assert.match(lines(v2), /total：5；byType 分类未知/)
})

test("坏形状：schema/state/reasons/类型/对账矛盾整卡 unknown 无假数", () => {
  const bads = [
    null, [], "x",
    okDoc({schema: "snapshot-loop/v1"}),
    okDoc({state: "green"}),
    okDoc({reasons: "无"}),
    okDoc({reasons: [1]}),
    okDoc({state: "ok", reasons: ["有因却报 ok"]}),
    okDoc({state: "degraded", reasons: []}),
    okDoc({generatedAt: "不是时间"}),
    okDoc({generatedAt: undefined}),
    okDoc({consecutiveFailures: "0"}),
    okDoc({consecutiveFailures: -1}),
    okDoc({consecutiveFailures: 1.5}),
    okDoc({stale: "false"}),
    okDoc({degradedCounts: []}),
    okDoc({degradedCounts: {total: -1, byType: {}}}),
    okDoc({degradedCounts: {total: 1, byType: {"a:b": -1}}}),
    okDoc({degradedCounts: {total: 1, byType: {"a:b": 2}}}),
    okDoc({degradedCounts: {total: 3, byType: {"a:b": 1}}}),
    okDoc({degradedCounts: {total: 1, byType: {"/home/x:y": 1}}}),
  ]
  for (const d of bads) {
    const v = heartbeatSummaryView(d, NOW)
    assert.equal(v.tone, "unknown", JSON.stringify(d))
    assert.equal(v.lines.length, 0, JSON.stringify(d))
    assert.match(v.title, /读不到|未知/)
  }
  // degraded 且 byType 合计<total（含未回显键）合法，只认 total
  const v = heartbeatSummaryView(okDoc({
    state: "degraded", reasons: ["degradedCounts byType 和与 total 不一致"],
    degradedCounts: {total: 3, byType: {"a:b": 1}},
  }), NOW)
  assert.equal(v.tone, "unknown")
  assert.match(lines(v), /只认 total/)
})

test("加速学习29：byType 键对齐生产者严正则，裸token/XSS/路径键整卡unknown不回显", () => {
  const badKeys = [
    "Ab3dEf6hIjKlMnOpQrSt", // 裸 token 形（无冒号段）
    "<img src=x onerror=alert(1)>",
    "snapshot_loop:ValueError:logfail:extra:more", // 4 冒号段超生产者上限
    "9site:ValueError", // 数字起头
    "site:1234567", // 行号段超 6 位
    "a".repeat(33) + ":ValueError", // 段超 32
    "site:", ":ValueError", "site:Value Error",
  ]
  for (const k of badKeys) {
    const v = heartbeatSummaryView(okDoc({
      degradedCounts: {total: 1, byType: {[k]: 1}},
    }), NOW)
    assert.equal(v.tone, "unknown", k)
    assert.equal(v.lines.length, 0, k)
    assert.doesNotMatch(v.detail + v.title, /onerror|Ab3dEf6h/)
  }
  // 生产者合规键照显（含行号段与 logfail 段）
  const ok = heartbeatSummaryView(okDoc({
    degradedCounts: {total: 2, byType: {"snapshot_loop:123:ValueError": 1, "publish_web:OSError:logfail": 1}},
  }), NOW)
  assert.equal(ok.tone, "ok")
  assert.match(lines(ok), /snapshot_loop:123:ValueError=1/)
})

test("加速学习29：reasons 疑似未脱敏串遮蔽不回显，正常原因照显", () => {
  const dirty = [
    "读取 /home/someone/secret.txt 失败",
    "C:\\Users\\someone\\key.txt 读取失败",
    "\\\\server\\share\\key 读取失败",
    "~/workspace/key 读取失败",
    "../outside/key 读取失败",
    "Authorization: Bearer example-token-1234567890",
    "token=abcdefgh12345678 已失效",
    "上游 https://user:pass1234@example.com/x 失败",
    "含控制符\u0001原因",
  ]
  for (const r of dirty) {
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
    const v = heartbeatSummaryView(okDoc({
      state: "degraded", reasons: [r, "心跳源缺失, 投影未知不编数"],
    }), NOW)
    assert.equal(v.tone, "unknown")
    assert.match(lines(v), /含疑似未脱敏内容，前端不回显/)
    assert.match(lines(v), /reasons：心跳源缺失/)
    assert.doesNotMatch(lines(v), /someone|abcdefgh|pass1234/)
  }
  // 正常原因（含斜杠 schema 名、冒号中文）不误伤
  assert.equal(heartbeatReasonLabel("snapshot-loop-public/v1 投影过期: stale"),
    "snapshot-loop-public/v1 投影过期: stale")
})

test("加速学习29返工：token形段/裸key段键整卡unknown，路径与凭据变体遮蔽，正常句照显", () => {
  // 封驳项1：加 :ValueError 后缀绕不过 token-like/裸 key 段
  const badKeys = [
    "Ab3dEf6hIjKlMnOp:ValueError", "site:Ab3dEf6hIjKlMnOpQr",
    "sk-fake-abcdefgh12345678:ValueError", "ghp_fake-abcdefgh12345678:ValueError",
    "github_pat_fake-abcdefgh12345678:ValueError", "gho_fake-abcdefgh12345678:ValueError",
  ]
  for (const k of badKeys) {
    const v = heartbeatSummaryView(okDoc({
      degradedCounts: {total: 1, byType: {[k]: 1}},
    }), NOW)
    assert.equal(v.tone, "unknown", k)
    assert.equal(v.lines.length, 0, k)
    assert.doesNotMatch(v.detail + v.title, /Ab3dEf6h|abcdefgh12345678/)
  }
  // 封驳项2/3：冒号/等号/全角括号紧贴路径、根目录全集、
  // Windows 正斜杠、凭据键值全集、裸 Basic、≥32 位 hex
  const dirty = [
    "路径:/home/someone/key.txt 失败",
    "path=/home/someone/key.txt 失败",
    "（/home/someone/key.txt）读取失败",
    "失败:../outside/key",
    "读取 /data/app/key.txt 失败",
    "读取 /private/etc/key.txt 失败",
    "读取 /usr/local/share/key.txt 失败",
    "C:/Users/someone/key.txt 读取失败",
    "access_token=abcdefgh12345678 已失效",
    "refresh_token: abcdefgh12345678 已失效",
    "client_secret=abcdefgh12345678 已失效",
    "pwd=abcdefgh12345678 已失效",
    "session=abcdefgh12345678 已失效",
    "session：abcdefgh12345678 已失效",
    "private_key=abcdefgh12345678 已失效",
    "id_token=abcdefgh12345678 已失效",
    "auth=abcdefgh12345678 已失效",
    "credential=abcdefgh12345678 已失效",
    "上游 Basic dXNlcjpwYXNzMTIzNA== 拒绝",
    "指纹 0123456789abcdef0123456789abcdef 不符",
    "上游 //user:pass1234@example.com/x 失败",
    // 复审 conditional：scheme 形仅用户名 userinfo（token 形
    // 同）生产者打码，前端同遮蔽，不要求 user:pass 冒号
    "上游 https://someuser@host/path 失败",
    "上游 https://abcdefgh12345678@host/x 失败",
    "cookie: session=abcdefgh12345678",
    "Authorization Bearer fake-abcdefgh12345678",
  ]
  for (const r of dirty) {
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  }
  // 附带误伤修复：正常句照显
  for (const r of [
    "authorization failed, 心跳源拒绝",
    "cookie 校验失败",
    "Basic setup 未完成, 投影未知",
    "session 过期, 重新登录",
    "auth 服务不可达",
    // @ 在路径段/带端口无 userinfo：生产者照显，前端同照显
    // 不误伤（协议相对仅用户名形学习30 起遮蔽，见下例）
    "https://host/@user 正常",
    "https://host:8080/path 正常",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习30：协议相对仅用户名/相对敏感段/AKIA/URL编码遮蔽，正常句照显", () => {
  const dirty = [
    "上游 //someuser@host/x 失败",
    "上游 //abcdefgh12345678@host/x 失败",
    "读 ./secret/key 失败",
    "读 workspace/secret/key 失败",
    "读 secret/key 失败",
    "读 config/credentials.json 失败",
    "读 ./config/api_key.json 失败",
    "读 ./.env 失败",
    "读 ./id_rsa 失败",
    "读 config/password.txt 失败",
    "key AKIAIOSFODNN7EXAMPLE 失效",
    "key ASIAIOSFODNN7EXAMPLE 失效",
    "读 %2Fhome%2Fsomeone%2Fkey 失败",
    "上游 https%3A%2F%2Fsomeuser%40host%2Fx 失败",
    "token%3Dabc12345678 失效",
    "读 ./secret%2Fkey 失败",
    "读 %252Fhome%252Fsomeone%252Fkey 失败",
    "key %41KIAIOSFODNN7EXAMPLE 失效",
    // 返工（刑部 conditional）：协议相对三斜杠以上对齐生产者
    // /{2,}，编码形经 decodedSensitive 复用同正则同遮蔽
    "上游 ///someuser@host/x 失败",
    "上游 ////someuser@host 失败",
    "上游 %2F%2F%2Fsomeuser%40host 失败",
    // 返工全量自查同类：UNC 无尾反斜杠形生产者遮、前端原照显
    "\\\\someuser@host 失败",
    "%5C%5Csomeuser%40host 失败",
    // 返工2（刑部复核 conditional）：非标准分隔符 scheme
    // 单/零斜杠 userinfo 与敏感段间多斜杠，编码形同遮蔽
    "上游 https:/someuser:fakepass@host/x 失败",
    "上游 https:someuser@host 失败",
    "上游 https%3A%2Fsomeuser%40host 失败",
    "上游 https%3Asomeuser%40host 失败",
    "读 secret//key 失败",
    "读 secret///key 失败",
    "读 config//credentials.json 失败",
    "读 secret\\/key 失败",
    "读 secret%2F%2Fkey 失败",
    // 返工2 全量自查同类：段间多斜杠前置段/上跳形、scheme
    // 单反斜杠 userinfo、引号内双斜杠根（生产者遮前端原照显）
    "读 a//secret/key 失败",
    "读 ..//secret/key 失败",
    "上游 https:\\someuser@host 失败",
    "读 \"//home/user/key\" 失败",
    "读 %22%2F%2Fhome%2Fuser%2Fkey%22 失败",
    // 返工3（刑部终复核 conditional）：正反混合斜杠分隔符
    // scheme/协议相对/引号内混合根，编码形同遮蔽；同类另修
    // 引号内单分隔混合根与内嵌根对齐生产者整段剥
    "上游 https:/\\/someuser@host 失败",
    "上游 https:\\/someuser@host 失败",
    "上游 /\\/someuser@host 失败",
    "上游 \\/\\/someuser@host 失败",
    "上游 https%3A%2F%5Csomeuser%40host 失败",
    "读 \"//home\\user\\file.txt\" 失败",
    "读 \"/\\home/user/file.txt\" 失败",
    "上游 https:\\\\/someuser@host 失败",
    "读 \"/home\\user/file.txt\" 失败",
    "读 \"a/home/user/file.txt\" 失败",
  ]
  for (const r of dirty)
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "//host/path 正常", "//host/@user 正常", "//host?x=@y 正常",
    "//cdn.example.com/lib.js 正常", "// note @alice",
    "https://host/@user 正常", "https://host:8080/path 正常",
    "./README.md 正常", "backend/data/x.json 正常",
    "docs/keyboard.md 正常", "monkey/tokenizer.md 正常",
    "secretary/notes.md 正常", "docs/password/policy.md 正常",
    "config/.env.example 正常", "./id_rsa.pub 正常",
    "authorization failed", "cookie 校验失败",
    "https%3A%2F%2Fhost%2F%40user 正常", "path%2Fto%2Ffile 正常",
    "authorization%20failed", "AKIA123 太短照显",
    "akiaiosfodnn7example 小写照显",
    // 返工防改宽误伤：三斜杠无 userinfo、@ 在路径段、编码正常形
    "///host/path 正常", "///host/@user 正常",
    "///path/mail@x 正常", "%2F%2F%2Fhost%2Fpath 正常",
    // 返工2 防改宽误伤：scheme 后普通文本/无 @、时间/比例冒号、
    // 普通相对路径双斜杠非敏感段照显；刑部裁定不阻断形
    // //secret/key、//home/user/key、a//user@host 保持照显锁口径
    "https:host/path 正常", "https:/host/path 正常",
    "https: 正常说明 @alice", "时间 12:30:45 正常",
    "比例 3:2 正常", "ratio:3/2 正常",
    "docs//keyboard.md 正常", "backend//data/x.json 正常",
    "//secret/key 正常", "//home/user/key 正常",
    "a//someuser@host 正常", "https://host/secret/key 正常",
    "config//.env.example 正常", "docs//password/policy.md 正常",
    "读 \"//host/path\" 正常", "读 \"//secret/key\" 正常",
    "\\\\ 正常",
    // 返工3 防改宽误伤：混合分隔无 @/路径内 a\\/ 形/引号内
    // 根后无分隔/普通反斜杠文本/@ 在反斜杠后路径段形照显
    "https:\\host/path 正常", "\\/host/path 正常",
    "a\\/someuser@host 正常", "a\\/\\someuser@host 正常",
    "读 \"//home\" 正常", "普通反斜杠 a\\b 文本正常",
    "上游 https://some\\user@host 正常",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习31：observe六形根路径/tilde/混合UNC遮蔽，正常句照显", () => {
  const dirty = [
    "读 \\home\\user\\file.txt 失败",
    "读 \\Users\\someuser\\file.txt 失败",
    "读 /home\\user/file.txt 失败",
    "读 /tmp\\file.txt 失败",
    "读 \\tmp\\file.txt 失败",
    "读 \\var\\log\\file.txt 失败",
    "读 \\/home\\user\\file.txt 失败",
    "读 /\\home\\user\\file.txt 失败",
    "读 %5Chome%5Cuser%5Cfile.txt 失败",
    "读 %2Fhome%5Cuser%5Cfile.txt 失败",
    "读 ~\\user\\file.txt 失败",
    "读 \"~\\user\\file.txt\" 失败",
    "读 ~someuser\\file.txt 失败",
    "读 ~someuser 失败",
    "读 %7E%5Cuser%5Cfile.txt 失败",
    "读 \\/server\\share\\file.txt 失败",
    "读 /\\server\\share\\file.txt 失败",
    "读 \\/server\\share/file.txt 失败",
    "读 \\/server\\my share\\file.txt 失败",
    "读 %5C%2Fserver%5Cshare%5Cfile.txt 失败",
    // 同类另修：前端既有 ../ 分支分隔扩 ..[/\\]
    "读 ..\\outside\\file.txt 失败",
  ]
  for (const r of dirty)
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "\\/host\\path 正常", "/\\host\\path 正常", "\\/host/path 正常",
    "//host/path 正常", "//home/user/key 正常", "//secret/key 正常",
    "a\\b 正常", "\\\\ 表示反斜杠",
    "\\tmp 正常", "\\home 正常", "\\/home 正常",
    "\"home/user/file.txt\" 正常", "a/home/user/file.txt 正常",
    "a\\home\\user\\file.txt 正常",
    "~30 秒正常", "1~2 正常",
    "https://host/@user 正常", "authorization failed",
    "cookie 校验失败",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习32：31残余/explore双端对齐遮蔽，正常句照显", () => {
  const dirty = [
    "读 ..\\outside\\file.txt 失败",
    "读 ../outside/file.txt 失败",
    "读 .\\home\\someuser\\file.txt 失败",
    "读 ./home/" + "someuser/file.txt 失败",
    "读 .\\Users\\someuser\\file.txt 失败",
    "读 -/home/" + "someuser/file.txt 失败",
    "读 --/home/" + "someuser/file.txt 失败",
    "读 -/Users/" + "someuser/file.txt 失败",
    "读 //home\\someuser\\file.txt 失败",
    "读 //tmp\\file.txt 失败",
    "读 ///home\\someuser\\file.txt 失败",
    "读 \\/server/share\\file.txt 失败",
    "读 /\\server/share\\file.txt 失败",
    "读 \\/server/my share\\file.txt 失败",
    "读 \\HOME\\someuser\\file.txt 失败",
    "读 /HOME/someuser/file.txt 失败",
    "读 /HoMe/someuser/file.txt 失败",
    "读 \\VAR\\log\\file.txt 失败",
    "读 \"/HOME/someuser/file.txt\" 失败",
    "读 ~30/path 失败",
    "读 ~30\\path 失败",
    "读 /home 失败",
    "读 /Users 失败",
    "读 /home\\\\ 失败",
    "读 \\home\\\\ 失败",
    "读 \\/home\\ 失败",
    "读 %2E%2E%5Coutside%5Cfile.txt 失败",
    "读 %2E%5Chome%5Csomeuser%5Cfile.txt 失败",
    "读 -%2Fhome%2Fsomeuser%2Ffile.txt 失败",
    "读 %2F%2Fhome%5Csomeuser%5Cfile.txt 失败",
    "读 %5C%2Fserver%2Fshare%5Cfile.txt 失败",
    "读 %2FHOME%2Fsomeuser%2Ffile.txt 失败",
    "读 %7E30%2Fpath 失败",
  ]
  for (const r of dirty)
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "//host/path 正常", "//home/user/key 正常",
    "https://host/@user 正常", "a/home/user 正常",
    ".env.example 正常", "id_rsa.pub 正常",
    "docs/keyboard.md 正常", "./README.md 正常",
    "backend/data/x.json 正常", "~30秒正常", "1~2 正常",
    "\\/host\\path 正常", "\\/host/path/file 正常",
    "authorization failed", "cookie 校验失败",
    "时间 12:30 正常", "比例 3:2 正常",
    "./data/x.json 正常", "./homework/file.txt 正常",
    "-/homework/file.txt 正常", "\\/server/share/file.txt 正常",
    "\\home 正常", "\\/home 正常", "/\\home 正常",
    "//home 正常", "example.com/home 正常", "~30 正常",
    "//host\\path 正常",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习32返工：中文紧贴/a~30双端对齐遮蔽，正常句照显", () => {
  const dirty = [
    "读/home/" + "someuser/file.txt",
    "读./home/" + "someuser/file.txt",
    "读-/home/" + "someuser/file.txt",
    "读..\\outside\\file.txt",
    "读//home\\someuser\\file.txt",
    "读\\/server/share\\file.txt",
    "a~30/path",
    "x~30/path",
    "读token=ZZZVAL123",
    "读authorization: ZZZVAL123",
    "读Bearer ZZZVAL123",
    "读Basic dXNlcjpwYXNz1234",
    "读https:user@host",
    "读eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
    "读sk-" + "abcdefgh12345678",
    "读C:\\someuser\\file.txt",
    "读" + "a1".repeat(20),
    "值" + "a1".repeat(20) + "中文",
  ]
  for (const r of dirty)
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "读./README.md", "访问/home页面", "example.com/home",
    "a/home/user", "~30秒正常", "1~2 正常", "~30 正常",
    "//host/path 正常", "//home/user/key 正常",
    "https://host/@user 正常", ".env.example 正常",
    "id_rsa.pub 正常", "docs/keyboard.md 正常",
    "./README.md 正常", "backend/data/x.json 正常",
    "\\/host\\path 正常", "authorization failed",
    "cookie 校验失败", "时间 12:30 正常", "比例 3:2 正常",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习33：explore差两形双端对齐遮蔽，正常近邻照显", () => {
  const dirty = [
    "authorization 中文键=值abc",
    "cookie 中文键=值abc",
    "set-cookie 中文键=值abc",
    "Authorization  中文键=值abc",
    "authorization 中文键=",
    "authorization éé=值abc",
    "authorization%20中文键%3D值abc",
    "~٣٠/path",
    "~٣٠\\path",
    "a~٣٠/path",
    "读~٣٠/path",
    "~３０/path",
    "~中文/path",
    "~30秒/天",
    "a~/path",
    "\"~٣٠/path\"",
  ]
  for (const r of dirty)
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "authorization failed", "cookie 校验失败",
    "authorization 校验失败", "cookie 中文键 校验失败",
    "authorization ***",
    "~30秒", "读~30秒", "a~30秒",
    "~٣٠秒", "读~٣٠秒", "a~٣٠秒", "~٣٠", "1~٢",
    "//host/path 正常", "//home/user/key 正常",
    "https://host/@user 正常", "a/home/user 正常",
    ".env.example 正常", "id_rsa.pub 正常",
    "docs/keyboard.md 正常", "./README.md 正常",
    "backend/data/x.json 正常", "~30秒正常", "1~2 正常",
    "\\/host\\path 正常", "时间 12:30 正常", "比例 3:2 正常",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习33返工：全角分隔符凭据形双端同遮，正常近邻照显", () => {
  const dirty = [
    "authorization：中文键=值abcXYZ", "authorization＝值abcXYZ",
    "cookie：中文键=值abcXYZ", "cookie＝值abcXYZ",
    "set-cookie：中文键=值abcXYZ", "set-cookie＝值abcXYZ",
    "token：值abcXYZ", "password：值abcXYZ",
    "token＝值abcXYZ", "password＝值abcXYZ",
    "secret：值abcXYZ", "api_key：值abcXYZ",
    "\"token\"：\"值abcXYZ\"", "'authorization'：'值abcXYZ'",
    "token ： 值abcXYZ",
    "authorization 中文键＝值abcXYZ", "cookie abc＝值abcXYZ",
    "bearer：值abcXYZ", "bearer＝值abcXYZ", "bearer:值abcXYZ",
    "Basic：dXNlcjpwYXNz123",
    "https：//user:passabcXYZ@host/path", "https：userabcXYZ@host",
    "C：\\Users\\userabcXYZ\\file.txt",
    "C：/Users/" + "user" + "abcXYZ" + "/file.txt", "C:/Users/" + "user" + "abcXYZ" + "/file.txt",
  ]
  for (const r of dirty)
    assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "说明：authorization 校验失败", "说明：cookie 校验失败",
    "时间：12:30", "时间：12：30 正常", "时间 12：30 正常",
    "token 校验失败", "password 校验失败",
    "比例：3：2 正常", "Basic：setup 正常",
    "C：盘说明正常", "https：//host/path 正常",
    "https：//host/@user 正常", "note：说明正常",
    "authorization failed", "cookie 校验失败",
    "authorization ***", "~30秒", "读~30秒", "a~30秒", "~٣٠秒",
    "//host/path 正常", "//home/user/key 正常",
    "https://host/@user 正常", "a/home/user 正常",
    ".env.example 正常", "id_rsa.pub 正常",
    "docs/keyboard.md 正常", "./README.md 正常",
    "backend/data/x.json 正常", "\\/host\\path 正常",
    "时间 12:30 正常", "比例 3:2 正常",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习33返工2：bearer两侧空格分隔形双端同遮，正常近邻照显", () => {
  for (const r of [
    "bearer ： 值abcXYZ", "bearer : 值abcXYZ", "bearer = 值abcXYZ",
    "bearer\t：\t值abcXYZ", "bearer ＝ 值abcXYZ", "bearer ： 值",
    "Basic : dXNlcjpwYXNz123", "Basic = dXNlcjpwYXNz123",
    "token ： bearer ： 值abcXYZ", "authorization bearer ： 值abcXYZ",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "Basic：setup 正常", "Basic ： setup 正常", "basic setup 正常",
    "bearer 校验失败", "说明：bearer 校验失败", "bearer值说明正常",
    "说明：authorization 校验失败", "时间：12:30", "比例：3：2 正常",
    "//host/path 正常", "//home/user/key 正常",
    "https://host/@user 正常", "a/home/user 正常",
    ".env.example 正常", "id_rsa.pub 正常", "docs/keyboard.md 正常",
    "./README.md 正常", "backend/data/x.json 正常", "~30秒",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习33返工3：bearer/basic引号值+双分隔符双端同遮，正常近邻照显", () => {
  for (const r of [
    "bearer ： \"值abcXYZ\"", "bearer \"值abcXYZ\"",
    "\"bearer\": \"abcXYZ123\"", "Basic ： \"dXNlcjpwYXNz123\"",
    "bearer ： '值abcXYZ'", "bearer = \"abcXYZ123\"",
    "bearer '值abcXYZ'", "Basic \"dXNlcjpwYXNz123\"",
    "\"basic\": \"dXNlcjpwYXNz123\"",
    "token: \"abcXYZ123\"", "\"token\": \"abcXYZ123\"",
    "\"authorization\": \"Bearer abcXYZ123\"",
    "bearer := 值abcXYZ", "bearer ：： 值abcXYZ",
    "token := 值abcXYZ", "token := \"值abcXYZ\"",
    "authorization := 值abcXYZ", "Basic := \"dXNlcjpwYXNz123\"",
    "password == 值abcXYZ",
    "bearer \"值 abcXYZ\"", "bearer: \"值 abcXYZ\"",
    "token: \"abc def123XYZ\"", "token: bearer \"abc def123XYZ\"",
    "bearer : : 值abcXYZ", "token : : 值abcXYZ",
    "Basic : : \"dXNlcjpwYXNz123\"", "authorization : : 值abcXYZ",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "bearer \"校验失败\"", "bearer '校验失败'",
    "bearer \"校验失败\" 说明正常", "Basic \"setup 正常\"",
    "比例 := 3:2 正常", "note := 说明正常", "时间::12:30 正常",
    "bearer \"校验失败 说明正常\"", "Basic : : setup 正常",
    "Basic：setup 正常", "Basic ： setup 正常", "basic setup 正常",
    "bearer 校验失败", "说明：bearer 校验失败", "bearer值说明正常",
    "说明：authorization 校验失败", "时间：12:30", "比例：3：2 正常",
    "//host/path 正常", "//home/user/key 正常",
    "https://host/@user 正常", "a/home/user 正常",
    ".env.example 正常", "id_rsa.pub 正常", "docs/keyboard.md 正常",
    "./README.md 正常", "backend/data/x.json 正常", "~30秒",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习33返工4：转义引号值+BASIC大写scheme双端同遮，正常近邻照显", () => {
  for (const r of [
    "bearer \\\"abcXYZ123\\\"", "BEARER \\\"abcXYZ123\\\"",
    "bearer: \\\"abcXYZ123\\\"", "{\\\"bearer\\\":\\\"abcXYZ123\\\"}",
    "bearer \\'abcXYZ123\\'", "bearer \"值\\\"abcXYZ\"",
    "Basic \\\"dXNlcjpwYXNz123\\\"", "BASIC dXNlcjpwYXNz123",
    "BASIC \\\"dXNlcjpwYXNz123\\\"", "BaSiC dXNlcjpwYXNz123",
    "{\\\"basic\\\":\\\"dXNlcjpwYXNz123\\\"}",
    "token: \\\"abcXYZ123\\\"", "{\\\"token\\\":\\\"abcXYZ123\\\"}",
    "token: \"abc\"XYZ123", "token: \\\"abc\\\"XYZ123",
    "password: \\\"abcXYZ123\\\"", "authorization: \\\"abcXYZ123\\\"",
    "{\\\"authorization\\\":\\\"Bearer abcXYZ123\\\"}",
    "authorization \\\"Bearer abcXYZ123\\\"",
    "authorization BASIC dXNlcjpwYXNz123",
    "cookie: \\\"session=abcXYZ123\\\"",
    "{\\\"cookie\\\":\\\"session=abcXYZ123\\\"}",
    "token: bearer \\\"abcXYZ123\\\"",
    "bearer \"abcXYZ123\"XYZ789", "Basic \"dXNlcjpwYXNz123\"XYZ789",
    "token: abc\"XYZ123",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "bearer \\\"校验失败\\\"", "bearer \\\"校验失败\\\" 401 说明正常",
    "bearer \\\"校验失败 说明正常\\\"", "BASIC setup 正常",
    "Basic \"setup 正常\"", "BASIC \"setup 正常\"",
    "bearer \"校验失败\"", "basic setup 正常", "bearer值说明正常",
    "//host/path 正常", "//home/user/key 正常",
    "https://host/@user 正常", "a/home/user 正常",
    ".env.example 正常", "id_rsa.pub 正常", "docs/keyboard.md 正常",
    "./README.md 正常", "backend/data/x.json 正常", "~30秒",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习34：全角键名/scheme+\\u0022键引号+裸Digest+camel复合键双端同遮，正常近邻照显", () => {
  for (const r of [
    "ｔｏｋｅｎ：abcXYZ123", "ＴＯＫＥＮ＝abcXYZ123",
    "ｐａｓｓｗｏｒｄ: abcXYZ123", "tｏｋen: abcXYZ123",
    "ａｐｉ＿ｋｅｙ=abcXYZ123", "api＿key=abcXYZ123",
    "ａｃｃｅｓｓＴｏｋｅｎ=abcXYZ123", "ｓｅｓｓｉｏｎｔｏｋｅｎ=abcXYZ123",
    "ｃｏｏｋｉｅ 中文键=abcXYZ123",
    "ａｕｔｈｏｒｉｚａｔｉｏｎ Ｂｅａｒｅｒ abcXYZ123",
    "Ｂｅａｒｅｒ abcXYZ123", "ｂｅａｒｅｒ：abcXYZ123",
    "ＢＡＳＩＣ dXNlcjpwYXNz123", "ｂａｓｉｃ dXNlcjpwYXNz123",
    "Ｄｉｇｅｓｔ username=\"u1\", response=\"abcXYZ123\"",
    "ｈｔｔｐｓ：user1:abcXYZ123@host.example", "Ｃ：\\someone\\file.txt",
    "{\\u0022token\\u0022:\\u0022abcXYZ123\\u0022}",
    "token\\u0022:\\u0022abcXYZ123", "\\u0022token\\u0022: abcXYZ123",
    "bearer \\u0022abcXYZ123\\u0022",
    "Basic \\u0022dXNlcjpwYXNz123\\u0022",
    "{\\u0027token\\u0027:\\u0027abcXYZ123\\u0027}",
    "token\\u003dabcXYZ123", "token\\u003a abcXYZ123",
    "bearer\\u0020abcXYZ123", "“token”: “abcXYZ123”",
    "`token`: `abcXYZ123`",
    "Digest username=\"u1\", realm=\"r1\", nonce=\"n1\", uri=\"/x\", response=\"abcXYZ123\"",
    "Digest response=abcXYZ123", "digest: abcXYZ123",
    "DIGEST username=u1, response=abcXYZ123", "Digest \"abcXYZ123\"",
    "Negotiate TlRMTVNTUAABAAAAB4IIogAAAAAAAAAAAAAAAAAAAAAGAbEdAAAADw==",
    "NTLM TlRMTVNTUAABAAAAB4IIogAAAAAAAAAAAAAAAAAAAAAGAbEdAAAADw==",
    "Token abcXYZ123", "sessionToken=abcXYZ123", "authToken=abcXYZ123",
    "secretKey=abcXYZ123", "csrfToken=abcXYZ123",
    "bearerToken=abcXYZ123", "accessKey=abcXYZ123",
    "encryptionKey=abcXYZ123", "appSecret=abcXYZ123",
    "userPassword=abcXYZ123", "passwordHash=abcXYZ123",
    "SessionToken=abcXYZ123", "session_token=abcXYZ123",
    "secret_key=abcXYZ123", "auth_token_value=abcXYZ123",
    "tokenValue=abcXYZ123", "SESSIONTOKEN=abcXYZ123",
    "oauth2Token=abcXYZ123", "\"sessionToken\": \"abcXYZ123\"",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "ｔｏｋｅｎ 说明正常", "ｂｅａｒｅｒ 校验失败", "ＢＡＳＩＣ setup 正常",
    "Digest 校验失败", "digest 说明正常", "message digest 计算完成",
    "Digest \"校验失败\"", "NTLM 认证失败", "Negotiate 认证失败",
    "token expired 说明", "tokenCount=3", "secretCount=2",
    "passwordPolicy=严格", "authMode=oauth", "sessionCount=5",
    "monkey=banana", "keyboard=us", "hotkey=ctrl", "sort-key=name",
    "primary-key=id 说明", "publicKey=abc123", "public_key=abc123",
    "tokenizer：说明正常", "secretary：说明正常", "Ｃ：盘说明",
    "clientId=abc123", "username=u1", "说明：全角文字照显１２３",
    "authorization 校验失败", "cookie 校验失败", "时间：12:30",
    "//host/path 正常", "https://host/@user 正常",
    ".env.example 正常", "id_rsa.pub 正常", "~30秒",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习34返工：分隔敏感词前置+apisecret/credentials/otpCode双端同遮，元数据尾段照显", () => {
  for (const r of [
    "password_hash:abcXYZ123", "password-hash=abcXYZ123",
    "token_value=abcXYZ123", "token-value=abcXYZ123",
    "secret_value=abcXYZ123", "secret-value=abcXYZ123",
    "apisecret=abcXYZ123", "credentials=abcXYZ123",
    "otpCode=abcXYZ123", "passwd_hash=abcXYZ123",
    "auth_value=abcXYZ123", "credential_value=abcXYZ123",
    "token_hash=abcXYZ123", "password_digest=abcXYZ123",
    "password_salt=abcXYZ123", "password_plaintext=abcXYZ123",
    "password_hash_value=abcXYZ123", "passwordHashValue=abcXYZ123",
    "passwordSalt=abcXYZ123", "secretvalue=abcXYZ123",
    "tokenhash=abcXYZ123", "authsecret=abcXYZ123",
    "jwtsecret=abcXYZ123", "apitoken=abcXYZ123",
    "adminpassword=abcXYZ123", "sessionkey=abcXYZ123",
    "licensekey=abcXYZ123", "user_credentials=abcXYZ123",
    "credentialsValue=abcXYZ123", "userCredentials=abcXYZ123",
    "otp_code=abcXYZ123", "otpcode=abcXYZ123",
    "totpCode=abcXYZ123", "otp_value=abcXYZ123",
    "mfaCode=abcXYZ123", "verificationCode=abcXYZ123",
    "saltValue=abcXYZ123", "hashValue=abcXYZ123",
    "salt_value=abcXYZ123", "hash_value=abcXYZ123",
    "apisecret_value=abcXYZ123", "apikey_value=abcXYZ123",
    "passcode=abcXYZ123", "pass_code=abcXYZ123",
    "passCode=abcXYZ123", "creds=abcXYZ123",
    "userCreds=abcXYZ123", "apicredentials=abcXYZ123",
    "TOKEN_VALUE=abcXYZ123", "Password_Hash=abcXYZ123",
    "ｐａｓｓｗｏｒｄ＿ｈａｓｈ＝abcXYZ123",
    "password%5fhash%3dabcXYZ123",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "token_count=3", "password_policy=严格", "secret_count=2",
    "token_type=bearer", "password_length=12", "secret_name=说明",
    "token_name=说明", "otp_enabled=true", "credentials_file=说明",
    "credential_count=2", "credentials_count=2",
    "totp_enabled=true", "otp_type=totp", "otp_length=6",
    "hash_count=2", "salt_length=16", "password_hash_count=2",
    "token_value_count=2", "token_data_type=说明",
    "pass_value=说明", "passValue=说明", "verify_value=说明",
    "key_value=说明", "publickey=abc123", "tokenCount=3",
    "monkey=banana", "keyboard=us", "sort-key=name",
    "publicKey=abc123", "public_key=abc123",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习34返工2：点/斜杠/转义分隔双端同遮，元数据点形照显", () => {
  for (const r of [
    "token.value=abcXYZ123",
    "password.hash=abcXYZ123",
    "secret.value=abcXYZ123",
    "otp.code=abcXYZ123",
    "salt.value=abcXYZ123",
    "credentials.value=abcXYZ123",
    "auth.code=abcXYZ123",
    "session.value=abcXYZ123",
    "hash.value=abcXYZ123",
    "password/hash=abcXYZ123",
    "token/value=abcXYZ123",
    "secret/key=abcXYZ123",
    "api.key=abcXYZ123",
    "api/key=abcXYZ123",
    "private.key=abcXYZ123",
    "session.id=abcXYZ123",
    "password\\u005fhash=abcXYZ123",
    "token\\u002dvalue=abcXYZ123",
    "secret\\u005fvalue=abcXYZ123",
    "token\\u002evalue=abcXYZ123",
    "password\\u002ehash=abcXYZ123",
    "token\\u002fvalue=abcXYZ123",
    "password\\u002fhash=abcXYZ123",
    "token value=abcXYZ123",
    "password hash=abcXYZ123",
    "api key=abcXYZ123",
    "api:key=abcXYZ123",
    "private:key=abcXYZ123",
    "token．value=abcXYZ123",
    "token／value=abcXYZ123",
    "password\\hash=abcXYZ123",
    "token..value=abcXYZ123",
    "token//value=abcXYZ123",
    "my.token.value=abcXYZ123",
    "my/token/value=abcXYZ123",
    "token+value=abcXYZ123",
    "token|value=abcXYZ123",
    "token(value)=abcXYZ123",
    "[token]=abcXYZ123",
    "token%2evalue%3dabcXYZ123",
    "api%2ekey%3dabcXYZ123",
    "\\u002etoken.value=abcXYZ123",
    "my\\u002etoken.value=abcXYZ123",
    "pass.code=abcXYZ123",
    "apikey.value=abcXYZ123",
    "TOKEN.VALUE=abcXYZ123",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "token.count=3",
    "password.policy=strict",
    "secret.name=main",
    "otp.enabled=true",
    "credentials.file=config",
    "hash.type=sha256",
    "token.type=bearer",
    "app.version=1.2.3",
    "config.file=app.json",
    ".env.example",
    "id_rsa.pub",
    "//host/path",
    "https://host/@user",
    "password.hash.count=2",
    "token.value.count=2",
    "key.value=说明",
    "public.key=abc123",
    "sort.key=name",
    "data.value=说明",
    "token count=3",
    "password policy: strict",
    "public key=abc123",
    "token value 说明",
    "my.token.count=3",
    "tokenCount=3",
    "monkey=banana",
    "keyboard=us",
    "publicKey=abc123",
    "public_key=abc123",
    "secretary：说明正常",
    "tokenizer：说明正常",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习35：字母转义/引号粘连/全角路径双端同遮，正常近邻照显", () => {
  for (const r of [
    "tok\\u0065n=abcXYZ123", "pass\\u0077ord=abcXYZ123",
    "\\u0074oken=abcXYZ123", "toke\\u006E=abcXYZ123",
    "\\uff54oken=abcXYZ123", "sessionTok\\u0065n=abcXYZ123",
    "sessi\\u006fnToken=abcXYZ123", "api_k\\u0065y=abcXYZ123",
    "bear\\u0065r abcXYZ123", "authoriz\\u0061tion: Bearer abcXYZ123",
    'bearer"abcXYZ123"', "bearer'abcXYZ123'", "bearer\\u0022abcXYZ123",
    "bearer[abcXYZ123]", 'token"abcXYZ123"', 'password"abcXYZ123"',
    'authorization"abcXYZ123"', 'Basic"dXNlcjpwYXNzMTIz"',
    'Digest"abcXYZ123"', "／home／user／.ssh", "／ｈｏｍｅ／user／.ssh",
    "/ｈｏｍｅ/user/.ssh", "／tmp／file", "．／home／user／file",
    "＼＼server＼share＼file", "～／user／file", "．．／outside／file",
    "secret／key.txt", "ｓｅｃｒｅｔ／ｋｅｙ.txt",
    "https：／／user:abcXYZ123@host",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "tok\\u0065n count=3", "pass\\u0077ord policy: strict",
    "bear\\u0065r 校验失败", "字母转义 tok\\u0065n 表示 token",
    "\\u0065 表示字母 e", "h\\u0065llo=world",
    'bearer"校验失败"', "bearer[校验失败]", 'Basic"setup guide"',
    'token"说明"', "中文／英文对照", "说明／备注：正常", "比例 1／2",
    "访问／home页面", "／／host／path", "／／home／user／key",
    "docs／keyboard.md", "config／.env.example", "好的～继续",
    "约～30 秒", "全角标点：，。！？", "token.count=3",
    "password.policy=strict", "tokenCount=3", "monkey=banana",
    "publicKey=abc123",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习35返工：尖花括号/斜杠粘连双端同遮，正常近邻照显", () => {
  for (const r of [
    "bearer<FAKE35C3>", "bearer{FAKE35C4}", "bearer＜FAKE35X9＞",
    "bearer｛FAKE35X9｝", "password<FAKE35D1>",
    "basic<FAKE35D2QUJDREVGR0hJSg==>", "bearer/FAKE35D6",
    "bearer／FAKE35X9", "digest<FAKE35X9>", "digest/FAKE35X9",
    "authorization<FAKE35X9>", "cookie{FAKE35X9}", "cookie/FAKE35X9",
    "token<FAKE35X9>", "sessionToken{FAKE35X9}",
    "negotiate<QUJDREVGR0hJSktMTU5PUFFSU1Q=>",
    "ntlm/QUJDREVGR0hJSktMTU5PUFFSU1Q=", "password/FAKE35X9",
    "bearer\\u003cFAKE35X9\\u003e", "bearer\\u002fFAKE35X9",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "bearer<校验失败>", "bearer{校验失败}", "bearer/校验失败",
    "bearer／校验失败", "bearer\\u003c校验失败\\u003e",
    "token<count>=3", "token{count}", "password<policy>",
    "password/reset", "basic<setup>", "basic/setup",
    "digest<说明>", "authorization<校验失败>",
    "sessionToken<count>", "说明<备注>", "中文{说明}文本",
    "tokenCount=3", "monkey=banana", "publicKey=abc123",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("加速学习36：分隔/Unicode括号/空对/新键名粘连双端同遮，正常近邻照显", () => {
  for (const r of [
    "bearer|abcXYZ123", "bearer@abcXYZ123", "password|abcXYZ123",
    "bearer^abcXYZ123", "bearer&abcXYZ123", "bearer#abcXYZ123",
    "bearer%abcXYZ123", "bearer+abcXYZ123", "bearer*abcXYZ123",
    "bearer!abcXYZ123", "bearer?abcXYZ123", "bearer;abcXYZ123",
    "bearer,abcXYZ123", "token-abcXYZ123", "digest|abcXYZ123",
    "authorization@abcXYZ123", "cookie|session=abcXYZ123",
    "basic|dXNlcjpwYXNzMTIz", "bearer〔abcXYZ123〕",
    "bearer«abcXYZ123»", "bearer‹abcXYZ123›",
    "bearer〚abcXYZ123〛", "bearer⟨abcXYZ123⟩",
    "bearer［abcXYZ123］", "bearer\\u3014abcXYZ123\\u3015",
    "bearer<>abcXYZ123", "bearer{}abcXYZ123",
    "bearer[]abcXYZ123", 'bearer""abcXYZ123',
    "token<>abcXYZ123", "bearer|<> abcXYZ123",
    "www-authenticate<abcXYZ123>", "www-authenticate: abcXYZ123",
    "www-authenticate/abcXYZ123", "jwt<abcXYZ123>",
    "jwt/abcXYZ123", "jwt=abcXYZ123", "jwt abcXYZ123456",
    "signature=abcXYZ123", "signature|abcXYZ123",
    "hmac<abcXYZ123>", "passphrase=abcXYZ123",
    "database-url=abcXYZ123", "database-url<abcXYZ123>",
    "connection-string/abcXYZ123", "databaseUrl=abcXYZ123",
    "connectionString=abcXYZ123", "signature_value=abcXYZ123",
    "tokenabcXYZ123456",
  ]) assert.equal(heartbeatReasonLabel(r), "（含疑似未脱敏内容，前端不回显）", r)
  for (const r of [
    "token|count=3", "bearer@校验失败", "password/reset",
    "password|reset", "bearer, failed", "token, password 已轮换",
    "bearer-token 校验失败", "digest-auth 说明",
    "bearer«校验失败»", "token«count»=3", "bearer<>校验失败",
    "token<>count=3", "jwt 校验失败", "jwt expired",
    "signature policy", "hmac-sha256 校验", "jwt-hs256 算法",
    "signature<rs256>", "passphrase policy",
    "www-authenticate 缺失", "database-url 配置缺失",
    "connection-string 配置缺失", "callbackUrl=https://host/cb",
    "authorization%20failed", "token.count=3", "tokenCount=3",
    "monkey=banana", "publicKey=abc123",
  ]) assert.equal(heartbeatReasonLabel(r), r, r)
})

test("条件3：quota单家读失败非空显降级行+title/detail点名+tone非ok", () => {
  const v = heartbeatSummaryView(okDoc({
    state: "degraded", reasons: ["quota单家读失败: glm、minimax"],
    readFailedProviders: ["glm", "minimax"],
  }), NOW)
  assert.equal(v.tone, "unknown")
  assert.match(lines(v), /quota单家读失败：glm、minimax/)
  assert.match(v.title, /quota单家读失败：glm、minimax/)
  assert.match(v.detail, /quota单家读失败：glm、minimax/)
  // state 被绕过写成 ok 也不假绿
  const bypass = heartbeatSummaryView(okDoc({
    readFailedProviders: ["glm"],
  }), NOW)
  assert.equal(bypass.tone, "unknown")
  assert.match(bypass.title, /quota单家读失败：glm/)
  assert.match(bypass.detail, /quota单家读失败：glm/)
  assert.match(lines(bypass), /quota单家读失败：glm/)
  // alert 时同样折叠外点名
  const alert = heartbeatSummaryView(okDoc({
    stale: true, state: "degraded",
    reasons: ["quota单家读失败: glm"],
    readFailedProviders: ["glm"],
  }), NOW)
  assert.equal(alert.tone, "alert")
  assert.match(alert.title, /quota单家读失败：glm/)
  assert.match(alert.detail, /quota单家读失败：glm/)
})

test("条件3：readFailedProviders缺失/null未知不假绿不误报，空数组ok", () => {
  const d = okDoc(); delete d.readFailedProviders
  for (const doc of [d, okDoc({readFailedProviders: null})]) {
    const v = heartbeatSummaryView(doc, NOW)
    assert.equal(v.tone, "unknown")
    assert.match(v.title, /quota单家读失败名单/)
    assert.match(lines(v),
      /quota单家读失败：未知（字段缺失，不按无失败算）/)
    assert.doesNotMatch(lines(v), /quota单家读失败：无/)
  }
  const ok = heartbeatSummaryView(okDoc(), NOW)
  assert.equal(ok.tone, "ok")
  assert.match(lines(ok), /quota单家读失败：无/)
})

test("条件3：readFailedProviders坏形状整卡unknown不回显", () => {
  const bads = [
    "glm", [1], ["/home/someone/x"], ["sk-fakefakefakefakefake"],
    ["ghp_fakefakefakefake"], ["Ab3dEf6hIjKlMnOpQr"],
    ["glm", "glm"], ["9glm"], ["a".repeat(33)],
    Array.from({length: 17}, (_, i) => `p${i}`),
  ]
  for (const b of bads) {
    const v = heartbeatSummaryView(okDoc({
      readFailedProviders: b,
    }), NOW)
    assert.equal(v.tone, "unknown", JSON.stringify(b))
    assert.equal(v.lines.length, 0, JSON.stringify(b))
    assert.doesNotMatch(v.title + v.detail,
      /abcdefgh12345678|someone|Ab3dEf6h/)
  }
})

test("过期/未来：>300 秒或明显未来 unknown，旧数不显为现状", () => {
  assert.equal(HEARTBEAT_MAX_AGE_MS, 300 * 1000)
  const old = heartbeatSummaryView(okDoc({
    generatedAt: "2026-12-20T02:24:59Z", consecutiveFailures: 7,
  }), NOW)
  assert.equal(old.tone, "unknown")
  assert.match(old.detail, /已过期/)
  assert.equal(old.lines.length, 0)
  const fut = heartbeatSummaryView(okDoc({
    generatedAt: "2026-12-20T02:32:00Z",
  }), NOW)
  assert.equal(fut.tone, "unknown")
  assert.match(fut.detail, /时钟超前/)
  // 恰 300 秒未过期
  assert.equal(heartbeatSummaryView(okDoc({
    generatedAt: "2026-12-20T02:25:00Z",
  }), NOW).tone, "ok")
})

test("年龄计算：秒/分钟/小时/未来/非有限", () => {
  assert.equal(heartbeatAgeLabel(0), "约 0 秒前")
  assert.equal(heartbeatAgeLabel(30_000), "约 30 秒前")
  assert.equal(heartbeatAgeLabel(90_000), "约 2 分钟前")
  assert.equal(heartbeatAgeLabel(3600_000), "约 1 小时前")
  assert.equal(heartbeatAgeLabel(5400_000), "约 1.5 小时前")
  assert.match(heartbeatAgeLabel(-30_000), /时钟超前/)
  assert.equal(heartbeatAgeLabel(Number.NaN), "年龄未知")
})

test("接线：第二波延后、schema 校验、失败抛错、总览挂载、44px、无 XSS 注入面", async () => {
  const read = (p) => readFile(new URL(p, import.meta.url), "utf8")
  const [api, banner, app, pkg] = await Promise.all([
    read("../src/api.ts"), read("../src/heartbeatBanner.tsx"),
    read("../src/App.tsx"), read("../package.json"),
  ])
  const defer = api.slice(api.indexOf("const DEFER_FIRST_FETCH"),
                          api.indexOf("let firstScreenGate"))
  assert.match(defer, /snapshot-loop-public\.json/)
  assert.match(api, /fetchJson\("\.\/snapshot-loop-public\.json"\)/)
  assert.match(api, /d\.schema !== "snapshot-loop-public\/v1"/)
  const seg = api.slice(api.indexOf("getHeartbeatSummary"),
                        api.indexOf("getRoutes"))
  assert.match(seg, /throw new Error/)
  assert.doesNotMatch(seg, /wired: false/)
  assert.match(app, /import \{ HeartbeatSummaryBanner \} from "\.\/heartbeatBanner";/)
  assert.match(app, /<SupervisorLivenessBanner \/>\s*\n\s*<HeartbeatSummaryBanner \/>/)
  assert.match(banner, /aria-label="心跳投影"/)
  assert.match(banner, /心跳投影读取中（状态未知）/)
  assert.match(banner, /心跳投影读取失败（状态未知）/)
  assert.match(banner, /min-h-\[44px\]/)
  assert.match(banner, /overflow-wrap:anywhere/)
  assert.doesNotMatch(banner, /dangerouslySetInnerHTML/)
  assert.match(pkg, /"test:heartbeat-summary-ui"/)
})
