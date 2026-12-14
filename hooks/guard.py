"""PreToolUse guard for agents spawned by the mto runner.

Inactive in ordinary sessions (no MTO_AGENT in the environment). Inside an mto agent it
blocks native Claude Code messaging tools, direct access to the orchestration state, and
human-only commands, so the gateway is the only channel between agents. A team with a
write_scope can only edit files matching it (shell commands are not parsed for writes).
A team with shell_deny cannot run commands matching those rules, a team with network_scope
cannot run commands that name a host outside it, and a team with secret_scan cannot write text
containing a credential. The command rules are a tripwire for the common tools, not a sandbox:
a determined agent can write a command they do not match, for example by building a URL in code.
"""
import fnmatch
import ipaddress
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
from mto import secretscan  # noqa: E402

PROD = r"(?<![A-Za-z0-9])prod(?:uction)?(?![A-Za-z0-9])"
CHANGING = (r"\b(?:apply|create|delete|replace|patch|rollout|scale|set|edit|annotate|label|cordon|drain|taint|"
            r"upgrade|install|rollback|uninstall|deploy|destroy|update|put|release|sync|restart)\b")


def _line_with(*parts):
    """A command line that matches every part, in any order."""
    return r"(?im)^" + "".join(f"(?=[^\n]*{part})" for part in parts)


RULE_SETS = {
    "production_deploy": [
        _line_with(r"\b(?:kubectl|oc|helm|terraform|tofu|pulumi|aws|gcloud|az|cdk|serverless|sls|flyctl|fly|heroku|"
                   r"ansible-playbook|argocd|kustomize)\b", CHANGING, PROD),
        _line_with(r"\bgh\s+workflow\s+run\b", PROD),
        r"\bgh\s+(?:pr\s+merge|release\s+create)\b",
        r"\bgit\s+push\b[^\n]*(?:\s|:)(?:refs/heads/)?(?:main|master|production|prod|release/\S+)(?=\s|$)",
        r"\bgit\s+push\b[^\n]*\s(?:--force(?:-with-lease)?|-f)(?=\s|$|=)",
        r"\b(?:npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b|\bgem\s+push\b",
        r"\bdotnet\s+nuget\s+push\b|\beas\s+submit\b|\bfirebase\s+deploy\b",
        r"\b(?:vercel|netlify\s+deploy)\b[^\n]*--prod\b",
        r"\bfastlane\b[^\n]*\b(?:release|deliver|supply|pilot|deploy|upload_to_\w+)\b",
    ],
}
RULE_SETS["exploitation_limits"] = [
    r"\bsqlmap\b[^\n]*\s--(?:dump(?:-all)?|passwords|os-shell|os-pwn|os-cmd|sql-shell|sql-query|file-read|"
    r"file-write|file-dest|priv-esc)\b",
]

_TOOL_EDGES = r"(?<![\w.-])(?:{})(?:\.exe)?(?![\w./-])"
OFFENSIVE = re.compile(_TOOL_EDGES.format(
    r"nmap|masscan|zmap|nikto|sqlmap|nuclei|ffuf|gobuster|dirb|dirsearch|wfuzz|hydra|medusa|ncrack|wpscan|testssl(?:\.sh)?|"
    r"sslscan|whatweb|amass|subfinder|dnsrecon|arjun|commix|xsstrike|zap[\w.-]*|nc|ncat|netcat|telnet|socat"), re.I)
NET_CLIENT = re.compile(_TOOL_EDGES.format(r"curl|wget|httpie|iwr|irm|invoke-webrequest|invoke-restmethod"), re.I)
REMOTE_SHELL = re.compile(_TOOL_EDGES.format(r"ssh|scp|sftp"), re.I)
URL_HOST = re.compile(r"\b[a-z][a-z0-9+.-]*://(?:[^/\s@'\"#?]*@)?(\[[0-9a-f:.]+\]|[^/\s:?#'\"]+)", re.I)
IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?![\w.])")
BARE_HOST = re.compile(r"(?<![\w./@-])([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?=[:\s'\"?/]|$)")
FILE_SUFFIXES = {"txt", "json", "xml", "yml", "yaml", "md", "csv", "log", "html", "htm", "py", "js", "ts", "sh", "conf",
                 "cfg", "ini", "out", "lst", "list", "pem", "crt", "cer", "key", "zip", "tar", "gz", "tgz", "sql", "db",
                 "sqlite", "pdf", "png", "jpg", "jpeg", "gif", "svg", "har", "toml", "lock", "exe", "dll", "bin", "dat",
                 "pcap", "gnmap", "nmap"}
