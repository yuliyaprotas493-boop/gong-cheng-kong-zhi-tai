import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // 相对路径：构建出的 dist 丢到任何静态目录都能打开。
  base: "./",
});
