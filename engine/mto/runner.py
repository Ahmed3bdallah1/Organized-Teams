"""Agent runner: wakes each agent as a headless `claude -p` process when it has unread messages.

Agents never poll. One activation = one resumed Claude Code session that reads its inbox,
acts through the mto CLI and ends its turn. Identity reaches the agent only through the
child process environment (a token rotated on every activation).
"""
import json
import os
import string
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .model import gate_outcomes
from .store import now

ENGINE_DIR = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = ENGINE_DIR.parent
PROMPTS = Path(__file__).resolve().parent / "prompts"

# Native Claude Code channels that could carry messages around the gateway.
BLOCKED_TOOLS = ("Agent", "Task", "SendMessage", "TeamCreate", "TeamDelete", "TaskCreate", "TaskUpdate",
                 "TaskList", "TaskGet", "ListAgents", "Workflow")
DEFAULT_ALLOWED = ("Read", "Grep", "Glob", "Edit", "Write", "Bash", "Skill")


def _posix(path):
    return str(path).replace("\\", "/")


def _pid_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class ClaudeLauncher:
    """Builds and starts the `claude -p` command for one agent activation."""

    def __init__(self, home, config):
        runtime = config.get("runtime") or {}
        self.home = Path(home)
        self.claude = os.environ.get("MTO_CLAUDE_BIN") or runtime.get("claude_bin") or "claude"
        self.workspace = str(Path(runtime.get("workspace") or os.getcwd()).resolve())
        self.graph = bool((config.get("graph") or {}).get("enabled"))
        self.permission_mode = runtime.get("permission_mode", "acceptEdits")
        self.allowed = runtime.get("allowed_tools") or list(DEFAULT_ALLOWED)
        self.extra_args = runtime.get("extra_args") or []
        resolved = runtime.get("plugins") or {}
        self.plugin_dirs = {t["id"]: [resolved[p]["dir"] for p in t.get("plugins") or []
                                      if resolved.get(p, {}).get("status") == "dir"]
                            for t in config.get("teams") or []}
        self.agent_env = {}  # guard settings a team's rules put on each of its agents
        for t in config.get("teams") or []:
            rules = {name: value for name, value in (
                ("MTO_WRITE_SCOPE", json.dumps(t["write_scope"]) if t.get("write_scope") else None),
                ("MTO_SHELL_DENY", json.dumps(t["shell_deny"]) if t.get("shell_deny") else None),
                ("MTO_NETWORK_SCOPE", json.dumps(t["network_scope"]) if t.get("network_scope") is not None else None),
                ("MTO_SECRET_SCAN", "1" if t.get("secret_scan") else None)) if value}
            for agent in [(t.get("leader") or {}).get("id"), *(m["id"] for m in t.get("members") or [])]:
                self.agent_env[agent] = rules
        self.settings_file = self.home / "agent-settings.json"
        hook = f'"{_posix(sys.executable)}" "{_posix(PLUGIN_ROOT / "hooks" / "guard.py")}"'
        self.settings_file.write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "*", "hooks": [{"type": "command", "command": hook, "timeout": 30}]}]}}, indent=2))

    def command(self, agent, session_id, resume, prompt, system_file):
        cmd = [self.claude, "-p", prompt, "--output-format", "json",
               "--append-system-prompt-file", str(system_file),
               "--settings", str(self.settings_file),
               "--permission-mode", self.permission_mode,
               "--allowedTools", ",".join(self.allowed),
               "--disallowedTools", ",".join(BLOCKED_TOOLS)]
        cmd += ["--resume", session_id] if resume else ["--session-id", session_id]
        if agent.get("model"):
            cmd += ["--model", agent["model"]]
        for directory in self.plugin_dirs.get(agent.get("team_id"), []):
            cmd += ["--plugin-dir", directory]
        return cmd + list(self.extra_args)

    def env(self, wf, agent_id, token):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MTO_")}
        env.pop("CLAUDECODE", None)  # claude refuses to start nested inside another Claude Code session
        env.update(MTO_HOME=str(self.home), MTO_WORKFLOW=wf, MTO_AGENT=agent_id, MTO_TOKEN=token,
                   MTO_PYTHON=sys.executable,
                   PATH=str(PLUGIN_ROOT / "bin") + os.pathsep + env.get("PATH", ""))
        env.update(self.agent_env.get(agent_id, {}))
        if self.graph:
            env["MTO_GRAPH"] = "1"
        return env

    def spawn(self, cmd, env, stdout, stderr):
        return subprocess.Popen(cmd, cwd=self.workspace, env=env, stdout=stdout, stderr=stderr,
                                stdin=subprocess.DEVNULL)


