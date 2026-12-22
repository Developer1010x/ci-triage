# Labelling guideline

The question for each job: **would an unchanged re-run of the same commit be the right response?**

| Label | Use it when the failing step shows |
|---|---|
| `infrastructure` | Something outside the repository broke: no runner was assigned, the runner died, a download or API call failed (timeout, connection error, DNS, HTTP 5xx, 429 or rate limit), disk full, out of memory, a third-party service was down, the job was cancelled. |
| `code` | Something in the repository has to change: compile, type, lint or test failure, a crash in the program under test, a bad workflow file, a missing file or dependency version, a missing permission or secret, a policy check on the pull request (label, title, changelog, sign-off). |
| `unknown` | The text does not say. Typical: only "Process completed with exit code 1", a summary job that failed because another job failed, a timeout with no sign of what was slow, or evidence for both. |

Tie-breakers

1. Judge the step that failed the job, not errors earlier in the log that were retried or tolerated.
2. A flaky test is `code`. The flakiness lives in the repository even when a re-run passes.
3. A test that times out on its own work is `code`. A test whose visible error is a failed call to an
   outside service is `infrastructure`.
4. HTTP 404 and 403 are `code` (something is misnamed or not permitted) unless the text says rate limit,
   or the request was an ordinary anonymous download from a public package index or mirror.
5. When two labels are defensible, use `unknown`.
6. The re-run outcome is not looked at while labelling. It is kept as separate evidence.

How the provisional labels were made: from the committed excerpt and annotations and, when those did not
settle it, the cached log tail. Development labels came first. Held-out labels were assigned after the rules
were frozen and before the rules were run on the held-out set, without seeing any prediction.
