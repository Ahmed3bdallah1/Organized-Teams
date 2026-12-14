"""Rules every agent of every team carries, attached by the loader so no team can forget them."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import Harness
from mto.model import SHARED_SKILLS, TEAM_LIBRARY, inline_config, load_config
from mto.runner import render_system_prompt

UNIVERSAL = SHARED_SKILLS / "working-discipline.md"
TEAMS = ("planning", "design", "backend", "mobile", "qa", "security", "devops", "technical_lead")


def library_config():
    folder = tempfile.mkdtemp()
    path = Path(folder) / "mto.json"
    path.write_text(json.dumps({"workflow": {"objective": "x"}, "teams": [{"use": t} for t in TEAMS]}), encoding="utf-8")
    with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
        return load_config(path)


class EveryAgentGetsTheDiscipline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = library_config()

    def test_every_library_team_and_the_orchestrator_carry_each_universal_skill_once(self):
        for team in self.cfg["teams"]:
            names = [s["name"] for s in team["skills"]]
            for universal in ("working-discipline", "adhd-reporting"):
                self.assertEqual(names.count(universal), 1, f"{team['id']}: {names}")
        names = [s["name"] for s in self.cfg["orchestrator"]["skills"]]
        self.assertEqual((names.count("working-discipline"), names.count("adhd-reporting")), (1, 1))

    def test_every_rendered_prompt_contains_it_once(self):
        h = Harness(self.cfg)
        rows = h.store.all("SELECT * FROM agents WHERE workflow_id=?", (h.wf,))
        self.assertGreater(len(rows), 40)
        for agent in rows:
            prompt = render_system_prompt(h.e, h.wf, agent)
            self.assertEqual(prompt.count("### Skill: working-discipline"), 1, agent["agent_id"])

    def test_a_team_defined_in_the_project_config_gets_it_too(self):
        cfg = inline_config({"teams": [{"id": "ops", "leader": {"id": "ops_lead"}, "members": []}]}, tempfile.mkdtemp())
        self.assertIn("working-discipline", [s["name"] for s in cfg["teams"][0]["skills"]])

    def test_a_team_that_already_lists_it_is_not_given_a_second_copy(self):
        skill = {"name": "working-discipline", "text": "project version"}
        cfg = inline_config({"teams": [{"id": "ops", "leader": {"id": "ops_lead"}, "skills": [skill]}]}, tempfile.mkdtemp())
        self.assertEqual([s["text"] for s in cfg["teams"][0]["skills"] if s["name"] == "working-discipline"],
                         ["project version"])


class TheLibraryHoldsNoStaleCopies(unittest.TestCase):
    def test_team_files_no_longer_list_what_the_loader_attaches(self):
        for team in TEAMS:
            raw = json.loads((TEAM_LIBRARY / team / "team.json").read_text(encoding="utf-8"))
            listed = [s if isinstance(s, str) else s.get("path", "") for s in raw.get("skills") or []]
            for stale in ("adhd-reporting", "agent-efficiency", "working-discipline"):
                self.assertFalse([s for s in listed if stale in s], f"{team} lists {stale}")

    def test_the_efficiency_skill_was_folded_into_the_universal_one(self):
        self.assertFalse((SHARED_SKILLS / "agent-efficiency.md").exists())


class TheSkillCoversWhatWasAskedFor(unittest.TestCase):
    def setUp(self):
        self.text = UNIVERSAL.read_text(encoding="utf-8")

    def test_each_discipline_has_its_section(self):
        for heading in ("## Ground every claim", "## Follow the task, record deviations", "## Debug the cause",
                        "## Build the simplest thing that works", "## Keep your context small", "## Write plainly",
                        "## When what you make has a screen"):
            self.assertIn(heading, self.text)

    def test_the_hard_rules_are_stated(self):
        for rule in ("confirm it exists", "Ruling:", "After three failed fixes", "BLOCKER", "bound every command",
                     "Never paste tool output", "Measure contrast"):
            self.assertIn(rule.lower(), self.text.lower(), rule)

    def test_it_stays_small_because_every_agent_pays_for_it_on_every_turn(self):
        self.assertLessEqual(len(self.text), 4400)

    def test_it_attributes_nothing(self):
        for banned in ("Source:", "(from "):
            self.assertNotIn(banned, self.text)


if __name__ == "__main__":
    unittest.main()
