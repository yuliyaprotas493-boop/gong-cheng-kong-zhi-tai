// CSS 按压双 scale / reduced-motion 守卫（2026-12-19 加速前端续）
// 规则：独立 scale 属性的 :active 规则必须同规则 transform:none，
// 否则与全局 button:active transform .97/.98 叠乘；
// refine.css 全局 reduced-motion 必须清按压静态缩放（只关 transition 会瞬跳）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const cssFiles = [];
(function walk(dir) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name);
    if (e.isDirectory()) walk(p);
    else if (e.name.endsWith(".css")) cssFiles.push(p);
  }
})("src");

test("active scale 规则不与全局 transform 叠乘", () => {
  const bad = [];
  for (const f of cssFiles) {
    const s = readFileSync(f, "utf8");
    for (const m of s.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const [, sel, body] = m;
      // scale:1 是归一清零，不叠乘，豁免
      const scaleVal = body.match(/(?<![-\w])scale\s*:\s*([0-9.]+)/)?.[1];
      if (sel.includes(":active") && scaleVal && scaleVal !== "1" && !body.includes("transform")) {
        bad.push(`${f}: ${sel.trim().slice(-80)}`);
      }
    }
  }
  assert.deepEqual(bad, []);
});

test("active scale 规则特异性不低于全局 button 按压", () => {
  // 全局 button:active:not(:disabled) 特异性 (0,2,1)；同规则 transform:none
  // 特异性更低时压不过，仍双缩（刑部封驳 .compact-catalog-trigger:active (0,2,0)）。
  const spec = (sel) => {
    let a = 0, b = 0, c = 0;
    const s = sel.replace(/:not\(([^)]*)\)/g, "$1"); // :not 本身不计，参数计
    a += (s.match(/#[\w-]+/g) || []).length;
    b += (s.match(/\.[\w-]+/g) || []).length;
    b += (s.match(/\[[^\]]+\]/g) || []).length;
    b += (s.match(/:(?!:)[a-z-]+/g) || []).length;
    c += (s.match(/::[a-z-]+/g) || []).length;
    c += (s.replace(/#[\w-]+|\.[\w-]+|\[[^\]]+\]|::?[a-z-]+(\([^)]*\))?/g, " ")
      .match(/(^|[\s>+~])([a-z][\w-]*)/g) || []).length;
    return [a, b, c];
  };
  const ge = (x, y) => x[0] > y[0] || (x[0] === y[0] && (x[1] > y[1] || (x[1] === y[1] && x[2] >= y[2])));
  const bad = [];
  for (const f of cssFiles) {
    const s = readFileSync(f, "utf8");
    for (const m of s.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const [, sel, body] = m;
      const scaleVal = body.match(/(?<![-\w])scale\s*:\s*([0-9.]+)/)?.[1];
      if (!sel.includes(":active") || !scaleVal || scaleVal === "1") continue;
      if (!/transform\s*:\s*none/.test(body)) continue; // 上一测试已管
      if (/transform\s*:\s*none\s*!important/.test(body)) continue;
      for (const one of sel.split(",")) {
        const t = one.trim();
        // summary 无全局 transform 竞争，豁免；其余（含类名行如旧
        // .compact-catalog-trigger:active）一律须压得过全局，防漏网。
        const last = t.split(/[\s>+~]/).pop() || "";
        if (last.includes("summary") || last.includes("fold-head")) continue;
        if (!ge(spec(t), [0, 2, 1])) bad.push(`${f}: ${t} spec=${spec(t)}`);
      }
    }
  }
  assert.deepEqual(bad, []);
});

test("reduced-motion 全局清按压静态缩放", () => {
  const refine = readFileSync("src/refine.css", "utf8");
  const rm = refine.slice(refine.indexOf("@media (prefers-reduced-motion: reduce)"));
  assert.match(rm, /button:active[^{]*\{[^}]*transform:\s*none\s*!important[^}]*scale:\s*1\s*!important/);
  assert.match(rm, /summary:active/);
  assert.match(rm, /\.lc-searchbox-x:active\s*\{\s*transform:\s*translateY\(-50%\)\s*!important/);
});

test("键盘焦点环覆盖按钮/折叠头/链接", () => {
  const refine = readFileSync("src/refine.css", "utf8");
  assert.match(refine, /button:focus-visible[^{]*summary:focus-visible[^{]*\{[^}]*outline:\s*2px solid var\(--accent\)/);
});

test("active 子级 transform 规则必须有对应 reduced 清除", () => {
  // refine 全局 reduced 只清子级独立 scale 属性，不清子级
  // transform:scale()/translate；后者靠各组件自己的 reduced 块。
  // 本断言防新组件漏配（续批8-C 必改3）。定位型 transform
  // （switch 旋钮/chevron rotate）不在 :active 子级规则里，不受影响。
  const norm = (s) => s.replace(/\s+/g, " ").replace(/\s*([>+~])\s*/g, "$1").trim();
  // 按顶层逗号拆选择器表（跳过 ()/[]/引号内的逗号，如 :not()、属性值）
  const splitSels = (sel) => {
    const out = []; let depth = 0, q = null, cur = "";
    for (const ch of sel) {
      if (q) { cur += ch; if (ch === q) q = null; continue; }
      if (ch === '"' || ch === "'") { q = ch; cur += ch; continue; }
      if (ch === "(" || ch === "[") depth++;
      if (ch === ")" || ch === "]") depth--;
      if (ch === "," && depth === 0) { out.push(cur); cur = ""; continue; }
      cur += ch;
    }
    if (cur.trim()) out.push(cur);
    return out.map(norm).filter(Boolean);
  };
  // 抽出 reduced-motion 块（花括号配平），返回 {reduced 规则, 剩余 CSS}
  const extractReduced = (css) => {
    let rest = "", reduced = "", i = 0;
    const re = /@media[^{]*prefers-reduced-motion[^{]*\{/g;
    let m;
    while ((m = re.exec(css))) {
      rest += css.slice(i, m.index);
      let depth = 1, j = re.lastIndex;
      while (j < css.length && depth > 0) {
        if (css[j] === "{") depth++;
        else if (css[j] === "}") depth--;
        j++;
      }
      reduced += css.slice(re.lastIndex, j - 1) + "\n";
      i = j; re.lastIndex = j;
    }
    rest += css.slice(i);
    return { reduced, rest };
  };
  const rules = (css) => [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .map(([, sel, body]) => ({ sels: splitSels(sel.replace(/^[^;]*;/, "")), body }));
  // :active 后还有组合符+后代 = 子级规则（:active:not(...) 等伪类链先剥掉）
  const isChildActive = (sel) => {
    const idx = sel.indexOf(":active");
    if (idx < 0) return false;
    let tail = sel.slice(idx + ":active".length);
    // 剥紧跟的伪类链，如 :not(:disabled)
    for (;;) {
      const mm = tail.match(/^:[a-z-]+(\((?:[^()]|\([^()]*\))*\))?/);
      if (!mm) break;
      tail = tail.slice(mm[0].length);
    }
    return /^(\s|[>+~])/.test(tail) && tail.replace(/[\s>+~]/g, "").length > 0;
  };
  const cleared = new Set();
  const childRules = [];
  for (const f of cssFiles) {
    const css = readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    const { reduced, rest } = extractReduced(css);
    for (const r of rules(reduced)) {
      if (/transform\s*:\s*none/.test(r.body)) r.sels.forEach((s) => cleared.add(s));
    }
    for (const r of rules(rest)) {
      if (!/transform\s*:/.test(r.body) || /transform\s*:\s*none/.test(r.body)) continue;
      for (const s of r.sels) if (isChildActive(s)) childRules.push({ f, s });
    }
  }
  // 防断言空转：现有子级规则应被扫到（tab-inner/s-ico/wx-avatar 等）
  assert.ok(childRules.length >= 8, `子级 active 规则只扫到 ${childRules.length} 条，解析可能失效`);
  const bad = childRules.filter(({ s }) => !cleared.has(s))
    .map(({ f, s }) => `${f}: ${s} 无对应 reduced transform:none`);
  assert.deepEqual(bad, []);
});
