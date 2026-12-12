"""PreToolUse guard: blocks side channels inside mto agents, stays out of ordinary sessions."""
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

GUARD = Path(__file__).resolve().parent.parent / "hooks" / "guard.py"
spec = importlib.util.spec_from_file_location("guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

HOME = str(Path("C:/work/app/.mto") if os.name == "nt" else Path("/work/app/.mto"))
AGENT = {"MTO_AGENT": "team_a_dev", "MTO_HOME": HOME}


def call(tool, **tool_input):
    return {"tool_name": tool, "tool_input": tool_input}


class GuardRules(unittest.TestCase):
    def test_inactive_outside_mto_agents(self):
        self.assertIsNone(guard.check({}, call("SendMessage", to="x")))
        self.assertIsNone(guard.check({}, call("Read", file_path=HOME + "/state.db")))

    def test_native_messaging_tools_are_blocked(self):
        for tool in ("SendMessage", "Agent", "Task", "TeamCreate", "TaskCreate"):
            self.assertIsNotNone(guard.check(AGENT, call(tool)), tool)

    def test_state_is_only_reachable_through_cli(self):
        self.assertIsNotNone(guard.check(AGENT, call("Read", file_path=HOME + "/state.db")))
        self.assertIsNotNone(guard.check(AGENT, call("Grep", pattern="x", path=".mto")))
        self.assertIsNotNone(guard.check(AGENT, call("Bash", command="ls .mto/agents")))
        self.assertIsNotNone(guard.check(AGENT, call("Bash", command="python -c 'import sqlite3'")))
        self.assertIsNotNone(guard.check(AGENT, call("Bash", command="echo $MTO_TOKEN")))
        self.assertIsNotNone(guard.check(AGENT, call("Bash", command="env -u MTO_AGENT mto status")))

    def test_human_only_commands_are_blocked(self):
        for cmd in ("mto run", "mto resolve ESC-1 --action retry", "mto init --config x", "mto.cmd log"):
            self.assertIsNotNone(guard.check(AGENT, call("Bash", command=cmd)), cmd)

    def test_normal_work_is_allowed(self):
        for cmd in ("mto inbox", "mto send --to team_a_qa --type QUESTION --text hi", "npm test", "git diff"):
            self.assertIsNone(guard.check(AGENT, call("Bash", command=cmd)), cmd)
        self.assertIsNone(guard.check(AGENT, call("Edit", file_path="src/app.py")))


class GuardProcess(unittest.TestCase):
    def run_guard(self, event, env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("MTO_")}
        return subprocess.run([sys.executable, str(GUARD)], input=json.dumps(event), capture_output=True,
                              text=True, env={**base, **env})

    def test_exit_code_2_blocks_with_reason(self):
        out = self.run_guard(call("SendMessage", to="team_b_dev"), AGENT)
        self.assertEqual(out.returncode, 2)
        self.assertIn("mto send", out.stderr)

    def test_exit_code_0_allows(self):
        self.assertEqual(self.run_guard(call("Bash", command="mto inbox"), AGENT).returncode, 0)


if __name__ == "__main__":
    unittest.main()
