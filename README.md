# Thor CLI

Thor CLI is a Python coding harness being built for Exercise 1 of Assignment 2 in Advanced Systems Development Using AI, 2026-2027 course.

The CLI lets a developer select an OpenRouter model, generate a Python file, and preview unified diffs for follow-up changes. Agent mode lets the model read files, apply patches, and run unit tests, with automatic test runs after edits. A separate command runs the program in Docker, and a comparison command measures complete-file and diff edits from identical starting copies.

## Project status

Milestone 1 is preserved at commit `f09e9c1`, milestone 2 at `8358c00`, and milestone 3 at `d3b0cac`. A live Mistral Small run verified file reading, patch-error feedback, the three-call limit, and accepted Respan export. Its malformed patches were rejected and the source stayed unchanged. Dashboard visibility still needs checking in Respan.

Milestone 4 adds a pinned `unittest` suite, the `run_tests` tool, automatic full-suite runs after agent edits, and repair feedback. The calculator's 12 tests pass in Docker. A scripted native-tool repair with real Docker runs verified failure feedback followed by a passing rerun; a live model-driven repair has not yet been verified. Multi-file work, search, and model comparisons belong to later milestones.

## Repository layout

```text
harness/   Python code for Thor CLI
demo/      Calculator program and its visible unittest suite
tests/     Offline tests for the harness itself
```

The demo folder contains `app.py` and `test_app.py`. Agent mode starts with your request, selected source filename, and harness instructions; file content enters model context through explicit read tools or test output. The harness refuses a workspace that contains its own source code.

## Setup

Use Python 3.12 or newer. The harness uses only the standard library, so no package installation is needed; `requirements.txt` records this. Install Git for unified-diff validation and Docker Desktop with Linux containers for running generated programs.

Thor automatically loads `OPENROUTER_API_KEY`, the optional `OPENROUTER_MODEL`, and `RESPAN_API_KEY` from `.env` in the repository root. Create your local file from the template if it does not exist:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Open `.env` locally and put your course key after `OPENROUTER_API_KEY=`. Optionally set a default model after `OPENROUTER_MODEL=`. Keep `.env.example` empty; `.env` is ignored by Git and stays outside the demo workspace. The supported format is one literal `KEY=value` per line, with optional matching quotes and full-line `#` comments. Shell expressions and variable references are not expanded.

For agent traces, create a separate Respan account using its free option, create an API key, and put it after `RESPAN_API_KEY=` in your local `.env`. Model requests go directly to OpenRouter using the course key. The separate Respan key authenticates trace export to Respan's documented OTLP/HTTP JSON endpoint; no Respan SDK installation is required. Credentials are excluded from recorded trace content.

Terminal environment variables take precedence over `.env`, and `--model` takes precedence over both. You can also enter the key for the current terminal session without displaying it:

```powershell
$thorKey = Read-Host "OpenRouter API key" -AsSecureString
$env:OPENROUTER_API_KEY = [System.Net.NetworkCredential]::new("", $thorKey).Password
Remove-Variable thorKey
```

In that same terminal, check that Thor sees the key and OpenRouter accepts it:

```powershell
python -m harness doctor
```

This uses OpenRouter's `GET /api/v1/key` metadata endpoint without requesting model inference. It reports a missing key, rejected authentication, or successful authentication without displaying the key or its label. Any reported spending allowance is the key's limit; check your actual course balance in the portal. A key saved in the local `.env` is loaded on each launch; a key set only in the terminal applies to that terminal and processes it launches.

If authentication returns an unexpected HTTP 400, run `python -m harness doctor --network`. It reports whether the key matches the documented format, whether an HTTPS proxy is detected (without displaying its address), and whether the public model catalog is reachable without credentials. A successful public check followed by a failed key check narrows the failure to the authenticated request. A failed public check establishes a connectivity problem independent of the key. Non-JSON error responses are identified without printing their bodies.

