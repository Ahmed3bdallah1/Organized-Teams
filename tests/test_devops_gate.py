"""Delivery safety enforced in code: a failed QA outcome holds the delivery team, secrets never enter reports,
and agents cannot run production deploy commands."""
import importlib.util
import json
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

AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"
GITHUB_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
PASSWORD = "Zk3hP9qLw2Vx8TnB5mRc"
PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"


def ops_config(workspace=None, **limits):
    cfg = config(team("team_a"), {**team("qa", ["team_a"]), "release_gate": True},
                 {**team("ship", ["qa"]), "secret_scan": True, "shell_deny": ["production_deploy"]},
                 **{"max_review_rounds": 8, **limits})
    if workspace:
        cfg["runtime"] = {"workspace": str(workspace)}
    return cfg


def qa_approved(h, outcome):
    h.start()
    h.deliver("team_a")
    h.approve("team_a")
    h.deliver("qa", outcome=outcome)
    h.approve("qa")


class QaClearance(unittest.TestCase):
    def test_delivery_waits_while_the_approved_qa_outcome_is_fail_or_blocked(self):
        for outcome in ("FAIL", "BLOCKED"):
            h = Harness(ops_config())
            qa_approved(h, outcome)
            self.assertEqual(h.state("qa"), "APPROVED")
            self.assertEqual(h.state("ship"), "PENDING", outcome)

    def test_a_held_delivery_blocks_the_workflow_and_tells_the_orchestrator_why(self):
        h = Harness(ops_config())
        qa_approved(h, "FAIL")
        self.assertEqual(h.wf_state(), "BLOCKED")
        notices = [m for m in h.inbox("orchestrator") if m["message_type"] == "SYSTEM_NOTICE"]
        kinds = [m["context"]["kind"] for m in notices]
        self.assertEqual(kinds.count("release_gate_failed"), 1)
        self.assertNotIn("ready_to_finalize", kinds)
        gate = notices[kinds.index("release_gate_failed")]["context"]
        self.assertEqual((gate["team"], gate["outcome"], gate["held_teams"]), ("qa", "FAIL", ["ship"]))
        held = {t["team"]: t["held_by"] for t in h.e.status(h.wf)["teams"]}
        self.assertEqual(held, {"team_a": None, "qa": None, "ship": "qa outcome FAIL"})
        report = report_markdown(h.e, h.wf)
        self.assertIn("ship is held by qa outcome FAIL", report.splitlines()[3])

    def test_delivery_starts_on_pass_and_pass_with_warnings(self):
        for outcome in ("PASS", "PASS_WITH_WARNINGS"):
            h = Harness(ops_config())
            qa_approved(h, outcome)
            self.assertEqual(h.state("ship"), "ACTIVE", outcome)

    def test_delivery_starts_once_qa_reverifies_and_passes(self):
        h = Harness(ops_config())
        qa_approved(h, "FAIL")
        iid = h.e.request_revision(h.who("orchestrator"), h.wf, "qa", "re-run after the fixes", sections=["report"])
        h.e.start_revision(h.lead("qa"), h.wf)
        h.work("qa")
        h.e.submit(h.lead("qa"), h.wf, h.content("qa", outcome="PASS", revision_reason="reverified",
                                                 changed_sections=["report"], resolves_issues=[iid]))
        h.approve("qa")
        self.assertEqual(h.state("ship"), "ACTIVE")


