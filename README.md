# Thor CLI

Thor CLI is a Python coding harness being built for Exercise 1 of Assignment 2 in Advanced Systems Development Using AI, 2026-2027 course.

The CLI lets a developer select an OpenRouter model, generate a Python file, and preview unified diffs for follow-up changes. Agent mode lets the model read files, apply patches, and run unit tests, with automatic test runs after edits. A separate command runs the program in Docker, and a comparison command measures complete-file and diff edits from identical starting copies.

## Project status

Milestone 1 is preserved at commit `f09e9c1`, milestone 2 at `8358c00`, and milestone 3 at `d3b0cac`. A live Mistral Small run verified file reading, patch-error feedback, the three-call limit, and accepted Respan export. Its malformed patches were rejected and the source stayed unchanged. Dashboard visibility still needs checking in Respan.

Milestone 4 is preserved at `7d2bb9a`: pinned unittest suites, automatic reruns and isolated repair feedback. Milestone 5 now has a successful live two-file delivery. Qwen3 Coder Next used a twenty-request maximum, discovered the calculator through tools, changed `operations.py` and `app.py`, and passed all eighteen unchanged visible tests. Positive, negative, negative-divisor and default division examples passed; division by zero reports a clear error with exit status 2. The verified model-generated files and visible division suite are now in `demo/`; all twelve original tests remain unchanged.

The successful run used 20/20 requests, 1,819 output tokens and $0.02536460 reported cost. It reached its call limit after the program had already passed its tests; the stop reason and verified program result are recorded separately. The nonempty search result was delivered to later model calls before the edits, and Respan accepted the trace export. Dashboard presentation still needs visual inspection. Earlier failed attempts are retained as failures.

Milestone 6 is preserved at `5584772`: local CPU embeddings, a cached code index, an opt-in native search tool, and a four-question comparison with verified line-range refresh. Its original measurements remain recorded below.

Milestone 7 is preserved at `8345fc7`: a controlled two-model comparison, withheld acceptance test and offline run inspector. Both twelve-call comparison deliveries failed their visible and acceptance checks. Those results remain unchanged; the later successful twenty-call run is a separate milestone 5 result, not a replacement comparison row.

## Repository layout

```text
harness/   Python code for Thor CLI
demo/      Calculator program and its visible unittest suite
tests/     Offline tests for the harness itself
```

The demo folder contains `app.py`, `operations.py`, `test_app.py`, and `test_division.py`. Agent mode starts with your request and generic harness instructions/tool schemas. No filenames, source files, or repository inventory enter the initial model context. The entry-point setting stays local for Docker execution. Project content enters model context through explicit tools or test output. The harness refuses a workspace that contains its own source code.

## Architecture blueprint

Thor runs the orchestration on the host machine. The selected model proposes actions through OpenRouter; the harness validates and executes those actions. Generated programs and tests run separately in disposable Docker containers.

```mermaid
flowchart TD
    Developer[Developer request]
    Browser["Local browser UI<br/>harness/web/"]
    UI["Loopback HTTP server<br/>ui.py"]
    Worker["CLI subprocess<br/>ui_worker.py"]
    CLI["Command entry point<br/>cli.py"]

    subgraph Host[Host orchestration]
        Agent["Agent loop and call limits<br/>agent.py"]
        API["Model API client<br/>openrouter.py"]
        Tools["Validated tool dispatcher<br/>tools.py"]
        Prep["Edit prerequisites<br/>preparation.py"]
        Files["File boundaries and literal search<br/>workspace.py / project.py"]
        Patch["Proposal and patch validation<br/>proposals.py / patches.py"]
        Semantic["Optional local embeddings<br/>semantic.py"]
        Tests["Pinned unittest suite<br/>unit_tests.py"]
        Runner["Staging and execution wrapper<br/>runner.py"]
        Trace["Redacted run tracing<br/>tracing.py"]
    end

    Model[OpenRouter / selected model]
    Workspace["Selected workspace<br/>for example demo/"]
    Container["Disposable Docker container<br/>No network or host secrets<br/>Read-only staged files and timeout"]
    Local["Ignored .local/ artifacts<br/>Traces, UI logs and embedding cache"]
    Respan[Optional Respan trace export]
    Inspector["Offline trace inspector<br/>inspection.py"]

    Developer --> Browser --> UI --> Worker --> CLI
    Developer -->|Terminal| CLI
    CLI --> Agent
    Agent <--> API
    API <-->|Requests and tool-call responses| Model
    Agent --> Tools
    Tools --> Prep
    Tools --> Files
    Tools --> Patch
    Tools --> Semantic
    Files <-->|Allowed reads and search| Workspace
    Patch -->|Validated source edits| Workspace
    Semantic -->|Index allowed code| Files
    Tools --> Tests
    Tests --> Runner
    CLI -->|Run program| Runner
    Runner -->|Stage explicit source and tests| Container
    Container -->|Output, exit status and test results| Runner
    Agent --> Trace
    Trace --> Local
    Trace --> Respan
    Semantic --> Local
    UI -->|Run logs| Local
    Local --> Inspector
```

