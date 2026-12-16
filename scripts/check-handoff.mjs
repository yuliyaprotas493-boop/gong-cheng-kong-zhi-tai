#!/usr/bin/env node
// 通用交接简报校验：frontmatter 必填、八节齐全顺序正确、疑似密钥拦截。
// 用法: node scripts/check-handoff.mjs <简报.md> [--allow-template]
import { readFileSync } from "node:fs";

const file = process.argv[2];
const allowTemplate = process.argv.includes("--allow-template");
if (!file) { console.error("用法: node scripts/check-handoff.mjs <简报.md>"); process.exit(2); }
const text = readFileSync(file, "utf8");
const errors = [], warnings = [];

const fm = text.match(/^---\n([\s\S]*?)\n---/);
if (!fm) errors.push("缺 frontmatter（--- 包裹的头部字段）");
else for (const k of ["handoff_id","created_at","from","to","task","stage","status","started_at","metrics"])
  if (!new RegExp(`^${k}:\\s*\\S`, "m").test(fm[1])) errors.push(`frontmatter 缺字段或为空: ${k}`);

const sections = ["1 目标","2 已定决定","3 已做","4 未做与下一步","5 文件与产物","6 风险与卡点","7 验收标准","8 回执要求"];
let last = -1;
for (const s of sections) {
  const i = text.indexOf(`## ${s}`);
  if (i < 0) errors.push(`缺章节: ## ${s}`);
  else if (i < last) errors.push(`章节顺序错误: ## ${s}`);
  else last = i;
}

// 疑似密钥：长随机串、常见密钥前缀、私钥头。只报位置不回显值。
const secretPatterns = [
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  /\b(sk|pk|ghp|gho|github_pat|xox[baprs])[-_][A-Za-z0-9_-]{16,}\b/,
  /\bAKIA[0-9A-Z]{16}\b/,
  /(api[_-]?key|secret|password|token)\s*[:=]\s*['"]?[A-Za-z0-9_\-./+]{12,}/i,
];
text.split("\n").forEach((line, n) => {
  if (secretPatterns.some((p) => p.test(line)))
    errors.push(`第 ${n + 1} 行疑似密钥混入（值已隐藏），简报不许带密钥`);
});

if (/<[^>\n]+>/.test(text) && !allowTemplate) warnings.push("还有 <占位符> 未填");
if (text.length > 6000) warnings.push(`简报 ${text.length} 字偏长，细节应进文件、简报只指路`);

for (const w of warnings) console.log("警告:", w);
if (errors.length) { for (const e of errors) console.error("错误:", e); process.exit(1); }
console.log(`通过: ${file}（八节齐全，frontmatter 完整，无疑似密钥）`);
