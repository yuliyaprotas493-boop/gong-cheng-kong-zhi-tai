// 制度集成检查：只运行外部仓库自带的隔离自测，不把源码关键词命中当作制度验收。
// 退役口径（2026-12-19）：外部仓 infra-upgrade 本机已缺失且无可恢复副本，
// 默认门禁正式退役——未显式设置 INFRA_UPGRADE_DIR 且默认路径缺文件时，
// 大声明 SKIP（集成自测未运行、非通过、非制度已验收）并以跳过语义 exit 0，
// 不再留永远 exit 2 的假门禁；显式设置 INFRA_UPGRADE_DIR 则视为配置承诺，
// 路径缺失/文件不全仍 exit 2 失败，不许跳过。默认路径文件齐全时照常真跑。
// 防吞失败（2026-12-19 邮箱意见P0）：本地标记（package.json 两命令接线 +
// docs/制度程序化.md 在位）先查并累积 failures；默认缺失 SKIP 早退前必须
// 查 failures，非 0 时以 exit 1 退出，SKIP 只跳过外部仓、不吞本地失败。
// 命令值精确比对（2026-12-20 邮箱意见P0 刑部条件2 返工）：两命令值须与
// 现行真实命令严格全等（不归一化空白、不认等价写法），改写为 echo ok 等
// 任意异值记 failure，堵只查键存在的假绿口。
import {
  copyFileSync,
  existsSync,
  mkdtempSync,
  mkdirSync,
  readFileSync,
  rmSync,
} from "node:fs";
import { homedir, tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));
const DEFAULT_INFRA_ROOT = join(homedir(), "workspace", "infra-upgrade");
const HEALTH_MEMBERS = ["workbuddy", "minimax", "codex", "opencode", "qoder"];
const HEALTH_DRY_RUN_MARKER = "dry-run 完成：未写生产 health.json";
const TIMEOUT_MS = 30_000;

function expandHome(path) {
  if (path === "~") return homedir();
  if (path.startsWith("~/") || path.startsWith("~\\")) {
    return join(homedir(), path.slice(2));
  }
  return path;
}

function requiredFiles(root) {
  return [
    ["派活程序", join(root, "cluster", "dispatch", "dispatch.py")],
    ["成员健康探测程序", join(root, "cluster", "dispatch", "member_health.py")],
    ["审核门禁程序", join(root, "review-gate", "review_gate.py")],
    ["审核规则注册表", join(root, "review-gate", "rules_registry.json")],
  ];
}

function isolatedEnvironment(cwd) {
  return {
    HOME: cwd,
    PATH: "/usr/local/bin:/usr/bin:/bin",
    TMPDIR: cwd,
    TMP: cwd,
    TEMP: cwd,
    PYTHONNOUSERSITE: "1",
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONUTF8: "1",
    MAGPIE_API_KEY: "",
  };
}