The diagram focuses on native agent mode. The CLI also provides single-file chat, setup checks, indexing, comparisons and offline inspection.

| Component | Responsibility |
| --- | --- |
| `harness/cli.py`, `ui.py`, `ui_worker.py`, `web/` | Accept requests and settings through the terminal or local browser; stream output from the existing CLI worker. |
| `harness/agent.py`, `openrouter.py` | Send the request and tool schemas to one selected model, dispatch returned tool calls, feed results back, and enforce request limits and cooperative cancellation. |
| `harness/tools.py`, `preparation.py` | Expose discovery, reading, search, patch and test tools. Require discovery, useful search, relevant source/test reads and baseline testing before edits. |
| `harness/workspace.py`, `project.py` | Restrict access to allowed top-level Python files in the selected workspace; exclude secrets, Git data, dependencies and generated files. Literal search returns paths, line numbers and matching lines. |
| `harness/proposals.py`, `patches.py` | Build exact-text edit proposals, validate diffs against the source version, check Python syntax and apply approved changes. Tests remain pinned; successful edits trigger test reruns. |
| `harness/unit_tests.py`, `runner.py` | Stage explicit files, execute unittest or the program in Docker, enforce timeouts and resource limits, and return structured results. Host credentials are never passed into the container. |
| `harness/semantic.py` | Optionally embed allowed code locally with FastEmbed, cache the index and return scored code ranges for subsequent reads. |
| `harness/tracing.py`, `inspection.py` | Save redacted traces locally, optionally export them to Respan, and inspect saved errors, verification and spending without inference. |
| `harness/comparison.py`, `search_comparison.py`, `model_comparison.py` | Run controlled edit, retrieval and model comparisons; model comparisons use separate workspaces and an external acceptance check. |

A coding request starts without filenames or repository contents in the model prompt. The model discovers and reads the workspace through tools, establishes a baseline, then proposes changes. The harness validates each edit and reruns the unchanged tests; those results return to the model for repair until it finishes, is stopped or reaches its call limit. Test verification and the run's stop reason are reported separately.

Configuration is loaded on the host by `harness/config.py` from the local environment and ignored `.env`. The OpenRouter key authenticates model requests; the separate Respan key authenticates optional trace export. The browser receives configuration status, and Docker receives only explicitly staged code and tests.

## Local browser interface

Run the optional UI from the repository root:

```powershell
.venv/Scripts/python.exe -m harness ui
```

It opens `http://127.0.0.1:8765` in your browser. Keep the terminal open; Ctrl+C closes the server and requests a cooperative stop for the active job. Use `--no-browser` to open the URL yourself, `--port 8766` if the default port is occupied, or `--workspace PATH` to choose the initial folder. The interface uses only the Python standard library and local HTML/CSS/JavaScript; there is no frontend installation or external CDN.

The run form selects the workspace, entry point, model, request, call/output limits and timeouts. Optional controls enable cached local semantic search and redacted Respan export. Keys are read on the server side from the existing local environment/`.env`; the browser receives configuration status only. Starting the server or opening the page makes no model requests. **Check setup** and **Run tests** also make no model requests; the latter uses the same isolated Docker runner.

The model dropdown offers **Qwen3 Coder Next** and **Mistral Small 3.2**, plus **Another OpenRouter model…** for a custom model ID. The configured `OPENROUTER_MODEL` is selected initially. Presets are shortcuts; provider availability and supported tools still depend on OpenRouter.

