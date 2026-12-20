// 第三刀拆分（编译型蜂群）：App 本体已拆到 src/app/（分块+hook 段+视图），此处只组装。
import { useAppSection1 } from "./app/app-section-1";
import { useAppSection2 } from "./app/app-section-2";
import { useAppSection3 } from "./app/app-section-3";
import { useAppSection4 } from "./app/app-section-4";
import { useAppSection5 } from "./app/app-section-5";
import { AppShell } from "./app/app-shell";

// s 为 App 局部变量袋：各 hook 段按原顺序执行并把产出并入 s，视图子组件从 s 读。
export function App() {
  const s: any = {};
  Object.assign(s, useAppSection1(s));
  Object.assign(s, useAppSection2(s));
  Object.assign(s, useAppSection3(s));
  Object.assign(s, useAppSection4(s));
  Object.assign(s, useAppSection5(s));
  return <AppShell s={s} />;
}
