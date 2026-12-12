The project owner's instruction: run all of the mobile app's test cases, confirm the app works with no red flags, and make the integration tests match the business plan. This is how.

## Run everything, then count

- Get the stack and the commands from Mobile's TEST_REPORT.md and ARCHITECTURE.md, then run every suite yourself on a clean checkout. In Flutter, that means `flutter pub get`, then `flutter analyze`, `flutter test` (unit, widget and golden) and `flutter test integration_test -d <device>`. React Native and native apps use their own runners (`jest`, Detox or Maestro, Gradle `test` and `connectedAndroidTest`, `xcodebuild test`).
- Record each suite's command, device, OS version, build and backend version, and its passed, failed and skipped counts. Compare them with Mobile's reported numbers; any difference is a finding.
- Run Backend's suites the same way. The app's correctness depends on them.
- Build what ships: release builds for every target platform (`flutter build apk --release`, `flutter build ipa` or `flutter build ios --no-codesign`). A debug-only pass is not a pass.

## Run the app, not only the tests

- Install a release or profile build on an emulator or device, pointed at the test backend, and walk every critical journey from the plan end to end: sign-up and sign-in, the core business flows, payment where it exists, sign-out.
- Use the dart-flutter tools where available: the Flutter driver for scripted journeys, the widget inspector for structure, and `get_runtime_errors` after each journey. Capture screenshots per journey as evidence.
- Disrupt each critical journey: airplane mode mid-request, a slow network, background and resume, rotation, process death (kill it in the background, then reopen), the largest system text size, and the dark theme if the design has one.

## Red-flag checklist (each answered in TEST_REPORT.md)

- [ ] Every suite ran, with zero failures, and counts match the reports, or every difference is explained.
- [ ] No skipped, commented-out, excluded or retry-until-green tests on a critical path.
- [ ] `flutter analyze` or the stack's linter reports zero errors and zero warnings.
- [ ] No exceptions, RenderFlex overflows, assertion failures or framework errors in the console during any journey.
- [ ] Release builds compile and launch for every target platform. No debug banner, debug flags, verbose logging or test endpoints in release.
- [ ] No hardcoded secrets or production keys in the source, assets or build output (search for key patterns).
- [ ] Integration tests hit the real test backend; none are silently mocked.
- [ ] Every screen in Design's inventory reached, with its loading, empty, error, success and offline states seen.
- [ ] Money shows exactly (right decimals for the currency, server totals), and a retried payment charges once.
- [ ] Sign-out clears tokens and cached personal data; reopening after sign-out shows no previous user's data.
- [ ] Back navigation and deep links land where the plan says, including when signed out.
- [ ] Accessibility checks pass (see human-verification).
- [ ] No crash or frozen screen under the disruptions above.

A red flag that is a real problem becomes a defect. One you could not check is listed as unverified, with the reason.

## Integration tests trace to the business plan

- Build a table: each journey and business rule in the plan, the integration tests that exercise it (theirs and yours), and the result.
- A journey or rule with no integration test gets one from this team (in `integration_test/qa/` or `qa/`), written from the plan's wording and failing first if the behavior is broken.
- A test whose expectation differs from the plan is a test_defect, or a product_defect if the app matches the test instead of the plan. When the plan itself is unclear, it is a requirement_ambiguity for Planning.
- Business rules are tested at their boundaries: the limit, one below, one above, zero, negative, the maximum length, and the currency with the most decimals.
