#!/usr/bin/env node
// 开箱自检：拉取者一步看清「为什么加载慢 / 为什么看不到人 / 下一步跑什么」。
// 只读检查，不改任何文件。用法：npm run doctor [-- --mode production]
// mode=openbox（默认，拉取者开箱）：数据/干活链缺失过期只 ⚠ 明标未接，
//   不算失败——开箱本来就没有真数据。
// mode=production（本机生产）：同一批缺失/过期/直拉不通一律 ✗ 退出码 1，
//   断链不许看成开箱正常（邮箱意见条目10）。
// 有 ✗ 时退出码为 1（脚本可判失败）；⚠ 是明标提醒，不算通过也不假绿。
// DOCTOR_ROOT 可覆仓根、DOCTOR_SSE_PORT 可覆直拉端口（自测隔离夹具用，生产不设）。
// ⑥ 鉴权探针先行：无令牌/坏令牌须 403 才发真令牌；探针放行记 ✗ 且不发真令牌。
// 新鲜度口径（刑部审开箱条件3）：快照/采集产物超 120 秒算过期，
// 登记心跳超 10 分钟不显示为在干——只查存在会假绿，必须查年龄。
import { existsSync, statSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const modeArg = process.argv.slice(2).find((a) => a === "--mode" || a.startsWith("--mode="));
const mode = !modeArg ? "openbox"
  : modeArg === "--mode" ? process.argv[process.argv.indexOf("--mode") + 1]
  : modeArg.slice("--mode=".length);
if (mode !== "openbox" && mode !== "production") {
  console.error(`用法错误：--mode 只认 openbox|production，收到 ${mode ?? "(缺值)"}`);
  process.exit(2);
}
const production = mode === "production";
const root = process.env.DOCTOR_ROOT || join(dirname(fileURLToPath(import.meta.url)), "..");
const has = (p) => existsSync(join(root, p));
const sizeKb = (p) => Math.round(statSync(join(root, p)).size / 1024);
// Windows 常见只有 python（python3 多半是商店占位），命令提示按平台给。
const py = process.platform === "win32" ? "python" : "python3";
let fails = 0;
let warns = 0;
let chainWarns = 0; // openbox 数据/干活链未接计数：结论不得称主链通
const line = (ok, text, fix) => {
  if (!ok) fails += 1;
  console.log(`${ok ? "✓" : "✗"} ${text}${ok || !fix ? "" : `\n    → ${fix}`}`);
};
const warn = (text, fix) => {
  warns += 1;
  console.log(`⚠ ${text}${fix ? `\n    → ${fix}` : ""}`);
};
// 数据/干活链问题：production 报红计失败，openbox 只 ⚠ 明标未接。
const chainFail = (text, fix) => {
  if (production) return line(false, text, fix);
  chainWarns += 1;
  return warn(`${text}（开箱未接数据，正常；生产机请用 npm run doctor:production 查）`, fix);
};
// 文件年龄（秒）；不存在回 null。
const ageSec = (p) => (has(p) ? Math.max(0, Math.round((Date.now() - statSync(join(root, p)).mtimeMs) / 1000)) : null);
const fmtAge = (sec) =>
  sec < 120 ? `${sec} 秒前` : sec < 7200 ? `${Math.round(sec / 60)} 分钟前` : `${(sec / 3600).toFixed(1)} 小时前`;
const STALE_SEC = 120; // 快照/采集常驻 30 秒一轮，超 120 秒即停更

console.log(`工程控制台自检 mode=${mode}（只读，不改文件${production ? "；生产模式缺关键文件/过期/直拉不通报红" : "；开箱模式数据未接只提醒"}）\n`);
if (process.platform === "win32")
  console.log("提示：Windows 下下面命令用 python（不是 python3）；Rust 核心产物是 console-core.exe。\n");

// 1. 运行环境
const nodeMajor = Number(process.versions.node.split(".")[0]);
line(nodeMajor >= 18, `Node.js ${process.versions.node}（需要 18 以上）`,
  "去 nodejs.org 装 LTS 版再重试");
line(has("node_modules"), "依赖已安装（node_modules 在）",
  "先跑 npm install（仓库只有 bun.lock 没有 package-lock，npm 会按 package.json 现解析，第一次约十几秒到一分钟）");

// 2. 前端产物与首屏体积
if (has("dist/index.html")) {
  let kb = 0;
  try {
    const html = readFileSync(join(root, "dist/index.html"), "utf8");
    // 放宽匹配：./assets/x、/assets/x、assets/x、带 ?query 都认；
    // 只数 dist 内真存在的 js/css，读不到就不报数（不报约 0 KB 假数）。
    const seen = new Set(); // 同一 css 可能既 stylesheet 又 preload，去重不双算
    for (const m of html.matchAll(/(?:src|href)="([^"]+\.(?:js|css))(?:\?[^"]*)?"/g)) {
      const rel = m[1].replace(/^\.?\//, "");
      if (!seen.has(rel) && has("dist/" + rel)) { seen.add(rel); kb += sizeKb("dist/" + rel); }
    }
  } catch { /* 体积读不到就不报数 */ }
  line(true, kb > 0
    ? `正式构建在 dist/，首屏资源约 ${kb} KiB（未压缩）`
    : "正式构建在 dist/（首屏体积没读出来，不报数）");
  console.log("    提示：静态托管不开 gzip 时手机慢网要下完这批才出画面（约数秒）；");
  console.log("    托管侧开启 gzip/brotli 后约降到四分之一。本地预览用 npm run preview。");
} else {
  line(false, "还没有正式构建 dist/",
    "日常改代码用 npm run dev（第一次打开要现场编译，慢几秒正常，刷新就快）；给手机看/部署先 npm run build 再 npm run preview");
}

// 3. 数据文件：开箱本来就没有，缺了页面显示空状态，不是坏了
const DATA = ["console-snapshot.json", "sansheng-live.json", "realtime-search-live.json",
  "dashboard-live.json", "bot-quota-live.json", "score-ledger.json"];
for (const dir of ["public", "dist"]) {
  if (dir === "dist" && !has("dist/index.html")) continue;
  const missing = DATA.filter((f) => !has(`${dir}/${f}`));
  if (missing.length === 0)
    line(true, `${dir}/ 数据文件 ${DATA.length}/${DATA.length} 在位`);
  else
    chainFail(`${dir}/ 数据文件 ${DATA.length - missing.length}/${DATA.length} 在位（缺 ${missing.join("、")}）`,
      "开箱缺数据是正常的：页面显示 0 人 0 任务并明说未接上。接真数据见下面干活链");
}

// 4. 干活显示单链：登记 → 采集 → 快照 → 同源发布，缺哪步点哪步；
//    每环查新鲜度，过期不给 ✓（快照三天前不得全绿）。
console.log("\n干活显示链（谁在干活只有一个来源，逐环查）：");
// ① 登记表 + 心跳年龄：未结束但心跳超 10 分钟的人不会显示为在干。
if (!has("backend/data/workers-live.json")) {
  chainFail("① 派活登记表 backend/data/workers-live.json 不在",
    `派活方开工登记：${py} backend/collector/workers.py register --id <路id> --name <中文名> --fn <部门> --task <任务>，干活中每 10 分钟 heartbeat，收工 finish。不登记就不显示为在干`);
} else {
  let open = [];
  try {
    const doc = JSON.parse(readFileSync(join(root, "backend/data/workers-live.json"), "utf8"));
    open = (Array.isArray(doc.workers) ? doc.workers : []).filter((w) => !w.finishedAt);
  } catch { /* 读不懂按无登记处理，下面明说 */ }
  const beatAge = (w) => {
    const t = Date.parse(w.heartbeatAt || w.startedAt || "");
    return Number.isFinite(t) ? Math.max(0, Math.round((Date.now() - t) / 1000)) : null;
  };
  const fresh = open.filter((w) => (beatAge(w) ?? Infinity) <= 600);
  const stale = open.filter((w) => (beatAge(w) ?? Infinity) > 600);
  if (open.length === 0)
    line(true, "① 派活登记表在，当前无未结束登记（没人登记就不显示为在干，这是口径）");
  else if (stale.length === 0)
    line(true, `① 派活登记表在，${fresh.length} 路未结束且心跳在 10 分钟内`);
  else
    warn(`① 派活登记表在，但 ${stale.length} 路未结束登记心跳已过期（最旧 ${fmtAge(Math.max(...stale.map((w) => beatAge(w) ?? 0)))}），这些路不会显示为在干${fresh.length ? `；另有 ${fresh.length} 路心跳新鲜` : ""}`,
      `干活中的路补心跳：${py} backend/collector/workers.py heartbeat --id <路id>；已收工的 finish 掉`);
}
// ② 采集产物新鲜度
const sessAge = ageSec("backend/data/sessions-live.json");
if (sessAge === null)
  chainFail("② 采集产物 backend/data/sessions-live.json 不在",
    `跑一轮采集：${py} backend/collector/collector.py（常驻：--watch 30，或 ${py} backend/orca/refresh.py --start-watch 同起采集+快照）`);
else if (sessAge > STALE_SEC)
  chainFail(`② 采集产物已过期（${fmtAge(sessAge)}更新，常驻应 30 秒一轮）`,
    `采集常驻没在跑或停了：${py} backend/orca/refresh.py --start-watch 同起采集+快照`);
else
  line(true, `② 采集产物 backend/data/sessions-live.json 新鲜（${fmtAge(sessAge)}更新）`);
// ③ Rust 核心（Windows 产物带 .exe，两个都认）
const core = "backend/core-rust/target/release/console-core";
if (has(core) || has(core + ".exe"))
  line(true, `③ Rust 快照核心 ${has(core + ".exe") && !has(core) ? "console-core.exe" : "console-core"} 已构建`);
else
  chainFail("③ Rust 快照核心 console-core 未构建",
    "前端读的 console-snapshot.json 由它生成：cd backend/core-rust && cargo build --release（需要 Rust 工具链；没装先装 rustup）");
// ④⑤ 快照生成/发布新鲜度：任一位置新鲜算通，另一位置过期明标 ⚠；
//     只有过期快照时 ✗ 报过期，不给 ✓。
const snapCheck = (label, paths, fix) => {
  const ages = paths.map((p) => [p, ageSec(p)]).filter(([, a]) => a !== null);
  if (ages.length === 0) return chainFail(`${label} 不在`, fix);
  const freshOnes = ages.filter(([, a]) => a <= STALE_SEC);
  const staleOnes = ages.filter(([, a]) => a > STALE_SEC);
  const desc = ages.map(([p, a]) => `${p} ${fmtAge(a)}`).join("、");
  if (freshOnes.length === 0)
    return chainFail(`${label} 已过期（${desc}，超 ${STALE_SEC} 秒没更新，页面看到的不是现况）`, fix);
  line(true, `${label} 新鲜（${desc}）`);
  if (staleOnes.length > 0)
    warn(`${label} 另一位置已过期：${staleOnes.map(([p, a]) => `${p} ${fmtAge(a)}`).join("、")}——打开那个目录的页面看到的是旧数据`,
      "部署目录重新发布：npm run build 后 publish_web.py --out dist；dev 目录跑 publish_web.py");
};
snapCheck("④ 快照 console-snapshot.json 已生成",
  ["backend/data/console-snapshot.json", "public/console-snapshot.json"],
  `${py} backend/orca/snapshot_loop.py --once 单跑一轮，或 refresh.py --start-watch 常驻每 30 秒重产`);
snapCheck("⑤ 快照已发布到页面同源（public/ 或 dist/）",
  ["public/console-snapshot.json", "dist/console-snapshot.json"],
  `${py} backend/hud/publish_web.py（dev 用 public/）；部署：npm run build && ${py} backend/hud/publish_web.py --out dist。巡检缺什么：publish_web.py --check`);

// ⑥ 直拉供给（空间服务端回环直拉宿主）：前提是供给进程与空间
// 服务端同机、回环可达。查不到就明标未接通并降级存量，不假装直拉。
console.log("\n直拉供给（同机回环前提）：");
const ssePort = Number(process.env.DOCTOR_SSE_PORT) || 8765;
const metaUrl = `http://127.0.0.1:${ssePort}/meta`;
const fetchMeta = async (headers) => {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 2000);
  try {
    return await fetch(metaUrl, { signal: ctrl.signal, headers });
  } finally {
    clearTimeout(timer);
  }
};
try {
  // 鉴权探针先行（邮箱意见P1返工条件2）：无令牌/坏令牌都应 403。
  // 探针被放行（200 等）说明占口进程无鉴权/旧版，记 ✗ 且绝不把真令牌
  // 发给未核身份进程；只报状态码，不读不记令牌值。
  let authOk = true;
  for (const [label, headers] of [["无令牌", {}],
                                  ["坏令牌", { "X-Console-Token": "doctor-invalid-token-probe" }]]) {
    const probe = await fetchMeta(headers);
    await probe.text().catch(() => "");
    if (probe.status === 403)
      line(true, `⑥ 鉴权探针 ${label} 请求 /meta 应拒实拒（403）`);
    else {
      authOk = false;
      line(false, `⑥ 鉴权假绿：${label} 请求 /meta 应 403 实得 ${probe.status}——占口进程无鉴权或旧版，真令牌未发送`,
        `统筹确认 ${ssePort} 进程版本并换现行 sse_server.py 拉起后复测（本机旧进程占口时 doctor 不重启它）`);
    }
  }
  if (!authOk) throw new Error("auth-probe-failed");
  // /meta 已加宿主令牌校验（外审修复2）：读令牌文件带头，读不到不带头明标失败。
  let hostToken = "";
  for (const cand of [process.env.CONSOLE_HOST_TOKEN_FILE,
                      join(root, "backend/data/.sse-host-token"),
                      join(root, "backend/orca/.sse-host-token")]) {
    try { if (cand) hostToken = readFileSync(cand, "utf8").trim(); } catch { /* 下一候选 */ }
    if (hostToken) break;
  }
  // 明标是否带令牌（不打印令牌值）；探针已证占口进程会拒无/坏令牌，
  // 仍只发 127.0.0.1 回环。
  console.log(hostToken
    ? `    （鉴权探针通过后带本机令牌头 X-Console-Token 请求 127.0.0.1:${ssePort}/meta）`
    : "    （本次未带令牌：令牌文件读不到，/meta 可能 403；令牌路径按仓库 root 解析，不依赖 cwd）");
  const r = await fetchMeta(hostToken ? { "X-Console-Token": hostToken } : {});
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const meta = await r.json();
  const fastCount = Object.keys(meta.fast || {}).length;
  const feedGen = meta.fast?.feed?.[0] || "";
  const feedAge = feedGen ? Math.max(0, Math.round((Date.now() - Date.parse(feedGen)) / 1000)) : null;
  if (fastCount === 0)
    chainFail("⑥ 直拉接口在，但快车道数据未产（0 字段）",
      `先起采集常驻产数据：${py} backend/orca/refresh.py --start-watch；数据未产时页面降级存量并明标年龄`);
  else if (feedAge !== null && feedAge > STALE_SEC)
    warn(`⑥ 直拉接口通（seq ${meta.seq}，快字段 ${fastCount}/11），但 feed 已 ${fmtAge(feedAge)}没更新——服务在、数据停产`,
      `查采集常驻：${py} backend/orca/refresh.py --start-watch；页面会明标存量年龄，不假新鲜`);
  else
    line(true, `⑥ 直拉接口通（127.0.0.1:${ssePort}/meta，seq ${meta.seq}，快字段 ${fastCount}/11${meta.missing?.length ? `，缺 ${meta.missing.join("、")}` : ""}）`);
} catch (e) {
  if (!(e instanceof Error && e.message === "auth-probe-failed"))
    chainFail(`⑥ 直拉供给未接通（127.0.0.1:${ssePort}/meta 没回应：${e instanceof Error ? e.message : e}）`,
      `同机前提下起供给：${py} backend/orca/sse_server.py --host 127.0.0.1 --port ${ssePort} --heartbeat 5（watchdog 巡检会自动拉起）；空间与宿主不同机时直拉不成立，页面降级存量+送达并明标，不假装实时`);
}

console.log("提示：浏览器 SSE（EventSource）不能带 X-Console-Token，VITE_SSE_URL 直连宿主 sse_server 必 403；直连须可信反代注入令牌（或同源反代），令牌永不进前端代码/构建变量。");
console.log("\n常见现象对照：");
console.log("- 打开白屏/转圈几秒：首屏资源下载+解析，慢网或 dev 首载正常；一直转圈超过 10 秒查托管是否开了压缩、浏览器控制台报什么。");
console.log("- 0 人 0 任务：还没接数据（开箱空状态），按上面 ①→⑤ 逐环补；页面顶部会明说未接上。");
console.log("- 有人登记了还看不到：查心跳是否 10 分钟内、采集与快照常驻是否在跑、快照是否发布到正在打开的那个目录（public 还是 dist）。");
console.log("- 数据文件 404：同源根缺对应 json，页面会降级空状态不白屏；补齐发布即可，不用改代码。");
console.log("- 页面顶部说数据已过期：快照超 2 分钟没更新，下面人数不是现况；查常驻是否在跑（上面 ②④⑤）。");

console.log(fails === 0 && warns === 0
  ? "\n结论：全部通过——真数据链已接通且新鲜，页面应能看到谁在干活（看不到查心跳与发布目录）。"
  : fails === 0 && chainWarns > 0
    ? `\n结论：开箱未接数据（${chainWarns} 项链路 ⚠${warns > chainWarns ? `，另有 ${warns - chainWarns} 项提醒` : ""}），主链未通——这不是通过，只是开箱口径不报红；生产机/巡检用 npm run doctor:production 查，断链会报 ✗ exit 1。`
    : fails === 0
      ? `\n结论：主链通，但有 ${warns} 项 ⚠ 提醒（见上），别当全绿；按提醒处理后重跑 npm run doctor。`
      : production
        ? `\n结论：生产模式还没全通（${fails} 项 ✗${warns ? `、${warns} 项 ⚠` : ""}，见上）。这是本机断链，不是开箱正常；` +
        "按 ✗ 后面的 → 逐项修，修完重跑 npm run doctor -- --mode production。"
        : `\n结论：还没全通（${fails} 项 ✗${warns ? `、${warns} 项 ⚠` : ""}，见上）。开箱未接数据时这是正常状态，` +
        "页面显示 0 并明说未接上；按 ✗ 后面的 → 逐项补，补完重跑 npm run doctor。");
process.exitCode = fails > 0 ? 1 : 0;
