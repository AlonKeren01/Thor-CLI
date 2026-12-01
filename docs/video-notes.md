# Exercise 1 implementation and video notes

This file tracks the implementation of the coding harness and the evidence needed for the final demonstration video. Update it after each meaningful implementation step or experiment so the script can use actual commands, results, and explanations.

The project name is Thor CLI. Milestone 1 harness code is implemented with offline tests. The current single-file demo prints `33` for `22 + 11` and has been verified in Docker. A whole-file follow-up and generation measurements remain pending. An expense calculator walkthrough is prepared as a possible expansion; the personal feature is still to be chosen.

Source: `Assignment 2 Advanced Systems Development Using AI 2026-2027.pdf`, Exercise 1 on pages 2-4, general instructions on page 1, and submission requirements on pages 10-11.

## How to record progress

For each completed step, add an entry to the implementation log using the template below. Record exact commands and observed results. Keep failed experiments when they help explain a decision or are required for a comparison. Mark missing measurements as unavailable.

Keep API keys and private account details out of this file, terminal captures, traces, and recordings. Record only safe configuration names and references to evidence.

### Implementation log entry template

- Date and milestone:
- Change implemented and reason:
- Commit or revision:
- Starting demo revision and input or developer request:
- Command to reproduce:
- Expected behavior:
- Observed result and verification:
- Model ID, call limit, calls used, and stop reason when applicable:
- Elapsed time, tokens, and reported cost when applicable:
- Evidence location, such as a saved result, trace, or clip:
- Point to explain in the video:
- Remaining work:

## Milestones and evidence to capture

Milestone 1 implementation is ready for its real model experiment; milestones 2-7 are pending. Commit a working version at each completed milestone and record its revision here. Keep the same demo program as it grows, with the harness and demo in separate folders.

### Milestone 1 Generate and revise one file

- Choose the demo program, CLI commands, and initial model. Restrict model tools to the demo workspace.
- Start in an empty demo folder, generate one runnable source file, and run it on an input with a known answer.
- Make a follow-up request using a whole-file response.
- Save the requests, launch command, known input and output, model ID, and working commit. Preserve this early version for filming.

### Milestone 2 Apply and compare diffs

- Preview a unified diff and apply it only when the file still matches the version read and the entire patch passes validation.
- Demonstrate a rejected bad patch and verify that the files remain unchanged. Also check rejection of an edit based on a stale file.
- Compare whole-file and diff responses from identical starting files with the same model and requested change.
- Save each test result, total output tokens, elapsed time including retries, and cost if reported. Count a patch that never applies as a failed edit.

### Milestone 3 Add tool calls and tracing

- Implement native OpenRouter calls for reading a file and applying a diff, including argument checks and matching tool call IDs.
- Record the patch approval behavior, configured call limit, calls made, and stop reason.
- Capture a Respan trace connecting a model call to its tool call. The harness calls OpenRouter directly and uses a separate key for Respan.
- Preserve an example that stops at a low model-call limit.

### Milestone 4 Run tests and repair a bug

- Add a test tool and run the full suite after edits before reporting success.
- Run generated code and tests in a disposable environment without network access or secrets. Set and display a timeout.
- Choose a visible unit test, introduce a bug, and ask the harness to run tests before fixing it.
- Capture the command, failing test name and error, output and exit status sent to the model, proposed patch, and final pass/fail counts. Keep the tests unchanged during repair.
- Check that no tests, a launch failure, and a timeout leave an edit unverified with a reason.

### Milestone 5 Discover and edit multiple files

- Grow the demo into several source files. Add file listing, line-range reads, and text search with paths, line numbers, and matching lines.
- Exclude secrets, Git data, dependencies, and generated files from searches.
- Write a behavior request requiring changes to at least two source files. Start with that request alone, without filenames or a repository dump.
- Save the starting revision, exact request, Respan search result used by the model, changes to both files, and a run demonstrating the requested behavior.

### Milestone 6 Compare text and semantic search

- Index functions or short blocks with a local embedding model. Return paths and line ranges, cache the index, and refresh it after additions, edits, and deletions.
- Prepare four lookup questions: two using exact code names and two in plain English. Mark the correct functions or blocks before searching.
- Save the grep terms, embedding query, and first three distinct functions or blocks returned for each question.
- Report each method's hit count out of four and lookup time after indexing.
- Edit code, refresh the index, and repeat one search to show that the returned lines are current.

### Milestone 7 Compare models and add a personal feature

- Before either run, write an acceptance test using a new input covered by the milestone 5 request. Keep it outside the demo workspace, prompts, and index until both runs finish.
- Compare two tool-capable OpenRouter models from different families, starting from clean copies of the same revision with the same request, tools, visible tests, and call limit.
- After both runs stop, run the acceptance test on each saved result in the same isolated environment.
- Save one row per model with its ID, visible test result, acceptance result, calls, elapsed time, and tokens or cost when available. Preserve failures, including programs that cannot run.
- Explain which result is usable and why. If both fail, retain both rows and capture a separate successful run for the required two-file demonstration.
- Implement the chosen personal feature and demonstrate it on a real task. Record why it is useful.

