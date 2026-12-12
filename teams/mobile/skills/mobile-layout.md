Applies to native app screens as well as web views.

- Design the phone as a real state, not a squeezed tablet or desktop layout. Phone portrait comes first, then landscape, large phones, and tablets or foldables.
- Change layout where the content breaks (window size classes, measured widths), not at named device widths. Most screens need three states, not two: one column, two columns, then the wide layout.
- Use a mobile scale: smaller type steps and tighter padding and gaps, with tap targets kept at their minimum. Follow the system text size instead of fixed sizes, and avoid fixed heights; a section sized to the full screen pushes everything else out of view.
- Grids collapse to one column. Children never hold fixed widths that burst their parent. Long strings, tables and images never overflow sideways: in Flutter, no RenderFlex overflow at the narrowest supported width and the largest text scale.
- Clip only where cropping is intended, like a thumbnail. Never hide text or controls with clipping.
- Tap targets are at least 44×44 pt on iOS and 48×48 dp on Android, with space between them. Every press shows visible feedback. On tablets and the web, anything that opens on hover also opens on tap.
- Navigation: a bottom bar for at most five primary destinations and a labelled menu for the rest. Never hide primary destinations behind an unlabelled hamburger.
- Bottom bars and sticky headers stay compact, never cover content, and respect safe areas (notch, home indicator, system bars). The keyboard never covers the focused field.
- Verify on the narrowest supported phone, a large phone, a tablet, in landscape and at the largest system text size, on each platform. Screenshots or golden tests are the evidence.
