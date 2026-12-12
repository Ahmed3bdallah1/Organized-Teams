"""An oversight team (the Technical Lead): runs from the start beside every team, must clear each deliverable before
the orchestrator may approve it, allocates the other teams' agents, and submits the final assessment last."""
import unittest

from harness import Harness, config, team
from mto.model import Graph, MtoError

GATE = {"clean": ["APPROVED"], "warnings": ["APPROVED_WITH_WARNINGS"],
        "failing": ["REVISION_REQUIRED", "REJECTED", "BLOCKED"]}
DIMS = ["requirements", "correctness", "architecture", "security", "testing_evidence", "known_limitations"]
DETAILS = {d: f"{d}: compared the deliverable with the plan and the approved contracts" for d in DIMS}
FINAL = {"outcome": "APPROVED", "remaining_limitations": ["no offline mode"], "qa_status": "QA passed all cases"}
EVIDENCE = [{"type": "reproduction", "detail": "the two documents disagree on the amount field (docs/a.md, docs/b.md)"}]
ISSUE_FIELDS = ["component", "impact"]


def oversight(**extra):
    return {**team("tl", members=("arch", "quality")), "oversight": True, "release_gate": GATE,
            "review_dimensions": DIMS, "required_fields": ["remaining_limitations", "qa_status"], **extra}


def cfg(*teams, **extra):
    return config(team("planning"), {**team("build", ["planning"]), **extra}, *teams)


def started(*teams, **extra):
    h = Harness(cfg(oversight(), *teams, **extra))
    h.start()
    return h


def review(h, tid, decision="APPROVED", version=None, **kw):
    version = version or h.e._deliverables(h.wf, tid)[-1]["version"]
    return h.e.technical_review(h.lead("tl"), h.wf, tid, version, decision, "reviewed against the plan",
                                kw.pop("details", DETAILS), **kw)


def allocate_all(h):
    h.e.allocate(h.lead("tl"), h.wf, "build", ["build_dev"], "one developer is enough for this scope")


def clear(h, tid, decision="APPROVED"):
    review(h, tid, decision)
    h.approve(tid)


def through_build(h):
    h.deliver("planning")
    allocate_all(h)
    clear(h, "planning")
    h.deliver("build")
    clear(h, "build")


def review_everything(h, teams=("planning", "build")):
    for tid in teams:
        h.e.review_upstream(h.lead("tl"), h.wf, tid, h.e.approved(h.wf, tid)["version"], True, "domain review done")


class OversightConfig(unittest.TestCase):
    def test_one_oversight_team_that_nothing_depends_on_and_that_has_a_gate(self):
        cases = {
            "only one": cfg(oversight(), {**oversight(), "id": "tl2", "leader": {"id": "tl2_lead"}, "members": []}),
            "depends_on": cfg({**oversight(), "depends_on": ["planning"]}),
            "nothing may depend": config(oversight(), team("build", ["tl"])),
            "release_gate": cfg({k: v for k, v in oversight().items() if k != "release_gate"}),
        }
        for needle, bad in cases.items():
            with self.assertRaisesRegex(MtoError, needle):
                Graph(bad)


class RunsBesideEveryTeam(unittest.TestCase):
    def test_it_starts_with_the_first_team_and_reads_work_that_is_not_yet_approved(self):
        h = started()
        self.assertEqual((h.state("tl"), h.state("planning")), ("ACTIVE", "ACTIVE"))
        h.deliver("planning")
        self.assertEqual(h.e.deliverable(h.lead("tl"), h.wf, "planning")["status"], "submitted")
        with self.assertRaisesRegex(MtoError, "no visible deliverable"):
            h.e.deliverable(h.lead("build"), h.wf, "planning")  # a normal team sees only approved upstream work
        notice = [m for m in h.messages(recipient_agent="tl_lead") if m["message_type"] == "SYSTEM_NOTICE"]
        self.assertEqual([(m["context"]["kind"], m["context"]["team"], m["context"]["version"]) for m in notice
                          if m["context"]["kind"] == "review_requested"], [("review_requested", "planning", 1)])

    def test_the_idle_oversight_team_is_not_flagged_as_timed_out(self):
        h = started()
        h.store.run("UPDATE teams SET activated_at='2000-01-01T00:00:00+00:00' WHERE workflow_id=?", (h.wf,))
        h.e.tick(h.wf)
        flagged = [m["context"]["team"] for m in h.messages(recipient_agent="orchestrator", message_type="BLOCKER")]
        self.assertEqual(flagged, ["planning"])


