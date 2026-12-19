// 心跳投影读取方纯逻辑（加速学习28）：读 snapshot-loop-public.json
// （snapshot-loop-public/v1，scripts/heartbeat_projection.py 白名单
// 脱敏投影 + publish_web 同源双发）。本文件只做形状校验与文案
// 派生（无 JSX、无 fetch），横幅组件在 heartbeatBanner.tsx。
// 三态分开：读不到（组件层）/ 形状不对·过期（明标未知，不显
// 假 0、不把旧数当现状）/ 读到了显 state、年龄、stale、连续
// 失败、degradedCounts 与 reasons。字段缺失或 null 是「未知」
// 明标，不按 0/正常冒充；类型写错是形状坏，整卡 unknown。
// 本地接读≠空间已部署≠用户已看到，部署+入口真验前不报可见。

// 投影随 snapshot_loop 每轮（intervalSec 约 30 秒）生产，>300 秒
// 没新投影转过期明标；明显未来时间同样不可信。与 advisory /
// supervisor 同口径。
export const HEARTBEAT_MAX_AGE_MS = 300 * 1000;

export type HeartbeatView = {
  tone: "alert" | "ok" | "unknown";
  title: string;
  detail: string;
  lines: string[];
};

const isCount = (v: unknown): v is number =>
  typeof v === "number" && Number.isSafeInteger(v) && v >= 0;

// 年龄文案纯函数（可测）：负数是生成时间在未来（时钟超前）。
export function heartbeatAgeLabel(ageMs: number): string {
  if (!Number.isFinite(ageMs)) return "年龄未知";
  const sec = Math.round(Math.abs(ageMs) / 1000);
  const span = sec < 60 ? `${sec} 秒`
    : sec < 3600 ? `${Math.round(sec / 60)} 分钟`
    : `${Math.round(sec / 360) / 10} 小时`;
  return ageMs < 0 ? `约 ${span}后（时钟超前）` : `约 ${span}前`;
}

const clip = (s: string, max: number): string =>
  s.length > max ? `${s.slice(0, max)}…` : s;

// 加速学习29：byType 键与生产者 heartbeat_projection.py
// _DEGRADED_KEY_RE 逐字对齐（site[:行号]:ExcType[:logfail]，
// 1~3 个冒号段）。生产者只回显合规键、不合规只计 total，故
// 前端见裸 token/XSS/路径形键必是绕过生产者改写，整卡
// unknown 不回显（与既有路径键口径一致）。
const DEGRADED_KEY_RE =
  /^[A-Za-z][A-Za-z0-9_.\-]{0,31}(?::(?:[A-Za-z][A-Za-z0-9_.\-]{0,31}|\d{1,6})){1,3}$/;

// reasons 第二层防线：生产者已脱敏，前端再见疑似未脱敏串
// （绝对/Windows/UNC/~/相对上跳路径、凭据头、token 前缀、
// URL 内嵌凭据、控制符）只遮蔽该条不回显，其余真字段照显；
// 不做熵检测，避免误伤正常中文原因。
const UNSANITIZED_REASON_RE = new RegExp([
  String.raw`(?:^|[\s"'(])\/(?:home|Users|root|tmp|var|etc|opt|srv|mnt|workspace)\/`,
  String.raw`[A-Za-z]:\\`,
  String.raw`\\\\[^\s\\]+\\`,
  String.raw`(?:^|[\s"'(])~[^/\s]*\/`,
  String.raw`(?:^|[\s"'(])\.\.\/`,
  String.raw`\b(?:authorization|cookie)\b\s*[:=]?\s*\S+`,
  String.raw`\bbearer\s+[A-Za-z0-9._\-]{8,}`,
  String.raw`\b(?:sk-[A-Za-z0-9_\-]{8,}|ghp_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,})`,
  String.raw`\b(?:token|api[_-]?key|secret|password|passwd|session[_-]?id|sid)\s*[:=]\s*\S+`,
  String.raw`[a-z][a-z0-9+.\-]*:\/\/[^\s/@]+:[^\s/@]+@`,
  String.raw`[\u0000-\u001f\u007f]`,
].join("|"), "i");

