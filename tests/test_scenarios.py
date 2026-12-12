"""The nine required scenarios, run against the real engine and gateway."""
import unittest

from harness import Harness, config, team
from mto.model import GatewayDenied, MtoError

TEAMS = ["team_a", "team_b", "team_c"]
EVIDENCE = [{"type": "reproduction", "detail": "POST /login accepts an empty password (test_login.py::test_empty)"}]


def linear(**limits):
    return config(team("team_a"), team("team_b", ["team_a"]), team("team_c", ["team_b"]), **limits)


def cross_team(h):
    """Messages exchanged directly between two different teams (must always be empty)."""
    return [m for m in h.messages() if m["sender_team"] in TEAMS and m["recipient_team"] in TEAMS
            and m["sender_team"] != m["recipient_team"]]


class T1SequentialExecution(unittest.TestCase):
    def test_teams_run_in_dependency_order(self):
        h = Harness(linear())
        h.start()
        self.assertEqual([h.state(t) for t in TEAMS], ["ACTIVE", "PENDING", "PENDING"])
        with self.assertRaises(MtoError):
            h.e.task_add(h.lead("team_b"), h.wf, "start early", "team_b_dev")

        for i, tid in enumerate(TEAMS):
            self.assertEqual(h.state(tid), "ACTIVE")
            for later in TEAMS[i + 1:]:
                self.assertEqual(h.state(later), "PENDING")
            assignment = [m for m in h.inbox(f"{tid}_lead") if m["message_type"] == "TEAM_ASSIGNMENT"][0]
            upstream = assignment["context"]["upstream_deliverables"]
            self.assertEqual([u["team"] for u in upstream], h.g.deps[tid])
            h.deliver(tid)
            self.assertEqual(h.state(tid), "SUBMITTED")
            with self.assertRaises(MtoError):
                h.e.approve(h.lead(tid), h.wf, tid, "self approval")
            h.approve(tid)

        self.assertEqual(h.wf_state(), "RUNNING")
        h.e.finalize(h.who("orchestrator"), h.wf, "All three teams delivered.")
        self.assertEqual(h.wf_state(), "COMPLETED")
        self.assertEqual([h.state(t) for t in TEAMS], ["COMPLETED"] * 3)
        final = h.inbox("user")
        self.assertEqual(final[-1]["message_type"], "FINAL_DELIVERY")
        self.assertEqual([d["team"] for d in final[-1]["context"]["deliverables"]], TEAMS)

        completed = [e["data"]["team"] for e in h.events("team_work_completed")]
        submitted = [e["data"]["team"] for e in h.events("deliverable_submitted")]
        approved = [e["data"]["team"] for e in h.events("deliverable_approved")]
        self.assertEqual(completed, TEAMS)
        self.assertEqual(submitted, TEAMS)
        self.assertEqual(approved, TEAMS)
        self.assertEqual(cross_team(h), [])


class T2CrossTeamRestriction(unittest.TestCase):
    def setUp(self):
        self.h = Harness(linear())
        self.h.start()

    def assertDenied(self, sender, to, mtype="QUESTION"):
        with self.assertRaises(GatewayDenied):
            self.h.e.send(self.h.who(sender), self.h.wf, to, mtype, context={"text": "hi"})

    def test_cross_team_routes_are_rejected(self):
        self.assertDenied("team_a_dev", "team_b_dev")
        self.assertDenied("team_b_dev", "team_a_dev")
        self.assertDenied("team_a_lead", "team_b_lead", "TEAM_STATUS")
        self.assertDenied("team_a_dev", "orchestrator", "TEAM_STATUS")
        self.assertDenied("orchestrator", "team_a_dev", "TEAM_STATUS")
        self.assertDenied("team_a_lead", "orchestrator", "APPROVAL")
        self.assertDenied("team_a_lead", "orchestrator", "HANDOFF")
        self.assertEqual(self.h.inbox("team_b_dev"), [])
        self.assertEqual(len(self.h.events("gateway_denied")), 7)
        self.assertEqual(cross_team(self.h), [])

    def test_internal_and_leader_routes_are_allowed(self):
        h = self.h
        h.e.send(h.who("team_a_dev"), h.wf, "team_a_qa", "REVIEW_REQUEST", context={"text": "review my patch"})
        h.e.send(h.who("team_a_qa"), h.wf, "team_a_lead", "FINDING", context={"text": "edge case"})
        h.e.send(h.who("team_a_lead"), h.wf, "orchestrator", "TEAM_STATUS", context={"progress": "50%"})
        self.assertEqual(h.inbox("team_a_qa")[0]["message_type"], "REVIEW_REQUEST")
        self.assertEqual(len(h.inbox("orchestrator")), 2)  # start notice + status

    def test_team_internals_are_scoped(self):
        h = self.h
        h.work("team_a")
        self.assertEqual(h.e.task_list(h.who("team_b_dev"), h.wf), [])
        with self.assertRaises(MtoError):
            h.e.task_list(h.who("orchestrator"), h.wf)
        with self.assertRaises(MtoError):
            h.e.report_issue(h.who("team_b_dev"), h.wf, ["team_a"], "high", "bug", "x", EVIDENCE)


