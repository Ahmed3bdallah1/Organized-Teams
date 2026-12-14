"""Workflow engine: team lifecycle, deliverable versioning, issues, revisions and safeguards.

All rules here are enforced in code. Agents reach them only through the CLI, which
identifies the caller by token, so an agent cannot approve its own work, skip its
leader, or start before its upstream teams are approved.
"""
import fnmatch
import functools
import hashlib
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .gateway import Gateway
from . import graph_query, secretscan
from .graph_core import STATUSES as GRAPH_STATUSES, GraphService, graph_name
from .model import (
    CONDENSED_FIELDS, DELIVERABLE_FIELDS, IN_REVISION, NON_EMPTY_FIELDS, ORCHESTRATOR, SETTLED, SEVERITIES, STAGES,
    gate_outcomes,
    SYSTEM, SYSTEM_NOTICE, USER, Graph, GatewayDenied, MtoError,
)
from .store import dumps, now

WORKING = ("ACTIVE", "INTERNAL_REVIEW", "SUBMITTED", "UNDER_VALIDATION", "BLOCKED", *IN_REVISION)
LIVE_ISSUE = ("open", "clarification_requested", "accepted", "revalidating", "escalated")
TASK_STATES = ("todo", "in_progress", "blocked", "done")  # in_review is set by the engine, never requested
REVIEWER_LEVELS = ("senior", "lead")


def evidence_problems(evidence):
    if not isinstance(evidence, list) or not evidence:
        return ["no evidence supplied"]
    return [
        f"evidence item {i} needs non-empty 'type' and 'detail'"
        for i, item in enumerate(evidence)
        if not isinstance(item, dict) or not str(item.get("type", "")).strip()
        or not str(item.get("detail", "")).strip()
    ]


def fingerprint(targets, category, summary):
    words = re.sub(r"[^a-z0-9 ]", "", " ".join(summary.lower().split()))
    key = "|".join(sorted(targets)) + "|" + category + "|" + words
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def op(fn):
    """Run an agent-facing operation; refusals are written to the audit log, then re-raised."""
    @functools.wraps(fn)
    def wrapper(self, actor, wf, *args, **kwargs):
        try:
            return fn(self, actor, wf, *args, **kwargs)
        except MtoError as err:
            kind = "gateway_denied" if isinstance(err, GatewayDenied) else "refused"
            with self.s.tx():
                self.s.event(wf, actor.agent_id, kind, op=fn.__name__, reason=str(err))
            raise
    return wrapper


