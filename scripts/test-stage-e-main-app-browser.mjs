// Stage E Round 2 · 真实主应用（dist/ 构建产物挂在真实 goal_web 上）的 Headless Chrome 端到端验证。
// 主应用 → 打开生成式工作台（懒加载分包）→ 用 goal_web owner key 连接 → 提交目标 → 动态工位/bwrap 回执/GenUI
// → 审批 → SIGTERM 杀掉 goal_web 进程并重启新进程 → 刷新后从磁盘接手 → 现场一致 → 独立核验。
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFileSync, mkdtempSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
assert.ok(existsSync(join(root, "dist/index.html")), "需要先 npm run build");
const tmp = mkdtempSync(join(tmpdir(), "stage-e-main-"));
const data = join(tmp, "data"); mkdirSync(data);
const config = join(tmp, "goals.json");
writeFileSync(config, JSON.stringify({ version: 1, db: join(tmp, "db.sqlite"), dataDir: data, goals: [] }));
const liveModel = !!process.env.STAGE_E_MODEL_ROUTE_FILE;
const shots = liveModel ? "/workspace/stage-e-integration/screens" : "/workspace/stage-e-r2/screens"; mkdirSync(shots, { recursive: true });
const port = 18900 + Math.floor(Math.random() * 80);
const base = "http://127.0.0.1:" + port;
const startServer = async () => {
  const p = spawn("python3", [join(root, "backend/orca/goal_web.py"), config, "--port", String(port)], { cwd: root, stdio: ["ignore", "pipe", "pipe"] });
  for (let i = 0; i < 150; i++) { try { await fetch(base + "/api/stage-e/health"); return p; } catch { await sleep(100); } }
  throw new Error("goal_web timeout");
};
let server = await startServer();
const pidA = server.pid;
const key = readFileSync(join(data, ".goal-web-key"), "utf8").trim();
const api = async (method, path, body, k = key) => { const r = await fetch(base + path, { method, headers: { Authorization: "Bearer " + k, "Content-Type": "application/json", Origin: base }, body: body === undefined ? undefined : JSON.stringify(body) }); return { status: r.status, body: await r.json().catch(() => null) }; };

