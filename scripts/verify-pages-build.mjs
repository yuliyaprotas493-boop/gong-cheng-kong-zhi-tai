import { verifyDistribution } from "./web-distribution.mjs";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";

const distDir = resolve("dist");
const indexPath = resolve(distDir, "index.html");
verifyDistribution(resolve("."), distDir);

if (!existsSync(indexPath)) {
  throw new Error("Missing dist/index.html; production build did not create the site entry.");
}

const html = readFileSync(indexPath, "utf8");
if (html.includes("/src/main.tsx")) {
  throw new Error("dist/index.html still points to the Vite development entry /src/main.tsx.");
}

const references = [...html.matchAll(/(?:src|href)=["']([^"']+)["']/g)].map((match) => match[1]);
if (references.some((reference) => reference.startsWith("/assets/"))) {
  throw new Error("dist/index.html contains root-relative /assets paths, which break on project Pages URLs.");
}

const jsBundles = references.filter((reference) => /^\.\/assets\/[^/]+\.js$/.test(reference));
if (jsBundles.length === 0) {
  throw new Error("dist/index.html does not reference a generated JavaScript bundle under ./assets/.");
}

const assetReferences = references.filter((reference) => reference.startsWith("./assets/"));
const missingAssets = assetReferences.filter((reference) => !existsSync(resolve(distDir, reference)));
if (missingAssets.length > 0) {
  throw new Error(`Missing generated Pages assets: ${missingAssets.join(", ")}`);
}

// 拆公开出口: dist 只许前端壳与合成样例, 真实数据文件名出现即失败
const forbidden = readdirSync(distDir).filter((n) =>
  (n.endsWith("-live.json") && !n.endsWith(".example.json")) ||
  n === "console-snapshot.json" || n === "score-ledger.json");
if (forbidden.length > 0) {
  throw new Error(`dist contains real data files, refusing Pages publish: ${forbidden.join(", ")}`);
}
// 内容扫描防改名绕过: dist 根 json 非合成样例(demo=true)一律拒
for (const n of readdirSync(distDir).filter((x) => x.endsWith(".json"))) {
  let doc = null;
  try { doc = JSON.parse(readFileSync(resolve(distDir, n), "utf8")); } catch {}
  if (!doc || doc.demo !== true) {
    throw new Error(`dist json is not a synthetic sample, refusing: ${n}`);
  }
}
console.log(`Pages build verified: ${jsBundles.length} JavaScript bundle(s), ${assetReferences.length} existing asset reference(s).`);