class ClearanceGate(unittest.TestCase):
    def test_the_orchestrator_cannot_approve_until_the_technical_lead_clears_that_version(self):
        h = started()
        h.deliver("planning")
        with self.assertRaisesRegex(MtoError, "technical review of planning v1"):
            h.approve("planning")
        allocate_all(h)
        review(h, "planning")
        h.approve("planning")
        self.assertEqual(h.state("planning"), "APPROVED")

    def test_a_failing_decision_blocks_approval_and_tells_the_orchestrator_why(self):
        h = started()
        h.deliver("planning")
        allocate_all(h)
        review(h, "planning", "REVISION_REQUIRED", reasons=["the payment flow has no refund path"])
        with self.assertRaisesRegex(MtoError, "REVISION_REQUIRED.*no refund path"):
            h.approve("planning")
        status = [m for m in h.messages(recipient_agent="orchestrator", message_type="TEAM_STATUS")
                  if m["context"].get("kind") == "technical_review"][-1]
        self.assertEqual((status["context"]["decision"], status["context"]["reasons"]),
                         ("REVISION_REQUIRED", ["the payment flow has no refund path"]))
        h.e.reject(h.who("orchestrator"), h.wf, "planning", ["the payment flow has no refund path"])

    def test_a_resubmitted_version_needs_a_fresh_review(self):
        h = started()
        h.deliver("planning")
        allocate_all(h)
        review(h, "planning", "REJECTED", reasons=["scope is wrong"])
        h.e.reject(h.who("orchestrator"), h.wf, "planning", ["scope is wrong"])
        h.work("planning")
        h.e.complete_work(h.lead("planning"), h.wf)
        h.e.submit(h.lead("planning"), h.wf, h.content("planning", revision_reason="scope fixed",
                                                       changed_sections=["scope"]))
        with self.assertRaisesRegex(MtoError, "technical review of planning v2"):
            h.approve("planning")

    def test_every_decision_needs_notes_all_dimensions_and_reasons_when_it_fails(self):
        h = started()
        h.deliver("planning")
        lead = h.lead("tl")
        with self.assertRaisesRegex(MtoError, "decision must be one of"):
            h.e.technical_review(lead, h.wf, "planning", 1, "PASS", "n", DETAILS)
        with self.assertRaisesRegex(MtoError, "testing_evidence"):
            review(h, "planning", details={k: v for k, v in DETAILS.items() if k != "testing_evidence"})
        with self.assertRaisesRegex(MtoError, "needs notes"):
            h.e.technical_review(lead, h.wf, "planning", 1, "APPROVED", " ", DETAILS)
        with self.assertRaisesRegex(MtoError, "needs at least one reason"):
            review(h, "planning", "REJECTED")

    def test_only_the_oversight_leader_reviews_and_only_submitted_current_versions(self):
        h = started()
        with self.assertRaisesRegex(MtoError, "nothing submitted"):
            h.e.technical_review(h.lead("tl"), h.wf, "planning", 1, "APPROVED", "n", DETAILS)
        h.deliver("planning")
        for actor in (h.lead("build"), h.who("tl_arch"), h.who("orchestrator")):
            with self.assertRaises(MtoError):
                h.e.technical_review(actor, h.wf, "planning", 1, "APPROVED", "n", DETAILS)
        with self.assertRaisesRegex(MtoError, "version 1"):
            h.e.technical_review(h.lead("tl"), h.wf, "planning", 2, "APPROVED", "n", DETAILS)
        with self.assertRaisesRegex(MtoError, "another team"):
            h.e.technical_review(h.lead("tl"), h.wf, "tl", 1, "APPROVED", "n", DETAILS)

    def test_teams_without_an_oversight_team_are_not_gated(self):
        h = Harness(config(team("solo")))
        h.start()
        h.deliver("solo")
        h.approve("solo")
        self.assertEqual(h.state("solo"), "APPROVED")


