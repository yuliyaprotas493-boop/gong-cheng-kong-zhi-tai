# dsh-context Fleet transplant

Source: https://github.com/bowenliang123/dsh-context (package.json
repository; cloned as KKxiaolin/dsh-context), commit `3bf5525`,
version 0.78.2, Apache License 2.0 — see `LICENSE` in this directory.
Local clone used for the copy:
`~/workspace/research_notes/dsh-context-console/dsh-context`.
Only static UI/CSS/component source was read and copied; no install
scripts or executables from the clone were run, and no dependency was
added.

## Copied verbatim (only a provenance header added)

- `components/fleetSummary.tsx`, `components/memberBoard.tsx` (one
  search-matching line extended, noted inline), `components/taskBoard.tsx`,
  `components/commsPanel.tsx`, `components/commsChannel.tsx`,
  `components/commsEvent.tsx`, `components/commsAgent.tsx`,
  `components/clearableInput.tsx`, `components/section.tsx`,
  `components/richText.tsx`
- `agentTree.ts` (forest layout `layoutForest`, `lineageOf`,
  `familyHue`, bar segments), `commsModel.ts` (channel pairing),
  `fleetTeam.ts`, `fleetAgents.ts`, `fleetDetail.ts` (one guard: the
  host fetcher stays inert when `FLEET_ROUTE` is empty), `format.ts`,
  `i18nZh.ts` (full Chinese dictionary), `lru.ts`, `overscroll.ts`,
  `revealScroll.ts`, `headline.ts` (reserve import stubbed)
- `styles/base.css`, `styles/agentGraph.css`, `styles/fleet.css`,
  `styles/detailSections.css`
- In every component, the import of
  `@deepseek-ai/dsh-client-ui-primitives` (host-provided package) is
  repointed to `../host-primitives`; import names are unchanged.
  Relative `shared/types` paths were adjusted to this directory layout.

## Adapted (host API / data layer only)

- `components/fleetView.tsx` — upstream `makeFleetView(ctx, kit, heads)`
  pulls forest/team/details/comms from DeepSeek Harness services
  (`useContextSession`, `useFleetModel`, `useFleetDetails`, model
  prices, session navigation, upgrade gate). Here the same shapes
  arrive as props; the shared hover/pin/owner-filter/focus-task state,
  select/pinToggle linkage, column-height sync, and
  summary → graph | members+tasks → comms layout are upstream logic.
- `components/agentGraph.tsx` — factory closure replaced by props
  (forest/team/kit/onOpen); the inspector panel is not transplanted
  (upstream Fleet passes `inspector={false}`). Card metric: upstream
  shows billed tokens + cost; this console has no token/cost data, so
  the metric is the workstation's real comms-record count and the bar
  its share of the busiest workstation's records.
- `adapter.tsx` — builds AgentForest / FleetTeam / FleetDetailState /
  CommsRow[] / CommsAgent map from the console's comms log
  (`u05-comms.jsonl` via `getMessages`, paged in full), task pool, and
  workstation roster. Chief is the forest root; workstations hang
  under it by function. Report-like kinds map to upstream `settled`,
  review requests to `mailbox`, the rest to `relay`, with the real
  kind label preserved on each row. Label overrides in the adapter
  rename only the strings whose data semantics differ (record counts
  instead of tokens/steps, etc.); all other text is upstream's
  dictionary.
- Host adapters with upstream names/interfaces: `host-primitives.tsx`
  (icons, StateDot, JsonTree, MarkdownText = console renderer,
  writeClipboard), `primitives.ts`, `services.ts` (narrowing helpers;
  projection parsers return null — no host projections here),
  `cost.ts` (estimates return null — no price data, nothing invented),
  `categories.ts` (CATS = workstation functions instead of context
  categories), `viewkit.ts`, `i18n.ts`, `fleetModel.ts`
  (FleetDetailState interface only), `apiRoutes.ts` (empty route),
  `shared/types.ts` (subset of upstream types the copied code reads).
- `theme.css` defines the host `--dsw-*` variables upstream CSS reads,
  mapped to console tokens, plus upstream's animation tokens
  (`--animate-lc-*` from `styles/tailwind.css`). `.lc-root` padding/
  height are neutralized because the console shell owns scrolling,
  and on phones the graph stage height is capped at 55vh (upstream
  syncs it to the members column, which single-column would bury
  members/tasks/comms thousands of px below).

## Not transplanted

Context-insight pages (overview/trends/browser/commands/settings),
the agent inspector panel, host session navigation, model pricing,
and anything requiring DeepSeek Harness runtime services. No
context-token or cost figures are shown: the console has no such
data and does not fabricate it.
