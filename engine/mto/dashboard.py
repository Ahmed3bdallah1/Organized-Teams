"""A read-only local picture of a running workflow: teams, tasks, deliverables, messages, plans and file changes.

It opens the workflow database read-only, so it can never disturb the agents, and serves one page that polls
/api/state. It binds to 127.0.0.1 and answers only GET requests for its own page and data.
"""
import http.server
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from .graph_core import graph_name, read_json
from .store import Store
from .workflow import Engine

PAGE = Path(__file__).with_name("dashboard.html")
DONE_ISSUES = ("resolved", "rejected", "dismissed")


class ReadOnlyStore(Store):
    """The workflow database opened read-only; any write raises."""

    def __init__(self, path):
        self.path = str(path)
        self.db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        self.db.row_factory = sqlite3.Row
        self._depth = 0


def latest_workflow(store):
    try:
        row = store.one("SELECT id FROM workflows ORDER BY created_at DESC, rowid DESC LIMIT 1")
    except sqlite3.OperationalError:
        return None
    return row["id"] if row else None


def describe(kind, actor, d, titles):
    team, version = d.get("team"), d.get("version")
    said = {
        "plan_accepted": f"{actor} set the plan for {len(d.get('teams') or [])} team(s)",
        "deliverable_submitted": f"{actor} submitted {team} v{version}",
        "deliverable_approved": f"{actor} approved {team} v{version}",
        "deliverable_rejected": f"{actor} rejected {team} v{version}",
        "deliverable_stale": f"{team} v{version} went stale because {d.get('cause')} changed",
        "approval_invalidated": f"{team}'s approval was withdrawn because {d.get('cause')} changed",
        "team_work_completed": f"{actor} finished the team's work and started the internal review",
        "task_added": f"{actor} gave {d.get('owner')} {d.get('task')}: {titles.get(d.get('task'), '')}".rstrip(": "),
        "task_updated": f"{actor} moved {d.get('task')} to {d.get('status')}",
        "task_reassigned": f"{actor} gave {d.get('task')} to {d.get('owner')}",
        "issue_reported": f"{actor} reported {d.get('issue')} against {', '.join(d.get('targets') or [])}",
        "issue_decided": f"{actor} {d.get('decision')}ed {d.get('issue')}",
        "issue_resolved": f"{d.get('issue')} was verified as fixed",
        "revision_requested": f"{team} must revise because of {d.get('issue')}",
        "technical_review": f"{actor} reviewed {team} v{version}: {d.get('decision')}",
        "agents_allocated": f"{actor} allocated {', '.join(d.get('agents') or []) or 'the leader alone'} to {team}",
        "graph_updated": f"{actor} updated the graph: {str(d.get('status', '')).replace('_', ' ').lower()}",
        "agent_activated": f"{d.get('agent')} started working (run {d.get('activation')})",
        "workflow_completed": "the workflow completed",
        "workflow_state": f"the workflow is now {str(d.get('state', '')).replace('_', ' ').lower()}",
    }
    if kind in said:
        return said[kind]
    extras = ", ".join(f"{k} {v}" for k, v in d.items() if isinstance(v, (str, int, float)))[:100]
    return f"{actor}: {kind.replace('_', ' ')}" + (f" ({extras})" if extras else "")


def _feed(store, wf, titles, limit=120):
    items = []
    for e in store.all("SELECT seq, actor, kind, data, at FROM events WHERE workflow_id=? AND kind != 'message' "
                       "ORDER BY seq DESC LIMIT ?", (wf, limit)):  # messages get their own, cleaner lines below
        items.append((e["at"] or "", 0, e["seq"], {"at": e["at"], "kind": e["kind"], "actor": e["actor"],
                                                   "text": describe(e["kind"], e["actor"], e["data"] or {}, titles)}))
    for m in store.all("SELECT seq, sender_agent, recipient_agent, message_type, timestamp FROM messages WHERE workflow_id=? "
                       "AND sender_team != recipient_team ORDER BY seq DESC LIMIT 40", (wf,)):
        items.append((m["timestamp"] or "", 1, m["seq"], {"at": m["timestamp"], "kind": "message", "actor": m["sender_agent"],
                                                          "text": f"{m['message_type']}: {m['sender_agent']} to {m['recipient_agent']}"}))
    items.sort(key=lambda i: i[:3], reverse=True)
    items = items[:limit]
    return [{**item, "seq": len(items) - n} for n, (_, _, _, item) in enumerate(items)]


