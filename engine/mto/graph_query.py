"""Focused questions over a stored graph. Every answer is capped, so an agent never loads a whole graph."""
import re
from collections import deque

from .graph_core import DEPENDENCY_RELATIONS

AFFECTS_FORWARD = {"exposes", "tested_by", "defines"}
_cache = {}


class View:
    def __init__(self, data):
        self.by_id = {n["id"]: n for n in data["nodes"]}
        self.out, self.inc = {}, {}
        for e in data["links"]:
            self.out.setdefault(e["source"], []).append(e)
            self.inc.setdefault(e["target"], []).append(e)

    def degree(self, nid):
        return len(self.out.get(nid, ())) + len(self.inc.get(nid, ()))


def view_of(svc, team=None, graph=None):
    name = graph or team or "project"
    path = svc.graph_dir(name) / "graph.json"
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _cache:
        _cache.clear()
        _cache[key] = (name, View(svc.load(name)))
    return _cache[key]


def brief(n):
    return {k: n[k] for k in ("id", "kind", "label", "owner_team") if n.get(k)} | ({"stub": True} if n.get("stub") else {})


def resolve(v, ref):
    """('ok', id), ('ambiguous', candidates) or ('none', [])."""
    ref = ref.strip()
    if ref in v.by_id:
        return "ok", ref
    low = ref.lower()
    exact = [i for i, n in v.by_id.items() if n["label"] == ref]
    ends = [i for i in v.by_id if i.endswith((":" + ref, "/" + ref, "::" + ref))]
    for group in (exact, ends):
        if len(group) == 1:
            return "ok", group[0]
    loose = sorted({*exact, *ends, *(i for i in v.by_id if low in i.lower() or low in v.by_id[i]["label"].lower())},
                   key=lambda i: (len(i), i))
    if len(loose) == 1:
        return "ok", loose[0]
    return ("ambiguous", loose[:8]) if loose else ("none", [])


def _tokens(text):
    return {t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) > 1}


def search(svc, text, team=None, graph=None, limit=8, budget=None):
    name, v = view_of(svc, team, graph)
    want = _tokens(text)
    scored = []
    for nid, n in v.by_id.items():
        label_tokens = _tokens(n["label"]) | _tokens(nid.split(":", 1)[-1])
        score = sum(3 if t in label_tokens else 2 if t in n["label"].lower() else 1 if t in nid.lower() else 0 for t in want)
        score += 1 if n["kind"] in want else 0
        if score:
            scored.append((-score, len(n["label"]), nid))
    scored.sort()
    while True:
        top = [i for _, _, i in scored[:limit]]
        chosen = set(top)
        related = []
        for nid in top:
            for e in v.out.get(nid, []) + v.inc.get(nid, []):
                other = e["target"] if e["source"] == nid else e["source"]
                if other not in chosen and e["relation"] != "contains" and len(related) < limit:
                    related.append({"id": other, "via": e["relation"], "of": nid})
                    chosen.add(other)
        result = {"graph": name, "query": text, "total_matches": len(scored), "nodes": [brief(v.by_id[i]) for i in top],
                  "edges": [[e["source"], e["relation"], e["target"], e["confidence"]] for i in top for e in v.out.get(i, [])
                            if e["target"] in top],
                  "related": related}
        if not budget or len(str(result)) / 4 <= budget or limit <= 1:
            return result
        limit -= 1


def explain(svc, ref, team=None, graph=None, limit=25):
    name, v = view_of(svc, team, graph)
    status, found = resolve(v, ref)
    if status != "ok":
        return {"status": status.upper(), "candidates": found}
    rows = [{"relation": e["relation"], "direction": "out", "node": e["target"], "confidence": e["confidence"]}
            for e in v.out.get(found, [])]
    rows += [{"relation": e["relation"], "direction": "in", "node": e["source"], "confidence": e["confidence"]}
             for e in v.inc.get(found, [])]
    rows.sort(key=lambda r: (r["relation"] == "contains", r["relation"], r["node"]))
    return {"status": "OK", "graph": name, "node": {k: val for k, val in v.by_id[found].items() if val is not None},
            "relationships": rows[:limit], "more": max(0, len(rows) - limit)}


def path(svc, a, b, team=None, graph=None):
    name, v = view_of(svc, team, graph)
    ends = []
    for ref in (a, b):
        status, found = resolve(v, ref)
        if status != "ok":
            return {"status": status.upper(), "reference": ref, "candidates": found}
        ends.append(found)
    start, goal = ends
    prev, queue = {start: None}, deque([start])
    while queue and goal not in prev:
        cur = queue.popleft()
        for e in v.out.get(cur, []) + v.inc.get(cur, []):
            other = e["target"] if e["source"] == cur else e["source"]
            if other not in prev:
                prev[other] = (cur, e)
                queue.append(other)
    if goal not in prev:
        return {"status": "NO_PATH", "from": start, "to": goal}
    ids, hops, cur = [], [], goal
    while cur:
        ids.append(cur)
        step = prev[cur]
        if step:
            hops.append({"from": step[1]["source"], "relation": step[1]["relation"], "to": step[1]["target"],
                         "confidence": step[1]["confidence"]})
        cur = step[0] if step else None
    return {"status": "OK", "graph": name, "nodes": [brief(v.by_id[i]) for i in reversed(ids)], "hops": hops[::-1]}


