// 独立壳替代原内部 SDK 的 OneScreen：一屏高、内容区填满。
// 改布局时改这里，或直接在 App.tsx 里换成普通 div。
import type { CSSProperties, ReactNode } from "react";

function Fill({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={className} style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>{children}</div>;
}

export function OneScreen({ children, className, maxWidth }: {
  children: ReactNode; className?: string; maxWidth?: string;
}) {
  const style: CSSProperties = {
    height: "100dvh", width: "100%", maxWidth: maxWidth || "100%",
    margin: "0 auto", display: "flex", flexDirection: "column",
  };
  return <div className={className} style={style}>{children}</div>;
}
OneScreen.Fill = Fill;
