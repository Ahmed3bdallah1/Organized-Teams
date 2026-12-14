"""The dashboard: a read-only picture of every team, task, plan, message and file change of the running workflow."""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import harness  # noqa: F401  puts the engine on the import path
from graph_fixture import write
from harness import Harness, config, team
from mto.dashboard import ReadOnlyStore, serve, snapshot
from mto.workflow import Engine
from test_graph_engine import SYNCED, project, planned


def read(h):
    store = ReadOnlyStore(h.path)
    return snapshot(Engine(store), h.wf)


def two_teams():
    h = Harness(config(team("a"), team("b", ["a"])))
    h.start()
    h.deliver("a")
    h.approve("a")
    h.review_upstream("b")
    h.e.task_add(h.lead("b"), h.wf, "build the screen", "b_dev", paths=["lib/x.dart"])
    return h


class WhatItShows(unittest.TestCase):
    def setUp(self):
        self.h = two_teams()
        self.snap = read(self.h)
        self.teams = {t["team"]: t for t in self.snap["teams"]}

    def test_each_team_with_its_stage_dependencies_tasks_deliverables_and_agents(self):
        a, b = self.teams["a"], self.teams["b"]
        self.assertEqual((a["stage"], a["approved_version"], b["depends_on"]), ("APPROVED", 1, ["a"]))
        self.assertEqual([(t["title"], t["owner"], t["status"], t["paths"]) for t in b["tasks"]],
                         [("build the screen", "b_dev", "todo", ["lib/x.dart"])])
        self.assertEqual([(d["version"], d["status"]) for d in a["deliverables"]], [(1, "approved")])
        self.assertIn("a built and verified", a["deliverables"][0]["summary"])
        self.assertEqual({x["id"] for x in b["agents"]}, {"b_lead", "b_dev", "b_qa"})
        self.assertEqual(a["tasks_done"], "1/1")

    def test_the_workflow_totals_and_nothing_secret(self):
        self.assertEqual(self.snap["workflow"]["id"], self.h.wf)
        self.assertEqual(self.snap["totals"]["teams"], 2)
        self.assertEqual(self.snap["totals"]["approved"], 1)
        blob = json.dumps(self.snap)
        self.assertNotIn("token", blob.lower())
        self.assertLess(len(blob), 60_000)

    def test_the_activity_feed_is_newest_first_and_readable(self):
        feed = self.snap["feed"]
        self.assertEqual([f["seq"] for f in feed], sorted((f["seq"] for f in feed), reverse=True))
        texts = [f["text"] for f in feed]
        self.assertTrue([t for t in texts if "approved a v1" in t], texts[:6])
        self.assertTrue([t for t in texts if "b_dev" in t and "build the screen" in t], texts[:6])
        self.assertFalse([t for t in texts if "{" in t or "(id " in t or "state REVIEWING" in t])
        self.assertTrue([t for t in texts if t.startswith("the workflow is now")], texts[:8])
        self.assertEqual(len([t for t in texts if "TEAM_ASSIGNMENT: orchestrator to a_lead" in t]), 1)
        self.assertTrue([f for f in feed if f["kind"] == "message" and "TEAM_ASSIGNMENT" in f["text"]])

    def test_open_issues_and_escalations_are_listed(self):
        h = Harness(config(team("a"), team("b", ["a"]), max_review_rounds=1))
        h.start()
        h.deliver("a")
        h.approve("a")
        iid = h.e.report_issue(h.lead("b"), h.wf, ["a"], "high", "integration", "Amounts disagree",
                               [{"type": "reproduction", "detail": "a.md section 2 vs b test"}], blocking=False)
        snap = read(h)
        self.assertEqual([(i["issue_id"], i["severity"], i["summary"]) for i in snap["issues"]], [(iid, "high", "Amounts disagree")])


class PlansAndChanges(unittest.TestCase):
    def test_without_graphs_those_sections_are_empty_not_errors(self):
        snap = read(two_teams())
        self.assertEqual((snap["plans"], snap["changes"]["updates"], snap["changes"]["pending"]), ([], [], {}))
        self.assertFalse(snap["graph"]["enabled"])

    def test_plans_updates_and_files_waiting_for_the_graph_are_shown(self):
        h, root = project()
        planned(h)
        write(root, "backend/app/new.py", "def fresh():\n    return 1\n")
        snap = read(h)
        self.assertTrue(snap["graph"]["enabled"])
        plan = snap["plans"][0]
        self.assertEqual((plan["name"], plan["version"], [r["id"] for r in plan["requirements"]]), ("project-plan", 1, ["REQ-1"]))
        self.assertEqual(snap["changes"]["pending"], {"backend": ["backend/app/new.py"]})
        h.e.graph_update(h.lead("backend"), h.wf, task_id="T-1")
        after = read(h)
        update = after["changes"]["updates"][0]
        self.assertEqual((update["team"], update["task_id"], update["added"]), ("backend", "T-1", ["backend/app/new.py"]))

        self.assertEqual(after["changes"]["pending"], {})
        backend = next(t for t in after["teams"] if t["team"] == "backend")
        self.assertGreater(backend["graph"]["nodes"], 5)


