import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { formatValue, formatDelta } from './comparisonLogic.ts';

const INVALID_VALUES = [
  null,
  undefined,
  Number.NaN,
  Number.POSITIVE_INFINITY,
  Number.NEGATIVE_INFINITY,
];

function assertAtMostOneArrow(result) {
  const arrowCount = (result.match(/[▲↑▼↓→]/g) ?? []).length;
  assert.ok(
    arrowCount <= 1,
    `formatDelta 结果应至多包含 1 个方向箭头，实际包含 ${arrowCount} 个：${result}`,
  );
}

test('formatValue：null/undefined/NaN/Infinity 显示待核对，零值仍显示 0 与单位', () => {
  for (const value of INVALID_VALUES) {
    assert.equal(formatValue(value, '个'), '待核对');
  }

  const zero = formatValue(0, '个');
  assert.notEqual(zero, '待核对');
  assert.match(zero, /^0\s?个$/);

  assert.match(formatValue(12.5, 'ms'), /^12\.5\s?ms$/);
  assert.match(formatValue(10, '%'), /^10\s?%$/);
});

test('formatValue：全角 ％ 单位正常显示', () => {
  const result = formatValue(12.5, '％');
  assert.notEqual(result, '待核对');
  assert.match(result, /^12\.5\s?[%％]$/);
});

test('formatDelta：任一数值为 null/undefined/NaN/Infinity 时变化列显示待核对', () => {
  for (const invalid of INVALID_VALUES) {
    const invalidBaseline = formatDelta(invalid, 10, '个');
    const invalidCurrent = formatDelta(10, invalid, '个');
    assert.equal(invalidBaseline, '待核对');
    assert.equal(invalidCurrent, '待核对');
    assertAtMostOneArrow(invalidBaseline);
    assertAtMostOneArrow(invalidCurrent);
  }

  const bothNull = formatDelta(null, null, '个');
  assert.equal(bothNull, '待核对');
  assertAtMostOneArrow(bothNull);

  const bothUndefined = formatDelta(undefined, undefined, '个');
  assert.equal(bothUndefined, '待核对');
  assertAtMostOneArrow(bothUndefined);

  const nullAndUndefined = formatDelta(null, undefined, '个');
  assert.equal(nullAndUndefined, '待核对');
  assertAtMostOneArrow(nullAndUndefined);

  const undefinedAndNull = formatDelta(undefined, null, '个');
  assert.equal(undefinedAndNull, '待核对');
  assertAtMostOneArrow(undefinedAndNull);
});

test('formatDelta：负基线显示待核对', () => {
  const result1 = formatDelta(-1, 2, '个');
  assert.ok(result1.startsWith('待核对'));
  assert.match(result1, /负基线/);
  assertAtMostOneArrow(result1);

  const result2 = formatDelta(-10, -5, '次');
  assert.ok(result2.startsWith('待核对'));
  assert.match(result2, /负基线/);
  assertAtMostOneArrow(result2);

  const result3 = formatDelta(-0.1, 0, '%');
  assert.ok(result3.startsWith('待核对'));
  assert.match(result3, /负基线/);
  assertAtMostOneArrow(result3);
});

test('formatDelta：零基线不算百分比，显示绝对变化并注明基线为零', () => {
  const up = formatDelta(0, 5, '个');
  assert.match(up, /基线为零/);
  assert.match(up, /[▲↑]/);
  assert.match(up, /上升/);
  assert.match(up, /\+?5(?:\.0)?\s?个/);
  assert.doesNotMatch(up, /[%％]/);
  assert.doesNotMatch(up, /NaN|Infinity|∞/);
  assertAtMostOneArrow(up);

  const down = formatDelta(0, -2, '个');
  assert.match(down, /基线为零/);
  assert.match(down, /[▼↓]/);
  assert.match(down, /下降/);
  assert.match(down, /-?2(?:\.0)?\s?个/);
  assert.doesNotMatch(down, /[%％]/);
  assert.doesNotMatch(down, /NaN|Infinity|∞/);
  assertAtMostOneArrow(down);

  const flat = formatDelta(0, 0, '个');
  assert.match(flat, /基线为零/);
  assert.match(flat, /→/);
  assert.match(flat, /持平/);
  assert.doesNotMatch(flat, /[%％]/);
  assert.doesNotMatch(flat, /NaN|Infinity|∞/);
  assertAtMostOneArrow(flat);
});

test('formatDelta：正常变化显示绝对变化、分母口径与 1 位小数百分比', () => {
  const result = formatDelta(80, 100, 'ms');
  assert.match(result, /[▲↑]/);
  assert.match(result, /上升/);
  assert.match(result, /\+?20(?:\.0)?\s?ms/);
  assert.match(result, /\+?25\.0%/);
  assert.match(
    result,
    /(?:较|相对|对比)\s*(?:之前|基线|基期)|(?:以)?(?:之前|基线|基期)(?:值)?\s*(?:为|作为)\s*分母|分母\s*(?:[:：]|为|是)?\s*(?:之前|基线|基期)(?:值)?/,
  );
  assert.doesNotMatch(result, /NaN|Infinity|∞/);
  assertAtMostOneArrow(result);
});

