#!/usr/bin/env node
// F6续2返工：四方令牌指纹硬门（只读核查，部署重启 sse 前必过）。
//
// 背景（F6续清单，刑部 conditional 两条件返工）：换 sse 新版重启前，须
// 钉死文件、空间 action 实读文件、doctor 实读文件、watchdog 实读文件
// 四方 sha256 指纹一致才许重启。watchdog 不只是探活者，还是重启执行者
// （heal_sse 杀旧拉新）：其探活候选序与 doctor 相反（orca 在 data 前），
// orca 残留异值文件会让它对 sse 探活 403 判假活、反复杀拉，故必须入闸。
// 旧版 /meta 不验令牌，验不出令牌对错；令牌缺失/过短时服务端
// load_or_create_token 会静默新造，重启后与 action 所带值不一致即全 403。
//
// 硬规则：
// - 只读：绝不创建/写入/修复令牌文件（与服务端 load_or_create 相反），
//   缺失就是失败，不新造、不自动修复。
// - 只比 sha256 指纹：输出只有路径、权限、长度与指纹前 16 位，
//   令牌值（含前缀）永不进 stdout/stderr/JSON/报错。
// - action 在仓外、无默认：必须 --action 显式给出它实读的文件路径，
//   不给即判失败（不猜路径冒充四方一致）。
// - doctor 实读按 scripts/doctor.mjs 同一候选顺序解析
//   （env CONSOLE_HOST_TOKEN_FILE > backend/data > backend/orca）；
//   watchdog 实读按 backend/orca/watchdog.py 同一候选顺序解析
//   （env CONSOLE_HOST_TOKEN_FILE > backend/orca > backend/data）。
//   两者均读不到/trim 为空自动下一候选，但选中了哪个候选必须明标输出，
//   不许 fallback 静默掩盖不一致——指纹不同照样判失败，无候选可读判失败。
// - pinned 是服务端钉死文件，语义与服务端一致：lstat 判符号链接即
//   判失败（symlink_refused_by_server，服务端 load_or_create_token 对
//   符号链接一律拒读抛错），不跟随比对放行。action/doctor/watchdog
//   为纯读取方（其读取方跟随链接），符号链接保留明标指向后可放行。
// - trim 后长度 <32 判失败（服务端会静默新造，等于四方必不一致）；
//   含内部空白判失败；权限宽于 0600（group/other 有任何位）判失败。
//
// env 边界（明标，不宣称已消除）：硬门读的是本进程 env，须在与
// watchdog 相同 env 下跑（选 B 收敛即 env 未设）；env 不一致时结论
// 不代表 watchdog/sse 实读，第四方不消除此边界。
//
// 用法：
//   node scripts/check-token-fingerprint.mjs --action <action实读令牌文件>
//   可选：--pinned <钉死文件>（默认 env CONSOLE_HOST_TOKEN_FILE，
//         否则 backend/data/.sse-host-token，选B收敛口径，无 fallback）
//         --doctor-root <仓根>（默认本脚本所在仓；同时供 doctor 与
//         watchdog 两方候选解析）
//         --doctor-file <文件>（显式指定 doctor 实读，跳过候选解析）
//         --watchdog-file <文件>（显式指定 watchdog 实读，跳过候选解析）
//         --json
// 退出码：0 四方指纹一致且全过；1 硬门未过；2 用法错误。
// 部署流程：重启前跑一次，重启后（watchdog 拉起后）再跑一次，
// 防新造文件与在跑旧进程各用一份令牌；回滚重启前重跑。

