# DS Bot avatar code (copied verbatim)

Copied unchanged (attribution header aside) from DS Bot,
https://github.com/Fei-Craft/DS-Bot, commit
f45bf59c9820616ed0d774d96eb2dc28f51a9288:

- `characters.js`, `inks.js`, `lru.js`, `motion-rest.js` ←
  `ds-bot/src/shared/`
- `effects.js` ← `ds-bot/src/client/effects.js`
- `avatar/*.js` (clips, engine, face, live, mesh, models, outlines,
  render, rig, sdf, silhouette, stage, states, steps) ←
  `ds-bot/src/client/avatar/` — the original live 3D animation engine:
  one shared clock, a canvas over each mark's flat art, only visible
  marks animate, off-screen / hidden-page marks are skipped, resting
  marks sleep between blinks, `prefers-reduced-motion` holds them still.
- `avatar-live-lazy.js` ← `app/ui/src/lazy-client/avatar-live-lazy.js`,
  with only its two relative import paths adjusted to this layout: flat
  SVG paints immediately, the engine loads on idle / first activity.

DS Bot is licensed under the Apache License, Version 2.0. `LICENSE` and
`NOTICE` in this directory are the upstream files, kept as the license
requires. Copyright 2026 Fei2411 and the DS Bot contributors.

The console wires avatars the way DS Bot's `mark.js` BotMark/useLive
does: `lookOf({ id })` picks the character + ink by the original FNV-1a
hash assignment, the chief uses `MAIN_LOOK` (whale / deepseek), the flat
SVG comes from `characterMarkup` with a per-instance mask id, and a
`LiveMark` takes over from the same pose when the mark first moves.
Running bots play the upstream `working` state; resting bots are `live`
at the `lively` motion level (`body[data-bt-motion]`, upstream's own
setting knob), so they blink and fidget; hover pets, click pokes. The
`--bt-ink-*` variables the markup and canvas paint with are defined in
`../theme.css` from `INKS`, mirroring upstream `styles.js`, as are the
`.bt-mark` / `.bt-mark-live` host rules.
