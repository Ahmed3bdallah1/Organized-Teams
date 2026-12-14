# Organized-Teams

A Claude Code plugin for hierarchical multi-team agent work: one Main Orchestrator, one leader per team, and specialist members. Teams run in dependency order, hand off versioned deliverables, and send problems back upstream only through the orchestrator. The rules are enforced in code (a message gateway, a state machine and a tool guard), not just stated in prompts.

## Requirements

- **Claude Code CLI, installed and signed in.** Every agent is a headless `claude -p` process, so this is required in Cursor and Antigravity too: they only host the skills. Run `claude` once in a terminal and sign in. If `claude` is not on PATH, set `runtime.claude_bin` in the config or the `MTO_CLAUDE_BIN` environment variable.
- **Python 3.10 or newer** (tested on 3.12). The engine uses only the standard library.
- **Git** is recommended: the graph respects `.gitignore` and records the branch and commit.
- Optional: `pip install graphifyy` adds the graph-view merge (see `docs/GRAPH.md`).

## Install

### Claude Code (recommended)

```
/plugin marketplace add Ahmed3bdallah1/Organized-Teams
/plugin install organized-teams@organized-teams-marketplace
```

That gives you the skills `/organized-teams:organized-teams`, `/organized-teams:mobile` and one per team, and puts the `mto` command on PATH while the plugin is enabled. To try it from a checkout for one session instead:

```
git clone https://github.com/Ahmed3bdallah1/Organized-Teams.git
claude --plugin-dir ./Organized-Teams
```

### Cursor and Antigravity

These tools host the skills; the agents still run through the Claude Code CLI above. Clone once, then copy the skills into your project (run this from your project folder):

```
git clone https://github.com/Ahmed3bdallah1/Organized-Teams.git
python <path-to>/Organized-Teams/engine/mto_main.py install --platform cursor
python <path-to>/Organized-Teams/engine/mto_main.py install --platform antigravity
```

| Tool | Project install (default) | `--scope user` (all projects) | Commands |
|---|---|---|---|
| Cursor | `.cursor/skills/` | `~/.cursor/skills/` | `/organized-teams`, `/organized-teams-mobile`, ... |
| Antigravity | `.agents/skills/` | `~/.agents/skills/` | `/organized-teams`, `/organized-teams-mobile`, ... |
| Claude Code, without the plugin | `.claude/skills/` | `~/.claude/skills/` | the same standalone names |

For Claude Code without the plugin system the same installer works: `python <path-to>/Organized-Teams/engine/mto_main.py install --platform claude`. `--dry-run` shows what would be written. The installer only writes folders named `organized-teams*`, never touches anyone else's skills, and replaces the plugin-only variable with the absolute path of your clone, so keep the clone where it is. In a copy, the namespaced form `/organized-teams:mobile` becomes `/organized-teams-mobile`.

What is and is not verified for these two tools:
- **Antigravity** paths come from its official skills page (workspace `.agents/skills/`, global `~/.agents/skills/` or `~/.gemini/config/skills/`). The page also lists `agy plugin install https://github.com/Ahmed3bdallah1/Organized-Teams`; I did not test that with this repository, so use the installer. A forum report says global skills are not always found on Windows, so prefer the project install there.
- **Cursor**: its docs page could not be read (it redirected to another host). The `.cursor/skills/` folder comes from search-result summaries of Cursor's docs, which also say Cursor reads `.claude/skills/`. If the skills do not appear, install with `--platform claude` instead.
- I could not run either tool here, so the copy step is tested but the tools' discovery of the copied skills is not.

### Any other agent tool, or just a terminal

```
git clone https://github.com/Ahmed3bdallah1/Organized-Teams.git
python Organized-Teams/engine/mto_main.py init --request "a marketplace for freelance designers" --workspace .
python Organized-Teams/engine/mto_main.py run
```

Add `Organized-Teams/bin` to PATH to type `mto` instead of the long form.

## Run it

| You type | What runs |
|---|---|
| `/organized-teams:organized-teams a marketplace for freelance designers` | A general idea, an addition or an update: **every team in the original sequence** (planning, then design with backend, mobile, QA with security, DevOps, technical lead). Your text is the objective |
| `/organized-teams:organized-teams` or `... all` | The same, with no objective yet (it asks once) |
| `/organized-teams:organized-teams [mobile,backend,qa] build the checkout` | **Only those teams**, in dependency order. The text after the list is the objective. Type a space between the command and the `[`. Team names like `testing`, `ui`, `ops`, `api` and `tech-lead` also work |
| `/organized-teams:mobile fix the login screen` | **One team alone**; the same for `:planning`, `:design`, `:backend`, `:qa`, `:security`, `:devops`, `:technical-lead` |