To start an agent, explicitly allow validated patches in the selected workspace and press **Start agent**. This is a paid model run that can edit that folder. Diffs, preparation progress, tool calls, test results, usage and trace IDs appear in live output, with a summary and recent runs for the current server session. The backend invokes the existing CLI with a fixed argument list, never browser-provided shell commands. It permits one active job at a time and checks the Docker engine before agent inference. The same file boundaries, edit prerequisites, pinned tests, diff checks and container isolation remain in effect.

An answer without edits or tests is shown as **Answered**, with test verification **Not run**. The UI permits these responses without requiring a code search; every code edit still requires discovery, useful search, source/test reads and baseline testing. Test verification describes an actual test run, rather than rating the model's answer.

**Stop after current operation** prevents later model requests and tools. It waits for the API request or tool already in progress to finish; it does not cancel or refund an in-flight provider request. Traces and output are saved under ignored `.local/ui-runs/`. The browser retains a bounded live-output tail; the local log is capped at 16 MiB per run. Session history is in memory; logs remain available on disk after restarting. A call-limit stop is shown separately from test verification, so a delivered program can still show PASS after reaching its request ceiling.

The server binds only to loopback, serves only its three UI assets and its narrow run API, and checks the local Host/Origin plus a per-session request token. Model and tool output are rendered as text. This is a local interface, not a public deployment endpoint.

## Setup

Use Python 3.12 or newer. The core harness uses only the standard library; local embedding search has optional dependencies in `requirements-semantic.txt`. Install Git for unified-diff validation, ripgrep (`rg`) for text search, and Docker Desktop with Linux containers for running generated programs and tests.

Verify local executables without loading credentials or contacting any API:

```powershell
python -m harness doctor --tools
```

This checks Git/Docker CLI availability and actually starts `rg --version`. Docker Desktop must also be running for execution. Ripgrep is resolved from PATH, then from `.local/tools/rg.exe` on Windows (`.local/tools/rg` elsewhere). This optional operator-owned binary stays ignored and is not included in a fresh clone; install ripgrep normally or supply that local executable. Agent runs with `--require-search` check ripgrep startup before their first model call, preventing paid retries for a missing search dependency.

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

The included demo should print `33`. The `run` command passes everything after `--` to the program; for example, append `-- 7 5` to print `12`. It copies the accessible top-level Python program modules into a temporary directory and mounts them read-only inside a disposable container. Test files are excluded from program runs. The container has no network access, receives no host environment variables, runs as an unprivileged user, and has resource limits. Thor prints the output and exit status, enforces the displayed timeout, and removes the container. It never falls back to running generated code directly on the host.

The calculator also supports multiplication and subtraction:

```powershell
python -m harness run --workspace demo -- 9 4 --multiply
# 36
python -m harness run --workspace demo -- 9 4 --subtract
# 5
```

Omitting the operation flag keeps addition as the default. Supplying both operation flags is rejected with an error.

The program runner supports standard-library programs split across top-level Python modules, with command-line arguments. Nested packages, additional data files, third-party packages, and interactive input are not supported at this stage. Use the separate `test` command for the full visible unit-test suite.

## Run unit tests and repair failures

The calculator's visible tests use Python's standard-library `unittest` framework. Run them without a model or API key:

```powershell
python -m harness test --workspace demo --timeout 20
```

Thor runs `python -I -B /workspace/__thor_unittest__.py` in Docker. This reporting wrapper uses `unittest` discovery with `test_*.py` and verbose output, equivalent to `python -m unittest discover -s /workspace -p 'test_*.py' -v`. It reports structured counts directly from `unittest`, including passed tests, failures, errors, skips, and unexpected successes. The terminal shows the command, full-suite timeout, failure names and messages, output, exit status, and final verification result.

The suite includes all top-level `test_*.py` files. The accessible program modules, these tests, and the reporting wrapper enter the read-only container. Tests run with the same network, secret, resource, and user restrictions as the program runner. A missing or empty suite, skipped-only suite, unavailable command, incomplete report, module/test change during execution, or timeout produces `UNVERIFIED` and a nonzero CLI status.

To let the model repair a failing program, select a tool-capable model and run:

```powershell
python -m harness agent --workspace demo --model provider/model-id --max-calls 5 --test-timeout 20 --request "Run the full tests first. Repair any failures in app.py without changing the tests."
```

