"""Rules for an independent verification team, enforced by the engine and the guard hook rather than by its prompt."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

from harness import Harness, config, team
from mto.cli import report_markdown
from mto.model import MtoError
from mto.runner import ClaudeLauncher, render_system_prompt

GUARD = Path(__file__).resolve().parent.parent / "hooks" / "guard.py"
spec = importlib.util.spec_from_file_location("guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

EVIDENCE = [{"type": "test_output", "detail": "integration_test/pay_test.dart: expected 1 charge, found 2"}]
DETAILS = {"requirement_id": "FR-7", "steps": "pay, drop the network, retry",
           "expected": "one charge", "actual": "two charges"}


def qa_config(limits=None, **qa):
    return config(team("team_a"), {**team("qa", ["team_a"]), "release_gate": True,
                                   "issue_fields": ["requirement_id", "steps", "expected", "actual"],
                                   "issue_categories": ["product_defect", "requirement_ambiguity"], **qa},
                  **(limits or {}))


def ready(cfg):
    h = Harness(cfg)
    h.start()
    h.deliver("team_a")
    h.approve("team_a")
    h.work("qa")
    return h


def report(h, severity="high", category="product_defect", summary="Retried payment charges twice",
           evidence=EVIDENCE, details=DETAILS, blocking=True):
    return h.e.report_issue(h.lead("qa"), h.wf, ["team_a"], severity, category, summary, evidence,
                            blocking=blocking, details=details)


class DefectReports(unittest.TestCase):
    def test_defect_needs_every_field_evidence_and_a_known_category(self):
        h = ready(qa_config())
        with self.assertRaisesRegex(MtoError, "expected, actual"):
            report(h, details={"requirement_id": "FR-7", "steps": "pay twice"})
        with self.assertRaisesRegex(MtoError, "evidence"):
            report(h, evidence=[])
        with self.assertRaisesRegex(MtoError, "category"):
            report(h, category="hunch")
        report(h)
        sent = [m for m in h.inbox("orchestrator") if m["message_type"] == "ISSUE_REPORT"][-1]
        self.assertEqual(sent["context"]["details"], DETAILS)

    def test_fixing_team_receives_the_reproduction(self):
        h = ready(qa_config())
        iid = report(h)
        h.e.decide_issue(h.who("orchestrator"), h.wf, iid, "accept", "reproduced", sections=["api"])
        request = [m for m in h.inbox("team_a_lead") if m["message_type"] == "REVISION_REQUEST"][0]
        self.assertEqual(request["context"]["details"]["actual"], "two charges")

    def test_informational_findings_never_block_the_reporter(self):
        h = ready(qa_config())
        report(h, severity="informational", summary="Button label differs from the copy deck")
        self.assertEqual(h.state("qa"), "ACTIVE")


class ReleaseGate(unittest.TestCase):
    def test_outcome_is_required_and_pass_needs_no_open_defects(self):
        h = ready(qa_config({"max_review_rounds": 5}))
        iid = report(h, blocking=False)
        h.e.complete_work(h.lead("qa"), h.wf)
        with self.assertRaisesRegex(MtoError, "outcome must be one of"):
            h.e.submit(h.lead("qa"), h.wf, h.content("qa"))
        with self.assertRaisesRegex(MtoError, f"PASS.*{iid}"):
            h.e.submit(h.lead("qa"), h.wf, h.content("qa", outcome="PASS"))
        with self.assertRaisesRegex(MtoError, f"PASS_WITH_WARNINGS.*{iid}"):
            h.e.submit(h.lead("qa"), h.wf, h.content("qa", outcome="PASS_WITH_WARNINGS"))
        h.e.submit(h.lead("qa"), h.wf, h.content("qa", outcome="FAIL"))

    def test_failing_outcome_blocks_finalize_and_pass_completes(self):
        for outcome, completes in (("FAIL", False), ("PASS", True)):
            h = ready(qa_config())
            h.e.complete_work(h.lead("qa"), h.wf)
            h.e.submit(h.lead("qa"), h.wf, h.content("qa", outcome=outcome))
            h.approve("qa")
            self.assertIn(f"| qa | APPROVED | v1 {outcome} |", report_markdown(h.e, h.wf))
            if completes:
                h.e.finalize(h.who("orchestrator"), h.wf, "released")
                self.assertEqual(h.wf_state(), "COMPLETED")
            else:
                with self.assertRaisesRegex(MtoError, "qa outcome is FAIL"):
                    h.e.finalize(h.who("orchestrator"), h.wf, "released")


class PromptStatesTheRules(unittest.TestCase):
    def test_qa_agents_are_told_what_the_engine_enforces(self):
        h = Harness(qa_config(write_scope=["docs/qa/*"]))
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a)))
            for a in ("qa_lead", "qa_dev", "team_a_lead")}
        for text in ("product_defect | requirement_ambiguity", '"requirement_id": "..."', "PASS_WITH_WARNINGS",
                     "docs/qa/*"):
            self.assertIn(text, prompt["qa_lead"])
        self.assertIn("docs/qa/*", prompt["qa_dev"])
        self.assertNotIn("--details", prompt["qa_dev"])
        self.assertNotIn("Enforced rules", prompt["team_a_lead"])


class WriteScope(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(tempfile.mkdtemp())
        self.env = {"MTO_AGENT": "qa_dev", "MTO_HOME": str(self.workspace / ".mto"),
                    "MTO_WRITE_SCOPE": json.dumps(["docs/qa/*", "*/integration_test/qa/*"])}

    def check(self, tool, env=None, **tool_input):
        return guard.check(env or self.env, {"tool_name": tool, "tool_input": tool_input, "cwd": str(self.workspace)})

    def test_edits_outside_the_scope_are_refused(self):
        self.assertIsNone(self.check("Write", file_path="docs/qa/TEST_REPORT.md"))
        self.assertIsNone(self.check("Write", file_path=str(self.workspace / "app" / "integration_test" / "qa" / "pay_test.dart")))
        for path in ("app/lib/main.dart", str(self.workspace / "backend" / "api.py"), "../elsewhere/x.md"):
            self.assertIn("may only change", self.check("Edit", file_path=path), path)
        self.assertIsNotNone(self.check("NotebookEdit", notebook_path="analysis.ipynb"))
        if os.name == "nt":  # another drive has no relative path to the workspace
            other = "Z:/app/main.dart" if not str(self.workspace).upper().startswith("Z") else "Y:/app/main.dart"
            self.assertIn("may only change", self.check("Write", file_path=other))

    def test_reading_is_free_and_teams_without_a_scope_are_unaffected(self):
        self.assertIsNone(self.check("Read", file_path="app/lib/main.dart"))
        self.assertIsNone(self.check("Edit", env={"MTO_AGENT": "team_a_dev", "MTO_HOME": self.env["MTO_HOME"]},
                                     file_path="app/lib/main.dart"))

    def test_launcher_gives_the_scope_to_that_team_only(self):
        launcher = ClaudeLauncher(Path(tempfile.mkdtemp()), qa_config(write_scope=["docs/qa/*"]))
        self.assertEqual(json.loads(launcher.env("wf", "qa_dev", "t")["MTO_WRITE_SCOPE"]), ["docs/qa/*"])
        self.assertEqual(json.loads(launcher.env("wf", "qa_lead", "t")["MTO_WRITE_SCOPE"]), ["docs/qa/*"])
        self.assertNotIn("MTO_WRITE_SCOPE", launcher.env("wf", "team_a_dev", "t"))


if __name__ == "__main__":
    unittest.main()
