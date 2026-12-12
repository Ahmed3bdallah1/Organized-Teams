These checks usually run on a finished interface. Here they become requirements, so Design, Mobile and QA build and test against them from the first day instead of finding the gaps in review.

The product must stay usable by people with different eyes, hands and setups: screen-reader users, keyboard-only users, low vision and zoom, color blindness, bright sunlight, motion sensitivity, one hand on a phone. Include them in the user types (section 1 and the business analysis), and give each core workflow at least one acceptance criterion that one of them can complete.

## Requirements every plan with a user interface carries

Put these in section 4 under the area `A11Y`, adapted to the platforms in scope, and name each verification in section 18. Leave one out only with a written reason, for example "API only, no UI". Every requirement states a threshold; "accessible", "good contrast" and "user-friendly" are not requirements.

| ID | Requirement | Verified by |
|----|-------------|-------------|
| REQ-A11Y-001 | Text meets WCAG AA contrast: 4.5:1 normal, 3:1 large (18px+), at the worst point of any image or gradient behind it | Computed ratio for every color pairing, never judged by eye |
| REQ-A11Y-002 | Component edges, icons, focus rings and status indicators reach 3:1 against adjacent colors (WCAG 1.4.11) | Computed ratio |
| REQ-A11Y-003 | Every interactive element works by keyboard: tab order follows visual order, Enter and Space activate, Escape closes dialogs, no hover-only menus or drag without an alternative | Keyboard-only walkthrough of each workflow in section 7 |
| REQ-A11Y-004 | The focused element always shows a visible focus indicator at 3:1, in every theme shipped | Walkthrough in each theme |
| REQ-A11Y-005 | No information is carried by color alone; errors say in words what is wrong and how to fix it | Review of every status and error state |
| REQ-A11Y-006 | Every data view has empty, loading and error states; loading has text, and the error says what happened and what to do next | State checklist per view |
| REQ-A11Y-007 | Text resizes to 200% without clipping or horizontal scrolling; the on-screen keyboard never covers the focused field | 200% zoom on a narrow viewport; device or emulator keyboard |
| REQ-A11Y-008 | Actions are buttons and navigation is links; every control has an accessible name matching its visible label; every field has a visible label, not a placeholder; images have alt text | Screen-reader pass of each workflow |
| REQ-A11Y-009 | Non-essential motion stops under the reduced-motion setting; anything moving longer than 5 seconds has a pause control | OS reduced-motion setting on |
| REQ-A11Y-010 | Touch targets are at least 44 px; no horizontal overflow at any breakpoint | Layout check at each breakpoint |

Contrast is computed with the WCAG 2.x relative-luminance formula, comparing the unrounded ratio: 4.498:1 displays as 4.50 and still fails 4.5:1. Grey-on-grey pairs are where agents most often claim a pass that is not there.

## How the rest of the plan reflects it

- Workflows (section 7): every user action names its outcome, its failure outcome and its keyboard path. A control with no defined behavior is not in the plan (R-26).
- Edge cases (section 13): the empty, loading and error state of each data view is listed, not just the ideal path (R-27, C-4).
- No compliance claim the plan cannot back (R-36): write "targets WCAG 2.2 AA, verified by the checks in section 18", never "is accessible" or "is WCAG compliant". A Lighthouse score alone never proves conformance.
- The plan sets requirements, not colors. If the user supplied a palette or brand, list pairings that look close to a threshold as an open question for the Design team.
