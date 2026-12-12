"""Finds credentials that must never reach a deliverable, a handed-over file or a file an agent writes.

Findings carry the kind and the place, never the value, so a refusal cannot leak what it caught.
These are heuristics for well-known formats and obvious assignments; a pipeline still needs a real
secret scanner such as gitleaks.
"""
import math
import re

KNOWN = (
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("GitHub token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("Stripe live key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{16,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY(?: BLOCK)?-----")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
)
URL_PASSWORD = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:([^\s:/@${}<>]{6,})@[^\s/]+", re.IGNORECASE)
ASSIGNED = re.compile(
    r"(?i)[\w.-]*(?:password|passwd|secret|token|api[_-]?key|private[_-]?key|access[_-]?key)[\w.-]*[\"']?"
    r"\s*[:=]\s*[\"']?([A-Za-z0-9/+_=.\-]{16,})")
PLACEHOLDER = re.compile(r"(?i)example|placeholder|changeme|your|replace|dummy|sample|xxxx|redacted|password|secret")


def _entropy(value):
    return -sum(n / len(value) * math.log2(n / len(value)) for n in map(value.count, set(value)))


def _plausible_secret(value):
    """A random-looking value: not a variable name, a placeholder or a code identifier."""
    return (not re.fullmatch(r"[A-Z0-9_]+", value) and not PLACEHOLDER.search(value)
            and any(c.isdigit() for c in value) and _entropy(value) >= 3.0)


def find(text):
    """Return (kind, line number) for each credential-looking value in the text."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for kind, pattern in KNOWN:
            if pattern.search(line):
                found.append((kind, number))
        url = URL_PASSWORD.search(line)
        if url and not PLACEHOLDER.search(url.group(1)):
            found.append(("password in a URL", number))
        for match in ASSIGNED.finditer(line):
            if _plausible_secret(match.group(1)):
                found.append(("credential assigned to a variable", number))
    return found


def find_in_json(value, path="deliverable"):
    """Return (kind, path) for each credential-looking string anywhere in a JSON value."""
    if isinstance(value, str):
        return [(kind, path) for kind in dict.fromkeys(kind for kind, _ in find(value))]
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    return [hit for key, item in items
            for hit in find_in_json(item, f"{path}.{key}" if isinstance(value, dict) else f"{path}[{key}]")]
