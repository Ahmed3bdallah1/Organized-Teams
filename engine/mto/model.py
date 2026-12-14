"""Protocol constants, workflow configuration and the team dependency graph."""
import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import plugins

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
TEAM_LIBRARY = PLUGIN_ROOT / "teams"
SHARED_SKILLS = TEAM_LIBRARY / "_shared" / "skills"

WORKFLOW_STATES = (
    "INITIALIZING", "PLANNING", "RUNNING", "WAITING_FOR_TEAM", "REVIEWING",
    "BLOCKED", "REVISION_PENDING", "REVALIDATING", "COMPLETED", "FAILED",
)
TEAM_STATES = (
    "PENDING", "ACTIVE", "INTERNAL_REVIEW", "SUBMITTED", "UNDER_VALIDATION",
    "BLOCKED", "REVISION_REQUESTED", "REVISING", "APPROVED", "COMPLETED",
)
SETTLED = ("APPROVED", "COMPLETED")
IN_REVISION = ("REVISION_REQUESTED", "REVISING")

CROSS_TEAM_TYPES = (
    "TEAM_ASSIGNMENT", "TEAM_STATUS", "HANDOFF", "ISSUE_REPORT", "REVISION_REQUEST",
    "REVISION_SUBMITTED", "APPROVAL", "REJECTION", "BLOCKER", "FINAL_DELIVERY",
)
INTERNAL_TYPES = (
    "NOTE", "QUESTION", "ANSWER", "FINDING", "REVIEW_REQUEST", "REVIEW_RESULT",
    "ISSUE_REPORT", "BLOCKER", "TASK_UPDATE", "REVISION_REQUEST",
)
SYSTEM_NOTICE = "SYSTEM_NOTICE"
PRIORITIES = ("low", "normal", "high", "critical")
SEVERITIES = ("informational", "low", "medium", "high", "critical")
DEFAULT_GATE = {"clean": ["PASS"], "warnings": ["PASS_WITH_WARNINGS"], "failing": ["FAIL", "BLOCKED"]}


def gate_outcomes(team):
    """A team's release-gate outcome names grouped as clean, warnings and failing, or None without a gate."""
    gate = team.get("release_gate")
    return gate if isinstance(gate, dict) else DEFAULT_GATE if gate else None

DELIVERABLE_FIELDS = (
    "objective", "summary", "requirement_ids", "completed_work", "decisions", "assumptions", "dependencies",
    "known_limitations", "risks", "verification_results", "outstanding_issues",
    "next_team_instructions", "acceptance_criteria_results", "internal_review",
)
# What a junior or mid-level member reads of a deliverable unless it asks for all of it.
CONDENSED_FIELDS = ("objective", "summary", "requirement_ids", "next_team_instructions", "known_limitations",
                    "assumptions", "dependencies")
NON_EMPTY_FIELDS = ("objective", "summary", "requirement_ids", "completed_work", "verification_results")

# The completion vocabulary of the global rules, per team state.
STAGES = {
    "PENDING": "NOT_STARTED", "ACTIVE": "IN_PROGRESS", "INTERNAL_REVIEW": "IMPLEMENTATION_COMPLETED",
    "SUBMITTED": "SUBMITTED_FOR_REVIEW", "UNDER_VALIDATION": "REVIEWING", "REVISION_REQUESTED": "REVISION_REQUIRED",
    "REVISING": "REVISION_REQUIRED", "BLOCKED": "BLOCKED", "APPROVED": "APPROVED", "COMPLETED": "APPROVED",
}

DEFAULT_LIMITS = {
    "max_revision_cycles": 3,
    "max_review_rounds": 3,
    "max_discussion_messages": 10,
    "max_clarifications": 2,
    "max_task_delegations": 3,
    "max_members_per_team": 8,
    "max_parallel_agents": 3,
    "max_activations_per_agent": 40,
    "max_agent_failures": 2,
    "agent_timeout_minutes": 30,
    "team_timeout_minutes": 480,
}
RESERVED_IDS = {"orchestrator", "user", "system"}


class MtoError(Exception):
    """A request the engine refuses. The message says why."""


class GatewayDenied(MtoError):
    """A message route the communication policy forbids."""


@dataclass(frozen=True)
class Identity:
    agent_id: str
    team: str
    role: str  # orchestrator | leader | member | user | system


ORCHESTRATOR = Identity("orchestrator", "orchestrator", "orchestrator")
USER = Identity("user", "user", "user")
SYSTEM = Identity("system", "system", "system")


