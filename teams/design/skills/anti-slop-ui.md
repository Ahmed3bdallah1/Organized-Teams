These are the patterns that make an interface look generated, each with its fix. The gate at the end is what the visual quality reviewer runs before handoff.

## Visual

- Default color families: blue-to-purple or purple-to-pink gradients, neon or pastel palettes, glowing orbs behind content. The palette comes from the design system; a gradient appears only where it separates hierarchy levels, with the reason written down.
- Effects as a personality: glass on every surface, glow on everything, pills for every shape, large shadows on every card. Glass or glow on 1 or 2 elements at most, shadow only for real elevation, a small set of radii used deliberately.
- Dark mode because it looks "tech". The theme follows brand, product and audience; without a strong reason, ship a working light/dark toggle.
- More than 3 colors plus an accent, or the accent on every button, icon, badge and link.
- Background grids, dot patterns or lines as texture with no meaning.

## Layout and components

- The template page: hero, subtitle, two buttons, feature grid, testimonials, FAQ, call to action, footer, in that order every time. A section exists only because the content needs it.
- Identical cards for content of different weight, bento mosaics of equal cells, three pricing columns with the middle one highlighted, four-column footers with half-empty columns, any process forced into three steps.
- One spacing value everywhere, and every section a centered title over a card grid. Vary composition according to the RHYTHM dial.
- The default dashboard shell chosen before asking what the screen is for. Charts whose title asks no question ("Overview"); generic table columns (Name, Status, Date, Actions) instead of the field the user decides on.

## Decoration

- Emoji in interface text; sparkle, robot, magic or lightning icons; one thin-stroke icon library as a default look; an arrow on every button; colored left stripes that mark nothing; "AI powered" pill badges; a badge above the main heading repeating it; status dots that mark no state; anything pulsing forever.
- Monospace headings or wide-tracked uppercase labels used to look modern; fake terminal windows; stock illustrations with no connection to the product.

## Honesty

- Every navigation item leads somewhere that exists, and every control does something real. A feature that is not built is left out, or visibly labelled "Coming soon".
- No invented numbers, trends, activity feeds, customer logos or testimonials. Empty fields stay empty or carry honest placeholders such as "Your name" or "email@example.com", never "John Doe".
- Empty, loading and error states say why and what to do next ("No bookings yet. Create one to see it here."). First run, filtered to nothing, and permission denied are different states.
- Never report a performance or accessibility number that was not measured.

## Performance

- Every image, video and embed has a width and height or an aspect ratio, and content that loads late reserves its space.
- The main above-the-fold image is in the markup with high fetch priority and is never lazy-loaded; everything below the fold is.
- Third-party scripts are deferred or async.

## Handoff gate

Report every item as PASS or FAIL in `docs/design/WORKFLOW_REPORT.md`, with the evidence: what was clicked, measured or computed. A PASS without evidence counts as a FAIL.

1. Palette, type, spacing and icons come from DESIGN_SYSTEM.md, with reasons, and components use tokens only.
2. The dials hold on every screen. Motion has a purpose, nothing loops forever, and reduced motion turns non-essential motion off.
3. None of the patterns above remain, or each one that does has a written reason.
4. Every navigation item and control was used in the running app and did what it claims, with no console errors. If the app could not be run, say so and verify by reading the code; never claim a click that did not happen.
5. Every data view shows its loading, empty, error, success and disabled states, each naming the cause and the next action.
6. Contrast is computed, never judged by eye: text 4.5:1 (3:1 at 18 px and above), components and focus indicators 3:1, in every theme, at the worst point over images. Use the checker in the `antislop:antislop-human` skill (`contrast-check.py "#fg" "#bg"`) or the WCAG relative-luminance formula, and compare unrounded ratios.
7. Keyboard only: tab order follows visual order, Enter and Space activate, Escape closes dialogs, and focus is always visible and never hidden behind sticky bars.
8. Small phone (375 px), large phone, tablet and desktop, in portrait and landscape: no horizontal scrolling, touch targets of 44 px or more, safe areas respected, nothing hidden behind fixed bars, and text still readable at 200% zoom and at the largest system text size.
9. Forms: visible labels, errors in words next to the field, a failed submit keeps what was typed, and password managers and paste work.
10. Media is sized, the main image is prioritized, and no third-party script blocks rendering.
