import { webDistribution } from "./scripts/web-distribution.mjs";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const stageEApiTarget = (globalThis as unknown as { process?: { env?: Record<string, string | undefined> } }).process?.env?.STAGE_E_API_TARGET || "http://127.0.0.1:18765";

// 首屏 CSS 异步生效（2026-12-18 加载慢急修）：index.css 约 183kB 以
// <link rel="stylesheet"> 进 head 时是渲染阻塞的——实测慢网（1.6Mbps）
// 下 index.html 里的骨架要等它下完才首绘（骨架可见 3.15 秒），骨架
// 等于白做。改为 preload 异步加载、到货切 stylesheet：骨架（内联
// 样式）先绘，CSS 与 JS 并行下载，通常赶在 React 挂载前生效；极端
// 情况下真界面先以无增补样式呈现一瞬、CSS 到后补齐。noscript 兜底
// 保持原阻塞加载。懒 chunk 的 CSS 由 JS 动态注入，不受此影响。
const asyncFirstScreenCss = {
  name: "async-first-screen-css",
  transformIndexHtml(html: string) {
    // 只异步首屏 index-*.css（刑部条件）：将来新增的首屏关键 CSS
    // 不被误异步；加载失败 onerror 切回 stylesheet 重试一次，
    // 再失败也明标在 console，不静默缺样式。
    return html.replace(
      /<link rel="stylesheet"([^>]*href="[^"]*\/index-[^"/]*\.css"[^>]*)>/g,
      '<link rel="preload" as="style"$1 ' +
        'onload="this.onload=null;this.onerror=null;this.rel=\'stylesheet\'" ' +
        // 只切 rel 不重发请求（实测 sheet 仍空），须新建 link 重试。
        'onerror="this.onerror=null;this.onload=null;' +
        'var l=document.createElement(\'link\');l.rel=\'stylesheet\';l.href=this.href;' +
        'document.head.appendChild(l);' +
        'console.warn(\'[boot] 首屏 CSS 加载失败，已新建 link 重试\')">' +
        '<noscript><link rel="stylesheet"$1></noscript>',
    );
  },
};

// 构建提速（2026-12-20）：vite 本体已换 rolldown-vite（Rust 打包器，
// package.json 别名，API 与 Vite 7 一致）；plugin-react 只为 dev 的
// Fast Refresh 服务，build 时它对每个文件跑一遍 Babel 却不改变产物
// （副本实测去掉后 dist 逐字节一致），故只在 serve 时挂。JSX 转译由
// rolldown 内置 oxc 完成。若将来升 Vite 8（原生 rolldown）删别名即可。
export default defineConfig(({ command }) => ({
  plugins: [
    ...(command === "serve" ? [react()] : []),
    tailwindcss(),
    asyncFirstScreenCss,
    ...(command === "build" ? [webDistribution()] : []),
  ],
  // 相对路径：构建出的 dist 丢到任何静态目录都能打开。
  base: "./",
  // 首屏分包（2026-12-18 兵部路A）：只做不改 UI 的构建层瘦身。
  // 原 esbuild legalComments/drop 配置在 rolldown 下不生效且类型不认，
  // 已删：oxc 压缩默认同样丢 debugger 与 license 注释（实测产物无两者）。
  build: {
    copyPublicDir: false, // 生产包只带构建图内资源，隔离本地供给和技能。
    // Tailwind v4 本就要求现代浏览器（color-mix/@property），JS 目标抬到
    // es2022 少做语法降级转译，主包更小、解析更快。es2022 ≈ Safari 15.4+/
    // Chrome 94+，与现有 CSS 浏览器门槛一致，不额外抬高门槛。
    target: "es2022",
    // 关掉 modulepreload polyfill：它被内联进主包（约数百字节）只为给
    // 不支持 modulepreload 的旧浏览器做预加载；不支持的浏览器仍会经
    // import 正常加载 vendor，只是少一层预加载，不影响功能。支持的
    // 浏览器（Chrome 66+/Safari 17+/Firefox 115+）照常预加载 vendor。
    modulePreload: { polyfill: false },
    // CSS 按 chunk 切分（默认即 true，写明以免后人关掉）：main.tsx 里
    // 延后动态导入的子页样式单独成文件，不进首屏渲染阻塞的 index.css。
    cssCodeSplit: true,
    // 构建时不逐文件算 gzip（只影响构建速度与日志，不影响产物）。
    reportCompressedSize: false,
    // 压缩走 Rust：JS 用 oxc、CSS 用 lightningcss（rolldown-vite 支持；
    // 回退原版 vite 时须一并删掉这两行，原版不认 oxc）。
    minify: "oxc",
    cssMinify: "lightningcss",
    // 框架代码单独成包: 改业务代码时浏览器不用重下 React, 首屏少等。
    rollupOptions: {
      output: {
        // 函数式分包：对象式只匹配包名入口，react-dom/client 与 scheduler
        // 会漏回主包（实测主包背了整个 react-dom）。按路径把框架全收进
        // vendor，改业务代码时浏览器不用重下框架。只收首屏必用的
        // react-query，不收 react-virtual（仪表盘懒加载包里，首屏不背）。
        // 注：其余依赖只有 react-virtual 一个非首屏包，已随 dashboard
        // 懒加载 chunk 走；再细拆 vendor 只会多请求、首屏字节不变，故不拆。
        manualChunks(id) {
          if (!id.includes("node_modules")) return undefined;
          if (
            /node_modules\/(react|react-dom|scheduler)\//.test(id) ||
            id.includes("node_modules/@tanstack/react-query/") ||
            id.includes("node_modules/@tanstack/query-core/")
          ) {
            return "vendor";
          }
          return undefined;
        },
      },
    },
  },
  // 本地联调：把 /api 同源转发到本机 Stage E/F 后端（127.0.0.1:18765）。
  // 不改写 Host，后端的同源 Origin 校验与会话 cookie 才能按浏览器看到的来源通过。
  server: { proxy: { "/api": { target: stageEApiTarget, changeOrigin: false } } },
  preview: { proxy: { "/api": { target: stageEApiTarget, changeOrigin: false } } },
}));