`run_tests` takes no arguments: the model cannot choose another command, narrow the suite, or change its timeout. The suite is frozen when the agent starts. The model may read the tests, but patches may change only program modules. Thor runs the same full suite after every applied agent patch, including a patch made on the last permitted model call. The patch result contains test output, failure details, counts, and exit status so the model can repair the program within its remaining call budget. It does not need to request a separate rerun.

Passing results apply only to the tested versions of every module and the unchanged test suite. Adding, deleting, or changing a helper invalidates the previous verification. Thor reports `FAIL` or `UNVERIFIED` and exits unsuccessfully if the model finishes with unresolved test problems, even if its final text claims success. Reaching the model-call limit remains a separate stop reason. Agent mode returns a nonzero process status for that stop even if the final edited program passed its pinned suite; inspect verification, source changes and known inputs as separate evidence. Legacy `chat` and `apply-patch` commands retain their earlier syntax-only workflow; use agent mode for automatic test-driven repair.

## Let the model use tools

Select a model that supports native tool calls, then run agent mode:

```powershell
python -m harness agent --workspace demo --model provider/model-id --max-calls 5 --request "Read app.py and describe its supported arithmetic operations. Do not edit it."
```

Only the developer request, generic instructions, and tool definitions are sent initially. The harness supplies no filenames, entry-point hint, source copy, or project inventory. The model discovers paths with `list_files`, searches relevant text, then reads the files/ranges it needs. Each result is returned with the matching `tool_call_id`. Tool errors and test failures are returned as structured results so the model can correct its request within the remaining call budget.

An example request is saved in `docs/requests/integer-division.txt`. It describes a new `--divide` operation in plain English, including rounding negative results down, default operands, zero-division errors, and preservation of existing behavior. It asks for arithmetic and CLI integration without naming either source file. `tests/fixtures/division_suite.py` is the corresponding visible feature suite, intended to be copied into an isolated calculator workspace as `test_division.py` before the run. It tests the arithmetic-layer API as well as command-line behavior, requiring both layers to change. This is a visible specification, not the later hidden acceptance test.

| Tool | Arguments | Result |
|---|---|---|
| `list_files` | None | Accessible top-level Python filenames |
| `read_file` | `path` | Full content and SHA-256; missing files return `exists=false` |
| `read_lines` | `path`, `start_line`, `end_line` | Inclusive 1-based range, numbered lines, and full-file SHA-256 |
| `search_text` | `query`, optional `case_sensitive` | Literal ripgrep matches with `path`, `line_number`, and matching `line` |
| `semantic_search` (opt-in) | `query`, optional `top_k` | Local embedding matches with `path`, `start_line`, `end_line`, and cosine score |
| `make_diff` | `path`, `base_sha256`, `edits` | Generated unified diff and proposal ID; no file changes |
| `apply_diff` | `path`, `base_sha256`, exactly one of `diff` or `proposal_id` | Previewed/validated edit and automatic full-suite test result |
| `run_tests` | None | Fixed full-suite output, counts, errors, and exit status |

`read_lines` returns at most 200 lines. Search returns at most 100 hits and marks truncation explicitly. It runs ripgrep with configuration disabled against temporary copies of the permitted files, so rg never traverses the actual workspace. Hidden files, `.env`, secret/credential filenames, directories (including Git data, dependencies, caches and generated output), and links are excluded. Configured API keys, common `sk-` credential strings, and private-key blocks exclude their containing files from agent discovery, reads, search, and test staging. Generated filenames (`generated_*.py`, `*_generated.py`, `*_pb2.py`, `*_pb2_grpc.py`) and common generated/do-not-edit header comments are also excluded. The project limit is 200 files or 2 MiB, with a 128 KiB limit per file. This stage supports top-level Python files; nested folders are not traversed. Empty searches include a hint to shorten the literal query or split alternatives.

File tools accept only top-level Python files within the selected workspace and reject links and paths outside it. An existing-file patch requires a prior successful full or ranged read and that read's SHA-256. To create a module, read its missing path first, then submit a creation diff with `--- /dev/null`, `+++ b/filename.py`, and `base_sha256=null`. The existing preview, approval, Git validation, syntax checks, and atomic replacement are reused. Each patch affects one module; a multi-file change uses separate calls, each followed by the full pinned suite. Intermediate failures remain visible until the remaining changes repair them. Rejected patches return the current source hash, total line count, final numbered lines, and newline state when the file is safe to read. Invalid ranges report the real file length. `--yes` approves displayed patches automatically. Declining a patch stops the run. There is no shell tool or deletion/rename tool.

