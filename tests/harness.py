"""Scripted agents for engine tests. Every call goes through a token-derived identity, like the CLI."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))

from mto.model import USER  # noqa: E402
from mto.store import Store  # noqa: E402
from mto.workflow import Engine  # noqa: E402


def team(tid, deps=(), members=("dev", "qa"), criteria=("feature works",)):
    return {
        "id": tid, "name": tid, "depends_on": list(deps), "responsibilities": f"{tid} work",
        "acceptance_criteria": list(criteria), "leader": {"id": f"{tid}_lead"},
        "members": [{"id": f"{tid}_{m}", "specialty": m} for m in members],
    }


def config(*teams, groups=None, **limits):
    return {"workflow": {"objective": "Ship the product"}, "teams": list(teams),
            "parallel_groups": groups or [], "limits": limits}


class Harness:
    def __init__(self, cfg, path=None):
        self.path = path or os.path.join(tempfile.mkdtemp(), "state.db")
        self.store = Store(self.path)
        self.e = Engine(self.store)
        self.wf = self.e.create_workflow(cfg)

    @classmethod
    def reopen(cls, path, wf):
        """Simulate a restarted orchestrator process: new connection, nothing kept in memory."""
        h = cls.__new__(cls)
        h.path, h.store = path, Store(path)
        h.e, h.wf = Engine(h.store), wf
        return h

    def who(self, agent_id):
        if agent_id == "user":
            return USER
        return self.e.gw.identify(self.wf, self.e.gw.issue_token(self.wf, agent_id))

    @property
    def g(self):
        return self.e.graph(self.wf)

    def lead(self, tid):
        return self.who(f"{tid}_lead")

    def start(self, plan=None):
        self.e.plan(self.who("orchestrator"), self.wf, plan or {})

    def state(self, tid):
        return self.e.team(self.wf, tid)["state"]

    def wf_state(self):
        return self.e.workflow(self.wf)["state"]

    def content(self, tid, **extra):
        members = self.g.members(tid)
        body = {
            "objective": f"{tid} objective", "summary": f"{tid} built and verified",
            "requirement_ids": ["REQ-1"], "completed_work": ["implemented"],
            "decisions": [{"decision": "use REST", "reasoning": "simple"}], "assumptions": [],
            "dependencies": self.g.deps[tid], "known_limitations": [], "risks": [],
            "verification_results": [{"check": "unit tests", "command": "pytest -q", "result": "pass"}],
            "outstanding_issues": [],
            "next_team_instructions": "consume the API",
            "acceptance_criteria_results": {c["id"]: {"met": True, "evidence": "tests pass"}
                                            for c in self.g.criteria(tid)},
            "internal_review": {"reviewers": members[:1] or [self.g.leader(tid)], "passed": True, "summary": "ok"},
            "contributors": {"api": members[:1], "docs": members[1:2]},
        }
        body.update(extra)
        return body

    def review_upstream(self, tid, accepted=True, **kw):
        for dep in self.g.deps[tid]:
            version = self.e.approved(self.wf, dep)["version"]
            self.e.review_upstream(self.lead(tid), self.wf, dep, version, accepted, "domain review done", **kw)

    def work(self, tid):
        self.review_upstream(tid)
        owner = (self.g.members(tid) or [self.g.leader(tid)])[0]
        task = self.e.task_add(self.lead(tid), self.wf, "build", owner)
        self.e.task_update(self.who(owner), self.wf, task, "done", "built and tested")
        self.e.task_update(self.lead(tid), self.wf, task, "done", "read the change and ran its tests")

    def deliver(self, tid, **extra):
        self.work(tid)
        self.e.complete_work(self.lead(tid), self.wf)
        return self.e.submit(self.lead(tid), self.wf, self.content(tid, **extra))

    def revise(self, tid, issues):
        if self.state(tid) == "REVISION_REQUESTED":
            self.e.start_revision(self.lead(tid), self.wf)
        self.work(tid)
        return self.e.submit(self.lead(tid), self.wf, self.content(
            tid, revision_reason="fixed reported issue", changed_sections=["api"], resolves_issues=issues))

    def approve(self, tid):
        self.e.approve(self.who("orchestrator"), self.wf, tid, "acceptance criteria verified")

    def inbox(self, agent_id):
        return self.e.inbox(self.who(agent_id), self.wf)

    def messages(self, **where):
        rows = self.store.all("SELECT * FROM messages WHERE workflow_id=? ORDER BY seq", (self.wf,))
        return [r for r in rows if all(r[k] == v for k, v in where.items())]

    def events(self, kind):
        return self.store.all("SELECT * FROM events WHERE workflow_id=? AND kind=? ORDER BY seq", (self.wf, kind))
