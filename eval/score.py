"""Score the rules against the provisional labels.

uv run python eval/score.py dev                 while writing rules
uv run python eval/score.py freeze              record the hashes of the rule files
uv run python eval/score.py heldout             refuses to run unless the files still match the freeze
uv run python eval/score.py heldout --excerpts  same, from the committed excerpts instead of full logs
add --reviewed to use your own labels where you have made them
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from math import sqrt

from baseline import predict
from review import HERE, provisional, read_jobs, read_labels, reviewed_path

from ci_triage.engine import WINDOW, JobInput, classify
from ci_triage.logs import near_failure, parse

FROZEN = ("engine.py", "rules.py", "logs.py", "sanitize.py")
OUTCOMES = ("infrastructure", "code", "unknown")
FREEZE = HERE / "freeze.json"


def hashes() -> dict[str, str]:
    source = HERE.parent / "src" / "ci_triage"
    return {name: hashlib.sha256((source / name).read_bytes()).hexdigest() for name in FROZEN}


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson interval for a proportion. Behaves sensibly at 0, at 1 and for small n."""
    if n == 0:
        return (0.0, 1.0)
    p, d = hits / n, 1 + z * z / n
    middle = (p + z * z / (2 * n)) / d
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, middle - half), min(1.0, middle + half))


def ratio(hits: int, n: int) -> dict:
    low, high = wilson(hits, n)
    return {"hits": hits, "n": n, "value": hits / n if n else None, "low": low, "high": high}


def metrics(rows: list[tuple[str, str]]) -> dict:
    """rows are (label, prediction)."""
    out: dict = {"confusion": {a: {b: 0 for b in OUTCOMES} for a in OUTCOMES}}
    for label, predicted in rows:
        out["confusion"][label][predicted] += 1
    for kind in ("infrastructure", "code"):
        right = sum(a == b == kind for a, b in rows)
        out[f"{kind}_precision"] = ratio(right, sum(b == kind for _, b in rows))
        out[f"{kind}_recall"] = ratio(right, sum(a == kind for a, _ in rows))
    out["code_called_infrastructure"] = ratio(
        sum(a == "code" and b == "infrastructure" for a, b in rows), sum(a == "code" for a, _ in rows)
    )
    out["unknown_rate"] = ratio(sum(b == "unknown" for _, b in rows), len(rows))
    return out


def repo_bootstrap(rows: list[tuple[str, str, str]], name: str, rounds: int = 2000) -> list[float] | None:
    """Percentile interval that resamples whole repositories, since jobs from one repository are alike."""
    by_repo: dict[str, list[tuple[str, str]]] = {}
    for repo, label, predicted in rows:
        by_repo.setdefault(repo, []).append((label, predicted))
    groups, rng, values = list(by_repo.values()), random.Random(0), []  # noqa: S311 - not for security
    for _ in range(rounds):
        sample = [pair for group in rng.choices(groups, k=len(groups)) for pair in group]
        if (value := metrics(sample)[name]["value"]) is not None:
            values.append(value)
    values.sort()
    return [values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]] if values else None


def show(title: str, result: dict) -> None:
    print(f"\n{title}\n  {'label / predicted':<20}" + "".join(f"{o:>16}" for o in OUTCOMES))
    for label in OUTCOMES:
        print(f"  {label:<20}" + "".join(f"{result['confusion'][label][o]:>16}" for o in OUTCOMES))
    for name, r in result.items():
        if name != "confusion":
            value = "n/a" if r["value"] is None else f"{r['value']:.3f}"
            print(f"  {name:<28}{value:>6}  ({r['hits']}/{r['n']}, 95% {r['low']:.3f} to {r['high']:.3f})")