If the short `/organized-teams` form is not recognised in your Claude Code version, use the full name. The skill reads your input with `mto init --request "<what you typed>"`: a bracketed list, or only team names, picks teams; anything else is a general idea and runs the full sequence. For an existing project the sequence is the same: the Planning team stores the change as a new plan version and the project graph under `outputs/` is reused.

What happens next:

1. The skill tells you which teams will run and for what objective, then starts `mto run`, which wakes agents until no work is left. Every agent activation is a separate Claude Code run and costs usage; a full run is large.
2. The Main Orchestrator plans; each team leader runs its team; every deliverable is reviewed and approved by the orchestrator before the next team starts.
3. Watch it live with `mto dashboard --open` (a web page on your machine, see below), or follow it with `mto status`, `mto report` (progress and one next action first) and `mto log --limit 30`. When something needs you (a limit reached, a critical security finding) it shows under "Needs you" with the exact `mto resolve ESC-n --action ...` command.
4. At the end `mto report` is the consolidated result. State lives in `.mto/` (add it to `.gitignore`); the plans and graphs live in `outputs/` (add `graphify-out/` to `.gitignore` if you use graph-view).

In a partial run each team keeps its dependencies on the other chosen teams and drops the rest. It is told which teams are not in the run, so it works from the repository, the project graph and your objective, and records its assumptions. QA and Security are mandatory gates only when they are in the run.

## Watching it work

The agents run as background `claude -p` processes, so there is nothing to look at in your editor. Start the dashboard in a second terminal:

```
mto dashboard --open           # http://127.0.0.1:8787/ ; --port N to change it; Ctrl+C stops it
```

It is a read-only page that refreshes every two seconds and shows, for the newest workflow in `.mto/`:

- **Team flow:** every team as a box in its dependency order, with its stage (not started, in progress, submitted, reviewing, revision required, blocked, approved) as a label and colour.
- **Teams:** per team its tasks done, which agents are running right now, review rounds, revisions, the latest deliverable's summary and its graph size.
- **Activity:** what just happened, newest first: who submitted or approved what, tasks handed out and finished, issues reported, graph updates, and the messages that crossed between teams.
- **Tasks:** every task with its owner, reviewer, status and the files it covers.
- **Plans:** each approved plan version with its requirements and what changed since the last one.
- **File changes:** files changed on disk that are not in the graph yet (by team), and the recent graph updates with what was added, changed or deleted.
- **Issues**, plus a red banner with the exact `mto resolve` command whenever something needs you.

It never writes to the workflow database, listens only on `127.0.0.1` (other machines cannot reach it), answers only GET requests and checks the Host header. Text written by agents is shown as plain text, never as HTML. It shows the newest workflow only; for another project start it from that project's folder (or set `MTO_HOME`).

## How it works

The rest of this file is the design: why one process per agent, the routes and rules the code enforces, the files, the configuration and the tests.

## Why this runtime design

Checked against the installed Claude Code (2.1.335):

| Option | Verdict |
|---|---|
| Agent Teams (experimental) | One team per session, no nested teams, and in `-p` mode the lead does not spawn teammates. It cannot hold several isolated teams. |
| In-session subagents | Run inside the parent session, so they share its process and tools; nothing separates two teams. |
| **One headless `claude -p` process per agent, linked by a broker** | Chosen. Each agent gets its own session (resumable with `--resume`), its own identity token in its environment, and only the `mto` CLI as a communication channel. |

There was no earlier orchestration, agent or team setup under `~/.claude` to preserve or merge with.

## Architecture

```mermaid
flowchart TB
    U([Human operator<br/>/organized-teams]) -- init / run / resolve --> R
    subgraph Engine [mto engine: SQLite state, single source of truth]
        R[Runner<br/>wakes agents with unread mail] --- GW{{Message gateway<br/>identity + routing policy}}
        GW --- SM[Workflow state machine<br/>deliverables, issues, revisions, limits]
    end
    O[Main Orchestrator<br/>claude -p] <--> GW
    subgraph TA [Team A]
        LA[Leader A] <--> MA1[Member] & MA2[Member]
        MA1 <--> MA2
    end
    subgraph TB [Team B]
        LB[Leader B] <--> MB1[Member] & MB2[Member]
        MB1 <--> MB2
    end
    LA <--> GW
    LB <--> GW
```

Every arrow between agents passes through the gateway. Members talk freely inside their team. Leaders talk to the orchestrator. The orchestrator talks to leaders and the human. Every other route is refused.

### Allowed routes (enforced in `engine/mto/gateway.py`)

