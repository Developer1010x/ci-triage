import re

import pytest

from ci_triage.engine import JobInput, classify
from ci_triage.logs import parse
from ci_triage.rules import ALL_RULES

EXIT = "##[error]Process completed with exit code 1."


def judge(*lines, notes=(), conclusion="failure"):
    return classify(JobInput(conclusion=conclusion, annotations=tuple(notes), log="\n".join(lines) or None))


@pytest.mark.parametrize(
    ("line", "category"),
    [
        ("curl: (6) Could not resolve host: example.org", "dns"),
        ("curl: (28) Connection timed out after 300343 milliseconds", "network_timeout"),
        ("curl: (22) The requested URL returned error: 503", "server_error"),
        ("npm error code ECONNRESET", "network_connection"),
        ("Error response from daemon: toomanyrequests: You have reached your pull rate limit", "rate_limit"),
        ("tar: write error: No space left on device", "disk_full"),
        ("c++: fatal error: Killed signal terminated program cc1plus", "out_of_memory"),
        ("E: Unable to fetch some archives, maybe run apt-get update", "package_mirror"),
    ],
)
def test_infrastructure_at_the_point_of_failure(line, category):
    verdict = judge(line, EXIT)
    assert (verdict.outcome, verdict.category) == ("infrastructure", category)
    assert verdict.finding.evidence == line


@pytest.mark.parametrize(
    "message",
    [
        "The job was not acquired by Runner of type hosted even after multiple attempts",
        "The hosted runner lost communication with the server. Anything in your workflow ...",
        "The runner has received a shutdown signal. This can happen when the runner service is stopped",
        "Failed to download archive 'https://codeload.github.com/a/b/tar.gz/c' after 3 attempts.",
    ],
)
def test_the_runner_speaking_about_itself_is_decisive(message):
    verdict = judge(notes=[message])
    assert (verdict.outcome, verdict.confidence, verdict.retry) == ("infrastructure", "high", "yes")


@pytest.mark.parametrize(
    "line",
    [
        "FAILED tests/test_a.py::test_x - assert 1 == 2",
        "--- FAIL: TestThing (0.00s)",
        "src/main.rs:3:5: error: expected `;`",
        "error[E0308]: mismatched types",
        "src/a.ts(3,5): error TS2322: Type 'x' is not assignable",
        "ModuleNotFoundError: No module named 'x'",
    ],
)
def test_code_failures(line):
    assert judge(line, EXIT).outcome == "code"


def test_a_failing_test_that_mentions_the_network_is_not_called_infrastructure():
    verdict = judge("FAILED test_http.py::test_retry - got 503 Service Unavailable", "read timed out", EXIT)
    assert verdict.outcome != "infrastructure"


def test_a_retried_error_far_from_the_failure_is_only_a_hint():
    verdict = judge("curl: (56) Connection reset by peer", *["building"] * 40, EXIT)
    assert (verdict.outcome, verdict.category) == ("unknown", "distant_hint")


def test_localhost_is_not_infrastructure():
    assert judge("dial tcp 127.0.0.1:8080: i/o timeout", EXIT).outcome == "unknown"
    assert judge("connection timed out: http://localhost:3000/", EXIT).outcome == "unknown"


def test_private_addresses_are_the_jobs_own_servers():
    assert judge("dial tcp 10.96.0.1:443: i/o timeout", EXIT).outcome == "unknown"
    assert judge("dial tcp 140.82.112.3:443: i/o timeout", EXIT).outcome == "infrastructure"


def test_echoed_script_is_not_evidence():
    verdict = judge(
        "##[group]Run ./check.sh", 'grep "503 Service Unavailable" log', "shell: bash", "##[endgroup]", EXIT
    )
    assert verdict.outcome == "unknown"


def test_numbers_that_look_like_statuses_are_ignored():
    assert judge("compiled 503 files in 502 ms, 429 cached", EXIT).outcome == "unknown"


def test_unknown_when_there_is_nothing_to_go_on():
    assert judge(EXIT).outcome == "unknown"
    assert classify(JobInput()).category == "no_evidence"


def test_cancelled_is_infrastructure_but_never_retried():
    for verdict in (judge(conclusion="cancelled"), judge(notes=["The operation was canceled."])):
        assert (verdict.outcome, verdict.category, verdict.retry) == ("infrastructure", "cancelled", "no")


def test_a_time_limit_is_not_mistaken_for_a_cancellation():
    limit = "The job running on runner X has exceeded the maximum execution time of 60 minutes."
    for conclusion in ("failure", "cancelled"):
        verdict = judge("##[error]The operation was canceled.", notes=[limit], conclusion=conclusion)
        assert (verdict.outcome, verdict.category) == ("unknown", "time_limit")
    stalled = judge("read timed out", "##[error]The action 'x' has timed out after 5 minutes.")
    assert stalled.outcome == "infrastructure"


def test_truncated_logs_do_not_report_line_numbers():
    log = f"error[E0308]: mismatched types\n{EXIT}"
    assert classify(JobInput(log=log)).finding.line == 1
    assert classify(JobInput(log=log, log_is_cut=True)).finding.line is None


def test_verdicts_are_deterministic():
    log = f"read timed out\nerror: 503 Service Unavailable\n{EXIT}"
    assert len({classify(JobInput(log=log)) for _ in range(5)}) == 1


def test_timestamps_are_stripped():
    assert parse("\ufeff2026-01-01T00:00:00.1234567Z hello")[0].text == "hello"


def test_rule_ids_are_unique_and_well_formed():
    ids = [rule.id for rule in ALL_RULES]
    assert len(ids) == len(set(ids))
    prefix = {"infrastructure": "INFRA-", "code": "CODE-", "unknown": "TIME-"}
    for rule in ALL_RULES:
        assert re.fullmatch(re.escape(prefix[rule.outcome]) + "[A-Z0-9-]+", rule.id)
        assert all(n == n.lower() for n in rule.needles)
