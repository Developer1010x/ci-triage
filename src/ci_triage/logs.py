"""Turn a raw job log into numbered, cleaned lines and find the part near the failure."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ci_triage.sanitize import MAX_LINE, MAX_LINES, clean

_TIMESTAMP = re.compile(r"\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{1,9}Z ?")
ERROR_MARK = "##[error]"
CLEANUP = "Post job cleanup."


@dataclass(frozen=True)
class Line:
    number: int
    text: str

    @property
    def is_error(self) -> bool:
        return self.text.startswith(ERROR_MARK)


def parse(raw: str) -> list[Line]:
    """Cleaned lines, minus the script that the runner echoes before each step.

    The echo matters: a step that contains `grep "503 Service Unavailable"` prints that text without
    ever having seen a 503.
    """
    numbered = enumerate(raw.split("\n"), 1)
    total = raw.count("\n") + 1
    out: list[Line] = []
    in_echo = False
    for number, line in numbered:
        if number <= total - MAX_LINES:
            continue
        line = line[: MAX_LINE * 2]
        if stamp := _TIMESTAMP.match(line):
            line = line[stamp.end() :]
        text = clean(line)
        if text.startswith("##[group]Run "):
            in_echo = True
        elif text.startswith("##[endgroup]"):
            in_echo = False
        elif not in_echo or text.startswith(ERROR_MARK):
            in_echo = in_echo and not text.startswith(ERROR_MARK)
            if text.strip():
                out.append(Line(number, text))
    return out


def anchors(lines: list[Line]) -> list[int]:
    """Positions of the runner's own error markers."""
    return [i for i, line in enumerate(lines) if line.is_error]


def near_failure(lines: list[Line], before: int, after: int, per_anchor: int) -> list[Line]:
    """Lines close to an error marker: `before` for the last one, `per_anchor` for earlier ones.

    With no marker at all, the best guess is the text just before the post-job cleanup, or the end.
    """
    marks = anchors(lines)
    if not marks:
        end = next((i for i, line in enumerate(lines) if line.text == CLEANUP), len(lines))
        return lines[max(0, end - before) : end]
    keep: set[int] = set()
    for mark in marks[-20:]:
        reach = before if mark == marks[-1] else per_anchor
        keep.update(range(max(0, mark - reach), min(len(lines), mark + after + 1)))
    return [lines[i] for i in sorted(keep)]
