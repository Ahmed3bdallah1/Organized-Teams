"""Plugins a team needs: found on this machine, passed to that team's agents only, missing ones reported."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import Harness, config, team
from mto import plugins
from mto.model import inline_config
from mto.runner import ClaudeLauncher, render_system_prompt


def plugin(root, name):
    manifest = Path(root) / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": name}), encoding="utf-8")
    return Path(root)


class TeamPlugins(unittest.TestCase):
    def setUp(self):
        claude_home = Path(tempfile.mkdtemp())
        (claude_home / "settings.json").write_text(json.dumps({"enabledPlugins": {"antislop@anti-slop": True}}))
        local = Path(tempfile.mkdtemp())
        self.synced = plugin(local / "Claude-Data" / "app" / "rpm" / "a" / "b" / "plugin_1", "ui-ux-pro-max")
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(claude_home), "LOCALAPPDATA": str(local)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def load(self, **runtime):
        design = {**team("team_a"), "plugins": ["ui-ux-pro-max", "antislop", "ghost"]}
        return inline_config({**config(design, team("team_b")), "runtime": runtime}, tempfile.mkdtemp())

    def test_each_plugin_is_resolved_once_at_init(self):
        plugins = self.load()["runtime"]["plugins"]
        self.assertEqual(plugins["antislop"], {"status": "enabled"})  # loads in every headless run already
        self.assertEqual(plugins["ui-ux-pro-max"], {"status": "dir", "dir": str(self.synced.resolve())})
        self.assertEqual(plugins["ghost"], {"status": "missing"})

    def test_enabled_plugin_is_known_by_its_manifest_name_too(self):
        home = Path(os.environ["CLAUDE_CONFIG_DIR"])
        (home / "settings.json").write_text(json.dumps({"enabledPlugins": {"dart-and-flutter@market": True}}))
        plugin(home / "plugins" / "cache" / "market" / "dart-and-flutter" / "1.0.7", "dart-flutter")
        self.assertEqual(plugins.resolve(["dart-flutter", "dart-and-flutter"]),
                         {"dart-flutter": {"status": "enabled"}, "dart-and-flutter": {"status": "enabled"}})

    def test_explicit_directory_wins(self):
        own = plugin(tempfile.mkdtemp(), "ui-ux-pro-max")
        plugins = self.load(plugin_dirs={"ui-ux-pro-max": str(own)})["runtime"]["plugins"]
        self.assertEqual(plugins["ui-ux-pro-max"]["dir"], str(own.resolve()))

    def test_only_the_requiring_team_loads_the_directory(self):
        launcher = ClaudeLauncher(Path(tempfile.mkdtemp()), self.load())
        design = launcher.command({"team_id": "team_a"}, "sid", False, "go", Path("s.md"))
        other = launcher.command({"team_id": "team_b"}, "sid", False, "go", Path("s.md"))
        self.assertEqual(design[design.index("--plugin-dir") + 1], str(self.synced.resolve()))
        self.assertEqual(design.count("--plugin-dir"), 1)
        self.assertNotIn("--plugin-dir", other)
        self.assertIn("Skill", design[design.index("--allowedTools") + 1].split(","))

    def test_prompt_states_what_is_available(self):
        h = Harness(self.load())
        agent = h.store.one("SELECT * FROM agents WHERE workflow_id=? AND agent_id='team_a_dev'", (h.wf,))
        prompt = render_system_prompt(h.e, h.wf, agent)
        self.assertIn("- ui-ux-pro-max: available", prompt)
        self.assertIn("- antislop: available", prompt)
        self.assertIn("- ghost: not installed", prompt)
        other = h.store.one("SELECT * FROM agents WHERE workflow_id=? AND agent_id='team_b_dev'", (h.wf,))
        self.assertNotIn("Skill plugins", render_system_prompt(h.e, h.wf, other))


if __name__ == "__main__":
    unittest.main()
