"""Mask secrets before anything is shown or stored. Never used to reach a verdict."""

from __future__ import annotations

import re

_SECRETS = [
    (
        re.compile(r"\b(?:gh[pousr]_|github_pat_|glpat-|xox[abprs]-|sk-|npm_|pypi-)[A-Za-z0-9_-]{16,255}"),
        "***",
    ),
    (re.compile(r"\b[a-z]{2}-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b"), "***"),
    (re.compile(r"(?i)(--?(?:token|password|secret|api-?key)[ =])[^\s\"']{1,500}"), r"\1***"),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "***"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,2000}\.[A-Za-z0-9_-]{5,2000}(?:\.[A-Za-z0-9_-]{0,2000})?"), "***"),
    (re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----"), "***"),
    (re.compile(r"(?i)\b(bearer|basic) [A-Za-z0-9._~+/=-]{8,2000}"), r"\1 ***"),
    (re.compile(r"://[^\s/@:]{1,200}:[^\s/@]{1,200}@"), "://***@"),
    (
        re.compile(
            r"(?i)((?:password|passwd|secret|token|api[_-]?key|access[_-]?key|signature|sig)"
            r"[\"']?(?:\s{0,3}=\s{0,3}|\s{0,3}:\s{0,3}(?=\S{0,40}\d))[\"']?)[^\s\"'&,;]{6,500}"
        ),
        r"\1***",
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,5}[A-Za-z]{2,24}\b"), "<email>"),
]


def redact(text: str) -> str:
    """Replace common credential shapes and email addresses. A safety net, not a guarantee."""
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text
