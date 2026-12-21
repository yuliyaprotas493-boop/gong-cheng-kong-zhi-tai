// Determine only the active task-board filters that would hide a requested focus target.
// The caller owns applying these resets so unrelated search/status/owner state is preserved.
export function filtersToRevealTask(task, { query, status, ownerFilter }) {
  const needle = query.trim().toLowerCase()
  const searchable = [task.subject, task.ownerLabel ?? "", task.key]
  const clearQuery = needle !== "" && !searchable.some(value => value.toLowerCase().includes(needle))
  const clearStatus = status !== "all" && task.status !== status
  const clearOwner = ownerFilter !== null && task.ownerKey !== ownerFilter
  return { clearQuery, clearStatus, clearOwner }
}
