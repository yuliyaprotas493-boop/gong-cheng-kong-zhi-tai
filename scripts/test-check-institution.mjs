import assert from "node:assert/strict";
import test from "node:test";
import {
  chmodSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const SCRIPT = fileURLToPath(new URL("./check-institution.mjs", import.meta.url));
const STUB_PYTHON = `const fs = require("node:fs");
const path = require("node:path");
const [target, ...args] = process.argv.slice(2);
const scenarioPath = path.join(path.dirname(process.argv[1]), "scenario.json");
const scenario = fs.existsSync(scenarioPath) ? JSON.parse(fs.readFileSync(scenarioPath, "utf8")) : {};
const base = path.basename(target || "");
const fail = (name) => scenario[name] === true;
if (args[0] === "summary") {
  if (scenario.summaryMarker) fs.writeFileSync(scenario.summaryMarker, "called");
  process.stdout.write("summary should not be run" + String.fromCharCode(10));
  process.exit(0);
}
if (base === "dispatch.py" && args[0] === "selftest") {
  if (fail("failDispatch")) { process.stdout.write("FAIL: fixture" + String.fromCharCode(10)); process.exit(1); }
  process.stdout.write("PASS" + String.fromCharCode(10));
  process.exit(0);
}
if (base === "review_gate.py" && args[0] === "selftest") {
  if (fail("failReview")) { process.stdout.write("FAIL: fixture" + String.fromCharCode(10)); process.exit(1); }
  process.stdout.write("PASS" + String.fromCharCode(10));
  process.exit(0);
}
if (base === "member_health.py" && args[0] === "--dry-run") {
  const outputIndex = args.indexOf("--output");
  if (outputIndex < 0 || !args[outputIndex + 1]) process.exit(8);
  const outputPath = args[outputIndex + 1];
  if (fail("writeDryOutput")) fs.writeFileSync(outputPath, "unexpected");
  if (fail("writeDefaultHealth")) fs.writeFileSync(path.join(path.dirname(target), "health.json"), "unexpected");
  const members = ["workbuddy", "minimax", "codex", "opencode", "qoder"];
  const payload = Object.fromEntries(members.map((member) => [member, {
    status: "在岗", ok: !fail("badHealth"), latency_s: 0, reason: "dry-run", checked_at: "fixture",
  }]));
  process.stdout.write(JSON.stringify(payload) + String.fromCharCode(10));
  process.stdout.write("dry-run 完成：未写生产 health.json" + String.fromCharCode(10));
  process.exit(0);
}
process.stderr.write("unexpected fixture invocation: " + [base, ...args].join(" ") + String.fromCharCode(10));
process.exit(9);
`;

function fixture() {
  const root = mkdtempSync(join(tmpdir(), "institution-check-test-"));
  const infra = join(root, "infra-upgrade");
  const bin = join(root, "bin");
  const dispatchDir = join(infra, "cluster", "dispatch");
  const reviewDir = join(infra, "review-gate");
  mkdirSync(dispatchDir, { recursive: true });
  mkdirSync(reviewDir, { recursive: true });
  mkdirSync(bin, { recursive: true });
  writeFileSync(join(dispatchDir, "dispatch.py"), "# fixture\n");
  writeFileSync(join(dispatchDir, "member_health.py"), "# fixture\n");
  writeFileSync(join(reviewDir, "review_gate.py"), "# fixture\n");
  writeFileSync(join(reviewDir, "rules_registry.json"), JSON.stringify({ rules: [{ id: "fixture" }] }));
  // The runner deliberately clears PATH. Use this test process's installed
  // Node, including in an isolated toolchain or a path containing spaces.
  const stub = join(bin, "fixture.cjs");
  const quote = (s) => "'" + s.replaceAll("'", "'\\''") + "'";
  writeFileSync(stub, STUB_PYTHON);
  writeFileSync(join(bin, "python3"), `#!/bin/sh\nexec ${quote(process.execPath)} ${quote(stub)} "$@"\n`);
  chmodSync(join(bin, "python3"), 0o755);
  const ledger = join(dispatchDir, "ledger.jsonl");
  const ledgerContent = "private-ledger-fixture-must-remain-untouched\n";
  writeFileSync(ledger, ledgerContent);
  return { root, infra, bin, ledger, ledgerContent, summaryMarker: join(root, "summary-called") };
}

function runCheck(value, scenario = {}) {
  writeFileSync(join(value.bin, "scenario.json"), JSON.stringify({ ...scenario, summaryMarker: value.summaryMarker }));
  return spawnSync(process.execPath, [SCRIPT], {
    encoding: "utf8",
    timeout: 15_000,
    env: {
      ...process.env,
      INFRA_UPGRADE_DIR: value.infra,
      INSTITUTION_PYTHON: join(value.bin, "python3"),
    },
  });
}

function removeFixture(value) {
  rmSync(value.root, { recursive: true, force: true });
}

test("uses the configured repo, runs only isolated tests, and leaves the ledger untouched", () => {
  const value = fixture();
  try {
    const result = runCheck(value);
    assert.equal(result.status, 0, `${result.stdout}\n${result.stderr}`);
    assert.match(result.stdout, /dispatch\.py selftest/);
    assert.match(result.stdout, /member_health\.py 隔离 dry-run/);
    assert.match(result.stdout, /review_gate\.py selftest/);
    assert.match(result.stdout, /不代表七项制度已独立验收/);
    assert.equal(existsSync(value.summaryMarker), false, "must not run dispatch.py summary");
    assert.equal(readFileSync(value.ledger, "utf8"), value.ledgerContent);
  } finally {
    removeFixture(value);
  }
});

test("retired default gate: unconfigured missing external repo skips loudly, never as pass", () => {
  const home = mkdtempSync(join(tmpdir(), "institution-check-home-"));
  try {
    const env = { ...process.env, HOME: home };
    delete env.INFRA_UPGRADE_DIR;
    const result = spawnSync(process.execPath, [SCRIPT], { encoding: "utf8", timeout: 15_000, env });
    assert.equal(result.status, 0, `${result.stdout}\n${result.stderr}`);
    assert.match(result.stdout, /SKIP（跳过，非通过）：外部仓未提供，集成自测未运行/);
    assert.match(result.stdout, /默认门禁已正式退役/);
    assert.match(result.stdout, /未运行任何子程序/);
    assert.match(result.stdout, /不代表制度已验收/);
    // 本地标记在位时 PASS 本地标记一行不算集成自测通过（上方 SKIP 口径不变）。
    assert.match(result.stdout, /PASS 本地标记/);
    assert.doesNotMatch(result.stdout, /集成自测通过：/);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }

  // 默认缺失但本地标记失败：SKIP 早退不许吞 failures，必须非 0 退出。
  // 把检查器拷到无 package.json/docs 的隔离目录，本地标记必然失败，
  // HOME 指向空目录使默认外部仓同样缺失。
  const isolated = mkdtempSync(join(tmpdir(), "institution-check-localfail-"));
  try {
    const scriptsDir = join(isolated, "scripts");
    mkdirSync(scriptsDir, { recursive: true });
    const copied = join(scriptsDir, "check-institution.mjs");
    copyFileSync(SCRIPT, copied);
    const env = { ...process.env, HOME: isolated };
    delete env.INFRA_UPGRADE_DIR;
    const result = spawnSync(process.execPath, [copied], { encoding: "utf8", timeout: 15_000, env });
    assert.equal(result.status, 1, `${result.stdout}\n${result.stderr}`);
    assert.match(result.stdout, /FAIL 本地标记/);
    assert.match(result.stdout, /SKIP（跳过，非通过）/);
    assert.match(result.stderr, /SKIP 不吞失败，退出码 1/);
  } finally {
    rmSync(isolated, { recursive: true, force: true });
  }
});

test("local marker exact-compares command values: echo ok rewrite fails exit 1, correct values pass", () => {
  // 刑部条件2：只查键存在时把两命令改写为 echo ok 仍 PASS 假绿。
  // 隔离目录放检查器副本 + package.json + docs，HOME 同目录使默认外部仓
  // 缺失走 SKIP 路径；命令值异于现行真实命令必须 FAIL 本地标记 exit 1。
  const CORRECT = {
    "check:institution": "node scripts/check-institution.mjs",
    "test:institution-check": "node --test scripts/test-check-institution.mjs",
  };
  const variants = [
    { label: "only check:institution rewritten", scripts: { ...CORRECT, "check:institution": "echo ok" }, status: 1 },
    { label: "only test:institution-check rewritten", scripts: { ...CORRECT, "test:institution-check": "echo ok" }, status: 1 },
    { label: "both rewritten", scripts: { "check:institution": "echo ok", "test:institution-check": "echo ok" }, status: 1 },
    { label: "trailing-space variant is not exact", scripts: { ...CORRECT, "check:institution": `${CORRECT["check:institution"]} ` }, status: 1 },
    { label: "correct values", scripts: CORRECT, status: 0 },
  ];
  for (const variant of variants) {
    const isolated = mkdtempSync(join(tmpdir(), "institution-check-rewrite-"));
    try {
      const scriptsDir = join(isolated, "scripts");
      mkdirSync(scriptsDir, { recursive: true });
      mkdirSync(join(isolated, "docs"), { recursive: true });
      const copied = join(scriptsDir, "check-institution.mjs");
      copyFileSync(SCRIPT, copied);
      writeFileSync(join(isolated, "package.json"), JSON.stringify({ scripts: variant.scripts }));
      writeFileSync(join(isolated, "docs", "制度程序化.md"), "# fixture\n");
      const env = { ...process.env, HOME: isolated };
      delete env.INFRA_UPGRADE_DIR;
      const result = spawnSync(process.execPath, [copied], { encoding: "utf8", timeout: 15_000, env });
      assert.equal(result.status, variant.status, `${variant.label}\n${result.stdout}\n${result.stderr}`);
      if (variant.status === 1) {
        assert.match(result.stdout, /FAIL 本地标记/, variant.label);
        assert.match(result.stdout, /命令值被改写/, variant.label);
        assert.match(result.stdout, /SKIP（跳过，非通过）/, variant.label);
        assert.match(result.stderr, /SKIP 不吞失败，退出码 1/, variant.label);
      } else {
        assert.match(result.stdout, /PASS 本地标记/, variant.label);
        assert.match(result.stdout, /SKIP（跳过，非通过）/, variant.label);
      }
    } finally {
      rmSync(isolated, { recursive: true, force: true });
    }
  }
});

test("explicit INFRA_UPGRADE_DIR pointing at a missing path still fails exit 2, no skip", () => {
  const root = mkdtempSync(join(tmpdir(), "institution-check-explicit-"));
  try {
    const result = spawnSync(process.execPath, [SCRIPT], {
      encoding: "utf8",
      timeout: 15_000,
      env: { ...process.env, INFRA_UPGRADE_DIR: join(root, "no-such-infra-upgrade") },
    });
    assert.equal(result.status, 2, `${result.stdout}\n${result.stderr}`);
    assert.match(result.stderr, /已显式配置但外部仓不完整/);
    assert.match(result.stderr, /未运行任何子程序，不跳过/);
    assert.doesNotMatch(result.stdout, /SKIP/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("fails closed when external source files are missing", () => {
  const value = fixture();
  try {
    rmSync(join(value.infra, "review-gate", "rules_registry.json"));
    const result = runCheck(value);
    assert.equal(result.status, 2, `${result.stdout}\n${result.stderr}`);
    assert.match(result.stderr, /缺少 .*rules_registry\.json/);
    assert.match(result.stderr, /未运行任何子程序/);
    assert.equal(existsSync(value.summaryMarker), false);
  } finally {
    removeFixture(value);
  }
});

test("propagates a failing external selftest", () => {
  const value = fixture();
  try {
    const result = runCheck(value, { failReview: true });
    assert.equal(result.status, 1, `${result.stdout}\n${result.stderr}`);
    assert.match(result.stdout, /FAIL review_gate\.py selftest/);
    assert.equal(existsSync(value.summaryMarker), false);
  } finally {
    removeFixture(value);
  }
});

test("rejects a dry-run that writes its output or reports unhealthy members", () => {
  for (const scenario of [{ writeDryOutput: true }, { writeDefaultHealth: true }, { badHealth: true }]) {
    const value = fixture();
    try {
      const result = runCheck(value, scenario);
      assert.equal(result.status, 1, `${result.stdout}\n${result.stderr}`);
      assert.match(result.stdout, /FAIL member_health\.py 隔离 dry-run/);
    } finally {
      removeFixture(value);
    }
  }
});
