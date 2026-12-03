# Rehearsal: website illustrations

Built with the Stageshow kit (`site-src/kit`, MIT, copied from the skill; its third-party brand artwork and
`BrandMark` were removed because they're unused), bundled by Vite into
`docs/assets/illustrations.js` + `illustrations.css`. No CDN, no fonts, no requests at runtime.

Build: `cd site-src && npm install && npm run build` (writes into `docs/assets/`, keeps the poster JPEGs there).

## What is here

- `RedactHero.tsx`: the landing-page hero. The app's page in a browser at `127.0.0.1:8731` ("this computer"),
  badge "Running on this Mac". A W-2 is dragged in from past the left edge, the 4 personal values light up,
  "Redact everything found" turns them into `[PERSON_1]`, `[SSN_1]`, `[ORG_1]`, `[ADDRESS_1]` (amounts stay),
  "Copy text for AI" → "Copied ✓", then Restore: Cmd+V pastes the AI's answer, Restore brings "John Q. Public" and
  "Acme Widgets Inc" back. Clicking Redact opens a fresh page and the pointer leaves for the next file (the reset's
  cause). About 15.5 s. Invented data only.
  - Wide design 600×470, compact design 358×352 (below 560 px): short labels, five rows, no checkbox row, no
    Restore heading/select, so the bled window stays wider than tall.
  - Poster (reduced motion, Pause, and the static fallback before JS): the redacted W-2 with "verified" and
    "Copy text for AI". Static JPEGs of it: `docs/assets/hero-poster{,-dark,-compact,-compact-dark}.jpg`.
- `MacSteps.tsx`: three stills for the one-time "Open Anyway" steps (warning → Privacy & Security → confirm).
  Simplified drawings, no Apple logos; bars where exact wording is uncertain; the pointer rests on the one button
  to click. 400×270.
- `look.css`: the app's own tokens (`ui/src/styles.css`) mapped onto the kit's. `mac.css`: macOS-like tokens.

## Golds copied

- `upload` (layout and the drag image: a file carried onto a drop target, list lights up under it) and
  `hero-demo` (beats, named targets, keycaps). The desktop icon from `upload` was replaced by the file entering
  from outside the frame, because a desktop column next to a corner-bled window broke the one-gutter rule.
- `static-card` for the three stills (corner-bled window, satellite dialog straddling it).

## Changed from the golds

- Product look: blue primary #1f6feb, warm light grays, the app's real labels and layout (results card,
  Restore page with its document picker and two text boxes).
- Page swap inside one window (Redact ↔ Restore) crossfades the body only, 8 px rise.
- Values change with `Swap` (placeholder in place of the value), the head and actions with `States`.
- Host page element styles live in `@layer site-base` (lower than `stageshow`) so `kbd`, `p`, `a` styles on the
  page don't leak into the stage (they made the keycaps white before).

## Gate results (`film.mjs --gate`, last run)

- Hero, 1440 wide, light: rehearsal passed. 390 wide, light: passed. 390 wide, dark: passed. 1440 dark: passed.
- Stills (warning, settings, confirm) at 1200 and 390, light and dark: passed.
- Remaining non-gate notes: `jump` of about 4 px on the `Swap` width for "Acme Widgets Inc" → `[ORG_1]` (kit
  Swap easing), `handoff shift` 0.5 px in `Roll`, several "near aligned" notes (button label inset vs. row
  labels; intentional, it's the button's padding).

## Not checked

- Safari and Firefox rendering (filmed in headless Chrome only).
- Real VoiceOver pass (the stages are `role="img"` with a text description; their contents are not announced).
- The stills before JS loads show an empty tinted box of the right size (the step text carries the instruction).
