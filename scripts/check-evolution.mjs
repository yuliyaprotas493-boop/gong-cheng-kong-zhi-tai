#!/usr/bin/env node
// 自动进化制度自检（只读，不联网，不改文件）：npm run check:evolution
// 只查文件层实查范围：定义标题全仓唯一、关键条款在定义处、
// 关键数值（记忆行数上限、抽查比例）只出现在定义处
// （更新记录豁免，见下）、模板与入口指针同行含「运行制度+第九节」。
// 通过只表示制度文本齐全，不证明定时/回填/评测等自动化已接通运行；
// 接通状态以运行制度第九节 9.9 与功能与真通状态.md 为准。
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => (existsSync(join(root, p)) ? readFileSync(join(root, p), "utf8") : null);
let fails = 0;
const line = (ok, text) => {
  if (!ok) fails += 1;
  console.log(`${ok ? "✓" : "✗"} ${text}`);
};

const DEF_FILE = "docs/运行制度-三省六部与BOT定制.md";
const HEADING = "## 九、自动进化（唯一定义处）";
const def = read(DEF_FILE);
line(def !== null && def.includes(HEADING), `唯一定义处在 ${DEF_FILE} 第九节`);

// 去重：全仓 .md 中该标题只能出现一次（跳过依赖与构建产物）。
const mdFiles = [];
const walk = (dir) => {
  for (const name of readdirSync(dir)) {
    if (["node_modules", "dist", ".git"].includes(name)) continue;
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p);
    else if (name.endsWith(".md")) mdFiles.push(p);
  }
};
walk(root);
const headingHits = mdFiles.filter((p) => readFileSync(p, "utf8").includes(HEADING));
line(
  headingHits.length === 1 && relative(root, headingHits[0]) === DEF_FILE,
  `自动进化标题全仓只定义一次（命中 ${headingHits.length} 处）`,
);

// 制度覆盖面：关键条款必须在唯一定义处出现。
const REQUIRED = [
  "审批默认开", "审查分级", "记忆硬上限", "归档只移动不删除",
  "复盘候选", "职能卡", "生命周期", "manifest", "禁止自动安装",
  "评测集", "失败即回归用例", "告警必须有收件人", "探针与判断分离",
  "拉取者开箱启用", "当前实现状态", "待接线", "Muse 本体自动迭代",
  // 刑部五条件闭环条款
  "审查归属表", "审查席自产互审", "本体不得自审", "明标待审、不落盘",
  "Curator 由吏部担任", "抽审只限不产生结论的原始读数留痕",
  "校验须 100% 覆盖", "不少于 5 条", "不足 5 条全审",
  "可调默认值", "首次月审", "本体活跃记忆",
  "规则默认生效", "程序拦截", "收件席空缺兜底", "直达用户",
  "处置时限", "首批用例来源与责任席",
];
for (const kw of REQUIRED) line(def !== null && def.includes(kw), `制度含条款：${kw}`);

// 关键数值只许出现在定义处，防多头口径。更新记录.md 豁免：
// 它记改动摘要、不是定义处，改第九节不必同步它（见制度 9.1 指针口径）。
const VALUE_PATTERNS = [/200\s*行/, /两成/];
const valueHits = [];
for (const p of mdFiles) {
  const rel = relative(root, p);
  if (rel === DEF_FILE || rel === "更新记录.md") continue;
  const body = readFileSync(p, "utf8");
  if (VALUE_PATTERNS.some((re) => re.test(body))) valueHits.push(rel);
}
line(
  valueHits.length === 0,
  `关键数值只在定义处（定义外命中 ${valueHits.length} 处${valueHits.length ? "：" + valueHits.join("、") : ""}，更新记录豁免）`,
);

// 指针须同行含「运行制度」+「第九节」，无关提及不算指针。
const hasPointer = (body) =>
  body !== null &&
  body.split("\n").some((l) => l.includes("运行制度") && l.includes("第九节"));

// 模板齐全且只指针引用、不另立定义。
const TEMPLATES = [
  "docs/templates/复盘候选模板.md",
  "docs/templates/技能manifest模板.md",
  "docs/templates/评测用例模板.md",
  "docs/templates/职能卡复审模板.md",
  "docs/templates/定期维护与告警清单模板.md",
];
for (const t of TEMPLATES) {
  line(hasPointer(read(t)), `模板在且同行指针引用运行制度第九节：${t}`);
}
const botTpl = read("docs/templates/BOT成员档案模板.md");
line(
  botTpl !== null && botTpl.includes("自动进化状态") && hasPointer(botTpl),
  "BOT 档案模板含自动进化字段且同行指针引用运行制度第九节",
);

// 各入口只放指针：同行含「运行制度」+「第九节」才算。
const POINTERS = [
  "AGENTS.md", "README.md", "skills/engineering-console/SKILL.md",
  "docs/Muse接入与板块对应.md", "功能与真通状态.md",
];
for (const p of POINTERS) {
  line(hasPointer(read(p)), `同行指针存在：${p} → 运行制度第九节`);
}

console.log(
  fails === 0
    ? "\n结论：制度文件层齐全。注意：这不证明自动化已接通；未接通项见运行制度 9.9，宿主接线并真测后才算启用。"
    : `\n结论：${fails} 项不齐，先修文件层再谈接线。`,
);
process.exitCode = fails > 0 ? 1 : 0;
