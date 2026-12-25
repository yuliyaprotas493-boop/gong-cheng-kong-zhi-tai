import type { MuseV9Core } from "./useMuseV9Core";
import type { MuseV9Interaction } from "./useMuseV9Interaction";

/** 外壳拆出的各视图共用的状态与交互集合（由 MuseV9Shell 组装）。 */
export type MuseV9Model = MuseV9Core & MuseV9Interaction & {
  onConnect?: (key: string) => Promise<void>;
  onExitV9?: () => void;
  isMainInert: boolean;
  getReadToken?: () => string;
};
