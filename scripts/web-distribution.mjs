// The release set is the observed browser graph, not every installed build tool.
import { createHash } from "node:crypto";
import { lstatSync, readFileSync, readdirSync, realpathSync, writeFileSync } from "node:fs";
import { join, relative, resolve, sep } from "node:path";

const NOTICE = "THIRD-PARTY-NOTICES.txt";
const SUMS = "SHA256SUMS";
const js = ["@tanstack/query-core", "@tanstack/react-query", "@tanstack/react-virtual",
  "@tanstack/virtual-core", "react", "react-dom", "scheduler"];
const tools = ["tailwindcss", "tailwindcss-safe-area", "vite", "rolldown"];
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const read = path => readFileSync(path, "utf8");
const normalized = path => path.split(sep).join("/");
const asset = /^assets\/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8}\.(?:css|js)$/;

function check(ok, message) {
  if (!ok) throw new Error("Web distribution: " + message);
}

function evidence(root, name, hash) {
  const bytes = readFileSync(join(root, "docs/provenance", name));
  check(sha(bytes) === hash, "review changed evidence " + name);
  return bytes.toString("utf8");
}

function provenance(root) {
  const index = evidence(root, "web.csv", "1b984b12a2be65d0652146401babb03bcec7ff6c42163d0400658565c9d8eff4");
  const reviewed = new Map();
  // Only these rows have plain filenames. The first digest is the local file.
  for (const row of index.split("\n")) {
    const path = row.split(",", 1)[0];
    if (!/^src\/(dsbot\/.*\.(js)|dsbot\/(LICENSE|NOTICE)|icons\.ts|platformLogos\.ts)$/.test(path)) continue;
    const hash = row.match(/,([a-f0-9]{64}),/)?.[1];
    if (!reviewed.has(path)) {
      check(sha(readFileSync(join(root, path))) === hash, "unreviewed change to " + path);
      reviewed.set(path, hash);
    }
  }
  check(reviewed.size === 24, "missing DS Bot or graphics evidence");
  return reviewed;
}

function installed(root, name) {
  const pkg = JSON.parse(read(join(root, "node_modules", name, "package.json")));
  check(pkg.name === (name === "vite" ? "rolldown-vite" : name), "unexpected package " + name);
  return pkg.name + "@" + pkg.version;
}

export function notices(root) {
  provenance(root);
  const runtime = evidence(root, "browser-licenses.txt", "50df2453b2786a253cdd8043a02649c3341d55340721806027f134dad1172362");
  const graphics = evidence(root, "graphics-licenses.txt", "bfdb6b3b81dc46508a752260454b5db4b6873cce8d8800e6518f11017926e4db");
  const [headers, ...rest] = runtime.split("\n");
  const versions = [...js, ...tools].map(name => installed(root, name));
  const covered = new Set(runtime.match(/(?:@tanstack\/)?[\w-]+@\d+\.\d+\.\d+(?:-beta\.\d+)?/g));
  for (const pkg of versions) check(covered.has(pkg), "license evidence missing for " + pkg);
  const selected = headers.split(" / ").filter(pkg => versions.includes(pkg)).join(" / ");
  const graphicsSections = graphics.split(/\n—{10,}\n/);
  check(graphicsSections.length === 5, "unexpected graphics evidence format");
  return [
    "工程控制台 · 网页第三方声明",
    "以下条款分别适用于对应第三方材料。项目自身许可、品牌权利与商业授权须另行核实。",
    "一　浏览器运行库、样式和构建辅助代码",
    "Rolldown 的第三方声明按原文保留，所列项目不一定整体进入本网页。",
    [selected, ...rest].join("\n"),
    "二　图标与平台标识",
    ...graphicsSections.slice(1, 4),
    "三　DS Bot 头像与动画 · 来源与修改说明",
    "Copyright 2026 Fei2411 and the DS Bot contributors",
    "https://github.com/Fei-Craft/DS-Bot/tree/f45bf59c9820616ed0d774d96eb2dc28f51a9288",
    "src/dsbot 的 20 个 JS 文件均添加了出处说明。原版 ds-bot/src/shared 下的 characters、inks、lru、motion-rest，ds-bot/src/client/effects.js 及其 avatar 目录的 14 个模块，正文保持原样。",
    "修改文件 src/dsbot/avatar-live-lazy.js 源自 app/ui/src/lazy-client/avatar-live-lazy.js，两处相对导入路径已适配本地目录。网页使用本地 React 组件和主题样式接入，构建时分包、转译并压缩。",
    "以下为上游 LICENSE 和完整 NOTICE。后者涵盖 DS Bot 整个项目，范围大于本网页所用模块。",
    "DS Bot LICENSE", read(join(root, "src/dsbot/LICENSE")),
    "DS Bot NOTICE", read(join(root, "src/dsbot/NOTICE")),
  ].join("\n\n") + "\n";
}

