"""Copying the skills into Claude Code, Cursor and Antigravity folders so they work outside the Claude plugin system."""
import re
import tempfile
import unittest
from pathlib import Path

import harness  # noqa: F401  puts the engine on the import path
from mto.install import install_skills
from mto.model import MtoError

ROOT = Path(__file__).resolve().parent.parent
TEAMS = ["planning", "design", "backend", "mobile", "qa", "security", "devops", "technical-lead"]


def install(platform, **kw):
    project, home = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
    return install_skills(platform, project=project, home=home, **kw), project, home


class WhereTheyGo(unittest.TestCase):
    def test_each_tool_gets_its_own_folder_in_the_project(self):
        for platform, folder in (("claude", ".claude/skills"), ("cursor", ".cursor/skills"), ("antigravity", ".agents/skills")):
            result, project, _ = install(platform)
            base = project / folder
            self.assertEqual(Path(result["target"]), base, platform)
            self.assertTrue((base / "organized-teams" / "SKILL.md").is_file(), platform)
            for team in TEAMS:
                self.assertTrue((base / f"organized-teams-{team}" / "SKILL.md").is_file(), (platform, team))

    def test_user_scope_goes_to_the_home_folder(self):
        for platform, folder in (("claude", ".claude/skills"), ("cursor", ".cursor/skills"), ("antigravity", ".agents/skills")):
            result, project, home = install(platform, scope="user")
            self.assertEqual(Path(result["target"]), home / folder)
            self.assertFalse((project / folder).exists())

    def test_an_explicit_target_wins(self):
        target = Path(tempfile.mkdtemp()) / "mine"
        result, project, _ = install("cursor", target=target)
        self.assertTrue((target / "organized-teams" / "SKILL.md").is_file())
        self.assertFalse((project / ".cursor").exists())


class WhatIsWritten(unittest.TestCase):
    def setUp(self):
        self.result, self.project, _ = install("cursor")
        self.base = Path(self.result["target"])

    def text(self, name):
        return (self.base / name / "SKILL.md").read_text(encoding="utf-8")

    def test_names_become_standalone_commands_and_the_main_one_keeps_its_name(self):
        self.assertRegex(self.text("organized-teams"), r"(?m)^name: organized-teams$")
        self.assertRegex(self.text("organized-teams-mobile"), r"(?m)^name: organized-teams-mobile$")
        self.assertRegex(self.text("organized-teams-technical-lead"), r"(?m)^name: organized-teams-technical-lead$")

    def test_plugin_only_variables_and_command_forms_are_rewritten_for_a_standalone_copy(self):
        for name in ["organized-teams", *(f"organized-teams-{t}" for t in TEAMS)]:
            text = self.text(name)
            self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", text, name)
            self.assertNotIn("/organized-teams:", text, name)
        paths = re.findall(r'python "([^"]+mto_main\.py)"', self.text("organized-teams"))
        self.assertTrue(paths and Path(paths[0]).is_file(), paths)
        self.assertIn("/organized-teams-mobile", self.text("organized-teams"))

    def test_the_source_skills_are_not_changed(self):
        self.assertIn("${CLAUDE_PLUGIN_ROOT}", (ROOT / "skills" / "organized-teams" / "SKILL.md").read_text(encoding="utf-8"))


class SafeToRepeat(unittest.TestCase):
    def test_a_second_install_replaces_only_its_own_skills(self):
        result, project, home = install("claude")
        base = Path(result["target"])
        (base / "someone-elses").mkdir()
        (base / "someone-elses" / "SKILL.md").write_text("---\nname: someone-elses\n---\nmine\n", encoding="utf-8")
        (base / "organized-teams-mobile" / "SKILL.md").write_text("edited", encoding="utf-8")
        again = install_skills("claude", project=project, home=home)
        self.assertEqual(again["skills"], result["skills"])
        self.assertEqual((base / "someone-elses" / "SKILL.md").read_text(encoding="utf-8"), "---\nname: someone-elses\n---\nmine\n")
        self.assertIn("name: organized-teams-mobile", (base / "organized-teams-mobile" / "SKILL.md").read_text(encoding="utf-8"))

    def test_a_dry_run_lists_what_it_would_write_and_writes_nothing(self):
        result, project, _ = install("cursor", dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual(len(result["skills"]), 9)
        self.assertFalse((project / ".cursor").exists())

    def test_an_unknown_tool_or_scope_is_refused(self):
        with self.assertRaisesRegex(MtoError, "platform must be one of"):
            install("vim")
        with self.assertRaisesRegex(MtoError, "scope must be"):
            install("cursor", scope="galaxy")


if __name__ == "__main__":
    unittest.main()