def _resolve(value, base):
    path = Path(str(value).replace("${MTO_PLUGIN}", str(PLUGIN_ROOT)))
    return path if path.is_absolute() else base / path


def _read(path):
    if not path.is_file():
        raise MtoError(f"config: file not found: {path}")
    return path.read_text(encoding="utf-8")


def _inline(entity, base):
    """Replace instructions_file and skill paths with their text, in place."""
    if "instructions_file" in entity:
        text = _read(_resolve(entity.pop("instructions_file"), base))
        entity["instructions"] = "\n\n".join(t for t in (entity.get("instructions"), text) if t)
    skills = []
    for skill in entity.get("skills") or []:
        if isinstance(skill, dict) and "text" in skill:
            skills.append(skill)
            continue
        path = _resolve(skill["path"] if isinstance(skill, dict) else skill, base)
        if path.is_dir():
            path = path / "SKILL.md"
        name = path.parent.name if path.name == "SKILL.md" else path.stem
        skills.append({"name": name, "text": _read(path)})
    if skills:
        entity["skills"] = skills


# Skills every agent of every team carries.
UNIVERSAL_SKILLS = ("working-discipline", "adhd-reporting")


def _with_universal(skills):
    """Add each universal skill the list does not already hold under that name."""
    have = {s["name"] for s in skills}
    return skills + [{"name": n, "text": _read(SHARED_SKILLS / f"{n}.md")} for n in UNIVERSAL_SKILLS if n not in have]


def inline_config(config, base):
    """Expand library teams and inline every referenced file, so later edits never change a running workflow."""
    config = copy.deepcopy(config)
    base = Path(base).resolve()
    runtime = config.setdefault("runtime", {})
    runtime["workspace"] = str(_resolve(runtime.get("workspace") or ".", base).resolve())
    orchestrator = config.setdefault("orchestrator", {})
    _inline(orchestrator, base)
    orchestrator["skills"] = _with_universal(orchestrator.get("skills") or [])
    teams = []
    for entry in config.get("teams") or []:
        team = {}
        if "use" in entry:
            library = TEAM_LIBRARY / entry["use"] / "team.json"
            if not library.is_file():
                raise MtoError(f"config: no team {entry['use']!r} in the team library ({TEAM_LIBRARY})")
            team = json.loads(library.read_text(encoding="utf-8"))
            for part in [team, team.get("leader") or {}, *(team.get("members") or [])]:
                _inline(part, library.parent)
        overrides = {k: v for k, v in entry.items() if k != "use"}
        for part in [overrides, overrides.get("leader") or {}, *(overrides.get("members") or [])]:
            _inline(part, base)
        merged = {**team, **overrides}
        # A project entry adds to a library team's knowledge instead of replacing it.
        if "instructions" in team and "instructions" in overrides:
            merged["instructions"] = f"{team['instructions']}\n\n{overrides['instructions']}"
        if "skills" in team and "skills" in overrides:
            merged["skills"] = team["skills"] + overrides["skills"]
        if "leader" in team and "leader" in overrides:
            merged["leader"] = {**team["leader"], **overrides["leader"]}
        merged["skills"] = _with_universal(merged.get("skills") or [])
        teams.append(merged)
    config["teams"] = teams
    needed = list(dict.fromkeys(p for t in teams for p in t.get("plugins") or []))
    if needed:
        runtime["plugins"] = plugins.resolve(needed, runtime.get("plugin_dirs"))
    return config


LIFECYCLE = ["planning", "design", "backend", "mobile", "qa", "security", "devops", "technical_lead"]
PARALLEL_GROUPS = [["design", "backend"], ["qa", "security"]]
REQUIRED_GATES = ["qa", "security"]
TEAM_ALIASES = {"testing": "qa", "tests": "qa", "test": "qa", "tech-lead": "technical-lead", "lead": "technical-lead",
                "ui": "design", "ux": "design", "ops": "devops", "cicd": "devops", "ci-cd": "devops", "plan": "planning",
                "api": "backend", "app": "mobile", "technical-lead": "technical_lead"}


def library_teams():
    """The teams the plugin ships, in lifecycle order, with what each is for and what it depends on."""
    found = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in TEAM_LIBRARY.glob("*/team.json")}
    order = [t for t in LIFECYCLE if t in found] + sorted(set(found) - set(LIFECYCLE))
    return [{"team": t, "name": found[t].get("name", t), "depends_on": found[t].get("depends_on") or [],
             "responsibilities": found[t].get("responsibilities", "")[:160]} for t in order]


