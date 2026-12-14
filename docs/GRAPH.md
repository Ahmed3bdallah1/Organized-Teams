# Persistent project graph

Every agent understands the project by querying a graph that survives sessions, instead of re-reading the repository. The repository stays the source of truth; the graph is the navigation layer. Turn it on with `"graph": {"enabled": true}` in the workflow config (the example template does). `mto init` then creates `outputs/` in the project folder and builds the first graphs.

## graph-view

Two extractors feed the graph. The local one is fast and runs on every `mto graph update`: Python through `ast`, other languages, SQL and CI files through line patterns (weaker), plus the project-specific facts only it knows (API endpoints and their consumers, tables, pipelines, requirement IDs). **graph-view**, this project's name for the second extractor, is merged in on top; it is provided by the `graphifyy` package on pip (tree-sitter parsers for about 25 languages). It is detected through `import graphify` and run as `python -m graphify update <project>`, which takes about 11 s for 77 files, so it runs at `init`, at `mto graph rebuild` and on demand with `mto graph graph-view` (human), not on every task. Set `"graph": {"enabled": true, "graph_view": "auto"}` to run it at init and rebuild (the example template does); the default is `"off"`.

The merge matches each graph-view node to a node we already have by file and symbol name, so a symbol is never listed twice. It adds what line patterns miss (for example class methods and nested functions in TypeScript or Python) and graph-view's edges with their own `EXTRACTED`/`INFERRED` labels; its nodes keep `engine: graph-view`. Docstring "rationale" nodes and bare imported-module placeholders are left out because they only cost context. Each merge replaces the previous one. A missing install, a failing run or an unreadable result is reported (`UNAVAILABLE` or `FAILED` with the error) and leaves the graph untouched. graph-view writes `graphify-out/` into the project folder; add it to `.gitignore`. It skips `.env` and `node_modules` on its own. `mto graph ingest <graph.json>` merges a graph built with the `/graphify` skill the same way. `project_manifest.json` records its version and when it was last merged.

## Layout

```
outputs/
  plans/<plan-name>/   plan.md, requirements.json, decisions.md, plan_metadata.json, versions/v1/...
  project_graph/       graph.json, GRAPH_REPORT.md, graph.html, graph_metadata.json, update_history.json, previous/
  <team>_graph/        graph.json, GRAPH_REPORT.md, graph_metadata.json, previous/   (testing_graph is the QA team)
  manifest/            project_manifest.json, graph_registry.json, dependency_registry.json,
                       file_registry.json, records.json, update_queue.json, update.lock
  reports/             architecture, implementation, testing, security, releases
```

There is one writable graph, the project graph. Team graphs are views of it: the nodes a team owns (by the `graph_paths` globs in its `team.json`, longest match wins), the node kinds its role cares about, and stubs for nodes across its boundary, so Backend sees who consumes its endpoints and Mobile sees which endpoints it consumes. Views are regenerated from the project graph, so team graphs cannot overwrite or contradict each other. The project graph is a pure function of `file_registry.json` (what each file defines and refers to) and `records.json` (plans, defects, findings, test runs), so an update re-parses only changed files and cannot leave stale nodes behind.

## Relationships and confidence

`contains`, `imports`, `calls`, `inherits`, `depends_on` (packages), `exposes`/`consumes` (API endpoints), `defines`/`reads_from`/`writes_to` (tables), `deploys_to`, `tested_by`, `implements_requirement`, `violates_requirement`, `affects`, `has_acceptance_criterion`. Each edge says how it is known: `EXTRACTED` (source evidence), `INFERRED` (resolved by name or by path matching, with a score), `DECLARED` (stated in the plan or by a team). A call to a name that exists in one imported file is `EXTRACTED` for plain names and `INFERRED` for method calls. Never treat `INFERRED` as verified.

## Session start

Each activation's prompt starts with a graph brief (state, versions, stale files). The agent runs:

