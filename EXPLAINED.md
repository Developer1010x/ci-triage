# ci-triage, explained

How the tool works and why it is built this way, for anyone who has to defend or change it. File names
point at the code that backs each claim. Measured numbers live in the [README](README.md#results).

---

## 1. The problem

A red check has two very different meanings. Either the change is wrong and somebody must edit something,
or a machine, a network or a service let the job down and the same commit would pass next time. People
tell them apart by scrolling through a log. The case that started this project is a macOS job that failed
with *"The job was not acquired by Runner of type hosted even after multiple attempts"*: no step ran, no
log exists, and a re-run went green.

The two possible mistakes have different prices:

| Mistake | What happens |
|---|---|
| Infrastructure failure called `code` | Someone reads a log they did not need to read. Minutes lost. |
| Code failure called `infrastructure` | Someone presses re-run and looks away. If the test is flaky it goes green and the bug ships. |

Everything below follows from the second row being worse. The tool has a third answer, `unknown`, and uses
it instead of guessing.

## 2. What GitHub actually provides

There are three sources, and no single one is enough (`github.py`):

- **Job metadata**: conclusion, steps, runner. Says *which* step failed, never why.
- **Annotations** on the job's check run. A job that never got a runner has **no log at all**, and its only
  explanation is an annotation. A tool that reads logs alone cannot see the case above.
- **The log**, reached by a redirect to blob storage.

Details that matter in practice:

- **The token must not follow the redirect.** `urllib` copies the `Authorization` header to the redirect
  target by default. The client turns automatic redirects off and makes the second request without it.
  A test checks the header on both requests.
- **Only the tail is fetched.** Failures are near the end and logs can be very large. Storage does not
  accept "last N bytes", so the client reads `Content-Length` and asks again from an offset.
- **Short reads are silent.** `http.client` returns a truncated body without an error when a sized read is
  cut off. This happened during data collection. The client compares lengths, because a log missing its
  end would be judged on the wrong lines.

## 3. From log to verdict

```
 annotations ─────────────────────────────┐
                                          v
 log tail -> clean -> drop echoed -> lines near ##[error] -> rules -> decision -> verdict + evidence
             lines    scripts        (logs.py)              (rules.py) (engine.py)
```

**Cleaning** (`sanitize.py`). Timestamps, ANSI sequences, control and bidirectional characters go, and
lines are bounded.

**Echoed scripts.** The runner prints each step's script before running it. A step containing
`grep "503 Service Unavailable"` puts that text in the log without any 503 having happened, so the
`##[group]Run` blocks are skipped (`logs.py`).

**Position.** Logs are full of errors that did not matter: a download that worked on the second try, a
warning, a test that prints "connection refused" on purpose. The runner marks the actual failure with
`##[error]`. Rules only see lines near those markers, and each match carries its distance to the marker.
This is the main difference from searching for keywords.

**Rules** (`rules.py`). A rule is a stable id, an outcome, a category, some lowercase substrings and
sometimes a regular expression that runs only if a substring is present. Network rules ignore lines that
name localhost: a test server that did not start is the repository's problem.

**Decision** (`engine.py`), in order:

1. A statement by the runner about itself, on an error marker or annotation: `infrastructure`.
2. The job was cancelled, and not because it hit a time limit: `infrastructure`, category `cancelled`, never
   recommended for a re-run.
3. Infrastructure evidence close to the failure and no specific code evidence: `infrastructure`.
4. Both close together: `unknown`, showing both.
5. Code evidence only: `code`.
6. A step or job time limit was hit: `unknown`, because nothing shows what was slow.
7. Infrastructure evidence, but far from the failure: `unknown`, shown as a hint.
8. Nothing: `unknown`.

Confidence is a label (high, medium, low) for how direct the evidence is. It is **not** a probability and
has not been calibrated.

## 4. The log is hostile input

Anyone who can open a pull request can choose what a log says. The tool then prints it in places with
special meaning.

| Threat | Defence | Where |
|---|---|---|
| Huge log or line | Tail fetch, line and character limits, constant-memory reader | `github.py`, `logs.py` |
| Slow regular expression | Bounded repeats, substring check first, tests with hostile strings and a time limit | `rules.py`, `tests/test_untrusted.py` |
| Escape codes that rewrite the terminal | Removed | `clean` |
| `::add-mask::` or `##[...]` in output that runs inside Actions | Neutralised in text, unicode-escaped in JSON | `for_terminal`, `for_json` |
| Markdown that breaks the table, adds links or mentions people | Every punctuation character becomes a numeric entity inside `<code>` | `for_markdown` |
| Secrets in the evidence line | Common shapes redacted, for display and storage only, never before matching | `redact.py` |
| Shell injection through action inputs | Passed as environment variables, after `--` | `action.yml` |

One threat **remains**: the author of a pull request can print a fake `##[error]503 Service Unavailable` and
get the verdict `infrastructure`. The tool informs people; it must not be used as a gate that waives a
failing check. The attempt cap limits what an automatic re-run can be tricked into costing.

## 5. Re-running

`rerun.py` decides and `cli.py` acts. A re-run needs all of: the `--rerun` flag, a finished run, every failed
job judged infrastructure, every one of them transient (not disk full or out of memory, which tend to
come back), and an attempt number below the cap. The cap defaults to 2 and cannot be set above 5. It uses
GitHub's own `run_attempt` counter, so it needs no state and holds even when a workflow triggers itself.

## 6. How it was evaluated, and what that is worth

- **Sampling.** Failed jobs were picked without looking at log text. Searching for "timeout" would have
  found only the infrastructure failures the rules already know.
- **Split by repository.** Jobs from one repository look alike. Splitting by job would let the rules see the
  held-out set's phrasing in advance. A hash of the repository name decides the side, so nobody chooses.
- **Freeze.** `eval/score.py freeze` records hashes of the rule files and held-out scoring refuses to run if
  they changed. This is a guard against accident, not proof: the author could re-freeze.
- **Labels are the weak point.** They are provisional: assigned by following `eval/LABELLING.md` and not yet
  reviewed by a person. The same process wrote the rules and the labels, so they can share blind spots,
  and agreement between them overstates accuracy. `eval/review.py` hides the provisional label until the
  reviewer has answered, then reports Cohen's kappa.
- **Two kinds of interval.** Wilson intervals treat jobs as independent. They are not, so the results also
  give a bootstrap that resamples whole repositories.
- **Re-runs as evidence.** Failing and then passing on the same commit did not come from the author's
  labels. But it proves less than it seems to: a flaky test does exactly the same, people re-run only what
  they think will pass, and an outage can outlast the re-run.

## 7. Interview questions

**Why rules and not a language model?**
The answer must cite a line, be the same every time, run offline and cost nothing. Failure messages from
runners, package managers and curl are a small, stable vocabulary, which suits rules. A model would help
with the long tail that now comes back as `unknown`, and that is where I would add one: behind the rules,
only for unknowns, and never able to trigger a re-run.

**Why not just retry everything once?**
It hides flaky tests, doubles the cost of real failures and delays the feedback. Retrying is only right
when the failure was not about the commit.

**How do you know the rules do not overfit?**
Rules were written from development repositories and scored once on different ones. Compare the two sets
in the README. The infrastructure numbers dropped a little and code recall dropped a lot, because code
failures are phrased differently by every test framework. Most of the loss went to `unknown`, which is the
direction the design chose.

**What was the worst held-out mistake, and what would you change?**
A linter printed a diff, and the diff contained a test string that looks like a DNS error. Lines that are part
of a diff are data, like echoed scripts, and should be skipped. I did not add that, because the held-out
score would stop being held-out. It needs a fresh sample to test it on.

**What does the baseline tell you?**
What position and the notion of competing evidence buy over a keyword search. It is run both on the whole
log and only near the failure, so the comparison is not against a straw man.

**A test fails because a real service returned 503. What do you say?**
`unknown`, with both lines. The test did fail, and the service did too. Whether the test should tolerate
that is a decision for a person.

**Why is out of memory infrastructure but not retried?**
The runner ran out, so the commit may be fine, but the same job on the same runner size will probably run
out again. The same reasoning covers a full disk.

**What stops an endless loop?**
The cap on `run_attempt`, checked before the request, with a hard limit in code that no flag can raise.

**What if GitHub changes a message?**
The rule stops matching and the verdict becomes `unknown` (or `code` if something else matches). It fails
towards caution. A rising unknown share in `triage report` is the signal to look.

**What would you do next?**
Have the labels reviewed, collect more infrastructure failures from more ecosystems, then use the
fail-then-pass pairs to find flaky tests, which this tool deliberately calls `code`.
