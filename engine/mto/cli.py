"""mto: command line for the orchestrator, team leaders, members and the human operator.

Agents are identified by MTO_TOKEN, which only the runner sets. Without a token the caller
is the human operator ("user"), who can start, run and supervise a workflow but cannot send
protocol messages or approve anything.
"""
import argparse
import json
import os
import sys
from pathlib import Path

from .dashboard import serve
from .install import FOLDERS, install_skills
from .model import (
    USER, MtoError, config_for_teams, inline_config, library_teams, load_config, parse_request, parse_team_list,
)
from .store import Store

HUMAN_ONLY = {"init", "run", "resolve", "log", "dashboard"}
GRAPH_HUMAN_ONLY = {"init", "rebuild", "recover", "ingest", "graph-view", "install-git-hook"}
HOOK = """#!/bin/sh
# Keeps the project graph current after {event}; written by `mto graph install-git-hook`.
MTO_HOME="{home}" "{python}" "{main}" graph update --all >/dev/null 2>&1 || true
"""


def install_git_hook(root, home):
    """Write post-commit, post-merge and post-checkout hooks that refresh the graph; returns the files written."""
    hooks = Path(root) / ".git" / "hooks"
    if not hooks.parent.is_dir():
        raise MtoError(f"{root} is not a git repository")
    hooks.mkdir(exist_ok=True)
    written = []
    for event in ("post-commit", "post-merge", "post-checkout"):
        path = hooks / event
        if path.exists() and "mto graph install-git-hook" not in path.read_text(encoding="utf-8", errors="replace"):
            continue
        path.write_text(HOOK.format(event=event.removeprefix("post-"), home=Path(home).resolve().as_posix(),
                                    python=Path(sys.executable).as_posix(),
                                    main=(Path(__file__).resolve().parents[1] / "mto_main.py").as_posix()),
                        encoding="utf-8", newline="\n")
        path.chmod(0o755)
        written.append(str(path))
    return written