def _team_id(word, library):
    word = word.replace("_", "-")
    team = word.replace("-", "_") if word.replace("-", "_") in library else TEAM_ALIASES.get(word, word).replace("-", "_")
    return team if team in library else None


def parse_request(raw):
    """What the user typed after /organized-teams as (teams, objective, mode).

    A bracketed list picks teams and the rest is the objective; only team names also picks teams; nothing or `all`
    and any general idea, addition or update run every team in the original sequence with the text as objective.
    """
    library = [t["team"] for t in library_teams()]
    text = str(raw or "").strip()
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            raise MtoError("the team list has no closing ]")
        return parse_team_list(text[1:end]), text[end + 1:].strip(), "list"
    words = [w for w in re.split(r"[\s,]+", text.lower()) if w]
    if not words:
        return library, "", "all"
    if words[0] == "all":
        return library, text.split(None, 1)[1].strip() if len(words) > 1 else "", "all"
    if all(_team_id(w, library) for w in words):
        return parse_team_list(text), "", "list"
    return library, text, "free-text"


def parse_team_list(text):
    """'[mobile, backend qa]', 'testing, ui' or 'all' as library team ids, in the order given."""
    library = [t["team"] for t in library_teams()]
    words = [w for w in re.split(r"[\s,\[\]]+", str(text).lower()) if w]
    if words == ["all"]:
        return library
    chosen, unknown = [], []
    for word in words:
        team = _team_id(word, library)
        if team is None:
            unknown.append(word)
        elif team not in chosen:
            chosen.append(team)
    if unknown:
        raise MtoError(f"unknown team {', '.join(unknown)}; available: {', '.join(library)}")
    if not chosen:
        raise MtoError("name at least one team, for example [mobile,backend,qa], or all")
    return chosen


def config_for_teams(teams, objective="", workspace="."):
    """A workflow config for these library teams only: dependencies on teams that are not in the run are dropped."""
    wanted = {t["team"]: t["depends_on"] for t in library_teams()}
    entries = []
    for team in teams:
        kept = [d for d in wanted[team] if d in teams]
        gone = [d for d in wanted[team] if d not in teams]
        entry = {"use": team}
        if gone:
            entry["depends_on"] = kept
            entry["instructions"] = (
                f"This run does not include: {', '.join(gone)}. Their approved deliverables do not exist, so take your inputs "
                "from the repository, the project graph (`mto graph query`) and the objective. List what you assumed under "
                "`assumptions`. Do not wait for those teams and do not report issues against them.")
        entries.append(entry)
    return {"workflow": {"objective": objective}, "runtime": {"workspace": str(workspace)},
            "graph": {"enabled": True, "graph_view": "auto"}, "teams": entries,
            "parallel_groups": [g for g in PARALLEL_GROUPS if all(t in teams for t in g)],
            "required_gates": [g for g in REQUIRED_GATES if g in teams]}


def load_config(path):
    path = Path(path).resolve()
    return inline_config(json.loads(path.read_text(encoding="utf-8")), path.parent)


def _find_cycle(deps):
    state, stack = {}, []

    def visit(node):
        state[node] = "open"
        stack.append(node)
        for nxt in deps[node]:
            if state.get(nxt) == "open":
                return stack[stack.index(nxt):] + [nxt]
            if nxt not in state:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        state[node] = "done"
        return None

    for node in deps:
        if node not in state:
            found = visit(node)
            if found:
                return found
    return None


