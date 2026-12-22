"""Everything that touches untrusted text: log lines, annotations, job and step names.

A log is written by whoever can open a pull request. It must not be able to exhaust memory or CPU,
move the terminal cursor, inject markdown into a job summary, or issue workflow commands to the runner.
Every pattern here is linear: no nested quantifiers and no overlapping alternatives under a repeat.
"""

from __future__ import annotations

import re

from ci_triage.redact import redact

MAX_LINE = 2000
MAX_LINES = 200_000
MAX_EVIDENCE = 300

_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"  # OSC: titles and hyperlinks
    r"|\x1b\[[0-?]*[ -/]*[@-~]"  # CSI: colours and cursor movement
    r"|\x1b[@-Z\\^_]"  # two-character escapes
)
# C0 and C1 controls except tab, zero-width characters, line separators and bidirectional overrides.
_CONTROLS = re.compile(
    "[\x00-\x08\x0a-\x1f\x7f-\x9f\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff]"
)


def clean(text: str, limit: int = MAX_LINE) -> str:
    """One line, bounded, with escape sequences and invisible characters removed."""
    text = text[: limit * 2]
    return _CONTROLS.sub("", _ESCAPES.sub("", text))[:limit]


def evidence(text: str) -> str:
    text = redact(clean(text)).strip()
    return text if len(text) <= MAX_EVIDENCE else text[: MAX_EVIDENCE - 3] + "..."


def for_terminal(text: str) -> str:
    """Text that the Actions runner will not read as a command.

    The runner accepts `::name::` at the start of a line and the older `##[name]` anywhere in it.
    """
    text = clean(text).replace("##[", "## [")
    return ": :" + text.lstrip()[2:] if text.lstrip().startswith("::") else text


def for_json(dumped: str) -> str:
    """The same protection for serialised JSON, written so that a parser still sees the original text."""
    return dumped.replace("##[", "\\u0023#[")


def for_markdown(text: str) -> str:
    """Inline code that cannot close itself, open a table cell, mention anyone or become a link."""
    out = [c if c.isalnum() or c == " " else f"&#{ord(c)};" for c in clean(text).replace("\t", " ")]
    return f"<code>{''.join(out)}</code>"
