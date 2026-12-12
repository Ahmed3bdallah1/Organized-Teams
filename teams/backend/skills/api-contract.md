## Contract first

- The contract exists before the code: `docs/backend/openapi.yaml` (OpenAPI 3.1) with request and response schemas and an example for every endpoint and error. When the Postman CLI is available, keep a Postman collection in the repository in step with it, with `pm.test` assertions.
- Mobile, Design and QA build against this contract, so it is part of the handoff, and the running API must match it.
- Argue for the right design instead of copying the first idea. "No" is a valid answer to a proposal.
- A consumer never waits for the implementation: the contract plus examples is enough to run a mock (`--use-mock`).

## REST rules

- Nouns for resources, plural collections, nesting at most two levels: `POST /orders`, never `POST /createOrder`.
- GET is safe and never changes state; PUT replaces and is idempotent; PATCH updates part; DELETE is idempotent; POST creates and needs an idempotency key when a client may retry it.
- Status codes mean one thing each: 201 with `Location` on create, 204 for no body; 400, 401, 403, 404, 409 and 422 are distinct; 5xx only for server failures.
- One error shape everywhere: a stable machine-readable `code`, a human `message`, every validation failure returned together, and the request id.
- Version strategy decided before the first breaking change. Breaking means a removed or renamed field, a changed type or a changed auth rule; additions need no new version. Deprecate with a header and a migration window.
- Cursor pagination for feeds and data that changes while being read, with the metadata to fetch the next page and a server-enforced maximum page size.
- Query parameters for filtering and sorting, named for what they do, not for internal columns.
- Scoped bearer tokens when a request acts for a user, API keys server to server, HTTPS always, rate limits announced in response headers.
- Flat JSON bodies; large resources let the client ask for only the fields it needs.
- Every response carries a request id that matches the server logs.

## Testing against the contract

- A one-off check: `postman request`. Its exit code counts failed `pm.test` assertions, not just HTTP status.
- The regression suite: assertions saved in the collection, run with `postman collection run <collection> -e <environment> -r junit`, keeping the report as evidence. Use `-d <data file>` for data-driven runs and `--use-mock` when a dependency is not running.
- Cover more than the happy path: 401 and 403 (another user's object), validation errors, 429, a retry with the same idempotency key, pagination edges, and every documented error code.
- Report the real result: pass and fail counts and the exit code, never "tests ran".
- Check `postman --version` first. Without the Postman CLI, write the same assertions with the stack's own HTTP test tooling, and list the gap under known_limitations.
- Never run `postman workspace push` or publish anything to a cloud workspace: that is a side effect outside the project and needs the orchestrator's authorization.

## Performance

- Thresholds come from the plan's performance requirements, for example `--pass-if "less_than(p95, 300)"`.
- `postman performance run <collection> --runner local` with the load profile that matches the question: `fixed` (holds at N users), `ramp-up` (where it degrades), `spike` (survives a surge) or `peak` (survives staying there).
- Load-test only a local or test environment the team started. Production or a shared environment needs authorization. Start with few virtual users and a short duration; a failing gate does not stop the load early.
- Report p95, p99, error rate and requests per second, whether the gate passed, and which runner produced the numbers. Without the Postman CLI, use the stack's load tool (k6, autocannon, Locust) with the same thresholds.
