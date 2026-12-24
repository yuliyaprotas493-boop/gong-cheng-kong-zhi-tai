import type { CSSProperties, ReactNode } from 'react';
import {formatValue,formatDelta} from './comparisonLogic';

/**
 * C3/C7 评测对比表（仅展示；数值计算在 comparisonLogic）。
 *
 * 本工位约定（非外部引用）：
 * - null 一律显示「待核对」，变化列也显示「待核对」；0 是有效数值，显示 0，不与空值混用。
 * - 变化列直接渲染 formatDelta 文案（逻辑层已包含唯一一组箭头方向信息），组件仅按方向赋予颜色，不以颜色作为唯一信号；百分比保留 1 位小数由 formatDelta 输出。
 * - 基线为 0 时不计算百分比，只显示绝对变化与 unit，并注明「基线为零」。
 * - 负基线不提前降级为「待核对」，直接采用逻辑层 formatDelta 文案。
 * - 百分比变化以「之前」为分母（写入 caption 与表头提示）；unit 为 % 时，绝对变化与相对变化的百分点/百分比区分交 formatDelta。
 *
 * 来源标注：
 * - 区分零/缺失、缺失不得画成零、百分比变化须注明口径：https://design.master.co/foundations/data-visualization
 * - 零显示 0，空值单独表达：https://seeds.sproutsocial.com/patterns/dataviz/
 * - 前后对比同时显示绝对值，不用百分比掩盖小基数：https://www.reochart.com/before-after-chart-generator
 * - 表格在自身容器横滚、首列粘性、数字永不截断、WCAG 1.4.10 二维布局例外：https://www.zspacelabs.com/blogs/responsive-table-design
 * - 单行溢出用省略号并保留 title 全文：https://developer.chrome.com/docs/modern-web-guidance/guides/ui-atoms/single-line-overflow
 * - 百分点与百分比换算的专项外部来源：未核实（本轮只落实口径约定与展示）。
 */

export type ComparisonRow = {
  label: string;
  before: number | null;
  after: number | null;
  unit: string;
};

export interface ComparisonTableProps {
  rows: ComparisonRow[];
  /** Parallel score horizons are not a before/after experiment. */
  scores?: boolean;
}

type Direction = 'up' | 'down' | 'flat';

const DIRECTION_META: Record<Direction, { color: string }> = {
  up: { color: '#166534' },
  down: { color: '#b91c1c' },
  flat: { color: '#475569' },
};

const visuallyHidden: CSSProperties = {
  position: 'absolute',
  width: 1,
  height: 1,
  padding: 0,
  margin: -1,
  overflow: 'hidden',
  clip: 'rect(0, 0, 0, 0)',
  clipPath: 'inset(50%)',
  whiteSpace: 'nowrap',
  border: 0,
};

const outerStyle: CSSProperties = {
  width: '100%',
  maxWidth: '100%',
  minWidth: 0,
  boxSizing: 'border-box',
  overflowX: 'auto',
  overflowY: 'hidden',
  border: '1px solid #cbd5e1',
  borderRadius: 8,
  backgroundColor: '#ffffff',
  boxShadow: '0 1px 2px rgba(15, 23, 42, 0.06)',
};

const tableStyle: CSSProperties = {
  width: '100%',
  minWidth: 640,
  borderCollapse: 'separate',
  borderSpacing: 0,
  tableLayout: 'auto',
  color: '#0f172a',
  fontSize: 14,
  lineHeight: 1.5,
};

const cellBase: CSSProperties = {
  padding: '10px 12px',
  verticalAlign: 'middle',
  borderBottom: '1px solid #e2e8f0',
  backgroundColor: '#ffffff',
};

const headerCellBase: CSSProperties = {
  ...cellBase,
  backgroundColor: '#f1f5f9',
  color: '#334155',
  fontWeight: 700,
  borderBottom: '1px solid #cbd5e1',
  whiteSpace: 'nowrap',
};

const stickyHeaderCell: CSSProperties = {
  ...headerCellBase,
  position: 'sticky',
  left: 0,
  zIndex: 2,
  textAlign: 'left',
  boxShadow: '1px 0 0 #cbd5e1',
};

const numericHeaderCell: CSSProperties = {
  ...headerCellBase,
  textAlign: 'right',
};

const numericCell: CSSProperties = {
  ...cellBase,
  textAlign: 'right',
  whiteSpace: 'nowrap',
  fontVariantNumeric: 'tabular-nums',
  overflow: 'visible',
};

const rowHeaderCell: CSSProperties = {
  ...cellBase,
  position: 'sticky',
  left: 0,
  zIndex: 1,
  textAlign: 'left',
  fontWeight: 500,
  boxShadow: '1px 0 0 #cbd5e1',
};

