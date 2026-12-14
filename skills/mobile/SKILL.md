---
name: mobile
description: Run only the mobile team of organized-teams on this project, with its own leader and specialists and no other team. Turn the approved plan, design and API contract into a complete, secure, production-ready mobile app: technology choice, architecture, implementation, API integ. Use when the user owns this part alone, or types /organized-teams:mobile.
argument-hint: "[what the mobile team should do]"
---

# mobile team only

Follow the `organized-teams` skill with exactly one team, `mobile`: start with `mto init --teams mobile --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
