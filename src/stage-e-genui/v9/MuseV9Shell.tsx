// V9 界面规范：改动前先读 src/stage-e-genui/v9/UI_PRINCIPLES.md
import { useMuseV9State } from "./useMuseV9State";
import type { MuseV9Model } from "./shellModel";
import type { MuseV9ShellProps } from "./shellProps";
import { ShellChrome } from "./ShellChrome";
import { SpaceViews } from "./SpaceViews";
import { DetailSheet } from "./DetailSheet";
import { AiBook } from "./AiBook";
import { ContextMenus } from "./ContextMenus";
import "./styles/prototype-v9.css";

export type { MuseV9ShellProps } from "./shellProps";

export function MuseV9Shell(props: MuseV9ShellProps) {
  const { onExitV9, onConnect, onDisconnect } = props;
  const state = useMuseV9State(props);
  const isMainInert = state.mode !== "idle" || Boolean(state.cardCtx);
  const m: MuseV9Model = { ...state, onExitV9, onConnect, onDisconnect, isMainInert };

  return (
    <div
      className="mv9-app"
      data-editing="false"
      data-mode={state.mode}
      data-theme={state.prefs.theme}
      data-density={state.prefs.density}
      data-space={state.space}
    >
      <ShellChrome m={m} />
      <SpaceViews m={m} />
      <DetailSheet m={m} />
      <AiBook m={m} />
      <ContextMenus m={m} />
    </div>
  );
}
