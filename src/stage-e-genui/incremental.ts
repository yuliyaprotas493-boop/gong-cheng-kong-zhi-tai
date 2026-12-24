// 局部增量更新：比较前后两棵已解析树，按节点身份找出新增、变化、移除的节点。
// 未变化的节点保持同一对象引用，React 记忆化后可跳过重渲染；工作状态局部变化只更新受影响的节点。
import type { ResolvedNode } from "./resolve";

export type Diff = { added: string[]; changed: string[]; removed: string[]; unchanged: number; reused: number };

export function reconcile(prev: ResolvedNode | null, next: ResolvedNode | null): { tree: ResolvedNode | null; diff: Diff } {
  const diff: Diff = { added: [], changed: [], removed: [], unchanged: 0, reused: 0 };
  const prevIndex = new Map<string, ResolvedNode>();
  if (prev) index(prev, prevIndex);
  const seen = new Set<string>();
  const tree = next ? walk(next, prevIndex, seen, diff) : null;
  for (const k of prevIndex.keys()) if (!seen.has(k)) diff.removed.push(k);
  return { tree, diff };
}

function index(n: ResolvedNode, m: Map<string, ResolvedNode>) { m.set(n.key, n); n.children.forEach((c) => index(c, m)); }

function sameOrder(a: ResolvedNode[], b: ResolvedNode[]): boolean { return a.length === b.length && a.every((c, i) => c === b[i]); }

function walk(next: ResolvedNode, prevIndex: Map<string, ResolvedNode>, seen: Set<string>, diff: Diff): ResolvedNode {
  seen.add(next.key);
  const children = next.children.map((c) => walk(c, prevIndex, seen, diff));
  const prev = prevIndex.get(next.key);
  if (!prev) { diff.added.push(next.key); return { ...next, children }; }
  if (prev.signature === next.signature && sameOrder(prev.children, children)) { diff.unchanged++; diff.reused++; return prev; }
  diff.changed.push(next.key);
  return { ...next, children };
}

export function countNodes(n: ResolvedNode | null): number { return n ? 1 + n.children.reduce((s, c) => s + countNodes(c), 0) : 0; }
