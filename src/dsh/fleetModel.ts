// Host adapter for dsh-context src/client/fleetModel.ts (commit
// 3bf5525, Apache-2.0). Upstream hooks (useFleetModel/useFleetDetails)
// fetch the forest and per-agent details from the DeepSeek Harness
// host; here the console's adapter builds the same shapes from the
// comms log / task pool and hands them in as props. Only the
// FleetDetailState interface the copied components consume is kept,
// verbatim. See README.md.
import type { FleetDetail } from './shared/types';

export interface FleetDetailState {
  landed: ReadonlyMap<string, { detail: FleetDetail | null; updatedAt: number }>
  fullLanded: ReadonlyMap<string, FleetDetail | null>
  pending: ReadonlySet<string>
  fullPending: ReadonlySet<string>
  request(id: string, updatedAt: number): void
  requestFull(id: string): void
}
