"""The global execution rules every team follows: what a deliverable must carry, who reviews member work, limits on
discussion, one agent per file at a time, revisions that wake only affected agents, completion stages and the
project's mandatory gates."""
import importlib.util
import os
import unittest
from pathlib import Path

from harness import Harness, config, team
from mto.cli import report_markdown
from mto.model import Graph, MtoError

spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parent.parent / "hooks" / "guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def solo(**limits):
    h = Harness(config(team("solo"), **limits))
    h.start()
    return h


def submit_body(h, tid="solo"):
    h.work(tid)
    h.e.complete_work(h.lead(tid), h.wf)
    return h.content(tid)


class DeliverableRecord(unittest.TestCase):  # many refused submissions in a row, so the round limit is raised
    def refused(self, h, body):
        with self.assertRaises(MtoError) as raised:
            h.e.submit(h.lead("solo"), h.wf, body)
        return str(raised.exception)

    def test_summary_and_related_requirement_ids_are_required(self):
        h = solo(max_review_rounds=99)
        body = submit_body(h)
        for field in ("summary", "requirement_ids"):
            missing = {k: v for k, v in body.items() if k != field}
            self.assertIn(f"missing fields: {field}", self.refused(h, missing))
        self.assertIn("requirement_ids must not be empty", self.refused(h, {**body, "requirement_ids": []}))
        self.assertIn("requirement_ids must be a list of requirement IDs",
                      self.refused(h, {**body, "requirement_ids": ["FR-1", " "]}))
        h.e.submit(h.lead("solo"), h.wf, body)

    def test_each_test_entry_says_what_was_run_or_why_it_was_not(self):
        h = solo(max_review_rounds=99)
        body = submit_body(h)
        cases = [
            ([{"check": "unit tests", "result": "42 passed"}], "verification_results[0] must name the command"),
            ([{"check": "e2e", "result": "not_run"}], "verification_results[0] was not run: give the reason"),
            ([{"command": "pytest", "result": "42 passed"}], "verification_results[0] needs a check name"),
            (["unit tests passed"], "verification_results[0] must be an object"),
        ]
        for entries, expected in cases:
            self.assertIn(expected, self.refused(h, {**body, "verification_results": entries}), entries)
        not_run = [{"check": "device test", "result": "not_run", "reason": "no emulator on this machine"}]
        self.assertIn("known_limitations must record", self.refused(h, {**body, "verification_results": not_run}))
        h.e.submit(h.lead("solo"), h.wf, {**body, "verification_results": not_run,
                                          "known_limitations": ["device tests were not run: no emulator"]})


class LeaderReviewsEveryMember(unittest.TestCase):
    def setUp(self):
        self.h = solo()
        self.lead, self.dev, self.qa = self.h.lead("solo"), self.h.who("solo_dev"), self.h.who("solo_qa")

    def test_a_members_own_done_is_not_a_review(self):
        task = self.h.e.task_add(self.lead, self.h.wf, "build it", "solo_dev")
        self.h.e.task_update(self.dev, self.h.wf, task, "done", "built and tested")
        with self.assertRaisesRegex(MtoError, f"not reviewed.*{task}"):
            self.h.e.complete_work(self.lead, self.h.wf)
        self.h.e.task_update(self.lead, self.h.wf, task, "done", "read the diff and ran the tests")
        self.h.e.complete_work(self.lead, self.h.wf)

    def test_a_reviewers_approval_counts(self):
        task = self.h.e.task_add(self.lead, self.h.wf, "build it", "solo_dev", reviewer="solo_qa")
        self.h.e.task_update(self.dev, self.h.wf, task, "done", "built")
        with self.assertRaisesRegex(MtoError, "open tasks"):
            self.h.e.complete_work(self.lead, self.h.wf)
        self.h.e.task_update(self.qa, self.h.wf, task, "done", "ran it")
        self.h.e.complete_work(self.lead, self.h.wf)

    def test_the_leaders_own_tasks_need_no_second_reviewer(self):
        task = self.h.e.task_add(self.lead, self.h.wf, "coordinate", "solo_lead")
        self.h.e.task_update(self.lead, self.h.wf, task, "done", "done")
        self.h.e.complete_work(self.lead, self.h.wf)