def _section(title, body, intro=""):
    body = (body or "").strip()
    return f"## {title}\n\n{intro}{body}\n" if body else ""


GRAPH_RULES = (
    "- This project keeps a persistent knowledge graph. Work graph first, source second: `mto graph status`, then "
    "`mto graph query \"<what you need>\"` (also `explain <node>`, `path <a> <b>`, `callers <node>`, `impact <file>`), and "
    "read only the files the answer names. Never read graph.json, the registry or a whole report, and never write under "
    "outputs/: the service does.",
    "- Read the source before you change it. Inspect it whenever the graph is stale, uncertain or silent, and before a "
    "security or architecture decision. INFERRED relationships are leads, not facts.",
    "- Before you change an API, a schema or a shared component, run `mto graph impact <file or node>` and tell your leader "
    "what else it reaches. The orchestrator assigns work to other teams.",
    "- When your changes are done run `mto graph update [--task T-n]`. `complete-work` is refused while files your team owns "
    "are stale, and your deliverable's `graph_update` (`{\"status\": ..., \"reason\": ...}`) is checked against the graph: "
    "UP_TO_DATE or INCREMENTAL_UPDATE_COMPLETED only when true, otherwise PARTIALLY_UPDATED, UPDATE_PENDING, "
    "UPDATE_FAILED or FULL_REBUILD_REQUIRED with the reason.")
GRAPH_LEADER = ("- You make sure your members follow this: new agents get the graph commands from you before they start, "
                "and nothing is handed off with graph updates pending unless the deliverable says why.")
GRAPH_ORCHESTRATOR = (
    "The project has persistent graphs (`mto graph status`, `query`, `impact`). A `graph_impact` notice lists the teams a "
    "graph update affects: assign them work with `mto request-revision` or TEAM_STATUS, and never change their work "
    "yourself. Run `mto graph update --all` only when `mto graph status` shows stale files nobody owns.")


def clear_graph_flag(home, agent_id):
    """A new activation starts without the graph-first nudge having been shown."""
    (Path(home) / "graph_flags" / agent_id).unlink(missing_ok=True)


