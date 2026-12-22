"""The log belongs to whoever opened the pull request. These tests play that person."""

import json
import time

import pytest

from ci_triage import render
from ci_triage.engine import JobInput, classify
from ci_triage.github import _read_tail, find_token
from ci_triage.logs import parse
from ci_triage.redact import redact
from ci_triage.rules import ALL_RULES
from ci_triage.sanitize import MAX_EVIDENCE, MAX_LINE, clean, evidence, for_markdown, for_terminal


def verdict_for(line):
    return classify(JobInput(log=f"{line}\n##[error]Process completed with exit code 1."))


def test_ansi_and_control_characters_are_removed():
    dirty = "\x1b[31mred\x1b[0m\x1b]8;;http://evil\x07link\x1b]8;;\x07\x1b[2J\x00\x08\x9b\u202e\u200b\u2028end\ud800"
    assert clean(dirty) == "redlinkend"


def test_carriage_return_cannot_hide_text():
    assert "\r" not in clean("real error\rall good   ")


HOSTILE = [
    "a" * 200_000,
    "\x1b[" + "0" * 200_000,
    "\x1b]" * 100_000,
    "error: " * 40_000,
    "passed " * 20_000 + "1 failed ",
    "1 failed " * 20_000,
    "FAILED " + " " * 200_000,
    "=" * 200_000 + " 1 fail",
    "status code " * 20_000 + "50",
    "rate limit " * 20_000 + "429 500 502 503",
    "Tests: " * 30_000 + "fail",
    ("a." * 100_000) + "@" + ("a." * 100_000),
    "eyJ" + "a" * 200_000,
    "password=" * 20_000,
    "://" + "a:" * 100_000,
    "label changelog missing " * 10_000,
    "a:1:" * 50_000 + "error",
]


@pytest.mark.parametrize("text", HOSTILE, ids=lambda t: repr(t[:14]))
def test_hostile_lines_are_processed_quickly(text):
    started = time.process_time()
    verdict_for(text)
    evidence(text)
    for rule in ALL_RULES:
        rule.matches(text[:MAX_LINE], text[:MAX_LINE].lower())
        if rule.pattern:  # skip the substring check too, so every pattern really runs
            rule.pattern.search(text[:MAX_LINE])
    assert time.process_time() - started < 1.0


def test_many_lines_are_processed_quickly():
    log = "\n".join(["2026-01-01T00:00:00.0000000Z ##[error]503 Service Unavailable 1 failed"] * 200_000)
    started = time.process_time()
    parse(log)
    classify(JobInput(log=log))
    assert time.process_time() - started < 30


def test_the_tail_reader_keeps_memory_bounded():
    class Stream:
        def __init__(self, size):
            self.left = size

        def read(self, n):
            n = min(n, self.left)
            self.left -= n
            return b"x" * n

    data, total = _read_tail(Stream(10_000_000), keep=1000)
    assert len(data) == 1000 and total == 10_000_000


def test_workflow_commands_cannot_reach_the_runner(capsys):
    for attack in ("::add-mask::x", "  ::error::boo", "x ##[add-mask]y", "::stop-commands::tok"):
        shown = for_terminal(attack)
        assert not shown.lstrip().startswith("::") and "##[" not in shown
    verdict = verdict_for("FAILED x ##[set-output name=a]b\r\n::set-env name=PATH::/evil")
    text = render.job_text("::error::job ##[debug]", verdict)
    assert all(not line.lstrip().startswith("::") for line in text.splitlines())
    assert "##[" not in text


def test_json_output_hides_commands_from_the_runner_but_not_from_a_parser():
    payload = {"evidence": "x ##[add-mask]y"}
    dumped = render.to_json(payload)
    assert "##[" not in dumped
    assert json.loads(dumped) == payload


@pytest.mark.parametrize(
    "attack",
    [
        "</code><script>alert(1)</script>",
        "`` ` `` | new | cell |",
        "[click](https://evil.example)",
        "![x](https://evil.example/p.png)",
        "@octocat fixes #1",
        "\n# heading\n| a | b |",
        "<!-- hidden",
    ],
)
def test_markdown_cannot_escape_the_table_cell(attack):
    shown = for_markdown(attack)
    inner = shown.removeprefix("<code>").removesuffix("</code>")
    assert not set(inner) - set("&#;") - {c for c in inner if c.isalnum() or c == " "}
    row = render.job_markdown([(attack, verdict_for("FAILED " + attack.replace("\n", " ")))], None)
    assert len([line for line in row.splitlines() if line.startswith("|")]) == 3


def test_secrets_and_addresses_are_redacted():
    text = " ".join(
        [
            "ghp_" + "a" * 36,
            "github_pat_" + "b" * 40,
            "AKIA" + "C" * 16,
            "Authorization: Bearer abcdef123456",
            "https://user:hunter22@host/x",
            "password=hunter22",
            "https://blob/x?sig=abc%2Fdef123",
            "someone@example.com",
            "upload --token zz-hidden1 --force",
        ]
    )
    out = redact(text)
    for leaked in ("aaaa", "bbbb", "CCCC", "abcdef123456", "hunter22", "def123", "someone", "hidden1"):
        assert leaked not in out
    assert redact("actions/checkout@v7.0.1") == "actions/checkout@v7.0.1"


def test_evidence_is_short():
    assert len(evidence("x" * 5000)) == MAX_EVIDENCE


def test_token_lookup_prefers_the_environment(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "")
    monkeypatch.setenv("GITHUB_TOKEN", " tok ")
    assert find_token() == "tok"
