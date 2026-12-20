import { test } from "node:test";
import assert from "node:assert";
import { SpaceChannel } from "../src/spaceChannel.ts";

const mem = () => { const m = new Map(); return {
  get: (k) => m.get(k) ?? null, set: (k, v) => m.set(k, v) }; };

test("增量拉取失败回缓存只读明标stale", async () => {
  let fail = false;
  const ch = new SpaceChannel(async () => {
    if (fail) throw new Error("down");
    return { data: { n: 1 }, cursor: "c1" };
  }, mem());
  const a = await ch.pull("k", null);
  assert.equal(a.stale, false);
  fail = true;
  const b = await ch.pull("k", "c1");
  assert.equal(b.stale, true);
  assert.deepEqual(b.data, { n: 1 });
});

test("投递同ID重试查回执不重复, 不同内容拒绝", async () => {
  let delivers = 0;
  const ch = new SpaceChannel(async (action) => {
    if (action === "deliver") { delivers++; return { id: "1", state: "accepted" }; }
    return { id: "1", state: "delivered" };
  }, mem());
  assert.equal((await ch.send("1", "t", { x: 1 })).state, "accepted");
  assert.equal((await ch.send("1", "t", { x: 1 })).state, "delivered");
  assert.equal(delivers, 1);
  await assert.rejects(() => ch.send("1", "t", { x: 2 }));
});

test("分页预取下一页", async () => {
  const calls = [];
  const ch = new SpaceChannel(async (_a, args) => {
    calls.push(args.cursor);
    return { items: [1], nextCursor: args.cursor ? null : "n" };
  }, mem());
  await ch.page("k", null);
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(calls, [null, "n"]);
});

test("投递传输失败标verify不假成功", async () => {
  const ch = new SpaceChannel(async () => { throw new Error("down"); }, mem());
  assert.equal((await ch.send("9", "t", {})).state, "verify");
});
test("无缓存拉取失败抛错不编数", async () => {
  const ch = new SpaceChannel(async () => { throw new Error("down"); }, mem());
  await assert.rejects(() => ch.pull("none", null));
});
