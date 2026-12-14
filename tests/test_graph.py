"""The persistent graph service: layout, first build, reuse, incremental updates, concurrency, recovery, queries."""
import json
import os
import threading
import time
import unittest
from pathlib import Path

from graph_fixture import make_project, service, write
from mto import graph_query
from mto.graph_core import GraphService


def nodes(svc, name="project"):
    return {n["id"]: n for n in svc.load(name)["nodes"]}


def relations(svc, name="project"):
    return {(e["source"], e["relation"], e["target"]): e for e in svc.load(name)["links"]}


class FirstInitialization(unittest.TestCase):
    def setUp(self):
        self.root = make_project()
        self.svc = service(self.root)
        self.report = self.svc.init()

    def test_creates_the_output_structure_once_and_only_once(self):
        out = self.root / "outputs"
        for rel in ("plans", "project_graph/graph.json", "project_graph/graph_metadata.json",
                    "project_graph/GRAPH_REPORT.md", "project_graph/graph.html", "project_graph/update_history.json",
                    "planning_graph/graph.json", "backend_graph/graph.json", "mobile_graph/graph.json",
                    "testing_graph/graph.json", "devops_graph/graph.json", "security_graph/graph.json",
                    "manifest/project_manifest.json", "manifest/graph_registry.json", "manifest/dependency_registry.json",
                    "manifest/file_registry.json", "manifest/update_queue.json", "reports/architecture",
                    "reports/implementation", "reports/testing", "reports/security", "reports/releases"):
            self.assertTrue((out / rel).exists(), rel)
        self.assertEqual(self.report["action"], "created")
        before = sorted(str(p) for p in out.rglob("*"))
        self.assertEqual(service(self.root).init()["action"], "reused")
        self.assertEqual(before, sorted(str(p) for p in out.rglob("*")))

    def test_graphs_are_valid_and_carry_the_required_metadata(self):
        self.assertEqual(self.svc.validate(), [])
        meta = json.loads((self.root / "outputs/project_graph/graph_metadata.json").read_text(encoding="utf-8"))
        for key in ("graph_id", "graph_name", "graph_owner_team", "graph_schema_version", "graph_engine",
                    "graph_engine_version", "project_id", "project_root", "source_commit", "source_branch",
                    "last_updated_at", "last_validated_at", "source_file_count", "indexed_file_count", "node_count",
                    "edge_count", "stale_status", "update_status", "graph_version", "content_hash",
                    "related_graph_versions", "last_successful_build", "unparsed_files"):
            self.assertIn(key, meta, key)
        self.assertEqual((meta["stale_status"], meta["update_status"], meta["graph_version"]), ("CURRENT", "UP_TO_DATE", 1))
        self.assertGreater(meta["node_count"], 10)

    def test_secrets_and_ignored_folders_are_never_read_or_indexed(self):
        ids = nodes(self.svc)
        self.assertNotIn("file:node_modules/pkg/index.js", ids)
        self.assertTrue(ids["file:.env"]["secret_reference"])
        blob = (self.root / "outputs/manifest/file_registry.json").read_text(encoding="utf-8")
        blob += (self.root / "outputs/project_graph/graph.json").read_text(encoding="utf-8")
        self.assertNotIn("do-not-index-this-value", blob)

    def test_the_graph_holds_code_architecture_and_engineering_facts_with_honest_confidence(self):
        ids, rel = nodes(self.svc), relations(self.svc)
        self.assertEqual(ids["sym:backend/app/auth.py::login"]["kind"], "function")
        self.assertEqual(ids["endpoint:POST /api/login"]["kind"], "api_endpoint")
        self.assertEqual(ids["table:users"]["kind"], "db_table")
        self.assertEqual(ids["test:backend/tests/test_auth.py::test_login"]["kind"], "test_case")
        self.assertEqual(ids["pipeline:.github/workflows/ci.yml"]["kind"], "pipeline")
        direct = rel[("sym:backend/app/auth.py::login", "calls", "sym:backend/app/auth.py::validate_token")]
        self.assertEqual(direct["confidence"], "EXTRACTED")
        imported = rel[("file:backend/app/routes.py", "imports", "file:backend/app/auth.py")]
        self.assertEqual(imported["confidence"], "EXTRACTED")
        consumed = rel[("file:lib/api_client.dart", "consumes", "endpoint:POST /api/login")]
        self.assertEqual(consumed["confidence"], "INFERRED")
        self.assertEqual(ids["file:backend/app/auth.py"]["owner_team"], "backend")
        self.assertEqual(ids["file:backend/tests/test_auth.py"]["owner_team"], "qa")

    def test_team_graphs_are_views_with_links_into_the_project_graph(self):
        backend, mobile = nodes(self.svc, "backend"), nodes(self.svc, "mobile")
        self.assertIn("file:backend/app/auth.py", backend)
        self.assertTrue(backend["file:lib/api_client.dart"]["stub"])
        self.assertNotIn("file:lib/models/user.dart", backend)
        self.assertTrue(mobile["endpoint:POST /api/login"]["stub"])
        self.assertEqual(mobile["endpoint:POST /api/login"]["owner_team"], "backend")
        self.assertIn("test:backend/tests/test_auth.py::test_login", nodes(self.svc, "testing"))


