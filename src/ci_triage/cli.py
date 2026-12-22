"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ci_triage import render
from ci_triage.engine import JobInput, Verdict, classify
from ci_triage.github import MAX_LOG_TAIL, GitHub, GitHubError, check_repo, find_token
from ci_triage.rerun import DEFAULT_MAX_ATTEMPTS, HARD_MAX_ATTEMPTS, plan
from ci_triage.sanitize import evidence

FAILED = ("failure", "timed_out", "cancelled")
MAX_JOBS = 50


def repo_arg(value: str) -> str:
    try:
        return check_repo(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def bounded(low: int, high: int):
    def parse(value: str) -> int:
        if not value.isdigit() or not low <= int(value) <= high:
            raise argparse.ArgumentTypeError(f"expected a number from {low} to {high}")
        return int(value)

    return parse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="triage",
        description="Did this GitHub Actions job fail because of the code or the infrastructure?",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.add_argument("--format", choices=("text", "json", "markdown"), default="text")
        return sub

    run = command("run", "Triage every failed job of a workflow run.")
    run.add_argument("repo", type=repo_arg, metavar="owner/repo")
    run.add_argument("run_id", type=bounded(1, 10**15), metavar="run-id")
    run.add_argument("--attempt", type=bounded(1, 1000), help="judge this attempt instead of the latest")
    run.add_argument(
        "--rerun",
        action="store_true",
        help="actually re-run the failed jobs when recommended (default: only say so)",
    )
    run.add_argument(
        "--max-attempts",
        type=bounded(1, HARD_MAX_ATTEMPTS),
        default=DEFAULT_MAX_ATTEMPTS,
        help=f"never re-run at or beyond this attempt number (default {DEFAULT_MAX_ATTEMPTS})",
    )

    log = command("log", "Triage a job log saved to a file, offline.")
    log.add_argument("file", type=Path)

    report = command("report", "Share of recent failures by cause.")
    report.add_argument("repo", type=repo_arg, metavar="owner/repo")
    report.add_argument("--limit", type=bounded(1, 100), default=20, help="failed runs to read (default 20)")
    return parser


def failed_jobs(gh: GitHub, repo: str, run: dict, attempt: int) -> tuple[list[tuple[str, Verdict]], int]:
    """A verdict for each failed job, and how many jobs beyond MAX_JOBS were not read.

    Cancelled jobs count only when nothing in the run failed outright.
    """
    jobs = [j for j in gh.jobs(repo, run["id"], attempt) if j.get("conclusion") in FAILED]
    hard = [j for j in jobs if j["conclusion"] != "cancelled"]
    chosen, out = hard or jobs, []
    for job in chosen[:MAX_JOBS]:
        annotations = gh.annotations(repo, job["id"])
        log = gh.log_tail(repo, job["id"])
        text, cut = log if log else (None, False)
        out.append(
            (evidence(job.get("name") or "job"), classify(JobInput.from_api(job, annotations, text, cut)))
        )
    return out, max(0, len(chosen) - MAX_JOBS)


def cmd_run(args: argparse.Namespace, gh: GitHub) -> int:
    run = gh.run(args.repo, args.run_id)
    latest = run["run_attempt"]
    if args.attempt and args.attempt > latest:
        raise GitHubError(f"run {args.run_id} has only {latest} attempts")
    if args.rerun and args.attempt and args.attempt != latest:
        raise GitHubError(
            "--rerun acts on the latest attempt, so it cannot be combined with an older --attempt"
        )
    rows, unread = failed_jobs(gh, args.repo, run, args.attempt or latest)
    decision = plan(run, [v for _, v in rows], args.max_attempts, unread)
    performed = bool(args.rerun and decision.recommended)
    if performed:
        gh.rerun_failed_jobs(args.repo, args.run_id)

    if args.format == "json":
        jobs = [{"job": name} | verdict.as_dict() for name, verdict in rows]
        rerun = decision.as_dict() | {"performed": performed}
        print(render.to_json({"repo": args.repo, "run_id": args.run_id, "jobs": jobs, "rerun": rerun}))
    elif args.format == "markdown":
        print(render.job_markdown(rows, decision))
        if performed:
            print("A re-run of the failed jobs was started.")
    else:
        for name, verdict in rows:
            print(render.job_text(name, verdict) + "\n")
        print(render.plan_text(decision))
        if performed:
            print("started a re-run of the failed jobs")
        elif decision.recommended:
            print("dry run: nothing was changed; pass --rerun to do it")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    with args.file.open("rb") as handle:
        size = handle.seek(0, 2)
        handle.seek(max(0, size - MAX_LOG_TAIL))
        raw = handle.read(MAX_LOG_TAIL).decode("utf-8", "replace")
    verdict = classify(JobInput(log=raw, log_is_cut=size > MAX_LOG_TAIL))
    name = evidence(args.file.name)
    if args.format == "json":
        print(render.to_json({"job": name} | verdict.as_dict()))
    elif args.format == "markdown":
        print(render.job_markdown([(name, verdict)], None))
    else:
        print(render.job_text(name, verdict))
    return 0


def cmd_report(args: argparse.Namespace, gh: GitHub) -> int:
    runs, verdicts = 0, []
    for run in gh.runs(args.repo, status="failure"):
        if runs == args.limit:
            break
        runs += 1
        verdicts += [v for _, v in failed_jobs(gh, args.repo, run, run["run_attempt"])[0]]
    payload = render.report_payload(args.repo, runs, verdicts)
    show = {"json": render.to_json, "markdown": render.report_markdown, "text": render.report_text}
    print(show[args.format](payload))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "log":
            return cmd_log(args)
        gh = GitHub(find_token())
        return cmd_run(args, gh) if args.command == "run" else cmd_report(args, gh)
    except (GitHubError, OSError) as exc:
        print(f"triage: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
