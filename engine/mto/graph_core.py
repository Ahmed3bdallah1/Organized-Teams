"""Persistent project graph: one writable graph, team graphs as views of it, all under <project>/outputs.

The graph is a pure function of two stored inputs: the per-file extraction cache (file_registry.json) and the plan,
defect and finding records (records.json). An update re-parses only the files that changed, then re-assembles
the graph from the cache, so deletes, renames and stale edges cannot leave anything behind. Every write is atomic
and serialised by one lock, so concurrent agents never overwrite each other.
"""
import fnmatch
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import graph_extract as gx

SCHEMA_VERSION = 1
ENGINE, ENGINE_VERSION = "mto-local", "1"
STATUSES = ("UP_TO_DATE", "INCREMENTAL_UPDATE_COMPLETED", "PARTIALLY_UPDATED", "UPDATE_PENDING", "UPDATE_FAILED",
            "FULL_REBUILD_REQUIRED")
GRAPH_NAMES = {"qa": "testing"}
VIEW_KINDS = {
    "planning": {"requirement", "acceptance_criterion", "business_rule", "workflow", "decision", "assumption", "question"},
    "design": {"requirement"},
    "testing": {"requirement", "acceptance_criterion", "test_case", "test_suite", "test_run", "defect"},
    "devops": {"pipeline", "environment", "release"},
    "security": {"security_finding", "api_endpoint", "external_dependency"},
    "technical_lead": {"requirement", "decision"},
}
DEPENDENCY_RELATIONS = {"imports", "calls", "consumes", "reads_from", "writes_to", "inherits", "implements", "uses",
                        "depends_on"}
