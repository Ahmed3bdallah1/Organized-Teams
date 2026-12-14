"""Copy the plugin's skills into the skill folders of Claude Code, Cursor or Antigravity.

The Claude plugin system gives skills a namespace and a plugin-root variable. Other tools do not, so a copy
gets standalone names (organized-teams-mobile) and the absolute path of this checkout in place of the variable.
"""
import re
import shutil
from pathlib import Path

from .model import PLUGIN_ROOT, MtoError

FOLDERS = {"claude": ".claude/skills", "cursor": ".cursor/skills", "antigravity": ".agents/skills"}
MAIN = "organized-teams"


def install_skills(platform, scope="project", project=None, home=None, target=None, dry_run=False, plugin_root=PLUGIN_ROOT):
    """Write every skill under the tool's skill folder; only folders named organized-teams* are touched."""
    if platform not in FOLDERS:
        raise MtoError(f"platform must be one of {sorted(FOLDERS)}")
    if scope not in ("project", "user"):
        raise MtoError("scope must be project or user")
    base = Path(target) if target else (Path(project or ".") if scope == "project" else Path(home or Path.home())) / FOLDERS[platform]
    root = Path(plugin_root).resolve()
    names, written = [], []
    for source in sorted((root / "skills").glob("*/SKILL.md")):
        name = MAIN if source.parent.name == MAIN else f"{MAIN}-{source.parent.name}"
        text = source.read_text(encoding="utf-8")
        text = re.sub(r"(?m)^name: .+$", f"name: {name}", text, count=1)
        text = text.replace("${CLAUDE_PLUGIN_ROOT}", root.as_posix()).replace(f"/{MAIN}:", f"/{MAIN}-")
        names.append(name)
        if not dry_run:
            (base / name).mkdir(parents=True, exist_ok=True)
            (base / name / "SKILL.md").write_text(text, encoding="utf-8", newline="\n")
            written.append(str(base / name / "SKILL.md"))
    return {"platform": platform, "scope": scope, "target": str(base), "skills": names, "written": written,
            "dry_run": dry_run, "engine": str(root / "engine" / "mto_main.py")}
