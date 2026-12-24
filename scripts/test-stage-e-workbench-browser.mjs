// Stage E 集成 · 真实 Headless Chrome 全链路浏览器验证。
// 启动真实 stage_e.server，打开独立页面：连接鉴权 → 提交目标 → 看到内核波次/工位/沙箱回执与通过校验的声明
// → 暂停/恢复 → 审批同意 → 新会话无损接力 → 刷新后现场一致。
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { readFileSync, mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
execFileSync("npx", ["vite", "build", "-c", "vite.stage-e-genui.config.ts"], { cwd: root, stdio: "pipe" });
const wsDir = mkdtempSync(join(tmpdir(), "stage-e-browser-"));
const shots = "/workspace/stage-e-integration/screens";
mkdirSync(shots, { recursive: true });
const port = 18800 + Math.floor(Math.random() * 300);
const server = spawn("python3", ["-m", "stage_e.server", "--port", String(port), "--workspace", wsDir], { cwd: root, env: { ...process.env, PYTHONPATH: join(root, "backend") }, stdio: ["ignore", "pipe", "inherit"] });
await new Promise((res, rej) => { server.stdout.on("data", (d) => { if (String(d).includes("listening")) res(); }); setTimeout(() => rej(new Error("server timeout")), 30000); });
const key = readFileSync(join(wsDir, ".stage-e-token"), "utf8").trim();
const base = "http://127.0.0.1:" + port;
const api = async (method, path, body) => { const r = await fetch(base + path, { method, headers: { Authorization: "Bearer " + key, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) }); return { status: r.status, body: await r.json() }; };

const cport = 9400 + Math.floor(Math.random() * 400);
const chrome = spawn("google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=" + cport, "--user-data-dir=" + mkdtempSync(join(tmpdir(), "g-chrome-")), "about:blank"], { stdio: "ignore" });
let ws;
const results = [];
try {
  let targets;
  for (let i = 0; i < 50; i++) { try { targets = await (await fetch("http://127.0.0.1:" + cport + "/json")).json(); break; } catch { await sleep(200); } }
  const page = targets.find((t) => t.type === "page");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pending = new Map(); const dialogs = [];
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  ws.onmessage = (m) => { const msg = JSON.parse(m.data); if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); } if (msg.method === "Page.javascriptDialogOpening") { dialogs.push(msg.params.message); send("Page.handleJavaScriptDialog", { accept: true }); } };
  const evaluate = async (expr) => (await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value;
  const bodyText = () => evaluate("document.body.innerText");
  const waitFor = async (re, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { const t = await bodyText(); if (re.test(t)) return t; await sleep(150); } throw new Error("等待超时：" + re + "\n当前页面：\n" + (await bodyText())); };
  const setValue = (selector, value) => evaluate("(() => { const el = document.querySelector(" + JSON.stringify(selector) + "); const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype; Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, " + JSON.stringify(value) + "); el.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
  const waitForEnabled = async (label, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { if (await evaluate("[...document.querySelectorAll('button')].some((x) => x.textContent.trim() === " + JSON.stringify(label) + " && !x.disabled)")) return true; await sleep(150); } throw new Error("按钮一直不可用：" + label); };
  const clickText = (label) => evaluate("(() => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === " + JSON.stringify(label) + " && !x.disabled); if (!b) return false; b.click(); return true; })()");
  const attr = (name) => evaluate("document.querySelector('main')?.getAttribute(" + JSON.stringify(name) + ")");
  const shot = async (name) => { const s = await send("Page.captureScreenshot", { format: "png" }); writeFileSync(join(shots, name), Buffer.from(s.result.data, "base64")); };
  const step = (s) => { results.push(s); console.log(s); };

  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1100, height: 1400, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: base + "/stage-e-genui.html" });
  await waitFor(/本机连接密钥/);
  assert.equal(await attr("data-mode"), "stage-e-workbench");

  await setValue("#g-key", "wrong-token"); await clickText("连接");
  await waitFor(/连接被拒绝/);
  step("[1] 错误密钥被拒绝（403）");

  await setValue("#g-key", key); await clickText("连接");
  await waitFor(/已订阅实时推送/);
  await waitFor(/你想完成什么/);
  step("[2] 正确密钥连接成功，SSE 已订阅");

  const goal = "比较方案A、方案B和方案C的本地检索效果，给出选型建议，定稿前请我确认";
  await setValue(".g-goal-input textarea", goal);
  assert.equal(await clickText("交给工作台"), true);
  let t = await waitFor(/需要你决定/);
  assert.equal(await attr("data-surface-source"), "state-projection", "应由通过校验的服务端声明渲染");
  assert.match(t, /fallback（服务端本地确定性生成，非模型；已通过校验，原因 no_model_route_configured）/);
  assert.match(t, /内核编译：拓扑波次与单元/);
  assert.match(t, /动态组织：工位、属主锁与共享看板/);
  assert.match(t, /执行环境：bwrap 沙箱真实回执/);
  assert.match(t, /bwrap/);
  assert.match(t, /复核者/);
  assert.doesNotMatch(t, /没有通过校验/);
  await shot("1-awaiting-decision.png");
  const gid = (await api("GET", "/api/stage-e/workspaces")).body.workspaces[0].id;
  let v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  assert.equal(v.status, "awaiting_decision");
  step("[3] 提交目标后：内核准入 " + v.kernel.verdict + "，形态 " + v.shape + "，工位 " + v.organization.stations.map((s) => s.key + "@" + s.authoritySeat).join("、") + "，沙箱 " + v.runtime.sandboxes + "，服务端声明校验通过并按声明渲染（本地确定性生成，非真实模型）");

  assert.equal(await clickText("暂停"), true);
  await waitFor(/恢复执行/);
  assert.equal((await api("GET", "/api/stage-e/workspaces/" + gid)).body.paused, true);
  assert.equal(await clickText("恢复执行"), true);
  await waitFor(/需要你决定/);
  assert.equal((await api("GET", "/api/stage-e/workspaces/" + gid)).body.paused, false);
  step("[4] 暂停与恢复均由服务端确认");

  await waitForEnabled("同意");
  // 暂停状态下同意：决定落定，但保持暂停，剩余波次留给新会话
  await waitForEnabled("暂停");
  assert.equal(await clickText("暂停"), true);
  await waitForEnabled("恢复执行");
  await waitForEnabled("同意");
  assert.equal(await clickText("同意"), true);
  await waitFor(/「同意」已由服务端确认/);
  await sleep(500);
  v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  assert.equal(v.decisions[0].state, "approved");
  assert.equal(v.paused, true);
  assert.equal(v.kernel.units.find((u) => u.id === "deliver").state, "pending");
  step("[5] 暂停状态下点击「同意」：决定已落定，目标保持暂停，deliver 仍待执行");

  assert.equal(await clickText("新会话无损接力"), true);
  t = await waitFor(/胶囊接手/);
  v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  let h = v.continuity.lastHandoff;
  assert.deepEqual(h.drift, []);
  assert.deepEqual(h.rerunCompletedUnits, []);
  assert.equal(h.userExplanationRequired, false);
  assert.equal(v.status, "paused");
  await shot("2-handoff-paused.png");
  step("[6] 跨会话冷启动接手：" + v.continuity.lastHandoffLabel + "；会话数 " + v.continuity.sessionCount);

  await waitForEnabled("恢复执行");
  assert.equal(await clickText("恢复执行"), true);
  { const end = Date.now() + 20000; while (Date.now() < end && (await attr("data-status")) !== "completed") await sleep(150); }
  t = await waitFor(/比较结果/);
  v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  assert.equal(v.status, "completed");
  assert.ok(v.deliverable.present);
  assert.equal(v.kernel.units.find((u) => u.id === "deliver").sandbox, "bwrap");
  for (const id of h.doneBefore) assert.ok(v.kernel.units.find((u) => u.id === id).state === "done");
  await shot("3-completed-after-handoff.png");
  step("[7] 新会话中恢复执行，跑完剩余波次并产出交付物；独立复核 " + v.deliverable.review + "；接手后完成单元 " + JSON.stringify(v.continuity.lastHandoff.doneAfter));

  const before = JSON.stringify({ units: v.kernel.units.map((u) => [u.id, u.state]), arts: v.artifacts.map((a) => a.sha256), done: v.kernel.doneCount });
  assert.equal(await clickText("新会话无损接力"), true);
  t = await waitFor(/胶囊接手/);
  v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  h = v.continuity.lastHandoff;
  assert.deepEqual(h.drift, []);
  assert.deepEqual(h.rerunCompletedUnits, []);
  assert.equal(h.userExplanationRequired, false);
  assert.ok(v.continuity.sessionCount >= 2);
  const after = JSON.stringify({ units: v.kernel.units.map((u) => [u.id, u.state]), arts: v.artifacts.map((a) => a.sha256), done: v.kernel.doneCount });
  assert.equal(after, before);
  step("[8] 完成后再次新会话接力：" + v.continuity.lastHandoffLabel + "；接力前后单元状态与产物哈希一致=" + (after === before));

  await send("Page.reload");
  await waitFor(/本机连接密钥/);
  await setValue("#g-key", key); await clickText("连接");
  await waitFor(/已有目标|打开现场|比较方案A/);
  assert.equal(await clickText("打开现场"), true);
  t = await waitFor(/胶囊接手/);
  assert.match(t, /比较结果/);
  v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  const again = JSON.stringify({ units: v.kernel.units.map((u) => [u.id, u.state]), arts: v.artifacts.map((a) => a.sha256), done: v.kernel.doneCount });
  assert.equal(again, before);
  await shot("4-after-reload.png");
  step("[9] 刷新页面并重新连接后，现场、进度与产物与接力前完全一致");

  const ver = (await api("GET", "/api/stage-e/workspaces/" + gid + "/verify")).body;
  assert.equal(ver.verdict, "PASS");
  step("[10] 独立核验 verdict=" + ver.verdict + " " + JSON.stringify(ver.workbench));
  console.log("BROWSER E2E OK");
} finally {
  ws?.close(); chrome.kill(); server.kill();
}