class ImportResolution(unittest.TestCase):
    def test_relative_python_imports_resolve_to_the_module_and_are_not_reported_as_broken(self):
        root = make_project({"backend/app/rel.py": "from .auth import login\nfrom . import routes\n\n\ndef r():\n    return login(1, 2)\n",
                             "backend/app/rel2.py": "from .missing import thing\n",
                             "backend/app/consts.py": "LIMIT = 3\nfrom os import path as os_path\n",
                             "backend/app/rel3.py": "from .consts import LIMIT, os_path\n"})
        svc = service(root)
        svc.init()
        rel = relations(svc)
        self.assertIn(("file:backend/app/rel.py", "imports", "file:backend/app/auth.py"), rel)
        self.assertIn(("file:backend/app/rel.py", "imports", "file:backend/app/routes.py"), rel)
        unresolved = svc.rebuild()["unresolved_references"]
        self.assertEqual([u for u in unresolved if u[0] == "backend/app/rel.py"], [])
        self.assertIn(["backend/app/rel2.py", ".missing"], unresolved)
        self.assertEqual([u for u in unresolved if u[0] == "backend/app/rel3.py"], [])
        self.assertIn(("file:backend/app/rel3.py", "imports", "file:backend/app/consts.py"), rel)


class SessionReuse(unittest.TestCase):
    def test_a_new_session_reuses_the_graph_without_parsing_anything(self):
        root = make_project()
        service(root).init()
        fresh = service(root)
        calls = []
        original = fresh.extract_file
        fresh.extract_file = lambda *a, **k: calls.append(a) or original(*a, **k)
        status = fresh.status("mobile")
        self.assertEqual(status["state"], "CURRENT")
        self.assertEqual(fresh.update(team="mobile")["status"], "UP_TO_DATE")
        self.assertEqual(calls, [])
        self.assertEqual(status["graph_version"], 1)
        self.assertEqual(service(root).init()["action"], "reused")

    def test_a_different_project_identity_is_refused(self):
        root = make_project()
        service(root).init()
        manifest = root / "outputs/manifest/project_manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["project_id"] = "someone-else"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertTrue([p for p in service(root).validate() if "project" in p])