class T3ValidRevision(unittest.TestCase):
    def test_issue_flows_through_leaders_and_orchestrator(self):
        h = Harness(linear())
        h.start()
        h.deliver("team_a")
        h.approve("team_a")
        h.work("team_b")

        h.e.send(h.who("team_b_dev"), h.wf, "team_b_lead", "ISSUE_REPORT",
                 context={"summary": "login accepts empty password"}, evidence=EVIDENCE)
        iid = h.e.report_issue(h.lead("team_b"), h.wf, ["team_a"], "high", "security",
                               "Login accepts an empty password", EVIDENCE)
        self.assertEqual(h.state("team_b"), "BLOCKED")
        h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "accept", "reproduced", sections=["api"])
        self.assertEqual(h.state("team_a"), "REVISION_REQUESTED")

        request = [m for m in h.inbox("team_a_lead") if m["message_type"] == "REVISION_REQUEST"][0]
        self.assertEqual(request["context"]["responsible_agents"], ["team_a_dev"])
        self.assertEqual(request["referenced_deliverable_id"], "DLV-team_a")
        h.e.start_revision(h.lead("team_a"), h.wf)
        h.e.send(h.lead("team_a"), h.wf, "team_a_dev", "REVISION_REQUEST", context={"issue": iid})
        unread = h.e.gw.unread_counts(h.wf)
        self.assertIn("team_a_dev", unread)
        self.assertNotIn("team_a_qa", unread)  # only the responsible agent is reactivated

        h.revise("team_a", [iid])
        h.approve("team_a")
        handoff = [m for m in h.inbox("team_b_lead") if m["message_type"] == "HANDOFF"][-1]
        self.assertEqual((handoff["context"]["kind"], handoff["deliverable_version"]), ("revalidation", 2))
        self.assertEqual(h.wf_state(), "REVALIDATING")
        h.e.review_upstream(h.lead("team_b"), h.wf, "team_a", 2, True, "empty password now rejected",
                            resolves=[iid])
        self.assertEqual(h.e._issue(h.wf, iid)["status"], "resolved")
        self.assertEqual(h.state("team_b"), "ACTIVE")

        history = h.e.history(h.wf, "team_a")
        self.assertEqual([(v["version"], v["status"]) for v in history], [(1, "superseded"), (2, "approved")])
        self.assertEqual(history[1]["revision_reason"], "fixed reported issue")
        self.assertEqual(h.e.deliverable(h.who("orchestrator"), h.wf, "team_a", 1)["content"]["objective"],
                         "team_a objective")

        path = [(m["sender_agent"], m["recipient_agent"], m["message_type"]) for m in h.messages(scope="cross")
                if m["message_type"] in ("ISSUE_REPORT", "REVISION_REQUEST", "REVISION_SUBMITTED", "HANDOFF")]
        self.assertIn(("team_b_lead", "orchestrator", "ISSUE_REPORT"), path)
        self.assertIn(("orchestrator", "team_a_lead", "REVISION_REQUEST"), path)
        self.assertIn(("team_a_lead", "orchestrator", "REVISION_SUBMITTED"), path)
        self.assertEqual(path[-1], ("orchestrator", "team_b_lead", "HANDOFF"))
        self.assertEqual(cross_team(h), [])

        h.e.complete_work(h.lead("team_b"), h.wf)
        h.e.submit(h.lead("team_b"), h.wf, h.content("team_b"))
        h.approve("team_b")
        self.assertEqual(h.e.approved(h.wf, "team_b")["based_on"], {"team_a": 2})


