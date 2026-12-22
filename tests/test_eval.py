"""The committed dataset, labels and results must agree with each other and with the current rules."""

import json
import re
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).parent.parent / "eval"
sys.path.insert(0, str(EVAL))

import review  # noqa: E402
import score  # noqa: E402


@pytest.mark.parametrize("split", ["dev", "heldout"])
def test_saved_results_are_reproduced_from_the_committed_excerpts(split, capsys):
    saved = json.loads((EVAL / "results" / f"{split}-excerpts.json").read_text())
    assert json.loads(json.dumps(score.score(split, True, False, False))) == saved


@pytest.mark.parametrize("split", ["dev", "heldout"])
def test_every_job_has_exactly_one_valid_label(split):
    ids = [job["job_id"] for job in review.read_jobs(split)]
    labels = review.provisional(split)
    assert len(ids) == len(set(ids)) and set(ids) == set(labels)
    assert {row["label"] for row in labels.values()} <= set(score.OUTCOMES)


def test_rules_match_the_freeze():
    assert json.loads(score.FREEZE.read_text()) == score.hashes()


def test_no_repository_is_in_both_splits():
    dev, heldout = ({job["repo"] for job in review.read_jobs(split)} for split in ("dev", "heldout"))
    assert not dev & heldout


def test_dataset_holds_no_obvious_secret():
    text = "".join((EVAL / f"{split}.jsonl").read_text() for split in ("dev", "heldout"))
    assert not re.search(
        r"gh[pousr]_\w{16}|github_pat_\w{16}|(?:AKIA|ASIA)[A-Z0-9]{16}|PRIVATE KEY-----", text
    )


def test_wilson_interval_against_known_values():
    assert score.wilson(0, 0) == (0.0, 1.0)
    low, high = score.wilson(5, 10)
    assert (round(low, 3), round(high, 3)) == (0.237, 0.763)


def test_kappa():
    assert review.kappa([("code", "code"), ("unknown", "unknown")]) == 1
    assert (
        review.kappa([("code", "code"), ("code", "unknown"), ("unknown", "code"), ("unknown", "unknown")])
        == 0
    )


def test_review_hides_the_label_until_answered_and_resumes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(review, "reviewed_path", lambda split: tmp_path / "mine.tsv")
    first, second = review.read_jobs("dev")[:2]
    seen, answers = [], iter(["c", "because", "q"])

    def answer(prompt):
        seen.append(capsys.readouterr().out)
        return next(answers)

    monkeypatch.setattr("builtins.input", answer)
    review.review("dev")
    assert first["url"] in seen[0] and "provisional label was" not in seen[0]
    assert "provisional label was" in seen[2] and str(second["url"]) in seen[2]
    assert review.read_labels(tmp_path / "mine.tsv")[first["job_id"]]["label"] == "code"
