/**
 * C3/C7 评测对比表纯逻辑。
 *
 * 调查结论（仅引用统筹给出的真实来源）：
 * - 零必须显示真实零值，空值不得画成零；零基线涨跌只给方向与绝对变化，不计算涨跌百分比；任一前后值为空时不显示趋势：
 *   https://seeds.sproutsocial.com/patterns/dataviz/
 * - 区分零、缺失与不适用；缺失不得画成零；百分比变化必须注明口径：
 *   https://design.master.co/foundations/data-visualization
 * - 同时展示绝对变化与相对变化，不用百分比掩盖小基数：
 *   https://www.reochart.com/before-after-chart-generator
 * - 零、未测、测量失败不能混成同一种数值：
 *   https://magrios.com/blog/market-dashboards-that-lie-less
 * - 表格横滚、首列粘性、数字不截断及单行溢出由组件样式负责：
 *   https://www.zspacelabs.com/blogs/responsive-table-design
 *   https://developer.chrome.com/docs/modern-web-guidance/guides/ui-atoms/single-line-overflow
 *
 * 本工位约定：
 * - 接口值域为 number|null；0 是有效已测零值，未测与测量失败在当前接口无法细分；运行期传入的 undefined 与 NaN/Infinity 等非有限数同样按“待核对”处理，禁止伪装成 0。
 * - 任一 before/after 非有限（含 null/NaN/Infinity/undefined）：直接返回“待核对”。
 * - before 为负时基线口径不明确：返回“待核对（负基线，需上游确认）”，不计算变化。
 * - 零基线只展示带符号的绝对变化与方向，不计算相对变化。
 * - 绝对变化（差值）带正负号；方向由“↑/↓/→”与“上升/下降/持平”文字共同承担，不只依赖颜色。
 * - 正基线相对变化保留正负号并写明分母为“之前”；零基线不计算百分比。
 * - 当 unit 为 % 时，before/after 是百分比值，其绝对差按任务书约定使用“个百分点”展示，相对变化才使用 %。
 * - 输出文案不截断数字；是否显示不下由组件在自身容器内横滚处理。
 *
 * 接口无法区分“未测”和“测量失败”，按本工位约定合并为“待核对”。
 */

export const PENDING_LABEL = '待核对' as const;

export type ComparisonValue = number | null;

const NEGATIVE_BASELINE_PENDING = `${PENDING_LABEL}（负基线，需上游确认）`;

/** 紧贴数字、不插入空格的单位前缀（如 %、‰、°）。 */
const NO_SPACE_UNIT_PREFIX = /^[%％‰°℃]/u;

function normalizeUnit(unit: string): string {
  return typeof unit === 'string' ? unit.trim() : '';
}

/** 仅将 -0 归一为 0，不改写合法大整数或其他数字。 */
function normalizeNumber(value: number): number {
  return Object.is(value, -0) ? 0 : value;
}

function formatNumber(value: number): string {
  const normalized = normalizeNumber(value);
  if (Object.is(normalized, -0)) return '0';
  return String(normalized);
}

/** 非零差值显式带正负号；零值不带伪造符号。 */
function formatSignedNumber(value: number): string {
  const normalized = normalizeNumber(value);
  if (normalized === 0) return '0';

  const magnitude = formatNumber(Math.abs(normalized));
  return normalized > 0 ? `+${magnitude}` : `-${magnitude}`;
}

function joinUnit(numberText: string, unit: string): string {
  if (unit.length === 0) return numberText;

  return NO_SPACE_UNIT_PREFIX.test(unit)
    ? `${numberText}${unit}`
    : `${numberText} ${unit}`;
}

function isPercentUnit(unit: string): boolean {
  return unit === '%' || unit === '％';
}

/** 按任务书约定，百分比值的绝对差使用“个百分点”展示。 */
function absoluteDeltaUnit(unit: string): string {
  return isPercentUnit(unit) ? '个百分点' : unit;
}

/** 相对变化固定 1 位小数，并按正负号输出；四舍五入为零时不输出 -0.0%。 */
function formatSignedPercent(percent: number): string {
  const rounded = Number.parseFloat(percent.toFixed(1));
  const normalized = Object.is(rounded, -0) ? 0 : rounded;
  const fixed = normalized.toFixed(1);

  return normalized > 0 ? `+${fixed}%` : `${fixed}%`;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/**
 * 格式化单个值。
 * - null / undefined / 非有限数：待核对
 * - 0：真实零值，显示 0
 * - 其他：数字 + 单位
 */
export function formatValue(value: ComparisonValue, unit = ''): string {
  if (!isFiniteNumber(value)) {
    return PENDING_LABEL;
  }

  return joinUnit(formatNumber(value), normalizeUnit(unit));
}

/**
 * 格式化变化列。
 *
 * 规则：
 * 1. before 或 after 为 null / undefined / 非有限数：待核对。
 * 2. before < 0：待核对，并提示需上游确认负基线口径。
 * 3. before === 0：只展示带符号的绝对变化与方向，注明“基线为零”，不计算相对变化。
 * 4. before > 0：展示方向、带符号的绝对变化和相对变化百分比（1 位小数），并注明分母为“之前”。
 * 5. 零变化显示“持平”，不伪造涨跌方向。
 */
export function formatDelta(
  before: ComparisonValue,
  after: ComparisonValue,
  unit = '',
): string {
  if (!isFiniteNumber(before) || !isFiniteNumber(after)) {
    return PENDING_LABEL;
  }

  if (before < 0) {
    return NEGATIVE_BASELINE_PENDING;
  }

  const rawDelta = after - before;
  if (!Number.isFinite(rawDelta)) {
    return PENDING_LABEL;
  }

  const delta = normalizeNumber(rawDelta);
  const normalizedUnit = normalizeUnit(unit);
  const absoluteDeltaText = joinUnit(
    formatSignedNumber(delta),
    absoluteDeltaUnit(normalizedUnit),
  );

  if (delta === 0) {
    if (before === 0) {
      return `→ 持平 ${absoluteDeltaText}（基线为零）`;
    }

    return `→ 持平 ${absoluteDeltaText}（0.0%，以之前为分母）`;
  }

  const arrow = delta > 0 ? '↑' : '↓';
  const directionText = delta > 0 ? '上升' : '下降';

  if (before === 0) {
    return `${arrow} ${directionText} ${absoluteDeltaText}（基线为零）`;
  }

  const percent = (delta / before) * 100;

  if (!Number.isFinite(percent)) {
    return `${arrow} ${directionText} ${absoluteDeltaText}（相对变化超出可表示范围，以之前为分母）`;
  }

  return `${arrow} ${directionText} ${absoluteDeltaText}（${formatSignedPercent(percent)}，以之前为分母）`;
}