## Draft video sequence

Aim for 5-8 minutes. These timings are provisional; write the spoken script after the evidence is available. Clips may come from different commits, and one run may cover search, editing, and test repair.

| Approximate time | Screen evidence | Explanation to prepare |
| --- | --- | --- |
| 0:00-0:45 | Named launch, model choice, early one-file generation, known input and output | What Thor CLI does and what the demo program does |
| 0:45-1:45 | Follow-up diff, whole-file versus diff measurements, rejected bad patch | What changed in output size and elapsed time; why the rejected patch left files intact |
| 1:45-3:15 | Unit test, initial failure, command and error sent to the model, patch, passing rerun | What the test checks and how the harness verifies the repair |
| 3:15-4:30 | Multi-file request, Respan trace and search hit, edits in both files, changed program running | How the model found the relevant code and delivered the behavior |
| 4:30-5:30 | Text and embedding results, hit counts, lookup times, refreshed search | Which search result helped and whether the updated index points to current code |
| 5:30-6:45 | Acceptance test, both model rows, low-call-limit stop | What the unseen input checks, which result is usable, and why the limited run stopped |
| 6:45-7:30 | Personal feature used on a real task | Why the feature was chosen and how it helps |

## Implementation log

### December 1 2026 Preparation

- Read the Exercise 1 requirements, video checklist, and relevant general and submission instructions.
- Created this file to capture implementation decisions and reproducible evidence as work proceeds.
- Next step: choose the demo program and define the first runnable milestone.

### December 1 2026 Repository initialization

- Added `README.md` with the project purpose, current status, seven milestones, and a link to these notes.
- Added `.gitignore` for Python caches, virtual environments, build output, coverage reports, local secrets, editor files, generated artifacts, and the local assignment PDF.
- Included these video notes in the initial project commit so the evidence log is versioned from the start.
- Runtime tests do not apply to this documentation step. Check the commit contents with `git show --stat HEAD`.
- Video point: use the README to introduce the project and its milestone progression.

### December 1 2026 Separate harness and demo folders

- Created `harness/` for Thor CLI source code and `demo/` for the program generated by the harness.
- Added `.gitkeep` placeholders so both folders can be tracked before source files exist.
- Documented the folder layout in the README. Model file access will be restricted to the selected demo workspace when the harness is implemented.
- Video point: explain the difference between the harness we build and the demo program it generates.

### December 1 2026 Milestone 1 harness implementation

- Implemented `python -m harness chat` with explicit workspace and model selection, an interactive request loop, and a single-request mode.
- OpenRouter returns the complete source file. Follow-up requests include the current source and, within the same session, previous successful requests.
- Added syntax checks, source size limits, link and path checks, stale-file detection, and atomic replacement. Generated behavior remains unverified until it is run and checked.
- Added visible call limits, output-token limits, API timeouts, per-successful-edit usage and elapsed time, and stop reasons. Failed calls consume the call budget; there are no automatic retries.
- Added `python -m harness run` for isolated execution of a staged copy of the selected source in Docker with no network access or host secrets, resource limits, and timeout cleanup.
- Prepared expense calculator requests and known-answer inputs in `docs/milestone-1.md`. The demo workspace still contains no generated source.
- Offline verification: `python -m unittest discover -s tests -v` passed 22 tests covering file safety, generation and follow-up context, API failures, limits, and mocked container execution.
- Docker verification: `python -m unittest discover -s tests -p docker_smoke.py -v` passed two integration tests against Docker Engine 29.2.1. A fixed test fixture printed `Total: 60.00`, confirmed an unprivileged user, blocked outbound network access, and could not see the host secret marker or `.env`. A sleeping fixture stopped at the two-second timeout with exit status 124. These fixtures are not model-generated demo results.
- Runtime image: `python:3.12-slim`, downloaded digest `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`.
- Real OpenRouter experiment: pending because `OPENROUTER_API_KEY` is not configured. No API credits have been spent. The course balance must be checked before and after the experiment.
- Video point: demonstrate the generated expense calculator and its follow-up using whole-file replacements; distinguish syntax checks from verified program behavior.

### December 1 2026 Diagnose an OpenRouter request rejection

- The first reported interactive attempt used the input `1+22` and received HTTP 400. The selected model and exact rejected parameter have not yet been confirmed.
- Verified the public OpenRouter catalog without credentials: `particle-ai/particle-1:free` is listed with zero prompt and completion prices and support for `max_tokens`.
- Added local model ID format validation to distinguish model selection from coding requests. Added fixed diagnostic hints for recognized model, endpoint, token-limit, parameter, and message-format errors, without displaying private provider response text.
- Offline verification: `python -m unittest discover -s tests -v` passed 25 tests, including regression checks for HTTP 400 diagnostics and private-data suppression. No inference calls were made during this diagnosis.
- Remaining verification: identify the user's selected model and rerun with the updated diagnostic if the rejection persists.

