#!/usr/bin/env node
/**
 * 静态冒烟检查（改后版）——不是真 UI 链验收：
 * 无浏览器、无 DOM、无真渲染，横幅/过期态从未在此真渲染过；
 * 第 2/3 项只是静态检查（自产夹具字段 + 源码字符串存在性），
 * 不得据此称真 UI 链通过。真渲染验收须接真浏览器另行做。
 *   1. npm run build（--skip-build 记 SKIP，不记 PASS）
 *   2. 静态：预览服务回夹具 JSON 字段/计数 + App.tsx 横幅字符串存在
 *   3. 静态：过期夹具年龄 >120s + api.ts 过期判定字符串存在
 *   4. 临时目录真跑 Outbox（与 UI 无关的运行态检查）
 *   5. 隔离临时目录（缺快照）跑 doctor 副本，必须非 0 退出
 */
import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { buildDemoFixtures } from "./demo.mjs";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const skipBuild = process.argv.includes("--skip-build");
const results = [];
function record(name, status, detail) {
  results.push({ name, status });
  console.log(`${status} | ${name} | ${detail}`);
  if (status === "FAIL") process.exitCode = 1;
}

// 1. Build（跳过记 SKIP，绝不冒充 PASS）
if (skipBuild) {
  record("1. npm run build", "SKIP", "skipped via --skip-build（未验构建）");
} else {
  const r = spawnSync("npm", ["run", "build"], { encoding: "utf8", shell: true, cwd: root });
  const hasDist = fs.existsSync(path.join(root, "dist/index.html"));
  record("1. npm run build", r.status === 0 && hasDist ? "PASS" : "FAIL",
    r.status === 0 && hasDist ? "dist/index.html built" : (r.stderr || r.stdout || "").slice(-240));
}

