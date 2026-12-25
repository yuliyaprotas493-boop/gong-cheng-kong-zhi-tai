import type { WorkbenchFacts, WorkbenchView } from "../workbenchFacts";

export interface MuseV9ShellProps {
  facts?: WorkbenchFacts | null;
  view?: WorkbenchView | null;
  onIntent?: (actionId: string) => void;
  onExitV9?: () => void;
}
