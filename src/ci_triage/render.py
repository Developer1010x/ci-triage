"""Text, JSON and markdown output. All untrusted strings pass through sanitize on the way out."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from ci_triage.engine import Verdict
from ci_triage.rerun import Plan
from ci_triage.sanitize import for_json, for_markdown, for_terminal


def to_json(payload: Any) -> str:
    return for_json(json.dumps(payload, indent=2))


def job_text(name: str, verdict: Verdict) -> str:
    found = verdict.finding
    lines = [f"{verdict.outcome.upper():<15}{name}", f"  why       {verdict.reason}"]
    if found:
        where = f"log line {found.line}" if found.line else found.source
        lines += [
            f"  rule      {found.rule_id} ({verdict.confidence} confidence)",
            f"  evidence  {found.evidence}",
            f"  source    {where}",
        ]
    return "\n".join(for_terminal(line) for line in lines)


def plan_text(plan: Plan) -> str:
    return for_terminal(f"re-run {'recommended' if plan.recommended else 'not recommended'}: {plan.reason}")


def job_markdown(rows: list[tuple[str, Verdict]], plan: Plan | None) -> str:
    out = ["| Job | Outcome | Rule | Evidence |", "|---|---|---|---|"]
    for name, verdict in rows:
        found = verdict.finding
        rule = f"{found.rule_id} ({verdict.confidence})" if found else "none"
        shown = for_markdown(found.evidence) if found else verdict.reason
        out.append(f"| {for_markdown(name)} | **{verdict.outcome}** | {rule} | {shown} |")
    if plan:
        word = "recommended" if plan.recommended else "not recommended"
        out += ["", f"Re-run **{word}**: {plan.reason}."]
    return "\n".join(["### CI triage", "", *out, ""])


def report_payload(repo: str, runs: int, verdicts: list[Verdict]) -> dict:
    total = len(verdicts)

    def share(counter: Counter) -> list[dict]:
        return [
            {"cause": cause, "jobs": n, "share": round(n / total, 3)} for cause, n in counter.most_common()
        ]

    return {
        "repo": repo,
        "failed_runs": runs,
        "failed_jobs": total,
        "outcomes": share(Counter(v.outcome for v in verdicts)),
        "categories": share(Counter(f"{v.outcome}/{v.category}" for v in verdicts)),
    }


def report_text(payload: dict) -> str:
    lines = [
        f"{payload['repo']}: {payload['failed_jobs']} failed jobs in {payload['failed_runs']} failed runs"
    ]
    for key in ("outcomes", "categories"):
        lines += ["", key]
        lines += [f"  {r['share']:>6.1%}  {r['jobs']:>4}  {r['cause']}" for r in payload[key]]
    return "\n".join(for_terminal(line) if line else line for line in lines)


def report_markdown(payload: dict) -> str:
    out = [
        f"### CI triage: {for_markdown(payload['repo'])}",
        "",
        f"{payload['failed_jobs']} failed jobs in {payload['failed_runs']} failed runs.",
    ]
    for key, title in (("outcomes", "Outcome"), ("categories", "Cause")):
        out += ["", f"| {title} | Jobs | Share |", "|---|---:|---:|"]
        out += [f"| {r['cause']} | {r['jobs']} | {r['share']:.1%} |" for r in payload[key]]
    return "\n".join([*out, ""])