def score(split: str, excerpts: bool, reviewed: bool, verbose: bool) -> dict:
    jobs, labels = read_jobs(split), provisional(split)
    if reviewed:
        labels |= read_labels(reviewed_path(split))
    rows, whole, window, rerun, mistakes, predictions = [], [], [], Counter(), [], {}
    for job in jobs:
        cached = HERE / "raw" / f"{job['job_id']}.log"
        text = "\n".join(job["excerpt"]) if excerpts else cached.read_text(encoding="utf-8")
        verdict = classify(
            JobInput.from_api(job["meta"] | {"name": job["job"]}, job["annotations"], text or None)
        )
        label = labels[job["job_id"]]["label"]
        rows.append((job["repo"], label, verdict.outcome))
        predictions[str(job["job_id"])] = [
            verdict.outcome,
            verdict.finding.rule_id if verdict.finding else None,
        ]
        notes, lines = [a["message"] for a in job["annotations"]], parse(text)
        whole.append((label, predict(notes + [line.text for line in lines])))
        window.append((label, predict(notes + [line.text for line in near_failure(lines, *WINDOW)])))
        if job["stratum"] == "rerun":
            rerun[f"label={label} rerun={job['rerun_outcome']}"] += 1
            rerun[f"verdict={verdict.outcome} rerun={job['rerun_outcome']}"] += 1
        if label != verdict.outcome:
            mistakes.append((job["job_id"], job["repo"], label, verdict))
    result = {
        "split": split,
        "input": "excerpts" if excerpts else "log tails",
        "labels": "provisional, partly reviewed" if reviewed else "provisional",
        "jobs": len(jobs),
        "repositories": len({j["repo"] for j in jobs}),
        "strata": dict(Counter(j["stratum"] for j in jobs)),
        "label_counts": dict(Counter(label for _, label, _ in rows)),
        "rules": metrics([(a, b) for _, a, b in rows]),
        "repo_bootstrap_95": {
            name: repo_bootstrap(rows, name)
            for name in ("infrastructure_precision", "infrastructure_recall", "code_called_infrastructure")
        },
        "baseline_whole_log": metrics(whole),
        "baseline_near_failure": metrics(window),
        "rerun_evidence": dict(sorted(rerun.items())),
        "hashes": hashes(),
        "predictions": predictions,
    }
    print(f"{split}: {len(jobs)} jobs, {result['repositories']} repositories, {result['label_counts']}")
    show("rules", result["rules"])
    print("  repository bootstrap 95%:", json.dumps(result["repo_bootstrap_95"]))
    show("keyword baseline, whole log tail", result["baseline_whole_log"])
    show("keyword baseline, near the failure only", result["baseline_near_failure"])
    print("\nre-run stratum")
    for key, n in result["rerun_evidence"].items():
        print(f"  {n:>3}  {key}")
    if verbose:
        print("\ndisagreements")
        for job_id, repo, label, v in mistakes:
            shown = f"{v.finding.rule_id}: {v.finding.evidence[:140]}" if v.finding else v.reason
            print(f"  {job_id} {repo} label={label} got={v.outcome} {shown}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("what", choices=("dev", "freeze", "heldout"))
    parser.add_argument("--excerpts", action="store_true")
    parser.add_argument("--reviewed", action="store_true")
    parser.add_argument("--verbose", action="store_true", help="list disagreements")
    parser.add_argument("--save", action="store_true", help="write eval/results/")
    args = parser.parse_args()
    if args.what == "freeze":
        FREEZE.write_text(json.dumps(hashes(), indent=2) + "\n")
        print("frozen", FREEZE)
        return
    if args.what == "heldout" and (not FREEZE.exists() or json.loads(FREEZE.read_text()) != hashes()):
        raise SystemExit("the rules do not match eval/freeze.json, so held-out numbers would not be held-out")
    result = score(args.what, args.excerpts, args.reviewed, args.verbose)
    if args.save:
        name = f"{args.what}{'-excerpts' if args.excerpts else ''}{'-reviewed' if args.reviewed else ''}.json"
        (HERE / "results").mkdir(exist_ok=True)
        (HERE / "results" / name).write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
