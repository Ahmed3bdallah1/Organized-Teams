How this team assesses a system as an authorized adversary. The method is the same every time: fix the scope, model the threats, test against the standards, prove what you claim with the smallest safe action, and say plainly what you did not test.

## Scope first

- Before touching anything, write the authorized scope: systems, environments, hosts, accounts, data, time window and exclusions. It comes from the plan, the project config and the user. Anything not listed is out of scope, and production is out unless the user listed it.
- Test a local or test instance with synthetic data and accounts you create, with obviously fake names and emails. If real user data turns up in a target, stop reading it and report that as a finding about the environment.
- When the scope or environment prevents testing a mandatory area, that area is unverified and the outcome is BLOCKED, with exactly what authorization or access is missing.

## Recon and threat model

- Read the plan, the backend architecture and OpenAPI contract, and the mobile architecture. List the assets (money, credentials, tokens, keys, personal data), the actors (anonymous user, authenticated user, another tenant, insider, compromised device, third party), the entry points (endpoints, deep links, push payloads, webhooks, file uploads, admin tools, the build pipeline) and the trust boundaries (device to API, API to database, API to third party, service to service).
- Use STRIDE on a data-flow diagram written in text or Mermaid. Rank each scenario by impact and likelihood, and for each one name the requirement it threatens and the test that proves or disproves it.
- Trace personal data: where it enters, where it is stored, what is logged, and where it leaves the system.

## What to test

- API, from the OWASP API Security Top 10: object-level authorization (change IDs, use another tenant's object), authentication (token lifetime, refresh rotation, brute-force limits, password reset), object property exposure and mass assignment, resource consumption (rate limits, pagination caps, upload size, expensive queries), function-level authorization (admin routes as a normal user, swapped HTTP methods), abuse of sensitive business flows, server-side request forgery, misconfiguration (CORS, headers, verbose errors, debug endpoints), undocumented or old endpoints compared with the OpenAPI contract, and unsafe use of third-party APIs.
- Backend, from the OWASP Top 10: access control, cryptographic failures, injection (SQL, NoSQL, command, template), insecure design, misconfiguration, vulnerable components, authentication failures, integrity failures (unsigned updates, unsafe deserialization), logging and monitoring failures, and SSRF.
- Mobile, from OWASP MASVS groups and MASTG techniques: storage, crypto, authentication, network (TLS and pinning), platform (permissions, intents, deep links, WebViews), code (debuggable flags, SDKs, updates), resilience and privacy. Inspect the release build's manifest or plist, backups, logs, local databases and Keychain or Keystore items; try an intercepting proxy with an untrusted CA against a release build; send crafted deep links. Missing root detection or obfuscation is a hardening note, not a vulnerability on its own.
- Business logic: negative amounts, rounding, currency swaps, replayed idempotency keys across users, races on a balance, skipping a step by calling a later endpoint, privilege gained through invite, share or transfer flows.
- Dependencies and configuration: audit the lockfiles with the ecosystem's tool (`npm audit`, `pip-audit`, `osv-scanner`, `trivy fs`), search files and history for committed secrets, and check TLS settings, headers, debug flags, default credentials and what the logs contain.
- Use the standard tools when they are installed and record their version and command. A missing tool leaves an area unverified; it never counts as a pass.

## Validating a finding

- Confirm with the smallest safe action: read one canary record you created, not the table; show injection with a harmless boolean or timing check; stop as soon as the flaw is proven. No data dumps, no persistence, no pivoting, no denial of service.
- Write each proof as a small automated test under `security/` that fails while the flaw exists and passes once fixed. Keep the failing output. Reproduce at least twice.
- Redact credentials in evidence: keep the first four characters and the length, for example `sk_l…(32)`. Never paste a real token, key, password or personal data into a report or file.
- File something you reproduced as `confirmed_vulnerability`. Something you reasoned from code or configuration without reproducing is a `potential_risk`, with why it is unconfirmed and what would confirm it. Hardening advice with no exploit is `informational_finding`.

## Severity and confidence

- Score with CVSS v3.1, or 4.0 where the team uses it, and put the vector string in the finding's `cvss` field. Then adjust for this system's business impact and say why.
- Critical: unauthenticated or cross-tenant access to money or personal data, remote code execution, full account takeover, or authentication bypass. High: privilege escalation by an authenticated user, large data exposure, or a bypassed payment control. Medium: needs unusual conditions or has limited impact. Low: a minor or defense-in-depth gap.
- Confidence is confirmed (reproduced, proof test exists), probable (partial evidence) or possible (reasoned only). Only confirmed findings are filed as confirmed.
- The number follows the analysis. Never lower a severity to pass a release, and never raise one to get attention.

## Remediation and retest

- A recommendation names the root cause, the place in the code, the secure pattern to use and the test that should accompany the fix. A filter or WAF rule is not a fix.
- After a fix, re-run the proof, try variants (other endpoints, encodings, methods, the same flaw in sibling code), review the diff of the changed sections for new weaknesses, and run the neighbouring checks. Record each finding as open, fixed and verified, or fix failed. Only the user can accept a risk.

## Choosing the outcome

- SECURE_WITHIN_TESTED_SCOPE: every mandatory area was tested and no finding is open. Never write "secure" without "within the tested scope".
- SECURE_WITH_WARNINGS: only low, medium and informational findings are open, each with its risk.
- VULNERABILITIES_FOUND: a high or critical finding is open, or a mandatory area failed.
- BLOCKED: scope, environment or access prevented testing a mandatory area.
- `tested_scope` lists exactly what was tested, and `unverified_areas` lists what was not and what an attacker could still do there. The second list is never empty, because no assessment covers everything.
