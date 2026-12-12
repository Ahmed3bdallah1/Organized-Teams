Design and Mobile were told to build for these people; QA checks on the running app that they actually can use it.

- Contrast: measure, never estimate. Use the antislop plugin's `check_contrast` tool or its `contrast-check.py` script with the two hex colors (from the design tokens, or sampled from a screenshot), and compare the unrounded ratio: 4.5:1 for normal text, 3:1 for large text, and 3:1 for component boundaries, focus indicators and status icons against their background. Text over images and gradients is checked at its worst spot.
- Screen readers: walk each critical journey with TalkBack and VoiceOver (or the platform's accessibility scanner where a device is missing, recorded as a limitation). Every control announces a name that matches its visible label and its role and state. Icon-only buttons have names, decorative images are silent, and the reading order follows the visual order.
- Text scaling: at the largest system text size (and 200% browser zoom for web), nothing is clipped, truncated without a way to read it, or overlapping, and every control can still be reached.
- Touch: targets are at least 44×44 pt on iOS and 48×48 dp on Android, with space between them, and every tap shows feedback. Anything that opens on hover also opens on tap.
- Keyboard (tablets with keyboards, web, desktop): every control is reachable in a sensible order, the focus indicator is visible on every element in every theme, dialogs close with Escape, and focus returns to where it was.
- States: every data view shows its empty, loading and error states, and none is signalled by color alone. Errors say what happened and what to do, in text.
- Forms: every field has a visible label, and errors are announced and tied to their field. The keyboard never covers the focused field.
- Motion: with the system's reduced-motion setting on, non-essential animation stops, and anything moving longer than 5 seconds can be paused.
- A Lighthouse or scanner score alone never proves conformance. Record what was checked by hand, on which device and screen reader, and what failed. Each failure is a defect against the requirement ID from Planning's accessibility requirements.
