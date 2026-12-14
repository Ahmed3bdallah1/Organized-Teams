"""The real graph-view CLI merged into the project graph. Skipped where graphifyy is not installed."""
import importlib.util
import json
import sys
import unittest

from graph_fixture import make_project, service, write
from mto.graph_core import read_json

INSTALLED = importlib.util.find_spec("graphify") is not None
TS = "export class Api {\n  get() { return helper(); }\n}\nexport function helper() { return 1; }\n"


def nodes(svc, name="project"):
    return {n["id"]: n for n in svc.load(name)["nodes"]}


def relations(svc):
    return {(e["source"], e["relation"], e["target"]): e for e in svc.load("project")["links"]}


@unittest.skipUnless(INSTALLED, "graphifyy is not installed")
class RealGraphView(unittest.TestCase):
    def setUp(self):
        self.root = make_project({"backend/web/app.ts": TS})
        self.svc = service(self.root)
        self.svc.init()

    def test_it_is_detected_with_its_version(self):
        info = self.svc.graph_view_info()
        self.assertTrue(info["available"])
        self.assertRegex(info["version"], r"^\d+\.\d+")

    def test_merging_adds_what_the_local_parser_missed_without_duplicating_what_it_found(self):
        before = nodes(self.svc)
        self.assertNotIn("Api.get", " ".join(before))
        report = self.svc.run_graph_view()
        self.assertEqual(report["status"], "MERGED", report)
        after = nodes(self.svc)
        in_app = [n for n in after.values() if n.get("source_file") == "backend/web/app.ts"]
        self.assertEqual(len([n for n in in_app if n["label"].strip(".()") == "helper"]), 1)
        added = [n for n in in_app if n.get("engine") == "graph-view"]
        self.assertTrue([n for n in added if "get" in n["label"]], [n["label"] for n in in_app])
        self.assertEqual(added[0]["owner_team"], "backend")
        call = [e for (s, r, t), e in relations(self.svc).items()
                if r == "calls" and s.startswith("graph-view:") and t == "sym:backend/web/app.ts::helper"]
        self.assertEqual([c["confidence"] for c in call], ["EXTRACTED"])
        self.assertGreater(report["mapped"], 3)
        self.assertEqual(self.svc.validate(), [])
        self.assertIn("backend", {n["owner_team"] for n in added})

    def test_a_second_merge_replaces_the_first_instead_of_piling_up(self):
        self.svc.run_graph_view()
        count = len(nodes(self.svc))
        self.svc.run_graph_view()
        self.assertEqual(len(nodes(self.svc)), count)
        self.assertEqual(self.svc.validate(), [])

    def test_the_manifest_records_the_version_and_when_it_was_merged(self):
        self.svc.run_graph_view()
        manifest = read_json(self.root / "outputs/manifest/project_manifest.json")
        self.assertTrue(manifest["graph_view"]["available"])
        self.assertRegex(manifest["graph_view"]["version"], r"^\d+\.")
        self.assertTrue(manifest["graph_view"]["last_merged_at"])

    def test_secrets_stay_out_even_though_graph_view_reads_the_folder(self):
        self.svc.run_graph_view()
        blob = (self.root / "outputs/project_graph/graph.json").read_text(encoding="utf-8")
        blob += (self.root / "outputs/manifest/records.json").read_text(encoding="utf-8")
        self.assertNotIn("do-not-index-this-value", blob)

    def test_the_local_graph_updates_keep_working_with_graph_view_nodes_present(self):
        self.svc.run_graph_view()
        write(self.root, "backend/app/new.py", "def fresh():\n    return 1\n")
        report = self.svc.update(team="backend")
        self.assertEqual(report["status"], "INCREMENTAL_UPDATE_COMPLETED")
        self.assertIn("sym:backend/app/new.py::fresh", nodes(self.svc))
        self.assertTrue([n for n in nodes(self.svc).values() if n.get("engine") == "graph-view"])
        self.assertEqual(self.svc.validate(), [])


class GraphViewUnavailableOrBroken(unittest.TestCase):
    def setUp(self):
        self.svc = service(make_project())
        self.svc.init()
        self.before = self.svc.load("project")

    def test_a_missing_cli_is_reported_and_the_graph_is_untouched(self):
        self.svc.graph_view_info = lambda: {"available": False, "version": None, "command": None}
        report = self.svc.run_graph_view()
        self.assertEqual(report["status"], "UNAVAILABLE")
        self.assertEqual(self.svc.load("project"), self.before)

    def test_a_failing_run_is_reported_with_its_error_and_the_graph_is_untouched(self):
        self.svc.graph_view_info = lambda: {"available": True, "version": "0", "command": [
            sys.executable, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(3)", "--"]}
        report = self.svc.run_graph_view()
        self.assertEqual(report["status"], "FAILED")
        self.assertIn("boom", report["error"])
        self.assertEqual((self.svc.load("project"), self.svc.validate()), (self.before, []))

    def test_graph_view_output_that_names_nothing_we_know_still_merges_safely(self):
        report = self.svc.ingest({"nodes": [{"id": "x", "label": "Ghost()", "source_file": "nowhere.py",
                                             "_callable": True}],
                                  "links": [{"source": "x", "target": "missing", "relation": "calls",
                                             "confidence": "INFERRED", "confidence_score": 0.5}]})
        self.assertEqual(report["nodes"], 1)
        self.assertEqual(self.svc.validate(), [])
        self.assertEqual(report["edges"], 0)


class WhatIsKept(unittest.TestCase):
    def test_docstring_rationale_nodes_and_bare_module_placeholders_are_left_out(self):
        svc = service(make_project())
        svc.init()
        count = len(nodes(svc))
        report = svc.ingest({"nodes": [
            {"id": "doc", "label": "Parse inline JSON, or @path to read JSON from a file.", "file_type": "rationale",
             "source_file": "backend/app/auth.py"},
            {"id": "mod", "label": "argparse", "file_type": "code", "source_file": ""},
            {"id": "real", "label": "inner()", "file_type": "code", "_callable": True,
             "source_file": "backend/app/auth.py", "source_location": "L3"}],
            "links": [{"source": "doc", "target": "real", "relation": "rationale_for", "confidence": "EXTRACTED"},
                      {"source": "real", "target": "mod", "relation": "imports", "confidence": "EXTRACTED"}]})
        self.assertEqual((report["nodes"], report["edges"]), (1, 0))
        self.assertEqual(len(nodes(svc)), count + 1)
        self.assertEqual(nodes(svc)["graph-view:real"]["kind"], "function")


class InTheWorkflow(unittest.TestCase):
    def test_init_runs_graph_view_when_the_config_asks_for_it_and_never_otherwise(self):
        from harness import Harness
        from test_graph_engine import graph_config
        root = make_project({"backend/web/app.ts": TS})
        cfg = graph_config(root)
        h = Harness(cfg)
        self.assertNotIn("last_merged_at", read_json(root / "outputs/manifest/project_manifest.json")["graph_view"])
        if INSTALLED:
            root2 = make_project({"backend/web/app.ts": TS})
            cfg2 = graph_config(root2)
            cfg2["graph"]["graph_view"] = "auto"
            Harness(cfg2)
            self.assertTrue(read_json(root2 / "outputs/manifest/project_manifest.json")["graph_view"]["last_merged_at"])
        self.assertIsNotNone(h)


if __name__ == "__main__":
    unittest.main()
