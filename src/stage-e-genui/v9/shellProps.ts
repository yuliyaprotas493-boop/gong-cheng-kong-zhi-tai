import type { WorkbenchFacts, WorkbenchView } from "../workbenchFacts";
import type { V9IntentResult } from "./types";

export interface MuseV9ShellProps {
  facts?: WorkbenchFacts | null;
  view?: WorkbenchView | null;
  onIntent?: (actionId: string, text?: string) => void | Promise<V9IntentResult>;
  onConnect?: (key: string) => Promise<void>;
  onDisconnect?: () => Promise<void>;
  onExitV9?: () => void;
}
