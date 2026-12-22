"""The rules. Each has a stable id; ids are never reused for a different meaning.

A rule matches one line. `needles` are lowercase substrings, and one of them must be present before the
optional regular expression runs. That keeps the common case to a substring search, and every pattern
uses bounded repeats so that a hostile line cannot make it backtrack for long.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

INFRA, CODE = "infrastructure", "code"

# Loopback, private ranges, unix sockets and cluster-internal names: servers the job started itself.
_LOCAL = re.compile(
    r"localhost|\b0\.0\.0\.0\b|\[?::1\]?[:/ ]|\b(?:127|10)\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|"
    r"\b(?:192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b|\.svc\b|unix:|\.sock\b"
)


@dataclass(frozen=True)
class Rule:
    id: str
    outcome: str
    category: str
    needles: tuple[str, ...]
    pattern: re.Pattern[str] | None = None
    retry: str = "no"  # yes: transient; maybe: may recur; no: a re-run is not the answer
    remote: bool = False  # only meaningful about another machine; ignored when the line names a local one
    weak: bool = False  # a generic message that adds nothing next to a more specific one

    def matches(self, text: str, lowered: str) -> bool:
        if not any(n in lowered for n in self.needles):
            return False
        if self.remote and _LOCAL.search(lowered):
            return False
        return self.pattern is None or self.pattern.search(text) is not None


def _any(*parts: str, case: bool = False) -> re.Pattern[str]:
    return re.compile("|".join(parts), 0 if case else re.IGNORECASE)


# Said by the runner about itself, so these outrank anything a program printed.
PLATFORM_RULES = (
    Rule(
        "INFRA-RUNNER-UNASSIGNED",
        INFRA,
        "runner_unassigned",
        ("was not acquired by runner", "no hosted runner available"),
        retry="yes",
    ),
    Rule(
        "INFRA-RUNNER-LOST",
        INFRA,
        "runner_lost",
        (
            "lost communication with the server",
            "the runner has received a shutdown signal",
            "the hosted runner encountered an error while running your job",
            "github actions has encountered an internal error when running your job",
        ),
        retry="yes",
    ),
    Rule(
        "INFRA-BILLING",
        INFRA,
        "billing",
        ("recent account payments have failed", "spending limit needs to be increased"),
    ),
    Rule(
        "INFRA-ACTION-DOWNLOAD",
        INFRA,
        "action_download",
        ("failed to download archive", "failed to download action", "failed to resolve action download info"),
        retry="yes",
    ),
    Rule(
        "INFRA-CANCELLED",
        INFRA,
        "cancelled",
        (
            "the run was canceled by",
            "the operation was canceled.",
            "canceling since a higher priority waiting request",
            "canceling since a deadlock",
        ),
    ),
)

INFRA_RULES = (
    Rule(
        "INFRA-DISK-FULL",
        INFRA,
        "disk_full",
        (
            "no space left on device",
            "enospc",
            "not enough space on the disk",
            "you are running out of disk space",
        ),
        retry="maybe",
    ),
    Rule(
        "INFRA-OOM",
        INFRA,
        "out_of_memory",
        (
            "out of memory: killed process",
            "oom-kill",
            "oomkilled",
            "killed signal terminated program",
            "process completed with exit code 137",
            "cannot allocate memory",
        ),
        retry="maybe",
    ),
    Rule(
        "INFRA-RATE-LIMIT",
        INFRA,
        "rate_limit",
        ("rate limit", "rate-limit", "ratelimit", "too many requests", "toomanyrequests", "429"),
        _any(
            r"rate limit (?:was |has been |is |already )?(?:exceeded|reached|hit)",
            r"exceeded (?:a |the |your )?(?:\w{1,20} )?rate limit",
            r"rate-?limited",
            r"too ?many ?requests",
            r"(?:http|status|error|code|returned)\W{0,5}(?:code\W{0,3})?429\b",
        ),
        retry="yes",
        remote=True,
    ),
    Rule(
        "INFRA-HTTP-5XX",
        INFRA,
        "server_error",
        (
            "500",
            "502",
            "503",
            "504",
            "520",
            "522",
            "524",
            "bad gateway",
            "service unavailable",
            "gateway time",
            "no server is currently available",
            "httperror: server error",
        ),
        _any(
            r"\b50[234] (?:bad gateway|service (?:temporarily )?unavailable|gateway time-?out)",
            r"\b500 internal server error",
            r"(?:http(?:/[\d.]{1,3})?|status(?: ?code)?|returned error|error code|response code|httperror|"
            r"http error|http response|"
            r"unexpected response)\W{0,5}(?:is |was )?(?:50[0234]|52[0-4])\b",
            r"\b(?:error|failed|request|response)\b[^()]{0,60}\((?:http )?50[0234]\)",
            r"\b(?:bad gateway|service unavailable|gateway time-?out)\b",
            r"no server is currently available to service your request",
            r"httperror: server error",
        ),
        retry="yes",
        remote=True,
    ),
    Rule(
        "INFRA-DNS",
        INFRA,
        "dns",
        (
            "could not resolve host",
            "temporary failure in name resolution",
            "temporary failure resolving",
            "eai_again",
            "getaddrinfo enotfound",
            "the remote name could not be resolved",
            "failed to lookup address information",
        ),
        retry="yes",
        remote=True,
    ),
    Rule(
        "INFRA-NET-TIMEOUT",
        INFRA,
        "network_timeout",
        (
            "tls handshake timeout",
            "connection timed out",
            "connection timeout",
            "connect timeout",
            "read timed out",
            "read timeout",
            "request timed out",
            "etimedout",
            "i/o timeout",
            "operation timed out",
            "operation too slow",
            "ssl connection timeout",
            "client.timeout exceeded while awaiting headers",
            "request canceled while waiting for connection",
        ),
        retry="yes",
        remote=True,
    ),
    Rule(
        "INFRA-NET-CONNECTION",
        INFRA,
        "network_connection",
        (
            "connection reset by peer",
            "econnreset",
            "socket hang up",
            "connection was reset",
            "connection was closed unexpectedly",
            "the remote end hung up unexpectedly",
            "failed to connect to",
            "unexpected disconnect while reading sideband packet",
            "ssl_error_syscall",
            "remote end closed connection without response",
            "network is unreachable",
            "rpc failed; curl",
            "early eof",
        ),
        _any(
            r"connection reset|econnreset|socket hang up|connection was (?:reset|closed)",
            r"hung up unexpectedly",
            r"failed to connect to \S{1,200} port \d",
            r"sideband packet|ssl_error_syscall|remote end closed connection|network is unreachable",
            r"rpc failed; curl|early eof",
        ),
        retry="yes",
        remote=True,
    ),
    Rule(
        "INFRA-PACKAGE-MIRROR",
        INFRA,
        "package_mirror",
        (
            "unable to fetch some archives",
            "hash sum mismatch",
            "mirror sync in progress",
            "e: failed to fetch http",
        ),
        retry="yes",
    ),
)

CODE_RULES = (
    Rule(
        "CODE-TEST",
        CODE,
        "test_failure",
        ("fail", "assert"),
        _any(
            r"^FAILED \S|^FAIL(?:$|[\s:!])|^\s{0,8}--- FAIL",
            r"^=+ .{0,80}\b\d{1,6} failed\b",
            r"\bTests?:? .{0,40}\b[1-9]\d{0,5} (?:failed|failures?)\b",
            r"\b[1-9]\d{0,5} (?:tests?|specs?|examples?)(?:\(s\))? failed",
            r"\b[1-9]\d{0,5} failed\b.{0,40}\bpassed\b|\bpassed\b.{0,40}\b[1-9]\d{0,5} failed\b",
            r"\b[1-9]\d{0,5} Failed \||\bFAILED [1-9]|^\s{0,8}[1-9]\d{0,5} failed$",
            r"[Ff]ailures?[:=] ?[1-9]|(?<!/ )\b[1-9]\d{0,5} failures?(?:,|$)",
            r"^test result: FAILED|\btest failed, to rerun|^Tests Failed$|^Failure/Error: ",
            r"[Tt]he following tests (?:FAILED|failed)|\bThere (?:were|are) (?:failing tests|test failures)",
            r"^Failed test groups:|Number of failed tests: [1-9]|Failed tests?:",
            r"Failed to execute goal .{0,200}(?:surefire|failsafe)",
            r"\bAssertionError\b|\bassertion .{0,80}failed|[Aa]ssert(?:ion)? ?[Ff]ail",
            case=True,
        ),
    ),
    Rule(
        "CODE-COMPILE",
        CODE,
        "build_error",
        ("error", "undefined", "compilation fail", "cannot find symbol", "could not compile"),
        _any(
            r"\berror\[E\d{4}\]|\berror (?:TS\d{3,5}|CS\d{4}|C\d{4})\b|\bfatal error: (?!Killed)",
            r"^\S{1,200}:\d{1,6}(?::\d{1,5})?: (?:fatal )?(?:error|undefined)",
            r"^\S{1,200}\(\d{1,6},\d{1,5}\): error",
            r"undefined reference to|undefined: \w|could not compile `|cannot find symbol",
            r"COMPILATION ERROR|[Cc]ompilation failed|Compilation failure|metadata-generation-failed",
            r"^(?:\[ERROR\] )?(?:Found )?[1-9]\d{0,5} errors? (?:found|generated)",
            r"^Found [1-9]\d{0,5} errors?$",
            r"\b(?:Syntax|Type|Name|Reference|Attribute|Import)Error\b",
            case=True,
        ),
    ),
    Rule(
        "CODE-LINT",
        CODE,
        "lint",
        (
            "would reformat",
            "would be reformatted",
            "files were modified by this hook",
            "code style issues",
            "problems (",
            "problem (",
            "clippy",
            "needs update",
            "formatting",
            "not formatted",
            "introduced by this pr",
            "issues found",
            "vulnerabilities found",
            "lint failed",
            "out of date",
            "commit your",
            "autogenerated files",
        ),
        _any(
            r"would (?:be )?reformat|files were modified by this hook|code style issues|not formatted",
            r"\bproblems? \([1-9]\d{0,5} errors?|clippy::|: needs update",
            r"(?:incorrect|bad|check|fix) formatting|introduced by this pr|lint failed",
            r"^(?:##\[error\])?issues found$|\b[1-9]\d{0,5} vulnerabilities found",
            r"out of date, please run|commit your .{0,40}changes|modifies autogenerated files",
        ),
    ),
    Rule(
        "CODE-MISSING",
        CODE,
        "missing_dependency",
        (
            "modulenotfounderror",
            "command not found",
            "cannot find module",
            "no required module provides package",
            "no matching distribution found",
            "could not find a version that satisfies",
            "err_require_esm",
            "eresolve",
            "err_pnpm_outdated_lockfile",
            "frozen-lockfile",
            "unable to locate package",
        ),
    ),
    Rule(
        "CODE-WORKFLOW",
        CODE,
        "workflow_config",
        (
            "unable to resolve action",
            "can't find 'action.yml'",
            "input required and not supplied",
            "unrecognized named-value",
            "resource not accessible by integration",
            "is not allowed to be used in",
        ),
    ),
    Rule(
        "CODE-PR-POLICY",
        CODE,
        "policy_check",
        ("label", "cannot be merged", "changelog", "sign-off", "signed-off-by", "title", "release-notes"),
        _any(
            r"label error\. requires|cannot be merged because",
            r"(?:missing|requires?|needs?|add) (?:an? |the )?(?:\w{1,20} )?"
            r"(?:label|changelog|sign-?off|signed-off-by)",
            r"(?:invalid|bad|check|fix|update) (?:the )?(?:pr|pull request) title",
            r"(?:release-notes|changelog) .{0,40}(?:empty|not found|missing)",
        ),
    ),
    Rule(
        "CODE-DEPENDENCY-UPDATE",
        CODE,
        "dependency_update",
        (
            "dependency_file_not_",
            "security_update_not_possible",
            "all_versions_ignored",
            "private_source_authentication_failure",
        ),
        _any(r"^\| "),
    ),
    Rule(
        "CODE-REQUEST-REJECTED",
        CODE,
        "request_rejected",
        ("http 4", "error: 40", "unauthorized!"),
        _any(r"\bhttp 4(?:0[134]|22)\b|returned error: 40[134]\b|unauthorized!"),
        weak=True,
    ),
    Rule(
        "CODE-FILE-MISSING",
        CODE,
        "missing_file",
        ("enoent: no such file", "cannot stat '", ": no such file or directory"),
        weak=True,
    ),
    Rule(
        "CODE-CRASH",
        CODE,
        "crash",
        (
            "segmentation fault",
            "abort trap",
            "panic:",
            "panicked at",
            "exit code 134",
            "exit code 139",
            "traceback",
            "nullpointerexception",
        ),
        _any(
            r"segmentation fault|abort trap|^panic: |panicked at|exit code 13[49]\b",
            r"^traceback \(most recent call last\)|java\.lang\.nullpointerexception",
        ),
        weak=True,
    ),
    Rule(
        "CODE-BUILD-TOOL",
        CODE,
        "build_error",
        (
            "make: ***",
            "make[",
            "scons: ***",
            "build failure",
            "build failed",
            "ninja: build stopped",
            "failed to execute goal",
            "extconf failed",
            "an error occurred while installing",
        ),
        _any(
            r"make(?:\[\d{1,3}\])?: \*\*\* |scons: \*\*\* |ninja: build stopped",
            r"build failure|build failed|failed to execute goal|extconf failed",
            r"an error occurred while installing \S{1,80} \(",
        ),
        weak=True,
    ),
)

# A time limit was hit. That alone cannot tell a hung test from a slow download, so it decides nothing.
TIME_LIMIT = Rule(
    "TIME-LIMIT",
    "unknown",
    "time_limit",
    ("has exceeded the maximum execution time", "has timed out after"),
)

ALL_RULES = PLATFORM_RULES + INFRA_RULES + CODE_RULES + (TIME_LIMIT,)