class Allocation(unittest.TestCase):
    def test_teams_that_have_not_started_need_an_allocation_before_anything_is_cleared(self):
        h = started()
        h.deliver("planning")
        with self.assertRaisesRegex(MtoError, "allocate.*build"):
            review(h, "planning")
        allocate_all(h)
        review(h, "planning")

    def test_the_leader_can_only_give_work_to_allocated_agents_and_the_brief_says_so(self):
        h = started()
        h.e.allocate(h.lead("tl"), h.wf, "build", ["build_qa"], "only the tester is needed first")
        h.deliver("planning")
        clear(h, "planning")
        brief = h.messages(recipient_agent="build_lead", message_type="TEAM_ASSIGNMENT")[0]["context"]
        self.assertEqual(brief["allocated_agents"], ["build_qa"])
        h.review_upstream("build")
        lead = h.lead("build")
        with self.assertRaisesRegex(MtoError, "build_dev is not allocated"):
            h.e.task_add(lead, h.wf, "code it", "build_dev")
        h.e.task_add(lead, h.wf, "test it", "build_qa")
        h.e.task_add(lead, h.wf, "coordinate", "build_lead")
        h.e.allocate(h.lead("tl"), h.wf, "build", ["build_qa", "build_dev"], "scope grew")
        h.e.task_add(lead, h.wf, "code it", "build_dev")

    def test_only_the_oversight_leader_allocates_and_only_real_members(self):
        h = started()
        with self.assertRaisesRegex(MtoError, "oversight"):
            h.e.allocate(h.lead("build"), h.wf, "build", ["build_dev"], "r")
        with self.assertRaisesRegex(MtoError, "not members of build"):
            h.e.allocate(h.lead("tl"), h.wf, "build", ["planning_dev"], "r")
        with self.assertRaisesRegex(MtoError, "reason"):
            h.e.allocate(h.lead("tl"), h.wf, "build", ["build_dev"], " ")
        with self.assertRaisesRegex(MtoError, "another team"):
            h.e.allocate(h.lead("tl"), h.wf, "tl", ["tl_arch"], "r")

    def test_an_orchestrator_reassignment_keeps_the_allocation(self):
        h = Harness(cfg(oversight()))
        h.start()
        h.e.allocate(h.lead("tl"), h.wf, "build", ["build_dev"], "r")
        h.e.assign(h.who("orchestrator"), h.wf, "build", "new instructions")
        self.assertEqual(h.e.team(h.wf, "build")["assignment"]["agents"], ["build_dev"])


