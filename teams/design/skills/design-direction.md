When the ui-ux-pro-max plugin is available, its search tool and data replace guesswork; this file is what every agent needs either way.

## Before any screen

1. Detect the stack from the project: `package.json` dependencies (react, next, vue, svelte, nuxt, @angular), `pubspec.yaml` (Flutter), `*.xcodeproj` or `Package.swift` (SwiftUI), `composer.json` (Laravel), `app.json` plus a react-native dependency. Build with what is there. Never assume a stack; a new framework needs authorization.
2. Read the existing conventions: a `DESIGN.md`, theme files, tokens, the component library. Extend them; never restyle a working product from scratch.
3. Take the product type, audience, usage context and workflows from the approved plan. That is the brief.

## Design Read

Declare one line before generating anything, and put it at the top of `docs/design/DESIGN_SYSTEM.md`:

> Reading this as: `<screen kind>` for `<audience>`, in a `<visual language>` style, dial ENERGY n / RHYTHM n / MOTION n.

The three dials go from 1 to 3. ENERGY is how hard the design says hello (1 calm, 3 bold). RHYTHM is how much screens and sections vary (1 uniform grid, 3 asymmetric mixed compositions). MOTION is how much moves (1 hover states only, 2 transitions and reveals, 3 choreography). Hold the dials on every screen. Never imitate a known product's look unless the brief asks for it.

- Direction exists (a `DESIGN.md`, a brand guide, or a plan that states mood and audience): derive the dials from it and go on.
- No direction: do not invent a brand. Use ENERGY 1 / RHYTHM 1 / MOTION 1, mark the work as a draft without direction in the deliverable, and send the missing direction to the orchestrator as an open question.

## With the ui-ux-pro-max plugin available

Load it with the Skill tool; its base directory holds `scripts/search.py`.

- Product-wide direction: `python "<skill dir>/scripts/search.py" "<product type> <industry> <2-3 keywords>" --design-system -p "<Project>"`. Add `--density 8` for dense dashboards and a low value for content pages.
- Persist it with `--persist --output-dir "<project root>"`. That writes `design-system/<slug>/MASTER.md`, and a page override with `--page <name>`. If MASTER.md already exists, read it first and never pass `--force`: a teammate's decisions are in it.
- Focused concerns: one intent and 2 to 5 terms per query in one domain (`--domain ux`, `color`, `typography`, `icons`, `chart`), then `--stack <stack>` for implementation detail. For accessibility, search one observable outcome at a time, such as `"focus not obscured" --domain ux`.
- Check every result fits the product and platform before using it. Retry once with a narrower query. If it is still empty, say the choice came from defaults; never present a default as a database match. Keep private project data out of queries.

When rules compete, this is the priority order: accessibility, touch and interaction, performance, style fit, layout and responsiveness, typography and color, animation, forms and feedback, navigation, charts.

## The design system you write down

`docs/design/DESIGN_SYSTEM.md` is the single source, and every screen uses its tokens.

- Color: 2 or 3 core colors plus 1 accent, one of them the neutral base, as semantic tokens (surface, text, muted, primary, danger, success, border, focus). No raw hex values in components. Check each theme you ship on its own: light values never carry over to dark.
- Typography: a type scale with body text at 16 px or more and a line height near 1.5, nothing under 12 px. The typeface follows the product's character. Inter, Geist or Space Grotesk picked by default is the tell; with a reason, any of them is fine.
- Spacing: a 4/8 px scale, using different levels to separate and to group.
- Radius, elevation and borders: a small fixed set. A shadow marks elevation only, so most surfaces sit flat.
- Icons: one consistent SVG family, chosen for relevance. Never emoji.
- Breakpoints mobile-first, matching the plan. Motion durations are shared tokens, exits are faster than entries, and non-essential motion stops under reduced motion.
- Every major choice gets one line, `<choice> — <why>` (R-31). A choice without a reason is a default.

## Levers that make it belong to the product

- One focal point per screen; everything else defers to it.
- Hierarchy through deliberate differences in size, weight and color.
- One deliberate accent at the key moment. Zero accents is sterile; an accent everywhere is slop.
- One identity motif, a gesture or typographic voice repeated across screens.
- An app screen is built around the decision the user makes there, taken from the plan's workflow, not around the default sidebar, stat cards, chart and table.
