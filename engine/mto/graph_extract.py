"""What each project file defines and refers to, for the project graph.

The fast local extractor; graph-view, when installed, is merged on top of it. Python is parsed with `ast`; other
languages use line patterns, so their results are weaker and are labelled that way at assembly time.
"""
import ast
import re

IGNORE_DIRS = {".git", ".hg", ".svn", "node_modules", "vendor", "build", "dist", "out", "target", ".dart_tool",
               ".gradle", ".idea", ".vscode", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache",
               ".next", "Pods", ".mto", "outputs", "graphify-out", "coverage"}
SECRET_FILE = re.compile(r"(^|/)(\.env(\..*)?|.*\.(pem|key|p12|pfx|jks|keystore)|id_rsa.*|credentials?\.json|"
                         r".*secrets?\.(json|ya?ml|toml))$", re.I)
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tar", ".jar", ".apk", ".aab",
              ".ipa", ".so", ".dll", ".exe", ".dylib", ".class", ".ttf", ".otf", ".woff", ".woff2", ".mp3", ".mp4",
              ".mov", ".lock", ".db", ".sqlite", ".bin", ".svg"}
MAX_BYTES = 1_000_000
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|integration_test|e2e|spec)/|(^|/)test_[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$",
                       re.I)
REQ_ID = re.compile(r"\b(?:REQ|FR|NFR|BR|AC|US)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "else", "new", "await", "throw", "case", "do", "try"}

PROVIDER = re.compile(r"""\b(?:app|router|routes|server|fastify|express|Route)\s*(?:\.|::)\s*(get|post|put|delete|patch)\s*"""
                      r"""\(\s*['"`]([^'"`]+)""", re.I)
DECORATOR = re.compile(r"""@\w+(?:\.\w+)*\.(get|post|put|delete|patch)\(\s*['"]([^'"]+)""", re.I)
SPRING = re.compile(r"""@(Get|Post|Put|Delete|Patch)Mapping\(\s*(?:value\s*=\s*)?['"]([^'"]+)""")
CONSUMER = re.compile(r"""\b\w+\.(get|post|put|delete|patch)\(\s*['"`]((?:https?://[^/'"`]+)?/[^'"`]*)""", re.I)
TABLE = re.compile(r"""(?i)\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?[`"\[]?(\w+)|Schema::create\(\s*['"](\w+)""")
SQL_READ = re.compile(r"""(?i)\bselect\b.*?\bfrom\s+[`"]?(\w+)|\bjoin\s+[`"]?(\w+)""")
SQL_WRITE = re.compile(r"""(?i)\binsert\s+into\s+[`"]?(\w+)|\bupdate\s+[`"]?(\w+)[`"]?\s+set\b|\bdelete\s+from\s+[`"]?(\w+)""")
ENVIRONMENT = re.compile(r"^\s*environment:\s*['\"]?([\w-]+)", re.M)
TEST_CASE = re.compile(r"""\b(?:test|it|testWidgets)\(\s*['"]([^'"]+)""")

LANGUAGES = [
    ({".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"},
     [("class", r"\bclass\s+(\w+)"), ("interface", r"\binterface\s+(\w+)"), ("function", r"\bfunction\s*\*?\s*(\w+)")],
     [r"""\bimport\b[^'"\n]*['"]([^'"]+)['"]""", r"""\brequire\(\s*['"]([^'"]+)['"]"""]),
    ({".dart"},
     [("class", r"\b(?:abstract\s+)?(?:class|mixin|enum|extension)\s+(\w+)"),
      ("function", r"^\s*(?:static\s+)?(?:Future<[^>]*>|Stream<[^>]*>|void|bool|int|double|String|Widget|\w+)"
                   r"\s+(\w+)\s*\([^)]*\)\s*(?:async\s*)?(?:\{|=>)")],
     [r"""\b(?:import|export|part)\s+['"]([^'"]+)['"]"""]),
    ({".php"}, [("class", r"\b(?:class|interface|trait)\s+(\w+)"), ("function", r"\bfunction\s+(\w+)")],
     [r"""^\s*use\s+([\w\\]+)"""]),
    ({".java", ".kt", ".kts"},
     [("class", r"\b(?:class|interface|object|enum)\s+(\w+)"), ("function", r"\bfun\s+(\w+)")],
     [r"""^\s*import\s+([\w.]+)"""]),
    ({".go"}, [("function", r"^func\s+(?:\([^)]*\)\s*)?(\w+)"), ("class", r"^type\s+(\w+)\s+(?:struct|interface)")],
     [r"""^\s*(?:import\s+)?"([\w./-]+)"\s*$"""]),
]


def classify(rel, size=0):
    """'source' to index, 'secret' to record by name only, or None to skip."""
    parts = rel.split("/")
    if any(p in IGNORE_DIRS for p in parts[:-1]):
        return None
    if SECRET_FILE.search(rel):
        return "secret"
    ext = _ext(parts[-1])
    return None if ext in BINARY_EXT or size > MAX_BYTES else "source"


def _ext(name):
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def file_kind(rel):
    low = rel.lower()
    if low.startswith(".github/workflows/") or low.endswith(("dockerfile", ".gitlab-ci.yml")):
        return "pipeline"
    if TEST_PATH.search(rel):
        return "test_suite"
    if low.endswith((".md", ".rst", ".txt")):
        return "document"
    if "migration" in low and low.endswith(".sql"):
        return "migration"
    if low.endswith((".json", ".yaml", ".yml", ".toml", ".ini", ".xml", ".gradle", ".plist")):
        return "config"
    return "source"


def extract(rel, text):
    """Symbols and raw references of one file; resolving them against other files happens at assembly."""
    out = {"kind": file_kind(rel), "symbols": [], "imports": [], "calls": [], "bases": [], "mentions": [],
           "endpoints": [], "consumes": [], "tables": [], "reads": [], "writes": [], "environments": [], "names": [],
           "error": None}
    out["mentions"] = sorted(set(REQ_ID.findall(text)))
    ext = _ext(rel.rsplit("/", 1)[-1])
    if ext == ".py":
        _python(text, out)
    else:
        for exts, symbols, imports in LANGUAGES:
            if ext in exts:
                _generic(text, symbols, imports, out)
    _web_and_sql(text, ext, out)
    if out["kind"] == "pipeline":
        out["environments"] = sorted(set(ENVIRONMENT.findall(text)))
    return out


def _python(text, out):
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        out["error"] = f"SyntaxError at line {exc.lineno}"
        return
    _walk(tree.body, [], out, False)


def _walk(body, scope, out, in_class):
    for node in body:
        if isinstance(node, ast.ClassDef):
            qual = ".".join([*scope, node.name])
            out["symbols"].append({"name": node.name, "qualname": qual, "kind": "class", "line": node.lineno})
            out["bases"] += [(qual, ast.unparse(b)) for b in node.bases]
            _walk(node.body, [*scope, node.name], out, True)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qual = ".".join([*scope, node.name])
            kind = "test_case" if node.name.startswith("test") else ("method" if in_class else "function")
            out["symbols"].append({"name": node.name, "qualname": qual, "kind": kind, "line": node.lineno,
                                   "sig": ast.unparse(node.args)})
            out["calls"] += _calls(node, qual)
        elif isinstance(node, ast.Import):
            out["imports"] += [a.name for a in node.names]
            out["names"] += [(a.asname or a.name).split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            joiner = "" if base.endswith(".") or not base else "."
            out["imports"] += [base] + [f"{base}{joiner}{a.name}" for a in node.names]
            out["names"] += [a.asname or a.name for a in node.names]
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and not scope:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            out["names"] += [t.id for t in targets if isinstance(t, ast.Name)]


def _calls(func, qual):
    found = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                found.add((qual, node.func.id, "name"))
            elif isinstance(node.func, ast.Attribute):
                found.add((qual, node.func.attr, "attr"))
    return sorted(found)[:200]


def _generic(text, symbols, imports, out):
    for kind, pattern in symbols:
        for m in re.finditer(pattern, text, re.M):
            if m.group(1) not in KEYWORDS:
                out["symbols"].append({"name": m.group(1), "qualname": m.group(1), "kind": kind,
                                       "line": text.count("\n", 0, m.start()) + 1})
    for pattern in imports:
        out["imports"] += [m.group(1) for m in re.finditer(pattern, text, re.M)]
    for m in TEST_CASE.finditer(text):
        out["symbols"].append({"name": m.group(1), "qualname": m.group(1), "kind": "test_case",
                               "line": text.count("\n", 0, m.start()) + 1})


def _web_and_sql(text, ext, out):
    found = {}
    for pattern in (PROVIDER, DECORATOR, SPRING):
        for m in pattern.finditer(text):
            found.setdefault((m.group(1).upper(), m.group(2)), text.count("\n", 0, m.start()) + 1)
    out["endpoints"] = [(method, path, line) for (method, path), line in sorted(found.items())]
    provided = {(method, path) for method, path, _ in out["endpoints"]}
    if ext in {".dart", ".js", ".jsx", ".ts", ".tsx", ".kt", ".java"}:
        out["consumes"] = sorted({(m.group(1).upper(), m.group(2)) for m in CONSUMER.finditer(text)} - provided)
    out["tables"] = [(m.group(1) or m.group(2), text.count("\n", 0, m.start()) + 1) for m in TABLE.finditer(text)]
    if ext != ".py" or "select" in text.lower():
        for line in text.splitlines():
            out["reads"] += [g for m in SQL_READ.finditer(line) for g in m.groups() if g]
            out["writes"] += [g for m in SQL_WRITE.finditer(line) for g in m.groups() if g]
    out["reads"], out["writes"] = sorted(set(out["reads"])), sorted(set(out["writes"]))


def normalize_path(path):
    """Endpoint paths compare without host, query string or the spelling of path parameters."""
    path = re.sub(r"^https?://[^/]+", "", path).split("?")[0].rstrip("/") or "/"
    return re.sub(r"\{[^}]*\}|:\w+|\$\{?\w+\}?", "{}", path)
