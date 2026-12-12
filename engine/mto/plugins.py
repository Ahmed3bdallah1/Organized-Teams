"""Find the Claude Code plugins a team needs, so its headless agents can load them."""
import json
import os
from pathlib import Path


def _claude_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def enabled_names():
    """Plugins every `claude -p` run already loads, by settings key and by the name in their manifest."""
    try:
        settings = json.loads((_claude_home() / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    names = set()
    for key, on in (settings.get("enabledPlugins") or {}).items():
        if not on:
            continue
        name, _, market = key.partition("@")
        names.add(name)
        # The key and the manifest may disagree, e.g. dart-and-flutter@... ships as "dart-flutter".
        for manifest in (_claude_home() / "plugins" / "cache" / market / name).glob("*/.claude-plugin/plugin.json"):
            try:
                names.add(json.loads(manifest.read_text(encoding="utf-8")).get("name"))
            except (OSError, ValueError):
                continue
    names.discard(None)
    return names


def _manifests():
    yield from (_claude_home() / "plugins" / "cache").glob("*/*/*/.claude-plugin/plugin.json")
    local = os.environ.get("LOCALAPPDATA")
    if local:  # plugins the desktop app syncs from claude.ai; headless runs skip them unless given a dir
        yield from Path(local, "Claude-Data").glob("*/rpm/*/*/*/.claude-plugin/plugin.json")


def _find(name):
    matches = []
    for manifest in _manifests():
        try:
            if json.loads(manifest.read_text(encoding="utf-8")).get("name") == name:
                matches.append(manifest)
        except (OSError, ValueError):
            continue
    return max(matches, key=lambda m: m.stat().st_mtime).parent.parent if matches else None


def resolve(names, explicit=None):
    """How agents get each plugin: already enabled, loaded from a directory, or missing."""
    explicit = explicit or {}
    enabled = enabled_names()
    result = {}
    for name in names:
        found = Path(explicit[name]) if name in explicit else None if name in enabled else _find(name)
        if found:
            result[name] = {"status": "dir", "dir": str(found.resolve())}
        else:
            result[name] = {"status": "enabled"} if name in enabled else {"status": "missing"}
    return result
