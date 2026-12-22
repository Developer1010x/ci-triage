# ci-triage

Did this GitHub Actions job fail because of the code or because of the infrastructure?

`ci-triage` is a Python command line tool and a GitHub Action. It reads a failed job's annotations and the
end of its log, answers `infrastructure`, `code` or `unknown`, and shows the exact line it based that on. When
every failure in a run was transient infrastructure it can recommend a re-run, and start one if you ask.

It began with macOS jobs that failed with *"The job was not acquired by Runner of type hosted even after
multiple attempts"* and went green on a re-run. Nothing was wrong with the commit, and the job had no log.

- **Deterministic and offline.** Fixed rules with stable ids. No model, no service, no runtime dependencies.
- **Prefers `unknown` to a guess.** Calling a real bug "infrastructure" is the expensive mistake.
- **Safe by default.** Re-runs are a dry run without `--rerun`, and there is an attempt cap.
- **Measured on repositories the rules were not written from**, with the misses listed below.

For the design and interview questions, read **[EXPLAINED.md](EXPLAINED.md)**.

## Quick start

Needs Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run triage run argoproj/argo-cd 50377597270     # every failed job of one run
uv run triage log job.log                          # a saved log, offline
uv run triage report pallets/flask --limit 3       # share of recent failures by cause
```

The first of these printed:

```
INFRASTRUCTURE Run Renovate
  why       an infrastructure error at the point of failure, and no sign of a code failure
  rule      INFRA-NET-CONNECTION (high confidence)
  evidence  unable to access 'https://github.com/argoproj/argo-cd/': Failed to connect to github.com port 443 after 51 ms: Couldn't connect to server
  source    annotation

