import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate as settle } from "node:timers/promises";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { watchSseQueries, sseQueriesForChannel, setSseAutoRefresh, sseStatus } from "../src/sse.ts";

function fixture(t) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const client = new QueryClient({defaultOptions: { queries: { retry: false, staleTime: Infinity } }});
  const sources = [];
  const page = new EventTarget();
  globalThis.document = page;
  globalThis.EventSource = class {
    constructor(url) { this.url = url; this.handlers = {}; sources.push(this); }
    addEventListener(type, fn) { this.handlers[type] = fn; }
    emit(channel, seq, type = "STATE_DELTA") {
      this.handlers[type]({ lastEventId: String(seq), data: JSON.stringify({channel}) });
    }
    close() { this.closed = true; }
  };
  const stop = watchSseQueries(client, sseQueriesForChannel);
  const cleanups = [];
  function observe(key, queryFn, initialData) {
    const observer = new QueryObserver(client, {queryKey: [key], queryFn, initialData});
    cleanups.push(observer.subscribe(() => {}));
  }
  const advance = async (ms = 40) => { t.mock.timers.tick(ms); await settle(); };
  t.after(() => {
    stop();
    cleanups.forEach((fn) => fn());
    client.clear();
    setSseAutoRefresh(true);
    delete globalThis.EventSource;
    delete globalThis.document;
  });
  return { client, sources, stream: sources[0], page, observe, advance, stop };
}

test("首屏仍在读取时保留一次追赶，突发期间不抢占，最终确认终态", async (t) => {
  const {client, stream, observe, advance} = fixture(t);
  const reads = [];
  const snap = () => client.getQueryData(["live"]);
  observe("live", () => new Promise(resolve => reads.push(resolve)));
  assert.equal(reads.length, 1);
  for (let i=1; i<=48; i++) stream.emit("sessions", i);
  await advance();
  assert.equal(reads.length, 1);
  reads[0]("pending");
  await settle();
  await advance();
  assert.equal(snap(), "pending");
  assert.equal(reads.length, 2);
  stream.emit("taskpool", 49);
  stream.emit("health", 50);
  await advance();
  assert.equal(reads.length, 2);
  reads[1]("running");
  await settle();
  await advance();
  assert.equal(reads.length, 3);
  reads[2]("completed");
  await settle();
  await advance();
  assert.equal(snap(), "completed");
  assert.equal(reads.length, 3);
});

test("快照同号跨通道去重，固定窗口不被连续推送无限推迟", async (t) => {
  const {stream, observe, advance} = fixture(t);
  const calls = {};
  for (const key of ["live", "channel-ledger", "queue", "inbox", "routes", "unrelated"]) {
    observe(key, async () => calls[key] = (calls[key] ?? 0) + 1, 0);
  }
  for (const channel of ["sessions","quota","context","queue"]) {
    stream.emit(channel, 10, "STATE_SNAPSHOT");
    await advance(10);
  }
  assert.deepEqual(calls, {live:1, "channel-ledger":1, queue:1, inbox:1});
  stream.emit("__proto__", 11);
  stream.emit("toString", 12);
  await advance();
  assert.equal(calls.live, 2);
  assert.equal(calls.unrelated, undefined);
});

test("关闭自动更新和后台期间只记脏查询，恢复后补读", async (t) => {
  const {stream, page, observe, advance} = fixture(t);
  let calls = 0;
  observe("live", async () => ++calls, 0);
  stream.emit("feed", 1);
  setSseAutoRefresh(false);
  await advance();
  stream.emit("taskpool", 2);
  await advance();
  assert.equal(calls, 0);
  page.hidden = true;
  setSseAutoRefresh(true);
  stream.emit("sessions", 3);
  await advance();
  assert.equal(calls, 0);
  page.hidden = false;
  page.dispatchEvent(new Event("visibilitychange"));
  await advance();
  assert.equal(calls, 1);
});

test("快照中途断线补全缺口，旧连接不再推进游标，停止时撤销重连和刷新", async (t) => {
  const {stream, sources, observe, advance, stop} = fixture(t);
  let routes = 0, unrelated = 0;
  observe("routes", async () => ++routes, 0);
  observe("other", async () => ++unrelated, 0);
  assert.equal(sseStatus(), "connecting");
  stream.onopen();
  assert.equal(sseStatus(), "live");
  stream.emit("", 70, "CUSTOM");
  stream.emit("sessions", 70, "STATE_SNAPSHOT");
  stream.onerror();
  stream.onerror();
  stream.emit("routes", 99);
  assert.equal(sseStatus(), "down");
  await advance(1000);
  assert.equal(routes, 0);
  assert.equal(sources.length, 2);
  assert.equal(sources[1].url, "/events?lastEventId=70");
  sources[1].onopen();
  await advance();
  assert.equal(routes, 1);
  assert.equal(unrelated, 0);
  sources[1].emit("routes", 71);
  sources[1].onerror();
  stop();
  await advance(5000);
  assert.equal(routes, 1);
  assert.equal(sources.length, 2);
  assert.equal(sseStatus(), "down");
});

test("读取失败后仍能追上下一次变更，未挂载查询只标记失效", async (t) => {
  const {client, stream, observe, advance} = fixture(t);
  let fail;
  let calls = 0;
  client.setQueryData(["channel-ledger"], 1);
  observe("live", () => ++calls === 1 ? new Promise((_, reject) => {fail=reject;}) : "done", "old");
  stream.emit("quota", 1);
  await advance();
  assert.equal(client.getQueryState(["channel-ledger"]).isInvalidated, true);
  stream.emit("taskpool", 2);
  await advance();
  fail(new Error("offline"));
  await settle();
  await advance();
  assert.equal(client.getQueryData(["live"]), "done");
  assert.equal(calls, 2);
});
