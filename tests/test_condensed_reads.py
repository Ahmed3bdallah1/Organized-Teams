"""Junior and mid-level members read a condensed view of a deliverable by default; leaders, seniors and the
orchestrator always read everything."""
import unittest

from harness import Harness, config, team

FULL_ONLY = ("decisions", "completed_work", "verification_results", "acceptance_criteria_results", "risks")


def project():
    cfg = config(team("a", members=("mid", "junior", "senior")), team("b", ["a"], members=("mid", "junior", "senior")))
    for member in cfg["teams"][0]["members"] + cfg["teams"][1]["members"]:
        member["level"] = member["specialty"] if member["specialty"] in ("junior", "senior") else "mid"
    h = Harness(cfg)
    h.start()
    h.deliver("a")
    h.approve("a")
    return h


class CondensedForLowerLevels(unittest.TestCase):
    def setUp(self):
        self.h = project()

    def read(self, agent, **kw):
        return self.h.e.deliverable(self.h.who(agent), self.h.wf, "a", **kw)

    def test_junior_and_mid_members_get_the_core_and_a_list_of_what_was_left_out(self):
        for agent in ("b_junior", "b_mid"):
            d = self.read(agent)
            self.assertTrue(d["condensed"], agent)
            for kept in ("objective", "summary", "requirement_ids", "next_team_instructions", "known_limitations",
                         "assumptions", "dependencies"):
                self.assertIn(kept, d["content"], kept)
            for dropped in FULL_ONLY:
                self.assertNotIn(dropped, d["content"], dropped)
                self.assertIn(dropped, d["omitted"], dropped)
            self.assertEqual(d["status"], "approved")

    def test_a_member_can_ask_for_everything(self):
        d = self.read("b_mid", full=True)
        self.assertNotIn("condensed", d)
        self.assertIn("verification_results", d["content"])

    def test_seniors_leaders_and_the_orchestrator_always_read_everything(self):
        for agent in ("b_senior", "b_lead", "orchestrator"):
            d = self.read(agent)
            self.assertNotIn("condensed", d, agent)
            self.assertIn("verification_results", d["content"], agent)

    def test_the_leaders_assignment_message_still_carries_the_full_content(self):
        sent = self.h.messages(recipient_agent="b_lead", message_type="TEAM_ASSIGNMENT")[0]["context"]
        self.assertIn("verification_results", sent["upstream_deliverables"][0]["content"])

    def test_the_stored_deliverable_is_not_changed_by_a_condensed_read(self):
        self.read("b_junior")
        self.assertIn("verification_results", self.h.e.approved(self.h.wf, "a")["content"])