class SecretsStayOutOfReports(unittest.TestCase):
    def ship(self, workspace):
        h = Harness(ops_config(workspace))
        qa_approved(h, "PASS")
        h.work("ship")
        h.e.complete_work(h.lead("ship"), h.wf)
        return h

    def test_deliverable_and_artifacts_are_scanned_without_echoing_the_value(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "docs").mkdir()
        (folder / "docs" / "pipeline.yml").write_text(
            f"name: release\nenv:\n  password: \"{PASSWORD}\"\n", encoding="utf-8")
        (folder / "docs" / "key.pem").write_text(f"{PRIVATE_KEY}\nMIIEvQ\n", encoding="utf-8")
        h = self.ship(folder)
        cases = [({"completed_work": [f"deployed using {AWS_KEY}"]}, "AWS access key", "completed_work"),
                 ({"artifacts": ["docs/pipeline.yml"]}, "credential assigned", "docs/pipeline.yml:3"),
                 ({"artifacts": ["docs/key.pem"]}, "private key", "docs/key.pem:1")]
        for extra, kind, where in cases:
            with self.assertRaises(MtoError) as refused:
                h.e.submit(h.lead("ship"), h.wf, h.content("ship", **extra))
            message = str(refused.exception)
            self.assertIn(kind, message)
            self.assertIn(where, message)
            for value in (AWS_KEY, PASSWORD, "MIIEvQ"):
                self.assertNotIn(value, message)

    def test_secret_names_and_placeholders_pass(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "pipeline.yml").write_text(
            "env:\n  DB_PASSWORD: ${{ secrets.DB_PASSWORD }}\n  api_key: \"<set in the secret store>\"\n"
            "  token: REPLACE_WITH_YOUR_TOKEN_HERE\n  password: changeme\n  secret = get_password_from_vault()\n"
            "  url: postgres://app:${DB_PASSWORD}@db/app\n", encoding="utf-8")
        h = self.ship(folder)
        h.e.submit(h.lead("ship"), h.wf, h.content(
            "ship", artifacts=["pipeline.yml"], risks=["rotate STRIPE_API_KEY and DB_PASSWORD every quarter"]))
        self.assertEqual(h.state("ship"), "SUBMITTED")

    def test_teams_without_the_flag_are_not_scanned(self):
        h = Harness(ops_config())
        h.start()
        h.deliver("team_a", completed_work=[f"used {AWS_KEY}"])
        self.assertEqual(h.state("team_a"), "SUBMITTED")

    def test_guard_refuses_writing_a_secret_for_flagged_teams_only(self):
        env = {"MTO_AGENT": "ship_dev", "MTO_HOME": "C:/work/.mto", "MTO_SECRET_SCAN": "1"}

        def write(tool, **tool_input):
            return guard.check(env, {"tool_name": tool, "tool_input": tool_input})

        refused = write("Write", file_path="ci.yml", content=f"token: {GITHUB_TOKEN}\n")
        self.assertIn("GitHub token", refused)
        self.assertNotIn(GITHUB_TOKEN, refused)
        self.assertIsNotNone(write("Edit", file_path="ci.yml", old_string="x", new_string=f"k={AWS_KEY}"))
        self.assertIsNotNone(write("MultiEdit", file_path="ci.yml",
                                   edits=[{"old_string": "a", "new_string": f"key: {AWS_KEY}"}]))
        self.assertIsNone(write("Write", file_path="ci.yml", content="env:\n  token: ${{ secrets.TOKEN }}\n"))
        unflagged = {"MTO_AGENT": "team_a_dev", "MTO_HOME": "C:/work/.mto"}
        self.assertIsNone(guard.check(unflagged, {"tool_name": "Write", "tool_input": {
            "file_path": "ci.yml", "content": f"k={AWS_KEY}"}}))


class ProductionCommands(unittest.TestCase):
    ENV = {"MTO_AGENT": "ship_dev", "MTO_HOME": "C:/work/.mto", "MTO_SHELL_DENY": json.dumps(["production_deploy"])}

    def run_command(self, command):
        return guard.check(self.ENV, {"tool_name": "Bash", "tool_input": {"command": command}})

    def test_production_changes_publishing_and_protected_pushes_are_refused(self):
        for command in (
            "kubectl apply -f k8s/ -n production", "kubectl --context prod-eu rollout restart deploy/api",
            "terraform apply -var-file=prod.tfvars", "helm upgrade api ./chart -f values-prod.yaml",
            "gh workflow run deploy.yml -f environment=production", "gh pr merge 41 --squash",
            "gh release create v1.2.0", "git push origin main", "git push origin HEAD:production",
            "git push --force origin feature/ci", "npm publish", "vercel --prod", "eas submit -p ios",
            "aws ecs update-service --cluster prod --service api", "cd infra && terraform destroy -var env=prod",
        ):
            self.assertIn("user", self.run_command(command) or "", command)

    def test_development_test_and_staging_work_and_reads_are_allowed(self):
        for command in (
            "kubectl apply -f k8s/ -n staging", "kubectl get pods -n production", "terraform plan -var-file=prod.tfvars",
            "terraform apply -var-file=staging.tfvars", "helm upgrade api ./chart -f values-staging.yaml",
            "gh workflow run deploy.yml -f environment=staging", "git push origin feature/ci-pipeline",
            "git push origin fix/main-pipeline", "docker build -t app:prod .", "grep -rn production docs/",
            "echo production readiness product", "actionlint .github/workflows/ci.yml",
        ):
            self.assertIsNone(self.run_command(command), command)

    def test_custom_patterns_and_teams_without_rules(self):
        env = {**self.ENV, "MTO_SHELL_DENY": json.dumps([r"\bmake\s+ship-it\b"])}
        self.assertIsNotNone(guard.check(env, {"tool_name": "Bash", "tool_input": {"command": "make ship-it"}}))
        self.assertIsNone(guard.check(env, {"tool_name": "Bash", "tool_input": {"command": "kubectl apply -n production"}}))
        plain = {"MTO_AGENT": "team_a_dev", "MTO_HOME": "C:/work/.mto"}
        self.assertIsNone(guard.check(plain, {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}}))

    def test_launcher_and_prompts_carry_the_rules_to_that_team_only(self):
        launcher = ClaudeLauncher(Path(tempfile.mkdtemp()), ops_config())
        env = launcher.env("wf", "ship_dev", "t")
        self.assertEqual(json.loads(env["MTO_SHELL_DENY"]), ["production_deploy"])
        self.assertEqual(env["MTO_SECRET_SCAN"], "1")
        for name in ("MTO_SHELL_DENY", "MTO_SECRET_SCAN"):
            self.assertNotIn(name, launcher.env("wf", "team_a_dev", "t"))
        h = Harness(ops_config())
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a))) for a in ("ship_dev", "team_a_dev")}
        self.assertIn("never put a secret's value", prompt["ship_dev"])
        self.assertIn("production", prompt["ship_dev"].split("Enforced rules for your team")[1])
        self.assertNotIn("Enforced rules", prompt["team_a_dev"])


if __name__ == "__main__":
    unittest.main()