class IncrementalUpdates(unittest.TestCase):
    def setUp(self):
        self.root = make_project()
        self.svc = service(self.root)
        self.svc.init()

    def reparsed(self, **kw):
        seen = []
        original = self.svc.extract_file
        self.svc.extract_file = lambda rel, text: seen.append(rel) or original(rel, text)
        report = self.svc.update(**kw)
        self.svc.extract_file = original
        return report, seen

    def test_only_the_changed_file_is_parsed_and_the_team_and_project_graphs_move(self):
        write(self.root, "backend/app/auth.py", Path(self.root / "backend/app/auth.py").read_text() + "\n\ndef logout():\n    return 1\n")
        report, seen = self.reparsed(team="backend", task_id="T-1")
        self.assertEqual(seen, ["backend/app/auth.py"])
        self.assertEqual(report["status"], "INCREMENTAL_UPDATE_COMPLETED")
        self.assertEqual(report["modified"], ["backend/app/auth.py"])
        self.assertIn("sym:backend/app/auth.py::logout", report["affected_nodes"]["added"])
        self.assertIn("sym:backend/app/auth.py::logout", nodes(self.svc))
        self.assertIn("sym:backend/app/auth.py::logout", nodes(self.svc, "backend"))
        self.assertEqual(report["graph_versions"]["backend"], [1, 2])
        self.assertEqual(report["graph_versions"]["project"], [1, 2])
        self.assertNotIn("mobile", report["graph_versions"])
        self.assertEqual(report["task_id"], "T-1")
        self.assertEqual(report["validation"], "VALID")

    def test_deleted_files_remove_their_nodes_and_every_relationship_to_them(self):
        (self.root / "backend/app/auth.py").unlink()
        report = self.svc.update(team="backend")
        self.assertEqual(report["deleted"], ["backend/app/auth.py"])
        ids = nodes(self.svc)
        self.assertFalse([i for i in ids if "auth.py" in i and "tests" not in i])
        self.assertFalse([e for e in self.svc.load("project")["links"] if "backend/app/auth.py" in e["source"] + e["target"]])
        self.assertEqual(self.svc.validate(), [])

    def test_a_renamed_file_moves_its_nodes_and_keeps_the_importers_connected(self):
        (self.root / "backend/app/auth.py").rename(self.root / "backend/app/authn.py")
        report = self.svc.update(team="backend")
        self.assertEqual(report["renamed"], [["backend/app/auth.py", "backend/app/authn.py"]])
        ids = nodes(self.svc)
        self.assertIn("sym:backend/app/authn.py::login", ids)
        self.assertNotIn("file:backend/app/auth.py", ids)
        self.assertEqual(self.svc.validate(), [])
        self.assertIn(["backend/app/routes.py", "app.auth"], report["unresolved_references"])

    def test_changing_an_api_flags_its_consumers_in_other_teams(self):
        write(self.root, "backend/app/routes.py", "@router.post('/api/signin')\ndef login_route(body):\n    return 1\n")
        report = self.svc.update(team="backend")
        ids = nodes(self.svc)
        self.assertNotIn("endpoint:POST /api/login", ids)
        self.assertIn("endpoint:POST /api/signin", ids)
        self.assertIn("mobile", report["impacted_teams"])
        self.assertIn("file:lib/api_client.dart", report["impacted_teams"]["mobile"])
        self.assertFalse([k for k in relations(self.svc) if k[0] == "file:lib/api_client.dart" and k[2].startswith("endpoint:POST /api/login")])

    def test_a_team_updates_only_its_own_files_and_reports_the_rest_as_pending(self):
        write(self.root, "lib/models/user.dart", "class User {\n  final int id;\n}\n")
        write(self.root, "backend/app/extra.py", "def extra():\n    return 1\n")
        report = self.svc.update(team="backend")
        self.assertEqual(report["added"], ["backend/app/extra.py"])
        self.assertEqual(report["pending"], ["lib/models/user.dart"])
        self.assertEqual(self.svc.status("mobile")["state"], "STALE")
        self.assertEqual(self.svc.status("backend")["state"], "CURRENT")

    def test_stale_detection_names_the_changed_files_per_team(self):
        write(self.root, "lib/api_client.dart", "class ApiClient {}\n")
        status = self.svc.status("mobile")
        self.assertEqual((status["state"], status["stale"]["modified"]), ("STALE", ["lib/api_client.dart"]))
        self.assertEqual(self.svc.status("backend")["state"], "CURRENT")
        self.assertEqual(graph_query.stale(self.svc)["modified"], ["lib/api_client.dart"])

    def test_requirement_mentions_connect_code_and_tests_to_the_plan(self):
        self.svc.persist_plan({"requirements": [{"id": "REQ-AUTH-001", "title": "Sign in"}]})
        rel = relations(self.svc)
        self.assertEqual(rel[("file:backend/app/auth.py", "implements_requirement", "req:REQ-AUTH-001")]["confidence"], "EXTRACTED")
        self.assertIn(("req:REQ-AUTH-001", "tested_by", "file:backend/tests/test_auth.py"), rel)


