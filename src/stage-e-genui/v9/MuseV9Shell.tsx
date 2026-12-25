import { useMuseV9Core } from "./useMuseV9Core";
import { useMuseV9Interaction } from "./useMuseV9Interaction";
import type { MuseV9Model } from "./shellModel";
import type { MuseV9ShellProps } from "./shellProps";
import { ShellChrome } from "./ShellChrome";
import { SpaceViews } from "./SpaceViews";
import { DetailSheet } from "./DetailSheet";
import { AiBook } from "./AiBook";
import { ContextMenus } from "./ContextMenus";
import "./muse-v9.css";

export type { MuseV9ShellProps } from "./shellProps";

export function MuseV9Shell(props: MuseV9ShellProps) {
  const { onConnect, onExitV9, getReadToken } = props;
  const core = useMuseV9Core(props);
  const ui = useMuseV9Interaction(core);
  const isMainInert = core.mode !== "idle" || Boolean(ui.cardCtx);
  const m: MuseV9Model = { ...core, ...ui, onConnect, onExitV9, isMainInert, getReadToken };

  return (
    <div
      className="mv9-app"
      data-mode={core.mode}
      data-theme={core.prefs.theme}
      data-density={core.prefs.density}
      data-space={core.space}
    >
      <ShellChrome m={m} />
      <SpaceViews m={m} />
      <DetailSheet m={m} />
      <AiBook m={m} />
      <ContextMenus m={m} />
    </div>
  );
}
