These rules cover the places where code that passes its happy-path tests still loses money or data.

## Idempotency

- Every operation a client, a queue or a provider may retry is idempotent. A POST that creates or charges accepts an `Idempotency-Key` header, a UUID the client generates.
- Store the key with the user, a hash of the request, the status and the response, under a unique constraint, in the same transaction as the effect. The same key with the same request returns the stored response. The same key with a different request returns 422. A duplicate arriving while the first is still running returns 409 with `Retry-After`. Keep keys at least as long as clients retry, typically 24 hours.
- Prefer natural idempotency where it exists: PUT with the full state, `INSERT ... ON CONFLICT DO NOTHING`, unique business keys (order number, provider payment id).
- Queue and webhook consumers deduplicate by message or event id in a processed-messages table written in the same transaction as the effect. Delivery is at least once, so design for duplicates and reordering.
- Pass your idempotency key on to providers that support one, such as payment and email APIs.

## Money and exact arithmetic

- Never use binary floating point (float, double, a JavaScript number) for money. Store integer minor units (`bigint` cents) with an ISO 4217 currency code, or `numeric` with a fixed scale. Minor units differ by currency: JPY has 0 decimals, KWD has 3.
- Every amount carries its currency. Adding different currencies is an error until one is converted at a recorded rate, with the rate, its source and its timestamp stored on the transaction.
- Each operation has one documented rounding rule (half-even for accounting, half-up where a regulation says so), applied once at a defined point, never mid-calculation. Splitting an amount uses the largest-remainder method, so the parts sum exactly to the total: 100 split three ways is 34, 33, 33.
- Compute tax, interest and percentages in a decimal type with enough scale, and round to minor units at the end. Test 0.005 boundaries, thirds, zero, negative amounts and very large amounts.
- Money moves as a double-entry ledger: immutable rows whose debits and credits sum to zero per transaction. A balance is derived from the ledger or updated in the same transaction, with a check constraint where it may not go negative. A correction is a reversing entry, never an UPDATE or a DELETE.
- Payments follow a state machine (created, authorized, captured, refunded or failed) with only the allowed transitions. The provider's webhooks are the truth for asynchronous outcomes, and a scheduled job reconciles against the provider's records.

## Race conditions and transactions

- List every read-modify-write: balances, stock, seats, coupons, counters, and every "check, then insert".
- Fix races in the database, not in application memory:
  - An atomic guarded update, then check the affected row count: `UPDATE stock SET qty = qty - 1 WHERE id = $1 AND qty >= 1`.
  - A unique constraint for every "only one" rule.
  - `SELECT ... FOR UPDATE` for invariants across rows, locking in a fixed order (by id).
  - Optimistic concurrency: a version column checked in the WHERE clause, answering 409 on conflict.
- Know the isolation level (Postgres defaults to Read Committed). Use Serializable or explicit locks for invariants across rows, and retry serialization failures (SQLSTATE 40001) and deadlocks (40P01) a bounded number of times with backoff.
- Keep transactions short, and never make a network call (HTTP, email, a payment provider) inside one. Use the outbox pattern instead.
- In-process locks do not work across instances. Use row locks, advisory locks or a lease with an expiry.
- Prove the fix under real concurrency: run the operation in parallel (N simultaneous requests against a real database) and assert the invariant. A single-threaded test proves nothing about a race.

## Distributed systems and microservices

- Start as a modular monolith with strict module boundaries. Split a service out only for a written, concrete reason: independent scaling, deployment cadence, ownership, or isolating a risky dependency. Each service owns its data, and services never share tables.
- Every network call has a timeout. Retry only idempotent operations, a bounded number of times, with exponential backoff and jitter. Put a circuit breaker in front of a failing dependency. Retries multiply across layers, so budget them.
- No distributed transactions across services. Write an event row in the same transaction as the change (transactional outbox), publish it asynchronously, and make consumers idempotent. A long business flow is a saga with explicit compensating actions.
- Events are versioned contracts. Consumers ignore unknown fields and handle out-of-order delivery with versions or sequence numbers.
- Keep synchronous call chains short; anything the response does not need runs asynchronously. A correlation id travels through every hop.
- Consumer-driven contract tests between services run in CI.

## Migrations and large data

- Migrations never break the running version: expand, migrate, contract. Add columns as nullable or with a default, backfill in batches, add constraints as `NOT VALID` and then `VALIDATE`, and build indexes `CONCURRENTLY`. Drop or rename only after no deployed code uses the old shape.
- Every migration is reversible or has a written roll-forward plan, and is tested against realistic data volumes.
- Read large sets by cursor, write in batches, and never load an unbounded table into memory.

## Jobs, time and caching

- Background jobs are idempotent and retry with backoff up to a maximum, then land in a dead-letter queue that alerts someone. Scheduled jobs take a lock or a lease, so two instances never run the same job.
- Store time in UTC (`timestamptz`) and convert at the edges. Deadlines and business days use the time zone the plan names. DST changes, month-end and leap days are test cases. Measure durations with a monotonic clock, never wall-clock time.
- Every cache has a defined source of truth, key, TTL and invalidation event. Use stampede protection (single-flight or early refresh), and never cache per-user data under a shared key.

## Failure and observability

- Structured logs carry the request and correlation id and never contain secrets or personal data. Metrics cover rate, errors and duration per endpoint and per dependency. Liveness and readiness checks are separate.
- Shut down gracefully: finish in-flight requests, stop taking jobs, release locks and leases.
- Every failure scenario in the plan has a test: dependency down, timeout, duplicate delivery, partial failure halfway through a flow.
