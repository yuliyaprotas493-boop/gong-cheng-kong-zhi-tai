export type WorkFilter = "all" | "running" | "pending";

const FILTER_LABELS: { key: WorkFilter; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "running", label: "执行中" },
  { key: "pending", label: "待处理" },
];

export function WorkTabs({
  value,
  onChange,
  counts,
}: {
  value: WorkFilter;
  onChange: (v: WorkFilter) => void;
  counts: { all: number; running: number; pending: number };
}) {
  return (
    <div
      role="group"
      aria-label="工作筛选"
      className="work-tabs-compact"
      style={{
        display: "flex",
        alignItems: "stretch",
        gap: 8,
        padding: 0,
        border: "none",
        background: "transparent",
      }}
    >
      {FILTER_LABELS.map(({ key, label }) => {
        const active = value === key;
        return (
          <button
            key={key}
            type="button"
            aria-pressed={active}
            aria-label={`${label}，${counts[key]} 件`}
            onClick={() => onChange(key)}
            style={{
              flex: 1,
              minWidth: 44,
              minHeight: 44, height: 44,
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              gap: 6,
              padding: "0 8px",
              border: "1px solid transparent",
              borderRadius: 0,
              cursor: "pointer",
              fontSize: 14,
              fontWeight: active ? 600 : 500,
              lineHeight: 1.2,
              whiteSpace: "nowrap",
              background: active ? "var(--accent)" : "var(--surface-alt)",
              color: active ? "var(--on-accent)" : "var(--text)",
              transition: "background-color 140ms ease, color 140ms ease",
            }}
          >
            <span>{label}</span>
            <span
              style={{
                fontSize: 12,
                fontWeight: 500,
                color: active ? "var(--on-accent)" : "var(--dim)",
                opacity: active ? 0.85 : 1,
                fontVariantNumeric: "tabular-nums",
              }}
            >
              {counts[key]}
            </span>
          </button>
        );
      })}
    </div>
  );
}

export function DecisionFrontHeader({
  index,
  total,
}: {
  index: number;
  total: number;
}) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "baseline",
        flexWrap: "wrap",
        gap: 4,
        color: "var(--dim)",
        fontSize: 12,
        lineHeight: 1.5,
        overflowWrap: "anywhere",
      }}
    >
      <span style={{ color: "var(--accent)", fontWeight: 600 }}>
        需要决定 · 第 {index}/{total} 件
      </span>
      <span>先看要定什么，证据在卡里折叠</span>
    </div>
  );
}
