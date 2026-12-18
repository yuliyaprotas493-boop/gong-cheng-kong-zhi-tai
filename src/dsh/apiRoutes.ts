// Host adapter for dsh-context src/client/apiRoutes.ts (commit
// 3bf5525, Apache-2.0). Upstream routes point at the DeepSeek Harness
// plugin backend; this console has no such backend, so the fleet route
// is empty and fleetDetail's fetcher stays inert (details are built
// locally by the adapter). See README.md.
// 超时豁免明标(刑部审开箱条件4): fleetDetail.ts 是上游逐字移植文件
// (头注 Do not edit), 其 POST 无 AbortSignal; 本控制台 FLEET_ROUTE 为空、
// fetcher 永不发出请求, 故豁免。若将来接真 fleet 路由, 必须先给该 POST
// 加超时(或改走带超时的适配层)再填路由, 不许裸接。
export const FLEET_ROUTE = ''
