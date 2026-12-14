---
name: qa
description: Run only the qa team of organized-teams on this project, with its own leader and specialists and no other team. Independently verify that the whole system meets the approved plan, business rules and user journeys: run every Backend and Mobile test case and the app itself,. Use when the user owns this part alone, or types /organized-teams:qa.
argument-hint: "[what the qa team should do]"
---

# qa team only

Follow the `organized-teams` skill with exactly one team, `qa`: start with `mto init --teams qa --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
