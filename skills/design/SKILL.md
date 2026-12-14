---
name: design
description: Run only the design team of organized-teams on this project, with its own leader and specialists and no other team. Turn the approved project plan into a complete, consistent, working, production-quality user interface in the project's existing technology: design system, scre. Use when the user owns this part alone, or types /organized-teams:design.
argument-hint: "[what the design team should do]"
---

# design team only

Follow the `organized-teams` skill with exactly one team, `design`: start with `mto init --teams design --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
