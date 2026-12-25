import type { MuseV9State } from "./useMuseV9State";

export type MuseV9Model = MuseV9State & {
  onConnect?: (key: string) => Promise<void>;
  onDisconnect?: () => Promise<void>;
  onExitV9?: () => void;
  isMainInert: boolean;
};
