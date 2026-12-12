If the Skill tool offers `code-review` or `security-review` in your session, run them on the team's changes as well.

## Code review: a senior or the leader, on every reviewed task

- Look for correctness bugs first: wrong behavior, crashes, unhandled states, races, leaks, and broken contracts with the API or the design. Style comes last, if at all.
- Read the change and run its tests. Never approve from the description.
- Every finding names the concrete failure: the input or state, what goes wrong, and the file and line. A suspicion you cannot turn into a failure scenario is a question, not a finding.
- Verify each finding before reporting it, by reproducing it or reasoning it through to the line. Drop what does not survive.
- Rank findings: blocks release, must fix, or minor. A minor does not block approval; it goes in the note.
- Judge against the project's own rules (ARCHITECTURE.md, the design system, the API contract), not personal taste.
- Approve with what you checked: `mto task update T-n --status done --note "ran <command>: 23 passed; checked <what>"`.

## Security review: a senior member, before `mto complete-work`

Review the team's changes for exploitable problems only. Each finding gives the attack, the impact and the fix. Check:

1. No powerful keys (service keys, signing keys, admin credentials) in the binary, assets or source. Only public client keys, such as a Supabase anon key with RLS enabled.
2. Tokens and personal data only in Keychain or Keystore-backed storage, never in shared preferences, plain files or logs. Logout clears them.
3. HTTPS only (App Transport Security on iOS, cleartext disabled in Android's network security config), pinning as specified, and no debug proxy trusted in release builds.
4. Deep links, intents and notification payloads validated as untrusted input. No action without authentication. Exported Android components locked down.
5. WebViews load trusted origins only, expose minimal JavaScript bridges, and have no file access.
6. Biometric unlock releases a Keystore or Keychain key; it is never a boolean.
7. Logs, analytics and crash reports carry no tokens, passwords or personal data.
8. Release builds: obfuscation or minification on where the stack supports it, debug flags off, sensitive data excluded from device backups.

Record what was checked, the findings and the fixes under security considerations in `docs/mobile/ARCHITECTURE.md`.
