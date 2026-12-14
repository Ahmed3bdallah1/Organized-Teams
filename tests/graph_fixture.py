"""A small project for the graph tests: Python backend, Dart app, SQL, CI, a secret file and ignored folders."""
import tempfile

import harness  # noqa: F401  puts the engine on the import path
from pathlib import Path

from mto.graph_core import GraphService

FILES = {
    "backend/app/__init__.py": "",
    "backend/app/auth.py": (
        "# Implements REQ-AUTH-001\n"
        "def validate_token(token):\n    return bool(token)\n\n\n"
        "def login(user, password):\n    return validate_token(user + password)\n"),
    "backend/app/routes.py": (
        "from app import auth\n\n\n"
        "@router.post('/api/login')\ndef login_route(body):\n    return auth.login(body['u'], body['p'])\n\n\n"
        "def load_users():\n    return db.query('select id from users')\n"),
    "backend/migrations/001_users.sql": "CREATE TABLE users (id int);\n",
    "backend/tests/test_auth.py": (
        "from app.auth import login\n\n\n# REQ-AUTH-001\ndef test_login():\n    assert login('a', 'b')\n"),
    "lib/models/user.dart": "class User {\n  final String name;\n}\n",
    "lib/api_client.dart": (
        "import 'package:app/models/user.dart';\n\n"
        "class ApiClient {\n  Future<User> login() async {\n    return dio.post('/api/login');\n  }\n}\n"),
    "docs/plan/PROJECT_PLAN.md": "# Plan\nREQ-AUTH-001 users can sign in\n",
    ".github/workflows/ci.yml": "name: ci\njobs:\n  deploy:\n    environment: staging\n",
    ".env": "API_SECRET=do-not-index-this-value\n",
    "node_modules/pkg/index.js": "module.exports = {};\n",
}

TEAMS = {
    "planning": {"paths": ["docs/plan/**"]},
    "backend": {"paths": ["backend/**"]},
    "mobile": {"paths": ["lib/**", "test/**"]},
    "qa": {"paths": ["backend/tests/**"]},
    "devops": {"paths": [".github/**"]},
    "security": {"paths": ["docs/security/**"]},
}


def make_project(extra=None):
    root = Path(tempfile.mkdtemp())
    for rel, text in {**FILES, **(extra or {})}.items():
        write(root, rel, text)
    return root


def write(root, rel, text):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def service(root, **kw):
    return GraphService(root, TEAMS, **kw)
