// 奖惩共享小件：主包（成员页/档案勋章）与懒加载奖惩榜共用算分与勋章币，
// 单独成模块避免静态导入把整个奖惩面板拉回主包。
import type { ComponentType } from "react";
import { api, type ApiResponse } from "./api";

export type Award = ApiResponse<typeof api, "getAwards">["awards"][number];

export const GRANT_MEDALS = [
  { id: "gongxun", name: "功勋章", char: "功", points: 50, hint: "大事办成了" },
  { id: "qiaosi", name: "巧思章", char: "巧", points: 30, hint: "办法想得妙" },
  { id: "jiuhuo", name: "救火章", char: "救", points: 30, hint: "关键时刻顶上" },
  { id: "dandang", name: "担当章", char: "担", points: 20, hint: "主动扛事" },
  { id: "xixin", name: "细心章", char: "细", points: 20, hint: "查得细、没漏" },
] as const;
export const grantMedalOf = (id: string) => GRANT_MEDALS.find((m) => m.id === id);

type AutoMedal = { id: string; name: string; char: string; hint: string };
const AUTO_MEDALS: (AutoMedal & { earned: (h: HonorRow) => boolean })[] = [
  { id: "shoujiao", name: "首交付", char: "交", hint: "做完第一件事", earned: (h) => h.doneCount >= 1 },
  { id: "nengshou", name: "交付能手", char: "能", hint: "做完 3 件事", earned: (h) => h.doneCount >= 3 },
  { id: "dingliang", name: "顶梁章", char: "梁", hint: "做完 6 件事", earned: (h) => h.doneCount >= 6 },
  { id: "baguan", name: "严把关", char: "关", hint: "验收通过 3 件", earned: (h) => h.reviewCount >= 3 },
  { id: "xiangfa", name: "想法多", char: "想", hint: "记录满 100 条", earned: (h) => h.bot.count >= 100 },
  { id: "xiangfawang", name: "想法王", char: "王", hint: "记录满 300 条", earned: (h) => h.bot.count >= 300 },
];

const tierOf = (total: number): string =>
  total >= 180 ? "主干" : total >= 110 ? "骨干" : total >= 60 ? "干将" : total >= 25 ? "帮手" : "新手";

export type HonorRow = {
  bot: any;
  doneCount: number;
  reviewCount: number;
  delivery: number;
  quality: number;
  contribution: number;
  granted: number;
  total: number;
  tier: string;
  autoMedals: AutoMedal[];
  medals: Award[];
};

export const isCollectiveKey = (name: string) =>
  /未逐目录|未记录|汇总|审计口径|查不到|未署名/.test(name);

export function computeHonors(bots: any[], snap: any, awards: Award[]): HonorRow[] {
  const rows = bots
    .filter((bot) => !isCollectiveKey(bot.name))
    .map((bot) => {
    const mine = snap.tasks.filter((t) => t.owner === bot.name);
    const doneCount = mine.filter((t) => t.status === "DONE").length;
    const waitingCount = mine.filter((t) => t.status === "VERIFYING").length;
    const reviewCount = snap.tasks.filter(
      (t) => t.reviewer === bot.name && t.status === "DONE",
    ).length;
    const delivery = Math.min(doneCount * 30 + waitingCount * 10, 180);
    const quality = Math.min(reviewCount * 15, 90);
    const contribution = Math.min(bot.count, 120);
    const myAwards = awards.filter((a) => a.botKey === bot.name);
    const granted = myAwards.reduce((s, a) => s + a.points, 0);
    const total = delivery + quality + contribution + granted;
    const row: HonorRow = {
      bot,
      doneCount,
      reviewCount,
      delivery,
      quality,
      contribution,
      granted,
      total,
      tier: tierOf(total),
      autoMedals: [],
      medals: myAwards.filter((a) => a.kind === "medal"),
    };
    row.autoMedals = AUTO_MEDALS.filter((m) => m.earned(row)).map(
      ({ id, name, char, hint }) => ({ id, name, char, hint }),
    );
    return row;
  });
  return rows.sort((a, b) => b.total - a.total || b.bot.count - a.bot.count);
}

// 一枚勋章币：米黄白里靠填充深浅分亲授（实心深棕）与自动（浅底描边）。
const MEDAL_ICON: Record<string, string> = {
  功: "mdGongxun", 巧: "mdQiaosi", 救: "mdJiuhuo", 担: "mdDandang", 细: "mdXixin",
  交: "mdShoujiao", 能: "mdNengshou", 梁: "mdDingliang", 关: "mdBaguan", 想: "mdXiangfa", 王: "mdXiangfawang",
};
const TIER_ICON: Record<string, string> = {
  新手: "tierXinshou", 帮手: "tierBangshou", 干将: "tierGanjiang", 骨干: "tierGugan", 主干: "tierZhugan",
};
export function MedalCoin({
  Icon,
  char,
  name,
  granted,
  size = 34,
}: {
  Icon: ComponentType<any>;
  char: string;
  name: string;
  granted?: boolean;
  size?: number;
}) {
  return (
    <span
      role="img"
      aria-label={name}
      title={name}
      className={`relative grid shrink-0 place-items-center rounded-full font-bold ${
        granted
          ? "bg-[var(--accent)] text-[var(--on-accent)]"
          : "bg-[var(--surface-alt)] text-[var(--accent)] shadow-[inset_0_0_0_1.5px_var(--border)]"
      }`}
      style={{ width: size, height: size, fontSize: Math.round(size * 0.44) }}
    >
      {MEDAL_ICON[char] ? <Icon d={MEDAL_ICON[char]} size={Math.round(size * 0.52)} /> : char}
      <span
        aria-hidden="true"
        className="absolute rounded-full border border-current opacity-50"
        style={{ inset: Math.max(2, Math.round(size * 0.09)) }}
      />
    </span>
  );
}