def _graph_sections(engine, wf, teams):
    svc = engine.graph_service(wf)
    if svc is None or not svc.exists():
        return {"enabled": False}, [], {"updates": [], "pending": {}}, {}
    plans = []
    for meta_file in sorted((svc.out / "plans").glob("*/plan_metadata.json")):
        meta = read_json(meta_file) or {}
        reqs = (read_json(meta_file.with_name("requirements.json")) or {}).get("requirements", [])
        plans.append({"name": meta_file.parent.name, "version": meta.get("version"), "approved_at": meta.get("approved_at"),
                      "changed": meta.get("changed") or {}, "affected_teams": meta.get("affected_teams") or [],
                      "versions": len(list((meta_file.parent / "versions").glob("v*"))) + 1,
                      "requirements": [{"id": r["id"], "title": r.get("title", "")} for r in reqs]})
    history = read_json(svc.graph_dir("project") / "update_history.json") or []
    updates = [{"at": u.get("at"), "team": u.get("team"), "task_id": u.get("task_id"), "status": u.get("status"),
                **{k: (u.get(k) or [])[:12] for k in ("modified", "added", "deleted", "renamed")},
                "counts": {k: len(u.get(k) or []) for k in ("modified", "added", "deleted")},
                "impacted_teams": sorted((u.get("impacted_teams") or {}))} for u in reversed(history[-15:])]
    changes = svc.scan()
    pending = {}
    for rel in changes["added"] + changes["modified"] + changes["deleted"]:
        bucket = pending.setdefault(svc.owner_of(rel) or "(no team)", [])
        if len(bucket) < 30:
            bucket.append(rel)
    per_team = {}
    for team in teams:
        meta = read_json(svc.graph_dir(team) / "graph_metadata.json") or {}
        per_team[team] = {"name": graph_name(team), "version": meta.get("graph_version"), "nodes": meta.get("node_count"),
                          "updated": meta.get("last_updated_at")}
    return {"enabled": True}, plans, {"updates": updates, "pending": pending}, per_team