class Graph:
    """Validated workflow configuration plus dependency queries."""

    def __init__(self, config):
        self.config = config
        self.limits = {**DEFAULT_LIMITS, **config.get("limits", {})}
        teams = config.get("teams") or []
        if not teams:
            raise MtoError("config: at least one team is required")
        self.teams = {}
        seen_agents = set(RESERVED_IDS)
        for team in teams:
            tid = team.get("id")
            if not tid or tid in self.teams or tid in RESERVED_IDS:
                raise MtoError(f"config: missing, duplicate or reserved team id {tid!r}")
            leader = (team.get("leader") or {}).get("id")
            if not leader:
                raise MtoError(f"config: team {tid} has no leader id")
            gate = team.get("release_gate")
            if isinstance(gate, dict) and not all(
                    isinstance(gate.get(k), list) and all(isinstance(n, str) for n in gate[k]) and (k != "clean" or gate[k])
                    for k in DEFAULT_GATE):
                raise MtoError(f"config: team {tid} release_gate needs lists of outcome names: clean, warnings, failing")
            members = team.get("members") or []
            if len(members) > self.limits["max_members_per_team"]:
                raise MtoError(f"config: team {tid} exceeds max_members_per_team")
            for agent in [leader, *(m.get("id") for m in members)]:
                if not agent or agent in seen_agents:
                    raise MtoError(f"config: missing, duplicate or reserved agent id {agent!r}")
                seen_agents.add(agent)
            self.teams[tid] = team
        self.order_in_config = [t["id"] for t in teams]
        self.deps = {}
        for tid, team in self.teams.items():
            deps = list(team.get("depends_on") or [])
            for dep in deps:
                if dep not in self.teams:
                    raise MtoError(f"config: team {tid} depends on unknown team {dep}")
            self.deps[tid] = deps
        self._check_oversight()
        self.graph_enabled = bool((config.get("graph") or {}).get("enabled"))
        cycle = _find_cycle(self.deps)
        if cycle:
            raise MtoError("config: circular dependency " + " -> ".join(cycle))
        self.order = self._topo()
        self._check_policy(config)
        self.parallel_groups = [set(g) for g in config.get("parallel_groups") or []]
        for group in self.parallel_groups:
            unknown = group - self.teams.keys()
            if unknown:
                raise MtoError(f"config: parallel group names unknown teams {sorted(unknown)}")
            for a in group:
                for b in group:
                    if a != b and a in self.upstream(b):
                        raise MtoError(f"config: {a} and {b} are dependent and cannot run in parallel")

    def _check_policy(self, config):
        """required_gates: verification teams the project cannot release without; production_release teams follow them."""
        self.required_gates = list(config.get("required_gates") or [])
        for gate in self.required_gates:
            if gate not in self.teams:
                raise MtoError(f"config: required_gates names unknown team {gate}")
            if not gate_outcomes(self.teams[gate]):
                raise MtoError(f"config: required_gates names {gate}, which has no release_gate")
        for tid, team in self.teams.items():
            late = [g for g in self.required_gates if g != tid and g not in self.upstream(tid)]
            if team.get("production_release") and late:
                raise MtoError(f"config: production release team {tid} must come after required gates {late}: "
                               "add them to its depends_on")

    def _check_oversight(self):
        names = [t for t, team in self.teams.items() if team.get("oversight")]
        if len(names) > 1:
            raise MtoError(f"config: only one oversight team is allowed, found {names}")
        self.oversight = names[0] if names else None
        if self.oversight:
            if self.deps[self.oversight]:
                raise MtoError(f"config: oversight team {self.oversight} cannot have depends_on; it starts with the workflow")
            if any(self.oversight in deps for deps in self.deps.values()):
                raise MtoError(f"config: nothing may depend on the oversight team {self.oversight}")
            if not gate_outcomes(self.teams[self.oversight]):
                raise MtoError(f"config: oversight team {self.oversight} needs a release_gate: its decisions and outcome names")

    def _topo(self):
        done, order = set(), []
        while len(order) < len(self.teams):
            for tid in self.order_in_config:
                if tid not in done and all(d in done for d in self.deps[tid]):
                    done.add(tid)
                    order.append(tid)
                    break
        return order

    def upstream(self, tid):
        """All teams tid depends on, directly or transitively; the oversight team reviews every other team."""
        if tid == self.oversight:
            return set(self.teams) - {tid}
        out, todo = set(), list(self.deps[tid])
        while todo:
            dep = todo.pop()
            if dep not in out:
                out.add(dep)
                todo.extend(self.deps[dep])
        return out

    def dependents(self, tid):
        return [t for t in self.order if tid in self.deps[t]]

    def basis(self, tid):
        """The teams whose approved work tid must have reviewed and built on."""
        return [t for t in self.order if t != tid] if tid == self.oversight else self.deps[tid]

    def consumers(self, tid):
        """Teams that go stale when tid's approved work changes: its dependents and the oversight team."""
        extra = [self.oversight] if self.oversight and tid != self.oversight else []
        return self.dependents(tid) + extra

    def may_run_together(self, a, b):
        return self.oversight in (a, b) or any(a in g and b in g for g in self.parallel_groups)

    def leader(self, tid):
        return self.teams[tid]["leader"]["id"]

    def members(self, tid):
        return [m["id"] for m in self.teams[tid].get("members") or []]

    def criteria(self, tid):
        return [
            {"id": f"AC-{i}", "text": text}
            for i, text in enumerate(self.teams[tid].get("acceptance_criteria") or [], 1)
        ]