const changeCell: CSSProperties = {
  ...numericCell,
  minWidth: 190,
};

const labelTextStyle: CSSProperties = {
  display: 'block',
  minWidth: 96,
  maxWidth: 'clamp(140px, 26vw, 280px)',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
};

const pendingStyle: CSSProperties = {
  color: '#64748b',
  fontStyle: 'italic',
};

const deltaWrap: CSSProperties = {
  display: 'inline-flex',
  alignItems: 'baseline',
  justifyContent: 'flex-end',
  whiteSpace: 'nowrap',
  fontVariantNumeric: 'tabular-nums',
};

const emptyState: CSSProperties = {
  width: '100%',
  maxWidth: '100%',
  boxSizing: 'border-box',
  padding: '20px 16px',
  border: '1px dashed #cbd5e1',
  borderRadius: 8,
  color: '#475569',
  backgroundColor: '#f8fafc',
  textAlign: 'center',
};

function asText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return String(value);

  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    const candidate =
      record.text ?? record.formatted ?? record.label ?? record.value;

    if (typeof candidate === 'string' || typeof candidate === 'number') {
      return String(candidate);
    }
  }

  return value == null ? '' : String(value);
}

function getDirection(before: number, after: number): Direction {
  if (after > before) return 'up';
  if (after < before) return 'down';
  return 'flat';
}

function ensureZeroBaselineNote(text: string, before: number): string {
  if (before !== 0) return text;

  if (/基线为零|基线为\s*0|基准为零|基准为\s*0|零基线/.test(text)) {
    return text;
  }

  const normalized = text.trim();
  return normalized.length > 0
    ? `${normalized}；基线为零，不计算百分比`
    : '基线为零，不计算百分比';
}

function renderValueCell(value: number | null, unit: string): ReactNode {
  if (value === null) {
    return <span style={pendingStyle}>待核对</span>;
  }

  return asText(formatValue(value, unit));
}

function renderDeltaCell(row: ComparisonRow): ReactNode {
  const { before, after, unit } = row;

  if (
    typeof before !== 'number' ||
    typeof after !== 'number' ||
    !Number.isFinite(before) ||
    !Number.isFinite(after)
  ) {
    return <span style={pendingStyle}>待核对</span>;
  }

  const diff = after - before;
  if (!Number.isFinite(diff)) {
    return <span style={pendingStyle}>待核对</span>;
  }

  const rawDelta = asText(formatDelta(before, after, unit));
  const deltaText = ensureZeroBaselineNote(rawDelta, before);

  if (before < 0) {
    return (
      <span style={{ ...deltaWrap, ...pendingStyle }}>{deltaText}</span>
    );
  }

  const direction = getDirection(before, after);
  const meta = DIRECTION_META[direction];

  return (
    <span style={{ ...deltaWrap, color: meta.color }}>{deltaText}</span>
  );
}

export function ComparisonTable({ rows, scores = false }: ComparisonTableProps) {
  if (!Array.isArray(rows) || rows.length === 0) {
    return (
      <div role="status" aria-live="polite" style={emptyState}>
        暂无可对比数据
      </div>
    );
  }

  return (
    <div
      role="region"
      aria-label={scores ? "方案评分对比" : "评测对比表，可横向滚动"}
      tabIndex={0}
      style={outerStyle}
    >
      <table style={scores ? {...tableStyle, minWidth: 0} : tableStyle}>
        <caption style={visuallyHidden}>
          {scores ? "专业判断的近期与长期评分，缺失分值待核对。" :
            "变化为之后减之前。相对百分比以之前为分母，之前为 0 时不计算百分比。"}
        </caption>
        <thead>
          <tr>
            <th scope="col" style={stickyHeaderCell}>
              {scores ? "方案" : "指标"}
            </th>
            <th scope="col" style={numericHeaderCell}>
              {scores ? "近期" : "之前"}
            </th>
            <th scope="col" style={numericHeaderCell}>
              {scores ? "长期" : "之后"}
            </th>
            {!scores && <th
              scope="col"
              style={numericHeaderCell}
              title="变化 = 之后 − 之前；相对百分比以之前为分母，之前为 0 时不计算"
              aria-label="变化，之后减之前；相对百分比以之前为分母，之前为零时不计算"
            >
              变化
            </th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${row.label}-${index}`}>
              <th scope="row" style={rowHeaderCell}>
                <span style={scores ? {overflowWrap:"anywhere"} : labelTextStyle} title={row.label}>
                  {row.label}
                </span>
              </th>
              <td style={numericCell}>
                {renderValueCell(row.before, row.unit)}
              </td>
              <td style={numericCell}>
                {renderValueCell(row.after, row.unit)}
              </td>
              {!scores && <td style={changeCell}>{renderDeltaCell(row)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