function runPython(python, script, args, cwd) {
  const result = spawnSync(python, [script, ...args], {
    cwd,
    encoding: "utf8",
    timeout: TIMEOUT_MS,
    maxBuffer: 1024 * 1024,
    env: isolatedEnvironment(cwd),
  });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`.trim();
  if (result.error) {
    return { ok: false, code: result.status, output: `无法执行：${result.error.message}` };
  }
  return { ok: result.status === 0, code: result.status, output };
}

function passed(result, expectedOutput) {
  return result.ok && expectedOutput(result.output);
}

// 本地标记：检查器自身在仓内的接线与口径文档。任一缺失/接线断裂都记
// failure，外部仓 SKIP 不许把这类本地失败吞成 exit 0。两命令不只查键
// 存在，值须与现行真实命令严格全等（刑部条件2）：改写为 echo ok 等异值
// 即 failure，CI 两步不许假绿。命令真要变更时同步改此处期望值并送审。
const EXPECTED_SCRIPTS = {
  "check:institution": "node scripts/check-institution.mjs",
  "test:institution-check": "node --test scripts/test-check-institution.mjs",
};

function localMarkerFailures() {
  const root = resolve(SCRIPT_DIR, "..");
  const problems = [];
  try {
    const pkg = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
    for (const [name, expected] of Object.entries(EXPECTED_SCRIPTS)) {
      const actual = pkg.scripts?.[name];
      if (actual === undefined) {
        problems.push(`package.json 缺 ${name} 接线`);
      } else if (actual !== expected) {
        // 回显实际值便于定位；转义控制字符并截断，防日志注入/刷屏。
        const shown = JSON.stringify(String(actual)).slice(0, 120);
        problems.push(`package.json ${name} 命令值被改写：期望 ${JSON.stringify(expected)}，实际 ${shown}`);
      }
    }
  } catch (error) {
    problems.push(`package.json 读不到或不可解析：${error.message}`);
  }
  if (!existsSync(join(root, "docs", "制度程序化.md"))) {
    problems.push("docs/制度程序化.md 缺失（退役/SKIP 口径文档不在位）");
  }
  return problems;
}

function main() {
  const explicitRoot = process.env.INFRA_UPGRADE_DIR?.trim() || "";
  const infraRoot = resolve(expandHome(explicitRoot || DEFAULT_INFRA_ROOT));
  console.log("制度集成自测（隔离运行；不等同于七项制度独立验收）");
  console.log(`infra-upgrade：${infraRoot}${explicitRoot ? "（INFRA_UPGRADE_DIR 显式配置）" : "（默认路径，未显式配置）"}`);

  // failures 在任何早退（SKIP/explicit exit 2）之前就开始累积，早退前必查。
  let failures = 0;
  const report = (label, ok, detail) => {
    console.log(`${ok ? "PASS" : "FAIL"} ${label}：${detail}`);
    if (!ok) failures += 1;
  };
  const localProblems = localMarkerFailures();
  report("本地标记", localProblems.length === 0,
    localProblems.length === 0
      ? "package.json 两命令值与现行真实命令精确一致、docs/制度程序化.md 在位"
      : localProblems.join("；"));

  const files = requiredFiles(infraRoot);
  const missing = files.filter(([, path]) => !existsSync(path));
  if (missing.length > 0 && !explicitRoot) {
    // 退役默认门禁：跳过必须喊得比通过还响，禁止读成已验收。
    console.log("================================================================");
    console.log("SKIP（跳过，非通过）：外部仓未提供，集成自测未运行。");
    console.log("check:institution 默认门禁已正式退役（2026-12-19）：本机默认路径");
    console.log("缺失外部仓 infra-upgrade 必需文件，未运行任何子程序；");
    console.log("本结果不代表制度已验收，也不代表集成自测通过。");
    for (const [label, path] of missing) console.log(`  未提供 ${label}：${path}`);
    console.log("恢复真跑：备齐完整外部仓后显式设置");
    console.log("  INFRA_UPGRADE_DIR=/完整路径/infra-upgrade npm run check:institution");
    console.log("显式配置后路径缺失/文件不全仍 exit 2 失败，不会跳过。");
    console.log("================================================================");
    // 早退前查 failures：SKIP 只跳过外部仓，本地标记失败不许被吞成 exit 0。
    if (failures > 0) {
      console.error(`FAIL 本地标记 ${failures} 项失败：SKIP 不吞失败，退出码 1。`);
      return 1;
    }
    return 0;
  }
  if (missing.length > 0) {
    for (const [label, path] of missing) console.error(`FAIL ${label}：缺少 ${path}`);
    console.error("INFRA_UPGRADE_DIR 已显式配置但外部仓不完整：请指向完整的 infra-upgrade 仓库根目录；未运行任何子程序，不跳过。");
    return 2;
  }

  const [, dispatchSource] = files[0];
  const [, healthSource] = files[1];
  const [, reviewSource] = files[2];
  const [, rulesSource] = files[3];
  const python = process.env.INSTITUTION_PYTHON?.trim() || "python3";
  const scratch = mkdtempSync(join(tmpdir(), "institution-check-"));

  try {
    const dispatchDir = join(scratch, "cluster", "dispatch");
    const reviewDir = join(scratch, "review-gate");
    mkdirSync(dispatchDir, { recursive: true });
    mkdirSync(reviewDir, { recursive: true });

    const dispatchCopy = join(dispatchDir, basename(dispatchSource));
    const healthCopy = join(dispatchDir, basename(healthSource));
    const reviewCopy = join(reviewDir, basename(reviewSource));
    copyFileSync(dispatchSource, dispatchCopy);
    copyFileSync(healthSource, healthCopy);
    copyFileSync(reviewSource, reviewCopy);
    copyFileSync(rulesSource, join(reviewDir, basename(rulesSource)));

    const dispatchTest = runPython(python, dispatchCopy, ["selftest"], dispatchDir);
    report("dispatch.py selftest", passed(dispatchTest, (output) => output === "PASS"),
      `退出码=${dispatchTest.code}，输出=${dispatchTest.output || "（空）"}`);

    const isolatedHealthOutput = join(dispatchDir, "health-output.json");
    const healthTest = runPython(python, healthCopy,
      ["--dry-run", "--output", isolatedHealthOutput], dispatchDir);
    let healthOk = healthTest.ok;
    let healthDetail = `退出码=${healthTest.code}`;
    if (healthOk) {
      const markerIndex = healthTest.output.lastIndexOf(HEALTH_DRY_RUN_MARKER);
      const linesAfterMarker = markerIndex < 0 ? [] : healthTest.output.slice(markerIndex + HEALTH_DRY_RUN_MARKER.length).trim();
      try {
        const payload = markerIndex < 0 ? null : JSON.parse(healthTest.output.slice(0, markerIndex).trim());
        healthOk = Boolean(payload)
          && HEALTH_MEMBERS.every((member) => payload[member]?.ok === true && payload[member]?.status === "在岗")
          && linesAfterMarker === ""
          && !existsSync(isolatedHealthOutput)
          && !existsSync(join(dispatchDir, "health.json"));
        if (!existsSync(isolatedHealthOutput) && !existsSync(join(dispatchDir, "health.json"))) {
          healthDetail += `，dry-run 输出结构有效，未写入隔离输出文件`;
        } else {
          healthDetail += `，dry-run 意外写入输出文件`;
        }
      } catch (error) {
        healthOk = false;
        healthDetail += `，dry-run 输出无效：${error.message}`;
      }
    } else {
      healthDetail += `，输出=${healthTest.output || "（空）"}`;
    }
    report("member_health.py 隔离 dry-run", healthOk, healthDetail);

    const reviewTest = runPython(python, reviewCopy, ["selftest"], reviewDir);
    report("review_gate.py selftest", passed(reviewTest, (output) => output === "PASS"),
      `退出码=${reviewTest.code}，输出=${reviewTest.output || "（空）"}`);

    const forbiddenState = [
      join(dispatchDir, "ledger.jsonl"),
      join(dispatchDir, "render-params.jsonl"),
      join(dispatchDir, "health.json"),
      join(reviewDir, "gate-state.json"),
      join(reviewDir, "audit.jsonl"),
      join(reviewDir, ".review-gate.lock"),
    ].filter(existsSync);
    report("隔离数据边界", forbiddenState.length === 0,
      forbiddenState.length === 0 ? "未发现写入隔离副本默认账本或门禁状态" : `发现意外写入：${forbiddenState.join("、")}`);

    console.log(failures === 0
      ? "集成自测通过：本地标记与 4 项外部检查通过；不代表七项制度已独立验收。"
      : `集成自测失败：${failures} 项未通过。`);
    return failures === 0 ? 0 : 1;
  } catch (error) {
    console.error(`FAIL 检查器异常：${error.message}`);
    return 1;
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = main();
}