Choose a free or inexpensive model from the [OpenRouter model list](https://openrouter.ai/models) after checking its current price. Thor prompts for the model ID when `--model` and `OPENROUTER_MODEL` are both absent. Check your course balance before and after each experiment. `.env.example` lists the supported settings with empty values.

## Generate a program

Run commands from the repository root:

```powershell
python -m harness --help
python -m harness chat --workspace demo
```

Enter a request at `thor>`. Enter follow-up requests in the same session, or type `/exit` to leave. New files use complete source responses. For an existing file, Thor requests a unified diff, displays it, and asks before applying it. The default target is `demo/app.py`; use `--file calculator.py` to select another top-level Python filename.

The `OpenRouter model ID:` prompt expects an ID such as `particle-ai/particle-1:free`. Once Thor displays the selected model and shows `thor>`, enter a coding request such as `Write a program that prints the result of 1+22`. Thor generates a Python program; use the separate `run` command to execute it.

For one request with an explicit model, replace `provider/model-id` with your selected ID:

```powershell
python -m harness chat --workspace demo --model provider/model-id --request "Write a Python CLI that prints Hello, Thor!"
```

Use `--edit-mode whole` to reproduce complete-file editing. With the default `--edit-mode diff`, use `--yes` only when you want automatic approval after the preview. Git validates the entire patch against a temporary source copy; only a successful result with valid Python syntax is atomically saved. Edits to the source during generation or preview prevent the save. Invalid patches leave the source unchanged. Syntax validation does not establish that the program behaves correctly. Source files are limited to 128 KiB and requests to 16 KiB.

The default session limit is five model calls, with no automatic retries. Use `--max-calls`, `--max-tokens`, and `--timeout` to control calls, output tokens, and API timeout. Thor displays the selected model, limits, call count, stop reason, and per-successful-edit measurements; missing token or cost values appear as unavailable. Failed API attempts count toward the call limit.

An HTTP 429 means OpenRouter or the selected provider is rate limiting requests. Thor displays a numeric `Retry-After` delay when supplied and stops without retrying or switching models. You can wait or explicitly select another free model. For initial development, `--model openrouter/free` uses OpenRouter's free model router; record the returned `Response model` because the selected model can change between requests. Use fixed model IDs for the later controlled comparisons. An account-wide free quota can affect all free models, so switching models does not guarantee access. See [OpenRouter's rate limit documentation](https://openrouter.ai/docs/api/reference/limits) and [free model router](https://openrouter.ai/openrouter/free).

## Run a generated program

Download the standard Python runtime image once, before running code:

```powershell
docker pull python:3.12-slim
python -m harness run --workspace demo --timeout 20
```

The included demo should print `33`. The `run` command passes everything after `--` to the program; for example, append `-- 7 5` to print `12`. It copies only the selected source file into a temporary directory and mounts that copy read-only inside a disposable container. The container has no network access, receives no host environment variables, runs as an unprivileged user, and has resource limits. Thor prints the output and exit status, enforces the displayed timeout, and removes the container. It never falls back to running generated code directly on the host.

The calculator also supports multiplication and subtraction:

```powershell
python -m harness run --workspace demo -- 9 4 --multiply
# 36
python -m harness run --workspace demo -- 9 4 --subtract
# 5
```

Omitting the operation flag keeps addition as the default. Supplying both operation flags is rejected with an error.

The program runner supports standard-library programs with command-line arguments; additional data files, packages, and interactive input are not supported. Use the separate `test` command for the full visible unit-test suite.

## Run unit tests and repair failures

The calculator's visible tests use Python's standard-library `unittest` framework. Run them without a model or API key:

```powershell
python -m harness test --workspace demo --timeout 20
```

Thor runs `python -I -B /workspace/__thor_unittest__.py` in Docker. This reporting wrapper uses `unittest` discovery with `test_*.py` and verbose output, equivalent to `python -m unittest discover -s /workspace -p 'test_*.py' -v`. It reports structured counts directly from `unittest`, including passed tests, failures, errors, skips, and unexpected successes. The terminal shows the command, full-suite timeout, failure names and messages, output, exit status, and final verification result.

The suite includes all top-level `test_*.py` files. Only the selected source, these tests, and the reporting wrapper enter the read-only container. Tests run with the same network, secret, resource, and user restrictions as the program runner. A missing or empty suite, skipped-only suite, unavailable command, incomplete report, source/test change during execution, or timeout produces `UNVERIFIED` and a nonzero CLI status.

To let the model repair a failing program, select a tool-capable model and run:

```powershell
python -m harness agent --workspace demo --model provider/model-id --max-calls 5 --test-timeout 20 --request "Run the full tests first. Repair any failures in app.py without changing the tests."
```

`run_tests` takes no arguments: the model cannot choose another command, narrow the suite, or change its timeout. The suite is frozen when the agent starts. The model may read the tests, but patches may change only the selected program source. Thor runs the same full suite after every applied agent patch, including a patch made on the last permitted model call. The patch result contains test output, failure details, counts, and exit status so the model can repair the program within its remaining call budget. It does not need to request a separate rerun.

Passing results apply only to the tested source version and unchanged test suite. Thor reports `FAIL` or `UNVERIFIED` and exits unsuccessfully if the model finishes with unresolved test problems, even if its final text claims success. Reaching the model-call limit remains a separate stop reason. Legacy `chat` and `apply-patch` commands retain their earlier syntax-only workflow; use agent mode for automatic test-driven repair.

## Let the model use tools

Select a model that supports native tool calls, then run agent mode:

```powershell
python -m harness agent --workspace demo --model provider/model-id --max-calls 5 --request "Read app.py and describe its supported arithmetic operations. Do not edit it."
```

Only the request, selected filename, instructions, and tool definitions are sent initially. The model requests file contents using `read_file`, proposes edits using `apply_diff`, and runs the fixed suite using `run_tests`. Each result is returned with the matching `tool_call_id`. Tool errors and test failures are returned as structured results so the model can correct its request within the remaining call budget.

File tools accept only top-level Python files within the selected workspace and reject links and paths outside it. A patch requires a prior successful read and that read's SHA-256. The existing preview, approval, Git validation, syntax checks, and atomic replacement are reused. `--yes` approves displayed patches automatically. Declining a patch stops the run. There is no shell tool. After an applied patch, Thor runs the pinned tests and returns their verification status.

`--max-calls` limits actual model requests, including failures. Tool execution itself does not make a model request. Thor displays the limit, calls made, tool-result count, applied-edit count, usage when reported, and why the run stopped. At the limit, a final tool result may remain in local history without another model request to deliver it.

Each run saves a redacted local OTLP trace under ignored `.local/traces/`. Model requests, tool calls, matching call IDs, results, and the stop reason are connected by a shared trace ID and parent spans. With `RESPAN_API_KEY` configured, the same trace is exported to Respan. Open Respan's Logs view and locate the printed trace ID; Test keys may require selecting the Test or All environments filter.

Use `--no-respan` to keep a local trace without uploading it. An export failure preserves the local trace and any applied file changes, but returns a nonzero status. Export acceptance acknowledges ingestion; check the trace in Respan to verify the dashboard view. Known credentials are redacted before saving and exporting; HTTP authentication headers are never recorded.

## Apply a saved patch

The base hash identifies the source version the patch was prepared against. Supply that hash rather than a hash of a subsequently changed file:

```powershell
python -m harness apply-patch --workspace demo --patch change.diff --base-sha256 YOUR_BASE_SHA256
```

Thor displays the patch and asks for approval. An incorrect hash, mismatched hunk, unexpected path, multi-file patch, mode change, or invalid Python result rejects the edit without modifying the source. Milestone 2 supports text edits to the selected existing source file.

## Compare complete-file and diff edits

Prepare a Python baseline from before the requested change and a JSON case file. Each case specifies arguments, exact expected output, and an optional exit status:

```json
[
  {"args": ["9", "4", "--subtract"], "stdout": "5\n", "exit_code": 0}
]
```

Use the same fixed model ID for both modes. Supply actual paths and replace the model placeholder:

```powershell
python -m harness compare --baseline baseline.py --cases cases.json --request "Add a --subtract flag while preserving addition and multiplication" --model provider/model-id --output output/comparison-01
```

The output directory must be new. It contains separate `whole/` and `diff/` workspaces and `report.json`; the baseline and current demo are left untouched. The same source bytes, developer request, cases, model ID, and call limit are used in both modes. A model-selection router such as `openrouter/free` is rejected for this experiment.

The table reports edit application, behavior-test results, calls, total output tokens, reported cost, edit time, and total time including isolated checks. Edit time includes all configured retries and patch approval; `--attempts` defaults to one call per mode and supports at most three. Missing measurements are unavailable. A patch that never applies is a failed edit, with tests marked not run. Test startup failures or timeouts are unverified. `--yes` still displays the diff but skips interactive confirmation.

## Test the harness

```powershell
python -m unittest discover -s tests -v
```

These tests simulate OpenRouter responses and Docker calls while using real Git patch validation. They cover generation, follow-up context, approvals, stale files, invalid and partial patches, path boundaries, API failures, comparison measurements, pinned suites, repair feedback, and container configuration without spending API credits. They are separate from the calculator's visible unit tests in `demo/test_app.py`.

With Docker running and the image downloaded, explicitly run the integration checks:

```powershell
python -m unittest discover -s tests -p docker_smoke.py -v
```

These execute a fixed harness test fixture, verify its known output and isolation, and check timeout handling. They do not call OpenRouter or create the demo program.

For real unit-test execution, timeout/empty-suite/isolation checks, and a scripted native-tool repair using real Docker runs:

```powershell
python -m unittest discover -s tests -p docker_unittest_smoke.py -v
```

The scripted responses exercise the native request/result protocol without making model calls. They are separate from a live model's ability to propose a correct repair.

## Implementation milestones

1. Generate and revise a runnable demo program in one file.
2. Preview and safely apply unified diffs; compare them with whole-file edits.
3. Add native OpenRouter tool calls, model-call limits, and Respan tracing.
4. Run isolated tests and support test-driven repairs.
5. Discover and edit code across multiple files.
6. Add local embedding search and compare it with text search.
7. Compare two model families using a separate acceptance test and add a personal feature.

Keep a working commit at each milestone so early behavior can be reproduced.

## Configuration

Keep API keys in environment variables and out of source control, prompts, logs, and traces. Example configuration files added during implementation must contain empty keys. Generated code and tests will run in a disposable environment without network access or secrets.

## Technical references

- [OpenRouter Chat Completions API](https://openrouter.ai/docs/api/reference/overview)
- [OpenRouter authentication](https://openrouter.ai/docs/api/reference/authentication)
- [Docker container run](https://docs.docker.com/reference/cli/docker/container/run/)
- [OpenRouter native tool calling](https://openrouter.ai/docs/guides/features/tool-calling)
- [Respan OpenTelemetry tracing](https://www.respan.ai/docs/integrations/opentelemetry)
- [Python unittest framework](https://docs.python.org/3.12/library/unittest.html)