def _json_arg(value):
    """Parse inline JSON, or @path to read JSON from a file."""
    if value is None:
        return None
    if value.startswith("@"):
        value = Path(value[1:]).read_text(encoding="utf-8")
    return json.loads(value)


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _out(value):
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def build_parser():
    p = argparse.ArgumentParser(prog="mto", description="Hierarchical multi-team orchestration")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create a workflow from a team config or a list of library teams (human)")
    which = s.add_mutually_exclusive_group(required=True)
    which.add_argument("--config")
    which.add_argument("--teams", help="library teams to run, for example [mobile,backend,qa], mobile, or all")
    which.add_argument("--request", help="exactly what the user typed after /organized-teams: a list, or a general idea")
    s.add_argument("--objective")
    s.add_argument("--workspace", help="project folder for --teams (default: the current folder)")
    sub.add_parser("teams", help="list the library teams, what each is for and what it depends on")
    s = sub.add_parser("dashboard", help="a read-only web page showing every team, task, plan and change (human)")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument("--open", action="store_true", help="open it in your browser")
    s = sub.add_parser("install", help="copy the skills into Claude Code, Cursor or Antigravity skill folders")
    s.add_argument("--platform", required=True, choices=sorted(FOLDERS))
    s.add_argument("--scope", default="project", choices=["project", "user"])
    s.add_argument("--target", help="skill folder to write to instead of the tool's default")
    s.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("run", help="run agents until no work is left (human)")
    s.add_argument("--max-parallel", type=int)
    s.add_argument("--once", action="store_true", help="one scheduling pass, then exit")
    sub.add_parser("status", help="workflow, team, issue and agent state")
    sub.add_parser("report", help="consolidated markdown report of approved deliverables")
    s = sub.add_parser("log", help="audit log (human)")
    s.add_argument("--limit", type=int, default=50)
    s = sub.add_parser("resolve", help="decide an escalation (human)")
    s.add_argument("escalation")
    s.add_argument("--action", required=True, choices=["retry", "dismiss", "abort", "acknowledge"])
    s.add_argument("--notes", default="")

    sub.add_parser("whoami")
    s = sub.add_parser("inbox")
    s.add_argument("--peek", action="store_true", help="do not mark messages as read")
    s.add_argument("--recent", type=int, default=0, help="show the last N messages, read or not")
    s = sub.add_parser("send", help="send a message (routing is enforced)")
    s.add_argument("--to", required=True, help="agent id, team id (its leader) or 'orchestrator'")
    s.add_argument("--type", required=True)
    s.add_argument("--text", default="")
    s.add_argument("--context", help="JSON or @file")
    s.add_argument("--evidence", help="JSON list or @file")
    s.add_argument("--task")
    s.add_argument("--priority", default="normal")
    s.add_argument("--action")

    task = sub.add_parser("task").add_subparsers(dest="task_cmd", required=True)
    s = task.add_parser("add")
    s.add_argument("--title", required=True)
    s.add_argument("--owner", required=True)
    s.add_argument("--description", default="")
    s.add_argument("--reviewer", help="teammate who must approve the task before it counts as done")
    s.add_argument("--path", action="append", default=[], help="file or glob this task will change; repeat per path")
    s.add_argument("--because", help="why an agent a revision does not name is needed")
    task.add_parser("list")
    s = task.add_parser("update")
    s.add_argument("task_id")
    s.add_argument("--status", required=True)
    s.add_argument("--note", default="")
    s = task.add_parser("reassign")
    s.add_argument("task_id")
    s.add_argument("--owner", required=True)

    ctx = sub.add_parser("context").add_subparsers(dest="ctx_cmd", required=True)
    s = ctx.add_parser("add")
    s.add_argument("--key", required=True)
    s.add_argument("--value", required=True)
    ctx.add_parser("show")
    s = sub.add_parser("propose", help="file a sealed proposal before discussing")
    s.add_argument("--topic", required=True)
    s.add_argument("--text", required=True)
    s = sub.add_parser("proposals")
    s.add_argument("--topic", required=True)

    s = sub.add_parser("review-upstream", help="record your domain review of an upstream deliverable")
    s.add_argument("--team", required=True)
    s.add_argument("--version", type=int, required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--accept", action="store_true")
    g.add_argument("--reject", action="store_true")
    s.add_argument("--notes", required=True)
    s.add_argument("--resolves", nargs="*", default=[])
    s.add_argument("--unresolved")
    s.add_argument("--evidence", help="JSON list or @file")
    sub.add_parser("complete-work", help="team internal work is done; start final internal review")
    s = sub.add_parser("submit", help="submit the team deliverable (new version)")
    s.add_argument("--file", required=True)
    s = sub.add_parser("report-issue", help="escalate an upstream problem to the orchestrator")
    s.add_argument("--target", action="append", required=True)
    s.add_argument("--severity", required=True)
    s.add_argument("--category", required=True)
    s.add_argument("--summary", required=True)
    s.add_argument("--evidence", default="[]", help="JSON list or @file")
    s.add_argument("--non-blocking", action="store_true")
    s.add_argument("--details", default="{}", help="JSON object or @file; teams with issue_fields must fill them")
    s = sub.add_parser("technical-review", help="oversight leader: your decision on one submitted deliverable version")
    s.add_argument("--team", required=True)
    s.add_argument("--version", type=int, required=True)
    s.add_argument("--decision", required=True, help="one of the outcome names in your team's rules")
    s.add_argument("--notes", required=True, help="what you checked and found")
    s.add_argument("--reason", action="append", default=[], help="required for a failing decision; repeat per reason")
    s.add_argument("--details", default="{}", help="JSON object or @file with a finding for every review dimension")
    s = sub.add_parser("allocate", help="oversight leader: which agents of a team its leader may give work to")
    s.add_argument("--team", required=True)
    s.add_argument("--agents", nargs="*", default=[], help="member ids; none means the leader alone")
    s.add_argument("--reason", required=True)
    g = sub.add_parser("graph", help="the persistent project graph: query it first, update it when your work is done")
    gs = g.add_subparsers(dest="graph_cmd", required=True)
    gs.add_parser("status", help="is the graph usable, and which files changed since it was built")
    s = gs.add_parser("update", help="re-index the changed files in your scope and refresh the graphs")
    s.add_argument("--task")
    s.add_argument("--path", action="append", default=[], help="limit to a file or glob; repeat per path")
    s.add_argument("--all", action="store_true", help="orchestrator or human: every team's files")
    s = gs.add_parser("query", help="a small subgraph relevant to a question")
    s.add_argument("text")
    s.add_argument("--limit", type=int, default=8)
    s.add_argument("--budget", type=int, help="cap the answer at about N tokens")
    for name in ("explain", "callers"):
        s = gs.add_parser(name)
        s.add_argument("ref")
    s = gs.add_parser("path")
    s.add_argument("a")
    s.add_argument("b")
    s = gs.add_parser("impact", help="what a change to a file, symbol or endpoint can reach")
    s.add_argument("ref")
    s.add_argument("--depth", type=int, default=3)
    gs.add_parser("communities")
    for name in ("query", "explain", "callers", "path", "impact", "communities"):
        gs.choices[name].add_argument("--project", action="store_true", help="the project graph, not your team's")
    for name in sorted(GRAPH_HUMAN_ONLY):
        s = gs.add_parser(name, help="human operator only")
        if name == "ingest":
            s.add_argument("file", help="a graph-view graph.json")
    s = sub.add_parser("add-evidence")
    s.add_argument("issue")
    s.add_argument("--evidence", required=True, help="JSON list or @file")
    sub.add_parser("start-revision")

    s = sub.add_parser("plan", help="orchestrator: per-team instructions, starts execution")
    s.add_argument("--file", required=True, help='JSON object {"team_id": "instructions"}')
    s = sub.add_parser("assign")
    s.add_argument("--team", required=True)
    s.add_argument("--instructions", required=True)
    s = sub.add_parser("validate")
    s.add_argument("--team", required=True)
    s = sub.add_parser("approve")
    s.add_argument("--team", required=True)
    s.add_argument("--notes", required=True)
    s = sub.add_parser("reject")
    s.add_argument("--team", required=True)
    s.add_argument("--reason", action="append", required=True)
    s = sub.add_parser("decide-issue")
    s.add_argument("issue")
    s.add_argument("--decision", required=True, choices=["accept", "reject", "clarify"])
    s.add_argument("--reason", required=True)
    s.add_argument("--responsible", action="append", default=[])
    s.add_argument("--section", action="append", default=[])
    s = sub.add_parser("request-revision")
    s.add_argument("--team", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--responsible", action="append", default=[])
    s.add_argument("--section", action="append", default=[])
    s = sub.add_parser("finalize")
    s.add_argument("--summary", required=True, help="text or @file")
    s = sub.add_parser("deliverable", help="show a deliverable")
    s.add_argument("--team", required=True)
    s.add_argument("--version", type=int)
    s.add_argument("--history", action="store_true")
    s.add_argument("--full", action="store_true", help="juniors and mid-level members: every field, not the core")
    s = sub.add_parser("artifact", help="print a file from a deliverable version's snapshot")
    s.add_argument("--team", required=True)
    s.add_argument("--path", required=True)
    s.add_argument("--version", type=int)
    return p


def _home():
    home = Path(os.environ.get("MTO_HOME") or ".mto").resolve()
    home.mkdir(parents=True, exist_ok=True)
    return home


def _actor(engine, wf):
    token = os.environ.get("MTO_TOKEN")
    if token:
        return engine.gw.identify(wf, token)
    if os.environ.get("MTO_AGENT"):
        raise MtoError("agent context without a token; agents cannot act as the human operator")
    return USER


def _graph_command(e, actor, wf, args, home):
    cmd = args.graph_cmd
    if cmd in GRAPH_HUMAN_ONLY and actor.role != "user":
        raise MtoError(f"`mto graph {cmd}` is reserved for the human operator")
    if cmd == "status":
        return e.graph_status(actor, wf)
    if cmd == "update":
        return e.graph_update(actor, wf, task_id=args.task, paths=args.path, everything=args.all)
    asks = {"query": lambda: {"text": args.text, "limit": args.limit, "budget": args.budget},
            "explain": lambda: {"ref": args.ref}, "callers": lambda: {"ref": args.ref},
            "path": lambda: {"a": args.a, "b": args.b}, "impact": lambda: {"ref": args.ref, "depth": args.depth},
            "communities": lambda: {}}
    if cmd in asks:
        return e.graph_query(actor, wf, "search" if cmd == "query" else cmd, project=args.project, **asks[cmd]())
    svc = e._graph(wf)
    if cmd == "init":
        return svc.init()
    if cmd == "rebuild":
        return svc.rebuild()
    if cmd == "recover":
        return svc.recover()
    if cmd == "graph_view":
        return svc.run_graph_view()
    if cmd == "ingest":
        return svc.ingest(_read_json(args.file))
    return {"hooks": install_git_hook(svc.root, home)}


def _dashboard(args, home):
    import webbrowser
    try:
        server = serve(home, port=args.port)
    except OSError as err:
        raise MtoError(f"cannot listen on port {args.port} ({err.strerror}); try --port <another number>") from err
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"dashboard: {url}  (read-only, this machine only; Ctrl+C stops it)", flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def _workflow_id(store):
    wf = os.environ.get("MTO_WORKFLOW")
    if wf:
        return wf
    row = store.one("SELECT id FROM workflows ORDER BY created_at DESC, rowid DESC LIMIT 1")
    if not row:
        raise MtoError("no workflow yet: run `mto init --config <file>`")
    return row["id"]


REPORT_FIELDS = (("completed_work", "Done"), ("outstanding_issues", "Open problems"),
                 ("known_limitations", "Limitations"), ("risks", "Risks"), ("decisions", "Decisions"),
                 ("assumptions", "Assumptions"), ("verification_results", "Verification"),
                 ("next_team_instructions", "For the next team"))


def _plain(value):
    if isinstance(value, dict):
        return " — ".join(str(v) for v in value.values() if v not in (None, "", [], {}))
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _choices(escalation):
    return "acknowledge|abort" if escalation["reason"] == "critical_finding" else "retry|dismiss|abort"


def _next_action(st, open_escalations):
    if open_escalations:
        e = open_escalations[0]
        return f"decide {e['escalation_id']}: `mto resolve {e['escalation_id']} --action {_choices(e)}`."
    held = [t for t in st["teams"] if t.get("held_by")]
    if held:
        return (f"nothing yet: {held[0]['team']} is held by {held[0]['held_by']}; "
                "the orchestrator is deciding how to reopen the work.")
    if st["state"] == "COMPLETED":
        return "read the final summary below."
    if st["state"] in ("BLOCKED", "FAILED"):
        return "run `mto status` and read `blocked_reason` for the stuck team."
    return "nothing needed from you; the teams are working. Check again with `mto report`."


def report_markdown(engine, wf):
    """Built to be acted on at a glance: progress and the next action first, details after."""
    st = engine.status(wf)
    approved = [t for t in st["teams"] if t["approved_version"]]
    working = [f"{t['team']} ({t['stage']})" for t in st["teams"] if not t["approved_version"]]
    escalations = [e for e in st["escalations"] if e["status"] == "open"]
    open_issues = [i for i in st["issues"] if i["status"] not in ("resolved", "rejected")]
    lines = [f"# {st['objective']}", "",
             f"**{st['state'].replace('_', ' ').capitalize()}:** {len(approved)} of {len(st['teams'])} teams "
             f"approved." + (f" Not yet: {', '.join(working)}." if working else ""),
             f"**Next:** {_next_action(st, escalations)}", ""]
    if escalations:
        lines += ["## Needs you", ""] + [
            f"{n}. {e['escalation_id']}: {e['reason'].replace('_', ' ')} (team {e['team_id'] or '-'}"
            f"{', issue ' + e['issue_id'] if e['issue_id'] else ''}). "
            f"Decide: `mto resolve {e['escalation_id']} --action {_choices(e)} --notes \"...\"`"
            for n, e in enumerate(escalations, 1)] + [""]
    final = st["final_delivery"]
    if final:
        lines += ["## Final summary", "", _plain(final["summary"]), ""]
    lines += ["## Teams", "", "| Team | Stage | Approved | Tasks done |", "|---|---|---|---|"]
    for t in st["teams"]:
        version = "-"
        if t["approved_version"]:
            outcome = engine.approved(wf, t["team"])["content"].get("outcome")
            version = f"v{t['approved_version']}" + (f" {outcome}" if outcome else "")
        lines.append(f"| {t['team']} | {t['stage']} | {version} | {t['tasks_done']} |")
    lines.append("")
    if open_issues:
        lines += ["## Open issues", ""] + [
            f"- {i['issue_id']} ({i['severity']}, {i['status']}) from {i['reporter_team']}: {i['summary']}"
            for i in open_issues] + [""]
    for team in approved:
        d = engine.approved(wf, team["team"])
        lines += [f"## {team['team']}: v{d['version']} approved", ""]
        for key, label in REPORT_FIELDS:
            value = d["content"].get(key)
            if value:
                items = value if isinstance(value, list) else [value]
                lines += [f"**{label}**", "", *[f"- {_plain(item)}" for item in items], ""]
        earlier = [h for h in engine.history(wf, team["team"]) if h["version"] != d["version"]]
        if earlier:
            lines += ["Earlier versions: " + ", ".join(f"v{h['version']} ({h['status']})" for h in earlier), ""]
    return "\n".join(lines)


def dispatch(args, engine, store, home):
    if args.cmd == "teams":
        return {"teams": library_teams(), "usage": "mto init --teams [mobile,backend,qa] --objective \"...\""}
    if args.cmd == "install":
        return install_skills(args.platform, args.scope, project=Path.cwd(), target=args.target, dry_run=args.dry_run)
    if args.cmd == "init":
        teams, mode, objective = None, "config", args.objective
        if args.request is not None:
            teams, found, mode = parse_request(args.request)
            objective = args.objective or found
        elif args.teams:
            teams, mode = parse_team_list(args.teams), "list"
        cfg = (inline_config(config_for_teams(teams, objective or "", Path(args.workspace or ".").resolve()), Path.cwd())
               if teams else load_config(args.config))
        wf = engine.create_workflow(cfg, objective=objective)
        return {"workflow": wf, "state": engine.workflow(wf)["state"], "home": str(home), "mode": mode,
                "teams": teams or [t["id"] for t in cfg["teams"]], "objective": objective or "",
                "plugins": cfg["runtime"].get("plugins", {}), "next": "run `mto run` to start the orchestrator"}
    wf = _workflow_id(store)
    actor = _actor(engine, wf)
    if args.cmd in HUMAN_ONLY and actor.role != "user":
        raise MtoError(f"`mto {args.cmd}` is reserved for the human operator")
    e = engine
    if args.cmd == "run":
        from .runner import Runner
        runner = Runner(engine, wf, home, max_parallel=args.max_parallel,
                        log=lambda m: print(f"[mto] {m}", file=sys.stderr, flush=True))
        state = runner.run(once=args.once)
        return {"workflow": wf, "state": state, "status": engine.status(wf)}
    if args.cmd == "status":
        if actor.role not in ("user", "orchestrator"):
            raise MtoError("status is for the orchestrator and the human operator; use `mto task list`")
        return engine.status(wf)
    if args.cmd == "report":
        if actor.role not in ("user", "orchestrator"):
            raise MtoError("report is for the orchestrator and the human operator")
        print(report_markdown(engine, wf))
        return None
    if args.cmd == "log":
        return store.all("SELECT seq, actor, kind, data, at FROM events WHERE workflow_id=? ORDER BY seq DESC LIMIT ?",
                         (wf, args.limit))
    if args.cmd == "resolve":
        return e.resolve_escalation(actor, wf, args.escalation, args.action, args.notes)
    if args.cmd == "whoami":
        return {"agent": actor.agent_id, "team": actor.team, "role": actor.role, "workflow": wf}
    if args.cmd == "inbox":
        return e.inbox(actor, wf, peek=args.peek, recent=args.recent)
    if args.cmd == "send":
        context = _json_arg(args.context) or {}
        if args.text:
            context["text"] = args.text
        return {"message_id": e.send(actor, wf, args.to, args.type, context=context,
                                     evidence=_json_arg(args.evidence), task_id=args.task,
                                     priority=args.priority, action=args.action)}
    if args.cmd == "task":
        if args.task_cmd == "add":
            return {"task_id": e.task_add(actor, wf, args.title, args.owner, args.description, args.reviewer,
                                          paths=args.path, because=args.because)}
        if args.task_cmd == "list":
            return e.task_list(actor, wf)
        if args.task_cmd == "update":
            return e.task_update(actor, wf, args.task_id, args.status, args.note)
        return e.task_reassign(actor, wf, args.task_id, args.owner)
    if args.cmd == "context":
        if args.ctx_cmd == "add":
            return e.context_add(actor, wf, args.key, args.value)
        return e.context_show(actor, wf)
    if args.cmd == "propose":
        return e.propose(actor, wf, args.topic, args.text)
    if args.cmd == "proposals":
        return e.proposals(actor, wf, args.topic)
    if args.cmd == "review-upstream":
        return e.review_upstream(actor, wf, args.team, args.version, args.accept, args.notes,
                                 resolves=args.resolves, unresolved=args.unresolved,
                                 evidence=_json_arg(args.evidence))
    if args.cmd == "complete-work":
        return e.complete_work(actor, wf)
    if args.cmd == "submit":
        return e.submit(actor, wf, _read_json(args.file))
    if args.cmd == "report-issue":
        return {"issue_id": e.report_issue(actor, wf, args.target, args.severity, args.category, args.summary,
                                           _json_arg(args.evidence), blocking=not args.non_blocking,
                                           details=_json_arg(args.details))}
    if args.cmd == "technical-review":
        return e.technical_review(actor, wf, args.team, args.version, args.decision, args.notes,
                                  _json_arg(args.details), reasons=args.reason)
    if args.cmd == "allocate":
        return e.allocate(actor, wf, args.team, args.agents, args.reason)
    if args.cmd == "graph":
        return _graph_command(e, actor, wf, args, home)
    if args.cmd == "add-evidence":
        return e.add_evidence(actor, wf, args.issue, _json_arg(args.evidence))
    if args.cmd == "start-revision":
        return e.start_revision(actor, wf)
    if args.cmd == "plan":
        return e.plan(actor, wf, _read_json(args.file))
    if args.cmd == "assign":
        return e.assign(actor, wf, args.team, args.instructions)
    if args.cmd == "validate":
        return e.validate(actor, wf, args.team)
    if args.cmd == "approve":
        return e.approve(actor, wf, args.team, args.notes)
    if args.cmd == "reject":
        return e.reject(actor, wf, args.team, args.reason)
    if args.cmd == "decide-issue":
        return e.decide_issue(actor, wf, args.issue, args.decision, args.reason,
                              responsible=args.responsible, sections=args.section)
    if args.cmd == "request-revision":
        return {"issue_id": e.request_revision(actor, wf, args.team, args.reason, args.section, args.responsible)}
    if args.cmd == "finalize":
        summary = Path(args.summary[1:]).read_text(encoding="utf-8") if args.summary.startswith("@") else args.summary
        return e.finalize(actor, wf, summary)
    if args.cmd == "deliverable":
        if args.history:
            e.deliverable(actor, wf, args.team)  # visibility check
            return e.history(wf, args.team)
        return e.deliverable(actor, wf, args.team, args.version, full=args.full)
    if args.cmd == "artifact":
        found = e.artifact(actor, wf, args.team, args.path, args.version)
        print(f"# {found['deliverable_id']} v{found['version']} {found['path']} sha256={found['sha256'][:12]}")
        print(found["text"])
        return None
    raise MtoError(f"unknown command {args.cmd}")


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.cmd in HUMAN_ONLY and (os.environ.get("MTO_AGENT") or os.environ.get("MTO_TOKEN")):
            raise MtoError(f"`mto {args.cmd}` is reserved for the human operator")
        if args.cmd in ("teams", "install"):  # they need no workflow, so they leave no state folder behind
            result = dispatch(args, None, None, None)
            _out(result)
            return 0
        if args.cmd == "dashboard":
            return _dashboard(args, _home())
        home = _home()
        store = Store(home / "state.db")
        from .workflow import Engine
        result = dispatch(args, Engine(store), store, home)
    except MtoError as err:
        print(f"refused: {err}", file=sys.stderr)
        return 1
    if args.cmd not in ("report", "artifact"):
        _out({"ok": True} if result is None else result)
    return 0
