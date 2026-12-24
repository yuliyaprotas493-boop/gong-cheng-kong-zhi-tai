// Stage E · 生成式工作台在主应用中的挂载入口。
// 只在用户点开时才懒加载 Stage E 代码（React.lazy 独立分包），不改变底栏五项与既有 D 阶段默认体验。
// 连接复用主应用所在 goal_web 服务的 owner key（与 /api/goal-control 同一鉴权边界），不另设第二套密钥。
import { Component, Suspense, lazy, useState, type ReactNode } from "react";

const StageEEntry = lazy(async () => {
  const m = await import("../stage-e-genui/WorkbenchApp");
  return { default: m.StageEEntry };
});

class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (this.state.failed) return <p role="alert" className="p-3 text-sm">生成式工作台加载失败，既有功能不受影响。</p>;
    return this.props.children;
  }
}

export function StageEMount({ kind }: { kind: string }) {
  const [open, setOpen] = useState(() => new URLSearchParams(location.search).get("stageE") === "1");
  if (kind !== "tasks" && kind !== "chat") return null;
  if (!open) {
    return (
      <div className="grp mb-3 overflow-hidden">
        <button type="button" data-testid="stage-e-open" className="flex min-h-[52px] w-full items-center justify-between gap-3 px-4 py-3 text-left"
          onClick={() => setOpen(true)}>
          <span className="text-sm font-semibold">生成式工作环境</span>
          <span className="text-xs text-[var(--dim)]">目标 · 进展 · 成果 · 决策 ↗</span>
        </button>
      </div>
    );
  }
  return (
    <section className="grp mb-3 overflow-hidden" data-testid="stage-e-panel" aria-label="生成式工作台">
      <div className="flex min-h-[48px] items-center justify-between border-b border-[var(--border)] px-4 py-2">
        <span className="text-sm font-semibold">生成式工作环境</span>
        <button type="button" className="min-h-[36px] px-2 text-xs font-medium text-[var(--accent)]" onClick={() => setOpen(false)}>收起</button>
      </div>
      <Boundary>
        <Suspense fallback={<p role="status" className="p-4 text-sm text-[var(--dim)]">正在加载生成式工作环境…</p>}>
          <StageEEntry embedded />
        </Suspense>
      </Boundary>
    </section>
  );
}
