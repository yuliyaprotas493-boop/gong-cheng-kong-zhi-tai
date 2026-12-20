// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 5473–5659 行。
import { Avatar, type Bot, cleanRecordText, fnLabel, isChief, listTimeLabel, parseTime } from "./index";
import { api, type ApiResponse, type ReactNode } from "./externals";

// ---------- chat rooms: 单聊 / 集群群聊 / 多人拉群 (DS Bot semantics) ----------
// Everyone is open to chat with, arranged by functional cluster. A single
// chat is one continuous conversation with that person; each cluster has
// its group; custom groups can be pulled together with anyone. In a
// group the chief （小总， Main Bot) is admin and answers by default,
// @名字 directs a member, several @ run in parallel and each reports
// under their own Chinese name. Rooms share memory / todos / task
// board; each person keeps an independent session per room. Sending
// wakes the chief, who dispatches and writes real replies back — no
// fabricated answers, unconnected states are labelled as such.
export type RoomMemberInput = {
  key: string;
  cn: string;
  fn: string;
  model: string;
  effort: string;
  latest: string;
};
export type RoomRef = {
  id: string;
  kind: "single" | "cluster" | "custom";
  title: string;
  members: RoomMemberInput[];
};
export type RoomsData = ApiResponse<typeof api, "getRooms">;
export type RoomListItem = RoomsData["rooms"][number];
export type RoomData = ApiResponse<typeof api, "getRoom">;
export type RoomMsg = RoomData["messages"][number];

export const memberInput = (
  bot: Bot,
  displayName: (name: string) => string,
): RoomMemberInput => ({
  key: bot.name,
  cn: displayName(bot.name),
  fn: deptOf(bot),
  model: bot.model,
  effort: bot.effort,
  latest: (bot.thinking || bot.latest || "").slice(0, 600),
});
export const singleRoomRef = (
  bot: Bot,
  displayName: (name: string) => string,
): RoomRef => ({
  id: `single:${bot.name}`,
  kind: "single",
  title: displayName(bot.name),
  members: [memberInput(bot, displayName)],
});
export const clusterRoomRef = (
  fn: string,
  members: Bot[],
  displayName: (name: string) => string,
): RoomRef => ({
  id: `cluster:${fn}`,
  kind: "cluster",
  title: `${fnLabel(fn)}群`,
  members: members.map((b) => memberInput(b, displayName)),
});
// 三省六部重组（2026-12-15 绽令）：群跟着职能调。旧职能名不再上屏，
// 按名册专长归部：模型专长优先，旧职能兜底。
export const DEPT_ORDER = ["中书规划","门下审查","尚书调度","工部·前端界面","兵部·难活架构","户部·费用额度","吏部·人事名册","礼部·文档沟通","刑部·审查合规"];
export function deptOf(b: Bot): string {
  const m = (b.model||"").toLowerCase();
  if (isChief(b.name, b.fn)) return "中书规划";
  if (m.includes("opus")) return "门下审查";
  if (m.includes("minimax")) return "工部·前端界面";
  if (m.includes("gemini") || m.includes("kimi")) return "礼部·文档沟通";
  if (m.includes("glm")) return "户部·费用额度";
  const map: Record<string,string> = {
    "总控调度":"中书规划","独立审判":"门下审查","工程控制台":"尚书调度",
    "审美呈现":"工部·前端界面","接入移植":"工部·前端界面",
    "首席科学家·K3":"兵部·难活架构","首席科学家·K3外":"兵部·难活架构",
    "提示词缩减":"兵部·难活架构","其他职能":"吏部·人事名册",
    "修复验收":"刑部·审查合规","mind研究":"礼部·文档沟通",
  };
  return map[b.fn] ?? "吏部·人事名册";
}
export function clusterGroups(bots: Bot[], fnOrder: string[]): { fn: string; bots: Bot[] }[] {
  void fnOrder;
  const byFn = new Map<string, Bot[]>();
  for (const b of bots) { if (b.activity) continue; const d = deptOf(b); byFn.set(d, [...(byFn.get(d) ?? []), b]); }
  const order = [...DEPT_ORDER];
  for (const fn of byFn.keys()) if (!order.includes(fn)) order.push(fn);
  return order
    .filter((fn) => (byFn.get(fn) ?? []).length > 0)
    .map((fn) => ({
      fn,
      bots: [...(byFn.get(fn) ?? [])].sort(
        (a, b) =>
          Number(b.running) - Number(a.running) ||
          (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0),
      ),
    }));
}
export const newRoomMsgId = () =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

// 群行统一（2026-12-14 既定要求）：聊天页与谁在干页共用同一组件、同一
// 数据口径——成员拼图头像、群名(人数)、最后一句（说话人：内容）、
// 同一时间、在线绿点。最后一句取群聊真消息与成员最新活动里更新的
// 那个，两页必然一致，不再一页真消息一页暂无消息。
export function groupPreview(
  members: Bot[],
  room: RoomListItem | undefined,
  displayName: (name: string) => string,
): { text: string; at: string } {
  members = members.filter((b) => !b.activity);
  const latest = [...members]
    .filter((b) => b.last)
    .sort((x, y) => (parseTime(y.last) ?? 0) - (parseTime(x.last) ?? 0))[0];
  const botText = latest
    ? cleanRecordText(latest.latest || latest.task || latest.thinking || "") ||
      (latest.stale ? "可能卡住了，很久没动静" : "")
    : "";
  const roomText = room?.lastText
    ? `${room.lastFromCn ? `${room.lastFromCn}：` : ""}${cleanRecordText(room.lastText)}`
    : "";
  const botAt = latest && botText ? (parseTime(latest.last) ?? 0) : 0;
  const roomAt = roomText ? (parseTime(room?.lastAt ?? "") ?? 0) : 0;
  if (roomText && roomAt >= botAt) return { text: roomText, at: room?.lastAt ?? "" };
  if (latest && botText)
    return { text: `${displayName(latest.name)}：${botText}`, at: latest.last };
  const running = members.filter((b) => b.running).length;
  return {
    text: running > 0 ? `${running} 人在干活` : "还没人说话",
    at: latest?.last ?? room?.lastAt ?? "",
  };
}
export function GroupRow({
  title,
  count,
  faces,
  running,
  preview,
  at,
  unreplied,
  onOpen,
  expand,
}: {
  title: string;
  count: number;
  faces: string[];
  running: boolean;
  preview: string;
  at: string;
  unreplied: number;
  onOpen: () => void;
  expand?: ReactNode;
}) {
  return (
    <div className="flex items-center">
      <button
        type="button"
        aria-label={`打开群聊 ${title}`}
        onClick={onOpen}
        className="row-btn group-row min-w-0 flex-1"
      >
        <span aria-hidden="true" className="group-face">
          {faces.slice(0, 4).map((name) => (
            <Avatar key={name} name={name} size={22} />
          ))}
          {running && <span className="group-live" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {title}
              <span className="ml-1 font-normal text-[var(--faint)]">({count})</span>
            </span>
            {at && (
              <span className="shrink-0 text-[12px] tabular-nums text-[var(--faint)]">
                {listTimeLabel(at)}
              </span>
            )}
          </span>
          <span className="flex items-center gap-2">
            <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
              <span style={{ color: unreplied > 0 ? "var(--amber)" : running ? "var(--green)" : "var(--faint)" }}>
                {unreplied > 0 ? "● 待处理 · " : running ? "● 执行中 · " : ""}
              </span>
              {preview}
            </span>
            {unreplied > 0 && (
              <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                {unreplied}
              </span>
            )}
          </span>
        </span>
      </button>
      {expand}
    </div>
  );
}