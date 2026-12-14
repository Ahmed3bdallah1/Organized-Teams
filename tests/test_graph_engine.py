"""The graph inside the workflow: enforced at hand-off, fed by plans and issues, scoped by team, guarded and briefed."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from graph_fixture import make_project, write
from harness import Harness, config, team
from mto.cli import install_git_hook
from mto.model import MtoError
from mto.runner import ClaudeLauncher, Runner

MAIN = Path(__file__).resolve().parent.parent / "engine" / "mto_main.py"
spec = importlib.util.spec_from_file_location("guard", Path(__file__).resolve().parent.parent / "hooks" / "guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

SYNCED = {"status": "UP_TO_DATE"}


def graph_config(root, enabled=True):
    cfg = config(
        {**team("planning"), "produces_plan": True, "graph_paths": ["docs/plan/**"]},
        {**team("backend", ["planning"]), "graph_paths": ["backend/**"]},
        {**team("mobile", ["backend"]), "graph_paths": ["lib/**"]},
        {**team("qa", ["backend"]), "graph_paths": ["backend/tests/**"]},
        {**team("security", ["backend"]), "graph_paths": ["docs/security/**"]}, max_review_rounds=99)
    cfg["runtime"] = {"workspace": str(root)}
    if enabled:
        cfg["graph"] = {"enabled": True}
    return cfg


def project(enabled=True):
    root = make_project()
    h = Harness(graph_config(root, enabled))
    h.start()
    return h, root


def planned(h):
    h.deliver("planning", graph_update=SYNCED)
    h.approve("planning")


def nodes(h, name):
    return {n["id"]: n for n in h.e.graph_service(h.wf).load(name)["nodes"]}


class WorkflowCreation(unittest.TestCase):
    def test_enabling_graphs_creates_the_outputs_and_the_first_graphs_once(self):
        h, root = project()
        self.assertTrue((root / "outputs/project_graph/graph.json").exists())
        self.assertIn("sym:backend/app/auth.py::login", nodes(h, "project"))
        before = (root / "outputs/project_graph/graph_metadata.json").read_text(encoding="utf-8")
        again = Harness(graph_config(root))
        self.assertEqual(again.e.graph_service(again.wf).status()["state"], "CURRENT")
        self.assertEqual(json.loads(before)["graph_version"], 1)
        self.assertEqual(json.loads((root / "outputs/project_graph/graph_metadata.json").read_text(encoding="utf-8"))["graph_version"], 1)

    def test_without_the_setting_nothing_is_created_or_enforced(self):
        h, root = project(enabled=False)
        self.assertIsNone(h.e.graph_service(h.wf))
        self.assertFalse((root / "outputs").exists())
        h.deliver("planning")
        h.approve("planning")


class HandOffNeedsTheGraph(unittest.TestCase):
    def setUp(self):
        self.h, self.root = project()
        planned(self.h)

    def test_complete_work_is_refused_while_the_teams_files_are_not_in_the_graph(self):
        write(self.root, "backend/app/new.py", "def fresh():\n    return 1\n")
        self.h.work("backend")
        with self.assertRaisesRegex(MtoError, "graph update pending.*backend/app/new.py.*mto graph update"):
            self.h.e.complete_work(self.h.lead("backend"), self.h.wf)
        report = self.h.e.graph_update(self.h.lead("backend"), self.h.wf, task_id="T-1")
        self.assertEqual(report["status"], "INCREMENTAL_UPDATE_COMPLETED")
        self.h.e.complete_work(self.h.lead("backend"), self.h.wf)

    def test_another_teams_stale_files_do_not_block_this_team(self):
        write(self.root, "lib/other.dart", "class Other {}\n")
        self.h.work("backend")
        self.h.e.complete_work(self.h.lead("backend"), self.h.wf)

    def test_the_deliverable_carries_a_graph_update_report_that_is_checked_against_the_graph(self):
        self.h.work("backend")
        self.h.e.complete_work(self.h.lead("backend"), self.h.wf)
        body = lambda **gu: self.h.content("backend", graph_update=gu)  # noqa: E731
        submit = lambda content: self.h.e.submit(self.h.lead("backend"), self.h.wf, content)  # noqa: E731
        with self.assertRaisesRegex(MtoError, "graph_update is required"):
            submit(self.h.content("backend"))
        with self.assertRaisesRegex(MtoError, "graph_update.status must be one of"):
            submit(body(status="DONE"))
        write(self.root, "backend/app/late.py", "def late():\n    return 1\n")
        with self.assertRaisesRegex(MtoError, "reports UP_TO_DATE but the graph is STALE.*backend/app/late.py"):
            submit(body(status="UP_TO_DATE"))
        with self.assertRaisesRegex(MtoError, "UPDATE_PENDING needs a reason"):
            submit(body(status="UPDATE_PENDING"))
        submit(body(status="UPDATE_PENDING", reason="the lock was busy; retried twice"))


class PlansAndIssues(unittest.TestCase):
    def setUp(self):
        self.h, self.root = project()

    def test_an_approved_plan_is_stored_and_its_requirements_enter_the_planning_graph(self):
        planned(self.h)
        self.assertTrue((self.root / "outputs/plans/project-plan/plan_metadata.json").exists())
        self.assertIn("req:REQ-1", nodes(self.h, "planning"))
        self.assertIn("req:REQ-1", nodes(self.h, "project"))

    def test_a_revised_plan_becomes_version_two(self):
        planned(self.h)
        iid = self.h.e.request_revision(self.h.who("orchestrator"), self.h.wf, "planning", "add exports", sections=["api"])
        self.h.e.start_revision(self.h.lead("planning"), self.h.wf)
        self.h.work("planning")
        self.h.e.submit(self.h.lead("planning"), self.h.wf, self.h.content(
            "planning", requirement_ids=["REQ-1", "REQ-2"], revision_reason="exports added", changed_sections=["api"],
            resolves_issues=[iid], graph_update=SYNCED))
        self.h.approve("planning")
        meta = json.loads((self.root / "outputs/plans/project-plan/plan_metadata.json").read_text(encoding="utf-8"))
        self.assertEqual((meta["version"], meta["changed"]["added"]), (2, ["REQ-2"]))
        self.assertTrue((self.root / "outputs/plans/project-plan/versions/v1/plan_metadata.json").exists())

    def test_qa_defects_and_security_findings_land_in_their_graphs_without_exploit_details(self):
        planned(self.h)
        self.h.deliver("backend", graph_update=SYNCED)
        self.h.approve("backend")
        evidence = [{"type": "reproduction", "detail": "POST /api/login with an empty token returns 200"}]
        qa = self.h.e.report_issue(self.h.lead("qa"), self.h.wf, ["backend"], "high", "product_defect",
                                   "Login accepts an empty token", evidence, blocking=False,
                                   details={"requirement_id": "REQ-1", "component": "backend/app/auth.py",
                                            "steps": "secret exploit steps"})
        sec = self.h.e.report_issue(self.h.lead("security"), self.h.wf, ["backend"], "critical", "confirmed_vulnerability",
                                    "Token never expires", evidence, blocking=False,
                                    details={"requirement_ids": "REQ-1", "component": "POST /api/login",
                                             "steps": "secret exploit steps"})
        testing, security = nodes(self.h, "testing"), nodes(self.h, "security")
        self.assertEqual(testing[f"defect:{qa}"]["kind"], "defect")
        self.assertEqual(security[f"finding:{sec}"]["kind"], "security_finding")
        links = {(e["source"], e["relation"], e["target"]) for e in self.h.e.graph_service(self.h.wf).load("project")["links"]}
        self.assertIn((f"defect:{qa}", "violates_requirement", "req:REQ-1"), links)
        self.assertIn((f"defect:{qa}", "affects", "file:backend/app/auth.py"), links)
        self.assertIn((f"finding:{sec}", "affects", "endpoint:POST /api/login"), links)
        blob = (self.root / "outputs/project_graph/graph.json").read_text(encoding="utf-8")
        self.assertNotIn("secret exploit steps", blob)
        self.h.e.decide_issue(self.h.who("orchestrator"), self.h.wf, qa, "reject", "not reproducible")
        self.assertEqual(nodes(self.h, "testing")[f"defect:{qa}"]["status"], "rejected")


class UpdatesAreScopedAndAnnounced(unittest.TestCase):
    def setUp(self):
        self.h, self.root = project()
        planned(self.h)

    def test_an_api_change_notifies_the_orchestrator_about_the_consuming_team(self):
        write(self.root, "backend/app/routes.py", "@router.post('/api/signin')\ndef r(body):\n    return 1\n")
        report = self.h.e.graph_update(self.h.lead("backend"), self.h.wf, task_id="T-4")
        self.assertIn("mobile", report["impacted_teams"])
        notice = [m for m in self.h.messages(recipient_agent="orchestrator", message_type="SYSTEM_NOTICE")
                  if m["context"].get("kind") == "graph_impact"]
        self.assertEqual(len(notice), 1)
        self.assertEqual((notice[0]["context"]["updated_by"], notice[0]["context"]["task_id"]), ("backend", "T-4"))
        self.assertIn("mobile", notice[0]["context"]["impacted_teams"])

    def test_agents_update_only_their_own_team_and_the_orchestrator_may_update_everything(self):
        write(self.root, "lib/x.dart", "class X {}\n")
        write(self.root, "backend/app/y.py", "def y():\n    return 1\n")
        member = self.h.who("backend_dev")
        report = self.h.e.graph_update(member, self.h.wf, paths=["lib/x.dart", "backend/app/y.py"])
        self.assertEqual(report["added"], ["backend/app/y.py"])
        with self.assertRaisesRegex(MtoError, "only the orchestrator or the human"):
            self.h.e.graph_update(member, self.h.wf, everything=True)
        everything = self.h.e.graph_update(self.h.who("orchestrator"), self.h.wf, everything=True)
        self.assertEqual(everything["added"], ["lib/x.dart"])

    def test_queries_work_for_every_role_and_default_to_the_callers_own_graph(self):
        member = self.h.e.graph_query(self.h.who("backend_dev"), self.h.wf, "search", text="login")
        boss = self.h.e.graph_query(self.h.who("orchestrator"), self.h.wf, "search", text="login")
        self.assertEqual((member["graph"], boss["graph"]), ("backend", "project"))
        mobile = self.h.e.graph_query(self.h.who("mobile_dev"), self.h.wf, "search", text="login")
        self.assertEqual(mobile["graph"], "mobile")
        self.assertIn("endpoint:POST /api/login", [n["id"] for n in mobile["nodes"]])
        wide = self.h.e.graph_query(self.h.who("backend_dev"), self.h.wf, "search", text="login", project=True)
        self.assertEqual(wide["graph"], "project")
        explained = self.h.e.graph_query(self.h.who("mobile_dev"), self.h.wf, "explain", ref="POST /api/login", project=True)
        self.assertEqual(explained["status"], "OK")

    def test_status_reports_the_callers_graph_and_what_is_stale(self):
        write(self.root, "backend/app/z.py", "def z():\n    return 1\n")
        status = self.h.e.graph_status(self.h.lead("backend"), self.h.wf)
        self.assertEqual((status["state"], status["stale"]["added"]), ("STALE", ["backend/app/z.py"]))
        self.assertEqual(self.h.e.graph_status(self.h.lead("mobile"), self.h.wf)["state"], "CURRENT")


class SessionBriefAndEnv(unittest.TestCase):
    def test_the_brief_is_short_and_says_what_to_do_first(self):
        h, root = project()
        write(root, "backend/app/n.py", "def n():\n    return 1\n")
        brief = h.e.graph_brief(h.wf, h.store.one("SELECT * FROM agents WHERE agent_id='backend_lead'"))
        self.assertIn("STALE", brief)
        self.assertIn("mto graph update", brief)
        self.assertIn("mto graph query", brief)
        self.assertLess(len(brief), 900)
        ok = h.e.graph_brief(h.wf, h.store.one("SELECT * FROM agents WHERE agent_id='mobile_lead'"))
        self.assertIn("CURRENT", ok)
        self.assertNotIn("mto graph update", ok)

    def test_disabled_workflows_get_no_brief_and_no_environment(self):
        h, _ = project(enabled=False)
        agent = h.store.one("SELECT * FROM agents WHERE agent_id='backend_lead'")
        self.assertEqual(h.e.graph_brief(h.wf, agent), "")
        launcher = ClaudeLauncher(Path(tempfile.mkdtemp()), h.e.graph(h.wf).config)
        self.assertNotIn("MTO_GRAPH", launcher.env(h.wf, "backend_lead", "t"))

    def test_enabled_workflows_mark_every_agent_and_put_the_brief_in_the_prompt(self):
        h, _ = project()
        home = Path(tempfile.mkdtemp())
        launcher = ClaudeLauncher(home, h.e.graph(h.wf).config)
        self.assertEqual(launcher.env(h.wf, "backend_dev", "t")["MTO_GRAPH"], "1")
        runner = Runner(h.e, h.wf, home, launcher=launcher)
        agent = h.store.one("SELECT * FROM agents WHERE agent_id='backend_lead'")
        self.assertIn("mto graph query", runner._prompt(agent, resume=False))
        self.assertIn("mto graph query", runner._prompt(agent, resume=True))


class GuardForGraphs(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.env = {"MTO_AGENT": "backend_dev", "MTO_HOME": self.home, "MTO_WORKFLOW": "wf", "MTO_GRAPH": "1"}

    def run_tool(self, tool, env=None, **args):
        return guard.check(env or self.env, {"tool_name": tool, "cwd": "C:/work", "tool_input": args})

    def test_graph_files_and_plans_are_written_only_by_the_service(self):
        for path in ("outputs/project_graph/graph.json", "outputs/backend_graph/GRAPH_REPORT.md", "outputs/manifest/records.json",
                     "outputs/plans/wallet/plan.md"):
            for tool in ("Edit", "Write"):
                self.assertIn("mto graph", self.run_tool(tool, file_path=f"C:/work/{path}") or "", (tool, path))
        self.assertIsNone(self.run_tool("Write", file_path="C:/work/backend/app/x.py"))
        self.assertIsNone(self.run_tool("Write", file_path="C:/work/outputs/reports/testing/run.md"))
        off = {k: v for k, v in self.env.items() if k != "MTO_GRAPH"}
        self.assertIsNone(self.run_tool("Write", env=off, file_path="C:/work/outputs/project_graph/graph.json"))

    def test_whole_graph_files_are_never_read_into_context(self):
        for command in ("cat outputs/project_graph/graph.json", "type outputs\\manifest\\file_registry.json",
                        "head -c 5000 outputs/backend_graph/graph.json", "python -c \"print(open('outputs/manifest/records.json').read())\""):
            self.assertIn("mto graph query", self.run_tool("Bash", command=command) or "", command)
        self.assertIn("mto graph query", self.run_tool("Read", file_path="C:/work/outputs/project_graph/graph.json") or "")
        self.assertIsNone(self.run_tool("Bash", command="mto graph query \"login flow\""))

    def test_the_first_broad_search_of_an_activation_is_sent_to_the_graph_and_the_retry_goes_through(self):
        reason = self.run_tool("Bash", command="grep -rn login .")
        self.assertIn("mto graph query", reason)
        self.assertIn("repeat", reason)
        self.assertIsNone(self.run_tool("Bash", command="grep -rn login ."))

    def test_a_graph_query_clears_the_way_and_scoped_searches_are_never_nudged(self):
        self.assertIsNone(self.run_tool("Bash", command="grep -rn login backend/app/auth.py"))
        self.assertIsNone(self.run_tool("Bash", command="find . -maxdepth 2 -name '*.py'"))
        self.assertIsNone(self.run_tool("Bash", command="mto graph explain login"))
        self.assertIsNone(self.run_tool("Bash", command="rg -n token ."))

    def test_other_broad_searches_are_nudged_once_per_activation(self):
        for n, (tool, args) in enumerate((("Glob", {"pattern": "**/*"}), ("Bash", {"command": "find . -type f"}),
                           ("Bash", {"command": "ls -R"}), ("Bash", {"command": "git ls-files"}))):
            env = {**self.env, "MTO_AGENT": f"agent{n}"}
            self.assertIn("mto graph query", self.run_tool(tool, env=env, **args) or "", args)
            self.assertIsNone(self.run_tool(tool, env=env, **args), args)

    def test_the_runner_clears_the_flag_at_each_activation(self):
        self.run_tool("Bash", command="grep -rn a .")
        flags = Path(self.home) / "graph_flags"
        self.assertTrue(list(flags.iterdir()))
        from mto.runner import clear_graph_flag
        clear_graph_flag(Path(self.home), "backend_dev")
        self.assertIn("mto graph query", self.run_tool("Bash", command="grep -rn a ."))


class HumanOnlyAndHooks(unittest.TestCase):
    def test_agents_cannot_rebuild_recover_or_ingest(self):
        env = {"MTO_AGENT": "backend_dev", "MTO_HOME": tempfile.mkdtemp(), "MTO_GRAPH": "1"}
        for command in ("mto graph rebuild", "mto graph recover", "mto graph ingest x.json", "mto graph init", "mto graph graph-view",
                        "mto graph install-git-hook"):
            reason = guard.check(env, {"tool_name": "Bash", "tool_input": {"command": command}})
            self.assertIn("human operator", reason or "", command)
        self.assertIsNone(guard.check(env, {"tool_name": "Bash", "tool_input": {"command": "mto graph update --task T-1"}}))

    def test_git_hooks_refresh_the_graph_and_never_overwrite_someone_elses_hook(self):
        root = Path(tempfile.mkdtemp())
        (root / ".git" / "hooks").mkdir(parents=True)
        mine = "#!/bin/sh\necho mine\n"
        (root / ".git/hooks/post-merge").write_text(mine, encoding="utf-8")
        written = install_git_hook(root, Path(tempfile.mkdtemp()))
        self.assertEqual(sorted(Path(w).name for w in written), ["post-checkout", "post-commit"])
        self.assertIn("graph update --all", (root / ".git/hooks/post-commit").read_text(encoding="utf-8"))
        self.assertEqual((root / ".git/hooks/post-merge").read_text(encoding="utf-8"), mine)
        with self.assertRaisesRegex(MtoError, "not a git repository"):
            install_git_hook(Path(tempfile.mkdtemp()), root)


class CommandLine(unittest.TestCase):
    def test_graph_commands_work_end_to_end_for_the_human_operator(self):
        root = make_project()
        cfg = graph_config(root)
        cfg_file = Path(tempfile.mkdtemp()) / "wf.json"
        cfg_file.write_text(json.dumps({**cfg, "workflow": {"objective": "x"}}), encoding="utf-8")
        env = {**os.environ, "MTO_HOME": str(Path(tempfile.mkdtemp()) / ".mto")}
        for key in ("MTO_TOKEN", "MTO_AGENT", "MTO_WORKFLOW"):
            env.pop(key, None)

        def mto(*args):
            done = subprocess.run([sys.executable, str(MAIN), *args], capture_output=True, text=True, env=env, timeout=120)
            return done.returncode, done.stdout, done.stderr

        self.assertEqual(mto("init", "--config", str(cfg_file))[0], 0)
        code, out, err = mto("graph", "status")
        self.assertEqual((code, json.loads(out)["state"]), (0, "CURRENT"), err)
        code, out, err = mto("graph", "query", "login", "--limit", "3")
        self.assertEqual(code, 0, err)
        self.assertLessEqual(len(json.loads(out)["nodes"]), 3)
        write(root, "backend/app/cli.py", "def cli():\n    return 1\n")
        self.assertEqual(json.loads(mto("graph", "status")[1])["state"], "STALE")
        code, out, err = mto("graph", "update", "--all")
        self.assertEqual((code, json.loads(out)["status"]), (0, "INCREMENTAL_UPDATE_COMPLETED"), err)
        code, out, err = mto("graph", "impact", "backend/app/auth.py")
        self.assertIn("mobile", json.loads(out)["teams"])
        (root / "backend/app/cli.py").unlink()
        self.assertEqual(json.loads(mto("graph", "update", "--all")[1])["deleted"], ["backend/app/cli.py"])
        self.assertEqual(mto("graph", "rebuild")[0], 0)


if __name__ == "__main__":
    unittest.main()