```
mto graph status                          # CURRENT, STALE (names the files), INVALID or UPDATE_PENDING
mto graph query "authentication flow"     # a small subgraph; add --project, --limit N, --budget TOKENS
mto graph explain REQ-AUTH-001            # one node and its relationships
mto graph path lib/api_client.dart backend/app/auth.py::login
mto graph callers "POST /api/login"       # who calls, imports or consumes it
mto graph impact backend/app/auth.py      # direct and indirect reach, teams, tests, requirements, endpoints
mto graph communities
```

A reference that matches several nodes returns `AMBIGUOUS` with candidates instead of guessing. The graph never replaces reading code: read the source before changing it, and whenever the graph is stale, uncertain or silent.

## Updating

```
mto graph update --task T-3               # re-index the changed files your team owns
mto graph update --path "backend/app/*"   # limit to some files
mto graph update --all                    # orchestrator or human: everyone's files
```

The report lists modified, added, deleted and renamed files, affected nodes, relationships added and removed, new graph versions, files still pending, unresolved imports and one status: `UP_TO_DATE`, `INCREMENTAL_UPDATE_COMPLETED`, `PARTIALLY_UPDATED` (a file would not parse), `UPDATE_PENDING` (another update held the lock), `UPDATE_FAILED` or `FULL_REBUILD_REQUIRED`. Changed files are found by size, mtime and content hash; git (when present) only lists the files so `.gitignore` is respected. An update that changes an API or another node other teams depend on sends the orchestrator a `graph_impact` notice naming those teams; it assigns the work.

Enforcement: `complete-work` is refused while files the team owns are stale. A team deliverable carries `graph_update: {"status": ..., "reason": ...}`; claiming `UP_TO_DATE` or `INCREMENTAL_UPDATE_COMPLETED` is checked against the real state, every other status needs a reason.

## Plans, defects and findings

When the team marked `produces_plan` is approved, its deliverable is stored as plan version N (a new version only if requirements changed). Requirements without an ID get a stable `REQ-nnn`; the version's metadata names added, removed and modified requirements and the teams they touch, and older versions stay in `versions/`. Source files that mention a requirement ID (`REQ-AUTH-001`) are linked to it: code `implements_requirement`, tests `tested_by`. A reported issue becomes a `defect` (testing graph) or `security_finding` (security graph) node linked to its requirement and component. Only the summary, severity and links are stored, never reproduction steps or evidence.

## Hooks

Agents are guarded by the existing PreToolUse hook when `MTO_GRAPH` is set: edits under `outputs/plans`, `manifest` and `*_graph` are refused, whole `graph.json` and registry files cannot be read into context, and the first broad search of an activation (`grep -r … .`, `find .` without `-maxdepth`, `ls -R`, `git ls-files`, `Glob **/*`) is refused once with a pointer to `mto graph query`; repeating it, or any graph command, clears the way. `mto graph graph-view` (human) merges graph-view's graph. `mto graph install-git-hook` (human) writes `post-commit`, `post-merge` and `post-checkout` hooks that run `mto graph update --all`.

## Safety, concurrency, recovery

Secret files (`.env*`, keys, keystores, `credentials.json`) appear only as a named reference and are never opened. Build output, `node_modules`, caches and binaries are skipped. One lock file serialises writers (stale after 120 s), every write goes through a temp file and rename, and the registry and records are flushed to disk. Previous graph versions are kept in `previous/`. A corrupted graph is rebuilt from the registry without parsing (`mto graph recover`); if the registry is lost the status is `FULL_REBUILD_REQUIRED` and a human runs `mto graph rebuild`.

## Troubleshooting

- `INVALID`: read `problems` in `mto graph status`, then `mto graph recover`.
- `UPDATE_PENDING`: another update is running; retry. A lock older than two minutes is taken over.
- `unresolved_references`: an import points at a local module that no longer exists (usually a rename); fix the import.
- Wrong team ownership: set `graph_paths` on the team entry in the project config (it replaces the library default).
