// 独立入口：优先连接统一 Stage E 工作台服务；服务不存在时退回第 4 路 /api/goal-control 模式。
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { StageEEntry } from "./WorkbenchApp";

createRoot(document.getElementById("root")!).render(<StrictMode><StageEEntry /></StrictMode>);