Native tool patches have a missing final patch newline added before preview, and Git uses `--recount` to infer hunk sizes from the unchanged patch body. This fixes formatting metadata without changing context/removal/addition lines. The raw model arguments and formatting flags remain in traces. Nonmatching context, stale sources, unexpected paths, and invalid Python are still rejected. Historical `chat`, manual `apply-patch`, and milestone 2 comparisons retain strict hunk-count parsing. Failed native patches additionally return an exact EOF append-context template when the current file can be safely read.

Use `agent --require-search` when the task requires a search-driven change. At least one nonempty search result must have been supplied in a previous model request before a patch can execute. A search and patch requested together cannot bypass this rule, and empty search results do not unlock edits. The option defaults off for general tasks that do not require search.

For existing modules, `agent --patch-mode proposal` avoids hand-written hunk/context mistakes. The model calls `make_diff` with one to twelve `{old_text, new_text}` replacements. Each old fragment must match exactly once in the version it read; replacements run in order against a temporary string. Thor checks the candidate's syntax and creates a standard unified diff with `difflib`, including correct context, hunk counts, and newline markers. No file is changed by proposal creation. The model then calls `apply_diff` with the proposal ID and original hash; approval, path/version checks, Git validation, atomic replacement, and pinned tests are unchanged. Proposals are bound to their path/source version and cannot edit tests. Raw diffs are hidden/rejected in proposal mode; default `--patch-mode diff` retains both the original raw-diff route and optional proposals. New-file creation currently uses the raw-diff route.

`--max-calls` limits actual model requests, including failures. Tool execution itself does not make a model request. Thor displays the limit, calls made, tool-result count, applied-edit count, usage when reported, and why the run stopped. At the limit, a final tool result may remain in local history without another model request to deliver it.

Each run saves a redacted local OTLP trace under ignored `.local/traces/`. Model requests, tool calls, matching call IDs, results, and the stop reason are connected by a shared trace ID and parent spans. A search records its query, hit count and truncation flag. Each hit has a child `search.hit` span with path, line number, matching text, and source hash, so it remains visible independently of long conversation attributes. Following model-call spans record the search call IDs included in their input, linking a result to its delivery back to the model. Long matching lines are explicitly marked as truncated. With `RESPAN_API_KEY` configured, the trace is exported to Respan. Open Respan's Logs view and locate the printed trace ID; Test keys may require selecting the Test or All environments filter.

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

## Required preparation before agent edits

Native `agent` runs now enforce preparation before either `make_diff` or `apply_diff`. Initially the model receives only read/discovery/search/test tools. It must:

1. Call `list_files` for the current allowed inventory.
2. Obtain a nonempty text or semantic search result and read its matching context.
3. Read the source needed for its change and completely read every pinned visible `test_*.py` file. A full-file read or combined line ranges both count; gaps do not.
4. Run the unchanged project's full baseline suite. A completed `PASS` or `FAIL` with executed tests counts. Missing Docker, timeouts, empty or skipped-only suites and other `UNVERIFIED` outcomes leave editing locked.

These results must reach the model in an earlier turn before editing tools are advertised. A model that nevertheless requests a hidden edit tool receives a rejection and preparation guidance; no proposal, approval or file change occurs. Each edit target must also have a read result delivered before that edit request. Independent preparation calls can share a model response. Progress and the next required action appear in tool results, the terminal and trace metadata. The initial prompt still contains no project filenames, inventory or source.

The baseline must match current source/test hashes. External source changes before the first edit invalidate affected reads, search context and the baseline; inventory changes require discovery again. Pinned-test changes require a restart with the reviewed suite. After the first approved edit, the original baseline remains recorded, while every patch still uses version checks and automatically reruns the same tests. Preparation is not repeated for each source module. Test files cannot be edited. Read-only requests require no baseline, and manual `chat` / `apply-patch` workflows retain their earlier behavior.

Every native edit now requires useful search. `--require-search` additionally enforces a search result when an agent finishes without editing and checks ripgrep startup before inference. Workspaces without visible tests can be inspected, but a reviewed visible suite must be supplied before native edits unlock.

The preparation gate and numeric call-budget guidance were used in the successful twenty-call division run. Each model request states the total and remaining budget and encourages batching independent tools. The original step 7 comparison results remain unchanged; new controlled comparisons require fresh identical plans and limits.