FETCH_HOSTS = {"github.com", "raw.githubusercontent.com", "codeload.github.com", "objects.githubusercontent.com",
               "pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "crates.io", "static.crates.io",
               "index.crates.io", "rubygems.org", "repo.maven.apache.org", "plugins.gradle.org", "pub.dev",
               "proxy.golang.org"}
NATIVE_MESSAGING = {"Agent", "Task", "SendMessage", "TeamCreate", "TeamDelete", "TaskCreate", "TaskUpdate",
                    "TaskList", "TaskGet", "ListAgents", "Workflow"}
SHELL_TOOLS = {"Bash", "PowerShell"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
PATH_KEYS = ("file_path", "path", "notebook_path", "pattern")
HUMAN_ONLY = re.compile(r"\bmto(\.cmd)?\s+(init|run|resolve|log|dashboard|graph\s+(?:init|rebuild|recover|ingest|graph-view|install-git-hook))\b")
GRAPH_STORE = re.compile(r"^outputs/(?:plans|manifest|\w+_graph)/")
GRAPH_WHOLE = re.compile(r"outputs[\\/](?:\w+_graph[\\/]graph\.json|manifest[\\/](?:file_registry|records|dependency_registry|graph_registry)\.json)", re.I)
READERS = re.compile(r"\b(?:cat|type|head|tail|less|more|Get-Content|gc|jq|sed|awk|grep|rg|python3?|node)\b")
GRAPH_ASK = re.compile(r"\bmto(?:\.cmd)?\s+graph\s+(?:query|explain|path|callers|impact|communities|status)\b")
BROAD = [re.compile(p) for p in (
    r"(?:^|[;&|]\s*)find\s+(?:\.|\./|\.\.|/|~)(?:\s|$)(?![^|;&\n]*-maxdepth)",
    r"(?:^|[;&|]\s*)(?:grep|egrep|fgrep)\s+(?:-\w*[rR]\w*|--recursive)\b[^|;&\n]*\s(?:\.|\./|\*)\s*(?:$|[|;&])",
    r"(?:^|[;&|]\s*)rg\s[^|;&\n]*\s\.\s*(?:$|[|;&])",
    r"(?:^|[;&|]\s*)ls\s+-\w*R\w*",
    r"(?:^|[;&|]\s*)tree(?:\s|$)(?![^|;&\n]*-L)",
    r"(?:^|[;&|]\s*)git\s+ls-files\s*(?:$|[|;&])",
    r"(?:^|[;&|]\s*)(?:Get-ChildItem|gci|dir)\b[^|;&\n]*(?:-Recurse|/s)\b")]
ENV_TAMPER = re.compile(r"MTO_[A-Z]+")
STATE_FILES = re.compile(r"state\.db|agent-settings\.json|sqlite", re.IGNORECASE)
STATE_DIR = re.compile(r"(^|[^\w.-])\.mto([^\w-]|$)")


def _norm(text):
    return str(text).replace("\\", "/").lower()


def _relative(event, args):
    """The edited file's path relative to the working folder."""
    target = args.get("file_path") or args.get("notebook_path") or ""
    root = os.path.abspath(event.get("cwd") or os.getcwd())
    try:
        return os.path.relpath(os.path.abspath(os.path.join(root, target)), root).replace("\\", "/")
    except ValueError:  # another drive on Windows
        return "../" + target


def _graph_guard(env, tool, args, event):
    """Keep graph files out of context and out of agents' hands, and send the first broad search to the graph."""
    ask = "use `mto graph query \"<what you need>\"`, `explain`, `path` or `impact` for a focused answer"
    if tool in EDIT_TOOLS and GRAPH_STORE.match(_relative(event, args)):
        return "outputs/ plans and graphs are written only by `mto graph update` and the engine, never by hand"
    command = str(args.get("command", ""))
    if tool == "Read" and GRAPH_WHOLE.search(str(args.get("file_path", ""))) or (
            tool in SHELL_TOOLS and GRAPH_WHOLE.search(command) and READERS.search(command)):
        return f"a whole graph file is too large for your context: {ask}"
    flag = Path(env.get("MTO_HOME", ".mto")) / "graph_flags" / env["MTO_AGENT"]
    broad = (tool in SHELL_TOOLS and any(p.search(command) for p in BROAD)) or (
        tool == "Glob" and args.get("pattern") in ("**/*", "**", "*", "**/*.*") and not args.get("path"))
    if tool in SHELL_TOOLS and GRAPH_ASK.search(command):
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
    elif broad and not flag.exists():
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
        return (f"Graph first: {ask}, then read only the files it names. If the graph cannot answer, "
                "repeat this search and it will be allowed")
    return None


def _outside_scope(env, event, args):
    scope = json.loads(env["MTO_WRITE_SCOPE"])
    rel = _relative(event, args)
    if rel.startswith("../") or not any(fnmatch.fnmatch(rel, pattern) for pattern in scope):
        return (f"this team may only change files matching {scope}; {rel} belongs to another team, "
                "so report the problem through your leader instead of fixing it")
    return None


def _claimed_by_other(env, event, args):
    """A file another agent's open task claims stays theirs until that task is done. Never blocks on a read failure."""
    try:
        import sqlite3
        import pathlib
        db = pathlib.Path(env.get("MTO_HOME", ".mto")).resolve() / "state.db"
        if not db.is_file():
            return None
        rel = _relative(event, args)
        con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=2)
        try:
            rows = con.execute("SELECT task_id, owner, paths FROM tasks WHERE workflow_id=? AND status!='done' "
                               "AND owner!=? AND paths!='[]'", (env.get("MTO_WORKFLOW"), env["MTO_AGENT"])).fetchall()
        finally:
            con.close()
        for task_id, owner, paths in rows:
            for pattern in json.loads(paths):
                if fnmatch.fnmatch(rel, pattern.replace("\\", "/").removeprefix("./")):
                    return (f"{rel} is claimed by {owner}'s open task {task_id} ({pattern}); wait until it is done, "
                            "or ask your leader to split the work so each file has one owner at a time")
    except Exception:  # coordination aid: a missing or busy state file must not stop work
        return None
    return None


