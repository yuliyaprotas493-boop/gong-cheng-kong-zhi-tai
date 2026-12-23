export function CapBar({ shown, total, label }: { shown: number; total: number; label: string }) {
  const pct = total > 0 ? Math.min(100, Math.round((shown / total) * 100)) : 0;
  return (
    <div className="flex items-center gap-2.5">
      <span className="text-[22px] font-semibold leading-none tabular-nums text-[var(--text)]">
        {shown}
      </span>
      <span className="text-sm text-[var(--faint)]">/ {total} {label}</span>
      <span
        className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
        role="img"
        aria-label={`已显示 ${shown}，共 ${total} ${label}`}
      >
        <span className="bar-fill block h-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
      </span>
    </div>
  );
}

export function Plaque({ value, label, danger }: { value: string; label: string; danger?: boolean }) {
  return (
    <div className="rounded-[18px] border border-[var(--border)] bg-[var(--surface)] px-4 py-3.5">
      <p
        className="plaque-num font-bold leading-none tabular-nums"
        style={{ color: danger ? "var(--red)" : "var(--text)" }}
      >
        {value}
      </p>
      <p className="mt-1.5 text-[13px] text-[var(--dim)]">{label}</p>
    </div>
  );
}
