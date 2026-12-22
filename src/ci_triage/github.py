"""A small GitHub REST client on the standard library.

It can make exactly one kind of write: re-running the failed jobs of a run. Everything else is GET.
The token is sent only to the API host. Log downloads redirect to blob storage, and that second
request is made without the Authorization header.
"""

from __future__ import annotations

import gzip
import http.client
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import zlib
from collections import deque
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

API = "https://api.github.com"
MAX_JSON_BYTES = 20 * 1024 * 1024
MAX_LOG_DOWNLOAD = 256 * 1024 * 1024
MAX_LOG_TAIL = 512 * 1024
MAX_PAGES = 10
REPO_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")


class GitHubError(Exception):
    """A request failed. The message never contains the token."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def check_repo(repo: str) -> str:
    """Reject anything that is not a plain owner/name, so it is safe to place in a URL path."""
    if not REPO_RE.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
        raise ValueError(f"expected owner/repo, got {repo[:80]!r}")
    return repo


def find_token() -> str | None:
    """Token from GH_TOKEN, GITHUB_TOKEN, or the existing gh login, in that order."""
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if value := os.environ.get(name, "").strip():
            return value
    gh = shutil.which("gh")
    if gh is None:
        return None
    try:
        out = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [gh, "auth", "token", "--hostname", "github.com"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


class GitHub:
    def __init__(self, token: str | None = None, api: str = API, timeout: float = 60):
        self._token = token
        self._api = api
        self._timeout = timeout
        self.rate_remaining: int | None = None

    def __repr__(self) -> str:
        return f"GitHub(api={self._api!r}, token={'set' if self._token else 'none'})"

    def _open(self, method: str, url: str, auth: bool, first_byte: int = 0) -> Any:
        parts = urlsplit(url)
        if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
            raise GitHubError("refusing a non-https URL")
        headers = {"User-Agent": "ci-triage"}
        if auth:
            headers |= {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
            headers["Accept-Encoding"] = "gzip"  # run listings shrink by more than ten times
            if self._token:
                headers["Authorization"] = f"Bearer {self._token}"
        if first_byte:
            headers["Range"] = f"bytes={first_byte}-"
        request = urllib.request.Request(url, method=method, headers=headers)  # noqa: S310 - scheme checked
        return _opener.open(request, timeout=self._timeout)

    def _request(self, method: str, path: str, **params: Any) -> Any:
        url = self._api + path + (f"?{urlencode(params)}" if params else "")
        for attempt in range(3):
            try:
                response = self._open(method, url, auth=True)
                self._note_rate(response.headers)
                return response
            except urllib.error.HTTPError as exc:
                self._note_rate(exc.headers)
                if exc.code in (301, 302, 307, 308):
                    target = exc.headers.get("Location") or ""
                    if method == "GET" and attempt < 2 and target.startswith(self._api + "/"):
                        url = target  # renamed repository; still the API host, so the token may follow
                        continue
                    return exc
                if method == "GET" and exc.code >= 500 and attempt < 2:
                    time.sleep(2**attempt)
                    continue
                hint = " (rate limit reached)" if self.rate_remaining == 0 else ""
                raise GitHubError(f"{method} {path} returned HTTP {exc.code}{hint}", exc.code) from None
            except (OSError, http.client.HTTPException) as exc:
                if method == "GET" and attempt < 2:
                    time.sleep(2**attempt)
                    continue
                raise GitHubError(f"{method} {path} failed: {type(exc).__name__}") from None
        raise AssertionError("unreachable")

    def _note_rate(self, headers: Any) -> None:
        value = headers.get("X-RateLimit-Remaining") if headers else None
        if value and value.isdigit():
            self.rate_remaining = int(value)

    def get(self, path: str, **params: Any) -> Any:
        for _ in range(3):
            with self._request("GET", path, **params) as response:
                if response.status >= 300:
                    raise GitHubError(f"GET {path} redirected somewhere unexpected", response.status)
                try:
                    body = _read_json_bytes(response)
                except (OSError, EOFError, zlib.error, http.client.HTTPException):
                    continue
            if len(body) > MAX_JSON_BYTES:
                raise GitHubError(f"GET {path} returned more than {MAX_JSON_BYTES} bytes")
            try:
                return json.loads(body)
            except ValueError:  # http.client returns a short body silently when a sized read is cut off
                continue
        raise GitHubError(f"GET {path} returned an incomplete body three times")

    def pages(
        self, path: str, key: str, max_pages: int = MAX_PAGES, per_page: int = 100, **params: Any
    ) -> Iterator[dict]:
        for page in range(1, max_pages + 1):
            items = self.get(path, per_page=per_page, page=page, **params).get(key, [])
            yield from items
            if len(items) < per_page:
                return

    def run(self, repo: str, run_id: int) -> dict:
        return self.get(f"/repos/{check_repo(repo)}/actions/runs/{int(run_id)}")

    def runs(self, repo: str, max_pages: int = 1, **params: Any) -> Iterator[dict]:
        return self.pages(f"/repos/{check_repo(repo)}/actions/runs", "workflow_runs", max_pages, **params)

    def jobs(self, repo: str, run_id: int, attempt: int) -> list[dict]:
        path = f"/repos/{check_repo(repo)}/actions/runs/{int(run_id)}/attempts/{int(attempt)}/jobs"
        return list(self.pages(path, "jobs"))

    def annotations(self, repo: str, job_id: int) -> list[dict]:
        """Annotations of a job. For Actions the check run id equals the job id."""
        return self.get(f"/repos/{check_repo(repo)}/check-runs/{int(job_id)}/annotations", per_page=50)

    def log_tail(self, repo: str, job_id: int, keep: int = MAX_LOG_TAIL) -> tuple[str, bool] | None:
        """The last `keep` bytes of a job log and whether earlier bytes were left out.

        None when GitHub has no log for the job, which is normal when no runner ever picked it up.
        """
        path = f"/repos/{check_repo(repo)}/actions/jobs/{int(job_id)}/logs"
        try:
            with self._request("GET", path) as first:
                location = first.headers.get("Location")
            if not location:
                raise GitHubError(f"GET {path} did not redirect to a log")
            url = urljoin(self._api, location)
            start = 0
            response = self._open("GET", url, auth=False)
            size = response.headers.get("Content-Length") or ""
            if size.isdigit() and int(size) > keep:  # storage has no suffix ranges, so ask again by offset
                response.close()
                start = int(size) - keep
                response = self._open("GET", url, auth=False, first_byte=start)
            with response:
                data, received = _read_tail(response, keep)
                expected = response.headers.get("Content-Length")
        except GitHubError as exc:
            if exc.status in (404, 410):
                return None
            raise
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                return None
            raise GitHubError(f"log download returned HTTP {exc.code}", exc.code) from None
        except (OSError, http.client.HTTPException) as exc:
            raise GitHubError(f"log download failed: {type(exc).__name__}") from None
        if expected and expected.isdigit() and int(expected) != received:
            raise GitHubError(f"log download was cut off at {received} of {expected} bytes")
        return data.decode("utf-8", "replace"), start > 0 or received > len(data)

    def rerun_failed_jobs(self, repo: str, run_id: int) -> None:
        """The only write in this client. Needs actions: write."""
        path = f"/repos/{check_repo(repo)}/actions/runs/{int(run_id)}/rerun-failed-jobs"
        with self._request("POST", path):
            pass


def _read_json_bytes(response: Any) -> bytes:
    """Read at most MAX_JSON_BYTES + 1 bytes after decompression, so a gzip bomb cannot fill memory."""
    if response.headers.get("Content-Encoding") == "gzip":
        with gzip.GzipFile(fileobj=response) as unpacked:
            return unpacked.read(MAX_JSON_BYTES + 1)
    return response.read(MAX_JSON_BYTES + 1)


def _read_tail(stream: Any, keep: int, limit: int = MAX_LOG_DOWNLOAD) -> tuple[bytes, int]:
    """Read a stream in constant memory, returning its last `keep` bytes and its total length."""
    chunks: deque[bytes] = deque()
    held = total = 0
    while chunk := stream.read(65536):
        total += len(chunk)
        if total > limit:
            raise GitHubError(f"log is larger than {limit} bytes")
        chunks.append(chunk)
        held += len(chunk)
        while held - len(chunks[0]) >= keep:
            held -= len(chunks.popleft())
    return b"".join(chunks)[-keep:], total
