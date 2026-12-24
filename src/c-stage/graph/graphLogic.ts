// 调研与决策依据（只借机制，不复制实现；相关外部库许可未直核）：
// - DFS 检测循环依赖与硬/软依赖语义：https://fspec.dev/docs/dependencies/
// - 安全遍历须终止且不隐藏节点：https://ogjs.mizansec.com/blog/safe-traversal-for-dependency-map-evaluation
// - Kahn 拓扑排序中输出节点数少于总数即有环：https://www.client-side-form.com/validation-logic-schema-integration/cross-field-dependency-logic/building-a-field-dependency-graph/
// - 空区域语义与无障碍结构参考：https://uiready.dev/system-design/dependency-graph-explorer
// 本工位约定：id 应唯一，重复 id 取首次出现；层级 0 表示没有已存在的依赖；
// 环按强连通分量聚合以列出全部涉环节点；Kahn 无法消解的节点放入末层，避免隐藏节点。

export interface GraphNode {
  id: string;
  title?: unknown;
  dependsOn?: unknown;
  state?: unknown;
  status?: string;
}

export interface MissingDependencyGroup {
  nodeId: string;
  nodeTitle: string;
  missingDependencyIds: string[];
}

interface IndexedNodes {
  ordered: GraphNode[];
  byId: Map<string, GraphNode>;
  orderById: Map<string, number>;
}

function indexUniqueNodes(nodes: GraphNode[]): IndexedNodes {
  const ordered: GraphNode[] = [];
  const byId = new Map<string, GraphNode>();
  const orderById = new Map<string, number>();

  for (const node of nodes) {
    if (byId.has(node.id)) {
      continue;
    }
    byId.set(node.id, node);
    orderById.set(node.id, ordered.length);
    ordered.push(node);
  }

  return { ordered, byId, orderById };
}

function uniqueDependencyIds(node: GraphNode): string[] {
  const seen = new Set<string>();
  const dependencies: string[] = [];

  if (!Array.isArray(node.dependsOn)) {
    return dependencies;
  }

  for (const dependencyId of node.dependsOn) {
    if (typeof dependencyId !== "string" || seen.has(dependencyId)) {
      continue;
    }
    seen.add(dependencyId);
    dependencies.push(dependencyId);
  }

  return dependencies;
}

/**
 * 返回缺失依赖分组。
 * 每个分组对应一个节点，missingDependencyIds 为不存在的依赖 id。
 */
export function findMissingDependencies(
  nodes: GraphNode[],
): MissingDependencyGroup[] {
  const { ordered, byId } = indexUniqueNodes(nodes);
  const groups: MissingDependencyGroup[] = [];

  for (const node of ordered) {
    const missingDependencyIds = uniqueDependencyIds(node).filter(
      (dependencyId) => !byId.has(dependencyId),
    );

    if (missingDependencyIds.length > 0) {
      groups.push({
        nodeId: node.id,
        nodeTitle: node.title as string,
        missingDependencyIds,
      });
    }
  }

  return groups;
}

/**
 * 使用 DFS（Tarjan 强连通分量）检测环。
 * 返回每个环组的节点 id 列表；长度大于 1 的分量或带自环的单节点算作环。
 * 缺失依赖不会进入遍历，避免因无效引用中断或误报。
 */
