import type { WorkbenchFacts, WorkbenchView } from "../workbenchFacts";
import type { V9IntentResult } from "./types";

export interface MuseV9ShellProps {
  facts?: WorkbenchFacts | null;
  view?: WorkbenchView | null;
  /** 必须等后端回执：confirmed 才算已定，failed/unknown 不得报成功。 */
  onIntent?: (actionId: string) => Promise<V9IntentResult>;
  onConnect?: (key: string) => Promise<void>;
  onExitV9?: () => void;
  /** 只读产物/执行器状态查询用的内存令牌；为空时走同源会话 cookie。 */
  getReadToken?: () => string;
}
