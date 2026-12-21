// “待处理”页只显示总指挥、自定义群和有成员的职能群行；单聊仅在搜索结果中出现。
// 从同一组可见行来源计数，避免把 rooms API 中不可见的单聊/孤立房间算进徽标。
/**
 * @param {{
 *   chiefUnreplied: number,
 *   customRooms: Array<{ unreplied?: number }>,
 *   clusters: Array<{ fn: string }>,
 *   roomById: Map<string, { unreplied?: number }>,
 * }} input
 */
export function countPendingVisibleRows({ chiefUnreplied, customRooms, clusters, roomById }) {
  return (chiefUnreplied > 0 ? 1 : 0)
    + customRooms.filter((room) => (room.unreplied ?? 0) > 0).length
    + clusters.filter((cluster) => (roomById.get(`cluster:${cluster.fn}`)?.unreplied ?? 0) > 0).length
}
