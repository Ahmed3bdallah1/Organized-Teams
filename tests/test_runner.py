"""Runner, CLI and process-level recovery, with scripted agents in real subprocesses."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from harness import config, team
from mto.runner import BLOCKED_TOOLS, ClaudeLauncher, Runner
from mto.store import Store
from mto.workflow import Engine

FAKE = Path(__file__).with_name("fake_agent.py")
MAIN = Path(__file__).resolve().parent.parent / "engine" / "mto_main.py"
TEAMS = ("team_a", "team_b", "team_c")


class FakeLauncher(ClaudeLauncher):
    def __init__(self, home, cfg, extra_env):
        super().__init__(home, cfg)
        self.extra_env = extra_env

    def command(self, agent, session_id, resume, prompt, system_file):
        return [sys.executable, str(FAKE), "--session", session_id, prompt]

    def env(self, wf, agent_id, token):
        return {**super().env(wf, agent_id, token), **self.extra_env}


def setup(cfg, **env):
    home = Path(tempfile.mkdtemp()) / ".mto"
    home.mkdir()
    engine = Engine(Store(home / "state.db"))
    wf = engine.create_workflow(cfg)
    return engine, wf, home, FakeLauncher(home, cfg, env)


def runner(engine, wf, home, launcher, **kw):
    return Runner(engine, wf, home, launcher, poll=0.05, log=lambda m: None, **kw)


def events(engine, wf, kind):
    return engine.s.all("SELECT * FROM events WHERE workflow_id=? AND kind=? ORDER BY seq", (wf, kind))


def linear():
    return config(team("team_a"), team("team_b", ["team_a"]), team("team_c", ["team_b"]))


class RunnerEndToEnd(unittest.TestCase):
    def test_full_workflow_runs_to_completion(self):
        e, wf, home, launcher = setup(linear())
        self.assertEqual(runner(e, wf, home, launcher).run(), "COMPLETED")
        self.assertEqual([ev["data"]["team"] for ev in events(e, wf, "deliverable_approved")], list(TEAMS))
        messages = e.s.all("SELECT * FROM messages WHERE workflow_id=?", (wf,))
        self.assertEqual([m for m in messages if m["sender_team"] in TEAMS and m["recipient_team"] in TEAMS
                          and m["sender_team"] != m["recipient_team"]], [])
        self.assertEqual([m for m in messages if m["sender_role"] == "member"
                          and m["recipient_team"] != m["sender_team"]], [])
        agents = {a["agent_id"]: a for a in e.s.all("SELECT * FROM agents WHERE workflow_id=?", (wf,))}
        self.assertEqual(agents["team_a_qa"]["activations"], 0)  # never messaged, never woken
        self.assertGreater(agents["orchestrator"]["activations"], 3)
        resumed = [ev for ev in events(e, wf, "agent_activated") if ev["data"]["agent"] == "orchestrator"]
        self.assertEqual([ev["data"]["resume"] for ev in resumed][:2], [False, True])

    def test_hung_agent_is_killed_and_resumed(self):
        marker = Path(tempfile.mkdtemp()) / "hung"
        e, wf, home, launcher = setup(config(team("team_a")), FAKE_HANG="team_a_dev", FAKE_MARKER=str(marker))
        self.assertEqual(runner(e, wf, home, launcher, timeout_seconds=5).run(), "COMPLETED")
        failed = events(e, wf, "agent_failed")
        self.assertEqual([(f["data"]["agent"], f["data"]["reason"]) for f in failed], [("team_a_dev", "timed out")])

    def test_runner_restart_recovers_interrupted_agent(self):
        e, wf, home, launcher = setup(config(team("team_a"), team("team_b", ["team_a"])))
        runner(e, wf, home, launcher, max_parallel=1).run(once=True)  # orchestrator plans, team_a assigned
        lead = e.gw.identify(wf, e.gw.issue_token(wf, "team_a_lead"))
        self.assertEqual(e.inbox(lead, wf)[0]["message_type"], "TEAM_ASSIGNMENT")  # read, then the run dies
        with e.s.tx():
            e.s.update("agents", {"workflow_id": wf, "agent_id": "team_a_lead"}, run_state="running", pid=999999)
        e.s.close()

        restarted = Engine(Store(home / "state.db"))
        self.assertEqual(runner(restarted, wf, home, launcher).run(), "COMPLETED")
        self.assertEqual([ev["data"]["agent"] for ev in events(restarted, wf, "agent_interrupted")], ["team_a_lead"])

    def test_repeated_agent_failures_escalate_to_human(self):
        e, wf, home, launcher = setup(config(team("team_a")), FAKE_FAIL="team_a_dev")
        self.assertEqual(runner(e, wf, home, launcher).run(), "BLOCKED")
        esc = e.status(wf)["escalations"]
        self.assertEqual([(x["reason"], x["status"]) for x in esc], [("agent_failures", "open")])
        self.assertIsNone(e.approved(wf, "team_a"))
        blockers = e.s.all("SELECT * FROM messages WHERE workflow_id=? AND recipient_agent='team_a_lead' "
                           "AND message_type='BLOCKER'", (wf,))
        self.assertEqual(len(blockers), 1)


class ClaudeCommand(unittest.TestCase):
    def test_command_blocks_native_messaging_and_resumes_sessions(self):
        home = Path(tempfile.mkdtemp())
        launcher = ClaudeLauncher(home, {"runtime": {"claude_bin": "claude"}})
        first = launcher.command({"model": "sonnet"}, "sid-1", False, "go", home / "s.md")
        later = launcher.command({"model": None}, "sid-1", True, "go", home / "s.md")
        self.assertEqual(first[:3], ["claude", "-p", "go"])
        self.assertIn("--session-id", first)
        self.assertEqual(later[later.index("--resume") + 1], "sid-1")
        self.assertEqual(first[first.index("--disallowedTools") + 1], ",".join(BLOCKED_TOOLS))
        self.assertEqual(first[first.index("--model") + 1], "sonnet")
        hooks = json.loads((home / "agent-settings.json").read_text())["hooks"]["PreToolUse"][0]
        self.assertIn("guard.py", hooks["hooks"][0]["command"])
        env = launcher.env("wf", "team_a_dev", "tok")
        self.assertEqual((env["MTO_AGENT"], env["MTO_TOKEN"]), ("team_a_dev", "tok"))
        self.assertNotIn("CLAUDECODE", env)


class CliIdentity(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()) / ".mto"
        cfg = Path(tempfile.mkdtemp()) / "workflow.json"
        cfg.write_text(json.dumps(linear()))
        out = self.cli("init", "--config", str(cfg))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.wf = json.loads(out.stdout)["workflow"]
        self.engine = Engine(Store(self.home / "state.db"))

    def cli(self, *args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("MTO_")}
        return subprocess.run([sys.executable, str(MAIN), *args], capture_output=True, text=True,
                              env={**base, "MTO_HOME": str(self.home), **env})

    def token(self, agent):
        return self.engine.gw.issue_token(self.wf, agent)

    def test_human_can_inspect(self):
        out = self.cli("status")
        self.assertEqual(json.loads(out.stdout)["state"], "PLANNING")

    def test_agent_identity_comes_from_token(self):
        out = self.cli("whoami", MTO_AGENT="team_a_dev", MTO_TOKEN=self.token("team_a_dev"))
        self.assertEqual(json.loads(out.stdout)["role"], "member")

    def test_agent_cannot_pose_as_human(self):
        out = self.cli("status", MTO_AGENT="team_a_dev")
        self.assertEqual(out.returncode, 1)
        self.assertIn("without a token", out.stderr)
        out = self.cli("resolve", "ESC-1", "--action", "retry", MTO_TOKEN=self.token("orchestrator"))
        self.assertIn("reserved for the human operator", out.stderr)

    def test_forged_and_rotated_tokens_are_rejected(self):
        old = self.token("team_a_lead")
        self.token("team_a_lead")
        for bad in ("forged", old):
            out = self.cli("whoami", MTO_AGENT="team_a_lead", MTO_TOKEN=bad)
            self.assertEqual(out.returncode, 1)
            self.assertIn("unknown or expired agent token", out.stderr)

    def test_cross_team_send_is_denied_through_cli(self):
        out = self.cli("send", "--to", "team_b_dev", "--type", "QUESTION", "--text", "hi",
                       MTO_AGENT="team_a_dev", MTO_TOKEN=self.token("team_a_dev"))
        self.assertEqual(out.returncode, 1)
        self.assertIn("denied", out.stderr)


if __name__ == "__main__":
    unittest.main()
