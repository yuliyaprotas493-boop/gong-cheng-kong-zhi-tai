// E 阶段第 4 路 · 真实浏览器验证：构建独立页面，由真实 goal_web 同源提供，
// 用 headless Chrome（CDP）真实输入密钥、打开目标、点击暂停并确认，核对页面随真实状态变化。
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { readFileSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
execFileSync("npx", ["vite", "build", "-c", "vite.stage-e-genui.config.ts"], { cwd: root, stdio: "pipe" });

const fixture = spawn("python3", [join(root, "scripts/stage-e-genui-fixture-server.py"), "--attention"], { cwd: root, stdio: ["ignore", "pipe", "inherit"] });
const info = await new Promise((res, rej) => { let b = ""; fixture.stdout.on("data", (d) => { b += d; if (b.includes("\n")) res(JSON.parse(b.split("\n")[0])); }); setTimeout(() => rej(new Error("fixture timeout")), 30000); });
const key = readFileSync(info.keyFile, "utf8").trim();
const base = "http://127.0.0.1:" + info.port;
const apiDetail = async () => (await (await fetch(base + "/api/goal-control", { method: "POST", headers: { "Content-Type": "application/json", Origin: base, Authorization: "Bearer " + key }, body: JSON.stringify({ action: "detail", id: info.goalId }) })).json());

const port = 9333 + Math.floor(Math.random() * 500);
const chrome = spawn("google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=" + port, "--user-data-dir=" + mkdtempSync(join(tmpdir(), "g-chrome-")), "about:blank"], { stdio: "ignore" });
let ws;
try {
  let targets;
  for (let i = 0; i < 50; i++) { try { targets = await (await fetch("http://127.0.0.1:" + port + "/json")).json(); break; } catch { await sleep(200); } }
  const page = targets.find((t) => t.type === "page");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pending = new Map(); const dialogs = [];
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  ws.onmessage = (m) => { const msg = JSON.parse(m.data); if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); } if (msg.method === "Page.javascriptDialogOpening") { dialogs.push(msg.params.message); send("Page.handleJavaScriptDialog", { accept: true }); } };
  const evaluate = async (expr) => (await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value;
  const bodyText = () => evaluate("document.body.innerText");
  const waitFor = async (re, ms = 10000) => { const end = Date.now() + ms; while (Date.now() < end) { const t = await bodyText(); if (re.test(t)) return t; await sleep(150); } throw new Error("等待超时：" + re + "\n当前页面：\n" + (await bodyText())); };
  const setValue = (selector, value) => evaluate("(() => { const el = document.querySelector(" + JSON.stringify(selector) + "); const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype; Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, " + JSON.stringify(value) + "); el.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
  const clickText = (label) => evaluate("(() => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === " + JSON.stringify(label) + " && !x.disabled); if (!b) return false; b.click(); return true; })()");
  const lines = (t, re) => t.split("\n").filter((x) => x.trim() && (!re || re.test(x))).join(" | ");

  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 420, height: 900, deviceScaleFactor: 1, mobile: true });
  await send("Page.navigate", { url: base + "/" });
  let t = await waitFor(/未连接本机控制服务/);
  assert.match(t, /还没有读到任何真实工作状态/);
  console.log("[1] 开箱空状态：", lines(t));

  await setValue("#g-key", "wrong"); await clickText("连接");
  t = await waitFor(/连接被拒绝/);
  console.log("[2] 错误密钥：", lines(t, /连接被拒绝/));

  await setValue("#g-key", key); await clickText("连接");
  t = await waitFor(/完成研究与交付说明/);
  assert.match(t, /打开现场/);
  console.log("[3] 已连接目标列表：", lines(t));

  assert.equal(await clickText("打开现场"), true);
  t = await waitFor(/需要你决定/);
  assert.match(t, /研究结果要按哪种口径整理？/); assert.match(t, /依赖步骤 1/);
  console.log("[4] 目标现场：", lines(t));
  const shot1 = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync("/tmp/t4/genui-goal.png", Buffer.from(shot1.result.data, "base64"));

  const beforePhase = (await apiDetail()).status.phase;
  assert.equal(await clickText("暂停目标"), true);
  await waitFor(/已暂停/);
  const afterPhase = (await apiDetail()).status.phase;
  assert.equal(afterPhase, "paused");
  t = await bodyText();
  console.log("[5] 点击暂停并确认：确认框 =", JSON.stringify(dialogs), "；服务端 phase", beforePhase, "→", afterPhase, "；页面：", lines(t, /已由服务端确认|已暂停/));
  assert.ok(dialogs.some((d) => /暂停/.test(d)), "暂停前应出现确认");
  assert.match(t, /已由服务端确认/);
  const shot2 = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync("/tmp/t4/genui-paused.png", Buffer.from(shot2.result.data, "base64"));

  await setValue(".g-input textarea", "按原始要求的口径整理");
  assert.equal(await clickText("提交回复"), true);
  await sleep(1500);
  const items = (await apiDetail()).inbox.items.length;
  t = await bodyText();
  console.log("[6] 提交回复后：服务端待处理事项数 =", items, "；页面仍显示“需要你决定” =", /需要你决定/.test(t), "；页面提示：", lines(t, /确认|回复/));
  assert.equal(items, 0);
  assert.doesNotMatch(t, /需要你决定/);
  console.log("BROWSER OK");
} finally {
  ws?.close(); chrome.kill(); fixture.kill();
}