def _team_rules(team, role, graph=False):
    """What the engine and the guard enforce for this team, so agents learn it before a refusal."""
    rules = [*GRAPH_RULES, *([GRAPH_LEADER] if role == "leader" else [])] if graph else []
    if team.get("write_scope"):
        rules.append(f"- You may only edit files matching {team['write_scope']}. Edits elsewhere are refused: "
                     "report the problem instead of changing another team's work.")
    if team.get("secret_scan"):
        rules.append("- You never put a secret's value in a deliverable, a handed-over file or any file you write: "
                     "name the secret and where it is stored. A submission or a write that contains one is refused.")
    if team.get("network_scope") is not None:
        rules.append(f"- Over the network you may reach only {', '.join(team['network_scope']) or 'nothing'} and loopback. "
                     "A shell command that names any other host is refused, scanner commands must name their target, "
                     "and remote shells are refused. Never widen the scope yourself: ask your leader to request the "
                     "user's authorization.")
    if team.get("shell_deny"):
        rules.append("- Shell commands that change production, merge or push to protected branches, force-push or "
                     "publish a package or app are refused. The user releases to production through the pipeline's "
                     "approval step; you deploy only to development, test and staging.")
    if role != "leader":
        return rules
    if team.get("required_fields"):
        rules.append(f"- Your deliverable must state non-empty {', '.join(team['required_fields'])}.")
    if team.get("escalate_critical"):
        rules.append("- A critical finding is escalated to the user the moment you report it, and the workflow cannot "
                     "finish until they acknowledge it. Report it at once with its evidence; do not wait for the rest "
                     "of the assessment.")
    if team.get("issue_fields"):
        rules.append("- Report findings with `--non-blocking` so your team keeps testing; leave it off only when a "
                     "finding stops you testing an area.")
    if team.get("issue_categories"):
        rules.append(f"- `mto report-issue` takes `--category {' | '.join(team['issue_categories'])}`. Severity may "
                     "also be `informational`, which never blocks your team.")
    if team.get("issue_fields"):
        fields = ", ".join(f'"{f}": "..."' for f in team["issue_fields"])
        rules.append(f"- Every issue needs `--details '{{{fields}}}'` and evidence, or it is refused.")
    if team.get("oversight"):
        gate = gate_outcomes(team)
        dimensions = ", ".join(team.get("review_dimensions") or []) or "each dimension your instructions name"
        rules.append("- You oversee every other team. The orchestrator cannot approve a team's deliverable until your "
                     "leader has recorded `mto technical-review --team <t> --version <n> --decision <D> --notes \"...\" "
                     f"--details '{{...}}'` for that exact version. D is one of {', '.join(gate['clean'] + gate['warnings'] + gate['failing'])}; "
                     f"details states a finding for each of: {dimensions}. {' and '.join(gate['failing'])} also need "
                     "`--reason` (repeat it) that the owning team can act on. A new version needs a new review. You "
                     "recommend; the orchestrator still approves or rejects.")
        rules.append("- Before any deliverable is cleared, run `mto allocate --team <t> --agents <member ids> --reason "
                     "\"...\"` for every team that has not started. A leader can give work only to its allocated "
                     "agents and itself, and the orchestrator relays a changed allocation to a team that is active.")
        rules.append("- You never message another team. Problems with approved work go through `mto report-issue` "
                     "against any team, and your final assessment is submitted only after every team is approved and "
                     "you have run `mto review-upstream` for each; it is refused while any issue or escalation is open.")
    gate = gate_outcomes(team)
    if gate:
        names = [name for group in gate.values() for name in group]
        rules.append(f"- Your deliverable carries `\"outcome\"`: one of {', '.join(names)}. {gate['clean'][0]} is "
                     f"refused while an issue your team reported is still open, {gate['warnings'][0] if gate['warnings'] else 'a warnings outcome'} "
                     f"while a high or critical one is, and {' or '.join(gate['failing'])} keeps the workflow from "
                     "finalizing and holds the teams that come after yours.")
    return rules


def render_system_prompt(engine, wf, agent):
    graph = engine.graph(wf)
    wfrow = engine.workflow(wf)
    values = {"agent_id": agent["agent_id"], "team_id": agent["team_id"], "specialty": agent["specialty"] or "",
              "objective": wfrow["objective"], "workflow_id": wf, "team_instructions": "", "team_rules": ""}
    if agent["role"] != "orchestrator":
        tid = agent["team_id"]
        team = graph.teams[tid]
        own = team["leader"] if agent["role"] == "leader" else next(
            m for m in team.get("members") or [] if m["id"] == agent["agent_id"])
        skills = (team.get("skills") or []) + (own.get("skills") or [])
        needed = team.get("plugins") or []
        values.update(
            team_name=team.get("name", tid), responsibilities=team.get("responsibilities", ""),
            leader_id=graph.leader(tid),
            teammates="\n".join(f"- {m['id']}{' (' + m['level'] + ')' if m.get('level') else ''}: "
                                f"{m.get('specialty', '')}" for m in team.get("members") or [])
            or "- (no members: the leader does the work)",
            criteria="\n".join(f"- {c['id']}: {c['text']}" for c in graph.criteria(tid)) or "- (none)",
            team_instructions=_section("Team instructions", team.get("instructions")),
            team_rules=_section("Enforced rules for your team",
                                "\n".join(_team_rules(team, agent["role"], graph.graph_enabled))),
        )
    else:
        own = graph.config.get("orchestrator") or {}
        skills = own.get("skills") or []
        needed = []
        values["teams"] = "\n".join(
            f"- {t}: {graph.teams[t].get('name', t)} (depends on: {', '.join(graph.deps[t]) or 'nothing'})"
            for t in graph.order)
    values["extra"] = "\n\n".join(t for t in (own.get("instructions", ""), GRAPH_ORCHESTRATOR
                                               if graph.graph_enabled and agent["role"] == "orchestrator" else "") if t)
    resolved = (graph.config.get("runtime") or {}).get("plugins") or {}
    available = "available; load its skills with the Skill tool before relying on the summaries under Skills"
    missing = ("not installed on this machine; work from the summaries under Skills, "
               "and the deliverable lists it under known_limitations")
    values["skills"] = _section("Skill plugins", "\n".join(
        f"- {p}: {missing if resolved.get(p, {}).get('status', 'missing') == 'missing' else available}"
        for p in needed)) + _section(
        "Skills", "\n\n".join(f"### Skill: {s['name']}\n\n{s['text'].strip()}" for s in skills),
        "Apply these whenever they are relevant to your work.\n\n")
    template = string.Template((PROMPTS / f"{agent['role']}.md").read_text(encoding="utf-8"))
    return template.safe_substitute(values)


