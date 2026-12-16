// 操作体验审计（2026-12-15 全面重构）：390 手机尺寸真浏览器量
// 首页滚动长度 / 决策首卡位置 / 触控区<44 数 / 高频路径点击步数。
// 用法：先起 preview（npx vite preview --port 4173），再 node scripts/ux-audit.mjs [shots前缀]
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";

const BASE = process.env.UX_BASE || "http://127.0.0.1:4173/";
const PREFIX = process.argv[2] || "ux";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
const CHROME = process.env.CHROME
  || [`${homedir()}/.cache/ms-playwright/chromium_headless_shell-1187/chrome-linux/headless_shell`,
      `${homedir()}/.cache/ms-playwright/chromium-1187/chrome-linux/chrome`,
      "/opt/meta-chromium/chrome"].find((p) => existsSync(p));
const PORT = 9333;

const chrome = spawn(CHROME, [
  "--headless=new", "--no-sandbox", "--disable-gpu",
  `--remote-debugging-port=${PORT}`,
  "--window-size=390,844", "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function wsUrl() {
  for (let i = 0; i < 50; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await r.json();
      const page = list.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(200);
  }
  throw new Error("chrome 没起来");
}

const ws = new WebSocket(await wsUrl());
await new Promise((r) => ws.addEventListener("open", r, { once: true }));
let seq = 0;
const pending = new Map();
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
});
const send = (method, params = {}) =>
  new Promise((res) => { const id = ++seq; pending.set(id, res); ws.send(JSON.stringify({ id, method, params })); });
const evaluate = async (expr) => {
  const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails).slice(0, 400));
  return r.result?.result?.value;
};
const shot = async (name) => {
  const r = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(`shots/${name}.png`, Buffer.from(r.result.data, "base64"));
};

await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
await send("Page.navigate", { url: BASE });
await sleep(3500);

const metrics = () => evaluate(`(() => {
  const sc = [...document.querySelectorAll('*')].filter(e => e.scrollHeight > e.clientHeight + 50 && getComputedStyle(e).overflowY !== 'visible')
    .sort((a,b)=>b.scrollHeight-a.scrollHeight)[0];
  const btns = [...document.querySelectorAll('button')].filter(b => b.offsetParent !== null);
  const small = btns.filter(b => { const r=b.getBoundingClientRect(); return r.height>0 && r.height<44; });
  return {
    scrollH: sc ? sc.scrollHeight : document.documentElement.scrollHeight,
    viewH: innerHeight,
    screens: +(((sc ? sc.scrollHeight : document.documentElement.scrollHeight)/innerHeight).toFixed(2)),
    buttons: btns.length, smallTargets: small.length, smallLabels: small.slice(0,8).map(b=>(b.innerText||b.getAttribute('aria-label')||'').trim().slice(0,24)+':'+Math.round(b.getBoundingClientRect().height)),
    inputs: [...document.querySelectorAll('input,textarea')].filter(i=>i.offsetParent!==null).length,
    overflowX: Math.max(0, document.documentElement.scrollWidth - innerWidth),
    tabButtons: document.querySelectorAll('.tab-btn').length,
    moreCards: document.querySelectorAll('.more-card').length,
    smallInputFonts: [...document.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=range]),textarea,select')].filter(i=>i.offsetParent!==null && parseFloat(getComputedStyle(i).fontSize)<16).length,
    smallInputLabels: [...document.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=range]),textarea,select')].filter(i=>i.offsetParent!==null && parseFloat(getComputedStyle(i).fontSize)<16).map(i=>(i.type||i.tagName)+':'+getComputedStyle(i).fontSize+':'+(i.placeholder||i.getAttribute('aria-label')||'').slice(0,20)),
    text: document.body.innerText.slice(0,120).replace(/\\n+/g,' / '),
    firstScreenSessions: [...document.querySelectorAll('.chat-row,.group-row')].filter(e=>{const r=e.getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight}).length,
    sessionRowH: (()=>{const e=document.querySelector('.chat-row,.group-row');return e?Math.round(e.getBoundingClientRect().height):null})(),
    moreCardH: (()=>{const e=document.querySelector('.more-card');return e?Math.round(e.getBoundingClientRect().height):null})(),
    personRowH: (()=>{const e=document.querySelector('.person-row');return e?Math.round(e.getBoundingClientRect().height):null})(),
    taskCardH: (()=>{const e=document.querySelector('.task-card');return e?Math.round(e.getBoundingClientRect().height):null})(),
    ovStatsH: (()=>{const e=document.querySelector('.ov-stats');return e?Math.round(e.getBoundingClientRect().height):null})(),
  };
})()`);

const clickText = async (label) => {
  const ok = await evaluate(`(() => {
    const els=[...document.querySelectorAll('button')];
    const el=els.find(b=>(b.getAttribute('aria-label')||'').startsWith(${JSON.stringify(label)}))
      || els.find(b=>b.innerText.trim()===${JSON.stringify(label)});
    if(!el) return false; el.scrollIntoView({block:'center'}); el.click(); return true;
  })()`);
  await sleep(900);
  return ok;
};

const out = {};
out.home = await metrics();
await shot(`${PREFIX}-home-390`);
out.clicks = {};
out.clicks.toDecision = (await clickText("沟通")) ? 1 : null;
out.decision = await metrics();
out.decisionFirstCardTop = await evaluate(`(() => {
  const card=[...document.querySelectorAll('section,article,div')].find(e=>/等你定|需要决定/.test(e.innerText||'') && e.querySelector('button'));
  const btn=[...document.querySelectorAll('button')].find(b=>/批准|就按这个做/.test(b.innerText));
  return btn ? Math.round(btn.getBoundingClientRect().top + (document.scrollingElement?.scrollTop||0)) : null;
})()`);
await shot(`${PREFIX}-decision-390`);
out.clicks.toTasks = (await clickText("任务")) ? 1 : null;
out.tasks = await metrics();
await shot(`${PREFIX}-tasks-390`);
out.clicks.toAgents = (await clickText("动态")) ? 1 : null;
out.agents = await metrics();
await shot(`${PREFIX}-agents-390`);
out.clicks.toMore = (await clickText("更多")) ? 1 : null;
out.more = await metrics();
await shot(`${PREFIX}-more-390`);
out.clicks.toPeople = (await clickText("打开所有人全景")) ? 1 : null;
out.people = await metrics();
await shot(`${PREFIX}-people-390`);
console.log(JSON.stringify(out, null, 2));
ws.close(); chrome.kill();