class Concurrency(unittest.TestCase):
    def test_simultaneous_updates_by_different_teams_lose_nothing(self):
        root = make_project()
        service(root).init()
        write(root, "backend/app/b.py", "def b():\n    return 1\n")
        write(root, "lib/m.dart", "class M {}\n")
        results, errors = {}, []

        def run(team):
            try:
                results[team] = service(root).update(team=team)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(t,)) for t in ("backend", "mobile")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        ids = nodes(service(root))
        self.assertIn("sym:backend/app/b.py::b", ids)
        self.assertIn("sym:lib/m.dart::M", ids)
        self.assertEqual(service(root).validate(), [])

    def test_a_dead_updates_lock_and_half_finished_marker_are_recovered(self):
        root = make_project()
        svc = service(root)
        svc.init()
        lock = root / "outputs/manifest/update.lock"
        lock.write_text("pid=999999", encoding="utf-8")
        old = time.time() - 3600
        os.utime(lock, (old, old))
        queue = root / "outputs/manifest/update_queue.json"
        queue.write_text(json.dumps([{"id": "Q-1", "team": "backend", "status": "IN_PROGRESS"}]), encoding="utf-8")
        write(root, "backend/app/c.py", "def c():\n    return 1\n")
        report = service(root).update(team="backend")
        self.assertEqual(report["status"], "INCREMENTAL_UPDATE_COMPLETED")
        self.assertIn("sym:backend/app/c.py::c", nodes(service(root)))
        self.assertFalse([q for q in json.loads(queue.read_text(encoding="utf-8")) if q["status"] == "IN_PROGRESS"])

    def test_a_live_lock_makes_the_update_wait_then_report_pending_instead_of_corrupting(self):
        root = make_project()
        svc = service(root, lock_timeout=0.3)
        svc.init()
        (root / "outputs/manifest/update.lock").write_text("pid=1", encoding="utf-8")
        write(root, "backend/app/d.py", "def d():\n    return 1\n")
        report = svc.update(team="backend")
        self.assertEqual(report["status"], "UPDATE_PENDING")
        self.assertNotIn("sym:backend/app/d.py::d", nodes(svc))


class CorruptionRecovery(unittest.TestCase):
    def test_a_corrupted_graph_is_restored_without_reparsing_and_the_previous_version_is_kept(self):
        root = make_project()
        svc = service(root)
        svc.init()
        write(root, "backend/app/e.py", "def e():\n    return 1\n")
        svc.update(team="backend")
        graph = root / "outputs/project_graph/graph.json"
        self.assertTrue((root / "outputs/project_graph/previous/graph.json").exists())
        graph.write_text("{ not json", encoding="utf-8")
        fresh = service(root)
        seen = []
        original = fresh.extract_file
        fresh.extract_file = lambda *a: seen.append(a) or original(*a)
        self.assertTrue(fresh.validate())
        report = fresh.recover()
        self.assertEqual((report["status"], report["action"]), ("UP_TO_DATE", "recovered"))
        self.assertEqual((fresh.validate(), seen), ([], []))
        self.assertIn("sym:backend/app/e.py::e", nodes(fresh))

    def test_an_unrecoverable_registry_requires_a_full_rebuild_and_never_claims_success(self):
        root = make_project()
        svc = service(root)
        svc.init()
        (root / "outputs/manifest/file_registry.json").write_text("garbage", encoding="utf-8")
        (root / "outputs/project_graph/graph.json").write_text("garbage", encoding="utf-8")
        fresh = service(root)
        self.assertEqual(fresh.status("backend")["state"], "INVALID")
        self.assertEqual(fresh.recover()["status"], "FULL_REBUILD_REQUIRED")
        self.assertEqual(fresh.rebuild()["status"], "UP_TO_DATE")
        self.assertEqual(fresh.validate(), [])

    def test_an_unparseable_file_gives_a_partial_update_not_a_success(self):
        root = make_project()
        svc = service(root)
        svc.init()
        write(root, "backend/app/broken.py", "def (:\n")
        report = svc.update(team="backend")
        self.assertEqual(report["status"], "PARTIALLY_UPDATED")
        self.assertEqual(report["unparsed"], ["backend/app/broken.py"])
        self.assertIn("file:backend/app/broken.py", nodes(svc))


