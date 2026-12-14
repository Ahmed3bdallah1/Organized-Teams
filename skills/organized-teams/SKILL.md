---
name: organized-teams
description: Start a project with agent teams under one main orchestrator: the whole set for a new product or SaaS (planning, design, backend, mobile, QA, security, DevOps, technical lead), a chosen list such as [mobile,backend,qa], or one team alone for a developer who owns one part. Teams work in dependency order with enforced isolation, versioned handoffs, revision loops and a persistent project graph.
argument-hint: "[all | team list such as [mobile,backend,qa] | one team | path to a workflow.json]"
---

# Multi-team orchestration

You are the human operator's console. The Main Orchestrator, team leaders and members run as separate headless Claude Code processes started by `mto run`. You do not act as the orchestrator: without an agent token the CLI only lets you set up, run, inspect and resolve escalations.

The CLI is `mto` (on PATH while this plugin is enabled). If it is not found, use `python "${CLAUDE_PLUGIN_ROOT}/engine/mto_main.py"` instead. State lives in `./.mto/` of the project (override with `MTO_HOME`).

## 1. Choose the teams

Pass what the user typed after the command, unchanged, to `mto init --request`. The CLI decides, so the same input always does the same thing:

| The user typed | What runs |
|---|---|
| A general idea, an addition or an update: `a marketplace for freelance designers`, `add loyalty points` | Every team in the original sequence (planning, then design with backend, mobile, QA with security, DevOps, technical lead). The text is the objective |
| Nothing, or `all` (optionally followed by text) | The same |
| `[mobile,backend,qa]`, optionally followed by text | Only those teams, in dependency order. The text is the objective |
| Team names only: `mobile backend` | Only those teams |

```bash
mto init --request "<exactly what the user typed>" --workspace .
```

The output names `mode` (`all`, `list`, `free-text`), `teams` and `objective`. Tell the user in one line which teams will run and for what before you start `mto run`. If they chose teams but gave no objective, ask for it once; never invent one. For an existing project the sequence is the same: the Planning team stores the change as a new plan version, and the project graph under `outputs/` is reused, not rebuilt.

Single-team skills (`/organized-teams:mobile`, or `/organized-teams-mobile` in Cursor and Antigravity) run `mto init --teams mobile --objective "<text>"`. A path to a workflow json: `mto init --config <path>`. `mto teams` lists the library and each team's dependencies.

In a partial run each team keeps its dependencies on the other chosen teams (mobile still waits for backend if both are chosen) and drops the rest. The teams are told which teams are not in the run, so they work from the repository, the project graph and the objective instead of upstream deliverables. The Main Orchestrator still approves every deliverable. QA and Security are mandatory gates only when they are in the run. Run from the project folder, or pass `--workspace <folder>`.

### Custom teams (advanced)

If the user gave a config path, read it. Otherwise collect, for each team:
- `id`, `name`, `responsibilities`
- `depends_on`: which teams must be approved first
- `acceptance_criteria`: checkable statements; each becomes AC-1, AC-2, ... and needs evidence in the deliverable
- `leader` (`id`, `specialty`) and `members` (`id`, `specialty`, optional `instructions`)
- optional `model` per team or agent

Teams in the plugin's library (`${CLAUDE_PLUGIN_ROOT}/teams/<name>/team.json`) are added with `{"use": "<name>"}`, plus any overrides such as `depends_on` or `model`. Extra knowledge goes in `skills` (a list of `.md` files or skill folders) on a team, so all its agents get it, or on one agent. Long team instructions go in `instructions_file`. A team that needs installed plugins lists them in `plugins`; `mto init` prints how each one was resolved; tell the user about any marked `missing` before running.

Ask which independent teams may run at the same time (`parallel_groups`); teams run one at a time unless listed together. Start from `${CLAUDE_PLUGIN_ROOT}/templates/workflow.example.json` and write `team-workflow.json` in the project root. Show the user the team graph (order, dependencies, parallel groups) and get their confirmation before continuing.

## 2. Check the runtime

- `claude` must be runnable from the project folder. If `command -v claude` (or `where claude`) finds nothing, ask the user for the path to the Claude Code CLI and put it in `runtime.claude_bin`, or set `MTO_CLAUDE_BIN`.
- `runtime.permission_mode` and `runtime.allowed_tools` decide what agents may do without asking. Headless agents cannot ask, so anything outside them is denied. Review them with the user.
- Add `.mto/` to `.gitignore`.
- Keep `"graph": {"enabled": true}` in the config (the example has it). `mto init` then builds `outputs/` with the project and team graphs, and agents work graph first (see `docs/GRAPH.md`). Add `outputs/` to the project's version control only if the user wants the graphs shared. Optional: `mto graph install-git-hook`.

## 3. Start

```bash
mto init --request "<what the user typed>" --workspace .   # or: mto init --config team-workflow.json
mto run
```

Start `mto dashboard --open` in the background first and tell the user its address (http://127.0.0.1:8787/): a read-only live view of every team, task, plan and file change. Then start `mto run` in the background; it keeps waking agents until no messages are pending. Every agent activation is a separate Claude Code run and costs usage; say so once before starting a large workflow.

## 4. Monitor

- The dashboard shows the same live in a browser.
- `mto status`: workflow state, each team's state, issues, escalations, agent activity and cost.
- `mto log --limit 30`: audit trail, including every refused or denied action.
- `mto deliverable --team <id> [--version n | --history]`: a team's deliverable and its versions.

When `mto run` exits, read its last lines. `COMPLETED` means done. `idle in state ...` means nothing is pending: check `mto status` for open escalations or a stalled team.

## 5. Escalations need the human

An escalation means a limit was reached (review rounds, revision cycles, agent failures) or a team timed out. Never decide it yourself:
1. Show the user the escalation from `mto status` and the disagreement details from `mto log`.
2. Ask which action they choose: `retry` (one more round), `dismiss` (issue escalations only: the issue is ruled out), or `abort` (the workflow fails). A `critical_finding` escalation (a security finding) takes only `acknowledge`, which records that the user has seen it while the fix goes through the normal issue flow, or `abort`.
3. Run `mto resolve ESC-n --action <their choice> --notes "<their reasoning>"`, then `mto run` again.

## 6. Deliver

When the workflow is `COMPLETED`, run `mto report` and give the user the consolidated result: what each team delivered, which versions were approved, which issues were raised and how they were resolved. Every update to the user follows `${CLAUDE_PLUGIN_ROOT}/teams/_shared/skills/adhd-reporting.md`: the next action first, where things stand, concrete numbers, no recap.
