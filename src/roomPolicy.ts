// The old UI synthesized `cluster:<department>` rooms from roster categories.
// Reserve that legacy namespace for history. New temporary task rooms must
// be persisted by the host with their own IDs; user groups use custom IDs.
type RoomIdentity = { id: string; kind: string };
export function isLegacyDepartmentRoom(id: unknown): boolean {
  return typeof id === "string" && id.startsWith("cluster:");
}
export function activeGroupRooms<T extends RoomIdentity>(rooms: readonly T[]): T[] {
  return rooms.filter(r => (r.kind === "custom" || r.kind === "cluster") && !isLegacyDepartmentRoom(r.id));
}
export function historicalDepartmentRooms<T extends RoomIdentity>(rooms: readonly T[]): T[] {
  return rooms.filter(r => isLegacyDepartmentRoom(r.id));
}
export function mayWriteRoom(id: unknown, kind: unknown, exists: boolean): boolean {
  if (typeof id !== "string" || !id || isLegacyDepartmentRoom(id)) return false;
  // Only a single chat can be initialized implicitly. Groups must already
  // exist (via explicit createRoom or the host's task-group lifecycle).
  return exists || (kind === "single" && id.startsWith("single:") && id.length > 7);
}
