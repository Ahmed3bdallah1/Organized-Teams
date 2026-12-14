"""Running the whole team set, a chosen list of teams, or one team alone, from the command line and the skills."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import harness  # noqa: F401  puts the engine on the import path
from mto.model import (
    Graph, MtoError, config_for_teams, inline_config, library_teams, parse_request, parse_team_list,
)

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "engine" / "mto_main.py"
ALL = ["planning", "design", "backend", "mobile", "qa", "security", "devops", "technical_lead"]


def graph_of(teams, workspace=None):
    return Graph(inline_config(config_for_teams(teams, "an objective", workspace or tempfile.mkdtemp()), tempfile.mkdtemp()))


class ParsingTheList(unittest.TestCase):
    def test_brackets_commas_spaces_and_case_are_all_fine(self):
        self.assertEqual(parse_team_list("[mobile,backend,qa]"), ["mobile", "backend", "qa"])
        self.assertEqual(parse_team_list(" Mobile , BACKEND  qa "), ["mobile", "backend", "qa"])
        self.assertEqual(parse_team_list("mobile"), ["mobile"])

    def test_common_names_map_to_teams_and_duplicates_collapse(self):
        self.assertEqual(parse_team_list("testing, ui, ops, tech-lead, api, qa"),
                         ["qa", "design", "devops", "technical_lead", "backend"])

    def test_all_means_every_library_team(self):
        self.assertEqual(parse_team_list("all"), ALL)
        self.assertEqual([t["team"] for t in library_teams()], ALL)

    def test_an_unknown_or_empty_list_says_what_exists(self):
        with self.assertRaisesRegex(MtoError, r"unknown team.*flutter.*available: planning, design, backend"):
            parse_team_list("mobile, flutter")
        with self.assertRaisesRegex(MtoError, "name at least one team"):
            parse_team_list("[]")


class ParsingWhatTheUserTyped(unittest.TestCase):
    def test_a_bracketed_list_selects_teams_and_the_rest_is_the_objective(self):
        self.assertEqual(parse_request("[mobile,backend,qa] build the checkout"),
                         (["mobile", "backend", "qa"], "build the checkout", "list"))
        self.assertEqual(parse_request("[mobile]"), (["mobile"], "", "list"))
        self.assertEqual(parse_request("  [ Mobile , testing ]  fix login "), (["mobile", "qa"], "fix login", "list"))

    def test_only_team_names_means_a_list_too(self):
        self.assertEqual(parse_request("mobile backend qa"), (["mobile", "backend", "qa"], "", "list"))
        self.assertEqual(parse_request("mobile"), (["mobile"], "", "list"))

    def test_nothing_or_all_runs_the_whole_sequence(self):
        self.assertEqual(parse_request(""), (ALL, "", "all"))
        self.assertEqual(parse_request("all"), (ALL, "", "all"))
        self.assertEqual(parse_request("all add loyalty points"), (ALL, "add loyalty points", "all"))

    def test_a_general_idea_or_change_runs_the_whole_sequence_with_that_text_as_the_objective(self):
        for text in ("a marketplace for freelance designers", "add a loyalty program to the app",
                     "fix the mobile login", "update the backend api to version 2"):
            self.assertEqual(parse_request(text), (ALL, text, "free-text"), text)

    def test_mistakes_are_named_not_guessed(self):
        with self.assertRaisesRegex(MtoError, "unknown team flutter"):
            parse_request("[mobile, flutter] x")
        with self.assertRaisesRegex(MtoError, "closing"):
            parse_request("[mobile,backend x")


class BuildingTheConfig(unittest.TestCase):
    def test_one_team_alone_stands_up_without_its_upstream_teams(self):
        graph = graph_of(["mobile"])
        self.assertEqual((graph.order, graph.deps["mobile"], graph.required_gates), (["mobile"], [], []))
        note = graph.teams["mobile"]["instructions"]
        self.assertIn("does not include: planning, design, backend", note)
        self.assertIn("repository", note)
        self.assertTrue(graph.graph_enabled)

    def test_a_chosen_list_keeps_the_dependencies_between_the_chosen_teams_only(self):
        graph = graph_of(["qa", "mobile", "backend"])
        self.assertEqual(graph.order, ["backend", "mobile", "qa"])
        self.assertEqual((graph.deps["backend"], graph.deps["mobile"], graph.deps["qa"]),
                         ([], ["backend"], ["backend", "mobile"]))
        self.assertEqual(graph.required_gates, ["qa"])
        self.assertEqual(graph.parallel_groups, [])
        self.assertIn("planning, design", graph.teams["qa"]["instructions"])

    def test_the_whole_set_is_the_library_as_designed(self):
        graph = graph_of(ALL)
        self.assertEqual(graph.deps["mobile"], ["planning", "design", "backend"])
        self.assertEqual(graph.required_gates, ["qa", "security"])
        self.assertEqual([sorted(g) for g in graph.parallel_groups], [["backend", "design"], ["qa", "security"]])
        self.assertEqual(graph.oversight, "technical_lead")
        self.assertNotIn("does not include", graph.teams["mobile"].get("instructions", ""))

    def test_every_single_team_and_a_few_mixed_lists_are_valid_configs(self):
        for team in ALL:
            graph_of([team])
        for chosen in (["devops", "qa"], ["security", "devops", "qa"], ["technical_lead", "backend"], ["design", "mobile"]):
            graph_of(chosen)


class FromTheCommandLine(unittest.TestCase):
    def run_mto(self, *args, home, cwd):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MTO_")}
        env["MTO_HOME"] = str(home)
        done = subprocess.run([sys.executable, str(MAIN), *args], capture_output=True, text=True, env=env, cwd=cwd, timeout=120)
        return done.returncode, done.stdout, done.stderr

    def test_the_library_can_be_listed(self):
        folder = Path(tempfile.mkdtemp())
        code, out, err = self.run_mto("teams", home=folder / ".mto", cwd=folder)
        listed = json.loads(out)["teams"]
        self.assertEqual((code, [t["team"] for t in listed]), (0, ALL), err)
        self.assertEqual(next(t for t in listed if t["team"] == "mobile")["depends_on"], ["planning", "design", "backend"])

    def test_listing_and_installing_leave_no_state_folder_in_the_project(self):
        folder = Path(tempfile.mkdtemp())
        self.run_mto("teams", home=folder / ".mto", cwd=folder)
        code, out, err = self.run_mto("install", "--platform", "cursor", home=folder / ".mto", cwd=folder)
        self.assertEqual(code, 0, err)
        self.assertTrue((folder / ".cursor" / "skills" / "organized-teams" / "SKILL.md").is_file())
        self.assertFalse((folder / ".mto").exists())

    def test_init_with_a_team_list_creates_only_those_teams_and_their_graphs(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "lib").mkdir()
        (folder / "lib" / "main.dart").write_text("class App {}\n", encoding="utf-8")
        home = folder / ".mto"
        code, out, err = self.run_mto("init", "--teams", "[mobile,backend]", "--objective", "fix login", home=home, cwd=folder)
        self.assertEqual(code, 0, err)
        code, out, err = self.run_mto("status", home=home, cwd=folder)
        self.assertEqual([t["team"] for t in json.loads(out)["teams"]], ["backend", "mobile"])
        self.assertTrue((folder / "outputs" / "mobile_graph" / "graph.json").exists())
        self.assertFalse((folder / "outputs" / "design_graph").exists())

    def test_init_can_take_exactly_what_the_user_typed(self):
        folder = Path(tempfile.mkdtemp())
        home = folder / ".mto"
        code, out, err = self.run_mto("init", "--request", "[mobile,backend] add dark mode", "--workspace", str(folder),
                                      home=home, cwd=folder)
        info = json.loads(out)
        self.assertEqual((code, info["mode"], info["teams"], info["objective"]), (0, "list", ["mobile", "backend"], "add dark mode"), err)

    def test_a_bad_list_fails_before_anything_is_created(self):
        folder = Path(tempfile.mkdtemp())
        code, out, err = self.run_mto("init", "--teams", "mobile,flutter", home=folder / ".mto", cwd=folder)
        self.assertNotEqual(code, 0)
        self.assertIn("unknown team", err + out)
        self.assertFalse((folder / "outputs").exists())

    def test_init_needs_either_a_config_or_a_team_list(self):
        folder = Path(tempfile.mkdtemp())
        code, out, err = self.run_mto("init", home=folder / ".mto", cwd=folder)
        self.assertNotEqual(code, 0)


class TheSkills(unittest.TestCase):
    def front(self, path):
        text = path.read_text(encoding="utf-8")
        return dict(re.findall(r"^(\w[\w-]*):\s*(.+)$", text.split("---")[1], re.M)), text

    def test_the_plugin_and_its_main_skill_are_called_organized_teams(self):
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["name"], market["plugins"][0]["name"]), ("organized-teams", "organized-teams"))
        meta, text = self.front(ROOT / "skills" / "organized-teams" / "SKILL.md")
        self.assertEqual(meta["name"], "organized-teams")
        self.assertIn("mto init --teams", text)
        self.assertIn("[mobile,backend,qa]", text)
        self.assertFalse((ROOT / "skills" / "orchestrate").exists())

    def test_the_readme_install_commands_match_the_manifests(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        manifest = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertIn(f"/plugin install organized-teams@{manifest['name']}", readme)
        self.assertIn("/plugin marketplace add Ahmed3bdallah1/Organized-Teams", readme)
        for platform in ("claude", "cursor", "antigravity"):
            self.assertIn(f"install --platform {platform}", readme)
        for stale in ("organized-teams-local", "Setup and activation", ":orchestrate"):
            self.assertNotIn(stale, readme)
        self.assertRegex(readme, r"Python 3\.10 or newer")

    def test_every_team_has_a_one_team_skill_that_runs_only_that_team(self):
        for team in ALL:
            folder = team.replace("_", "-")
            meta, text = self.front(ROOT / "skills" / folder / "SKILL.md")
            self.assertEqual(meta["name"], folder)
            self.assertIn(f"mto init --teams {team}", text, team)
            self.assertIn("organized-teams", text)
            self.assertLess(len(text), 1800, "a one-team skill is a pointer, not a second copy of the procedure")


if __name__ == "__main__":
    unittest.main()
