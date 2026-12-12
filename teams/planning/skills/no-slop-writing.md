These rules filter out text that adds length without adding information. Six teams read the plan, so the filter applies to every line of it, and section 15 hands the comment rules on to the teams that write code.

## In the plan documents

- Every sentence tells the reader something they do not already know. Cut sentences that restate the heading, announce what a section is about to say, or summarize what it just said.
- No decoration: no banners, ALL CAPS labels, emoji or boxed headers. Plain sentence-case headings, in the 19-section order.
- No empty labels. "Business logic", "core module", "handle errors appropriately" and "robust and scalable" name a category, not a fact. Write the rule, the module's responsibility, the error and how it is handled, the number.
- No vague placeholders. "TBD", "to be improved" and "more validation may be added" are not allowed. An open question names what is unknown, who can answer it, which requirements or tasks it blocks, and the assumption the plan uses until it is answered.
- No claim without evidence (R-36, C-5). No compliance, security or performance claim the input does not back. Write the target and how it is measured, such as "p95 under 300 ms at 200 concurrent users, measured by load test", never "fast" or "secure".
- Every major decision has a one-line reason (R-31): `<decision> — <why>`. Remove any technology choice that has no requirement behind it.
- A requirement is one sentence with a subject, a verb and a measurable condition. One idea per line, short, in a plain engineer's voice.

## Handed on to the code-writing teams

Section 15 (Technical Constraints and Dependencies) states this comment policy for every implementation team:

- A comment explains what the code cannot show: the reason, a constraint, a non-obvious behavior, a business rule, a security or performance consideration, a protocol detail, a workaround. Those comments are never removed.
- One line; two only when the second line carries a new fact.
- No comments that restate the code or its signature, narrate steps ("Step 1", "First"), label sections with banners, mark the end of a block, decorate with emoji, or promise vague future work. A TODO names a specific task.
- A comment cleanup changes comments only, never the code.