LANG = {".py": "py", ".dart": "dart", ".php": "php", ".java": "jvm", ".kt": "jvm", ".kts": "jvm", ".go": "go",
        **{e: "js" for e in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")}}
COMMON_NAMES = {"get", "set", "add", "append", "extend", "items", "keys", "values", "join", "split", "strip", "format",
                "update", "pop", "remove", "read", "write", "close", "open", "copy", "count", "index", "sort", "lower",
                "upper", "print", "main", "init", "build", "run", "test", "call"}
RECORD_DIRS = ("reports/architecture", "reports/implementation", "reports/testing", "reports/security",
               "reports/releases", "plans")


class GraphBusy(Exception):
    """The update lock stayed taken for longer than the wait limit."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha_of(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def dumps(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def graph_name(team):
    return GRAPH_NAMES.get(team, team)


def atomic_write(path, text, durable=False):
    """Write through a temp file and rename, so readers never see half a file; durable also flushes it to disk."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}-{time.monotonic_ns()}")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        if durable:
            handle.flush()
            os.fsync(handle.fileno())
    os.replace(tmp, path)


def read_json(path):
    """The parsed file, or None when it is missing or not valid JSON."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class GraphService:
    def __init__(self, root, teams, plan_team="planning", lock_timeout=30.0, stale_lock=120.0, graph_view="off"):
        self.graph_view_mode = graph_view
        self.root = Path(root).resolve()
        self.teams = teams
        self.plan_team = plan_team
        self.lock_timeout, self.stale_lock = lock_timeout, stale_lock
        self.out = self.root / "outputs"
        self.manifest = self.out / "manifest"
        self.project_id = sha_of(str(self.root).lower())[:12]

    # ---- layout and persistence

    def graph_dir(self, name):
        return self.out / ("project_graph" if name == "project" else f"{graph_name(name)}_graph")

    def names(self):
        return ["project", *dict.fromkeys(graph_name(t) for t in self.teams)]

    def _path(self, *parts):
        return self.manifest.joinpath(*parts)

    def _team_of(self, name):
        return next((t for t in self.teams if graph_name(t) == graph_name(name)), None)

    @contextmanager
    def lock(self):
        lock = self._path("update.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.lock_timeout
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"pid={os.getpid()}".encode())
                os.close(fd)
                break
            except FileExistsError:
                try:
                    if time.time() - lock.stat().st_mtime > self.stale_lock:
                        lock.unlink()
                        continue
                except OSError:
                    continue
                if time.monotonic() > deadline:
                    raise GraphBusy("another graph update holds the lock")
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                lock.unlink()
            except OSError:
                pass

    def _registry(self):
        return read_json(self._path("file_registry.json"))

    def _records(self):
        return (read_json(self._path("records.json")) or {"records": {}})["records"]

    def _extra_edges(self):
        return (read_json(self._path("records.json")) or {}).get("edges", [])

    def _save_state(self, records, edges):
        atomic_write(self._path("records.json"),
                     json.dumps({"records": records, "edges": edges}, indent=1, sort_keys=True) + "\n", durable=True)

    def _assemble(self, registry):
        return self.assemble(registry["files"], self._records(), self._extra_edges())

    def load(self, name="project"):
        graph = read_json(self.graph_dir(name) / "graph.json")
        if graph is None:
            raise FileNotFoundError(f"no graph {name!r}; run `mto graph init`")
        return graph

    def exists(self):
        return self._path("project_manifest.json").is_file()

    # ---- git and file listing

    def _git(self, *args):
        try:
            done = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, timeout=30, check=False)
            return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    def git_state(self):
        if not any((p / ".git").exists() for p in (self.root, *self.root.parents)):
            return {"source_commit": None, "source_branch": None}
        return {"source_commit": (self._git("rev-parse", "HEAD") or "").strip() or None,
                "source_branch": (self._git("rev-parse", "--abbrev-ref", "HEAD") or "").strip() or None}

    def _list_files(self):
        """Indexable files as {relative path: (size, mtime_ns, class)}; git decides when the project is a repository."""
        listed = None
        if (self.root / ".git").exists():
            raw = self._git("ls-files", "-co", "--exclude-standard", "-z")
            listed = [p for p in (raw or "").split("\0") if p] if raw is not None else None
        if listed is None:
            listed = []
            for folder, dirs, names in os.walk(self.root):
                dirs[:] = [d for d in dirs if d not in gx.IGNORE_DIRS]
                listed += [Path(folder, n).relative_to(self.root).as_posix() for n in names]
        found = {}
        for rel in listed:
            try:
                st = (self.root / rel).stat()
            except OSError:
                continue
            kind = gx.classify(rel, st.st_size)
            if kind and (self.root / rel).is_file():
                found[rel] = (st.st_size, st.st_mtime_ns, kind)
        return found

    def owner_of(self, rel):
        """The team whose paths match most specifically; None when no team owns the file."""
        best, score = None, -1
        for team, spec in self.teams.items():
            for pattern in spec.get("paths") or []:
                if fnmatch.fnmatchcase(rel, pattern):
                    specific = len(re.split(r"[*?\[]", pattern)[0])
                    if specific > score:
                        best, score = team, specific
        return best

    def scan(self, registry=None):
        """What changed on disk since the registry was written: added, modified, deleted and renamed files."""
        files = (registry if registry is not None else (self._registry() or {})).get("files", {})
        current = self._list_files()
        added, modified = [], []
        for rel, (size, mtime, kind) in current.items():
            old = files.get(rel)
            if old is None:
                added.append(rel)
            elif (old["size"], old["mtime"], old["cls"]) != (size, mtime, kind):
                if kind == "source" and sha_of((self.root / rel).read_bytes()) == old.get("sha"):
                    continue
                modified.append(rel)
        deleted = sorted(set(files) - set(current))
        return {"added": sorted(added), "modified": sorted(modified), "deleted": deleted, "current": current}

    def extract_file(self, rel, text):
        return gx.extract(rel, text)

    # ---- assembly: registry + records -> graph

    def assemble(self, files, records, extra_edges=()):
        nodes, edges, unresolved = {}, {}, []
        external, internal = {}, {}

        def node(nid, kind, label, owner=None, **attrs):
            nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, "owner_team": owner, **attrs})

        def edge(src, rel, dst, confidence="EXTRACTED", score=1.0, source_file=None):
            old = edges.get((src, rel, dst))
            if old is None or score > old["confidence_score"]:
                edges[(src, rel, dst)] = {"source": src, "target": dst, "relation": rel, "confidence": confidence,
                                          "confidence_score": score, "source_file": source_file}

        paths = sorted(files)
        local = {seg for p in paths for seg in p.split("/")[:-1]} | {posixpath.splitext(p.rsplit("/", 1)[-1])[0] for p in paths}
        owners = {rel: self.owner_of(rel) for rel in paths}
        by_name = {}
        for rel in paths:
            lang = LANG.get(posixpath.splitext(rel)[1].lower())
            for sym in files[rel].get("symbols", []):
                by_name.setdefault((lang, sym["name"]), []).append((rel, sym))

        def sym_id(rel, sym):
            return f"{'test' if sym['kind'] == 'test_case' else 'sym'}:{rel}::{sym['qualname']}"

        def find_suffix(candidates, near):
            hits = [p for p in paths for c in candidates if p == c or p.endswith("/" + c)]
            return max(hits, key=lambda p: (len(posixpath.commonprefix([near, p])), -len(p))) if hits else None

        def resolve(rel, raw):
            lang = LANG.get(posixpath.splitext(rel)[1].lower())
            base = posixpath.dirname(rel)
            if lang == "py":
                relative = raw.startswith(".")
                parts = raw.lstrip(".").split(".") if raw.lstrip(".") else []
                folder = base
                for _ in range(len(raw) - len(raw.lstrip(".")) - 1):
                    folder = posixpath.dirname(folder)
                for n in range(len(parts), 0 if not relative else -1, -1):
                    stem = "/".join(parts[:n])
                    if relative:
                        joined = posixpath.join(folder, stem) if stem else folder
                        hit = next((c for c in ([joined + ".py"] if stem else []) + [joined + "/__init__.py"] if c in files), None)
                    else:
                        hit = find_suffix([stem + ".py", stem + "/__init__.py"], rel)
                    if hit:
                        rest = parts[n:]
                        if not rest or (len(rest) == 1 and (rest[0] in files[hit].get("names", [])
                                                            or any(s["name"] == rest[0] for s in files[hit]["symbols"]))):
                            return "file", hit
                        return "unresolved", raw
                if relative:
                    return "unresolved", raw
                if parts[0] in sys.stdlib_module_names:
                    return None
                return ("unresolved", raw) if parts[0] in local else ("external", parts[0])
            if lang == "js":
                if raw.startswith("."):
                    stem = posixpath.normpath(posixpath.join(base, raw))
                    hit = next((c for c in [stem, *(stem + e for e in (".ts", ".tsx", ".js", ".jsx", ".mjs")),
                                            *(f"{stem}/index{e}" for e in (".ts", ".js"))] if c in files), None)
                    return ("file", hit) if hit else ("unresolved", raw)
                return "external", "/".join(raw.split("/")[:2] if raw.startswith("@") else raw.split("/")[:1])
            if lang == "dart":
                if raw.startswith("dart:"):
                    return None
                if raw.startswith("package:"):
                    name, _, rest = raw[8:].partition("/")
                    hit = find_suffix([f"lib/{rest}", rest], rel)
                    return ("file", hit) if hit else (("unresolved", raw) if name in local else ("external", name))
                stem = posixpath.normpath(posixpath.join(base, raw))
                return ("file", stem) if stem in files else ("unresolved", raw)
            if lang in ("php", "jvm"):
                stem = raw.replace("\\", "/").replace(".", "/")
                exts = [".php"] if lang == "php" else [".java", ".kt"]
                hit = find_suffix([stem + e for e in exts], rel)
                return ("file", hit) if hit else ("external", re.split(r"[\\.]", raw)[0])
            return ("external", raw.split("/")[0]) if lang == "go" else None

        for rel in paths:
            entry, owner = files[rel], owners[rel]
            fid = f"file:{rel}"
            secret = entry["cls"] == "secret"
            node(fid, "secret_reference" if secret else entry["kind"], rel, owner, source_file=rel,
                 file_type="document" if entry["kind"] == "document" else "code",
                 **({"secret_reference": True} if secret else {}), **({"parse_error": entry["error"]} if entry.get("error") else {}))
            if secret:
                continue
            lang = LANG.get(posixpath.splitext(rel)[1].lower())
            for sym in entry["symbols"]:
                sid = sym_id(rel, sym)
                node(sid, sym["kind"], sym["qualname"], owner, source_file=rel, source_location=f"L{sym['line']}",
                     **({"signature": sym["sig"]} if sym.get("sig") is not None else {}))
                edge(fid, "contains", sid, source_file=rel)
            imported = set()
            for raw in entry["imports"]:
                found = resolve(rel, raw)
                if not found:
                    continue
                kind, target = found
                if kind == "file" and target != rel:
                    imported.add(target)
                    edge(fid, "imports", f"file:{target}", source_file=rel)
                    internal.setdefault(rel, set()).add(target)
                    if entry["kind"] == "test_suite" and files[target]["kind"] != "test_suite":
                        edge(f"file:{target}", "tested_by", fid, "INFERRED", 0.8, rel)
                elif kind == "external":
                    node(f"ext:{target}", "external_dependency", target)
                    edge(fid, "depends_on", f"ext:{target}", source_file=rel)
                    external.setdefault(target, set()).add(rel)
                elif kind == "unresolved" and [rel, raw] not in unresolved:
                    unresolved.append([rel, raw])
            same = {s["name"]: s for s in entry["symbols"]}
            for qual, base in entry["bases"]:
                if base in same:
                    edge(f"sym:{rel}::{qual}", "inherits", sym_id(rel, same[base]), source_file=rel)
                    continue
                guess = [sym_id(r, s) for r, s in by_name.get((lang, base.split(".")[-1]), []) if s["kind"] == "class"]
                if len(guess) == 1:
                    edge(f"sym:{rel}::{qual}", "inherits", guess[0], "INFERRED", 0.7, rel)
            for qual, callee, mode in entry["calls"]:
                caller = next((s for s in entry["symbols"] if s["qualname"] == qual), None)
                if not caller or len(callee) < 3 or callee in COMMON_NAMES:
                    continue
                src = sym_id(rel, caller)
                local_hit = [s for s in entry["symbols"] if s["name"] == callee and s["qualname"] != qual]
                via_import = [(r, s) for r, s in by_name.get((lang, callee), []) if r in imported]
                anywhere = by_name.get((lang, callee), [])
                if mode == "name" and len(local_hit) == 1:
                    edge(src, "calls", sym_id(rel, local_hit[0]), source_file=rel)
                elif len(via_import) == 1:
                    edge(src, "calls", sym_id(*via_import[0]), "EXTRACTED" if mode == "name" else "INFERRED",
                         1.0 if mode == "name" else 0.8, rel)
                elif len(anywhere) == 1 and anywhere[0][0] != rel:
                    edge(src, "calls", sym_id(*anywhere[0]), "INFERRED", 0.6, rel)
            for method, path, line in entry["endpoints"]:
                eid = f"endpoint:{method} {gx.normalize_path(path)}"
                node(eid, "api_endpoint", f"{method} {gx.normalize_path(path)}", owner, source_file=rel,
                     source_location=f"L{line}")
                edge(fid, "exposes", eid, source_file=rel)
            for name, line in entry["tables"]:
                node(f"table:{name}", "db_table", name, owner, source_file=rel, source_location=f"L{line}")
                edge(fid, "defines", f"table:{name}", source_file=rel)
            if entry["kind"] == "pipeline":
                node(f"pipeline:{rel}", "pipeline", rel, owner, source_file=rel)
                edge(fid, "defines", f"pipeline:{rel}", source_file=rel)
                for env in entry["environments"]:
                    node(f"env:{env}", "environment", env, owner)
                    edge(f"pipeline:{rel}", "deploys_to", f"env:{env}", source_file=rel)

        for rel in paths:  # relations that need every node to exist first
            entry, fid = files[rel], f"file:{rel}"
            if entry["cls"] == "secret":
                continue
            for method, path in entry["consumes"]:
                eid = f"endpoint:{method} {gx.normalize_path(path)}"
                if eid in nodes:
                    edge(fid, "consumes", eid, "INFERRED", 0.8, rel)
            own_tables = {t for t, _ in entry["tables"]}
            for relation, names in (("reads_from", entry["reads"]), ("writes_to", entry["writes"])):
                for name in names:
                    if f"table:{name}" in nodes and name not in own_tables:
                        edge(fid, relation, f"table:{name}", "INFERRED", 0.7, rel)
            for req in entry["mentions"]:
                if entry["kind"] == "test_suite":
                    edge(f"req:{req}", "tested_by", fid, source_file=rel)
                elif entry["kind"] == "document":
                    edge(fid, "mentions", f"req:{req}", source_file=rel)
                else:
                    edge(fid, "implements_requirement", f"req:{req}", source_file=rel)

        for rec in records.values():
            node(rec["id"], rec["kind"], rec["label"], rec.get("owner_team"), **rec.get("attrs", {}),
                 **({"status": rec["status"]} if rec.get("status") else {}))
        for rec in records.values():
            for link in rec.get("links", []):
                relation, target = link[0], link[1]
                if target in nodes:
                    edge(rec["id"], relation, target, link[2] if len(link) > 2 else "DECLARED", 1.0)
        for e in extra_edges:
            if e["source"] in nodes and e["target"] in nodes:
                edge(e["source"], e["relation"], e["target"], e["confidence"], e["confidence_score"])
        for (src, rel, dst) in list(edges):
            if src not in nodes or dst not in nodes:
                del edges[(src, rel, dst)]
        graph = {"directed": True, "multigraph": False,
                 "graph": {"name": "project", "schema_version": SCHEMA_VERSION, "engine": ENGINE},
                 "nodes": [nodes[k] for k in sorted(nodes)],
                 "links": [edges[k] for k in sorted(edges)]}
        deps = {"external": {k: sorted(v) for k, v in sorted(external.items())},
                "internal": {k: sorted(v) for k, v in sorted(internal.items())}}
        return graph, unresolved, deps

    def view(self, graph, team):
        """A team's graph: what it owns or is responsible for, plus stubs for the nodes across its boundaries."""
        name = graph_name(team)
        kinds = VIEW_KINDS.get(name, set())
        by_id = {n["id"]: n for n in graph["nodes"]}
        mine = {i for i, n in by_id.items() if n.get("owner_team") == team or n["kind"] in kinds}
        stubs = set()
        for e in graph["links"]:
            if (e["source"] in mine) != (e["target"] in mine):
                stubs.add(e["target"] if e["source"] in mine else e["source"])
        keep = mine | stubs
        nodes = [dict(by_id[i], **({"stub": True} if i in stubs else {})) for i in sorted(keep)]
        links = [e for e in graph["links"] if e["source"] in keep and e["target"] in keep
                 and (e["source"] in mine or e["target"] in mine)]
        return {**graph, "graph": {**graph["graph"], "name": name}, "nodes": nodes, "links": links}

    # ---- persistence of graphs and metadata

    def _persist(self, graph, files, unresolved, deps, registry_hash, status="UP_TO_DATE", failed=None):
        """Write the project graph and every team view; only graphs whose content changed get a new version."""
        versions = {}
        listing = {"project": graph, **{graph_name(t): self.view(graph, t) for t in self.teams}}
        registry_rows = []
        stamp, git = now(), self.git_state()
        for name, body in listing.items():
            folder = self.graph_dir(name)
            text = dumps(body)
            digest = sha_of(text)
            old = read_json(folder / "graph_metadata.json") or {}
            current = read_json(folder / "graph.json")
            intact = current is not None and sha_of(dumps(current)) == digest
            changed = old.get("content_hash") != digest
            version = old.get("graph_version", 0) + (1 if changed else 0)
            if changed:
                if current is not None:
                    (folder / "previous").mkdir(parents=True, exist_ok=True)
                    for fname in ("graph.json", "graph_metadata.json"):
                        if (folder / fname).is_file():
                            shutil.copy2(folder / fname, folder / "previous" / fname)
                versions[name] = [old.get("graph_version", 0), version]
            meta = {
                "graph_id": f"{self.project_id}:{name}", "graph_name": name,
                "graph_owner_team": None if name == "project" else self._team_of(name),
                "graph_schema_version": SCHEMA_VERSION, "graph_engine": ENGINE, "graph_engine_version": ENGINE_VERSION,
                "project_id": self.project_id, "project_root": str(self.root), **git,
                "last_updated_at": stamp if changed else old.get("last_updated_at", stamp), "last_validated_at": stamp,
                "source_file_count": len(files), "indexed_file_count": sum(1 for f in files.values() if f["cls"] == "source"),
                "node_count": len(body["nodes"]), "edge_count": len(body["links"]), "stale_status": "CURRENT",
                "update_status": status, "graph_version": version, "content_hash": digest, "registry_hash": registry_hash,
                "last_successful_build": old.get("last_successful_build") or stamp,
                "last_successful_incremental_update": stamp if changed and old else old.get("last_successful_incremental_update"),
                "failed_updates": old.get("failed_updates", []) + ([failed] if failed else []),
                "pending_updates": [], "schema_migrations": old.get("schema_migrations", []),
                "unparsed_files": sorted(r for r, f in files.items() if f.get("error")),
                "unresolved_references": unresolved[:50],
                "related_graph_versions": {},
            }
            if changed or not intact:
                atomic_write(folder / "graph.json", text + "\n")
                atomic_write(folder / "GRAPH_REPORT.md", self._report(name, body, files, unresolved))
                if name == "project":
                    atomic_write(folder / "graph.html", self._html(body))
            registry_rows.append(meta)
        project_version = registry_rows[0]["graph_version"]
        for meta in registry_rows:
            meta["related_graph_versions"] = {"project": project_version} if meta["graph_name"] != "project" else {
                m["graph_name"]: m["graph_version"] for m in registry_rows[1:]}
            atomic_write(self.graph_dir(meta["graph_name"]) / "graph_metadata.json", json.dumps(meta, indent=2) + "\n")
        atomic_write(self._path("graph_registry.json"), json.dumps({"graphs": [
            {"name": m["graph_name"], "owner_team": m["graph_owner_team"], "graph_version": m["graph_version"],
             "content_hash": m["content_hash"], "dir": self.graph_dir(m["graph_name"]).relative_to(self.out).as_posix()}
            for m in registry_rows]}, indent=2) + "\n")
        atomic_write(self._path("dependency_registry.json"), json.dumps(deps, indent=2) + "\n")
        return versions

    def _report(self, name, graph, files, unresolved):
        from . import graph_query
        kinds, degree = {}, {}
        for n in graph["nodes"]:
            kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
        for e in graph["links"]:
            for end in (e["source"], e["target"]):
                degree[end] = degree.get(end, 0) + 1
        hubs = sorted(degree.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
        groups = graph_query.communities_of(graph)[:5]
        lines = [f"# {name} graph", "",
                 f"{len(graph['nodes'])} nodes, {len(graph['links'])} relationships, {len(files)} files indexed.", "",
                 "Query it, do not read it whole: `mto graph query \"<question>\"`.", "", "## Node kinds", ""]
        lines += [f"- {k}: {v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])[:12]]
        lines += ["", "## Most connected", ""] + [f"- {i} ({d})" for i, d in hubs]
        lines += ["", "## Largest communities", ""] + [f"- {len(g['members'])}+ nodes around {g['label']}" for g in groups]
        bad = sorted(r for r, f in files.items() if f.get("error"))
        if bad or unresolved:
            lines += ["", "## Needs attention", ""]
            lines += [f"- could not parse {r}" for r in bad[:10]]
            lines += [f"- unresolved import {raw} in {rel}" for rel, raw in unresolved[:10]]
        return "\n".join(lines) + "\n"

    def _html(self, graph):
        rows = "".join(f"<tr><td>{n['kind']}</td><td>{n['id']}</td><td>{n.get('owner_team') or ''}</td></tr>"
                       for n in graph["nodes"][:300])
        return ("<!doctype html><meta charset=utf-8><title>project graph</title><h1>Project graph</h1>"
                f"<p>{len(graph['nodes'])} nodes, {len(graph['links'])} relationships. Static summary of the first 300 "
                "nodes; ingest a graph-view graph for the interactive view.</p>"
                f"<table><tr><th>kind</th><th>id</th><th>team</th></tr>{rows}</table>")

    # ---- lifecycle

    def _queue(self):
        return read_json(self._path("update_queue.json")) or []

    def _set_queue(self, entries):
        atomic_write(self._path("update_queue.json"), json.dumps(entries[-50:], indent=2) + "\n")

    def _write_manifest(self, extra=None):
        old = read_json(self._path("project_manifest.json")) or {}
        data = {**old, "project_id": self.project_id, "project_root": str(self.root), "schema_version": SCHEMA_VERSION,
                "created_at": old.get("created_at") or now(), "graph_engine": ENGINE, "graph_engine_version": ENGINE_VERSION,
                "teams": {t: graph_name(t) for t in self.teams},
                "graph_view": self._graph_view_block(), **(extra or {})}
        atomic_write(self._path("project_manifest.json"), json.dumps(data, indent=2) + "\n")

    def init(self):
        """Create the outputs structure and the first graphs, or reuse what a valid earlier session left."""
        for rel in RECORD_DIRS:
            (self.out / rel).mkdir(parents=True, exist_ok=True)
        if self.exists() and not self.validate():
            return {"action": "reused", "status": "UP_TO_DATE", **self.status()}
        if self.exists() and self._registry() is not None:
            return {**self.recover(), "action": "recovered"}
        self._write_manifest()
        with self.lock():
            report = self._reindex(full=True, team=None, paths=None, task_id=None)
        return {**report, "action": "created", **self._maybe_graph_view()}

    def _maybe_graph_view(self):
        if self.graph_view_mode != "auto" or not self.graph_view_info()["available"]:
            return {}
        return {"graph_view": self.run_graph_view()}

    def rebuild(self):
        with self.lock():
            report = {**self._reindex(full=True, team=None, paths=None, task_id=None), "action": "full_rebuild"}
        return {**report, **self._maybe_graph_view()}

    def recover(self):
        """Rebuild the graphs from the extraction cache without parsing; a lost cache needs a full rebuild."""
        registry = self._registry()
        if registry is None:
            return {"status": "FULL_REBUILD_REQUIRED", "action": "none", "reason": "the file registry is unreadable"}
        with self.lock():
            graph, unresolved, deps = self._assemble(registry)
            self._persist(graph, registry["files"], unresolved, deps, sha_of(dumps(registry)))
            queue = [dict(q, status="RECOVERED") if q["status"] == "IN_PROGRESS" else q for q in self._queue()]
            self._set_queue(queue)
        return {"status": "UP_TO_DATE", "action": "recovered", "validation": "VALID" if not self.validate() else "INVALID"}

    def update(self, team=None, paths=None, task_id=None, everything=False):
        """Re-index the changed files in scope, then bring the project graph and the team views up to date."""
        if not self.exists():
            return {**self.init(), "task_id": task_id, "team": team}
        try:
            with self.lock():
                return self._reindex(full=False, team=team if not everything else None, paths=paths, task_id=task_id)
        except GraphBusy:
            queue = self._queue() + [{"id": f"Q-{int(time.time())}", "team": team, "task_id": task_id, "status": "PENDING",
                                      "requested_at": now()}]
            self._set_queue(queue)
            return {"status": "UPDATE_PENDING", "task_id": task_id, "team": team,
                    "reason": "another update holds the graph lock; retry `mto graph update`"}

    def _select(self, changes, team, paths):
        def wanted(rel):
            if paths and not any(rel == p or fnmatch.fnmatchcase(rel, p) for p in paths):
                return False
            return team is None or self.owner_of(rel) in (team, None)
        return {k: [r for r in changes[k] if wanted(r)] for k in ("added", "modified", "deleted")}

    def _reindex(self, full, team, paths, task_id):
        registry = {"files": {}} if full else self._registry()
        if registry is None:
            return {"status": "FULL_REBUILD_REQUIRED", "task_id": task_id, "team": team,
                    "reason": "the file registry is unreadable"}
        old_graph = read_json(self.graph_dir("project") / "graph.json")
        changes = self.scan(registry)
        chosen = self._select(changes, team, paths)
        pending = sorted(r for k in ("added", "modified", "deleted") for r in changes[k] if r not in chosen[k])
        entry = {"id": f"Q-{int(time.time() * 1000)}", "team": team, "task_id": task_id, "status": "IN_PROGRESS",
                 "requested_at": now()}
        self._set_queue([q if q["status"] != "IN_PROGRESS" else dict(q, status="RECOVERED") for q in self._queue()] + [entry])
        try:
            files = dict(registry["files"])
            shas = {r: files[r]["sha"] for r in chosen["deleted"] if files[r].get("sha")}
            for rel in chosen["deleted"]:
                del files[rel]
            renamed, unparsed = [], []
            for rel in chosen["added"] + chosen["modified"]:
                size, mtime, cls = changes["current"][rel]
                if cls == "secret":
                    files[rel] = {"cls": cls, "size": size, "mtime": mtime, "sha": None, "kind": "secret_reference",
                                  "error": None, "symbols": [], "imports": [], "calls": [], "bases": [], "mentions": [],
                                  "endpoints": [], "consumes": [], "tables": [], "reads": [], "writes": [],
                                  "environments": []}
                    continue
                data = (self.root / rel).read_bytes()
                try:
                    found = self.extract_file(rel, data.decode("utf-8", "replace"))
                except Exception as exc:  # noqa: BLE001
                    found = {**gx.extract(rel, ""), "error": f"{type(exc).__name__}: {exc}"[:120]}
                files[rel] = {"cls": cls, "size": size, "mtime": mtime, "sha": sha_of(data), **found}
                if found.get("error"):
                    unparsed.append(rel)
                match = next((d for d, sha in shas.items() if sha == files[rel]["sha"] and rel in chosen["added"]), None)
                if match:
                    renamed.append([match, rel])
                    shas.pop(match)
            registry = {"schema_version": SCHEMA_VERSION, "files": dict(sorted(files.items()))}
            atomic_write(self._path("file_registry.json"), dumps(registry) + "\n", durable=True)
            graph, unresolved, deps = self._assemble(registry)
            versions = self._persist(graph, registry["files"], unresolved, deps, sha_of(dumps(registry)),
                                     "INCREMENTAL_UPDATE_COMPLETED" if any(chosen.values()) and not full else "UP_TO_DATE")
            self._set_queue([dict(q, status="DONE", finished_at=now()) if q["id"] == entry["id"] else q
                             for q in self._queue()])
            problems = self.validate()
        except Exception as exc:  # noqa: BLE001
            self._set_queue([dict(q, status="FAILED", error=str(exc)[:200]) if q["id"] == entry["id"] else q
                             for q in self._queue()])
            return {"status": "UPDATE_FAILED", "task_id": task_id, "team": team, "error": str(exc)[:300]}
        report = self._report_for(old_graph, graph, chosen, renamed, unparsed, pending, versions, unresolved, team, task_id)
        if problems:
            report["status"], report["validation"] = "UPDATE_FAILED", "INVALID"
            report["problems"] = problems[:5]
        elif full:
            report["status"] = "PARTIALLY_UPDATED" if unparsed else "UP_TO_DATE"
        if report["status"] != "UP_TO_DATE" or full:
            self._history(report)
        return report

    def _report_for(self, old, new, chosen, renamed, unparsed, pending, versions, unresolved, team, task_id):
        old_nodes = {n["id"]: n for n in (old or {"nodes": []})["nodes"]}
        new_nodes = {n["id"]: n for n in new["nodes"]}
        old_edges = {(e["source"], e["relation"], e["target"]) for e in (old or {"links": []})["links"]}
        new_edges = {(e["source"], e["relation"], e["target"]) for e in new["links"]}
        added = sorted(set(new_nodes) - set(old_nodes))
        removed = sorted(set(old_nodes) - set(new_nodes))
        changed = sorted(i for i in set(new_nodes) & set(old_nodes) if new_nodes[i] != old_nodes[i])
        gone = set(removed) | set(changed)
        impacted = {}
        for source_graph, nodes_by_id in ((old, old_nodes), (new, new_nodes)):
            for e in (source_graph or {"links": []})["links"]:
                if e["target"] in gone and e["relation"] in DEPENDENCY_RELATIONS and e["source"] not in gone:
                    owner = (nodes_by_id.get(e["source"]) or {}).get("owner_team")
                    if owner and owner != team:
                        impacted.setdefault(owner, set()).add(e["source"])
        any_change = any(chosen.values())
        status = "UP_TO_DATE" if not any_change else ("PARTIALLY_UPDATED" if unparsed else "INCREMENTAL_UPDATE_COMPLETED")
        return {"status": status, "task_id": task_id, "team": team, "at": now(),
                "modified": chosen["modified"], "added": chosen["added"], "deleted": chosen["deleted"], "renamed": renamed,
                "unparsed": unparsed, "pending": pending,
                "affected_nodes": {"added": added[:40], "removed": removed[:40], "changed": changed[:40]},
                "relationships": {"added": len(new_edges - old_edges), "removed": len(old_edges - new_edges)},
                "graph_versions": versions, "impacted_teams": {t: sorted(v)[:20] for t, v in sorted(impacted.items())},
                "unresolved_references": unresolved[:20],
                "synchronization": "SYNCHRONIZED" if not pending or team is not None else "PENDING",
                "validation": "VALID"}

    def _history(self, report):
        path = self.graph_dir("project") / "update_history.json"
        entries = (read_json(path) or [])[-199:] + [{k: v for k, v in report.items() if k != "problems"}]
        atomic_write(path, json.dumps(entries, indent=1) + "\n")

    # ---- status and validation

    def validate(self):
        """Why the stored graphs cannot be trusted; empty when every check passes."""
        problems = []
        manifest = read_json(self._path("project_manifest.json"))
        if manifest is None:
            return ["the project manifest is missing or unreadable"]
        if manifest.get("project_id") != self.project_id:
            problems.append(f"project identity mismatch: manifest {manifest.get('project_id')}, this project {self.project_id}")
        if manifest.get("schema_version") != SCHEMA_VERSION:
            problems.append(f"unsupported graph schema {manifest.get('schema_version')}")
        registry = self._registry()
        if registry is None:
            problems.append("the file registry is missing or unreadable")
        if read_json(self._path("records.json")) is None and self._path("records.json").exists():
            problems.append("the records file is unreadable")
        for name in self.names():
            folder = self.graph_dir(name)
            graph, meta = read_json(folder / "graph.json"), read_json(folder / "graph_metadata.json")
            if graph is None or meta is None:
                problems.append(f"graph {name} is missing or unreadable")
                continue
            if meta.get("content_hash") != sha_of(dumps(graph)):
                problems.append(f"graph {name} content does not match its recorded hash")
            ids = [n["id"] for n in graph["nodes"]]
            if len(ids) != len(set(ids)):
                problems.append(f"graph {name} has duplicate node ids")
            if any(e["source"] not in set(ids) or e["target"] not in set(ids) for e in graph["links"]):
                problems.append(f"graph {name} has relationships to missing nodes")
            if registry is not None and meta.get("registry_hash") not in (None, sha_of(dumps(registry))):
                problems.append(f"graph {name} was built from a different file registry")
        if [q for q in self._queue() if q["status"] == "IN_PROGRESS" and self._path("update.lock").exists()]:
            problems.append("an update is in progress")
        return problems

    def status(self, team=None):
        """Whether a graph can be used now, and what changed on disk since it was built."""
        if not self.exists():
            return {"state": "MISSING", "graph": None}
        problems = self.validate()
        in_flight = "an update is in progress" in problems
        problems = [p for p in problems if p != "an update is in progress"]
        meta = read_json(self.graph_dir(team or "project") / "graph_metadata.json") or {}
        project_meta = read_json(self.graph_dir("project") / "graph_metadata.json") or {}
        git = self.git_state()
        base = {"graph": graph_name(team) if team else "project", "graph_version": meta.get("graph_version"),
                "project_graph_version": project_meta.get("graph_version"), "last_updated_at": meta.get("last_updated_at"),
                "node_count": meta.get("node_count"), "edge_count": meta.get("edge_count"), **git}
        base["commit_changed_since_update"] = bool(meta.get("source_commit") and git["source_commit"]
                                                   and meta["source_commit"] != git["source_commit"])
        if problems:
            return {**base, "state": "INVALID", "problems": problems[:5]}
        registry = self._registry()
        changes = self.scan(registry)
        scoped = {k: [r for r in changes[k] if team is None or self.owner_of(r) == team] for k in
                  ("added", "modified", "deleted")}
        base["stale"] = scoped
        if any(scoped.values()):
            return {**base, "state": "STALE"}
        if in_flight or [q for q in self._queue() if q["status"] == "PENDING"]:
            return {**base, "state": "UPDATE_PENDING"}
        return {**base, "state": "CURRENT"}

    # ---- records: plans, defects, findings, ingested graphs

    def put_records(self, records, remove_source=None, edges=()):
        """Add or replace records (nodes owned by teams, with their links) and refresh every graph."""
        with self.lock():
            current = self._records()
            extra = self._extra_edges()
            if remove_source:
                current = {k: v for k, v in current.items() if v.get("source") != remove_source}
                extra = [e for e in extra if e.get("origin") != remove_source]
            for rec in records:
                current[rec["id"]] = rec
            self._save_state(current, extra + list(edges))
            registry = self._registry()
            old = read_json(self.graph_dir("project") / "graph.json")
            graph, unresolved, deps = self._assemble(registry)
            versions = self._persist(graph, registry["files"], unresolved, deps, sha_of(dumps(registry)))
        return versions, old

    def add_record(self, rid, kind, label, owner_team=None, links=(), status=None, attrs=None, source="engine"):
        rec = {"id": rid, "kind": kind, "label": label, "owner_team": owner_team, "links": [list(x) for x in links],
               "status": status, "attrs": attrs or {}, "source": source}
        versions, _ = self.put_records([rec])
        return versions

    def set_status(self, rid, status):
        rec = self._records().get(rid)
        return self.put_records([dict(rec, status=status)])[0] if rec else {}

    def find_node(self, text):
        """The node id a free-text component name points at, or None; used to link findings to code."""
        text = (text or "").strip()
        if not text:
            return None
        graph = self.load("project")
        ids = {n["id"] for n in graph["nodes"]}
        for candidate in (text, f"file:{text}", f"endpoint:{text}", f"table:{text}"):
            if candidate in ids:
                return candidate
        hits = [i for i in ids if i.endswith("/" + text) or i.endswith("::" + text) or i.endswith(":" + text)]
        return hits[0] if len(hits) == 1 else None

    GRAPH_VIEW_RELATIONS = {"imports_from": "imports", "method": "contains"}

    def graph_view_info(self):
        """Whether the graph-view package (graphifyy) is installed, and how to run it (through this interpreter, not PATH)."""
        if importlib.util.find_spec("graphify") is None:
            return {"available": False, "version": None, "command": None}
        try:
            version = importlib.metadata.version("graphifyy")
        except importlib.metadata.PackageNotFoundError:
            version = None
        return {"available": True, "version": version, "command": [sys.executable, "-m", "graphify"]}

    def run_graph_view(self, timeout=600):
        """Run graph-view's incremental code update on the project and merge its graph; failures change nothing."""
        info = self.graph_view_info()
        if not info["available"]:
            return {"status": "UNAVAILABLE", "reason": "graphifyy is not installed (pip install graphifyy)"}
        try:
            done = subprocess.run([*info["command"], "update", str(self.root)], capture_output=True, text=True,
                                  timeout=timeout, cwd=self.root, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"status": "FAILED", "error": str(exc)[:300]}
        if done.returncode:
            return {"status": "FAILED", "error": (done.stderr or done.stdout or "")[-300:].strip()}
        data = read_json(self.root / "graphify-out" / "graph.json")
        if data is None:
            return {"status": "FAILED", "error": "graph-view wrote no readable graphify-out/graph.json"}
        report = self.ingest(data)
        self._write_manifest({"graph_view": {**self._graph_view_block(), "last_merged_at": now()}})
        return {"status": "MERGED", "graph_view_version": info["version"], **report}

    def _graph_view_block(self):
        info = self.graph_view_info()
        old = (read_json(self._path("project_manifest.json")) or {}).get("graph_view", {})
        return {"available": info["available"], "version": info["version"],
                "mode": self.graph_view_mode, **({"last_merged_at": old["last_merged_at"]} if old.get("last_merged_at") else {})}

    def _relative(self, path):
        text = str(path or "").replace("\\", "/")
        try:
            return Path(text).resolve().relative_to(self.root).as_posix() if Path(text).is_absolute() else text
        except ValueError:
            return text

    @staticmethod
    def _match_graph_view(files, src, node):
        """The project-graph id of the symbol or file a graph-view node describes, or None when we do not have it."""
        if src not in files:
            return None
        label = node.get("label", "")
        if label == src.rsplit("/", 1)[-1]:
            return f"file:{src}"
        name = label.removesuffix("()").lstrip(".")
        found = [s for s in files[src].get("symbols", []) if s["name"] == name]
        if not found:
            return None
        line = int(re.sub(r"\D", "", str(node.get("source_location") or "")) or 0)
        best = min(found, key=lambda s: abs(s["line"] - line))
        return f"{'test' if best['kind'] == 'test_case' else 'sym'}:{src}::{best['qualname']}"

    def ingest(self, external):
        """Merge a graph-view graph.json: nodes we already have are matched by file and name, the rest are added."""
        files = (self._registry() or {}).get("files", {})
        gnodes = {n["id"]: n for n in external.get("nodes", [])}
        mapped, records = {}, []
        for nid, n in gnodes.items():
            src = self._relative(n.get("source_file"))
            if not src or n.get("file_type") == "rationale":  # docstring text and module placeholders cost context, not insight
                continue
            known = self._match_graph_view(files, src, n)
            mapped[nid] = known or f"graph-view:{nid}"
            if not known:
                records.append({
                    "id": f"graph-view:{nid}", "kind": "function" if n.get("_callable") else (
                        "class" if n.get("file_type") == "code" else n.get("file_type", "concept")),
                    "label": n.get("label", nid), "owner_team": self.owner_of(src) if src else None, "links": [],
                    "status": None, "source": "graph-view",
                    "attrs": {"engine": "graph-view", "source_file": src or None, "source_location": n.get("source_location")}})
        present = {n["id"] for n in (read_json(self.graph_dir("project") / "graph.json") or {"nodes": []})["nodes"]}
        valid = present | {r["id"] for r in records}
        edges = []
        for e in external.get("edges", external.get("links", [])):
            src, dst = mapped.get(e["source"], e["source"]), mapped.get(e["target"], e["target"])
            if src in valid and dst in valid and src != dst:
                edges.append({"source": src, "target": dst, "origin": "graph-view",
                              "relation": self.GRAPH_VIEW_RELATIONS.get(e["relation"], e["relation"]),
                              "confidence": e.get("confidence", "INFERRED"),
                              "confidence_score": e.get("confidence_score", 0.7)})
        self.put_records(records, remove_source="graph-view", edges=edges)
        return {"nodes": len(records), "edges": len(edges), "mapped": sum(1 for v in mapped.values() if not v.startswith("graph-view:"))}

    # ---- plans

    def persist_plan(self, plan, plan_text=None, deliverable=None):
        """Store an approved plan as a new version when it changed, and put its requirements into the graphs."""
        name = re.sub(r"[^a-z0-9]+", "-", str(plan.get("plan_name") or "project-plan").lower()).strip("-") or "project-plan"
        folder = self.out / "plans" / name
        meta = read_json(folder / "plan_metadata.json") or {}
        previous = read_json(folder / "requirements.json") or {"requirements": [], "id_map": {}, "counter": 0}
        id_map, counter = dict(previous.get("id_map", {})), previous.get("counter", 0)
        wanted = plan.get("requirements") or [{"id": i, "title": i} for i in plan.get("requirement_ids", [])]
        reqs = []
        for item in wanted:
            item = {"title": item} if isinstance(item, str) else dict(item)
            key = " ".join(str(item.get("title", "")).lower().split())
            rid = item.get("id") or id_map.get(key)
            if not rid:
                counter += 1
                rid = f"REQ-{counter:03d}"
            id_map[key] = rid
            reqs.append({**item, "id": rid})
        body = {"requirements": reqs, "id_map": id_map, "counter": counter}
        extras = {k: plan.get(k) for k in ("business_rules", "workflows", "decisions", "assumptions",
                                            "unresolved_questions", "dependencies")}
        digest = sha_of(dumps({"r": reqs, "x": extras}))
        if meta.get("content_hash") == digest:
            return {"plan_name": name, "version": meta["version"], "action": "unchanged", "changed": {},
                    "affected_graphs": [], "affected_teams": []}
        version = meta.get("version", 0) + 1
        old_by_id = {r["id"]: dumps(r) for r in previous.get("requirements", [])}
        new_by_id = {r["id"]: dumps(r) for r in reqs}
        changed = {"added": sorted(set(new_by_id) - set(old_by_id)), "removed": sorted(set(old_by_id) - set(new_by_id)),
                   "modified": sorted(i for i in set(new_by_id) & set(old_by_id) if new_by_id[i] != old_by_id[i])}
        if meta:
            archive = folder / "versions" / f"v{meta['version']}"
            archive.mkdir(parents=True, exist_ok=True)
            for fname in ("plan.md", "requirements.json", "decisions.md", "plan_metadata.json"):
                if (folder / fname).is_file():
                    shutil.copy2(folder / fname, archive / fname)
        atomic_write(folder / "requirements.json", json.dumps(body, indent=2) + "\n")
        atomic_write(folder / "plan.md", plan_text or f"# {plan.get('objective') or name}\n\n{plan.get('summary') or ''}\n")
        atomic_write(folder / "decisions.md", self._decisions_md(plan))
        old_graph = read_json(self.graph_dir("project") / "graph.json") or {"nodes": [], "links": []}
        touched = {f"req:{i}" for i in changed["modified"] + changed["removed"]}
        owners = {n["id"]: n.get("owner_team") for n in old_graph["nodes"]}
        affected_teams = sorted({owners.get(end) for e in old_graph["links"]
                                 if e["source"] in touched or e["target"] in touched
                                 for end in (e["source"], e["target"])} - {None, self.plan_team})
        with self.lock():
            versions, _ = self._put_plan_records(reqs, plan)
        report_meta = {"plan_name": name, "version": version, "previous_version": meta.get("version"),
                       "approved_at": now(), "content_hash": digest, "changed": changed,
                       "affected_teams": affected_teams, "affected_graphs": sorted(versions),
                       "deliverable": deliverable or {}}
        atomic_write(folder / "plan_metadata.json", json.dumps(report_meta, indent=2) + "\n")
        self._write_manifest({"plan": {"name": name, "version": version}})
        return {**report_meta, "action": "stored"}

    def _put_plan_records(self, reqs, plan):
        recs, owner = [], self.plan_team

        def rec(rid, kind, label, links=(), **attrs):
            recs.append({"id": rid, "kind": kind, "label": str(label)[:200], "owner_team": owner, "status": None,
                         "links": [list(x) for x in links], "attrs": attrs, "source": "plan"})
        for r in reqs:
            criteria = [c if isinstance(c, str) else c.get("text", "") for c in r.get("acceptance_criteria", [])]
            links = [("has_acceptance_criterion", f"ac:{r['id']}:{n}") for n in range(1, len(criteria) + 1)]
            links += [("depends_on", f"req:{d}") for d in r.get("depends_on", [])]
            rec(f"req:{r['id']}", "requirement", r.get("title", r["id"]), links,
                description=r.get("description"), priority=r.get("priority"))
            for n, text in enumerate(criteria, 1):
                rec(f"ac:{r['id']}:{n}", "acceptance_criterion", text)
        for kind, key in (("business_rule", "business_rules"), ("workflow", "workflows"), ("decision", "decisions"),
                          ("assumption", "assumptions"), ("question", "unresolved_questions")):
            for n, item in enumerate(plan.get(key) or [], 1):
                label = item if isinstance(item, str) else item.get("decision") or item.get("title") or item.get("text") or ""
                ids = item.get("requirement_ids", []) if isinstance(item, dict) else []
                rec(f"{kind}:{n}", kind, label, [("affects" if kind == "decision" else "applies_to", f"req:{i}") for i in ids])
        return self.put_records_unlocked(recs)

    def put_records_unlocked(self, records):
        current = {k: v for k, v in self._records().items() if v.get("source") != "plan"}
        for rec in records:
            current[rec["id"]] = rec
        self._save_state(current, self._extra_edges())
        registry = self._registry()
        graph, unresolved, deps = self._assemble(registry)
        return self._persist(graph, registry["files"], unresolved, deps, sha_of(dumps(registry))), None

    @staticmethod
    def _decisions_md(plan):
        lines = ["# Decisions and open questions", ""]
        for title, key in (("Decisions", "decisions"), ("Assumptions", "assumptions"), ("Business rules", "business_rules"),
                           ("Unresolved questions", "unresolved_questions"), ("Dependencies", "dependencies")):
            items = plan.get(key) or []
            if items:
                lines += [f"## {title}", ""]
                for item in items:
                    if isinstance(item, dict):
                        text = item.get("decision") or item.get("title") or item.get("text") or json.dumps(item)
                        why = item.get("reasoning")
                        lines.append(f"- {text}" + (f" - {why}" if why else ""))
                    else:
                        lines.append(f"- {item}")
                lines.append("")
        return "\n".join(lines) + "\n"
