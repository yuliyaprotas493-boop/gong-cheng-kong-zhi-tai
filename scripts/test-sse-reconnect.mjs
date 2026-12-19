// F6 真行为测试：src/sse.ts 手动 lastEventId 续传。
// 假 EventSource 全局桩 + 假 timers 直接驱动 startSse（Node 24 直接
// import .ts；import.meta.env 在 Node 下为 undefined，?. 访问不崩，
// window 缺席时基础 URL 回退 /events）。
import assert from "node:assert/strict";
import test from "node:test";

class FakeEventSource {
  static instances = [];
  constructor(url) {
    this.url = url;
    this.listeners = new Map();
    this.closed = false;
    this.onopen = null;
    this.onerror = null;
    FakeEventSource.instances.push(this);
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  emit(type, { data = "{}", lastEventId = "" } = {}) {
    for (const fn of this.listeners.get(type) || []) fn({ data, lastEventId });
  }
  close() {
    this.closed = true;
  }
}

test("首连不带 lastEventId，重连带最后非空 id 且不重复参数", async () => {
  const prevEventSource = globalThis.EventSource;
  const prevSetTimeout = globalThis.setTimeout;
  const timers = [];
  globalThis.EventSource = FakeEventSource;
  globalThis.setTimeout = (fn) => {
    timers.push(fn);
    return timers.length;
  };
  try {
    const { startSse } = await import("../src/sse.ts");
    const seen = [];
    const stop = startSse((channel, type) => seen.push([channel, type]));
    const flushReconnect = () => {
      assert.equal(timers.length, 1, "onerror 应排一次重连定时器");
      timers.shift()();
    };

    // 首连：无 lastEventId
    assert.equal(FakeEventSource.instances.length, 1);
    assert.equal(FakeEventSource.instances[0].url, "/events");
    assert.ok(!FakeEventSource.instances[0].url.includes("lastEventId"));

    // 收到 lastEventId=42 后断线重连：第二次连接带 42
    FakeEventSource.instances[0].emit("STATE_DELTA", {
      data: JSON.stringify({ channel: "feed" }),
      lastEventId: "42",
    });
    assert.deepEqual(seen, [["feed", "STATE_DELTA"]]);
    FakeEventSource.instances[0].onerror();
    assert.equal(FakeEventSource.instances[0].closed, true);
    flushReconnect();
    assert.equal(FakeEventSource.instances.length, 2);
    assert.equal(FakeEventSource.instances[1].url, "/events?lastEventId=42");

    // 无 lastEventId 的事件不覆盖已有值
    FakeEventSource.instances[1].emit("CUSTOM", { data: "{}", lastEventId: "" });
    FakeEventSource.instances[1].onerror();
    flushReconnect();
    assert.equal(FakeEventSource.instances[2].url, "/events?lastEventId=42");

    // 再收到 43 后重连带 43，且只有一个 lastEventId 参数
    FakeEventSource.instances[2].emit("STATE_SNAPSHOT", {
      data: "{}",
      lastEventId: "43",
    });
    FakeEventSource.instances[2].onerror();
    flushReconnect();
    const url4 = FakeEventSource.instances[3].url;
    assert.equal(url4, "/events?lastEventId=43");
    assert.equal(url4.split("lastEventId=").length - 1, 1);

    // 特殊字符 seq 经 encodeURIComponent，不破 query 结构
    FakeEventSource.instances[3].emit("CUSTOM", {
      data: "{}",
      lastEventId: "4 4&x=1",
    });
    FakeEventSource.instances[3].onerror();
    flushReconnect();
    assert.equal(
      FakeEventSource.instances[4].url,
      "/events?lastEventId=4%204%26x%3D1",
    );

    stop();
  } finally {
    globalThis.EventSource = prevEventSource;
    globalThis.setTimeout = prevSetTimeout;
  }
});
