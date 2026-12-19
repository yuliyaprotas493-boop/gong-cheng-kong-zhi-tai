// 制度集成检查：只运行外部仓库自带的隔离自测，不把源码关键词命中当作制度验收。
// 退役口径（2026-12-19）：外部仓 infra-upgrade 本机已缺失且无可恢复副本，
// 默认门禁正式退役——未显式设置 INFRA_UPGRADE_DIR 且默认路径缺文件时，
// 大声明 SKIP（集成自测未运行、非通过、非制度已验收）并以跳过语义 exit 0，
// 不再留永远 exit 2 的假门禁；显式设置 INFRA_UPGRADE_DIR 则视为配置承诺，
// 路径缺失/文件不全仍 exit 2 失败，不许跳过。默认路径文件齐全时照常真跑。
import {
  copyFileSync,
  existsSync,
  mkdtempSync,
  mkdirSync,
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

function main() {
  const explicitRoot = process.env.INFRA_UPGRADE_DIR?.trim() || "";
  const infraRoot = resolve(expandHome(explicitRoot || DEFAULT_INFRA_ROOT));
  console.log("制度集成自测（隔离运行；不等同于七项制度独立验收）");
  console.log(`infra-upgrade：${infraRoot}${explicitRoot ? "（INFRA_UPGRADE_DIR 显式配置）" : "（默认路径，未显式配置）"}`);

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
  let failures = 0;

  const report = (label, ok, detail) => {
    console.log(`${ok ? "PASS" : "FAIL"} ${label}：${detail}`);
    if (!ok) failures += 1;
  };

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
      ? "集成自测通过：4 项检查通过；不代表七项制度已独立验收。"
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
