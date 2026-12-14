// Host adapter for dsh-context src/client/apiRoutes.ts (commit
// 3bf5525, Apache-2.0). Upstream routes point at the DeepSeek Harness
// plugin backend; this console has no such backend, so the fleet route
// is empty and fleetDetail's fetcher stays inert (details are built
// locally by the adapter). See README.md.
export const FLEET_ROUTE = ''
