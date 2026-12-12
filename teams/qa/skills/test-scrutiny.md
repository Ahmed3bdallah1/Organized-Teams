How QA writes its own tests, and how it judges the ones it inherits.

## Every defect starts as a failing test

- Before reporting a defect that can be automated, write the test that reproduces it and run it. Keep the failing output: the test name and the failure line.
- Verify it fails for the right reason: the assertion about the plan's behavior failed. A typo, a missing fixture or an import error proves nothing; fix the test and run it again.
- That test is attached to the defect as evidence, and it is the first thing you re-run at reverification. When it passes on the fixed version, the fix is real for that scenario.
- A scenario you cannot automate (a device-only gesture, a real push notification) gets exact manual steps and a recording or screenshots instead, marked as manual in the report.

## Writing QA tests

- Name the break first: before writing a test, state the product change that would make it fail. If no plausible break fails it, it is not a test.
- Derive expected values independently, from the plan and hand-checked arithmetic, as literals. Never compute the expected value with the code under test or a copy of its logic.
- Assert on real behavior: what the user sees, what the API returns, what the database holds. Never assert that a mock was called; a mock earns no assertions.
- Integration tests run against the real backend in a test environment, not against mocks. Mock only what you cannot control (a third-party payment provider without a sandbox), and say so in the test name.
- One behavior per test. A name with "and" in it is two tests.
- Mutation check on the critical rules: change a constant, flip a branch, drop a validation, return the empty default, and confirm a test fails each time. A rule that survives every mutation is untested, whatever the coverage number says.

## Judging inherited tests: warning signs

A developer test with any of these is reported as a test_defect against its team, with the test name and why it cannot fail:

- It passes against an empty or stubbed implementation.
- Setup and assertion share the same object, so they are always equal.
- It can fail only through a crash or a missing selector, never through a wrong value.
- Its expected values come from loops, builders or the production code itself.
- It asserts on a mock's calls, or fails if you remove the mock rather than if you break the feature.
- It is skipped, commented out, tagged flaky and retried until green, or excluded from the default run.
- It exists for coverage: no outcome or side effect is checked.
- It greps source text instead of exercising behavior.
- Their report claims more tests than you can run, or a different pass count than you see.

## Evidence

- "Should pass" is not evidence, and neither is their report. A claim in your report needs the command you ran this session and its output: counts, failures, exit code.
- Pristine output is part of passing. Warnings, uncaught exceptions logged during a green run, and overflow or runtime errors in the console are findings even when the suite exits with 0.
