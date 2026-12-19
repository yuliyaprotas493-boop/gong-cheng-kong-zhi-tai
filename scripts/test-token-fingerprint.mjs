// F6续2返工 四方令牌指纹硬门真行为测试（pinned/action/doctor/watchdog）：临时目录造假令牌文件，
// 以子进程跑 CLI 验退出码/输出，且断言令牌值永不出现在任何输出里。
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "check-token-fingerprint.mjs");
const TOK_A = "a".repeat(64);
const TOK_B = "b".repeat(64);

function fixture() {
  const root = mkdtempSync(join(tmpdir(), "tokfp-"));
  mkdirSync(join(root, "backend/data"), { recursive: true });
  mkdirSync(join(root, "backend/orca"), { recursive: true });
  const write = (rel, tok, mode = 0o600) => {
    const p = join(root, rel);
    writeFileSync(p, tok + "\n", { mode });
    chmodSync(p, mode);
    return p;
  };
  return { root, write };
}

function run(args, env = {}) {
  const clean = { ...process.env };
  delete clean.CONSOLE_HOST_TOKEN_FILE;
  const r = spawnSync(process.execPath, [SCRIPT, ...args], {
    encoding: "utf8", env: { ...clean, ...env },
  });
  const out = (r.stdout || "") + (r.stderr || "");
  assert.ok(!out.includes(TOK_A), "输出泄露了令牌A");
  assert.ok(!out.includes(TOK_B), "输出泄露了令牌B");
  return { code: r.status, out };
}

test("四方同令牌：exit 0，只出指纹不出值", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 0, out);
  assert.match(out, /硬门通过/);
  assert.match(out, /指纹 [0-9a-f]{16}/);
});

test("action 令牌不同：exit 1 指纹不一致", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_B);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /硬门未过/);
});

test("不给 --action：exit 1 明标无默认，不猜路径", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /action_path_not_given/);
});

test("钉死文件缺失：exit 1 且只读不新造", () => {
  const { root, write } = fixture();
  const pinned = join(root, "nope.token");
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /missing_or_unreadable/);
  assert.equal(existsSync(pinned), false, "脚本新造了令牌文件，违反只读");
});

test("令牌过短(<32)：exit 1，服务端会静默新造", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", "short");
  const action = write("action.token", "short");
  write("backend/data/.sse-host-token", "short");
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /too_short/);
});

test("doctor env 指向缺失文件时 fallback 到 backend/data 并明标", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(
    ["--pinned", pinned, "--action", action, "--doctor-root", root],
    { CONSOLE_HOST_TOKEN_FILE: join(root, "gone.token") });
  assert.equal(code, 0, out);
  assert.match(out, /gone\.token=missing_or_unreadable/);
  assert.match(out, /backend\/data\/\.sse-host-token=selected/);
});

test("doctor fallback 落到 backend/orca 且令牌不同：exit 1 不被掩盖", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_A);
  write("backend/orca/.sse-host-token", TOK_B);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /backend\/orca\/\.sse-host-token=selected/);
});

test("权限 644 过宽：exit 1", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A, 0o644);
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /permissions_too_wide_644/);
});

test("--json 可解析、无令牌值、pass 字段正确", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(
    ["--pinned", pinned, "--action", action, "--doctor-root", root, "--json"]);
  assert.equal(code, 0, out);
  const parsed = JSON.parse(out);
  assert.equal(parsed.pass, true);
  assert.equal(parsed.fingerprintsMatch, true);
  assert.equal(parsed.parties.length, 4);
});

test("16 个 emoji（JS length=32 但码点=16）：exit 1 不绕过过短判定", () => {
  const { root, write } = fixture();
  const emoji = "🔑".repeat(16);
  const pinned = write("pinned.token", emoji);
  const action = write("action.token", emoji);
  write("backend/data/.sse-host-token", emoji);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /too_short_16/);
  assert.ok(!out.includes(emoji), "输出泄露了令牌值");
});

test("未知参数：exit 2 用法错误", () => {
  const { code } = run(["--bogus"]);
  assert.equal(code, 2);
});

test("watchdog orca 异值：exit 1 且明标 watchdog 选中 orca（刑部条件1假过回归）", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  write("backend/orca/.sse-host-token", TOK_B);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /watchdog 候选解析（env>backend\/orca>backend\/data）/);
  assert.match(out, /backend\/orca\/\.sse-host-token=selected/);
  assert.match(out, /doctor 候选解析（env>backend\/data>backend\/orca）/);
});

test("watchdog orca 无文件 fallback data：exit 0 且明标去向", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 0, out);
  assert.match(out, /watchdog 候选解析.*backend\/orca\/\.sse-host-token=missing_or_unreadable；.*backend\/data\/\.sse-host-token=selected/);
  assert.match(out, /env 边界/);
});

test("watchdog 候选全缺：exit 1 no_watchdog_candidate_readable", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const action = write("action.token", TOK_A);
  const doctor = write("doctor.token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action,
    "--doctor-root", root, "--doctor-file", doctor]);
  assert.equal(code, 1, out);
  assert.match(out, /no_watchdog_candidate_readable/);
});

test("pinned 符号链接指向同值文件：exit 1 symlink_refused_by_server（刑部条件2假过回归）", () => {
  const { root, write } = fixture();
  const real = write("real.token", TOK_A);
  const pinned = join(root, "pinned.token");
  symlinkSync(real, pinned);
  const action = write("action.token", TOK_A);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 1, out);
  assert.match(out, /symlink_refused_by_server/);
});

test("action 符号链接（纯读取方）：明标指向且同值 exit 0", () => {
  const { root, write } = fixture();
  const pinned = write("pinned.token", TOK_A);
  const real = write("real.token", TOK_A);
  const action = join(root, "action.token");
  symlinkSync(real, action);
  write("backend/data/.sse-host-token", TOK_A);
  const { code, out } = run(["--pinned", pinned, "--action", action, "--doctor-root", root]);
  assert.equal(code, 0, out);
  assert.match(out, /action：.*→/);
});
