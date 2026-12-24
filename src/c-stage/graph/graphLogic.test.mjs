// 机制参考（只借论点/机制，不抄代码；上游许可未直核，标为「未核实」）：
// - 依赖管理与环检测：https://fspec.dev/docs/dependencies/
// - 空区域语义（完整缺席≠未加载）：https://uiready.dev/system-design/dependency-graph-explorer
// - Kahn 判环（输出节点数少于总数即有环）：https://www.client-side-form.com/validation-logic-schema-integration/cross-field-dependency-logic/building-a-field-dependency-graph/
// 本文件只验证 graphLogic.ts 的纯逻辑；标题仅用于映射，不参与环/分层判断。

import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  detectCycles,
  findMissingDependencies,
  topologicalLayers,
} from './graphLogic.ts';

const makeNode = (id, title = id, dependsOn = [], state = 'ready') => ({
  id,
  title,
  dependsOn,
  state,
});

const sortLayers = (layers) => layers.map((layer) => layer.map((node) => node.id).sort());

const cycleGroups = (cycles) => cycles
  .map((cycle) => [...new Set(cycle)].sort())
  .sort((left, right) => left.join(',').localeCompare(right.join(',')));

test('空图：环/缺依赖/分层均返回空结果', () => {
  assert.deepEqual(detectCycles([]), []);
  assert.deepEqual(findMissingDependencies([]), []);
  assert.deepEqual(topologicalLayers([]), []);
});

test('环：识别 A↔B 环且不把独立节点当环', () => {
  const nodes = [
    makeNode('a', 'Alpha', ['b']),
    makeNode('b', 'Beta', ['a']),
    makeNode('c', 'Gamma', []),
  ];

  assert.deepEqual(cycleGroups(detectCycles(nodes)), [['a', 'b']]);
});

test('环：自依赖视为环', () => {
  const nodes = [makeNode('s', 'Self', ['s'])];

  assert.deepEqual(cycleGroups(detectCycles(nodes)), [['s']]);
});

test('有环时拓扑分层不抛错', () => {
  const nodes = [
    makeNode('a', 'Alpha', ['b']),
    makeNode('b', 'Beta', ['a']),
  ];

  assert.doesNotThrow(() => topologicalLayers(nodes));
});

test('缺依赖：按节点分组报告不存在 id 且拓扑分层忽略缺边', () => {
  const nodes = [
    makeNode('a', 'Alpha', ['ghost']),
    makeNode('b', 'Beta', ['a']),
  ];

  const missing = findMissingDependencies(nodes);
  assert.equal(missing.length, 1);
  assert.deepEqual(
    missing.map(({ nodeId, nodeTitle, missingDependencyIds }) => ({
      nodeId,
      nodeTitle,
      missingIds: [...missingDependencyIds].sort(),
    })),
    [{ nodeId: 'a', nodeTitle: 'Alpha', missingIds: ['ghost'] }],
  );

  assert.deepEqual(detectCycles(nodes), []);
  assert.deepEqual(sortLayers(topologicalLayers(nodes)), [['a'], ['b']]);
});

test('分层：按依赖方向输出拓扑层', () => {
  const nodes = [
    makeNode('d', 'Delta', ['b', 'c']),
    makeNode('b', 'Beta', ['a']),
    makeNode('c', 'Gamma', ['a']),
    makeNode('a', 'Alpha', []),
  ];

  assert.deepEqual(
    sortLayers(topologicalLayers(nodes)),
    [['a'], ['b', 'c'], ['d']],
  );
  assert.deepEqual(detectCycles(nodes), []);
  assert.deepEqual(findMissingDependencies(nodes), []);
});

test('长标题不影响环/分层判断', () => {
  const longTitle = '这是一个用于验证单行省略展示不会影响纯逻辑判断的超长标题'.repeat(20);
  const nodes = [
    makeNode('a', longTitle, []),
    makeNode('b', 'Beta', ['a']),
  ];

  assert.deepEqual(sortLayers(topologicalLayers(nodes)), [['a'], ['b']]);
  assert.deepEqual(detectCycles(nodes), []);
});

