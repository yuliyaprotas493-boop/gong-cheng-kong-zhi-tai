// 第 4 路独立构建配置：只构建 stage-e-genui.html，不改动仓库既有 vite.config.ts。
import { defineConfig } from "vite";
import { resolve } from "path";

const root = resolve(".");
export default defineConfig({
  root,
  base: "./",
  build: {
    outDir: resolve(root, "dist-stage-e-genui"),
    emptyOutDir: true,
    copyPublicDir: false,
    rollupOptions: { input: resolve(root, "stage-e-genui.html") },
  },
});
