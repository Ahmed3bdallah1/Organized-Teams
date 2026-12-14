---
name: technical-lead
description: Run only the technical-lead team of organized-teams on this project, with its own leader and specialists and no other team. Supervise every team: size and allocate their agents before implementation, review each deliverable version before the orchestrator approves it, keep the archit. Use when the user owns this part alone, or types /organized-teams:technical-lead.
argument-hint: "[what the technical-lead team should do]"
---

# technical-lead team only

Follow the `organized-teams` skill with exactly one team, `technical_lead`: start with `mto init --teams technical_lead --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
