/**
 * DependencyGraph 纯展示组件。
 * 机制参考（借思路不抄代码）：
 * - https://fspec.dev/docs/dependencies/
 * - https://developer.chrome.com/docs/modern-web-guidance/guides/ui-atoms/single-line-overflow
 */
import { useState, type CSSProperties } from 'react';
import {
  detectCycles,
  findMissingDependencies,
  topologicalLayers,
  type GraphNode,
} from './graphLogic';

export type { GraphNode } from './graphLogic';

const STATE_LABEL = new Map<string, string>([
  ['todo', '待办'],
  ['pending', '待处理'],
  ['queued', '排队中'],
  ['ready', '就绪'],
  ['blocked', '受阻'],
  ['active', '进行中'],
  ['doing', '进行中'],
  ['in_progress', '进行中'],
  ['running', '运行中'],
  ['done', '已完成'],
  ['completed', '已完成'],
  ['success', '已完成'],
  ['failed', '失败'],
  ['error', '错误'],
  ['cancelled', '已取消'],
  ['archived', '已归档'],
]);

type NodeExtra = {
  state?: unknown;
  status?: unknown;
  dependsOn?: unknown;
};

const getDeps = (node: GraphNode): readonly string[] => {
  const extra = node as unknown as NodeExtra;
  const raw = extra.dependsOn;
  return Array.isArray(raw) ? raw.filter((v): v is string => typeof v === 'string') : [];
};

const stateText = (node: GraphNode): string => {
  const extra = node as unknown as NodeExtra;
  const raw = String(extra.state ?? extra.status ?? '').trim();
  if (!raw) return '未知状态';
  const mapped = STATE_LABEL.get(raw) ?? STATE_LABEL.get(raw.toLowerCase());
  if (mapped) return mapped;
  return /[\u4e00-\u9fff]/.test(raw) ? raw : '未知状态';
};

const displayTitle = (title: unknown): string => {
  const text = typeof title === 'string' ? title.trim() : '';
  return text || '未命名节点';
};

const styles: Record<string, CSSProperties> = {
  root: {
    margin: 0, padding: 0, border: 0, background: "transparent",
    minWidth: 0,
    maxWidth: '100%',
    boxSizing: 'border-box',
    display: 'flex',
    flexDirection: 'column',
    gap: 12,
    color: '#1f2937',
    fontFamily: 'system-ui, -apple-system, "Segoe UI", sans-serif',
    overflowWrap: 'anywhere',
    wordBreak: 'break-word',
  },
  empty: {
    minWidth: 0,
    maxWidth: '100%',
    boxSizing: 'border-box',
    border: '1px dashed #d1d5db',
    borderRadius: 8,
    padding: 16,
    textAlign: 'center',
    color: '#6b7280',
    background: '#f9fafb',
    overflowWrap: 'anywhere',
  },
  alert: {
    minWidth: 0,
    maxWidth: '100%',
    boxSizing: 'border-box',
    border: '1px solid #f59e0b',
    background: '#fffbeb',
    color: '#78350f',
    borderRadius: 8,
    padding: '8px 10px',
    display: 'flex',
    flexDirection: 'column',
    gap: 4,
    overflowWrap: 'anywhere',
  },
  alertTitle: { fontSize: 13 },
  alertText: { minWidth: 0, fontSize: 13, lineHeight: 1.5, overflowWrap: 'anywhere' },
  layer: { margin: 0, padding: 0, border: 0, background: "transparent", minWidth: 0, display: 'flex', flexDirection: 'column', gap: 6 },
  layerHeading: { margin: 0, fontSize: 13, fontWeight: 700, color: '#374151' },
  row: { minWidth: 0, display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'stretch' },
  card: {
    minWidth: 0,
    flex: '1 1 220px',
    maxWidth: '100%',
    boxSizing: 'border-box',
    border: '1px solid #d1d5db',
    borderRadius: 8,
    padding: 10,
    background: '#fff',
    display: 'flex',
    flexDirection: 'column',
    gap: 6,
    overflowWrap: 'anywhere',
  },
  cardHead: { minWidth: 0, display: 'flex', alignItems: 'center', gap: 8 },
  nodeTitle: {
    minWidth: 0,
    flex: '1 1 auto',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    fontSize: 14,
    fontWeight: 600,
    fontFamily: 'inherit',
    color: 'inherit',
    textAlign: 'left',
    border: 0,
    padding: 0,
    background: 'transparent',
    cursor: 'pointer',
    lineHeight: 'inherit',
  },
  nodeTitleExpanded: {
    overflow: 'visible',
    textOverflow: 'clip',
    whiteSpace: 'normal',
  },
  warningMark: {
    flexShrink: 0,
    color: '#b45309',
    fontSize: 14,
    lineHeight: 1,
  },
  badge: {
    flexShrink: 1,
    minWidth: 0,
    maxWidth: '100%',
    overflowWrap: 'anywhere',
    fontSize: 12,
    lineHeight: '18px',
    padding: '0 6px',
    borderRadius: 999,
    background: '#e5e7eb',
    color: '#374151',
  },
  depLabel: { fontSize: 12, color: '#6b7280' },
  depList: {
    margin: 0,
    padding: 0,
    listStyle: 'none',
    minWidth: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: 4,
  },
  depItem: {
    minWidth: 0,
    maxWidth: '100%',
    fontSize: 13,
    color: '#374151',
  },
  depTitle: {
    display: 'block',
    width: '100%',
    minWidth: 0,
    maxWidth: '100%',
    boxSizing: 'border-box',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    fontSize: 'inherit',
    fontWeight: 'inherit',
    fontFamily: 'inherit',
    color: 'inherit',
    textAlign: 'left',
    border: 0,
    padding: 0,
    background: 'transparent',
    cursor: 'pointer',
    lineHeight: 'inherit',
  },
  depTitleExpanded: {
    overflow: 'visible',
    textOverflow: 'clip',
    whiteSpace: 'normal',
  },
  none: { fontSize: 13, color: '#6b7280' },
};