export function checkModules(root, ids) {
  const reviewed = provenance(root);
  const found = new Set();
  for (const id of ids) {
    if (id === "\0vite/preload-helper.js" || id === "rolldown:runtime") continue;
    const path = normalized(relative(root, realpathSync(id)));
    if (path === "index.html" || path === "shared/orca-artifact-policy.json") continue;
    if (path.startsWith("node_modules/")) {
      const pkg = js.find(name => path.startsWith("node_modules/" + name + "/"));
      check(pkg && !path.slice(13).includes("/node_modules/"), "unexpected browser dependency " + path);
      found.add(pkg);
    } else {
      check(/^src\/(?!dsh\/|skills\/)[\w./-]+\.(?:m?js|tsx?|jsx|css)$/.test(path), "unexpected module " + path);
      if (path.startsWith("src/dsbot/")) check(reviewed.has(path), "unreviewed avatar " + path);
      found.add(path);
    }
  }
  for (const name of [...js, ...reviewed.keys()]) {
    if (!/\/(LICENSE|NOTICE)$/.test(name)) check(found.has(name), "browser graph changed, missing " + name);
  }
}

function checksums(dir, names) {
  return [...names].sort().map(name => {
    check(name === "index.html" || name === NOTICE || asset.test(name), "unexpected output " + name);
    return sha(readFileSync(join(dir, name))) + "  " + name + "\n";
  }).join("");
}

export function verifyDistribution(root, dir, hiddenMaps = false) {
  const files = [];
  check(lstatSync(dir).isDirectory(), "unexpected dist path");
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory() && entry.name === "assets") {
      for (const child of readdirSync(join(dir, "assets"), { withFileTypes: true })) {
        check(child.isFile(), "non-file in assets " + child.name);
        if (hiddenMaps && child.name.endsWith(".map") && asset.test("assets/" + child.name.slice(0, -4))) continue;
        files.push("assets/" + child.name);
      }
    } else {
      check(entry.isFile(), "unexpected path " + entry.name);
      if (entry.name !== SUMS) files.push(entry.name);
    }
  }
  check(files.includes("index.html") && files.includes(NOTICE), "missing entry or notices");
  check(read(join(dir, NOTICE)) === notices(root), "notice or package version mismatch");
  check(read(join(dir, SUMS)) === checksums(dir, files), "file set or checksum mismatch");
}

export function webDistribution() {
  let root, hiddenMaps;
  return {
    name: "verified-web-distribution",
    enforce: "post",
    configResolved(config) {
      root = config.root;
      hiddenMaps = config.build.sourcemap === "hidden";
      check(!config.build.sourcemap || hiddenMaps, "only offline hidden source maps are supported");
    },
    generateBundle(_, bundle) {
      const ids = Object.values(bundle).flatMap(item => Object.keys(item.modules ?? {}));
      checkModules(root, ids);
      this.emitFile({type: "asset", fileName: NOTICE, source: notices(root)});
    },
    writeBundle(options, bundle) {
      const dir = resolve(root, options.dir);
      const files = Object.keys(bundle).filter(name => !(hiddenMaps && name.endsWith(".map")));
      writeFileSync(join(dir, SUMS), checksums(dir, files), {flag: "wx"});
      verifyDistribution(root, dir, hiddenMaps);
    },
  };
}