| Sender → recipient | Allowed message types |
|---|---|
| member ↔ member or leader, same team | NOTE, QUESTION, ANSWER, FINDING, REVIEW_REQUEST, REVIEW_RESULT, ISSUE_REPORT, BLOCKER, TASK_UPDATE, REVISION_REQUEST |
| leader → orchestrator | TEAM_STATUS, BLOCKER; HANDOFF, ISSUE_REPORT, REVISION_SUBMITTED only via `submit` / `report-issue` |
| orchestrator → leader | TEAM_STATUS, BLOCKER; TEAM_ASSIGNMENT, HANDOFF, REVISION_REQUEST, APPROVAL, REJECTION only via their commands |
| orchestrator → user | BLOCKER, FINAL_DELIVERY |
| anything else | refused and written to the audit log |

Protocol messages such as APPROVAL can only be emitted by the command that performs the matching state change, so a message can never claim something the state does not show.

## Execution flow

```mermaid
sequenceDiagram
    participant H as Human
    participant O as Orchestrator
    participant LA as Leader A
    participant A as Team A members
    participant LB as Leader B
    participant B as Team B members
    H->>O: mto init + mto run (objective, teams)
    O->>O: mto plan (per-team instructions)
    O->>LA: TEAM_ASSIGNMENT (engine activates A: no dependencies)
    LA->>A: tasks, proposals, reviews (internal)
    LA->>LA: complete-work → INTERNAL_REVIEW
    LA->>O: HANDOFF (DLV-A v1)
    O->>O: validate + approve (only the orchestrator can)
    O->>LB: TEAM_ASSIGNMENT + approved DLV-A v1 (engine activates B)
    LB->>LB: review-upstream A v1 (required before any task)
    LB->>B: tasks
    B->>LB: ISSUE_REPORT (evidence: defect in A's work)
    LB->>O: ISSUE_REPORT ISS-1
    O->>O: decide-issue accept (refused without evidence)
    O->>LA: REVISION_REQUEST (responsible agents, sections)
    LA->>A: wake only the responsible member(s)
    LA->>O: REVISION_SUBMITTED (DLV-A v2, v1 kept)
    O->>O: approve v2 → v1 superseded, B's work on v1 marked stale
    O->>LB: HANDOFF kind=revalidation (DLV-A v2)
    LB->>O: review-upstream A v2 --resolves ISS-1
    LB->>O: HANDOFF (DLV-B v1, built on A v2)
    O->>O: approve, finalize
    O->>H: FINAL_DELIVERY
```

Plain-text version of the revision loop:

```
Team B member --ISSUE_REPORT--> Team B leader --report-issue--> ORCHESTRATOR
ORCHESTRATOR --decide accept--> REVISION_REQUEST --> Team A leader --> responsible member only
Team A leader --submit v2--> ORCHESTRATOR --approve--> v1 superseded, downstream marked stale
ORCHESTRATOR --HANDOFF(revalidation)--> Team B leader --review-upstream --resolves--> issue resolved
(unresolved: --unresolved + evidence -> next revision cycle, or human escalation at the limit)
```

## How isolation is enforced

1. **Identity from tokens, not claims.** The runner issues a fresh random token per agent activation and passes it only through the child process environment. Only its SHA-256 hash is stored. The CLI derives sender, team and role from it. A forged or rotated token is rejected (tested).
2. **Gateway routing policy.** `deny_reason()` checks every message against the table above. Denials raise `GatewayDenied` and are logged as `gateway_denied`.
3. **Role checks on every command.** Only the orchestrator can approve, reject, decide issues or finalize. Only leaders can submit, report issues or create tasks. Only the human (no token) can init, run or resolve escalations.
4. **Native side channels are switched off** for spawned agents: `--disallowedTools Agent,Task,SendMessage,TeamCreate,TeamDelete,TaskCreate,TaskUpdate,TaskList,TaskGet,ListAgents,Workflow`.
5. **A PreToolUse hook** (`hooks/guard.py`, passed with `--settings`) blocks the same tools, any file or shell access to the `.mto` state, `MTO_*` variable tampering, `sqlite`, and human-only commands. For a team with `write_scope` it refuses Edit, Write and NotebookEdit outside those patterns; shell commands are not parsed for writes, so that part of the rule still rests on the prompt. It does nothing in normal sessions (no `MTO_AGENT` in the environment).

## Files

