"""A fake GitHub on localhost, so the client and CLI are tested over real HTTP without the network."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ci_triage import cli
from ci_triage.github import GitHub

TOKEN = "ghp_" + "x" * 36


class FakeGitHub:
    def __init__(self):
        self.json = {}  # path -> body
        self.logs = {}  # job id -> bytes
        self.requests = []  # (method, path, authorization)


@pytest.fixture
def server():
    fake = FakeGitHub()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", headers=()):
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            fake.requests.append(("GET", path, self.headers.get("Authorization")))
            if path.startswith("/blob/"):
                body = fake.logs[int(path.rpartition("/")[2])]
                wanted = self.headers.get("Range")
                if wanted:
                    return self.reply(206, body[int(wanted[6:].rstrip("-")) :])
                return self.reply(200, body)
            if path.endswith("/logs"):
                job = int(path.split("/")[-2])
                if job not in fake.logs:
                    return self.reply(404)
                return self.reply(
                    302, headers=[("Location", f"{fake.api}/blob/{job}".replace("127.0.0.1", "localhost"))]
                )
            if path in fake.json:
                return self.reply(200, json.dumps(fake.json[path]).encode())
            return self.reply(404)

        def do_POST(self):
            fake.requests.append(("POST", self.path, self.headers.get("Authorization")))
            self.reply(201, b"{}")

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.api = f"http://127.0.0.1:{httpd.server_port}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield fake
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def triage(server, monkeypatch):
    """Run the CLI against the fake server."""
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    monkeypatch.setattr(cli, "GitHub", lambda token: GitHub(token, api=server.api))
    return lambda *args: cli.main([str(a) for a in args])


UNASSIGNED = "The job was not acquired by Runner of type hosted even after multiple attempts"


@pytest.fixture
def add_run(server):
    def add(jobs, attempt=1, run_id=7, repo="o/r"):
        """jobs: list of (job id, name, conclusion, annotation message or None, log bytes or None)."""
        run = {"id": run_id, "run_attempt": attempt, "status": "completed", "conclusion": "failure"}
        base = f"/repos/{repo}/actions/runs"
        server.json[f"{base}/{run_id}"] = run
        server.json[base] = {"workflow_runs": [run]}
        server.json[f"{base}/{run_id}/attempts/{attempt}/jobs"] = {
            "jobs": [{"id": i, "name": n, "conclusion": c, "steps": []} for i, n, c, _, _ in jobs]
        }
        for job_id, _, _, message, log in jobs:
            notes = [{"annotation_level": "failure", "message": message}] if message else []
            server.json[f"/repos/{repo}/check-runs/{job_id}/annotations"] = notes
            if log is not None:
                server.logs[job_id] = log

    return add