## Local embedding search (milestone 6)

Install the CPU backend in an ignored environment, then explicitly download the model once:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-semantic.txt
.venv/Scripts/python.exe -m harness index --workspace demo --download-model
```

The backend is FastEmbed with `BAAI/bge-small-en-v1.5` (384 dimensions, quantized ONNX weights). It runs on the CPU without OpenRouter credit. Weights stay under ignored `.local/models/`; indexes stay under `.local/indexes/`. Normal index/search commands load cached weights with `local_files_only=True`. No embedding API receives the code. Keep using the virtual environment's Python for these commands:

```powershell
.venv/Scripts/python.exe -m harness index --workspace demo
.venv/Scripts/python.exe -m harness search-code --workspace demo --query "add two integer operands"
```

`harness/semantic.py` parses Python without importing it, indexing functions/methods and remaining short code blocks of at most 60 lines. Longer functions split into numbered blocks. The model truncates inputs at its token limit; 60 lines do not guarantee every token fits. Every hit includes a path, inclusive line range and full-file SHA-256 so the agent can call `read_lines`. Scores are cosine similarities, with no relevance threshold. The same project inventory excludes secrets, Git data, dependency directories, links and generated files; visible tests participate in both search methods.

Each search checks current file hashes. Added/edited/deleted files rebuild the block inventory, reusing vectors for unchanged block content and updating current line ranges even when a comment shifts a function. Cache identity includes the embedding library version and model/tokenizer bytes. The JSON cache is written atomically outside the demo folder; invalid caches are rebuilt.

To advertise `semantic_search(query, top_k=3)` to the coding model, add `--semantic-search` to an existing `agent` command and run it with `.venv/Scripts/python.exe`. Setup/indexing errors stop before inference. The tool refreshes automatically, returns at most ten distinct blocks, and appears in the same native tool history and local/Respan trace as other tools. A nonempty result delivered in a previous turn satisfies `--require-search`. Ordinary `agent` runs keep the earlier tool set. Agent inference still uses OpenRouter and its configured call budget.

Compare both search methods without any API calls:

```powershell
.venv/Scripts/python.exe -m harness compare-search --workspace demo --output .local/search-comparison-01
```

Use a new output folder for each experiment. `docs/search-questions.json` declares four lookup questions, two with exact code names and two in plain English, their expected answer blocks, and both query forms. Before searching, the command saves these marked answers, current line ranges, source hashes and model identity in `marked-answers.json`. It prints both queries and their first three distinct functions/blocks, each method's hits out of four, and lookup time after indexing. Text hits map to the same AST blocks and are deduplicated; a text query exceeding the 100-line limit invalidates the experiment. Literal results use path/line order; embedding results use cosine order. `report.json` preserves all measurements.

The first real local experiment found **4/4** marked answers with text search and **3/4** with embeddings. For operand validation, embeddings ranked rejection tests above the marked implementation. These are hand-chosen queries on a small calculator, not a general quality comparison. Single warm lookups totaled approximately 245 ms for text and 46 ms for embeddings on this machine. Text timing includes safe staging and ripgrep startup; semantic timing includes query embedding and vector ranking. Setup, model load, index construction and freshness scans are excluded, so these numbers do not establish a general speed advantage.

The command also prepends one comment in a disposable copy, refreshes the existing index, repeats the first semantic query and prints before/after ranges. In the original experiment the measured function moved from lines 12–14 to 13–15 with current hashes; the demo and tests stayed unchanged during that experiment. After the later division integration, refreshing the current demo index detected both edited modules and the added visible suite, embedding thirteen changed/new blocks and reusing twenty-two unchanged vectors.

## Compare model families (milestone 7)

Choose two fixed tool-capable model IDs from different families/publishers. Preparation makes no API request and does not load keys:

```powershell
python -m harness prepare-comparison --revision 5584772 --model-a qwen/qwen3-coder-next --model-b mistralai/mistral-small-3.2-24b-instruct --max-calls 12 --output .local/model-comparison-01
```

The command reads the committed calculator, division request and visible test fixture from the selected Git revision. Each model receives its own clean workspace with identical bytes: `app.py`, `operations.py`, `test_app.py` and the division suite as `test_division.py`. Both start with the same English request alone, generic instructions and native schemas. Both use literal search, read tools, exact-edit proposals and pinned unittest repair, with the same call/token/time limits. Optional `--semantic-search` enables the same local embedding tool for both. A model-selection router is rejected; distinct publisher namespaces are required and the caller must select genuinely different families.

The extra test is written in `acceptance/division_acceptance.py`, outside every model workspace. Preparation freezes its hash and copies it to an output `holdout/` directory that tools cannot traverse. It is never included in prompts, searches or visible suites. After BOTH inference loops stop, each saved version is evaluated with that one test in a fresh staging folder, using the same Docker isolation and unittest runner. The test is never added to either saved model workspace. Editing the holdout/request/baseline or harness after preparation invalidates the plan.

Review `plan.json`, then start the paid experiment explicitly:

```powershell
python -m harness compare-models --plan .local/model-comparison-01/plan.json --yes --export-respan
```

This sends code, visible test output and tool history to the selected OpenRouter models; `--export-respan` additionally exports redacted traces using the local key. Omit that flag to keep traces local. There are at most twelve requests per model with the example limits, including failed requests, and no automatic model switches or inference retries. A plan that starts cannot be run again; prepare a fresh output directory for any separately budgeted repeat. Ctrl+C stops without starting the other model or revealing the acceptance test. Git history is read as the baseline source, never exposed as a search target.

The command prints a row per model: selected ID, final visible-suite result, held-out result, model calls, agent elapsed time, output tokens and reported cost when complete. Evaluation time is recorded separately. Failures, unavailable models and programs that do not run remain in the table. Missing usage on any request makes the aggregate unavailable. The command succeeds when the experiment finishes, even if neither model passes. Choose another model with `--model-a`/`--model-b` in a new plan if the provider reports unavailability or lacks tool support; the harness preserves the original failure.

`report.json` saves both outcomes, source changes/hashes and trace IDs. Partial reports preserve completed rows after interruption. The implementation's isolated smoke check uses SCRIPTED responses: one fixture delivers two modules and passes eighteen visible tests plus the held-out test; a simulated unavailable model remains FAIL/FAIL. This validates the runner separately from the live results below.

The actual comparison used the same committed baseline, request, seven tools, eighteen visible tests and twelve-call limit for both models. Both stopped at that limit. The extra test ran only after both stopped, with one test per saved version in the same isolated environment:

| Model | Visible tests | Acceptance | Calls | Agent seconds | Output tokens | Reported USD |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `qwen/qwen3-coder-next` | FAIL (13/18 passed) | FAIL | 12 | 32.26 | 1,390 | 0.00948164 |
| `mistralai/mistral-small-3.2-24b-instruct` | FAIL (14/18 passed) | FAIL | 12 | 54.36 | 1,745 | 0.00489100 |

Total reported cost was **$0.01437264** across all 24 requests, with complete usage available. Qwen applied the arithmetic helper but reached the limit after drafting the CLI change. Mistral applied changes to both modules but left the CLI calling an undefined `compute_division`. Neither saved version is ready to use. Visible tests stayed byte-for-byte unchanged, both search traces were accepted by Respan, and the held-out test was never put into model workspaces or prompts. Dashboard presentation has not been visually checked. Failed comparison versions stay separate for inspection. The working demo now uses the later verified twenty-call delivery.

## Inspect a saved run offline

Repeated failed runs can be inspected without spending more credits:

```powershell
python -m harness inspect-run PATH_TO_SAVED_TRACE.json
```

This personal feature summarizes the stop reason, call limit, edits, test verification, search results delivered to later model calls, tool errors and usage. It reads only the saved OTLP JSON; it makes no API calls, loads no `.env`, retries nothing and changes no source. If a request has missing usage, it labels the total unavailable and displays any known subtotal explicitly as partial. Diagnostic suggestions point to argument validation, patch construction or provider rate limits. It does not dump prompts or the full source history.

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

To verify sibling imports, calculator CLI behavior, and sequential two-module edits with real test reruns:

```powershell
python -m unittest discover -s tests -p docker_multifile_smoke.py -v
```

For the controlled comparison and withheld acceptance staging with scripted model replies and real Docker:

```powershell
python -m unittest discover -s tests -p docker_model_comparison_smoke.py -v
```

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
- [FastEmbed local embeddings](https://qdrant.tech/documentation/embeddings/fastembed/)
- [FastEmbed supported models](https://qdrant.github.io/fastembed/examples/Supported_Models/)