### December 1 2026 Check authentication separately from generation

- The user confirmed `particle-ai/particle-1:free` as the model and reported another generic HTTP 400. The earlier diagnostic hints did not identify the cause.
- Added `python -m harness doctor` to check the current process environment and authenticate with `GET /api/v1/key` without requesting model inference. It prints only a status and numeric key allowance, excluding credentials, key labels, and raw account metadata.
- Unknown API errors now include a bounded top-level server message with credentials redacted; raw provider metadata is excluded.
- Documented secure key setup and the need to launch Thor from the same terminal where the environment variable was set.
- Offline verification: `python -m unittest discover -s tests -v` passed 30 tests, including accepted, rejected, missing, and malformed key checks and server-message credential redaction.
- Authentication and the original HTTP 400 still require verification from the user's configured terminal.

### December 1 2026 Diagnose the authentication endpoint rejection

- The user's metadata request also returned HTTP 400; this failure is independent of the selected generation model. The user confirmed copying a course key with the expected `sk-or-v1-` prefix.
- A separate diagnostic using no credentials and an intentionally invalid dummy key received HTTP 401 with JSON errors from OpenRouter. No real key was inspected and no model inference was requested.
- Added `doctor --network` to check key format, proxy presence, and public catalog access without sending credentials. Non-JSON, empty, oversized-header, Cloudflare, and proxy-related errors now have specific diagnostics instead of model-parameter advice.
- Requests explicitly advertise JSON responses and identify the Thor client. Authentication in the user's terminal remains unverified until the extended check is run.
- Verification: all 33 offline tests passed. An actual `doctor --network` run with an intentionally invalid dummy key reached the public catalog and then reported HTTP 401 with a JSON authentication message, confirming the diagnostic path without using a real key or requesting inference.

### December 1 2026 Authentication verified

- The user's environment check reported a key length of one character, explaining the unexpected-format warning. The full key was then loaded locally from the clipboard without displaying it.
- User-reported verification: `python -m harness doctor` confirmed the expected key format and `Authentication: accepted by OpenRouter`.
- Reported key spending allowance remaining: `$9.9869`. This is the key allowance reported by the metadata endpoint; the course portal remains the source for the course balance. No inference cost is inferred from the allowance alone.
- Next step: generate the first demo source file through Thor, run a known input, and make a whole-file follow-up request using the walkthrough in `docs/milestone-1.md`.
- Video point: configure credentials locally and demonstrate the successful authentication status while keeping the key hidden.

### December 1 2026 Free model rate limiting

- After authentication succeeded, the user requested `Calc what is 22+11` using `particle-ai/particle-1:free`. OpenRouter returned HTTP 429 with `Provider returned error`; the run stopped after one of three allowed calls. The exact rate-limit source and reset time were not reported in the shared output.
- Thor now displays numeric `Retry-After` guidance when supplied. It stops without automatic retries or model switches, and a regression test confirms that a rate-limited request leaves the source file intact while consuming one call.
- Offline verification: all 36 tests passed, including retry-delay handling, suppression of invalid header values, and source preservation after HTTP 429.
- Suggested a manual development run with `openrouter/free`, which routes among free models. Save the actual response model ID if a run succeeds. Controlled comparisons still require fixed model IDs and matching starting revisions.
- The real generation experiment remains pending; no successful generated file or answer is inferred from the rejected request.

### December 1 2026 Implementation checkpoint for commit and push

- Reviewed `demo/app.py`, which implements `compute_result` and prints the sum of `22 + 11` from its command-line entry point. The generating response model ID, output tokens, elapsed time, and cost were not captured in the repository and remain unavailable.
- Verified `python -m harness run --workspace demo` in Docker with network disabled: program output `33`, exit status zero. The source file was preserved.
- All 36 offline harness tests passed. The files selected for the commit contained no apparent OpenRouter credentials or private-key blocks, and `.env.example` has empty values.
- Updated the README and walkthrough to distinguish the current arithmetic demo from the prepared expense calculator requests. The whole-file follow-up experiment remains pending.
- Preparing a commit of the harness, demo, tests, example settings, dependency list, and documentation, followed by a push of the local commits as requested.

## Before recording and submission

- Replace the draft sequence with a script grounded in the recorded results. Explain failures accurately and identify footage or output recorded earlier.
- Verify a fresh checkout can install dependencies and launch the CLI using documented help or the submission PDF. Include example settings with empty keys.
- Include the harness, demo, inputs, visible tests, test runner, and separate acceptance test in the repository and ZIP.
- Confirm the private repository grants `dk8827` access or has an active invitation.
- Keep terminal text readable and hide keys and private account details. Upload the video to Google Drive with Anyone with the link and Viewer access, and check playback while signed out.
- Include the clickable repository and video links in `assignment2.pdf`. Use the exact final heading `What was not done:` and list unfinished or broken requirements, or write `None` only when all required work is complete and works.
