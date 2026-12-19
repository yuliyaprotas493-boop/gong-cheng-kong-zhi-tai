// doctor mode=openbox|production 回归（邮箱意见条目10）：
// 同一开箱夹具（有构建无数据）：openbox 只 ⚠ exit 0，
// production 缺关键文件报红 exit 1；坏 mode exit 2。
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const doctor = join(dirname(fileURLToPath(import.meta.url)), "doctor.mjs");

function fixture() {
  const root = mkdtempSync(join(tmpdir(), "doctor-mode-"));
  mkdirSync(join(root, "node_modules"));
  mkdirSync(join(root, "dist"));
  mkdirSync(join(root, "public"));
  writeFileSync(join(root, "dist", "index.html"), "<html></html>");
  return root;
}

function run(root, args) {
  try {
    const out = execFileSync(process.execPath, [doctor, ...args], {
      // DOCTOR_SSE_PORT 指死端口隔离真机 8765，夹具结论不随生产进程变
      env: { ...process.env, DOCTOR_ROOT: root, DOCTOR_SSE_PORT: "59999",
             CONSOLE_HOST_TOKEN_FILE: join(root, "no-token") },
      encoding: "utf8", timeout: 30000,
    });
    return { code: 0, out };
  } catch (e) {
    return { code: e.status, out: String(e.stdout || "") + String(e.stderr || "") };
  }
}

test("openbox 缺数据只提醒不报红", () => {
  const r = run(fixture(), ["--mode", "openbox"]);
  assert.equal(r.code, 0, r.out);
  assert.match(r.out, /mode=openbox/);
  assert.match(r.out, /开箱未接数据，正常/);
  // 返工条件1：数据未接结论不许称主链通
  assert.match(r.out, /结论：开箱未接数据（\d+ 项链路 ⚠.*），主链未通/);
  assert.doesNotMatch(r.out, /主链通，但/);
  assert.match(r.out, /doctor:production/);
});

test("production 缺关键文件报红 exit 1", () => {
  const r = run(fixture(), ["--mode=production"]);
  assert.equal(r.code, 1, r.out);
  assert.match(r.out, /mode=production/);
  assert.match(r.out, /这是本机断链，不是开箱正常/);
});

test("坏 mode exit 2", () => {
  const r = run(fixture(), ["--mode", "bogus"]);
  assert.equal(r.code, 2, r.out);
});

test("package.json 有 doctor:production 脚本", () => {
  const pkg = JSON.parse(readFileSync(join(dirname(doctor), "..", "package.json"), "utf8"));
  assert.equal(pkg.scripts["doctor:production"], "node scripts/doctor.mjs --mode production");
});

// 返工条件2：⑥ 鉴权探针——无/坏令牌应 403；放行记 ✗ 且真令牌不发送。
function runAsync(root, args, port, tokenFile) {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [doctor, ...args], {
      env: { ...process.env, DOCTOR_ROOT: root, DOCTOR_SSE_PORT: String(port),
             CONSOLE_HOST_TOKEN_FILE: tokenFile },
    });
    let out = "";
    child.stdout.on("data", (d) => { out += d; });
    child.stderr.on("data", (d) => { out += d; });
    child.on("close", (code) => resolve({ code, out }));
  });
}

async function fakeSse(handler) {
  const seen = [];
  const server = createServer((req, res) => {
    seen.push(req.headers["x-console-token"] || null);
    handler(req, res);
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return { server, seen, port: server.address().port };
}

test("鉴权探针：无鉴权占口进程记假绿且不发真令牌", async () => {
  const root = fixture();
  const tokenFile = join(root, "token");
  writeFileSync(tokenFile, "fixture-token-value");
  const { server, seen, port } = await fakeSse((req, res) => {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ seq: 1, fast: { feed: [new Date().toISOString()] } }));
  });
  try {
    const r = await runAsync(root, ["--mode", "production"], port, tokenFile);
    assert.equal(r.code, 1, r.out);
    assert.match(r.out, /鉴权假绿：无令牌 请求 \/meta 应 403 实得 200/);
    assert.match(r.out, /鉴权假绿：坏令牌 请求 \/meta 应 403 实得 200/);
    assert.ok(!seen.includes("fixture-token-value"), "真令牌不得发给未核身份进程");
  } finally { server.close(); }
});

test("鉴权探针：无/坏令牌 403、带令牌通", async () => {
  const root = fixture();
  const tokenFile = join(root, "token");
  writeFileSync(tokenFile, "fixture-token-value");
  const { server, port } = await fakeSse((req, res) => {
    if (req.headers["x-console-token"] !== "fixture-token-value") {
      res.writeHead(403); res.end("{}"); return;
    }
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ seq: 1, fast: { feed: [new Date().toISOString()] }, missing: [] }));
  });
  try {
    const r = await runAsync(root, ["--mode", "openbox"], port, tokenFile);
    assert.equal(r.code, 0, r.out);
    assert.match(r.out, /鉴权探针 无令牌 请求 \/meta 应拒实拒（403）/);
    assert.match(r.out, /鉴权探针 坏令牌 请求 \/meta 应拒实拒（403）/);
    assert.match(r.out, /直拉接口通/);
  } finally { server.close(); }
});