test('环+下游：末层恰为 a/b/c/d 且各节点一次', () => {
  const nodes = [
    makeNode('x', 'X', []),
    makeNode('a', 'Alpha', ['x', 'b']),
    makeNode('b', 'Beta', ['a']),
    makeNode('c', 'Gamma', ['b']),
    makeNode('d', 'Delta', ['c']),
    makeNode('y1', 'Y1', ['x']),
    makeNode('y2', 'Y2', ['x']),
  ];

  assert.deepEqual(cycleGroups(detectCycles(nodes)), [['a', 'b']]);

  const layers = topologicalLayers(nodes);
  assert.equal(layers.length, 3);
  assert.deepEqual(
    sortLayers(layers),
    [
      ['x'],
      ['y1', 'y2'],
      ['a', 'b', 'c', 'd'],
    ],
  );

  const lastLayer = layers[layers.length - 1] ?? [];
  assert.deepEqual(lastLayer.map((node) => node.id).sort(), ['a', 'b', 'c', 'd']);
});

test('非数组 dependsOn：各纯逻辑均不抛错', () => {
  const nodes = [
    makeNode('a', 'Alpha', 'b'),
    makeNode('b', 'Beta', null),
    makeNode('c', 'Gamma', { id: 'a' }),
    makeNode('d', 'Delta', 42),
  ];

  assert.doesNotThrow(() => detectCycles(nodes));
  assert.doesNotThrow(() => findMissingDependencies(nodes));
  assert.doesNotThrow(() => topologicalLayers(nodes));
});

test('缺依赖：多节点多缺边按节点分组完整聚合', () => {
  const nodes = [
    makeNode('a', 'Alpha', ['ghost-a1', 'b', 'ghost-a2']),
    makeNode('b', 'Beta', ['ghost-b1']),
    makeNode('c', 'Gamma', ['ghost-c1']),
  ];

  const missing = findMissingDependencies(nodes);
  assert.equal(missing.length, 3);

  const groups = missing
    .map(({ nodeId, nodeTitle, missingDependencyIds }) => ({
      nodeId,
      nodeTitle,
      missingIds: [...missingDependencyIds].sort(),
    }))
    .sort((left, right) => left.nodeId.localeCompare(right.nodeId));

  assert.deepEqual(groups, [
    {
      nodeId: 'a',
      nodeTitle: 'Alpha',
      missingIds: ['ghost-a1', 'ghost-a2'],
    },
    {
      nodeId: 'b',
      nodeTitle: 'Beta',
      missingIds: ['ghost-b1'],
    },
    {
      nodeId: 'c',
      nodeTitle: 'Gamma',
      missingIds: ['ghost-c1'],
    },
  ]);
});

test('重复 id：保留首次出现并忽略后续重复项', () => {
  const nodes = [
    makeNode('dup', 'First', ['root']),
    makeNode('root', 'Root', []),
    makeNode('dup', 'Second', ['dup', 'ghost']),
  ];

  assert.deepEqual(findMissingDependencies(nodes), []);
  assert.deepEqual(detectCycles(nodes), []);
  assert.deepEqual(
    sortLayers(topologicalLayers(nodes)),
    [['root'], ['dup']],
  );
});

test('多环：识别多个互不相交的环', () => {
  const nodes = [
    makeNode('a', 'Alpha', ['b']),
    makeNode('b', 'Beta', ['a']),
    makeNode('c', 'Gamma', ['d']),
    makeNode('d', 'Delta', ['c']),
    makeNode('e', 'Epsilon', []),
    makeNode('f', 'Zeta', ['e']),
  ];

  assert.deepEqual(
    cycleGroups(detectCycles(nodes)),
    [['a', 'b'], ['c', 'd']],
  );
  assert.doesNotThrow(() => topologicalLayers(nodes));
});