export function DependencyGraph({ nodes }: { nodes: GraphNode[] }) {
  const [expandedTitles, setExpandedTitles] = useState<Record<string, boolean>>({});
  const [expandedDepTitles, setExpandedDepTitles] = useState<Record<string, boolean>>({});

  if (nodes.length === 0) {
    return (
      <section aria-label="依赖关系图" style={styles.root}>
        <div role="status" aria-label="空图提示" style={styles.empty}>
          暂无节点，依赖关系图为空。
        </div>
      </section>
    );
  }

  const layers = topologicalLayers(nodes);
  const cycles = detectCycles(nodes);
  const missing = findMissingDependencies(nodes);
  const titleById = new Map<string, string>();
  for (const node of nodes) {
    if (!titleById.has(node.id)) {
      titleById.set(node.id, displayTitle(node.title));
    }
  }

  const cycleLines = cycles.map((ids) =>
    ids.map((id) => titleById.get(id) ?? '未知标题').join('、'),
  );
  const missingLines = missing.map(
    (item) => `${displayTitle(item.nodeTitle)}（缺 ${item.missingDependencyIds.length} 项）`,
  );
  const cycleNodeIds = new Set(cycles.flat());

  return (
    <section aria-label="依赖关系图" style={styles.root}>
      {cycles.length > 0 && (
        <div role="status" aria-label="循环依赖提示" style={styles.alert}>
          <strong style={styles.alertTitle}>循环依赖</strong>
          <span style={styles.alertText}>
            共 {cycles.length} 组：{cycleLines.join('；')}
          </span>
        </div>
      )}

      {missing.length > 0 && (
        <div role="status" aria-label="缺失依赖提示" style={styles.alert}>
          <strong style={styles.alertTitle}>缺失依赖</strong>
          <span style={styles.alertText}>
            共 {missing.length} 个节点：{missingLines.join('；')}
          </span>
        </div>
      )}

      {layers.map((layer, layerIndex) => (
        <section
          key={layerIndex}
          aria-label={`第 ${layerIndex + 1} 层`}
          style={styles.layer}
        >
          <h4 style={styles.layerHeading}>{cycles.length && layerIndex === layers.length - 1
            ? '循环与受阻步骤' : `第 ${layerIndex + 1} 层`}</h4>
          <div style={styles.row}>
            {layer.map((node) => {
              const depTitles = getDeps(node)
                .map((depId) => titleById.get(depId) ?? '前置步骤缺失')
                .filter((title): title is string => Boolean(title));
              const nodeTitle = displayTitle(node.title);
              const expanded = expandedTitles[node.id] === true;

              return (
                <article key={node.id} style={styles.card}>
                  <div style={styles.cardHead}>
                    {cycleNodeIds.has(node.id) && (
                      <span
                        role="img"
                        aria-label="存在循环依赖"
                        title="存在循环依赖"
                        style={styles.warningMark}
                      >
                        ⚠
                      </span>
                    )}
                    <button
                      type="button"
                      title={nodeTitle}
                      aria-expanded={expanded}
                      onClick={() =>
                        setExpandedTitles((prev) => ({
                          ...prev,
                          [node.id]: !prev[node.id],
                        }))
                      }
                      style={
                        expanded
                          ? { ...styles.nodeTitle, ...styles.nodeTitleExpanded }
                          : styles.nodeTitle
                      }
                    >
                      {nodeTitle}
                    </button>
                    <span style={styles.badge}>{stateText(node)}</span>
                  </div>
                  <div style={styles.depLabel}>前置步骤</div>
                  {depTitles.length > 0 ? (
                    <ul style={styles.depList}>
                      {depTitles.map((depTitle, index) => {
                        const depKey = `${node.id}-${index}`;
                        const depExpanded = Boolean(expandedDepTitles[depKey]);

                        return (
                          <li key={depKey} style={styles.depItem}>
                            <button
                              type="button"
                              title={depTitle}
                              aria-expanded={depExpanded}
                              onClick={() =>
                                setExpandedDepTitles((prev) => ({
                                  ...prev,
                                  [depKey]: !prev[depKey],
                                }))
                              }
                              style={
                                depExpanded
                                  ? { ...styles.depTitle, ...styles.depTitleExpanded }
                                  : styles.depTitle
                              }
                            >
                              {depTitle}
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <div style={styles.none}>无</div>
                  )}
                </article>
              );
            })}
          </div>
        </section>
      ))}

      {layers.length === 0 && (
        <div role="status" aria-label="层级提示" style={styles.empty}>
          当前没有可展示的层级。
        </div>
      )}
    </section>
  );
}