class BigFirstBuild(unittest.TestCase):
    def test_a_long_file_list_is_cut_but_counted(self):
        from graph_fixture import make_project
        from test_graph_engine import graph_config
        root = make_project({f"backend/app/m{i}.py": "def f():\n    return 1\n" for i in range(8)})
        h = Harness(graph_config(root))
        h.start()
        first = read(h)["changes"]["updates"][-1]
        self.assertEqual((len(first["added"]), first["counts"]["added"]), (12, 18))


class ReadOnlyAndLocal(unittest.TestCase):
    def setUp(self):
        self.h = two_teams()
        self.home = Path(self.h.path).parent
        self.server = serve(self.home, port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        return urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10)

    def test_it_serves_the_page_and_the_data_on_localhost_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        page = self.get("/").read().decode("utf-8")
        self.assertIn("Organized-Teams", page)
        self.assertNotIn("http://", page.replace("http://127", "").replace("http://www.w3.org", ""))
        data = json.loads(self.get("/api/state").read())
        self.assertEqual(data["workflow"]["id"], self.h.wf)

    def test_it_never_writes_to_the_workflow_database(self):
        db = sqlite3.connect(self.h.path)
        before = [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("events", "messages", "tasks", "agents")]
        updated = db.execute("SELECT updated_at FROM workflows").fetchone()
        for _ in range(3):
            self.get("/api/state").read()
        after = [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("events", "messages", "tasks", "agents")]
        self.assertEqual((before, db.execute("SELECT updated_at FROM workflows").fetchone()), (after, updated))
        with self.assertRaises(sqlite3.OperationalError):
            ReadOnlyStore(self.h.path).db.execute("DELETE FROM events")

    def test_only_get_is_allowed_and_unknown_paths_are_not_found(self):
        for method in ("POST", "PUT", "DELETE"):
            request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/state", method=method, data=b"{}")
            with self.assertRaises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(request, timeout=10)
            self.assertEqual(refused.exception.code, 405, method)
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.get("/etc/passwd")
        self.assertEqual(missing.exception.code, 404)

    def test_a_folder_with_no_workflow_gets_a_helpful_answer(self):
        empty = Path(self.h.path).parent.parent / "empty-home"
        empty.mkdir(exist_ok=True)
        (empty / "state.db").write_bytes(b"")
        server = serve(empty, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        data = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/state", timeout=10).read())
        self.assertIsNone(data["workflow"])
        self.assertIn("mto init", data["message"])


MAIN = Path(__file__).resolve().parent.parent / "engine" / "mto_main.py"


class FromTheCommandLine(unittest.TestCase):
    def start(self, home, *extra, env=None):
        base = {k: v for k, v in os.environ.items() if not k.startswith("MTO_")}
        proc = subprocess.Popen([sys.executable, str(MAIN), "dashboard", "--port", "0", *extra], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env={**base, "MTO_HOME": str(home), **(env or {})})
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)
        return proc

    def test_it_prints_its_address_and_serves_the_newest_workflow(self):
        h = two_teams()
        proc = self.start(Path(h.path).parent)
        line = proc.stdout.readline()
        self.assertRegex(line, r"dashboard: http://127\.0\.0\.1:\d+/")
        url = line.split()[1]
        self.assertEqual(json.loads(urllib.request.urlopen(url + "api/state", timeout=10).read())["workflow"]["id"], h.wf)

    def test_a_busy_port_is_reported_plainly(self):
        busy = serve(Path(two_teams().path).parent, port=0)
        self.addCleanup(busy.server_close)
        done = subprocess.run([sys.executable, str(MAIN), "dashboard", "--port", str(busy.server_address[1])], capture_output=True,
                              text=True, timeout=30, env={**{k: v for k, v in os.environ.items() if not k.startswith("MTO_")},
                                                          "MTO_HOME": str(Path(self.id()).parent)})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("port", done.stderr)

    def test_agents_cannot_start_it(self):
        proc = self.start(Path(two_teams().path).parent, env={"MTO_AGENT": "a_lead"})
        self.assertNotEqual(proc.wait(timeout=30), 0)
        self.assertIn("human operator", proc.stderr.read())


if __name__ == "__main__":
    unittest.main()