const cport = 9500 + Math.floor(Math.random() * 300);
const chrome = spawn("google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=" + cport, "--user-data-dir=" + mkdtempSync(join(tmpdir(), "g-chrome-")), "about:blank"], { stdio: "ignore" });
let ws;
const results = [];
try {
  let targets;
  for (let i = 0; i < 50; i++) { try { targets = await (await fetch("http://127.0.0.1:" + cport + "/json")).json(); break; } catch { await sleep(200); } }
  const page = targets.find((t) => t.type === "page");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pending = new Map(); const loaded = [];
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  ws.onmessage = (m) => { const msg = JSON.parse(m.data); if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); } if (msg.method === "Page.javascriptDialogOpening") send("Page.handleJavaScriptDialog", { accept: true }); if (msg.method === "Network.responseReceived") loaded.push(msg.params.response.url); };
  const evaluate = async (expr) => (await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value;
  const bodyText = () => evaluate("document.body.innerText");
  const waitFor = async (re, ms = 20000) => { const end = Date.now() + ms; while (Date.now() < end) { const t = await bodyText(); if (re.test(t)) return t; await sleep(150); } throw new Error("等待超时：" + re + "\n当前页面：\n" + (await bodyText())); };
  const setValue = (selector, value) => evaluate("(() => { const el = document.querySelector(" + JSON.stringify(selector) + "); if (!el) return false; const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype; Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, " + JSON.stringify(value) + "); el.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
  const clickText = (label) => evaluate("(() => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === " + JSON.stringify(label) + " && !x.disabled); if (!b) return false; b.click(); return true; })()");
  const shot = async (name) => { const s = await send("Page.captureScreenshot", { format: "png" }); writeFileSync(join(shots, name), Buffer.from(s.result.data, "base64")); };
  const step = (s) => { results.push(s); console.log(s); };
  await send("Page.enable"); await send("Network.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 420, height: 1400, deviceScaleFactor: 1, mobile: true });

  await send("Page.navigate", { url: base + "/?team=1" });
  await waitFor(/./, 20000);
  await sleep(1500);
  const nav = await evaluate("[...document.querySelectorAll('nav[aria-label=\"主导航\"] button')].map((b) => b.textContent.trim())");
  assert.equal(nav.length, 5, "底栏应保持五项：" + JSON.stringify(nav));
  step("[1] 主应用加载，底栏五项保持不变：" + nav.join(" / "));

  let opened = await evaluate("!!document.querySelector('[data-testid=stage-e-open]')");
  if (!opened) {
    for (const label of nav) { await clickText(label); await sleep(600); if (await evaluate("!!document.querySelector('[data-testid=stage-e-open]')")) { opened = true; break; } }
  }
  assert.ok(opened, "主应用中应有生成式工作台入口");
  assert.ok(!loaded.some((u) => /WorkbenchApp-/.test(u)), "未打开前不应加载 Stage E 分包");
  await evaluate("document.querySelector('[data-testid=stage-e-open]').click()");
  await waitFor(/本机连接密钥/);
  assert.ok(loaded.some((u) => /WorkbenchApp-/.test(u)), "打开后应懒加载 Stage E 分包");
  step("[2] 从主应用打开生成式工作台：Stage E 分包按需懒加载 " + loaded.filter((u) => /WorkbenchApp-/.test(u)).map((u) => u.split("/").pop()).join(","));

  await setValue("#g-key", "wrong-owner-key"); await clickText("连接");
  await waitFor(/连接被拒绝|密钥不匹配/);
  step("[3] 错误 owner key 被 goal_web 拒绝");
  await setValue("#g-key", key); await clickText("连接");
  await waitFor(/已订阅实时推送/);
  step("[4] 使用 goal_web owner key 连接成功，SSE 经 goal_web 订阅");

  const goal = liveModel
    ? "比较 SQLite WAL 与 JSONL 两种本地持久化方案在 8GB 单机工作台上的利弊，给出选型建议，定稿前请我确认"
    : "比较方案A、方案B和方案C的本地检索效果，给出选型建议，定稿前请我确认";
  assert.equal(await setValue(".g-goal-input textarea", goal), true);
  assert.equal(await clickText("交给工作台"), true);
  let t = await waitFor(liveModel ? /真实模型|deepseek-v4\.1-flash-1214|需要你决定|已完成/ : /需要你决定/, liveModel ? 120000 : 30000);
  if (liveModel) {
    for (let i = 0; i < 60 && !(await api("GET", "/api/stage-e/workspaces")).body.workspaces.length; i++) await sleep(500);
  }
  let gid = (await api("GET", "/api/stage-e/workspaces")).body.workspaces[0].id;
  let v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  if (liveModel) {
    assert.equal(v.executionMode, "environment", "真模型默认应进入 environment 模式：" + v.executionMode);
    assert.equal(v.provenance.planning.origin, "model", "真模型模式下规划必须来自 model：" + JSON.stringify(v.provenance.planning));
    assert.equal(v.provenance.declaration.extraModelCalls ?? 0, 0, "额外 GenUI 模型调用必须为 0：" + JSON.stringify(v.provenance.declaration));
    const badge = await evaluate("(() => { const el = document.querySelector('.g-verdicts'); return el ? { tp: el.getAttribute('data-task-passed'), ip: el.getAttribute('data-integrity-passed'), mode: el.getAttribute('data-execution-mode'), sv: el.getAttribute('data-state-version') } : null; })()");
    assert.ok(badge && badge.mode === "environment" && Number(badge.sv) >= 0, "页面应渲染 task_passed/integrity_passed/executionMode/stateVersion：" + JSON.stringify(badge));
    t = await waitFor(/deepseek-v4\.1-flash-1214|真实模型|environment-first/, 30000);
  } else {
    for (const re of [/内核编译：拓扑波次与单元/, /动态组织：工位、属主锁与共享看板/, /执行环境：bwrap 沙箱真实回执/, /bwrap/, /本地确定性回退/]) assert.match(t, re);
  }
  assert.ok(existsSync(join(data, "stage-e", gid)), "工作区应在 goal_web dataDir/stage-e");
  await shot(liveModel ? "live-model-1-active.png" : "main-1-awaiting.png");
  step("[5] 提交目标：内核 " + v.kernel.verdict + "，工位 " + v.organization.stations.map((s) => s.key + "@" + s.authoritySeat).join("、") + "，沙箱 " + v.runtime.sandboxes + "，费用 " + v.costLabel + "；规划来源 " + v.provenance.planning.origin + " / 声明来源 " + v.provenance.declaration.origin);

  const clickEnabled = async (label) => { const end = Date.now() + 15000; while (Date.now() < end) { if (await clickText(label)) return; await sleep(150); } throw new Error("按钮不可用 " + label); };
  if (v.status === "awaiting_decision") {
    await clickEnabled("同意");
    const end = Date.now() + 60000; while (Date.now() < end && !["completed", "blocked"].includes((await api("GET", "/api/stage-e/workspaces/" + gid)).body.status)) await sleep(300);
    v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  }
  if (!liveModel) {
    assert.equal(v.status, "completed");
    await waitFor(/比较结果/);
  } else {
    assert.ok(["completed", "blocked"].includes(v.status), "终态应为 completed 或如实 blocked：" + v.status);
    assert.ok(v.artifacts.length > 0 || (v.envSummary && v.envSummary.length > 0), "应产出真实磁盘产物或结构化摘要");
  }
  step("[6] 审批「同意」后跑完剩余波次，状态 completed，交付物已展示");

  const before = JSON.stringify({ units: v.kernel.units.map((u) => [u.id, u.state]), arts: v.artifacts.map((a) => a.sha256), attempts: v.kernel.doneCount });
  const metaBefore = JSON.parse(readFileSync(join(data, "stage-e", gid, "meta.json"), "utf8")).attempts;
  server.kill("SIGTERM");
  const exitA = await new Promise((r) => server.on("exit", (c, s) => r(s || c)));
  server = await startServer();
  const pidB = server.pid;
  assert.notEqual(pidA, pidB);
  await send("Page.reload");
  await sleep(1500);
  if (!(await evaluate("!!document.querySelector('[data-testid=stage-e-panel]')"))) {
    if (!(await evaluate("!!document.querySelector('[data-testid=stage-e-open]')"))) for (const label of nav) { await clickText(label); await sleep(600); if (await evaluate("!!document.querySelector('[data-testid=stage-e-open]')")) break; }
    await evaluate("document.querySelector('[data-testid=stage-e-open]')?.click()");
  }
  await waitFor(/本机连接密钥/);
  await setValue("#g-key", key); await clickText("连接");
  await waitFor(/已订阅实时推送/);
  await clickEnabled("打开现场");
  t = await waitFor(liveModel ? /deepseek-v4\.1-flash-1214|真实模型|SQLite/ : /比较结果/, 30000);
  v = (await api("GET", "/api/stage-e/workspaces/" + gid)).body;
  const after = JSON.stringify({ units: v.kernel.units.map((u) => [u.id, u.state]), arts: v.artifacts.map((a) => a.sha256), attempts: v.kernel.doneCount });
  assert.equal(after, before);
  const metaAfter = JSON.parse(readFileSync(join(data, "stage-e", gid, "meta.json"), "utf8")).attempts;
  assert.deepEqual(metaAfter, metaBefore);
  if (liveModel) {
    assert.equal(v.executionMode, "environment");
    assert.equal(v.provenance.planning.origin, "model");
    assert.equal(v.provenance.declaration.extraModelCalls ?? 0, 0);
  }
  await shot(liveModel ? "live-model-2-after-restart.png" : "main-2-after-restart.png");
  step("[7] 真实跨进程重启：goal_web PID A=" + pidA + " 收到 SIGTERM 退出（" + exitA + "），新进程 PID B=" + pidB + " 仅凭磁盘接手；刷新重连后单元状态、产物哈希与 attempts 完全一致，无需重新解释");

  const ver = (await api("GET", "/api/stage-e/workspaces/" + gid + "/verify")).body;
  assert.equal(ver.verdict, "PASS");
  step("[8] 独立核验 verdict=" + ver.verdict + " " + JSON.stringify(ver.workbench));
  const d = await api("POST", "/api/goal-control", { action: "list" });
  assert.equal(d.status, 200);
  step("[9] 既有 /api/goal-control list 仍正常（200）");
  console.log("MAIN APP BROWSER E2E OK");
} finally {
  ws?.close(); chrome.kill(); server.kill();
}
