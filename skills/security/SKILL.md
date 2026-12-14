---
name: security
description: Run only the security team of organized-teams on this project, with its own leader and specialists and no other team. Independently assess the security of the whole system within the authorized scope: threat model it, test it against the OWASP standards, report confirmed vulner. Use when the user owns this part alone, or types /organized-teams:security.
argument-hint: "[what the security team should do]"
---

# security team only

Follow the `organized-teams` skill with exactly one team, `security`: start with `mto init --teams security --objective "<the user's request>"`, then `mto run`, and monitor, resolve escalations and report as that skill describes.

Nothing else changes. The Main Orchestrator still approves the team's work, and because no other team is in this run the team works from the repository and the project graph. To involve more teams, start a run with `/organized-teams [mobile,backend,qa]` or `/organized-teams all`.