test('formatDelta：百分比四舍五入到 1 位小数', () => {
  const result = formatDelta(3, 4, '次');
  assert.match(result, /[▲↑]/);
  assert.match(result, /上升/);
  assert.match(result, /\+?1(?:\.0)?\s?次/);
  assert.match(result, /\+?33\.3%/);
  assert.doesNotMatch(result, /33\.33|NaN|Infinity|∞/);
  assertAtMostOneArrow(result);
});

test('formatDelta：负变化带下降箭头与文字，并保留负百分比', () => {
  const result = formatDelta(100, 80, 'ms');
  assert.match(result, /[▼↓]/);
  assert.match(result, /下降/);
  assert.match(result, /-?20(?:\.0)?\s?ms/);
  assert.match(result, /-20\.0%/);
  assert.doesNotMatch(result, /上升|NaN|Infinity|∞/);
  assertAtMostOneArrow(result);
});

test('formatDelta：零变化显示持平与 0.0%，不得出现负零', () => {
  const result = formatDelta(100, 100, '次');
  assert.match(result, /→/);
  assert.match(result, /持平/);
  assert.match(result, /\+?0(?:\.0)?\s?次/);
  assert.match(result, /\+?0\.0%/);
  assert.doesNotMatch(result, /-0(?:\.0+)?%?/);
  assert.doesNotMatch(result, /基线为零|NaN|Infinity|∞/);
  assertAtMostOneArrow(result);
});

test('formatDelta：单位本身为 % 时，绝对变化使用“个百分点”而非 %', () => {
  const result = formatDelta(10, 12, '%');
  assert.match(result, /[▲↑]/);
  assert.match(result, /上升/);
  assert.match(result, /\+?2\s*个百分点/);
  assert.match(result, /\+?20\.0%/);
  assert.equal(/(?:^|[^\d.])2\s*[%％]/.test(result), false);
  assert.doesNotMatch(result, /NaN|Infinity|∞/);
  assertAtMostOneArrow(result);
});

test('formatDelta：全角 ％ 单位按百分号处理，绝对变化使用“个百分点”', () => {
  const result = formatDelta(10, 12, '％');
  assert.match(result, /[▲↑]/);
  assert.match(result, /上升/);
  assert.match(result, /\+?2(?:\.0)?\s*个百分点/);
  assert.match(result, /\+?20\.0[%％]/);
  assert.equal(
    /(?:^|[^\d.])2(?:\.0)?\s*[%％]/.test(result),
    false,
  );
  assert.doesNotMatch(result, /NaN|Infinity|∞/);
  assertAtMostOneArrow(result);
});

test('formatDelta：零基线且单位为 % 时以“个百分点”显示绝对变化，不算相对百分比', () => {
  const up = formatDelta(0, 2, '%');
  assert.match(up, /基线为零/);
  assert.match(up, /[▲↑]/);
  assert.match(up, /上升/);
  assert.match(up, /\+?2(?:\.0)?\s*个百分点/);
  assert.equal(/(?:^|[^\d.])2(?:\.0)?\s*[%％]/.test(up), false);
  assert.doesNotMatch(up, /NaN|Infinity|∞/);
  assertAtMostOneArrow(up);

  const down = formatDelta(0, -2, '%');
  assert.match(down, /基线为零/);
  assert.match(down, /[▼↓]/);
  assert.match(down, /下降/);
  assert.match(down, /-?2(?:\.0)?\s*个百分点/);
  assert.equal(/(?:^|[^\d.])2(?:\.0)?\s*[%％]/.test(down), false);
  assert.doesNotMatch(down, /NaN|Infinity|∞/);
  assertAtMostOneArrow(down);

  const flat = formatDelta(0, 0, '%');
  assert.match(flat, /基线为零/);
  assert.match(flat, /→/);
  assert.match(flat, /持平/);
  assert.match(flat, /\+?0(?:\.0)?\s*个百分点/);
  assert.doesNotMatch(flat, /-0(?:\.0+)?/);
  assert.doesNotMatch(flat, /NaN|Infinity|∞/);
  assertAtMostOneArrow(flat);
});

test('源码回归：ComparisonTable 保留横向滚动、最小宽度、不换行、粘性表头及待核对/百分点分支', () => {
  const comparisonTableSource = readFileSync(
    new URL('./ComparisonTable.tsx', import.meta.url),
    'utf8',
  );
  const comparisonLogicSource = readFileSync(
    new URL('./comparisonLogic.ts', import.meta.url),
    'utf8',
  );

  assert.match(
    comparisonTableSource,
    /overflowX\s*[:=]\s*['"`]auto['"`]/,
    'ComparisonTable 必须保留 overflowX: auto 横向滚动',
  );
  assert.match(
    comparisonTableSource,
    /\bminWidth\b/,
    'ComparisonTable 必须保留 minWidth 最小宽度',
  );
  assert.match(
    comparisonTableSource,
    /nowrap/,
    'ComparisonTable 必须保留 nowrap 不换行',
  );
  assert.match(
    comparisonTableSource,
    /sticky/,
    'ComparisonTable 必须保留 sticky 粘性定位',
  );

  const regressionSource = `${comparisonTableSource}\n${comparisonLogicSource}`;
  assert.match(
    regressionSource,
    /待核对/,
    '待核对兜底分支不得丢失',
  );
  assert.match(
    regressionSource,
    /个百分点/,
    '百分比单位的个百分点分支不得丢失',
  );
});
