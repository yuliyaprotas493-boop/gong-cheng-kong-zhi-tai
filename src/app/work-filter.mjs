/**
 * @param {"all" | "running" | "pending"} filter
 * @param {{ running: boolean, pending: boolean }} status
 */
export function matchesWorkFilter(filter, status) {
  if (filter === "running") return status.running;
  if (filter === "pending") return status.pending;
  return true;
}
