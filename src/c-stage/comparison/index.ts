import type { ComponentProps } from 'react';
import type { ComparisonTable } from './ComparisonTable';

export { ComparisonTable } from './ComparisonTable';
export type { ComparisonRow } from './ComparisonTable';
export type ComparisonTableProps = ComponentProps<typeof ComparisonTable>;
export { formatDelta, formatValue } from './comparisonLogic';
