"""Scripted stand-in for `claude -p`. It acts only through the mto CLI, using the token the runner
put in its environment, so runner tests exercise the real process, identity and routing path."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAIN = Path(__file__).resolve().parent.parent / "engine" / "mto_main.py"


def mto(*args):
    proc = subprocess.run([sys.executable, str(MAIN), *args], capture_output=True, text=True)
    if proc.returncode:
        sys.stderr.write(f"mto {' '.join(args)} failed: {proc.stderr}")
        sys.exit(3)
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def write_json(value):
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(value, f)
    return path


def orchestrator(messages):
    for m in messages:
        kind = m["context"].get("kind")
        if kind == "workflow_started":
            plan = {t["team"]: f"Deliver: {t['responsibilities']}" for t in m["context"]["teams"]}
            mto("plan", "--file", write_json(plan))
        elif m["message_type"] in ("HANDOFF", "REVISION_SUBMITTED") and m["sender_role"] == "leader":
            check = mto("validate", "--team", m["sender_team"])
            if check["engine_problems"]:
                mto("reject", "--team", m["sender_team"], "--reason", "; ".join(check["engine_problems"]))
            else:
                mto("approve", "--team", m["sender_team"], "--notes", "criteria evidence checked")
        elif kind == "ready_to_finalize":
            mto("finalize", "--summary", "All teams delivered.")


def leader(me, messages, recovering):
    if recovering and not mto("task", "list"):
        messages = [m for m in mto("inbox", "--recent", "20") if m["message_type"] == "TEAM_ASSIGNMENT"] + messages
    for m in messages:
        if m["message_type"] == "TEAM_ASSIGNMENT":
            team = m["context"]["team"]
            for up in m["context"]["upstream_deliverables"]:
                mto("review-upstream", "--team", up["team"], "--version", str(up["version"]), "--accept",
                    "--notes", "interfaces fit our needs")
            mto("context", "add", "--key", "criteria",
                "--value", json.dumps([c["id"] for c in team["acceptance_criteria"]]))
            mto("context", "add", "--key", "members", "--value", json.dumps([x["id"] for x in team["members"]]))
            mto("task", "add", "--title", "build", "--owner", team["members"][0]["id"])
        elif m["message_type"] == "TASK_UPDATE" and m["context"].get("status") == "done":
            ctx = mto("context", "show")
            criteria = json.loads(ctx["criteria"]["value"])
            members = json.loads(ctx["members"]["value"])
            mto("task", "update", m["task_id"], "--status", "done", "--note", "read the change and ran its tests")
            mto("complete-work")
            mto("submit", "--file", write_json({
                "objective": f"{me['team']} objective", "summary": f"{me['team']} built and verified",
                "requirement_ids": ["REQ-1"], "completed_work": ["built"],
                "decisions": [], "assumptions": [], "dependencies": [], "known_limitations": [], "risks": [],
                "verification_results": [{"check": "tests", "command": "pytest -q", "result": "pass"}],
                "outstanding_issues": [],
                "next_team_instructions": "use it",
                "acceptance_criteria_results": {c: {"met": True, "evidence": "tests pass"} for c in criteria},
                "internal_review": {"reviewers": members[:1], "passed": True, "summary": "reviewed"},
            }))


def member(me, messages, recovering):
    todo = [m["task_id"] for m in messages
            if m["message_type"] == "TASK_UPDATE" and m["requested_action"] == "START_TASK"]
    if recovering:
        todo += [t["task_id"] for t in mto("task", "list") if t["owner"] == me["agent"] and t["status"] != "done"]
    for task_id in dict.fromkeys(todo):
        if os.environ.get("FAKE_FAIL") == me["agent"]:
            sys.exit(1)
        mto("task", "update", task_id, "--status", "done", "--note", "built and tested")


def main():
    session_id, prompt = sys.argv[2], sys.argv[3]
    me = mto("whoami")
    messages = mto("inbox")
    marker = Path(os.environ.get("FAKE_MARKER", "")) if os.environ.get("FAKE_MARKER") else None
    if os.environ.get("FAKE_HANG") == me["agent"] and marker and not marker.exists():
        marker.write_text("hung once")
        time.sleep(120)
    recovering = "interrupted" in prompt
    {"orchestrator": lambda: orchestrator(messages),
     "leader": lambda: leader(me, messages, recovering),
     "member": lambda: member(me, messages, recovering)}[me["role"]]()
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": session_id,
                      "total_cost_usd": 0.001, "result": "ok"}))


if __name__ == "__main__":
    main()
