/** @typedef {"today" | "yesterday" | "week" | "earlier"} DateBucket */

/**
 * 毫秒数至下一次本地日界，按本地日历推进以兼容夏令时切换。
 * @param {Date} now
 * @returns {number}
 */
export function msUntilNextLocalMidnight(now) {
  const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return next.getTime() - now.getTime();
}

/**
 * 宽松解析时间：ISO / "YYYY-MM-DD HH:mm" / "YYYY-MM-DD" / 时间戳字符串，认不出就返回 null。
 * @param {string} value
 * @returns {Date | null}
 */
export function parseTime(value) {
  const raw = (value ?? "").trim();
  if (!raw) return null;
  if (/^\d{10}$/.test(raw)) return new Date(Number(raw) * 1000);
  if (/^\d{13}$/.test(raw)) return new Date(Number(raw));
  const hm = raw.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2})/);
  if (hm) {
    return new Date(Number(hm[1]), Number(hm[2]) - 1, Number(hm[3]), Number(hm[4]), Number(hm[5]));
  }
  const dm = raw.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (dm) return new Date(Number(dm[1]), Number(dm[2]) - 1, Number(dm[3]), 0, 0);
  const parsed = Date.parse(raw);
  return Number.isNaN(parsed) ? null : new Date(parsed);
}

/**
 * @param {string} value
 * @param {Date} now
 * @returns {number | null}
 */
export function dayDiff(value, now) {
  const d = parseTime(value);
  if (!d) return null;
  const a = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const b = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((a - b) / 86400000);
}

/**
 * 今天 / 昨天 / 近 7 天 / 更早；无法识别的时间仍归「更早」，晚于今天的日期不纳入过去日期筛选。
 * @param {string} value
 * @param {Date} now
 * @returns {DateBucket | null}
 */
export function bucketOf(value, now) {
  const diff = dayDiff(value, now);
  if (diff === null) return "earlier";
  if (diff < 0) return null;
  if (diff === 0) return "today";
  if (diff === 1) return "yesterday";
  if (diff <= 6) return "week";
  return "earlier";
}
