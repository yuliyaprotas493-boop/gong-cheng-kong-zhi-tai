// Stage E 前端产品化 · 真实手机视口 (390x844) Headless Chrome E2E 与触控/无溢出/视觉验收。
import assert from "node:assert/strict";
import http from "node:http";
import { spawn, execFileSync } from "node:child_process";
import { readFileSync, mkdtempSync, writeFileSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
execFileSync("npx", ["vite", "build", "-c", "vite.stage-e-genui.config.ts"], { cwd: root, stdio: "pipe" });

const wsDir = mkdtempSync(join(tmpdir(), "stage-e-mobile-e2e-"));
const shots = process.env.SCREENSHOT_DIR || mkdtempSync(join(tmpdir(), "stage-e-mobile-shots-"));
mkdirSync(shots, { recursive: true });

// 1) 真实 stage_e.server 启动与连线验收
const port = 18850 + Math.floor(Math.random() * 200);
const server = spawn("python3", ["-m", "stage_e.server", "--port", String(port), "--workspace", wsDir], {
  cwd: root,
  env: { ...process.env, PYTHONPATH: join(root, "backend") },
  stdio: ["ignore", "pipe", "inherit"],
});
await new Promise((res, rej) => {
  server.stdout.on("data", (d) => { if (String(d).includes("listening")) res(); });
  setTimeout(() => rej(new Error("server timeout")), 30000);
});
const key = readFileSync(join(wsDir, ".stage-e-token"), "utf8").trim();
const base = "http://127.0.0.1:" + port;

// 2) 完整产品流回放服务（用于验证决策置顶、Prose 交付物、Tabs 切换在 390x844 下的完整交互与视觉）
let approved = false;
const distDir = join(root, "dist-stage-e-genui");
const mockPort = port + 201;
const mockServer = http.createServer((req, res) => {
  const url = (req.url || "/").split("?")[0];
  if (url === "/stage-e-genui.html" || url === "/") {
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    res.end(readFileSync(join(distDir, "stage-e-genui.html")));
    return;
  }
  if (url.startsWith("/assets/")) {
    const f = join(distDir, url.slice(1));
    const ct = url.endsWith(".css") ? "text/css; charset=utf-8" : "application/javascript; charset=utf-8";
    res.writeHead(200, { "Content-Type": ct });
    res.end(readFileSync(f));
    return;
  }
  if (url === "/api/stage-e/health") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ ok: true, service: "stage-e-workbench", session: "s-mobile" }));
    return;
  }
  if (url === "/api/stage-e/events") {
    res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
    res.write("event: hello\ndata: {}\n\n");
    return;
  }
  if (url === "/api/stage-e/workspaces") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({
      workspaces: [{ id: "g-demo", title: "比较 SQLite WAL 与 JSONL 本地持久化方案", statusLabel: approved ? "已完成" : "等待你决定", shape: "compare" }],
    }));
    return;
  }
  if (url === "/api/stage-e/workspaces/g-demo/action" && req.method === "POST") {
    approved = true;
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ ok: true, id: "g-demo" }));
    return;
  }
  if (url === "/api/stage-e/workspaces/g-demo/verify") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ task_passed: true, integrity_passed: true, overall: "PASS", verdict: "PASS" }));
    return;
  }
  if (url === "/api/stage-e/workspaces/g-demo") {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({
      id: "g-demo",
      text: "比较 SQLite WAL 与 JSONL 本地持久化方案",
      status: approved ? "completed" : "awaiting_decision",
      statusLabel: approved ? "已完成" : "等待你决定",
      shape: "compare",
      planner: "local",
      paused: false,
      costLabel: "0（仅本机零费用能力）",
      stateDiffLabel: approved ? "v2 · +2 / ~1 / -0" : "v1 · +1 / ~0 / -0",
      task_passed: approved,
      integrity_passed: true,
      taskVerdictLabel: approved ? "真实任务通过" : "真实任务未完成",
      executionMode: "environment",
      stateVersion: approved ? 2 : 1,
      kernel: {
        verdict: "admitted",
        structureDigest: "d1",
        stateDigest: "s1",
        waves: [],
        waveCount: 2,
        units: [
          { id: "u1", purpose: "分析 SQLite WAL 并发与内存占用", stateLabel: "已完成", depsLabel: "无前置依赖", artifactsLabel: "sqlite.md" },
          { id: "u2", purpose: "生成选型建议报告", stateLabel: approved ? "已完成" : "待执行", depsLabel: "依赖 u1", artifactsLabel: approved ? "比较结论.md" : "" },
        ],
        unitCount: 2,
        doneCount: approved ? 2 : 1,
      },
      organization: {
        stations: [
          { id: "st1", key: "兵部调研", state: "done", authoritySeat: "兵部", ownsLabel: "probes/" },
          { id: "st2", key: "工部执笔", state: approved ? "done" : "waiting", authoritySeat: "工部", ownsLabel: "比较结论.md" },
        ],
        board: [{ kind: "note", from: "兵部", text: "已完成 8GB 单机内存基线对照" }],
      },
      runtime: {
        receipts: [{ unitId: "u1", capabilityId: "fs.read", status: "ok", durationMs: 42 }],
        receiptCount: 1,
        maxPeakTreeRssKb: 18432,
        sandboxes: "bwrap",
      },
      decisions: approved ? [] : [{ id: "d1", pending: true, approval: true, question: false, answerKey: "answer:d1", prompt: "已完成对比测量：推荐采用 SQLite WAL（支持并发读与低内存占用）。是否按此结论生成最终交付物？" }],
      pendingDecisionCount: approved ? 0 : 1,
      deliverable: approved ? {
        present: true,
        path: "work/g-demo/比较结论.md",
        text: "# 选型建议：SQLite WAL\n\n在 8GB 单机环境下，**SQLite WAL** 兼顾单文件原子性与低内存占用：\n\n- 峰值内存约 `18 MB`，远低于多进程方案\n- 支持读写并发，崩溃后自动 WAL 回放\n\n> 建议保留 `JSONL` 仅作追加型审计日志。",
        review: "独立核验通过：证据链完整",
      } : { present: false, path: "", text: "", review: "" },
      continuity: { capsuleSeq: 2, capsuleIntegrity: "valid", lastHandoffLabel: "尚未发生跨会话接力" },
    }));
    return;
  }
  res.writeHead(404);
  res.end();
});
await new Promise((r) => mockServer.listen(mockPort, "127.0.0.1", r));

