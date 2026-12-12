"""Seniority inside a team: a junior's task is finished only after a senior (or the leader) reviews it."""
import unittest

from harness import Harness, config, team
from mto.model import MtoError


def leveled_team():
    t = team("team_a", members=("senior", "mid", "junior"))
    for member in t["members"]:
        member["level"] = member["specialty"]
    return t


class SeniorReview(unittest.TestCase):
    def setUp(self):
        self.h = Harness(config(leveled_team()))
        self.h.start()
        self.lead = self.h.lead("team_a")

    def unread(self, agent_id):
        return self.h.e.inbox(self.h.who(agent_id), self.h.wf, peek=True)

    def test_junior_task_needs_a_senior_reviewer(self):
        e, wf = self.h.e, self.h.wf
        with self.assertRaisesRegex(MtoError, "needs a reviewer"):
            e.task_add(self.lead, wf, "add endpoint", "team_a_junior")
        with self.assertRaisesRegex(MtoError, "senior"):
            e.task_add(self.lead, wf, "add endpoint", "team_a_junior", reviewer="team_a_mid")
        with self.assertRaisesRegex(MtoError, "cannot review their own"):
            e.task_add(self.lead, wf, "refactor", "team_a_mid", reviewer="team_a_mid")
        e.task_add(self.lead, wf, "add endpoint", "team_a_junior", reviewer="team_a_senior")
        e.task_add(self.lead, wf, "add job", "team_a_junior", reviewer="team_a_lead")

    def test_done_by_owner_goes_to_review_until_the_reviewer_approves(self):
        e, wf = self.h.e, self.h.wf
        tid = e.task_add(self.lead, wf, "add endpoint", "team_a_junior", reviewer="team_a_senior")
        junior, senior = self.h.who("team_a_junior"), self.h.who("team_a_senior")

        e.task_update(junior, wf, tid, "done", "tests pass")
        self.assertEqual(self.status(tid), "in_review")
        self.assertEqual(self.unread("team_a_senior")[-1]["message_type"], "REVIEW_REQUEST")
        with self.assertRaisesRegex(MtoError, "open tasks"):
            e.complete_work(self.lead, wf)

        e.task_update(senior, wf, tid, "in_progress", "missing the 409 case")
        self.assertEqual(self.status(tid), "in_progress")
        self.assertEqual(self.unread("team_a_junior")[-1]["message_type"], "REVIEW_RESULT")

        e.task_update(junior, wf, tid, "done", "409 case added")
        e.task_update(senior, wf, tid, "done", "approved")
        self.assertEqual(self.status(tid), "done")

    def test_reviewer_acts_only_on_tasks_in_review(self):
        e, wf = self.h.e, self.h.wf
        tid = e.task_add(self.lead, wf, "add endpoint", "team_a_junior", reviewer="team_a_senior")
        with self.assertRaisesRegex(MtoError, "in review"):
            e.task_update(self.h.who("team_a_senior"), wf, tid, "done")
        with self.assertRaisesRegex(MtoError, "only the owner"):
            e.task_update(self.h.who("team_a_mid"), wf, tid, "done")

    def test_tasks_without_reviewer_are_unchanged(self):
        e, wf = self.h.e, self.h.wf
        tid = e.task_add(self.lead, wf, "write migration", "team_a_mid")
        e.task_update(self.h.who("team_a_mid"), wf, tid, "done")
        self.assertEqual(self.status(tid), "done")

    def status(self, tid):
        return self.h.store.one("SELECT status FROM tasks WHERE workflow_id=? AND task_id=?",
                                (self.h.wf, tid))["status"]


if __name__ == "__main__":
    unittest.main()