re-run recommended: all 1 failed jobs hit transient infrastructure problems
dry run: nothing was changed; pass --rerun to do it
```

GitHub deletes old logs, so that run will stop being readable. All commands take `--format text|json|markdown`.
The token comes from `GH_TOKEN`, `GITHUB_TOKEN` or your `gh` login. It is never printed.

**Do not `pip install ci-triage`.** This project is not on PyPI. The name was unregistered when checked on
22 December 2026, so anyone could register it. Install from a clone.

### Re-running

```bash
uv run triage run owner/repo RUN_ID --rerun --max-attempts 2
```

This re-runs failed jobs only if the run has finished, every failed job was read and judged infrastructure,
each cause is transient, and the attempt number is below the cap (default 2, never above 5).

### As an action

[`examples/triage.yml`](examples/triage.yml) writes the verdicts to the job summary after a failed run. It
needs only `actions: read` and `checks: read`. Re-running also needs `actions: write`.

## Results

**Read this first.** The labels are **provisional: assigned with a written guideline
([`eval/LABELLING.md`](eval/LABELLING.md)) and not yet reviewed by a human**. The same author process wrote the
rules and the labels, so agreement between them probably overstates accuracy.

The dataset is 332 failed jobs from 78 popular public repositories, split by a hash of the repository name.
Rules were written from the development half, frozen, and then scored once on the held-out log tails.

| | Development | **Held-out** |
|---|---|---|
| Jobs / repositories | 156 / 37 | **176 / 41** |
| Labels: infrastructure / code / unknown | 21 / 105 / 30 | **15 / 122 / 39** |
| Infrastructure precision | 20/20 = 1.000 (0.839 to 1.000) | **12/13 = 0.923 (0.667 to 0.986)** |
| Infrastructure recall | 20/21 = 0.952 (0.773 to 0.992) | **12/15 = 0.800 (0.548 to 0.930)** |
| Code precision | 94/98 = 0.959 (0.900 to 0.984) | **77/81 = 0.951 (0.880 to 0.981)** |
| Code recall | 94/105 = 0.895 (0.822 to 0.940) | **77/122 = 0.631 (0.543 to 0.712)** |
| Code called infrastructure | 0/105 = 0.000 (0.000 to 0.035) | **1/122 = 0.008 (0.001 to 0.045)** |
| Answered `unknown` | 38/156 = 0.244 (0.183 to 0.317) | **82/176 = 0.466 (0.394 to 0.540)** |

Brackets are 95% Wilson intervals. Resampling whole repositories instead gives 0.750 to 1.000 for held-out
infrastructure precision and 0.556 to 1.000 for recall. With 15 infrastructure jobs, these numbers are rough.

Held-out confusion matrix (rows are labels):

| | said infrastructure | said code | said unknown |
|---|---|---|---|
| **infrastructure** | 12 | 2 | 1 |
| **code** | 1 | 77 | 44 |
| **unknown** | 0 | 2 | 37 |

### What went wrong on held-out

- **It says `unknown` nearly half the time.** 44 of 122 code failures matched no rule. Code recall fell from
  0.895 to 0.631, which is how far the code rules were fitted to the development repositories.
- **The one expensive mistake:** a style check in `symfony/symfony` printed a diff whose test data contains
  `Could not resolve host`. The tool called it a DNS failure, which is a transient category, so with `--rerun`
  it could have re-run a job that needed a fix.
- **Two infrastructure failures called code:** a failed package download that ended in a "no such file" error,
  and a test that failed because `git fetch` from github.com failed.
- **One missed:** the Docker daemon was not running on the runner.

These are left unfixed. Fixing them now and quoting a better number would make the held-out set a second
development set.

### Compared with a keyword search

The baseline ([`eval/baseline.py`](eval/baseline.py)) looks for words such as "timeout" and "503". Held-out:

| | Infrastructure precision | Infrastructure recall | Code called infrastructure |
|---|---|---|---|
| **ci-triage** | **12/13** | **12/15** | **1/122** |
| Keywords near the failure | 10/57 | 10/15 | 39/122 |
| Keywords in the whole log tail | 11/96 | 11/15 | 75/122 |

The baseline never answers `unknown`, so it is right about more code failures (83/122 near the failure).

### Re-runs of the same commit

54 held-out jobs come from runs that somebody re-ran. This evidence does not depend on the labels.

| Verdict on the first attempt | Passed on re-run | Failed again | Could not be matched |
|---|---|---|---|
| infrastructure | 3 | 0 | 2 |
| code | 16 | 10 | 2 |
| unknown | 6 | 14 | 1 |

It is weak evidence. Five infrastructure verdicts are too few to conclude anything. More than half of the
`code` verdicts also passed on re-run: a flaky test behaves exactly like a network problem here, and people
re-run what they expect to pass. In the development half, 3 infrastructure failures failed again.

### Reproduce it

```bash
uv run python eval/score.py heldout --excerpts            # from the committed excerpts, no network
uv run python eval/review.py heldout                      # label the jobs yourself, label hidden until you answer
uv run python eval/review.py heldout --summary            # agreement and Cohen's kappa
uv run python eval/score.py heldout --excerpts --reviewed # score again using your labels
```

The table above came from `uv run python eval/score.py dev --save` and `heldout --save`, which need the full log
tails. Those are not committed. The repository has short redacted excerpts with run URLs, and on them the
held-out infrastructure counts are the same, code recall is 72/122 and the unknown rate is 87/176. CI repeats
that run. `eval/collect.py` gathers a fresh sample, which will contain different jobs.

### How the data was made

- **Sampling.** Up to three jobs per repository from the newest failed runs (228 jobs), and up to three from
  runs that were re-run (104 jobs). Logs were not looked at when choosing. The second group is not a random
  sample of failures, so do not read the label mix as a base rate.
- **The freeze is not perfect.** `eval/freeze.json` holds hashes of the rule files and scoring refuses to run if
  they differ. It was recorded again twice after I had begun reading held-out excerpts to label them: once to
  wrap an over-long line in `rules.py` (a dump of every rule was identical before and after), and once to move
  secret redaction into its own file and add two redaction patterns (all development verdicts were unchanged).
  Neither changed a rule, and no held-out verdict had been seen.
- **Edits to the data.** Credentials and email addresses are redacted by pattern. One third-party product name in
  three jobs is replaced by `[name]`; scores were identical with and without that.

## Limitations

- **The case that motivated this was not in the sample.** The rules for a runner that was never assigned, for
  disk full, for out of memory and for billing decided no job in either half. They have unit tests only.
  Rate limits decided three development jobs and no held-out job.
- **A log can lie.** The author of a pull request can print a fake error and get `infrastructure`. Use the
  verdict to inform people, never to waive a failing check.
- **Flaky tests are called `code`.** That is on purpose, but it will not tell you which tests are flaky.
- **Confidence is a label, not a probability.** It has not been calibrated.
- **English messages from common tools.** Other ecosystems will mostly get `unknown`.
- **Redaction is a safety net.** It knows common shapes of secrets, not all of them.
- **Not exercised for real:** the re-run request has only been sent to a fake server in the tests, and
  `action.yml` has not run on a GitHub runner.
- **Not implemented:** GitHub Enterprise Server, other CI systems, slow-download detection, and reading past the
  last 512 KiB of a log.

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest -q
```

| Path | What it is |
|---|---|
| `src/ci_triage/rules.py`, `engine.py` | The rules, and how matches become one verdict |
| `src/ci_triage/logs.py`, `sanitize.py`, `redact.py` | Reading and cleaning untrusted logs, masking secrets |
| `src/ci_triage/github.py`, `rerun.py` | API client; the re-run policy |
| `src/ci_triage/cli.py`, `render.py`, `action.yml` | Commands, output formats, the action |
| `eval/` | Dataset, labels, guideline, baseline, scoring, saved results |

MIT licensed. See [LICENSE](LICENSE).