export function detectCycles(nodes: GraphNode[]): string[][] {
  const { ordered, byId, orderById } = indexUniqueNodes(nodes);

  if (ordered.length === 0) {
    return [];
  }

  const adjacency = new Map<string, string[]>();
  for (const node of ordered) {
    adjacency.set(
      node.id,
      uniqueDependencyIds(node).filter((dependencyId) =>
        byId.has(dependencyId),
      ),
    );
  }

  const discovery = new Map<string, number>();
  const lowLink = new Map<string, number>();
  const tarjanStack: string[] = [];
  const onStack = new Set<string>();
  const cyclicComponents: string[][] = [];
  let nextDiscoveryIndex = 0;

  const visit = (nodeId: string): void => {
    const nodeDiscoveryIndex = nextDiscoveryIndex;
    nextDiscoveryIndex += 1;

    discovery.set(nodeId, nodeDiscoveryIndex);
    lowLink.set(nodeId, nodeDiscoveryIndex);
    tarjanStack.push(nodeId);
    onStack.add(nodeId);

    for (const dependencyId of adjacency.get(nodeId) ?? []) {
      const dependencyDiscoveryIndex = discovery.get(dependencyId);

      if (dependencyDiscoveryIndex === undefined) {
        visit(dependencyId);

        const currentNodeLowLink = lowLink.get(nodeId);
        const dependencyLowLink = lowLink.get(dependencyId);

        if (
          currentNodeLowLink !== undefined &&
          dependencyLowLink !== undefined &&
          dependencyLowLink < currentNodeLowLink
        ) {
          lowLink.set(nodeId, dependencyLowLink);
        }
      } else if (onStack.has(dependencyId)) {
        const currentNodeLowLink = lowLink.get(nodeId);

        if (
          currentNodeLowLink !== undefined &&
          dependencyDiscoveryIndex < currentNodeLowLink
        ) {
          lowLink.set(nodeId, dependencyDiscoveryIndex);
        }
      }
    }

    if (
      lowLink.get(nodeId) === discovery.get(nodeId)
    ) {
      const component: string[] = [];

      while (tarjanStack.length > 0) {
        const memberId = tarjanStack.pop();
        if (memberId === undefined) {
          break;
        }

        onStack.delete(memberId);
        component.push(memberId);

        if (memberId === nodeId) {
          break;
        }
      }

      const hasSelfLoop =
        component.length === 1 &&
        (adjacency.get(nodeId) ?? []).includes(nodeId);

      if (component.length > 1 || hasSelfLoop) {
        component.sort((leftId, rightId) => {
          const leftOrder = orderById.get(leftId) ?? 0;
          const rightOrder = orderById.get(rightId) ?? 0;
          return leftOrder - rightOrder;
        });
        cyclicComponents.push(component);
      }
    }
  };

  for (const node of ordered) {
    if (!discovery.has(node.id)) {
      visit(node.id);
    }
  }

  cyclicComponents.sort((leftComponent, rightComponent) => {
    const leftOrder =
      leftComponent.length > 0
        ? orderById.get(leftComponent[0]) ?? 0
        : 0;
    const rightOrder =
      rightComponent.length > 0
        ? orderById.get(rightComponent[0]) ?? 0
        : 0;

    return leftOrder - rightOrder;
  });

  return cyclicComponents;
}

/**
 * 使用 Kahn 算法生成依赖层级。
 * 第 0 层为不依赖任何已存在节点的节点；后续层的节点依赖均位于更前层。
 * 缺失依赖不参与入度计算；环及其下游节点无法消解时统一放入末层。
 */
export function topologicalLayers(nodes: GraphNode[]): GraphNode[][] {
  const { ordered, byId, orderById } = indexUniqueNodes(nodes);

  if (ordered.length === 0) {
    return [];
  }

  const inDegree = new Map<string, number>();
  const dependents = new Map<string, string[]>();

  for (const node of ordered) {
    inDegree.set(node.id, 0);
    dependents.set(node.id, []);
  }

  for (const node of ordered) {
    let degree = 0;

    for (const dependencyId of uniqueDependencyIds(node)) {
      if (!byId.has(dependencyId)) {
        continue;
      }

      degree += 1;
      const dependencyDependents = dependents.get(dependencyId);

      if (dependencyDependents !== undefined) {
        dependencyDependents.push(node.id);
      }
    }

    inDegree.set(node.id, degree);
  }

  let currentLayerIds = ordered
    .filter((node) => (inDegree.get(node.id) ?? 0) === 0)
    .map((node) => node.id);

  const layers: GraphNode[][] = [];
  const placedNodeIds = new Set<string>();

  while (currentLayerIds.length > 0) {
    const currentLayerNodes: GraphNode[] = [];

    for (const nodeId of currentLayerIds) {
      placedNodeIds.add(nodeId);
      const node = byId.get(nodeId);

      if (node !== undefined) {
        currentLayerNodes.push(node);
      }
    }

    if (currentLayerNodes.length > 0) {
      layers.push(currentLayerNodes);
    }

    const nextLayerIds: string[] = [];

    for (const nodeId of currentLayerIds) {
      for (const dependentId of dependents.get(nodeId) ?? []) {
        const remainingDegree = (inDegree.get(dependentId) ?? 0) - 1;
        inDegree.set(dependentId, remainingDegree);

        if (remainingDegree === 0) {
          nextLayerIds.push(dependentId);
        }
      }
    }

    nextLayerIds.sort((leftId, rightId) => {
      const leftOrder = orderById.get(leftId) ?? 0;
      const rightOrder = orderById.get(rightId) ?? 0;
      return leftOrder - rightOrder;
    });

    currentLayerIds = nextLayerIds;
  }

  const unresolvedNodes = ordered.filter(
    (node) => !placedNodeIds.has(node.id),
  );

  if (unresolvedNodes.length > 0) {
    layers.push(unresolvedNodes);
  }

  return layers;
}
