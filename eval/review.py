"""Check the provisional labels yourself.

Usage:
  uv run python eval/review.py heldout             label jobs one by one; quit with q and resume later
  uv run python eval/review.py heldout --summary   agreement between your labels and the provisional ones

The provisional label stays hidden until you have answered, so it cannot steer you. Answers go to
eval/labels/<split>.reviewed.tsv, and eval/score.py <split> --reviewed uses them.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

HERE = Path(__file__).parent
KEYS = {"i": "infrastructure", "c": "code", "u": "unknown"}


def read_labels(path: Path) -> dict[int, dict]:
    if not path.exists():
        return {}
    with path.open(newline="") as handle:
        return {int(row["job_id"]): row for row in csv.DictReader(handle, delimiter="\t")}


def provisional(split: str) -> dict[int, dict]:
    return read_labels(HERE / "labels" / f"{split}.tsv")


def reviewed_path(split: str) -> Path:
    return HERE / "labels" / f"{split}.reviewed.tsv"


def read_jobs(split: str) -> list[dict]:
    return [json.loads(line) for line in (HERE / f"{split}.jsonl").read_text().splitlines()]


def kappa(pairs: list[tuple[str, str]]) -> float:
    """Cohen's kappa: agreement beyond what the two label distributions would give by chance."""
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    chance = sum(
        (sum(a == k for a, _ in pairs) / n) * (sum(b == k for _, b in pairs) / n) for k in KEYS.values()
    )
    return 1.0 if chance == 1 else (observed - chance) / (1 - chance)


def summary(split: str) -> None:
    mine, theirs = read_labels(reviewed_path(split)), provisional(split)
    pairs = [(row["label"], theirs[job]["label"]) for job, row in mine.items() if job in theirs]
    if not pairs:
        print("nothing reviewed yet")
        return
    same = sum(a == b for a, b in pairs)
    print(f"reviewed {len(pairs)} of {len(theirs)}; agree on {same}; Cohen's kappa {kappa(pairs):.2f}")
    for job, row in mine.items():
        if job in theirs and row["label"] != theirs[job]["label"]:
            print(f"  {job}: you {row['label']}, provisional {theirs[job]['label']} ({theirs[job]['note']})")


def review(split: str) -> None:
    path = reviewed_path(split)
    done, theirs = read_labels(path), provisional(split)
    todo = [job for job in read_jobs(split) if job["job_id"] not in done]
    if not path.exists():
        path.write_text("job_id\tlabel\tnote\n")
    for index, job in enumerate(todo, 1):
        print(f"\n{'=' * 100}\n[{index}/{len(todo)}] {job['url']}\njob: {job['job']}")
        for note in job["annotations"]:
            print(f"  annotation ({note['annotation_level']}): {note['message']}")
        print("\n".join(f"  {line}" for line in job["excerpt"]) or "  (no log)")
        answer = ""
        while answer not in (*KEYS, "q"):
            answer = input("[i]nfrastructure  [c]ode  [u]nknown  [q]uit > ").strip().lower()
        if answer == "q":
            break
        reason = input("why (optional) > ").replace("\t", " ").strip()
        with path.open("a", newline="") as handle:
            csv.writer(handle, delimiter="\t", lineterminator="\n").writerow(
                [job["job_id"], KEYS[answer], reason]
            )
        old = theirs[job["job_id"]]
        print(f"provisional label was {old['label']}: {old['note']}")
    summary(split)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("split", choices=("dev", "heldout"))
    parser.add_argument("--summary", action="store_true")
    options = parser.parse_args()
    summary(options.split) if options.summary else review(options.split)