def _in_scope(host, scope):
    host = host.strip("[]").lower()
    try:
        net = ipaddress.ip_network(host, strict=False)
    except ValueError:
        net = None
    if host in ("localhost", "0.0.0.0") or host.endswith(".localhost") or (net is not None and net.is_loopback):
        return True
    for entry in scope:
        entry = entry.strip().lower()
        if net is None:
            if fnmatch.fnmatch(host, entry):
                return True
            continue
        try:
            allowed = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if net.version == allowed.version and net.subnet_of(allowed):
            return True
    return False


def _hosts(cmd, bare):
    hosts = {m.group(1).strip("[]").lower() for m in URL_HOST.finditer(cmd)}
    hosts |= {m.group(0).lower() for m in IPV4.finditer(cmd)}
    if bare:
        for m in BARE_HOST.finditer(cmd):
            last = m.group(1).rsplit(".", 1)[1].lower()
            if last.isalpha() and last not in FILE_SUFFIXES:
                hosts.add(m.group(1).lower())
    return hosts


def _outside_network_scope(env, cmd):
    try:
        scope = [str(entry) for entry in json.loads(env["MTO_NETWORK_SCOPE"])]
    except (ValueError, TypeError):
        return "the team's network_scope is invalid, so network commands are refused; ask the user to fix the config"
    if REMOTE_SHELL.search(cmd):
        return "remote shells are outside this team's authorized scope"
    offensive = bool(OFFENSIVE.search(cmd))
    hosts = _hosts(cmd, bare=offensive or bool(NET_CLIENT.search(cmd)))
    if offensive and not hosts:
        return "name the target host so it can be checked against this team's authorized scope"
    for host in sorted(hosts):
        if not _in_scope(host, scope) and (offensive or host not in FETCH_HOSTS):
            return (f"{host} is outside this team's authorized scope ({', '.join(scope) or 'loopback only'}); only the "
                    "user can authorize more, through network_scope in the project config")
    return None