// 2. 静态检查：夹具字段/计数 + 横幅字符串存在（非真渲染）
{
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "static-smoke-preview-"));
  const { snapshot, tasksLive } = buildDemoFixtures({ ageSec: 0 });
  fs.writeFileSync(path.join(tmpDir, "console-snapshot.json"), JSON.stringify(snapshot), "utf8");
  fs.writeFileSync(path.join(tmpDir, "tasks-live.json"), JSON.stringify(tasksLive), "utf8");
  fs.writeFileSync(path.join(tmpDir, "index.html"), fs.readFileSync(path.join(root, "index.html"), "utf8"), "utf8");
  const srv = http.createServer((req, res) => {
    const clean = decodeURIComponent((req.url || "/").split("?")[0]);
    const target = path.resolve(tmpDir, clean === "/" ? "index.html" : "." + clean);
    // 防 ../ 穿越：解析后必须仍在 tmpDir 内
    if (target !== tmpDir && !target.startsWith(tmpDir + path.sep)) {
      res.writeHead(403); res.end("forbidden"); return;
    }
    if (!fs.existsSync(target) || !fs.statSync(target).isFile()) {
      res.writeHead(404); res.end("not found"); return;
    }
    res.writeHead(200, { "Content-Type": target.endsWith(".json") ? "application/json" : "text/html; charset=utf-8" });
    res.end(fs.readFileSync(target));
  });
  await new Promise((resolve) => srv.listen(0, "127.0.0.1", resolve));
  const { port } = srv.address();
  try {
    const html = await (await fetch(`http://127.0.0.1:${port}/`)).text();
    const snap = await (await fetch(`http://127.0.0.1:${port}/console-snapshot.json`)).json();
    const tasks = await (await fetch(`http://127.0.0.1:${port}/tasks-live.json`)).json();
    const traversal = await fetch(`http://127.0.0.1:${port}/../package.json`);
    const appSrc = fs.readFileSync(path.join(root, "src/App.tsx"), "utf8");
    assert.ok(html.includes('id="root"'), "index.html missing #root");
    assert.equal(snap.demo, true);
    assert.equal(snap.schema, "console-snapshot/v2");
    assert.equal(snap.working.activeWorking, 3);
    assert.equal(tasks.demo, true);
    assert.equal(tasks.schema, "console-tasks/v1");
    assert.equal(tasks.total, tasks.tasks.length);
    assert.ok(traversal.status === 403 || traversal.status === 404, "path traversal not blocked");
    // C2 文案（刑部复核改法①）：横幅须全组合为真，不得宣称「完全隔离」
    // （单源 demo 混排态同屏有真卡，完全隔离断言会被证伪）。
    assert.ok(appSrc.includes("含演示数据，不是现况 · 仅用于本地预览，勿当真通账本"),
      "App.tsx missing demo banner string (全组合真文案)");
    assert.ok(!appSrc.includes("与真通账本完全隔离"),
      "App.tsx demo banner must not claim 完全隔离 (单源混排态失真)");
    // C3 回归守卫（静态口径）：横幅条件必须 snap?.dataStatus?.demo，
    // 裸 snap.dataStatus?.demo 在首帧 snap=null 时整页白屏（真渲染实证）。
    assert.ok(appSrc.includes("snap?.dataStatus?.demo &&"),
      "App.tsx demo banner guard regressed: must be snap?.dataStatus?.demo");
    assert.ok(!/(?<![?\w])snap\.dataStatus\?\.demo/.test(appSrc),
      "App.tsx has bare snap.dataStatus?.demo (first-frame white screen)");
    // demo 占位空态措辞（真渲染2）：占位文件 demo:true 故意无 schema，
    // 读取方须逐源严格判 demo===true 换「演示隔离占位」话，不得把
    // 占位说成「供给还没发布」；真缺失保留原话（六处三元都在位）。
    const apiSrc = fs.readFileSync(path.join(root, "src/api.ts"), "utf8");
    assert.ok(apiSrc.includes("演示隔离占位（demo:true），不是现况，真供给未接入演示页"),
      "api.ts missing demo placeholder note");
    assert.equal((apiSrc.match(/isDemoPlaceholder\(d\) \? DEMO_PLACEHOLDER_NOTE/g) || []).length, 6,
      "api.ts demo placeholder wording must cover all 6 readers");
    // demo 占位卡标题（真渲染3）：抛错三卡标题不得把故意隔离占位
    // 说成「读取失败」；demo 态标题须「未接入演示页（演示隔离占位…」，
    // 真失败保留「读取失败」原话（三处三元都在位）。
    for (const f of ["src/advisorySummary.tsx", "src/supervisorLiveness.tsx", "src/heartbeatBanner.tsx"]) {
      const src = fs.readFileSync(path.join(root, f), "utf8");
      assert.ok(src.includes('startsWith("演示隔离占位")') && src.includes("未接入演示页（演示隔离占位"),
        `${f} demo placeholder card title guard missing`);
    }
    record("2. 静态：夹具字段/计数+横幅字符串（非真渲染）", "PASS", "字段齐、穿越被拦、横幅字符串在源码");
  } catch (err) {
    record("2. 静态：夹具字段/计数+横幅字符串（非真渲染）", "FAIL", String(err));
  } finally {
    srv.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

// 3. 静态检查：过期夹具 + api.ts 过期判定字符串（非真渲染）
{
  const { snapshot } = buildDemoFixtures({ ageSec: 300 });
  const ageSec = Math.round((Date.now() - snapshot.generatedAtMs) / 1000);
  const apiSrc = fs.readFileSync(path.join(root, "src/api.ts"), "utf8");
  const ok = ageSec > 120 && apiSrc.includes("ageSec > 120") && apiSrc.includes("数据已过期");
  record("3. 静态：过期夹具>120s+判定字符串（非真渲染）", ok ? "PASS" : "FAIL", `fixture ageSec=${ageSec}s`);
}

// 4. Outbox 临时目录真跑（与 UI 无关）
{
  const pyCode = `
import sys, tempfile
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(path.join(root, "backend/orca"))})
from outbox import Outbox
with tempfile.TemporaryDirectory(prefix="static-smoke-outbox-") as d:
    ob = Outbox(str(Path(d) / "outbox.sqlite3"), max_attempts=1)
    try:
        m1, _ = ob.enqueue({"ok": True}, topic="demo-ch", idempotency_key="k1")
        c1 = ob.claim("worker-a", limit=1)
        assert len(c1) == 1 and c1[0].id == m1.id
        assert ob.ack(c1[0].id, c1[0].lease_token)
        assert ob.get(m1.id).state == "delivered"
        m2, _ = ob.enqueue({"fail": True}, topic="demo-ch", idempotency_key="k2")
        c2 = ob.claim("worker-a", limit=1)
        assert len(c2) == 1 and c2[0].id == m2.id
        ob.nack(c2[0].id, c2[0].lease_token, "boom")
        assert ob.get(m2.id).state == "dead"
        assert ob.requeue_dead(m2.id) == 1
        assert ob.get(m2.id).state == "queued"
        print("OUTBOX_OK")
    finally:
        ob.close()
`;
  const r = spawnSync("python3", ["-c", pyCode], { encoding: "utf8" });
  record("4. Outbox 入队/确认/死信/重投（临时目录，与UI无关）",
    r.status === 0 && r.stdout.includes("OUTBOX_OK") ? "PASS" : "FAIL",
    r.status === 0 ? "delivered + dead + redrive verified" : (r.stderr || r.stdout).slice(-240));
}

// 5. 隔离：临时目录制造缺快照环境，跑 doctor 副本必须非 0
//    （doctor 以脚本位置定 root，副本放 tmp/scripts/ 即隔离；
//     不在仓根直跑，避免文件齐全时假红/假绿）
{
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "static-smoke-doctor-"));
  try {
    fs.mkdirSync(path.join(tmpDir, "scripts"), { recursive: true });
    fs.copyFileSync(path.join(root, "scripts/doctor.mjs"), path.join(tmpDir, "scripts/doctor.mjs"));
    const r = spawnSync("node", [path.join(tmpDir, "scripts/doctor.mjs")],
      { encoding: "utf8", cwd: tmpDir, timeout: 30000 });
    record("5. doctor 缺快照非0退出（隔离临时目录）", r.status !== 0 ? "PASS" : "FAIL",
      `exitCode=${r.status}（临时目录无快照/无供给）`);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

const failed = results.filter((r) => r.status === "FAIL").length;
const skipped = results.filter((r) => r.status === "SKIP").length;
console.log(`\nSummary（静态冒烟，非真UI链）: ${results.length - failed - skipped} PASS / ${skipped} SKIP / ${failed} FAIL`);
process.exit(failed === 0 ? 0 : 1);
