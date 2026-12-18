import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

const distDir = resolve("dist");
const indexPath = resolve(distDir, "index.html");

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

console.log(`Pages build verified: ${jsBundles.length} JavaScript bundle(s), ${assetReferences.length} existing asset reference(s).`);