class Runner:
    def __init__(self, engine, wf, home, launcher=None, max_parallel=None, poll=1.0, log=print,
                 timeout_seconds=None):
        self.e, self.wf, self.home = engine, wf, Path(home)
        self.launcher = launcher or ClaudeLauncher(home, engine.graph(wf).config)
        limits = engine.graph(wf).limits
        self.max_parallel = max_parallel or limits["max_parallel_agents"]
        self.timeout = timeout_seconds or limits["agent_timeout_minutes"] * 60
        self.max_failures = limits["max_agent_failures"]
        self.max_activations = limits["max_activations_per_agent"]
        self.poll = poll
        self.log = log
        self.running = {}

    def _agents(self):
        return {a["agent_id"]: a for a in self.e.s.all("SELECT * FROM agents WHERE workflow_id=?", (self.wf,))}

    def _set_agent(self, agent_id, **fields):
        with self.e.s.tx():
            self.e.s.update("agents", {"workflow_id": self.wf, "agent_id": agent_id}, **fields)

    def recover(self):
        """Agents left 'running' by a dead runner are resumed with a recovery prompt."""
        for agent in self._agents().values():
            if agent["run_state"] != "running":
                continue
            if _pid_alive(agent["pid"]):
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(agent["pid"])] if os.name == "nt"
                               else ["kill", "-9", str(agent["pid"])], capture_output=True)
            self._set_agent(agent["agent_id"], run_state="interrupted", pid=None)
            with self.e.s.tx():
                self.e.s.event(self.wf, "runner", "agent_interrupted", agent=agent["agent_id"])
            self.log(f"recovered interrupted agent {agent['agent_id']}")

    def runnable(self):
        unread = self.e.gw.unread_counts(self.wf)
        ready = []
        for aid, agent in self._agents().items():
            if aid in self.running or agent["failures"] >= self.max_failures:
                continue
            if not (unread.get(aid) or agent["run_state"] == "interrupted"):
                continue
            if agent["activations"] >= self.max_activations:
                self._activation_limit(agent)
                continue
            ready.append(agent)
        priority = {"orchestrator": 0, "leader": 1, "member": 2}
        return sorted(ready, key=lambda a: priority[a["role"]])

    def _activation_limit(self, agent):
        if agent["failures"] >= self.max_failures:
            return
        self._set_agent(agent["agent_id"], failures=self.max_failures)
        with self.e.s.tx():
            self.e._escalate(self.wf, "agent_failures", team=agent["team_id"] if agent["role"] != "orchestrator" else None,
                             details={"agent": agent["agent_id"], "role": agent["role"],
                                      "last_error": f"reached max_activations_per_agent ({self.max_activations})"})
            self.e._reconcile(self.wf)

    def _prompt(self, agent, resume):
        brief = self.e.graph_brief(self.wf, agent)
        return f"{self._base_prompt(agent, resume)}\n\n{brief}" if brief else self._base_prompt(agent, resume)

    def _base_prompt(self, agent, resume):
        if agent["run_state"] == "interrupted":
            return ("Your previous run was interrupted before it finished. Rebuild your position from the "
                    "persisted state: `mto inbox`, `mto inbox --recent 20` (messages you already read), and for "
                    "team agents `mto task list` and `mto context show`. Then continue where the work stopped.")
        if not resume:
            return (f"You are {agent['agent_id']}. Start by running `mto inbox` and act on your messages "
                    "following your role instructions. End your turn when nothing is left to do right now.")
        return "New messages arrived. Run `mto inbox` and act on them. End your turn when done."

    def launch(self, agent):
        aid = agent["agent_id"]
        run_dir = self.home / "agents" / aid
        run_dir.mkdir(parents=True, exist_ok=True)
        clear_graph_flag(self.home, aid)
        system_file = run_dir / "system.md"
        system_file.write_text(render_system_prompt(self.e, self.wf, agent), encoding="utf-8")
        resume = bool(agent["session_id"])
        session_id = agent["session_id"] or str(uuid.uuid4())
        with self.e.s.tx():
            token = self.e.gw.issue_token(self.wf, aid)
        n = agent["activations"] + 1
        out_path, err_path = run_dir / f"run-{n}.json", run_dir / f"run-{n}.log"
        cmd = self.launcher.command(agent, session_id, resume, self._prompt(agent, resume), system_file)
        out, err = open(out_path, "wb"), open(err_path, "wb")
        proc = self.launcher.spawn(cmd, self.launcher.env(self.wf, aid, token), out, err)
        out.close()
        err.close()
        self._set_agent(aid, run_state="running", pid=proc.pid, run_started_at=now(), activations=n,
                        session_id=session_id)
        with self.e.s.tx():
            self.e.s.event(self.wf, "runner", "agent_activated", agent=aid, activation=n, resume=resume)
        self.running[aid] = {"proc": proc, "deadline": time.time() + self.timeout, "out": out_path,
                             "err": err_path, "resume": resume}
        self.log(f"activated {aid} (#{n}{', resumed' if resume else ''})")

    def _finish(self, aid, run, timed_out=False):
        del self.running[aid]
        result = {}
        try:
            result = json.loads(Path(run["out"]).read_text(encoding="utf-8", errors="replace") or "{}")
        except ValueError:
            pass
        code = run["proc"].returncode
        if timed_out or code != 0 or result.get("is_error"):
            stderr = Path(run["err"]).read_text(encoding="utf-8", errors="replace")[-500:]
            reason = "timed out" if timed_out else f"exit {code}: {result.get('errors') or result.get('result') or stderr}"
            escalated = self.e.agent_failed(self.wf, aid, reason)
            fields = {"run_state": "idle" if escalated else "interrupted"}
            if run["resume"] and "No conversation found" in str(reason):
                fields["session_id"] = None
            self._set_agent(aid, **fields)
            self.log(f"agent {aid} failed: {reason[:200]}")
            return
        agent = self._agents()[aid]
        self._set_agent(aid, run_state="idle", pid=None, failures=0,
                        cost_usd=(agent["cost_usd"] or 0) + float(result.get("total_cost_usd") or 0),
                        session_id=result.get("session_id") or agent["session_id"])
        self.log(f"agent {aid} finished")

    def _reap(self):
        for aid, run in list(self.running.items()):
            if run["proc"].poll() is not None:
                self._finish(aid, run)
            elif time.time() > run["deadline"]:
                run["proc"].kill()
                run["proc"].wait()
                self._finish(aid, run, timed_out=True)

    def run(self, once=False):
        """Schedule agents until nothing is runnable. Returns the final workflow state."""
        self.recover()
        launched_any = False
        while True:
            self._reap()
            self.e.tick(self.wf)
            state = self.e.workflow(self.wf)["state"]
            if state not in ("COMPLETED", "FAILED") and not (once and launched_any):
                for agent in self.runnable()[: max(0, self.max_parallel - len(self.running))]:
                    self.launch(agent)
                    launched_any = True
            if not self.running:
                break
            time.sleep(self.poll)
        state = self.e.workflow(self.wf)["state"]
        if state not in ("COMPLETED", "FAILED"):
            self.log(f"idle in state {state}: no agent has pending messages. Check `mto status` and escalations.")
        return state