class FinalAssessment(unittest.TestCase):
    def test_it_is_submitted_last_after_reviewing_every_approved_team(self):
        h = started()
        h.deliver("planning")
        with self.assertRaisesRegex(MtoError, "planning has no approved deliverable"):
            h.work("tl")
            h.e.complete_work(h.lead("tl"), h.wf)
        allocate_all(h)
        clear(h, "planning")
        h.deliver("build")
        review(h, "build")
        h.approve("build")
        notices = [m["context"]["kind"] for m in h.messages(recipient_agent="tl_lead", message_type="SYSTEM_NOTICE")]
        self.assertIn("final_review_ready", notices)
        with self.assertRaisesRegex(MtoError, "not reviewed"):
            h.e.complete_work(h.lead("tl"), h.wf)
        review_everything(h)
        h.e.complete_work(h.lead("tl"), h.wf)
        with self.assertRaisesRegex(MtoError, "remaining_limitations must be stated"):
            h.e.submit(h.lead("tl"), h.wf, h.content("tl", outcome="APPROVED", qa_status="ok"))
        h.e.submit(h.lead("tl"), h.wf, h.content("tl", **FINAL))
        h.approve("tl")
        self.assertEqual(h.wf_state(), "RUNNING")
        h.e.finalize(h.who("orchestrator"), h.wf, "done")
        self.assertEqual(h.wf_state(), "COMPLETED")

    def test_it_cannot_finish_while_any_issue_from_any_team_is_open(self):
        h = Harness(cfg(oversight(), issue_fields=ISSUE_FIELDS))
        h.start()
        through_build(h)
        h.e.report_issue(h.lead("build"), h.wf, ["planning"], "medium", "defect", "scope is vague", EVIDENCE,
                         blocking=False, details={"component": "plan", "impact": "rework"})
        review_everything(h)
        h.work("tl")
        h.e.complete_work(h.lead("tl"), h.wf)
        with self.assertRaisesRegex(MtoError, "ISS-1 is still open"):
            h.e.submit(h.lead("tl"), h.wf, h.content("tl", **FINAL))

    def test_it_cannot_finish_while_another_teams_gate_failed(self):
        h = Harness(cfg(oversight(), {**team("verify", ["build"]), "release_gate": True}))
        h.start()
        h.deliver("planning")
        for tid, agent in (("build", "build_dev"), ("verify", "verify_dev")):
            h.e.allocate(h.lead("tl"), h.wf, tid, [agent], "scope sized")
        clear(h, "planning")
        h.deliver("build")
        clear(h, "build")
        h.deliver("verify", outcome="FAIL")
        clear(h, "verify")
        review_everything(h, ("planning", "build", "verify"))
        h.work("tl")
        h.e.complete_work(h.lead("tl"), h.wf)
        with self.assertRaisesRegex(MtoError, "verify.*outcome is FAIL"):
            h.e.submit(h.lead("tl"), h.wf, h.content("tl", **FINAL))

    def test_credentials_stay_out_of_reviews(self):
        h = Harness(cfg(oversight(secret_scan=True)))
        h.start()
        h.deliver("planning")
        allocate_all(h)
        leak = {**DETAILS, "security": "found the key AKIA" + "IOSFODNN7EXAMPLE in config.py"}
        with self.assertRaisesRegex(MtoError, "AWS access key found at review.details.security") as refused:
            review(h, "planning", details=leak)
        self.assertNotIn("IOSFODNN7EXAMPLE", str(refused.exception))

    def test_a_failing_final_outcome_blocks_the_workflow_and_finalize(self):
        h = started()
        through_build(h)
        review_everything(h)
        h.deliver("tl", **{**FINAL, "outcome": "REVISION_REQUIRED"})
        h.approve("tl")
        self.assertEqual(h.wf_state(), "BLOCKED")
        self.assertEqual([m["context"]["outcome"] for m in h.messages(recipient_agent="orchestrator")
                          if m["context"].get("kind") == "release_gate_failed"], ["REVISION_REQUIRED"])
        self.assertFalse([m for m in h.messages(recipient_agent="orchestrator")
                          if m["context"].get("kind") == "ready_to_finalize"])
        with self.assertRaisesRegex(MtoError, "REVISION_REQUIRED"):
            h.e.finalize(h.who("orchestrator"), h.wf, "x")

    def test_a_revised_team_makes_the_final_assessment_stale(self):
        h = started()
        through_build(h)
        review_everything(h)
        h.deliver("tl", **FINAL)
        h.approve("tl")
        iid = h.e.request_revision(h.who("orchestrator"), h.wf, "build", "late contract change", sections=["api"])
        h.e.start_revision(h.lead("build"), h.wf)
        h.revise("build", [iid])
        review(h, "build")
        h.approve("build")
        self.assertEqual(h.state("tl"), "ACTIVE")
        with self.assertRaisesRegex(MtoError, "revalidate|cannot finalize"):
            h.e.finalize(h.who("orchestrator"), h.wf, "x")

    def test_it_reports_an_issue_against_any_team_through_the_normal_loop(self):
        h = Harness(cfg(oversight(), issue_fields=ISSUE_FIELDS))
        h.start()
        through_build(h)
        iid = h.e.report_issue(h.lead("tl"), h.wf, ["build"], "high", "defect", "API and plan disagree on amounts",
                               EVIDENCE, blocking=False, details={"component": "api", "impact": "wrong totals"})
        h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "accept", "valid", sections=["api"])
        self.assertEqual(h.state("build"), "REVISION_REQUESTED")
        h.e.start_revision(h.lead("build"), h.wf)
        h.revise("build", [iid])
        review(h, "build")
        h.approve("build")
        kinds = [m["context"].get("kind") for m in h.messages(recipient_agent="tl_lead")]
        self.assertIn("revalidation", kinds)
        h.e.review_upstream(h.lead("tl"), h.wf, "build", 2, True, "fixed", resolves=[iid])
        self.assertEqual(h.e._issue(h.wf, iid)["status"], "resolved")


if __name__ == "__main__":
    unittest.main()