def snapshot(engine, wf):
    """Everything the page shows, as plain data."""
    s, st, graph = engine.s, engine.status(wf), engine.graph(wf)
    wfrow = engine.workflow(wf)
    tasks = sorted(s.all("SELECT task_id, team_id, title, owner, reviewer, status, paths FROM tasks WHERE workflow_id=?", (wf,)),
                   key=lambda t: int("".join(c for c in t["task_id"] if c.isdigit()) or 0))
    titles = {t["task_id"]: t["title"] for t in tasks}
    delivered = {}
    for d in s.all("SELECT team_id, version, status, decided_at, created_at, content FROM deliverables WHERE workflow_id=? "
                   "ORDER BY team_id, version", (wf,)):
        content = d["content"] or {}
        delivered.setdefault(d["team_id"], []).append({
            "version": d["version"], "status": d["status"], "submitted_at": d["created_at"], "decided_at": d["decided_at"],
            "summary": str(content.get("summary") or content.get("objective") or "")[:240], "outcome": content.get("outcome")})
    agents = st["agents"]
    graph_info, plans, changes, per_team = _graph_sections(engine, wf, graph.order)
    teams = []
    for t in st["teams"]:
        mine = [a for a in tasks if a["team_id"] == t["team"]]
        teams.append({**{k: t[k] for k in ("team", "state", "stage", "approved_version", "tasks_done", "held_by",
                                           "review_rounds", "revision_cycles", "blocked_reason")},
                      "name": graph.teams[t["team"]].get("name", t["team"]), "depends_on": graph.deps[t["team"]],
                      "oversight": t["team"] == graph.oversight,
                      "tasks": [{"id": a["task_id"], "title": a["title"], "owner": a["owner"], "reviewer": a["reviewer"],
                                 "status": a["status"], "paths": a["paths"] or []} for a in mine],
                      "deliverables": delivered.get(t["team"], []),
                      "agents": [{"id": a["agent_id"], "role": a["role"], "run_state": a["run_state"],
                                  "activations": a["activations"], "cost": round(a["cost_usd"] or 0, 4)}
                                 for a in agents if a["team_id"] == t["team"]],
                      "graph": per_team.get(t["team"])})
    open_issues = [i for i in st["issues"] if i["status"] not in DONE_ISSUES]
    escalations = [{**e, "resolve": f"mto resolve {e['escalation_id']} --action "
                    + ("acknowledge|abort" if e["reason"] == "critical_finding" else "retry|dismiss|abort")}
                   for e in st["escalations"] if e["status"] == "open"]
    return {
        "workflow": {"id": wf, "objective": wfrow["objective"], "state": wfrow["state"], "created_at": wfrow["created_at"],
                     "updated_at": wfrow["updated_at"]},
        "teams": teams,
        "orchestrator": next(({"run_state": a["run_state"], "activations": a["activations"], "cost": round(a["cost_usd"] or 0, 4)}
                              for a in agents if a["role"] == "orchestrator"), None),
        "issues": [{k: i[k] for k in ("issue_id", "reporter_team", "status", "severity", "summary")} for i in open_issues],
        "escalations": escalations, "feed": _feed(s, wf, titles), "plans": plans, "changes": changes, "graph": graph_info,
        "totals": {"teams": len(teams), "approved": sum(1 for t in teams if t["approved_version"]),
                   "tasks": len(tasks), "tasks_done": sum(1 for a in tasks if a["status"] == "done"),
                   "agents_running": sum(1 for a in agents if a["run_state"] == "running"),
                   "cost": round(sum(a["cost_usd"] or 0 for a in agents), 4), "activations": sum(a["activations"] for a in agents),
                   "open_issues": len(open_issues), "open_escalations": len(escalations)},
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def state_for(home):
    """The snapshot of the newest workflow in this state folder, or an explanation when there is none."""
    db = Path(home) / "state.db"
    try:
        store = ReadOnlyStore(db)
    except sqlite3.OperationalError:
        return {"workflow": None, "message": f"no workflow database in {home}; run `mto init` first"}
    try:
        wf = latest_workflow(store)
        if wf is None:
            return {"workflow": None, "message": "no workflow yet: run `mto init --request \"...\"`"}
        return snapshot(Engine(store), wf)
    finally:
        store.db.close()


def serve(home, host="127.0.0.1", port=8787):
    """An HTTP server for the dashboard, not yet running; the caller decides when to serve_forever."""
    cache = {"at": 0.0, "body": b""}
    lock = threading.Lock()

    def body():
        with lock:  # many open tabs share one read per second and a half
            if time.monotonic() - cache["at"] > 1.5:
                cache["body"] = json.dumps(state_for(home), default=str).encode("utf-8")
                cache["at"] = time.monotonic()
            return cache["body"]

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, code, data, kind):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            allowed = {f"127.0.0.1:{self.server.server_address[1]}", f"localhost:{self.server.server_address[1]}"}
            if self.headers.get("Host", "") not in allowed:  # blocks DNS-rebinding reads from other sites
                return self._send(403, b"forbidden host", "text/plain")
            path = urlsplit(self.path).path
            if path in ("/", "/index.html"):
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if path == "/api/state":
                return self._send(200, body(), "application/json")
            self._send(404, b"not found", "text/plain")

        def _refuse(self):
            self.send_error(405, "read-only dashboard")

        do_POST = do_PUT = do_DELETE = do_PATCH = _refuse

        def log_message(self, *args):
            pass

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = os.name != "nt"  # on Windows reuse lets a second server share a busy port

    return Server((host, port), Handler)
