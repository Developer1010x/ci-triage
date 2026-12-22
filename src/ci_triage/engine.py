"""Combine rule matches into one verdict.

The two possible mistakes are not equal. Calling a real code failure "infrastructure" tells someone to
press re-run and look away, so infrastructure needs evidence at the point of failure and no competing
evidence of a code failure. Everything that does not clear that bar is code or unknown.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field

from ci_triage.logs import near_failure, parse
from ci_triage.rules import CODE_RULES, INFRA_RULES, PLATFORM_RULES, TIME_LIMIT, Rule
from ci_triage.sanitize import clean, evidence

WINDOW = (150, 3, 25)  # lines before the last error marker, lines after, lines before earlier markers
CLOSE = 12  # infrastructure evidence further than this from a marker is only a hint


@dataclass(frozen=True)
class Finding:
    rule_id: str
    outcome: str
    category: str
    evidence: str
    source: str  # "annotation" or "log"
    line: int | None
    distance: int  # lines to the nearest following error marker; 0 is the marker itself


@dataclass(frozen=True)
class Verdict:
    outcome: str
    category: str
    confidence: str
    reason: str
    retry: str = "no"
    finding: Finding | None = None
    also: tuple[Finding, ...] = ()

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class JobInput:
    conclusion: str | None = None
    annotations: tuple[str, ...] = ()
    log: str | None = None
    log_is_cut: bool = False
    failed_steps: tuple[str, ...] = field(default=())

    @classmethod
    def from_api(cls, job: dict, annotations: Iterable[dict], log: str | None, cut: bool = False) -> JobInput:
        return cls(
            conclusion=job.get("conclusion"),
            annotations=tuple(
                " ".join(str(a.get("message") or "").splitlines())
                for a in annotations
                if a.get("annotation_level") == "failure"
            ),
            log=log,
            log_is_cut=cut,
            failed_steps=tuple(
                str(s.get("name")) for s in job.get("steps") or [] if s.get("conclusion") == "failure"
            ),
        )


def _match(text: str, rules: tuple[Rule, ...]) -> Rule | None:
    lowered = text.lower()
    return next((rule for rule in rules if rule.matches(text, lowered)), None)


def _candidates(job: JobInput) -> list[tuple[str, str, int | None, int]]:
    """(text, source, line number, distance to the failure) for everything the rules may look at."""
    out = [(clean(text), "annotation", None, 0) for text in job.annotations[:50]]
    lines = near_failure(parse(job.log), *WINDOW) if job.log else []
    distance = 0 if not any(line.is_error for line in lines) else None
    placed = []
    for line in reversed(lines):
        if line.is_error:
            distance = 0
        elif distance is not None:
            distance += 1
        placed.append((line.text, "log", line.number, 0 if distance is None else distance))
    return out + placed


def _find(candidates: list, rules: tuple[Rule, ...], cut: bool) -> list[tuple[Rule, Finding]]:
    found = []
    for text, source, number, distance in candidates:
        if rule := _match(text, rules):
            shown = None if cut else number  # line numbers of a truncated log would mislead
            found.append(
                (rule, Finding(rule.id, rule.outcome, rule.category, evidence(text), source, shown, distance))
            )
    return sorted(found, key=lambda pair: (pair[0].weak, pair[1].distance))


def _verdict(rule: Rule, finding: Finding, confidence: str, reason: str, also: tuple = ()) -> Verdict:
    return Verdict(rule.outcome, rule.category, confidence, reason, rule.retry, finding, also)


def classify(job: JobInput) -> Verdict:
    candidates = _candidates(job)

    limit = [pair for pair in _find(candidates, (TIME_LIMIT,), job.log_is_cut) if pair[1].distance == 0]
    platform = [
        (rule, found)
        for rule, found in _find(candidates, PLATFORM_RULES, job.log_is_cut)
        if found.distance == 0 and not (limit and rule.category == "cancelled")
    ]
    if platform:
        return _verdict(*platform[0], "high", "the runner reported this itself")
    if job.conclusion == "cancelled" and not limit:
        return Verdict("infrastructure", "cancelled", "medium", "the job was cancelled before it finished")

    infra = _find(candidates, INFRA_RULES, job.log_is_cut)
    code = _find(candidates, CODE_RULES, job.log_is_cut)
    strong_code = [pair for pair in code if not pair[0].weak]
    close = [pair for pair in infra if pair[1].distance <= CLOSE]

    if close and not strong_code:
        rule, finding = close[0]
        if code and finding.distance > 0:
            confidence, reason = "medium", "an infrastructure error just before a generic failure"
        else:
            confidence = "high" if finding.distance <= 3 else "medium"
            reason = "an infrastructure error at the point of failure, and no sign of a code failure"
        return _verdict(rule, finding, confidence, reason)
    if close and strong_code:
        found = close[0][1]
        return Verdict(
            "unknown",
            "conflicting",
            "low",
            "there is evidence for both infrastructure and code",
            finding=found,
            also=(strong_code[0][1],),
        )
    if code:
        rule, finding = code[0]
        return _verdict(
            rule, finding, "medium" if rule.weak else "high", "a code failure near the point of failure"
        )
    if limit:
        return _verdict(*limit[0], "low", "a time limit was hit, and nothing shows what was slow")
    if infra:
        return Verdict(
            "unknown",
            "distant_hint",
            "low",
            "an infrastructure error appears, but too far from the failure to blame it",
            finding=infra[0][1],
        )
    if job.log is None and not job.annotations:
        return Verdict("unknown", "no_evidence", "low", "GitHub has no log and no annotation for this job")
    return Verdict("unknown", "no_evidence", "low", "no rule matched near the failure")