import { createHash } from "node:crypto";
import { lstatSync, readFileSync, realpathSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const MIN_TOKEN_LEN = 32; // 与 sse_server.load_or_create_token 阈值一致
const MAX_TOKEN_FILE_BYTES = 4096;
const ENV_BOUNDARY = "硬门读本进程 env，须在与 watchdog 相同 env 下跑（选B即 env 未设）；"
  + "env 不一致时结论不代表 watchdog/sse 实读";

function fingerprintOf(trimmed) {
  return createHash("sha256").update(trimmed, "utf8").digest("hex");
}

// 只读检查单个令牌文件。返回结果对象，绝不含令牌值。
// serverParty=true（pinned）：符号链接与服务端同口径判失败，不跟随。
export function checkTokenFile(label, path, { serverParty = false } = {}) {
  const out = { label, path, ok: false, reasons: [] };
  let lst;
  try {
    lst = lstatSync(path);
  } catch {
    out.reasons.push("missing_or_unreadable");
    return out;
  }
  if (lst.isSymbolicLink()) {
    try { out.symlinkTo = realpathSync(path); } catch { /* 悬空链接无指向可标 */ }
    if (serverParty) {
      // 服务端 load_or_create_token 对符号链接一律拒读抛错，
      // 跟随比对放行等于重启即崩；不读目标、不出指纹。
      out.reasons.push("symlink_refused_by_server");
      return out;
    }
  }
  let st;
  try {
    st = statSync(path);
  } catch {
    out.reasons.push("missing_or_unreadable");
    return out;
  }
  if (!st.isFile()) {
    out.reasons.push("not_a_regular_file");
    return out;
  }
  out.mode = (st.mode & 0o777).toString(8).padStart(3, "0");
  if (process.platform !== "win32" && (st.mode & 0o077) !== 0) {
    out.reasons.push(`permissions_too_wide_${out.mode}_want_600`);
  }
  if (st.size > MAX_TOKEN_FILE_BYTES) {
    out.reasons.push("file_too_large");
    return out;
  }
  let trimmed;
  try {
    trimmed = readFileSync(path, "utf8").trim();
  } catch {
    out.reasons.push("missing_or_unreadable");
    return out;
  }
  // 长度按 Unicode 码点计，与服务端 Python len(tok) 一致；
  // JS .length 是 UTF-16 码元，16 个 emoji 会误判为 32 过关（真派审查抓到）。
  out.length = [...trimmed].length;
  if (out.length < MIN_TOKEN_LEN) {
    // 服务端对此会静默新造令牌，重启后必然与另三方不一致。
    out.reasons.push(`too_short_${out.length}_lt_${MIN_TOKEN_LEN}_server_would_regenerate`);
  }
  if (/\s/.test(trimmed)) {
    out.reasons.push("contains_whitespace");
  }
  // 令牌要进 HTTP 头：非可打印 ASCII（emoji/中文/控制符）服务端比对
  // 必 403 或编码不一致，直接判失败，不留口径差。
  if (trimmed.length > 0 && !/^[\x21-\x7e]+$/.test(trimmed)) {
    out.reasons.push("non_printable_ascii");
  }
  if (trimmed.length > 0) {
    out.fingerprint = fingerprintOf(trimmed).slice(0, 16);
    out._full = fingerprintOf(trimmed); // 仅内存比对，输出前剥离
  }
  out.ok = out.reasons.length === 0;
  return out;
}

// 按给定候选序解析实读文件，并记录每个候选的去向（读不到/trim 空下一候选）。
function resolveCandidates(candidates) {
  const tried = [];
  for (const cand of candidates) {
    if (!cand) {
      tried.push({ path: null, status: "env_unset" });
      continue;
    }
    let trimmed = "";
    try {
      trimmed = readFileSync(cand, "utf8").trim();
    } catch {
      tried.push({ path: cand, status: "missing_or_unreadable" });
      continue;
    }
    if (!trimmed) {
      tried.push({ path: cand, status: "empty" });
      continue;
    }
    tried.push({ path: cand, status: "selected" });
    return { path: cand, tried };
  }
  return { path: null, tried };
}

// doctor.mjs 同序：env > backend/data > backend/orca。
export function resolveDoctorFile(root, env = process.env) {
  return resolveCandidates([
    env.CONSOLE_HOST_TOKEN_FILE || null,
    join(root, "backend/data/.sse-host-token"),
    join(root, "backend/orca/.sse-host-token"),
  ]);
}

// watchdog.py 同序：env > backend/orca(HERE) > backend/data(HERE.parent/data)。
export function resolveWatchdogFile(root, env = process.env) {
  return resolveCandidates([
    env.CONSOLE_HOST_TOKEN_FILE || null,
    join(root, "backend/orca/.sse-host-token"),
    join(root, "backend/data/.sse-host-token"),
  ]);
}

export function runGate({ pinnedPath, actionPath, doctorRoot, doctorFile,
                          watchdogFile, env = process.env }) {
  const parties = [];
  parties.push(checkTokenFile("pinned", pinnedPath, { serverParty: true }));

  if (actionPath) {
    parties.push(checkTokenFile("action", actionPath));
  } else {
    parties.push({
      label: "action", path: null, ok: false,
      reasons: ["action_path_not_given_no_default_outside_repo"],
    });
  }

  let doctorResolution;
  if (doctorFile) {
    doctorResolution = { mode: "explicit", path: doctorFile };
    parties.push(checkTokenFile("doctor", doctorFile));
  } else {
    const { path, tried } = resolveDoctorFile(doctorRoot, env);
    doctorResolution = { mode: "doctor_candidates", path, tried };
    if (path) {
      parties.push(checkTokenFile("doctor", path));
    } else {
      parties.push({
        label: "doctor", path: null, ok: false,
        reasons: ["no_doctor_candidate_readable"],
      });
    }
  }

  let watchdogResolution;
  if (watchdogFile) {
    watchdogResolution = { mode: "explicit", path: watchdogFile };
    parties.push(checkTokenFile("watchdog", watchdogFile));
  } else {
    const { path, tried } = resolveWatchdogFile(doctorRoot, env);
    watchdogResolution = { mode: "watchdog_candidates", path, tried };
    if (path) {
      parties.push(checkTokenFile("watchdog", path));
    } else {
      parties.push({
        label: "watchdog", path: null, ok: false,
        reasons: ["no_watchdog_candidate_readable"],
      });
    }
  }

  const fulls = parties.map((p) => p._full || null);
  const allPresent = fulls.every(Boolean);
  const fingerprintsMatch = allPresent && fulls.every((f) => f === fulls[0]);
  const pass = fingerprintsMatch && parties.every((p) => p.ok);

  for (const p of parties) delete p._full;
  return { pass, fingerprintsMatch, parties, doctorResolution, watchdogResolution,
           envBoundary: ENV_BOUNDARY };
}

function parseArgs(argv) {
  const args = { json: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--json") args.json = true;
    else if (a === "--help" || a === "-h") args.help = true;
    else if (["--pinned", "--action", "--doctor-root", "--doctor-file",
              "--watchdog-file"].includes(a)) {
      const v = argv[++i];
      if (!v) return { error: `${a} 缺少参数值` };
      args[a.slice(2).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = v;
    } else return { error: `未知参数 ${a}` };
  }
  return args;
}

const HELP = `四方令牌指纹硬门（只读，只比 sha256 指纹，永不输出令牌值）
用法: node scripts/check-token-fingerprint.mjs --action <action实读令牌文件> [选项]
  --pinned <文件>        钉死文件（默认 env CONSOLE_HOST_TOKEN_FILE，否则 backend/data/.sse-host-token；符号链接判失败，服务端拒读）
  --action <文件>        空间 action 实读文件（仓外无默认，必填，缺失判失败）
  --doctor-root <仓根>   仓根（默认本仓；同时供 doctor 与 watchdog 候选解析）
  --doctor-file <文件>   显式指定 doctor 实读文件（跳过候选解析）
  --watchdog-file <文件> 显式指定 watchdog 实读文件（跳过候选解析）
  --json                 机器可读输出（不含令牌值）
doctor 候选序 env>backend/data>backend/orca；watchdog 候选序 env>backend/orca>backend/data，均明标选中候选。
env 边界：${ENV_BOUNDARY}。
退出码: 0 四方一致全过 / 1 硬门未过 / 2 用法错误`;

function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.error) {
    console.error(`用法错误：${args.error}\n${HELP}`);
    process.exitCode = 2;
    return;
  }
  if (args.help) {
    console.log(HELP);
    return;
  }
  const repoRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
  const pinnedPath = args.pinned
    || process.env.CONSOLE_HOST_TOKEN_FILE
    || join(repoRoot, "backend/data/.sse-host-token");
  const result = runGate({
    pinnedPath,
    actionPath: args.action || null,
    doctorRoot: args.doctorRoot ? resolve(args.doctorRoot) : repoRoot,
    doctorFile: args.doctorFile || null,
    watchdogFile: args.watchdogFile || null,
  });

  if (args.json) {
    console.log(JSON.stringify(result, null, 2));
  } else {
    console.log("四方令牌指纹硬门（只读，只比 sha256 指纹，不输出令牌值）：");
    for (const p of result.parties) {
      const fp = p.fingerprint ? `指纹 ${p.fingerprint}…` : "无指纹";
      const meta = [
        p.path || "(未给路径)",
        p.symlinkTo ? `→ ${p.symlinkTo}` : null,
        p.mode ? `权限 ${p.mode}` : null,
        p.length !== undefined ? `长度 ${p.length}` : null,
        fp,
      ].filter(Boolean).join("，");
      console.log(`${p.ok ? "✓" : "✗"} ${p.label}：${meta}`
        + (p.reasons.length ? `；未过原因：${p.reasons.join(", ")}` : ""));
    }
    if (result.doctorResolution.mode === "doctor_candidates") {
      const tried = result.doctorResolution.tried
        .map((t) => `${t.path || "(env未设)"}=${t.status}`).join("；");
      console.log(`doctor 候选解析（env>backend/data>backend/orca）：${tried}`);
    } else {
      console.log("doctor 实读：显式 --doctor-file 指定");
    }
    if (result.watchdogResolution.mode === "watchdog_candidates") {
      const tried = result.watchdogResolution.tried
        .map((t) => `${t.path || "(env未设)"}=${t.status}`).join("；");
      console.log(`watchdog 候选解析（env>backend/orca>backend/data）：${tried}`);
    } else {
      console.log("watchdog 实读：显式 --watchdog-file 指定");
    }
    console.log(`env 边界：${result.envBoundary}。`);
    console.log(result.pass
      ? "结论：硬门通过——四方指纹一致，可进入重启 sse 步骤（重启后须再跑一次）。"
      : `结论：硬门未过（指纹${result.fingerprintsMatch ? "一致但有单项未过" : "不一致或缺失"}）——禁止重启 sse，先按上面原因对齐四方单一来源。`);
  }
  process.exitCode = result.pass ? 0 : 1;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
