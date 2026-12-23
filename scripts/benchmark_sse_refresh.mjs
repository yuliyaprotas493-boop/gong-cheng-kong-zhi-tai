// Offline A/B. Real QueryClient, production getLiveState and SSE handlers.
// The event stream, no-store file bodies and fetch latency are simulated.
// Transfer bytes are uncompressed JSON body bytes, not measured wire usage.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { loadWebTestModule } from "./load-web-test-module.mjs";
import { startSse, watchSseQueries, sseQueriesForChannel } from "../src/sse.ts";

const TASKS = 1000, EVENTS = 32;
async function measure(mode) {
  const {api} = await loadWebTestModule("../src/api.ts");
  const generatedAt = process.argv[3] ?? new Date().toISOString();
  const tasks = Array.from({length:TASKS}, (_,i) => ({
    id: String(i), status: i ? "DONE" : "RUNNING", title: "核对交付结果 " + i,
    owner: "worker", reviewer: "reviewer", lastActivityAt: generatedAt,
    dependsOn: i ? [String(i-1)] : [], filesModified: ["sample.md"],
  }));
  const files = {
    "./console-snapshot.json": JSON.stringify({schema:"console-snapshot/v2", generatedAt, firstScreen:{}}),
    "./bot-quota-live.json": JSON.stringify({schema:"bot-quota/v2", checkedAt:generatedAt, channels:[]}),
    "./tasks-live.json": JSON.stringify({schema:"console-tasks/v1", generatedAt, state:"ok", total:TASKS, tasks}),
  };
  let requests=0, bytes=0, outstanding=0, peak=0;
  globalThis.fetch = async (url) => {
    const raw = files[url];
    requests++;
    bytes += Buffer.byteLength(raw);
    peak = Math.max(peak, ++outstanding);
    await new Promise(resolve => setImmediate(resolve));
    outstanding--;
    return {ok:true, json: async () => JSON.parse(raw)};
  };
  let stream;
  globalThis.EventSource = class {
    constructor() { stream=this; }
    addEventListener(type, fn) { this[type]=fn; }
    close() {}
  };
  const client = new QueryClient();
  const queryKey = ["live"];
  const queryFn = () => api.getLiveState({});
  const before = await client.fetchQuery({queryKey, queryFn});
  assert.equal(before.history[0].running, 1);
  const observer = new QueryObserver(client, {queryKey, queryFn, staleTime:Infinity});
  let notify;
  const terminal = new Promise(resolve => {notify=resolve;});
  const unsub = observer.subscribe(({data}) => {
    if (data?.history[0]?.done === TASKS) notify(data);
  });
  const stop = mode === "old"
    ? startSse(channel => {
      for (const key of sseQueriesForChannel(channel)) void client.invalidateQueries({queryKey:[key]});
    })
    : watchSseQueries(client, sseQueriesForChannel);
  requests=bytes=peak=0;
  const cpu = process.cpuUsage();
  const start = performance.now();
  for (let i=0; i<EVENTS; i++) {
    if (i===EVENTS-1) {
      tasks[0].status = "DONE";
      files["./tasks-live.json"] = JSON.stringify({schema:"console-tasks/v1", generatedAt, state:"ok", total:TASKS, tasks});
    }
    const channel = ["sessions", "context", "health", "taskpool"][i%4];
    stream.STATE_DELTA({lastEventId:String(i+1), data:JSON.stringify({channel})});
  }
  const timer = setTimeout(() => {throw new Error("missing terminal state");}, 15000);
  const result = await terminal;
  clearTimeout(timer);
  const elapsed = performance.now()-start;
  const used = process.cpuUsage(cpu);
  assert.equal(result.history[0].running, 0);
  assert.deepEqual(result.snapshot.tasks.map(t=>t.status), tasks.map(t=>t.status));
  const digest = createHash("sha256")
    .update(JSON.stringify(result.snapshot.tasks)).digest("hex");
  stop();
  unsub();
  client.clear();
  return {requests, bytes, peak, terminalMs:+elapsed.toFixed(2), cpuMs:(used.user+used.system)/1000,
    processPeakKiB:process.resourceUsage().maxRSS, digest};
}
if (process.argv[2]) {
  console.log(JSON.stringify(await measure(process.argv[2])));
} else {
  const stamp = new Date().toISOString();
  const run = mode => JSON.parse(execFileSync(process.execPath,[process.argv[1],mode,stamp], {encoding:"utf8"}));
  const before=run("old"), after=run("new");
  assert.equal(before.digest, after.digest);
  assert.equal(before.requests, 3*EVENTS);
  assert.equal(after.requests, 3);
  console.log(JSON.stringify({tasks:TASKS, events:EVENTS, before, after},null,2));
}
