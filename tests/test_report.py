"""What the human reads follows the ADHD reporting rules: the orchestrator's instructions and `mto report`."""
import tempfile
import unittest

from harness import Harness, config, team
from mto.cli import report_markdown
from mto.model import MtoError, inline_config
from mto.runner import render_system_prompt


class OrchestratorReporting(unittest.TestCase):
    def test_orchestrator_always_gets_adhd_reporting_once(self):
        for orchestrator in ({}, {"skills": [{"name": "adhd-reporting", "text": "project version"}]}):
            cfg = inline_config({**config(team("team_a")), "orchestrator": orchestrator}, tempfile.mkdtemp())
            self.assertEqual([s["name"] for s in cfg["orchestrator"]["skills"]].count("adhd-reporting"), 1)
        h = Harness(inline_config(config(team("team_a")), tempfile.mkdtemp()))
        orch = h.store.one("SELECT * FROM agents WHERE workflow_id=? AND agent_id='orchestrator'", (h.wf,))
        self.assertIn("### Skill: adhd-reporting", render_system_prompt(h.e, h.wf, orch))


class HumanReport(unittest.TestCase):
    def test_opens_with_progress_and_one_next_action(self):
        h = Harness(config(team("team_a"), team("team_b", ["team_a"])))
        h.start()
        h.deliver("team_a", risks=["provider rate limit is 10/s"])
        h.approve("team_a")
        report = report_markdown(h.e, h.wf)
        lines = report.splitlines()
        self.assertIn("1 of 2 teams approved", lines[2])
        self.assertTrue(lines[3].startswith("**Next:**"))
        self.assertNotIn("```json", report)
        self.assertIn("- provider rate limit is 10/s", lines)

    def test_escalation_comes_first_with_the_command(self):
        h = Harness(config(team("team_a"), max_review_rounds=2))
        h.start()
        h.work("team_a")
        h.e.complete_work(h.lead("team_a"), h.wf)
        for _ in range(2):
            with self.assertRaises(MtoError):
                h.e.submit(h.lead("team_a"), h.wf, {"objective": "incomplete"})
        esc = h.e.status(h.wf)["escalations"][0]["escalation_id"]
        lines = report_markdown(h.e, h.wf).splitlines()
        self.assertIn(f"mto resolve {esc}", lines[3])
        self.assertLess(lines.index("## Needs you"), lines.index("## Teams"))


if __name__ == "__main__":
    unittest.main()
