// 断网保留旧数据 + 低额度真源映射（整改2路5，自 api.ts 抽出守棘轮）。
// 最近一次真快照缓存：读取失败回带时间戳旧数据明标只读，不回空快照
// 覆盖真数据；从未读到过才回 null 走空状态。stored 空状态不入缓存。
type Any = any;
let lastGoodLive: Any = null;
export const cacheLive = (result: Any) => {
  lastGoodLive = JSON.parse(JSON.stringify(result));
};
export const staleLive = (diag: string, demo: boolean, decisions: Any) => {
  if (!lastGoodLive) return null;
  const snap = JSON.parse(JSON.stringify(lastGoodLive.snapshot));
  const ageSec = Math.round((Date.now() - Date.parse(lastGoodLive.readAt || "")) / 1000);
  const age = Number.isFinite(ageSec) && ageSec >= 0 ? `${ageSec}秒前` : "时间未知";
  snap.dataStatus = { ...(snap.dataStatus || {}), demo, staleReadonly: true,
    ageSec: Number.isFinite(ageSec) && ageSec >= 0 ? ageSec : null,
    diag: `${diag}；看到的是 ${lastGoodLive.readAt} 的旧数据（只读，${age}），不是现况` };
  return { snapshot: snap, source: "stored", readAt: lastGoodLive.readAt,
    feedMtimeMs: lastGoodLive.feedMtimeMs, diag: snap.dataStatus.diag,
    decisions, history: lastGoodLive.history, staleReadonly: true };
};
// 低额度告警卡真数据：snap.quota 此前从未填充，告警恒空。真源
// bot-quota-live.json channels.weekRemainPct 映射 lanes.remainWeekPct；
// 读不到回 null 不编数。
export const fetchQuota = async (fetchJson: (u: string) => Promise<Any>) => {
  try {
    const d = await fetchJson("./bot-quota-live.json");
    if (!d || d.schema !== "bot-quota/v2" || !Array.isArray(d.channels)) return null;
    return { fetchedAt: typeof d.checkedAt === "string" ? d.checkedAt : "",
      source: "bot-quota-live.json", pending: [],
      providers: d.channels.map((c: Any) => ({ provider: String(c.provider || ""),
        label: String(c.label || c.provider || ""), windows: [],
        lanes: [{ model: "general", remain5hPct: null,
          remainWeekPct: Number.isFinite(c.weekRemainPct) ? c.weekRemainPct : null }] })) };
  } catch { return null; }
};