| Path | Purpose |
|---|---|
| `.claude-plugin/plugin.json`, `marketplace.json` | Plugin manifest; local marketplace so `/plugin install` works |
| `skills/organized-teams/SKILL.md`, `skills/<team>/SKILL.md` | `/organized-teams`: the human operator's console for a whole project, a chosen list of teams or one team; one small skill per team (`/organized-teams:mobile`) that runs that team alone |
| `engine/mto/store.py` | SQLite persistence (WAL, explicit transactions, audit events) |
| `engine/mto/model.py` | Protocol constants, states, config validation, dependency graph, cycle detection |
| `engine/mto/gateway.py` | Cross-team message gateway: tokens, routing policy, inboxes |
| `engine/mto/workflow.py` | Team lifecycle, deliverable versioning, issues, revisions, revalidation, limits, escalations |
| `engine/mto/runner.py` | Wakes agents as `claude -p` processes; timeouts, crash recovery, activation limits |
| `engine/mto/cli.py`, `engine/mto_main.py`, `bin/mto`, `bin/mto.cmd` | The `mto` command for all roles |
| `engine/mto/prompts/{orchestrator,leader,member}.md` | Role instructions appended to each agent's system prompt |
| `hooks/guard.py` | Tool guard for spawned agents |
| `teams/<name>/team.json`, `TEAM.md` | Team library: reusable team definitions, their full instructions, and the skills in `teams/<name>/skills/` that every agent of the team receives (`planning`, `design`, `backend`, `mobile`, `qa`, `security`, `devops`, `technical_lead` so far). `teams/_shared/skills/` holds skills several teams share. Two of them go to every agent of every team and to the orchestrator, added by the loader unless the entry already lists one of that name: `working-discipline` (grounded claims, task execution with recorded rulings, debugging by root cause, the simplest solution, a small context, plain comments, accessibility basics for anything with a screen) and `adhd-reporting`. They are not listed in any `team.json`. Every agent pays for them on every turn (about 1.1k tokens for `working-discipline`), so a test caps the file at 4,400 characters. A member's own `skills` may point into another team's folder (Mobile's architect uses `../backend/skills/postgres.md`). |
| `engine/mto/dashboard.py`, `dashboard.html` | The read-only live dashboard: a snapshot of teams, tasks, deliverables, messages, plans and file changes, and the localhost server and single page that show it |
| `engine/mto/secretscan.py` | Credential patterns shared by the submit check and the guard |
| `engine/mto/graph_core.py`, `graph_extract.py`, `graph_query.py` | The persistent project graph, with the real graph-view merged in when `graphifyy` is installed (see `docs/GRAPH.md`): layout, locking and atomic persistence, scanning and incremental updates, assembly, team views, validation and recovery, plans and records; per-file extraction; scoped queries and impact analysis |
| `engine/mto/plugins.py` | Finds the plugins a team needs and how its headless agents can load them |
| `templates/workflow.example.json` | 4-team example: architecture → backend ∥ frontend → QA |
| `templates/smoke-test.json` | 2-team Haiku workflow for a first live run |
| `tests/` | Scenario, runner, CLI and guard tests |

## Config reference

| Key | Meaning |
|---|---|
| `workflow.objective` | The overall goal given to the orchestrator |
| `teams[].use` | Load a team from the library (`teams/<name>/team.json`); other keys in the entry override it, e.g. `{"use": "planning", "model": "haiku"}`. `instructions` and `skills` in the entry are added to the library team's, and `leader` fields are merged one by one. |
| `instructions_file`, `skills` | On a team, leader, member or the orchestrator. Paths are relative to the config file (or `${MTO_PLUGIN}/...`); a skill can be a `.md` file or a folder with `SKILL.md`. `init` copies the text into the workflow, so later edits to the files don't change a running workflow. Team instructions and team skills go to the leader and every member; agent skills only to that agent. |
| `teams[].plugins` | Claude Code plugins the team's agents need, by name, e.g. `["ui-ux-pro-max", "antislop"]`. `init` resolves each one: already enabled for headless runs; found on disk (the plugin cache, or plugins the desktop app syncs from claude.ai, which headless runs otherwise skip) and passed with `--plugin-dir` to that team's agents only; or missing. Agents are told which is which. |
| `members[].level` | `senior`, `mid` or `junior` (default `mid`). A junior's task must name a senior member or the leader as `--reviewer`; any task with a reviewer goes to `in_review` when its owner marks it done, and only the reviewer or the leader can finish it or send it back. |
| `teams[].write_scope` | File patterns (relative to the workspace, `fnmatch`) the team's agents may edit; the guard refuses edits elsewhere. QA uses it to stay independent of the code it tests. Widening it in the project config is the explicit authorization. |
| `teams[].issue_categories`, `teams[].issue_fields` | Allowed `--category` values for the team's `report-issue`, and keys its `--details` JSON must fill. With `issue_fields`, evidence is required too. Severity `informational` never blocks the reporter. |
| `teams[].release_gate` | The deliverable must carry `outcome`. `true` means QA's names (PASS, PASS_WITH_WARNINGS, FAIL, BLOCKED); an object `{"clean": [...], "warnings": [...], "failing": [...]}` sets the team's own (Security uses SECURE_WITHIN_TESTED_SCOPE, SECURE_WITH_WARNINGS, VULNERABILITIES_FOUND and BLOCKED). A clean outcome is refused while an issue the team reported is open, a warnings outcome while a high or critical one is, and `finalize` is refused while the approved outcome is a failing one. Teams that depend on a release-gate team stay PENDING while its approved outcome is failing; the workflow turns BLOCKED, the orchestrator gets a `release_gate_failed` notice, and `mto report` says which team is held. The rules are also rendered into the team's prompt. |
| `teams[].required_fields` | Deliverable fields that must be non-empty, for example Security's `tested_scope` and `unverified_areas`. The submit is refused without them. |
| `teams[].escalate_critical` | A `critical` issue from this team opens an escalation (`critical_finding`) at once: the user gets a BLOCKER, the orchestrator keeps the ISSUE_REPORT and keeps working, and `finalize` is refused until the user runs `mto resolve ESC-n --action acknowledge`. The finding stays open; `retry` and `dismiss` are refused for it. |
| `teams[].network_scope` | Hosts, `*.` wildcards and CIDR ranges the team's shell commands may reach, plus loopback. The guard refuses a command that names any other host, a scanner (nmap, nikto, sqlmap, ffuf, hydra, nc and so on) that names no target, and ssh, scp and sftp. Package hosts such as github.com and pypi.org are allowed for non-scanner commands. `[]` means loopback only. A project override replaces the list, which is how the user authorizes a target. A tripwire for common tools, not a sandbox. |
| `teams[].oversight` | Marks the one team that supervises all the others (the Technical Lead). It has no `depends_on` and nothing depends on it, it needs a `release_gate`, and it starts with the workflow beside any other team. It reads any team's deliverable once submitted, can report issues against and review any team, and is exempt from the idle timeout. The orchestrator cannot approve another team's deliverable version until the oversight leader has recorded `mto technical-review` for that exact version, and approval is refused after a failing decision (the five decision names are the gate's outcomes). `mto allocate` sets which members of another team its leader may give work to; it is required for every team that has not started before a deliverable is cleared. The oversight team's own deliverable is based on every other team's approved version: it can be submitted only after all of them are approved and reviewed (`review-upstream`) and while no issue or escalation is open, and it goes stale and must be revalidated when any of them is revised. It is also refused while another team's approved outcome is failing. |
| `teams[].review_dimensions` | For an oversight team: the keys that every `technical-review --details` JSON must fill with a finding (Technical Lead: requirements, correctness, architecture, maintainability, security, performance, testing_evidence, dependencies, known_limitations). |
| `teams[].secret_scan` | `true` refuses a submission whose deliverable or handed-over files contain a credential, an issue whose summary, evidence or details do, and a technical review whose notes, reasons or details do, and the guard refuses Edit and Write text containing one. Messages name the kind and the place, never the value. Heuristics for common formats (`engine/mto/secretscan.py`), not a replacement for a real scanner; shell output and heredoc writes are not scanned. |
| `teams[].shell_deny` | Shell commands the guard refuses for the team's agents: names of built-in rule sets (`exploitation_limits`: `sqlmap` dump, shell, file and password options; `production_deploy`: mutating `kubectl`, `helm`, `terraform`, cloud CLI commands against prod, `gh workflow run` for prod, merge and release creation, pushes to main, master, production or release branches, force pushes, package and app publishing) or your own regular expressions. A tripwire for common tools, not a sandbox: keep production credentials away from agents. |
| `runtime.plugin_dirs` | `{"<plugin name>": "<folder>"}` to point at a plugin explicitly; wins over the search. |
| `teams[].depends_on` | Teams that must be approved first. Cycles are rejected at init. |
| `teams[].acceptance_criteria` | Become AC-1, AC-2, ...; each needs `met: true` plus evidence before approval |
| `teams[].leader`, `teams[].members` | `id`, `specialty`, optional `instructions`, optional `model` |
| `parallel_groups` | Lists of independent teams allowed to run at the same time. Default is one team at a time. |
| `runtime` | `claude_bin`, `workspace`, `permission_mode`, `allowed_tools`, `extra_args` |
| `limits` | `max_revision_cycles` 3, `max_review_rounds` 3, `max_discussion_messages` 10, `max_clarifications` 2, `max_task_delegations` 3, `max_members_per_team` 8, `max_parallel_agents` 3, `max_activations_per_agent` 40, `max_agent_failures` 2, `agent_timeout_minutes` 30, `team_timeout_minutes` 480 |
| `graph` | `{"enabled": true}` turns on the persistent project graph: `mto init` creates `outputs/` in `runtime.workspace` and builds the graphs, every agent gets `MTO_GRAPH`, a graph brief in each activation prompt and the graph-first rules, `complete-work` is refused while the team's files are stale, deliverables carry a verified `graph_update`, approved plans are stored as versions, reported issues become defect and finding nodes, and the guard protects graph files. Off by default for raw configs; the example template enables it. |
| `teams[].graph_paths`, `teams[].produces_plan` | Globs of the files a team owns (longest match wins; the library sets defaults, a project entry replaces them), and the team whose approved deliverable becomes the stored plan. |
| `required_gates` | Top-level list of team ids (for example `["qa", "security"]`) the project cannot release without. Each must exist and have a `release_gate`, every `production_release` team must depend on them, and `finalize` is refused unless each has an approved clean or warnings outcome. |
| `teams[].production_release` | Marks the team that releases to production (DevOps). The config is rejected unless it comes after every `required_gates` team. |

## CLI by role

| Role | Commands |
|---|---|
| Human (no token) | `dashboard [--port N] [--open]`, `init`, `run [--once] [--max-parallel N]`, `status`, `report`, `log`, `resolve ESC-n --action retry\|dismiss\|abort\|acknowledge` (`acknowledge` only for a critical finding), `deliverable` |
| Orchestrator | `inbox`, `plan`, `assign`, `validate`, `approve`, `reject`, `decide-issue`, `request-revision`, `finalize`, `deliverable`, `status`, `send` |
| Member | `deliverable` shows junior and mid-level members the core fields only (`condensed`, with an `omitted` list) unless they pass `--full`; seniors, leaders and the orchestrator always read everything, and a leader's assignment message always carries the full upstream content. |
| Everyone | `graph status\|query\|explain\|path\|callers\|impact\|communities` (read-only, defaults to your team's graph; `--project` for the whole), `graph update [--task T-n] [--path P]` (your team's files; `--all` for the orchestrator or human). Human only: `graph init\|rebuild\|recover\|graph-view\|ingest FILE\|install-git-hook`. |
| Leader | `inbox`, `review-upstream`, `task add\|list\|update\|reassign`, `context add\|show`, `propose`, `proposals`, `complete-work`, `submit`, `report-issue`, `technical-review` and `allocate` (oversight leader only), `add-evidence`, `start-revision`, `deliverable`, `send` |
| Member | `inbox`, `task list\|update`, `context add\|show`, `propose`, `proposals`, `deliverable` (own team and approved upstream), `send` (own team only) |

`mto inbox --recent N` re-reads already-read messages, so an agent restarted without its conversation can rebuild its position from stored state.

## Protocol

Every message carries `message_id, workflow_id, task_id, sender_team, sender_role, sender_agent, recipient_team, recipient_role, recipient_agent, message_type, referenced_deliverable_id, deliverable_version, priority, context, evidence, requested_action, timestamp, status`. Cross-team messages carry deliverables, decisions, constraints and evidence, never conversation history. Engine notices use the extra type `SYSTEM_NOTICE` (workflow start, ready to finalize, issue resolved).

**Deliverables** (`DLV-<team>`, versions 1, 2, ...) must contain: objective, completed_work, decisions, assumptions, dependencies, known_limitations, risks, verification_results, outstanding_issues, next_team_instructions, acceptance_criteria_results, internal_review (at least one member reviewer when the team has members), optional contributors. Versions after the first need `revision_reason` and `changed_sections`; requested revisions need `resolves_issues`. The engine records `based_on` (the upstream versions the team reviewed). A deliverable's `artifacts` (files relative to the project folder) are copied into `.mto/artifacts/DLV-<team>/v<N>/` with a SHA-256 on submit, so each version keeps the files it handed over; read them with `mto artifact --team <id> --path <file> [--version <n>]`. Old versions are never overwritten. Their status moves through `submitted → under_validation → approved | rejected → superseded | stale`.

**Three separate events:** `complete-work` (team completion, enters INTERNAL_REVIEW), `submit` (deliverable submission), `approve` (deliverable approval, orchestrator only).

**States.** Workflow: INITIALIZING, PLANNING, RUNNING, WAITING_FOR_TEAM, REVIEWING, BLOCKED, REVISION_PENDING, REVALIDATING, COMPLETED, FAILED (derived from team, issue and escalation state after every change). Team: PENDING, ACTIVE, INTERNAL_REVIEW, SUBMITTED, UNDER_VALIDATION, BLOCKED, REVISION_REQUESTED, REVISING, APPROVED, COMPLETED.

## Global execution rules

Nine rules apply to every team. This is where each lives, and whether code or a prompt holds it.

| Rule | Held by | Enforced in code? |
|---|---|---|
| 1. Hierarchy: leader owns the deliverable and reviews every member's work; seniors review juniors | Only the leader submits. A member's own `done` does not count: `complete-work` is refused until the leader or the task's reviewer approved every member task. A junior's task needs a senior or the leader as reviewer | Yes |
| 2. Communication: free inside a team, never across teams, orchestrator holds the history | Gateway routing policy, disabled native messaging tools, the `messages` and `events` tables | Yes |
| 3. Deliverable contents: ID, team, version, status, requirement IDs, summary, output, evidence, tests, assumptions, limitations, dependencies, known issues | ID, team, version and status are set by the engine. `requirement_ids`, `summary`, `completed_work`, `acceptance_criteria_results` (evidence), `verification_results`, `assumptions`, `known_limitations`, `dependencies` and `outstanding_issues` are required fields. Versions are immutable and artifacts are snapshotted per version | Yes |
| 4. Revisions: issue, validation, routing, only affected agents, new version, reporter verifies, state updated | The issue loop (`report-issue`, `decide-issue`, REVISION_REQUEST, `review-upstream --resolves`). In a revision `task add` refuses an agent the revision does not name unless `--because` gives a reason, which is logged | Yes |
| 5. Completion stages | `mto status` and `mto report` show the stage of each team: NOT_STARTED, IN_PROGRESS, IMPLEMENTATION_COMPLETED, SUBMITTED_FOR_REVIEW, REVIEWING, REVISION_REQUIRED, REJECTED, APPROVED, BLOCKED. Only the orchestrator approves | Yes |
| 6. Quality and evidence | Every criterion needs evidence, every test entry names its command or is `not_run` with a reason (and a matching limitation), a fix is verified by its reporter. The engine cannot tell whether a stated result is true; QA, Security and the Technical Lead check by running things | Partly |
| 7. Resources: explicit ownership, no duplicates, no conflicting edits, parallel only when dependencies permit | Task owner is required, duplicate open tasks are refused, file claims are exclusive, `parallel_groups` are checked against dependencies, the Technical Lead's allocation limits who gets work. Whether the agent count is sensible is a judgment | Mostly |
| 8. Failure and loop prevention | Revision, review-round and discussion limits, duplicate-issue fingerprints, cycle detection at `init`, escalation, state in SQLite, targeted invalidation instead of restarts | Yes |
| 9. Final approval | Only the orchestrator finalizes. The Technical Lead's review gates every approval and its final assessment is required. `required_gates` makes QA and Security mandatory and orders the production release team after them | Yes, given the project's `required_gates` |

## Approval and safeguards

Approval is refused unless: every field is present (including `summary`, `requirement_ids`, and test entries that name their command or say `not_run` with a reason), every acceptance criterion is met with evidence, the internal review passed, no critical outstanding issue remains, the deliverable is built on the currently approved upstream versions, no upstream team is mid-revision, and the team has no unresolved blocking issue of its own.

| Safeguard | Mechanism |
|---|---|
| Revision limit | `max_revision_cycles` per team; the next request escalates instead |
| Review limit | Every refused submission or rejection counts; at `max_review_rounds` the team is blocked and escalated |
| Duplicate issues | Fingerprint of targets, category and normalized summary; a rejected issue reopens only with new evidence |
| Circular dependencies | Rejected at `init`, with the cycle named |
| Infinite delegation | `max_task_delegations` per task; `max_activations_per_agent` per agent |
| Spawning limits | `max_members_per_team`, `max_parallel_agents`; agents start only when they have mail |
| Task ownership | Only the owner or leader updates a task; only the leader assigns |
| Endless discussion | `max_discussion_messages` per pair of agents and task (task send-backs count); the next message is refused and the agents take it to the leader with a BLOCKER |
| Conflicting edits | `task add --path` claims files; overlapping claims by different agents are refused across all teams, and the guard refuses an Edit or Write on a file another agent's open task claims. Duplicate open tasks in a team are refused |
| Timeouts | Agent runs are killed after `agent_timeout_minutes`; teams over `team_timeout_minutes` raise a BLOCKER |
| Failure recovery | State is in SQLite; a restarted runner resumes interrupted agents with `--resume` and a recovery prompt |
| Escalation | Stops automatic retries, keeps every version, issue history and piece of evidence, notifies orchestrator and human, and waits for `mto resolve`. Retry grants one more round. Nothing is ever auto-approved. |

Independent reasoning is enforced where it can be: `mto propose` / `mto proposals` hide teammates' proposals from a member until it files its own.

## Tests

```bash
cd tests && python -m unittest -v
```

| File | Covers |
|---|---|
| `test_scenarios.py` | The 9 required scenarios (17 tests), against the real engine and gateway |
| `test_runner.py` | Runner with scripted agents in real subprocesses using the CLI and env tokens: full run, hung-agent kill and resume, runner crash recovery, failure escalation; launcher command; CLI identity |
| `test_guard.py` | Hook rules and exit codes |
| `test_team_library.py` | Library teams, instruction and skill inlining, prompt rendering, per-version artifact snapshots |
| `test_review.py` | Senior review of junior tasks: required reviewer, in_review until approved, send-back |
| `test_plugins.py` | Plugin resolution (including a manifest name that differs from the settings key), `--plugin-dir` for the requiring team only, availability stated in prompts |
| `test_security_gate.py` | Security's own outcome names, required `tested_scope` and `unverified_areas`, held DevOps, critical findings escalated and acknowledged, the authorized network scope including bypass attempts, exploitation limits, launcher env and prompt rules |
| `test_dashboard.py` | The dashboard's snapshot (teams, tasks, deliverables, feed, issues, plans, graph changes), that it never writes to the workflow database, answers only GET on 127.0.0.1 with a host check, exposes no tokens, and the `mto dashboard` command |
| `test_graph_view.py` | The real graph-view CLI merged into the project graph: detection, matching without duplicates, replacing on re-merge, secrets, failure and missing-install handling (skipped where it is not installed) |
| `test_graph.py`, `test_graph_engine.py` | The graph service (layout, first build, reuse without parsing, incremental updates, deletes and renames, concurrency, interrupted updates, corruption recovery, stale detection, plans and versions, defects and findings, queries, ingest) and its use in the workflow (hand-off enforcement, plan storage, scoped updates and impact notices, briefs, guard rules, CLI end to end, git hooks) |
| `test_universal_skills.py` | Every library team, the orchestrator and every rendered agent prompt carry `working-discipline` once, project teams get it too, team files hold no stale copies, the skill covers its seven disciplines within its size cap |
| `test_governance.py` | The global rules: deliverable summary, requirement IDs and test entries, leader review of every member task, discussion limit, file claims (engine and guard), affected-agents-only revisions, completion stages, mandatory gates |
| `test_oversight.py` | The oversight team: config rules, starting beside every team, reading unapproved work, the clearance gate on approval (missing, failing, per-version), required review notes, dimensions and reasons, allocation and its enforcement on task owners, the final assessment (order, open issues, failing outcome, staleness), and issues against any team through the normal loop |
| `test_devops_gate.py` | A failed QA outcome holds the delivery team and blocks the workflow; secrets in deliverables, files and writes; production commands refused and staging allowed; rules reach only that team |
| `test_qa_gate.py` | Defect fields, categories and evidence; informational never blocks; release outcome rules and finalize; write scope in the guard and launcher; rules rendered into prompts |
| `test_report.py` | The orchestrator always gets adhd-reporting; `mto report` opens with progress and one next action, escalations first |

`fake_agent.py` stands in for `claude -p`: it acts only through `mto` with its environment token, so runner tests exercise the real process, identity and routing path without model calls.

## Known runtime limitations

- **Same OS user.** All agents run as the same OS user. The gateway, role checks, disabled tools and guard hook enforce the rules for agents working through their tools. They are not a sandbox against an agent that deliberately obfuscates shell commands (the guard matches patterns). For hard isolation, run teams under separate OS users or containers.
- **Shared workspace.** Teams edit the same project folder, so one team can see another team's files. Code is not a message channel, but the rule against hiding notes for another team in files is enforced by prompts only.
- **Members read approved upstream deliverables** directly (`mto deliverable`). These are read-only documents the orchestrator already released to their team, not messages.
- **Agents act only when woken.** Each activation is one headless turn. Long tasks are bounded by `agent_timeout_minutes`, and every activation costs usage.
- **`--session-id` then `--resume`** in `-p` mode is not explicitly documented. The runner sets the session id itself and also stores the id returned in the JSON result. If a resume fails with "No conversation found", it starts a fresh session and the agent recovers from stored state.
- **Live LLM run not yet executed here.** The bundled CLI was not signed in for headless use, so the end-to-end check with real models is pending. The real binary was verified to accept every flag the runner builds. To run it yourself after signing in: copy `templates/smoke-test.json` into an empty folder, then run `mto init --config smoke-test.json` and `mto run`.
