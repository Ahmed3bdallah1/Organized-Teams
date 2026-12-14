---
name: backend
description: Run only the backend team of organized-teams on this project, with its own leader and specialists and no other team. Implement a complete, secure, scalable, maintainable, production-ready backend from the approved plan: architecture, database, APIs, business logic, integration. Use when the user owns this part alone, or types /organized-teams:backend.
argument-hint: "[what the backend team should do]"
---

# backend team only

Follow the `organized-teams` skill with exactly one team, `backend`: start with `mto init --teams backend --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