class T4InvalidRevision(unittest.TestCase):
    def setUp(self):
        self.h = Harness(linear())
        self.h.start()
        self.h.deliver("team_a")
        self.h.approve("team_a")
        self.h.work("team_b")

    def test_issue_without_evidence_cannot_be_accepted(self):
        h = self.h
        iid = h.e.report_issue(h.lead("team_b"), h.wf, ["team_a"], "high", "architecture",
                               "The design feels wrong", [])
        report = [m for m in h.inbox("orchestrator") if m["message_type"] == "ISSUE_REPORT"][0]
        self.assertEqual(report["context"]["evidence_problems"], ["no evidence supplied"])
        with self.assertRaises(MtoError):
            h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "accept", "looks plausible")

        h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "clarify", "Which component and what failure?")
        reply = h.inbox("team_b_lead")[-1]
        self.assertEqual((reply["message_type"], reply["context"]["kind"]), ("REJECTION", "clarification"))
        h.e.add_evidence(h.lead("team_b"), h.wf, iid, [{"type": "opinion", "detail": "still feels wrong"}])
        h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "reject", "an opinion is not a defect")

        self.assertEqual(h.e._issue(h.wf, iid)["status"], "rejected")
        self.assertEqual(h.state("team_b"), "ACTIVE")
        self.assertEqual(h.state("team_a"), "APPROVED")
        self.assertEqual(h.e.team(h.wf, "team_a")["revision_cycles"], 0)

        with self.assertRaises(MtoError):  # same issue, no new evidence
            h.e.report_issue(h.lead("team_b"), h.wf, ["team_a"], "high", "architecture",
                             "The design feels wrong!", [])

    def test_duplicate_live_issue_is_refused(self):
        h = self.h
        h.e.report_issue(h.lead("team_b"), h.wf, ["team_a"], "high", "security", "Empty password", EVIDENCE)
        with self.assertRaises(MtoError) as err:
            h.e.report_issue(h.lead("team_b"), h.wf, ["team_a"], "high", "security", "empty  password.", EVIDENCE)
        self.assertIn("duplicate of ISS-1", str(err.exception))

    def test_issue_cannot_target_downstream_or_unrelated_team(self):
        h = self.h
        with self.assertRaises(MtoError):
            h.e.report_issue(h.lead("team_b"), h.wf, ["team_c"], "high", "bug", "x", EVIDENCE)


class T5MultipleUpstreamTeams(unittest.TestCase):
    def test_corrections_follow_dependency_order(self):
        h = Harness(config(team("team_a"), team("team_b", ["team_a"]), team("team_c", ["team_a", "team_b"])))
        h.start()
        for tid in ("team_a", "team_b"):
            h.deliver(tid)
            h.approve(tid)
        h.work("team_c")

        iid = h.e.report_issue(h.lead("team_c"), h.wf, ["team_b", "team_a"], "critical", "integration",
                               "Token format differs between auth and gateway", EVIDENCE)
        h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "accept", "both sides must change")
        self.assertEqual(h.state("team_a"), "REVISION_REQUESTED")
        self.assertEqual(h.state("team_b"), "APPROVED")
        self.assertEqual(h.wf_state(), "REVISION_PENDING")

        h.revise("team_a", [iid])
        h.approve("team_a")
        self.assertEqual(h.state("team_b"), "REVISION_REQUESTED")
        self.assertEqual(h.e.history(h.wf, "team_b")[0]["status"], "stale")
        self.assertEqual(h.state("team_c"), "BLOCKED")
        with self.assertRaises(MtoError):  # team_b must revalidate team_a v2 first
            h.e.task_add(h.lead("team_b"), h.wf, "fix", "team_b_dev")

        h.revise("team_b", [iid])
        h.approve("team_b")
        self.assertEqual(h.e.approved(h.wf, "team_b")["based_on"], {"team_a": 2})

        requests = h.messages(message_type="REVISION_REQUEST", scope="cross")
        approvals = h.messages(message_type="APPROVAL")
        self.assertEqual([m["recipient_agent"] for m in requests], ["team_a_lead", "team_b_lead"])
        a_v2_approved = [m for m in approvals if m["recipient_agent"] == "team_a_lead"][-1]
        self.assertGreater(requests[1]["seq"], a_v2_approved["seq"])

        self.assertEqual(h.e._issue(h.wf, iid)["status"], "revalidating")
        for dep in ("team_a", "team_b"):
            h.e.review_upstream(h.lead("team_c"), h.wf, dep, 2, True, "formats now match", resolves=[iid])
        self.assertEqual(h.e._issue(h.wf, iid)["status"], "resolved")
        self.assertEqual(h.state("team_c"), "ACTIVE")
        self.assertEqual(cross_team(h), [])


