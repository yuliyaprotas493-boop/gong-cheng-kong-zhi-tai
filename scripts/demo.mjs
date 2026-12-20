#!/usr/bin/env node
/**
 * npm run demo — 本地演示数据（改后版，刑部 conditional 改法落实）
 * 安全口径（拒绝优先，不备份不覆盖）：
 * - 写入前逐个检查目标文件：已存在且不是 demo:true（真快照或读不懂）
 *   一律拒绝覆盖并退出码 1 明示，绝不销毁真快照；
 * - --clean 只删 demo:true 标记文件，真文件/读不懂文件不动；
 * - vite 只绑 127.0.0.1，不对外暴露；
 * - 可用 --out <目录> 写独立 demo 目录，与 public 真数据物理隔离。
 * 绝不触碰 backend/data/ 任何真通账本或运行态文件。
 */
import fs from "node:fs";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

// C1 真隔离（刑部 conditional 改法①）：除 snapshot/tasks 两主夹具外，
// public 其余 11 个真数据 json 一并写 demo 占位（无 schema，读取方
// schema 校验不过走各自明标空态/读取失败态），整页不再真/演示混排，
// 整页隔离才成立（横幅文案为全组合真口径「含演示数据…勿当真通
// 账本」，单源混排态亦不失真，不再宣称完全隔离）。护栏不回退：13 个目标
// 任一已存在且非 demo:true 一律拒绝覆盖（比原 2 文件更严）。
export const DEMO_PLACEHOLDER_NAMES = [
  "advisory-live.json", "alarm-summary-live.json", "bot-quota-live.json",
  "dashboard-live.json", "health-live.json", "realtime-search-live.json",
  "sansheng-live.json", "score-ledger.json", "skill-registry-live.json",
  "snapshot-loop-public.json", "supervisor-liveness-live.json",
];
const NAMES = ["console-snapshot.json", "tasks-live.json", ...DEMO_PLACEHOLDER_NAMES];

export function buildDemoFixtures({ ageSec = 0 } = {}) {
  const tsMs = Date.now() - Math.max(0, ageSec) * 1000;
  const iso = new Date(tsMs).toISOString();
  const snapshot = {
    demo: true,
    notice: "演示数据，不是现况（demo: true，不参与真通账本）",
    schema: "console-snapshot/v2",
    generatedAt: iso,
    generatedAtMs: tsMs,
    working: { activeWorking: 3, sessionsUnverified: 0, sessionsTruncated: 0 },
    firstScreen: {
      sessionsLive: {
        generatedAt: iso,
        counts: { running: 3, waiting: 1, unverified: 0, truncated: 0 },
        sessions: [
          { sessionId: "demo-sess-01", displayName: "工部一号（演示）", fn: "前端与工程实现", model: "demo-coder-a", state: "running", title: "示例任务：验证控制台首屏渲染链路", lastActivityAt: iso },
          { sessionId: "demo-sess-02", displayName: "刑部（演示）", fn: "独立审查与测试", model: "demo-reviewer-b", state: "running", title: "示例任务：核验过期横幅与安全闸门", lastActivityAt: iso },
          { sessionId: "demo-sess-03", displayName: "中书一号（演示）", fn: "方案规划与拆解", model: "demo-planner-c", state: "running", title: "示例任务：拆解下一阶段重构清单", lastActivityAt: iso },
        ],
      },
      costLive: { generatedAt: iso, verdict: "demo", ledgerRows: 2 },
    },
  };
  // 与 src/api.ts 真口径对齐：schema console-tasks/v1 + state/total，
  // 否则演示任务链会被判形状不对（原补丁 tasks-live/v1 是错的）。
  const tasksLive = {
    demo: true,
    schema: "console-tasks/v1",
    state: "ok",
    total: 2,
    generatedAt: iso,
    generatedAtMs: tsMs,
    tasks: [
      { id: "DEMO-TASK-01", title: "示例任务：控制台首屏演示", status: "RUNNING", owner: "工部一号（演示）", lastActivityAt: iso },
      { id: "DEMO-TASK-02", title: "示例任务：Outbox 死信与重投链路演练", status: "DONE", owner: "刑部（演示）", lastActivityAt: iso },
    ],
  };
  const placeholders = Object.fromEntries(DEMO_PLACEHOLDER_NAMES.map((n) => [n, {
    demo: true,
    notice: "演示隔离占位，不是现况（demo: true；无真 schema，读取方走明标空态）",
    generatedAt: iso,
    generatedAtMs: tsMs,
  }]));
  return { snapshot, tasksLive, placeholders };
}

function isDemoFile(p) {
  try {
    const doc = JSON.parse(fs.readFileSync(p, "utf8"));
    return doc && doc.demo === true;
  } catch { return false; }
}

/** 写前检查：任一目标已存在且非 demo → 拒绝（返回冲突路径列表）。 */
export function findOverwriteConflicts(dir) {
  return NAMES.map((n) => path.join(dir, n))
    .filter((p) => fs.existsSync(p) && !isDemoFile(p));
}

export function writeDemoFixtures(dir, fixtures) {
  const conflicts = findOverwriteConflicts(dir);
  if (conflicts.length > 0) {
    throw new Error(
      `拒绝覆盖非演示文件（疑似真快照）：${conflicts.join("、")}。` +
      `演示数据不会销毁真数据；请改用 --out <独立目录>，或先自行移走真文件再跑。`);
  }
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "console-snapshot.json"), JSON.stringify(fixtures.snapshot, null, 2) + "\n", "utf8");
  fs.writeFileSync(path.join(dir, "tasks-live.json"), JSON.stringify(fixtures.tasksLive, null, 2) + "\n", "utf8");
  for (const n of DEMO_PLACEHOLDER_NAMES) {
    fs.writeFileSync(path.join(dir, n), JSON.stringify(fixtures.placeholders[n], null, 2) + "\n", "utf8");
  }
}

export function cleanDemoOnly(dir) {
  let removed = 0;
  for (const name of NAMES) {
    const p = path.join(dir, name);
    if (fs.existsSync(p) && isDemoFile(p)) { fs.unlinkSync(p); removed++; }
  }
  return removed;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const args = new Set(process.argv.slice(2));
  const outIdx = process.argv.indexOf("--out");
  const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
  const outDir = outIdx !== -1 && process.argv[outIdx + 1]
    ? path.resolve(process.argv[outIdx + 1])
    : path.join(root, "public");
  if (args.has("--clean")) {
    const n = cleanDemoOnly(outDir);
    console.log(`[demo] 已清理 ${n} 个演示快照（只删 demo:true，真通文件不受影响）`);
    process.exit(0);
  }
  try {
    writeDemoFixtures(outDir, buildDemoFixtures({ ageSec: args.has("--stale") ? 300 : 0 }));
  } catch (e) {
    console.error(`[demo] ${e instanceof Error ? e.message : e}`);
    process.exit(1);
  }
  console.log(`[demo] 已写入演示快照到 ${outDir}（demo: true，演示数据，不是现况）`);
  console.log("[demo] 清理演示数据请执行：npm run demo:clean");
  if (args.has("--write-only")) process.exit(0);
  const child = spawn("npx", ["vite", "--host", "127.0.0.1"], { stdio: "inherit", shell: true, cwd: root });
  child.on("exit", (code) => process.exit(code ?? 0));
}
