"""Decide whether re-running a run is justified. This module decides; the CLI performs."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ci_triage.engine import Verdict

DEFAULT_MAX_ATTEMPTS = 2
HARD_MAX_ATTEMPTS = 5


@dataclass(frozen=True)
class Plan:
    recommended: bool
    reason: str
    attempt: int
    max_attempts: int

    def as_dict(self) -> dict:
        return asdict(self)


def plan(
    run: dict, verdicts: list[Verdict], max_attempts: int = DEFAULT_MAX_ATTEMPTS, unread: int = 0
) -> Plan:
    """Recommend a re-run only when every failed job is a transient infrastructure failure.

    One code failure or one unknown is enough to say no: the run would very likely fail again, and
    re-running until something goes green is how flaky tests get hidden.
    """
    cap = min(max(1, max_attempts), HARD_MAX_ATTEMPTS)
    attempt = int(run.get("run_attempt") or 1)

    def answer(recommended: bool, reason: str) -> Plan:
        return Plan(recommended, reason, attempt, cap)

    if run.get("status") != "completed":
        return answer(False, "the run has not finished")
    if not verdicts:
        return answer(False, "no failed job to judge")
    if unread:
        return answer(False, f"{unread} more failed jobs were not read")
    blocking = [v for v in verdicts if v.outcome != "infrastructure"]
    if blocking:
        kinds = " and ".join(sorted({v.outcome for v in blocking}))
        return answer(False, f"{len(blocking)} of {len(verdicts)} failed jobs judged {kinds}")
    lasting = [v for v in verdicts if v.retry != "yes"]
    if lasting:
        return answer(
            False, f"{lasting[0].category} is infrastructure, but a plain re-run may not get past it"
        )
    if attempt >= cap:
        return answer(False, f"attempt cap reached ({attempt} of {cap})")
    return answer(True, f"all {len(verdicts)} failed jobs hit transient infrastructure problems")