class T6SessionRecovery(unittest.TestCase):
    def test_workflow_resumes_after_orchestrator_restart(self):
        h = Harness(linear())
        h.start()
        h.deliver("team_a")
        h.inbox("team_a_lead")
        h.store.close()  # the orchestrator process dies; nothing in memory survives

        r = Harness.reopen(h.path, h.wf)
        self.assertEqual(r.wf_state(), "REVIEWING")
        self.assertEqual(r.state("team_a"), "SUBMITTED")
        self.assertEqual(r.e.history(r.wf, "team_a")[0]["status"], "submitted")
        pending = r.inbox("orchestrator")
        self.assertIn("HANDOFF", [m["message_type"] for m in pending])
        self.assertEqual(r.inbox("team_a_lead"), [])  # already-read messages are not replayed

        r.approve("team_a")
        self.assertEqual(r.state("team_b"), "ACTIVE")
        r.deliver("team_b")
        r.approve("team_b")
        self.assertEqual(r.e.approved(r.wf, "team_a")["version"], 1)


class T7InfiniteRevisionPrevention(unittest.TestCase):
    def test_review_round_limit_escalates_without_approving(self):
        h = Harness(linear(max_review_rounds=2))
        h.start()
        h.work("team_a")
        h.e.complete_work(h.lead("team_a"), h.wf)
        for _ in range(2):
            with self.assertRaises(MtoError):
                h.e.submit(h.lead("team_a"), h.wf, {"objective": "incomplete"})
        self.assertEqual(h.state("team_a"), "BLOCKED")
        self.assertEqual(h.wf_state(), "BLOCKED")
        esc = h.e.status(h.wf)["escalations"][0]
        self.assertEqual((esc["reason"], esc["status"]), ("review_rounds_exhausted", "open"))
        self.assertIsNone(h.e.approved(h.wf, "team_a"))
        with self.assertRaises(MtoError):
            h.e.submit(h.lead("team_a"), h.wf, h.content("team_a"))
        self.assertIn("BLOCKER", [m["message_type"] for m in h.inbox("user")])

        with self.assertRaises(MtoError):  # only the human may resolve escalations
            h.e.resolve_escalation(h.who("orchestrator"), h.wf, esc["escalation_id"], "retry")
        h.e.resolve_escalation(h.who("user"), h.wf, esc["escalation_id"], "retry", "one more try")
        self.assertEqual(h.state("team_a"), "ACTIVE")
        h.e.complete_work(h.lead("team_a"), h.wf)
        h.e.submit(h.lead("team_a"), h.wf, h.content("team_a"))
        h.approve("team_a")
        self.assertEqual(h.state("team_b"), "ACTIVE")

    def test_revision_cycle_limit_escalates_with_disagreement(self):
        h = Harness(linear(max_revision_cycles=1))
        h.start()
        h.deliver("team_a")
        h.approve("team_a")
        h.work("team_b")
        iid = h.e.report_issue(h.lead("team_b"), h.wf, ["team_a"], "high", "security", "Empty password", EVIDENCE)
        h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "accept", "reproduced")
        h.revise("team_a", [iid])
        h.approve("team_a")
        still = [{"type": "test_output", "detail": "test_empty still fails on v2"}]
        h.e.review_upstream(h.lead("team_b"), h.wf, "team_a", 2, False, "not fixed", unresolved=iid,
                            evidence=still)

        self.assertEqual(h.e._issue(h.wf, iid)["status"], "escalated")
        self.assertEqual(h.wf_state(), "BLOCKED")
        esc = h.store.one("SELECT * FROM escalations WHERE workflow_id=?", (h.wf,))
        self.assertEqual(esc["reason"], "revision_cycles_exhausted")
        self.assertEqual([v["version"] for v in esc["details"]["target_versions"]], [1, 2])
        self.assertIn(still[0], esc["details"]["reporter_evidence"])
        self.assertEqual(h.e.team(h.wf, "team_a")["revision_cycles"], 1)

        h.e.resolve_escalation(h.who("user"), h.wf, esc["escalation_id"], "dismiss", "acceptable for v1")
        self.assertEqual(h.e._issue(h.wf, iid)["status"], "dismissed")
        self.assertEqual(h.state("team_b"), "ACTIVE")