class Engine:
    def __init__(self, store):
        self.s = store
        self.gw = Gateway(store)
        self._graphs = {}

    # Lookups

    def graph(self, wf):
        if wf not in self._graphs:
            row = self.s.one("SELECT config FROM workflows WHERE id=?", (wf,))
            if not row:
                raise MtoError(f"unknown workflow {wf}")
            self._graphs[wf] = Graph(row["config"])
        return self._graphs[wf]

    def workflow(self, wf):
        row = self.s.one("SELECT * FROM workflows WHERE id=?", (wf,))
        if not row:
            raise MtoError(f"unknown workflow {wf}")
        return row

    def team(self, wf, tid):
        row = self.s.one("SELECT * FROM teams WHERE workflow_id=? AND team_id=?", (wf, tid))
        if not row:
            raise MtoError(f"unknown team {tid}")
        return row

    def _teams(self, wf):
        return {r["team_id"]: r for r in self.s.all("SELECT * FROM teams WHERE workflow_id=?", (wf,))}

    def _deliverables(self, wf, tid, statuses=None):
        rows = self.s.all(
            "SELECT * FROM deliverables WHERE workflow_id=? AND team_id=? ORDER BY version", (wf, tid))
        return [r for r in rows if statuses is None or r["status"] in statuses]

    def approved(self, wf, tid):
        rows = self._deliverables(wf, tid, ("approved",))
        return rows[-1] if rows else None

    def _issue(self, wf, iid):
        row = self.s.one("SELECT * FROM issues WHERE workflow_id=? AND issue_id=?", (wf, iid))
        if not row:
            raise MtoError(f"unknown issue {iid}")
        return row

    def _pending_issue_ids(self, wf, tid):
        """Accepted issues whose revision currently waits on team tid."""
        rows = self.s.all("SELECT * FROM issues WHERE workflow_id=? AND status='accepted'", (wf,))
        return [r["issue_id"] for r in rows if r["pending_targets"][:1] == [tid]]

    @staticmethod
    def _require(actor, role):
        if actor.role != role:
            raise MtoError(f"this command requires the {role} role (you are {actor.role})")

    # State helpers

    def _set_team(self, wf, tid, state, reason=None, **extra):
        self.s.update("teams", {"workflow_id": wf, "team_id": tid}, state=state, blocked_reason=reason, **extra)
        self.s.event(wf, "engine", "team_state", team=tid, state=state, reason=reason)

    def _set_wf_state(self, wf, state):
        if self.workflow(wf)["state"] != state:
            self.s.update("workflows", {"id": wf}, state=state)
            self.s.event(wf, "engine", "workflow_state", state=state)

    def _team_brief(self, wf, tid):
        graph = self.graph(wf)
        team = graph.teams[tid]
        return {
            "team": tid, "name": team.get("name", tid),
            "responsibilities": team.get("responsibilities", ""),
            "depends_on": graph.deps[tid], "acceptance_criteria": graph.criteria(tid),
            "leader": graph.leader(tid),
            "members": [{"id": m["id"], "specialty": m.get("specialty", "")} for m in team.get("members") or []],
        }

    def _escalate(self, wf, reason, team=None, issue=None, details=None, tell_orchestrator=True):
        eid = self.s.next_id(wf, "escalation", "ESC")
        self.s.insert("escalations", workflow_id=wf, escalation_id=eid, reason=reason, team_id=team,
                      issue_id=issue, details=details or {}, status="open", created_at=now())
        context = {"kind": "escalation", "escalation_id": eid, "reason": reason, "team": team,
                   "issue": issue, "details": details or {}}
        if tell_orchestrator:
            self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, "BLOCKER", priority="critical", context=context,
                            action="AWAIT_HUMAN_DECISION")
        choices = "acknowledge|abort" if reason == "critical_finding" else "retry|dismiss|abort"
        self.gw.deliver(wf, SYSTEM, USER, "BLOCKER", priority="critical", context=context,
                        action=f"Decide with: mto resolve {eid} --action {choices}")
        self.s.event(wf, "engine", "escalated", escalation=eid, reason=reason, team=team, issue=issue)
        return eid

    # Workflow lifecycle

    def create_workflow(self, config, objective=None, workflow_id=None):
        graph = Graph(config)
        objective = objective or (config.get("workflow") or {}).get("objective") or ""
        if not objective.strip():
            raise MtoError("an objective is required")
        wf = workflow_id or "wf-" + uuid.uuid4().hex[:8]
        with self.s.tx():
            self.s.insert("workflows", id=wf, objective=objective, state="INITIALIZING", config=config,
                          created_at=now(), updated_at=now())
            self._graphs[wf] = graph
            self.s.event(wf, "user", "workflow_created", objective=objective)
            orch = config.get("orchestrator") or {}
            self.s.insert("agents", workflow_id=wf, agent_id="orchestrator", team_id="orchestrator",
                          role="orchestrator", specialty="Main Orchestrator", model=orch.get("model"))
            for tid in graph.order:
                team = graph.teams[tid]
                self.s.insert("teams", workflow_id=wf, team_id=tid, state="PENDING",
                              leader_id=graph.leader(tid), updated_at=now())
                leader = team["leader"]
                self.s.insert("agents", workflow_id=wf, agent_id=leader["id"], team_id=tid, role="leader",
                              specialty=leader.get("specialty") or f"{team.get('name', tid)} team leader",
                              model=leader.get("model") or team.get("model"))
                for member in team.get("members") or []:
                    self.s.insert("agents", workflow_id=wf, agent_id=member["id"], team_id=tid, role="member",
                                  specialty=member.get("specialty", ""),
                                  model=member.get("model") or team.get("model"))
            self._set_wf_state(wf, "PLANNING")
            self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, SYSTEM_NOTICE, context={
                "kind": "workflow_started", "objective": objective,
                "teams": [self._team_brief(wf, t) for t in graph.order],
                "execution_order": graph.order,
                "parallel_groups": [sorted(g) for g in graph.parallel_groups],
            }, action="PLAN: write per-team instructions, then run `mto plan --file plan.json`")
        if self.graph_service(wf):
            self.graph_service(wf).init()
        return wf

    # Project graph

    def graph_service(self, wf):
        """The persistent project graph for this workflow, or None when graphs are not enabled."""
        graph = self.graph(wf)
        if not graph.graph_enabled:
            return None
        teams = {t: {"paths": spec.get("graph_paths") or []} for t, spec in graph.teams.items()}
        plan_team = next((t for t, spec in graph.teams.items() if spec.get("produces_plan")), "planning")
        return GraphService((graph.config.get("runtime") or {}).get("workspace") or ".", teams, plan_team=plan_team,
                            graph_view=(graph.config.get("graph") or {}).get("graph_view", "off"))

    def _graph(self, wf):
        svc = self.graph_service(wf)
        if svc is None:
            raise MtoError("graphs are not enabled for this workflow (set graph.enabled in the config)")
        return svc

    @op
    def graph_status(self, actor, wf):
        member = actor.role in ("leader", "member")
        return self._graph(wf).status(actor.team if member else None)

    @op
    def graph_update(self, actor, wf, task_id=None, paths=None, everything=False):
        """Bring the graphs up to date with the files in the caller's scope: a team's own, or all for the orchestrator."""
        member = actor.role in ("leader", "member")
        if everything and member:
            raise MtoError("only the orchestrator or the human operator update every team's graph")
        report = self._graph(wf).update(team=actor.team if member else None, paths=paths or None, task_id=task_id)
        self.s.event(wf, actor.agent_id, "graph_updated", status=report["status"], task=task_id)
        if report.get("impacted_teams"):
            self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, SYSTEM_NOTICE,
                            context={"kind": "graph_impact", "updated_by": report.get("team") or actor.agent_id,
                                     "task_id": task_id, "impacted_teams": report["impacted_teams"],
                                     "changed": report["affected_nodes"]},
                            action="Check the impact (`mto graph impact <node>`), then assign the affected teams their "
                                   "work through `mto request-revision` or TEAM_STATUS. Nobody edits another team's files.")
        return report

    @op
    def graph_query(self, actor, wf, op, project=False, **kw):
        """Focused questions over the caller's team graph, or the project graph for the orchestrator or `project`."""
        asks = {"search": graph_query.search, "explain": graph_query.explain, "path": graph_query.path,
                "callers": graph_query.callers, "impact": graph_query.impact, "communities": graph_query.communities}
        if op not in asks:
            raise MtoError(f"graph query must be one of {sorted(asks)}")
        team = actor.team if actor.role in ("leader", "member") and not project else None
        try:
            return asks[op](self._graph(wf), team=team, **kw)
        except FileNotFoundError as exc:
            raise MtoError(str(exc)) from exc

    def graph_brief(self, wf, agent):
        """Two or three lines for the start of an activation: the graph's state and what to do first."""
        svc = self.graph_service(wf)
        if svc is None:
            return ""
        team = agent["team_id"] if agent["role"] != "orchestrator" else None
        status = svc.status(team)
        head = f"Graph {status['state']}"
        if status.get("graph_version"):
            head += f" ({status['graph']} v{status['graph_version']}, project v{status['project_graph_version']})"
        lines = [head + "."]
        stale = [r for names in (status.get("stale") or {}).values() for r in names]
        if status["state"] == "STALE":
            lines.append(f"{len(stale)} file(s) changed since: {', '.join(stale[:3])}. Run `mto graph update` before you hand off.")
        elif status["state"] in ("INVALID", "MISSING"):
            lines.append("Do not trust it: " + "; ".join(status.get("problems") or ["not initialised"]) + ". Tell the orchestrator.")
        lines.append("Start with `mto graph query \"<what you need>\"`, then read only the files it names. Read source before "
                     "you change it. Never read graph.json whole.")
        return "\n".join(lines)

    def _graph_problems(self, wf, tid, content):
        """The deliverable's graph_update report must be one of the known statuses and true when it claims success."""
        svc = self.graph_service(wf)
        if svc is None:
            return []
        report = content.get("graph_update")
        if not isinstance(report, dict):
            return ["graph_update is required: run `mto graph update`, then report "
                    "{\"status\": <one of the graph statuses>, \"reason\": <why, unless synchronized>}"]
        status = report.get("status")
        if status not in GRAPH_STATUSES:
            return [f"graph_update.status must be one of {GRAPH_STATUSES}"]
        if status in ("UP_TO_DATE", "INCREMENTAL_UPDATE_COMPLETED"):
            now_ = svc.status(tid)
            if now_["state"] != "CURRENT":
                names = [r for v in (now_.get("stale") or {}).values() for r in v]
                return [f"graph_update reports {status} but the graph is {now_['state']}"
                        + (f" ({', '.join(names[:5])})" if names else "") + "; run `mto graph update`"]
            return []
        return [] if str(report.get("reason") or "").strip() else [f"graph_update {status} needs a reason"]

    def _graph_record(self, wf, tid, iid, severity, category, summary, details, refs):
        """A reported defect or security finding becomes a node linked to its requirement and component."""
        svc = self.graph_service(wf)
        if svc is None or not svc.exists():
            return
        try:
            finding = graph_name(tid) == "security"
            raw = details.get("requirement_ids") or details.get("requirement_id") or ""
            ids = re.split(r"[,\s]+", raw) if isinstance(raw, str) else [str(r) for r in raw]
            links = [("violates_requirement", f"req:{r}") for r in ids if r]
            component = svc.find_node(str(details.get("component") or ""))
            if component:
                links.append(("affects", component))
            svc.add_record(f"{'finding' if finding else 'defect'}:{iid}", "security_finding" if finding else "defect",
                           summary[:160], owner_team=tid, links=links, status="open",
                           attrs={"severity": severity, "category": category, "targets": [r["team"] for r in refs]})
        except Exception as exc:  # noqa: BLE001
            self.s.event(wf, "engine", "graph_sync_failed", issue=iid, error=str(exc)[:200])

    def _graph_issue_status(self, wf, iid, status):
        svc = self.graph_service(wf)
        if svc and svc.exists():
            for prefix in ("defect", "finding"):
                svc.set_status(f"{prefix}:{iid}", status)

    def _graph_after_approval(self, wf, tid, d):
        """An approved plan is stored as a plan version; an approved team's test results become graph nodes."""
        svc = self.graph_service(wf)
        if svc is None or not svc.exists():
            return
        try:
            content = d["content"]
            if self.graph(wf).teams[tid].get("produces_plan"):
                text = next((((self._artifact_dir(d["deliverable_id"], d["version"]) / a["path"]).read_text(
                    encoding="utf-8", errors="replace")) for a in d["artifacts"]
                    if "plan" in a["path"].lower() and a["path"].lower().endswith(".md")), None)
                svc.persist_plan(content, plan_text=text, deliverable={"id": d["deliverable_id"], "version": d["version"]})
            runs = [{"id": f"run:{tid}:v{d['version']}:{n}", "kind": "test_run", "label": str(r.get("check"))[:160],
                     "owner_team": tid, "links": [], "status": str(r.get("result"))[:40], "source": "engine",
                     "attrs": {"command": r.get("command")}}
                    for n, r in enumerate(content.get("verification_results") or [], 1) if isinstance(r, dict)]
            if runs:
                svc.put_records(runs)
        except Exception as exc:  # noqa: BLE001
            self.s.event(wf, "engine", "graph_sync_failed", team=tid, error=str(exc)[:200])

    @op
    def plan(self, actor, wf, assignments):
        self._require(actor, "orchestrator")
        graph = self.graph(wf)
        unknown = set(assignments) - graph.teams.keys()
        if unknown:
            raise MtoError(f"plan names unknown teams {sorted(unknown)}")
        with self.s.tx():
            if self.workflow(wf)["state"] != "PLANNING":
                raise MtoError("the plan can only be set while the workflow is PLANNING")
            for tid in graph.order:
                self.s.update("teams", {"workflow_id": wf, "team_id": tid},
                              assignment={"instructions": assignments.get(tid, "")})
            self.s.event(wf, actor.agent_id, "plan_accepted", teams=sorted(assignments))
            self._set_wf_state(wf, "RUNNING")
            self._reconcile(wf)

    @op
    def assign(self, actor, wf, tid, instructions):
        self._require(actor, "orchestrator")
        with self.s.tx():
            if self.team(wf, tid)["state"] != "PENDING":
                raise MtoError(f"{tid} is already active; send a TEAM_STATUS message instead")
            self.s.update("teams", {"workflow_id": wf, "team_id": tid},
                          assignment={**(self.team(wf, tid)["assignment"] or {}), "instructions": instructions})
            self.s.event(wf, actor.agent_id, "assignment_updated", team=tid)

    def _activate(self, wf, tid):
        team = self.team(wf, tid)
        graph = self.graph(wf)
        upstream = []
        for dep in graph.deps[tid]:
            d = self.approved(wf, dep)
            upstream.append({"team": dep, "deliverable_id": d["deliverable_id"], "version": d["version"],
                             "content": d["content"], "artifacts": d["artifacts"]})
        self._set_team(wf, tid, "ACTIVE", activated_at=now())
        self.gw.deliver(
            wf, ORCHESTRATOR, self.gw.resolve(wf, tid), "TEAM_ASSIGNMENT", op=True, priority="high",
            context={
                "workflow_objective": self.workflow(wf)["objective"],
                "team": self._team_brief(wf, tid),
                "instructions": (team["assignment"] or {}).get("instructions", ""),
                "allocated_agents": (team["assignment"] or {}).get("agents"),
                "upstream_deliverables": upstream,
                "downstream_teams": graph.dependents(tid),
                "required_deliverable_fields": list(DELIVERABLE_FIELDS),
                "limits": {k: graph.limits[k] for k in ("max_review_rounds", "max_revision_cycles")},
            },
            action=("Wait for review_requested notices: review each submitted deliverable (mto technical-review), "
                    "allocate the other teams' agents (mto allocate), and submit the final assessment last."
                    if tid == graph.oversight else
                    "Review each upstream deliverable (mto review-upstream), plan, delegate, deliver."),
        )

    def _reconcile(self, wf):
        """Re-derive blocking, revalidation notices, activations and the workflow state."""
        graph = self.graph(wf)
        teams = self._teams(wf)

        def settled(t):
            return teams[t]["state"] in SETTLED and not self._failed_gate(wf, graph, t)

        for tid in graph.order:
            row = teams[tid]
            ups_ok = all(settled(u) for u in graph.deps[tid])
            if row["state"] in ("ACTIVE", "INTERNAL_REVIEW") and not ups_ok:
                self._set_team(wf, tid, "BLOCKED", "upstream")
                row.update(state="BLOCKED", blocked_reason="upstream")
            elif row["state"] == "BLOCKED" and row["blocked_reason"] == "upstream" and ups_ok:
                self._set_team(wf, tid, "ACTIVE")
                row.update(state="ACTIVE", blocked_reason=None)
            if ups_ok and row["state"] != "PENDING" and not (row["blocked_reason"] or "").startswith("issue:"):
                self._notify_revalidation(wf, row)

        for tid in graph.order:
            row = teams[tid]
            if row["state"] != "PENDING" or row["assignment"] is None:
                continue
            if not all(settled(u) for u in graph.deps[tid]):
                continue
            active = [t for t in graph.order if teams[t]["state"] in WORKING]
            if all(graph.may_run_together(tid, other) for other in active):
                self._activate(wf, tid)
                row["state"] = "ACTIVE"

        wfrow = self.workflow(wf)
        if wfrow["state"] in ("PLANNING", "COMPLETED", "FAILED"):
            return
        live_issues = self.s.all(
            "SELECT status FROM issues WHERE workflow_id=? AND status IN (?,?,?,?,?)", (wf, *LIVE_ISSUE))
        open_esc = self.s.one(
            "SELECT COUNT(*) AS n FROM escalations WHERE workflow_id=? AND status='open'", (wf,))["n"]
        teams = self._teams(wf)
        states = [r["state"] for r in teams.values()]
        issue_states = [r["status"] for r in live_issues]
        if open_esc:
            state = "BLOCKED"
        elif any(s in IN_REVISION for s in states) or "accepted" in issue_states:
            state = "REVISION_PENDING"
        elif any(r["revalidation"] for r in teams.values()) or "revalidating" in issue_states:
            state = "REVALIDATING"
        elif any(s in ("SUBMITTED", "UNDER_VALIDATION") for s in states) or issue_states:
            state = "REVIEWING"
        elif any(s in ("ACTIVE", "INTERNAL_REVIEW", "BLOCKED") for s in states):
            state = "WAITING_FOR_TEAM"
        elif failed := [t for t in graph.order if self._failed_gate(wf, graph, t)]:
            state = "BLOCKED"
            if wfrow["state"] != "BLOCKED":
                held = [t for t in graph.order if teams[t]["state"] == "PENDING"
                        and any(self._failed_gate(wf, graph, u) for u in graph.deps[t])]
                gate = next(u for u in graph.deps[held[0]] if self._failed_gate(wf, graph, u)) if held else failed[0]
                outcome = self.approved(wf, gate)["content"]["outcome"]
                consequence = (f"{', '.join(held)} cannot start while {gate}'s outcome is {outcome}." if held else
                               f"{gate}'s outcome is {outcome}, so the workflow cannot finish.")
                self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, SYSTEM_NOTICE,
                                context={"kind": "release_gate_failed", "team": gate, "outcome": outcome,
                                         "held_teams": held},
                                action=f"{consequence} Read its report: reopen the responsible teams with "
                                       "`mto request-revision`, or send the user a BLOCKER if the cause is the "
                                       "environment.")
        else:
            state = "RUNNING"
            if not wfrow["finalize_notified"]:
                self.s.update("workflows", {"id": wf}, finalize_notified=1)
                self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, SYSTEM_NOTICE,
                                context={"kind": "ready_to_finalize"},
                                action="Compare all approved deliverables, then run `mto finalize`.")
        if state != "RUNNING" and wfrow["finalize_notified"]:
            self.s.update("workflows", {"id": wf}, finalize_notified=0)
        self._set_wf_state(wf, state)

    def _failed_gate(self, wf, graph, tid):
        """A release-gate team whose approved outcome is FAIL or BLOCKED does not clear its dependents."""
        gate = gate_outcomes(graph.teams[tid])
        approved = self.approved(wf, tid) if gate else None
        return bool(approved) and approved["content"].get("outcome") in gate["failing"]

    def _held_by(self, wf, tid):
        graph = self.graph(wf)
        gates = [u for u in graph.deps[tid] if self._failed_gate(wf, graph, u)]
        return ", ".join(f"{u} outcome {self.approved(wf, u)['content']['outcome']}" for u in gates) or None

    def _notify_revalidation(self, wf, row):
        entries = row["revalidation"]
        if not any(not e["notified"] for e in entries):
            return
        for entry in entries:
            if entry["notified"]:
                continue
            d = self.approved(wf, entry["team"])
            if not d or d["version"] != entry["version"]:
                continue
            self.gw.deliver(
                wf, ORCHESTRATOR, self.gw.resolve(wf, row["team_id"]), "HANDOFF", op=True, priority="high",
                deliverable_id=d["deliverable_id"], version=d["version"],
                context={"kind": "revalidation", "upstream_team": entry["team"], "content": d["content"],
                         "artifacts": d["artifacts"],
                         "revision_reason": d["revision_reason"], "changed_sections": d["changed_sections"]},
                action=(f"REVALIDATE: re-check your work against {entry['team']} v{d['version']}, then run "
                        f"`mto review-upstream --team {entry['team']} --version {d['version']}`"),
            )
            entry["notified"] = True
        self.s.update("teams", {"workflow_id": wf, "team_id": row["team_id"]}, revalidation=entries)

    # Messaging, tasks and shared team context

    @op
    def send(self, actor, wf, to, mtype, context=None, evidence=None, task_id=None,
             priority="normal", action=None):
        with self.s.tx():
            recipient = self.gw.resolve(wf, to)
            if (mtype in ("QUESTION", "ANSWER", "FINDING", "NOTE", "REVIEW_REQUEST", "REVIEW_RESULT")
                    and actor.role in ("leader", "member") and recipient.team == actor.team):
                self._limit_discussion(wf, actor.agent_id, recipient.agent_id, task_id)
            return self.gw.deliver(wf, actor, recipient, mtype, task_id=task_id,
                                   priority=priority, context=context, evidence=evidence, action=action)

    def _limit_discussion(self, wf, a, b, task_id):
        """Two agents get max_discussion_messages per thread (their pair and task); then it goes to the leader."""
        limit = self.graph(wf).limits["max_discussion_messages"]
        kinds = ("QUESTION", "ANSWER", "FINDING", "NOTE", "REVIEW_REQUEST", "REVIEW_RESULT")
        used = self.s.one(
            f"SELECT COUNT(*) AS n FROM messages WHERE workflow_id=? AND message_type IN ({','.join('?' * len(kinds))}) "
            "AND ((sender_agent=? AND recipient_agent=?) OR (sender_agent=? AND recipient_agent=?)) AND task_id IS ?",
            (wf, *kinds, a, b, b, a, task_id))["n"]
        if used >= limit:
            raise MtoError(f"discussion limit reached: {a} and {b} have exchanged {used} messages"
                           + (f" about {task_id}" if task_id else "") + ". Stop here: settle it with evidence "
                           "(tests, measurements, specs), or send your leader a BLOCKER stating the disagreement "
                           "and both positions.")

    @op
    def inbox(self, actor, wf, peek=False, recent=0):
        with self.s.tx():
            return self.gw.inbox(wf, actor, peek, recent)

    def _require_team_agent(self, actor):
        if actor.role not in ("leader", "member"):
            raise MtoError("team tasks and context are only visible to the team's own agents")

    def _level(self, wf, tid, agent_id):
        graph = self.graph(wf)
        if agent_id == graph.leader(tid):
            return "lead"
        member = next((m for m in graph.teams[tid].get("members") or [] if m["id"] == agent_id), {})
        return member.get("level", "mid")

    def _check_reviewer(self, wf, tid, owner, reviewer):
        """A junior's task is reviewed by a senior member or the leader; nobody reviews their own task."""
        junior = self._level(wf, tid, owner) == "junior"
        if reviewer is None:
            if junior:
                raise MtoError(f"{owner} is junior; the task needs a reviewer (a senior member or the leader)")
            return
        if reviewer == owner:
            raise MtoError(f"{owner} cannot review their own task")
        if reviewer not in [self.graph(wf).leader(tid), *self.graph(wf).members(tid)]:
            raise MtoError(f"reviewer {reviewer} is not in team {tid}")
        if junior and self._level(wf, tid, reviewer) not in REVIEWER_LEVELS:
            raise MtoError(f"a junior's task is reviewed by a senior member or the leader, not {reviewer}")

    @op
    def task_add(self, actor, wf, title, owner, description="", reviewer=None, paths=None, because=None):
        self._require(actor, "leader")
        with self.s.tx():
            team = self.team(wf, actor.team)
            if team["state"] not in ("ACTIVE", "BLOCKED", *IN_REVISION):
                raise MtoError(f"cannot add tasks while the team is {team['state']}")
            graph = self.graph(wf)
            if actor.team != graph.oversight:  # it works from the start, before there is anything to review
                _, problems = self._based_on(wf, actor.team, require_settled=False)
                if problems:
                    raise MtoError("review upstream deliverables first: " + "; ".join(problems))
            owner_row = self.s.one("SELECT team_id FROM agents WHERE workflow_id=? AND agent_id=?", (wf, owner))
            if not owner_row or owner_row["team_id"] != actor.team:
                raise MtoError(f"task owner {owner} is not in team {actor.team}")
            allocated = (team["assignment"] or {}).get("agents")
            if allocated is not None and owner != graph.leader(actor.team) and owner not in allocated:
                raise MtoError(f"{owner} is not allocated to {actor.team} (allocated: {', '.join(allocated) or 'none'}); "
                               "ask the orchestrator to request an allocation change from the technical lead")
            self._check_reviewer(wf, actor.team, owner, reviewer)
            paths = [p for p in (paths or []) if str(p).strip()]
            self._claim_conflicts(wf, owner, paths)
            wording = " ".join(title.lower().split())
            for open_task in self.s.all("SELECT task_id, title FROM tasks WHERE workflow_id=? AND team_id=? "
                                        "AND status!='done'", (wf, actor.team)):
                if " ".join(open_task["title"].lower().split()) == wording:
                    raise MtoError(f"duplicate of {open_task['task_id']}: update that task instead of adding another")
            affected = self._affected_agents(wf, actor.team) if team["state"] in IN_REVISION else None
            outside = affected is not None and owner not in (*affected, graph.leader(actor.team))
            if outside and not (because or "").strip():
                raise MtoError(f"{owner} is not affected by this revision (affected: {', '.join(sorted(affected))}). "
                               "Wake only the affected agents, or pass --because with the reason this agent is needed")
            if team["state"] == "REVISION_REQUESTED":
                self._set_team(wf, actor.team, "REVISING")
            tid = self.s.next_id(wf, "task", "T")
            self.s.insert("tasks", workflow_id=wf, task_id=tid, team_id=actor.team, title=title,
                          description=description, owner=owner, reviewer=reviewer, status="todo",
                          paths=paths, created_by=actor.agent_id,
                          created_at=now(), updated_at=now())
            if outside:
                self.s.event(wf, actor.agent_id, "task_added_outside_affected", task=tid, owner=owner, because=because)
            self.s.event(wf, actor.agent_id, "task_added", task=tid, owner=owner)
            if owner != actor.agent_id:
                self.gw.deliver(wf, actor, self.gw.resolve(wf, owner), "TASK_UPDATE", task_id=tid,
                                context={"title": title, "description": description}, action="START_TASK")
            self._reconcile(wf)
            return tid

    def _task(self, wf, actor, task_id):
        task = self.s.one("SELECT * FROM tasks WHERE workflow_id=? AND task_id=?", (wf, task_id))
        if not task or task["team_id"] != actor.team:
            raise MtoError(f"unknown task {task_id} in team {actor.team}")
        return task

    @op
    def task_update(self, actor, wf, task_id, status, note=""):
        self._require_team_agent(actor)
        if status not in TASK_STATES:
            raise MtoError(f"status must be one of {TASK_STATES}")
        with self.s.tx():
            task = self._task(wf, actor, task_id)
            leader = self.graph(wf).leader(actor.team)
            reviewing = actor.agent_id == task["reviewer"] and actor.agent_id != leader
            if actor.agent_id not in (task["owner"], leader) and not reviewing:
                raise MtoError(f"{task_id} is owned by {task['owner']}; "
                               "only the owner, its reviewer or the leader can update it")
            if reviewing and (task["status"] != "in_review" or status not in ("done", "in_progress")):
                raise MtoError(f"as reviewer you approve (done) or send back (in_progress) {task_id} "
                               "only while it is in review")
            if reviewing and status == "in_progress":
                self._limit_discussion(wf, actor.agent_id, task["owner"], task_id)
            if status == "done" and task["reviewer"] and actor.agent_id == task["owner"] != leader:
                status = "in_review"
            notes = task["notes"] + ([{"by": actor.agent_id, "at": now(), "note": note}] if note else [])
            reviewed_by = actor.agent_id if status == "done" and actor.agent_id != task["owner"] else None
            self.s.update("tasks", {"workflow_id": wf, "task_id": task_id}, status=status, notes=notes,
                          reviewed_by=reviewed_by)
            self.s.event(wf, actor.agent_id, "task_updated", task=task_id, status=status)
            if status == "in_review":
                self.gw.deliver(wf, actor, self.gw.resolve(wf, task["reviewer"]), "REVIEW_REQUEST",
                                task_id=task_id, context={"title": task["title"], "note": note})
            elif reviewing and status == "in_progress":
                self.gw.deliver(wf, actor, self.gw.resolve(wf, task["owner"]), "REVIEW_RESULT", task_id=task_id,
                                context={"title": task["title"], "verdict": "changes_requested", "note": note})
            elif actor.role == "member" and status in ("done", "blocked"):
                self.gw.deliver(wf, actor, self.gw.resolve(wf, actor.team), "TASK_UPDATE", task_id=task_id,
                                context={"title": task["title"], "status": status, "note": note})

    def _claim_conflicts(self, wf, owner, paths, skip=None):
        """One agent per file at a time: a path another agent's open task claims cannot be claimed again."""
        def overlap(a, b):
            a, b = a.replace("\\", "/").removeprefix("./"), b.replace("\\", "/").removeprefix("./")
            return fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a)
        for other in self.s.all("SELECT task_id, team_id, owner, paths FROM tasks WHERE workflow_id=? "
                                "AND status!='done'", (wf,)):
            if other["task_id"] == skip or other["owner"] == owner:
                continue
            for mine in paths or []:
                for theirs in other["paths"] or []:
                    if overlap(mine, theirs):
                        raise MtoError(f"paths overlap with {other['task_id']} (owned by {other['owner']} in "
                                       f"{other['team_id']}): {mine} and {theirs}. Wait until it is done, or split the "
                                       "work so each file has one owner at a time.")

    def _responsible(self, wf, issue, tid, deliverable):
        """The agents a revision names: those listed, or the contributors of the affected sections."""
        graph = self.graph(wf)
        responsible = [a for a in issue["responsible"] if a in [graph.leader(tid), *graph.members(tid)]]
        contributors = deliverable["content"].get("contributors") or {}
        if not responsible and issue["sections"] and isinstance(contributors, dict):
            responsible = sorted({a for s in issue["sections"] for a in contributors.get(s, [])})
        return responsible

    def _affected_agents(self, wf, tid):
        """Agents the open revision names, or None when any open revision names nobody (then nobody is excluded)."""
        deliverable = self.approved(wf, tid) or self._deliverables(wf, tid)[-1]
        affected = set()
        for issue in self.s.all("SELECT * FROM issues WHERE workflow_id=? AND status='accepted'", (wf,)):
            if issue["pending_targets"][:1] != [tid]:
                continue
            named = self._responsible(wf, issue, tid, deliverable)
            if not named:
                return None
            affected |= set(named)
        return affected or None

    @op
    def task_reassign(self, actor, wf, task_id, owner):
        self._require(actor, "leader")
        with self.s.tx():
            task = self._task(wf, actor, task_id)
            limit = self.graph(wf).limits["max_task_delegations"]
            if task["delegations"] >= limit:
                raise MtoError(f"{task_id} was already delegated {limit} times; resolve it or escalate")
            if owner not in [self.graph(wf).leader(actor.team), *self.graph(wf).members(actor.team)]:
                raise MtoError(f"{owner} is not in team {actor.team}")
            self._check_reviewer(wf, actor.team, owner, task["reviewer"])
            self._claim_conflicts(wf, owner, task["paths"], skip=task_id)
            self.s.update("tasks", {"workflow_id": wf, "task_id": task_id}, owner=owner,
                          delegations=task["delegations"] + 1, status="todo", reviewed_by=None)
            self.s.event(wf, actor.agent_id, "task_reassigned", task=task_id, owner=owner)
            if owner != actor.agent_id:
                self.gw.deliver(wf, actor, self.gw.resolve(wf, owner), "TASK_UPDATE", task_id=task_id,
                                context={"title": task["title"], "reassigned": True}, action="START_TASK")

    @op
    def task_list(self, actor, wf):
        self._require_team_agent(actor)
        return self.s.all("SELECT task_id, title, owner, reviewer, status, delegations, notes FROM tasks "
                          "WHERE workflow_id=? AND team_id=? ORDER BY created_at", (wf, actor.team))

    @op
    def context_add(self, actor, wf, key, value):
        self._require_team_agent(actor)
        with self.s.tx():
            self.s.insert("team_context", workflow_id=wf, team_id=actor.team, key=key, value=value,
                          author=actor.agent_id, at=now())

    @op
    def context_show(self, actor, wf):
        self._require_team_agent(actor)
        rows = self.s.all("SELECT key, value, author, at FROM team_context WHERE workflow_id=? AND team_id=? "
                          "ORDER BY seq", (wf, actor.team))
        return {r["key"]: r for r in rows}

    @op
    def propose(self, actor, wf, topic, content):
        self._require_team_agent(actor)
        with self.s.tx():
            self.s.run("INSERT OR REPLACE INTO proposals VALUES(?,?,?,?,?,?)",
                       (wf, actor.team, topic, actor.agent_id, content, now()))

    @op
    def proposals(self, actor, wf, topic):
        """Sealed proposals: a member sees teammates' proposals only after filing its own."""
        self._require_team_agent(actor)
        rows = self.s.all("SELECT agent_id, content, at FROM proposals WHERE workflow_id=? AND team_id=? "
                          "AND topic=?", (wf, actor.team, topic))
        if actor.role == "member" and actor.agent_id not in {r["agent_id"] for r in rows}:
            raise MtoError("file your own proposal first (mto propose) to keep the analysis independent")
        return rows

    # Upstream review and deliverables

    def _based_on(self, wf, tid, require_settled=True):
        """Upstream versions this team builds on, plus what blocks using them."""
        based_on, problems = {}, []
        for dep in self.graph(wf).basis(tid):
            current = self.approved(wf, dep)
            if not current:
                problems.append(f"upstream {dep} has no approved deliverable")
                continue
            if require_settled and self.team(wf, dep)["state"] not in SETTLED:
                problems.append(f"upstream {dep} is {self.team(wf, dep)['state']}, not approved")
            review = self.s.one("SELECT accepted FROM upstream_reviews WHERE workflow_id=? AND team_id=? "
                                "AND upstream_team=? AND version=?", (wf, tid, dep, current["version"]))
            if not review:
                problems.append(f"upstream {dep} v{current['version']} not reviewed (mto review-upstream)")
            elif not review["accepted"]:
                problems.append(f"upstream {dep} v{current['version']} was not accepted; report an issue")
            based_on[dep] = current["version"]
        return based_on, problems

    @op
    def technical_review(self, actor, wf, team, version, decision, notes, details, reasons=()):
        """The oversight team's decision on one submitted deliverable version; the orchestrator still approves."""
        self._require(actor, "leader")
        graph = self.graph(wf)
        if actor.team != graph.oversight:
            raise MtoError("only the leader of the oversight team records a technical review")
        if team == actor.team or team not in graph.teams:
            raise MtoError(f"a technical review covers the deliverable of another team, not {team}")
        gate = gate_outcomes(graph.teams[actor.team])
        names = [n for group in gate.values() for n in group]
        if decision not in names:
            raise MtoError(f"decision must be one of {tuple(names)}")
        if not notes.strip():
            raise MtoError("a technical review needs notes on what you checked")
        reasons = [r for r in reasons if r.strip()]
        if decision in gate["failing"] and not reasons:
            raise MtoError(f"{decision} needs at least one reason the owning team can act on")
        details = details or {}
        dimensions = graph.teams[actor.team].get("review_dimensions") or []
        missing = [k for k in dimensions if not str(details.get(k) or "").strip()]
        if missing:
            raise MtoError("details must state what you found for: " + ", ".join(missing))
        if graph.teams[actor.team].get("secret_scan"):
            leaks = self._secret_problems({"notes": notes, "reasons": reasons, "details": details}, [], "review")
            if leaks:
                raise MtoError("review refused:\n- " + "\n- ".join(leaks))
        with self.s.tx():
            row = self.team(wf, team)
            if row["state"] not in ("SUBMITTED", "UNDER_VALIDATION"):
                raise MtoError(f"{team} has nothing submitted (state {row['state']})")
            current = self._deliverables(wf, team)[-1]
            if current["version"] != version:
                raise MtoError(f"the submitted version of {team} is version {current['version']}, not {version}")
            waiting = [t for t in graph.order if t != actor.team and self.team(wf, t)["state"] == "PENDING"
                       and "agents" not in (self.team(wf, t)["assignment"] or {})]
            if waiting:
                raise MtoError("allocate agents first (mto allocate) for the teams that have not started: "
                               + ", ".join(waiting))
            self.s.run("INSERT OR REPLACE INTO technical_reviews VALUES(?,?,?,?,?,?,?,?,?)",
                       (wf, team, version, decision, notes, reasons, details, actor.agent_id, now()))
            self.s.event(wf, actor.agent_id, "technical_review", team=team, version=version, decision=decision)
            cleared = decision in gate["clean"] + gate["warnings"]
            self.gw.deliver(
                wf, actor, ORCHESTRATOR, "TEAM_STATUS", op=True, priority="high",
                deliverable_id=current["deliverable_id"], version=version,
                context={"kind": "technical_review", "team": team, "version": version, "decision": decision,
                         "notes": notes, "reasons": reasons, "details": details},
                action=(f"Cleared: validate {team} v{version} yourself, then `mto approve --team {team}`." if cleared
                        else f"{decision}: approval is refused; `mto reject --team {team}` with these reasons."))

    @op
    def allocate(self, actor, wf, team, agents, reason):
        """The oversight team sets which agents of another team its leader may give work to."""
        self._require(actor, "leader")
        graph = self.graph(wf)
        if actor.team != graph.oversight:
            raise MtoError("only the leader of the oversight team allocates agents")
        if team == actor.team or team not in graph.teams:
            raise MtoError(f"an allocation covers another team, not {team}")
        if not reason.strip():
            raise MtoError("an allocation needs a reason: why these agents for this scope")
        agents = list(dict.fromkeys(agents))
        outside = [a for a in agents if a not in graph.members(team)]
        if outside:
            raise MtoError(f"{', '.join(outside)} are not members of {team} (members: {', '.join(graph.members(team))})")
        with self.s.tx():
            assignment = {**(self.team(wf, team)["assignment"] or {}), "agents": agents}
            self.s.update("teams", {"workflow_id": wf, "team_id": team}, assignment=assignment)
            self.s.event(wf, actor.agent_id, "agents_allocated", team=team, agents=agents, reason=reason)
            self.gw.deliver(wf, actor, ORCHESTRATOR, "TEAM_STATUS", op=True,
                            context={"kind": "allocation", "team": team, "agents": agents, "reason": reason},
                            action=f"If {team} is already active, relay this with `mto send --to {team} "
                                   "--type TEAM_STATUS`; otherwise it is in the team's assignment.")

    @op
    def review_upstream(self, actor, wf, upstream_team, version, accepted, notes,
                        resolves=(), unresolved=None, evidence=None):
        self._require(actor, "leader")
        tid = actor.team
        if upstream_team not in self.graph(wf).upstream(tid):
            raise MtoError(f"{upstream_team} is not upstream of {tid}")
        if not notes.strip():
            raise MtoError("an upstream review needs notes from your own domain review")
        with self.s.tx():
            current = self.approved(wf, upstream_team)
            if not current or current["version"] != version:
                raise MtoError(f"only the approved version of {upstream_team} can be reviewed")
            self.s.run("INSERT OR REPLACE INTO upstream_reviews VALUES(?,?,?,?,?,?,?,?)",
                       (wf, tid, upstream_team, version, int(accepted), notes, actor.agent_id, now()))
            row = self.team(wf, tid)
            remaining = [e for e in row["revalidation"]
                         if not (e["team"] == upstream_team and e["version"] <= version)]
            self.s.update("teams", {"workflow_id": wf, "team_id": tid}, revalidation=remaining)
            self.s.event(wf, actor.agent_id, "upstream_reviewed", upstream=upstream_team, version=version,
                         accepted=bool(accepted))
            for iid in resolves:
                self._revalidated(wf, actor, iid, upstream_team, True)
            if unresolved:
                self._revalidated(wf, actor, unresolved, upstream_team, False, evidence)
            self._reconcile(wf)

    def _revalidated(self, wf, actor, iid, upstream_team, resolved, evidence=None):
        issue = self._issue(wf, iid)
        if issue["reporter_team"] != actor.team or issue["status"] != "revalidating":
            raise MtoError(f"{iid} is not awaiting revalidation by {actor.team}")
        if upstream_team not in issue["pending_targets"]:
            raise MtoError(f"{upstream_team} is not a pending target of {iid}")
        history = issue["history"] + [{"event": "revalidated", "team": upstream_team, "resolved": resolved,
                                       "evidence": evidence or [], "at": now()}]
        key = {"workflow_id": wf, "issue_id": iid}
        if resolved:
            pending = [t for t in issue["pending_targets"] if t != upstream_team]
            status = "revalidating" if pending else "resolved"
            self.s.update("issues", key, pending_targets=pending, status=status, history=history,
                          resolution="resolved after revision" if not pending else None)
            if not pending:
                self.s.event(wf, actor.agent_id, "issue_resolved", issue=iid)
                self._graph_issue_status(wf, iid, "resolved")
                self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, SYSTEM_NOTICE,
                                context={"kind": "issue_resolved", "issue_id": iid, "reporter": actor.team})
            return
        if evidence_problems(evidence):
            raise MtoError("reporting a revision as unresolved needs evidence")
        self.s.update("issues", key, status="accepted", pending_targets=[upstream_team], history=history,
                      evidence=issue["evidence"] + evidence)
        self._set_team(wf, actor.team, "BLOCKED", f"issue:{iid}")
        self._send_revision_request(wf, self._issue(wf, iid), upstream_team)

    @op
    def complete_work(self, actor, wf):
        """Team completion: internal work is done and the final internal review starts."""
        self._require(actor, "leader")
        with self.s.tx():
            team = self.team(wf, actor.team)
            if team["state"] != "ACTIVE":
                raise MtoError(f"team is {team['state']}; complete-work needs ACTIVE")
            open_tasks = self.s.all("SELECT task_id FROM tasks WHERE workflow_id=? AND team_id=? AND status!='done'",
                                    (wf, actor.team))
            if open_tasks:
                raise MtoError("open tasks: " + ", ".join(t["task_id"] for t in open_tasks))
            unreviewed = self.s.all("SELECT task_id, owner FROM tasks WHERE workflow_id=? AND team_id=? "
                                    "AND status='done' AND owner!=? AND reviewed_by IS NULL",
                                    (wf, actor.team, self.graph(wf).leader(actor.team)))
            if unreviewed:
                raise MtoError("tasks not reviewed: " + ", ".join(f"{t['task_id']} ({t['owner']})" for t in unreviewed)
                               + ". The leader or a reviewer approves each member's task after reading the work and "
                               "running its checks: `mto task update <id> --status done --note \"<what you checked>\"`")
            _, problems = self._based_on(wf, actor.team)
            if problems:
                raise MtoError("; ".join(problems))
            svc = self.graph_service(wf)
            if svc:
                graph_state = svc.status(actor.team)
                if graph_state["state"] == "STALE":
                    names = [r for v in graph_state["stale"].values() for r in v]
                    raise MtoError(f"graph update pending for {len(names)} file(s) your team owns: {', '.join(names[:5])}. "
                                   "Run `mto graph update --task <T-n>`, then complete-work again")
                if graph_state["state"] != "CURRENT":
                    raise MtoError(f"the graph is {graph_state['state']} "
                                   f"({'; '.join(graph_state.get('problems') or ['an update is running'])}); "
                                   "tell the orchestrator before you hand off")
            self._set_team(wf, actor.team, "INTERNAL_REVIEW")
            self.s.event(wf, actor.agent_id, "team_work_completed", team=actor.team)
            self._reconcile(wf)

    def _content_problems(self, wf, tid, content, has_prior):
        if not isinstance(content, dict):
            return ["the deliverable must be a JSON object"]
        graph = self.graph(wf)
        problems = []
        missing = [f for f in DELIVERABLE_FIELDS if f not in content]
        if missing:
            problems.append("missing fields: " + ", ".join(missing))
        problems += [f"{f} must not be empty" for f in NON_EMPTY_FIELDS if f in content and not content[f]]
        ids = content.get("requirement_ids")
        if ids and (not isinstance(ids, list) or not all(isinstance(i, str) and i.strip() for i in ids)):
            problems.append("requirement_ids must be a list of requirement IDs")
        problems += self._verification_problems(content)
        results = content.get("acceptance_criteria_results")
        results = results if isinstance(results, dict) else {}
        for crit in graph.criteria(tid):
            res = results.get(crit["id"])
            if not isinstance(res, dict) or res.get("met") is not True or not str(res.get("evidence", "")).strip():
                problems.append(f"{crit['id']} ({crit['text']}) is not met with evidence")
        review = content.get("internal_review")
        if not isinstance(review, dict) or review.get("passed") is not True:
            problems.append("internal_review.passed must be true")
        else:
            reviewers = set(review.get("reviewers") or [])
            members = set(graph.members(tid))
            if not reviewers <= members | {graph.leader(tid)}:
                problems.append("internal_review.reviewers must be agents of this team")
            if members and not reviewers & members:
                problems.append("internal_review needs at least one team member as reviewer")
        for item in content.get("outstanding_issues") or []:
            if isinstance(item, dict) and item.get("severity") == "critical":
                problems.append(f"unresolved critical outstanding issue: {item.get('summary')}")
        if has_prior:
            if not str(content.get("revision_reason", "")).strip():
                problems.append("revision_reason is required for a new version")
            if not content.get("changed_sections"):
                problems.append("changed_sections is required for a new version")
        missing_issues = set(self._pending_issue_ids(wf, tid)) - set(content.get("resolves_issues") or [])
        if missing_issues:
            problems.append("resolves_issues must list " + ", ".join(sorted(missing_issues)))
        if gate_outcomes(graph.teams[tid]):
            problems += self._outcome_problems(wf, tid, content)
        problems += [f"{field} must be stated (a non-empty value)"
                     for field in graph.teams[tid].get("required_fields") or [] if not content.get(field)]
        if tid == graph.oversight:
            problems += self._oversight_problems(wf)
        return problems

    def _oversight_problems(self, wf):
        """The final assessment waits for every open issue and escalation, whoever reported it."""
        live = self.s.all("SELECT issue_id, status FROM issues WHERE workflow_id=? AND status IN (?,?,?,?,?)",
                          (wf, *LIVE_ISSUE))
        problems = [f"issue {r['issue_id']} is still {r['status']}; the final assessment waits for it" for r in live]
        if self.s.one("SELECT COUNT(*) AS n FROM escalations WHERE workflow_id=? AND status='open'", (wf,))["n"]:
            problems.append("an escalation is open; a human must resolve it before the final assessment")
        graph = self.graph(wf)
        problems += [f"{t}'s approved outcome is {self.approved(wf, t)['content']['outcome']}; its defects must be "
                     "fixed and re-verified first" for t in graph.order if self._failed_gate(wf, graph, t)]
        return problems

    @staticmethod
    def _verification_problems(content):
        """Each test entry says how its result was produced, or why nothing ran, so a claim is never just a word."""
        entries = content.get("verification_results")
        if not isinstance(entries, list):
            return []
        problems, skipped = [], False
        for i, entry in enumerate(entries):
            at = f"verification_results[{i}]"
            if not isinstance(entry, dict):
                problems.append(f"{at} must be an object with check, result and command")
                continue
            if not str(entry.get("check") or "").strip():
                problems.append(f"{at} needs a check name")
            if entry.get("result") == "not_run":
                skipped = True
                if not str(entry.get("reason") or "").strip():
                    problems.append(f"{at} was not run: give the reason (the missing tool or environment)")
            elif not str(entry.get("command") or "").strip():
                problems.append(f"{at} must name the command that produced the result")
        if skipped and not content.get("known_limitations"):
            problems.append("known_limitations must record what was not run and why")
        return problems

    def _outcome_problems(self, wf, tid, content):
        gate = gate_outcomes(self.graph(wf).teams[tid])
        outcome = content.get("outcome")
        if outcome not in [name for names in gate.values() for name in names]:
            return [f"outcome must be one of {tuple(name for names in gate.values() for name in names)}"]
        live = self.s.all(f"SELECT issue_id, severity FROM issues WHERE workflow_id=? AND reporter_team=? "
                          f"AND status IN ({','.join('?' * len(LIVE_ISSUE))})", (wf, tid, *LIVE_ISSUE))
        if outcome in gate["clean"]:
            blocking = [i["issue_id"] for i in live] + [
                str(i.get("summary", i)) if isinstance(i, dict) else str(i) for i in content.get("outstanding_issues") or []]
        elif outcome in gate["warnings"]:
            blocking = [i["issue_id"] for i in live if i["severity"] in ("high", "critical")]
        else:
            return []
        return [f"outcome {outcome} is not allowed while these are open: {', '.join(blocking)}"] if blocking else []

    def _count_failed_round(self, wf, tid, problems):
        team = self.team(wf, tid)
        rounds = team["review_rounds"] + 1
        self.s.update("teams", {"workflow_id": wf, "team_id": tid}, review_rounds=rounds)
        self.s.event(wf, "engine", "review_round_failed", team=tid, round=rounds, problems=problems)
        if rounds >= self.graph(wf).limits["max_review_rounds"]:
            eid = self._escalate(wf, "review_rounds_exhausted", team=tid,
                                 details={"rounds": rounds, "last_problems": problems,
                                          "versions": [{"version": d["version"], "status": d["status"],
                                                        "notes": d["decision_notes"]}
                                                       for d in self._deliverables(wf, tid)]})
            self._set_team(wf, tid, "BLOCKED", f"escalation:{eid}")
            return True
        return False

    @op
    def submit(self, actor, wf, content):
        """Deliverable submission: a new immutable version goes to the orchestrator."""
        self._require(actor, "leader")
        tid = actor.team
        team = self.team(wf, tid)
        revision = team["state"] in IN_REVISION
        if team["state"] != "INTERNAL_REVIEW" and not revision:
            raise MtoError(f"team is {team['state']}; run complete-work first, or wait for a REVISION_REQUEST")
        prior = self._deliverables(wf, tid)
        problems = self._content_problems(wf, tid, content, bool(prior))
        based_on, upstream_problems = self._based_on(wf, tid)
        problems += upstream_problems
        if isinstance(content, dict):
            problems += self._graph_problems(wf, tid, content)
        files, file_problems = self._artifact_files(wf, content)
        problems += file_problems
        if self.graph(wf).teams[tid].get("secret_scan"):
            problems += self._secret_problems(content, files)
        if problems:
            with self.s.tx():
                escalated = self._count_failed_round(wf, tid, problems)
                self._reconcile(wf)
            suffix = "\nReview-round limit reached: escalated to a human." if escalated else ""
            raise MtoError("deliverable refused:\n- " + "\n- ".join(problems) + suffix)
        with self.s.tx():
            did = f"DLV-{tid}"
            version = (prior[-1]["version"] + 1) if prior else 1
            artifacts = self._snapshot(tid, version, files)
            self.s.insert("deliverables", workflow_id=wf, deliverable_id=did, team_id=tid, version=version,
                          status="submitted", content=content, based_on=based_on, artifacts=artifacts,
                          revision_reason=content.get("revision_reason"),
                          changed_sections=content.get("changed_sections") or [],
                          resolves_issues=content.get("resolves_issues") or [],
                          submitted_by=actor.agent_id, created_at=now())
            self._set_team(wf, tid, "SUBMITTED")
            self.gw.deliver(
                wf, actor, ORCHESTRATOR, "REVISION_SUBMITTED" if revision else "HANDOFF", op=True,
                deliverable_id=did, version=version, priority="high",
                context={"objective": content.get("objective"), "based_on": based_on, "artifacts": artifacts,
                         "revision_reason": content.get("revision_reason"),
                         "changed_sections": content.get("changed_sections") or [],
                         "resolves_issues": content.get("resolves_issues") or []},
                action=f"VALIDATE: mto deliverable --team {tid} --version {version}",
            )
            self.s.event(wf, actor.agent_id, "deliverable_submitted", team=tid, version=version)
            overseer = self.graph(wf).oversight
            if overseer and tid != overseer:
                self.gw.deliver(wf, SYSTEM, self.gw.resolve(wf, self.graph(wf).leader(overseer)), SYSTEM_NOTICE,
                                context={"kind": "review_requested", "team": tid, "version": version},
                                action=f"Review {tid} v{version} against the plan and the other teams' work, then "
                                       f"`mto technical-review --team {tid} --version {version}`.")
            self._reconcile(wf)
            return {"deliverable_id": did, "version": version}

    def _artifact_files(self, wf, content):
        """Resolve the files a deliverable hands over; they must exist inside the project folder."""
        names = (content.get("artifacts") if isinstance(content, dict) else None) or []
        if not isinstance(names, list):
            return [], ["artifacts must be a list of file paths"]
        root = Path((self.graph(wf).config.get("runtime") or {}).get("workspace") or ".").resolve()
        files, problems = [], []
        for name in names:
            src = (root / str(name)).resolve()
            if root not in src.parents:
                problems.append(f"artifact {name} is outside the project folder")
            elif not src.is_file():
                problems.append(f"artifact {name} does not exist")
            else:
                files.append((src.relative_to(root).as_posix(), src))
        return files, problems

    @staticmethod
    def _secret_problems(content, files, label="deliverable"):
        """Refuse credentials in the deliverable or its files, naming the place but never the value."""
        hits = [(kind, where) for kind, where in secretscan.find_in_json(content, label)]
        for rel, src in files:
            if src.stat().st_size > 2_000_000 or b"\0" in src.read_bytes()[:1024]:
                continue
            hits += [(kind, f"{rel}:{line}") for kind, line in secretscan.find(src.read_text(encoding="utf-8", errors="ignore"))]
        return [f"{kind} found at {where}; remove it and list only the secret's name and where it is stored"
                for kind, where in hits]

    def _artifact_dir(self, did, version):
        return Path(self.s.path).parent / "artifacts" / did / f"v{version}"

    def _snapshot(self, tid, version, files):
        """Copy a version's files so later revisions never overwrite what it handed over."""
        records = []
        for rel, src in files:
            target = self._artifact_dir(f"DLV-{tid}", version) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            data = target.read_bytes()
            records.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
        return records

    def _approval_problems(self, wf, tid, d):
        problems = self._content_problems(wf, tid, d["content"], d["version"] > 1)
        based_on, upstream_problems = self._based_on(wf, tid)
        problems += upstream_problems
        if based_on != d["based_on"]:
            problems.append(f"stale: built on {d['based_on']}, current approved upstream is {based_on}")
        own_issues = self.s.all("SELECT issue_id FROM issues WHERE workflow_id=? AND reporter_team=? AND blocking=1 "
                                "AND status IN (?,?,?,?,?)", (wf, tid, *LIVE_ISSUE))
        problems += [f"this team's issue {r['issue_id']} is unresolved" for r in own_issues]
        return problems + self._clearance_problems(wf, tid, d)

    def _clearance_problems(self, wf, tid, d):
        """The oversight team must have cleared this exact version before the orchestrator may approve it."""
        graph = self.graph(wf)
        if not graph.oversight or tid == graph.oversight:
            return []
        review = self.s.one("SELECT decision, reasons FROM technical_reviews WHERE workflow_id=? AND team_id=? "
                            "AND version=?", (wf, tid, d["version"]))
        if not review:
            return [f"technical review of {tid} v{d['version']} by {graph.oversight} is missing; wait for its "
                    "TEAM_STATUS (kind technical_review)"]
        if review["decision"] in gate_outcomes(graph.teams[graph.oversight])["failing"]:
            return [f"technical review of {tid} v{d['version']} decided {review['decision']}: "
                    + "; ".join(review["reasons"])]
        return []

    @op
    def validate(self, actor, wf, tid):
        self._require(actor, "orchestrator")
        with self.s.tx():
            team = self.team(wf, tid)
            if team["state"] not in ("SUBMITTED", "UNDER_VALIDATION"):
                raise MtoError(f"{tid} has nothing submitted (state {team['state']})")
            d = self._deliverables(wf, tid)[-1]
            if team["state"] == "SUBMITTED":
                self._set_team(wf, tid, "UNDER_VALIDATION")
                self.s.update("deliverables", {"workflow_id": wf, "deliverable_id": d["deliverable_id"],
                                               "version": d["version"]}, status="under_validation")
                self._reconcile(wf)
            return {"deliverable": d, "engine_problems": self._approval_problems(wf, tid, d)}

    @op
    def approve(self, actor, wf, tid, notes):
        """Deliverable approval: only the orchestrator, only when every engine check passes."""
        self._require(actor, "orchestrator")
        if not notes.strip():
            raise MtoError("approval needs validation notes")
        with self.s.tx():
            team = self.team(wf, tid)
            if team["state"] not in ("SUBMITTED", "UNDER_VALIDATION"):
                raise MtoError(f"{tid} has nothing submitted (state {team['state']})")
            d = self._deliverables(wf, tid)[-1]
            if d["status"] not in ("submitted", "under_validation"):
                raise MtoError(f"{d['deliverable_id']} v{d['version']} is {d['status']}")
            problems = self._approval_problems(wf, tid, d)
            if problems:
                raise MtoError("cannot approve:\n- " + "\n- ".join(problems))
            previous = self._deliverables(wf, tid, ("approved", "stale"))
            key = {"workflow_id": wf, "deliverable_id": d["deliverable_id"]}
            self.s.update("deliverables", {**key, "version": d["version"]}, status="approved",
                          decided_at=now(), decision_notes=notes)
            for old in previous:
                self.s.update("deliverables", {**key, "version": old["version"]}, status="superseded")
            self._set_team(wf, tid, "APPROVED")
            self.gw.deliver(wf, ORCHESTRATOR, self.gw.resolve(wf, tid), "APPROVAL", op=True,
                            deliverable_id=d["deliverable_id"], version=d["version"],
                            context={"notes": notes}, action="NONE: stay available for revision requests")
            self.s.event(wf, actor.agent_id, "deliverable_approved", team=tid, version=d["version"])
            if previous:
                self._invalidate_downstream(wf, tid, d["version"])
            self._advance_issues(wf, tid, d)
            self._graph_after_approval(wf, tid, d)
            self._reconcile(wf)
            self._notify_final_review(wf, tid)

    def _notify_final_review(self, wf, approved):
        graph = self.graph(wf)
        if not graph.oversight or approved == graph.oversight:
            return
        teams = self._teams(wf)
        if teams[graph.oversight]["state"] == "ACTIVE" and all(
                teams[t]["state"] in SETTLED and not self._failed_gate(wf, graph, t)
                for t in graph.order if t != graph.oversight):
            self.gw.deliver(wf, SYSTEM, self.gw.resolve(wf, graph.leader(graph.oversight)), SYSTEM_NOTICE,
                            context={"kind": "final_review_ready"},
                            action="Every team is approved: run `mto review-upstream` for each, check the whole "
                                   "system against the plan, then submit the final assessment.")

    @op
    def reject(self, actor, wf, tid, reasons):
        self._require(actor, "orchestrator")
        if not reasons:
            raise MtoError("a rejection needs reasons")
        with self.s.tx():
            team = self.team(wf, tid)
            if team["state"] not in ("SUBMITTED", "UNDER_VALIDATION"):
                raise MtoError(f"{tid} has nothing submitted (state {team['state']})")
            d = self._deliverables(wf, tid)[-1]
            self.s.update("deliverables", {"workflow_id": wf, "deliverable_id": d["deliverable_id"],
                                           "version": d["version"]},
                          status="rejected", decided_at=now(), decision_notes="; ".join(reasons))
            self.gw.deliver(wf, ORCHESTRATOR, self.gw.resolve(wf, tid), "REJECTION", op=True,
                            deliverable_id=d["deliverable_id"], version=d["version"],
                            context={"reasons": reasons}, action="FIX_AND_RESUBMIT")
            self.s.event(wf, actor.agent_id, "deliverable_rejected", team=tid, version=d["version"])
            if not self._count_failed_round(wf, tid, reasons):
                self._set_team(wf, tid, "REVISING" if self._pending_issue_ids(wf, tid) else "ACTIVE")
            self._reconcile(wf)

    def _invalidate_downstream(self, wf, tid, version):
        """A revised upstream makes every consumer of the old version stale."""
        for dep in self.graph(wf).consumers(tid):
            row = self.team(wf, dep)
            if row["state"] == "PENDING":
                continue
            entries = [e for e in row["revalidation"] if e["team"] != tid]
            entries.append({"team": tid, "version": version, "notified": False})
            self.s.update("teams", {"workflow_id": wf, "team_id": dep}, revalidation=entries)
            for d in self._deliverables(wf, dep, ("approved", "submitted", "under_validation")):
                if d["based_on"].get(tid) != version:
                    self.s.update("deliverables", {"workflow_id": wf, "deliverable_id": d["deliverable_id"],
                                                   "version": d["version"]}, status="stale")
                    self.s.event(wf, "engine", "deliverable_stale", team=dep, version=d["version"],
                                 cause=f"{tid} v{version}")
            if row["state"] in ("APPROVED", "COMPLETED", "SUBMITTED", "UNDER_VALIDATION", "INTERNAL_REVIEW"):
                self._set_team(wf, dep, "ACTIVE")
                self.s.event(wf, "engine", "approval_invalidated", team=dep, cause=f"{tid} v{version}")

    # Cross-team issues and revisions

    @op
    def report_issue(self, actor, wf, targets, severity, category, summary, evidence, blocking=True, details=None):
        self._require(actor, "leader")
        tid = actor.team
        graph = self.graph(wf)
        rules = graph.teams[tid]
        details = details or {}
        targets = list(dict.fromkeys(targets))
        if not targets:
            raise MtoError("name at least one target team")
        outside = [t for t in targets if t not in graph.upstream(tid)]
        if outside:
            raise MtoError(f"issues can only target upstream teams of {tid}; not {outside}")
        if severity not in SEVERITIES:
            raise MtoError(f"severity must be one of {SEVERITIES}")
        if not summary.strip():
            raise MtoError("an issue needs a summary")
        evidence = evidence or []
        if rules.get("issue_categories") and category not in rules["issue_categories"]:
            raise MtoError(f"category must be one of {rules['issue_categories']}")
        if rules.get("issue_fields"):
            missing = [f for f in rules["issue_fields"] if not str(details.get(f) or "").strip()]
            if missing:
                raise MtoError("details must include " + ", ".join(missing))
            if evidence_problems(evidence):  # a report without evidence is a suspicion, not a defect
                raise MtoError("a defect needs evidence: " + "; ".join(evidence_problems(evidence)))
        if rules.get("secret_scan"):
            leaks = self._secret_problems({"summary": summary, "evidence": evidence, "details": details}, [], "issue")
            if leaks:
                raise MtoError("issue refused:\n- " + "\n- ".join(leaks))
        blocking = blocking and severity != "informational"
        with self.s.tx():
            refs = []
            for target in targets:
                d = self.approved(wf, target) or (self._deliverables(wf, target) or [None])[-1]
                if not d:
                    raise MtoError(f"{target} has no deliverable to report against")
                refs.append({"team": target, "deliverable_id": d["deliverable_id"], "version": d["version"]})
            fp = fingerprint(targets, category, summary)
            for prior in self.s.all("SELECT * FROM issues WHERE workflow_id=? AND fingerprint=?", (wf, fp)):
                if prior["status"] in LIVE_ISSUE:
                    raise MtoError(f"duplicate of {prior['issue_id']} ({prior['status']})")
                known = {dumps(e) for e in prior["evidence"]}
                if not {dumps(e) for e in evidence} - known:
                    raise MtoError(f"{prior['issue_id']} was already {prior['status']}; add new evidence to reopen")
            iid = self.s.next_id(wf, "issue", "ISS")
            self.s.insert("issues", workflow_id=wf, issue_id=iid, reporter_team=tid, targets=refs,
                          severity=severity, category=category, summary=summary, evidence=evidence,
                          details=details, fingerprint=fp, status="open", blocking=int(blocking), pending_targets=[],
                          responsible=[], sections=[], created_at=now(), updated_at=now())
            self.gw.deliver(wf, actor, ORCHESTRATOR, "ISSUE_REPORT", op=True,
                            deliverable_id=refs[0]["deliverable_id"], version=refs[0]["version"],
                            priority="critical" if severity == "critical" else "high",
                            context={"issue_id": iid, "targets": refs, "severity": severity, "category": category,
                                     "summary": summary, "blocking": blocking, "details": details,
                                     "evidence_problems": evidence_problems(evidence)},
                            evidence=evidence, action=f"EVALUATE: mto decide-issue {iid}")
            self.s.event(wf, actor.agent_id, "issue_reported", issue=iid, targets=targets)
            self._graph_record(wf, tid, iid, severity, category, summary, details, refs)
            if severity == "critical" and rules.get("escalate_critical"):
                # The user hears about it now; the orchestrator already has the ISSUE_REPORT and keeps working.
                self._escalate(wf, "critical_finding", team=tid, issue=iid, tell_orchestrator=False,
                               details={"summary": summary, "targets": targets})
            if blocking and self.team(wf, tid)["state"] in ("ACTIVE", "INTERNAL_REVIEW"):
                self._set_team(wf, tid, "BLOCKED", f"issue:{iid}")
            self._reconcile(wf)
            return iid

    @op
    def add_evidence(self, actor, wf, iid, evidence):
        self._require(actor, "leader")
        with self.s.tx():
            issue = self._issue(wf, iid)
            if issue["reporter_team"] != actor.team or issue["status"] not in ("open", "clarification_requested"):
                raise MtoError(f"{iid} is not awaiting evidence from {actor.team}")
            merged = issue["evidence"] + (evidence or [])
            self.s.update("issues", {"workflow_id": wf, "issue_id": iid}, evidence=merged, status="open")
            ref = issue["targets"][0]
            self.gw.deliver(wf, actor, ORCHESTRATOR, "ISSUE_REPORT", op=True,
                            deliverable_id=ref["deliverable_id"], version=ref["version"],
                            context={"issue_id": iid, "kind": "evidence_added", "summary": issue["summary"],
                                     "evidence_problems": evidence_problems(merged)},
                            evidence=merged, action=f"EVALUATE: mto decide-issue {iid}")
            self._reconcile(wf)

    def _unblock_reporter(self, wf, issue):
        reporter = issue["reporter_team"]
        if reporter in self.graph(wf).teams:
            row = self.team(wf, reporter)
            if row["blocked_reason"] == f"issue:{issue['issue_id']}":
                self._set_team(wf, reporter, "ACTIVE")

    @op
    def decide_issue(self, actor, wf, iid, decision, reason, responsible=None, sections=None):
        self._require(actor, "orchestrator")
        if not reason.strip():
            raise MtoError("a decision needs a reason")
        graph = self.graph(wf)
        with self.s.tx():
            issue = self._issue(wf, iid)
            if issue["status"] != "open":
                raise MtoError(f"{iid} is {issue['status']}, not open")
            key = {"workflow_id": wf, "issue_id": iid}
            history = issue["history"] + [{"event": decision, "reason": reason, "at": now()}]
            reporter = self.gw.resolve(wf, issue["reporter_team"])
            if decision == "accept":
                problems = evidence_problems(issue["evidence"])
                if problems:
                    raise MtoError("insufficient evidence (" + "; ".join(problems) + "); clarify or reject")
                order = [t for t in graph.order if t in {r["team"] for r in issue["targets"]}]
                self.s.update("issues", key, status="accepted", pending_targets=order,
                              responsible=responsible or [], sections=sections or [], history=history)
                self.gw.deliver(wf, ORCHESTRATOR, reporter, "TEAM_STATUS",
                                context={"issue_id": iid, "decision": "accepted", "reason": reason,
                                         "revision_order": order},
                                action="WAIT: you will receive the revised deliverable to revalidate")
                self._send_revision_request(wf, self._issue(wf, iid), order[0])
            elif decision == "reject":
                self.s.update("issues", key, status="rejected", resolution=reason, history=history)
                self._graph_issue_status(wf, iid, "rejected")
                self.gw.deliver(wf, ORCHESTRATOR, reporter, "REJECTION", op=True,
                                context={"issue_id": iid, "reason": reason}, action="CONTINUE")
                self._unblock_reporter(wf, issue)
            elif decision == "clarify":
                if issue["clarifications"] >= graph.limits["max_clarifications"]:
                    raise MtoError("clarification limit reached; accept or reject the issue")
                self.s.update("issues", key, status="clarification_requested",
                              clarifications=issue["clarifications"] + 1, history=history)
                self.gw.deliver(wf, ORCHESTRATOR, reporter, "REJECTION", op=True,
                                context={"issue_id": iid, "kind": "clarification", "question": reason},
                                action=f"PROVIDE_EVIDENCE: mto add-evidence {iid} --evidence-file ...")
            else:
                raise MtoError("decision must be accept, reject or clarify")
            self.s.event(wf, actor.agent_id, "issue_decided", issue=iid, decision=decision)
            self._reconcile(wf)

    @op
    def request_revision(self, actor, wf, tid, reason, sections=None, responsible=None):
        """Orchestrator-initiated revision, e.g. after spotting a cross-team inconsistency."""
        self._require(actor, "orchestrator")
        with self.s.tx():
            d = self.approved(wf, tid)
            if not d:
                raise MtoError(f"{tid} has no approved deliverable to revise")
            iid = self.s.next_id(wf, "issue", "ISS")
            ref = {"team": tid, "deliverable_id": d["deliverable_id"], "version": d["version"]}
            self.s.insert("issues", workflow_id=wf, issue_id=iid, reporter_team="orchestrator", targets=[ref],
                          severity="high", category="orchestrator_review", summary=reason,
                          evidence=[{"type": "orchestrator_review", "detail": reason}],
                          fingerprint=fingerprint([tid], "orchestrator_review", reason), status="accepted",
                          blocking=0, pending_targets=[tid], responsible=responsible or [],
                          sections=sections or [], created_at=now(), updated_at=now())
            self.s.event(wf, actor.agent_id, "revision_initiated", issue=iid, team=tid)
            self._send_revision_request(wf, self._issue(wf, iid), tid)
            self._reconcile(wf)
            return iid

    def _send_revision_request(self, wf, issue, tid):
        graph = self.graph(wf)
        team = self.team(wf, tid)
        if team["revision_cycles"] >= graph.limits["max_revision_cycles"]:
            self.s.update("issues", {"workflow_id": wf, "issue_id": issue["issue_id"]}, status="escalated")
            self._escalate(wf, "revision_cycles_exhausted", team=tid, issue=issue["issue_id"],
                           details=self._disagreement(wf, issue))
            return
        d = self.approved(wf, tid) or self._deliverables(wf, tid)[-1]
        sections = issue["sections"]
        responsible = self._responsible(wf, issue, tid, d)
        self.s.update("teams", {"workflow_id": wf, "team_id": tid}, revision_cycles=team["revision_cycles"] + 1)
        self._set_team(wf, tid, "REVISION_REQUESTED")
        self.gw.deliver(
            wf, ORCHESTRATOR, self.gw.resolve(wf, tid), "REVISION_REQUEST", op=True,
            deliverable_id=d["deliverable_id"], version=d["version"],
            priority="critical" if issue["severity"] == "critical" else "high",
            context={"issue_id": issue["issue_id"], "summary": issue["summary"], "category": issue["category"],
                     "severity": issue["severity"], "reported_by": issue["reporter_team"],
                     "details": issue.get("details") or {}, "affected_sections": sections, "responsible_agents": responsible,
                     "revision_cycle": team["revision_cycles"] + 1,
                     "max_revision_cycles": graph.limits["max_revision_cycles"]},
            evidence=issue["evidence"],
            action=("REVISE: reactivate only the responsible agents; reproduce, fix, re-run tests, then submit "
                    f"a new version with resolves_issues=[{issue['issue_id']}], revision_reason, changed_sections"),
        )
        self.s.event(wf, "orchestrator", "revision_requested", issue=issue["issue_id"], team=tid)

    def _advance_issues(self, wf, tid, d):
        for issue in self.s.all("SELECT * FROM issues WHERE workflow_id=? AND status='accepted'", (wf,)):
            if issue["pending_targets"][:1] != [tid] or issue["issue_id"] not in d["resolves_issues"]:
                continue
            key = {"workflow_id": wf, "issue_id": issue["issue_id"]}
            history = issue["history"] + [{"event": "revised", "team": tid, "version": d["version"], "at": now()}]
            pending = issue["pending_targets"][1:]
            if pending:
                self.s.update("issues", key, pending_targets=pending, history=history)
                self._send_revision_request(wf, self._issue(wf, issue["issue_id"]), pending[0])
            elif issue["reporter_team"] == "orchestrator":
                self.s.update("issues", key, status="resolved", pending_targets=[], history=history,
                              resolution=f"revised in {tid} v{d['version']}")
            else:
                targets = [r["team"] for r in issue["targets"]]
                self.s.update("issues", key, status="revalidating", pending_targets=targets, history=history)
                reporter = self.team(wf, issue["reporter_team"])
                entries = list(reporter["revalidation"])
                for target in targets:
                    current = self.approved(wf, target)
                    if current and not any(e["team"] == target and e["version"] == current["version"]
                                           for e in entries):
                        entries = [e for e in entries if e["team"] != target]
                        entries.append({"team": target, "version": current["version"], "notified": False})
                self.s.update("teams", {"workflow_id": wf, "team_id": reporter["team_id"]}, revalidation=entries)
                self._unblock_reporter(wf, issue)

    def _disagreement(self, wf, issue):
        """Everything a human needs to arbitrate an issue the teams could not settle."""
        versions = []
        for ref in issue["targets"]:
            for d in self._deliverables(wf, ref["team"]):
                versions.append({"team": ref["team"], "version": d["version"], "status": d["status"],
                                 "revision_reason": d["revision_reason"], "changed_sections": d["changed_sections"],
                                 "decision_notes": d["decision_notes"]})
        return {"issue_id": issue["issue_id"], "summary": issue["summary"], "reporter": issue["reporter_team"],
                "reporter_evidence": issue["evidence"], "history": issue["history"], "target_versions": versions}

    @op
    def start_revision(self, actor, wf):
        self._require(actor, "leader")
        with self.s.tx():
            if self.team(wf, actor.team)["state"] != "REVISION_REQUESTED":
                raise MtoError("no revision has been requested from this team")
            self._set_team(wf, actor.team, "REVISING")
            self._reconcile(wf)

    # Completion, escalation and supervision

    @op
    def finalize(self, actor, wf, summary):
        self._require(actor, "orchestrator")
        with self.s.tx():
            teams = self._teams(wf)
            problems = [f"{t} is {r['state']}" for t, r in teams.items() if r["state"] not in SETTLED]
            problems += [f"{t} must revalidate {[e['team'] for e in r['revalidation']]}"
                         for t, r in teams.items() if r["revalidation"]]
            live = self.s.all("SELECT issue_id, status FROM issues WHERE workflow_id=? AND status IN (?,?,?,?,?)",
                              (wf, *LIVE_ISSUE))
            problems += [f"issue {r['issue_id']} is {r['status']}" for r in live]
            if self.s.one("SELECT COUNT(*) AS n FROM escalations WHERE workflow_id=? AND status='open'", (wf,))["n"]:
                problems.append("open escalations")
            graph = self.graph(wf)
            for tid in graph.required_gates:
                gate, d = gate_outcomes(graph.teams[tid]), self.approved(wf, tid)
                if not d or d["content"].get("outcome") not in gate["clean"] + gate["warnings"]:
                    problems.append(f"required gate {tid} has not passed")
            for tid in graph.order:
                gate = gate_outcomes(graph.teams[tid])
                d = self.approved(wf, tid) if gate else None
                if d and d["content"].get("outcome") in gate["failing"]:
                    problems.append(f"{tid} outcome is {d['content']['outcome']}; its defects need fixing and "
                                    f"re-verification, or the user decides through a BLOCKER")
            if problems:
                raise MtoError("cannot finalize:\n- " + "\n- ".join(problems))
            delivered = []
            for tid in self.graph(wf).order:
                d = self.approved(wf, tid)
                delivered.append({"team": tid, "deliverable_id": d["deliverable_id"], "version": d["version"]})
                self._set_team(wf, tid, "COMPLETED")
            final = {"summary": summary, "deliverables": delivered, "completed_at": now()}
            self.s.update("workflows", {"id": wf}, final_delivery=final, state="COMPLETED")
            self.gw.deliver(wf, ORCHESTRATOR, USER, "FINAL_DELIVERY", op=True, priority="high", context=final)
            self.s.event(wf, actor.agent_id, "workflow_completed")

    @op
    def resolve_escalation(self, actor, wf, eid, action, notes=""):
        """Human decision on an escalation. Retry grants one more round; it never approves anything."""
        self._require(actor, "user")
        with self.s.tx():
            esc = self.s.one("SELECT * FROM escalations WHERE workflow_id=? AND escalation_id=?", (wf, eid))
            if not esc or esc["status"] != "open":
                raise MtoError(f"{eid} is not an open escalation")
            limits = self.graph(wf).limits
            tid, iid = esc["team_id"], esc["issue_id"]
            critical = esc["reason"] == "critical_finding"
            if critical and action not in ("acknowledge", "abort"):
                raise MtoError("a critical finding is answered with --action acknowledge, or abort to stop the workflow")
            if action == "acknowledge" and not critical:
                raise MtoError("only a critical finding is acknowledged; use retry, dismiss or abort")
            if action == "abort":
                self.s.update("workflows", {"id": wf}, state="FAILED")
                self.s.event(wf, "user", "workflow_state", state="FAILED")
            elif action == "retry":
                if esc["reason"] == "review_rounds_exhausted":
                    self.s.update("teams", {"workflow_id": wf, "team_id": tid},
                                  review_rounds=limits["max_review_rounds"] - 1)
                    self._set_team(wf, tid, "REVISING" if self._pending_issue_ids(wf, tid) else "ACTIVE")
                elif esc["reason"] == "revision_cycles_exhausted":
                    self.s.update("teams", {"workflow_id": wf, "team_id": tid},
                                  revision_cycles=limits["max_revision_cycles"] - 1)
                    self.s.update("issues", {"workflow_id": wf, "issue_id": iid}, status="accepted",
                                  pending_targets=[tid])
                    self._send_revision_request(wf, self._issue(wf, iid), tid)
                elif esc["reason"] == "agent_failures":
                    self.s.update("agents", {"workflow_id": wf, "agent_id": esc["details"]["agent"]},
                                  failures=0, run_state="idle")
            elif action == "dismiss":
                if not iid:
                    raise MtoError("only issue escalations can be dismissed; use retry or abort")
                issue = self._issue(wf, iid)
                self.s.update("issues", {"workflow_id": wf, "issue_id": iid}, status="dismissed",
                              resolution=f"dismissed by human: {notes}")
                self._graph_issue_status(wf, iid, "dismissed")
                self._unblock_reporter(wf, issue)
                if tid and self.team(wf, tid)["state"] in IN_REVISION:
                    self._set_team(wf, tid, "APPROVED" if self.approved(wf, tid) else "ACTIVE")
            elif action == "acknowledge":
                pass  # the finding stays open and the fix goes through the normal issue flow
            else:
                raise MtoError("action must be retry, dismiss, abort or acknowledge")
            self.s.update("escalations", {"workflow_id": wf, "escalation_id": eid}, status="resolved",
                          resolution={"action": action, "notes": notes}, resolved_at=now())
            self.s.event(wf, "user", "escalation_resolved", escalation=eid, action=action)
            if action != "abort":
                self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, SYSTEM_NOTICE,
                                context={"kind": "escalation_resolved", "escalation_id": eid, "action": action,
                                         "notes": notes})
                self._reconcile(wf)

    def agent_failed(self, wf, agent_id, reason):
        """Runner callback after an agent run crashed or timed out."""
        with self.s.tx():
            agent = self.s.one("SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (wf, agent_id))
            failures = agent["failures"] + 1
            self.s.update("agents", {"workflow_id": wf, "agent_id": agent_id}, failures=failures,
                          run_state="idle", pid=None)
            self.s.event(wf, "runner", "agent_failed", agent=agent_id, reason=reason, failures=failures)
            if failures < self.graph(wf).limits["max_agent_failures"]:
                return False
            details = {"agent": agent_id, "role": agent["role"], "team": agent["team_id"], "last_error": reason}
            if agent["role"] == "member":
                self.gw.deliver(wf, SYSTEM, self.gw.resolve(wf, agent["team_id"]), "BLOCKER", context=details,
                                action="Reassign this agent's tasks or report a BLOCKER to the orchestrator")
            self._escalate(wf, "agent_failures", team=agent["team_id"] if agent["role"] != "orchestrator" else None,
                           details=details)
            self._reconcile(wf)
            return True

    def tick(self, wf):
        """Periodic supervision: flag teams that exceed their time budget."""
        limit = timedelta(minutes=self.graph(wf).limits["team_timeout_minutes"])
        with self.s.tx():
            for row in self._teams(wf).values():
                if row["state"] not in WORKING or row["timeout_notified"] or not row["activated_at"]:
                    continue
                if row["team_id"] == self.graph(wf).oversight:
                    continue  # it idles until other teams submit, which is not a stall
                started = datetime.fromisoformat(row["activated_at"])
                if datetime.now(timezone.utc) - started > limit:
                    self.s.update("teams", {"workflow_id": wf, "team_id": row["team_id"]}, timeout_notified=1)
                    self.gw.deliver(wf, SYSTEM, ORCHESTRATOR, "BLOCKER",
                                    context={"kind": "team_timeout", "team": row["team_id"], "state": row["state"]},
                                    action="Ask the leader for TEAM_STATUS, request a revision, or escalate")

    # Read models

    @op
    def deliverable(self, actor, wf, tid, version=None, full=False):
        """Junior and mid-level members read the core of a deliverable unless they ask for all of it."""
        d = self._visible(actor, wf, tid, version)
        if full or actor.role != "member" or self._level(wf, actor.team, actor.agent_id) == "senior":
            return d
        kept = {k: v for k, v in d["content"].items() if k in CONDENSED_FIELDS}
        return {**d, "content": kept, "condensed": True, "omitted": sorted(set(d["content"]) - set(kept))}

    @op
    def artifact(self, actor, wf, tid, path, version=None):
        """Read one file from a deliverable version's snapshot, with the same visibility as the deliverable."""
        d = self._visible(actor, wf, tid, version)
        wanted = str(path).replace("\\", "/")
        wanted = wanted[2:] if wanted.startswith("./") else wanted
        record = next((a for a in d["artifacts"] if a["path"] == wanted), None)
        if not record:
            listed = ", ".join(a["path"] for a in d["artifacts"]) or "none"
            raise MtoError(f"{d['deliverable_id']} v{d['version']} has no artifact {wanted} (has: {listed})")
        text = (self._artifact_dir(d["deliverable_id"], d["version"]) / wanted).read_text(
            encoding="utf-8", errors="replace")
        return {**record, "deliverable_id": d["deliverable_id"], "version": d["version"], "text": text}

    def _visible(self, actor, wf, tid, version=None):
        """Orchestrator reads all; leaders and members read their own team and approved upstream work."""
        graph = self.graph(wf)
        rows = self._deliverables(wf, tid)
        if actor.role in ("leader", "member") and tid != actor.team:
            if tid not in graph.upstream(actor.team):
                raise MtoError(f"{tid} is not upstream of {actor.team}")
            if actor.team != graph.oversight:  # the oversight team reviews work before it is approved
                rows = [r for r in rows if r["status"] == "approved"]
        elif actor.role not in ("orchestrator", "leader", "member", "user"):
            raise MtoError("not allowed")
        if version is not None:
            rows = [r for r in rows if r["version"] == version]
        if not rows:
            raise MtoError(f"no visible deliverable for {tid}" + (f" v{version}" if version else ""))
        return rows[-1]

    def history(self, wf, tid):
        return [{k: d[k] for k in ("version", "status", "revision_reason", "changed_sections", "based_on",
                                   "resolves_issues", "artifacts", "created_at", "decided_at", "decision_notes")}
                for d in self._deliverables(wf, tid)]

    def status(self, wf):
        teams = []
        for tid, row in sorted(self._teams(wf).items(), key=lambda kv: self.graph(wf).order.index(kv[0])):
            approved = self.approved(wf, tid)
            tasks = self.s.all("SELECT status FROM tasks WHERE workflow_id=? AND team_id=?", (wf, tid))
            latest = (self._deliverables(wf, tid) or [None])[-1]
            stage = "REJECTED" if row["state"] == "ACTIVE" and latest and latest["status"] == "rejected" \
                else STAGES[row["state"]]
            teams.append({"team": tid, "state": row["state"], "stage": stage, "blocked_reason": row["blocked_reason"],
                          "approved_version": approved["version"] if approved else None,
                          "review_rounds": row["review_rounds"], "revision_cycles": row["revision_cycles"],
                          "revalidation_pending": [f"{e['team']} v{e['version']}" for e in row["revalidation"]],
                          "held_by": self._held_by(wf, tid) if row["state"] == "PENDING" else None,
                          "tasks_done": f"{sum(t['status'] == 'done' for t in tasks)}/{len(tasks)}"})
        wfrow = self.workflow(wf)
        return {
            "workflow": wf, "state": wfrow["state"], "objective": wfrow["objective"], "teams": teams,
            "issues": self.s.all("SELECT issue_id, reporter_team, status, severity, summary, pending_targets "
                                 "FROM issues WHERE workflow_id=?", (wf,)),
            "escalations": self.s.all("SELECT escalation_id, reason, team_id, issue_id, status FROM escalations "
                                      "WHERE workflow_id=?", (wf,)),
            "agents": self.s.all("SELECT agent_id, role, team_id, run_state, activations, failures, cost_usd "
                                 "FROM agents WHERE workflow_id=?", (wf,)),
            "unread": self.gw.unread_counts(wf),
            "final_delivery": wfrow["final_delivery"],
        }
