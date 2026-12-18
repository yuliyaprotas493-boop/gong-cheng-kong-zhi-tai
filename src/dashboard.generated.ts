// 仪表盘快照：仓内为空，真采集跑 backend/collector/dashboard.py 本机落盘，
// 产物属个人机器数据不入库。读不到时界面显示空状态。
export const DASHBOARD_SNAPSHOT = {
  schema: "console-dashboard/v1", generatedAt: "", source: "",
  scanSeconds: 0, scanComplete: false,
  server: { cpuPercent: 0, cpuCores: 0, loadAvg: [] as number[],
    memory: { total: 0, used: 0, available: 0, swapTotal: 0, swapUsed: 0 },
    diskHome: { path: "", total: 0, used: 0, free: 0 },
    diskRoot: { path: "", total: 0, used: 0, free: 0 } },
  workspaceTotalBytes: 0, workspaces: [] as unknown[], departments: [] as unknown[],
  deptRules: [] as unknown[],
  weights: { privacy: { bytes: 0, count: 0 }, important: { bytes: 0, count: 0 }, cleanable: { bytes: 0, count: 0 } },
  cleanable: { items: [] as unknown[], whitelist: "" }, cleanChannel: "",
};