export function heartbeatReasonLabel(r: string): string {
  return UNSANITIZED_REASON_RE.test(r)
    ? "（含疑似未脱敏内容，前端不回显）"
    : clip(r, 200);
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function heartbeatSummaryView(d: any, nowMs: number = Date.now()): HeartbeatView {
  const bad = (detail: string): HeartbeatView => ({
    tone: "unknown", title: "心跳投影读不到（状态未知）", detail, lines: [],
  });
  if (!d || typeof d !== "object" || Array.isArray(d)
      || d.schema !== "snapshot-loop-public/v1"
      || !["ok", "degraded"].includes(d.state)
      || !Array.isArray(d.reasons)
      || d.reasons.some((r: unknown) => typeof r !== "string" || r.trim() === ""))
    return bad("心跳投影数据形状不对（schema/state/reasons 不合 snapshot-loop-public/v1），不能当心跳正常。");
  // 生产者不变量：reasons 非空 <=> state=degraded。对不上是形状坏，
  // 不挑一头报绿。
  if ((d.state === "degraded") !== (d.reasons.length > 0))
    return bad("心跳投影数据形状不对（state 与 reasons 对不上），不能当心跳正常。");
  const genMs = Date.parse(typeof d.generatedAt === "string" ? d.generatedAt : "");
  if (!Number.isFinite(genMs))
    return bad("心跳投影缺生成时间，没法判新鲜，不能当心跳正常。");
  const ageMs = nowMs - genMs;
  if (ageMs > HEARTBEAT_MAX_AGE_MS || ageMs < -60 * 1000)
    return bad(`心跳投影最后生成 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），已过期（最后 state=${d.state} 只是旧值），旧心跳不显示为现状，也不能当心跳正常。`);

  // 类型写错（非缺失/null）= 形状坏整卡 unknown；缺失/null =
  // 未知明标、tone 降 unknown，余下真字段照显。
  const failures = d.consecutiveFailures;
  if (failures !== undefined && failures !== null && !isCount(failures))
    return bad("心跳投影数据形状不对（consecutiveFailures 非非负整数），不能当心跳正常。");
  const stale = d.stale;
  if (stale !== undefined && stale !== null && typeof stale !== "boolean")
    return bad("心跳投影数据形状不对（stale 非布尔），不能当心跳正常。");
  const dc = d.degradedCounts;
  let dcTotal: number | null = null;
  let dcByType: Record<string, number> | null = null;
  if (dc !== undefined && dc !== null) {
    if (typeof dc !== "object" || Array.isArray(dc))
      return bad("心跳投影数据形状不对（degradedCounts 非对象），不能当心跳正常。");
    if (dc.total !== undefined && dc.total !== null) {
      if (!isCount(dc.total))
        return bad("心跳投影数据形状不对（degradedCounts.total 非非负整数），不能当心跳正常。");
      dcTotal = dc.total;
    }
    if (dc.byType !== undefined && dc.byType !== null) {
      if (typeof dc.byType !== "object" || Array.isArray(dc.byType)
          || Object.values(dc.byType).some((v) => !isCount(v))
          // 生产者已过滤路径/疑似 token 键；前端按同一严正则
          // 再验，不合规是形状坏，不回显（React 转义之外多一层）。
          || Object.keys(dc.byType).some((k) => !DEGRADED_KEY_RE.test(k)))
        return bad("心跳投影数据形状不对（degradedCounts.byType 非计数表），不能当心跳正常。");
      dcByType = dc.byType;
    }
    if (dcTotal !== null && dcByType !== null) {
      const sum = Object.values(dcByType).reduce((a, b) => a + b, 0);
      // 生产者：byType 只回显合规键，sum<=total；sum<total 必带
      // reason（state=degraded）。sum>total 或 ok 却对不上都是坏。
      if (sum > dcTotal || (sum !== dcTotal && d.state === "ok"))
        return bad("心跳投影数据形状不对（degradedCounts.byType 与 total 对不上），不能当心跳正常。");
    }
  }

  const unknownParts: string[] = [];
  if (!isCount(failures)) unknownParts.push("连续失败次数");
  if (typeof stale !== "boolean") unknownParts.push("stale 标记");
  if (dcTotal === null) unknownParts.push("降级计数总数");
  if (dcByType === null) unknownParts.push("降级计数分类");

  const lines: string[] = [
    `状态 state：${d.state}${d.state === "degraded" ? "（投影降级，见下方 reasons）" : ""}`,
    `生成时间：${d.generatedAt}（${heartbeatAgeLabel(ageMs)}）`,
    `stale：${stale === true ? "是（心跳已过期/上一轮未成功）" : stale === false ? "否" : "未知（字段缺失，不按正常算）"}`,
    `连续失败 consecutiveFailures：${isCount(failures) ? failures : "未知（字段缺失，不按 0 算）"}`,
  ];
  if (dcTotal === null) {
    lines.push("降级计数 degradedCounts：未知（字段缺失，不按 0 算）");
  } else if (dcByType === null) {
    lines.push(`降级计数 degradedCounts.total：${dcTotal}；byType 分类未知（字段缺失）`);
  } else {
    const entries = Object.entries(dcByType).sort((a, b) => b[1] - a[1]);
    const shown = entries.slice(0, 10)
      .map(([k, v]) => `${clip(k, 80)}=${v}`).join("、");
    const sum = entries.reduce((a, [, v]) => a + v, 0);
    lines.push(`降级计数 degradedCounts.total：${dcTotal}`
      + (entries.length ? `；byType：${shown}${entries.length > 10 ? `，另 ${entries.length - 10} 类未显示` : ""}` : "；byType：无分类")
      + (sum !== dcTotal ? `（byType 合计 ${sum} 与 total 不一致，含未回显键，只认 total）` : ""));
  }
  if (d.reasons.length > 0) {
    for (const r of d.reasons.slice(0, 20)) lines.push(`reasons：${heartbeatReasonLabel(r)}`);
    if (d.reasons.length > 20) lines.push(`reasons 另 ${d.reasons.length - 20} 条未显示`);
  } else {
    lines.push("reasons：无");
  }

  const alert = stale === true || (isCount(failures) && failures > 0);
  if (alert)
    return {
      tone: "alert",
      title: `心跳投影报警：${stale === true ? "stale（心跳过期）" : ""}${stale === true && isCount(failures) && failures > 0 ? " · " : ""}${isCount(failures) && failures > 0 ? `连续失败 ${failures} 次` : ""}`,
      detail: `数据时间 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），state=${d.state}。本地接读，空间未部署前你入口还看不到这张卡。`,
      lines,
    };
  if (d.state === "degraded" || unknownParts.length > 0)
    return {
      tone: "unknown",
      title: d.state === "degraded"
        ? "心跳投影降级（状态未知，不等于正常）"
        : `心跳投影部分未知：${unknownParts.join("、")}（不按 0/正常算）`,
      detail: `数据时间 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），state=${d.state}。本地接读，空间未部署前你入口还看不到这张卡。`,
      lines,
    };
  return {
    tone: "ok",
    title: "心跳投影正常",
    detail: `数据时间 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），state=ok，stale=否，连续失败 0。本地接读，空间未部署前你入口还看不到这张卡。`,
    lines,
  };
}