def callers(svc, ref, team=None, graph=None, limit=30):
    """The nodes that depend on this one: callers, importers, consumers, readers."""
    name, v = view_of(svc, team, graph)
    status, found = resolve(v, ref)
    if status != "ok":
        return {"status": status.upper(), "candidates": found}
    rows = [{**brief(v.by_id[e["source"]]), "relation": e["relation"], "confidence": e["confidence"]}
            for e in v.inc.get(found, []) if e["relation"] in DEPENDENCY_RELATIONS]
    return {"status": "OK", "graph": name, "target": found, "nodes": rows[:limit], "more": max(0, len(rows) - limit)}


def impact(svc, ref, depth=3, team=None, graph=None):
    """What a change to this file, symbol or endpoint can reach, by distance, with tests, requirements and teams."""
    name, v = view_of(svc, team, graph)
    status, found = resolve(v, ref)
    if status != "ok":
        return {"status": status.upper(), "candidates": found}
    start = {found}
    start |= {e["target"] for e in v.out.get(found, []) if e["relation"] == "contains"}
    start |= {e["source"] for e in v.inc.get(found, []) if e["relation"] == "contains"}
    seen, frontier, level = set(start), list(start), 0
    distance = {}
    while frontier and level < depth:
        level += 1
        nxt = []
        for nid in frontier:
            reach = [e["source"] for e in v.inc.get(nid, []) if e["relation"] in DEPENDENCY_RELATIONS | {"contains"}]
            reach += [e["target"] for e in v.out.get(nid, []) if e["relation"] in AFFECTS_FORWARD]
            for other in reach:
                if other not in seen:
                    seen.add(other)
                    distance[other] = level
                    nxt.append(other)
        frontier = nxt
    affected = set(distance)
    around = {e["target"] if e["source"] in start | affected else e["source"]
              for nid in start | affected for e in v.out.get(nid, []) + v.inc.get(nid, [])}
    kinds = lambda *ks: sorted(i for i in affected | around if v.by_id[i]["kind"] in ks)  # noqa: E731
    teams = {}
    for nid in affected:
        owner = v.by_id[nid].get("owner_team")
        if owner:
            teams.setdefault(owner, []).append(nid)
    return {"status": "OK", "graph": name, "target": found,
            "by_distance": {"direct": sorted(i for i, d in distance.items() if d == 1),
                            "indirect": sorted(i for i, d in distance.items() if d > 1)},
            "teams": {t: sorted(ids)[:10] for t, ids in sorted(teams.items())},
            "tests": sorted(i for i in affected if v.by_id[i]["kind"] in ("test_suite", "test_case")),
            "requirements": kinds("requirement"), "endpoints": kinds("api_endpoint"), "tables": kinds("db_table"),
            "findings": kinds("security_finding", "defect"), "pipelines": kinds("pipeline"),
            "affected_count": len(affected)}


def communities_of(graph):
    """Groups of closely connected nodes by label propagation; deterministic for a given graph."""
    adjacency = {n["id"]: [] for n in graph["nodes"]}
    for e in graph["links"]:
        adjacency[e["source"]].append(e["target"])
        adjacency[e["target"]].append(e["source"])
    label = {i: i for i in adjacency}
    for _ in range(10):
        moved = False
        for nid in sorted(adjacency):
            counts = {}
            for other in adjacency[nid]:
                counts[label[other]] = counts.get(label[other], 0) + 1
            if counts:
                best = min(counts, key=lambda c: (-counts[c], c))
                if best != label[nid]:
                    label[nid], moved = best, True
        if not moved:
            break
    groups = {}
    for nid, lab in label.items():
        groups.setdefault(lab, []).append(nid)
    ranked = []
    for members in groups.values():
        members.sort(key=lambda i: (not i.startswith("file:"), -len(adjacency[i]), i))
        ranked.append({"label": members[0], "members": members})
    return sorted(ranked, key=lambda g: (-len(g["members"]), g["label"]))


def communities(svc, team=None, graph=None, limit=8, members=30):
    name, v = view_of(svc, team, graph)
    data = {"nodes": list(v.by_id.values()), "links": [e for es in v.out.values() for e in es]}
    return {"graph": name, "communities": [{"label": g["label"], "size": len(g["members"]), "members": g["members"][:members]}
                                            for g in communities_of(data)[:limit]]}


def stale(svc):
    changes = svc.scan()
    return {k: changes[k] for k in ("added", "modified", "deleted")}