class DiscussionLimit(unittest.TestCase):
    def setUp(self):
        self.h = solo(max_discussion_messages=4)
        self.dev, self.qa = self.h.who("solo_dev"), self.h.who("solo_qa")

    def talk(self, sender, to, kind, task_id=None):
        return self.h.e.send(sender, self.h.wf, to, kind, context={"text": "x"}, task_id=task_id)

    def test_a_pair_stops_after_the_limit_and_must_take_it_to_the_leader(self):
        for i in range(2):
            self.talk(self.dev, "solo_qa", "QUESTION")
            self.talk(self.qa, "solo_dev", "ANSWER")
        with self.assertRaisesRegex(MtoError, "discussion limit.*BLOCKER"):
            self.talk(self.dev, "solo_qa", "QUESTION")
        self.talk(self.dev, "solo_lead", "BLOCKER")
        self.talk(self.dev, "solo_lead", "QUESTION")

    def test_threads_are_counted_per_task(self):
        for _ in range(4):
            self.talk(self.dev, "solo_qa", "NOTE", task_id="T-9")
        self.talk(self.dev, "solo_qa", "NOTE", task_id="T-8")
        self.talk(self.dev, "solo_qa", "NOTE")

    def test_sending_work_back_for_review_counts_too(self):
        h = solo(max_discussion_messages=2)
        lead, dev, qa = h.lead("solo"), h.who("solo_dev"), h.who("solo_qa")
        task = h.e.task_add(lead, h.wf, "build it", "solo_dev", reviewer="solo_qa")
        h.e.task_update(dev, h.wf, task, "done", "v1")
        h.e.task_update(qa, h.wf, task, "in_progress", "fix the edge case")
        h.e.task_update(dev, h.wf, task, "done", "v2")
        with self.assertRaisesRegex(MtoError, "discussion limit"):
            h.e.task_update(qa, h.wf, task, "in_progress", "still wrong")
        h.e.task_update(qa, h.wf, task, "done", "good enough, noted as a limitation")


class OneAgentPerFile(unittest.TestCase):
    def setUp(self):
        self.h = Harness(config(team("a"), team("b"), groups=[["a", "b"]]))
        self.h.start()
        self.a, self.b = self.h.lead("a"), self.h.lead("b")

    def claim(self, lead, title, owner, *paths):
        return self.h.e.task_add(lead, self.h.wf, title, owner, paths=list(paths))

    def test_overlapping_claims_by_different_agents_are_refused_across_teams(self):
        first = self.claim(self.a, "api", "a_dev", "src/api/*")
        with self.assertRaisesRegex(MtoError, f"overlap.*{first}.*a_dev"):
            self.claim(self.b, "users", "b_dev", "src/api/users.py")
        self.claim(self.b, "ui", "b_dev", "src/ui/*")
        self.claim(self.a, "api tests", "a_dev", "src/api/test_*.py")

    def test_finishing_a_task_releases_its_files(self):
        first = self.claim(self.a, "api", "a_dev", "src/api/*")
        self.h.e.task_update(self.h.who("a_dev"), self.h.wf, first, "done", "built")
        self.claim(self.b, "users", "b_dev", "src/api/users.py")

    def test_a_duplicate_open_task_in_a_team_is_refused(self):
        first = self.h.e.task_add(self.a, self.h.wf, "Write the API tests", "a_dev")
        with self.assertRaisesRegex(MtoError, f"duplicate of {first}"):
            self.h.e.task_add(self.a, self.h.wf, "  write the  api TESTS ", "a_qa")
        self.h.e.task_add(self.b, self.h.wf, "Write the API tests", "b_dev")

    def test_reassigning_into_a_conflict_is_refused(self):
        self.claim(self.a, "api", "a_dev", "src/api/*")
        moved = self.claim(self.a, "users", "a_dev", "src/api/users.py")  # the same owner may overlap itself
        self.claim(self.b, "ui", "b_dev", "src/ui/*")
        with self.assertRaisesRegex(MtoError, "overlap"):
            self.h.e.task_reassign(self.a, self.h.wf, moved, "a_qa")


class GuardKeepsOffClaimedFiles(unittest.TestCase):
    def setUp(self):
        self.h = Harness(config(team("a"), team("b"), groups=[["a", "b"]]))
        self.h.start()
        self.claimed = self.h.e.task_add(self.h.lead("a"), self.h.wf, "api", "a_dev", paths=["src/api/*"])

    def write(self, agent, path, home=None):
        env = {"MTO_AGENT": agent, "MTO_HOME": home or os.path.dirname(self.h.path), "MTO_WORKFLOW": self.h.wf}
        return guard.check(env, {"tool_name": "Write", "cwd": "C:/work", "tool_input": {"file_path": f"C:/work/{path}"}})

    def test_another_agents_claimed_file_is_refused_and_everything_else_is_allowed(self):
        refused = self.write("b_dev", "src/api/users.py")
        self.assertIn(self.claimed, refused)
        self.assertIn("a_dev", refused)
        self.assertIsNone(self.write("a_dev", "src/api/users.py"))
        self.assertIsNone(self.write("b_dev", "src/ui/main.py"))

    @unittest.skipUnless(os.name == "nt", "path case only differs on case-insensitive file systems")
    def test_a_different_letter_case_does_not_get_past_a_claim_on_windows(self):
        self.assertIn(self.claimed, self.write("b_dev", "SRC/API/users.py"))

    def test_a_finished_task_releases_the_file_and_a_missing_state_file_never_blocks_work(self):
        self.h.e.task_update(self.h.who("a_dev"), self.h.wf, self.claimed, "done", "built")
        self.assertIsNone(self.write("b_dev", "src/api/users.py"))
        self.assertIsNone(self.write("b_dev", "src/api/users.py", home="C:/no/such/folder"))


