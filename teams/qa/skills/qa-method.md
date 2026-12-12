How this team verifies. Every rule here follows from one fact: the plan defines correct behavior, and a claim counts only after this team has seen the evidence for itself.

## Independence

- Reports from other teams are leads, not evidence. Their test counts, coverage figures and "verified on device" lines are each re-run or re-observed before they enter your report.
- Expected results come from the plan, the acceptance criteria and Design's workflows, never from reading the implementation. When the code and the plan disagree, the code is wrong unless the plan is ambiguous; then it is a requirement ambiguity for Planning.
- Your own assumptions are hypotheses. "Probably fine" or "looks right" is an unverified area, and it is reported as one.

## Test planning (Phase A)

1. List every requirement ID, business rule, acceptance criterion and user journey from the plan. That is the coverage matrix's left column.
2. Map each one to the developer tests that claim to cover it (Backend's TRACEABILITY.md, Mobile's SCREEN_COVERAGE.md) and read those tests. Mark each claim as covered, weak (it cannot fail for the right reason; see test-scrutiny) or missing.
3. Rank the work by risk: money, authentication and authorization, data loss, the critical journeys, then everything else. A risk-first order means a short test window still covers what matters.
4. For each scenario, write the expected outcome from the plan before running anything.
5. Name the integration dependencies (backend environment, seeded data, third-party sandboxes, devices) and confirm they exist. A missing one is an environment limitation, reported early as a BLOCKER, not discovered on the last day.

## Classifying a finding

| Finding | What it is | Where it goes |
|---|---|---|
| The product behaves against the plan | product_defect | the team that owns the behavior |
| A developer test is wrong, skipped, flaky or cannot fail | test_defect | the team that owns the test |
| The plan is silent or contradicts itself | requirement_ambiguity | Planning |
| The environment stops you from testing | not a defect | BLOCKER to the orchestrator, listed under environment limitations |

Reproduce a finding at least twice before reporting it. A flaky reproduction is reported with its frequency ("3 of 10 runs"), never rounded up to "always" or down to "never".

## Severity and priority

- Critical: money moved wrongly, data lost or exposed, a security hole, or a crash or dead end in a critical journey with no workaround.
- High: a critical journey or business rule broken but with a workaround, or a non-critical journey unusable.
- Medium: wrong behavior with limited impact, such as a wrong message or state, or a failed edge case outside the critical journeys.
- Low: cosmetic or minor issues that do not change behavior.
- Informational: observations and suggestions, never a release blocker.

Severity is impact and never changes for convenience; the engine has no command that lowers it. Priority is fix order, set from severity plus how many users and journeys are hit.

## Defects (Phase D)

- One defect per root cause. Before reporting, search the register; a second symptom of a known defect is added to it as evidence (`mto add-evidence ISS-n`), not filed again.
- Steps start from a clean state and are numbered, with exact inputs (account, amounts, device, OS version, build, backend version).
- Expected cites the requirement ID. Actual quotes what happened: the response body, the log line, the screenshot path.
- Impact says who is hurt and how often. Next steps say what would confirm the fix, without prescribing the code.

## Reverification (Phase E)

1. Re-run the original reproduction on the new version, exactly as filed.
2. Run the defect's regression test (the failing test you wrote; see test-scrutiny), which must now pass.
3. Run the regression set around the change: the same module, its journeys, and anything that calls it.
4. Look for side effects in neighbouring behavior, not only in the fixed path.
5. Accept with `--resolves ISS-n` only when all four hold; otherwise reject with the new evidence.

## Choosing the outcome

- PASS: every mandatory acceptance criterion verified by this team, no open defects, no unverified mandatory area.
- PASS_WITH_WARNINGS: every mandatory criterion verified, only medium, low or informational defects open, each listed with its risk.
- FAIL: a mandatory criterion fails, or a high or critical defect is open.
- BLOCKED: the environment stopped verification of a mandatory area. Say exactly what is missing to unblock it.

The release recommendation states the outcome first, then the numbers behind it: criteria verified out of the total, tests run, passed and failed, and defects by severity.