class PlansAndRecords(unittest.TestCase):
    PLAN = {"plan_name": "wallet", "requirements": [
        {"id": "REQ-AUTH-001", "title": "Sign in", "acceptance_criteria": ["valid token opens the app"]},
        {"title": "Show balance", "depends_on": ["REQ-AUTH-001"]}],
        "decisions": [{"decision": "JWT", "reasoning": "stateless"}], "unresolved_questions": ["offline mode?"]}

    def setUp(self):
        self.root = make_project()
        self.svc = service(self.root)
        self.svc.init()

    def test_an_approved_plan_is_stored_with_stable_ids_and_enters_the_planning_and_project_graphs(self):
        report = self.svc.persist_plan(self.PLAN, plan_text="# Wallet plan\n")
        plan = self.root / "outputs/plans/wallet"
        for name in ("plan.md", "requirements.json", "decisions.md", "plan_metadata.json"):
            self.assertTrue((plan / name).exists(), name)
        reqs = json.loads((plan / "requirements.json").read_text(encoding="utf-8"))["requirements"]
        self.assertEqual([r["id"] for r in reqs], ["REQ-AUTH-001", "REQ-001"])
        self.assertEqual(report["version"], 1)
        self.assertIn("req:REQ-001", nodes(self.svc, "planning"))
        rel = relations(self.svc)
        self.assertEqual(rel[("req:REQ-001", "depends_on", "req:REQ-AUTH-001")]["confidence"], "DECLARED")
        self.assertIn(("req:REQ-AUTH-001", "has_acceptance_criterion", "ac:REQ-AUTH-001:1"), rel)

    def test_a_changed_plan_becomes_a_new_version_that_names_what_changed_and_keeps_the_old_one(self):
        self.svc.persist_plan(self.PLAN)
        changed = json.loads(json.dumps(self.PLAN))
        changed["requirements"][0]["title"] = "Sign in with biometrics"
        changed["requirements"].append({"title": "Export statements"})
        changed["requirements"].pop(1)
        report = self.svc.persist_plan(changed)
        self.assertEqual(report["version"], 2)
        self.assertEqual(report["changed"], {"added": ["REQ-002"], "removed": ["REQ-001"], "modified": ["REQ-AUTH-001"]})
        self.assertIn("backend", report["affected_teams"])
        self.assertIn("project", report["affected_graphs"])
        self.assertTrue((self.root / "outputs/plans/wallet/versions/v1/requirements.json").exists())
        old = json.loads((self.root / "outputs/plans/wallet/versions/v1/requirements.json").read_text(encoding="utf-8"))
        self.assertEqual(old["requirements"][0]["title"], "Sign in")
        self.assertNotIn("req:REQ-001", nodes(self.svc))
        self.assertEqual(self.svc.persist_plan(changed)["version"], 2)

    def test_defects_and_findings_land_in_the_testing_and_security_graphs_linked_to_requirements_and_code(self):
        self.svc.persist_plan(self.PLAN)
        self.svc.add_record("defect:ISS-1", "defect", "Login accepts empty token", owner_team="qa",
                            links=[("violates_requirement", "req:REQ-AUTH-001"), ("affects", "file:backend/app/auth.py")])
        self.svc.add_record("finding:ISS-2", "security_finding", "Token never expires", owner_team="security",
                            links=[("violates_requirement", "req:REQ-AUTH-001"), ("affects", "endpoint:POST /api/login")])
        self.assertEqual(nodes(self.svc, "testing")["defect:ISS-1"]["kind"], "defect")
        self.assertEqual(nodes(self.svc, "security")["finding:ISS-2"]["kind"], "security_finding")
        self.assertIn("defect:ISS-1", nodes(self.svc))
        self.assertIn(("finding:ISS-2", "affects", "endpoint:POST /api/login"), relations(self.svc))
        self.assertTrue(nodes(self.svc, "backend")["defect:ISS-1"]["stub"])


