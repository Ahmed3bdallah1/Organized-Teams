---
name: planning
description: Run only the planning team of organized-teams on this project, with its own leader and specialists and no other team. Turn the user's idea, requirements and input into a complete, structured, technically feasible, implementation-ready project plan with uniquely identified, test. Use when the user owns this part alone, or types /organized-teams:planning.
argument-hint: "[what the planning team should do]"
---

# planning team only

Follow the `organized-teams` skill with exactly one team, `planning`: start with `mto init --teams planning --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