def _denied_command(env, cmd):
    try:
        for entry in json.loads(env["MTO_SHELL_DENY"]):
            if any(re.search(pattern, cmd, re.IGNORECASE) for pattern in RULE_SETS.get(entry, [entry])):
                return ("this command releases or changes production, or pushes to a protected branch. The user "
                        "authorizes that through the pipeline's approval step: build and test the pipeline job, "
                        "run it only against development, test or staging, and report the rest to your leader")
    except (ValueError, TypeError, re.error):
        return "the team's shell_deny rules are invalid, so shell commands are refused; ask the user to fix the config"
    return None


def _written_secret(args):
    texts = [args.get("content"), args.get("new_string"), args.get("new_source")]
    texts += [edit.get("new_string") for edit in args.get("edits") or [] if isinstance(edit, dict)]
    hits = [hit for text in texts if isinstance(text, str) for hit in secretscan.find(text)]
    if hits:
        kinds = ", ".join(sorted({kind for kind, _ in hits}))
        return (f"refused: the text contains a secret ({kinds}). Never write a secret's value; "
                "write its name and where it is stored")
    return None


def check(env, event):
    """Return a denial reason, or None to let the normal permission flow decide."""
    agent = env.get("MTO_AGENT")
    if not agent:
        return None
    tool = event.get("tool_name", "")
    args = event.get("tool_input") or {}
    if tool in NATIVE_MESSAGING or tool.startswith("mcp__ccd_session"):
        return (f"{tool} is disabled for mto agents: all communication goes through `mto send`, "
                "which enforces the team hierarchy")
    home = _norm(os.path.abspath(env.get("MTO_HOME", ".mto")))
    homes = {home}
    drive = re.match(r"^([a-z]):/", home)
    if drive:  # the same folder as Git Bash spells it
        homes.add(f"/{drive.group(1)}/{home[3:]}")

    def touches_state(text):
        value = _norm(text)
        return (any(h in value for h in homes) or bool(STATE_DIR.search(value))
                or bool(STATE_FILES.search(value)))

    graph = _graph_guard(env, tool, args, event) if env.get("MTO_GRAPH") else None
    if graph:
        return graph
    if tool in SHELL_TOOLS:
        cmd = str(args.get("command", ""))
        if HUMAN_ONLY.search(cmd):
            return "init, run, resolve and log are reserved for the human operator"
        if ENV_TAMPER.search(cmd):
            return "mto agents may not read or change MTO_* variables; use `mto whoami`"
        if touches_state(cmd):
            return "the orchestration state is only reachable through the mto CLI"
        denied = _denied_command(env, cmd) if env.get("MTO_SHELL_DENY") else None
        if denied or not env.get("MTO_NETWORK_SCOPE"):
            return denied
        return _outside_network_scope(env, cmd)
    if any(touches_state(args.get(k, "")) for k in PATH_KEYS if args.get(k)):
        return "the orchestration state is only reachable through the mto CLI"
    if tool in EDIT_TOOLS and env.get("MTO_WRITE_SCOPE"):
        outside = _outside_scope(env, event, args)
        if outside:
            return outside
    if tool in EDIT_TOOLS:
        claimed = _claimed_by_other(env, event, args)
        if claimed:
            return claimed
    if tool in EDIT_TOOLS and env.get("MTO_SECRET_SCAN"):
        return _written_secret(args)
    return None


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = {}
    reason = check(os.environ, event)
    if reason:
        print(reason, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
