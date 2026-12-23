import assert from "node:assert/strict";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import { checkModules, notices, verifyDistribution } from "./web-distribution.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const read = path => readFileSync(path, "utf8");
const temporary = t => {
  const dir = mkdtempSync(join(tmpdir(), "console-pages-"));
  t.after(() => rmSync(dir, {recursive: true, force: true}));
  return dir;
};

test("production output contains only the selected assets, notices and checksums", async t => {
  const dir = temporary(t);
  const publicDir = join(dir, "public");
  const outDir = join(dir, "dist");
  mkdirSync(join(publicDir, "skills"), {recursive: true});
  writeFileSync(join(publicDir, "skills/SKILL.md"), "synthetic-private-marker");
  writeFileSync(join(publicDir, ".env"), "synthetic-private-marker");
  await build({root, publicDir, logLevel: "error", build: {outDir}});
  const verify = () => verifyDistribution(root, outDir);
  verify();
  const path = join(outDir, "THIRD-PARTY-NOTICES.txt");
  const text = read(path);
  for (const name of ["LICENSE", "NOTICE"]) {
    assert.ok(text.includes(read(join(root, "src/dsbot", name))));
  }
  assert.match(text, /avatar-live-lazy\.js.*两处相对导入路径/);
  assert.match(text, /2020 Evan Wallace/);
  assert.match(text, /Paweł Kuna/);
  assert.match(text, /mingcute_icon@2\.9\.72/);
  assert.match(text, /@lobehub\/icons-static-svg@1\.107\.0/);
  assert.doesNotMatch(text, /lucide-static@|feather-icons@|synthetic-private-marker/);
  const version = JSON.parse(read(join(root, "node_modules/@tanstack/query-core/package.json"))).version;
  assert.deepEqual(text.match(/@tanstack\/query-core@[\d.]+/g), ["@tanstack/query-core@" + version]);
  await t.test("missing or modified notice is rejected", () => {
    rmSync(path);
    assert.throws(verify, /missing entry or notices/);
    writeFileSync(path, text.slice(0, -1));
    assert.throws(verify, /notice or package version/);
    writeFileSync(path, text);
  });
  await t.test("untracked files, hidden data and symbolic links are rejected", () => {
    for (const file of ["SKILL.md", ".env", "assets/fake-12345678.js", "assets/app.js.map", "foo.example.json"]) {
      const target = join(outDir, file);
      writeFileSync(target, '{"demo":true}');
      assert.throws(verify, /unexpected output|checksum mismatch/);
      rmSync(target);
    }
    const link = join(outDir, "assets/linked-12345678.js");
    symlinkSync(path, link);
    assert.throws(verify, /non-file/);
    rmSync(link);
    verify();
  });
  await t.test("missing lazy chunks are detected even if absent from HTML", () => {
    const chunk = readdirSync(join(outDir, "assets")).find(file => file.startsWith("live-") && file.endsWith(".js"));
    assert.ok(chunk);
    rmSync(join(outDir, "assets", chunk));
    assert.throws(verify, /checksum mismatch/);
  });
});

test("unapproved imports and modified evidence cannot be attributed silently", t => {
  const dir = temporary(t);
  for (const path of ["AGENTS.md", "src/dsh/host-primitives.tsx"]) {
    assert.throws(() => checkModules(root, [resolve(root, path)]), /unexpected module/);
  }
  cpSync(join(root, "src/dsbot"), join(dir, "src/dsbot"), {recursive: true});
  mkdirSync(join(dir, "docs/provenance"), {recursive: true});
  cpSync(join(root, "docs/provenance/web.csv"), join(dir, "docs/provenance/web.csv"));
  writeFileSync(join(dir, "src/dsbot/NOTICE"), "truncated");
  assert.throws(() => notices(dir), /unreviewed change/);
});