class Queries(unittest.TestCase):
    def setUp(self):
        self.root = make_project()
        self.svc = service(self.root)
        self.svc.init()
        self.svc.persist_plan({"requirements": [{"id": "REQ-AUTH-001", "title": "Sign in"}]})

    def test_search_returns_a_small_relevant_subgraph_not_the_graph(self):
        result = graph_query.search(self.svc, "login", team="mobile", limit=5)
        labels = " ".join(n["id"] for n in result["nodes"])
        self.assertIn("endpoint:POST /api/login", labels)
        self.assertLessEqual(len(result["nodes"]), 5)
        self.assertLess(len(json.dumps(result)), 4000)
        self.assertEqual(result["graph"], "mobile")

    def test_explain_a_node_and_its_relationships(self):
        found = graph_query.explain(self.svc, "REQ-AUTH-001")
        relations_ = {(r["relation"], r["direction"], r["node"]) for r in found["relationships"]}
        self.assertIn(("implements_requirement", "in", "file:backend/app/auth.py"), relations_)
        self.assertIn(("tested_by", "out", "file:backend/tests/test_auth.py"), relations_)

    def test_dependency_path_from_the_mobile_client_to_the_backend_function(self):
        found = graph_query.path(self.svc, "lib/api_client.dart", "sym:backend/app/auth.py::login")
        ids = [n["id"] for n in found["nodes"]]
        self.assertEqual(ids[0], "file:lib/api_client.dart")
        self.assertEqual(ids[-1], "sym:backend/app/auth.py::login")
        self.assertIn("endpoint:POST /api/login", ids)

    def test_callers_consumers_and_impact(self):
        callers = graph_query.callers(self.svc, "sym:backend/app/auth.py::validate_token")
        self.assertEqual([c["id"] for c in callers["nodes"]], ["sym:backend/app/auth.py::login"])
        consumers = graph_query.callers(self.svc, "endpoint:POST /api/login")
        self.assertIn("file:lib/api_client.dart", [c["id"] for c in consumers["nodes"]])
        impact = graph_query.impact(self.svc, "backend/app/auth.py", depth=3)
        self.assertIn("mobile", impact["teams"])
        self.assertIn("file:backend/tests/test_auth.py", impact["tests"])
        self.assertIn("req:REQ-AUTH-001", impact["requirements"])
        self.assertIn("direct", impact["by_distance"])
        reached = impact["by_distance"]["direct"] + impact["by_distance"]["indirect"]
        self.assertIn("sym:backend/app/routes.py::login_route", reached)
        self.assertNotIn("sym:backend/app/routes.py::load_users", reached)
        self.assertLess(impact["affected_count"], 15)

    def test_communities_group_connected_code(self):
        groups = graph_query.communities(self.svc)["communities"]
        self.assertGreater(len(groups), 1)
        self.assertTrue(any("file:backend/app/auth.py" in g["members"] and "file:backend/tests/test_auth.py" in g["members"]
                            for g in groups))

    def test_an_unknown_reference_lists_close_candidates_instead_of_guessing(self):
        found = graph_query.explain(self.svc, "logi")
        self.assertEqual(found["status"], "AMBIGUOUS")
        self.assertTrue(found["candidates"])

    def test_graph_view_output_can_be_ingested_with_its_confidence_labels(self):
        graph_view = {"nodes": [{"id": "auth_session_validatetoken", "label": "validate token", "file_type": "code",
                               "source_file": "backend/app/auth.py", "source_location": "L2"}],
                    "edges": [{"source": "auth_session_validatetoken", "target": "sym:backend/app/auth.py::login",
                               "relation": "calls", "confidence": "INFERRED", "confidence_score": 0.7}]}
        report = self.svc.ingest(graph_view)
        self.assertEqual(report["nodes"], 1)
        self.assertEqual(nodes(self.svc)["graph-view:auth_session_validatetoken"]["engine"], "graph-view")
        self.assertEqual(relations(self.svc)[("graph-view:auth_session_validatetoken", "calls",
                                              "sym:backend/app/auth.py::login")]["confidence"], "INFERRED")


if __name__ == "__main__":
    unittest.main()