const cport = 9450 + Math.floor(Math.random() * 300);
const chromeDir = mkdtempSync(join(tmpdir(), "g-chrome-mobile-"));
const chrome = spawn("google-chrome", [
  "--headless=new", "--no-sandbox", "--disable-gpu",
  "--remote-debugging-port=" + cport,
  "--user-data-dir=" + chromeDir,
  "about:blank",
], { stdio: "ignore" });

let ws;
try {
  let targets;
  for (let i = 0; i < 50; i++) {
    try { targets = await (await fetch("http://127.0.0.1:" + cport + "/json")).json(); break; } catch { await sleep(200); }
  }
  const page = targets.find((t) => t.type === "page");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0;
  const pending = new Map();
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
    if (msg.method === "Page.javascriptDialogOpening") send("Page.handleJavaScriptDialog", { accept: true });
  };
  const evaluate = async (expr) => (await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value;
  const bodyText = () => evaluate("document.body.innerText");
  const waitFor = async (re, ms = 15000) => {
    const end = Date.now() + ms;
    while (Date.now() < end) { const t = await bodyText(); if (re.test(t)) return t; await sleep(150); }
    throw new Error("等待超时：" + re + "\n当前页面：\n" + (await bodyText()));
  };
  const setValue = (selector, value) => evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return false;
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, ${JSON.stringify(value)});
    el.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`);
  const clickText = (label) => evaluate(`(() => {
    const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === ${JSON.stringify(label)} && !x.disabled);
    if (!b) return false;
    b.click();
    return true;
  })()`);
  const checkMobileLayout = async (stepName) => {
    const metrics = await evaluate(`(() => {
      const overflow = document.documentElement.scrollWidth > window.innerWidth;
      const smallBtns = [...document.querySelectorAll('button:not(.g-copy-btn)')]
        .filter((b) => b.offsetParent !== null)
        .map((b) => ({ text: b.textContent.trim(), h: b.getBoundingClientRect().height }))
        .filter((b) => b.h < 44);
      const smallInputs = [...document.querySelectorAll('input, textarea')]
        .filter((el) => el.offsetParent !== null)
        .map((el) => parseFloat(getComputedStyle(el).fontSize))
        .filter((fs) => fs < 16);
      return { overflow, scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth, smallBtns, smallInputs };
    })()`);
    assert.equal(metrics.overflow, false, `${stepName}: 手机端出现横向溢出 scrollW=${metrics.scrollW} innerW=${metrics.innerW}`);
    assert.deepEqual(metrics.smallBtns, [], `${stepName}: 存在高度 <44px 的按钮: ${JSON.stringify(metrics.smallBtns)}`);
    assert.deepEqual(metrics.smallInputs, [], `${stepName}: 存在字体 <16px 的输入框`);
  };
  const shot = async (name) => {
    const s = await send("Page.captureScreenshot", { format: "png" });
    writeFileSync(join(shots, name), Buffer.from(s.result.data, "base64"));
  };

  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });

  // Part A: 真实 stage_e.server 鉴权与 SSE 实时连线
  await send("Page.navigate", { url: base + "/stage-e-genui.html" });
  await waitFor(/连接工作台/);
  await checkMobileLayout("real-connect");
  await setValue("#g-key", "wrong");
  await clickText("连接");
  await waitFor(/连接被拒绝/);
  await setValue("#g-key", key);
  await clickText("连接");
  await waitFor(/在线/);
  await checkMobileLayout("real-intake");

  // Part B: 390x844 完整交互流（列表 -> 审批置顶 -> 同意 -> Prose 成果 -> Tabs 切换 -> 独立核验）
  await send("Page.navigate", { url: `http://127.0.0.1:${mockPort}/stage-e-genui.html` });
  await waitFor(/连接工作台/);
  await setValue("#g-key", "ok");
  await clickText("连接");
  await waitFor(/我的任务/);
  await checkMobileLayout("mock-list");
  await shot("mobile-list.png");

  assert.equal(await clickText("打开现场"), true);
  await waitFor(/需要你决定/);
  await checkMobileLayout("mock-decision");
  await shot("mobile-3-decision.png");

  assert.equal(await clickText("同意"), true);
  await waitFor(/成果与交付/);
  await checkMobileLayout("mock-completed");
  await shot("mobile-4-completed.png");

  await evaluate("document.querySelector('.g-disclosure summary')?.click()");
  await waitFor(/峰值内存/);
  await checkMobileLayout("mock-details");
  await shot("mobile-5-details.png");

  assert.equal(await clickText("独立核验"), true);
  await waitFor(/核验结果/);
  await checkMobileLayout("mock-verify-card");

  console.log("MOBILE E2E & VISUAL VERIFICATION OK; screenshots:", shots);
} finally {
  ws?.close();
  chrome.kill();
  server.kill();
  mockServer.close();
  try { rmSync(wsDir, { recursive: true, force: true }); } catch {}
  try { rmSync(chromeDir, { recursive: true, force: true }); } catch {}
}
