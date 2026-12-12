Section 5 of the team instructions says what to apply; this says how.

## Authentication

- Use the framework's or a vetted library's authentication. Never hand-roll password hashing, token signing or session handling.
- Hash passwords with Argon2id (or bcrypt at cost 12 or more); never store them with reversible encryption. Rate-limit login, reset and one-time-code endpoints, and answer "unknown user" and "wrong password" identically.
- Access tokens live 5 to 15 minutes. Refresh tokens rotate on use, are stored hashed and can be revoked; reuse of an old refresh token revokes the whole family.
- Verify JWTs against a fixed algorithm (never `none`, never chosen by the token header) and check `exp`, `nbf`, `iss` and `aud`. Tokens never appear in URLs or logs.
- Browser sessions use `HttpOnly; Secure; SameSite=Lax` cookies, CSRF protection on state-changing requests, and a new session id after login.
- One-time codes are single use, expire quickly, are compared in constant time, and allow few attempts.

## Authorization

- Deny by default, and check on the server for every request at the object level: may this user act on this record? Broken object-level authorization is the most common API vulnerability.
- Never trust ids, roles, prices or totals sent by the client. Recompute on the server.
- Bind request bodies to explicit allow-listed input types, never straight to the ORM, which invites mass assignment.
- A hidden or unlisted URL is not protection. Admin functions check the role on the server.
- In multi-tenant data, the tenant comes from the authenticated principal, never from the request. Enforce it with row-level security or one mandatory scoped data-access layer, and test cross-tenant access.

## Input, output and files

- Validate at the boundary against a schema: type, length, range, format and allow-lists, and reject unknown fields.
- Use parameterized queries only, ORM raw queries included. Never build SQL, shell commands or templates from strings. Escape output for its context.
- Fetch a user-supplied URL only from an allow-list of hosts. Block private, loopback, link-local and cloud-metadata addresses after DNS resolution, and on every redirect.
- For uploads, check the size and the real content type (magic bytes), generate the stored name on the server, keep files private outside the web root, and serve them through short-lived signed URLs. Never use the uploaded file name in a path.
- Never deserialize untrusted data into objects with behavior (pickle, Java native serialization, full YAML loading).
- Errors have one safe shape. Never return stack traces, SQL, internal host names, or whether an account exists. The details go to the server log under the request id that the client receives.

## Secrets and personal data

- Secrets come from the environment or a secret manager, never from code, images, logs, fixtures or error messages. `.env.example` lists names only. A leaked secret is rotated, not just deleted.
- Least privilege: the application's database role cannot change the schema, migrations run as a separate role, and every service has its own credentials.
- Collect the minimum personal data. Encrypt sensitive fields at rest where the plan requires it, mask emails, phone numbers and tokens in logs, and implement the plan's retention and deletion rules.
- Never store card numbers or CVV. Use the payment provider's tokenization, which keeps most of PCI DSS out of scope.
- Keep an append-only audit log for logins, role changes, money movements and data exports: who, what, when, and from where.

## TLS and certificate pinning

- Allow TLS 1.2 and later only (prefer 1.3) and set HSTS with a long max-age. Plain HTTP only redirects. Service-to-service calls use TLS too, or mutual TLS where the plan requires it.
- Certificate pinning happens in the mobile client, but it puts obligations on the backend. Write them into `ARCHITECTURE.md` for the Mobile and DevOps teams:
  1. Pin the public key (SPKI SHA-256 hash), not the leaf certificate, so a renewal with the same key breaks nothing.
  2. Ship at least one backup pin for a key held offline, or pin the issuing CA's key as well, so one rotation can never lock out installed apps.
  3. Rotate in order: a release adds the new key as a backup pin, and the server switches only after most users have that release.
  4. Keep a way out: a remotely updatable pin set or a forced-update path.
- Pinning defends against a rogue CA or an intercepting proxy, not against a compromised device. It is never authentication.

## Webhooks and abuse

- Incoming webhooks: verify the HMAC signature over the raw body in constant time, reject timestamps outside a few minutes to stop replays, and deduplicate by event id.
- Outgoing webhooks: sign the payload, and retry with backoff.
- Rate-limit per user, per IP and per expensive operation (login, codes, search, export), answering 429 with `Retry-After`.
- Enforce body size limits, a maximum page size, and a timeout on every outbound call.

## Evidence

- Every authorization rule has a test showing that another user, and another tenant, is refused.
- The test report includes a dependency audit (`npm audit`, `pip-audit`, `osv-scanner` or the stack's equivalent) and a secret scan (gitleaks or similar), with the results.
