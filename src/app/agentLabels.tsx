import { cleanRecordText, Icon, type Snapshot } from "./index";

export const TIER_ICON: Record<string,string> = {新手:"tierXinshou",帮手:"tierBangshou",干将:"tierGanjiang",骨干:"tierGugan",主干:"tierZhugan"};
export function TierTag({ tier }: { tier: string }) {
  return (
    <span className="inline-flex items-center gap-1 align-middle">
      {TIER_ICON[tier] && <Icon d={TIER_ICON[tier]} size={13} />}
      {tier}
    </span>
  );
}

// 机器日志 → 人话：去掉时间戳、英文状态码换中文、去掉无意义的统计口径。
export function humanizeLog(raw: string): string {
  return cleanRecordText(raw)
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z/g, "")
    .replace(/[（(]\s*[)）]/g, "")
    .replace(/\bDONE\b/g, "做完")
    .replace(/\bREADY\b/g, "可以开工")
    .replace(/\bBLOCKED\b/g, "在等别人")
    .replace(/\bRUNNING\b/g, "在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bcomms\b/gi, "消息")
    .replace(/\bfeed\b/gi, "名单")
    .replace(/\bAgent\b/g, " 个 AI")
    .replace(/\s+([，。；：、])/g, "$1")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

// ---------- CrewVela toolbox: templates / daily / search / feishu ----------

export type QuotaData = Snapshot["quota"];
