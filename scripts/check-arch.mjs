// 架构守卫（2026-12-15）：纯呈现层不许反向依赖业务层，防止越改越缠。
// 规则：src/ui/* 不得 import App/api/dashboard；新文件超 1200 行警告（App.tsx 是历史债，单列）。
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
let fail = 0;
for (const f of readdirSync("src/ui")) {
  const text = readFileSync(join("src/ui", f), "utf8");
  if (/from\s+["']\.\.\/(App|api|dashboard)["']/.test(text)) {
    console.error(`架构违规: src/ui/${f} 反向依赖业务层`); fail = 1;
  }
}
for (const f of readdirSync("src")) {
  const path = join("src", f);
  if (!statSync(path).isFile() || !/\.(tsx|ts)$/.test(f)) continue;
  const lines = readFileSync(path, "utf8").split("\n").length;
  if (lines > 1200 && f !== "App.tsx") console.warn(`警告: src/${f} ${lines} 行，考虑按功能拆分`);
  if (f === "App.tsx") console.warn(`历史债: src/App.tsx ${lines} 行，拆分路线见 docs/手机端组件选型.md`);
}
console.log(fail ? "架构检查失败" : "架构检查通过: ui 层无反向依赖");
process.exit(fail);
