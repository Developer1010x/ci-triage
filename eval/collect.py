"""Collect failed jobs from public repositories. GET requests only; nothing is changed anywhere.

Two strata per repository, neither of which looks at log contents:
  recent  failed jobs from the newest failed runs, one job per run, different workflows first
  rerun   failed jobs from the first attempt of a run that someone re-ran, looking at runs that ended in
          success before runs that ended in failure

Usage: uv run python eval/collect.py            (full logs are cached in eval/raw/, which is ignored by git)
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ci_triage.github import GitHub, GitHubError, find_token

HERE = Path(__file__).parent
RAW = HERE / "raw"
RECENT, RERUN = 3, 3


def split_of(repo: str) -> str:
    """Repository-level split, fixed by a hash of the name so nobody chooses it."""
    return "heldout" if hashlib.sha256(repo.lower().encode()).digest()[0] % 2 else "dev"


def job_record(repo: str, run: dict, job: dict, stratum: str, rerun_outcome: str) -> dict:
    return {
        "repo": repo,
        "split": split_of(repo),
        "stratum": stratum,
        "run_id": run["id"],
        "attempt": job["run_attempt"],
        "job_id": job["id"],
        "url": f"https://github.com/{repo}/actions/runs/{run['id']}/attempts/{job['run_attempt']}",
        "head_sha": run["head_sha"],
        "workflow": run["name"],
        "job": job["name"],
        "rerun_outcome": rerun_outcome,
        "meta": {k: job.get(k) for k in ("conclusion", "status", "runner_id", "runner_name", "labels")}
        | {
            "steps": [{k: s.get(k) for k in ("name", "conclusion", "number")} for s in job.get("steps") or []]
        },
    }


def pick(jobs: list[dict]) -> dict | None:
    """One failed job per run, chosen by hash of the id so the choice is arbitrary but repeatable."""
    failed = [j for j in jobs if j["conclusion"] == "failure"]
    return min(failed, key=lambda j: hashlib.sha256(str(j["id"]).encode()).digest(), default=None)


def distinct_first(runs: list[dict]) -> list[dict]:
    seen: set[int] = set()
    first, rest = [], []
    for run in runs:
        (rest if run["workflow_id"] in seen else first).append(run)
        seen.add(run["workflow_id"])
    return first + rest


def jobs_of(gh: GitHub, repo: str, run_id: int, attempt: int) -> list[dict]:
    """GitHub answers 502 for some very large runs; skip those rather than the whole repository."""
    try:
        return gh.jobs(repo, run_id, attempt)
    except GitHubError as exc:
        print(f"{repo}: run {run_id} attempt {attempt} skipped, {exc}", file=sys.stderr)
        return []


def recent(gh: GitHub, repo: str) -> list[dict]:
    out: list[dict] = []
    for run in distinct_first(list(gh.runs(repo, status="failure")))[:12]:
        if len(out) == RECENT:
            break
        if run["run_attempt"] == 1 and (job := pick(jobs_of(gh, repo, run["id"], 1))):
            out.append(job_record(repo, run, job, "recent", "none"))
    return with_logs(gh, repo, out)


def rerun(gh: GitHub, repo: str) -> list[dict]:
    out: list[dict] = []
    ended = [*gh.runs(repo, max_pages=3, status="success"), *gh.runs(repo, status="failure")]
    again = distinct_first([r for r in ended if r["run_attempt"] > 1])
    # Approving a first-time contributor also counts as an attempt, one without any jobs. That only
    # happens to pull requests from forks, so look at those last.
    again.sort(key=lambda r: (r.get("head_repository") or {}).get("full_name") != repo)
    for run in again[:20]:
        if len(out) == RERUN:
            break
        job = pick(jobs_of(gh, repo, run["id"], 1))
        if job is None:
            continue
        final = [j for j in jobs_of(gh, repo, run["id"], run["run_attempt"]) if j["name"] == job["name"]]
        outcome = final[0]["conclusion"] if len(final) == 1 else "ambiguous"
        out.append(job_record(repo, run, job, "rerun", outcome or "none"))
    return with_logs(gh, repo, out)


def with_logs(gh: GitHub, repo: str, records: list[dict]) -> list[dict]:
    for record in records:
        log = gh.log_tail(repo, record["job_id"])
        record["has_log"] = log is not None
        (RAW / f"{record['job_id']}.log").write_text(log[0] if log else "", encoding="utf-8")
        record["annotations"] = [
            {k: a.get(k) for k in ("annotation_level", "title", "message", "path")}
            for a in gh.annotations(repo, record["job_id"])
        ]
    return records


def main() -> None:
    RAW.mkdir(exist_ok=True)
    token = find_token()
    repos = (HERE / "repos.txt").read_text().split()

    def work(task: tuple[Callable[[GitHub, str], list[dict]], str]) -> None:
        stratum, repo = task
        target = RAW / f"{repo.replace('/', '__')}.{stratum.__name__}.json"
        if target.exists():
            return
        gh = GitHub(token)
        try:
            records = stratum(gh, repo)
        except GitHubError as exc:
            print(f"{repo} {stratum.__name__}: skipped, {exc}", file=sys.stderr)
            return
        target.write_text(json.dumps(records, indent=1))
        print(f"{repo} {stratum.__name__}: {len(records)} jobs, {gh.rate_remaining} requests left")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(work, [(stratum, repo) for repo in repos for stratum in (recent, rerun)]))


if __name__ == "__main__":
    main()
