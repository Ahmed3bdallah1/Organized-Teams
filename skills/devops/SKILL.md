---
name: devops
description: Run only the devops team of organized-teams on this project, with its own leader and specialists and no other team. Build and test the automated delivery pipelines, environments, release and rollback procedures and monitoring for the approved system. Use when the user owns this part alone, or types /organized-teams:devops.
argument-hint: "[what the devops team should do]"
---

# devops team only

Follow the `organized-teams` skill with exactly one team, `devops`: start with `mto init --teams devops --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
