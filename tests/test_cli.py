import json

import pytest

from ci_triage import cli
from tests.conftest import TOKEN, UNASSIGNED

CODE_LOG = b"FAILED tests/test_a.py::test_x - assert 1 == 2\n##[error]Process completed with exit code 1.\n"


def posts(server):
    return [r for r in server.requests if r[0] == "POST"]


def test_motivating_case_and_dry_run_by_default(triage, add_run, server, capsys):
    add_run([(1, "macos", "failure", UNASSIGNED, None)])
    assert triage("run", "o/r", 7) == 0
    out = capsys.readouterr().out
    assert "INFRASTRUCTURE" in out and "INFRA-RUNNER-UNASSIGNED" in out and UNASSIGNED in out
    assert "re-run recommended" in out and "dry run: nothing was changed" in out
    assert posts(server) == []


def test_rerun_flag_posts_once_and_only_to_the_failed_jobs_endpoint(triage, add_run, server, capsys):
    add_run([(1, "macos", "failure", UNASSIGNED, None)])
    assert triage("run", "o/r", 7, "--rerun") == 0
    assert [p[1] for p in posts(server)] == ["/repos/o/r/actions/runs/7/rerun-failed-jobs"]


@pytest.mark.parametrize(("attempt", "cap"), [(2, 2), (5, 5), (9, 5)])
def test_attempt_cap_blocks_the_rerun(triage, add_run, server, capsys, attempt, cap):
    add_run([(1, "macos", "failure", UNASSIGNED, None)], attempt=attempt)
    triage("run", "o/r", 7, "--rerun", "--max-attempts", cap)
    assert "attempt cap reached" in capsys.readouterr().out
    assert posts(server) == []


def test_cap_above_the_hard_limit_is_refused(triage):
    with pytest.raises(SystemExit):
        triage("run", "o/r", 7, "--rerun", "--max-attempts", 6)


def test_one_code_failure_blocks_the_rerun(triage, add_run, server, capsys):
    add_run([(1, "macos", "failure", UNASSIGNED, None), (2, "linux", "failure", None, CODE_LOG)])
    triage("run", "o/r", 7, "--rerun")
    assert "1 of 2 failed jobs judged code" in capsys.readouterr().out
    assert posts(server) == []


def test_unread_jobs_block_the_rerun(triage, add_run, server, capsys, monkeypatch):
    monkeypatch.setattr(cli, "MAX_JOBS", 1)
    add_run([(1, "a", "failure", UNASSIGNED, None), (2, "b", "failure", None, CODE_LOG)])
    triage("run", "o/r", 7, "--rerun")
    assert "1 more failed jobs were not read" in capsys.readouterr().out
    assert posts(server) == []


def test_rerun_refuses_an_older_attempt(triage, add_run, server, capsys):
    add_run([(1, "macos", "failure", UNASSIGNED, None)], attempt=3)
    assert triage("run", "o/r", 7, "--rerun", "--attempt", 1) == 2
    assert posts(server) == []


def test_token_is_never_printed_and_never_sent_to_log_storage(triage, add_run, server, capsys):
    add_run([(1, "linux", "failure", None, CODE_LOG)])
    for fmt in ("text", "json", "markdown"):
        triage("run", "o/r", 7, "--format", fmt)
    triage("run", "o/missing", 7)
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err
    assert "HTTP 404" in captured.err
    blob = [r for r in server.requests if r[1].startswith("/blob/")]
    api = [r for r in server.requests if not r[1].startswith("/blob/")]
    assert blob and all(r[2] is None for r in blob)
    assert all(r[2] == f"Bearer {TOKEN}" for r in api)


def test_cancelled_jobs_are_ignored_beside_a_real_failure(triage, add_run, capsys):
    add_run([(1, "a", "cancelled", "The operation was canceled.", None), (2, "b", "failure", None, CODE_LOG)])
    triage("run", "o/r", 7, "--format", "json")
    assert [j["job"] for j in json.loads(capsys.readouterr().out)["jobs"]] == ["b"]


def test_report_counts_shares(triage, add_run, capsys):
    add_run([(1, "a", "failure", UNASSIGNED, None), (2, "b", "failure", None, CODE_LOG)])
    triage("report", "o/r", "--format", "json")
    payload = json.loads(capsys.readouterr().out)
    assert payload["failed_jobs"] == 2
    assert {r["cause"]: r["share"] for r in payload["outcomes"]} == {"infrastructure": 0.5, "code": 0.5}
    for fmt in ("text", "markdown"):
        assert triage("report", "o/r", "--format", fmt) == 0
        assert "50.0%" in capsys.readouterr().out


def test_log_command_is_offline(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "GitHub", lambda token: pytest.fail("no network expected"))
    path = tmp_path / "job.log"
    path.write_bytes(CODE_LOG)
    assert cli.main(["log", str(path)]) == 0
    out = capsys.readouterr().out
    assert "CODE-TEST" in out and "log line 1" in out
    assert cli.main(["log", str(tmp_path / "absent")]) == 2


@pytest.mark.parametrize("repo", ["../..", "o/r/x", "o/r?x=1", "o", "https://github.com/o/r", "o/.."])
def test_repo_argument_cannot_change_the_path(repo):
    with pytest.raises(SystemExit):
        cli.main(["run", repo, "7"])


def test_double_dash_keeps_values_from_becoming_options(triage, add_run, server):
    add_run([(1, "macos", "failure", UNASSIGNED, None)])
    assert triage("run", "--format", "markdown", "--max-attempts", 2, "--", "o/r", 7) == 0
    with pytest.raises(SystemExit):
        triage("run", "--format", "markdown", "--", "o/r", "--rerun")
    assert posts(server) == []


def test_only_the_tail_of_a_long_log_is_fetched(server):
    from ci_triage.github import GitHub

    server.logs[7] = b"start\n" + b"x" * 5000 + b"\nthe end"
    assert GitHub(None, api=server.api).log_tail("o/r", 7, keep=100) == ("x" * 92 + "\nthe end", True)
    assert GitHub(None, api=server.api).log_tail("o/r", 8) is None
