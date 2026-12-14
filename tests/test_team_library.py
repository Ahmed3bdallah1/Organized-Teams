"""Team library, instruction and skill inlining, and per-version artifact snapshots."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import Harness, config, team
from mto.model import Graph, MtoError, load_config
from mto.runner import render_system_prompt

spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parent.parent / "hooks" / "guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def config_file(folder, cfg):
    return write(Path(folder) / "team-workflow.json", json.dumps(cfg))


class TeamLibrary(unittest.TestCase):
    def test_planning_team_loads_from_library(self):
        folder = tempfile.mkdtemp()
        cfg = load_config(config_file(folder, {"workflow": {"objective": "x"},
                                               "teams": [{"use": "planning", "model": "haiku"}]}))
        planning = cfg["teams"][0]
        self.assertIn("PLANNING & ANALYSIS TEAM", planning["instructions"])
        self.assertNotIn("instructions_file", planning)
        self.assertEqual(len(planning["members"]), 5)
        self.assertEqual(len(planning["acceptance_criteria"]), 11)
        self.assertEqual([s["name"] for s in planning["skills"]],
                         ["executable-plans", "human-requirements", "no-slop-writing", "working-discipline", "adhd-reporting"])
        self.assertEqual(planning["model"], "haiku")  # project override wins over the library
        self.assertEqual(Path(cfg["runtime"]["workspace"]), Path(folder).resolve())

    def test_design_team_follows_planning(self):
        folder = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"},
                                                   "teams": [{"use": "design"}, {"use": "planning"}]}))
        self.assertEqual(Graph(cfg).order, ["planning", "design"])
        design = cfg["teams"][0]
        self.assertIn("UI/UX DESIGN TEAM", design["instructions"])
        self.assertEqual(len(design["members"]), 7)
        self.assertEqual(len(design["acceptance_criteria"]), 11)
        self.assertEqual([s["name"] for s in design["skills"]], ["design-direction", "anti-slop-ui", "working-discipline", "adhd-reporting"])
        self.assertEqual(cfg["runtime"]["plugins"]["ui-ux-pro-max"], {"status": "missing"})

    def test_backend_team_shares_skills_and_levels(self):
        folder = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [
                {"use": "planning"}, {"use": "design"}, {"use": "backend"}]}))
        backend = cfg["teams"][2]
        self.assertEqual(Graph(cfg).upstream("backend"), {"planning"})
        self.assertEqual(len(backend["members"]), 8)
        self.assertEqual(len(backend["acceptance_criteria"]), 13)
        self.assertEqual([s["name"] for s in backend["skills"]],
                         ["api-contract", "postgres", "security", "correctness",
                          "tdd-evidence", "code-comments", "working-discipline", "adhd-reporting"])
        self.assertEqual({m["level"] for m in backend["members"]}, {"senior", "mid", "junior"})
        h = Harness(cfg)
        lead = h.store.one("SELECT * FROM agents WHERE workflow_id=? AND agent_id='backend_lead'", (h.wf,))
        self.assertIn("- backend_junior_dev (junior):", render_system_prompt(h.e, h.wf, lead))

    def test_mobile_team_waits_for_backend_and_gives_niche_skills_to_seniors(self):
        folder = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [
                {"use": "planning"}, {"use": "design"}, {"use": "backend"}, {"use": "mobile"}]}))
        mobile = cfg["teams"][3]
        self.assertEqual(Graph(cfg).upstream("mobile"), {"planning", "design", "backend"})
        self.assertEqual((len(mobile["members"]), len(mobile["acceptance_criteria"])), (8, 13))
        self.assertEqual([s["name"] for s in mobile["skills"]],
                         ["mobile-architecture", "mobile-layout", "mobile-hard-topics", "review-gates",
                          "tdd-evidence", "code-comments", "working-discipline", "adhd-reporting"])
        h = Harness(cfg)
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a)))
            for a in ("mobile_architect", "mobile_junior_dev")}
        for skill in ("### Skill: postgres", "### Skill: ffi", "### Skill: mobile-hard-topics"):
            self.assertIn(skill, prompt["mobile_architect"])
        self.assertNotIn("### Skill: ffi", prompt["mobile_junior_dev"])
        self.assertIn("### Skill: mobile-hard-topics", prompt["mobile_junior_dev"])

    def test_qa_team_comes_last_with_its_rules_enforced(self):
        folder = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [
                {"use": t} for t in ("planning", "design", "backend", "mobile", "qa")]}))
        qa = cfg["teams"][4]
        self.assertEqual(Graph(cfg).upstream("qa"), {"planning", "design", "backend", "mobile"})
        self.assertEqual((len(qa["members"]), len(qa["acceptance_criteria"])), (8, 12))
        self.assertTrue(qa["release_gate"])
        self.assertEqual([s["name"] for s in qa["skills"]],
                         ["qa-method", "test-scrutiny", "mobile-verification", "human-verification",
                          "code-comments", "working-discipline", "adhd-reporting"])
        h = Harness(cfg)
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a)))
            for a in ("qa_lead", "qa_backend", "qa_mobile")}
        self.assertIn("### Skill: correctness", prompt["qa_backend"])
        self.assertIn("### Skill: mobile-hard-topics", prompt["qa_mobile"])
        self.assertIn('"steps": "..."', prompt["qa_lead"])
        workspace = Path(folder)
        env = {"MTO_AGENT": "qa_mobile", "MTO_HOME": str(workspace / ".mto"),
               "MTO_WRITE_SCOPE": json.dumps(qa["write_scope"])}
        allowed = ("docs/qa/deliverable.json", "integration_test/qa/pay_test.dart",
                   "app/integration_test/qa/pay_test.dart", "qa/api/refund_test.py")
        for path, ok in [(p, True) for p in allowed] + [("app/lib/main.dart", False), ("docs/mobile/x.md", False)]:
            reason = guard.check(env, {"tool_name": "Write", "tool_input": {"file_path": path}, "cwd": folder})
            self.assertEqual(reason is None, ok, path)

    def test_security_team_runs_before_devops_with_its_rules_on(self):
        folder = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [
                {"use": t} for t in ("planning", "design", "backend", "mobile", "qa", "security", "devops")]}))
            widened = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [
                {"use": "planning"}, {"use": "backend"}, {"use": "mobile"},
                {"use": "security", "network_scope": ["staging.example.com"]}]}))
        security = cfg["teams"][5]
        graph = Graph(cfg)
        self.assertEqual(graph.upstream("security"), {"planning", "design", "backend", "mobile"})  # design via mobile
        self.assertNotIn("qa", graph.upstream("security"))
        self.assertLess(graph.order.index("security"), graph.order.index("devops"))
        self.assertEqual((len(security["members"]), len(security["acceptance_criteria"])), (6, 12))
        self.assertEqual([s["name"] for s in security["skills"]],
                         ["security-assessment", "code-comments", "working-discipline", "adhd-reporting"])
        self.assertEqual(security["network_scope"], [])
        self.assertEqual(widened["teams"][3]["network_scope"], ["staging.example.com"])
        self.assertTrue(security["escalate_critical"] and security["secret_scan"])
        self.assertEqual(security["release_gate"]["failing"], ["VULNERABILITIES_FOUND", "BLOCKED"])
        h = Harness(cfg)
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a)))
            for a in ("security_backend", "security_mobile", "security_api", "security_auditor")}
        self.assertIn("### Skill: security\n", prompt["security_backend"])
        self.assertIn("### Skill: review-gates", prompt["security_mobile"])
        self.assertIn("### Skill: api-contract", prompt["security_api"])
        self.assertNotIn("### Skill: security\n", prompt["security_auditor"])
        self.assertIn("loopback", prompt["security_auditor"])

    def test_a_project_can_make_qa_and_security_mandatory_before_the_production_release_team(self):
        folder = tempfile.mkdtemp()
        names = ("planning", "design", "backend", "mobile", "qa", "security", "devops")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "required_gates": ["qa", "security"],
                                                   "teams": [{"use": n} for n in names]}))
            self.assertEqual(Graph(cfg).required_gates, ["qa", "security"])
            self.assertTrue(cfg["teams"][6]["production_release"])
            skipped = load_config(config_file(folder, {"workflow": {"objective": "x"}, "required_gates": ["qa", "security"],
                                                       "teams": [{"use": n} for n in names if n not in ("security", "devops")]}))
        with self.assertRaisesRegex(MtoError, "required_gates names unknown team security"):
            Graph(skipped)

    def test_technical_lead_oversees_every_other_team(self):
        folder = tempfile.mkdtemp()
        names = ("planning", "design", "backend", "mobile", "qa", "security", "devops", "technical_lead")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [{"use": n} for n in names]}))
        lead = cfg["teams"][7]
        graph = Graph(cfg)
        self.assertEqual(graph.oversight, "technical_lead")
        self.assertEqual(graph.upstream("technical_lead"), set(names) - {"technical_lead"})
        self.assertEqual(graph.deps["technical_lead"], [])
        self.assertEqual((len(lead["members"]), len(lead["acceptance_criteria"])), (4, 12))
        self.assertEqual([s["name"] for s in lead["skills"]],
                         ["allocation-and-phases", "technical-review", "working-discipline", "adhd-reporting"])
        self.assertEqual(lead["release_gate"]["failing"], ["REVISION_REQUIRED", "REJECTED", "BLOCKED"])
        self.assertEqual((len(lead["review_dimensions"]), len(lead["required_fields"])), (9, 7))
        self.assertEqual(lead["write_scope"], ["docs/technical/*", "technical/*"])
        h = Harness(cfg)
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a)))
            for a in ("tech_lead", "tl_architect", "tl_quality", "tl_security_ops", "backend_lead")}
        for text in ("oversee every other team", "mto technical-review", "mto allocate", "--non-blocking"):
            self.assertIn(text, prompt["tech_lead"])
        self.assertIn("### Skill: api-contract", prompt["tl_architect"])
        self.assertIn("### Skill: mobile-architecture", prompt["tl_architect"])
        self.assertIn("### Skill: test-scrutiny", prompt["tl_quality"])
        self.assertIn("### Skill: pipeline-safety", prompt["tl_security_ops"])
        self.assertNotIn("oversee every other team", prompt["backend_lead"])

    def test_devops_team_follows_qa_with_its_safety_rules_on(self):
        folder = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": folder, "LOCALAPPDATA": folder}):
            cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [
                {"use": t} for t in ("planning", "design", "backend", "mobile", "qa", "security", "devops")]}))
        devops = cfg["teams"][6]
        self.assertEqual(Graph(cfg).upstream("devops"),
                         {"planning", "design", "backend", "mobile", "qa", "security"})
        self.assertEqual((len(devops["members"]), len(devops["acceptance_criteria"])), (6, 12))
        self.assertEqual([s["name"] for s in devops["skills"]],
                         ["pipeline-safety", "tdd-evidence", "code-comments", "working-discipline", "adhd-reporting"])
        self.assertTrue(devops["secret_scan"])
        self.assertEqual(devops["shell_deny"], ["production_deploy"])
        self.assertNotIn("write_scope", devops)
        h = Harness(cfg)
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a)))
            for a in ("devops_secrets_specialist", "devops_monitoring_specialist", "devops_ci_specialist")}
        self.assertIn("### Skill: security", prompt["devops_secrets_specialist"])
        self.assertIn("### Skill: correctness", prompt["devops_monitoring_specialist"])
        self.assertNotIn("### Skill: security", prompt["devops_ci_specialist"])
        self.assertIn("refused. The user releases to production", prompt["devops_ci_specialist"].replace("\n", " "))

    def test_files_and_skills_resolve_relative_to_config(self):
        folder = Path(tempfile.mkdtemp())
        write(folder / "notes.md", "Use the company glossary.")
        write(folder / "skills" / "api-design" / "SKILL.md", "Version every endpoint.")
        write(folder / "skills" / "sql.md", "Index foreign keys.")
        cfg = load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [{
            **team("team_a"), "instructions_file": "notes.md", "skills": ["skills/api-design"],
            "members": [{"id": "team_a_dev", "specialty": "dev", "skills": ["skills/sql.md"]}]}]}))
        t = cfg["teams"][0]
        self.assertEqual(t["instructions"], "Use the company glossary.")
        self.assertEqual([s["name"] for s in t["skills"]], ["api-design", "working-discipline", "adhd-reporting"])
        self.assertEqual(t["skills"][0], {"name": "api-design", "text": "Version every endpoint."})
        self.assertEqual(t["members"][0]["skills"], [{"name": "sql", "text": "Index foreign keys."}])

    def test_missing_file_is_reported(self):
        folder = Path(tempfile.mkdtemp())
        with self.assertRaisesRegex(MtoError, "file not found"):
            load_config(config_file(folder, {"workflow": {"objective": "x"},
                                             "teams": [{**team("team_a"), "skills": ["nope.md"]}]}))
        with self.assertRaisesRegex(MtoError, "no team 'ghost'"):
            load_config(config_file(folder, {"workflow": {"objective": "x"}, "teams": [{"use": "ghost"}]}))

    def test_prompts_carry_team_instructions_and_skills(self):
        folder = Path(tempfile.mkdtemp())
        write(folder / "skills" / "elicitation.md", "Ask about edge cases first.")
        cfg = load_config(config_file(folder, {"workflow": {"objective": "Plan a booking app"},
                                               "teams": [{"use": "planning", "skills": ["skills/elicitation.md"]}]}))
        h = Harness(cfg)
        for agent_id in ("planning_lead", "planning_business_analyst"):
            agent = h.store.one("SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, agent_id))
            prompt = render_system_prompt(h.e, h.wf, agent)
            self.assertIn("## Team instructions", prompt)
            self.assertIn("Possible agent specializations", prompt)
            self.assertIn("### Skill: elicitation", prompt)
            self.assertIn("### Skill: executable-plans", prompt)  # project skills add to the library's
            self.assertIn("REQ-A11Y-010", prompt)
            self.assertNotIn("$team_instructions", prompt)
            self.assertNotIn("$skills", prompt)
        orch = h.store.one("SELECT * FROM agents WHERE workflow_id=? AND agent_id='orchestrator'", (h.wf,))
        self.assertNotIn("$skills", render_system_prompt(h.e, h.wf, orch))


class ArtifactSnapshots(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(tempfile.mkdtemp())
        cfg = config(team("team_a"), team("team_b", ["team_a"]))
        cfg["runtime"] = {"workspace": str(self.workspace)}
        self.h = Harness(cfg)
        self.h.start()
        self.plan = write(self.workspace / "docs" / "plan.md", "plan v1")

    def test_each_version_keeps_its_own_files(self):
        h = self.h
        h.deliver("team_a", artifacts=["docs/plan.md"])
        h.approve("team_a")
        self.plan.write_text("plan v2", encoding="utf-8")  # the workspace file moves on

        iid = h.e.request_revision(h.who("orchestrator"), h.wf, "team_a", "missing roles section")
        h.e.start_revision(h.lead("team_a"), h.wf)
        h.work("team_a")
        h.e.submit(h.lead("team_a"), h.wf, h.content("team_a", artifacts=["docs/plan.md"], resolves_issues=[iid],
                                                     revision_reason="added roles", changed_sections=["roles"]))
        h.approve("team_a")

        orch = h.who("orchestrator")
        self.assertEqual(h.e.artifact(orch, h.wf, "team_a", "docs/plan.md", 1)["text"], "plan v1")
        self.assertEqual(h.e.artifact(orch, h.wf, "team_a", "./docs/plan.md", 2)["text"], "plan v2")
        history = h.e.history(h.wf, "team_a")
        self.assertNotEqual(history[0]["artifacts"][0]["sha256"], history[1]["artifacts"][0]["sha256"])

        downstream = h.who("team_b_dev")
        self.assertEqual(h.e.artifact(downstream, h.wf, "team_a", "docs/plan.md")["text"], "plan v2")
        with self.assertRaises(MtoError):  # superseded versions stay private to the orchestrator and team_a
            h.e.artifact(downstream, h.wf, "team_a", "docs/plan.md", 1)

    def test_missing_or_outside_files_are_refused(self):
        h = self.h
        h.work("team_a")
        h.e.complete_work(h.lead("team_a"), h.wf)
        write(self.workspace.parent / "outside.txt", "secret")
        with self.assertRaises(MtoError) as err:
            h.e.submit(h.lead("team_a"), h.wf, h.content("team_a", artifacts=["docs/nope.md", "../outside.txt"]))
        self.assertIn("docs/nope.md does not exist", str(err.exception))
        self.assertIn("outside the project folder", str(err.exception))


if __name__ == "__main__":
    unittest.main()
