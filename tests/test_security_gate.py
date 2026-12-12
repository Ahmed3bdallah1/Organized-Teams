"""Rules for a security assessment team: its own outcome names, mandatory statements of scope, immediate human
escalation of critical findings, and an authorized network scope enforced by the guard."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from harness import Harness, config, team
from mto.cli import report_markdown
from mto.model import Graph, MtoError
from mto.runner import ClaudeLauncher, render_system_prompt

GUARD = Path(__file__).resolve().parent.parent / "hooks" / "guard.py"
spec = importlib.util.spec_from_file_location("guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

GATE = {"clean": ["SECURE_WITHIN_TESTED_SCOPE"], "warnings": ["SECURE_WITH_WARNINGS"],
        "failing": ["VULNERABILITIES_FOUND", "BLOCKED"]}
SCOPE = ["staging.example.com", "10.20.0.0/24", "*.test.example.org"]
FIELDS = ["component", "confidence", "steps", "impact", "requirement_ids", "remediation"]
DETAILS = {"component": "POST /login", "confidence": "high", "steps": "send 200 requests in 5 s",
           "impact": "credential stuffing", "requirement_ids": "NFR-4", "remediation": "rate limit per account"}
EVIDENCE = [{"type": "reproduction", "detail": "200 attempts in 5 s were all processed (security/poc/login_rate.py)"}]


def sec_config(**extra):
    sec = {**team("sec", ["team_a"]), "release_gate": GATE, "required_fields": ["tested_scope", "unverified_areas"],
           "escalate_critical": True, "issue_fields": FIELDS, "network_scope": SCOPE,
           "issue_categories": ["confirmed_vulnerability", "potential_risk", "informational_finding"],
           "shell_deny": ["exploitation_limits"], **extra}
    return config(team("team_a"), sec, team("ship", ["sec"]), max_review_rounds=8)


def ready(cfg=None):
    h = Harness(cfg or sec_config())
    h.start()
    h.deliver("team_a")
    h.approve("team_a")
    h.work("sec")
    return h


def finding(h, severity="medium", summary="Login has no rate limit", category="confirmed_vulnerability"):
    return h.e.report_issue(h.lead("sec"), h.wf, ["team_a"], severity, category, summary, EVIDENCE,
                            blocking=False, details=DETAILS)


def submit(h, outcome, **extra):
    h.e.complete_work(h.lead("sec"), h.wf)
    body = {"tested_scope": ["API on localhost:3000"], "unverified_areas": ["push notification provider"], **extra}
    return h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome=outcome, **body))


class OutcomeNames(unittest.TestCase):
    def test_only_the_teams_own_outcomes_are_accepted(self):
        h = ready()
        h.e.complete_work(h.lead("sec"), h.wf)
        with self.assertRaisesRegex(MtoError, "outcome must be one of.*SECURE_WITHIN_TESTED_SCOPE"):
            h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome="PASS", tested_scope=["x"], unverified_areas=["y"]))

    def test_clean_needs_no_open_finding_and_warnings_allow_only_low_and_medium(self):
        h = ready()
        iid = finding(h, "medium")
        h.e.complete_work(h.lead("sec"), h.wf)
        body = dict(tested_scope=["x"], unverified_areas=["y"])
        with self.assertRaisesRegex(MtoError, f"SECURE_WITHIN_TESTED_SCOPE.*{iid}"):
            h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome="SECURE_WITHIN_TESTED_SCOPE", **body))
        high = finding(h, "high", summary="Refresh tokens never expire")
        with self.assertRaisesRegex(MtoError, f"SECURE_WITH_WARNINGS.*{high}"):
            h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome="SECURE_WITH_WARNINGS", **body))
        h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome="VULNERABILITIES_FOUND", **body))

    def test_failing_outcomes_hold_the_next_team_and_warnings_release_it(self):
        for outcome, state in (("VULNERABILITIES_FOUND", "PENDING"), ("BLOCKED", "PENDING"),
                               ("SECURE_WITH_WARNINGS", "ACTIVE"), ("SECURE_WITHIN_TESTED_SCOPE", "ACTIVE")):
            h = ready()
            submit(h, outcome)
            h.approve("sec")
            self.assertEqual(h.state("ship"), state, outcome)
            if state == "PENDING":
                self.assertIn(f"sec outcome {outcome}", report_markdown(h.e, h.wf))

    def test_a_malformed_gate_is_a_config_error(self):
        for gate in ({"clean": ["OK"]}, {"clean": "OK", "warnings": [], "failing": []}):
            with self.assertRaisesRegex(MtoError, "release_gate"):
                Graph(sec_config(release_gate=gate))


class StatedScope(unittest.TestCase):
    def test_tested_scope_and_unverified_areas_must_be_stated(self):
        h = ready()
        h.e.complete_work(h.lead("sec"), h.wf)
        with self.assertRaisesRegex(MtoError, "unverified_areas must be stated"):
            h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome="SECURE_WITH_WARNINGS", tested_scope=["x"]))
        with self.assertRaisesRegex(MtoError, "tested_scope must be stated"):
            h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome="SECURE_WITH_WARNINGS", tested_scope=[],
                                                      unverified_areas=["y"]))
        h.e.submit(h.lead("sec"), h.wf, h.content("sec", outcome="SECURE_WITH_WARNINGS", tested_scope=["x"],
                                                  unverified_areas=["y"]))


class FindingsKeepCredentialsOut(unittest.TestCase):
    def test_evidence_summary_and_details_are_scanned_without_echoing_the_value(self):
        h = ready(sec_config(secret_scan=True))
        key = "AKIA" + "IOSFODNN7EXAMPLE"
        leaks = {"evidence": [{"type": "reproduction", "detail": f"the app ships {key} in its config (security/poc/k.py)"}],
                 "summary": f"Hard-coded key {key}"}
        for field, value in leaks.items():
            args = {"summary": "Hard-coded cloud key", "evidence": EVIDENCE, field: value}
            with self.assertRaises(MtoError) as refused:
                h.e.report_issue(h.lead("sec"), h.wf, ["team_a"], "high", "confirmed_vulnerability", args["summary"],
                                 args["evidence"], blocking=False, details=DETAILS)
            self.assertIn("AWS access key", str(refused.exception))
            self.assertNotIn("IOSFODNN7EXAMPLE", str(refused.exception))
        with self.assertRaises(MtoError) as refused:
            h.e.report_issue(h.lead("sec"), h.wf, ["team_a"], "high", "confirmed_vulnerability", "Hard-coded cloud key",
                             EVIDENCE, blocking=False, details={**DETAILS, "steps": f"unzip the apk and read {key}"})
        self.assertIn("issue.details.steps", str(refused.exception))


class CriticalFindings(unittest.TestCase):
    def test_a_critical_finding_reaches_the_user_at_once_and_must_be_acknowledged(self):
        h = ready()
        iid = finding(h, "critical", summary="Any user can read another user's wallet")
        escalation = h.e.status(h.wf)["escalations"][0]
        self.assertEqual((escalation["reason"], escalation["status"], escalation["issue_id"]),
                         ("critical_finding", "open", iid))
        self.assertTrue(h.messages(recipient_agent="user", message_type="BLOCKER"))
        orchestrator = h.messages(recipient_agent="orchestrator")
        self.assertTrue([m for m in orchestrator if m["message_type"] == "ISSUE_REPORT"])
        self.assertFalse([m for m in orchestrator if m["message_type"] == "BLOCKER"])
        report = report_markdown(h.e, h.wf)
        self.assertIn(f"mto resolve {escalation['escalation_id']} --action acknowledge", report.splitlines()[3])
        with self.assertRaisesRegex(MtoError, "cannot finalize"):
            h.e.finalize(h.who("orchestrator"), h.wf, "done")
        for refused in ("dismiss", "retry"):
            with self.assertRaisesRegex(MtoError, "acknowledge"):
                h.e.resolve_escalation(h.who("user"), h.wf, escalation["escalation_id"], refused)
        h.e.resolve_escalation(h.who("user"), h.wf, escalation["escalation_id"], "acknowledge", "seen")
        self.assertEqual(h.e._issue(h.wf, iid)["status"], "open")

    def test_lower_severities_and_other_teams_do_not_escalate(self):
        h = ready()
        finding(h, "high")
        self.assertEqual(h.e.status(h.wf)["escalations"], [])
        h = ready(sec_config(escalate_critical=False))
        finding(h, "critical")
        self.assertEqual(h.e.status(h.wf)["escalations"], [])


class AuthorizedScope(unittest.TestCase):
    ENV = {"MTO_AGENT": "sec_dev", "MTO_HOME": "C:/work/.mto", "MTO_NETWORK_SCOPE": json.dumps(SCOPE),
           "MTO_SHELL_DENY": json.dumps(["exploitation_limits"])}

    def run_command(self, command):
        return guard.check(self.ENV, {"tool_name": "Bash", "tool_input": {"command": command}})

    def test_commands_inside_the_scope_run(self):
        for command in (
            "curl http://localhost:3000/health", "curl -s https://staging.example.com/api/v1/me",
            "curl 127.0.0.1:8080/x", "nmap -sV 10.20.0.5", "nmap 10.20.0.0/28",
            "curl -d '{\"email\":\"qa@example.net\"}' http://localhost:3000/login",
            "nikto -h https://app.test.example.org", "sqlmap -u 'http://localhost:3000/search?q=1' --batch --banner",
            "pip install semgrep", "curl -L https://raw.githubusercontent.com/x/y/main/w.txt -o w.txt",
            "python -m pytest security/", "grep -rn api.example.com docs/", "curl https://staging.example.com -o out.html",
            "Invoke-WebRequest https://staging.example.com/health",
        ):
            self.assertIsNone(self.run_command(command), command)

    def test_commands_reaching_anything_else_are_refused(self):
        for command in (
            "curl https://prod.example.com/api", "curl api.partner.com/v1", "nmap -sV 203.0.113.9",
            "nmap 10.20.0.0/16", "nmap scanme.nmap.org", "nikto -h https://example.org", "nmap",
            "wget http://localhost.evil.com/x", "ssh admin@10.20.0.5", "curl http://10.21.0.1/",
            "nmap staging.example.com.evil.net", "Invoke-WebRequest https://evil.example.net/x",
            "curl https://evil.com#@staging.example.com", "curl 'https://evil.com?x=@staging.example.com/'",
            "curl https://staging.example.com@evil.com/", "nmap -iL targets.txt",
            "curl http://staging.example.com/a && curl http://evil.com/b",
        ):
            reason = self.run_command(command)
            self.assertIn("scope", reason or "", command)

    def test_exploitation_stops_at_validation(self):
        for flag in ("--dump", "--dump-all", "--passwords", "--os-shell", "--file-read=/etc/passwd"):
            self.assertIsNotNone(self.run_command(f"sqlmap -u http://localhost:3000/x {flag}"), flag)

    def test_teams_without_a_scope_are_unaffected_and_the_launcher_scopes_the_env(self):
        plain = {"MTO_AGENT": "team_a_dev", "MTO_HOME": "C:/work/.mto"}
        self.assertIsNone(guard.check(plain, {"tool_name": "Bash", "tool_input": {"command": "nmap 203.0.113.9"}}))
        launcher = ClaudeLauncher(Path(tempfile.mkdtemp()), sec_config())
        self.assertEqual(json.loads(launcher.env("wf", "sec_dev", "t")["MTO_NETWORK_SCOPE"]), SCOPE)
        self.assertNotIn("MTO_NETWORK_SCOPE", launcher.env("wf", "team_a_dev", "t"))

    def test_prompts_state_the_rules(self):
        h = Harness(sec_config())
        prompt = {a: render_system_prompt(h.e, h.wf, h.store.one(
            "SELECT * FROM agents WHERE workflow_id=? AND agent_id=?", (h.wf, a))) for a in ("sec_lead", "sec_dev")}
        rules = prompt["sec_lead"].split("Enforced rules for your team")[1].replace("\n", " ")
        for text in ("staging.example.com", "critical finding is escalated", "--non-blocking",
                     "tested_scope, unverified_areas", "SECURE_WITH_WARNINGS", "VULNERABILITIES_FOUND"):
            self.assertIn(text, rules)
        self.assertIn("staging.example.com", prompt["sec_dev"])
        self.assertNotIn("--non-blocking", prompt["sec_dev"])


if __name__ == "__main__":
    unittest.main()
