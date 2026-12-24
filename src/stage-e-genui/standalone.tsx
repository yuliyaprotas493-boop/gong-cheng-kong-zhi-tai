// 独立预览入口：集成前用于单独运行第 4 路候选，不改动现有 main.tsx / CompanyDesk。
// 集成方式见 docs/stage-e/track-4-genui.md：在既有入口按需懒加载 GenerativeWorkspace。
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { GenerativeWorkspace } from "./GenerativeWorkspace";

createRoot(document.getElementById("root")!).render(<StrictMode><GenerativeWorkspace pollMs={0} /></StrictMode>);
