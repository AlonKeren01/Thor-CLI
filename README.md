# Thor CLI

Thor is a Python coding agent with a terminal interface and an optional local browser UI. It uses OpenRouter models to discover code, propose edits and repair programs using isolated unittest feedback.

## Setup

Requires **Python 3.12+**, **Git**, **ripgrep** (`rg`) and **Docker Desktop with Linux containers**. The core harness uses the Python standard library.

Run from the repository root in PowerShell:

```powershell
python -m venv .venv
.venv/Scripts/Activate.ps1
if (!(Test-Path .env)) { Copy-Item .env.example .env }
docker pull python:3.12-slim
python -m harness doctor --tools
```

Edit your ignored `.env` locally:

```dotenv
OPENROUTER_API_KEY=your-key
OPENROUTER_MODEL=qwen/qwen3-coder-next
RESPAN_API_KEY=
```

Keep `.env.example` keys empty. `RESPAN_API_KEY` is optional and enables trace export. Terminal variables override `.env`; `--model` overrides the configured model. Check current model pricing and availability on [OpenRouter](https://openrouter.ai/models).

`python -m harness doctor` verifies authentication without model inference. Use `doctor --network` for connection diagnostics. Start Docker Desktop before running programs, tests or UI agent requests.

## Local browser UI

```powershell
python -m harness ui
```

Opens `http://127.0.0.1:8765`. Keep the terminal open; Ctrl+C stops the server. Options include `--no-browser`, `--port 8766` and `--workspace PATH`.

Choose Qwen3 Coder Next, Mistral Small 3.2 or a custom OpenRouter model ID. Set the workspace, request and limits, allow validated patches, then press **Start agent**. Live output shows tool calls, diffs, test results, usage and trace IDs.

Opening the UI, **Check setup** and **Run tests** use no model credits. Agent requests use OpenRouter credits. **Answered / Not run** means the model returned a response without running tests. **Stop after current operation** prevents further calls after the current request or tool finishes; it does not refund an in-flight call. Keys remain on the server, and logs stay in ignored `.local/ui-runs/`.

## Terminal usage

Generate a file or request follow-up edits interactively; type `/exit` to leave:

```powershell
python -m harness chat --workspace demo
```

Let the agent discover and edit an existing project with reviewed `test_*.py` files:

```powershell
python -m harness agent --workspace demo --model qwen/qwen3-coder-next --max-calls 20 --max-tokens 2048 --patch-mode proposal --request "Improve the calculator help text while preserving its behavior"
```

The agent starts with the request and tool schemas. It discovers filenames and code through tools. Before editing, it must list files, obtain a useful search result, read relevant source and every visible test, and run the baseline suite. Tests stay unchanged; each applied edit reruns the suite. Diffs require approval unless `--yes` is supplied.

`--max-calls` counts model requests, including failures; it is not a dollar cap. Use `--timeout` and `--test-timeout` to bound API and test execution. There are no automatic inference retries or model switches. A call-limit stop and final test verification are reported separately.

Run the included calculator and its eighteen tests in Docker:

```powershell
python -m harness run --workspace demo
python -m harness run --workspace demo -- 9 4 --multiply
python -m harness run --workspace demo -- 9 4 --subtract
python -m harness run --workspace demo -- 17 5 --divide
python -m harness test --workspace demo --timeout 20
```

The default calculation is `22 + 11`. Division uses integer floor division; zero is rejected. Arguments after `--` go to the program.

## Architecture blueprint

```mermaid
flowchart TD
    Browser[Local browser UI] --> UI["ui.py / ui_worker.py"]
    UI --> CLI["cli.py"]
    Terminal[Terminal request] --> CLI
    CLI --> Agent["agent.py: model and tool loop"]
    Agent <--> API["openrouter.py"]
    API <--> Model[OpenRouter model]
    Agent --> Tools["tools.py / preparation.py"]
    Tools --> Files["workspace.py / project.py: read and search"]
    Tools --> Patches["proposals.py / patches.py: validated edits"]
    Tools --> Semantic["semantic.py: optional local embeddings"]
    Files <--> Workspace[Selected Python workspace]
    Patches --> Workspace
    Semantic --> Files
    Tools --> Tests["unit_tests.py: pinned tests"]
    Tests --> Runner["runner.py"]
    CLI -->|Run program| Runner
    Runner <-->|Staged files and results| Docker[Disposable Docker container]
    Agent --> Trace["tracing.py"]
    Trace --> Local[".local/: redacted traces and logs"]
    Trace --> Respan[Optional Respan export]
    Local --> Inspector["inspection.py: offline summary"]
```

| Location | Purpose |
| --- | --- |
| `harness/` | CLI, UI server, agent, validated tools, execution and tracing. |
| `harness/web/` | Local HTML, CSS and JavaScript interface. |
| `demo/` | Calculator split across `app.py` and `operations.py`, plus visible tests. |
| `tests/` | Offline harness tests and explicit Docker integration checks. |
| `acceptance/`, `docs/` | Withheld acceptance test, comparison requests and search questions. |
| `.local/` | Ignored logs, traces, embedding weights, indexes and experiment outputs. |

File tools access allowed top-level Python files in the selected workspace. Secrets, Git data, dependencies, links and generated files are excluded. Source hashes, Git patch validation and Python syntax checks guard edits. There is no model-accessible shell tool.

Programs and tests run with read-only staged files in disposable Docker containers, without network access or host secrets. Timeouts, an unprivileged user and resource limits bound execution. The harness itself and API clients run on the host.

## Search and traces

Literal search returns each hit's path, line number and matching line. Optional semantic search runs FastEmbed locally with `BAAI/bge-small-en-v1.5`:

```powershell
python -m pip install -r requirements-semantic.txt
python -m harness index --workspace demo --download-model
python -m harness search-code --workspace demo --query "add two integer operands"
```

The initial download is explicit; subsequent searches use cached weights. Results include code ranges and source hashes, and the index refreshes when files change. Add `--semantic-search` to agent commands to expose this tool. Embeddings use no OpenRouter credit; agent inference still does.

Agent runs save redacted traces under `.local/traces/` and export them when a Respan key is configured. Use `--no-respan` to keep them local. Search-hit spans and tool-call IDs link discovered code to later model requests. Find an exported run in Respan Logs using its printed trace ID.

Inspect errors, test verification and spending offline:

```powershell
python -m harness inspect-run PATH_TO_SAVED_TRACE.json
```

## Comparisons and saved patches

| Command | Purpose |
| --- | --- |
| `apply-patch` | Preview and apply a saved diff against its original source hash. |
| `compare` | Compare whole-file and diff edits from identical source copies. |
| `compare-search` | Compare literal and semantic retrieval over four marked questions, without API calls. |
| `prepare-comparison` | Prepare identical calculator workspaces and a withheld acceptance test for two model families; no inference. |
| `compare-models` | Execute a prepared paid experiment and report tests, calls, time, tokens and cost. |

Use `python -m harness COMMAND --help` for required options. Comparison output folders must be new. Model comparisons use fixed IDs, identical limits and tests, and evaluate the withheld test only after both model runs stop. Failed outcomes remain in the report.

## Tests

Offline tests mock OpenRouter and Docker while using real Git patch validation:

```powershell
python -m unittest discover -s tests -v
```

With Docker running, execute an integration suite explicitly:

```powershell
python -m unittest discover -s tests -p docker_multifile_smoke.py -v
```

Other suites are `docker_smoke.py`, `docker_unittest_smoke.py` and `docker_model_comparison_smoke.py`. They use scripted model responses and real containers, without spending model credits.
