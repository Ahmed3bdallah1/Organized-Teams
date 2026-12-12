These rules are for the team that writes the plan.

Downstream teams execute your plan the way that skill prescribes. They take it task by task, read each task as a self-contained brief, prove each step with a test they watched fail and then pass, and record every deviation as a ruling. They do not re-plan. Whatever your plan leaves out, they have to guess, and a guess made in another team is a defect in yours. Write section 16 (Implementation Phases) and section 18 (Testing Requirements) so a mid-tier model could execute them without asking a question.

## What each implementation task carries

- An ID (`TASK-<PHASE>-<NN>`), the team that owns it, and the requirement IDs it satisfies.
- Consumes and produces: the interfaces, entities, endpoints or files it needs from earlier tasks and those it hands to later ones, with names and shapes. Two tasks that share an interface name it identically.
- Steps in test-first order: the failing test, then the change. Every step that runs something has an `Expected:` line with the observable result.
- A completion contract: the checks that must pass before the task counts as done, each with its command or observable outcome. "Works correctly" is not a contract.
- Exact values: limits, formats, error codes, state names, role names. "Appropriate validation" forces the executor to invent the rule.

## Pre-flight scan before handoff

For every task that consumes what an earlier task produces, check that both sides name the same thing with the same shape, and list each pair you checked in TRACEABILITY.md. A plan whose tasks share nothing says so in one line. A mismatch caught here costs one edit; caught during implementation it costs a revision cycle across two teams.

## Review focus

List the input classes and failure modes the planned tests do not exercise: concurrency, partial failure, retries, time zones, large data, permission edges. The reviewer of the finished implementation checks each one deliberately.

## Planned stops

Executors settle routine conflicts themselves and stop only for an irreversible or destructive operation, a security-sensitive action, a side effect outside their workspace (publishing, payments, messages to real people), or a plan so broken that every path is a guess. Mark every task that involves one of the first three, so the stop is planned rather than discovered.

## Running your own team the same way

- Rulings, not stalls. When members disagree or the input is ambiguous inside the team's scope, the leader decides and records it: `mto context add --key ruling --value "<decision> — <why> — <cost if wrong>"`. An unrecorded decision was made in secret. A ruling that changes a requirement also goes into section 19 as an assumption.
- The ledger is the record, not memory. Agents lose conversation history; tasks and recorded rulings survive. Read `mto context show` and `mto task list` before resuming or reassigning work.
- Completion contract before `mto complete-work`: every acceptance criterion has evidence checked in this session (the section exists, the IDs are unique, the matrix covers every requirement), never inferred from a draft that looks complete.
- A fresh reviewer: the internal review of a section is done by a member who did not write it. Same author, same blind spots.
