// 整改2路5：断网保留旧数据 / SSE 自动更新开关+局部失效 /
// 低额度真数据映射 / OpenCode 补充文字不丢。
// SSE 与插件为真行为驱动；api.ts 因扩展名导入在 Node 下不可直接
// import，相关段做源码断言（明标，不冒充行为测试）。
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync, mkdirSync, writeFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

class FakeEventSource {
  static instances = [];
  constructor(url) { this.url = url; this.listeners = new Map(); FakeEventSource.instances.push(this); }
  addEventListener(t, fn) { (this.listeners.get(t) ?? this.listeners.set(t, []).get(t)).push(fn); }
  emit(t, data, lastEventId = "") { for (const fn of this.listeners.get(t) || []) fn({ data, lastEventId }); }
  close() {}
}

test("SSE 关自动更新不刷新，开时按 channel 局部失效", async () => {
  globalThis.EventSource = FakeEventSource;
  const { startSse, setSseAutoRefresh, sseQueriesForChannel } = await import("../src/sse.ts");
  assert.deepEqual(sseQueriesForChannel("quota"), ["live", "channel-ledger"]);
  assert.deepEqual(sseQueriesForChannel("realtime"), ["realtime-search"]);
  assert.deepEqual(sseQueriesForChannel("unknown-x"), ["live"]);
  const seen = [];
  const stop = startSse((c, t) => seen.push([c, t]));
  const es = FakeEventSource.instances.at(-1);
  setSseAutoRefresh(false);
  es.emit("STATE_DELTA", JSON.stringify({ channel: "sessions" }), "7");
  assert.deepEqual(seen, [], "关自动更新时事件不得触发刷新");
  setSseAutoRefresh(true);
  es.emit("STATE_DELTA", JSON.stringify({ channel: "quota" }), "8");
  assert.deepEqual(seen, [["quota", "STATE_DELTA"]]);
  stop();
});

test("api 断网回带时间戳旧数据只读，额度映射真源", () => {
  const api = readFileSync(new URL("../src/api.ts", import.meta.url), "utf8");
  assert.match(api, /cacheLive\(liveResult\)/);
  assert.match(api, /staleLive\(diag, tasksLiveFetchFail\.demo === true, state\.decisions\.filter\(\(x: Any\) => x\.delivered === true\)\)/);
  const cache = readFileSync(new URL("../src/liveCache.ts", import.meta.url), "utf8");
  assert.match(cache, /remainWeekPct: Number\.isFinite\(c\.weekRemainPct\)/);
  assert.match(cache, /staleReadonly: true/);
  assert.match(api, /if \(quota\) base\.quota = quota/);
  const main = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(main, /invalidateQueries\(\)/, "不得全局失效");
  assert.match(main, /sseQueriesForChannel\(channel\)/);
});

test("OpenCode 问答补充文字随转发不丢失", async () => {
  const inbox = join(tmpdir(), `fix5-inbox-${Date.now()}`);
  mkdirSync(join(inbox, "decisions"), { recursive: true });
  process.env.CONSOLE_HOOK_INBOX = inbox;
  const plugin = (await import("../backend/collector/console-approval-plugin.js")).default;
  const replies = [];
  let yielded = false;
  const ctx = {
    event: { subscribe: async function* ({ signal } = {}) {
      if (!yielded) { yielded = true;
        yield { type: "form.created", data: { sessionID: "s1",
          form: { id: "f1", title: "选哪个", fields: [{ description: "选哪个", options: [{ label: "A" }] }] } } };
      }
      await new Promise((r) => signal?.addEventListener("abort", r, { once: true }));
    } },
    session: { form: { reply: async (a) => replies.push(a) } },
    permission: { reply: async () => {} },
  };
  const stop = await plugin.setup(ctx);
  await new Promise((r) => setTimeout(r, 100));
  const pend = readdirSync(join(inbox, "pending"));
  assert.equal(pend.length, 1);
  const rid = pend[0].replace(/\.json$/, "");
  writeFileSync(join(inbox, "decisions", rid + ".json"), JSON.stringify({
    approver: "用户", kind: "answer",
    answers: { "选哪个": { selected: ["A"], custom: "补充说明" } },
  }));
  await new Promise((r) => setTimeout(r, 1300));
  assert.equal(replies.length, 1);
  assert.deepEqual(replies[0].answers, [["A", "补充说明"]]);
  await stop();
});