class OnlyAffectedAgentsAreWoken(unittest.TestCase):
    def setUp(self):
        self.h = Harness(config(team("a"), team("b", ["a"])))
        self.h.start()
        for tid in ("a", "b"):
            self.h.deliver(tid)
            self.h.approve(tid)
        self.iid = self.h.e.request_revision(self.h.who("orchestrator"), self.h.wf, "b", "wrong rounding",
                                             sections=["api"])
        self.h.e.start_revision(self.h.lead("b"), self.h.wf)
        self.lead = self.h.lead("b")

    def test_waking_someone_else_needs_a_stated_reason(self):
        self.h.e.task_add(self.lead, self.h.wf, "fix rounding", "b_dev")
        self.h.e.task_add(self.lead, self.h.wf, "coordinate", "b_lead")
        with self.assertRaisesRegex(MtoError, "not affected.*--because"):
            self.h.e.task_add(self.lead, self.h.wf, "re-test", "b_qa")
        task = self.h.e.task_add(self.lead, self.h.wf, "re-test", "b_qa", because="the rounding change touches its tests")
        self.assertTrue(self.h.events("task_added_outside_affected"))
        self.assertIn(task, [e["data"].get("task") for e in self.h.events("task_added_outside_affected")])

    def test_a_revision_that_names_nobody_is_unrestricted(self):
        h = Harness(config(team("a"), team("b", ["a"])))
        h.start()
        h.deliver("a")
        h.approve("a")
        h.deliver("b", contributors={})
        h.approve("b")
        h.e.request_revision(h.who("orchestrator"), h.wf, "b", "wrong rounding")
        h.e.start_revision(h.lead("b"), h.wf)
        h.e.task_add(h.lead("b"), h.wf, "re-test", "b_qa")


class CompletionStages(unittest.TestCase):
    def test_teams_report_the_stage_names_of_the_global_rules(self):
        h = Harness(config(team("a")))
        stage = lambda: h.e.status(h.wf)["teams"][0]["stage"]  # noqa: E731
        self.assertEqual(stage(), "NOT_STARTED")
        h.start()
        self.assertEqual(stage(), "IN_PROGRESS")
        h.work("a")
        h.e.complete_work(h.lead("a"), h.wf)
        self.assertEqual(stage(), "IMPLEMENTATION_COMPLETED")
        h.e.submit(h.lead("a"), h.wf, h.content("a"))
        self.assertEqual(stage(), "SUBMITTED_FOR_REVIEW")
        h.e.validate(h.who("orchestrator"), h.wf, "a")
        self.assertEqual(stage(), "REVIEWING")
        self.assertIn("| a | REVIEWING |", report_markdown(h.e, h.wf))
        h.e.reject(h.who("orchestrator"), h.wf, "a", ["criterion 1 lacks evidence"])
        self.assertEqual(stage(), "REJECTED")
        h.work("a")
        h.e.complete_work(h.lead("a"), h.wf)
        h.e.submit(h.lead("a"), h.wf, h.content("a", revision_reason="added evidence", changed_sections=["api"]))
        h.approve("a")
        self.assertEqual(stage(), "APPROVED")

    def test_revision_and_blocked_stages(self):
        h = Harness(config(team("a"), team("b", ["a"])))
        h.start()
        h.deliver("a")
        h.approve("a")
        h.e.request_revision(h.who("orchestrator"), h.wf, "a", "late contract change")
        stages = {t["team"]: t["stage"] for t in h.e.status(h.wf)["teams"]}
        self.assertEqual(stages, {"a": "REVISION_REQUIRED", "b": "BLOCKED"})


class MandatoryGates(unittest.TestCase):
    @staticmethod
    def cfg(gates=("qa",), ship_after=("qa",), gate=True):
        qa = {**team("qa", ["a"]), "release_gate": gate} if gate else team("qa", ["a"])
        out = config(team("a"), qa, {**team("ship", list(ship_after)), "production_release": True})
        out["required_gates"] = list(gates)
        return out

    def test_a_valid_policy_loads(self):
        Graph(self.cfg())

    def test_every_required_gate_must_exist_and_be_a_gate(self):
        with self.assertRaisesRegex(MtoError, "required_gates.*security"):
            Graph(self.cfg(gates=("qa", "security")))
        with self.assertRaisesRegex(MtoError, "required_gates.*release_gate"):
            Graph(self.cfg(gate=False))

    def test_a_production_release_team_must_come_after_every_required_gate(self):
        with self.assertRaisesRegex(MtoError, "ship.*after.*qa"):
            Graph(self.cfg(ship_after=("a",)))

    def test_finalize_needs_every_required_gate_passed(self):
        h = Harness(self.cfg())
        h.start()
        h.deliver("a")
        h.approve("a")
        h.deliver("qa", outcome="PASS")
        h.approve("qa")
        h.deliver("ship")
        h.approve("ship")
        h.e.finalize(h.who("orchestrator"), h.wf, "done")
        self.assertEqual(h.wf_state(), "COMPLETED")


if __name__ == "__main__":
    unittest.main()