class T8StaleDeliverablePrevention(unittest.TestCase):
    def test_revised_upstream_invalidates_downstream_work(self):
        h = Harness(linear())
        h.start()
        h.deliver("team_a")
        h.approve("team_a")
        h.deliver("team_b")
        h.approve("team_b")
        h.work("team_c")

        iid = h.e.request_revision(h.who("orchestrator"), h.wf, "team_a", "API naming inconsistent with team_c")
        self.assertEqual(h.state("team_b"), "APPROVED")
        h.revise("team_a", [iid])
        h.approve("team_a")

        self.assertEqual(h.state("team_b"), "ACTIVE")
        self.assertEqual(h.e.history(h.wf, "team_b")[0]["status"], "stale")
        self.assertEqual(h.state("team_c"), "BLOCKED")
        self.assertEqual(h.e.team(h.wf, "team_b")["revalidation"][0]["version"], 2)
        self.assertEqual([e["data"]["team"] for e in h.events("approval_invalidated")], ["team_b"])
        with self.assertRaises(MtoError):
            h.e.complete_work(h.lead("team_b"), h.wf)  # team_a v2 not reviewed yet
        with self.assertRaises(MtoError):
            h.e.finalize(h.who("orchestrator"), h.wf, "too early")

        h.deliver("team_b", revision_reason="revalidated against team_a v2", changed_sections=["api"])
        h.approve("team_b")
        self.assertEqual([(v["version"], v["status"]) for v in h.e.history(h.wf, "team_b")],
                         [(1, "superseded"), (2, "approved")])
        self.assertEqual(h.state("team_c"), "ACTIVE")
        self.assertEqual(h.e.team(h.wf, "team_c")["revalidation"][0]["version"], 2)

    def test_submitted_work_on_old_upstream_cannot_be_approved(self):
        h = Harness(linear())
        h.start()
        h.deliver("team_a")
        h.approve("team_a")
        h.deliver("team_b")
        iid = h.e.request_revision(h.who("orchestrator"), h.wf, "team_a", "missing rate limits")
        with self.assertRaises(MtoError):
            h.approve("team_b")  # upstream is under revision
        h.revise("team_a", [iid])
        h.approve("team_a")
        self.assertEqual(h.e.history(h.wf, "team_b")[0]["status"], "stale")
        self.assertEqual(h.state("team_b"), "ACTIVE")


class T9ParallelIndependentWork(unittest.TestCase):
    def fanout(self, groups):
        h = Harness(config(team("team_a"), team("team_b", ["team_a"]), team("team_c", ["team_a"]), groups=groups))
        h.start()
        h.deliver("team_a")
        h.approve("team_a")
        return h

    def test_parallel_only_when_graph_authorizes(self):
        h = self.fanout([["team_b", "team_c"]])
        self.assertEqual((h.state("team_b"), h.state("team_c")), ("ACTIVE", "ACTIVE"))
        h.work("team_c")
        h.work("team_b")

    def test_sequential_without_authorization(self):
        h = self.fanout(None)
        self.assertEqual((h.state("team_b"), h.state("team_c")), ("ACTIVE", "PENDING"))
        h.deliver("team_b")
        h.approve("team_b")
        self.assertEqual(h.state("team_c"), "ACTIVE")

    def test_graph_rejects_unsafe_configs(self):
        with self.assertRaisesRegex(MtoError, "cannot run in parallel"):
            Harness(config(team("team_a"), team("team_b", ["team_a"]), groups=[["team_a", "team_b"]]))
        with self.assertRaisesRegex(MtoError, "circular dependency"):
            Harness(config(team("team_a", ["team_b"]), team("team_b", ["team_a"])))


if __name__ == "__main__":
    unittest.main()
