import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // 相对路径：构建出的 dist 丢到任何静态目录都能打开。
  base: "./",
  build: {
    // 框架代码单独成包: 改业务代码时浏览器不用重下 React, 首屏少等。
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ["react", "react-dom", "@tanstack/react-query"],
        },
      },
    },
  },
});
